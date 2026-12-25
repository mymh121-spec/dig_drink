"""일반가·회원가·쿠폰가를 저장한 순서와 5만 원 추천을 가상 DB에서 재현한다.

python -m experiments.price_conditions [--rdf]
--rdf는 별도 환경의 RDFLib으로 아래 고정 JSON-LD만 읽는다. 판매처나 개인 DB에 접속하지 않는다.
"""

import argparse
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from itertools import permutations
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import BottlePrice
from discovery import in_budget
from experiments.repeat_evidence import BASE
from notebook import Note, Notebook
from price_comparison import compare_prices
from test_drink_conversation import DrinkConversationTests


BEER = replace(BASE, catalog_id="offer-demo", korean_name="가상 맥주", flavor_tags=("감귤",))
TODAY = date.today()
KST = timezone(timedelta(hours=9))
END = datetime.combine(TODAY, time(20), KST)
START = END - timedelta(hours=2)
SECOND = timedelta(seconds=1)
GOLD = "urn:demo:tier:gold"
SCHEMA = "https://schema.org/"


@dataclass(frozen=True)
class Price:
    shop: str
    code: str
    amount: int
    currency: str = "KRW"
    tier: str = ""
    coupon: str = ""
    start: datetime | None = None
    end: datetime | None = None
    price_type: str = ""

    def quote(self, split_shop=False):
        shop = "가상 " + self.shop
        if split_shop and self.code != "public":
            shop += " " + self.code
        url = f"https://example.invalid/{self.shop}/{self.code}"
        return BottlePrice(self.amount, 500, shop, url, TODAY.isoformat(), True, edition="배치 1")


PUBLIC = Price("A", "public", 55000)
MEMBER = Price("A", "member", 45000, tier=GOLD, start=START, end=END)
# 쿠폰 적용 예상액은 별도로 확인했다고 가정한다. 회원 등급이나 적립 포인트에서 추정하지 않는다.
COUPON = Price("A", "coupon", 43000, coupon="welcome", start=START, end=END)
BACKUP = Price("B", "public", 53000)
OLD = Price("A", "old", 62000, price_type=SCHEMA + "StrikethroughPrice")
FOREIGN = Price("C", "public", 40, currency="EUR")


def eligible(offers, when, tier="", coupons=()):
    """동일 제품·판·규격, 같은 시점의 관측. 명시적으로 확인한 조건에 한해 매장당 한 가격을 고른다."""
    best = {}
    for p in offers:
        if p.currency != "KRW" or p.price_type:
            continue
        if bool(p.tier) != (p.code == "member") or (p.tier and p.tier != tier):
            continue
        if bool(p.coupon) != (p.code == "coupon") or (p.coupon and p.coupon not in coupons):
            continue
        if p.code not in ("public", "member", "coupon"):
            continue
        if p.code != "public" and (not p.start or not p.end):
            continue
        if any(t and t.utcoffset() is None for t in (p.start, p.end)):
            continue
        if (p.start and when < p.start) or (p.end and when > p.end):
            continue
        if p.shop not in best or (p.amount, p.code) < (best[p.shop].amount, best[p.shop].code):
            best[p.shop] = p
    return tuple(best[s] for s in sorted(best))


def replay(path, offers, *, split_shop=False):
    """저장, 재열기, 실제 대화 추천과 가격표까지 실행한다."""
    book = Notebook(path)
    book.save(Note("2026-05-10", "가상 시음", "감귤 향이 좋았다."))
    for p in offers:
        book.save_bottle_price(BEER, p.quote(split_shop))
    case = DrinkConversationTests()
    case.setUp()
    dialog = case.dialog
    dialog.conversational, dialog.release_matches, dialog.open_at = True, {}, None
    dialog.notebook = Notebook(path)
    dialog.products = dialog.notebook.catalog_with_prices([BEER])
    dialog.submit_request("아직 안 마신 맥주 5만원 이하로 추천해줘")
    [row] = compare_prices(dialog.products, TODAY)
    assert len(dialog.matches) <= 1 and row.unit_median.denominator == 1
    hit = dialog.matches[0].price if dialog.matches else None
    if hit:
        assert hit in row.quotes and hit.krw <= 50000
    return (hit.krw if hit else None, row.samples, int(row.unit_median))


