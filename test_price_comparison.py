import unittest
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from app import CatalogDialog
from catalog import BottlePrice, load_catalog, rounded_won
from demo import demo_notebook
from notebook import Notebook
from price_comparison import compare_prices, comparison_request, comparison_shops


class PriceComparisonTests(unittest.TestCase):
    def setUp(self):
        self.products = load_catalog()
        self.product = next(p for p in self.products if p.catalog_id == "kilchoman-comraich")
        self.today = date(2026, 12, 11)
        self.quote = BottlePrice(10001, 300, "매장 A", "https://example.org/a", self.today.isoformat(), True,
                                 edition="배치 2")

    def test_spec_store_and_edition_are_the_observation_units(self):
        quote = self.quote
        second = replace(quote, shop="매장 B", edition="Batch 2", krw=10002)
        aliases = [replace(quote, checked_on="2026-12-10", krw=1), replace(second, edition="배치 2"), second]
        other_units = [replace(quote, bottles=3), replace(quote, ml=500), replace(quote, edition="배치 3"),
                       replace(quote, edition=""), replace(second, edition="빈티지 미지정")]
        p = replace(self.product, price=quote, other_prices=tuple(aliases + other_units))
        rows = compare_prices([p], self.today)
        self.assertEqual(len(rows), 6)
        [row] = [r for r in rows if r.samples == 2]
        self.assertEqual(len(row.quotes), 2)
        self.assertEqual(row.unit_median, Fraction(20003, 6))
        self.assertEqual(rounded_won(row.unit_median), 3334)
        self.assertTrue(all(r.samples == 1 for r in rows if r is not row))
        release = next(r for r in p.releases if "Batch 2" in r.label)
        filtered = compare_prices([p], self.today, {p.key: (release,)})
        self.assertEqual(len(filtered), 3)
        self.assertEqual(sum(r.samples for r in filtered), 4)

    def test_latest_stock_conflicts_and_observation_window(self):
        q = self.quote
        days = lambda offset: (self.today + timedelta(days=offset)).isoformat()
        older = replace(q, checked_on=days(-5), krw=12000)
        current = replace(q, available=False, edition="Batch 2")
        at_boundary = replace(q, checked_on=days(-30), shop="경계", krw=9000)
        expired = replace(q, checked_on=days(-31), shop="과거", krw=1)
        future = replace(q, checked_on=days(1), shop="미래", krw=1)
        p = replace(self.product, price=older, other_prices=(current, expired, future, at_boundary))
        [row] = compare_prices([p], self.today)
        self.assertEqual((row.samples, row.unit_median), (1, 3000))
        self.assertEqual({o.shop for o in row.quotes}, {"경계", "매장 A", "과거"})
        p = replace(p, other_prices=(*p.other_prices, q))
        [conflict] = compare_prices([p], self.today)
        self.assertEqual(conflict.conflicts, {"매장 a"})
        self.assertEqual((conflict.samples, conflict.unit_median), (1, 3000))
        [missing] = compare_prices([replace(p, price=None, other_prices=(expired,))], self.today)
        self.assertEqual((missing.samples, missing.unit_median), (0, None))

    def test_retailer_filter_and_request_preserve_the_requested_scope(self):
        for text, target in (("위스키 100mL당 가격 비교해줘", "위스키"), ("그중에서 단위 가격 비교", "그중에서"),
                             ("이 술 가격 중앙값 알려줘", "이 술"), ("100밀리리터당 얼마야?", ""),
                             ("100mL당 가격 알려줘", ""), ("소규모 맥주 가격 차이율 알려줘", "소규모 맥주")):
            self.assertEqual(comparison_request(text), target)
        self.assertIsNone(comparison_request("5만원 이하로 추천해줘"))
        self.assertIsNone(comparison_request("키햐에서 찾아줘"))
        self.assertEqual(comparison_shops("이 술 키햐랑 데일리샷"), ("이 술", ("키햐", "데일리샷")))
        quotes = (replace(self.quote, url="https://dailyshot.co/m/item/1"),
                  replace(self.quote, shop="매장 B", url="https://dailyshot.co.example.org/fake"))
        [only] = compare_prices([replace(self.product, price=quotes[0], other_prices=quotes[1:])],
                                self.today, shops=("데일리샷",))
        self.assertEqual(only.quotes, quotes[:1])

    def test_dialog_reloads_local_prices_and_preserves_candidates_and_selection(self):
        with TemporaryDirectory() as folder:
            book = Notebook(Path(folder) / "demo.db")
            dialog = object.__new__(CatalogDialog)
            dialog.notebook = book
            dialog.products, dialog.matches = self.products, [self.product]
            dialog.release_matches = {}
            dialog.reply, dialog.listing = Mock(), Mock()
            dialog.listing.curselection.return_value = (0,)
            with patch("app.PriceComparisonDialog") as show:
                dialog.compare_offer_prices("이 술")
                [first] = show.call_args.args[1]
                self.assertIsNone(first.unit_median)
                book.save_bottle_price(self.product, replace(self.quote, checked_on=date.today().isoformat()))
                dialog.compare_offer_prices("1번")
                [second] = show.call_args.args[1]
                self.assertEqual(second.unit_median, self.quote.per_100_ml)
                dialog.compare_offer_prices("9번")
                self.assertEqual(show.call_count, 2)
                dialog.matches = []
                dialog.compare_offer_prices("그중에서")
                self.assertEqual(show.call_count, 2)
                dialog.compare_offer_prices("소규모랑 대량 생산 맥주")
                self.assertIn("표본", dialog.reply.set.call_args.args[0])
                self.assertEqual(show.call_count, 2)
            dialog.listing.selection_set.assert_not_called()

    def test_demo_medians_use_fictional_sources_and_separate_multipacks(self):
        with demo_notebook() as book:
            p = next(x for x in self.products if x.catalog_id == "sierra-nevada-pale-ale")
            rows = compare_prices(book.catalog_with_prices([p]), date.today())
            self.assertEqual([(r.quotes[0].bottles, r.samples, r.unit_median) for r in rows],
                             [(3, 1, 700), (1, 2, 1000)])
            self.assertTrue(all(".invalid/" in q.url for row in rows for q in row.quotes))
