"""Compare one-bottle budget evidence using synthetic observations, without opening a notebook."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta

from catalog import BottlePrice, Product, price_edition_key
from discovery import in_budget
from notebook import label_key
from price_comparison import compare_prices


TODAY = date(2026, 12, 11)
PRODUCT = Product("Sample", "가상 위스키", "가상 생산자", "한국", "위스키", "", (),
                  "https://example.invalid/product", TODAY.isoformat(), catalog_id="budget-trial")


def offer(edition="배치 2", *, days=0, krw=39000, ml=700, bottles=1, shop="가상 A", available=True):
    return BottlePrice(krw, ml, shop, "https://example.invalid/offer", (TODAY - timedelta(days=days)).isoformat(),
                       available, bottles=bottles, edition=edition)


def cases():
    yesterday = offer(days=1)
    sold = offer("Batch 2", available=False)
    current = offer("Batch 2", krw=47000)
    limit = (0, 50000)
    return [
        ("표기가 바뀐 뒤 품절", [yesterday, sold], limit, None),
        ("표기가 바뀐 뒤 예산 초과", [yesterday, replace(current, krw=61000)], limit, None),
        ("표기가 바뀐 뒤 예산 내 인상", [yesterday, current], limit, 47000),
        ("최신 재입고", [replace(yesterday, available=False), current], limit, 47000),
        ("같은 날 재고 상충", [offer(), sold], limit, None),
        ("같은 날 가격 상충", [offer(), current], limit, None),
        ("같은 날 일치한 두 표기", [offer(), offer("Batch 2")], limit, 39000),
        ("상충한 매장 외에 다른 매장", [offer(), sold, offer(shop="가상 B", krw=48000)], limit, 48000),
        ("품절된 700mL 외에 375mL", [yesterday, sold, offer(ml=375, krw=28000)], limit, 28000),
        ("품절된 한 병 외에 두 병 묶음", [yesterday, sold, offer(bottles=2, krw=43000)], limit, None),
        ("배치 2와 배치 20", [yesterday, replace(sold, edition="Batch 20")], limit, 39000),
        ("배치 02와 배치 2", [replace(yesterday, edition="Batch 02"), sold], limit, 39000),
        ("배치만 쓴 판과 캐스크까지 쓴 판", [yesterday, replace(sold, edition="Batch 2 / Cask 1")], limit, 39000),
        ("출시판을 모르는 다른 매장의 품절", [offer(""), offer("", shop="가상 B", available=False)], limit, 39000),
        ("30일 경계", [offer(days=30)], limit, 39000),
        ("31일 전 기록", [offer(days=31)], limit, None),
        ("미래 날짜 제외", [yesterday, replace(sold, checked_on=(TODAY + timedelta(days=1)).isoformat())], limit, 39000),
        ("예산 하한을 충족하는 다른 용량", [offer(ml=375), offer(krw=49000)], (45000, 50000), 49000),
    ]


def from_comparison(product, bounds):
    rows = compare_prices([product], TODAY)
    offers = [q for row in rows for q in row.quotes
              if label_key(q.shop) not in row.conflicts and q.fits_budget(bounds, TODAY)]
    if not offers:
        return None
    best = min(offers, key=lambda q: (q.krw, -date.fromisoformat(q.checked_on).toordinal(), q.offer_key))
    return best.krw, label_key(best.shop), best.ml, best.checked_on


def from_sqlite(product, bounds):
    # One isolated product per query. Store, single-bottle volume, pack and release identify a sale unit.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE offer(shop, ml, bottles, edition, day, krw, available)")
        db.executemany("INSERT INTO offer VALUES(?,?,?,?,?,?,?)", (
            (label_key(q.shop), q.ml, q.bottles, json.dumps(price_edition_key(product, q.edition)),
             q.checked_on, q.krw, int(q.available)) for q in product.observed_prices))
        query = """
            WITH ranked AS (
                SELECT *, RANK() OVER (PARTITION BY shop, ml, bottles, edition ORDER BY day DESC) AS recency
                FROM offer WHERE day <= ?
            ), consistent AS (
                SELECT MIN(krw) AS price, shop, ml, MAX(day) AS checked, edition
                FROM ranked WHERE recency = 1 AND bottles = 1 AND day >= ?
                GROUP BY shop, ml, bottles, edition
                HAVING MIN(available) = 1 AND MIN(krw) = MAX(krw)
            )
            SELECT price, shop, ml, checked FROM consistent WHERE price >= ? AND (? IS NULL OR price <= ?)
            ORDER BY price, checked DESC, shop, ml, edition LIMIT 1
        """
        lower, upper = bounds
        oldest = (TODAY - timedelta(days=30)).isoformat()
        return db.execute(query, (TODAY.isoformat(), oldest, lower, upper, upper)).fetchone()


def evidence_for(product, bounds):
    current = None
    if in_budget(product, bounds, TODAY):
        q = product.price
        current = q.krw, label_key(q.shop), q.ml, q.checked_on
    return current, from_comparison(product, bounds), from_sqlite(product, bounds)


def main():
    trials = cases()
    matches = [0, 0, 0]
    for label, quotes, bounds, expected in trials:
        # Check that the conflict decision doesn't depend on which alias arrives first.
        outcomes = []
        for ordered in (quotes, reversed(quotes)):
            product = PRODUCT.with_prices(ordered, TODAY, bounds)
            outcomes.append(evidence_for(product, bounds))
        assert outcomes[0] == outcomes[1], (label, outcomes)
        assert outcomes[0][1] == outcomes[0][2], (label, outcomes)
        prices = [row[0] if row else None for row in outcomes[0]]
        current, reused, sqlite = prices
        assert reused == sqlite == expected, (label, prices, expected)
        for i, actual in enumerate(prices):
            matches[i] += actual == expected
        if current != expected:
            print(f"{label} · 추천 {current} · 비교표/SQLite {reused}")
    print(f"{len(trials)}개 사례 · 현재 추천 {matches[0]} · 비교표 재사용 {matches[1]} · SQLite {matches[2]}")

    # The same numeric price can hide attribution to a sold-out shop.
    backup = offer(shop="가상 B", days=3)
    bounds = (0, 50000)
    product = PRODUCT.with_prices([offer(days=1), offer("Batch 2", available=False), backup], TODAY, bounds)
    current, reused, sqlite = evidence_for(product, bounds)
    assert reused == sqlite == (backup.krw, label_key(backup.shop), backup.ml, backup.checked_on)
    assert current[0] == reused[0]
    print(f"동일 금액의 판매처 확인 · 현재 추천 {current} · 비교표/SQLite {reused}")


if __name__ == "__main__":
    main()
