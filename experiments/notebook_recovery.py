"""Rehearse relocation with the bundled demo and generated files in temporary directories."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from app import CatalogDialog
from catalog import load_catalog
from demo import demo_notebook
from discovery import history
from notebook import Note, Notebook, Observation
from producer import recipe_sketch


FILENAME = "Notes_260101_120000.txt"


def recommendations(book, products):
    dialog = object.__new__(CatalogDialog)
    dialog.notebook = book
    dialog.discovery_mode = False
    message = dialog.find_new_drinks("아직 안 마신 술 추천해줘", products)
    results = [(p.catalog_id, dialog.discoveries[p.key].evidence_text()) for p in dialog.matches]
    return results, message


def saved_data(book, products):
    notes = book.search()
    versions = [v for recipe in book.recipes() for v in book.recipe_versions(recipe.recipe_id)]
    return {
        "notes": notes,
        "feedback": [book.tasting_feedback(i) for i, _ in notes],
        "interests": [(i, book.interest_tastings(i.id)) for i in book.interests()],
        "versions": [(v, book.recipe_tastings(v.recipe_id, v.version)) for v in versions],
        "offers": [(p.key, p.observed_prices) for p in book.catalog_with_prices(products)],
        "indexed": book.search("백업 표식"),
    }


def snapshot(book, destination):
    with closing(sqlite3.connect(book.path)) as src, closing(sqlite3.connect(destination)) as dst:
        src.backup(dst)
        assert dst.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not dst.execute("PRAGMA foreign_key_check").fetchall()


def add_fictional_files(folder, book):
    paths = []
    for slot, (term, encoding) in enumerate((("주니퍼", "cp949"), ("당밀", "utf-16")), 1):
        path = Path(folder) / str(slot) / FILENAME
        path.parent.mkdir()
        path.write_bytes(f"가상 외부 시음 {slot}\n{term} 향이 좋았다.".encode(encoding))
        paths.append(path)
    book.set_recommendation_files(paths)


def pack_demo(db_copy, archive, initial_hashes):
    # Both inputs come exclusively from the demo created by this experiment.
    files = Notebook(db_copy).recommendation_files()
    if set(files) != set(initial_hashes):
        raise ValueError("Linked files changed")
    with TemporaryDirectory(dir=archive.parent) as staging:
        temporary = Path(staging) / "bundle.zip"
        with ZipFile(temporary, "x", compression=ZIP_DEFLATED) as bundle:
            manifest = {}
            for slot, path in enumerate(files, 1):
                raw = path.read_bytes()
                digest = sha256(raw).hexdigest()
                if digest != initial_hashes[path]:
                    raise ValueError("Linked file contents changed")
                entry = f"notes/{slot}/{path.name}"
                bundle.writestr(entry, raw)
                manifest[entry] = digest
            data = db_copy.read_bytes()
            bundle.writestr("notebook.sqlite3", data)
            manifest["notebook.sqlite3"] = sha256(data).hexdigest()
            bundle.writestr("files.json", json.dumps(manifest))
        temporary.replace(archive)


def reopen_demo(archive, folder):
    paths = []
    # Only the fixed fixture members are read. No general-purpose archive extraction.
    entries = [f"notes/{slot}/{FILENAME}" for slot in (1, 2)]
    with ZipFile(archive) as bundle:
        assert bundle.testzip() is None
        manifest = json.loads(bundle.read("files.json"))
        assert set(manifest) == {*entries, "notebook.sqlite3"}
        for entry, digest in manifest.items():
            if sha256(bundle.read(entry)).hexdigest() != digest:
                raise ValueError(f"Checksum mismatch: {entry}")
        folder.mkdir()
        for entry in entries:
            raw = bundle.read(entry)
            path = folder / entry
            path.parent.mkdir(parents=True)
            path.write_bytes(raw)
            paths.append(path)
        db_path = folder / "notebook.sqlite3"
        db_path.write_bytes(bundle.read("notebook.sqlite3"))
    restored = Notebook(db_path)
    restored.set_recommendation_files(paths)
    return restored


def check_wal_copy(book, root):
    with closing(sqlite3.connect(book.path)) as reader:
        assert reader.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        reader.execute("BEGIN")
        before = reader.execute("SELECT count(*) FROM notes").fetchone()[0]
        book.save(Note("2026-01-03", "추가 시음", "WAL 시험에서 커밋한 메모"))
        raw_db = root / "main-only.sqlite3"
        copyfile(book.path, raw_db)
        wal_copy = root / "wal-online.sqlite3"
        snapshot(book, wal_copy)
    with closing(sqlite3.connect(raw_db)) as copied:
        assert copied.execute("SELECT count(*) FROM notes").fetchone()[0] == before
    assert len(Notebook(wal_copy).search()) == before + 1
    print(f"WAL trial: main-file copy {before}, online backup {before + 1} tastings")


def check_mixed_files(archive, root):
    mixed = root / "mixed.zip"
    with ZipFile(archive) as original, ZipFile(mixed, "x", compression=ZIP_DEFLATED) as changed:
        for entry in original.namelist():
            source = f"notes/2/{FILENAME}" if entry == f"notes/1/{FILENAME}" else entry
            changed.writestr(entry, original.read(source))
    destination = root / "mixed-restore"
    try:
        reopen_demo(mixed, destination)
    except ValueError as error:
        assert "Checksum mismatch" in str(error) and not destination.exists()
    else:
        raise AssertionError("A notebook with swapped file contents was restored")


def main():
    products = load_catalog()
    with TemporaryDirectory() as workspace:
        root = Path(workspace)
        online_db, archive = root / "online.sqlite3", root / "demo.zip"
        with demo_notebook() as book, TemporaryDirectory() as source_folder:
            add_fictional_files(source_folder, book)
            with closing(sqlite3.connect(book.path)) as db:
                original_mode = db.execute("PRAGMA journal_mode").fetchone()[0]
            ident = book.save(Note("2026-01-02", "가상 복구 시음", "백업 표식이 든 메모", conditions="식전"))
            book.save_observation(ident, Observation("가상 향", "느꼈음", "중립", "가상 공개 평", "https://example.invalid/demo"))
            external = next(row for row in history(book) if row.note.drink == "가상 외부 시음 1")
            draft = recipe_sketch(external, "주니퍼 향을 유지하고 싶어")
            trial = book.create_recipe(external, draft)
            book.link_recipe_tasting(trial.recipe_id, trial.version, ident)
            expected = saved_data(book, products)
            choices, initial_message = recommendations(book, products)
            assert choices and [i for i, _ in expected["indexed"]] == [ident]
            initial_hashes = {path: sha256(path.read_bytes()).hexdigest() for path in book.recommendation_files()}
            snapshot(book, online_db)
            pack_demo(online_db, archive, initial_hashes)
            first_backup = sha256(archive.read_bytes()).digest()
            # The database copy still points to the old files, even if their bytes change.
            book.recommendation_files()[0].write_text("가상 외부 시음 1\n당밀 향이 좋았다.", encoding="utf-8")
            stale, stale_message = recommendations(Notebook(online_db), products)
            assert stale and stale != choices and "확인해 주세요" not in stale_message
            try:
                pack_demo(online_db, archive, initial_hashes)
            except ValueError as error:
                assert "contents changed" in str(error) and sha256(archive.read_bytes()).digest() == first_backup
            else:
                raise AssertionError("Changed file was published over the original backup")
            check_wal_copy(book, root)
        # Old paths and the original notebook have now disappeared.
        db_only = Notebook(online_db)
        assert saved_data(db_only, products) == expected
        [saved_trial] = db_only.recipe_versions(trial.recipe_id)
        assert saved_trial == trial and external.note.body not in saved_trial.source_summary
        stopped, error = recommendations(db_only, products)
        assert not stopped and "기록을 확인해 주세요" in error and FILENAME not in error
        snapshot(db_only, root / "unlinked.sqlite3")
        unlinked = Notebook(root / "unlinked.sqlite3")
        unlinked.set_recommendation_files([])
        partial, _ = recommendations(unlinked, products)
        assert partial and partial != choices
        restored = reopen_demo(archive, root / "relocated")
        assert saved_data(restored, products) == expected
        assert recommendations(restored, products) == (choices, initial_message)
        check_mixed_files(archive, root)
        print(f"Default journal mode: {original_mode}; restored {len(expected['notes'])} tastings")
        print(f"Feedback entries {sum(len(rows) for rows, _ in expected['feedback'])}, "
              f"interest links {sum(len(rows) for _, rows in expected['interests'])}, "
              f"recipe versions {len(expected['versions'])}, "
              f"version-tasting links {sum(len(rows) for _, rows in expected['versions'])}")
        print(f"Ranked products: original {len(choices)}, old paths absent: error, "
              f"after unlinking {len(partial)}, after rebinding {len(choices)}")
        print("All restored recommendation explanations, saved data, and search results matched.")
        print(f"Old path reused: {len(stale)} candidates, zero read failures. Mixed archive rejected before restore.")


if __name__ == "__main__":
    main()
