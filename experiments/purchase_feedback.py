"""Separate a liked flavor from price, repurchase and overall impressions.

python -m experiments.purchase_feedback [--sklearn]
Run against disposable notebooks and original Korean examples only.
"""
import argparse
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from app import App
from catalog import load_catalog
from discovery import Reason, Tasting, discover, history, signed_passages
from experiments.preference_language import make_inputs
from experiments.quote_feedback import revision
from notebook import Note, Notebook, Observation
from producer import recipe_sketch, resolve_brief
from test_drink_conversation import DrinkConversationTests


FLAVOR, PRICE, AGAIN, OVERALL = "향미", "가격", "재구매", "술 전체"
REQUEST = "아직 안 마신 술 추천해줘"
CATALOG = load_catalog()

# Hypothetical corrections from a previous session. No real tasting data.
HINTS = {
    FLAVOR: ("감귤 향이 좋았어", "솔향이 마음에 들어", "사과 맛이 싫더라", "피트가 내 취향", "솔향은 아쉽다"),
    PRICE: ("가격이 좋다", "가성비가 아쉬웠어", "가격 대비 별로다", "돈값 하네", "할인가가 좋더라"),
    AGAIN: ("재구매 의사가 있다", "다시 안 사", "재구매는 안 할래", "또 살 생각이다", "재구매 의사 3/5"),
    OVERALL: ("전체 3/5", "술은 2/5", "종합 점수 3점", "총평은 별로야", "한 병 전체가 좋았다"),
}

# One target per example. The labels here describe the subject, independently of sentiment.
CHECK = {
    FLAVOR: (
        "감귤 향이 좋았지만 비싸서 다시 사고 싶지 않다.",
        "솔향은 싫었다. 싸니까 한 번 더 사 볼 만하다.",
        "피트 향이 별로라 재구매하지 않겠다.",
        "이 가격에 이런 사과 향은 정말 좋다.",
        "구운 배 향을 좋아해서 또 샀다.",
        "감귤 향은 내 취향이다.",
        "가격과 무관하게 피트 향이 아쉬웠다.",
        "사과 맛은 좋았고 값은 비쌌다.",
    ),
    PRICE: (
        "감귤 향, 가격이 좋았다.",
        "피트 향, 가성비가 아쉬웠다.",
        "솔향이 나는 술인데 할인가가 좋았다.",
        "구운 배 향, 가격만 별로다.",
        "사과 향, 이 값이면 좋다.",
        "감귤 향, 가격 만족도 5/5",
        "피트 향, 못 사는 건 아니지만 가격이 별로다.",
        "솔향, 싸서 좋았다.",
    ),
    AGAIN: (
        "감귤 향은 무난. 재구매 의사 있음.",
        "솔향이 났다. 재구매 의사 4/5",
        "사과 향, 재구매 의사 없음.",
        "구운 배 향이 났다. 재구매 의사 있다.",
        "피트 향, 다시 안 사.",
        "감귤 향, 또 살 생각 5/5",
        "솔향, 두 번은 안 삼.",
        "피트 향, 재구매는 별로.",
    ),
    OVERALL: (
        "감귤 향. 4/5",
        "솔향\n5/5",
        "구운 배 향, 종합 2/5",
        "사과 향, 전체적으로 맛있었다.",
        "피트 향, 술 자체는 별로다.",
        "감귤 향, 총평 5/5",
        "솔향, 한 병 다 마셔 보니 좋았다.",
        "사과 향, 전반적으로 아쉬웠다.",
    ),
}


def cue(text):
    if re.search(r"(?:향미|향|맛)[이가을를은는]?\s*(?:정말|아주|너무)?\s*"
                 r"(?:좋|싫|아쉬|별로|내\s*취향|맛있|맛없)", text):
        return FLAVOR
    if re.search(r"재구매|다시\s*(?:안\s*)?사|또\s*살|두\s*번은\s*안", text):
        return AGAIN
    if re.search(r"가격|할인가|가성비|값|싸서|비싸|정가", text):
        return PRICE
    if re.search(r"전체|종합|전반|총평|술 자체|한 병 다|/5", text):
        return OVERALL
    return FLAVOR


