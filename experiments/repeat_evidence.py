"""Compare tasting counts and release-level evidence on synthetic, explicitly rated notes."""

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction
from math import isclose
from statistics import median
from time import perf_counter

from catalog import Product, price_edition_key
from discovery import Tasting, discover
from notebook import Note


BASE = Product("Example", "가상 시료", "가상 생산자", "한국", "맥주", "", (),
               "https://example.invalid/product", "2026-01-01")
TARGETS = [replace(BASE, catalog_id=f"new-{term}", korean_name=f"가상 {term} 후보", flavor_tags=(term,))
           for term in ("피트", "감귤")]


def inputs(samples):
    sources = {}
    notes = []
    for i, (code, term, sign) in enumerate(samples):
        product = replace(BASE, catalog_id=code, korean_name=f"가상 {code}")
        sources[product.key] = product
        edition = "배치 1" if i % 2 else "Batch 1"
        day = (date(2025, 1, 1) + timedelta(days=i)).isoformat()
        note = Note(day, product.korean_name, "가상 메모", edition, "식전" if i % 2 else "식후")
        perceived = "느꼈음" if sign else "못 느꼈음"
        preference = {1: "좋았음", -1: "아쉬웠음", 0: "미평가"}[sign]
        notes.append(Tasting(note, "시연", product.key, [(term, perceived, preference)], note_id=i + 1))
    return sources, notes


def release_key(record, sources):
    product = sources.get(record.key)
    if product:
        edition = price_edition_key(product, record.note.edition)
        if edition and all(kind in ("batch", "cask", "vintage") for kind, _ in edition):
            return product.key, edition
    return None


def evidence(records, sources):
    for record in records:
        (term, perceived, preference), = record.feedback  # one explicit descriptor per tasting in this trial
        if perceived == "느꼈음" and preference in ("좋았음", "아쉬웠음"):
            yield release_key(record, sources), term, (1 if preference == "좋았음" else -1)


def ranking(totals):
    terms = [p.flavor_tags[0] for p in TARGETS]
    return tuple(sorted((t for t in terms if totals[t] > 0), key=totals.get, reverse=True))


def app_ranking(records):
    return tuple(s.product.flavor_tags[0] for s in discover(TARGETS, records))


def replay_omissions(records, sources):
    keys = [release_key(r, sources) for r in records]
    return {key: app_ranking([r for r, k in zip(records, keys) if k != key])
            for key in dict.fromkeys(keys) if key is not None}


def counted_omissions(records, sources):
    counts = defaultdict(Counter)
    sizes = Counter()
    total = Counter()
    keys = dict.fromkeys(release_key(r, sources) for r in records)
    for key, term, value in evidence(records, sources):
        counts[key][term] += value
        sizes[key, term] += 1
    for key, terms in counts.items():
        for term in terms:
            terms[term] = Fraction(terms[term], sizes[key, term])
            total[term] += terms[term]
    return {key: ranking(total - counts[key]) for key in keys if key is not None}


def release_scores(rows, pandas):
    groups = defaultdict(list)
    for key, term, value in rows:
        if key is not None:
            groups[key, term].append(value)
    totals = Counter()
    for (_, term), values in groups.items():
        totals[term] += Fraction(sum(values), len(values))
    if pandas is not None:
        frame = pandas.DataFrame(rows, columns=["판", "향미", "평가"]).dropna(subset=["판"])
        means = frame.groupby(["판", "향미"], sort=False)["평가"].mean()
        other = means.groupby(level="향미").sum().to_dict()
        assert other.keys() == totals.keys() and all(isclose(other[t], totals[t]) for t in totals)
    return totals


