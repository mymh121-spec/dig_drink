"""Look up public bottle specifications without combining details across markets.

python -m experiments.market_specs [--arrow] [--query "40도 이하 700mL 진 한 병 찾아줘"]
"""

import argparse
from contextlib import closing
import csv
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from io import StringIO
from itertools import product
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from catalog import BottlePrice, Product, load_catalog
from discovery import Tasting, discover, in_budget
from drink_request import recommend
from experiments.pack_sizes import build, normalized
from notebook import Note, Notebook
from producer import recipe_sketch


UK = "https://shop.bombaysapphire.com/products/bombay-sapphire"
KR = "https://dailyshot.co/m/item/2982"
VA = ("https://www.abc.virginia.gov/library/products/pdfs/quarterly-price-list-april--june-2026.pdf"
      "?hash=08EE10DF4C381B09C2B3B4A4B59699E6&rev=a92a1ad6c6b744f7a7b95e29c44ad8f7#page=30")
GIN = Product("Bombay Sapphire", "봄베이 사파이어", "Bombay Sapphire", "영국", "진",
              "규격 대조용 표본", (), UK, "2026-12-12", catalog_id="demo-bombay-sapphire")


def abv(raw, market):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(%|도|proof)", normalized(raw))
    if not match:
        return None
    value = Decimal(match[1])
    if match[2] == "proof":
        if market != "미국 버지니아":
            return None
        value /= 2
    return value if 0 <= value <= 100 else None


@dataclass(frozen=True)
class Spec:
    market: str
    code: str
    size: str
    strength: str
    url: str

    @property
    def ml(self):
        return build(normalized(self.size), "1").ml

    @property
    def percent(self):
        return abv(self.strength, self.market)

    @property
    def label(self):
        return f"{self.market} 판매 · {self.ml}mL · {self.percent}% · {self.code}"


# Hand-checked public rows, not a live inventory. Codes belong to each source, not GTINs.
ROWS = (
    Spec("영국", "bombay-sapphire", "70cl", "40%", UK),
    Spec("한국", "2982", "750ml", "47%", KR),
    *(Spec("미국 버지니아", code, size, "94 proof", VA) for code, size in (
        ("028238", "1.75L"), ("028236", "750ml"), ("028231", "50ml"),
        ("028233", "1L"), ("028253", "50ml"), ("028235", "375ml"),
    )),
)


def lookup(text):
    """One family, one bottle, explicit market only. None means an unresolved request."""
    text = normalized(text)
    markets = {"영국 판매": "영국", "국내 판매": "한국", "한국 판매": "한국", "미국 버지니아 판매": "미국 버지니아"}
    market = None
    for phrase, place in markets.items():
        if phrase in text:
            market = place
            text = text.replace(phrase, " ", 1)
            break
    size = re.search(r"[0-9]+(?:\.[0-9]+)?\s*[cm]?l", text)
    limit = re.search(r"(?:도수\s*)?([0-9]+(?:\.[0-9]+)?\s*(?:%|도|proof))\s*(이하|미만|이상|초과)?", text)
    ml = strength = None
    if size:
        pack = build(size[0], "1")
        if not pack:
            return None
        ml = pack.ml
        text = text.replace(size[0], " ", 1)
    if limit:
        strength = abv(limit[1], market)
        if strength is None:
            return None
        text = text.replace(limit[0], " ", 1)
    if not re.search(r"봄베이\s*사파이어|bombay\s*sapphire|진", text):
        return None
    text = re.sub(r"(?:한|1)\s*병", "", text, count=1)
    tail = re.sub(r"봄베이\s*사파이어|bombay\s*sapphire|진|찾아줘|보여줘", "", text)
    if tail.strip() or not (size or limit or market):
        return None

    def fits(row):
        if (market and row.market != market) or (ml is not None and row.ml != ml):
            return False
        if strength is None:
            return True
        if row.percent is None:
            return False
        return {"이하": row.percent <= strength, "미만": row.percent < strength,
                "이상": row.percent >= strength, "초과": row.percent > strength,
                None: row.percent == strength}[limit[2]]

    return [r for r in ROWS if fits(r)]


