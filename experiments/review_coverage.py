"""Which tasting conditions accompanied a public descriptor on one release?

python -m experiments.review_coverage [--pandas]
Uses a temporary notebook and synthetic responses only.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from catalog import load_catalog, review_edition_relation
import flavor_conditions_ui as ui
from notebook import FlavorResponse, Note, Notebook, Observation, label_key
from public_review_ui import comparison_sections


MALT = next(p for p in load_catalog() if p.catalog_id == "kilchoman-comraich")
REVIEW = next(r for r in MALT.reviews if r.edition == "Comraich Batch 2")
TERM = "사과"
YES, NO, UNSURE, EMPTY, MIXED, MISSING = (
    "느꼈음", "못 느꼈음", "잘 모르겠음", "미평가", "응답 혼재", "미기록")
STATES = [YES, NO, UNSURE, EMPTY, MIXED, MISSING]
EDITIONS = ["표기 동일", "표기 다름", "표기 미확인"]


def fixture(book):
    linked, _ = book.save_interest(MALT)
    other, _ = book.save_interest(replace(MALT, name="Demo", korean_name="가상 제품", catalog_id="demo-other"))
    index = {}

    def sample(condition, *obs, link=linked, name=MALT.korean_name, edition="배치 2"):
        day = max(2, len(index) + 1)  # first sip and ten minutes later share the same day
        note = Note(f"2026-11-{day:02d}", name, "가상 기록", edition, condition)
        ident = book.save(note, interest_id=link)
        index[condition] = ident
        for response in obs:
            book.save_observation(ident, response)

    no = Observation(TERM, NO)
    yes = Observation(TERM, YES, "좋았음")
    sample("첫 모금", yes, replace(yes, source_text="가상 출처", source_url="https://example.org/a"))
    sample("10분 후", Observation(TERM, YES, "아쉬웠음"))
    sample("물 한 방울", no, name=MALT.name, edition="Batch No. 2")
    sample("식후", Observation(TERM, UNSURE))
    sample("출처만 추가", Observation(TERM, source_text=REVIEW.summary, source_url=REVIEW.url))
    sample("응답이 엇갈림", yes, no)
    sample("배만 평가", Observation("배", YES))
    sample("다른 배치", no, edition="배치 1")
    sample("배치 미상", no, edition="")
    sample("다른 제품", no, link=other)
    sample("제품 연결 전", no, link=None)
    return index


def current_filter(summary):
    """Invoke the existing checkbox callback, substituting only the Tk widgets."""
    left, right = Mock(), Mock()
    left.current.return_value = 0
    right.current.return_value = -1
    checked = Mock()
    with patch.object(ui, "tk") as tk, patch.object(ui, "ttk") as ttk:
        tk.BooleanVar.return_value = checked
        checked.get.return_value = False
        ttk.Combobox.side_effect = [left, right]
        ui.show_flavor_conditions(Mock(), summary)
        checked.get.return_value = True
        ttk.Checkbutton.call_args.kwargs["command"]()
    values = right.configure.call_args.kwargs["values"]
    return {int(re.search(r"기록 (\d+)$", s)[1]) for s in values}


def coverage(book, product, review, term):
    """Summarize only linked notes on the specified release, including absent feedback."""
    assert term in review.descriptors and review.edition
    scope, responses = {}, defaultdict(list)
    for ident, _, _, _, edition, _, key, flavor, perceived, preference, _ in book.discovery_history():
        if ident not in scope:
            if key != product.key:
                scope[ident] = "다른 제품" if key else "연결 미확인"
            else:
                scope[ident] = review_edition_relation(product, edition, review.edition)
        if flavor and label_key(flavor) == label_key(term):
            responses[ident].append(Observation(flavor, perceived, preference))
    cells = {ident: FlavorResponse.from_observations(items) for ident, items in responses.items()}
    matched = {ident: cells.get(ident, FlavorResponse(MISSING, MISSING))
               for ident, relation in scope.items() if relation == "표기 동일"}
    return scope, cells, matched


def compare_pandas(scope, cells, expected):
    import pandas as pd

    notes = pd.DataFrame([(i, s) for i, s in scope.items() if s in EDITIONS], columns=["id", "scope"])
    answers = pd.DataFrame([(i, r.perceived) for i, r in cells.items()], columns=["id", "answer"])
    joined = notes.merge(answers, on="id")
    complete = notes.merge(answers, on="id", how="left", validate="one_to_one")
    complete["answer"] = pd.Categorical(complete["answer"].fillna(MISSING), categories=STATES)
    table = pd.crosstab(complete["scope"], complete["answer"], dropna=False)
    assert table.loc["표기 동일"].to_dict() == dict(expected)
    assert table.at["표기 다름", YES] == 0 and table.at["표기 미확인", NO] == 1
    assert len(notes) == table.to_numpy().sum()
    for choice in (joined, complete):
        assert choice.id.is_unique
    duplicate = pd.concat([answers, answers.iloc[:1]], ignore_index=True)
    try:
        notes.merge(duplicate, on="id", how="left", validate="one_to_one")
    except pd.errors.MergeError:
        pass
    else:
        raise AssertionError("duplicate response not detected")
    print(f"pandas {pd.__version__} · 제품 연결 {len(notes)}건 · 기본 결합 {len(joined)}건 · 왼쪽 결합 {len(complete)}건")
    print(table.to_string())


def check(folder, use_pandas):
    path = folder / "demo.sqlite3"
    ids = fixture(Notebook(path))
    book = Notebook(path)
    before = path.read_bytes()
    summary = next(r for r in book.flavor_summary() if r.descriptor == TERM)
    same_name = current_filter(summary)
    assert same_name == {ids[x] for x in ("다른 배치", "배치 미상", "다른 제품", "제품 연결 전")}
    scope, cells, matched = coverage(book, MALT, REVIEW, TERM)
    assert Counter(scope.values()) == {"표기 동일": 7, "표기 다름": 1, "표기 미확인": 1,
                                       "다른 제품": 1, "연결 미확인": 1}
    expected = Counter({YES: 2, NO: 1, UNSURE: 1, EMPTY: 1, MIXED: 1, MISSING: 1})
    assert Counter(r.perceived for r in matched.values()) == expected
    assert {i for i, r in matched.items() if r.perceived == NO} == {ids["물 한 방울"]}
    liked = Counter(r.preference for r in matched.values() if r.perceived == YES)
    assert liked == {"좋았음": 1, "아쉬웠음": 1}
    notes = dict(book.search())
    for ident, answer in matched.items():
        obs = [o for _, o in book.observations(ident)]
        public = comparison_sections(notes[ident], obs, MALT)[2]
        assert f"{TERM}  ｜  내 감지 {answer.perceived}" in "\n".join(public).splitlines()
    assert path.read_bytes() == before
    if use_pandas:
        compare_pandas(scope, cells, expected)
    print("이름 필터의 못 느꼈음", [name for name, i in ids.items() if i in same_name])
    print("제품·배치 일치", len(matched), "건", dict(expected), "· 느꼈을 때 선호", dict(liked))
    print("일치하는 못 느꼈음", [notes[i].conditions for i, r in matched.items() if r.perceived == NO])
    # Removing just the link must move the missing row out of the matched set.
    owner = next(item.id for item in book.interests() if item.product_key == MALT.key)
    book.unlink_interest_tasting(owner, ids["배만 평가"])
    after = coverage(book, MALT, REVIEW, TERM)[2]
    assert set(after) == set(matched) - {ids["배만 평가"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pandas", action="store_true")
    with TemporaryDirectory() as tmp:
        check(Path(tmp), parser.parse_args().pandas)
