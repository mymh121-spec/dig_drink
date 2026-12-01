import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from catalog import Product, load_catalog, search_products


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.gin = Product(
            name="Myrö Sample Gin", korean_name="가상 들꽃 진", producer="Straße Works",
            country="핀란드", category="진", evidence="이 제품의 원료는 호밀과 허브다.",
            tags=("귤껍질", "솔잎"), url="https://example.org/only-in-url",
            checked_on="2026-11-09",
        )
        self.beer = replace(
            self.gin, name="Ridge Sample Ale", korean_name="가상 바위 에일",
            producer="Ridge Works", category="맥주", evidence="맥아의 고소한 향",
            tags=("헤이즐넛",), url="https://example.org/ale",
        )
        self.other_gin = replace(
            self.gin, name="Meadow Sample Gin", korean_name="가상 연못 진",
            producer="Meadow Lab", country="인도", evidence="향신료를 사용했다.",
            tags=("후추",), url="https://example.org/sample-gin",
        )
        self.products = [self.gin, self.beer, self.other_gin]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "catalog.json"

    def write_data(self, data):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_legacy_utf8_json_preserves_full_products_and_source_fields(self):
        records = [asdict(product) for product in self.products]
        for record in records:
            del record["catalog_id"]
            del record["recipe_url"]
            del record["recipe_summary"]
        self.write_data(records)
        self.assertCountEqual(load_catalog(self.path), self.products)
        original_key = self.gin.key
        records[0]["url"] = "https://example.org/new-source"
        self.write_data(records)
        updated = next(product for product in load_catalog(self.path) if product.name == self.gin.name)
        self.assertEqual(updated.key, original_key)

    def test_explicit_id_survives_label_changes_but_blank_and_duplicate_ids_are_rejected(self):
        record = asdict(self.gin)
        record["catalog_id"] = "sample-gin"
        self.write_data([record])
        [product] = load_catalog(self.path)
        self.assertEqual(product.catalog_id, "sample-gin")
        self.assertEqual(product.key, replace(product, name="Sample Summer Gin").key)
        for blank in ("", "   "):
            self.write_data([{**record, "catalog_id": blank}])
            with self.subTest(blank=blank), self.assertRaises(ValueError):
                load_catalog(self.path)
        self.write_data([record, {**asdict(self.beer), "catalog_id": "sample-gin"}])
        with self.assertRaises(ValueError):
            load_catalog(self.path)

    def test_malformed_json_and_invalid_records_are_rejected(self):
        self.path.write_text("[", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_catalog(self.path)
        good = asdict(self.gin)
        del good["catalog_id"]
        missing = good.copy()
        del missing["evidence"]
        invalid_values = [
            {"name": " "}, {"producer": 17}, {"tags": []}, {"tags": "귤껍질"},
            {"tags": [" "]}, {"tags": [42]}, {"url": "file:///sample"},
            {"url": "https:///missing-host"}, {"checked_on": "2026-02-30"},
        ]
        invalid_documents = [good, ["invalid row"], [missing]]
        invalid_documents.extend([{**good, **fields}] for fields in invalid_values)
        for data in invalid_documents:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.write_data(data)
                load_catalog(self.path)

    def test_query_terms_can_match_separate_fields_and_ignore_accents_and_width(self):
        query = "ＭＹＲＯ 들꽃 STRASSE 핀란드 진 호밀 귤껍질 솔잎"
        self.assertEqual(search_products(self.products, query), [self.gin])
        self.assertEqual(search_products(self.products, "Myrö\t  들꽃\n솔잎"), [self.gin])
        self.assertEqual(search_products(self.products, "myro 헤이즐넛"), [])

    def test_recipe_requires_an_http_source_and_a_summary_together(self):
        record = asdict(replace(self.beer, catalog_id="sample-ale"))
        source = "https://example.org/recipe"
        for url, summary in ((source, "가상의 배합"), ("", "")):
            self.write_data([{**record, "recipe_url": url, "recipe_summary": summary}])
            [product] = load_catalog(self.path)
            self.assertEqual((product.recipe_url, product.recipe_summary), (url, summary))
            self.assertEqual(product.key, "id:sample-ale")
        for url, summary in ((source, " "), ("", "배합"), ("file:///a", "배합"),
                             ("https:///recipe", "배합"), ("https://bad host/a", "배합"),
                             ("https://example.org:99999/recipe", "배합"),
                             (None, ""), (source, 42)):
            with self.subTest(url=url, summary=summary), self.assertRaises(ValueError):
                self.write_data([{**record, "recipe_url": url, "recipe_summary": summary}])
                load_catalog(self.path)

    def test_country_and_category_apply_as_independent_exact_filters(self):
        self.assertCountEqual(search_products(self.products), self.products)
        self.assertCountEqual(search_products(self.products, country="핀란드"), [self.gin, self.beer])
        self.assertCountEqual(search_products(self.products, category="진"), [self.gin, self.other_gin])
        self.assertEqual(search_products(self.products, "향신료", country="인도", category="진"),
                         [self.other_gin])
        self.assertEqual(search_products(self.products, "들꽃", country="인도", category="진"), [])
        self.assertEqual(search_products(self.products, country="핀란"), [])
        self.assertEqual(search_products(self.products, category="맥"), [])

    def test_url_and_checked_date_are_not_searchable_product_text(self):
        for query in ("only-in-url", "example.org", "2026-11-09"):
            with self.subTest(query=query):
                self.assertEqual(search_products(self.products, query), [])


if __name__ == "__main__":
    unittest.main()
