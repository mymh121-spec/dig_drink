import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from notebook import Note, Notebook, Observation


class NoteSearchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "notes.sqlite3"

    def test_all_terms_can_span_note_fields_and_explicit_descriptors_only(self):
        notebook = Notebook(self.path)
        note = Note("2026-08-01", "가상 Ｗeiß 진", "사과 껍질", "Batch_7", "식후")
        chosen = notebook.save(note)
        notebook.save(replace(note, edition="BatchX7"))
        first = Observation("Ｐine", "느꼈음", "좋았음", "비공개 출처 문장", "https://example.org/secret")
        notebook.save_observation(chosen, first)
        notebook.save_observation(chosen, Observation("귤 향"))

        self.assertEqual(notebook.search("08 WEISS 껍질 batch_7 식후 pine 귤"), [(chosen, note)])
        self.assertEqual(notebook.search("batch_7"), [(chosen, note)])
        self.assertEqual(notebook.search("ＰＩＮＥ"), [(chosen, note)])
        for excluded in ("비공개", "secret", "example.org", "느꼈음", "좋았음", "미평가", "%"):
            with self.subTest(query=excluded):
                self.assertEqual(notebook.search(excluded), [])

    def test_offset_and_limit_apply_to_sorted_matches(self):
        notebook = Notebook(self.path)
        self.assertEqual(notebook.search(), [])
        self.assertEqual(notebook.search("missing", limit=2, offset=5), [])
        older = Note("2026-01", "가상 에일", "첫 번째")
        same_day = replace(older, tasted_on="2026-02-01", body="두 번째")
        later_id = replace(same_day, body="세 번째")
        last = replace(older, tasted_on="2026-03-01", body="네 번째")
        oldest_id = notebook.save(older)
        middle_id = notebook.save(same_day)
        newest_id = notebook.save(last)
        another_id = notebook.save(later_id)
        notebook.save(Note("2026-04", "가상 진", "다른 술"))
        expected = [(newest_id, last), (another_id, later_id), (middle_id, same_day), (oldest_id, older)]

        self.assertEqual(notebook.search("에일"), expected)
        self.assertEqual(notebook.search("에일", limit=2), expected[:2])
        self.assertEqual(notebook.search("에일", limit=2, offset=2), expected[2:])
        self.assertEqual(notebook.search("에일", offset=1), expected[1:])
        self.assertEqual(notebook.search("에일", limit=0), [])
        self.assertEqual(notebook.search("에일", offset=50), [])
        self.assertEqual(notebook.search("  \t  "), notebook.search())
        self.assertEqual(len(notebook.search()), 5)
        for options in ({"limit": -1}, {"offset": -1}, {"limit": 0, "offset": -1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                notebook.search(**options)

    def test_legacy_notes_and_observations_are_searchable_after_upgrade(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE notes (
                    id INTEGER PRIMARY KEY, tasted_on TEXT NOT NULL, drink TEXT NOT NULL,
                    body TEXT NOT NULL, edition TEXT NOT NULL, conditions TEXT NOT NULL,
                    import_key TEXT UNIQUE
                );
                CREATE TABLE observations (
                    id INTEGER PRIMARY KEY, note_id INTEGER NOT NULL REFERENCES notes(id),
                    descriptor TEXT NOT NULL, perceived TEXT NOT NULL, preference TEXT NOT NULL,
                    source_text TEXT NOT NULL, source_url TEXT NOT NULL
                );
                INSERT INTO notes VALUES (17, '2026-06', '가상 진', '오래된 메모', '', '', NULL);
                INSERT INTO notes VALUES (33, '2026-07', '가상 진', '다음 시음', '', '', NULL);
                INSERT INTO observations VALUES (34, 17, 'Ｆir', '느꼈음', '미평가', '', '');
            """)
        notebook = Notebook(self.path)
        selected = (17, Note("2026-06", "가상 진", "오래된 메모"))
        self.assertEqual(notebook.search("가상 fir"), [selected])
        self.assertEqual(notebook.search("다음 Fir"), [])
        self.assertEqual(Notebook(self.path).search("오래된"), [selected])

    def test_edit_and_repeat_import_refresh_matches_without_duplicating_tastings(self):
        notebook = Notebook(self.path)
        markdown = "## 2026년 6월 · 가상 에일\n\n처음 느낌"
        self.assertEqual(notebook.import_markdown(markdown), (1, 0))
        [(note_id, original)] = notebook.search("처음")
        feedback_id = notebook.save_observation(note_id, Observation("사과"))
        self.assertEqual(notebook.search("사과 느낌"), [(note_id, original)])
        edited = replace(original, body="다시 마신 소감")
        peer = Notebook(self.path)
        peer.save(edited, note_id)
        peer.save_observation(note_id, Observation("레몬"), feedback_id)
        self.assertEqual(notebook.import_markdown(markdown), (0, 1))
        self.assertEqual(notebook.search("처음"), [])
        self.assertEqual(notebook.search("사과"), [])
        self.assertEqual(notebook.search("레몬 다시"), [(note_id, edited)])
        self.assertEqual(notebook.search(), [(note_id, edited)])

    def test_external_sql_writes_moves_and_deletes_are_visible_without_custom_functions(self):
        notebook = Notebook(self.path)
        original = Note("2026-07", "가상 진", "식전 기록")
        initial_id = notebook.save(original)
        self.assertEqual(notebook.search("식전"), [(initial_id, original)])
        with closing(sqlite3.connect(self.path)) as external:
            with external:
                new_id = external.execute(
                    "INSERT INTO notes (tasted_on, drink, body, edition, conditions) "
                    "VALUES ('2026-08', '가상 진', '저녁 기록', '', '')"
                ).lastrowid
                obs_id = external.execute(
                    "INSERT INTO observations (note_id, descriptor, perceived, preference, source_text, source_url) "
                    "VALUES (?, '라임', '미평가', '미평가', '', '')", (initial_id,),
                ).lastrowid
            self.assertEqual(notebook.search("라임"), [(initial_id, original)])
            self.assertEqual([row_id for row_id, _ in notebook.search("저녁")], [new_id])
            with external:
                external.execute("UPDATE notes SET body='늦은 시음' WHERE id=?", (new_id,))
                external.execute("UPDATE observations SET note_id=?, descriptor='패션프루트' WHERE id=?",
                                 (new_id, obs_id))
            self.assertEqual(notebook.search("라임"), [])
            self.assertEqual(notebook.search("저녁"), [])
            self.assertEqual(notebook.search("식전 패션프루트"), [])
            self.assertEqual([row_id for row_id, _ in notebook.search("늦은 패션프루트")], [new_id])
            with external:
                external.execute("DELETE FROM observations WHERE id=?", (obs_id,))
            self.assertEqual(notebook.search("패션프루트"), [])
            with external:
                external.execute("DELETE FROM notes WHERE id=?", (new_id,))
        reopened = Notebook(self.path)
        self.assertEqual(reopened.search("늦은"), [])
        self.assertEqual(reopened.search(), [(initial_id, original)])


if __name__ == "__main__":
    unittest.main()
