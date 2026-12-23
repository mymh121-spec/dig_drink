"""Rehearse productless taste wishes in a temporary notebook with invented requests and tastings."""

import argparse
from contextlib import closing
from datetime import date
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from catalog import load_catalog
from drink_request import recommend
from experiments.notebook_recovery import recommendations
from notebook import Note, Notebook
from producer import recipe_sketch, resolve_brief
from test_drink_conversation import DrinkConversationTests


FIRST = "단맛이 적고 솔향이 은은한 진"
SECOND = "감귤 향이 나는 진"

SCHEMA = """
    CREATE TABLE wishes (
        id INTEGER PRIMARY KEY, phrase TEXT NOT NULL CHECK(length(trim(phrase)) > 0), saved_on TEXT NOT NULL
    );
    CREATE TABLE wish_choices (
        wish_id INTEGER NOT NULL REFERENCES wishes(id), interest_id INTEGER NOT NULL REFERENCES interests(id),
        PRIMARY KEY(wish_id, interest_id)
    );
    CREATE UNIQUE INDEX tasting_identity ON interest_tastings(interest_id, note_id);
    CREATE TABLE wish_answers (
        wish_id INTEGER NOT NULL, interest_id INTEGER NOT NULL, note_id INTEGER NOT NULL,
        verdict TEXT CHECK(verdict IN ('맞았음','아쉬웠음','판단 보류')),
        PRIMARY KEY(wish_id, interest_id, note_id),
        FOREIGN KEY(wish_id, interest_id) REFERENCES wish_choices(wish_id, interest_id) ON DELETE CASCADE,
        FOREIGN KEY(interest_id, note_id) REFERENCES interest_tastings(interest_id, note_id) ON DELETE CASCADE
    );
    -- Existing notebook connections can unlink a tasting with foreign key enforcement off.
    CREATE TRIGGER clear_wish_answers AFTER DELETE ON interest_tastings BEGIN
        DELETE FROM wish_answers WHERE interest_id=OLD.interest_id AND note_id=OLD.note_id;
    END;
"""

ROWS = """SELECT w.id, w.phrase, c.interest_id, a.note_id, a.verdict
          FROM wishes w LEFT JOIN wish_choices c ON c.wish_id=w.id
          LEFT JOIN wish_answers a ON a.wish_id=c.wish_id AND a.interest_id=c.interest_id
          ORDER BY w.id, c.interest_id, a.note_id"""


def save_request(db, command):
    # This trial supports one explicit save command. Product search alone stays read-only.
    match = re.fullmatch(r"원하는 술로 저장해줘[.!]?\s+(.+)", command.strip(), re.S)
    if not match:
        return None
    return db.execute("INSERT INTO wishes(phrase,saved_on) VALUES (?,?)",
                      (match[1].strip(), date.today().isoformat())).lastrowid


def attach(db, wish, interest):
    return db.execute("""INSERT INTO wish_choices VALUES (?,?)
                         ON CONFLICT(wish_id,interest_id) DO NOTHING""", (wish, interest)).rowcount


def assess(db, wish, interest, note, verdict):
    db.execute("""INSERT INTO wish_answers VALUES (?,?,?,?)
                  ON CONFLICT(wish_id,interest_id,note_id) DO UPDATE SET verdict=excluded.verdict""",
               (wish, interest, note, verdict))


