import unittest
from dataclasses import replace
from unittest.mock import Mock

from app import CatalogDialog
from catalog import Product


class ResultList:
    """The selection behavior used from Tk's single-selection Listbox."""

    def __init__(self):
        self.rows = []
        self.selected = ()

    def delete(self, *_):
        self.rows.clear()
        self.selected = ()

    def insert(self, _, value):
        self.rows.append(value)

    def curselection(self):
        return self.selected

    def selection_clear(self, *_):
        self.selected = ()

    def selection_set(self, index):
        assert 0 <= index < len(self.rows)
        self.selected = (index,)

    def see(self, _):
        pass


class DrinkConversationTests(unittest.TestCase):
    def setUp(self):
        pale = Product(name="Demo Ale", korean_name="가상 에일", country="미국", category="맥주",
                       producer="가상 양조장", evidence="솔향이 난다.", tags=("맥아",), flavor_tags=("솔향",),
                       url="https://example.org/ale", checked_on="2026-11-01")
        self.gin = replace(pale, name="Example Gin", korean_name="가상 진", category="진", country="핀란드")
        self.beer = replace(pale, name="Example Lager", korean_name="가상 라거", flavor_tags=("감귤",))
        self.other_gin = replace(self.gin, name="Other Gin", korean_name="다른 가상 진", flavor_tags=("감귤",))
        self.dialog = object.__new__(CatalogDialog)
        self.dialog.products = [pale, self.gin, self.beer, self.other_gin]
        self.dialog.matches = []
        self.dialog.preference_matches = []
        self.dialog.request_text = Mock()
        self.dialog.status = Mock()
        self.dialog.reply = Mock()
        self.dialog.render = Mock()
        self.dialog.detail = Mock()
        self.dialog.listing = ResultList()
        self.dialog.notebook = Mock()
        self.dialog.notebook.save_interest.return_value = (123, True)

    def test_new_request_resets_list_and_ordinal_only_selects_until_explicit_save(self):
        self.dialog.submit_request("미국 맥주 추천해줘")
        self.dialog.submit_request("두 번째 술 보여 줘")
        [old_index] = self.dialog.listing.curselection()
        self.assertEqual(self.dialog.matches[old_index], self.beer)
        self.dialog.submit_request("핀란드 진을 찾아줘")
        self.assertEqual(self.dialog.matches, [self.gin, self.other_gin])
        self.assertEqual(self.dialog.listing.curselection(), ())
        self.dialog.submit_request("첫 번째")
        self.dialog.notebook.save_interest.assert_not_called()
        self.dialog.submit_request("이 술을 관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_called_once_with(self.gin)

    def test_no_match_or_uncertain_request_cannot_save_an_earlier_product(self):
        for request in ("미국 럼", "가격 1만원 이하인 술"):
            with self.subTest(request=request):
                self.dialog.submit_request("맥주 추천해줘")
                self.dialog.submit_request("2번")
                self.dialog.submit_request(request)
                self.assertEqual(self.dialog.matches, [])
                self.dialog.submit_request("관심 목록에 담아줘")
                self.dialog.notebook.save_interest.assert_not_called()

    def test_one_sentence_can_name_the_candidate_to_save(self):
        self.dialog.submit_request("미국 맥주")
        self.dialog.submit_request("첫 번째 보여줘")
        self.dialog.submit_request("두 번째 술을 관심 목록에 담아 줘")
        self.dialog.notebook.save_interest.assert_called_once_with(self.beer)
        self.dialog.notebook.save_interest.reset_mock()
        self.dialog.submit_request("가상 제품을 관심 목록에 담아줘")
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_not_called()

    def test_out_of_range_followup_clears_previous_selection_before_save(self):
        self.dialog.submit_request("미국 맥주")
        self.dialog.submit_request("두 번째")
        self.dialog.submit_request("99번")
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_not_called()
        self.dialog.submit_request("2번")
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_called_once_with(self.beer)

    def test_ingredient_followup_is_read_only_and_only_shows_the_selected_producers_ingredients(self):
        local = replace(self.beer, country="한국", name="Korean Hops Ale", korean_name="가상 한국 에일",
                        ingredient_tags=("시트라 홉",), flavor_tags=("복숭아",))
        self.dialog.products = [self.beer, local]
        self.dialog.submit_request("맥주 추천해줘")
        self.dialog.submit_request("원재료 알려줘")
        self.assertIn("먼저", self.dialog.reply.set.call_args.args[0])
        self.assertEqual(self.dialog.listing.curselection(), ())

        self.dialog.submit_request("두 번째 술 원재료 알려줘")
        self.assertEqual(self.dialog.listing.curselection(), (1,))
        answer = self.dialog.reply.set.call_args.args[0]
        for public_field in (local.korean_name, "부분 목록", "시트라 홉", local.producer, local.checked_on):
            self.assertIn(public_field, answer)
        self.assertNotIn("복숭아", answer)
        self.dialog.detail.yview.assert_called_with("producer_evidence")

        self.dialog.submit_request("가상 라거 원재료 알려줘")
        self.assertEqual(self.dialog.listing.curselection(), (0,))
        self.assertIn("확인한 원재료 표기가 없", self.dialog.reply.set.call_args.args[0])
        self.assertNotIn("맥아", self.dialog.reply.set.call_args.args[0])
        self.assertEqual(self.dialog.matches, [self.beer, local])
        self.assertEqual(self.dialog.notebook.mock_calls, [])

    def test_ambiguous_ingredient_question_clears_stale_target_before_saving(self):
        self.dialog.submit_request("미국 맥주")
        self.dialog.submit_request("첫 번째")
        self.assertEqual(self.dialog.listing.curselection(), (0,))
        self.dialog.submit_request("가상 원재료 알려줘")
        self.assertEqual(self.dialog.listing.curselection(), ())
        self.dialog.submit_request("관심 목록에 담아줘")
        self.dialog.notebook.save_interest.assert_not_called()


if __name__ == "__main__":
    unittest.main()
