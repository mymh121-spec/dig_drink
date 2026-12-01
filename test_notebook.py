import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from notebook import Note, Notebook, Observation, edition_relation


class NotebookTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "notebook.sqlite3"
        self.notebook = Notebook(self.path)


class OtherTastingsTests(NotebookTestCase):
    def test_exact_normalized_name_excludes_self_and_similar_products(self):
        current = Note("2026-07-01", "Ｗeiß   Gin", "귤 향")
        current_id = self.notebook.save(current)
        other = Note("2026-07-02", " WEISS\tgin ", "솔잎 향")
        other_id = self.notebook.save(other)
        for name in ("Weissgin", "Weiss Gin Reserve", "Gin Weiss", "다른 진"):
            self.notebook.save(Note("2026-07-03", name, "Weiss Gin과 비교"))

        self.assertEqual(
            self.notebook.other_tastings(current_id, current.drink),
            [(other_id, other)],
        )

    def test_import_and_distinct_editions_keep_order_and_metadata_after_reopen(self):
        name = "가상 소나무 진"
        current_id = self.notebook.save(Note("2026-06-01", name, "산뜻했다."))
        first = Note("2026-07-10", name, "생강 향", "배치 #1", "물 한 방울")
        second = Note("2026-07-10", name, "풀 향", "배치 #2", "식후")
        first_id = self.notebook.save(first)
        second_id = self.notebook.save(second)
        imported = Note("2026-05", name, "귤 향\n긴 여운")
        self.assertEqual(
            self.notebook.import_markdown(f"## 2026년 5월 · {name}\n\n{imported.body}"),
            (1, 0),
        )
        [(imported_id, _)] = self.notebook.search("긴 여운")

        reopened = Notebook(self.path)
        self.assertEqual(
            reopened.other_tastings(current_id, name),
            [(second_id, second), (first_id, first), (imported_id, imported)],
        )

    def test_single_tasting_has_no_comparison(self):
        only = Note("2026-06", "가상 보리 에일", "가볍다.")
        only_id = self.notebook.save(only)
        self.assertEqual(self.notebook.other_tastings(only_id, only.drink), [])


class FlavorComparisonTests(NotebookTestCase):
    def setUp(self):
        super().setUp()
        self.note = Note("2026-08", "Ｗeiß Gin", "자유 메모에만 적은 살구", "Ｃask  Straße  #03")
        self.first_id = self.notebook.save(self.note)
        self.second_id = self.notebook.save(replace(self.note, drink="  WEISS\tgin ", edition="캐스크 4"))

    def test_edition_labels_use_exact_normalized_text_and_treat_unknowns_as_unknown(self):
        equivalent = replace(self.note, edition="cask STRASSE\t#03")
        self.assertEqual(edition_relation(self.note, equivalent), "표기 동일")
        for value in ("Cask Straße #3", "Cask Straße #04", "CaskStraße #03"):
            with self.subTest(edition=value):
                self.assertEqual(edition_relation(self.note, replace(self.note, edition=value)), "표기 다름")
        for value in ("", "\t ", "미확인", "출시판 미확인", "모름", "  UnKnown  ", "Ｎ/Ａ"):
            missing = replace(self.note, edition=value)
            with self.subTest(edition=value):
                self.assertEqual(edition_relation(missing, self.note), "표기 미확인")
                self.assertEqual(edition_relation(self.note, missing), "표기 미확인")
                self.assertEqual(edition_relation(missing, missing), "표기 미확인")

    def test_compares_only_explicit_observations_distinguishing_missing_from_unassessed(self):
        self.assertEqual(self.notebook.compare_flavors(self.first_id, self.second_id), [])
        for observation in (
            Observation("  Ｓoft   Oak  ", "느꼈음", "좋았음"),
            Observation("SOFT oak", "미평가", "아쉬웠음"),
            Observation("레몬"),
        ):
            self.notebook.save_observation(self.first_id, observation)
        for observation in (
            Observation("soft\toak", "못 느꼈음", "미평가"),
            Observation("Soft oak", "느꼈음", "중립"),
            Observation("아몬드", "못 느꼈음"),
        ):
            self.notebook.save_observation(self.second_id, observation)

        forward = self.notebook.compare_flavors(self.first_id, self.second_id)
        self.assertEqual([item.descriptor for item in forward], ["Ｓoft   Oak", "레몬", "아몬드"])
        oak, lemon, almond = forward
        self.assertEqual((oak.first.perceived, oak.first.preference), ("느꼈음", "응답 혼재"))
        self.assertEqual((oak.second.perceived, oak.second.preference), ("응답 혼재", "중립"))
        self.assertEqual((lemon.first.perceived, lemon.first.preference), ("미평가", "미평가"))
        self.assertIsNone(lemon.second)
        self.assertIsNone(almond.first)
        self.assertEqual((almond.second.perceived, almond.second.preference), ("못 느꼈음", "미평가"))

        reverse = self.notebook.compare_flavors(self.second_id, self.first_id)
        self.assertEqual([item.descriptor for item in reverse], ["soft\toak", "레몬", "아몬드"])
        self.assertEqual([(item.first, item.second) for item in reverse],
                         [(item.second, item.first) for item in forward])

    def test_read_rejects_missing_identical_and_different_product_note_ids(self):
        other = self.notebook.save(replace(self.note, drink="Weiss Gin Reserve"))
        missing = other + 1000
        for first, second in ((self.first_id, missing), (missing, self.second_id),
                              (self.first_id, self.first_id), (self.first_id, other)):
            with self.subTest(first=first, second=second), self.assertRaises(ValueError):
                self.notebook.compare_flavors(first, second)

    def test_edit_can_change_descriptor_and_move_it_to_an_existing_row(self):
        observation_id = self.notebook.save_observation(self.first_id, Observation("레몬", "느꼈음"))
        self.notebook.save_observation(self.second_id, Observation("라임", "못 느꼈음"))
        before = self.notebook.compare_flavors(self.first_id, self.second_id)
        self.assertEqual([item.descriptor for item in before], ["라임", "레몬"])
        self.notebook.save_observation(self.first_id, Observation("라임", "잘 모르겠음", "좋았음"),
                                       observation_id)
        [row] = Notebook(self.path).compare_flavors(self.first_id, self.second_id)
        self.assertEqual(row.descriptor, "라임")
        self.assertEqual((row.first.perceived, row.first.preference), ("잘 모르겠음", "좋았음"))
        self.assertEqual((row.second.perceived, row.second.preference), ("못 느꼈음", "미평가"))


