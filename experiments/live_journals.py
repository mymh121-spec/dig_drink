"""Recheck a recommendation or numbered recipe source while the same window stays open.

python -m experiments.live_journals [--watch] [--replace]
Uses disposable notes and actual dialog callbacks with in-memory Tk stand-ins.
"""
import argparse
from collections import Counter
from contextlib import closing
from dataclasses import replace
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import Mock, patch

from discovery import PrivateTastingStore, history, read_journal
from experiments.producer_reference import current_records, GOAL
from notebook import Note, Notebook
from producer import recipe_sketch
from recipe_ui import ProducerPanel
from test_drink_conversation import DrinkConversationTests


LIKE, DISLIKE = "감귤 향이 좋았다.", "감귤 향이 싫었다."
NAME = "가상시료"
REQUEST = "아직 안 마신 술 추천해줘"


def consumer(book):
    case = DrinkConversationTests()
    case.setUp()
    dlg = case.dialog
    dlg.products = [case.beer, case.gin]
    dlg.notebook, dlg.conversational, dlg.release_matches, dlg.open_at = book, True, {}, None
    dlg.start_tasting = None
    for button in ("source", "interest_button", "recipe_button", "retailers_button", "card_button", "taste_button",
                   "price_button", "releases_button", "evidence_button"):
        setattr(dlg, button, Mock())
    del dlg.render  # use CatalogDialog.render with a mock Text widget
    dlg.submit_request(REQUEST)
    return dlg


def producer(book, products):
    panel = object.__new__(ProducerPanel)
    panel.notebook, panel.products = book, products
    panel.choices = panel.selected_tasting = None
    panel.reference, panel.change, panel.status, panel.picker = (Mock() for _ in range(4))
    panel.reference.get.return_value = f"내 기록에서 {NAME}처럼 {GOAL}"
    panel.change.get.return_value = ""
    panel.winfo_toplevel = Mock()
    with patch("recipe_ui.RecipeDialog") as editor:
        panel.propose()
        editor.assert_not_called()
    assert len(panel.choices.records) == 2
    return panel


def identity(book, record):
    # In the app, Tasting.source has the filename only. This fixture has dated TXT files.
    # Keep resolved local paths in memory only, never in public results or the database export.
    origins = () if record.note_id else tuple(path for path in book.recommendation_files()
                                             if path.name == record.source and record.note in read_journal(path))
    return record.recipe_source.key, record.note, origins


def local_record(book, reference):
    return next(r for r in history(book) if r.recipe_source.key == reference.local_key)


def reasons(book, dlg, product_key):
    hit = dlg.discoveries.get(product_key)
    if not hit:
        return ()
    candidate = next(p for p in dlg.matches if p.key == product_key)
    hit = PrivateTastingStore(book).local_evidence(hit, candidate, dlg.discovery_pool, catalog=dlg.products)
    return tuple((identity(book, r.tasting), r.term, r.passage, r.positive, r.bottle_rating) for r in hit.reasons)


def version(db):
    return db.execute("PRAGMA data_version").fetchone()[0]


def write_same_metadata(path, body):
    stat = path.stat()
    path.write_text(body, encoding="utf-8")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert (stat.st_size, stat.st_mtime_ns) == (path.stat().st_size, path.stat().st_mtime_ns)