def compare(label, samples, pandas):
    sources, notes = inputs(samples)
    rows = list(evidence(notes, sources))
    scores = release_scores(rows, pandas)
    reranked = replay_omissions(notes, sources)
    assert counted_omissions(notes, sources) == reranked
    raw = Counter()
    for _, term, value in rows:
        raw[term] += value
    assert app_ranking(notes) == ranking(scores)
    print(label, "시음별", ranking(raw), "앱 순위", app_ranking(notes), "판별 평균의 합", dict(scores))
    persisted = {p.flavor_tags[0]: sum(p.flavor_tags[0] in v for v in reranked.values()) for p in TARGETS}
    print("한 판 제외 후 후보로 남은 횟수", persisted, "/", len(reranked))
    return ranking(raw), app_ranking(notes)


def check_evaluation_dates():
    samples = [(name, "감귤" if name == "A" else "피트", 1) for name in "ABACADAAA"]
    sources, notes = inputs(samples)
    keys = [release_key(note, sources) for note in notes]
    repeats = future = 0
    for i, record in enumerate(notes):
        remaining = notes[:i] + notes[i + 1:]
        repeats += keys[i] in {release_key(r, sources) for r in remaining}
        future += any(r.note.tasted_on > record.note.tasted_on for r in remaining)
    first_visits = {key: min(r.note.tasted_on for r, k in zip(notes, keys) if k == key) for key in set(keys)}
    group_future = eligible = 0
    for key, first_day in first_visits.items():
        other = [r for r, k in zip(notes, keys) if k != key]
        group_future += any(r.note.tasted_on > first_day for r in other)
        eligible += any(r.note.tasted_on < first_day for r in other)
    assert (repeats, future, group_future, eligible) == (6, 8, 4, 3)
    print(f"기록 한 건 제외 · 같은 판이 남음 {repeats}/9, 시음 뒤 기록을 사용 {future}/9")
    print(f"판 통째 제외 · 첫 시음 뒤 기록을 사용 {group_future}/4. 첫 시음 전 기록이 있는 경우 {eligible}/4")


def benchmark():
    samples = [(f"가상판-{i % 40}", ("피트", "감귤")[i % 2], -1 if i % 7 == 0 else 1) for i in range(240)]
    sources, notes = inputs(samples)
    reference = replay_omissions(notes, sources)
    for method in (replay_omissions, counted_omissions):
        times = []
        for _ in range(7):
            start = perf_counter()
            actual = method(notes, sources)
            times.append((perf_counter() - start) * 1000)
            assert actual == reference
        print(f"{method.__name__} · 40판 제외 결과 일치 · 7회 중앙값 {median(times):.2f}ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pandas", action="store_true", help="independently group ratings using pandas")
    parser.add_argument("--benchmark", action="store_true", help="compare omission ranking times")
    options = parser.parse_args()
    pandas = None
    if options.pandas:
        try:
            import pandas
        except ModuleNotFoundError as error:
            if error.name != "pandas":
                raise
            parser.error("--pandas 비교에는 별도 환경의 pandas가 필요합니다.")
        print("pandas", pandas.__version__)
    repeat = [("A", "감귤", 1)] * 6
    spread = [(name, "피트", 1) for name in "BCD"]
    order = compare("반복과 여러 제품", repeat + spread, pandas)
    assert order == (("감귤", "피트"), ("피트", "감귤"))
    inverse = [("A", "감귤", -1)] * 6 + [(name, "감귤", 1) for name in "BCD"]
    order = compare("반복 불호", inverse, pandas)
    assert order == ((), ("감귤",))
    mixed = [("A", "피트", s) for s in (1, 1, -1, 0)]
    sources, notes = inputs(mixed)
    assert release_scores(list(evidence(notes, sources)), pandas)["피트"] == Fraction(1, 3)
    # Unlinked names and unspecified editions do not establish distinct releases.
    assert release_key(replace(notes[0], key=None), sources) is None
    assert release_key(replace(notes[0], note=replace(notes[0].note, edition="")), sources) is None
    check_evaluation_dates()
    if options.benchmark:
        benchmark()


if __name__ == "__main__":
    main()
