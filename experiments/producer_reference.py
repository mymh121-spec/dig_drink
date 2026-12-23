"""생산자 모드에서 시음일의 숫자를 배치 번호로 읽는지 가상 기록으로 재현한다.

python -m experiments.producer_reference --fts5
"""
import argparse
from contextlib import closing
import re
import sqlite3

from catalog import load_catalog, review_edition_relation
from demo import demo_notebook
from discovery import history
from notebook import Note
from producer import TastingChoices, recipe_sketch, resolve_brief


GOAL = "사과 향을 더해줘"


def current_records(book, product, query):
    try:
        result, goal = resolve_brief([product], f"내 기록에서 {query}처럼 {GOAL}", "", notebook=book)
    except TastingChoices as choices:
        assert choices.goal == GOAL
        return choices.records
    except ValueError as exc:
        if "찾지 못했습니다" not in str(exc):
            raise
        return []
    assert goal == GOAL
    return [result]


def fields(product, query):
    # 이번 비교는 한글 전체 제품명, 선택한 날짜, 출시판 순서로 한정한다.
    name, tail = product.korean_name, query.removeprefix(product.korean_name).strip()
    if not query.startswith(name):
        raise ValueError(query)
    day = re.match(r"\d{4}-\d{2}(?:-\d{2})?(?=\s|$)", tail)
    return (name, day[0], tail[day.end():].strip()) if day else (name, "", tail)


def separate(product, records, query):
    _, day, edition = fields(product, query)
    return {r.note_id for r in records if r.key == product.key
            and (not day or day == r.note.tasted_on or r.note.tasted_on.startswith(day + "-"))
            and (not edition or review_edition_relation(product, r.note.edition, edition) == "표기 동일")}


def fts(db, product, query, scoped):
    def quote(term):
        return '"' + term.replace('"', '""') + '"'
    if scoped:
        match = " AND ".join(f"{column} : {quote(value)}" for column, value in
                             zip(("drink", "day", "edition"), fields(product, query)) if value)
    else:
        match = " AND ".join(quote(term) for term in query.split())
    return {row[0] for row in db.execute("SELECT rowid FROM notes WHERE notes MATCH ?", (match,))}


def compare(book, product, cases, use_fts):
    records = [r for r in history(book) if r.key == product.key]
    methods = {"앱": lambda q: {r.note_id for r in current_records(book, product, q)},
               "날짜와 출시판 대조": lambda q: separate(product, records, q)}
    with closing(sqlite3.connect(":memory:")) as db:
        if use_fts:
            db.execute("CREATE VIRTUAL TABLE notes USING fts5(drink, day, edition, tokenize='unicode61')")
            db.executemany("INSERT INTO notes(rowid, drink, day, edition) VALUES (?,?,?,?)",
                           [(r.note_id, r.note.drink, r.note.tasted_on, r.note.edition) for r in records])
            methods["FTS5 전체 단어"] = lambda q: fts(db, product, q, False)
            methods["FTS5 열별 구문"] = lambda q: fts(db, product, q, True)
        for method, search in methods.items():
            misses = []
            for suffix, expected in cases.items():
                actual = search(f"{product.korean_name} {suffix}".strip())
                if actual != expected:
                    misses.append(suffix)
            print(f"시음 {len(records)}건 · {method} {len(cases)-len(misses)}/{len(cases)} · 불일치 {misses}")
            if method == "날짜와 출시판 대조":
                assert not misses


def run(use_fts):
    product = next(p for p in load_catalog() if p.catalog_id == "kilchoman-comraich")
    with demo_notebook() as book:
        original, = [r for r in history(book) if r.key == product.key]
        a = original.note_id
        assert (original.note.tasted_on, original.note.edition) == ("2026-06-14", "배치 2")
        compare(book, product, {
            "배치 1": set(), "배치 2": {a}, "배치 3": set(), "배치 4": set(), "배치 5": set(),
            "배치 6": set(), "배치 14": set(), "배치 02": set(), "Batch 2": {a}, "Batch No. 2": {a},
            "2026-06": {a}, "2026-06-14": {a}, "2026-06-14 배치 1": set(), "2026-06-14 배치 2": {a},
        }, use_fts)

        # 둘 다 가상 시음이다. 실제 증류소가 12번을 출시했다는 뜻은 아니다.
        interest, _ = book.save_interest(product)
        b = book.save(Note("2026-07-01", product.korean_name, "가상 재시음", "Batch No. 2"), interest_id=interest)
        c = book.save(Note("2026-06-14", product.korean_name, "가상 대조용", "배치 12"), interest_id=interest)
        compare(book, product, {
            "": {a, b, c}, "배치 1": set(), "배치 2": {a, b}, "Batch No. 2": {a, b},
            "배치 12": {c}, "2026-06-14": {a, c}, "2026-06-14 배치 2": {a},
            "2026-07 배치 2": {b}, "2026-06-14 Batch No. 2": {a}, "2026-07-01 배치 12": set(),
        }, use_fts)

        # 확인된 기록 ID로 초안을 여는 기존 경로를 그대로 사용할 수 있다.
        selected, = separate(product, history(book), f"{product.korean_name} 2026-07 배치 2")
        ref, goal = resolve_brief([product], f"내 기록에서 기록 {selected}번처럼 {GOAL}", "", notebook=book)
        draft = recipe_sketch(ref, goal)
        saved = book.create_recipe(ref, draft)
        latest = book.recipe_versions(saved.recipe_id)[0]
        assert latest.draft.goal == GOAL and latest.source_summary == ref.recipe_source.summary
        assert "2026-07-01 · Batch No. 2" in latest.source_summary and "가상 재시음" not in latest.source_summary
        assert "가상 대조용" not in latest.source_summary
        print("저장 후 다시 열기 · 2026-07-01 · Batch No. 2 · 목표와 기준 메모 일치")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fts5", action="store_true")
    run(parser.parse_args().fts5)
