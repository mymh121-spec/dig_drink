"""Rehearse concurrent tasting edits in disposable DBs. Optional --tk and --sqlalchemy."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import astuple, fields, replace
from itertools import product
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from experiments.feedback_context import CATALOG, NOTE, TARGET, WINE
from experiments.review_corrections import make_recipe, suggestions
from notebook import Note, Notebook, Observation
from public_review_ui import comparison_sections


BASE = replace(NOTE, body="복숭아 향이 좋았다.")
FIRST = replace(BASE, tasted_on="2026-07-23", drink=WINE.name, body="바닐라 향이 좋았다.",
                edition="빈티지 2024", conditions="식사 전")
SECOND = replace(BASE, tasted_on="2026-07-24", drink="가상 시료 B", body="체리 향이 좋았다.",
                 edition="다른 시료", conditions="식사 후")
NAMES = tuple(f.name for f in fields(Note))


def only(field, values):
    return replace(BASE, **{field: getattr(values, field)})


def read(book, ident):
    with closing(sqlite3.connect(book.path)) as db:
        row = db.execute("SELECT tasted_on, drink, body, edition, conditions FROM notes WHERE id=?",
                         (ident,)).fetchone()
    return Note(*row) if row else None


def comparison_at_read(book, ident):
    """Read the vintage, product and personal responses in a single SQLite statement."""
    with closing(sqlite3.connect(book.path)) as db:
        rows = db.execute("""
            SELECT n.tasted_on, n.drink, n.body, n.edition, n.conditions, i.product_key,
                   o.descriptor, o.perceived, o.preference, o.source_text, o.source_url
            FROM notes n LEFT JOIN interest_tastings t ON t.note_id=n.id
            LEFT JOIN interests i ON i.id=t.interest_id
            LEFT JOIN observations o ON o.note_id=n.id
            WHERE n.id=? ORDER BY o.id
        """, (ident,)).fetchall()
    if not rows:
        raise ValueError("다시 읽을 시음 기록이 없습니다.")
    note = Note(*rows[0][:5])
    bottle = next((p for p in CATALOG if p.key == rows[0][5]), None)
    observations = [Observation(*row[6:]) for row in rows if row[6] is not None]
    return note, comparison_sections(note, observations, bottle)


def guarded(book, ident, expected, draft):
    """No schema changes. Compare what the editor opened inside the write statement."""
    draft.validate()
    with closing(sqlite3.connect(book.path)) as db, db:
        changed = db.execute("""
            UPDATE notes SET tasted_on=?, drink=?, body=?, edition=?, conditions=?
            WHERE id=? AND tasted_on=? AND drink=? AND body=? AND edition=? AND conditions=?
        """, (*astuple(draft), ident, *astuple(expected)))
        return changed.rowcount == 1


def propose(before, current, draft):
    """A preview only. Even a disjoint change can describe another bottle."""
    changes = {k: getattr(draft, k) for k in NAMES if getattr(before, k) != getattr(draft, k)}
    conflicts = {k for k, value in changes.items()
                 if getattr(current, k) not in (getattr(before, k), value)}
    return (None, conflicts) if conflicts else (replace(current, **changes), set())


def matrix(book):
    lost = blocked = previews = conflicts = 0
    for a, b in product(NAMES, repeat=2):
        first, second = only(a, FIRST), only(b, SECOND)
        i = book.save(BASE)
        book.save(first, i)
        book.save(second, i)
        lost += read(book, i) == second and getattr(second, a) != getattr(first, a)

        i = book.save(BASE)
        book.save(first, i)
        blocked += not guarded(book, i, BASE, second)
        current = read(book, i)
        assert current == first
        proposal, collisions = propose(BASE, current, second)
        if a == b:
            assert proposal is None and collisions == {a}
            conflicts += 1
        else:
            assert not collisions and proposal == replace(first, **{b: getattr(second, b)})
            assert guarded(book, i, current, proposal) and read(book, i) == proposal
            previews += 1

    for field in NAMES:
        value = only(field, FIRST)
        assert propose(BASE, value, value) == (value, set())
        target, other = book.save(BASE), book.save(BASE)
        book.save(value, other)
        assert guarded(book, target, BASE, value)
    assert (lost, blocked, previews, conflicts) == (25, 25, 20, 5)
    print(f"app lost={lost}/25, conditional writes stopped={blocked}, "
          f"disjoint previews={previews}, same-field conflicts={conflicts}")


def simultaneous(book):
    with ThreadPoolExecutor(max_workers=2) as pool:
        for field in NAMES:
            i, gate = book.save(BASE), Barrier(2, timeout=5)

            def submit(note):
                before = read(book, i)
                gate.wait()
                return guarded(book, i, before, note)

            choices = [only(field, values) for values in (FIRST, SECOND)]
            results = list(pool.map(submit, choices, timeout=15))
            assert sum(results) == 1 and read(book, i) == choices[results.index(True)]
    print("concurrent writes from two connections: exactly one accepted in all 5 pairs")


def editors(first, second, ident, revised, draft):
    import tkinter as tk
    from app import App

    root = tk.Tk()
    root.withdraw()
    try:
        other = tk.Toplevel(root)
        other.withdraw()
        with patch("app.messagebox.showerror") as error, patch(
                "app.messagebox.askyesno", return_value=False) as question:
            left, right = App(root, first, demo=True), App(other, second, demo=True)
            for window in (left, right):
                window.load_note(ident, window.visible[ident])
                assert window.form_note() == BASE
            left.fields["edition"].set(revised.edition)
            left.body.delete("1.0", "end")
            left.body.insert("1.0", revised.body)
            left.save()
            first.save_observation(ident, Observation("기포", "느꼈음"))
            assert read(first, ident) == revised
            assert set(suggestions(second, CATALOG)) == {"tamnavulin-sherry-cask"}
            with patch("app.show_public_comparison") as show:
                right.compare_public()
                personal, _, public = comparison_sections(*show.call_args.args[1:])
                assert BASE.body in personal and any("기포 · 느꼈음" in s for s in personal)
                assert public[0] == f"{BASE.edition} · 내 기록과 표기 동일"
            right.design_from_note()
            assert BASE.edition in right.producer.status.get()
            right.producer.change.set("복숭아 향은 유지해줘")
            with patch("recipe_ui.RecipeDialog") as editor:
                right.producer.propose()
                args = editor.call_args.kwargs
                label = args["product"].note
                assert (label.drink, label.tasted_on, label.edition) == (revised.drink, revised.tasted_on, revised.edition)
                assert not hasattr(label, "body")
                saved = second.create_recipe(args["product"], args["draft"])
            right.fields["conditions"].set(draft.conditions)
            assert right.form_note() == draft
            latest, (personal, _, public) = comparison_at_read(second, ident)
            assert latest == revised and latest != right.open_note
            assert revised.body in personal and public[0] == f"{revised.edition} · 내 기록과 표기 동일"

            def save_checked(note, note_id):
                if not guarded(second, note_id, right.open_note, note):
                    raise ValueError("다른 창에서 이 시음 기록을 수정했습니다.")
                return note_id

            with patch.object(second, "save", side_effect=save_checked):
                right.save()
                error.assert_called_once()
                assert "다른 창" in error.call_args.args[1]
                assert right.form_note() == draft and read(first, ident) == revised
                error.reset_mock()
            # Now run the same click with the app's normal save function.
            right.save()
            assert right.status.get() == "시음 기록을 저장했습니다."
            error.assert_not_called()
            question.assert_not_called()
            print("Tk: 2022 comparison + new feedback, 2022 status -> 2024 draft, "
                  "stale save reported success")
            return saved
    finally:
        root.destroy()


def replay(path, use_tk):
    left, right = Notebook(path), Notebook(path)
    interest, _ = left.save_interest(WINE)
    ident = left.save(BASE, interest_id=interest)
    revised = replace(BASE, body=FIRST.body, edition=FIRST.edition)
    draft = only("conditions", SECOND)
    assert set(suggestions(left, CATALOG)) == {TARGET.catalog_id}
    if use_tk:
        saved = editors(left, right, ident, revised, draft)
    else:
        left.save(revised, ident)
        left.save_observation(ident, Observation("기포", "느꼈음"))
        assert set(suggestions(right, CATALOG)) == {"tamnavulin-sherry-cask"}
        saved = make_recipe(right, CATALOG, ident)
        right.save(draft, ident)
    assert read(left, ident) == draft and set(suggestions(left, CATALOG)) == {TARGET.catalog_id}
    assert revised.edition in saved.source_summary and revised.body not in saved.source_summary
    assert left.recipe_versions(saved.recipe_id) == [saved]

    # Replay the stale attempt and a third edit during confirmation.
    left.save(revised, ident)
    assert not guarded(right, ident, BASE, draft)
    proposal, conflicts = propose(BASE, revised, draft)
    assert not conflicts and proposal == replace(revised, conditions=draft.conditions)
    newest = replace(revised, body="바닐라 향이 좋았다. 다시 확인했다.")
    left.save(newest, ident)
    assert not guarded(right, ident, revised, proposal)
    latest = read(right, ident)
    proposal, conflicts = propose(BASE, latest, draft)
    assert not conflicts and guarded(right, ident, latest, proposal)
    reopened = Notebook(path)
    assert reopened.search("바닐라 식사 후") == [(ident, replace(newest, conditions=draft.conditions))]
    assert not reopened.search("복숭아")
    assert reopened.interest_tastings(interest) == [(ident, proposal)]
    feedback = [o for _, o in reopened.observations(ident)]
    assert feedback == [Observation("기포", "느꼈음")]
    assert comparison_sections(proposal, feedback, WINE)[2][0].startswith("빈티지 2024 · 내 기록과 표기 동일")
    assert set(suggestions(reopened, CATALOG)) == {"tamnavulin-sherry-cask"}
    assert reopened.recipe_versions(saved.recipe_id) == [saved]
    print("recommendations: appleton -> tamnavulin -> appleton, reviewed save -> tamnavulin; "
          "second conflict, search, link, feedback, original recipe verified")


def orm_matrix(book):
    """Only this extra disposable database receives a revision column and trigger."""
    import sqlalchemy as sa
    from sqlalchemy.orm import Session, registry
    from sqlalchemy.orm.exc import StaleDataError

    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("ALTER TABLE notes ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")

    class Row:
        pass

    engine = sa.create_engine(sa.engine.URL.create("sqlite", database=str(book.path)))
    reg = registry()
    try:
        table = sa.Table("notes", reg.metadata, autoload_with=engine)
        reg.map_imperatively(Row, table, version_id_col=table.c.revision)
        for mode, expected in (
            ("ORM -> ORM", (25, 0)),
            ("app -> ORM", (0, 5)),
            ("app -> ORM with trigger", (25, 0)),
            ("ORM -> app with trigger", (0, 25)),
        ):
            if mode == "app -> ORM with trigger":
                with closing(sqlite3.connect(book.path)) as db, db:
                    db.execute("""
                        CREATE TRIGGER note_revision AFTER UPDATE OF
                            tasted_on, drink, body, edition, conditions ON notes
                        WHEN NEW.revision = OLD.revision
                        BEGIN
                            UPDATE notes SET revision = OLD.revision + 1 WHERE id = OLD.id;
                        END
                    """)
            stale = lost = 0
            for a, b in product(NAMES, repeat=2):
                ident = book.save(BASE)
                first, second = only(a, FIRST), only(b, SECOND)
                with Session(engine) as left, Session(engine) as right:
                    original = right.get(Row, ident)
                    assert original.revision == 1
                    if mode.startswith("ORM"):
                        current = left.get(Row, ident)
                        setattr(current, a, getattr(first, a))
                        left.commit()
                    else:
                        book.save(first, ident)
                    if "-> app" in mode:
                        book.save(second, ident)
                    else:
                        setattr(original, b, getattr(second, b))
                        try:
                            right.commit()
                        except StaleDataError:
                            right.rollback()
                            stale += 1
                            assert read(book, ident) == first
                lost += getattr(read(book, ident), a) != getattr(first, a)
            assert (stale, lost) == expected, (mode, stale, lost)
            print(f"SQLAlchemy {sa.__version__}: {mode}, stale detected={stale}, first edit lost={lost}")
    finally:
        reg.dispose()
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tk", action="store_true")
    parser.add_argument("--sqlalchemy", action="store_true")
    options = parser.parse_args()
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        replay(folder / "tasting.db", options.tk)
        matrix(Notebook(folder / "matrix.db"))
        simultaneous(Notebook(folder / "concurrent.db"))
        if options.sqlalchemy:
            orm_matrix(Notebook(folder / "orm.db"))
