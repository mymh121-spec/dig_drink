"""Compare liking a flavor with liking its intensity. Temporary data, optional --kiwi."""

import argparse
import re
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from app import CatalogDialog
from catalog import load_catalog
from discovery import discover, history
from drink_request import recommend
from notebook import Note, Notebook, Observation
from producer import recipe_sketch, resolve_brief
from test_drink_conversation import DrinkConversationTests


# Candidate questions about intensity, never automatic personal ratings.
SUBJECTS = ("피트 향이", "복숭아 향이", "바닐라 향이", "단맛이")
CASES = {
    "기본": {
        "약함": ("약해서", "은은해서", "옅어서", "희미해서"),
        "강함": ("강해서", "진해서", "세서", "짙어서"),
    },
    "활용": {
        "약함": ("약하니", "옅으니", "은은하니까", "희미했기에", "약했던 게", "옅은 게"),
        "강함": ("강하니까", "진하니", "세니", "짙으니", "셌기에", "강했던 게"),
    },
    "보류": {
        None: ("안 나서", "느껴지지 않아서", "거의 없어서", "안 느껴져서", "약하지 않아서",
               "강하지 않아서", "약하다던데", "강한데도", "약해지지 않아서", "약해서가 아니라"),
    },
}
RESULT = {"좋았다": "좋았음", "아쉬웠다": "아쉬웠음"}
WEAK = {"약하", "옅", "은은하", "희미하"}
STRONG = {"강하", "진하", "세", "짙"}
PHRASE = re.compile(
    r"(?:피트 향이|복숭아 향이|바닐라 향이|단맛이) (?:너무 )?(?P<why>.+) "
    r"(?P<rating>좋았다|아쉬웠다)[.]?"
)
LOW = r"(?:(?:약|은은|희미)(?:해(?:서)?|하니(?:까)?|했기에|한 게|했던 게)|옅(?:어(?:서)?|으니(?:까)?|은 게))"
HIGH = r"(?:(?:강|진)(?:해(?:서)?|하니(?:까)?|했기에|한 게|했던 게)|짙(?:어(?:서)?|으니(?:까)?|은 게)|세(?:서|니(?:까)?))"


def question(text, analyzer=None, *, extended=False):
    match = PHRASE.fullmatch(text)
    if not match:
        return None
    why, rating = match.groups()
    if analyzer is None:
        if re.fullmatch(LOW, why):
            return "약함", RESULT[rating]
        if re.fullmatch(HIGH, why) or (extended and re.fullmatch(r"셌(?:기에|으니(?:까)?|던 게)", why)):
            return "강함", RESULT[rating]
        return None

    start, stop = match.span("why")
    span = [t for t in analyzer.tokenize(text) if start <= t.start < stop]
    if not span:
        return None
    stem = span.pop(0)
    if stem.tag == "XR" and span and span[0].tag == "XSA":
        word = stem.form + span.pop(0).form
    elif stem.tag.startswith("VA"):
        word = stem.form
    else:
        return None
    if span and span[0].tag == "EP" and span[0].form == "었":
        span.pop(0)
    cause = (len(span) == 1 and span[0].tag == "EC" and
             span[0].form in {"어", "어서", "니", "으니", "니까", "으니까", "기에"})
    nominal = (len(span) == 3 and span[0].tag == "ETM" and
               [t.form for t in span[1:]] == ["것", "이"])
    if word in WEAK | STRONG and (cause or nominal):
        return ("약함" if word in WEAK else "강함"), RESULT[rating]
    return None


def compare_questions(analyzer=None, *, extended=False):
    for group, examples in CASES.items():
        errors, total = set(), 0
        for strength, phrases in examples.items():
            for phrase in phrases:
                for subject in SUBJECTS:
                    for ending, rating in RESULT.items():
                        text = f"{subject} {phrase} {ending}."
                        expected = (strength, rating) if strength else None
                        total += 1
                        result = question(text, analyzer, extended=extended)
                        if result != expected:
                            errors.add(text)
                        if not strength:
                            assert result is None, text
        if extended:
            assert not errors, errors
        method = "Kiwi" if analyzer else ("extended regex" if extended else "regex")
        print(method, group, f"{total-len(errors)}/{total}",
              "missed", sorted({s.split("이 ", 1)[1].rsplit(" ", 1)[0] for s in errors}))


# Manually transcribed qualifiers only, checked 2026-12-12. No ranking across stages.
RANGE = "https://www.kilchomandistillery.com/our-whisky/"
PEAT = {
    "sanaig": (("제품 목록", "soft", RANGE), ("향", "rich", RANGE + "sanaig/")),
    "kilchoman-loch-gorm-2026": (
        ("향", "rich", RANGE + "loch-gorm/"), ("여운", "balanced", RANGE + "loch-gorm/")),
}


