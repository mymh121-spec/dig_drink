"""Compare first impressions and responses after reading a review, in demo databases only.

python -m experiments.review_phases [--duckdb]
"""

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import replace
from itertools import product
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from catalog import match_preferences, review_edition_relation
from discovery import discover, history
from experiments.feedback_context import CATALOG, NOTE, PUBLIC, REVIEW, TARGET, TERM, WINE
from experiments.review_origins import review_key
from notebook import Note, Notebook, Observation, PERCEPTION
from producer import recipe_sketch, resolve_brief
from public_review_ui import comparison_sections
from test_drink_conversation import DrinkConversationTests


WHISKY = next(p for p in CATALOG if p.catalog_id == "kilchoman-comraich")
YES, NO, UNKNOWN, EMPTY = "느꼈음", "못 느꼈음", "잘 모르겠음", "미평가"
KEEP = "복숭아 향을 유지해줘"


def modes(book):
    liked = [m.label for m in match_preferences([TARGET], book.flavor_summary())]
    return liked == ["좋았던 표현 일치"], bool(discover([TARGET], history(book)))


def reference(book, ident):
    ref, goal = resolve_brief(CATALOG, f"내 기록에서 기록 {ident}번처럼 {KEEP}", "", notebook=book)
    return ref, recipe_sketch(ref, goal)


def baseline(path, overwrite):
    book = Notebook(path)
    interest, _ = book.save_interest(WINE)
    ident = book.save(NOTE, interest_id=interest)
    initial = book.save_observation(ident, Observation(TERM, NO))
    later = replace(PUBLIC, perceived=YES, preference="좋았음")
    book.save_observation(ident, later, initial if overwrite else None)
    reopened = Notebook(path)
    observations = [o for _, o in reopened.observations(ident)]
    public = comparison_sections(NOTE, observations, WINE)[2]
    shown = next(s.splitlines()[0] for s in public if s.startswith(TERM + "  ｜"))
    ref, draft = reference(reopened, ident)
    print("현재 앱", "기존 응답 수정" if overwrite else "새 응답 추가", shown,
          "취향 일치·미시음 추천", modes(reopened), "시음 응답", len(observations))
    return draft


def negative_control(path):
    """Hold one positive tasting constant. Only the other tasting's explicit answer changes."""
    book = Notebook(path)
    interest, _ = book.save_interest(WINE)
    ident = book.save(NOTE, interest_id=interest)
    other = book.save(Note("2026-07-25", "가상 시료", "시연 메모"))
    book.save_observation(other, Observation(TERM, YES, "좋았음"))
    case = DrinkConversationTests()
    case.setUp()
    dialog = case.dialog
    dialog.products, dialog.notebook = [TARGET], book
    dialog.conversational, dialog.release_matches, dialog.open_at = True, {}, None
    row_id = None
    drafts = set()
    for sense, pref in [(NO, EMPTY), (YES, "아쉬웠음"), (NO, "아쉬웠음"), (YES, "좋았음")]:
        value = replace(PUBLIC, perceived=sense, preference=pref)
        row_id = book.save_observation(ident, value, row_id)
        [match] = match_preferences([TARGET], book.flavor_summary())
        dialog.submit_request("내 취향에 맞는 술 추천해줘")
        liked = TARGET in dialog.matches
        dialog.submit_request("아직 안 마신 술 추천해줘")
        novel = TARGET in dialog.matches
        assert (liked, novel) == modes(book)
        ref, draft = reference(book, ident)
        assert history(book, note_id=ident)[0].feedback == [(TERM, sense, pref)]
        assert not hasattr(ref, "feedback") and draft.goal == KEEP
        drafts.add(draft)
        print(f"다른 긍정 기록 1건 + {sense} / {pref} · {match.label} · 미시음 추천 {novel}")
    assert len(drafts) == 1


def prepare(db):
    # One selected passage per descriptor for this experiment. A link alone is not an exposure.
    db.executescript("""
        CREATE TABLE questions(
            note INTEGER REFERENCES notes(id), term TEXT, product_key TEXT NOT NULL,
            edition TEXT NOT NULL, source TEXT NOT NULL,
            PRIMARY KEY(note, term)
        );
        CREATE TABLE responses(
            note INTEGER, term TEXT, phase TEXT CHECK(phase IN ('initial','later')),
            sense TEXT NOT NULL, preference TEXT NOT NULL,
            PRIMARY KEY(note, term, phase),
            FOREIGN KEY(note, term) REFERENCES questions(note, term)
        );
    """)


