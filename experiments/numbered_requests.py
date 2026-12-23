"""Check numbered search, local decisions and links without opening a browser.

python -m experiments.numbered_requests [--lark]
"""

import argparse
from datetime import date
from functools import partial
from itertools import product
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlsplit

from app import App
from catalog import load_catalog
from drink_request import selection_index
from experiments.release_handoff import dialog, offer
from notebook import Note, Notebook
from price_comparison import compare_prices
from recipe_tasting_ui import InterestTastingsDialog
from test_drink_conversation import DrinkConversationTests, ResultList


def listing(book, catalog):
    case = DrinkConversationTests()
    case.setUp()
    view = case.dialog
    view.notebook, view.products = book, catalog
    view.conversational, view.release_matches, view.open_at = True, {}, None
    view.submit_request("전체 목록")
    assert len(view.matches) == len(catalog)
    return view


STORES = {
    "키햐": ("m.kihya.com", "/goods/goods_search.php", "keyword"),
    "데일리샷": ("dailyshot.co", "/m/search/result", "q"),
    "네이버": ("search.naver.com", "/search.naver", "query"),
}


def outgoing(browser, store, bottle):
    browser.assert_called_once()
    url = urlsplit(browser.call_args.args[0])
    host, path, field = STORES[store]
    name = bottle.korean_name + (" 전통주" if store == "네이버" else "")
    assert (url.scheme, url.netloc, url.path, url.fragment) == ("https", host, path, "")
    assert parse_qsl(url.query, keep_blank_values=True, strict_parsing=True) == [(field, name)]
    return url


def public_names(book, catalog, browser):
    view = listing(book, catalog)
    opened = 0
    for i, bottle in enumerate(view.matches, 1):
        for store in STORES:
            browser.reset_mock()
            view.submit_request(f"{i}번 {store}에서 검색해줘")
            if store == "네이버" and not bottle.traditional_liquor_source:
                browser.assert_not_called()
            else:
                outgoing(browser, store, bottle)
                opened += 1

    wine = next(p for p in catalog if p.catalog_id == "saracco-moscato-dasti")
    book.save_bottle_price(wine, offer("가상 가격판", 42001))
    note = Note("2026-01-10", "비공개 시료", "복숭아 향이 좋았다.", "가상 시음판", "식후 가상 조건")
    book.save(note)
    view.submit_request("아직 안 마신 술 5만원 이하로 추천해줘")
    assert [p.key for p in view.matches] == [wine.key]
    assert note.body not in view.discoveries[wine.key].evidence_text()
    assert note.body in view.selected_evidence().evidence_text()
    for store in ("키햐", "데일리샷"):
        browser.reset_mock()
        view.submit_request(f"{store}에서 검색해줘")
        outgoing(browser, store, wine)
        assert view.discovery_bounds[1] == 50000
    browser.reset_mock()
    view.submit_request(f"{note.drink} 키햐에서 검색해줘")
    browser.assert_not_called()

    links = {}
    for query in ("킬호만 419/2007 찾아줘", "킬호만 배치 2", "스톤 단종", "스톤 후속판 2.0", "스톤 재출시"):
        view = dialog(book, catalog, query)
        bottle, = view.matches
        release, = view.visible_releases(bottle)
        for store in ("키햐", "데일리샷"):
            browser.reset_mock()
            view.submit_request(f"{store}에서 검색해줘")
            links[release.label, store] = outgoing(browser, store, bottle)
            assert view.visible_releases(bottle) == (release,)
    assert len(links) == 10 and len(set(links.values())) == 4
    print(f"catalog={len(catalog) * len(STORES)}, public searches={opened}, "
          "budget + tasting kept local, 5 releases x 2 stores -> 4 distinct URLs")


def link_command(book, interest, text):
    # Use the real preview, Enter handler and DB callback. Replace only Tk controls.
    view = object.__new__(InterestTastingsDialog)
    view.rows, view.linked_ids, view.listing = book.search(), set(), ResultList()
    view.listing.rows = view.rows.copy()
    view.pager, view.mode, view.status, view.link_command = Mock(), Mock(), Mock(), Mock()
    view.detail, view.action, view.refresh, view.on_update = Mock(), Mock(), Mock(), None
    view.pager.pending, view.mode.get.return_value = None, "search"
    view.link_command.get.return_value = text
    view.link = partial(book.link_interest_tasting, interest)
    view.preview_command()
    view.action.instate.return_value = view.action.configure.call_args.kwargs["state"] == "normal"
    view.commit_command()
    return view.rows