def preview_search(products, query):
    """Show possible bottles separately when the requested intensity cannot be established."""
    plain, count = re.subn(r"향이\s*(?:(?:조금만?|좀)\s*나는|은은한)", "향이 나는", query)
    result = recommend(products, plain)
    if not count:
        return [p.key for p in result.products], {}
    return [], {p.key: PEAT.get(p.catalog_id, ()) if "피트" in query else ()
                for p in result.products}


def search_cases(book, products):
    def ask(query):
        ui = DrinkConversationTests()
        ui.setUp()
        view = ui.dialog
        view.products, view.notebook = products, book
        view.conversational, view.release_matches, view.open_at = True, {}, None
        view.submit_request(query)
        return [p.key for p in view.matches]

    for term, kind in [("피트", "위스키"), ("바닐라", "위스키"), ("주니퍼", "진"), ("복숭아", "럼")]:
        plain = f"{term} 향이 나는 {kind}"
        control = ask(plain)
        assert control
        for modifier in ("조금", "좀"):
            intensity = f"{term} 향이 {modifier} 나는 {kind}"
            polite = f"{plain} {modifier} 추천해줘"
            assert ask(intensity) == ask(polite) == control
            assert recommend(products, intensity) == recommend(products, plain)
            assert preview_search(products, polite) == (control, {})
        for phrase in ("조금 나는", "좀 나는", "은은한", "조금만 나는"):
            query = f"{term} 향이 {phrase} {kind}"
            if phrase in ("은은한", "조금만 나는"):
                assert not ask(query)
            matches, review = preview_search(products, query)
            assert not matches and list(review) == control
    loch = next(p for p in products if p.catalog_id == "kilchoman-loch-gorm-2026")
    # Additional product scoped to this test; the shipped catalog is unchanged.
    sanaig = replace(loch, catalog_id="sanaig", name="Kilchoman Sanaig", korean_name="킬호만 사닉",
                     aliases=(), tags=(), flavor_tags=("피트",), url=RANGE + "sanaig/",
                     evidence="제품 목록과 상세 시음평의 피트 표현을 따로 확인한다.")
    hits, review = preview_search([loch, sanaig], "피트 향이 조금 나는 위스키")
    assert not hits and set(review) == {loch.key, sanaig.key}
    assert [item[:2] for item in review[sanaig.key]] == [("제품 목록", "soft"), ("향", "rich")]
    assert [item[:2] for item in review[loch.key]] == [("향", "rich"), ("여운", "balanced")]
    print("intensity ignored=8/8, requests with polite endings=8/8, no candidates=8/8")


def candidates(book, products):
    view = object.__new__(CatalogDialog)
    view.notebook = book
    view.find_new_drinks("아직 안 마신 술 추천해줘", products)
    return view.discoveries


def confirmed_preview(products, records, responses):
    """Simulate confirmation of one whole single-flavor note at a time, in memory only."""
    inputs, comparisons = [], {}
    for record in records:
        response = responses.get(record.note_id)
        if not response:
            inputs.append(record)
            continue
        before, strength, sentiment = response
        if (record != before or not record.note.body.startswith("피트 향이 ") or
                question(record.note.body) != (strength, sentiment)):
            raise ValueError("시음 또는 응답이 바뀌었습니다. 다시 확인해 주세요.")
        if record.feedback and record.feedback != [("피트", "느꼈음", sentiment)]:
            raise ValueError("기존 향미 피드백을 확인해 주세요.")
        comparisons[record.note_id] = (record.note.conditions, strength, sentiment)
        # Leave the record in the consumed set. Its one appraisal is about strength only.
        inputs.append(replace(record, feedback=[("피트", "느꼈음", "미평가")]))
    return {s.product.key: s for s in discover(products, inputs)}, comparisons