def compare_storage(root):
    current, renamed, filtered = Counter(), Counter(), Counter()
    for index, order in enumerate(permutations((PUBLIC, MEMBER, COUPON))):
        offers = (*order, BACKUP)
        current[replay(root / f"current-{index}.db", offers)] += 1
        renamed[replay(root / f"renamed-{index}.db", offers, split_shop=True)] += 1
        chosen = eligible(offers, END)
        assert chosen == (PUBLIC, BACKUP)
        filtered[replay(root / f"filtered-{index}.db", chosen)] += 1
    assert current == {(None, 2, 10800): 2, (45000, 2, 9800): 2, (43000, 2, 9600): 2}
    assert renamed == {(43000, 4, 9800): 6}
    assert filtered == {(None, 2, 10800): 6}
    print("입력 순서 6개 · (추천 한 병 가격, 매장 수, 100mL 중앙값)별 횟수")
    for label, counts in (("일반가로만 입력한 대조군", current), ("매장명에 조건 추가", renamed), ("일반가만 선별", filtered)):
        print(label, dict(counts))


def check_access(root):
    # 아래 '회원'은 가상 매장 A의 골드 회원, '쿠폰'은 welcome 적용 조건까지 확인한 경우다.
    cases = [
        (START, "", (), PUBLIC),
        (START, GOLD, (), MEMBER),
        (END, GOLD, (), MEMBER),
        (END, "urn:demo:tier:silver", (), PUBLIC),
        (END, "", ("welcome",), COUPON),
        (END, "", ("other",), PUBLIC),
        (END, GOLD, ("welcome",), COUPON),
        (START - SECOND, GOLD, ("welcome",), PUBLIC),
        (END + SECOND, GOLD, ("welcome",), PUBLIC),
    ]
    # 개인 적용가는 조건을 확인했을 때만 별도 결과로 시연한다. 공개 통계는 일반가로 고정한다.
    expected = {PUBLIC: (None, 2, 10800), MEMBER: (45000, 2, 9800), COUPON: (43000, 2, 9600)}
    sources = (PUBLIC, MEMBER, COUPON, OLD, FOREIGN, BACKUP)
    for i, (when, tier, coupons, want) in enumerate(cases):
        for order in permutations((PUBLIC, MEMBER, COUPON)):
            prices = (*order, OLD, FOREIGN, BACKUP)
            assert eligible(prices, when, tier, coupons) == (want, BACKUP)
            assert eligible(prices, when) == (PUBLIC, BACKUP)
        chosen = eligible(sources, when, tier, coupons)
        assert replay(root / f"access-{i}.db", chosen) == expected[want]
    missing = (replace(MEMBER, tier=""), replace(COUPON, end=None), replace(COUPON, coupon=""),
               replace(MEMBER, code="public"), replace(PUBLIC, code="unknown"), replace(COUPON, code="public"),
               replace(MEMBER, end=END.replace(tzinfo=None)), replace(PUBLIC, price_type=OLD.price_type), FOREIGN)
    for p in missing:
        assert not eligible((p,), END, GOLD, ("welcome",))
    print(f"자격·시각 {len(cases)}종 × 6순서 일치 · 정보 누락 및 집계 제외 {len(missing)}건 확인")


def check_expiry():
    """A의 일반가는 미확인이다. 각 갱신은 같은 판 두 매장의 전체 가격을 다시 확인했다고 가정한다."""
    limit = (0, 50000)

    def outcome(item):
        [row] = compare_prices([item], TODAY)
        hit = item.price.krw if in_budget(item, limit, TODAY) else None
        return hit, row.samples, row.unit_median

    corrected = replace(BACKUP, amount=49000)
    sequence = [
        ("쿠폰 유효", END, (COUPON, BACKUP), True, (43000, 2, 9600)),
        ("쿠폰 만료", END + SECOND, (COUPON, BACKUP), True, (None, 1, 10600)),
        ("B 가격 정정", END + 2 * SECOND, (COUPON, corrected), True, (49000, 1, 9800)),
        ("B 품절", END + 3 * SECOND, (COUPON, corrected), False, (None, 0, None)),
        ("A 일반가 확인", END + 4 * SECOND, (PUBLIC, COUPON, corrected), False, (None, 1, 11000)),
    ]
    previous = BEER
    differences = []
    for label, when, offers, b_in_stock, want in sequence:
        prices = [replace(p.quote(), available=p.shop != "B" or b_in_stock)
                  for p in eligible(offers, when, coupons=("welcome",))]
        previous = previous.with_prices(prices, TODAY, limit)
        rebuilt = BEER.with_prices(prices, TODAY, limit)
        actual = outcome(previous)
        assert outcome(rebuilt) == want
        if actual != want:
            differences.append(label)
            assert actual[0] == COUPON.amount
            print(label, "직전 제품에 병합", actual, "원본에서 다시 계산", want)
    assert differences == ["쿠폰 만료", "B 가격 정정", "B 품절"]


