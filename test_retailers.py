import unittest
from dataclasses import replace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from catalog import Product, load_catalog
from retailers import retailer_links


RETAILERS = {"키햐", "데일리샷", "이마트 와인그랩", "롯데마트 보틀벙커"}


class RetailerLinksTests(unittest.TestCase):
    def setUp(self):
        self.product = Product(
            name="Fictional & Gin #7", korean_name="가상 진 & 유자 #7",
            producer="https://localhost/leak-producer", country="leak-country",
            category="leak-category", evidence="https://localhost/private?x=leak-evidence",
            tags=("leak-tag",), url="https://localhost/leak-source",
            checked_on="2026-10-17", catalog_id="leak-id",
            recipe_url="https://localhost/leak-recipe", recipe_summary="leak-summary",
        )

    def test_only_public_names_can_affect_outgoing_addresses(self):
        different = replace(
            self.product, producer="Another House", country="Another country", category="다른 주종",
            evidence="다른 설명", tags=("다른 원료",), url="https://example.org/another",
            checked_on="2026-11-05", catalog_id="another-example",
            recipe_url="https://example.org/another-recipe", recipe_summary="다른 배합",
        )
        links = retailer_links(self.product)
        self.assertEqual({link.name: link.url for link in links},
                         {link.name: link.url for link in retailer_links(different)})
        for link in links:
            with self.subTest(store=link.name):
                self.assertTrue(link.action.strip())
                self.assertTrue(link.hint.strip())

    def test_verified_search_destinations_encode_the_whole_product_name(self):
        searches = {
            "키햐": ("m.kihya.com", "/goods/goods_search.php", "keyword"),
            "데일리샷": ("dailyshot.co", "/m/search/result", "q"),
        }
        for korean_name in (self.product.korean_name, ""):
            product = replace(self.product, korean_name=korean_name)
            links = {link.name: link for link in retailer_links(product)}
            for name, (host, path, parameter) in searches.items():
                with self.subTest(store=name, korean_name=korean_name):
                    target = urlsplit(links[name].url)
                    self.assertEqual((target.scheme, target.netloc, target.path, target.fragment),
                                     ("https", host, path, ""))
                    self.assertEqual(parse_qs(target.query, strict_parsing=True),
                                     {parameter: [korean_name or product.name]})
                    self.assertTrue(links[name].url.isascii())
                    self.assertNotIn(" ", links[name].url)

    def test_app_guides_are_static_and_identify_the_official_android_app(self):
        guides = {
            "이마트 와인그랩": "com.emart.today",
            "롯데마트 보틀벙커": "com.lottemart.bottlebunker",
        }
        for product in (self.product, replace(self.product, korean_name="새 가상 제품", name="Other Gin")):
            links = {link.name: link for link in retailer_links(product)}
            for name, app_id in guides.items():
                with self.subTest(store=name, product=product.name):
                    link = links[name]
                    target = urlsplit(link.url)
                    self.assertEqual((target.scheme, target.netloc, target.path, target.fragment),
                                     ("https", "play.google.com", "/store/apps/details", ""))
                    self.assertEqual(parse_qs(target.query, strict_parsing=True), {"hl": ["ko"], "id": [app_id]})
                    self.assertEqual(link.action, "앱 안내 열기")

    def test_constructing_links_is_offline_and_returns_independent_lists(self):
        with (patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS lookup")),
              patch("socket.socket.connect", side_effect=AssertionError("unexpected connection")),
              patch("webbrowser.open", side_effect=AssertionError("unexpected browser")),
              patch("webbrowser.get", side_effect=AssertionError("unexpected browser controller"))):
            first = retailer_links(self.product)
            expected = first.copy()
            first.clear()
            self.assertEqual(retailer_links(self.product), expected)

    def test_every_bundled_product_offers_four_distinct_outlets(self):
        products = load_catalog()
        self.assertTrue(products)
        for product in products:
            with self.subTest(product=product.name):
                links = retailer_links(product)
                self.assertEqual(len(links), 4)
                self.assertEqual({link.name for link in links}, RETAILERS)


if __name__ == "__main__":
    unittest.main()
