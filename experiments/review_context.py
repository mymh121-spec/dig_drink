"""Review conditional flavor mentions before using them for discovery.

python -m experiments.review_context [--html en.html] [--aho]
The optional HTML is the same public English article as experiments.review_origins.
No article body, journal path or personal feedback is exported.
"""
import argparse
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import re
from statistics import median
from tempfile import TemporaryDirectory
from timeit import repeat

from discovery import history
from experiments.edition_evidence import BOUNDS, MALT, offer, review_draft, suggestions, tasting
from experiments.review_origins import whisky_article
from notebook import Notebook


URL = "https://www.kilchomania.com/en/comparison-tasting-comraich-batch-no-1-4/"
PHASES = ("향", "맛", "여운")
WORDS = {
    "P": ("peat smoke",), "D": ("dried fruit", "dried fruits"),
    "H": ("honey",), "V": ("vanilla",), "C": ("citrus",),
    "A": ("apple", "apples"), "R": ("pear", "pears"), "S": ("strawberry", "strawberries"),
}
LABELS = dict(zip(WORDS, ("피트 연기", "건과일", "꿀", "바닐라", "감귤", "사과", "배", "딸기")))
LEXICON = {word: symbol for symbol, forms in WORDS.items() for word in forms}
PATTERN = re.compile(r"\b(?:" + "|".join(map(re.escape, LEXICON)) + r")\b")

# Manually reviewed *mentions*, not a tasting score. Each tuple is nose, taste, finish.
# ~ particularly noticeable with water, - absent, < comparison with an earlier batch.
# A plain token does not establish dilution or strength. Do not count synonyms as new tasters.
ANNOTATED = {
    (1, "HPN"):    ("P D ~V ~H ~C", "", ""),
    (1, "Archer"): ("P V H", "", ""),
    (2, "HPN"):    ("P C A R V H", "R A V H", "C"),
    (2, "Archer"): ("-D A R V H", "A S", "S"),
    (3, "HPN"):    ("S P", "S", ""),
    (3, "Archer"): ("", "S", "P"),
    (4, "HPN"):    ("P C V", "<A <R P", "P"),
    (4, "Archer"): ("A R H V", "H V P", "P"),
}

# Original test sentences, including cases outside the cue patterns in the article.
EXAMPLES = (
    ("Peat smoke fades. With water, honey and citrus appear.", "P ~H ~C"),
    ("No dried fruit. Clear vanilla.", "-D V"),
    ("Apple and pear are replaced by honey.", "<A <R H"),
    ("The earlier batch comes to mind: apple, pear.", "A R"),
    ("Pineapple, applesauce and strawberries.", "S"),
    ("Strawberry. Strawberry! Strawberry.", "S"),
    ("With water, honey. With no water, citrus.", "~H C"),
    ("Rather than apple, I get honey.", "-A H"),
    ("Honey only after dilution.", "~H"),
    ("No vanilla or dried fruit.", "-V -D"),
    ("Not a trace of pear, but plenty of vanilla.", "-R V"),
    ("Vanilla? I cannot tell.", "?V"),
)


def phases(path):
    language, links, blocks = whisky_article(path)
    if language != "en" or links.get("en") != URL or set(blocks) != set(ANNOTATED):
        raise ValueError("영문 비교 기사의 배치와 시음자 구성을 다시 확인하세요.")
    for key, expected in ANNOTATED.items():
        # Stop at the finish score. The following overall assessment is a separate section.
        match = re.match(r"Nose:\s*(.+?)\s+\d\d Taste:\s*(.+?)\s+\d\d Finish:\s*(.+?)\s+\d\d\b",
                         blocks[key])
        if not match:
            raise ValueError(f"{key}의 향·맛·여운 구성을 다시 확인하세요.")
        for phase, paragraph, truth in zip(PHASES, match.groups(), expected):
            yield (*key, phase), paragraph.lower(), set(truth.split())


def regex_terms(text):
    for match in PATTERN.finditer(text):
        yield match.start(), match.end(), LEXICON[match[0]]


