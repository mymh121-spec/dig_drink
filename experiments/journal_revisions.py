"""Compare live files and repeated imports with explicit revision review in a scratch DB."""

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from catalog import load_catalog
from discovery import discover, history, read_journal
from experiments.producer_reference import GOAL, current_records
from experiments.repeat_evidence import BASE
from notebook import Note, Notebook, Observation, import_key_for, notes_from_markdown
from producer import recipe_sketch


POSITIVE = "복숭아 향이 좋았다."
NEGATIVE = "복숭아 향이 아쉬웠다."
TITLE = "## 2026년 7월 1일 · 가상 시료\n\n"
TARGET = next(p for p in load_catalog() if p.catalog_id == "appleton-estate-signature")


def outcome(book):
    suggestions = discover([TARGET], history(book))
    references = current_records(book, BASE, BASE.korean_name)
    return len(references), bool(suggestions)


def setup(folder, name):
    book = Notebook(folder / (name + ".sqlite3"))
    source = folder / (name + ".md")
    source.write_text(TITLE + POSITIVE, encoding="utf-8")
    book.save(Note("2026-07-02", "다른 가상 술", NEGATIVE))
    return book, source


def baseline(folder):
    for mode in ("live", "both", "reimport"):
        book, source = setup(folder, mode)
        if mode != "live":
            book.import_markdown(source.read_text(encoding="utf-8"))
        if mode != "reimport":
            book.set_recommendation_files([source])
        before = outcome(book)
        assert before == (1, False)
        revised = TITLE + POSITIVE[:-1] + "!"
        source.write_text(revised, encoding="utf-8")
        if mode == "reimport":
            book.import_markdown(revised)
            assert book.import_markdown(revised) == (0, 1)
        print(mode, "producer matches, recommendation:", before, "->", outcome(Notebook(book.path)))


@dataclass(frozen=True)
class Preview:
    source: Path
    digest: bytes
    incoming: Note
    candidates: tuple


def inspect_source(db, source):
    """Queue new or changed sections. Only this demo's reviewed Markdown is managed here."""
    source = source.resolve(strict=True)  # Same representation as Notebook.set_recommendation_files.
    raw = source.read_bytes()
    digest = sha256(raw).digest()
    pending = []
    for note in notes_from_markdown(raw.decode("utf-8-sig")):
        known = db.execute("SELECT 1 FROM accepted WHERE source=? AND fingerprint=?",
                           (str(source), import_key_for(note))).fetchone()
        if known:
            continue
        choices = db.execute("""
            SELECT DISTINCT n.id, n.body, n.edition, n.conditions
            FROM accepted a JOIN notes n ON n.id=a.note_id
            WHERE a.source=? AND n.tasted_on=? AND n.drink=? ORDER BY n.id
        """, (str(source), note.tasted_on, note.drink)).fetchall()
        pending.append(Preview(source, digest, note, tuple(choices)))
    return pending


