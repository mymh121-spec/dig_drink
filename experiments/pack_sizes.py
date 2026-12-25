"""판매 규격과 병입 목표를 대조한다. 상품명에서 사람이 골라낸 규격만 입력한다.

python -m experiments.pack_sizes
별도 환경에서 lark==1.2.2를 설치하면 --lark로 같은 사례를 검사할 수 있다.
"""
import argparse
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from fractions import Fraction
import re
import sqlite3
from statistics import median
from timeit import repeat
import unicodedata

from catalog import BottlePrice, load_catalog
from demo import demo_notebook
from notebook import Notebook, label_key
from price_comparison import compare_prices
from producer import recipe_sketch, resolve_brief


@dataclass(frozen=True)
class Pack:
    ml: int
    count: int
    kind: str = ""
    extra: str = ""

    @property
    def total(self):
        return self.ml * self.count


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def build(volume, count, kind="", extra=""):
    number, unit = re.fullmatch(r"([0-9.]+)\s*([cm]?l)", volume).groups()
    ml = Fraction(number) * {"ml": 1, "cl": 10, "l": 1000}[unit]
    if ml <= 0 or ml.denominator != 1 or not count.isdecimal() or int(count) <= 0:
        return None
    kind = {"can": "캔", "bottle": "병"}.get(kind, kind)
    return Pack(int(ml), int(count), kind, extra)


VOL = r"(?P<volume>[0-9]+(?:\.[0-9]+)?\s*[cm]?l)"
NUM = r"(?P<count>[0-9]+)"
KIND = r"(?P<kind>병|캔|can|bottle)"
MUL = r"\s*[*x×]\s*"
PATTERNS = [
    rf"{VOL}\s*(?:씩\s*)?{NUM}\s*{KIND}(?:\s*\(1박스\))?",
    rf"{VOL}\s*1박스\s*\({NUM}\s*{KIND}\)",
    rf"{VOL}{MUL}{NUM}(?:\s*{KIND})?",
    rf"{NUM}(?:\s*{KIND})?{MUL}{VOL}",
    rf"{NUM}{MUL}{KIND}\s*\({VOL}\)",
    rf"한 병에\s*{VOL}\s*씩\s*{NUM}\s*(?P<kind>병)",
]


def simple(text):
    specification, separator, extra = normalized(text).partition("+")
    if separator and not re.fullmatch(r"전용잔 [1-9][0-9]*개|free glass", extra.strip()):
        return None
    for pattern in PATTERNS:
        match = re.fullmatch(pattern, specification.strip())
        if match:
            return build(**match.groupdict(""), extra=extra.strip())


def lark_parser():
    from lark import Lark, UnexpectedInput

    parser = Lark(r"""
        start: pack ["+" GIFT]
        pack: VOLUME "씩"? COUNT KIND ["(1박스)"]
            | VOLUME BOX "(" COUNT KIND ")"
            | VOLUME MUL COUNT KIND?
            | COUNT KIND? MUL VOLUME
            | COUNT MUL KIND "(" VOLUME ")"
            | "한 병에" VOLUME "씩" COUNT BOTTLE
        VOLUME.2: /[0-9]+(?:\.[0-9]+)?\s*[cm]?l/
        BOX.3: "1박스"
        COUNT: /[0-9]+/
        KIND: "병" | "캔" | "can" | "bottle"
        BOTTLE: "병"
        GIFT: /전용잔 [1-9][0-9]*개/ | "free glass"
        MUL: "x" | "*" | "×"
        %ignore " "
    """, parser="lalr", maybe_placeholders=False)

    def parse(text):
        try:
            tree = parser.parse(normalized(text))
        except UnexpectedInput:
            return None
        parts = {t.type: str(t) for t in tree.children[0].children}
        return build(parts["VOLUME"], parts["COUNT"], parts.get("KIND", parts.get("BOTTLE", "")),
                     str(tree.children[1]) if len(tree.children) > 1 else "")
    return parse


