"""Exercise saved review corrections against two fictional tastings in disposable notebooks."""

import argparse
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import load_catalog
from discovery import discover, history
from experiments.review_origins import FLATIRON, PORTER_2025, comparison_preview
from notebook import Note, Notebook, Observation
from producer import recipe_sketch, resolve_brief
from public_review_ui import comparison_sections


def fixture(path, product):
    book = Notebook(path)
    interest, _ = book.save_interest(product)
    obs = Observation("복숭아", "잘 모르겠음", "미평가", "판매처에 인용된 백도와 재스민", FLATIRON)
    items = []
    for conditions in ("식사 전", "식사 후"):
        note_id = book.save(Note("2026-06-01", product.name, "시연용 메모", "2024년산", conditions),
                            interest_id=interest)
        items.append((note_id, book.save_observation(note_id, obs)))
    return book, items


def suggestions(book, catalog):
    return {s.product.catalog_id: s.evidence_text() for s in discover(catalog, history(book))}


def make_recipe(book, catalog, note_id):
    brief = f"내 기록에서 기록 {note_id}번처럼 복숭아 향을 유지하고 단맛을 줄여줘"
    tasting, goal = resolve_brief(catalog, brief, "", notebook=book)
    return book.create_recipe(tasting, recipe_sketch(tasting, goal))


def baseline(path, product, catalog, audit):
    book, [(note_id, obs_id), (other_id, _)] = fixture(path, product)
    other_before = book.observations(other_id)
    with closing(sqlite3.connect(path)) as db:
        if audit:
            from sqlite_history import configure_history
            configure_history(db, "observations")
        [(_, opened)] = book.observations(note_id)
        second = Notebook(path)
        second.save_observation(note_id, replace(opened, perceived="느꼈음", preference="좋았음"), obs_id)
        assert "appleton-estate-signature" in suggestions(book, catalog)
        plan = make_recipe(book, catalog, note_id)
        assert "복숭아 · 느꼈음 · 좋았음" not in plan.source_summary
        # FeedbackDialog.save sends all five fields as they appear in the open form.
        book.save_observation(note_id, replace(opened, source_url=PORTER_2025.url), obs_id)
        [(_, actual)] = book.observations(note_id)
        assert (actual.perceived, actual.preference) == ("잘 모르겠음", "미평가")
        assert "appleton-estate-signature" not in suggestions(book, catalog)
        next_plan = make_recipe(book, catalog, note_id)
        assert next_plan.source_summary == plan.source_summary and "잘 모르겠음" not in next_plan.source_summary
        assert book.recipe_versions(plan.recipe_id) == [plan]
        assert book.observations(other_id) == other_before
        if audit:
            rows = db.execute("""SELECT perceived, preference FROM _observations_history
                                 WHERE _rowid=? ORDER BY _version""", (obs_id,)).fetchall()
            assert rows == [("잘 모르겠음", "미평가"), ("느꼈음", "좋았음"), ("잘 모르겠음", "미평가")], rows
            print("sqlite-history 0.1은 최초 응답, 수정한 응답, 이전 값으로 돌아간 시점을 기록했습니다.")
    print("현재 저장 경로: 예전 양식에서 주소만 고쳐 저장하자 복숭아 선호와 애플턴 추천이 사라졌습니다.")


def install_links(db):
    db.executescript("""
        CREATE TABLE review_links (
            observation_id INTEGER PRIMARY KEY REFERENCES observations(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL DEFAULT 0, origin TEXT NOT NULL DEFAULT ''
        );
        INSERT INTO review_links(observation_id) SELECT id FROM observations;
        CREATE TRIGGER init_review_link AFTER INSERT ON observations BEGIN
            INSERT INTO review_links(observation_id) VALUES (NEW.id);
        END;
        CREATE TRIGGER invalidate_review_link AFTER UPDATE OF source_url, source_text ON observations
        WHEN OLD.source_url != NEW.source_url OR OLD.source_text != NEW.source_text BEGIN
            UPDATE review_links SET revision=revision+1, origin='' WHERE observation_id=NEW.id;
        END;
    """)


