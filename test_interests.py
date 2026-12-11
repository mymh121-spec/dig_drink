import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path
from threading import Barrier

from catalog import Product
from notebook import Note, Notebook, Observation, RecipeDraft


class InterestTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "notebook.sqlite3"
        self.notebook = Notebook(self.path)
        self.product = Product(
            name="Example River Gin", korean_name="가상 강물 진", producer="Example House",
            country="핀란드", category="진", evidence="시연용으로 만든 제품",
            tags=("솔잎",), url="https://example.org/gin", checked_on="2026-11-01",
            catalog_id="example-river",
        )

    def test_duplicate_interest_keeps_first_reason_and_product_snapshot_after_reopen(self):
        reason = "솔잎과 허브 향 차이를 마셔 보며 확인하고 싶다."
        interest_id, created = self.notebook.save_interest(self.product, reason)
        self.assertTrue(created)
        revised = replace(self.product, url="https://example.org/new", korean_name="새 가상 이름")
        reopened = Notebook(self.path)
        self.assertEqual(reopened.save_interest(revised, "다른 이유"), (interest_id, False))
        [saved] = reopened.interests()
        self.assertEqual((saved.id, saved.name, saved.korean_name, saved.producer),
                         (interest_id, self.product.name, self.product.korean_name, self.product.producer))
        self.assertEqual((saved.country, saved.category, saved.source_url, saved.reason, saved.tasting_count),
                         (self.product.country, self.product.category, self.product.url, reason, 0))
        self.assertEqual(date.fromisoformat(saved.added_on).isoformat(), saved.added_on)

    def test_retastings_use_link_identity_with_a_fallback_for_old_notes(self):
        linked, _ = self.notebook.save_interest(self.product)
        other, _ = self.notebook.save_interest(replace(self.product, catalog_id="other-gin"))
        note = Note("2026-11", self.product.korean_name, "원문", "배치 A")
        first = self.notebook.save(note, interest_id=linked)
        translated = self.notebook.save(replace(note, drink=self.product.name, edition="배치 B"), interest_id=linked)
        legacy = self.notebook.save(note)
        unrelated = self.notebook.save(note, interest_id=other)
        self.assertEqual({i for i, _ in self.notebook.other_tastings(first, note.drink)}, {translated, legacy})
        self.assertEqual(self.notebook.compare_flavors(first, translated), [])
        self.assertEqual(self.notebook.compare_flavors(first, legacy), [])
        with self.assertRaises(ValueError):
            self.notebook.compare_flavors(first, unrelated)

    def test_source_page_does_not_define_product_identity(self):
        first = replace(self.product, catalog_id="")
        revised = replace(first, url="https://example.org/revised")
        other = replace(first, name="Example Orchard Gin", korean_name="가상 과수원 진")
        self.assertEqual(first.key, revised.key)
        self.assertNotEqual(first.key, other.key)
        first_id, _ = self.notebook.save_interest(first)
        self.assertEqual(self.notebook.save_interest(revised), (first_id, False))
        other_id, created = self.notebook.save_interest(other)
        self.assertTrue(created)
        self.assertNotEqual(first_id, other_id)

        first_identified, _ = self.notebook.save_interest(self.product)
        second_identified, created = self.notebook.save_interest(replace(self.product, catalog_id="example-2"))
        self.assertTrue(created)
        self.assertNotEqual(first_identified, second_identified)

    def test_link_is_explicit_and_preserved_across_edits_and_repeated_tastings(self):
        interest_id, _ = self.notebook.save_interest(self.product, "취향과 맞을지 궁금하다.")
        first = Note("2026-09-10", self.product.korean_name, "풀 향", "배치 1", "식전")
        second = replace(first, body="매운 향", conditions="식후")
        third = replace(first, tasted_on="2026-08", body="잘 모르겠다.")
        self.notebook.save(first)
        first_id = self.notebook.save(first, interest_id=interest_id)
        second_id = self.notebook.save(second, interest_id=interest_id)
        third_id = self.notebook.save(third, interest_id=interest_id)
        edited = replace(first, drink="라벨에 적힌 가상 강물 진", body="다시 보니 솔잎 향")
        self.notebook.save(edited, first_id)

        reopened = Notebook(self.path)
        self.assertEqual(
            reopened.interest_tastings(interest_id),
            [(second_id, second), (first_id, edited), (third_id, third)],
        )
        [saved] = reopened.interests()
        self.assertEqual(saved.tasting_count, 3)
        self.assertEqual(saved.reason, "취향과 맞을지 궁금하다.")
        self.assertEqual(len(reopened.search()), 4)

    def test_failed_tasting_save_does_not_consume_interest_or_leave_unlinked_note(self):
        interest_id, _ = self.notebook.save_interest(self.product)
        note = Note("2026-09-10", self.product.korean_name, "가볍다.")
        with self.assertRaises(ValueError):
            self.notebook.save(note, interest_id=interest_id + 1000)
        with self.assertRaises(ValueError):
            self.notebook.save(replace(note, body=""), interest_id=interest_id)
        self.assertEqual(self.notebook.search(), [])
        self.assertEqual(self.notebook.interest_tastings(interest_id), [])
        [saved] = self.notebook.interests()
        self.assertEqual((saved.id, saved.tasting_count), (interest_id, 0))

    def test_legacy_note_with_same_name_remains_unlinked(self):
        legacy = self.path.with_name("legacy.sqlite3")
        note = Note("2026-07", self.product.korean_name, "기존 기록", "배치 A", "실온")
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("""
                CREATE TABLE notes (
                    id INTEGER PRIMARY KEY, tasted_on TEXT NOT NULL, drink TEXT NOT NULL,
                    body TEXT NOT NULL, edition TEXT NOT NULL, conditions TEXT NOT NULL,
                    import_key TEXT UNIQUE
                )
            """)
            db.execute(
                "INSERT INTO notes VALUES (7, ?, ?, ?, ?, ?, NULL)",
                (note.tasted_on, note.drink, note.body, note.edition, note.conditions),
            )
        notebook = Notebook(legacy)
        interest_id, _ = notebook.save_interest(self.product)
        self.assertEqual(notebook.search(), [(7, note)])
        self.assertEqual(notebook.interest_tastings(interest_id), [])
        linked = replace(note, tasted_on="2026-11")
        linked_id = notebook.save(linked, interest_id=interest_id)
        self.assertEqual(Notebook(legacy).interest_tastings(interest_id), [(linked_id, linked)])

    def test_correcting_imported_tasting_link_preserves_source_and_recipe_history(self):
        sibling = replace(self.product, catalog_id="other-river", url="https://example.org/other-river")
        first_id, _ = self.notebook.save_interest(self.product, "첫 제품의 이유")
        second_id, _ = self.notebook.save_interest(sibling, "다른 제품의 이유")
        markdown = f"## 2026년 8월 · {self.product.korean_name}\n\n처음 마신 인상"
        self.assertEqual(self.notebook.import_markdown(markdown), (1, 0))
        [(note_id, original)] = self.notebook.search()
        edited = replace(original, body="다시 살펴본 원문", edition="라벨 배치 #5", conditions="실온")
        self.notebook.save(edited, note_id)
        self.assertTrue(self.notebook.link_interest_tasting(first_id, note_id))
        self.assertFalse(self.notebook.link_interest_tasting(first_id, note_id))
        observation = Observation("솔잎", "느꼈음", "좋았음", "예전에 참고했던 문장", self.product.url)
        observation_id = self.notebook.save_observation(note_id, observation)
        recipe = self.notebook.create_recipe(self.product, RecipeDraft("가상 배치", goal="솔잎 향"))
        self.notebook.link_recipe_tasting(recipe.recipe_id, 1, note_id)

        with self.assertRaises(ValueError):
            self.notebook.link_interest_tasting(second_id, note_id)
        self.assertFalse(self.notebook.unlink_interest_tasting(second_id, note_id))
        self.assertEqual(self.notebook.tasting_feedback(note_id)[1], self.product.key)
        self.assertTrue(self.notebook.unlink_interest_tasting(first_id, note_id))
        self.assertFalse(self.notebook.unlink_interest_tasting(first_id, note_id))
        self.assertIsNone(self.notebook.tasting_feedback(note_id)[1])
        self.assertTrue(self.notebook.link_interest_tasting(second_id, note_id))

        reopened = Notebook(self.path)
        self.assertEqual(reopened.import_markdown(markdown), (0, 1))
        self.assertEqual(reopened.search(), [(note_id, edited)])
        self.assertEqual(reopened.tasting_feedback(note_id), ([(observation_id, observation)], sibling.key))
        self.assertEqual(reopened.recipe_tastings(recipe.recipe_id, 1), [(note_id, edited)])
        self.assertEqual(reopened.recipe_versions(recipe.recipe_id), [recipe])
        self.assertEqual(reopened.interest_tastings(first_id), [])
        self.assertEqual(reopened.interest_tastings(second_id), [(note_id, edited)])
        self.assertEqual({item.id: item.tasting_count for item in reopened.interests()},
                         {first_id: 0, second_id: 1})

    def test_invalid_ids_leave_the_existing_link_untouched(self):
        interest_id, _ = self.notebook.save_interest(self.product)
        note = Note("2026-08", "가상 진", "허브 향")
        note_id = self.notebook.save(note, interest_id=interest_id)
        for action in (self.notebook.link_interest_tasting, self.notebook.unlink_interest_tasting):
            for args in ((interest_id + 100, note_id), (interest_id, note_id + 100)):
                with self.subTest(action=action.__name__, args=args), self.assertRaises(ValueError):
                    action(*args)
        self.assertEqual(self.notebook.interest_tastings(interest_id), [(note_id, note)])

    def test_concurrent_equal_and_conflicting_requests_link_exactly_once(self):
        first_id, _ = self.notebook.save_interest(self.product)
        sibling = replace(self.product, catalog_id="other-river")
        second_id, _ = self.notebook.save_interest(sibling)
        peers = [Notebook(self.path), Notebook(self.path)]
        for target_ids, loser_result in (((first_id, first_id), False), ((first_id, second_id), "conflict")):
            with self.subTest(target_ids=target_ids):
                note_id = self.notebook.save(Note("2026-08", self.product.korean_name, "감귤 향"))
                ready = Barrier(2)

                def attach(peer, interest_id):
                    ready.wait(timeout=10)
                    try:
                        return peer.link_interest_tasting(interest_id, note_id)
                    except ValueError:
                        return "conflict"

                with ThreadPoolExecutor(max_workers=2) as executor:
                    futures = [executor.submit(attach, peer, target_id)
                               for peer, target_id in zip(peers, target_ids)]
                    results = [future.result(timeout=15) for future in futures]
                self.assertCountEqual(results, [True, loser_result])
                winning_interest = target_ids[results.index(True)]
                self.assertEqual(self.notebook.tasting_feedback(note_id)[1],
                                 self.product.key if winning_interest == first_id else sibling.key)


if __name__ == "__main__":
    unittest.main()
