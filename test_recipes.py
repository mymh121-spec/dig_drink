import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier

from catalog import Product
from notebook import Note, Notebook, RecipeDraft


class RecipeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "notebook.sqlite3"
        self.notebook = Notebook(self.path)
        self.product = Product(
            name="Example Apple Ale", korean_name="가상 사과 에일", producer="Example House",
            country="미국", category="맥주", evidence="제품 소개에 사과 향이 적혀 있다.",
            tags=("사과",), url="https://example.org/ale", checked_on="2026-11-09",
            catalog_id="example-apple",
        )
        self.draft = RecipeDraft("가벼운 사과 향", goal="마신 뒤 사과 향이 은은하게 남으면 좋겠다.")

    def test_public_recipe_and_product_description_are_distinct_source_snapshots(self):
        published = replace(self.product, recipe_url="https://example.org/recipe",
                            recipe_summary="양조자가 공개한 시연용 에일 레시피")
        for product, kind, url, summary in (
            (published, "공개 레시피", published.recipe_url, published.recipe_summary),
            (self.product, "제품 설명", self.product.url, self.product.evidence),
        ):
            with self.subTest(kind=kind):
                first = self.notebook.create_recipe(product, self.draft)
                self.assertEqual(first.version, 1)
                self.assertEqual((first.product_name, first.product_key), (product.korean_name, product.key))
                self.assertEqual((first.source_kind, first.source_url, first.source_summary), (kind, url, summary))
                self.assertEqual(first.draft, self.draft)
                revised = self.notebook.revise_recipe(first.recipe_id, 1, replace(self.draft, plan="온도 기록"))
                self.assertEqual((revised.source_kind, revised.source_url, revised.source_summary), (kind, url, summary))
                self.assertEqual((revised.product_name, revised.product_key), (first.product_name, first.product_key))

    def test_independent_recipes_from_one_product_keep_only_latest_in_list(self):
        first = self.notebook.create_recipe(self.product, self.draft)
        separate = self.notebook.create_recipe(self.product, self.draft)
        self.assertNotEqual(first.recipe_id, separate.recipe_id)
        plan_only = RecipeDraft("새 목표", plan="향 비교를 기록한다.")
        revision = self.notebook.revise_recipe(first.recipe_id, 1, plan_only)
        self.assertEqual((revision.recipe_id, revision.version, revision.draft), (first.recipe_id, 2, plan_only))
        unchanged = self.notebook.revise_recipe(first.recipe_id, 2, plan_only)
        self.assertEqual(unchanged, revision)

        reopened = Notebook(self.path)
        self.assertCountEqual(reopened.recipes(), [revision, separate])
        self.assertEqual(reopened.recipe_versions(first.recipe_id), [revision, first])
        self.assertEqual(reopened.recipe_versions(separate.recipe_id), [separate])

    def test_invalid_drafts_and_missing_recipe_id_leave_versions_untouched(self):
        first = self.notebook.create_recipe(self.product, self.draft)
        for invalid in (RecipeDraft(" ", goal="사과 향"), RecipeDraft("구상"), RecipeDraft("구상", " ", "\t")):
            with self.subTest(draft=invalid):
                with self.assertRaises(ValueError):
                    self.notebook.create_recipe(self.product, invalid)
                with self.assertRaises(ValueError):
                    self.notebook.revise_recipe(first.recipe_id, 1, invalid)
        with self.assertRaises(ValueError):
            self.notebook.revise_recipe(first.recipe_id + 100, 1, self.draft)
        self.assertEqual(self.notebook.recipes(), [first])
        self.assertEqual(self.notebook.recipe_versions(first.recipe_id), [first])

    def test_two_writers_cannot_both_replace_the_same_version(self):
        first = self.notebook.create_recipe(self.product, self.draft)
        peers = [Notebook(self.path), Notebook(self.path)]
        ready = Barrier(2)

        def save_from_window(window, plan):
            ready.wait(timeout=10)
            return window.revise_recipe(first.recipe_id, 1, replace(self.draft, plan=plan))

        saved = []
        stale = 0
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(save_from_window, peer, plan)
                       for peer, plan in zip(peers, ("시음 온도를 기록한다.", "향 표현을 비교한다."))]
            for future in futures:
                try:
                    saved.append(future.result(timeout=15))
                except ValueError:
                    stale += 1

        self.assertEqual(stale, 1)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].version, 2)
        self.assertEqual(self.notebook.recipe_versions(first.recipe_id), [saved[0], first])
        with self.assertRaises(ValueError):
            self.notebook.revise_recipe(first.recipe_id, 1, saved[0].draft)

    def test_opening_a_legacy_notes_database_preserves_existing_records(self):
        legacy = self.path.with_name("legacy.sqlite3")
        note = Note("2026-06", "가상 에일", "사과 껍질 향", "배치 1", "식전")
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("""
                CREATE TABLE notes (
                    id INTEGER PRIMARY KEY, tasted_on TEXT NOT NULL, drink TEXT NOT NULL,
                    body TEXT NOT NULL, edition TEXT NOT NULL, conditions TEXT NOT NULL,
                    import_key TEXT UNIQUE
                )
            """)
            db.execute(
                "INSERT INTO notes VALUES (21, ?, ?, ?, ?, ?, NULL)",
                (note.tasted_on, note.drink, note.body, note.edition, note.conditions),
            )
        notebook = Notebook(legacy)
        self.assertEqual(notebook.recipes(), [])
        created = notebook.create_recipe(self.product, self.draft)
        reopened = Notebook(legacy)
        self.assertEqual(reopened.search(), [(21, note)])
        self.assertEqual(reopened.recipes(), [created])


if __name__ == "__main__":
    unittest.main()
