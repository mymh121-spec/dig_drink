"""출처만 보관한 시음과 직접 평가한 시음의 추천 근거를 대조한다.

python -m experiments.feedback_context
별도 환경에 hypothesis==6.131.9를 설치한 경우 --hypothesis로 반례도 탐색한다.
"""
import argparse
from dataclasses import replace
from itertools import combinations_with_replacement, product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from catalog import load_catalog, match_preferences
from discovery import Tasting, discover, history
from notebook import (PERCEPTION, PREFERENCE, FlavorResponse, FlavorSummary, Note,
                      Notebook, Observation, TastingEvidence)
from producer import TastingChoices, recipe_sketch, resolve_brief
from public_review_ui import comparison_sections
from test_drink_conversation import DrinkConversationTests


CATALOG = load_catalog()
WINE = next(p for p in CATALOG if p.catalog_id == "saracco-moscato-dasti")
TARGET = next(p for p in CATALOG if p.catalog_id == "appleton-estate-signature")
REVIEW = next(r for r in WINE.reviews if r.edition == "빈티지 2022")
TERM = "복숭아"
NOTE = Note("2026-07-22", WINE.korean_name, "같은 잔을 다시 확인했다.", REVIEW.edition, "잔에 따른 직후")
PUBLIC = Observation(TERM, source_text=REVIEW.summary, source_url=REVIEW.url)
PRODUCER = WINE.reference_observation(TERM)
ANSWERS = tuple(product(PERCEPTION, PREFERENCE))


def reference_only(obs):
    return bool(obs.source_url and obs.source_text and obs.perceived == obs.preference == "미평가")


def for_discovery(record, observations):
    # 출처만 있는 행은 비교 화면에 보존한다. 아무 출처 없이 직접 남긴 미평가는 건드리지 않는다.
    feedback = [(o.descriptor, o.perceived, o.preference) for o in observations if not reference_only(o)]
    return replace(record, feedback=feedback)


def input_for(book, *, held=()):
    by_note = {}
    for summary in book.flavor_summary():
        for tasting in summary.tastings:
            by_note.setdefault(tasting.note_id, []).extend(tasting.observations)
    result = []
    for row in history(book):
        kept = by_note.get(row.note_id, ())
        projected = for_discovery(row, kept)
        # 사용자가 특정 표현의 본문 해석을 보류한 가상 조건. 원래 응답 자체는 바꾸지 않는다.
        for term in {item.descriptor for item in kept if (row.note_id, item.descriptor) in held}:
            if not any(key == term for key, _, _ in projected.feedback):
                projected.feedback.append((term, "미평가", "미평가"))
        result.append(projected)
    return result


def recommended(records):
    return bool(discover([TARGET], records))


def save_sources(path, opposing):
    book = Notebook(path)
    interest, _ = book.save_interest(WINE)
    ident = book.save(replace(NOTE, body="복숭아 향이 좋았다."), interest_id=interest)
    if opposing:
        ident = book.save(replace(NOTE, body="복숭아 향은 싫었다.", conditions="30분 후"), interest_id=interest)
    before = recommended(history(book))
    assert before == (not opposing)
    linked = book.save_observation(ident, PUBLIC)
    book.save_observation(ident, PRODUCER)
    book = Notebook(path)
    record, = history(book, note_id=ident)
    personal, _, public = comparison_sections(record.note, [o for _, o in book.observations(ident)], WINE)
    assert record.note.body in personal and REVIEW.url in public and PRODUCER.source_url in public
    after = recommended(history(book))
    projected = recommended(input_for(book))
    assert projected == before
    print("좋고 싫은 기록 각 한 건" if opposing else "좋은 기록 한 건",
          "· 출처 추가 전/후/출처 분리", before, after, projected)
    # 개인 응답을 입력한 경우에는 그 응답이 원문보다 우선한다.
    book.save_observation(ident, replace(PUBLIC, perceived="느꼈음", preference="중립"), linked)
    assert recommended(input_for(book)) == opposing
    book.save_observation(ident, replace(PUBLIC, perceived="느꼈음", preference="아쉬웠음"), linked)
    assert not recommended(input_for(book))


