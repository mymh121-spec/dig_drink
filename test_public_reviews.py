import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from app import App
from catalog import BottlePrice, load_catalog, review_edition_relation
from demo import demo_notebook
from discovery import Tasting, discover
from notebook import Note, Observation
from public_review_ui import comparison_sections, recommendation_sections


class PublicReviewTests(unittest.TestCase):
    def test_displayed_preference_uses_each_flavors_votes_not_the_whole_rank(self):
        products = {p.catalog_id: p for p in load_catalog()}
        wine = products["saracco-moscato-dasti"]
        source = products["sierra-nevada-pale-ale"]
        feedback = [("복숭아", "좋았음"), ("복숭아", "아쉬웠음"), ("복숭아", "아쉬웠음"),
                    ("오렌지", "좋았음"), ("오렌지", "좋았음")]
        rows = [Tasting(Note("2026-03", source.name, "가상 시음", f"배치 {i}"), "시연", source.key,
                        [(term, "느꼈음", vote)]) for i, (term, vote) in enumerate(feedback, 1)]
        [hit] = discover([wine], rows, catalog=products.values())
        self.assertEqual(hit.matching_terms(), ("오렌지",))
        left, center, right = ("\n".join(part) for part in recommendation_sections(hit))
        self.assertIn("복숭아 · 좋았음 1회 · 아쉬웠음 2회", left)
        self.assertIn("오렌지 · 좋았음 2회", left)
        self.assertIn("선호와 일치 · 오렌지", center)
        self.assertNotIn("내 선호와 같은 표현 · 복숭아", right)
        self.assertIn("복숭아", right)  # Keep the words attributed to the reviewer.

    def test_deduplicated_flavors_and_retastings_must_agree_before_labeling(self):
        wine = next(p for p in load_catalog() if p.catalog_id == "saracco-moscato-dasti")
        rows = [Tasting(Note("2026-03", "가상", text, batch), "시연", "id:prior")
                for batch, text in (("배치 1", "복숭아가 좋았다. 복숭아가 좋았다."),
                                    ("Batch 1", "복숭아가 좋았다."), ("배치 2", "복숭아가 싫었다."),
                                    ("배치 3", "오렌지가 좋았다."), ("배치 4", "단맛은 좋았고 단맛은 싫었다."))]
        [hit] = discover([wine], rows)
        self.assertEqual(hit.matching_terms(), ("오렌지",))
        self.assertIn("복숭아 · 좋았음 2회 · 아쉬웠음 1회", hit.evidence_text())
        self.assertIn("단맛 · 한 시음에서 엇갈림 1회", hit.evidence_text())

    def test_bottle_ratings_can_recommend_without_claiming_a_flavor_preference(self):
        wine = next(p for p in load_catalog() if p.catalog_id == "saracco-moscato-dasti")
        [hit] = discover([wine], [Tasting(Note("2026-03", "가상", "복숭아 향\n4/5"), "시연")])
        self.assertFalse(hit.matching_terms())
        self.assertIn("시음 전체 평점", hit.evidence_text())
        self.assertNotIn("내 선호와 같은 표현", "\n".join(recommendation_sections(hit)[2]))

    def test_recommendation_card_compares_candidate_vintage_not_the_source_tasting(self):
        wine = next(p for p in load_catalog() if p.category == "와인" and len(p.reviews) == 2)
        price = BottlePrice(35000, 750, "가상 매장", "https://example.org", "2026-05-05", True,
                            edition="빈티지 2022")
        source = Tasting(Note("2026-06", "다른 술", "한 모금 마셨다. 질감은 부드러웠다.", "빈티지 2024", "식후"),
                         "가상 노트", feedback=[("복숭아", "느꼈음", "좋았음"), ("질감", "느꼈음", "미평가")])
        [hit] = discover([replace(wine, price=price)], [source])
        left, center, right = ("\n".join(part) for part in recommendation_sections(hit))
        for term in (source.note.body, "빈티지 2024", "식후", "좋았음"):
            self.assertIn(term, left)
        self.assertIn("자료 미확인 · 질감", left)
        self.assertNotIn("자료 미확인 · 질감", center)
        for term in (wine.evidence, wine.url, "선호와 일치 · 복숭아"):
            self.assertIn(term, center)
        for term in ("후보와 표기 동일", "내 선호와 같은 표현 · 복숭아", "다른 출시판 시음평 1건", "Jeff Porter"):
            self.assertIn(term, right)
        self.assertNotIn("빈티지 2024", right)
        self.assertNotIn(source.note.body, right)
        self.assertIn("빈티지 2024", "\n".join(recommendation_sections(hit, include_other_editions=True)[2]))

    def test_no_public_review_is_shown_as_a_gap(self):
        gin = next(p for p in load_catalog() if p.catalog_id == "kyro-gin")
        [hit] = discover([gin], [Tasting(Note("2026-01", "가상 맥주", "감귤이 좋았다."), "시연")])
        self.assertIn("등록된 공개 시음평이 없습니다", "\n".join(recommendation_sections(hit)[2]))

    def test_matching_batch_is_compared_and_other_batch_can_be_opened_as_context(self):
        catalogue = {p.catalog_id: p for p in load_catalog()}
        product = catalogue["kilchoman-comraich"]
        with demo_notebook() as book:
            interest = next(i for i in book.interests() if i.product_key == product.key)
            [(note_id, note)] = book.interest_tastings(interest.id)
            observations = [obs for _, obs in book.tasting_feedback(note_id)[0]]
            before = book.path.read_bytes()
            default = "\n".join(comparison_sections(note, observations, product)[2])
            expanded = "\n".join(comparison_sections(note, observations, product, include_other_editions=True)[2])
            self.assertIn("Comraich Batch 2 · 내 기록과 표기 동일", default)
            self.assertIn("배  ｜  내 감지 못 느꼈음", default)
            self.assertNotIn(product.reviews[0].summary, default)
            self.assertIn(product.reviews[0].summary, expanded)
            self.assertNotIn("체리  ｜  내 감지", expanded)
            self.assertEqual(book.path.read_bytes(), before)

    def test_vintage_is_not_inferred_from_tasting_year_or_review_issue_date(self):
        product = next(p for p in load_catalog() if p.catalog_id == "saracco-moscato-dasti")
        note = Note("2024-02", product.korean_name, "가상 기록", "2022년산")
        reviews = comparison_sections(note, [], product)[2]
        self.assertIn(product.reviews[0].url, reviews)
        self.assertNotIn(product.reviews[1].url, reviews)
        unknown = comparison_sections(replace(note, edition=""), [], product)[2]
        self.assertTrue(all(r.url in unknown for r in product.reviews))
        self.assertFalse(any("내 감지" in line for line in unknown))
        self.assertFalse(any("표기 동일" in line for line in unknown))

    def test_release_relation_preserves_identifier_type_and_all_qualifiers(self):
        p = next(p for p in load_catalog() if p.catalog_id == "kilchoman-comraich")
        for left, right, expected in (
                ("배치 1번", "Comraich Batch 1", "표기 동일"), ("batch no. １０", "배치 1", "표기 다름"),
                ("Kilchoman Comraich Batch 2", "배치 2", "표기 동일"),
                ("Comraich Batch 10", "Comraich Batch 1", "표기 다름"),
                ("다른 시리즈 Batch 2", "Comraich Batch 2", "표기 미확인"),
                ("캐스크 번호 210", "Cask #210", "표기 동일"), ("캐스크 210", "Cask 211", "표기 다름"),
                ("캐스크 0210", "Cask 210", "표기 미확인"), ("캐스크 1", "배치 1", "표기 미확인"),
                ("캐스크 146/2007", "Comraich Batch 1", "표기 미확인"), ("2007", "빈티지 2007", "표기 미확인"),
                ("Cask strength", "Cask 210", "표기 미확인"),
                ("배치 1 · 캐스크 210", "Cask 210 / Batch 1", "표기 동일"),
                ("배치 1/캐스크 146/2007", "Cask 146/2007 · Batch 1", "표기 동일"),
                ("배치 1 · 캐스크 210", "Batch 1", "표기 미확인"),
                ("배치 1 · 캐스크 210", "Batch 1 / Cask 211", "표기 다름")):
            with self.subTest(left=left, right=right):
                self.assertEqual(review_edition_relation(p, left, right), expected)

    def test_saved_tasting_opens_its_review_without_writing_feedback(self):
        with demo_notebook() as notebook:
            interest = notebook.interests()[0]
            [(note_id, note)] = notebook.interest_tastings(interest.id)
            app = object.__new__(App)
            app.root, app.status = Mock(), Mock()
            app.notebook, app.open_id, app.open_note = notebook, note_id, note
            before = notebook.path.read_bytes()
            with patch("app.show_public_comparison") as show:
                app.compare_public()
            _, saved, records, product = show.call_args.args
            left, producer, reviews = comparison_sections(saved, records, product)
            self.assertIn(note.body, left)
            self.assertIn(product.evidence, producer)
            self.assertIn("Lauren Buzzeo", "\n".join(reviews))
            self.assertIn("솔향  ｜  내 감지 미기록", "\n".join(reviews))
            self.assertEqual(notebook.path.read_bytes(), before)

    def test_compares_only_explicit_perception_and_preserves_multiple_sources(self):
        product = next(p for p in load_catalog() if p.catalog_id == "sierra-nevada-pale-ale")
        note = Note("2026-05", product.name, "자몽 껍질을 떠올렸다", "배치 A", "식후")
        records = [Observation("솔향", "못 느꼈음", source_text="솔향이 났다", source_url="https://example.org/1"),
                   Observation("솔향", source_text="솔향이 은은했다", source_url="https://example.org/2"),
                   Observation("송진")]
        left, _, reviews = comparison_sections(note, records, product)
        self.assertIn(note.body, left)
        for term in ("솔향  ｜  내 감지 못 느꼈음", "자몽 껍질  ｜  내 감지 미기록", "송진  ｜  내 감지 미평가",
                     "https://example.org/1", "https://example.org/2"):
            self.assertIn(term, "\n".join(reviews))
        records.append(Observation("솔향", "느꼈음"))
        self.assertIn("내 감지 응답 혼재", "\n".join(comparison_sections(note, records, product)[2]))

    def test_unlinked_legacy_note_only_shows_its_own_saved_source(self):
        note = Note("2026-03", "Sierra Nevada Pale Ale", "내 기록")
        record = Observation("솔향", source_text="시음자가 남긴 요약", source_url="https://example.org/note")
        _, producer, reviews = comparison_sections(note, [record], None)
        self.assertIn("연결", producer[0])
        self.assertIn(record.source_text, reviews)
        self.assertNotIn("Wine Enthusiast", "\n".join(reviews))
        self.assertIn("등록된 공개 시음평이 없습니다", comparison_sections(note, [], None)[2][0])
