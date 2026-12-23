import tkinter as tk
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from app import App, CatalogDialog
from catalog import BottlePrice, Product, UnitBudget, load_catalog
from demo import demo_notebook
from freellmapi import Settings, suggest_query
from notebook import FlavorSummary, Note, Notebook


class ResultList:
    """The selection behavior used from Tk's single-selection Listbox."""

    def __init__(self):
        self.rows = []
        self.selected = ()

    def delete(self, *_):
        self.rows.clear()
        self.selected = ()

    def insert(self, _, value):
        self.rows.append(value)

    def curselection(self):
        return self.selected

    def selection_clear(self, *_):
        self.selected = ()

    def selection_set(self, index):
        assert 0 <= index < len(self.rows)
        self.selected = (index,)

    def see(self, _):
        pass


class DrinkConversationTests(unittest.TestCase):
    def setUp(self):
        pale = Product(name="Demo Ale", korean_name="가상 에일", country="미국", category="맥주",
                       producer="가상 양조장", evidence="솔향이 난다.", tags=("맥아",), flavor_tags=("솔향",),
                       url="https://example.org/ale", checked_on="2026-11-01")
        self.gin = replace(pale, name="Example Gin", korean_name="가상 진", category="진", country="핀란드")
        self.beer = replace(pale, name="Example Lager", korean_name="가상 라거", flavor_tags=("감귤",))
        self.other_gin = replace(self.gin, name="Other Gin", korean_name="다른 가상 진", flavor_tags=("감귤",))
        self.dialog = object.__new__(CatalogDialog)
        self.dialog.conversational = True
        self.dialog.products = [pale, self.gin, self.beer, self.other_gin]
        self.dialog.matches = []
        self.dialog.preference_matches = []
        self.dialog.discovery_mode = False
        self.dialog.discoveries = {}
        self.dialog.request_text = Mock()
        self.dialog.status = Mock()
        self.dialog.reply = Mock()
        self.dialog.render = Mock()
        self.dialog.detail = Mock()
        self.dialog.listing = ResultList()
        self.dialog.notebook = Mock()
        self.dialog.notebook.save_interest.return_value = (123, True)

    def test_new_request_resets_list_and_ordinal_only_selects_until_explicit_save(self):
        self.dialog.submit_request("미국 맥주 추천해줘")
        self.dialog.submit_request("두 번째 술 보여 줘")
        [old_index] = self.dialog.listing.curselection()
        self.assertEqual(self.dialog.matches[old_index], self.beer)
        self.dialog.submit_request("핀란드 진을 찾아줘")
        self.assertEqual(self.dialog.matches, [self.gin, self.other_gin])
        self.assertEqual(self.dialog.listing.curselection(), ())
        self.dialog.submit_request("첫 번째")
        self.dialog.notebook.save_interest.assert_not_called()
        self.dialog.submit_request("이 술을 관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_called_once_with(self.gin)

    def test_retailer_requests_open_the_public_name_and_keep_the_product_selected(self):
        self.dialog.products = load_catalog()
        with patch("retailer_ui.webbrowser.open_new_tab", return_value=True) as browser:
            self.dialog.submit_request("전통주 찾아줘")
            self.assertTrue({"gamhongro-40", "solsongju-13"} <= {p.catalog_id for p in self.dialog.matches})
            browser.assert_not_called()
            self.dialog.submit_request("감홍로 보여줘")
            self.dialog.submit_request("네이버에서 검색해줘")
            self.assertIn("search.naver.com/search.naver?", browser.call_args.args[0])
            self.dialog.submit_request("부산 페일 에일을 키햐에서 가격 검색해줘")
            self.assertIn("m.kihya.com/goods/goods_search.php?", browser.call_args.args[0])
            self.dialog.submit_request("첫 번째 술 데일리샷에서 찾아줘")
            self.assertIn("dailyshot.co/m/search/result?", browser.call_args.args[0])
            self.dialog.submit_request("이 술 네이버에서 검색해줘")
            self.assertEqual(browser.call_count, 3)
            self.assertIn("전통주 분류", self.dialog.reply.set.call_args.args[0])
            self.dialog.submit_request("네이버에서 감홍로 40도 검색해줘")
            self.assertEqual(browser.call_count, 4)
            self.assertEqual(self.dialog.matches[self.dialog.listing.curselection()[0]].catalog_id, "gamhongro-40")

    def test_retailer_request_needs_a_product_and_never_sends_arbitrary_input(self):
        with patch("retailer_ui.webbrowser.open_new_tab") as browser:
            self.dialog.submit_request("키햐에서 검색해줘")
            self.dialog.submit_request("미국 맥주 추천해줘")
            self.dialog.submit_request("데일리샷에서 검색해줘")
            self.dialog.submit_request("2번")
            self.dialog.submit_request("네이버에서 내 개인 메모 검색해줘")
            browser.assert_not_called()
            with patch.object(self.dialog, "open_retailers") as show:
                self.dialog.submit_request("판매처 보여줘")
                show.assert_called_once()
            browser.side_effect = OSError("no browser")
            self.dialog.submit_request("키햐에서 검색해줘")
            self.assertIn("열지 못했습니다", self.dialog.reply.set.call_args.args[0])

    def test_discovery_budget_reason_price_and_recommendation_after_a_tasting(self):
        with TemporaryDirectory() as directory:
            book = Notebook(Path(directory) / "fiction.sqlite3")
            book.save(Note("2026-03-01", "가상 시음주", "감귤 향이 좋았다."))
            price = BottlePrice(35000, 500, "가상 매장", "https://example.org/shop", date.today().isoformat(), True)
            beer = replace(self.beer, price=price)
            gin = replace(self.other_gin, price=replace(price, krw=57000))
            self.dialog.products = [beer, gin]
            self.dialog.notebook = book
            self.dialog.submit_request("내 시음 기록을 보고 아직 안 마신 술을 5만원 이하로 추천해줘")
            self.assertEqual(self.dialog.matches, [beer])
            self.assertIn("35,000원", self.dialog.listing.rows[0])
            self.dialog.submit_request("왜 추천했어?")
            self.dialog.detail.yview.assert_called_with("recommendation_reason")
            self.assertNotIn("가상 시음주", self.dialog.discoveries[beer.key].evidence_text())
            detail = self.dialog.render.call_args.kwargs["evidence"]
            self.assertIn("2026-03-01 · 가상 시음주", detail.evidence_text())
            self.dialog.submit_request("가격은?")
            self.assertIn("35,000원 / 500mL", self.dialog.reply.set.call_args.args[0])
            self.dialog.submit_request("예산 6만원")
            self.assertEqual(self.dialog.matches, [beer, gin])
            self.dialog.submit_request("가격대가 어떻게 돼?")
            self.assertIn("35,000~57,000원", self.dialog.reply.set.call_args.args[0])
            self.dialog.submit_request("그중에서 핀란드 진")
            self.assertEqual(self.dialog.matches, [gin])
            book.save(Note("2026-04-01", gin.name, "시음했다."))
            self.dialog.submit_request("마셔 본 적 없는 술 중에서 한 병에 6만원 이하로 좁혀줘")
            self.assertEqual(self.dialog.matches, [beer])

    def test_exclusion_filters_producer_tags_and_keeps_scope_through_clarification(self):
        with TemporaryDirectory() as directory:
            d = self.dialog
            d.notebook = Notebook(Path(directory) / "exclusion.sqlite3")
            d.notebook.save(Note("2026-03", "가상 시음주", "감귤 향이 좋았다."))
            quote = BottlePrice(35000, 500, "가상 매장", "https://example.org", date.today().isoformat(), True)
            mixed = replace(d.products[0], flavor_tags=("감귤", "솔향"), price=quote)
            plain = replace(self.beer, price=quote, ingredient_tags=("솔향",))
            costly = replace(self.other_gin, price=replace(quote, krw=60000))
            d.products = [mixed, plain, costly]
            d.submit_request("내 기록 보고 아직 안 마신 술 5만원 이하로 추천해줘")
            self.assertEqual(d.matches, [mixed, plain])
            reason = d.discoveries[plain.key].evidence_text()
            d.submit_request("그중에서 솔향이 있는 술은 빼고 추천해줘")
            self.assertIn("미표기", d.reply.set.call_args.args[0])
            self.assertEqual(d.matches, [plain])
            for query in ("그중에서 모르는 향 제외", "그중에서 솔향이 없는 술", "그중에서 6만원 이상",
                          "그중에서 9~3만원", "그중에서 더 저렴한 걸로", "그중에서 5만원대 초반"):
                d.submit_request("1번")
                if "더 저렴" in query:
                    d.listing.selection_clear(0, "end")
                d.submit_request(query)
                self.assertIn("직전 후보", d.reply.set.call_args.args[0])
                self.assertEqual(d.matches, [plain])
                self.assertEqual(d.discovery_bounds, (0, 50000))
                self.assertEqual(d.discoveries[plain.key].evidence_text(), reason)
                self.assertFalse(d.listing.curselection())
            d.submit_request("예산 7만원")
            self.assertEqual(d.matches, [plain, costly])
            d.submit_request("그중에서 미국 맥주")
            self.assertEqual(d.matches, [plain])
            d.submit_request("그중에서 솔향 나는 술")
            self.assertEqual(d.matches, [])
            self.assertEqual(d.discoveries, {})
            d.submit_request("아직 안 마신 술 추천해줘")
            self.assertEqual(d.matches, d.products)
            self.assertEqual(d.excluded, ())
            self.assertIsNone(d.discovery_bounds)

    def test_demo_exclusion_and_follow_up_with_no_api(self):
        with demo_notebook() as book, patch("freellmapi.http.client.HTTPConnection") as network:
            d = self.dialog
            d.notebook, d.products = book, load_catalog()
            d.submit_request("내 기록 보고 아직 안 마신 술 추천해줘")
            previous = {key: item.evidence_text() for key, item in d.discoveries.items()}
            self.assertEqual(len(previous), 4)
            d.submit_request("그중에서 솔향이 있는 술은 빼고 추천해줘")
            self.assertEqual(previous, {k: item.evidence_text() for k, item in d.discoveries.items()})
            d.submit_request("그중에서 감귤 향 나는 술 추천해줘")
            self.assertEqual(len(d.matches), 3)
            d.submit_request("1번")
            selected = d.matches[0]
            evidence = d.discoveries.copy()
            d.submit_request("가격 낮은 순으로")
            self.assertEqual(len(d.matches), 3)
            self.assertEqual(d.matches[0].catalog_id, "gorilla-busan-pale-ale")
            self.assertEqual(d.matches[d.listing.curselection()[0]], selected)
            self.assertEqual(d.discoveries, evidence)
            self.assertEqual(d.excluded, ("솔향",))
            d.submit_request("예산 5만원")
            self.assertEqual({p.catalog_id for p in d.matches}, {"kyro-gin", "gorilla-busan-pale-ale"})
            d.submit_request("그중에서 4만원 이상")
            self.assertEqual([p.catalog_id for p in d.matches], ["kyro-gin"])
            self.assertEqual(d.discovery_bounds, (40000, 50000))
            network.assert_not_called()

    def test_sort_reorders_only_current_candidates_and_keeps_followups_safe(self):
        with demo_notebook() as book:
            d = self.dialog
            d.notebook, d.products = book, load_catalog()
            d.submit_request("아직 안 마신 감귤 향 나는 술 5만원 이하 추천해줘")
            d.submit_request("그중에서 솔향은 빼줘")
            pool = d.discovery_pool
            d.submit_request("가격 낮은 순으로")
            d.submit_request("1번")
            first = d.matches[0]
            d.submit_request("그중에서 가격 높은 순으로 정렬해줘")
            self.assertEqual([p.price.krw for p in d.matches], [46000, 5000])
            self.assertEqual(d.listing.curselection(), (1,))
            self.assertIs(d.discovery_pool, pool)
            self.assertEqual(d.discovery_bounds, (0, 50000))
            with patch("app.show_recommendation") as card:
                d.submit_request("왜 이 술이야?")
                card.assert_called_once()
                self.assertIs(card.call_args.args[0], d)
                self.assertEqual(card.call_args.args[1].summary, d.discoveries[first.key])
                self.assertEqual(card.call_args.args[1].product, first)
            before = list(d.matches)
            for query in ("인기순으로", "평점순으로 정렬해줘", "조금 더 상큼한 건?"):
                d.submit_request(query)
                self.assertEqual(d.matches, before)
                self.assertEqual(set(d.discoveries), {p.key for p in before})
                self.assertIn("직전 후보", d.reply.set.call_args.args[0])
                self.assertEqual(d.discovery_bounds, (0, 50000))
                self.assertFalse(d.listing.curselection())
            d.submit_request("그중에서 이탈리아 와인")
            self.assertFalse(d.matches)
            self.assertFalse(d.discoveries)
            d.submit_request("가격 낮은 순으로")
            self.assertFalse(d.matches)

    def test_stale_missing_and_unavailable_quotes_are_last_in_both_directions(self):
        d = self.dialog
        price = BottlePrice(5000, 355, "가상", "https://example.org", date.today().isoformat(), True)
        stale = replace(price, checked_on=(date.today() - timedelta(days=31)).isoformat())
        d.products = [replace(self.beer, name=f"Ale {i}", price=quote)
                      for i, quote in enumerate((None, stale, price, replace(price, available=False),
                                                 replace(price, krw=8000)))]
        d.notebook.flavor_summary.return_value = [FlavorSummary("감귤", (), {}, {"좋았음": 1})]
        d.submit_request("내 취향에 맞는 맥주")
        for order, indices in (("가격 내림차순", [4, 2, 0, 1, 3]), ("저렴한 순으로", [2, 4, 0, 1, 3])):
            d.submit_request(order)
            self.assertEqual(d.matches, [d.products[i] for i in indices])
            self.assertEqual([row.product for row in d.preference_matches], d.matches)
            self.assertFalse(d.listing.curselection())

    def test_unit_price_in_preview_search_followups_and_direct_import(self):
        with demo_notebook() as book:
            d = self.dialog
            d.notebook, d.products = book, load_catalog()
            phrase = "100mL당 2천원 이하 감귤 향 나는 국내 맥주"
            fields = dict(country="한국", category="맥주", include=["감귤"], exclude=[])
            with patch("freellmapi._complete", return_value=fields):
                preview = suggest_query(phrase, Settings("test-only"))
            for query in (phrase, preview):
                d.submit_request(query)
                self.assertEqual([p.catalog_id for p in d.matches], ["gorilla-busan-pale-ale"])
                self.assertEqual(d.discovery_bounds, UnitBudget(0, 2000))
                self.assertIn("100mL당 약 1,408원", d.listing.rows[0])
                self.assertIn("100mL당", d.status.set.call_args.args[0])
            with patch("app.show_direct_routes") as show:
                d.submit_request("이 술 직구 총액 계산해줘")
                self.assertIsNone(show.call_args.kwargs["bounds"])
            for query in ("그중에서 한 병 3천원 이하", "그중에서 2병 4천원 이하", "그중에서 100mL당 3천원 이상"):
                d.submit_request(query)
                self.assertIn("직전 후보", d.reply.set.call_args.args[0])
                self.assertEqual(len(d.matches), 1)
                self.assertEqual(d.discovery_bounds, UnitBudget(0, 2000))
            d.submit_request("그중에서 100mL당 1408원 초과")
            self.assertEqual(len(d.matches), 1)
            d.submit_request("그중에서 100mL당 1409원 이상")
            self.assertFalse(d.matches)
            d.submit_request("예산 5천원")
            self.assertEqual(len(d.matches), 1)
            self.assertEqual(d.discovery_bounds, (0, 5000))

    def test_one_offer_must_meet_all_bounds_and_budget_replacement_restores_only_matching_category(self):
        with TemporaryDirectory() as directory:
            d = self.dialog
            d.notebook = Notebook(Path(directory) / "bounds.sqlite3")
            d.notebook.save(Note("2026-03", "가상 시음주", "감귤 향이 좋았다."))
            small = BottlePrice(35000, 375, "가상 A", "https://example.org", date.today().isoformat(), True)
            large = replace(small, ml=700, krw=56000)
            split = replace(self.beer, price=small, other_prices=(large,))
            exact = replace(self.beer, name="Exact", price=replace(large, krw=50000))
            costly = replace(self.beer, name="Costly", price=large)
            d.products = [split, exact, costly, replace(self.other_gin, price=small)]
            d.submit_request("아직 안 마신 맥주 5만원 이하 추천해줘")
            d.submit_request("그중에서 4만원 이상")
            self.assertEqual(d.discovery_bounds, (40000, 50000))
            self.assertEqual(d.matches, [exact])
            d.submit_request("가격은?")
            self.assertIn("50,000원 / 700mL", d.reply.set.call_args.args[0])
            d.submit_request("예산 7만원")
            self.assertEqual(d.matches, [split, exact, costly])
            d.submit_request("그중에서 4만원 초과 5만원 미만")
            self.assertEqual(d.discovery_bounds, (40001, 49999))
            self.assertFalse(d.matches)
            d.submit_request("예산 해제")
            self.assertEqual(d.matches, [split, exact, costly])
            d.submit_request("2번")
            d.submit_request("더 저렴한 걸로")
            self.assertEqual(d.matches, [split])

    def test_refresh_reuses_budget_removes_tasted_product_and_never_transfers_selection(self):
        with TemporaryDirectory() as directory:
            d = self.dialog
            d.notebook = Notebook(Path(directory) / "refresh.sqlite3")
            d.notebook.save(Note("2026-03", "가상 시음주", "감귤 향이 좋았다."))
            price = BottlePrice(35000, 500, "가상 매장", "https://example.org", date.today().isoformat(), True)
            d.products = [replace(p, price=price) for p in (self.beer, self.other_gin, self.gin)]
            d.submit_request("아직 안 마신 술 5만원 이하 추천해줘")
            d.submit_request("1번")
            d.start_tasting, d.withdraw = Mock(return_value=True), Mock()
            d.submit_request("마셔보니 솔향이 좋았다. 직구 가격은 비쌌다.")
            d.start_tasting.assert_called_once_with(d.products[0], "솔향이 좋았다. 직구 가격은 비쌌다.")
            self.assertEqual(d.notebook.interests(), [])
            d.notebook.save(Note("2026-04", self.beer.korean_name, "솔향이 좋았다."), product=d.products[0])
            d.submit_request("다시 추천해줘")
            self.assertEqual(d.matches, d.products[1:])
            self.assertFalse(d.listing.curselection())
            self.assertEqual(d.discovery_bounds, (0, 50000))
            d.submit_request("2번")
            with patch("app.show_recommendation") as show:
                d.submit_request("왜 이 술이야?")
                show.assert_called_once()
                self.assertIs(show.call_args.args[0], d)
                self.assertEqual(show.call_args.args[1].summary, d.discoveries[self.gin.key])
                self.assertEqual(show.call_args.args[1].product.key, self.gin.key)
            d.notebook.save(Note("2026-05", "다른 시음", "솔향이 좋았다."))
            d.refresh_discovery()
            self.assertEqual(d.listing.curselection(), (0,))
            self.assertEqual(d.matches[0].key, self.gin.key)

    def test_range_reply_reports_a_qualifying_offer_after_compound_won_followup(self):
        with TemporaryDirectory() as directory:
            book = Notebook(Path(directory) / "offers.sqlite3")
            book.save(Note("2026-03-01", "가상 시음주", "감귤 향이 좋았다."))
            small = BottlePrice(35000, 375, "가상 A", "https://example.org/a", date.today().isoformat(), True)
            large = replace(small, krw=49000, ml=700, shop="가상 B", edition="배치 2")
            for quote in (small, large, replace(small, krw=29000, bottles=2)):
                book.save_bottle_price(self.beer, quote)
            self.dialog.notebook = book
            self.dialog.products = book.catalog_with_prices([self.beer])
            self.dialog.submit_request("아직 안 마신 맥주 3만 5천원 이하로 추천해줘")
            self.assertIn("35,000원 / 375mL", self.dialog.listing.rows[0])
            self.dialog.submit_request("예산 4만 5천원부터 5만원까지")
            self.assertIn("49,000원 / 700mL", self.dialog.listing.rows[0])
            with patch("retailer_ui.webbrowser.open_new_tab", return_value=True):
                self.dialog.submit_request("가상 라거 키햐에서 검색해줘")
            self.assertTrue(self.dialog.discovery_mode)
            self.dialog.submit_request("가격은?")
            response = self.dialog.reply.set.call_args.args[0]
            for term in ("49,000원", "가상 B", "배치 2"):
                self.assertIn(term, response)

    def test_personal_recommendations_apply_country_category_and_positive_feedback(self):
        local = replace(self.beer, country="한국")
        mixed = replace(local, name="Mixed", korean_name="가상 혼합", flavor_tags=("감귤", "솔향"))
        disliked = replace(local, name="Pine", korean_name="가상 솔맥주", flavor_tags=("솔향",))
        self.dialog.products.extend([local, mixed, disliked, replace(self.other_gin, country="한국")])
        liked = FlavorSummary("감귤", (), {}, {"좋았음": 1})
        self.dialog.notebook.flavor_summary.return_value = [liked, FlavorSummary("솔향", (), {}, {"아쉬웠음": 1})]
        for request in ("내 취향에 맞는 국내 맥주 추천해줘", "국내 맥주 중에서 내 취향에 맞는 술 추천해줘"):
            with self.subTest(request=request):
                self.dialog.submit_request(request)
                self.assertEqual(self.dialog.matches, [local])
                [row] = self.dialog.preference_matches
                self.assertEqual(row.product, local)
                [profile] = row.matches
                self.assertEqual((profile.descriptor, profile.preference_counts), ("감귤", {"좋았음": 1}))
                self.assertFalse(hasattr(profile, "tastings"))
        with TemporaryDirectory() as directory:
            self.dialog.notebook = Notebook(Path(directory) / "fiction.sqlite3")
            self.dialog.notebook.save(Note("2026-03-01", "가상 시음주", "감귤 향이 좋았다."))
            self.dialog.submit_request("내 취향에 맞는 1만원 이하 국내 맥주 추천해줘")
        self.assertEqual(self.dialog.matches, [])
        self.assertIn("가격", self.dialog.reply.set.call_args.args[0])
        self.assertEqual(self.dialog.listing.curselection(), ())

    def test_narrowed_preference_evidence_is_for_the_selected_product_and_new_search_resets_it(self):
        citrus = FlavorSummary("감귤", (), {}, {"좋았음": 1})
        pine = FlavorSummary("솔향", (), {}, {"좋았음": 1})
        self.dialog.notebook.flavor_summary.return_value = [citrus, pine]
        self.dialog.submit_request("내 취향에 맞는 술 추천해줘")
        self.dialog.submit_request("그중에서 미국 맥주")
        self.dialog.submit_request("그중에서 감귤 향이 나는 걸로")
        self.assertEqual(self.dialog.matches, [self.beer])
        with patch("app.show_flavor_summary") as show:
            self.dialog.submit_request("왜 추천했어?")
            show.assert_called_once_with(self.dialog, (citrus,), title=f"{self.beer.korean_name} · 내 시음 근거")
            self.dialog.submit_request("감귤 향이 나는 핀란드 진")
            self.assertEqual(self.dialog.matches, [self.other_gin])
            self.assertEqual(self.dialog.preference_matches, [])
            self.dialog.submit_request("왜 추천했어?")
            self.assertEqual(show.call_count, 1)

    def test_unsupported_refinement_retains_scope_but_clears_selection(self):
        self.dialog.submit_request("미국 맥주")
        previous = list(self.dialog.matches)
        self.dialog.submit_request("첫 번째")
        self.dialog.submit_request("그중에서 1만원 이하")
        self.assertEqual(self.dialog.matches, previous)
        self.assertIn("가격", self.dialog.reply.set.call_args.args[0])
        self.assertFalse(self.dialog.listing.curselection())
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_not_called()
        self.dialog.submit_request("그중에서 솔향 나는 걸로")
        self.assertEqual(self.dialog.matches, [previous[0]])

    def test_release_search_filters_the_detail_and_followup_history(self):
        from catalog import load_catalog
        self.dialog.products = load_catalog()
        self.dialog.conversational = True
        for query, label in (("킬호만 419/2007 찾아줘", "Comraich Batch 1"), ("스톤 단종", "Stone Ruination IPA 오리지널")):
            self.dialog.submit_request(query)
            [product] = self.dialog.matches
            [release] = self.dialog.visible_releases(product)
            self.assertEqual(release.label, label)
            with patch("app.show_release_history") as show:
                self.dialog.open_releases()
                show.assert_called_once_with(self.dialog, product, (release,))
        self.dialog.submit_request("킬호만 419/2007")
        self.dialog.submit_request("그중에서 배치 2")
        self.assertFalse(self.dialog.matches)

    def test_personal_followup_only_considers_current_candidates(self):
        self.dialog.notebook.flavor_summary.return_value = [FlavorSummary("감귤", (), {}, {"좋았음": 1})]
        self.dialog.submit_request("미국 맥주")
        self.dialog.submit_request("그중에서 내 취향에 맞는 술 추천해줘")
        self.assertEqual(self.dialog.matches, [self.beer])
        self.dialog.submit_request("그중에서 핀란드 진")
        self.assertEqual(self.dialog.matches, [])
        self.dialog.submit_request("그중에서 내 취향에 맞는 술 추천해줘")
        self.assertEqual(self.dialog.matches, [])
        self.assertEqual(self.dialog.preference_matches, [])

    def test_ambiguous_name_preserves_matching_evidence_for_a_numbered_followup(self):
        liked = FlavorSummary("감귤", (), {}, {"좋았음": 2})
        self.dialog.notebook.flavor_summary.return_value = [liked, FlavorSummary("솔향", (), {}, {"좋았음": 1})]
        self.dialog.submit_request("내 취향에 맞는 술 추천해줘")
        self.dialog.submit_request("가상 보여줘")
        self.assertEqual(self.dialog.matches, [self.dialog.products[0], self.gin, self.beer])
        self.dialog.submit_request("세 번째")
        with patch("app.show_flavor_summary") as show:
            self.dialog.submit_request("왜 추천했어?")
            show.assert_called_once_with(self.dialog, (liked,), title=f"{self.beer.korean_name} · 내 시음 근거")

    def test_no_match_or_uncertain_request_cannot_save_an_earlier_product(self):
        for request in ("미국 럼", "가격 1만원 이하인 술"):
            with self.subTest(request=request):
                self.dialog.submit_request("맥주 추천해줘")
                self.dialog.submit_request("2번")
                self.dialog.submit_request(request)
                self.assertEqual(self.dialog.matches, [])
                self.dialog.submit_request("관심 목록에 담아줘")
                self.dialog.notebook.save_interest.assert_not_called()

    def test_one_sentence_can_name_the_candidate_to_save(self):
        self.dialog.submit_request("미국 맥주")
        self.dialog.submit_request("첫 번째 보여줘")
        self.dialog.submit_request("두 번째 술을 관심 목록에 담아 줘")
        self.dialog.notebook.save_interest.assert_called_once_with(self.beer)
        self.dialog.notebook.save_interest.reset_mock()
        self.dialog.submit_request("가상 제품을 관심 목록에 담아줘")
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_not_called()

    def test_out_of_range_followup_clears_previous_selection_before_save(self):
        self.dialog.submit_request("미국 맥주")
        self.dialog.submit_request("두 번째")
        self.dialog.submit_request("99번")
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_not_called()
        self.dialog.submit_request("2번")
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_called_once_with(self.beer)

    def test_ingredient_followup_is_read_only_and_only_shows_the_selected_producers_ingredients(self):
        local = replace(self.beer, country="한국", name="Korean Hops Ale", korean_name="가상 한국 에일",
                        ingredient_tags=("시트라 홉",), flavor_tags=("복숭아",))
        self.dialog.products = [self.beer, local]
        self.dialog.submit_request("맥주 추천해줘")
        self.dialog.submit_request("원재료 알려줘")
        self.assertIn("먼저", self.dialog.reply.set.call_args.args[0])
        self.assertEqual(self.dialog.listing.curselection(), ())

        self.dialog.submit_request("두 번째 술 원재료 알려줘")
        self.assertEqual(self.dialog.listing.curselection(), (1,))
        answer = self.dialog.reply.set.call_args.args[0]
        for public_field in (local.korean_name, "부분 목록", "시트라 홉", local.producer, local.checked_on):
            self.assertIn(public_field, answer)
        self.assertNotIn("복숭아", answer)
        self.dialog.detail.yview.assert_called_with("producer_evidence")

        self.dialog.submit_request("가상 라거 원재료 알려줘")
        self.assertEqual(self.dialog.listing.curselection(), (0,))
        self.assertIn("확인한 원재료 표기가 없", self.dialog.reply.set.call_args.args[0])
        self.assertNotIn("맥아", self.dialog.reply.set.call_args.args[0])
        self.assertEqual(self.dialog.matches, [self.beer, local])
        self.assertEqual(self.dialog.notebook.mock_calls, [])

    def test_ambiguous_ingredient_question_clears_stale_target_before_saving(self):
        self.dialog.submit_request("미국 맥주")
        self.dialog.submit_request("첫 번째")
        self.assertEqual(self.dialog.listing.curselection(), (0,))
        self.dialog.submit_request("가상 원재료 알려줘")
        self.assertEqual(self.dialog.listing.curselection(), ())
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_not_called()


class TastingDraftTests(unittest.TestCase):
    draft = "마셔보니 감귤 향이 좋고 솔향은 아쉬웠어"

    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk 화면을 열 수 없습니다. {error}")
        root.withdraw()
        session = demo_notebook()
        self.book = session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.addCleanup(root.destroy)
        self.home = App(root, self.book, demo=True)
        self.initial = self.book.search()

    def ask(self, text):
        self.home.request_text.set(text)
        self.home.ask_for_drink()
        self.home.request_window.withdraw()
        return self.home.request_window

    def test_home_draft_survives_no_results_and_switch_refusal_until_button_handoff(self):
        d = self.ask(self.draft)
        self.assertEqual(self.home.request_text.get(), self.draft)
        d.request_text.set("아직 안 마신 술 추천해줘")
        d.send_request()
        d.select_candidate(0)
        self.home.body.insert("1.0", "저장 전 메모")
        old = self.home.form_note()
        with patch("app.messagebox.askyesno", return_value=False) as confirm:
            self.ask(self.draft)
            confirm.assert_called_once()
        self.assertEqual(self.home.form_note(), old)
        self.assertEqual(self.home.request_text.get(), self.draft)
        with patch("app.messagebox.askyesno", return_value=True):
            d.taste_button.invoke()
        self.assertEqual(self.home.request_text.get(), "")
        self.assertEqual(self.home.form_note().body, self.draft.split(" ", 1)[1])
        self.assertEqual(self.home.pending_product.key, d.matches[0].key)
        self.assertEqual(self.book.search(), self.initial)

    def test_results_draft_returns_after_numbered_selection_and_is_only_consumed_on_success(self):
        d = self.ask("아직 안 마신 술 추천해줘")
        d.request_text.set(self.draft)
        d.send_request()
        self.assertEqual(d.request_text.get(), self.draft)
        d.request_text.set("2번")
        d.send_request()
        self.assertEqual(d.request_text.get(), self.draft)
        self.home.body.insert("1.0", "기존 기록")
        old = self.home.form_note()
        with patch("app.messagebox.askyesno", return_value=False) as confirm:
            d.send_request()
            confirm.assert_called_once()
        self.assertEqual(d.request_text.get(), self.draft)
        self.assertEqual(self.home.form_note(), old)
        with patch("app.messagebox.askyesno", return_value=True):
            d.send_request()
        self.assertEqual(d.request_text.get(), "")
        self.assertEqual(self.home.pending_product.key, d.matches[1].key)
        self.assertEqual(self.home.form_note().body, self.draft.split(" ", 1)[1])
        self.assertEqual(self.book.search(), self.initial)


if __name__ == "__main__":
    unittest.main()