# 공개 페이지의 규격만 옮겼다. 판매가와 재고는 가져오지 않는다. 출처는 ROADMAP.md 참조.
PUBLIC = {
    "500ml 24캔 (1박스)": Pack(500, 24, "캔"), "500ml * 24": Pack(500, 24),
    "330ml 1박스(24캔)": Pack(330, 24, "캔"), "330ml*24": Pack(330, 24),
    "375ml*2": Pack(375, 2), "375ml 2병": Pack(375, 2, "병"), "375ㅢ*2": None,
    "375ml 2병 + 전용잔 2개": Pack(375, 2, "병", "전용잔 2개"),
    "12 x Can (330ml)": Pack(330, 12, "캔"),
    "36 x can (330ml) + Free Glass": Pack(330, 36, "캔", "free glass"),
}
EXAMPLES = {
    "한 병에 330mL씩 12병": Pack(330, 12, "병"), "33 cL × 12병": Pack(330, 12, "병"),
    "12병 x 330㎖": Pack(330, 12, "병"), "330mL씩 12병": Pack(330, 12, "병"),
    "0.5L 2병": Pack(500, 2, "병"), "280mL씩 2병": Pack(280, 2, "병"),
    "2 × 0.375L": Pack(375, 2), "6 x bottle (75cl)": Pack(750, 6, "병"),
    **dict.fromkeys(("330ml", "0mL 2병", "330ml 0캔", "330ml 1.5병", "2병 × 0.3335L",
                    "330mL씩 12~24병", "330mL + 500mL", "330ml 2병 + 500ml 1병", "2박스(24캔)",
                    "330ml 2박스(24캔)", "2+1", "12 fl oz x 4", "330ml 12병 +", "3 30mL 2병")),
}


def checked(parse, *fragments):
    """동일 옵션의 이름·용량·구성 중 하나라도 읽히지 않거나 다르면 확인을 보류한다."""
    packs = [parse(fragment) for fragment in fragments]
    if not packs or None in packs or len({(p.ml, p.count) for p in packs}) != 1:
        return None
    kinds = {p.kind for p in packs if p.kind}
    extras = {p.extra for p in packs if p.extra}
    if len(kinds) > 1 or len(extras) > 1:
        return None
    return replace(packs[0], kind=next(iter(kinds), ""), extra=next(iter(extras), ""))


def labels(parse, timing):
    for examples in (PUBLIC, EXAMPLES):
        for text, expected in examples.items():
            actual = parse(text)
            assert actual == expected, (text, actual, expected)
    assert checked(parse, "375ml 2병", "375ㅢ*2") is None
    assert checked(parse, "330ml 12병", "330ml 24병") is None
    assert checked(parse, "330ml 12병", "330ml 12캔") is None
    assert checked(parse, "500ml 24캔 (1박스)", "500ml * 24") == Pack(500, 24, "캔")
    name = "정규식" if parse is simple else "Lark"
    print(name, "· 공개 표기", len(PUBLIC), "· 가상 표기", len(EXAMPLES), "· 교차 확인 4건 일치")
    if timing:
        inputs = [*PUBLIC, *EXAMPLES]
        times = repeat(lambda: [parse(x) for x in inputs], repeat=7, number=100)
        print(name, f"· 표기 {len(inputs)}건 처리 중앙값 {median(times) * 1000 / 100:.3f}ms")


