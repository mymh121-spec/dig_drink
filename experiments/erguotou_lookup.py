"""Compare exact, documented-spelling and fuzzy lookup on Korean Erguotou listings."""

import argparse
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from catalog import BottlePrice, Product, catalog_key
from discovery import discover, history
from experiments.chinese_labels import query_parts
from notebook import Note, Notebook
from producer import recipe_sketch, resolve_brief
from price_comparison import compare_prices


@dataclass(frozen=True)
class Listing:
    brand: str
    edition: str
    abv: int
    ml: int
    count: int
    source: str
    description_ml: int | None = None

    @property
    def conflicting_volume(self):
        return self.description_ml is not None and self.description_ml != self.ml

    @property
    def name(self):
        label = " ".join(filter(None, (self.brand, "이과두주", self.edition)))
        volume = (f"용량 재확인 (상품명 {self.ml}mL / 설명 {self.description_ml}mL)"
                  if self.conflicting_volume else f"{self.ml}mL")
        return f"{label} {self.abv}% {volume}" + (f" {self.count}병" if self.count > 1 else "")

    def product(self, quote=None):
        return Product(name=self.name, korean_name=self.name, producer=self.brand, country="중국",
                       category="백주", evidence="판매처에 표시된 병 규격", tags=(), url=self.source,
                       checked_on="2026-12-11", flavor_tags=("곡물",), price=quote)

    def quote(self, krw, shop, day, available):
        if self.conflicting_volume:
            return None
        return BottlePrice(krw, self.ml, shop, self.source, day, available, self.count)


RED = Listing("홍성", "프리미어", 56, 500, 1, "https://kaja2002.co.kr/shop/shop/item.php?it_id=1700093030")
BOX = Listing("홍성", "", 56, 100, 24, "https://m.kihya.com/goods/goods_view.php?goodsNo=1000015854")
NIU = Listing("우란산", "", 56, 500, 1, "https://dailyshot.co/m/item/27328?item=322911")
JIN = Listing("우란산", "진양", 52, 500, 1, "https://m.kihya.com/goods/goods_view.php?goodsNo=1000019372",
              description_ml=400)
LISTINGS = (RED, BOX, NIU, JIN)
BRANDS = {"홍성": ("홍성", "红星", "紅星", "hongxing", "redstar"),
          "우란산": ("우란산", "牛栏山", "牛欄山", "niulanshan")}
FAMILY = ("이과두주", "二锅头", "二锅头酒", "二鍋頭", "二鍋頭酒", "erguotou", "erguotoujiu")
PRESS_BRANDS = {"홍성": ("홍싱", "훙싱"), "우란산": ("뉴란산",)}
# Two observed Korean spellings, independently of any producer attribution.
SPELLINGS = ("이과도주", "이두과주")


def name_index(*, press_aliases=False):
    index = {}
    families = FAMILY + (("얼궈터우",) if press_aliases else ())
    for row in LISTINGS:
        brands = BRANDS[row.brand] + (PRESS_BRANDS[row.brand] if press_aliases else ())
        for brand in ("", *brands):
            for family in families:
                base = brand + family
                for key in {base, base + row.edition}:
                    index.setdefault(key, set()).add(row)
    return index


def lookup(query, index, *, reviewed=False, distance=None):
    # A parenthetical box caption is redundant only when the title already gives the bottle count.
    query = re.sub(r"(\d+\s*병)\s*\(\s*1\s*박스\s*\)", r"\1", catalog_key(query))
    parts = query_parts(query)
    if parts is None:
        return set(), ""
    key, filters = parts
    matched = index.get(key, set())
    reason = ""
    if not matched and reviewed:
        for spelling in SPELLINGS:
            if spelling in key:
                matched = index.get(key.replace(spelling, "이과두주"), set())
                if matched:
                    reason = f"입력 표기 ‘{spelling}’ · ‘이과두주’로 검색한 후보"
                break
    elif not matched and distance and re.fullmatch(r"[가-힣]+", key):
        for term, rows in index.items():
            if re.fullmatch(r"[가-힣]+", term) and distance(key, term, score_cutoff=1) <= 1:
                matched = matched | rows
        if matched:
            reason = "전체 이름이 한 글자 편집 거리 안에 있는 후보"
    ml = filters.pop("ml", None)
    candidates = {row for row in matched
                  if (ml is None or ml in (row.ml, row.description_ml))
                  and all(getattr(row, field, None) == value for field, value in filters.items())}
    return candidates, reason