class ObservationTests(NotebookTestCase):
    def test_existing_note_accepts_feedback_without_changing_original_text(self):
        legacy_path = self.path.with_name("legacy.sqlite3")
        note = Note("2026-07", "가상 솔 진", "첫 향은 솔잎.\n여운은 짧았다.", "배치 7", "식전")
        with closing(sqlite3.connect(legacy_path)) as db, db:
            db.execute("""
                CREATE TABLE notes (
                    id INTEGER PRIMARY KEY, tasted_on TEXT NOT NULL, drink TEXT NOT NULL,
                    body TEXT NOT NULL, edition TEXT NOT NULL, conditions TEXT NOT NULL,
                    import_key TEXT UNIQUE
                )
            """)
            db.execute(
                "INSERT INTO notes VALUES (17, ?, ?, ?, ?, ?, NULL)",
                (note.tasted_on, note.drink, note.body, note.edition, note.conditions),
            )

        notebook = Notebook(legacy_path)
        self.assertEqual(notebook.observations(17), [])
        feedback = Observation("솔잎", perceived="느꼈음", preference="좋았음")
        feedback_id = notebook.save_observation(17, feedback)
        reopened = Notebook(legacy_path)
        self.assertEqual(reopened.search(), [(17, note)])
        self.assertEqual(reopened.observations(17), [(feedback_id, feedback)])

    def test_edits_multiple_observations_independently_for_each_tasting(self):
        name = "가상 자두 에일"
        first_id = self.notebook.save(Note("2026-06-10", name, "차갑게 마셨다."))
        second_id = self.notebook.save(Note("2026-06-11", name, "향이 오래 남았다."))
        reference = dict(source_text="허브 향이 난다.", source_url="https://example.org/sample")
        unsure = Observation("허브", perceived="잘 모르겠음", **reference)
        herb_id = self.notebook.save_observation(first_id, unsure)
        plum = Observation("자두", preference="중립")
        plum_id = self.notebook.save_observation(first_id, plum)
        next_day = Observation("허브", perceived="느꼈음", preference="아쉬웠음")
        next_id = self.notebook.save_observation(second_id, next_day)

        revised = Observation("허브", perceived="못 느꼈음", **reference)
        self.assertEqual(self.notebook.save_observation(first_id, revised, herb_id), herb_id)
        self.assertCountEqual(self.notebook.observations(first_id), [(herb_id, revised), (plum_id, plum)])
        self.assertEqual(self.notebook.observations(second_id), [(next_id, next_day)])

    def test_rejects_invalid_input_before_overwriting_existing_feedback(self):
        note_id = self.notebook.save(Note("2026-09", "가상 자두 에일", "고소하다."))
        existing = Observation("곡물", source_text="구운 향", source_url="http://example.org/ale")
        existing_id = self.notebook.save_observation(note_id, existing)
        invalid = [
            Observation("  "),
            Observation("곡물", perceived="아쉬웠음"),
            Observation("곡물", preference="느꼈음"),
            Observation("곡물", source_text="구운 향"),
            Observation("곡물", source_url="https://example.org/ale"),
            Observation("곡물", source_text="구운 향", source_url="file:///sample"),
            Observation("곡물", source_text="구운 향", source_url="https:///no-host"),
            Observation("곡물", source_text="구운 향", source_url="https://:443/ale"),
        ]
        for feedback in invalid:
            with self.subTest(feedback=feedback), self.assertRaises(ValueError):
                self.notebook.save_observation(note_id, feedback, existing_id)
        self.assertEqual(self.notebook.observations(note_id), [(existing_id, existing)])

    def test_missing_or_mismatched_ids_never_attach_an_observation_to_another_note(self):
        note = Note("2026-05", "가상 검은 맥주", "볶은 향")
        first_id = self.notebook.save(note)
        second_id = self.notebook.save(note)
        feedback = Observation("볶은 보리")
        feedback_id = self.notebook.save_observation(first_id, feedback)
        for note_id, observation_id in [(999, None), (first_id, 999), (second_id, feedback_id)]:
            with self.subTest(note_id=note_id, observation_id=observation_id), self.assertRaises(ValueError):
                self.notebook.save_observation(note_id, Observation("초콜릿"), observation_id)
        with self.assertRaises(ValueError):
            self.notebook.observations(999)
        self.assertEqual(self.notebook.observations(first_id), [(feedback_id, feedback)])
        self.assertEqual(self.notebook.observations(second_id), [])