def add_question(db, ident, item, term, review):
    """Admit a prompt only for an explicitly linked product and a comparable edition."""
    key, edition = db.execute("""
        SELECT i.product_key, n.edition FROM notes n
        LEFT JOIN interest_tastings t ON t.note_id=n.id LEFT JOIN interests i ON i.id=t.interest_id
        WHERE n.id=?
    """, (ident,)).fetchone()
    if key != item.key or review not in item.reviews or term not in review.descriptors:
        raise ValueError("제품 또는 표현 확인")
    relation = review_edition_relation(item, edition, review.edition)
    if relation != "표기 동일":
        raise ValueError(relation)
    db.execute("INSERT INTO questions VALUES (?,?,?,?,?)",
               (ident, term, key, edition, json.dumps(review_key(review), ensure_ascii=False)))


def answer(db, ident, term, phase, sense, preference=EMPTY):
    Observation(term, sense, preference).validate()
    db.execute("INSERT INTO responses VALUES (?,?,?,?,?)", (ident, term, phase, sense, preference))


def report(db):
    # A corrected product or edition puts the comparison on hold without deleting the response.
    return db.execute("""
        SELECT q.note, q.term,
               max(r.sense) FILTER (WHERE phase='initial'),
               max(r.sense) FILTER (WHERE phase='later'),
               max(r.preference) FILTER (WHERE phase='initial'),
               max(r.preference) FILTER (WHERE phase='later')
        FROM questions q JOIN notes n ON n.id=q.note
        JOIN interest_tastings t ON t.note_id=q.note JOIN interests i ON i.id=t.interest_id
        LEFT JOIN responses r ON (r.note, r.term)=(q.note, q.term)
        WHERE i.product_key=q.product_key AND n.edition=q.edition
        GROUP BY q.note, q.term ORDER BY q.note, q.term
    """).fetchall()


def pair_counts(rows):
    return Counter((first, later) for _, _, first, later, _, _ in rows
                   if first in (YES, NO) and later in (YES, NO))


def compare_sql(db):
    import duckdb

    with closing(duckdb.connect(":memory:", config={"enable_external_access": "false"})) as other:
        other.execute("CREATE TABLE answers(note INTEGER, term TEXT, phase TEXT, sense TEXT, pref TEXT)")
        # Export only synthetic rows in memory. No SQLite extension or external file access.
        data = db.execute("""
            SELECT q.note,q.term,r.phase,r.sense,r.preference
            FROM questions q LEFT JOIN responses r ON (r.note,r.term)=(q.note,q.term)
            JOIN notes n ON n.id=q.note JOIN interest_tastings t ON t.note_id=q.note
            JOIN interests i ON i.id=t.interest_id
            WHERE i.product_key=q.product_key AND n.edition=q.edition
        """).fetchall()
        other.executemany("INSERT INTO answers VALUES (?,?,?,?,?)", data)
        rows = other.execute("""
            WITH pairs AS (
                PIVOT answers ON phase IN ('initial','later')
                USING first(sense) AS sense, first(pref) AS pref GROUP BY note, term
            )
            SELECT note,term,initial_sense,later_sense,initial_pref,later_pref
            FROM pairs ORDER BY note,term
        """).fetchall()
        assert rows == report(db)
        print(f"DuckDB {duckdb.__version__} · SQLite {sqlite3.sqlite_version} 대조 {len(rows)}건 일치")


def grid(path, duckdb):
    book = Notebook(path)
    interest, _ = book.save_interest(WINE)
    cases = list(product((*PERCEPTION, None), repeat=2))
    ids = [book.save(NOTE, interest_id=interest) for _ in cases]
    expected = []
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        prepare(db)
        for ident, (first, later) in zip(ids, cases):
            add_question(db, ident, WINE, TERM, REVIEW)
            if first is not None:
                answer(db, ident, TERM, "initial", first, "아쉬웠음")
            if later is not None:
                answer(db, ident, TERM, "later", later, "좋았음")
            expected.append((ident, TERM, first, later, "아쉬웠음" if first else None,
                             "좋았음" if later else None))
        assert report(db) == expected
        counts = pair_counts(expected)
        assert counts == Counter(product((YES, NO), repeat=2))
        if duckdb:
            compare_sql(db)
        print(f"감지 응답 {len(cases)}가지 중 명확한 전후 한 쌍 {sum(counts.values())}가지")


