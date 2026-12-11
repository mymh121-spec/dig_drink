"""Offline trial: find public Moutai labels across scripts without identifying a tasting by sound."""

import argparse
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from catalog import Product, catalog_key
from discovery import discover, history
from notebook import Note, Notebook
from producer import recipe_sketch, resolve_brief


NOTICE = "https://www.moutaichina.com/mtgf/2025-12/31/article_2025123121121983354.html"
CATALOG = "https://www.moutaichina.com/mtgf/cpzx/index.html"
MINIS = "https://m.kihya.com/goods/goods_view.php?goodsNo=1000016792"
KOREAN_500 = "https://m.kihya.com/goods/goods_view.php?goodsNo=1000016791"
YEARS = (2019, 2020, 2021, 2022, 2023, 2024, 2026)
BRANDS = ("贵州茅台酒", "茅台", "마오타이", "마오타이 귀주", "귀주 마오타이주", "Moutai", "Kweichow Moutai")
# Korean and Latin entries here are lookup terms. The Chinese spelling and the source stay intact.
FAMILIES = {"飞天": ("비천", "Feitian"), "五星": (), "鼓乐飞天": ()}


@dataclass(frozen=True)
class Bottle:
    family: str
    abv: int
    ml: int
    count: int
    year: int | None
    source: str

    @property
    def label(self):
        parts = [self.family, f"{self.abv}%vol", f"{self.ml}ml", "贵州茅台酒"]
        if self.year:
            parts.append(f"（{self.year}）")
        if self.count != 1:
            parts.append(f"×{self.count}")
        return " ".join(parts)


DATED = {year: Bottle("飞天", 53, 500, 1, year, NOTICE) for year in YEARS}
SMALL = Bottle("飞天", 53, 100, 1, None, NOTICE)
LITRE = Bottle("飞天", 53, 1000, 1, None, NOTICE)
LOW_ABV = Bottle("飞天", 43, 500, 1, None, NOTICE)
MINI_PAIR = Bottle("飞天", 53, 50, 2, None, MINIS)
FIVE_STAR = Bottle("五星", 53, 500, 1, None, CATALOG)
DRUM = Bottle("鼓乐飞天", 53, 500, 1, None, NOTICE)
BOTTLES = (*DATED.values(), SMALL, LITRE, LOW_ABV, MINI_PAIR, FIVE_STAR, DRUM)


def name_index(pinyin=None):
    def names(raw):
        result = {catalog_key(raw).replace(" ", "")}
        if pinyin and re.fullmatch(r"[\u3400-\u9fff]+", raw):
            result.add("".join(pinyin(raw)))
        return result

    brands = {key for brand in BRANDS for key in names(brand)}
    index = {key: set(FAMILIES) for key in brands}
    for family, aliases in FAMILIES.items():
        for raw in (family, *aliases):
            for term in names(raw):
                for key in {term} | {b + term for b in brands} | {term + b for b in brands}:
                    index.setdefault(key, set()).add(family)
    return index


def query_parts(query, simplify=None):
    text = re.sub(r"\s*(?:찾아줘|보여줘)[.!?]?\s*$", "", catalog_key(query))
    if simplify:
        text = simplify(text)
    # Every supplied number must have a role. An unsupported or conflicting qualifier stays unresolved.
    filters = {}
    for field, pattern in (
        ("abv", r"(\d+(?:\.\d+)?)\s*(?:%\s*(?:vol)?|도|度)"),
        ("ml", r"(\d+(?:\.\d+)?)\s*(ml|毫升|l|升)"),
        ("count", r"(?:[×*x]\s*(\d+)|(\d+)\s*(?:병|瓶))"),
        ("year", r"(?<!\d)((?:19|20)\d{2})(?!\d)\s*(?:년판|년|年)?"),
    ):
        matches = list(re.finditer(pattern, text))
        if len(matches) > 1:
            return None
        if matches:
            match = matches[0]
            value = Decimal(next(group for group in match.groups() if group is not None))
            if field == "ml" and match[2] in ("l", "升"):
                value *= 1000
            filters[field] = value
            text = text[:match.start()] + " " + text[match.end():]
    return re.sub(r"[\s()]+", "", text), filters


def search(query, index, simplify=None):
    parts = query_parts(query, simplify)
    if parts is None:
        return set()
    # Unknown characters, including homophones written in Han script, do not acquire a phonetic fallback.
    key, filters = parts
    families = index.get(key, ())
    return {b for b in BOTTLES if b.family in families and all(getattr(b, k) == v for k, v in filters.items())}


