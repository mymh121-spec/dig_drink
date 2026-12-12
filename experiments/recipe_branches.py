"""Compare saved versions, independent trials and text merges in disposable demo data."""

import argparse
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from catalog import load_catalog
from demo import demo_notebook
from discovery import discover, history
from experiments.recipe_versions import different_steps, edit_lines, read_control
from notebook import RECIPE_ROWS, Note, Notebook, RecipeVersion, _insert_recipe_version
from producer import recipe_sketch


def key(item):
    return item.recipe_id, item.version


def branch(book, parent, draft):
    """Prototype for the demo DB only. Keep the source snapshot, never copy tastings."""
    draft.validate()
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS trial_origins (
                child INTEGER PRIMARY KEY REFERENCES recipes(id),
                parent INTEGER NOT NULL, version INTEGER NOT NULL,
                CHECK (child > parent),
                FOREIGN KEY (parent, version) REFERENCES recipe_versions(recipe_id, version)
            )
        """)
        row = db.execute(RECIPE_ROWS + "WHERE r.id=? AND v.version=?", key(parent)).fetchone()
        if not row or RecipeVersion.from_row(row) != parent:
            raise ValueError("기준 버전이 다릅니다.")
        result = db.execute("""
            INSERT INTO recipes(product_key, product_name, source_kind, source_url, source_summary)
            SELECT product_key, product_name, source_kind, source_url, source_summary
            FROM recipes WHERE id=?
        """, (parent.recipe_id,))
        child = replace(parent, recipe_id=result.lastrowid, version=1, draft=draft)
        _insert_recipe_version(db, child)
        db.execute("INSERT INTO trial_origins VALUES (?,?,?)", (child.recipe_id, *key(parent)))
        return child


def ancestors(book, item):
    with closing(sqlite3.connect(book.path)) as db:
        return db.execute("""
            WITH RECURSIVE chain(id, version, depth) AS (
                SELECT parent, version, 1 FROM trial_origins WHERE child=?
                UNION ALL
                SELECT t.parent, t.version, c.depth + 1 FROM chain c
                JOIN trial_origins t ON t.child=c.id
            )
            SELECT id, version FROM chain ORDER BY depth
        """, (item.recipe_id,)).fetchall()


def check_windows(book, base, draft, alternative, note_id):
    import tkinter as tk
    from recipe_tasting_ui import RecipeTastingsDialog
    from recipe_ui import RecipeDialog

    root = tk.Tk()
    root.withdraw()
    try:
        with patch("recipe_ui.messagebox.showerror") as error, \
                patch("recipe_ui.messagebox.askyesno", return_value=False) as confirm:
            first = RecipeDialog(root, book, recipes=book.recipes())
            first.withdraw()
            other = Notebook(book.path)
            second = RecipeDialog(root, other, recipes=other.recipes())
            second.withdraw()
            first.display(1)
            assert first.save_button.instate(["disabled"]) and first.versions[1].version == 1
            first.display(0)
            first.goal_var.set(draft.goal)
            second.goal_var.set(alternative.goal)
            first.open_tastings()
            dialog, = (c for c in first.winfo_children() if isinstance(c, RecipeTastingsDialog))
            dialog.withdraw()
            assert dialog.version_key == key(base) and "저장된 버전 2" in dialog.heading
            dialog.mode.set("search")
            dialog.query.set("가상 새 시험")
            dialog.refresh()
            assert [n for n, _ in dialog.rows] == [note_id]
            dialog.listing.selection_set(0)
            dialog.preview()
            dialog.change_link()
            assert note_id in dialog.linked_ids
            dialog.close()
            confirm.assert_not_called()
            first.save()
            error.assert_not_called()
            assert first.saved == draft
            second.save()
            error.assert_called_once()
            assert "다른 창" in error.call_args.args[1]
            second.reload()
            confirm.assert_called_once()
            assert second.saved == base.draft and second.form_draft() == alternative
            print("Tk: v1 read-only; unsaved link targets v2; stale edit retained after cancel")
            return second.form_draft()
    finally:
        root.destroy()


def recommendations(book):
    return [(r.product.catalog_id, r.evidence_text()) for r in discover(load_catalog(), history(book))]


def check_versions(book, use_tk):
    latest, = book.recipes()
    base, old = book.recipe_versions(latest.recipe_id)
    assert (base.version, old.version) == (2, 1)
    before = {key(v): book.recipe_tastings(*key(v)) for v in (old, base)}
    note = Note("2026-07-18", "가상 새 시험", "향이 짧았다.", "시연 배치 C", "식사 전")
    note_id = book.save(note)
    ranked = recommendations(book)
    draft = replace(base.draft, goal="첫 향을 더 선명하게")
    alternative = replace(base.draft, goal="끝 향을 더 길게")
    if use_tk:
        alternative = check_windows(book, base, draft, alternative, note_id)
    else:
        other = Notebook(book.path)
        book.link_recipe_tasting(*key(base), note_id)
        book.revise_recipe(*key(base), draft)
        with TestCase().assertRaisesRegex(ValueError, "다른 창"):
            other.revise_recipe(*key(base), alternative)
    newest = replace(base, version=3, draft=draft)
    assert book.recipe_versions(base.recipe_id) == [newest, base, old]
    assert not book.recipe_tastings(*key(newest))
    assert set(book.recipe_tastings(*key(base))) == {*before[key(base)], (note_id, note)}
    with TestCase().assertRaises(ValueError):
        book.revise_recipe(*key(old), alternative)

    a = branch(book, old, replace(old.draft, title="시연 A"))
    b = branch(book, base, alternative)
    a2 = book.revise_recipe(*key(a), replace(a.draft, goal="여운을 짧게"))
    c = branch(book, a2, replace(a2.draft, title="시연 C"))
    for parent, child in ((old, a), (base, b), (a2, c)):
        assert book.recipe_versions(child.recipe_id)[-1] == replace(
            parent, recipe_id=child.recipe_id, version=1, draft=child.draft)
        assert not book.recipe_tastings(*key(child))
    assert ranked and recommendations(book) == ranked
    with TestCase().assertRaises(ValueError):
        book.link_recipe_tasting(*key(b), note_id)
    note_a = book.save(replace(note, edition="시연 배치 D"))
    ranked_with_note = recommendations(book)
    book.link_recipe_tasting(*key(a2), note_a)
    reopened = Notebook(book.path)
    assert ancestors(reopened, c) == [key(a2), key(old)]
    assert ancestors(reopened, b) == [key(base)]
    assert reopened.recipe_versions(base.recipe_id) == [newest, base, old]
    assert reopened.recipe_tastings(*key(old)) == before[key(old)]
    assert set(reopened.recipe_tastings(*key(base))) == {*before[key(base)], (note_id, note)}
    assert [i for i, _ in reopened.recipe_tastings(*key(a2))] == [note_a]
    assert not reopened.recipe_tastings(*key(c))
    assert ranked_with_note and recommendations(reopened) == ranked_with_note
    with TestCase().assertRaises(ValueError):
        branch(book, replace(old, version=99), draft)
    with TestCase().assertRaises(ValueError):
        branch(book, replace(old, draft=base.draft), draft)
    # Fail after writing the child recipe and version. Both inserts must roll back.
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("""
            CREATE TRIGGER fail_origin BEFORE INSERT ON trial_origins
            BEGIN SELECT RAISE(ABORT, 'origin unavailable'); END
        """)
    with TestCase().assertRaisesRegex(sqlite3.IntegrityError, "origin unavailable"):
        branch(book, old, draft)
    with closing(sqlite3.connect(book.path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        with TestCase().assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE trial_origins SET version=99 WHERE child=?", (a.recipe_id,))
        assert [db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("recipes", "recipe_versions", "trial_origins")] == [4, 7, 3]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    assert len(reopened.recipes()) == 4
    print(f"SQLite {sqlite3.sqlite_version}: 3 branches, 2 levels, 0 inherited results; "
          f"rollback OK; {len(ranked_with_note)} recommendations and reasons unchanged by linking")


def merge_plans(folder, base, left, right):
    files = [folder / name for name in ("left", "base", "right")]
    data = [item.plan.encode("utf-8") for item in (left, base, right)]
    for path, content in zip(files, data):
        path.write_bytes(content)
    result = subprocess.run(["git", "merge-file", "-p", "--diff3", *files],
                            cwd=folder, capture_output=True, timeout=5)
    assert [p.read_bytes() for p in files] == data
    if result.returncode:
        if result.returncode != 1 or b"<<<<<<<" not in result.stdout:
            result.check_returncode()
        return None
    return replace(base, plan=result.stdout.decode("utf-8").replace("\r\n", "\n"))


def check_merges(folder):
    product = next(p for p in load_catalog() if p.catalog_id == "sierra-nevada-pale-ale")
    base = recipe_sketch(product, "5L 배치로 솔향을 유지해줘")
    schedule = product.hop_schedule
    control = read_control(base, schedule)
    edits = []
    for minute, row in zip(control.grams, base.plan.splitlines()[3:7]):
        left, right = [edit_lines(base, [(row, row.rsplit(" ", 1)[0] + " " + value)])
                       for value in ("1.00g", "2.00g")]
        assert different_steps(control, read_control(left, schedule)) == {minute}
        assert merge_plans(folder, base, left, left) == left
        assert merge_plans(folder, base, left, right) is None
        edits.append((minute, left))
    assert len(edits) == 4
    conflicts = combined = 0
    for (m, left), (n, right) in combinations(edits, 2):
        merged = merge_plans(folder, base, left, right)
        if merged is None:
            conflicts += 1
        else:
            assert different_steps(control, read_control(merged, schedule)) == {m, n}
            combined += 1
    assert combined > 0
    print(f"Git: 4 identical accepted, 4 same-row disagreements blocked; "
          f"6 distinct pairs: {conflicts} conflicts, {combined} clean merges with TWO changes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tk", action="store_true", help="exercise two hidden recipe editors")
    parser.add_argument("--git", action="store_true", help="compare changes with local git merge-file")
    args = parser.parse_args()
    with demo_notebook() as demo:
        check_versions(demo, args.tk)
    if args.git:
        with TemporaryDirectory() as tmp:
            check_merges(Path(tmp))