# Separate phrasings to check how well the cue rules and earlier corrections transfer.
ADDITIONAL = {
    FLAVOR: (
        "정가여도 사과 향만큼은 참 좋았다.",
        "솔향이 은은해서 좋았는데 또 사긴 부담스럽다.",
        "가격은 떠나서 감귤 향이 좋더라.",
        "피트가 너무 싫어서 한 병 더 살 일은 없겠다.",
    ),
    PRICE: (
        "감귤 향, 3만원이면 좋은데 정가는 별로다.",
        "솔향, 행사 금액이 좋았음.",
        "사과 향, 한 잔에 만 원은 아쉬웠다.",
        "피트 향, 병당 단가가 좋네.",
    ),
    AGAIN: (
        "감귤 향, 재주문 점수 5/5",
        "피트 향, 한 번 더 먹을 생각은 별로다.",
        "사과 향, 또 한 병 사기는 싫다.",
        "솔향, 다음에도 안 사.",
    ),
    OVERALL: (
        "솔향, 총점 4.5/5",
        "피트 향, 이 술은 나한테 별로였다.",
        "사과 향, 종합적인 인상은 좋았다.",
        "구운 배 향, 종합 평가는 2/5",
    ),
}


SWAPS = ("감귤", "피트", "사과", "구운 배", "복숭아", "바닐라")
FRAMES = (
    (" 향은 좋다", FLAVOR), (" 향, 행사 금액이 좋았음", PRICE),
    (" 향, 다시 안 사", AGAIN), (" 향, 가격이 좋았다", PRICE),
    (" 향, 종합 4/5", OVERALL), (" 향, 또 살 생각 5/5", AGAIN),
    (" 향, 가성비가 아쉬웠다", PRICE), (" 향, 한 잔에 만 원은 아쉬웠다", PRICE),
)


def nearest(texts, hide=False):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import cosine_similarity

    examples = [(s, key) for key, items in HINTS.items() for s in items]
    assert not set(texts).intersection(s for s, _ in examples)
    # Use the same small dictionary on previously confirmed and newly encountered phrases.
    words = re.compile("|".join(map(re.escape, SWAPS)) + r"|솔(?=향)")

    def clean(s):
        return words.sub("", s).strip() if hide else s

    vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(2, 4))
    training = vectorizer.fit_transform(clean(s) for s, _ in examples)
    for scores in cosine_similarity(vectorizer.transform(map(clean, texts)), training):
        best = scores.max()
        hits = {label for score, (_, label) in zip(scores, examples) if score == best and score > 0}
        yield next(iter(hits)) if len(hits) == 1 else "확인"


def swaps():
    texts = [term + tail for tail, _ in FRAMES for term in SWAPS]
    for hide in (False, True):
        answers = list(nearest(texts, hide))
        groups = [answers[i:i+len(SWAPS)] for i in range(0, len(texts), len(SWAPS))]
        changed = sum(len(set(group)) > 1 for group in groups)
        accurate = sum(p == truth for group, (_, truth) in zip(groups, FRAMES) for p in group)
        if hide:
            assert changed == 0
        print("향미명 제거" if hide else "향미명 포함", f"단어 교체 후 판정 변화 {changed}/{len(groups)}",
              f"· 대상 일치 {accurate}/{len(texts)}")


def compare(sentences_by_target, sklearn):
    products, controls = make_inputs()
    emitted = []
    for expected, sentences in sentences_by_target.items():
        for sentence in sentences:
            sample = Tasting(Note("2026-11-03", "가상 시료", sentence), "시연")
            found = [r for result in discover(products, [*controls, sample])
                     for r in result.reasons if r.tasting is sample]
            assert len(found) <= 1
            if found:
                emitted.append((expected, found[0]))
    texts = [r.passage for _, r in emitted]
    total = sum(map(len, sentences_by_target.values()))
    print(f"가상 문장 {total}개 · 현재 추천에서 긍정·부정 근거가 생긴 문장 {len(emitted)}개")
    methods = {"현재 표시": [OVERALL if r.bottle_rating else FLAVOR for _, r in emitted],
               "단서 규칙": list(map(cue, texts))}
    if sklearn:
        methods["TF-IDF"] = list(nearest(texts))
        methods["TF-IDF 향미명 제거"] = list(nearest(texts, True))
    for name, predictions in methods.items():
        assert len(predictions) == len(emitted)
        errors = [(r.passage, label, pred) for (label, r), pred in zip(emitted, predictions) if label != pred]
        print(name, "대상 일치", len(emitted) - len(errors), "다른 평가를 향미로 해석",
              sum(p == FLAVOR for _, _, p in errors), "향미 평가 누락", sum(t == FLAVOR for _, t, _ in errors))
        if name != "현재 표시":
            print("오류 예", errors[:2])


