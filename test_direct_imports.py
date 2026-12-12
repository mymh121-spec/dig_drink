import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import test_drink_conversation as fixtures
from catalog import BottlePrice, load_catalog
from drink_request import direct_request
from notebook import Note, Notebook
from retailers import direct_routes, landed_won, retailer_links


class DirectRoutesTests(unittest.TestCase):
    def setUp(self):
        self.products = {p.catalog_id: p for p in load_catalog()}

    def test_delivery_policies_and_category_routes(self):
        hosts = {"shop.whiskybase.com", "www.whiskyshop.com", "www.passionforwhisky.com",
                 "www.belgianwhalez.com", "m.kihya.com", "www.callmewine.com"}
        self.assertEqual({urlsplit(r.url).hostname for r in direct_routes()}, hosts)
        for category, expected in (
            ("위스키", {"Whiskybase Shop", "The Whisky Shop", "Passion for Whisky"}),
            ("맥주", {"Belgian Whalez"}), ("와인", {"Callmewine"}),
            ("진", {"Passion for Whisky"}), ("럼", {"Passion for Whisky"}), ("리큐르", {"Passion for Whisky"}),
        ):
            with self.subTest(category=category):
                routes = direct_routes(category=category)
                self.assertEqual({r.name for r in routes}, expected | {"키햐 해외직구"})
                for route in routes:
                    self.assertFalse(route.product_page)
                    self.assertTrue(route.checked_on)
                    page, policy = urlsplit(route.url), urlsplit(route.shipping_url)
                    self.assertEqual((page.scheme, policy.scheme), ("https", "https"))
                    self.assertIn(page.hostname, hosts)
                    self.assertEqual(policy.hostname, "us.callmewine.com" if route.name == "Callmewine" else page.hostname)
                    if route.name == "키햐 해외직구":
                        self.assertTrue(parse_qs(urlsplit(route.url).query)["cateCd"][0].startswith("022"))

    def test_exact_products_have_priority_and_unknown_editions_only_get_search(self):
        for key, spec, path in (
            ("redbreast-lustau", "700mL", "/redbreast-lustau"),
            ("tamnavulin-sherry-cask", "Sherry Cask", "/us/tamnavulin-sherry-cask-edition.html"),
            ("saracco-moscato-dasti", "2026 빈티지", "/en/moscato-dasti-paolo-saracco-2026-P70796.htm"),
        ):
            product = self.products[key]
            first, *others = direct_routes(product)
            self.assertTrue(first.product_page)
            self.assertEqual(urlsplit(first.url).path, path)
            self.assertIn(spec, first.hint)
            self.assertFalse(any(r.product_page for r in others))
            self.assertFalse(any(r.product_page for r in direct_routes(replace(product, catalog_id=key + "-other"))))
            self.assertFalse({r.url for r in direct_routes(product)} & {r.url for r in retailer_links(product)})

    def test_search_only_encodes_public_catalog_name(self):
        product = replace(self.products["kilchoman-comraich"], name="A & B #2 + 3", evidence="private")
        routes = direct_routes(product)
        link = next(r for r in routes if r.action == "원어명 검색")
        self.assertEqual(parse_qs(urlsplit(link.url).query), {"q": [product.name]})
        self.assertNotIn("private", str(routes))
        self.assertFalse(any(r.product_page for r in routes))

    def test_cost_includes_shipping_before_conversion_and_rounds_once(self):
        self.assertEqual(landed_won("55.50", "10", "1,400", "10,000"), 101700)
        self.assertEqual(landed_won("35,000", "0", "1", "0"), 35000)
        self.assertEqual(landed_won("1.25", "0.25", "1", "0"), 2)
        self.assertEqual(landed_won("1", "0.005", "1,299.5", "0"), 1306)
        for invalid in ("", "-3", "NaN", "1e2", "1,00", "1,000원", "2.3.4", "0.0000001"):
            for index in range(4):
                with self.subTest(invalid=invalid, index=index), self.assertRaises(ValueError):
                    values = ["1"] * 4
                    values[index] = invalid
                    landed_won(*values)
        for args in (("0", "0", "1", "0"), ("1", "0", "0.0", "0")):
            with self.assertRaises(ValueError):
                landed_won(*args)


class DirectConversationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.DrinkConversationTests()
        self.fixture.setUp()
        self.dialog = self.fixture.dialog
        self.dialog.conversational = True
        self.dialog.products = load_catalog()
        self.dialog.release_matches = {}
        self.show = self.start_patch("app.show_direct_routes")
        self.browser = self.start_patch("retailer_ui.webbrowser.open_new_tab")

    def start_patch(self, name):
        context = patch(name)
        self.addCleanup(context.stop)
        return context.start()

    def tearDown(self):
        self.browser.assert_not_called()

    def test_general_category_and_store(self):
        self.dialog.submit_request("해외직구 가능한 곳 보여줘")
        self.assertIsNone(self.show.call_args.args[1])
        self.assertEqual(self.show.call_args.args[2], direct_routes())
        self.dialog.submit_request("탐나불린 쉐리 캐스크 직구로 찾아줘")
        self.assertEqual(self.show.call_args.args[1].catalog_id, "tamnavulin-sherry-cask")
        self.dialog.submit_request("배대지 없이 맥주 직구")
        self.assertIsNone(self.show.call_args.args[1])
        self.assertEqual(self.show.call_args.args[2], direct_routes(category="맥주"))
        self.dialog.submit_request("이 술 키햐 직구관 열어줘")
        [route] = self.show.call_args.args[2]
        self.assertEqual(route.name, "키햐 해외직구")
        self.assertIn("cateCd=022004", route.url)
        self.assertIsNone(direct_request("키햐에서 검색해줘"))
        for category, code in (("일본 소주", "022005"), ("사케", "022005"), ("리큐르 사케", "022006"),
                               ("바이주", "022010"), ("중국술", "022010")):
            self.dialog.submit_request(f"{category} 직구")
            [route] = self.show.call_args.args[2]
            self.assertEqual(parse_qs(urlsplit(route.url).query), {"cateCd": [code]})
            self.assertFalse(route.product_page)

    def test_product_list_and_selection(self):
        self.dialog.submit_request("직구 가능한 술 보여줘")
        self.show.assert_not_called()
        self.assertEqual({p.catalog_id for p in self.dialog.matches},
                         {"redbreast-lustau", "tamnavulin-sherry-cask", "saracco-moscato-dasti"})
        self.dialog.submit_request("두 번째 술 한국 직배송 가능해?")
        self.assertEqual(self.show.call_args.args[1], self.dialog.matches[1])
        self.assertTrue(self.show.call_args.args[2][0].product_page)
        self.dialog.submit_request("이 술 직구 총액 계산해줘")
        self.assertTrue(self.show.call_args.kwargs["calculate"])

    def test_no_forwarders_unknown_targets_or_multi_number_selection(self):
        self.dialog.submit_request("이 술 직구")
        self.dialog.submit_request("전체 목록")
        for request in ("1, 2번 해외직구", "직구 1 2번", "배대지 필수 직구", "배송대행지 경유",
                        "데일리샷에서 해외직구 검색해줘", "키햐에서 개인 메모 직구 검색해줘",
                        "네이버 직구", "https://example.org/ 직구"):
            with self.subTest(request=request):
                self.dialog.submit_request(request)
                self.show.assert_not_called()
                self.assertEqual(self.dialog.listing.curselection(), ())

    def test_selected_release_carried_locally(self):
        self.dialog.submit_request("킬호만 배치 2")
        self.dialog.submit_request("직구")
        self.assertEqual(self.show.call_args.kwargs["release"], "Comraich Batch 2")
        self.assertFalse(any(r.product_page for r in self.show.call_args.args[2]))
        self.dialog.submit_request("킬호만 419/2007 해외 직구")
        self.assertEqual(self.show.call_args.kwargs["release"], "Comraich Batch 1")
        self.dialog.submit_request("킬호만 배치 2 직구로 찾아줘")
        self.assertEqual(self.show.call_args.kwargs["release"], "Comraich Batch 2")
        self.dialog.submit_request("킬호만 배치 12 직구")
        self.assertEqual(self.show.call_count, 3)

    def test_short_name_requires_a_unique_product(self):
        self.dialog.submit_request("킬호만 직구")
        self.show.assert_not_called()
        self.assertEqual(len(self.dialog.matches), 2)
        self.dialog.submit_request("탐나불린 직구")
        self.assertEqual(self.show.call_args.args[1].catalog_id, "tamnavulin-sherry-cask")

    def test_preserves_untried_budget_and_local_price(self):
        with TemporaryDirectory() as directory:
            book = Notebook(Path(directory) / "demo.sqlite3")
            book.save(Note("2026-03-01", "가상 시음주", "감귤 향이 좋았다."))
            price = BottlePrice(35000, 500, "가상 매장", "https://example.org/shop", date.today().isoformat(), True)
            beer = replace(self.fixture.beer, price=price)
            self.dialog.products = [beer]
            self.dialog.notebook = book
            self.dialog.submit_request("아직 안 마신 맥주 5만원 이하로 추천해줘")
            self.dialog.submit_request("첫 번째 술 직구 가격 알려줘")
            self.assertEqual(self.show.call_args.kwargs["bounds"], (0, 50000))
            self.assertTrue(self.show.call_args.kwargs["calculate"])
            self.assertTrue(self.dialog.discovery_mode)
            self.assertEqual(self.dialog.matches[0].price, price)
            self.assertNotIn("감귤", str(self.show.call_args.args[2]))