def aho_terms():
    import ahocorasick

    index = ahocorasick.Automaton()
    for word, code in LEXICON.items():
        index.add_word(word, (len(word), code))
    index.make_automaton()

    def scan(text):
        for last, (length, code) in index.iter(text):
            end = last + 1
            start = end - length
            if start and (text[start - 1].isalnum() or text[start - 1] == "_"):
                continue
            if end < len(text) and (text[end].isalnum() or text[end] == "_"):
                continue
            yield start, end, code

    return scan


def classify(text, scan=regex_terms):
    result = set()
    for sentence in re.split(r"[.!?;]", text):
        for start, end, code in scan(sentence):
            before, after = sentence[:start], sentence[end:]
            if "replaced by" in after:
                prefix = "<"
            elif "completely missing" in after or re.search(r"\bno\s*$", before):
                prefix = "-"
            elif "with water" in before:
                prefix = "~"
            else:
                prefix = ""
            result.add(prefix + code)
    return result


def measure(rows, aho):
    def scans(text):
        return {code for _, _, code in regex_terms(text)}

    def naive(text):
        return {code for word, code in LEXICON.items() if word in text}

    for name, fn in (("부분 문자열", naive), ("단어 일치", scans), ("문맥 규칙", classify)):
        errors = [key for key, text, truth in rows if fn(text) != truth]
        print(name, f"{len(rows)-len(errors)}/{len(rows)}", "불일치", errors)
    if aho:
        finder = aho_terms()
        for _, text, _ in rows:
            assert list(regex_terms(text)) == list(finder(text))
            assert classify(text, finder) == classify(text)
        # Measure only the indexing step on the same prepared strings, excluding setup and I/O.
        for name, scan in (("re", regex_terms), ("pyahocorasick", finder)):
            elapsed = repeat(lambda: [tuple(scan(text)) for _, text, _ in rows], repeat=7, number=100)
            print(name, len(rows) * 100, "문단의 단어 위치 검색 중앙값(ms)", round(median(elapsed) * 1000, 2))


# Separate samples from Whiskyfun. JSON keys are cask numbers *only within this fixture*.
# Input values run from "Nose:" through the end of "Finish:" before "Comments:".
# Each answer lists phase (N nose, M mouth, F finish), then "w" if water is stated,
# then the descriptor code. "n" requires an explicit "neat" heading.
SAMPLES = {
    # https://www.whiskyfun.com/2024/Kilograms-of-Kilchoman.html
    "771": "MnA", "411": "MnC", "754": "NV NA FR",
    # https://www.whiskyfun.com/2025/Our-remote-Feis-Ile-2025-today-at-Kilchoman.html
    "623": "NH", "KWM": "NV NwV", "123": "NC MnC",
    # https://www.whiskyfun.com/2023/Crazy-single-cask-Kilchoman-adlib.html
    "197": "NC NA NV MnV", "268": "NR NwA FH", "17": "FA",
}
MARKERS = re.compile(r"\b(nose|mouth(?: \(neat\))?|finish|with water|comments):")


def sections(passage, carry):
    phase = state = ""
    for piece in MARKERS.split(passage.lower()):
        if piece in ("nose", "mouth", "mouth (neat)", "finish"):
            phase, state = piece[0].upper(), "n" if "(neat)" in piece else ""
        elif piece == "with water":
            state = "w"
        elif piece == "comments":
            break
        elif phase:
            for i, sentence in enumerate(re.split(r"[.!?;]", piece.strip())):
                mode = "" if state == "w" and not carry and i else state
                for _, _, code in regex_terms(sentence):
                    yield phase + mode + code


def verify_sections(samples):
    if samples.keys() != SAMPLES.keys():
        raise ValueError("Whiskyfun 표본 9건의 키를 확인하세요.")
    for carry in (False, True):
        correct = total = 0
        for key, answer in SAMPLES.items():
            tokens = tuple(sections(samples[key], carry))
            expected = tuple(answer.split())
            if [t[0] + t[-1] for t in tokens] != [t[0] + t[-1] for t in expected]:
                raise ValueError(f"{key}의 향미·순서 또는 시음 단계를 다시 확인하세요.")
            correct += sum(x == y for x, y in zip(tokens, expected))
            total += len(expected)
        print("물 첨가 범위", "다음 표제 전까지" if carry else "첫 문장만", f"{correct}/{total}")