def reproduce(book, catalog, browser):
    view = listing(book, catalog)
    twelfth = view.matches[11]
    view.submit_request("1, 2번 보여줘")
    assert view.listing.curselection() == (11,)
    app = object.__new__(App)
    app.modes, app.producer = Mock(), Mock()
    view.design_product, view.destroy = app.design_from_product, Mock()
    view.start_recipe()
    app.producer.reference.set.assert_called_once_with(twelfth.korean_name)
    assert not book.recipes()
    view = listing(book, catalog)
    for expression, store in (("1.2번", "키햐"), ("1~2번", "데일리샷")):
        browser.reset_mock()
        view.submit_request(f"{expression} {store}에서 찾아줘")
        outgoing(browser, store, twelfth)
    with patch("app.PriceComparisonDialog") as table:
        view.submit_request("1 2번 가격 비교")
        assert {row.product.key for row in table.call_args.args[1]} == {twelfth.key}
    view.submit_request("1, 2번 관심 목록에 담아줘")
    interest, = book.interests()
    assert interest.product_key == twelfth.key
    for k in range(13):
        book.save(Note("2026-08-01", f"가상 시음 {k}", "임시 기록"))
    rows = link_command(book, interest.id, "1 2번 기록 연결")
    assert book.interest_tastings(interest.id) == [rows[11]]
    with patch("app.selection_index", wraps=selection_index) as select:
        for request in ("1 2번 키햐에서 검색해줘", "키햐에서 1 2번 검색해줘",
                        "1.2번 관심 목록에 담아줘", "1.2번 원재료 알려줘"):
            select.reset_mock()
            view.submit_request(request)
            assert select.call_args.args == ("12번",)
    print(f"merged positions -> {twelfth.korean_name}, recipe reference only, "
          f"interest linked to row 12 (note id={rows[11][0]})")

    view.submit_request("1번")
    browser.reset_mock()
    view.submit_request("킬호만 배치 2 키햐에서 검색해줘")
    browser.assert_not_called()
    assert view.listing.curselection() == (0,)
    view.submit_request("그거 데일리샷에서 찾아줘")
    outgoing(browser, "데일리샷", view.matches[0])
    print("unresolved named release, then '그거' -> previous selection", view.matches[0].korean_name)


# The input here is the original selector before whitespace or punctuation removal.
# Parse first. Normalizing a single token later keeps ⑫ distinct from ①②.
NUMBER = r"(?:[0-9０-９]{1,4}|[①-⑳])"
ITEM = rf"{NUMBER}\s*번?"


def by_regex(text):
    if re.fullmatch(ITEM, text):
        kind = "one"
    elif re.fullmatch(rf"{ITEM}\s*[~～]\s*{ITEM}", text):
        kind = "span"
    elif re.fullmatch(rf"{ITEM}(?:\s*[,，、]\s*{ITEM})+", text):
        kind = "many"
    else:
        return None
    return kind, re.findall(NUMBER, text)


def lark_parser():
    from lark import Lark, UnexpectedInput
    parser = Lark(r"""
        ?start: item -> one
              | item ("~" | "～") item -> span
              | item (("," | "，" | "、") item)+ -> many
        ?item: NUMBER "번"?
        NUMBER: /[0-9０-９]{1,4}|[①-⑳]/
        %ignore /\s+/
    """, parser="lalr")

    def parse(text):
        try:
            tree = parser.parse(text)
        except UnexpectedInput:
            return None
        return tree.data, tree.children
    return parse


def positions(text, size, parse=by_regex):
    value = parse(text.strip())
    if not value:
        return ()
    kind, tokens = value
    numbers = tuple(int(unicodedata.normalize("NFKC", n)) for n in tokens)
    if not all(1 <= n <= size for n in numbers) or len(set(numbers)) != len(numbers):
        return ()
    if kind == "span":
        return tuple(range(numbers[0], numbers[1] + 1))
    return numbers


