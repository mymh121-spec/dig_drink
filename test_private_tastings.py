"""Offline checks for the boundaries between the notebook, ranking, UI and network."""

import json
import sqlite3
import tempfile
import tkinter as tk
import unittest
from dataclasses import FrozenInstanceError, asdict
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import unquote_plus

from app import App
from catalog import load_catalog, match_preferences
from demo import demo_notebook
from discovery import PrivateTastingStore, discover, history
from freellmapi import SearchError, Settings, suggest_query
from notebook import Note, Notebook, Observation
from producer import recipe_sketch, resolve_brief
from public_review_ui import recommendation_sections
from search_assistant_ui import SearchAssistant
from taste_profile import rank


class PrivateTastingTests(unittest.TestCase):
    marker = "PRIVATE_SENTINEL_485"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve() / self.marker
        self.book = Notebook(self.path / "test.sqlite3")
        self.products = load_catalog()
        self.beer = next(p for p in self.products if p.catalog_id == "sierra-nevada-pale-ale")
        self.store = PrivateTastingStore(self.book)
        self.note = Note("2024-02-11", self.marker + " 시료", self.marker + " 감귤이 좋았다.",
                         "배치 7749", self.marker + " 식후")
        interest_id, _ = self.book.save_interest(self.beer)
        self.ident = self.book.save(self.note, interest_id=interest_id)
        self.feedback = self.book.save_observation(self.ident, Observation(
            "감귤", "느꼈음", "좋았음", self.marker, "https://example.invalid/" + self.marker))
        self.book.save_observation(self.ident, Observation(self.marker, "느꼈음", "좋았음"))
        self.book.save_observation(self.ident, Observation("솔향", "못 느꼈음"))
        self.journal = self.path / (self.marker + "_240921_182300.txt")
        self.journal.write_text(self.marker + " 복숭아 향이 좋았다.", encoding="utf8")
        self.book.set_recommendation_files([self.journal])
        network = patch("http.client.HTTPConnection.request", side_effect=AssertionError("unexpected HTTP"))
        network.start()
        self.addCleanup(network.stop)

    def assert_no_private_fields(self, value):
        for forbidden in (self.marker, "2024-02-11", "2024-09-21", "7749", "식후", ".txt", ".sqlite3",
                          "감귤이 좋았다", "복숭아 향이 좋았다", "example.invalid"):
            self.assertNotIn(forbidden, value)

    def test_scorer_inputs_and_serialized_results_contain_only_approved_fields(self):
        self.book.save(Note("2025-01-02", "무관한 시료", self.marker))
        before = self.book.path.read_bytes(), self.journal.read_bytes()
        with patch("discovery.rank", wraps=rank) as score, patch("discovery.Reason", side_effect=AssertionError):
            has_data, rows = self.store.recommend(self.products)
        self.assertTrue(has_data)
        tags, signals, groups = score.call_args.args
        self.assert_no_private_fields(repr(score.call_args))
        self.assertTrue(all(type(i) is int and (v is None or type(v) is int) for i, v in groups.items()))
        self.assertEqual(set(groups), {s.sample for s in signals})
        self.assertEqual(set(groups), {0, 1})
        self.assertEqual({s.term for s in signals}, {"감귤", "복숭아"})
        self.assertNotIn(self.beer.key, tags)
        self.assertTrue(rows)
        for row in rows:
            data = asdict(row)
            self.assertEqual(set(data), {"product_key", "tasting_count", "release_count",
                                         "ungrouped_count", "flavors"})
            for entry in data["flavors"]:
                self.assertEqual(set(entry), {"term", "liked", "disliked", "mixed", "preferred"})
            self.assert_no_private_fields(json.dumps(data, ensure_ascii=False) + repr(row) + row.evidence_text())
            with self.assertRaises(FrozenInstanceError):
                row.product_key = "other"
        self.assertEqual(before, (self.book.path.read_bytes(), self.journal.read_bytes()))

    def test_demo_ranking_and_explicit_local_explanations_agree(self):
        with demo_notebook() as book:
            store = PrivateTastingStore(book)
            _, rows = store.recommend(self.products)
            self.assertEqual(len(rows), 4)
            local = discover(self.products, history(book))
            self.assertEqual([item.summary for item in local], list(rows))
            for row, reference in zip(rows, local):
                detail = store.local_evidence(row, reference.product, self.products)
                self.assertEqual(detail.evidence_text(), reference.evidence_text())
                self.assertNotIn("가상 물결", row.evidence_text())
                self.assertIn("가상 물결", detail.evidence_text())

    def test_feedback_counts_never_read_bodies_or_sources_and_cannot_mutate_history(self):
        connect = sqlite3.connect
        queries = []

        def traced(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_trace_callback(queries.append)
            return db

        with patch("notebook.sqlite3.connect", side_effect=traced):
            counts = self.store.preferences(self.products)
        self.assertTrue(queries)
        for field in ("n.body", "n.drink", "n.conditions", "n.edition", "source_text", "source_url"):
            self.assertNotIn(field, " ".join(queries))
        by_term = {row.descriptor: row for row in counts}
        self.assertEqual(set(by_term), {"감귤", "솔향"})
        self.assertEqual(by_term["솔향"].perceived_counts, {"못 느꼈음": 1})
        self.assertEqual(by_term["감귤"].preference_counts, {"좋았음": 1})
        by_term["감귤"].preference_counts.clear()
        self.assertEqual(by_term["감귤"].preference_counts, {"좋았음": 1})
        matches = match_preferences(self.products, self.book.flavor_summary())
        self.assertTrue(matches)
        for item in matches:
            self.assert_no_private_fields(json.dumps(asdict(item), ensure_ascii=False))
            self.assertFalse(any(hasattr(m, "tastings") for m in item.matches))
        [local] = self.store.local_preferences([by_term["감귤"]])
        self.assertEqual(local.tastings[0].note, self.note)
        self.assertEqual(local.tastings[0].observations[0].source_text, self.marker)

    def test_unlinked_source_or_changed_vote_cannot_show_old_evidence(self):
        wine = next(p for p in self.products if p.category == "와인")
        _, (row,) = self.store.recommend([wine])
        self.assertIn(self.journal.name, self.store.local_evidence(row, wine, [wine]).evidence_text())
        with self.assertRaises(ValueError):
            self.store.local_evidence(row, self.beer, [wine])
        self.book.set_recommendation_files([])
        with self.assertRaises(ValueError):
            self.store.local_evidence(row, wine, [wine])
        gin = next(p for p in self.products if p.catalog_id == "kyro-gin")
        _, (row,) = self.store.recommend([gin])
        self.book.save_observation(self.ident, Observation("감귤", "느꼈음", "아쉬웠음"), self.feedback)
        with self.assertRaises(ValueError):
            self.store.local_evidence(row, gin, [gin])
        self.assertEqual(self.store.recommend([gin]), (True, ()))

    def test_missing_journal_does_not_disclose_a_filename_in_the_search_error(self):
        self.book.set_recommendation_files([self.path / "missing.txt"])
        with self.assertRaises(ValueError) as error:
            self.store.recommend(self.products)
        self.assert_no_private_fields(str(error.exception))
        with self.assertRaises(ValueError) as error:
            self.store.recipe_references(self.products, "감귤")
        self.assert_no_private_fields(str(error.exception))
        skipped = []
        self.store.recipe_references(self.products, "감귤", skipped_files=skipped)
        self.assertEqual(skipped, [1])

    def test_recipe_calculation_and_new_local_snapshot_do_not_copy_the_journal(self):
        import producer
        ref, goal = resolve_brief(self.products, f"내 기록에서 기록 {self.ident}번", "감귤 향을 더해줘",
                                  notebook=self.book)
        with patch("producer._recipe_plan", wraps=producer._recipe_plan) as plan:
            draft = recipe_sketch(ref, goal)
        self.assert_no_private_fields(repr(plan.call_args))
        self.assertEqual(ref.flavor_tags, ("감귤",))
        self.assertFalse(hasattr(ref.note, "body"))
        saved = self.book.create_recipe(ref, draft)
        self.assertIn(self.beer.recipe_summary, saved.source_summary)
        self.assertNotIn(self.marker, saved.source_summary)
        self.assertNotIn(self.note.body, draft.plan)
        self.assertEqual(dict(self.book.search())[self.ident], self.note)

    def test_network_helper_rejects_local_inputs_before_preview_or_request(self):
        assistant = SearchAssistant()
        entry = Mock()
        with patch("search_assistant_ui.messagebox.showinfo") as notice, patch("search_assistant_ui.tk.Toplevel") as window:
            for phrase in ("마셔보니 " + self.note.body, "내 기록에서 기록 1번", str(self.journal),
                           self.journal.name, r"\\server\folder\notes.md", "시음 원문 " + self.marker):
                entry.get.return_value = phrase
                assistant.open(None, entry, Mock())
                with self.assertRaises(SearchError):
                    suggest_query(phrase, Settings("dummy-session-key"))
            window.assert_not_called()
            self.assert_no_private_fields(repr(notice.call_args_list))
        _, rows = self.store.recommend(self.products)
        with self.assertRaises(SearchError):
            suggest_query(rows[0], Settings("dummy-session-key"))

    def test_opening_a_private_card_does_not_change_the_next_api_payload(self):
        gin = next(p for p in self.products if p.catalog_id == "kyro-gin")
        _, (row,) = self.store.recommend([gin])
        card = self.store.local_evidence(row, gin, [gin])
        personal, producer, public = recommendation_sections(card)
        self.assertIn(self.marker, "\n".join(personal))
        self.assert_no_private_fields("\n".join(producer + public))
        with patch("freellmapi.http.client.HTTPConnection") as connect:
            conn = connect.return_value
            response = conn.getresponse.return_value
            response.status = 200
            data = {"country": None, "category": "진", "include": [], "exclude": []}
            choice = {"finish_reason": "stop", "message": {"content": json.dumps(data)}}
            response.read.return_value = json.dumps({"choices": [choice]}).encode()
            suggest_query("산뜻한 진", Settings("dummy-session-key"))
            payload = json.loads(conn.request.call_args.args[2])
        self.assertEqual(payload["messages"][1:], [{"role": "user", "content": "산뜻한 진"}])
        self.assert_no_private_fields(json.dumps(payload, ensure_ascii=False))

    def hidden_app(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        return App(root, self.book, demo=True)

    def test_file_numbers_point_to_the_right_source_after_unlinking(self):
        home = self.hidden_app()
        missing = self.path / "00_missing.txt"
        self.book.set_recommendation_files([self.journal, missing])
        home.choose_journals()
        window, = (w for w in home.root.winfo_children() if isinstance(w, tk.Toplevel))
        window.withdraw()
        frame, = window.winfo_children()
        listing, = (w for w in frame.winfo_children() if isinstance(w, tk.Listbox))
        buttons = {w.cget("text"): w for group in frame.winfo_children() for w in group.winfo_children()}
        skipped = []
        self.store.recipe_references(self.products, "감귤", skipped_files=skipped)
        self.assertEqual(listing.get(skipped[0] - 1), f"1번  {missing}")
        listing.selection_set(0)
        buttons["선택한 파일 연결 해제"].invoke()
        self.assertEqual(listing.get(0, "end"), (f"1번  {self.journal}",))
        buttons["저장"].invoke()
        self.assertEqual(self.book.recommendation_files(), [self.journal])

    def test_live_dialog_opens_local_detail_only_on_request_and_retailer_receives_public_name(self):
        home = self.hidden_app()
        home.request_text.set("아직 안 마신 와인 추천해줘")
        with patch("discovery.PrivateTastingStore.local_evidence", side_effect=AssertionError("early read")):
            home.ask_for_drink()
            dialog = home.request_window
            dialog.withdraw()
            self.assertEqual(len(dialog.matches), 1)
            self.assert_no_private_fields(dialog.detail.get("1.0", "end"))
        dialog.submit_request("왜 추천했어?")
        self.assertIn(self.marker, dialog.detail.get("1.0", "end"))
        with patch("retailer_ui.webbrowser.open_new_tab", return_value=True) as browser:
            dialog.submit_request("이 술 데일리샷에서 검색해줘")
            browser.assert_called_once()
            url = unquote_plus(browser.call_args.args[0])
            self.assertIn(dialog.matches[0].korean_name, url)
            self.assert_no_private_fields(url)
        dialog.submit_request("가격 낮은 순으로")
        self.assert_no_private_fields(dialog.detail.get("1.0", "end"))
        self.assert_no_private_fields(json.dumps([asdict(x) for x in dialog.discoveries.values()], ensure_ascii=False))