def store_options(path, product, observations):
    # 실험에서는 같은 날 같은 매장 내 옵션별 정정만 재현한다.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE observations (
            product TEXT, shop TEXT, ml INTEGER, count INTEGER, edition TEXT, day TEXT,
            kind TEXT, extra TEXT, krw INTEGER, url TEXT,
            PRIMARY KEY(product, shop, ml, count, edition, day, kind, extra))""")
        for pack, quote in observations:
            assert pack.kind and (pack.ml, pack.count) == (quote.ml, quote.bottles)
            db.execute("""INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT DO UPDATE SET krw=excluded.krw, url=excluded.url""",
                       (product.key, label_key(quote.shop), quote.ml, quote.bottles, quote.edition,
                        quote.checked_on, pack.kind, pack.extra, quote.krw, quote.url))
    with closing(sqlite3.connect(path)) as db:
        return db.execute("""SELECT kind, extra, krw, url FROM observations
                             WHERE product=? ORDER BY kind, extra""", (product.key,)).fetchall()


def price_trial(book, product):
    plain = simple("375ml 2병")
    gift = checked(simple, "375ml*2", "375ml 2병 + 전용잔 2개")
    assert plain.total == gift.total == 750 and gift.extra
    base = BottlePrice(30000, plain.ml, "가상 매장", "https://example.invalid/plain",
                       date.today().isoformat(), True, bottles=plain.count, edition="배치 1")
    special = replace(base, krw=39000, url="https://example.invalid/gift")
    assert base.per_100_ml == 4000 and not base.fits_budget((0, 40000), date.today())
    book.save_bottle_price(product, base)
    book.save_bottle_price(product, special)
    current, = Notebook(book.path).catalog_with_prices([product])
    print("같은 날 일반·잔 포함 세트 저장 후 남은 가상 판매가", [q.krw for q in current.observed_prices])

    revised = replace(base, krw=31500)
    rows = store_options(book.path.parent / "options.db", product,
                         [(plain, base), (gift, special), (plain, revised)])
    assert rows == [("병", "", 31500, revised.url), ("병", "전용잔 2개", 39000, special.url)]
    # 저장 전부터 구분해야 한다. 두 옵션을 다시 한 제품으로 합쳐 비교하지 않는다.
    for _, extra, amount, url in rows:
        q = replace(base, krw=amount, url=url)
        row, = compare_prices([replace(product, price=q)], date.today())
        assert row.unit_median == (5200 if extra else 4200)
        print(extra or "일반", "· 가상 100mL당", row.unit_median, "원")


def as_totals(text, parse):
    """단위를 먼저 지정한 요청에서 명시한 항목별로만 환산한다."""
    def role_value(match):
        role, value = match.groups()
        if re.fullmatch(VOL, normalized(value)):
            return match[0]
        pack = parse(value)
        if not pack or pack.extra:
            raise ValueError(f"{role}의 한 병 용량과 개수를 확인해 주세요.")
        return f"{role} {pack.total}mL"

    # 실험의 범위는 쉼표, 마침표와 '이번', 또는 문장 끝으로 구분한 세 항목이다.
    return re.sub(r"(기주|완성량|병입량)\s+(.+?)(?=,|\.\s*이번|$)", role_value, text)


def producer_trial(book, catalog, parse):
    def sketch(goal):
        ref, parsed = resolve_brief(catalog, "십스미스 슬로 진처럼 " + goal + " 단맛을 줄여줘", "")
        return ref, recipe_sketch(ref, parsed)

    previous = "지난번 기주 700mL, 병입량 560mL. 이번 완성량 "
    request = previous + "330mL씩 12병"
    _, raw = sketch(request)
    ref, fixed = sketch(as_totals(request, parse))
    assert raw.plan == fixed.plan
    print("목표 완성량 · 앱과 총량 직접 입력", [s for draft in (raw, fixed) for s in draft.plan.splitlines()
                         if s.startswith("목표 완성량")])
    assert "목표 완성량   3960mL" in fixed.plan and "진 약 4950mL" in fixed.plan
    form = "지난번 기주 700mL, 병입량 280mL씩 2병. 이번 완성량 400mL"
    _, old = sketch(form)
    _, new = sketch(as_totals(form, parse))
    assert old.plan == new.plan and "진 약 500mL" in new.plan
    print("이전 병입량 · 앱과 총량 직접 입력", [[s.split(" 기준")[0] for s in d.plan.splitlines()
                            if s.startswith("담금에 쓸")] for d in (old, new)])
    _, base = sketch(as_totals("기주 0.5L 2병", parse))
    assert "진 1000mL" in base.plan
    for unknown in ("완성량 330mL씩 12~24병", "기주 330ml 2병 + 500ml 1병", "병입량 375ㅢ*2"):
        try:
            as_totals(unknown, parse)
        except ValueError:
            continue
        raise AssertionError(unknown)
    item = book.create_recipe(ref, raw)
    saved, = Notebook(book.path).recipe_versions(item.recipe_id)
    assert "330mL씩 12병" in saved.draft.goal and "3960mL" in saved.draft.plan
    # 완성량과 양조 배치량은 다를 수 있다. 사고 싶은 병 수만으로 원료를 환산하지 않는다.
    ale, goal = resolve_brief(catalog, "시에라 네바다 페일 에일처럼 한 병에 330mL씩 12병, 감귤 향을 더해줘", "")
    assert "요청한 배치 용량" not in recipe_sketch(ale, goal).plan
    assert "요청한 배치 용량   5L" in recipe_sketch(ale, "5L 배치로 " + goal).plan


def run(use_lark, timing):
    parsers = [simple, lark_parser()] if use_lark else [simple]
    catalog = load_catalog()
    with demo_notebook() as book:
        product = next(p for p in catalog if p.catalog_id == "solsongju-13")
        price_trial(book, replace(product, price=None, other_prices=(), catalog_id="fictional-pack"))
        for parse in parsers:
            labels(parse, timing)
            producer_trial(book, catalog, parse)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lark", action="store_true")
    parser.add_argument("--timing", action="store_true")
    args = parser.parse_args()
    run(args.lark, args.timing)