def check_editions(path):
    book = Notebook(path)
    interest, _ = book.save_interest(WHISKY)
    first, second = WHISKY.reviews
    assert first.url == second.url and review_key(first) != review_key(second)
    term = "피트 연기"
    ids = [book.save(Note("2026-07-05", WHISKY.korean_name, "시연", label), interest_id=interest)
           for label in ("배치 2", "배치 02", "", "배치 2 · 캐스크 210")]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        prepare(db)
        with TestCase().assertRaisesRegex(ValueError, "표기 다름"):
            add_question(db, ids[0], WHISKY, term, first)
        for ident in ids[1:]:
            with TestCase().assertRaisesRegex(ValueError, "표기 미확인"):
                add_question(db, ident, WHISKY, term, second)
        add_question(db, ids[0], WHISKY, term, second)
        answer(db, ids[0], term, "initial", NO)
        answer(db, ids[0], term, "later", YES)
        assert pair_counts(report(db)) == {(NO, YES): 1}
    row, = history(book, note_id=ids[0])
    book.save(replace(row.note, edition="배치 1"), ids[0])
    with closing(sqlite3.connect(path)) as db:
        assert not report(db)
        assert db.execute("SELECT count(*) FROM responses").fetchone()[0] == 2
    print("같은 URL의 다른 배치 1건과 판 미확인 3건 보류 · 판 정정 후 기존 응답은 보존")


def paired(path):
    book = Notebook(path)
    interest, _ = book.save_interest(WINE)
    ident = book.save(NOTE, interest_id=interest)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        prepare(db)
        add_question(db, ident, WINE, TERM, REVIEW)
        answer(db, ident, TERM, "initial", NO)
        answer(db, ident, TERM, "later", YES, "좋았음")
        with TestCase().assertRaises(sqlite3.IntegrityError):
            answer(db, ident, TERM, "later", NO)
    with closing(sqlite3.connect(path)) as db:
        [(key, term, first, later, pref1, pref2)] = report(db)
        assert (key, term, first, later, pref1, pref2) == (ident, TERM, NO, YES, EMPTY, "좋았음")
        [link] = db.execute("SELECT source FROM questions").fetchone()
        url, reviewer, edition, published = json.loads(link)
        assert (url, reviewer, edition, published) == review_key(REVIEW)
    # The user explicitly chooses which answer to use for recommendation in this fixture.
    assert modes(book) == (False, False)
    book.save_observation(ident, replace(PUBLIC, perceived=later, preference=pref2))
    assert modes(book) == (True, True)
    [suggestion] = discover([TARGET], history(book))
    assert len(suggestion.reasons) == 1 and suggestion.reasons[0].tasting.note_id == ident
    ref, draft = reference(book, ident)
    lines = (f"{term} · 첫 기록 {first} / {pref1} → 공개 평을 읽은 뒤 {later} / {pref2}\n"
             f"{reviewer} · {edition} · {published}\n{url}")
    saved = book.create_recipe(ref, replace(draft, plan=lines + "\n\n" + draft.plan))
    reopened = Notebook(path)
    [version] = reopened.recipe_versions(saved.recipe_id)
    assert version.draft.goal == KEEP and version.draft.plan.split("\n\n", 1) == [lines, draft.plan]
    assert version.product_key == f"note:{ident}" and modes(reopened) == (True, True)
    print(lines + "\n추천에 쓸 응답을 고른 뒤 근거 1건 · 두 시점과 원래 목표 저장 확인")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duckdb", action="store_true", help="cross-check the synthetic phase matrix")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        root = Path(temp)
        edited = baseline(root / "edit.sqlite3", True)
        added = baseline(root / "add.sqlite3", False)
        assert edited == added
        negative_control(root / "contrast.sqlite3")
        grid(root / "matrix.sqlite3", args.duckdb)
        check_editions(root / "editions.sqlite3")
        paired(root / "paired.sqlite3")
