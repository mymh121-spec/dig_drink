"""End-to-end notebook regressions using only synthetic notes and temporary DBs."""
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import App
from catalog import BottlePrice, load_catalog
from discovery import discover, history, in_budget
from notebook import Notebook, Note, Observation
from price_comparison import compare_prices


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.book = Notebook(Path(folder.name) / "demo.db")
        catalog = {p.catalog_id: p for p in load_catalog()}
        self.a = catalog["sierra-nevada-pale-ale"]
        self.b = catalog["gorilla-busan-pale-ale"]
        self.note = Note("2026-01", self.a.korean_name, "감귤 향이 좋았다.")
        self.id = self.book.save(self.note, product=self.a)
        self.state = self.book.edit_state(self.id)
        self.draft = replace(self.note, drink=self.b.korean_name)
        self.today = date.today()
        self.now = datetime.now(timezone.utc)
        self.base = BottlePrice(55000, 500, "가상 매장", "https://example.invalid/a",
                                self.today.isoformat(), True, edition="배치 1")

    def offer(self, kind, amount, confirmed=True):
        return replace(self.base, kind=kind, krw=amount, confirmed=confirmed,
                       valid_from=(self.now - timedelta(days=1)).isoformat(),
                       valid_until=(self.now + timedelta(days=1)).isoformat())

    def test_ui_reassignment_preserves_cancel_alias_and_changes_recommendations(self):
        view = Mock(notebook=self.book, open_id=self.id, open_note=self.note, edit_snapshot=self.state,
                    pending_product=None, pending_interest_id=None)
        view.form_note.return_value = self.draft
        with patch("app.messagebox.askyesnocancel", side_effect=[None, False, True]):
            App.save(view)
            self.assertEqual(self.book.edit_state(self.id), self.state)
            App.save(view)
            current = self.book.edit_state(self.id)
            self.assertEqual(current[3], self.a.key)
            self.book.revise_tasting(current, self.note, keep_link=True)
            App.save(view)
        self.assertEqual(self.book.edit_state(self.id)[3], self.b.key)
        [item] = discover([self.a, self.b], history(self.book, note_id=self.id))
        self.assertEqual(item.product.key, self.a.key)

    def test_conflict_and_failed_write_cannot_partially_relink(self):
        with closing(sqlite3.connect(self.book.path)) as db, db:
            db.execute("""CREATE TRIGGER fail BEFORE UPDATE ON notes
                          BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.book.revise_tasting(self.state, self.draft, target=self.b)
        self.assertEqual(self.book.edit_state(self.id), self.state)
        self.assertEqual(len(self.book.interests()), 1)
        self.book.save_observation(self.id, Observation("감귤", "느꼈음", "좋았음"))
        with self.assertRaises(ValueError):
            self.book.revise_tasting(self.state, self.draft, target=self.b)

    def test_six_input_orders_public_stats_and_personal_budget(self):
        member, coupon = self.offer("member", 45000), self.offer("coupon", 43000)
        for i, order in enumerate(permutations((self.base, member, coupon))):
            book = Notebook(self.book.path.with_name(f"order{i}.db"))
            for quote in order:
                book.save_bottle_price(self.a, quote)
            [p] = Notebook(book.path).catalog_with_prices([self.a], (0, 50000))
            self.assertEqual(p.price, coupon)
            [row] = compare_prices([p], self.today)
            self.assertEqual((row.samples, row.unit_median), (1, 11000))
            book.save_bottle_price(p, replace(coupon, confirmed=False))
            [p] = book.catalog_with_prices([p])
            self.assertEqual(p.price, member)
            book.save_bottle_price(p, replace(member, valid_until=(self.now - timedelta(seconds=1)).isoformat()))
            [p] = book.catalog_with_prices([p])
            self.assertFalse(in_budget(p, (0, 50000), self.today))
            self.assertEqual(p.price, self.base)

    def test_sold_out_mismatched_release_and_unknown_eligibility(self):
        coupon = self.offer("coupon", 43000)
        with self.assertRaises(ValueError):
            self.book.save_bottle_price(self.a, replace(coupon, valid_until=""))
        self.book.save_bottle_price(self.a, coupon)
        self.book.save_bottle_price(self.a, replace(self.base, available=False))
        self.book.save_bottle_price(self.a, replace(self.base, edition="배치 2", krw=40000))
        [p] = self.book.catalog_with_prices([self.a], releases={self.a.key: [SimpleNamespace(label="배치 1")]})
        self.assertFalse(in_budget(p, (0, 50000), self.today))
        self.assertEqual(len(p.observed_prices), 1)