def select(annotations, batch, author, phase, allow_water):
    """Use only manually confirmed labels, and never infer 'neat' from a missing qualifier."""
    chosen = annotations[batch, author, phase]
    return {LABELS[code] for code in LABELS if code in chosen or (allow_water and "~" + code in chosen)}


def handoff(annotations):
    assert "사과" not in select(annotations, 4, "HPN", "맛", True)
    assert "사과" in select(annotations, 4, "Archer", "향", False)
    assert "건과일" not in select(annotations, 2, "Archer", "향", True)
    assert "꿀" in select(annotations, 1, "Archer", "향", False)
    original = next(r for r in MALT.reviews if r.edition == "Comraich Batch 1")
    assert original.reviewer.startswith("HPN") and original.url == URL
    condition = "향 · 물을 더했을 때 꿀 향이 특히 도드라졌다는 평"
    with TemporaryDirectory() as tmp:
        book = Notebook(Path(tmp) / "sample.sqlite3")
        tasting(book, "꿀")
        book.save_bottle_price(MALT, offer("배치 1", 45000))
        priced, = book.catalog_with_prices([MALT], BOUNDS)
        records = history(book)
        assert not list(suggestions(priced, records))
        for admit in (False, True):
            terms = select(annotations, 1, "HPN", "향", admit)
            summary = original.summary + (" " + condition if admit else "")
            review = replace(original, descriptors=tuple(sorted(terms)), summary=summary)
            scoped = replace(priced, reviews=(review,))
            matches = list(suggestions(scoped, records, supplement=False))
            assert len(matches) == int(admit)
        item = matches[0].product
        assert condition in item.recipe_source.summary and item.price.krw == 45000
        assert matches[0].reasons[0].term == "꿀"
        draft = review_draft(item, "꿀 향을 유지하고 단맛은 줄여줘")
        # Keep the reviewer's condition separate from the producer's own design goal.
        draft = replace(draft, plan=f"참고한 시음 조건 · {condition}\n{draft.plan}")
        version = book.create_recipe(item, draft)
        stored, = Notebook(book.path).recipe_versions(version.recipe_id)
        assert condition in stored.source_summary and condition in stored.draft.plan
        assert "물을" not in stored.draft.goal and stored.source_url == URL
        assert history(book) == records
        print("HPN 1번 배치 · 꿀 · 조건부 제외 0건, 허용 1건 · 저장한 시험 출처와 목표 분리 확인")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, help="local copy of the English comparison article")
    parser.add_argument("--aho", action="store_true", help="also compare pyahocorasick")
    parser.add_argument("--other-json", type=argparse.FileType("r", encoding="utf-8"),
                        help="optional JSON object of the nine Whiskyfun samples, see SAMPLES")
    args = parser.parse_args()
    reviewed = {(*key, phase): set(value.split()) for key, group in ANNOTATED.items()
                for phase, value in zip(PHASES, group)}
    totals = Counter(token[:-1] or "+" for terms in reviewed.values() for token in terms)
    print("검토 표기", dict(sorted(totals.items())))
    if args.html:
        print("원문")
        measure(list(phases(args.html)), args.aho)
    print("가상 문장")
    measure([(i, s.lower(), set(v.split())) for i, (s, v) in enumerate(EXAMPLES, 1)], args.aho)
    assert list(sections("Nose: honey. With water: smooth. Vanilla. Mouth (neat): pear. "
                         "With water: citrus. Finish: apple. Comments: honey.", True)) == [
                             "NH", "NwV", "MnR", "MwC", "FA"]
    if args.other_json:
        with args.other_json as source:
            verify_sections(json.load(source))
    handoff(reviewed)
