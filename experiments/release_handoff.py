"""출시판 선택 → 한 병 가격·가격 비교 → 생산자 초안. 판매 조건은 모두 가상이다.

python -m experiments.release_handoff
"""
from dataclasses import replace
from datetime import date
from unittest.mock import Mock, patch

from app import App
from catalog import BottlePrice, load_catalog
from demo import demo_notebook
from notebook import Notebook, label_key
from price_comparison import compare_prices
from producer import recipe_sketch, resolve_brief
from test_drink_conversation import DrinkConversationTests


def offer(label, won, **changes):
    price = BottlePrice(won, 700, "가상 매장", "https://example.invalid/offer",
                        date.today().isoformat(), True, edition=label)
    return replace(price, **changes)


def dialog(book, products, query):
    case = DrinkConversationTests()
    case.setUp()
    d = case.dialog
    d.notebook, d.products = book, book.catalog_with_prices(products)
    d.conversational, d.release_matches, d.open_at = True, {}, None
    d.submit_request(query)
    assert d.listing.curselection() == (0,), query
    return d


def bottle(rows):
    # 비교표와 같은 출시판, 최신 관측, 상충 기준에 한 병 조건을 더한다.
    return min((q for row in rows for q in row.quotes if label_key(q.shop) not in row.conflicts
                and q.fits_budget(None, date.today())), default=None,
               key=lambda q: (q.krw, -date.fromisoformat(q.checked_on).toordinal(), q.offer_key))


def prices(d, expected):
    product, = d.matches
    d.submit_request("가격은?")
    answer = d.reply.set.call_args.args[0]
    with patch("app.PriceComparisonDialog") as table:
        d.submit_request("이 술 가격 비교")
        rows = table.call_args.args[1]
    current = d.notebook.catalog_with_prices([product])
    scoped = compare_prices(current, date.today(), {product.key: d.visible_releases(product)})
    assert rows == scoped
    assert bottle(scoped) == expected, (scoped, expected)
    # 품절·상충·묶음 등은 구매 가능하다고 답하지 않아야 한다.
    if expected is None:
        return "관측 당시 구매 가능" not in answer
    return expected.description(date.today()) in answer


def reference(d):
    # 창만 대체한다. 실제 제품 선택 콜백과 생산자 모드의 기준 조회를 거친다.
    product, = d.matches
    release, = d.visible_releases(product)
    app = object.__new__(App)
    app.modes, app.producer = Mock(), Mock()
    d.design_product, d.destroy = app.design_from_product, Mock()
    d.start_recipe()
    label = app.producer.reference.set.call_args.args[0]
    goal = "사과 향을 더하고 싶어"
    source, _ = resolve_brief(d.products, label, goal)
    baseline = source.recipe_source
    # 출시판의 자료는 이력 설명이다. 제품 전체의 배합을 이 판의 공개 배합으로 쓰지 않는다.
    focused = replace(product, korean_name=f"{product.korean_name} · {release.label}",
                      evidence=f"{release.label} · {release.event} · 확인일 {release.checked_on}\n{release.details}",
                      url=release.url, checked_on=release.checked_on, releases=(release,),
                      recipe_url="", recipe_summary="", hop_schedule=None, fruit_infusion=None)
    assert focused.key == product.key
    item = d.notebook.create_recipe(focused, recipe_sketch(focused, goal))
    reopened, = Notebook(d.notebook.path).recipe_versions(item.recipe_id)
    assert reopened.source_url == release.url and reopened.product_key == product.key
    assert release.label in reopened.product_name and release.details in reopened.source_summary
    assert reopened.draft.goal == goal and reopened.source_kind == "제품 설명"
    return release.label in baseline.summary and baseline.url == release.url


def run():
    products = load_catalog()
    whisky, = [p for p in products if p.catalog_id == "kilchoman-comraich"]
    stone, = [p for p in products if p.catalog_id == "stone-ruination-ipa"]
    first, second = offer("배치 1", 110000), offer("배치 2", 70000)
    ales = [offer(r.label, krw, ml=355) for r, krw in zip(stone.releases, (9000, 7000, 8000))]
    cases = [("킬호만 419/2007 찾아줘", first), ("킬호만 배치 2", second),
             ("스톤 단종", ales[0]), ("스톤 후속판 2.0", ales[1]), ("스톤 재출시", ales[2])]
    with demo_notebook() as book:
        for q in (first, second):
            book.save_bottle_price(whisky, q)
        for q in ales:
            book.save_bottle_price(stone, q)
        # 단종 공지에도 '후속판'이 나온다. 같은 제품 하나가 곧 출시판 하나는 아니다.
        broad = dialog(book, products, "스톤 후속판")
        print("후속판 검색", [r.label for r in broad.visible_releases(stone)])
        broad.submit_request("그중에서 후속판 2.0")
        assert broad.visible_releases(stone) == (stone.releases[1],)
        quick = kept = 0
        for query, expected in cases:
            d = dialog(book, products, query)
            quick += prices(d, expected)
            kept += reference(d)
            print(query, "· 현재 대표가", d.matches[0].price.krw, "· 출시판별 비교표", expected.krw)
        print(f"가상 판매가 일치 {quick}/{len(cases)} · 출시판 출처 유지 {kept}/{len(cases)} · 출시판별 비교·저장 {len(cases)}건 확인")
        # 같은 창이 열린 동안 더 싼 가격으로 정정한 경우도 반영한다.
        d = dialog(book, products, "킬호만 배치 2")
        changed = replace(second, krw=60000)
        book.save_bottle_price(whisky, changed)
        print("열린 창의 짧은 답변", "정정 반영" if prices(d, changed) else "정정 전 가격 유지")

    cases = {"다른 판만 판매": [second], "판 미확인": [replace(first, edition="")],
             "앞자리 0의 의미 불확실": [replace(first, edition="배치 01")],
             "해당 판 품절": [replace(first, available=False), second],
             "해당 판 묶음만 판매": [replace(first, bottles=2), second],
             "동일 판 재고 상충": [first, replace(first, edition="Batch 1", available=False)]}
    for label, offers in cases.items():
        with demo_notebook() as book:
            for q in offers:
                book.save_bottle_price(whisky, q)
            d = dialog(book, products, "킬호만 419/2007 찾아줘")
            print(label, "· 현재 답변", "안내 보류" if prices(d, None) else "구매 가능 표시")


if __name__ == "__main__":
    run()