def clearing_an_answer(path):
    book = Notebook(path)
    ident = book.save(replace(NOTE, body="복숭아 향이 좋았다."))
    item = book.save_observation(ident, PUBLIC)
    original = book.observations(ident)
    assert recommended(input_for(book))
    book.save_observation(ident, replace(PUBLIC, perceived="느꼈음", preference="아쉬웠음"), item)
    assert not recommended(input_for(book))
    book.save_observation(ident, PUBLIC, item)
    reopened = Notebook(path)
    # 현재 저장값만으로는 처음부터 미평가였는지 직접 응답을 취소했는지 알 수 없다.
    assert reopened.observations(ident) == original
    assert recommended(input_for(reopened))
    assert not recommended(input_for(reopened, held={(ident, TERM)}))
    print("응답 취소 · 최초 출처 저장과 값 동일 · 별도의 본문 해석 보류 상태가 있을 때만 재추천 차단")


def routes(answers):
    # 한 시음에서 같은 말에 여러 번 응답한 경우만 다룬다. 본문에 별도 선호는 없다.
    items = tuple(replace(PUBLIC, perceived=s, preference=p) for s, p in answers)
    evidence = TastingEvidence(1, NOTE, items)
    response = FlavorResponse.from_observations(items)
    summary = FlavorSummary(TERM, (evidence,), {response.perceived: 1}, {response.preference: 1})
    record = Tasting(NOTE, "가상", WINE.key, [(TERM, s, p) for s, p in answers], note_id=1)
    matches = match_preferences([TARGET], [summary])
    liked = bool(matches and matches[0].label == "좋았던 표현 일치")
    found = recommended([record])
    # 개인 선호는 그대로 두고 감지가 불확실한 행은 추천 전에 확인 대상으로 표시한다.
    confirm = liked and response.perceived in {"못 느꼈음", "잘 모르겠음", "응답 혼재"}
    return liked, found, confirm


def compare_routes(path):
    book = Notebook(path)
    interest, _ = book.save_interest(WINE)
    note_id = book.save(NOTE, interest_id=interest)
    ids = [None, None]
    ui = DrinkConversationTests()
    ui.setUp()
    dialog = ui.dialog
    dialog.products, dialog.notebook = [TARGET], book
    dialog.conversational, dialog.release_matches, dialog.open_at = True, {}, None
    for size in (1, 2):
        cases = list(combinations_with_replacement(ANSWERS, size))
        results = []
        for case in cases:
            for i, (sense, pref) in enumerate(case):
                item = replace((PUBLIC, PRODUCER)[i], perceived=sense, preference=pref)
                ids[i] = book.save_observation(note_id, item, ids[i])
            liked, found, confirm = routes(case)
            dialog.submit_request("내 취향에 맞는 술 추천해줘")
            assert (TARGET in dialog.matches) == liked, case
            dialog.submit_request("아직 안 마신 술 추천해줘")
            assert (TARGET in dialog.matches) == found, case
            results.append((liked, found, confirm))
        assert all((liked and not confirm) == found for liked, found, confirm in results)
        conflicts = sum(liked != found for liked, found, _ in results)
        print(f"한 시음에 응답 {size}건 · 취향 검색과 미시음 추천 간 긍정 판정 차이 {conflicts}/{len(cases)}")
    assert routes([("미평가", "좋았음")]) == (True, True, False)
    assert routes([("못 느꼈음", "좋았음")]) == (True, False, True)
    assert routes([("느꼈음", "좋았음"), ("느꼈음", "아쉬웠음")]) == (False, False, False)


