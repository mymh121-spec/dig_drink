import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import app
from catalog import load_catalog, match_preferences
from demo import demo_notebook
from notebook import Note, Notebook, local_database


class DemoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        local_appdata = Path(temp.name) / "fake-localappdata"
        env = patch.dict(os.environ, {"LOCALAPPDATA": str(local_appdata)})
        env.start()
        self.addCleanup(env.stop)

    def test_nested_sessions_start_fresh_and_do_not_touch_personal_database(self):
        personal = Notebook(local_database())
        sentinel = Note("2026-05", "격리 확인용 가상 술", "개인 모드에서만 볼 문장")
        sentinel_id = personal.save(sentinel)
        untouched = personal.path.read_bytes()
        with demo_notebook() as first:
            first_path = first.path
            self.assertNotEqual(first_path, personal.path)
            baseline = [note for _, note in first.search()]
            self.assertNotIn(sentinel, baseline)
            new = Note("2026-06", "일회성 가상 술", "이번 시연에서 입력한 메모")
            first.save(new)
            with demo_notebook() as second:
                second_path = second.path
                self.assertNotEqual(second_path.parent, first_path.parent)
                self.assertEqual([note for _, note in second.search()], baseline)
                second.save(Note("2026-06", "두 번째 창", "새로운 메모"))
            self.assertFalse(second_path.parent.exists())
            self.assertTrue(first_path.exists())
            self.assertEqual([note for _, note in first.search(new.drink)], [new])
            self.assertEqual(first.search("두 번째 창"), [])
        self.assertFalse(first_path.parent.exists())
        with demo_notebook() as reset:
            self.assertEqual([note for _, note in reset.search()], baseline)
        self.assertEqual(personal.path.read_bytes(), untouched)
        self.assertEqual(personal.search(), [(sentinel_id, sentinel)])

    def test_exception_removes_entire_demo_directory(self):
        with self.assertRaisesRegex(RuntimeError, "시연 중단"):
            with demo_notebook() as demo:
                directory = demo.path.parent
                (directory / "temporary-marker").write_text("시연", encoding="utf-8")
                raise RuntimeError("시연 중단")
        self.assertFalse(directory.exists())

    def test_temp_directory_setting_inside_checkout_keeps_demo_database_outside(self):
        checkout = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as fallback:
            with patch("demo.gettempdir", return_value=str(checkout)), \
                 patch("demo.Path.home", return_value=Path(fallback)):
                with demo_notebook() as demo:
                    # A Windows runner may expose TEMP as an 8.3 alias.
                    self.assertTrue(demo.path.resolve().is_relative_to(Path(fallback).resolve()))
                    self.assertFalse(demo.path.is_relative_to(checkout))
            self.assertEqual(list(Path(fallback).iterdir()), [])

    def test_seed_supports_compare_preferences_interest_and_recipe_history(self):
        with demo_notebook() as demo:
            repeated = any(
                (other.tasted_on, other.edition) != (note.tasted_on, note.edition)
                for note_id, note in demo.search()
                for _, other in demo.other_tastings(note_id, note.drink)
            )
            self.assertTrue(repeated, "날짜나 배치가 다른 재시음 예시가 필요합니다.")
            profiles = demo.flavor_summary()
            counts = {profile.descriptor: profile.preference_counts for profile in profiles}
            self.assertGreater(counts["감귤"].get("좋았음", 0), 0)
            self.assertGreater(counts["솔향"].get("아쉬웠음", 0), 0)
            matches = match_preferences(load_catalog(), profiles)
            self.assertTrue(any(item.label == "좋았던 표현 일치" and
                                any(profile.descriptor == "감귤" for profile in item.matches)
                                for item in matches))
            self.assertTrue(any(item.label == "응답 함께 확인" and
                                {"감귤", "솔향"} <= {profile.descriptor for profile in item.matches}
                                for item in matches))
            interest = next(i for i in demo.interests() if i.product_key == "id:sierra-nevada-pale-ale")
            self.assertTrue(interest.reason.strip())
            linked_id = next(note_id for note_id, note in demo.interest_tastings(interest.id)
                             if note.tasted_on == "2026-05-02")
            self.assertEqual(demo.tasting_feedback(linked_id), ([], interest.product_key))
            self.assertTrue(any(
                len(versions) >= 2 and any(demo.recipe_tastings(version.recipe_id, version.version)
                                           for version in versions)
                for versions in (demo.recipe_versions(recipe.recipe_id) for recipe in demo.recipes())
            ))

    def test_demo_cli_uses_temporary_notebook_then_cleans_up(self):
        captured = []

        def capture_app(*args, **kwargs):
            [notebook] = [value for value in (*args, *kwargs.values()) if isinstance(value, Notebook)]
            self.assertTrue(notebook.path.exists())
            self.assertTrue(notebook.search())
            captured.append(notebook.path)

        with patch.object(app, "local_database", side_effect=AssertionError("개인 DB 접근")), \
             patch.object(app.tk, "Tk") as root, patch.object(app, "App", side_effect=capture_app):
            self.assertEqual(app.main(["--demo"]), 0)
        root.return_value.mainloop.assert_called_once()
        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0].parent.exists())
        self.assertFalse(local_database().exists())

    def test_help_exits_before_creating_window_or_opening_personal_database(self):
        output = io.StringIO()
        with patch.object(app.tk, "Tk", side_effect=AssertionError("도움말에서 GUI 실행")), \
             patch.object(app, "local_database", side_effect=AssertionError("개인 DB 접근")), \
             redirect_stdout(output), self.assertRaises(SystemExit) as exit_code:
            app.main(["--help"])
        self.assertEqual(exit_code.exception.code, 0)
        self.assertIn("--demo", output.getvalue())


if __name__ == "__main__":
    unittest.main()
