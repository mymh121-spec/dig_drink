"""Synthetic notebook only. No network, local user files or persistent database required."""

import json
import tempfile
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from app import App
from catalog import load_catalog
from demo import demo_notebook
from discovery import PrivateTastingStore, signed_passages
from freellmapi import private_input
from lab_data import LabSample, lab_json, save_samples
from lab_ui import LabDialog
from notebook import Note, Notebook, Observation
from producer import resolve_brief
from sensory import Sensation, extract_sensory


class ParserTests(unittest.TestCase):
    def test_catalog_descriptors_work_in_notes_and_direct_feedback(self):
        for tag in {tag for product in load_catalog() for tag in product.flavor_tags}:
            with self.subTest(tag=tag):
                (mention,) = extract_sensory(tag)
                (answer,) = extract_sensory("", [(tag, "느꼈음", "좋았음")])
                self.assertEqual((answer.term, answer.stage), (mention.term, mention.stage))
                self.assertEqual(answer.source, "직접 평가")
        self.assertEqual(extract_sensory("회향")[0].stage, "미구분")

    def test_bitter_finish_keeps_its_own_duration_and_preference(self):
        citrus, finish = extract_sensory("감귤 향은 좋았지만 쓴맛의 여운이 15초로 길어 아쉬웠다.")
        self.assertEqual((citrus.preference, citrus.duration_seconds), ("좋았음", None))
        self.assertEqual((finish.term, finish.stage, finish.duration, finish.duration_seconds, finish.preference),
                         ("쓴맛", "여운", "긺", 15, "아쉬웠음"))

    def test_missing_descriptor_and_body_regression(self):
        rows = extract_sensory("감귤과 솔향이 난다. 바디는 가볍고 여운이 짧다.")
        self.assertEqual([(r.stage, r.term) for r in rows],
                         [("향", "감귤"), ("향", "솔향"), ("질감", "바디"), ("여운", "여운")])
        self.assertEqual((rows[2].weight, rows[3].duration), ("가벼움", "짧음"))
        self.assertTrue(all(r.preference == "미평가" for r in rows))

    def test_pale_ale_measures_strength_duration_and_liking_separately(self):
        orange, bitter = extract_sensory("감귤 향은 강해서 좋았다. 쓴맛은 약하지만 15초 동안 남아 아쉬웠다.")
        self.assertEqual((orange.intensity, orange.preference, orange.duration_seconds), ("강함", "좋았음", None))
        self.assertEqual((bitter.intensity, bitter.preference, bitter.duration_seconds), ("약함", "아쉬웠음", 15))
        orange, bitter = extract_sensory("감귤향 강도 4/5, 쓴맛 강도는 2/5. 쓴맛이 12초간 지속됐다. 전체 5/5.")
        self.assertEqual((orange.intensity_5, bitter.intensity_5, bitter.duration_seconds), (4, 2, 12))
        self.assertEqual((orange.preference, bitter.preference), ("미평가", "미평가"))
        self.assertIsNone(extract_sensory("감귤 향 4/5")[0].intensity_5)

    def test_mixed_style_and_punctuation(self):
        rows = extract_sensory("N: 시트러스, 꽃향\nP: 사과와 꿀맛\nF: 오크가 오래 남았다.")
        self.assertEqual([x.stage for x in rows], ["향", "향", "맛", "맛", "여운"])
        self.assertEqual(rows[-1].duration, "긺")
        self.assertEqual(rows[0].term, "감귤")
        self.assertEqual([o.term for o in extract_sensory("배치 1. 말린사과와 다크 초콜릿 맛이 좋았다.")],
                         ["말린 사과", "다크초콜릿"])
        self.assertEqual([r.intensity for r in extract_sensory("강한 감귤 향과 약한 쓴맛.")], ["강함", "약함"])
        self.assertEqual([r.intensity for r in extract_sensory("감귤 향은 약했고 쓴맛은 강했다.")], ["약함", "강함"])

    def test_named_scales_and_timed_finish(self):
        citrus, bitter = extract_sensory("시트러스향 강도 4/5, 선호도 2/5. 여운: 쓴맛 15초, 강도 3/5, 선호 4/5.")
        self.assertEqual((citrus.stage, citrus.intensity_5, citrus.preference_5), ("향", 4, 2))
        self.assertEqual((bitter.stage, bitter.duration_seconds, bitter.intensity_5, bitter.preference_5),
                         ("여운", 15, 3, 4))
        self.assertEqual(bitter.preference, "미평가")
        self.assertEqual(extract_sensory("피니시: 길고 25초 지속")[0].duration_seconds, 25)
        (row,) = extract_sensory("감귤향 강도 4/50, 선호 8/10. 전체 5/5.")
        self.assertIsNone(row.intensity_5)
        self.assertIsNone(row.preference_5)
        self.assertIsNone(extract_sensory("여운은 10초 후에 시작했다.")[0].duration_seconds)
        (row,) = extract_sensory("쓴맛은 10초 또는 20초 지속. 쓴맛 강도 3/5. 쓴맛 강도 1/5.")
        self.assertIsNone(row.duration_seconds)
        self.assertIsNone(row.intensity_5)

    def test_attribute_scores_are_not_bottle_ratings(self):
        self.assertEqual(list(signed_passages("감귤 향 강도 1/5, 선호도 4/5. 쓴맛 강도 5/5.")), [])
        self.assertEqual(list(signed_passages("쓴맛 강도 5/5, 전체 1/5."))[0][::2], (False, True))
        self.assertEqual(list(signed_passages("감귤 향 강도 1/5인데 좋았다."))[0][::2], (True, False))

    def test_demo_has_two_comparable_fictional_batches(self):
        with demo_notebook() as book:
            samples = [p.sample for p in PrivateTastingStore(book).lab_previews(load_catalog())
                       if p.label.drink == "가상 물결 에일"]
            output = save_samples(book.path.parent / "lab", samples, demo=True)
            data = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(data["demo"])
            self.assertFalse(data["draft"])
            self.assertEqual([s["batch_group"] for s in data["samples"]], [1, 2])
            results = [{r["term"]: r for r in s["observations"]} for s in data["samples"]]
            self.assertEqual([(r["감귤"]["intensity_5"], r["감귤"]["preference_5"],
                               r["쓴맛"]["intensity_5"], r["쓴맛"]["duration_seconds"]) for r in results],
                             [(3, 4, 4, 18), (4, 5, 2, 9)])
        self.assertFalse(output.exists())

    def test_not_detected_uncertain_and_negation(self):
        a, b, c, d = extract_sensory("솔향은 못 느꼈다. 배 향은 잘 모르겠다. 쓴맛이 강하지 않다. 질감이 무겁진 않다.")
        self.assertEqual((a.perceived, b.perceived), ("못 느꼈음", "잘 모르겠음"))
        self.assertIsNone(c.intensity)
        self.assertIsNone(d.weight)
        self.assertTrue(all(r.preference == "미평가" for r in (a, b, c, d)))
        a, b = extract_sensory("감귤은 좋지 않았다. 바닐라는 싫지 않았다.")
        self.assertEqual((a.preference, b.preference), ("아쉬웠음", "미평가"))

    def test_do_not_copy_wishes_or_other_speakers_to_experiment(self):
        self.assertEqual(extract_sensory("감귤 향이 더 강했으면 좋겠다. 친구는 사과 향이 좋다고 했다. 쓴맛을 줄여줘."), ())
        (row,) = extract_sensory("리뷰에서는 복숭아가 강하다는데 나는 피트를 느꼈다.")
        self.assertEqual(row.term, "피트")
        self.assertIsNone(row.intensity)

    def test_explicit_feedback_wins_without_hiding_conflict(self):
        (row,) = extract_sensory("감귤 향이 강해서 좋다.", [("시트러스", "느꼈음", "아쉬웠음")])
        self.assertEqual((row.intensity, row.preference, row.source), ("강함", "아쉬웠음", "메모+직접 평가"))
        (row,) = extract_sensory("감귤 향이 강해서 좋다.", [("감귤", "못 느꼈음", "미평가")])
        self.assertEqual((row.intensity, row.preference, row.perceived), (None, "미평가", "못 느꼈음"))
        (row,) = extract_sensory("솔향은 강했다. 솔향은 약했다.",
                                 [("솔향", "느꼈음", "좋았음"), ("솔향", "느꼈음", "아쉬웠음")])
        self.assertIsNone(row.intensity)
        self.assertEqual(row.preference, "응답 혼재")
        (row,) = extract_sensory("오크 향은 좋았다. 오크 향은 아쉬웠다.")
        self.assertEqual(row.preference, "응답 혼재")

    def test_stages_remain_distinct_and_unknown_text_is_not_a_feature(self):
        rows = extract_sensory("향: 사과. 맛: 사과. 여운: 사과.", [("사과", "느꼈음", "좋았음")])
        self.assertEqual({o.stage for o in rows}, {"향", "맛", "여운", "미구분"})
        self.assertEqual(sum(o.preference == "좋았음" for o in rows), 1)
        self.assertFalse(extract_sensory("배치 A. 두 배로. 사과문을 썼다.", [("개인표현", "느꼈음", "좋았음")]))
        fruit, aroma = extract_sensory("사과 맛은 좋았다.", [("사과 향", "못 느꼈음", "미평가")])
        self.assertEqual((fruit.stage, fruit.preference, aroma.stage, aroma.perceived),
                         ("맛", "좋았음", "향", "못 느꼈음"))


class LabTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.marker = "SYNTHETIC_ONLY_0916"
        self.home = Path(temp.name) / self.marker
        self.book = Notebook(self.home / "db.sqlite3")
        self.store = PrivateTastingStore(self.book)
        self.products = load_catalog()
        beer = next(p for p in self.products if p.catalog_id == "sierra-nevada-pale-ale")
        self.link, _ = self.book.save_interest(beer)
        self.note = Note("2025-04-12", self.marker, "감귤과 솔향이 난다. 바디는 가볍고 여운이 짧다. " + self.marker,
                         "배치 A " + self.marker, self.marker)
        self.ident = self.book.save(self.note, interest_id=self.link)
        self.book.save_observation(self.ident, Observation(
            self.marker, "느꼈음", "좋았음", self.marker, "https://example.invalid/" + self.marker))
        blocker = patch("http.client.HTTPConnection.request", side_effect=AssertionError("unexpected network access"))
        blocker.start()
        self.addCleanup(blocker.stop)

    def test_originals_and_private_metadata_do_not_leave_the_selector(self):
        before = self.book.path.read_bytes()
        (preview,) = self.store.lab_previews(self.products)
        self.assertEqual(preview.label.drink, self.marker)
        self.assertEqual(preview.sample.category, "맥주")
        data = lab_json([preview.sample])
        self.assertEqual(json.loads(data)["schema"], "dig_drink.sensory.v1")
        self.assertEqual(set(json.loads(data)["samples"][0]), {"sample", "batch_group", "category", "observations"})
        for forbidden in [self.marker, self.note.tasted_on, "example.invalid", ".sqlite3", "배치 A", "난다", "note_id"]:
            self.assertNotIn(forbidden, data + repr(preview))
        self.assertEqual(before, self.book.path.read_bytes())
        self.assertTrue(private_input(data.replace("\n", "")))
        self.assertFalse((self.home / "lab").exists())
        with self.assertRaises(ValueError):
            lab_json([preview])

    def test_untrusted_fields_or_arbitrary_replacement_cannot_be_saved(self):
        row = Sensation("사과", "맛")
        bad = [replace(row, term=self.marker), replace(row, source=self.marker), replace(row, intensity_5=True),
               replace(row, duration_seconds=self.marker), replace(row, stage=self.marker), replace(row, weight="비밀")]
        for sample in [LabSample(self.marker, None, (row,)), LabSample(None, None, ()),
                       *[LabSample(None, None, (r,)) for r in bad]]:
            with self.assertRaises(ValueError):
                save_samples(self.home / "lab", [sample])
        self.assertFalse((self.home / "lab").exists())
        with self.assertRaises(ValueError):
            save_samples(Path(__file__).resolve().parent / "private", [LabSample(None, None, (row,))])

    def test_repeated_tastings_and_other_batches_are_separate(self):
        self.book.save(replace(self.note, tasted_on="2025-06-03"), interest_id=self.link)
        self.book.save(replace(self.note, edition="배치 B"), interest_id=self.link)
        self.book.save(replace(self.note, edition="빈티지 2020"), interest_id=self.link)
        self.book.save(replace(self.note, edition=""), interest_id=self.link)
        self.book.save(replace(self.note, drink="다른 시료"))
        samples = [p.sample for p in self.store.lab_previews(self.products)]
        rows = json.loads(lab_json(samples))["samples"]
        self.assertEqual([s["batch_group"] for s in rows], [1, 1, 2, None, None, 3])
        self.assertEqual([s["sample"] for s in rows], list(range(1, 7)))
        subset = json.loads(lab_json([samples[2]]))["samples"]
        self.assertEqual((subset[0]["batch_group"], subset[0]["sample"]), (1, 1))

    def test_release_parser_handles_batch_aliases_casks_and_missing_labels(self):
        for edition in ("배치 23", "Batch No. 23", "배치 23 · 캐스크 101", "캐스크 101", "배치 미상", "batch unknown"):
            self.book.save(replace(self.note, edition=edition), interest_id=self.link)
        groups = [p.sample.batch_group for p in self.store.lab_previews(self.products)]
        self.assertEqual(groups, [1, 2, 2, 3, None, None, None])

    def test_journal_deduplication_partial_read_and_file_privacy(self):
        txt = self.home / (self.marker + "_240401_100000.txt")
        txt.write_text("청포도 향이 뚜렷했다.", encoding="cp949")
        md = self.home / "other.md"
        md.write_text("## 2024년 4월 1일 · " + self.marker + "\n청포도 향이 뚜렷했다.\n", encoding="utf-8")
        self.book.set_recommendation_files([txt, md, self.home / "missing.md"])
        skipped = []
        previews = self.store.lab_previews(self.products, skipped_files=skipped)
        self.assertEqual((len(previews), len(skipped)), (2, 1))
        data = lab_json([p.sample for p in previews])
        self.assertIn("청포도", data)
        self.assertNotIn(self.marker, data)
        self.assertNotIn(".txt", data)

    def test_producer_can_use_both_terms_from_a_list_without_copying_source(self):
        ref, _ = resolve_brief(self.products, f"내 기록에서 기록 {self.ident}번",
                               "감귤 향은 유지하고 솔향을 줄여줘", notebook=self.book)
        self.assertEqual(set(ref.flavor_tags), {"감귤", "솔향"})
        self.assertFalse(hasattr(ref.note, "body"))
        self.book.save_observation(self.ident, Observation("솔향", "못 느꼈음"))
        ref, _ = resolve_brief(self.products, f"내 기록에서 기록 {self.ident}번",
                               "감귤 향은 유지하고 솔향을 줄여줘", notebook=self.book)
        self.assertEqual(ref.flavor_tags, ("감귤",))

    def app(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        return App(root, self.book, demo=True)

    def test_dialog_saves_only_explicitly_selected_records_as_previewed(self):
        app = self.app()
        self.book.save(Note("2025-07", "다른 술", "바닐라가 약했다."))
        app.load_note(self.ident, self.note)
        app.request_text.set("시음 데이터 추출해줘")
        app.ask_for_drink()
        window, = (w for w in app.root.winfo_children() if isinstance(w, LabDialog))
        window.withdraw()
        self.assertIsNone(app.request_window)
        self.assertFalse((self.home / "lab").exists())
        self.assertEqual(len(window.results.get_children()), 4)
        preview = window.json_text.get("1.0", "end-1c")
        self.assertTrue(json.loads(preview)["demo"])
        self.assertNotIn("바닐라", preview)
        with patch("lab_ui.messagebox.showinfo"):
            window.save_button.invoke()
        saved, = (self.home / "lab").glob("*.dig-drink-lab.json")
        self.assertEqual(saved.read_text(encoding="utf-8"), preview)
        window.select_all()
        window.render()
        self.assertIn("바닐라", window.json_text.get("1.0", "end-1c"))
        self.assertEqual(saved.read_text(encoding="utf-8"), preview)
        window.destroy()

    def test_draft_preview_does_not_write_a_note_or_mix_old_feedback(self):
        app = self.app()
        app.load_note(self.ident, self.note)
        app.body.delete("1.0", "end")
        app.body.insert("1.0", "쓴맛 강도 2/5, 10초간 지속")
        window = app.preview_tastings()
        window.withdraw()
        data = json.loads(window.json_text.get("1.0", "end-1c"))
        self.assertTrue(data["draft"])
        (sample,) = data["samples"]
        (row,) = sample["observations"]
        self.assertEqual((row["term"], row["duration_seconds"]), ("쓴맛", 10))
        window.destroy()
        self.assertEqual(dict(self.book.search())[self.ident], self.note)
        self.assertFalse((self.home / "lab").exists())

    def test_preview_in_conversation_preserves_candidates_and_excludes_empty_notes(self):
        app = self.app()
        self.book.save(Note("2025-08", "빈 시료", "개인적인 이야기"))
        app.request_text.set("맥주 추천해줘")
        app.ask_for_drink()
        chat = app.request_window
        before = tuple(chat.matches)
        self.assertTrue(before)
        chat.submit_request("내 시음 기록을 분석해줘")
        window, = (w for w in app.root.winfo_children() if isinstance(w, LabDialog))
        window.withdraw()
        window.listing.selection_set("1")
        window.render()
        self.assertTrue(window.save_button.instate(["disabled"]))
        self.assertEqual(window.json_text.get("1.0", "end-1c"), "")
        window.select_all()
        window.render()
        self.assertEqual(len(json.loads(window.json_text.get("1.0", "end-1c"))["samples"]), 1)
        window.destroy()
        self.assertEqual(tuple(chat.matches), before)