def replay(book, products):
    target = next(p for p in products if p.catalog_id == "kilchoman-loch-gorm-2026")
    base = Note("2026-08-01", "가상 시료", "피트 향이 좋았다.", "가상 A", "처음")
    first = book.save(base)
    assert target.key in candidates(book, products)
    again = replace(base, tasted_on="2026-08-02", conditions="식사 후")
    second = book.save(again)
    for phrase in ("약해서", "강해서"):
        book.save(replace(again, body=f"피트 향이 {phrase} 좋았다."), second)
        match = candidates(book, products)[target.key]
        assert [(f.term, f.liked, f.disliked) for f in match.flavors] == [("피트", 1, 0)]
    for phrase in ("강해서", "너무 약해서"):
        book.save(replace(again, body=f"피트 향이 {phrase} 아쉬웠다."), second)
        assert target.key in candidates(book, products)
    assert not book.compare_flavors(first, second)
    book.save_observation(first, Observation("피트", "느꼈음", "좋았음"))
    book.save_observation(second, Observation("피트", "느꼈음", "아쉬웠음"))
    assert target.key not in candidates(book, products)
    comparison, = book.compare_flavors(first, second)
    assert comparison.second.preference == "아쉬웠음"
    assert comparison.second.perceived == "느꼈음"
    original = history(book)
    weak = next(t for t in original if t.note_id == second)
    confirmed = {second: (weak, "약함", "아쉬웠음")}
    found, rows = confirmed_preview(products, original, confirmed)
    assert [r.tasting.note_id for r in found[target.key].reasons] == [first]
    assert rows == {second: ("식사 후", "약함", "아쉬웠음")}
    assert not confirmed_preview(products, [weak], confirmed)[0]
    first_record = next(r for r in original if r.note_id == first)
    for text, sense, pref, expected in [
        ("피트 향이 싫었다.", "느꼈음", "아쉬웠음", False),
        ("피트 향이 안 느껴졌다.", "못 느꼈음", "미평가", True),
    ]:
        changed = replace(weak, note=replace(weak.note, body=text), feedback=[("피트", sense, pref)])
        revised, _ = confirmed_preview(products, [changed, first_record], {})
        assert (target.key in revised) == expected
        try:
            confirmed_preview(products, [changed], confirmed)
        except ValueError:
            pass
        else:
            raise AssertionError("stale answer applied")
    assert history(Notebook(book.path)) == original
    print("peat: strength-only assessment excluded from flavor votes; explicit corrections rechecked")
    return second


def trial(ref, request):
    # Narrow test of maintenance language. Keep the raw goal in the saved draft.
    if re.search(r"유지하지|지금보다\s*약하게\s*유지", request):
        return None
    short = re.sub(r"지금처럼\s*약하게\s*두고", "유지하고", request)
    short = re.sub(r"(?:(?:지금처럼|그대로)\s*)?약(?:하게|한 채로)\s*유지", "유지", short)
    generated = recipe_sketch(ref, short)
    return replace(generated, goal=request, title=f"{ref.note.drink} 변형 · {request[:44]}")


def actions(draft):
    if draft is None:
        return None
    return tuple(re.findall(r"^• [^·]+· (\S+ (?:유지|감소|강화|확인)) ", draft.plan, re.M))


def check_plans(book, ident, products):
    hits = total = 0
    for term in ("피트", "복숭아", "바닐라", "산미"):
        for phrase, expected in [
            ("약하게 유지해줘", (f"{term} 유지",)),
            ("약한 채로 유지해줘", (f"{term} 유지",)),
            ("지금처럼 약하게 두고 단맛만 줄여줘", (f"{term} 유지", "단맛 감소")),
            ("은은하게 유지해줘", (f"{term} 유지",)),
            ("지금보다 약하게 해줘", (f"{term} 감소",)),
            ("지금보다 강하게 해줘", (f"{term} 강화",)),
            ("약하게 유지하지 말아줘", None),
            ("지금보다 약하게 유지해줘", None),
        ]:
            request = f"{term}는 {phrase}"
            ref, goal = resolve_brief(products, f"내 기록에서 기록 {ident}번처럼 {request}",
                                      "", notebook=book)
            before, after = recipe_sketch(ref, goal), trial(ref, goal)
            if expected is not None:
                total += 1
                hits += actions(before) == expected
                assert actions(before) == expected, (goal, actions(before))
            else:
                assert actions(before) == (f"{term} 확인",), (goal, actions(before))
            assert actions(after) == expected, (goal, actions(after))
            if term == "피트" and "단맛" in phrase:
                for draft in (before, after):
                    saved = book.create_recipe(ref, draft)
                    reopened, = Notebook(book.path).recipe_versions(saved.recipe_id)
                    assert reopened == saved and reopened.draft.goal == request
                    assert "식사 후" not in saved.source_summary and "너무 약해서" not in saved.source_summary
    print(f"plan directions: app={hits}/{total}, preview={total}/{total}; 8 for clarification")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kiwi", action="store_true")
    compare_questions()
    compare_questions(extended=True)
    if parser.parse_args().kiwi:
        from kiwipiepy import Kiwi
        compare_questions(Kiwi(num_workers=1))
    with TemporaryDirectory() as tmp:
        notebook = Notebook(Path(tmp) / "demo.db")
        catalog = load_catalog()
        search_cases(notebook, catalog)
        check_plans(notebook, replay(notebook, catalog), catalog)