def review(book, source):
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS accepted (
                source TEXT NOT NULL, fingerprint TEXT NOT NULL,
                note_id INTEGER NOT NULL REFERENCES notes(id),
                PRIMARY KEY(source, fingerprint)
            )
        """)
        return inspect_source(db, source)


@contextmanager
def reviewed_files(book):
    """Prototype the linked-file reader while leaving the actual file list intact.

    Imported headings are served by the DB. A changed section with the same source,
    date and title goes to review, not straight into either mode as an extra tasting.
    """
    with closing(sqlite3.connect(book.path)) as db:
        managed = {(Path(path), day, name) for path, day, name in db.execute("""
            SELECT a.source, n.tasted_on, n.drink
            FROM accepted a JOIN notes n ON n.id=a.note_id
        """)}

    def live_rows(path):
        return [row for row in read_journal(path)
                if (path, row.tasted_on, row.drink) not in managed]

    with patch("discovery.read_journal", side_effect=live_rows):
        yield


def confirm(book, preview, choice):
    """An explicit new tasting or an explicit existing id, never a similarity threshold."""
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        if preview not in inspect_source(db, preview.source):
            raise ValueError("다시 확인")
        note = preview.incoming
        fingerprint = import_key_for(note)
        if choice == "new":
            saved = db.execute("""
                INSERT INTO notes(tasted_on, drink, body, edition, conditions, import_key)
                VALUES (?, ?, ?, '', '', ?)
            """, (note.tasted_on, note.drink, note.body, fingerprint))
            note_id = saved.lastrowid
        else:
            if choice not in {c[0] for c in preview.candidates}:
                raise ValueError("다른 시음")
            note_id = choice
            db.execute("UPDATE notes SET body=? WHERE id=?", (note.body, note_id))
        db.execute("INSERT INTO accepted VALUES (?, ?, ?)", (str(preview.source), fingerprint, note_id))
        return note_id


def check_review(folder):
    book, source = setup(folder, "review")
    extra = folder / "별도 메모_260705_220000.txt"
    extra.write_text("이전 내용", encoding="utf-8")
    book.set_recommendation_files([source, extra])
    first, = review(book, source)
    ident = confirm(book, first, "new")
    interest, _ = book.save_interest(BASE)
    book.link_interest_tasting(interest, ident)
    book.save(replace(first.incoming, edition="배치 A", conditions="식전"), ident)
    book.save_observation(ident, Observation("복숭아", "느꼈음", "좋았음"))
    feedback = book.tasting_feedback(ident)
    original, = current_records(book, BASE, BASE.korean_name)
    recipe = book.create_recipe(original, recipe_sketch(original, GOAL))
    book.link_recipe_tasting(recipe.recipe_id, recipe.version, ident)
    assert not review(book, source) and outcome(book) == (1, False)

    revised = TITLE + POSITIVE[:-1] + "!"
    source.write_text(revised, encoding="utf-8")
    pending, = review(book, source)
    assert pending.candidates == ((ident, POSITIVE, "배치 A", "식전"),)
    with reviewed_files(book):
        assert outcome(book) == (1, False)
        extra.write_text("수정한 내용", encoding="utf-8")
        assert any(row.note.body == "수정한 내용" for row in history(book))
    # Changing either the file or the saved tasting invalidates the displayed comparison.
    source.write_text(TITLE + NEGATIVE, encoding="utf-8")
    with TestCase().assertRaisesRegex(ValueError, "다시 확인"):
        confirm(book, pending, ident)
    source.write_text(revised, encoding="utf-8")
    Notebook(book.path).save(replace(history(book, note_id=ident)[0].note, conditions="식후"), ident)
    with TestCase().assertRaisesRegex(ValueError, "다시 확인"):
        confirm(book, pending, ident)
    updated, = review(book, source)
    with TestCase().assertRaisesRegex(ValueError, "다른 시음"):
        confirm(book, updated, ident + 10)
    unchanged = source.read_bytes()
    confirm(book, updated, ident)
    reopened = Notebook(book.path)
    assert set(reopened.recommendation_files()) == {source.resolve(), extra.resolve()}
    with reviewed_files(reopened):
        assert not review(reopened, source) and outcome(reopened) == (1, False)
    assert source.read_bytes() == unchanged and reopened.tasting_feedback(ident) == feedback
    links = reopened.recipe_tastings(recipe.recipe_id, recipe.version)
    assert links == reopened.interest_tastings(interest) == [
        (ident, replace(updated.incoming, edition="배치 A", conditions="식후"))]
    snapshot, = reopened.recipe_versions(recipe.recipe_id)
    assert snapshot == recipe and POSITIVE not in snapshot.source_summary and "식전" not in snapshot.source_summary

    # A second observation on the same date must still be possible, even with the same heading.
    second = TITLE + "두 번째 잔에서도 복숭아 향이 좋았다."
    source.write_text(second + "\n\n" + revised, encoding="utf-8")
    again, = review(reopened, source)
    with reviewed_files(reopened):
        assert len(again.candidates) == 1 and outcome(reopened) == (1, False)
    other = confirm(reopened, again, "new")
    with reviewed_files(reopened):
        assert other != ident and outcome(reopened) == (2, True)
    source.write_text(revised + "\n\n" + second, encoding="utf-8")
    assert not review(reopened, source)
    source.write_text(TITLE + POSITIVE, encoding="utf-8")
    with reviewed_files(reopened):
        assert not review(reopened, source) and outcome(reopened) == (2, True)
    source.write_text(TITLE + "여운이 짧았다.", encoding="utf-8")
    unclear, = review(reopened, source)
    assert [c[0] for c in unclear.candidates] == [ident, other]
    third = TITLE.replace("7월 1일", "7월 3일") + POSITIVE
    source.write_text(revised + "\n\n" + third, encoding="utf-8")
    later, = review(reopened, source)
    assert not later.candidates
    with reviewed_files(reopened):
        assert outcome(reopened) == (3, True)  # New day in the same file is live before import.
    confirm(reopened, later, "new")
    with reviewed_files(reopened):
        assert outcome(reopened) == (3, True)
    print("Reviewed: 1 corrected, 2 after explicit same-day repeat, 3 across dates;"
          " preserved rating, links, recipe snapshot; 2 stale decisions blocked")


def check_txt(folder):
    book = Notebook(folder / "text.sqlite3")
    files = [folder / (BASE.korean_name + "_" + stamp + ".txt")
             for stamp in ("260701_110000", "260701_220000", "260702_110000")]
    copy = files[0].with_name(files[0].name + "의 사본.txt")
    for path in [*files, copy]:
        path.write_text(POSITIVE, encoding="utf-8")
    counts = []
    for paths in ([files[0], copy], [files[0], copy, files[1]], [*files, copy]):
        book.set_recommendation_files(paths)
        counts.append(outcome(book)[0])
    print("TXT exact copy / another time / another day, cumulative choices:", counts)
    copy.write_text(POSITIVE[:-1] + "!", encoding="utf-8")
    print("TXT edited copy, cumulative choices:", outcome(book)[0])


def compare_diffs(use_dmp):
    engine = None
    if use_dmp:
        from diff_match_patch import diff_match_patch
        engine = diff_match_patch()
    cases = [
        (POSITIVE, NEGATIVE, "사과 향이 좋았다."),
        (POSITIVE, NEGATIVE, "복숭아 향이 별로였다."),
        (POSITIVE, NEGATIVE, POSITIVE + " " + POSITIVE),
        ("첫 잔에는 " + POSITIVE, "첫 잔에는 " + NEGATIVE, "둘째 잔에는 " + POSITIVE),
    ]
    fuzzy = []
    for before, incoming, local in cases:
        diff = SequenceMatcher(None, before, incoming, autojunk=False)
        spans = diff.get_opcodes()
        assert "".join(before[i:j] for _, i, j, _, _ in spans) == before
        assert "".join(incoming[i:j] for _, _, _, i, j in spans) == incoming
        if engine:
            changes = engine.diff_main(before, incoming)
            engine.diff_cleanupSemantic(changes)
            assert engine.diff_text1(changes) == before and engine.diff_text2(changes) == incoming
            patches = engine.patch_make(before, incoming)
            result, matched = engine.patch_apply(patches, before)
            assert result == incoming and all(matched)
            # Only in memory. A successful patch need not reflect the writer's intention.
            output, applied = engine.patch_apply(patches, local)
            if all(applied) and output != local:
                fuzzy.append(output)
    if engine:
        print(f"diff-match-patch: {len(cases)} exact controls; {len(fuzzy)} changed local texts:", fuzzy)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dmp", action="store_true", help="compare optional diff-match-patch")
    options = parser.parse_args()
    with TemporaryDirectory() as tmp:
        baseline(Path(tmp))
        check_review(Path(tmp))
        check_txt(Path(tmp))
    compare_diffs(options.dmp)
