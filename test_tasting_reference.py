import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from catalog import Product
from notebook import Note, Notebook, Observation, RecipeDraft


class TastingReferenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "synthetic.sqlite3"
        self.notebook = Notebook(self.path)
        self.product = Product(
            name="Fictional Apple Ale", korean_name="가상 사과 에일", producer="가상 강변 양조장",
            country="미국", category="맥주", evidence="양조사는 향에서 잘 익은 사과를 묘사한다.",
            tags=("맥아",), flavor_tags=("잘 익은 사과",), url="https://example.org/apple-ale",
            checked_on="2026-07-09", catalog_id="example-apple",
        )
        self.note = Note("2026-08", self.product.korean_name, "내가 적은 시음 메모", "배치 1", "실온")

    def test_reference_uses_official_sensory_description_without_assuming_personal_ratings(self):
        reference = self.product.reference_observation("잘 익은 사과")
        self.assertIsInstance(reference, Observation)
        self.assertEqual((reference.descriptor, reference.perceived, reference.preference),
                         ("잘 익은 사과", "미평가", "미평가"))
        self.assertEqual(reference.source_url, self.product.url)
        for detail in (self.product.producer, self.product.evidence, self.product.checked_on):
            self.assertIn(detail, reference.source_text)
        self.assertTrue(any(name in reference.source_text for name in (self.product.name, self.product.korean_name)))
        for unsupported in ("맥아", "사과", "없는 표현", ""):
            with self.subTest(descriptor=unsupported), self.assertRaises(ValueError):
                self.product.reference_observation(unsupported)

    def test_product_lookup_never_infers_a_product_from_tasting_name_or_recipe(self):
        with self.assertRaises(ValueError):
            self.notebook.tasting_feedback(21)
        self.notebook.save_interest(self.product, "시연용 관심 이유")
        plain = self.notebook.save(self.note)
        self.assertEqual(self.notebook.tasting_feedback(plain), ([], None))
        recipe = self.notebook.create_recipe(self.product, RecipeDraft("가상 시음 배치", goal="사과 향"))
        self.notebook.link_recipe_tasting(recipe.recipe_id, 1, plain)
        self.assertIsNone(Notebook(self.path).tasting_feedback(plain)[1])

    def test_same_name_tastings_resolve_only_the_saved_interest_key_after_reopen(self):
        sibling = replace(self.product, catalog_id="example-apple-two", url="https://example.org/two")
        legacy = replace(self.product, catalog_id="", producer="가상 숲 양조장", url="https://example.org/forest")
        products = (self.product, sibling, legacy)
        self.assertEqual(len({product.key for product in products}), 3)
        linked = []
        for product in products:
            interest_id, created = self.notebook.save_interest(product)
            self.assertTrue(created)
            linked.append(self.notebook.save(self.note, interest_id=interest_id))
        recipe = self.notebook.create_recipe(sibling, RecipeDraft("다른 제품의 레시피", plan="향 비교"))
        self.notebook.link_recipe_tasting(recipe.recipe_id, 1, linked[0])
        self.notebook.save(replace(self.note, drink="내가 붙인 다른 이름"), linked[0])

        reopened = Notebook(self.path)
        self.assertEqual([reopened.tasting_feedback(note_id)[1] for note_id in linked],
                         [product.key for product in products])
        with self.assertRaises(ValueError):
            reopened.tasting_feedback(1000)

    def test_explicit_save_persists_source_on_one_note_and_leaves_its_text_intact(self):
        interest_id, _ = self.notebook.save_interest(self.product)
        note_id = self.notebook.save(self.note, interest_id=interest_id)
        other_id = self.notebook.save(self.note, interest_id=interest_id)
        reference = self.product.reference_observation("잘 익은 사과")
        self.assertEqual(self.notebook.observations(note_id), [])
        observation_id = self.notebook.save_observation(note_id, reference)
        reopened = Notebook(self.path)
        self.assertEqual(reopened.tasting_feedback(note_id), ([(observation_id, reference)], self.product.key))
        self.assertEqual(reopened.tasting_feedback(other_id), ([], self.product.key))
        self.assertEqual(dict(reopened.search())[note_id], self.note)


if __name__ == "__main__":
    unittest.main()