def compare(index, use_library):
    all_rows = set(LISTINGS)
    pair = {RED, NIU}
    cases = [
        ("이과두주", all_rows), ("이과두주 56도 500mL", pair), ("二鍋頭酒 56度 500毫升", pair),
        ("Er Guo Tou 56% 0.5L", pair), ("우란산 이과두주 500mL", {NIU, JIN}),
        ("Niulanshan Erguotoujiu 56% 500ml", {NIU}), ("牛欄山二鍋頭 52度", {JIN}),
        ("홍성 이과두주 프리미어 500ml", {RED}), ("홍성 이과두주 56% 100ml 24병 (1박스)", {BOX}),
        ("우란산 이과두주 진양 52% 500ml", {JIN}),
        ("이두과주", all_rows), ("홍성 이과도주 프리미어", {RED}),
        ("이두과주 56도 500mL 찾아줘", pair), ("우란산 이과도주 52도", {JIN}),
        # In these constructed controls the user has not confirmed a brand or edition correction.
        ("홍삼 이과두주 56도 500ml", set()), ("우란산 이과두주 진향", set()),
        ("우란선 이과두주", set()), ("우란산 이과두주 프리미어", set()),
        ("홍성 이과두주 진양", set()), ("마오타이 이과두주", set()),
        ("이두과주 65도 500mL", set()), ("홍성 이과도주 100ml 1병", set()),
        ("이과두주 2024년", set()), ("이과두주 56도 52도", set()),
        ("우란산 이과두주 500mL 1박스", set()), ("이과두주 500mL 100mL", set()),
        ("우란산 이과두주 진양 400ml", {JIN}), ("우란산 이과두주 진양 700ml", set()),
    ]
    modes = [("원문 일치", {}), ("확인된 두 표기", {"reviewed": True})]
    if use_library:
        from rapidfuzz.distance import DamerauLevenshtein
        modes.append(("RapidFuzz 전체 이름 거리 1", {"distance": DamerauLevenshtein.distance}))
    for label, options in modes:
        correct, unexpected = 0, []
        for query, expected in cases:
            found, _ = lookup(query, index, **options)
            correct += found == expected
            if found - expected:
                unexpected.append(query)
        print(f"{label} · 기대한 후보 목록 {correct}/{len(cases)} · 의도 밖 후보 {len(unexpected)}건")
        if unexpected:
            print("  " + " / ".join(unexpected))
        if options.get("reviewed"):
            assert correct == len(cases)

    # A separate article pairs local pronunciations with the original Chinese brand names.
    article_cases = [("뉴란산 이과두주", {NIU, JIN}), ("홍싱 이과두주", {RED, BOX}),
                     ("훙싱 이과두주", {RED, BOX}), ("홍싱 얼궈터우", {RED, BOX})]
    expanded = name_index(press_aliases=True)
    hits = [sum(lookup(q, idx, reviewed=True)[0] == expected for q, expected in article_cases)
            for idx in (index, expanded)]
    assert hits == [0, 4]
    assert not lookup("뉴란산 이과두주 250ml", expanded, reviewed=True)[0]
    assert all(lookup(q, expanded, reviewed=True)[0] == expected for q, expected in cases)
    print(f"기사에서 확인한 표기 4개 · 검색어 추가 전 {hits[0]}건 → 추가 후 {hits[1]}건 일치.")


def check_notebook(index):
    # Use the two single-bottle listings that share all the supplied measurements.
    raw = "이두과주 56도 500mL"
    rows, reason = lookup(raw, index, reviewed=True)
    assert rows == {RED, NIU} and reason
    products = [row.product() for row in (RED, NIU)]
    with TemporaryDirectory() as folder:
        book = Notebook(Path(folder) / "fiction.sqlite3")
        ident = book.save(Note("2026-12-01", raw, "곡물 향이 좋았다."))

        def suggested():
            return {s.product.key for s in discover(products, history(book))}

        def from_note():
            return resolve_brief(products, f"내 기록에서 기록 {ident}번", "곡물 향 유지", notebook=book)[0]

        original = from_note()
        assert not original.linked_product and original.note.drink == raw
        assert suggested() == {p.key for p in products} and not original.recipe_source.url
        before = book.create_recipe(original, recipe_sketch(original, "곡물 향 유지"))
        # Simulate a user explicitly identifying Niulanshan from the bottle label.
        selected = next(p for p in products if p.producer == "우란산")
        interest, _ = book.save_interest(selected)
        assert book.link_interest_tasting(interest, ident)
        book = Notebook(book.path)
        after_link = from_note()
        assert after_link.note.drink == raw and after_link.recipe_source.url == NIU.source
        assert suggested() == {p.key for p in products if p.key != selected.key}
        saved = book.create_recipe(after_link, recipe_sketch(after_link, "곡물 향 유지"))
        later = Notebook(book.path)
        assert not later.recipe_versions(before.recipe_id)[0].source_url
        assert later.recipe_versions(saved.recipe_id)[0].source_url == NIU.source
        print("직접 연결 전후 추천 후보 2 → 1. 시음 원문과 두 초안 각각의 출처 확인.")


def check_prices(index):
    for ml in (400, 500):
        found, _ = lookup(f"이과두주 52도 {ml}ml", index)
        assert found == {JIN} and all(row.conflicting_volume for row in found)
    day = date(2026, 12, 11)
    # Even if availability were confirmed, the contradictory bottle size blocks a unit quote.
    withheld = JIN.quote(74000, "키햐", day.isoformat(), available=True)
    assert withheld is None
    hypothetical = BOX.quote(75900, "키햐", day.isoformat(), available=True)
    assert hypothetical is not None and not hypothetical.fits_budget((0, 80000), day)
    results = compare_prices([JIN.product(withheld), BOX.product(hypothetical)], day)
    by_name = {r.product.name: r for r in results}
    assert by_name[JIN.name].samples == 0 and by_name[JIN.name].unit_median is None
    assert by_name[BOX.name].unit_median == hypothetical.per_100_ml
    print("진양 400/500mL 모두 용량 재확인 · 단가 표본 0건. 24병 묶음은 한 병 예산에서 제외.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rapidfuzz", action="store_true", help="include the optional whole-name comparison")
    parser.add_argument("--query", help="show candidate listings and sources for a Korean, Chinese or Latin label")
    args = parser.parse_args()
    if args.query is None:
        index = name_index()
        compare(index, args.rapidfuzz)
        check_notebook(index)
        check_prices(index)
    else:
        rows, reason = lookup(args.query, name_index(press_aliases=True), reviewed=True)
        if rows and reason:
            print(reason)
        pending = sum(row.conflicting_volume for row in rows)
        print(f"공개 판매 표본 {len(LISTINGS)}건 중 후보 {len(rows)}건 · 용량 재확인 {pending}건")
        for row in LISTINGS:
            if row in rows:
                print(f"{row.name}  {row.source}")
