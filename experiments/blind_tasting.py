"""Compare ordinary tasting feedback with coded, synthetic discrimination and preference ballots."""

import argparse
from collections import Counter
from contextlib import closing
from fractions import Fraction
from itertools import permutations
from math import comb, isclose
import random
import sqlite3

from app import CatalogDialog
from catalog import load_catalog
from demo import demo_notebook


def chance_tail(correct, total):
    """One-sided tail for independent uniform guesses among three positions."""
    return Fraction(sum(comb(total, k) * 2 ** (total - k) for k in range(correct, total + 1)), 3 ** total)


def summary(db, panel):
    rows = db.execute("""SELECT taster, odd_code, chosen_code, guessed FROM blind_ballots
                         WHERE panel=? ORDER BY slot""", (panel,)).fetchall()
    complete = [r for r in rows if r[2] is not None]
    correct = sum(key == chosen for _, key, chosen, _ in complete)
    people = len({r[0] for r in complete})
    # This demo only evaluates the preplanned, one-answer-per-person panel using that model.
    eligible = bool(complete) and len(rows) == len(complete) == people
    return (len(complete), correct, people, sum(r[3] for r in complete),
            chance_tail(correct, len(complete)) if eligible else None)


def consumer_choices(book):
    dialog = object.__new__(CatalogDialog)
    dialog.notebook = book
    dialog.find_new_drinks("아직 안 마신 술 추천해줘", load_catalog())
    return [(p.catalog_id, dialog.discoveries[p.key].evidence_text()) for p in dialog.matches]


def trial_data(db, version_notes):
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE blind_ballots (
            panel TEXT NOT NULL, slot INTEGER NOT NULL, taster TEXT NOT NULL,
            note_a INTEGER NOT NULL REFERENCES notes(id), note_b INTEGER NOT NULL REFERENCES notes(id),
            code1 TEXT NOT NULL, code2 TEXT NOT NULL, code3 TEXT NOT NULL,
            odd_note INTEGER NOT NULL CHECK(odd_note IN (note_a,note_b)),
            odd_code TEXT NOT NULL CHECK(odd_code IN (code1,code2,code3)),
            chosen_code TEXT CHECK(chosen_code IN (code1,code2,code3)),
            guessed INTEGER NOT NULL DEFAULT 0 CHECK(guessed IN (0,1)),
            PRIMARY KEY (panel, slot), CHECK(note_a != note_b),
            CHECK(code1 != code2 AND code2 != code3 AND code1 != code3)
        );
        CREATE TABLE followup_preferences (
            taster TEXT NOT NULL, note_a INTEGER NOT NULL REFERENCES notes(id),
            note_b INTEGER NOT NULL REFERENCES notes(id),
            preferred_note INTEGER CHECK(preferred_note IN (note_a,note_b)),
            PRIMARY KEY(note_a,note_b,taster), CHECK(note_a != note_b)
        );
    """)
    rng = random.Random(4120)  # Reproducible invented responses, never a production blinding key.
    orders = sorted(set(permutations("AAB")) | set(permutations("ABB")))
    rng.shuffle(orders)
    source_ids = dict(zip("AB", version_notes))
    for panel in ("six people", "one person"):
        for slot, order in enumerate(orders, 1):
            # Only these three codes belong on the answer form; the key stays in local storage.
            codes = [str(code) for code in rng.sample(range(100, 1000), 3)]
            odd = next(x for x in order if order.count(x) == 1)
            taster = f"P{slot}" if panel == "six people" else "P1"
            db.execute("""INSERT INTO blind_ballots
                (panel,slot,taster,note_a,note_b,code1,code2,code3,odd_note,odd_code)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (panel, slot, taster, *version_notes, *codes, source_ids[odd], codes[order.index(odd)]))


