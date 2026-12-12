"""온타리오 맥주 분류의 이름 충돌과 가상 원화 표본의 제품별 중앙값을 따로 확인한다.

python -m experiments.brewer_prices
python -m experiments.brewer_prices --csv 경로.csv --duckdb
두 번째 명령은 ROADMAP.md의 공개 파일과 별도 환경에 설치한 duckdb==1.4.2를 사용한다.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction
import csv
import hashlib
from pathlib import Path
from statistics import median
from unittest.mock import Mock

from app import CatalogDialog
from catalog import BottlePrice, Product, review_edition_relation
from price_comparison import compare_prices


SHA256 = "ab06adbfd5f51bc81188cba30a9a141bca6aee22d5053ecae894a64446548257"
TYPES = {"beer manufacturer", "microbrewer"}
TODAY = date(2026, 12, 12)


def key(text):
    return " ".join(text.lower().split())


def inspect_csv(path, db):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        headers = next(reader)
        if [x.split(" (")[0] for x in headers] != [
                "Manufacturer Type", "Manufacturer Name", "Manufacturer's Brand"]:
            raise ValueError("온타리오 맥주 목록의 열 이름과 순서를 확인해 주세요.")
        records = [tuple(row) for row in reader]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    brands = defaultdict(set)
    counts = Counter()
    for category, maker, name in records:
        category, maker, name = key(category), key(maker), key(name)
        if category not in TYPES:
            counts["유형 재확인"] += 1
        elif not name or not maker:
            counts["이름 누락"] += 1
        else:
            brands[name].add((category, maker))
            counts[category] += 1
    ambiguous = {name for name, producers in brands.items() if len(producers) > 1}
    different = {name for name in ambiguous if len({k for k, _ in brands[name]}) > 1}
    print("온타리오 CSV", digest, len(records), dict(counts))
    print("브랜드명", len(brands), "· 복수 생산자", len(ambiguous), "· 분류도 다름", sorted(different))
    if digest == SHA256:
        assert counts == {"microbrewer": 1238, "beer manufacturer": 155, "이름 누락": 187, "유형 재확인": 2}
        assert (len(brands), len(ambiguous), different) == (1348, 25, {"lager", "pilsner"})
        assert brands["storyteller lager"] == {("microbrewer", "storyteller beverages inc.")}
        assert brands["moosehead lager"] == {("beer manufacturer", "moosehead breweries limited")}
    else:
        print("공개 파일이 달라졌습니다. 아래 검산은 새 파일 기준이며 기존 제품 연결은 재확인이 필요합니다.")
    if db is None:
        return
    db.execute("""CREATE TABLE raw AS SELECT * FROM read_csv(?, header=true, all_varchar=true,
                   delim=',', nullstr='(null)')""", [str(path.resolve())])
    assert Counter(db.execute("SELECT * FROM raw").fetchall()) == Counter(records)
    sql = r"""WITH norm AS (
                   SELECT lower(trim(regexp_replace(t, '\s+', ' ', 'g'))) AS kind,
                          lower(trim(regexp_replace(m, '\s+', ' ', 'g'))) AS maker,
                          lower(trim(regexp_replace(b, '\s+', ' ', 'g'))) AS brand
                   FROM raw AS src(t,m,b)
               )
               SELECT brand, count(DISTINCT (kind,maker)), count(DISTINCT kind)
               FROM norm WHERE kind IN ('beer manufacturer','microbrewer') AND maker<>'' AND brand<>''
               GROUP BY brand"""
    actual = {name: (n, kinds) for name, n, kinds in db.execute(sql).fetchall()}
    assert actual == {name: (len(values), len({k for k, _ in values})) for name, values in brands.items()}
    print("DuckDB와 전체 원본 행 및 브랜드별 생산자·유형 수 일치")


def examples():
    # 세금 분류와 별개인 가상 표본이다. 같은 시장·통화·스타일·도수·일반가·배송비 제외 조건으로 고정한다.
    products = []
    tiers = {}
    for tier, amounts in (("대량", (1500, 2000, 2500, 3000, 3500)), ("소규모", (2000, 2500, 3000, 3500, 4000))):
        for index, value in enumerate(amounts):
            code = f"{tier}-{index}"
            label = f"가상 라거 {code}"
            brand = Product(code, label, f"가상 양조장 {code}", "한국", "맥주", "시연", (),
                            "https://example.invalid/product", TODAY.isoformat(), catalog_id=code)
            tiers[brand.key] = tier
            offsets = (-200, -100, 0, 0, 0, 0, 0, 100, 200) if tier == "소규모" and index == 0 else (0,)
            rows = [BottlePrice(value + offset, 500, f"가상 매장 {i}", f"https://example.invalid/{i}",
                                TODAY.isoformat(), True, edition="배치 1") for i, offset in enumerate(offsets)]
            # 과거 가격, 품절, 확인 기간이 지난 곳, 묶음, 다른 규격, 다른 판, 판 미상.
            yesterday = (TODAY - timedelta(days=1)).isoformat()
            expired = (TODAY - timedelta(days=31)).isoformat()
            rows.extend([replace(rows[0], checked_on=yesterday, krw=999),
                         replace(rows[0], shop="품절", available=False, krw=800),
                         replace(rows[0], shop="이전", checked_on=expired, krw=700),
                         replace(rows[0], bottles=6, krw=6000), replace(rows[0], ml=330, krw=500),
                         replace(rows[0], edition="배치 2", krw=600), replace(rows[0], edition="", krw=500)])
            products.append(replace(brand, price=rows[0], other_prices=tuple(rows[1:])))
    return products, tiers


def eligible(products):
    # 이 실험은 가격을 보기 전에 각 제품의 대상 출시판과 500mL 한 캔을 정했다.
    result = {}
    for row in compare_prices(products, TODAY):
        if not row.samples or review_edition_relation(row.product, "배치 1", row.edition) != "표기 동일":
            continue
        if (row.quotes[0].ml, row.quotes[0].bottles) != (500, 1):
            continue
        if row.product.key in result:
            raise ValueError("제품당 한 규격과 한 출시판을 지정해 주세요.")
        result[row.product.key] = row
    return result


def gap(values, tiers):
    groups = {t: [v for k, v in values.items() if tiers[k] == t] for t in ("대량", "소규모")}
    if min(map(len, groups.values())) < 5:
        return None
    return (median(groups["소규모"]) / median(groups["대량"]) - 1) * 100


def sql_prices(db, products, tiers):
    db.execute("""CREATE TABLE offers (tier VARCHAR, sku VARCHAR, shop VARCHAR, edition VARCHAR,
                 ml INT, units INT, observed DATE, available BOOLEAN, krw INT)""")
    db.executemany("INSERT INTO offers VALUES (?,?,?,?,?,?,?,?,?)", [
        (tiers[p.key], p.key, q.shop, q.edition, q.ml, q.bottles, q.checked_on, q.available, q.krw)
        for p in products for q in p.observed_prices])
    medians = db.execute("""
        WITH ranked AS (
            SELECT *, rank() OVER (PARTITION BY sku, shop ORDER BY observed DESC) AS pos
            FROM offers WHERE observed <= ? AND edition='배치 1' AND ml=500 AND units=1
        ), stores AS (
            SELECT tier, sku, shop, min(krw) AS price FROM ranked
            WHERE pos=1 AND observed>=? GROUP BY tier, sku, shop
            HAVING bool_and(available) AND min(krw)=max(krw)
        ), products AS (
            SELECT tier, sku, median(price) AS per_can, count(*) AS n
            FROM stores GROUP BY tier, sku
        )
        SELECT tier, sku, n, per_can / 5, median(per_can) OVER (PARTITION BY tier) / 5 FROM products
    """, [TODAY, TODAY - timedelta(days=30)]).fetchall()
    return {sku: (tier, n, Fraction(amount), Fraction(group)) for tier, sku, n, amount, group in medians}


def trial(db):
    d = object.__new__(CatalogDialog)
    d.reply = Mock()
    d.compare_offer_prices("소규모 맥주와 대량 생산 맥주")
    assert "표본" in d.reply.set.call_args.args[0]
    products, tiers = examples()
    rows = eligible(products)
    naive = defaultdict(list)
    for sku, row in rows.items():
        naive[tiers[sku]].extend(q.per_100_ml for q in row.quotes
                                 if q.comparable(TODAY) and key(q.shop) not in row.conflicts)
    weighted = (median(naive["소규모"]) / median(naive["대량"]) - 1) * 100
    values = {sku: row.unit_median for sku, row in rows.items()}
    assert [len(naive[t]) for t in ("대량", "소규모")] == [5, 13]
    assert len(values) == 10 and weighted == -20 and gap(values, tiers) == 20
    assert values[products[5].key] == 400 and min(naive["소규모"]) == 360
    assert gap({k: v for k, v in values.items() if k != products[-1].key}, tiers) is None
    assert values == {k: r.unit_median for k, r in eligible(list(reversed(products))).items()}
    print("가상 500mL 라거 · 매장별 가격을 바로 합친 차이율", weighted, "% · 제품별 집계", gap(values, tiers), "%")
    for group in ("대량", "소규모"):
        matches = [v for k, v in values.items() if tiers[k] == group]
        print(group, len(matches), "개 제품", len(naive[group]), "건 · 100mL 중앙값", median(matches), "원")
    # 출시판을 모르는 다섯 매장은 서로 다른 제품 다섯 개가 아니다.
    base = products[0]
    same = tuple(replace(base.price, shop=f"가상 {i}", edition="") for i in range(5))
    one = replace(base, price=same[0], other_prices=same[1:])
    assert len(compare_prices([one], TODAY)) == 5 and not eligible([one])
    if db is not None:
        sql = sql_prices(db, products, tiers)
        assert sql == {sku: (tiers[sku], row.samples, row.unit_median, 500 if tiers[sku] == "대량" else 600)
                       for sku, row in rows.items()}
        print("DuckDB 독립 집계 일치 · 규격·출시판 필터, 매장 수, 제품 수, 중앙값")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--duckdb", action="store_true")
    args = parser.parse_args()
    db = None
    if args.duckdb:
        import duckdb
        db = duckdb.connect(":memory:")
    try:
        if args.csv:
            inspect_csv(args.csv, db)
        trial(db)
    finally:
        if db is not None:
            db.close()