def correct(db, reasons, command):
    # Only a single visible, verbatim text excerpt can be relabeled. No edits to notes or ratings.
    choices = list(dict.fromkeys((r.tasting.note_id, r.tasting.note.body, r.passage) for r in reasons))
    match = re.fullmatch(r"(?:그건|(\d+)번 근거는) (가격|재구매|술 전체|향미) 얘기였어[.!]?", command.strip())
    if not match or (match[1] is None and len(choices) != 1):
        raise ValueError("근거 번호와 평가 대상을 확인하세요.")
    index = int(match[1] or 1) - 1
    if not 0 <= index < len(choices):
        raise ValueError("근거 번호를 확인하세요.")
    ident, body, passage = choices[index]
    if ident is None or body.count(passage) != 1:
        raise ValueError("원문에서 고유한 인용을 확인하세요.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT body FROM notes WHERE id=?", (ident,)).fetchone() != (body,):
            raise ValueError("원문이 바뀌었습니다.")
        db.execute("""INSERT INTO quote_subject VALUES (?,?,?,?,?)
                   ON CONFLICT DO UPDATE SET subject=excluded.subject""",
                   (ident, revision(body), body.index(passage), passage, match[2]))


def revised(book, products):
    records = history(book)
    assert all(r.note_id is not None for r in records)
    original = {r.note_id: r for r in records}
    projected = []
    with closing(sqlite3.connect(book.path)) as db:
        for record in records:
            body = record.note.body
            rows = db.execute("""SELECT pos, passage FROM quote_subject
                WHERE note_id=? AND body_hash=? AND subject<>? ORDER BY pos DESC""",
                (record.note_id, revision(body), FLAVOR))
            for pos, passage in rows:
                assert body[pos:pos + len(passage)] == passage
                body = body[:pos] + "。" + body[pos + len(passage):]
            projected.append(replace(record, note=replace(record.note, body=body)))
    results = discover(products, projected)
    for suggestion in results:
        for i, reason in enumerate(suggestion.reasons):
            source = original[reason.tasting.note_id]
            passage = reason.passage
            if passage.startswith("향미 피드백 · "):
                passage = passage.split("\n", 1)[0] + "\n" + source.note.body
            suggestion.reasons[i] = replace(reason, tasting=source, passage=passage)
    return {result.product.catalog_id: result for result in results}