def record_choices(db, panel):
    for slot in range(1, 7):
        codes = db.execute("SELECT code1, code2, code3 FROM blind_ballots WHERE panel=? AND slot=?",
                           (panel, slot)).fetchone()
        # Synthetic answer generator can see the key. Five right, one wrong, including a right guess.
        key, = db.execute("SELECT odd_code FROM blind_ballots WHERE panel=? AND slot=?", (panel, slot)).fetchone()
        chosen = key if slot < 6 else next(code for code in codes if code != key)
        sql = "UPDATE blind_ballots SET chosen_code=?, guessed=? WHERE panel=? AND slot=? AND chosen_code IS NULL"
        args = (chosen, slot == 1, panel, slot)
        assert db.execute(sql, args).rowcount == 1
        assert db.execute(sql, args).rowcount == 0
        if slot < 6:
            assert summary(db, panel)[-1] is None


def main(use_scipy):
    with demo_notebook() as book:
        original_choices = consumer_choices(book)
        assert original_choices
        v2, v1 = book.recipe_versions(book.recipes()[0].recipe_id)
        (note_a, a), = book.recipe_tastings(v1.recipe_id, v1.version)
        (note_b, b), = book.recipe_tastings(v2.recipe_id, v2.version)
        citrus = next(row for row in book.compare_flavors(note_a, note_b) if row.descriptor == "감귤")
        assert citrus.first.preference == citrus.second.preference == "좋았음" and a.conditions != b.conditions
        with closing(sqlite3.connect(book.path)) as db, db:
            trial_data(db, (note_a, note_b))
            for panel in ("six people", "one person"):
                record_choices(db, panel)
        with closing(sqlite3.connect(book.path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            group = summary(db, "six people")
            repeated = summary(db, "one person")
            assert group == (6, 5, 6, 1, Fraction(13, 729))
            assert repeated == (6, 5, 1, 1, None)
            ballots = db.execute("SELECT code1, code2, code3, odd_code FROM blind_ballots WHERE panel='six people'").fetchall()
            positions = Counter(row[:3].index(row[3]) for row in ballots)
            assert positions == {0: 2, 1: 2, 2: 2}
            assert db.execute("SELECT count(*) FROM followup_preferences").fetchone() == (0,)
            # A separate comparison, explicitly entered afterwards. No row means unanswered, NULL means tied.
            for taster, preferred in enumerate((note_a, note_a, note_a, note_b, None), 1):
                db.execute("INSERT INTO followup_preferences VALUES (?,?,?,?)", (f"P{taster}", note_a, note_b, preferred))
        with closing(sqlite3.connect(book.path)) as db:
            outcomes = db.execute("""
                SELECT CASE WHEN p.taster IS NULL THEN 'unanswered' WHEN p.preferred_note IS NULL THEN 'tied'
                            WHEN p.preferred_note=b.note_a THEN 'A' ELSE 'B' END
                FROM blind_ballots b LEFT JOIN followup_preferences p USING (note_a,note_b,taster)
                WHERE b.panel='six people'
            """)
            prefs = Counter(label for label, in outcomes)
            assert prefs == {"A": 3, "B": 1, "tied": 1, "unanswered": 1} and summary(db, "six people") == group
            print(f"Demo versions {v1.version}/{v2.version}: both liked citrus; tasting conditions differ.")
            print(f"Six synthetic tasters: 5/6 correct, including 1 guess; one-sided chance tail {float(group[-1]):.5f}")
            print(f"Always choosing the first code gives {positions[0]}/6 correct in the balanced orders.")
            print("One synthetic taster: 5/6 correct over six trials; no group inference.")
            print("Separate preference:", dict(prefs))
        assert consumer_choices(book) == original_choices
        print(f"Consumer mode: {len(original_choices)} original recommendations and explanations retained.")
    if use_scipy:
        import scipy
        from scipy.stats import binomtest

        count = 0
        for total in range(1, 31):
            for correct in range(total + 1):
                result = binomtest(correct, total, p=1/3, alternative="greater")
                assert isclose(float(chance_tail(correct, total)), result.pvalue, rel_tol=1e-12)
                count += 1
        print(f"SciPy {scipy.__version__}: all {count} tails agree.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scipy", action="store_true", help="check all exact tails for 1–30 tasters")
    main(parser.parse_args().scipy)
