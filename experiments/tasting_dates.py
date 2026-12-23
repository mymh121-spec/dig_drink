"""Check whether a tasting definitely predates another using only synthetic local records."""

import argparse
import sqlite3
from calendar import monthrange
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import Product
from discovery import Tasting, discover, history, read_journal
from notebook import Note, Notebook, RecipeDraft


# None denotes a date known to have been assigned by the import rule.
# Both the user-requested display value and its origin matter.
DEFAULT_DATE = "2026-12-01"
CITRUS = Product("Sample Gin", "가상 미시음 진", "가상 생산자", "한국", "진", "", (),
                 "https://example.invalid/gin", "2026-01-01", flavor_tags=("감귤",))
CASES = [
    ("2026-11-01", "2026-11-02", True),
    ("2026-11-01", "2026-11-01", False),
    ("2026-11-03", "2026-11-02", False),
    ("2026-11", "2026-11-15", False),
    ("2026-11", "2026-11-01", False),
    ("2026-11", "2026-11-30", False),
    ("2026-11", "2026-12-01", True),
    ("2026-10-31", "2026-11", True),
    ("2026-11-03", "2026-11", False),
    ("2026-11", "2026-11", False),
    ("2024-02", "2024-02-29", False),
    ("2024-02", "2024-03-01", True),
    ("2024-02-28", "2024-02-29", True),
    ("2025-12", "2026-01", True),
    (None, "2026-12-02", False),
    ("2026-12-01", "2026-12-02", True),
    ("2026-10-31", None, False),
]


def bounds(text):
    if len(text) == 7:
        first = date.fromisoformat(text + "-01")
        return first, first.replace(day=monthrange(first.year, first.month)[1])
    day = date.fromisoformat(text)
    return day, day


def check_comparisons(with_libraries):
    methods = {"표시 문자열": lambda a, b: (a or DEFAULT_DATE) < (b or DEFAULT_DATE),
               "달력 범위만 사용": lambda a, b: bounds(a or DEFAULT_DATE)[1] < bounds(b or DEFAULT_DATE)[0],
               "달력 범위와 출처": lambda a, b: bool(a and b and bounds(a)[1] < bounds(b)[0])}
    if with_libraries:
        try:
            import dateutil
            import pandas
            from dateutil.parser import isoparse
        except ModuleNotFoundError as error:
            if error.name not in ("dateutil", "pandas"):
                raise
            raise SystemExit("--libraries 비교에는 pandas와 python-dateutil이 필요합니다.") from error

        def period(text):
            return pandas.Period(text, freq="M" if len(text) == 7 else "D")

        methods["dateutil 단일 날짜"] = lambda a, b: isoparse(a or DEFAULT_DATE) < isoparse(b or DEFAULT_DATE)
        methods["dateutil 단일 날짜와 출처"] = lambda a, b: bool(a and b and isoparse(a) < isoparse(b))
        methods["pandas 기간과 출처"] = lambda a, b: bool(a and b and period(a).end_time < period(b).start_time)
        print("python-dateutil", dateutil.__version__, "pandas", pandas.__version__)
    for name, earlier in methods.items():
        admitted = missed = 0
        for record, target, definite in CASES:
            actual = earlier(record, target)
            admitted += actual and not definite
            missed += definite and not actual
        print(f"{name} · 근거 부족한 선후 판정 {admitted}, 확실한 이전 기록 누락 {missed} / {len(CASES)}쌍")
        if name in ("달력 범위와 출처", "pandas 기간과 출처"):
            assert admitted == missed == 0


def check_journals(folder):
    book = Notebook(folder / "demo.sqlite3")
    original = "감귤 향이 좋았다."
    for first in ("날짜 없음", "파일명 날짜"):
        dated_first = first == "파일명 날짜"
        early, late = folder / first / "A", folder / first / "B"
        early.mkdir(parents=True)
        late.mkdir()
        dated = (early if dated_first else late) / "가상 시음_261201_101010.txt"
        undated = (late if dated_first else early) / "가상 시음.txt"
        for path in (dated, undated):
            path.write_text(original, encoding="utf-8")
        book.set_recommendation_files([dated, undated])
        [record] = history(book)
        assert record.note.tasted_on == DEFAULT_DATE
        assert ("기본일 적용" in record.source) == (not dated_first)
        print(f"{first} 파일이 경로순으로 먼저일 때 · 남은 출처 {record.source}")

    book.set_recommendation_files([undated])
    [record] = history(book)
    assert len(discover([CITRUS], [record])) == 1
    saved = book.create_recipe(record, RecipeDraft("가상 시험안", "감귤 향 비교"))
    undated.write_text("감귤 향이 싫었다.", encoding="utf-8")
    assert not discover([CITRUS], history(book))
    snapshot = Notebook(book.path).recipe_versions(saved.recipe_id)[0].source_summary
    assert original not in snapshot and "기본일 적용" in snapshot
    print("연결 파일 편집 후 후보 1 → 0. 레시피에 기본일 표기를 보존하고 시음 문장은 제외.")


def check_past_recommendations(folder):
    book = Notebook(folder / "replay.sqlite3")
    candidates = [CITRUS, replace(CITRUS, name="Sample Malt", catalog_id="sample-malt", flavor_tags=("피트",))]
    citrus = folder / "가상 진_261101_090000.txt"
    peat = folder / "가상 몰트_261102_090000.txt"
    events = [(10, citrus, "감귤 향이 좋았다."), (12, peat, "피트 향이 좋았다."),
              (18, citrus, "감귤 향이 싫었다."), (22, peat, None)]
    active, observed = set(), {}

    def rank(records):
        return tuple(s.product.flavor_tags[0] for s in discover(candidates, records))

    # Four simulated observation days; this trial has no background watcher.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""CREATE TABLE revisions (
            source TEXT, known_on TEXT, tasted_on TEXT, drink TEXT, body TEXT,
            PRIMARY KEY (source, known_on))""")
        for day, path, body in events:
            known_on = f"2026-11-{day}"
            if body is None:
                active.remove(path)
                values = (None, None, None)
            else:
                path.write_text(body, encoding="utf-8")
                active.add(path)
                [note] = read_journal(path)
                values = (note.tasted_on, note.drink, note.body)
            book.set_recommendation_files(sorted(active))
            observed[known_on] = rank(history(book))
            db.execute("INSERT INTO revisions VALUES (?, ?, ?, ?, ?)", (path.name, known_on, *values))
        assert list(observed.values()) == [("감귤",), ("감귤", "피트"), ("피트",), ()]
        current = history(book)
        from_today = 0
        for cutoff, expected in observed.items():
            from_today += rank([r for r in current if r.note.tasted_on < cutoff]) == expected
            rows = db.execute("""SELECT source, tasted_on, drink, body FROM (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY source ORDER BY known_on DESC) AS position
                FROM revisions WHERE known_on <= ?)
                WHERE position = 1 AND body IS NOT NULL AND tasted_on < ?""", (cutoff, cutoff))
            past = [Tasting(Note(tasted_on, drink, body), source) for source, tasted_on, drink, body in rows]
            assert rank(past) == expected
    print(f"과거 추천 네 번과 일치 · 현재 파일의 시음일 필터 {from_today}/4, 당시 확인한 버전 사용 4/4")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--libraries", action="store_true", help="also run installed pandas and python-dateutil")
    args = parser.parse_args()
    check_comparisons(args.libraries)
    with TemporaryDirectory() as temp:
        check_journals(Path(temp))
        check_past_recommendations(Path(temp))