def compare_parsers(size, use_lark):
    cases = {"12번": (12,), "１２ 번": (12,), "⑫번": (12,), "①②번": (), "1 2번": (),
             "1.2번": (), "1·2번": (), "1번, 2번": (1, 2), "1, 2, 12번": (1, 2, 12),
             "1번～3번": (1, 2, 3), "1~3, 5번": (), "1, 1번": (), "3~1번": (),
             "0번": (), "17번": (), "1, 17번": (), "1번 배치": (), "배치 2": (), "1/2번": ()}
    collisions = 0
    for a, b, sep in product(range(1, 10), range(1, 10), (",", "，", "、", "~", "～", ".", "·", " ", "/")):
        text = f"{a}{sep}{b}번"
        if sep in ",，、" and a != b:
            expected = (a, b)
        elif sep in "~～" and a < b:
            expected = tuple(range(a, b + 1))
        else:
            expected = ()
        cases[text] = expected
        old = selection_index(text)
        if old is not None and old < size:
            assert old + 1 not in expected
            collisions += 1
    parsers = [by_regex, lark_parser()] if use_lark else [by_regex]
    for parse in parsers:
        for text, expected in cases.items():
            assert positions(text, size, parse) == expected, text
    print(f"current in-range collisions={collisions}/729, distinct examples={len(cases)}, "
          f"parsers checked={len(parsers)}")


def dispatch(view, text):
    """Restricted rehearsal of the numeric commands below, with the original spacing."""
    match = re.fullmatch(
        r"(.+?)\s*(가격 비교|키햐에서 검색해줘|데일리샷에서 찾아줘|관심 목록에 담아줘|보여줘)", text)
    if not match:
        raise ValueError("실험 범위 밖의 명령입니다.")
    expr, action = match.groups()
    numbers = positions(expr, len(view.matches))
    if len(numbers) == 1:
        view.submit_request(f"{numbers[0]}번 {action}")
        return "single"
    if numbers and action == "가격 비교":
        pool = [view.matches[n - 1] for n in numbers]
        return compare_prices(view.notebook.catalog_with_prices(pool), date.today(), view.release_matches)
    view.listing.selection_clear(0, "end")
    view.render()
    return "confirm"


def preview(book, catalog, browser):
    view = listing(book, catalog)
    for i, bottle in enumerate(view.matches[:2]):
        book.save_bottle_price(bottle, offer("가상 판매판", 35000 + 1000 * i))
    browser.reset_mock()
    for expr in ("1 2번", "1.2번", "1~2번", "1, 2번", "①②번"):
        for action in ("키햐에서 검색해줘", "데일리샷에서 찾아줘", "관심 목록에 담아줘", "보여줘"):
            view.submit_request("1번")
            assert dispatch(view, f"{expr} {action}") == "confirm"
            assert not view.listing.curselection() and len(view.matches) == len(catalog)
            view.submit_request("그거 데일리샷에서 찾아줘")
        rows = dispatch(view, f"{expr} 가격 비교")
        if expr in ("1~2번", "1, 2번"):
            assert {row.product.key: row.quotes[0].krw for row in rows} == {
                view.matches[0].key: 35000, view.matches[1].key: 36000}
        else:
            assert rows == "confirm"
    browser.assert_not_called()
    assert not book.interests()
    for text in ("12번", "１２ 번", "⑫번"):
        browser.reset_mock()
        assert dispatch(view, f"{text} 키햐에서 검색해줘") == "single"
        outgoing(browser, "키햐", view.matches[11])
    assert dispatch(view, "12번 관심 목록에 담아줘") == "single"
    interest, = book.interests()
    assert interest.product_key == view.matches[11].key
    print("preview: 20 held commands, 2 multi-product tables, 3 explicit searches, 1 explicit save")


if __name__ == "__main__":
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--lark", action="store_true")
    catalog = load_catalog()
    compare_parsers(len(catalog), options.parse_args().lark)
    with TemporaryDirectory() as tmp, patch("webbrowser.open_new_tab", return_value=True) as browser:
        public_names(Notebook(Path(tmp) / "names.db"), catalog, browser)
        reproduce(Notebook(Path(tmp) / "positions.db"), catalog, browser)
        preview(Notebook(Path(tmp) / "proposed.db"), catalog, browser)
