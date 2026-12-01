import unittest
from dataclasses import replace

from catalog import Product, load_catalog
from drink_request import recommend, selection_index


class DrinkRequestTests(unittest.TestCase):
    def setUp(self):
        self.pale = Product(
            name="Fictional Pine Ale", korean_name="가상 물결 에일", country="미국", category="맥주",
            producer="시연 양조장", tags=("호밀",), flavor_tags=("감귤", "솔향"), evidence="시연용 제품 설명",
            url="https://example.org/ale", checked_on="2026-11-13",
        )
        self.other = replace(self.pale, name="Fictional Gold", korean_name="가상 금빛 에일",
                             producer="또다른 양조장", flavor_tags=("감귤", "단맛"))
        self.rum = replace(self.pale, name="Fictional Rum", korean_name="가상 럼",
                           country="자메이카", category="럼", tags=("복숭아",), flavor_tags=("복숭아",))
        self.catalog = [self.other, self.rum, self.pale]

    def test_country_category_and_sensory_conditions_allow_korean_conversational_forms(self):
        for query in ("솔향 나는 미국 맥주를 찾고 싶어", "미국 맥주 중에 솔향 나는 걸 추천해줘",
                      "솔향이 나는 맥주", "미국산 맥주 중 솔 향 나는 술 보여 줘"):
            with self.subTest(query=query):
                found = recommend(self.catalog, query)
                self.assertEqual(found.products, (self.pale,))
                self.assertIn("솔향", found.message)
        self.assertEqual(recommend(self.catalog, "맥주 뭐 있어?").products, (self.other, self.pale))
        self.assertEqual(recommend(self.catalog, "감귤과 솔향 나는 맥주").products, (self.pale,))
        self.assertEqual(recommend(self.catalog, "달달한 맥주 추천해줘").products, (self.other,))

    def test_generic_unknown_no_match_and_unsupported_constraints_do_not_return_partial_results(self):
        self.assertEqual(recommend(self.catalog, "전체 목록 보여줘").products, tuple(self.catalog))
        for query in ("뭐가 좋을까", "추천해줘", "오렌지 향 폭발하는 미국 맥주", "프랑스 럼",
                      "달지 않은 맥주", "미국 맥주 3만원 이하", "솔향이 없는 미국 맥주",
                      "미국 또는 자메이카 술", "맥주와 럼", "미국 자메이카 맥주"):
            with self.subTest(query=query):
                answer = recommend(self.catalog, query)
                self.assertFalse(answer.products)
                self.assertTrue(answer.message)
        self.assertIn("단맛", recommend([self.pale], "달달한 맥주").message)

    def test_source_search_words_and_tasting_aromas_are_not_ingredients(self):
        self.assertEqual(recommend(self.catalog, "복숭아 향 나는 럼").products, (self.rum,))
        for query in ("복숭아로 만든 럼", "복숭아를 넣은 럼", "원료가 복숭아인 럼"):
            with self.subTest(query=query):
                answer = recommend(self.catalog, query)
                self.assertEqual(answer.products, ())
                self.assertIn("원재료", answer.message)
        self.assertFalse(recommend(self.catalog, "호밀 향 나는 맥주").products)
        self.assertFalse(recommend(self.catalog, "호밀과 감귤 향이 나는 맥주").products)
        self.assertTrue(recommend(self.catalog, "호밀 맥주").products)

    def test_exact_name_follow_ups_and_numbered_results(self):
        for query in ("가상 물결 에일 보여줘", "Ｆictional Pine Ale", "가상물결에일"):
            self.assertEqual(recommend(self.catalog, query).products, (self.pale,))
        named = replace(self.pale, korean_name="가상 무알코올 에일")
        self.assertEqual(recommend([named], "가상 무알코올 에일 보여 줘").products, (named,))
        for text, expected in (("첫 번째 술 보여줘", 0), ("두 번째", 1), ("2번", 1),
                               ("3번 제품 자세히 보여 줘", 2), ("세 번째 걸로 할게", 2),
                               ("0번", None), ("Batch 2", None), ("2번 배치가 들어간 술", None)):
            with self.subTest(text=text):
                self.assertEqual(selection_index(text), expected)

    def test_bundled_examples_yield_only_the_matching_public_evidence(self):
        catalog = load_catalog()
        answer = recommend(catalog, "솔향 나는 미국 맥주를 찾고 싶어")
        self.assertIn("sierra-nevada-pale-ale", [product.catalog_id for product in answer.products])
        for product in answer.products:
            self.assertEqual((product.country, product.category), ("미국", "맥주"))
            self.assertIn("솔향", product.flavor_tags)
        self.assertEqual(recommend(catalog, "복숭아로 만든 럼").products, ())


if __name__ == "__main__":
    unittest.main()