def replay(book, db):
    case = DrinkConversationTests()
    case.setUp()
    dialog = case.dialog
    dialog.products, dialog.notebook = load_catalog(), book
    dialog.submit_request(FIRST + "을 관심 목록에 담아줘")
    assert not book.interests() and "하나로 정할 수 없습니다" in dialog.reply.set.call_args.args[0]
    dialog.submit_request("핀란드 진 찾아줘")
    dialog.submit_request("관심 목록에 담아줘")
    kyro = next(p for p in dialog.products if p.catalog_id == "kyro-gin")
    kyro_id, created = book.save_interest(kyro, SECOND)
    assert not created and book.interests()[0].reason == ""
    print("Current dialog: no productless entry; a second save leaves the original empty reason unchanged.")

    db.executescript(SCHEMA)
    baseline = recommendations(book, dialog.products)
    assert not baseline[0]
    assert save_request(db, "솔향이 은은한 진을 찾아줘") is None
    first = save_request(db, "원하는 술로 저장해줘. " + FIRST)
    second = save_request(db, "원하는 술로 저장해줘. " + SECOND)
    assert db.execute(ROWS).fetchall() == [(first, FIRST, None, None, None), (second, SECOND, None, None, None)]
    assert recommendations(book, dialog.products) == baseline
    book.save(Note("2026-02-05", "가상 럼", "감귤 향이 좋았다."))
    before_candidates = recommendations(book, dialog.products)
    assert kyro.catalog_id in dict(before_candidates[0])
    # The user explicitly broadens to the category and selects two candidates. Strength is still unknown.
    pool = recommend(dialog.products, "진 찾아줘").products
    assert {p.catalog_id for p in pool} == {"kyro-gin", "greater-than-london-dry"}
    other = next(p for p in pool if p.key != kyro.key)
    other_id, _ = book.save_interest(other)
    assert attach(db, first, kyro_id) and attach(db, first, other_id) and attach(db, second, kyro_id)
    assert not attach(db, first, kyro_id)
    assert recommendations(book, dialog.products) == before_candidates

    old = book.save(Note("2026-03-05", kyro.korean_name, "예전 병의 기록이다.", "가상 배치 A"), interest_id=kyro_id)
    current = book.save(Note("2026-04-05", kyro.korean_name, "솔향은 강했고 감귤 향은 마음에 들었다.",
                             "가상 배치 B", "식전"), interest_id=kyro_id)
    tasted = recommendations(book, dialog.products)
    assert tasted[0] and kyro.catalog_id not in dict(tasted[0])
    # A product-only join would already show both notes against each of the two wishes.
    naive = db.execute("""SELECT count(*) FROM wish_choices c JOIN interest_tastings t
                          ON t.interest_id=c.interest_id""").fetchone()[0]
    assert naive == 4 and db.execute("SELECT count(*) FROM wish_answers").fetchone() == (0,)
    assess(db, first, kyro_id, current, None)
    assert (first, FIRST, kyro_id, current, None) in db.execute(ROWS).fetchall()
    assess(db, first, kyro_id, current, "아쉬웠음")
    assess(db, second, kyro_id, current, "맞았음")
    try:
        assess(db, first, other_id, current, "맞았음")
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("linked an assessment to the wrong product")
    expected = [(first, FIRST, kyro_id, current, "아쉬웠음"), (first, FIRST, other_id, None, None),
                (second, SECOND, kyro_id, current, "맞았음")]
    with closing(sqlite3.connect(book.path)) as reopened:
        assert reopened.execute(ROWS).fetchall() == expected
        assert all(row[3] != old for row in expected)
        details = reopened.execute("""SELECT w.phrase, n.body, n.edition, n.conditions, a.verdict
                                      FROM wish_answers a JOIN wishes w ON w.id=a.wish_id
                                      JOIN notes n ON n.id=a.note_id ORDER BY w.id""").fetchall()
        assert details == [(text, "솔향은 강했고 감귤 향은 마음에 들었다.", "가상 배치 B", "식전", verdict)
                           for text, verdict in ((FIRST, "아쉬웠음"), (SECOND, "맞았음"))]
    assert recommendations(Notebook(book.path), dialog.products) == tasted
    # User chooses the unmet wish and its specific tasting to start an editable recipe draft.
    phrase, note_id = db.execute("""SELECT w.phrase, a.note_id FROM wishes w JOIN wish_answers a ON a.wish_id=w.id
                                    WHERE w.id=? AND a.note_id=?""", (first, current)).fetchone()
    source, goal = resolve_brief(dialog.products, f"내 기록에서 기록 {note_id}번", phrase, notebook=book)
    recipe = book.create_recipe(source, recipe_sketch(source, goal))
    assert book.unlink_interest_tasting(kyro_id, current)
    assert book.link_interest_tasting(other_id, current)
    assert db.execute("SELECT count(*) FROM wish_answers").fetchone() == (0,)
    assert len(db.execute(ROWS).fetchall()) == 3 and len(book.search()) == 3
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    stored, = Notebook(book.path).recipe_versions(recipe.recipe_id)
    assert stored.draft.goal == FIRST and stored.product_key == f"note:{current}"
    assert all(s in stored.source_summary for s in ("가상 배치 B", kyro.korean_name))
    assert all(s not in stored.source_summary for s in ("솔향은 강했고", "식전"))
    print("Two wishes, two gin candidates: product-only joins produced 4 inferred links; 2 were explicitly chosen.")
    print("The same tasting answered two wishes differently. Relinking removed stale assessments and kept both notes.")
    print("Recipe handoff: original wish and selected tasting snapshot retained in the saved draft.")
    return kyro_id, other_id