def choose_origin(db, note_id, obs_id, revision, origin):
    """Write only the binding the editor opened. An empty origin withdraws the binding."""
    with db:
        result = db.execute("""
            UPDATE review_links SET origin=?, revision=revision+1
            WHERE observation_id=? AND revision=? AND EXISTS (
                SELECT 1 FROM observations WHERE id=review_links.observation_id AND note_id=?
                      AND source_text<>'' AND source_url<>''
            )
        """, (origin, obs_id, revision, note_id))
    return result.rowcount == 1


def binding(db, obs_id):
    return db.execute("SELECT revision, origin FROM review_links WHERE observation_id=?", (obs_id,)).fetchone()


def corrected(path, product, catalog, audit):
    book, [(note_id, obs_id), (other_id, other_obs_id)] = fixture(path, product)
    [(_, opened)] = book.observations(note_id)
    other_before = book.observations(other_id)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        install_links(db)
        if audit:
            from sqlite_history import configure_history
            configure_history(db, "review_links")
        companion = replace(opened, descriptor="재스민")
        companion_id = book.save_observation(note_id, companion)
        assert binding(db, companion_id) == (0, "")
        # Simulate a mistaken attribution to the vintage in the retail page's title.
        assert choose_origin(db, note_id, obs_id, 0, "porter-2024")
        seen_version, _ = binding(db, obs_id)
        latest = replace(opened, perceived="느꼈음", preference="좋았음")
        book.save_observation(note_id, latest, obs_id)
        before = suggestions(book, catalog)
        plan = make_recipe(book, catalog, note_id)
        assert "appleton-estate-signature" in before and binding(db, obs_id) == (seen_version, "porter-2024")
        assert choose_origin(db, note_id, obs_id, seen_version, "porter-2025")
        assert not choose_origin(db, note_id, obs_id, seen_version, "porter-2024")
        assert not choose_origin(db, other_id, obs_id, seen_version + 1, "")

    # Reopen the database and supply the persisted attribution to the comparison prototype.
    book = Notebook(path)
    with closing(sqlite3.connect(path)) as db:
        revision, origin = binding(db, obs_id)
        confirmed = {"porter-2024": next(r for r in product.reviews if r.edition == "빈티지 2024"),
                     "porter-2025": PORTER_2025}
        saved = book.observations(note_id)
        assert dict(saved) == {obs_id: latest, companion_id: companion} and origin == "porter-2025"
        note = history(book, note_id=note_id)[0].note
        responses, scoped, citations, pending = comparison_preview(saved, product, {obs_id: confirmed[origin]})
        personal, _, public = comparison_sections(note, responses, scoped)
        expanded = comparison_sections(note, responses, scoped, include_other_editions=True)[2]
        assert "복숭아 · 느꼈음 · 좋았음" in personal and PORTER_2025.url not in public
        assert PORTER_2025.url in expanded and pending == [(companion.source_text, companion.source_url)]
        assert any((opened.source_text, FLATIRON) in refs for refs in citations.values())
        assert suggestions(book, catalog) == before
        next_plan = make_recipe(book, catalog, note_id)
        assert book.recipe_versions(plan.recipe_id) == [plan]
        assert next_plan.source_summary == plan.source_summary and "복숭아 · 느꼈음 · 좋았음" not in plan.source_summary
        assert next_plan.draft == plan.draft
        assert choose_origin(db, note_id, obs_id, revision, "")
        assert binding(db, obs_id) == (revision + 1, "") and book.observations(note_id) == saved
        assert choose_origin(db, note_id, obs_id, revision + 1, "porter-2025")
        edited = replace(latest, source_text="다른 문단을 인용한 시연 메모")
        book.save_observation(note_id, edited, obs_id)
        assert binding(db, obs_id) == (revision + 3, "")
        book.save_observation(note_id, latest, obs_id)
        assert binding(db, obs_id) == (revision + 4, "")
        assert not choose_origin(db, note_id, obs_id, revision + 2, "porter-2025")
        assert book.observations(other_id) == other_before and binding(db, other_obs_id) == (0, "")
        assert binding(db, companion_id) == (0, "")
        assert suggestions(book, catalog) == before
        if audit:
            trail = db.execute("""SELECT origin FROM _review_links_history
                                  WHERE _rowid=? AND origin IS NOT NULL ORDER BY _version""", (obs_id,)).fetchall()
            assert [value for value, in trail] == ["", "porter-2024", "porter-2025", "", "porter-2025", ""]
            columns = {row[1] for row in db.execute("PRAGMA table_info(_review_links_history)")}
            assert not {"descriptor", "perceived", "preference", "source_text"} & columns
            print("원문 연결 표만 추적하면 선택·정정·해제 이력을 남길 수 있고 개인 응답 열은 복제되지 않습니다.")
        assert choose_origin(db, note_id, obs_id, revision + 4, "porter-2025")
        book.save_observation(note_id, replace(latest, source_url=PORTER_2025.url), obs_id)
        assert binding(db, obs_id) == (revision + 6, "")
    print("원문만 정정: 재시작 뒤에도 추천 근거·두 시음의 개인 응답·최초 판매처 주소가 보존됐습니다.")
    print("다른 시음과 오래된 편집은 거부했고, 인용 문단 교체·원복 후에는 원문 재확인을 기다립니다.")