def compare_queries(use_libraries):
    dated = set(DATED.values())
    all_feitian = {b for b in BOTTLES if b.family == "飞天"}
    y24 = DATED[2024]
    cases = [
        ("飞天53%vol 500ml贵州茅台酒（2024）", {y24}),
        ("飛天５３％ ５００ｍＬ貴州茅臺酒（２０２４）", {y24}),
        ("귀주 마오타이주 비천 53도 500mL", dated),
        ("마오타이 귀주(비천) 53% 50ml 2병", {MINI_PAIR}),
        ("Moutai Feitian 50ml * 2", {MINI_PAIR}),
        ("Feitian 53% 100ml", {SMALL}), ("飞天 1升", {LITRE}),
        ("Guìzhōu Máotái Jiǔ Fēi Tiān 53% 0.5L 2024", {y24}),
        ("貴州茅臺酒 飛天 43度 500毫升", {LOW_ABV}),
        ("마오타이 비천", all_feitian), ("Moutai", set(BOTTLES)),
        ("贵州茅台酒 五星", {FIVE_STAR}), ("Wǔ Xīng", {FIVE_STAR}),
        ("鼓樂飛天", {DRUM}), ("gǔ yuè fēi tiān", {DRUM}),
        ("마오타이 비천 53도 500mL 2024년판 찾아줘", {y24}),
        ("Guizhou Maotai Jiu", set(BOTTLES)),
        ("飞天 43% 500ml 2024", set()), ("飞天 2025", set()),
        ("飞天 100ml ×2", set()), ("飞天 52% 500ml", set()),
        ("飛田 53% 500ml 2024", set()), ("贵州矛台酒", set()),
        ("飞天 1935", set()), ("飞天 53% 500ml 1L", set()),
        ("비천 2024 2026", set()),
    ]
    variants = [("curated", name_index(), None)]
    if use_libraries:
        from opencc import OpenCC
        from pypinyin import lazy_pinyin
        simplify = OpenCC("t2s").convert
        variants.extend([("OpenCC", name_index(), simplify),
                         ("OpenCC + pypinyin", name_index(lazy_pinyin), simplify)])
        assert lazy_pinyin(simplify("飛田")) == lazy_pinyin("飞天")
        assert lazy_pinyin("贵州矛台酒") == lazy_pinyin("贵州茅台酒")
    for label, index, converter in variants:
        answers = [search(query, index, converter) for query, _ in cases]
        correct = sum(answer == expected for answer, (_, expected) in zip(answers, cases))
        unsafe = sum(bool(answer - expected) for answer, (_, expected) in zip(answers, cases))
        print(f"{label}: {correct}/{len(cases)} exact candidate sets, {unsafe} queries with extraneous candidates.")
        assert unsafe == 0
        if label == "OpenCC + pypinyin":
            assert correct == len(cases)
    return all_feitian, y24


def shop_evidence(bottle):
    # These Korean listing titles identify the package; neither supplies a printed release year.
    offers = [("마오타이 귀주(비천) 53% 500ml", KOREAN_500),
              ("마오타이 귀주(비천) 53% 50ml 2병", MINIS)]
    index = name_index()
    matching = []
    for title, url in offers:
        if bottle in search(title, index):
            matching.append((url, "판매 제목에서 연도 미확인" if bottle.year else "표기 규격 일치"))
    return matching


def replay(all_feitian, chosen):
    def product(b):
        # The rows intentionally model bottle listings as separate catalog entries to expose the alias trap.
        return Product(name=b.label, korean_name=b.label, producer="Kweichow Moutai", country="중국",
                       category="백주", evidence="", tags=(), url=b.source, checked_on="2026-12-11",
                       catalog_id=f"trial-{BOTTLES.index(b)}", flavor_tags=("장향",))

    by_bottle = {b: product(b) for b in BOTTLES}
    candidates = list(by_bottle.values())
    copied = [replace(by_bottle[b], aliases=("마오타이 비천",)) if b in all_feitian else by_bottle[b] for b in BOTTLES]
    with TemporaryDirectory() as folder:
        book = Notebook(Path(folder) / "fiction.sqlite3")
        book.save(Note("2026-03-01", "가상 기준주", "장향이 좋았다."))
        note = book.save(Note("2026-11-13", "마오타이 비천", "병에 적힌 연도는 기억나지 않는다."))

        def suggested(products):
            return {s.product.key for s in discover(products, history(book))}

        assert suggested(candidates) == {p.key for p in candidates}
        dropped = suggested(candidates) - suggested(copied)
        assert dropped == {by_bottle[b].key for b in all_feitian}
        selected = by_bottle[chosen]
        assert (selected.producer, selected.country, selected.category) == ("Kweichow Moutai", "중국", "백주")
        interest, _ = book.save_interest(selected)
        assert book.link_interest_tasting(interest, note)
        assert suggested(copied) == {p.key for p in candidates} - {selected.key}
        reopened = Notebook(book.path)
        source, _ = resolve_brief(copied, f"내 기록에서 기록 {note}번", "장향을 유지", notebook=reopened)
        assert source.linked_product.key == selected.key
        assert source.note.drink == "마오타이 비천" and source.note.tasted_on == "2026-11-13"
        saved = reopened.create_recipe(source, recipe_sketch(source, "장향을 유지"))
        stored, = Notebook(book.path).recipe_versions(saved.recipe_id)
        assert selected.name in stored.source_summary and stored.source_url == chosen.source
        assert all(shop_evidence(b) == [(KOREAN_500, "판매 제목에서 연도 미확인")]
                   for b in BOTTLES if b.year is not None)
        assert shop_evidence(MINI_PAIR) == [(MINIS, "표기 규격 일치")]
        assert not shop_evidence(SMALL) and not shop_evidence(LOW_ABV)
        print(f"Shared alias removed {len(dropped)} bottle listings. An explicit selection linked only the 2024 bottle.")
        print("Producer draft reopens the selected source. Korean 500 mL listing title confirms no individual year.")


def show_candidates(query, use_libraries):
    if use_libraries:
        from opencc import OpenCC
        from pypinyin import lazy_pinyin
        matches = search(query, name_index(lazy_pinyin), OpenCC("t2s").convert)
    else:
        matches = search(query, name_index())
    print(f"공개 표본 {len(BOTTLES)}개 중 검색 조건과 일치하는 후보 {len(matches)}개")
    for bottle in BOTTLES:
        if bottle in matches:
            print(f"{bottle.label}  {bottle.source}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--libraries", action="store_true", help="compare optional OpenCC and pypinyin")
    cli.add_argument("--query", help="공개 표본에서 제품 이름·연도·도수·병 규격으로 후보 찾기")
    args = cli.parse_args()
    if args.query is None:
        replay(*compare_queries(args.libraries))
    else:
        show_candidates(args.query, args.libraries)