def compare_orm(path, expected):
    from sqlalchemy import MetaData, create_engine, event, select
    from sqlalchemy.engine import URL
    from sqlalchemy.orm import Session, registry, relationship, selectinload
    import sqlalchemy

    class Wish:
        pass

    class Choice:
        pass

    class Answer:
        pass

    engine = create_engine(URL.create("sqlite", database=str(path)))
    tables = MetaData()
    tables.reflect(engine, only=("wishes", "wish_choices", "wish_answers"))
    mappings = registry()
    mappings.map_imperatively(Answer, tables.tables["wish_answers"])
    mappings.map_imperatively(Choice, tables.tables["wish_choices"], properties={
        "answers": relationship(Answer, order_by=tables.tables["wish_answers"].c.note_id)})
    mappings.map_imperatively(Wish, tables.tables["wishes"], properties={
        "choices": relationship(Choice, order_by=tables.tables["wish_choices"].c.interest_id)})
    queries = []
    event.listen(engine, "before_cursor_execute", lambda conn, cur, sql, *args: queries.append(sql))
    counts = []
    try:
        for bulk in (False, True):
            queries.clear()
            with Session(engine) as session:
                statement = select(Wish).order_by(Wish.id)
                if bulk:
                    statement = statement.options(selectinload(Wish.choices).selectinload(Choice.answers))
                rows = []
                for wish in session.scalars(statement):
                    if not wish.choices:
                        rows.append((wish.id, wish.phrase, None, None, None))
                    for choice in wish.choices:
                        prefix = (wish.id, wish.phrase, choice.interest_id)
                        if not choice.answers:
                            rows.append((*prefix, None, None))
                        rows.extend((*prefix, ans.note_id, ans.verdict) for ans in choice.answers)
                assert rows == expected
            counts.append(sum(sql.lstrip().upper().startswith("SELECT ") for sql in queries))
    finally:
        mappings.dispose()
        engine.dispose()
    assert counts[1] == 3 and counts[0] > counts[1]
    print(f"SQLAlchemy {sqlalchemy.__version__}: lazy {counts[0]} SELECTs, selectinload {counts[1]}, "
          f"explicit SQLite join 1. All {len(expected)} rows agree.")


def main(with_orm):
    with TemporaryDirectory() as folder:
        path = Path(folder) / "fiction.sqlite3"
        book = Notebook(path)
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            kyro, other = replay(book, db)
            # Mix no candidate, one candidate, two candidates, and multiple answers in the list-view test.
            note_ids = [book.save(Note("2026-05-01", "가상 진", f"비교용 시음 {i}"), interest_id=kyro) for i in (1, 2)]
            for i in range(98):
                wish = save_request(db, f"원하는 술로 저장해줘. 시연 향미 {i}")
                if i % 3:
                    attach(db, wish, kyro)
                    if i % 3 == 2:
                        attach(db, wish, other)
                        for note in note_ids:
                            assess(db, wish, kyro, note, "판단 보류")
            assert db.execute("SELECT count(*) FROM wishes").fetchone() == (100,)
            expected = db.execute(ROWS).fetchall()
            print(f"100 synthetic wishes, {len(expected)} list rows including wants without a candidate.")
        if with_orm:
            compare_orm(path, expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlalchemy", action="store_true", help="compare optional ORM relationship loading")
    main(parser.parse_args().sqlalchemy)