def open_feedback(root, path, note_id):
    from app import FeedbackDialog

    book = Notebook(path)
    note = history(book, note_id=note_id)[0].note
    return FeedbackDialog(root, book, note_id, note, book.observations(note_id))


def save_personal_in_second_app(path, note_id):
    import tkinter as tk

    root = tk.Tk()
    try:
        root.withdraw()
        personal = open_feedback(root, path, note_id)
        personal.fields["perceived"].set("느꼈음")
        personal.fields["preference"].set("좋았음")
        personal.save()
    finally:
        root.destroy()


def check_open_forms(path, product, catalog):
    import multiprocessing
    import tkinter as tk

    book, [(note_id, _), (other_id, _)] = fixture(path, product)
    untouched = book.observations(other_id)
    root = tk.Tk()
    try:
        root.withdraw()
        source = open_feedback(root, path, note_id)
        worker = multiprocessing.get_context("spawn").Process(target=save_personal_in_second_app, args=(path, note_id))
        worker.start()
        worker.join(10)
        if worker.is_alive():
            worker.terminate()
            worker.join(5)
            raise RuntimeError("두 번째 피드백 창에서 저장이 끝나지 않았습니다.")
        assert worker.exitcode == 0
        assert "appleton-estate-signature" in suggestions(book, catalog)
        source.fields["source_url"].set(PORTER_2025.url)
        source.save()
        [(_, actual)] = book.observations(note_id)
        assert (actual.source_url, actual.preference) == (PORTER_2025.url, "미평가")
        assert "appleton-estate-signature" not in suggestions(book, catalog) and book.observations(other_id) == untouched
        print("두 Tk 앱의 향미 피드백 양식에서도 같은 순서로 선호와 추천이 사라졌습니다.")
    finally:
        root.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="sqlite-history 0.1의 변경 이력과 대조")
    parser.add_argument("--tk", action="store_true", help="두 Tk 앱의 피드백 양식에서도 재현")
    args = parser.parse_args()
    catalog = load_catalog()
    product = next(p for p in catalog if p.catalog_id == "saracco-moscato-dasti")
    with TemporaryDirectory() as folder:
        baseline(Path(folder) / "current.db", product, catalog, args.history)
        corrected(Path(folder) / "proposal.db", product, catalog, args.history)
        if args.tk:
            check_open_forms(Path(folder) / "forms.db", product, catalog)
