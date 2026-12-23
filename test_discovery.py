import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import BottlePrice, Product, UnitBudget
from discovery import Tasting, budget_query, combined_budget, discover, history, in_budget, read_journal
from notebook import Note, Notebook, Observation


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.book = Notebook(self.root / "fiction.sqlite3")
        self.product = Product("Fiction Ale", "가상 에일", "가상 양조장", "한국", "맥주",
                               "복숭아 향을 묘사한다.", (), "https://example.org/ale", "2026-03-01",
                               "fiction-ale", flavor_tags=("복숭아",), aliases=("가상 페일에일",))
        self.today = date.today()
        self.quote = BottlePrice(50000, 750, "가상 매장", "https://example.org/bottle",
                                 self.today.isoformat(), True)

    def test_journal_files_are_live_read_only_and_deduplicated_with_notebook(self):
        md = self.root / "가상 시연.md"
        body = "복숭아 향이 좋았다."
        md.write_text("## 2026년 3월 1일 · 가상 사과주\n\n" + body, encoding="utf-8-sig")
        self.book.import_markdown(md.read_text(encoding="utf-8-sig"))
        txt = self.root / "다른 술_260312_180000.txt"
        txt.write_text("복숭아가 맛있었다.", encoding="cp949")
        original = txt.read_bytes()
        self.book.set_recommendation_files([md, txt, txt])
        records = history(self.book)
        self.assertEqual(len(records), 2)
        [result] = discover([self.product], records)
        self.assertIn("2026-03-12 · 다른 술", result.evidence_text())
        self.assertIn(txt.name, result.evidence_text())
        self.assertEqual(txt.read_bytes(), original)
        txt.write_text("복숭아 향이 별로였다.", encoding="utf-16")
        self.assertEqual(discover([self.product], history(self.book)), [])
        self.book.set_recommendation_files([])
        self.assertEqual(len(history(self.book)), 1)

    def test_txt_copy_and_undated_names(self):
        copy = self.root / "가상 와인_260305_123456.txt의 사본.txt"
        copy.write_text("시음 메모", encoding="utf-8")
        self.assertEqual(read_journal(copy), [Note("2026-03-05", "가상 와인", "시음 메모")])
        other = self.root / "가상 진.txt"
        other.write_text("가상 진\n시음 메모", encoding="utf-8")
        self.assertEqual(read_journal(other), [Note("2026-12-01", "가상 진", "시음 메모")])

    def test_editing_an_imported_note_does_not_give_the_original_file_a_second_vote(self):
        md = self.root / "시연.md"
        md.write_text("## 2026년 3월 1일 · 가상 진\n\n복숭아가 좋았다.", encoding="utf-8")
        self.book.import_markdown(md.read_text(encoding="utf-8"))
        self.book.set_recommendation_files([md])
        ident = self.book.discovery_history()[0][0]
        self.book.save(Note("2026-03-01", "가상 진", "복숭아가 별로였다."), ident)
        self.assertEqual([r.note.body for r in history(self.book)], ["복숭아가 별로였다."])

    def test_untried_excludes_ids_and_aliases_and_preserves_distinct_editions(self):
        edition = replace(self.product, catalog_id="fiction-cask-2025", name="Fiction Cask 2025",
                          korean_name="가상 캐스크 2025", aliases=())
        other = replace(edition, catalog_id="fiction-cask-2026", name="Fiction Cask 2026", korean_name="가상 캐스크 2026")
        for label in ("FiCTion-Ale", "가상 페일 에일"):
            records = [Tasting(Note("2026-03", label, "복숭아 향이 좋았다."), "가상 노트")]
            self.assertEqual(discover([self.product], records), [])
        self.book.save(Note("2026-03", "가상 캐스크", "복숭아 향이 좋았다.", edition="2025"))
        interest, _ = self.book.save_interest(self.product)
        self.book.save(Note("2026-03", "내가 붙인 별명", "복숭아 향이 좋았다."), interest_id=interest)
        self.book.save_interest(other)
        self.assertEqual([s.product for s in discover([self.product, edition, other], history(self.book))], [other])

    def test_absent_neutral_or_disliked_flavor_never_counts_as_positive(self):
        for words in ("복숭아 향이 있다.", "복숭아 향이 없어서 좋았다.", "복숭아는 별로였다.",
                      "복숭아를 좋아하지 않는다.", "복숭아가 더 났으면 좋았을 것 같다."):
            with self.subTest(words=words):
                self.assertEqual(discover([self.product], [Tasting(Note("2026-03", "가상 술", words), "가상")]), [])
        ident = self.book.save(Note("2026-03", "가상 진", "복숭아 향이 좋았다."))
        self.book.save_observation(ident, Observation("복숭아", "못 느꼈음", "중립"))
        self.assertEqual(discover([self.product], history(self.book)), [])

    def test_bottle_rating_is_distinguished_from_an_explicit_flavor_preference(self):
        for score in (1, 2, 3, 4, 5):
            note = Note("2026-03", "가상 시음주", f"복숭아 향\n재구매 의사 {score}/5")
            matches = discover([self.product], [Tasting(note, "가상 노트")])
            self.assertEqual(bool(matches), score >= 4)
            if matches:
                self.assertIn("시음 전체 평점", matches[0].evidence_text())

    def test_each_flavor_uses_its_own_assessment_and_an_original_excerpt(self):
        terms = ("사과", "피트", "배", "복숭아", "pine")
        products = [replace(self.product, catalog_id=f"sample-{i}", flavor_tags=(t,)) for i, t in enumerate(terms)]
        for body, expected in (
                ("사과 향은 좋았고 피트 향은 싫었다.", {"사과"}),
                ("사과 향은 났고 피트 향이 좋았다.", {"피트"}),
                ("사과와 배 향이 좋았다.", {"사과", "배"}),
                ("사과, 배 향이 좋았다.", {"사과", "배"}),
                ("사과보다 배 향이 좋았다.", {"배"}),
                ("사과는 별로, 배는 맛있었다.", {"배"}),
                ("배치가 좋았다. pineapple 향이 좋았다.", set()),
                ("복숭아 향을 못 찾았다. 5/5", set()),
                ("복숭아 향이 나지 않아서 싫었다.", set()),
                ("친구는 사과 향이 좋았고 피트도 좋았다. 나는 배가 좋았다.", {"배"}),
                ("리뷰에선 사과가 좋았다는데 나는 피트가 좋았다.", {"피트"}),
                ("사과 향\n\n4/5", set()), ("사과 향 2026/5/5", set())):
            with self.subTest(body=body):
                results = discover(products, [Tasting(Note("2026-03", "가상 기록", body), "가상")])
                self.assertEqual({r.product.flavor_tags[0] for r in results}, expected)
                for r in results:
                    self.assertTrue(all(reason.passage in body for reason in r.reasons))

    def test_contradictory_explicit_feedback_and_bottle_rating_do_not_create_a_preference(self):
        tasting = Tasting(Note("2026-03", "가상 술", "복숭아 향이 좋았다. 4/5"), "가상")
        tasting.feedback = [("복숭아", "느꼈음", "좋았음")] * 2
        [result] = discover([self.product], [tasting])
        self.assertEqual(len(result.reasons), 1)
        self.assertNotIn("시음 전체 평점", result.evidence_text())
        for conflicting in (("복숭아", "못 느꼈음", "미평가"), ("복숭아", "느꼈음", "아쉬웠음")):
            mixed = replace(tasting, feedback=[*tasting.feedback, conflicting])
            self.assertEqual(discover([self.product], [mixed]), [])

    def test_a_negative_clause_is_preserved_as_counterevidence_across_tastings(self):
        bodies = ("복숭아가 좋았다.", "복숭아 향이 좋았고 피트는 싫었다.", "배는 좋았고 복숭아는 싫었다.")
        records = [Tasting(Note("2026-03", f"가상 {i}", body), "가상") for i, body in enumerate(bodies)]
        [result] = discover([self.product], records)
        negative = [reason for reason in result.reasons if not reason.positive]
        self.assertEqual([r.passage for r in negative], ["복숭아는 싫었다."])
        self.assertIn("엇갈린 근거", result.evidence_text())

    def test_linked_retastings_mean_one_vote_per_edition_with_context_and_live_correction(self):
        source = replace(self.product, catalog_id="source", korean_name="가상 원본")
        ids = []
        for i, edition in enumerate(("Batch No. 1", "배치 1", "배치 2", "배치 1")):
            note = Note(f"2026-03-0{i+1}", source.korean_name, "복숭아 향이 좋았다.", edition, f"시음 조건 {i}")
            ident = self.book.save(note, product=source)
            ids.append(ident)
        self.assertEqual(len({self.book.tasting_interest_id(i) for i in ids}), 1)
        dislike = Observation("복숭아", "느꼈음", "아쉬웠음")
        feedback = self.book.save_observation(ids[2], dislike)
        self.book.save_observation(ids[3], Observation("복숭아", "못 느꼈음", "아쉬웠음"))

        def current():
            return discover([self.product, source], history(Notebook(self.book.path)))

        # Two positive tastings in batch 1 cannot overrule one negative in batch 2.
        self.assertEqual(current(), [])
        self.book.save_observation(ids[2], Observation("복숭아", "느꼈음", "좋았음"), feedback)
        [result] = current()
        self.assertEqual((result.release_count, result.ungrouped_count, len(result.reasons)), (2, 0, 3))
        for label in ("시음 3회", "출시판 2개", "평균", "못 느꼈음", "선호 계산 제외", "시음 조건 3"):
            self.assertIn(label, result.evidence_text())
        self.book.save_observation(ids[1], dislike)
        [changed] = current()
        self.assertIn("엇갈린 근거", changed.evidence_text())
        self.assertEqual(len(self.book.search()), 4)

    def test_unconfirmed_releases_are_not_conflated_and_one_tasting_with_two_terms_casts_one_vote(self):
        product = replace(self.product, flavor_tags=("복숭아", "감귤"))
        first = Tasting(Note("2026-03", "가상 술", "복숭아와 감귤 향이 좋았다.", "미확인"), "앱", "id:prior")
        second = replace(first, note=replace(first.note, body="감귤이 싫었다."))
        self.assertFalse(discover([product], [first, second]))
        [result] = discover([product], [first, second, replace(first)])
        self.assertEqual((result.release_count, result.ungrouped_count), (0, 3))

    def test_invalid_candidate_note_creates_no_interest_or_tasting(self):
        for note in (Note("2026-06", "다른 술", "메모"), Note("2026-06", self.product.korean_name, "")):
            with self.assertRaises(ValueError):
                self.book.save(note, product=self.product)
        self.assertEqual(self.book.interests(), [])
        self.assertEqual(self.book.search(), [])

    def test_price_ranges_and_qualifiers_are_inclusive_to_the_won(self):
        for query, expected in (("5만원 이하로", (0, 50000)), ("50,000원 미만", (0, 49999)),
                                ("3~5만원", (30000, 50000)), ("3만원부터 5만원까지", (30000, 50000)),
                                ("5만원대", (50000, 59999)), ("5만 원 초과", (50001, None)),
                                ("예산은 2.5만원", (0, 25000))):
            with self.subTest(query=query):
                self.assertEqual(budget_query(query + " 위스키"), ("위스키", expected))
        with self.assertRaises(ValueError):
            budget_query("6만~3만원")

    def test_only_recent_available_bottles_count_against_budget(self):
        for age, allowed in ((0, True), (30, True), (31, False), (-1, False)):
            quote = replace(self.quote, checked_on=(self.today - timedelta(days=age)).isoformat())
            self.assertEqual(in_budget(replace(self.product, price=quote), (50000, 50000), self.today), allowed)
        for price in (None, replace(self.quote, available=False), replace(self.quote, krw=50001)):
            self.assertFalse(in_budget(replace(self.product, price=price), (0, 50000), self.today))
            self.assertTrue(in_budget(replace(self.product, price=price), None, self.today))

    def test_unit_budget_uses_exact_price_and_one_current_single_bottle_offer(self):
        small = replace(self.quote, krw=4500, ml=250)
        large = replace(self.quote, krw=5000, ml=355)
        pack = replace(large, bottles=3, krw=6000)
        unavailable = replace(large, shop="품절", krw=3000, available=False)
        old = replace(large, shop="과거", krw=3300, checked_on=(self.today - timedelta(days=31)).isoformat())
        for quote in (small, large, pack, unavailable, old):
            self.book.save_bottle_price(self.product, quote)
        [bottle] = self.book.catalog_with_prices([self.product], (0, 5000))
        self.assertEqual(bottle.price, small)
        for query, expected in (("100mL당 2천원 이하", large), ("100mL당 1408원 이하", None),
                                ("100mL당 1408원 초과 1409원 미만", large), ("100mL당 1500원 이상", small),
                                ("100mL당 1800원 초과", None), ("100mL당 1800원 이상 1800원 이하", small)):
            with self.subTest(query=query):
                _, bounds = combined_budget(query)
                self.assertIsInstance(bounds, UnitBudget)
                [product] = self.book.catalog_with_prices([self.product], bounds)
                self.assertEqual(in_budget(product, bounds, self.today), expected is not None)
                if expected:
                    self.assertEqual(product.price, expected)
        for query in ("100mL당 1500원 이상 1500원 미만", "100mL당 1500원 초과 1500원 이하"):
            with self.assertRaises(ValueError):
                combined_budget(query)

    def test_compound_won_in_ranges_caps_and_price_bands(self):
        for request, expected in (("3만 5천원 이하", (0, 35000)), ("예산 3만5천 원", (0, 35000)),
                                  ("2만 5천원부터 3만 5천원까지", (25000, 35000)),
                                  ("3~5만 5천원", (30000, 55000)), ("35,000~4만원", (35000, 40000)),
                                  ("10만원대", (100000, 109999)), ("3.5만원대", (35000, 35999)),
                                  ("3만 5천원대", (35000, 35999)), ("3만 5천 500원 미만", (0, 35499))):
            with self.subTest(request=request):
                self.assertEqual(budget_query(request + " 맥주"), ("맥주", expected))
        self.assertEqual(budget_query("12~15년 위스키 3만 5천원 이하"), ("12~15년 위스키", (0, 35000)))

    def test_offers_keep_branch_volume_edition_and_multipack_separate(self):
        first = replace(self.quote, krw=35000, ml=375, shop="가상 A")
        large = replace(first, ml=700, krw=59000)
        edition = replace(large, edition="배치 2", krw=49000)
        pack = replace(first, bottles=2, krw=30000)
        sold = replace(first, shop="가상 B", available=False)
        for offer in (first, large, edition, pack, sold):
            self.book.save_bottle_price(self.product, offer)
        book = Notebook(self.book.path)
        [default] = book.catalog_with_prices([self.product])
        self.assertEqual(default.price, first)
        self.assertEqual(set(default.observed_prices), {first, large, edition, pack, sold})
        [bounded] = book.catalog_with_prices([default], (45000, 55000))
        self.assertEqual(bounded.price, edition)
        self.assertTrue(in_budget(default, (49000, 49000), self.today))
        self.assertFalse(in_budget(default, (30000, 30000), self.today))
        self.assertIn("100mL당 약 4,000원", pack.description(self.today))
        book.save_bottle_price(default, replace(edition, available=False))
        [updated] = book.catalog_with_prices([bounded], (45000, 55000))
        self.assertFalse(in_budget(updated, (45000, 55000), self.today))
        self.assertEqual(updated.price, first)

    def test_migrating_a_legacy_database_preserves_its_price_and_is_idempotent(self):
        path = self.root / "legacy.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE bottle_prices (product_key TEXT PRIMARY KEY, krw, ml, shop, url, checked_on, available)")
            db.execute("INSERT INTO bottle_prices VALUES (?,?,?,?,?,?,?)",
                       (self.product.key, self.quote.krw, self.quote.ml, self.quote.shop, self.quote.url,
                        self.quote.checked_on, 1))
        for _ in range(2):
            book = Notebook(path)
            [loaded] = book.catalog_with_prices([self.product])
            self.assertEqual(loaded.observed_prices, (self.quote,))
        correction = replace(self.quote, available=False, shop=" 가상   매장 ")
        book.save_bottle_price(loaded, correction)
        [after] = Notebook(path).catalog_with_prices([self.product])
        self.assertEqual(after.observed_prices, (correction,))

    def test_yesterdays_offer_stays_in_history_after_a_sellout(self):
        yesterday = (self.today - timedelta(days=1)).isoformat()
        first = replace(self.quote, checked_on=yesterday)
        self.book.save_bottle_price(self.product, first)
        self.book.save_bottle_price(self.product, replace(self.quote, available=False))
        other = replace(first, shop="이웃 매장", krw=41000)
        self.book.save_bottle_price(self.product, other)
        [loaded] = Notebook(self.book.path).catalog_with_prices([self.product])
        self.assertEqual(loaded.price, other)
        self.assertFalse(in_budget(loaded, (50000, 50000), self.today))
        with closing(sqlite3.connect(self.book.path)) as db:
            rows = db.execute("SELECT checked_on, available FROM price_observations WHERE shop=? ORDER BY checked_on",
                              (self.quote.shop,)).fetchall()
        self.assertEqual(rows, [(yesterday, 1), (self.today.isoformat(), 0)])

    def test_local_price_survives_restart_overrides_bundle_and_rejects_older_writes(self):
        older = replace(self.quote, checked_on=(self.today - timedelta(days=1)).isoformat())
        bundled = replace(self.product, price=older)
        self.book.save_bottle_price(bundled, self.quote)
        reopened = Notebook(self.book.path)
        [loaded] = reopened.catalog_with_prices([bundled])
        self.assertEqual(loaded.price, self.quote)
        for invalid in (older, replace(self.quote, url=""), replace(self.quote, krw=-1),
                        replace(self.quote, checked_on=(self.today + timedelta(days=1)).isoformat())):
            with self.assertRaises(ValueError):
                reopened.save_bottle_price(self.product, invalid)
        reopened.save_bottle_price(bundled, replace(self.quote, available=False))
        [sold_out] = self.book.catalog_with_prices([bundled])
        self.assertFalse(in_budget(sold_out, (0, 50000), self.today))

    def test_missing_connected_file_prevents_incomplete_recommendation(self):
        self.book.set_recommendation_files([self.root / "missing.md"])
        with self.assertRaises(FileNotFoundError):
            history(self.book)