def check_scope():
    assert all(r.percent is not None for r in ROWS)
    observed = {(r.market, r.ml, r.percent) for r in ROWS}
    independent = set(product(*(set(field) for field in zip(*observed))))
    assert len(observed) == 7 and len(independent) == 36
    print(f"공개 표기 {len(ROWS)}행 · 시장·용량·도수 {len(observed)}조합 · 따로 섞으면 미확인 {len(independent-observed)}조합")
    cases = {
        "40도 이하 700mL 진 한 병 찾아줘": {"bombay-sapphire"},
        "도수 40도 이하 진": {"bombay-sapphire"},
        "진 700mL": {"bombay-sapphire"},
        "40도 미만 70cL 봄베이 사파이어": set(),
        "40도 이하 750ml 봄베이 사파이어": set(),
        "40도 초과 700ml 봄베이 사파이어": set(),
        "국내 판매 진 700mL": set(),
        "국내 판매 봄베이 사파이어 0.75L 47도": {"2982"},
        "영국 판매 40% 진 0.7L": {"bombay-sapphire"},
        "봄베이 사파이어 750mL 47도 이상": {"2982", "028236"},
        "미국 버지니아 판매 Bombay Sapphire 94 proof 50mL": {"028231", "028253"},
        "미국 버지니아 판매 1.75L 진 47도": {"028238"},
        "진 1L 47.1도 미만": {"028233"},
        "봄베이 사파이어 375mL 46.9도 초과": {"028235"},
        "영국 진 700ml": None, "진 94 proof": None, "영국 판매 94 proof 진": None,
        "진 750ml 2병": None, "봄베이 사파이어 40도 47도": None, "진 120%": None,
        "진 700ml 750ml": None, "봄베이 사파이어 2025 700ml": None,
        "진 700ml 한 병 1병": None, "진 1,750ml": None,
    }
    for phrase, expected in cases.items():
        result = lookup(phrase)
        assert (None if result is None else {r.code for r in result}) == expected, phrase
    print(f"규격 검색 {len(cases)}건 확인 · 현재 카탈로그에서 일반 도수·용량 검색")
    for phrase in ("도수 40도 이하 진", "진 700mL", "40도 이하 700mL 진 한 병 찾아줘"):
        result = recommend(load_catalog(), phrase)
        print(phrase, len(result.products), result.message[:42])


@dataclass(frozen=True)
class CodedPrice(BottlePrice):
    market: str = ""
    code: str = ""

    @property
    def offer_key(self):
        return (*super().offer_key, self.market, self.code)


def coded_offers(path, family, rows, offers):
    """Small SQLite control for one source, single bottles and no edition."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE quotes (
            family TEXT, market TEXT, shop TEXT, code TEXT, day TEXT,
            price INTEGER, ml INTEGER, url TEXT, available INTEGER,
            PRIMARY KEY (family, market, shop, code, day))""")
        for row in (*rows, rows[0]):  # re-import one of the same observations
            offer = offers[row.code]
            db.execute("""INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT DO UPDATE SET price=excluded.price, ml=excluded.ml,
                    url=excluded.url, available=excluded.available""",
                (family.key, row.market, offer.shop, row.code, offer.checked_on,
                 offer.krw, row.ml, offer.url, offer.available))
    with closing(sqlite3.connect(path)) as db:
        return [CodedPrice(krw, ml, shop, url, day, bool(stock), market=market, code=code)
                for krw, ml, shop, url, day, stock, market, code in db.execute(
                    "SELECT price, ml, shop, url, day, available, market, code FROM quotes WHERE family=?",
                    (family.key,))]