def flow(path):
    book = Notebook(path)
    book.save(Note("2026-10-01", "가상 시료", "솔향이 좋았다."))
    session = DrinkConversationTests()
    session.setUp()
    d = session.dialog
    d.products, d.notebook = CATALOG, book
    d.conversational, d.release_matches, d.open_at = True, {}, None
    d.submit_request("아직 안 마신 맥주 추천해줘")
    beer, = d.matches
    assert beer.catalog_id == "sierra-nevada-pale-ale"
    d.submit_request("이 술 관심 목록에 담아줘")
    interest, = book.interests()
    app = object.__new__(App)
    app.notebook = book
    app.can_leave, app.load_note, app.body, app.status, app.editor_title, app.refresh = (Mock() for _ in range(6))
    assert app.start_interest_tasting(interest)
    app.open_id, app.open_note = app.load_note.call_args.args
    pending = app.open_note
    app.pending_product = app.request_window = None
    note = Note("2026-11-01", pending.drink, "감귤 향은 무난. 재구매 의사 있음.")
    app.form_note = Mock(return_value=note)
    app.save()
    (ident, saved), = book.interest_tastings(interest.id)
    assert note == saved
    d.submit_request(REQUEST)
    before = {p.catalog_id: p for p in d.matches}
    indirect = {"kyro-gin", "appleton-estate-signature", "gorilla-busan-pale-ale"}
    assert set(before) == indirect | {"solsongju-13"} and beer not in d.matches
    d.submit_request("퀴뢰 진 보여줘")
    reasons = d.selected_evidence().reasons
    assert len(reasons) == 1 and reasons[0].passage == note.body
    assert d.matches[d.listing.curselection()[0]].catalog_id == "kyro-gin"
    d.submit_request("그건 재구매 얘기였어")
    print("현재 앱 정정 응답", d.reply.set.call_args.args[0][:90], "남은 후보", len(d.matches))
    with corrections(path) as db:
        correct(db, reasons, "그건 재구매 얘기였어")
    reopened = Notebook(path)
    after = revised(reopened, CATALOG)
    assert set(after) == {"solsongju-13"}
    assert reopened.interest_tastings(interest.id) == [(ident, note)] and not reopened.observations(ident)
    print("가상 시음 후", [s.korean_name for s in before.values()],
          "· 재구매로 정정 후", [s.product.korean_name for s in after.values()])
    ref, goal = resolve_brief(CATALOG, f"내 기록에서 기록 {ident}번처럼 솔향을 유지해줘", "", notebook=reopened)
    draft = recipe_sketch(ref, goal)
    item = reopened.create_recipe(ref, draft)
    version, = Notebook(path).recipe_versions(item.recipe_id)
    assert note.body not in version.source_summary and "재구매" not in version.draft.goal
    assert ref.linked_product.key == beer.key and version.draft.goal == "솔향을 유지해줘"
    reopened.save_observation(ident, Observation("감귤", "느꼈음", "좋았음"))
    restored = revised(reopened, CATALOG)
    assert set(restored) == set(before)
    assert all(restored[k].reasons[0].passage.startswith("향미 피드백") for k in indirect)
    print("직접 감귤을 좋았음으로 평가한 뒤", len(restored), "건 · 원문과 생산자 목표 유지")


def corrections(path):
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS quote_subject (
        note_id INTEGER, body_hash TEXT, pos INTEGER, passage TEXT, subject TEXT,
        PRIMARY KEY (note_id,body_hash,pos,passage))""")
    return closing(db)


def missing_candidate(path):
    # If a price objection hid a candidate, allow correction from the specific note itself.
    products, _ = make_inputs()
    book = Notebook(path)
    book.save(Note("2026-10-20", "가상 에일", "감귤 향이 좋았다."))
    note = Note("2026-11-03", "가상 시료", "솔향이 좋았다. 감귤 향, 가격은 아쉬웠다.")
    ident = book.save(note)
    with corrections(path) as db:
        record, = history(book, note_id=ident)
        quotes = [Reason(record, "", passage, sign, rating)
                  for sign, passage, rating in signed_passages(note.body)]
        assert len(quotes) == 2 and not quotes[1].positive

        def terms():
            return {s.product.flavor_tags[0] for s in revised(book, products).values()}

        assert terms() == {"솔향"}
        try:
            correct(db, quotes, "그건 가격 얘기였어")
        except ValueError as exc:
            assert "근거 번호" in str(exc)
        else:
            raise AssertionError("a correction with two possible targets must be clarified")
        correct(db, quotes, "2번 근거는 가격 얘기였어")
        assert terms() == {"솔향", "감귤"}
        correct(db, quotes, "2번 근거는 향미 얘기였어")
        assert terms() == {"솔향"}
        correct(db, quotes, "2번 근거는 가격 얘기였어")
        book.save(replace(note, body="솔향이 좋았다. 감귤 향은 싫었다."), ident)
        assert terms() == {"솔향"}
        try:
            correct(db, quotes, "2번 근거는 가격 얘기였어")
        except ValueError as exc:
            assert "원문이 바뀌었습니다" in str(exc)
        else:
            raise AssertionError("stale quote accepted")
        print("가격 불만을 정정해 감귤 후보 복구 · 다른 구절 유지 · 모호한 요청과 수정 전 근거 보류")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sklearn", action="store_true")
    args = parser.parse_args()
    compare(CHECK, args.sklearn)
    compare(ADDITIONAL, args.sklearn)
    if args.sklearn:
        swaps()
    with TemporaryDirectory() as tmp:
        flow(Path(tmp) / "trial.db")
        missing_candidate(Path(tmp) / "hidden.db")