def trial(folder, action):
    book = Notebook(folder / "demo.db")
    path = folder / f"{NAME}_261110_130000.txt"
    db_case = action == "앱 시음 정정"
    path.write_text("가상 메모" if db_case else LIKE, encoding="utf-8")
    book.set_recommendation_files([path])
    note = Note("2026-11-15" if db_case else "2026-11-01", NAME, LIKE if db_case else "가상 메모")
    ident = book.save(note)
    dlg = consumer(book)
    item, = dlg.matches
    previous = reasons(book, dlg, item.key)
    panel = producer(book, dlg.products)
    shown = panel.choices.records[0]
    selected = identity(book, local_record(book, shown))
    assert selected[1].body == LIKE and previous
    saved = book.create_recipe(shown, recipe_sketch(shown, GOAL))
    writer = Notebook(book.path)
    with closing(sqlite3.connect(book.path)) as db:
        start = version(db)
        if action == "같은 크기·시각":
            write_same_metadata(path, DISLIKE)
        elif action == "파일 연결 해제":
            writer.set_recommendation_files([])
        elif action == "다른 향으로 정정":
            path.write_text("솔향이 좋았다.", encoding="utf-8")
        elif action == "경로 변경":
            other = folder / "elsewhere" / path.name
            other.parent.mkdir()
            other.write_bytes(path.read_bytes())
            writer.set_recommendation_files([other])
        elif action == "반대 평가 추가":
            writer.save(Note("2026-11-11", "다른 시료", DISLIKE))
        elif action == "동명 시음 추가":
            writer.save(Note("2026-11-11", NAME, "새로 마신 날"))
        elif action == "앱 시음 정정":
            writer.save(replace(note, body=DISLIKE), ident)
        elif action == "시각만 변경":
            s = path.stat()
            os.utime(path, ns=(s.st_atime_ns, s.st_mtime_ns + 5_000_000_000))
        else:
            assert action == "변경 없음"
        db_changed = start != version(db)

    # Ask again in the original window, including the actual evidence inserted into the view.
    dlg.detail.reset_mock()
    dlg.submit_request("왜 추천했어?")
    displayed = any(LIKE in call.args[1] for call in dlg.detail.insert.call_args_list)
    panel.reference.get.return_value = "1번"
    with patch("recipe_ui.RecipeDialog") as editor:
        panel.propose()
        opened = editor.call_args.kwargs
        assert opened["product"].recipe_source == shown.recipe_source and opened["draft"].goal == GOAL

    # Re-evaluate the original request and the actual selected source, never reuse a slot number.
    fresh = consumer(book)
    checked = reasons(book, fresh, item.key)
    assert displayed == bool(checked)
    candidates = current_records(book, item, NAME)
    exact = [r for r in candidates if identity(book, local_record(book, r)) == selected]
    assert len(exact) <= 1
    if action == "동명 시음 추가":
        assert exact and exact[0] != candidates[0]
    if action == "다른 향으로 정정":
        assert fresh.matches[0].key != item.key
    # A preview isn't a write. Keep the original version's source snapshot for future reference.
    versions = Notebook(book.path).recipe_versions(saved.recipe_id)
    assert list(versions) == [saved] and LIKE not in saved.source_summary and len(book.recipes()) == 1
    return db_changed, previous != checked, not exact


def check(root):
    # Expected flags are: DB commit on another connection, changed reasons, source needs confirmation.
    cases = {
        "같은 크기·시각": (False, True, True),
        "파일 연결 해제": (True, True, True),
        "다른 향으로 정정": (False, True, True),
        "경로 변경": (True, True, True),
        "앱 시음 정정": (True, True, True),
        "반대 평가 추가": (True, True, False),
        "동명 시음 추가": (True, False, False),
        "시각만 변경": (False, False, False),
        "변경 없음": (False, False, False),
    }
    print("상황 · DB 변경 · 추천 근거 변경 · 기준 재확인")
    for i, (name, expected) in enumerate(cases.items()):
        folder = root / str(i)
        folder.mkdir()
        result = trial(folder, name)
        assert result == expected, (name, result)
        print(name, *map(int, result))


def check_events(folder, with_replace):
    import watchfiles

    folder.mkdir()
    source = folder / "demo.txt"
    counts = Counter()
    edits = ["같은 크기·시각", "시각만 변경", "내용 변경"]
    if with_replace:
        edits.append("파일 교체")
    for polling in (False, True):
        for edit in edits:
            for i in range(3):
                source.write_text(LIKE, encoding="utf-8")
                stamp = source.stat().st_mtime_ns
                events = watchfiles.watch(folder, recursive=False, force_polling=polling,
                                          watch_filter=lambda _, name: Path(name) == source,
                                          poll_delay_ms=50, step=15, debounce=45, rust_timeout=100,
                                          yield_on_timeout=True)
                with closing(events):
                    next(events)  # start observer before changing the file
                    if edit == "같은 크기·시각":
                        write_same_metadata(source, DISLIKE)
                    elif edit == "시각만 변경":
                        os.utime(source, ns=(stamp, stamp + 5_000_000_000))
                    elif edit == "파일 교체":
                        pending = folder / "pending.tmp"
                        pending.write_text(DISLIKE, encoding="utf-8")
                        os.utime(pending, ns=(stamp, stamp))
                        pending.replace(source)  # both are generated solely inside this TemporaryDirectory
                    else:
                        source.write_text(DISLIKE, encoding="utf-8")
                        os.utime(source, ns=(stamp, stamp + 5_000_000_000))
                    deadline = monotonic() + 0.6
                    while monotonic() < deadline:
                        if next(events):
                            counts[polling, edit] += 1
                            break
                assert (source.read_text(encoding="utf-8") != LIKE) == (edit != "시각만 변경")
    print("watchfiles", watchfiles.__version__, "· 기본 감시 / 강제 폴링 · 각 3회")
    for edit in edits:
        print(edit, counts[False, edit], counts[True, edit])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--replace", action="store_true", help="also simulate replacing a temporary file")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(Path(tmp))
        if args.watch or args.replace:
            check_events(Path(tmp) / "watch", args.replace)
