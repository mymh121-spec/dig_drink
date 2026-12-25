"""Recalculation, local source checks, and explicit editor saves on synthetic data."""

import sqlite3
import tempfile
import tkinter as tk
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from catalog import load_catalog
from notebook import Note, Notebook, calculation_source
from producer import recipe_sketch, resize_recipe, resolve_brief
from recipe_ui import RecipeDialog


OLD = "기주 500mL로 단맛을 줄여줘"
NEW = "기주 1L로 단맛을 줄여줘"
MEMO = "\n\n직접 추가한 비교 결과\n500mL 시료에 붙인 표시는 그대로 둔다."


class RecipeCalculations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.products = load_catalog()
        cls.gin = next(p for p in cls.products if p.fruit_infusion)
        cls.ale = next(p for p in cls.products if p.hop_schedule)

    def test_repeated_resizing_uses_source_and_preserves_title_and_suffix(self):
        draft = recipe_sketch(self.gin, OLD)
        actual = replace(draft, title="그대로 둘 제목", plan=draft.plan + MEMO)
        for goal in (NEW, OLD.replace("500mL", "37.5cL"), OLD):
            actual = resize_recipe(self.gin, actual.goal, replace(actual, goal=goal))
            self.assertEqual(actual.title, "그대로 둘 제목")
            self.assertEqual(actual.plan, recipe_sketch(self.gin, goal).plan + MEMO)

    def test_ale_updates_both_schedule_and_trial_lines(self):
        goal = "5L 배치로 감귤 향을 더하고 쓴맛은 줄여줘"
        draft = recipe_sketch(self.ale, goal)
        changed = replace(draft, goal=goal.replace("5L", "10L"), plan=draft.plan + MEMO)
        updated = resize_recipe(self.ale, goal, changed)
        expected = recipe_sketch(self.ale, changed.goal)
        self.assertEqual(updated, replace(expected, plan=expected.plan + MEMO))
        self.assertNotIn("대조 14.98g", updated.plan)
        self.assertIn("요청한 배치 용량   10L", updated.plan)

    def test_do_not_rewrite_manually_changed_formula_or_new_goal(self):
        draft = recipe_sketch(self.gin, OLD)
        for form in (replace(draft, plan=draft.plan.replace("500mL", "직접 계량"), goal=NEW),
                     replace(draft, goal=NEW.replace("단맛", "산미")),
                     replace(draft, goal=NEW.replace("기주", "완성량")),
                     replace(draft, goal=NEW.replace("1L", "0L"))):
            with self.assertRaises(ValueError):
                resize_recipe(self.gin, OLD, form)
        past = "지난번 기주 700mL, 병입량 560mL. 이번 완성량 400mL"
        with self.assertRaises(ValueError):
            resize_recipe(self.gin, past, replace(recipe_sketch(self.gin, past), goal=past.replace("560", "420")))

    def test_pack_totals_are_not_yield_or_brewing_volume(self):
        for amount in ("330mL씩 12병", "330mL × 12병", "33cL 열두 병", "0.33L 12병"):
            draft = recipe_sketch(self.gin, "완성량 " + amount)
            self.assertIn("목표 완성량   3960mL", draft.plan, amount)
            self.assertNotIn("기준 · 슬로 열매", draft.plan)
        goal = "지난번 기주 700mL, 병입량 280mL씩 2병. 이번 완성량 330mL씩 6병"
        before = recipe_sketch(self.gin, goal)
        after = resize_recipe(self.gin, goal, replace(before, goal=goal.replace("6병", "12병")))
        self.assertIn("진 약 4950mL", after.plan)
        self.assertIn("700mL에서 560mL 병입", after.plan)
        alternate = goal.replace("병입량 280mL씩 2병", "560mL 병입")
        self.assertEqual(recipe_sketch(self.gin, alternate).plan, before.plan)
        self.assertIn("진 1000mL 기준", recipe_sketch(self.gin, "기주 0.5L 두 병").plan)
        self.assertNotIn("요청한 배치 용량", recipe_sketch(self.ale, "한 병에 330mL씩 12병, 단맛을 줄여줘").plan)

    def test_pear_tag_does_not_turn_batch_or_barrel_into_a_fruit_goal(self):
        from experiments.pear_terms import CASES, directions
        reference = replace(self.ale, flavor_tags=("배",))
        for cases in CASES.values():
            for goal, expected in cases.items():
                with self.subTest(goal=goal):
                    self.assertEqual(directions(recipe_sketch(reference, goal)), expected)

    def test_maintaining_intensity_is_separate_from_changing_it(self):
        draft = recipe_sketch(self.ale, "5L 배치로 피트는 지금처럼 약하게 두고 단맛만 줄여줘")
        self.assertIn("피트 유지", draft.plan)
        self.assertIn("단맛 감소", draft.plan)
        for goal, action in (("약한 채로 유지해줘", "유지"), ("약하게 유지하지 말아줘", "확인"),
                             ("지금보다 약하게 유지해줘", "확인"), ("지금보다 약하게 해줘", "감소")):
            self.assertIn("피트 " + action, recipe_sketch(self.ale, "피트는 " + goal).plan)

    def test_invalid_or_combined_counts_are_not_silently_treated_as_one(self):
        for amount in ("0병", "1.5병", "12~24병", "2병 + 500mL 1병", "6병과 500mL 2병",
                       "6병, 500mL 2병", "6병 또는 12병", "열여섯 병"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                recipe_sketch(self.gin, "완성량 330mL씩 " + amount)


class ResizeEditor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book = Notebook(Path(tmp.name) / "test.db")
        self.gin = next(p for p in load_catalog() if p.fruit_infusion)
        self.draft = recipe_sketch(self.gin, OLD)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda _, exc, tb: self.errors.append(exc)
        self.addCleanup(self.assertEqual, self.errors, [])
        for name in ("askyesno", "showerror"):
            dialog = patch("recipe_ui.messagebox." + name, return_value=False)
            setattr(self, name, dialog.start())
            self.addCleanup(dialog.stop)

    def editor(self, version):
        editor = RecipeDialog(self.root, self.book, recipes=[version])
        editor.withdraw()
        editor.goal_var.set(NEW)
        return editor

    def test_cancel_preview_apply_save_reopen_and_keep_original_tasting(self):
        v1 = self.book.create_recipe(self.gin, replace(self.draft, plan=self.draft.plan + MEMO))
        note = Note("2025-01", "가상 결과", "레몬 향")
        ident = self.book.save(note)
        self.book.link_recipe_tasting(v1.recipe_id, 1, ident)
        editor = self.editor(v1)
        before = editor.form_draft()
        editor.save_button.invoke()
        self.assertEqual(editor.form_draft(), before)
        self.assertNotIn("직접 추가", self.askyesno.call_args.args[1])
        self.askyesno.return_value = True
        editor.resize_button.invoke()
        self.assertEqual(self.book.recipe_versions(v1.recipe_id), [v1])
        editor.save_button.invoke()
        self.showerror.assert_not_called()
        reopened = Notebook(self.book.path)
        v2, first = reopened.recipe_versions(v1.recipe_id)
        self.assertEqual(first, v1)
        self.assertEqual(v2.draft.plan, recipe_sketch(self.gin, NEW).plan + MEMO)
        self.assertEqual(reopened.recipe_tastings(v1.recipe_id, 1), [(ident, note)])
        self.assertEqual(reopened.recipe_tastings(v1.recipe_id, 2), [])
        editor.display(1)
        self.assertTrue(editor.resize_button.instate(["disabled"]))
        self.assertTrue(editor.save_button.instate(["disabled"]))

    def test_manual_plan_requires_explicit_save_and_is_never_replaced(self):
        first = self.book.create_recipe(self.gin, self.draft)
        editor = self.editor(first)
        editor.plan.insert("2.0", "직접 확인한 배합\n")
        manual = editor.form_draft()
        editor.resize_button.invoke()
        self.askyesno.assert_not_called()
        editor.save_button.invoke()
        self.assertEqual(self.askyesno.call_args.args[0], "자동 환산 보류")
        self.assertEqual(self.book.recipe_versions(first.recipe_id), [first])
        self.assertEqual(editor.form_draft(), manual)
        self.askyesno.return_value = True
        editor.save_button.invoke()
        second, original = self.book.recipe_versions(first.recipe_id)
        self.assertEqual(original, first)
        self.assertEqual(second.draft, manual)

    def test_latest_version_and_current_input_are_checked_after_confirmation(self):
        v1 = self.book.create_recipe(self.gin, self.draft)
        editor = self.editor(v1)

        def edit(*_, **kw):
            editor.plan.insert("end", MEMO)
            return True

        self.askyesno.side_effect = edit
        editor.resize_button.invoke()
        self.assertEqual(editor.form_draft().plan, self.draft.plan + MEMO)

        def race(*_, **kw):
            self.book.revise_recipe(v1.recipe_id, 1, replace(self.draft, title="다른 창"))
            return True

        self.askyesno.side_effect = race
        editor.resize_button.invoke()
        self.assertIn("다시 확인", editor.status.get())
        self.assertEqual(editor.form_draft().plan, self.draft.plan + MEMO)

    def test_formula_change_even_below_rounding_precision_is_detected(self):
        v1 = self.book.create_recipe(self.gin, self.draft)
        self.assertEqual(self.book.recipe_calculation(v1.recipe_id), calculation_source(self.gin))
        altered = replace(self.gin, fruit_infusion=replace(self.gin.fruit_infusion, fruit_min_g=250.0001))
        self.assertEqual(self.draft, recipe_sketch(altered, OLD))
        editor = self.editor(v1)
        with patch("recipe_ui.load_catalog", return_value=[altered]):
            editor.resize_button.invoke()
        self.askyesno.assert_not_called()
        self.assertIn("계산 수치", editor.status.get())

    def test_legacy_recipes_keep_versions_and_require_matching_generated_plan(self):
        first = self.book.create_recipe(self.gin, self.draft)
        with closing(sqlite3.connect(self.book.path)) as db, db:
            db.execute("DROP TABLE recipe_calculations")
        self.book = Notebook(self.book.path)
        self.assertIsNone(self.book.recipe_calculation(first.recipe_id))
        editor = self.editor(first)
        editor.resize_button.invoke()
        self.assertIn("이전 형식", self.askyesno.call_args.args[1])
        self.assertEqual(self.book.recipe_versions(first.recipe_id), [first])

    def test_linked_note_body_is_not_copied_and_detach_invalidates_preview(self):
        link, _ = self.book.save_interest(self.gin)
        note = Note("2025-01", "가상 기준", "SYNTHETIC_PRIVATE_MARKER")
        ident = self.book.save(note, interest_id=link)
        source, _ = resolve_brief([self.gin], f"내 기록에서 기록 {ident}번", OLD, notebook=self.book)
        first = self.book.create_recipe(source, recipe_sketch(source, OLD))
        self.assertNotIn(note.body, self.book.recipe_calculation(first.recipe_id))
        editor = self.editor(first)
        self.askyesno.return_value = True
        editor.resize_button.invoke()
        self.assertIn("1000mL 기준", editor.form_draft().plan)
        self.assertNotIn(note.body, editor.form_draft().plan)
        self.book.unlink_interest_tasting(link, ident)
        editor.save_button.invoke()
        self.showerror.assert_called_once()
        self.assertEqual(self.book.recipe_versions(first.recipe_id), [first])
