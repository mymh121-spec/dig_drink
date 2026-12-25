"""Only fictional data, temporary databases and a real hidden Tk window."""
import sqlite3
import tempfile
import tkinter as tk
import unittest
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from app import App
from catalog import load_catalog
from discovery import PrivateTastingStore, Tasting, discover, history
from freellmapi import private_input
from notebook import Note, Notebook, Observation
from taste_insights import TasteInsights, trend_detail, validation_text
from taste_insights_ui import TasteDialog, insight_request
from taste_reading import BOTTLE, ScopeIndex, interpret, parse_reply


def tasting(body, day="2025-01-01", name="가상 시료", *, edition="", key=None, conditions=""):
    return Tasting(Note(day, name, body, edition, conditions), "가상", key)


class TasteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.products = load_catalog()
        cls.peat = next(p for p in cls.products if p.catalog_id == "kilchoman-loch-gorm-2026")
        cls.gin = next(p for p in cls.products if p.catalog_id == "kyro-gin")
        cls.fruit = next(p for p in cls.products if p.catalog_id == "saracco-moscato-dasti")
        cls.index = ScopeIndex(cls.products)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "local.db"
        self.book = Notebook(self.path)
        self.store = PrivateTastingStore(self.book)
        network = patch("http.client.HTTPConnection.request", side_effect=AssertionError("network"))
        network.start()
        self.addCleanup(network.stop)

    def test_strength_is_not_an_automatic_flavor_vote(self):
        original = tasting("피트 향이 좋았다.")
        for description, expected in (("너무 약해서 아쉬웠다", "너무 약함"), ("세서 싫었다", "너무 강함"),
                                      ("셌기에 좋았다", "강해서 좋음"), ("은은해서 좋았다", "약해서 좋음")):
            with self.subTest(description=description):
                again = tasting("피트 향이 " + description + ".", day="2025-01-02")
                reading = interpret(again, self.index)
                self.assertEqual(reading.levels["피트"], expected)
                self.assertEqual(reading.observations[0].preference, "미평가")
                [result] = discover([self.peat], [original, again])
                self.assertEqual(result.summary.tasting_count, 1)
                self.assertEqual(result.reasons[0].tasting, original)
                self.assertIn(expected, result.evidence_text())
                self.assertFalse(discover([self.peat], [again]))
        self.assertFalse(discover([self.peat], [original, tasting("피트 자체가 싫었다.")]))
        self.assertFalse(interpret(tasting("피트 향이 안 느껴졌다."), self.index).levels)
        self.assertFalse(discover([self.peat], [tasting("피트가 강하지 않아서 좋았다.")]))

    def test_distinct_speaker_and_bottle_scopes_affect_all_private_consumers(self):
        text = ("A는 감귤 향이 좋았고 B는 피트가 좋았다. 친구는 A가 복숭아 향이 좋다고 했지만 "
                "나는 A가 바닐라 향이 좋았다.")
        ident = self.book.save(Note("2025-01-02", "A", text))
        data = self.store.insights(self.products)
        self.assertEqual([(p.product, p.speaker, p.included) for p in data.readings[0].passages],
                         [("A", "본인", True), ("B", "본인", False), ("A", "친구", False), ("A", "본인", True)])
        self.assertEqual({t.term for t in data.trends}, {"감귤", "바닐라"})
        [preview] = self.store.lab_previews(self.products)
        self.assertEqual({o.term for o in preview.sample.observations}, {"감귤", "바닐라"})
        [ref] = self.store.recipe_references(self.products, "감귤 피트 복숭아 바닐라", note_id=ident)
        self.assertEqual(set(ref.flavor_tags), {"감귤", "바닐라"})
        _, rows = self.store.recommend([self.peat, self.gin, self.fruit], catalog=self.products)
        self.assertEqual([row.product_key for row in rows], [self.gin.key])

    def test_separate_flavor_opinion_survives_an_intensity_complaint(self):
        for body in ("피트 향은 좋았지만 너무 약해서 아쉬웠다.",
                     "피트 향은 약해서 아쉬웠다. 피트 자체는 좋았다."):
            row = tasting(body)
            reading = interpret(row, self.index)
            self.assertEqual(reading.levels, {"피트": "너무 약함"})
            self.assertEqual(reading.inferred, {"피트": "좋았음"})
            [hit] = discover([self.peat], [row])
            self.assertEqual(hit.matching_terms(), ("피트",))
        separate = tasting("피트가 너무 약해서 아쉬웠고 감귤은 좋았다.")
        self.assertEqual([hit.product for hit in discover([self.peat, self.gin], [separate])], [self.gin])
        self.assertTrue(discover([self.peat], [tasting("피트가 은은하게 나는 향이 좋았다.")]))

    def test_numeric_preference_is_neither_a_strength_nor_a_whole_bottle_rating(self):
        for value, expected in ((1, False), (3, False), (5, True)):
            row = tasting(f"피트 향 강도 4/5, 선호도 {value}/5.")
            self.assertIsNone(interpret(row, self.index).overall)
            self.assertEqual(bool(discover([self.peat], [row])), expected)
        self.assertFalse(discover([self.peat], [tasting("피트 향 강도 5/5.")]))

    def test_ambiguous_or_different_catalog_name_is_not_evidence_for_the_main_bottle(self):
        second = replace(self.peat, aliases=("공통별칭",))
        first = replace(self.gin, aliases=("공통별칭",))
        row = tasting("퀴뢰 진은 감귤이 좋았다. 공통별칭은 피트가 좋았다.", name="퀴뢰 진")
        parsed = interpret(row, ScopeIndex([first, second]))
        self.assertEqual([o.term for o in parsed.observations], ["감귤"])
        self.assertEqual([p.included for p in parsed.passages], [True, False])

    def test_unknown_mixed_note_is_held_and_contrast_is_scoped(self):
        text = "오반은 사과 향이 좋았고 탈리스커는 짠맛이 강했다. 친구는 탈리스커가 더 좋았지만 나는 오반이 좋았다."
        reading = interpret(tasting(text, name="오반"), self.index)
        self.assertEqual([o.term for o in reading.observations], ["사과"])
        self.assertEqual([p.product for p in reading.passages], ["오반", "탈리스커", "탈리스커", "오반"])
        self.assertFalse(interpret(tasting(text, name="비교 시음"), self.index).observations)
        mixed = tasting("A는 감귤이 좋았다. B는 피트 향이 강했다.", name="비교")
        self.assertFalse(discover(self.products, [mixed]))
        self.assertIsNone(interpret(tasting("리뷰에서는 전체 5/5. 나는 선호도 4/5."), self.index).overall)

    def test_explicit_correction_roundtrip_undo_and_concurrent_edit(self):
        note = Note("2024-02-11", "원문 표식", "피트 향이 너무 약해서 아쉬웠다.")
        ident = self.book.save(note)
        original = history(self.book)[0]
        self.book.confirm_taste(original, "피트", "향 자체가 좋았어")
        with self.assertRaises(ValueError):
            self.book.confirm_taste(original, "피트", "너무 강했어")
        book = Notebook(self.path)
        current = history(book)[0]
        self.assertEqual(current.note, note)
        self.assertEqual(current.decisions, {"피트": "좋았음"})
        _, (row,) = self.store.recommend([self.peat])
        self.assertNotIn("원문 표식", str(asdict(row)))
        self.assertNotIn(note.body, repr(self.book.tasting_decisions()))
        book.confirm_taste(current, "피트", "초기화")
        self.assertFalse(self.store.recommend([self.peat])[1])
        with self.assertRaises(ValueError):
            self.store.local_evidence(row, self.peat, [self.peat])
        book.confirm_taste(history(book)[0], "피트", "친구 평이야")
        self.assertFalse(self.store.lab_previews(self.products)[0].sample.observations)
        stale = history(book)[0]
        book.save(replace(note, body="피트가 좋았다."), ident)
        with self.assertRaises(ValueError):
            book.confirm_taste(stale, "피트", "보류")
        self.assertFalse(history(book)[0].decisions)
        self.assertTrue(self.store.recommend([self.peat])[1])

    def test_explicit_feedback_can_be_reclassified_without_editing_feedback(self):
        ident = self.book.save(Note("2025-01-01", "가상", "피트 향이 약해서 아쉬웠다."))
        obs = Observation("피트", "느꼈음", "아쉬웠음")
        fid = self.book.save_observation(ident, obs)
        r = history(self.book)[0]
        self.assertFalse(interpret(r, self.index).levels)
        self.book.confirm_taste(r, "피트", "약해서 아쉬웠어")
        self.assertEqual(self.store.insights(self.products).trends[0].votes, 0)
        self.assertEqual(self.book.tasting_feedback(ident)[0], [(fid, obs)])
        self.book.save_observation(ident, replace(obs, preference="좋았음"), fid)
        self.assertEqual(history(self.book)[0].decisions, {})
        self.assertEqual(self.store.insights(self.products).trends[0].votes, 1)

    def test_profile_separates_conditions_undated_reports_detections_and_intensity(self):
        rows = [tasting("피트가 좋았다.", conditions="식사 전"),
                tasting("피트 향 강도 4/5. 피트가 좋았다.", day="2025-05-03", conditions="식사 후"),
                tasting("피트 향이 싫었다.", day="2025-05-04", conditions="식후"),
                tasting("피트 향이 안 느껴졌다.", day="2025-05-05"),
                tasting("피트가 싫었다.", day="2025-06"),
                tasting("피트가 너무 약해서 아쉬웠다.", day="2025-05-06")]
        data = TasteInsights(rows, self.products)
        [trend] = data.trends
        self.assertEqual(trend.votes, 4)
        self.assertEqual(trend.groups, 4)
        self.assertEqual(dict(trend.counts), {"느꼈음": 5, "못 느꼈음": 1})
        self.assertEqual(trend.liked_intensities, ((4, 1),))
        self.assertAlmostEqual(trend.earlier, 2/3)
        self.assertEqual(trend.recent, .5)
        self.assertEqual(trend.long_term, .5)
        self.assertIn(("식사 후", 1, 1), trend.conditions)
        self.assertIn("너무 약함", trend_detail(trend))

    def test_current_release_weight_and_recency_change_ranking(self):
        source = self.fruit.key
        early = tasting("피트 향이 좋았다.", edition="배치 1", key=source)
        recent = tasting("감귤 향이 좋았다.", day="2025-05-01", edition="배치 2", key=source)
        rows = [early, replace(early, note=replace(early.note, edition="Batch 1")), recent,
                tasting("피트 향이 싫었다.", day="2025-05-03", edition="배치 3", key=source)]
        score = {r.term: r for r in TasteInsights(rows, self.products).trends}
        self.assertEqual(score["피트"].groups, 2)
        self.assertAlmostEqual(score["피트"].long_term, .5)
        self.assertLess(score["피트"].combined, .5)
        self.assertEqual([r.product for r in discover([self.peat, self.gin], rows)], [self.gin])
        # Equal overall evidence. One flavor has improving recent votes, the other declining votes.
        records = [tasting("피트가 좋았다. 감귤 향이 별로였다."),
                   tasting("피트가 좋았다. 감귤이 좋았다.", day="2025-01-02"),
                   tasting("피트가 싫었다. 감귤이 좋았다.", day="2025-06-01")]
        ranked = discover([self.peat, self.gin], records)
        self.assertEqual([r.product for r in ranked], [self.gin, self.peat])
        self.assertEqual(ranked[1].matching_terms(), ("피트",))

    def test_compare_only_identical_review_editions_and_explicit_absences(self):
        rows = [tasting("복숭아 향이 났다. 단맛은 못 느꼈다. 피트 향이 났다.", key=self.fruit.key, edition="빈티지 2022"),
                tasting("복숭아 향이 없었다.", key=self.fruit.key, edition="빈티지 2023")]
        trends = {r.term: r for r in TasteInsights(rows, self.products).trends}
        self.assertEqual((trends["복숭아"].common, trends["복숭아"].absent), (1, 0))
        self.assertEqual(trends["단맛"].absent, 1)
        self.assertEqual(trends["피트"].personal_only, 1)
        self.assertNotIn("민트", trends)

    def test_labeled_speakers_and_foreign_ratings_stay_out_of_learning(self):
        row = tasting("친구: 감귤 향이 좋았다. 전체 5/5.\n공개 시음평: 복숭아 향이 좋았다.\n나:피트 향이 좋았다.")
        reading = interpret(row, self.index)
        self.assertEqual([p.speaker for p in reading.passages], ["친구", "공개 시음평", "본인"])
        self.assertIsNone(reading.overall)
        self.assertEqual([x.term for x in reading.observations], ["피트"])
        self.assertEqual([s.product for s in discover([self.gin, self.fruit, self.peat], [row])], [self.peat])

    def test_temporal_validation_never_sees_future_same_day_or_retastes(self):
        rows = [tasting("감귤 향이 좋았다."), tasting("피트 향이 좋았다.", day="2025-01-02"),
                tasting("전체 5/5.", day="2025-01-02", key=self.gin.key),
                tasting("전체 1/5.", day="2025-01-02", key=self.peat.key),
                tasting("전체 2/5.", day="2025-01-03", key=self.gin.key),
                tasting("전체 4/5.", day="2025-01-03", name=self.fruit.korean_name),
                tasting("복숭아 향이 좋았다.", day="2025-01-04")]
        products = [self.peat, self.gin, self.fruit]
        result = TasteInsights(rows, products).evaluate()
        trials = {r.product: r for r in result.trials}
        self.assertEqual(len(trials), 3)
        self.assertEqual(trials[self.gin.korean_name].rank, 1)
        self.assertEqual(trials[self.peat.korean_name].prior_count, 1)
        self.assertIsNone(trials[self.peat.korean_name].rank)
        self.assertIsNone(trials[self.fruit.korean_name].rank)
        self.assertEqual(dict(result.skipped)["재시음"], 1)
        self.assertEqual(list(result.metrics.values()), [(1, 2), (1, 1), (0, 1), (2, 3)])
        self.assertIn("1/2  (50%)", validation_text(result))

    def test_missing_and_non_bottle_scores_are_not_ground_truth(self):
        rows = [tasting("감귤 향이 좋았다."),
                tasting("강도 5/5, 선호도 4/5.", day="2025-01-02", key=self.peat.key),
                tasting("전체 5/5.", day="2025-03", key=self.gin.key),
                tasting("전체 3/5.", day="2025-03-03", key=self.fruit.key)]
        result = TasteInsights(rows, self.products).evaluate()
        self.assertEqual(result.trials, ())
        self.assertIn("평가 자료 없음", validation_text(result))
        self.assertNotIn("0%", validation_text(result))
        ident = self.book.save(Note("2025-03-04", self.gin.korean_name, "감귤이 느껴졌다."), product=self.gin)
        self.book.save(Note("2025-01-01", "이전", "감귤이 좋았다."))
        self.book.confirm_taste(history(self.book, note_id=ident)[0], BOTTLE, "좋았어")
        self.assertEqual(self.store.insights(self.products).evaluate().trials[0].positive, True)

    def test_replay_handles_no_hits_and_refuses_ambiguous_time_order(self):
        rows = [tasting("기록만 남겼다."),
                tasting("전체 4/5.", day="2025-02-01", key=self.gin.key),
                tasting("전체 4/5.", day="2025-02-01", key=self.peat.key),
                tasting("전체 1/5.", day="2025-02-01", key=self.peat.key)]
        report = TasteInsights(rows, self.products).evaluate()
        self.assertEqual(len(report.trials), 1)
        self.assertEqual(dict(report.skipped)["첫 시음 순서 미확인"], 2)
        self.assertEqual(list(report.metrics.values()), [(0, 1), (0, 0), (0, 0), (0, 1)])
        self.assertIn("0/1  (0%)", validation_text(report))

    def test_visible_top_three_excludes_fourth_place(self):
        products = [replace(self.gin, catalog_id=f"fiction-{i}", korean_name=f"시료 {i}") for i in range(4)]
        rows = [tasting("감귤이 좋았다."), tasting("전체 5/5", day="2025-01-03", key=products[3].key)]
        report = TasteInsights(rows, products).evaluate()
        self.assertEqual(report.trials[0].rank, 4)
        self.assertEqual(list(report.metrics.values())[0], (0, 1))

    def test_correcting_a_missed_aroma_does_not_invent_perception(self):
        self.book.save(Note("2025-03-01", "가상", "피트 향을 못 느꼈다."))
        self.book.confirm_taste(history(self.book)[0], "피트", "좋았어")
        self.assertFalse(self.store.recommend([self.peat])[1])
        self.assertEqual(self.store.insights(self.products).trends[0].votes, 0)

    def test_live_correction_refreshes_existing_recommendations_without_losing_scope(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda _, exc, tb: errors.append(exc)
        self.book.save(Note("2025-01-01", "가상", "감귤 향이 좋았다."))
        app = App(root, self.book)
        app.request_text.set("아직 안 마신 술 추천해줘")
        app.ask_for_drink()
        search = app.request_window
        self.assertIn(self.gin.key, search.discoveries)
        original = list(search.discovery_pool)
        search.submit_request("시음 해석 확인해줘")
        window = next(w for w in search.winfo_children() if isinstance(w, TasteDialog))
        window.answer.insert(0, "친구 평이야")
        window.save_button.invoke()
        self.assertEqual(search.discoveries, {})
        self.assertEqual(search.discovery_pool, original)
        window.answer.insert(0, "초기화")
        window.save_button.invoke()
        self.assertIn(self.gin.key, search.discoveries)
        self.assertEqual(errors, [])

    def test_existing_app_and_read_only_journals(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TABLE tasting_decisions")
        book = Notebook(self.path)
        path = self.path.parent / "가상.txt"
        path.write_text("피트 향이 너무 강해서 아쉬웠다.", encoding="utf8")
        book.set_recommendation_files([path])
        data = PrivateTastingStore(book).insights(self.products)
        self.assertIsNone(data.last)
        self.assertEqual(data.trends[0].votes, 0)
        with self.assertRaises(ValueError):
            book.confirm_taste(data.records[0], "피트", "좋았어")
        self.assertEqual(book.tasting_decisions(), [])
        self.assertEqual(path.read_text(encoding="utf8"), "피트 향이 너무 강해서 아쉬웠다.")

    def test_local_natural_commands_editor_and_restart(self):
        for cmd in ("내 취향 변화 보여줘", "시음 해석 확인해줘", "추천 정확도 보여줘"):
            self.assertTrue(private_input(cmd))
            self.assertTrue(insight_request(cmd))
        self.assertFalse(insight_request("내 취향에 맞는 술 추천해줘"))
        self.assertRaises(ValueError, parse_reply, "약하지는 않았어", "피트")
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda _, exc, tb: errors.append(exc)
        ident = self.book.save(Note("2025-01-01", "가상", "피트 향이 너무 약해서 아쉬웠다."))
        app = App(root, self.book)
        app.load_note(ident, dict(self.book.search())[ident])
        app.request_text.set("시음 해석 확인해줘")
        app.ask_for_drink()
        window = next(w for w in root.winfo_children() if isinstance(w, TasteDialog))
        self.assertEqual(window.tabs.index(window.tabs.select()), 1)
        self.assertIn("너무 약함", window.context.get("1.0", "end"))
        window.answer.insert(0, "향 자체가 좋았어")
        window.save_button.invoke()
        self.assertTrue(self.store.recommend([self.peat])[1])
        window.destroy()
        app.request_text.set("추천 정확도 보여줘")
        app.ask_for_drink()
        window = next(w for w in root.winfo_children() if isinstance(w, TasteDialog))
        self.assertIn("평가 자료 없음", window.validation.get("1.0", "end"))
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