def contrast(path):
    book = Notebook(path)
    interest, _ = book.save_interest(WINE)
    sessions = (("잔에 따른 직후", "좋았음"), ("10분 후", "좋았음"), ("30분 후", "아쉬웠음"))
    for condition, preference in sessions:
        ident = book.save(replace(NOTE, conditions=condition), interest_id=interest)
        book.save_observation(ident, replace(PUBLIC, perceived="느꼈음", preference=preference))
    match, = match_preferences([TARGET], book.flavor_summary())
    suggestion, = discover([TARGET], history(book))
    assert match.label == "응답 함께 확인"
    try:
        resolve_brief(CATALOG, f"내 기록에서 {NOTE.drink}처럼 복숭아 향을 유지해줘", "", notebook=book)
    except TastingChoices as options:
        menu, available, goal = str(options), options.records, options.goal
    else:
        raise AssertionError("같은 날의 서로 다른 시음 세 건이 필요합니다.")
    reasons = {r.tasting.note_id: r for r in suggestion.reasons}
    assert set(reasons) == {r.note_id for r in available} and len(reasons) == 3
    for name, text in (("추천 이유", suggestion.evidence_text()), ("생산자 선택 목록", menu)):
        print(name, "· 구분 가능한 시음 조건", sum(c in text for c, _ in sessions), "/ 3")
    # 시음 조건과 응답은 로컬 근거에서만 확인한다.
    for row in available:
        reason = reasons[row.note_id]
        row = reason.tasting
        term, perceived, preference = row.feedback[0]
        assert (row.note.conditions, preference) in sessions and reason.positive == (preference == "좋았음")
        print(f"기록 {row.note_id} · {row.note.edition} · {row.note.conditions} · {term} {perceived} · {preference}")
    chosen, = [r.tasting for r in reasons.values() if r.tasting.note.conditions == "10분 후"]
    ref, target = resolve_brief(CATALOG, f"내 기록에서 기록 {chosen.note_id}번", goal, notebook=book)
    saved = book.create_recipe(ref, recipe_sketch(ref, target))
    reopened, = Notebook(path).recipe_versions(saved.recipe_id)
    assert reopened.draft.goal == goal and reopened.product_key == f"note:{chosen.note_id}"
    assert "10분 후" not in reopened.source_summary and "복숭아 · 느꼈음 · 좋았음" not in reopened.source_summary
    assert "30분 후" not in reopened.source_summary and "잔에 따른 직후" not in reopened.source_summary


def generated_checks(directory):
    with patch.dict("os.environ", HYPOTHESIS_STORAGE_DIRECTORY=str(directory)):
        from hypothesis import find, given, settings, strategies as st

        deterministic = settings(derandomize=True, database=None, deadline=None, max_examples=200)
        answers = st.lists(st.sampled_from(ANSWERS), min_size=1, max_size=6)

        def disagrees(rows):
            liked, found, _ = routes(rows)
            return liked != found

        example = find(answers, disagrees, settings=deterministic)
        assert len(example) == 1
        print("Hypothesis로 찾은 단일 응답 반례", example)

        @deterministic
        @given(answers)
        def invariants(rows):
            expected = routes(rows)
            assert routes(rows[::-1]) == routes(rows + rows[:1]) == expected
            liked, found, confirm = expected
            assert (liked and not confirm) == found
            items = [Observation(TERM, a, b) for a, b in rows]
            record = Tasting(replace(NOTE, body="복숭아 향이 좋았다."), "가상", WINE.key)
            assert for_discovery(record, items) == for_discovery(record, [PUBLIC, *items, PRODUCER])

        invariants()
        print("응답 순서·중복·출처 추가 검사 통과")


def run(use_hypothesis):
    with TemporaryDirectory(prefix="dig_drink_feedback_") as folder:
        root = Path(folder)
        save_sources(root / "liked.db", False)
        save_sources(root / "opposed.db", True)
        clearing_an_answer(root / "cleared.db")
        compare_routes(root / "answers.db")
        contrast(root / "conditions.db")
        if use_hypothesis:
            generated_checks(root / "hypothesis")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hypothesis", action="store_true")
    run(parser.parse_args().hypothesis)
