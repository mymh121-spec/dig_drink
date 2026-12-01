import unittest
from dataclasses import fields
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import FeedbackDialog
from notebook import Observation


class Field:
    def __init__(self):
        self.value = ""

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FeedbackSelectionTests(unittest.TestCase):
    def setUp(self):
        self.original = Observation("기존 향", "느꼈음", "좋았음", "시연 자료", "https://example.org/gin")
        self.latest = Observation("Ｃitrus  Peel", "못 느꼈음", "미평가")
        self.dialog = SimpleNamespace(
            records={24: self.latest, 7: Observation("citrus peel", "느꼈음"), 3: self.original},
            original=Mock(), descriptor_entry=Mock(), status=Field(),
            fields={f.name: Field() for f in fields(Observation)}, restore_selection=Mock(),
            notebook=Mock(), save=Mock(),
        )
        self.dialog.form_value = partial(FeedbackDialog.form_value, self.dialog)
        self.dialog.can_leave = partial(FeedbackDialog.can_leave, self.dialog)
        self.dialog.load = Mock(wraps=partial(FeedbackDialog.load, self.dialog))
        self.dialog.load(3)
        self.dialog.load.reset_mock()
        confirm = patch("app.messagebox.askyesno", return_value=False)
        self.confirm = confirm.start()
        self.addCleanup(confirm.stop)

    def choose(self, phrase):
        self.dialog.original.tag_ranges.return_value = () if phrase is None else ("1.0", "2.4")
        self.dialog.original.get.return_value = phrase
        FeedbackDialog.use_selected_phrase(self.dialog)
        self.dialog.save.assert_not_called()
        self.dialog.notebook.save_observation.assert_not_called()

    def test_empty_selection_and_selected_whitespace_leave_draft_alone(self):
        self.dialog.fields["preference"].set("아쉬웠음")
        before = self.dialog.form_value()
        for phrase in (None, " \t\n "):
            with self.subTest(phrase=phrase):
                self.choose(phrase)
                self.assertEqual(self.dialog.form_value(), before)
                self.assertEqual(self.dialog.item_id, 3)
                self.dialog.load.assert_not_called()
                self.confirm.assert_not_called()

    def test_unseen_phrase_opens_unsaved_draft_with_only_normalized_descriptor(self):
        self.choose("  구운\n   보리\t향  ")
        self.dialog.load.assert_called_once_with(None)
        self.assertIsNone(self.dialog.item_id)
        self.assertEqual(self.dialog.form_value(), Observation("구운 보리 향"))
        self.assertEqual(self.dialog.saved, Observation(""))
        self.assertEqual(self.dialog.records[3], self.original)

    def test_selected_phrase_matching_current_draft_preserves_unsaved_values(self):
        self.dialog.fields["descriptor"].set("ＣITRUS  Peel")
        self.dialog.fields["perceived"].set("잘 모르겠음")
        self.dialog.fields["source_text"].set("작성 중인 표현")
        before = self.dialog.form_value()
        self.choose("citrus\tpeel")
        self.assertEqual(self.dialog.form_value(), before)
        self.assertEqual(self.dialog.item_id, 3)
        self.dialog.load.assert_not_called()
        self.confirm.assert_not_called()

    def test_existing_normalized_phrase_restores_highest_id_with_its_saved_values(self):
        self.choose("\nCITRUS  peel ")
        self.dialog.load.assert_called_once_with(24)
        self.assertEqual(self.dialog.item_id, 24)
        self.assertEqual(self.dialog.form_value(), self.latest)

    def test_cancel_keeps_current_draft_for_existing_and_new_phrase(self):
        self.dialog.fields["preference"].set("중립")
        before = self.dialog.form_value()
        for phrase in ("citrus peel", "새 향"):
            with self.subTest(phrase=phrase):
                self.confirm.reset_mock()
                self.choose(phrase)
                self.confirm.assert_called_once()
                self.dialog.load.assert_not_called()
                self.assertEqual(self.dialog.item_id, 3)
                self.assertEqual(self.dialog.form_value(), before)


if __name__ == "__main__":
    unittest.main()