class FlavorSummaryTests(NotebookTestCase):
    def test_free_text_alone_has_no_votes(self):
        self.notebook.save(Note("2026-04", "가상 맥주", "오크와 생강을 느꼈다."))
        self.assertEqual(self.notebook.flavor_summary(), [])

    def test_groups_exact_spelling_variants_but_keeps_each_tasting_and_its_sources(self):
        morning = Note("2026-07-01", "가상 진", "생강 느낌", "배치 A", "식전")
        evening = Note("2026-07-01", "가상 진", "여운이 길다.", "배치 B", "식후")
        previous = Note("2026-06", "가상 럼", "차갑게 마셨다.")
        morning_id = self.notebook.save(morning)
        evening_id = self.notebook.save(evening)
        previous_id = self.notebook.save(previous)
        self.notebook.save(Note("2026-07-03", "가상 에일", "Soft Oak와 바닐라"))

        source = Observation(" Ｓoft   Oak ", "느꼈음", "좋았음",
                             "공개 메모에 부드러운 오크 향을 언급했다.", "https://example.org/gin")
        local = Observation("SOFT OAK", "미평가", "좋았음")
        first = Observation("soft\toak", "느꼈음")
        older = Observation("soft oak")
        self.notebook.save_observation(evening_id, source)
        self.notebook.save_observation(evening_id, local)
        self.notebook.save_observation(morning_id, first)
        self.notebook.save_observation(previous_id, older)
        self.notebook.save_observation(evening_id, Observation("SoftOak"))
        self.notebook.save_observation(previous_id, Observation("Amber"))

        summary = self.notebook.flavor_summary()
        self.assertEqual([item.descriptor for item in summary], ["Ｓoft   Oak", "Amber", "SoftOak"])
        oak = summary[0]
        self.assertEqual(oak.perceived_counts, {"느꼈음": 2, "미평가": 1})
        self.assertEqual(oak.preference_counts, {"좋았음": 1, "미평가": 2})
        self.assertEqual(
            [(t.note_id, t.note, t.observations) for t in oak.tastings],
            [(evening_id, evening, (source, local)),
             (morning_id, morning, (first,)),
             (previous_id, previous, (older,))],
        )

    def test_conflicts_and_abstentions_resolve_independently_on_each_axis(self):
        note = Note("2026-05", "가상 배 진", "차분한 향")
        first_id = self.notebook.save(note)
        second_id = self.notebook.save(note)
        for feedback in (Observation("배", "느꼈음", "좋았음"),
                         Observation("배", "못 느꼈음", "좋았음"),
                         Observation("배")):
            self.notebook.save_observation(first_id, feedback)
        for feedback in (Observation("배", "잘 모르겠음", "중립"),
                         Observation("배", "미평가", "아쉬웠음")):
            self.notebook.save_observation(second_id, feedback)

        [pear] = self.notebook.flavor_summary()
        self.assertEqual(pear.perceived_counts, {"응답 혼재": 1, "잘 모르겠음": 1})
        self.assertEqual(pear.preference_counts, {"좋았음": 1, "응답 혼재": 1})

    def test_edit_recomputes_rank_by_distinct_tastings(self):
        first_id = self.notebook.save(Note("2026-05-01", "가상 진", "첫날"))
        second_id = self.notebook.save(Note("2026-05-02", "가상 진", "다음 날"))
        for _ in range(3):
            self.notebook.save_observation(first_id, Observation("감귤", "느꼈음"))
        self.notebook.save_observation(first_id, Observation("후추", preference="아쉬웠음"))
        editable_id = self.notebook.save_observation(second_id, Observation("후추", "느꼈음"))
        before = self.notebook.flavor_summary()
        self.assertEqual([item.descriptor for item in before], ["후추", "감귤"])

        self.notebook.save_observation(second_id, Observation("감귤", "못 느꼈음"), editable_id)
        citrus, pepper = self.notebook.flavor_summary()
        self.assertEqual((citrus.descriptor, pepper.descriptor), ("감귤", "후추"))
        self.assertEqual(citrus.perceived_counts, {"느꼈음": 1, "못 느꼈음": 1})
        self.assertEqual([item.note_id for item in pepper.tastings], [first_id])
        self.assertEqual(pepper.perceived_counts, {"미평가": 1})


if __name__ == "__main__":
    unittest.main()