def check_storage(folder):
    # Neither the KRW prices nor these shops or stock states are from Virginia.
    offers = {
        "028231": BottlePrice(5000, 50, "가상 매장", "https://example.invalid/028231", date.today().isoformat(), True),
        "028253": BottlePrice(5100, 50, "가상 매장", "https://example.invalid/028253", date.today().isoformat(), False),
    }
    specimens = lookup("미국 버지니아 판매 50ml 진")
    family = replace(GIN, flavor_tags=("시연향",))
    tried = Tasting(Note("2026-07-01", "가상 시음", "시연"), "시연", family.key,
                    feedback=[("시연향", "느꼈음", "좋았음")])
    results = []
    for i, order in enumerate((specimens, specimens[::-1])):
        book = Notebook(folder / f"demo-{i}.sqlite3")
        for row in order:
            book.save_bottle_price(GIN, offers[row.code])
        stored, = book.catalog_with_prices([GIN])
        results.append((len(stored.observed_prices), stored.price.krw, in_budget(stored, (0, 6000), date.today())))
        # A variant key is used here only to test storage isolation. Keep the common family for tastings.
        variants = [replace(family, catalog_id=f"{family.catalog_id}:VA-ABC:{row.code}") for row in order]
        for item, row in zip(variants, order):
            book.save_bottle_price(item, offers[row.code])
        restored = Notebook(book.path).catalog_with_prices(variants)
        assert {p.price for p in restored} == set(offers.values())
        assert [p.price for p in restored if in_budget(p, (0, 6000), date.today())] == [offers["028231"]]
        assert len(discover(restored, [tried])) == 2
        coded = coded_offers(folder / f"coded-{i}.sqlite3", family, order, offers)
        assert len(coded) == 2
        for quotes in (coded, coded[::-1]):
            combined = family.with_prices(quotes, date.today(), (0, 6000))
            assert {q.code for q in combined.observed_prices} == set(offers)
            assert combined.price.code == "028231" and in_budget(combined, (0, 6000), date.today())
            assert not discover([combined], [tried])
    print("가상 두 코드의 저장 순서를 바꾼 결과 (행 수, 원, 예산 충족)", results)
    print("공통 제품에 연결한 가상 시음 1건 · 코드별 제품 분리 시 재추천 2건 · 가격만 분리 시 0건")
    row, = lookup("영국 판매 700ml 봄베이 사파이어")
    selected = replace(GIN, evidence=f"{row.label} · 원문 {row.size} {row.strength}", url=row.url)
    saved = book.create_recipe(selected, recipe_sketch(selected, "감귤 향을 유지해줘"))
    version, = Notebook(book.path).recipe_versions(saved.recipe_id)
    assert version.product_key == GIN.key and version.source_kind == "제품 설명"
    assert version.source_url == UK and row.label in version.source_summary
    assert "47%" not in version.source_summary and version.draft.goal == "감귤 향을 유지해줘"


def arrow_check(folder):
    import pyarrow as pa
    import pyarrow.csv as csv_reader
    import pyarrow.parquet as parquet

    # Simulate a CSV export from the manually checked rows, preserving the source identifiers.
    def export(rows):
        buffer = StringIO()
        writer = csv.writer(buffer)
        writer.writerow(("market", "code", "ml", "abv"))
        writer.writerows((r.market, r.code, r.ml, r.percent) for r in rows)
        return pa.py_buffer(buffer.getvalue().encode())

    mixed = csv_reader.read_csv(export(ROWS))
    assert mixed["code"].to_pylist() == [r.code for r in ROWS]
    data = export(r for r in ROWS if r.url == VA)
    inferred = csv_reader.read_csv(data)
    original = [r.code for r in ROWS if r.url == VA]
    exact = sum(a == str(b) for a, b in zip(original, inferred["code"].to_pylist()))
    options = csv_reader.ConvertOptions(column_types={"code": pa.string(), "ml": pa.int32(),
                                                       "abv": pa.decimal128(5, 2)})
    table = csv_reader.read_csv(data, convert_options=options)
    path = folder / "public.parquet"
    parquet.write_table(table, path)
    reopened = parquet.read_table(path)
    assert reopened.equals(table) and reopened["code"].to_pylist() == original
    assert [(r["ml"], r["abv"]) for r in reopened.to_pylist()] == [
        (row.ml, row.percent) for row in ROWS if row.url == VA]
    print(f"PyArrow {pa.__version__} · 코드 자동 추론 혼합 8/8, 미국만 {exact}/6 · 문자열 지정 후 Parquet 재조회 6/6")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arrow", action="store_true", help="also check PyArrow CSV and Parquet round trip")
    parser.add_argument("--query", help="search only this eight-row public sample")
    args = parser.parse_args()
    if args.query:
        found = lookup(args.query)
        if found is None:
            print("판매 시장·도수 단위·한 병 용량을 확인하세요.")
        elif not found:
            print("공개 표본에 이 조합이 없습니다.")
        else:
            for spec in found:
                print(GIN.korean_name, spec.label, spec.url)
    else:
        check_scope()
        with TemporaryDirectory() as temp:
            check_storage(Path(temp))
            if args.arrow:
                arrow_check(Path(temp))