def document(alias, inline):
    """공개 형식에 맞춘 가상 JSON-LD. 실제 쿠폰 조건은 이 자료에 넣지 않는다."""
    context = {"@vocab": SCHEMA}
    if alias:
        context["tier"] = SCHEMA + "validForMemberTier"
    member = {
        "@id": "urn:demo:member", "@type": "UnitPriceSpecification", "price": "45000",
        "priceCurrency": "KRW", "tier" if alias else "validForMemberTier": {"@id": GOLD},
        "validFrom": START.isoformat(), "validThrough": END.astimezone(timezone.utc).isoformat(),
    }
    old = {
        "@id": "urn:demo:old", "@type": "UnitPriceSpecification", "price": "62000",
        "priceCurrency": "KRW", "priceType": {"@id": SCHEMA + "StrikethroughPrice"},
    }
    offer = {
        "@id": "urn:demo:offer", "@type": "Offer", "price": "55000", "priceCurrency": "KRW",
        "priceSpecification": [member, old] if inline else [{"@id": old["@id"]}, {"@id": member["@id"]}],
    }
    return {"@context": context, "@graph": [offer] if inline else [old, offer, member]}


def via_rdf(data):
    from rdflib import Graph, Namespace, URIRef

    # 로컬에서 생성한 문서만 전달한다. 외부 URL이나 원격 @context를 입력받지 않는다.
    graph = Graph().parse(data=json.dumps(data), format="json-ld")
    schema = Namespace(SCHEMA)
    offer = URIRef("urn:demo:offer")

    def field(node, key):
        value = graph.value(node, schema[key], any=False)
        return str(value) if value is not None else ""

    def stamp(node, key):
        text = field(node, key)
        return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None

    results = []
    for node in (offer, *graph.objects(offer, schema.priceSpecification)):
        tier, role = field(node, "validForMemberTier"), field(node, "priceType")
        code = "public" if node == offer else "member" if tier else "old" if role else "unknown"
        results.append(Price("A", code, int(field(node, "price")), field(node, "priceCurrency"),
                             tier=tier, start=stamp(node, "validFrom"), end=stamp(node, "validThrough"),
                             price_type=role))
    return results


def check_rdf():
    import rdflib

    exact_keys = 0
    configured_keys = 0
    for alias in (False, True):
        for inline in (False, True):
            data = document(alias, inline)
            # 단순 비교군도 @id 참조를 따라간다. 필드명 별칭은 해석하지 않는다.
            rows = {node["@id"]: node for node in data["@graph"]}
            specs = rows["urn:demo:offer"]["priceSpecification"]
            nodes = [rows.get(ref["@id"], ref) for ref in specs]
            found = [p["price"] for p in nodes if p.get("validForMemberTier", {}).get("@id") == GOLD]
            exact_keys += found == ["45000"]
            # 입력 형식을 아는 경우 두 가지 키와 @id 참조만 허용해도 같은 결과를 얻을 수 있다.
            keys = ["validForMemberTier"]
            if data["@context"].get("tier") == SCHEMA + "validForMemberTier":
                keys.append("tier")
            configured_keys += [p["price"] for p in nodes for key in keys
                                if p.get(key, {}).get("@id") == GOLD] == ["45000"]
            prices = via_rdf(data)
            assert Counter(prices) == Counter((PUBLIC, MEMBER, OLD))
            assert eligible(prices, END) == (PUBLIC,)
            assert eligible(prices, END, GOLD) == (MEMBER,)
            assert eligible(prices, END + SECOND, GOLD) == (PUBLIC,)
    assert (exact_keys, configured_keys) == (2, 4)
    print(f"회원가와 등급 연결 · 고정 키 {exact_keys}/4 · 지정한 별칭 {configured_keys}/4 · RDFLib {rdflib.__version__} 4/4")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rdf", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        compare_storage(Path(folder))
        check_access(Path(folder))
    check_expiry()
    if args.rdf:
        check_rdf()
