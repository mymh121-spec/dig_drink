"""Reproduce a tasting edit between preview and linking using a disposable notebook."""

import argparse
import sqlite3
from contextlib import closing
from dataclasses import astuple, fields, replace

from catalog import load_catalog
from demo import demo_notebook
from discovery import discover, history
from notebook import Note, Notebook


def guarded_link(book, destination, note_id, preview):
    """Compare displayed fields in the insert itself. Only used with fresh demo links."""
    if len(destination) == 1:
        insert = "INSERT INTO interest_tastings(interest_id, note_id) SELECT ?, id"
    else:
        insert = "INSERT INTO recipe_tastings(recipe_id, version, note_id) SELECT ?, ?, id"
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        result = db.execute(insert + """
            FROM notes WHERE id=? AND tasted_on=? AND drink=? AND body=? AND edition=? AND conditions=?
        """, (*destination, note_id, *astuple(preview)))
        return result.rowcount == 1


def check_fields(book, interest, recipe, original, changed):
    other = Notebook(book.path)
    for destination, link, results in (
        ((interest.id,), book.link_interest_tasting, book.interest_tastings),
        ((recipe.recipe_id, recipe.version), book.link_recipe_tasting, book.recipe_tastings),
    ):
        original_links = results(*destination)
        for field in fields(Note):
            note_id = book.save(original)
            edited = replace(original, **{field.name: getattr(changed, field.name)})
            assert edited != original
            other.save(edited, note_id)
            inserted = guarded_link(book, destination, note_id, original)
            assert not inserted and results(*destination) == original_links
            linked = link(*destination, note_id)
            assert linked and (note_id, edited) in results(*destination)
            original_links = results(*destination)

        note_id = book.save(original)
        other.save(changed, book.save(original))  # A different row must not invalidate the preview.
        inserted = guarded_link(book, destination, note_id, original)
        assert inserted and (note_id, original) in results(*destination)
        other.save(changed, note_id)
        assert (note_id, changed) in results(*destination)  # Existing links still show later edits.
    print("Changed preview fields: current accepted 10/10, conditional insert blocked 10/10; "
          "unrelated edits accepted 2/2, live reads preserved")


def preview_dialog(root, book, target, note_id, original):
    from recipe_tasting_ui import InterestTastingsDialog, RecipeTastingsDialog

    if hasattr(target, "recipe_id"):
        dialog = RecipeTastingsDialog(root, book, target)
    else:
        dialog = InterestTastingsDialog(root, book, target, on_update=None)
    dialog.withdraw()
    dialog.mode.set("search")
    dialog.query.set(original.body)
    dialog.refresh()
    assert dialog.rows == [(note_id, original)]
    dialog.listing.selection_set(0)
    dialog.preview()
    assert original.edition in dialog.detail.get("1.0", "end")
    return dialog


def check_links(root, book, interest, recipe, original, changed, a, b):
    other = Notebook(book.path)

    def recommendations():
        keys = {r.product.key for r in discover(load_catalog(), history(book))}
        return a.key in keys, b.key in keys

    assert recommendations() == (True, True)
    note_id = book.save(original)
    if root:
        dialog = preview_dialog(root, book, interest, note_id, original)
    other.save(changed, note_id)
    assert recommendations() == (True, False)
    if root:
        assert dialog.rows == [(note_id, original)]
        dialog.change_link()
        dialog.close()
    else:
        book.link_interest_tasting(interest.id, note_id)
    assert (note_id, changed) in book.interest_tastings(interest.id)
    assert recommendations() == (False, True)
    book.unlink_interest_tasting(interest.id, note_id)
    inserted = guarded_link(book, (interest.id,), note_id, original)
    assert not inserted and recommendations() == (True, False)
    print(f"Interest: preview {a.catalog_id}, edited to {b.catalog_id}. "
          "Old selection hid A and recommended B; conditional insert kept A and excluded B")

    other.save(original, note_id)
    if root:
        dialog = preview_dialog(root, book, recipe, note_id, original)
    revised = replace(original, edition=changed.edition)
    other.save(revised, note_id)
    dest = (recipe.recipe_id, recipe.version)
    if root:
        assert original.edition in dialog.detail.get("1.0", "end")
        dialog.change_link()
        dialog.close()
    else:
        book.link_recipe_tasting(*dest, note_id)
    assert (note_id, revised) in book.recipe_tastings(*dest)
    book.unlink_recipe_tasting(*dest, note_id)
    inserted = guarded_link(book, dest, note_id, original)
    assert not inserted and (note_id, revised) not in book.recipe_tastings(*dest)
    refreshed = guarded_link(book, dest, note_id, revised)
    assert refreshed and (note_id, revised) in book.recipe_tastings(*dest)
    print("Recipe: preview batch A, linked batch B; guarded retry required fresh preview")


def run(root):
    products = {p.catalog_id: p for p in load_catalog()}
    a, b = products["kyro-gin"], products["appleton-estate-signature"]
    original = Note("2026-07-01", a.korean_name, "가상연결시험", "시험 배치 A", "식사 전")
    changed = Note("2026-07-02", b.korean_name, "정정한 시연 기록", "시험 배치 B", "식사 후")
    with demo_notebook() as book:
        interest_id, _ = book.save_interest(a, "가상 선택 확인")
        interest = next(i for i in book.interests() if i.id == interest_id)
        recipe, = book.recipes()
        check_links(root, book, interest, recipe, original, changed, a, b)
        check_fields(book, interest, recipe, original, changed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tk", action="store_true", help="use hidden interest and recipe dialogs")
    if parser.parse_args().tk:
        import tkinter as tk

        window = tk.Tk()
        window.withdraw()
        try:
            run(window)
        finally:
            window.destroy()
    else:
        run(None)
