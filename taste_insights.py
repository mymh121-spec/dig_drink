"""Private, reproducible views over the current notebook. Never sent to the search assistant."""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import timedelta

from catalog import review_edition_relation
from discovery import _analyze, _release_group, flavor_key, recent_samples
from notebook import tasting_response
from sensory import requested_terms
from taste_profile import estimate, learned_preference
from taste_reading import ScopeIndex, interpret


@dataclass(frozen=True, repr=False)
class Trend:
    term: str
    counts: tuple
    reports: int
    votes: int
    groups: int
    long_term: float | None
    recent: float | None
    earlier: float | None
    combined: float | None
    levels: tuple
    liked_intensities: tuple
    conditions: tuple
    common: int
    absent: int
    personal_only: int


def _conditions(text):
    for label, pattern in (
        ("식사 후", r"식사\s*후|식후|밥\s*먹고"),
        ("식사 전", r"식사\s*전|공복|식전"),
        ("피곤함", r"피곤|피로|수면\s*부족"),
        ("가수", r"가수|물\s*(?:한|두|추가|섞)"),
        ("차갑게", r"냉장|차갑|얼음"),
    ):
        match = re.search(pattern, text)
        if match and not re.search(r"안\s*$", text[:match.start()]) and not re.match(
                r"(?:하지|하진|는|가)?\s*(?:않|아니|없이|없음)", text[match.end():]):
            yield label


def _review_terms(record, product):
    if product:
        for review in product.reviews:
            if review_edition_relation(product, record.note.edition, review.edition) == "표기 동일":
                for word in review.descriptors:
                    for term in requested_terms(word) or {word}:
                        yield flavor_key(term)


def _trend(term, samples, groups, recent, dated):
    counts, levels, liked, conditions = Counter(), Counter(), Counter(), defaultdict(Counter)
    votes = {}
    common = absent = personal_only = 0
    for i, items, level, conditions_here, public in samples:
        perception = tasting_response(o.perceived for o in items)
        counts[perception] += 1
        if public and flavor_key(term) in public:
            common += perception == "느꼈음"
            absent += perception == "못 느꼈음"
        elif public and perception == "느꼈음":
            personal_only += 1
        if level:
            levels[level] += 1
        if perception not in ("느꼈음", "미평가"):
            continue
        assessment = tasting_response(o.preference for o in items if "직접 평가" in o.source
                                     or (not o.uncertain and not o.conflict))
        if assessment in ("좋았음", "아쉬웠음"):
            votes[i] = 1 if assessment == "좋았음" else -1
            for condition in conditions_here:
                conditions[condition][assessment] += 1
        if assessment == "좋았음" or level in ("적당함", "약해서 좋음", "강해서 좋음"):
            strengths = {o.intensity_5 for o in items if o.intensity_5 is not None}
            if len(strengths) == 1 and perception == "느꼈음":
                liked[strengths.pop()] += 1

    def portion(period):
        selected = {i: v for i, v in votes.items() if i in period}
        return float(estimate(selected, groups)) if selected else None

    size = len({groups[i] for i in votes if groups[i] is not None}) + sum(groups[i] is None for i in votes)
    return Trend(term, tuple(counts.items()), len(samples), len(votes), size,
                 float(estimate(votes, groups)) if votes else None, portion(recent), portion(dated - recent),
                 float(learned_preference(votes, groups, recent)) if votes else None, tuple(levels.items()),
                 tuple(sorted(liked.items())), tuple((k, v["좋았음"], v["아쉬웠음"]) for k, v in conditions.items()),
                 common, absent, personal_only)


@dataclass(frozen=True)
class Trial:
    day: str
    product: str
    positive: bool
    rank: int | None
    candidate_count: int
    prior_count: int


@dataclass(frozen=True)
class Validation:
    trials: tuple
    skipped: tuple

    @property
    def metrics(self):
        liked = [t for t in self.trials if t.positive]
        shown = [t for t in self.trials if t.rank and t.rank <= 3]
        hits = sum(t.positive for t in shown)
        return {"좋았던 술 중 상위 3개에 든 비율": (hits, len(liked)),
                "상위 3개에 든 평가 제품 중 좋았던 비율": (hits, len(shown)),
                "아쉬웠던 술 중 상위 3개에 든 비율": (len(shown) - hits, len(self.trials) - len(liked)),
                "추천 후보가 있었던 비율": (sum(t.candidate_count > 0 for t in self.trials), len(self.trials))}


class TasteInsights:
    """Owned by the local dialog only. Keep rows out of the catalog and exported files."""
    def __init__(self, records, products):
        self.products = tuple(products)
        self.index = ScopeIndex(self.products)
        self.records = tuple(records)
        self.readings = tuple(interpret(r, self.index) for r in self.records)
        self.keys = tuple(r.key or self.index.identify(r.note.drink) for r in self.records)
        self.dated = {i for i, r in enumerate(self.records) if r.day}
        self.last = max((r.day for r in self.records if r.day), default=None)
        self.start = self.last - timedelta(days=min(89, self.last.toordinal() - 1)) if self.last else None
        self.trends = self._trends()

    def _trends(self):
        products = {p.key: p for p in self.products}
        samples = defaultdict(list)
        groups = {}
        for i, (record, reading) in enumerate(zip(self.records, self.readings)):
            groups[i] = _release_group(record, products)
            public = set(_review_terms(record, products.get(record.key)))
            conditions = tuple(_conditions(record.note.conditions))
            terms = defaultdict(list)
            for obs in reading.observations:
                terms[obs.term].append(obs)
            for term, items in terms.items():
                samples[term].append((i, items, reading.levels.get(term), conditions, public))
        recent = recent_samples(self.records)
        return tuple(_trend(term, entries, groups, recent, self.dated)
                     for term, entries in sorted(samples.items(), key=lambda pair: (-len(pair[1]), pair[0])))

    def evaluate(self):
        """Walk forward on first tastings only. Never train on the test day or on future notes."""
        catalog = {p.key: p for p in self.products}
        candidates, imprecise, skipped = defaultdict(list), set(), Counter()
        for i, (r, key) in enumerate(zip(self.records, self.keys)):
            if key not in catalog:
                skipped["제품 미확인"] += 1
            elif not r.day:
                imprecise.add(key)
                skipped["날짜 미확인"] += 1
            else:
                candidates[key].append(i)
        tests = defaultdict(list)
        for key, indices in candidates.items():
            first = min(self.records[i].day for i in indices)
            same_day = [i for i in indices if self.records[i].day == first]
            skipped["재시음"] += len(indices) - len(same_day)
            if key in imprecise or len(same_day) != 1:
                skipped["첫 시음 순서 미확인"] += len(same_day)
                continue
            i = same_day[0]
            if self.readings[i].overall is None:
                skipped["전체 호불호 미확인"] += 1
                continue
            tests[first].append(i)
        trials = []
        for day, indices in sorted(tests.items()):
            training = sorted(i for i in self.dated if self.records[i].day < day)
            if not training:
                skipped["과거 기록 없음"] += len(indices)
                continue
            history = [self.records[i] for i in training]
            ranked, _ = _analyze(self.products, history, self.products,
                                 readings=[self.readings[i] for i in training])
            positions = {r.product_key: n for n, r in enumerate(ranked, 1)}
            for i in indices:
                key = self.keys[i]
                trials.append(Trial(day.isoformat(), catalog[key].korean_name, self.readings[i].overall,
                                    positions.get(key), len(ranked), len(training)))
        return Validation(tuple(trials), tuple((k, n) for k, n in skipped.items() if n))


def percent(number):
    return "자료 없음" if number is None else f"{number:.0%}"


def trend_detail(row):
    counts = " · ".join(f"{key} {n}회" for key, n in row.counts)
    lines = [f"{row.term}   |   시음 {row.reports}회    {counts}",
             f"호불호 평가 {row.votes}회 · 출시판을 묶은 뒤 {row.groups}건",
             f"이전 {percent(row.earlier)}   →   최근 {percent(row.recent)}    /    전체 {percent(row.long_term)}",
             f"최근 평가를 반영한 선호 추정치   {percent(row.combined)}"]
    if row.groups < 3:
        lines.append("평가가 적습니다. 취향 변화를 판단하기에는 이릅니다.")
    if row.levels:
        lines.append("강도 평가   " + " · ".join(f"{k} {n}회" for k, n in row.levels))
    if row.liked_intensities:
        lines.append("좋게 평가한 시음의 명시 강도   " +
                     " · ".join(f"{k}/5 {n}회" for k, n in row.liked_intensities))
    if row.common or row.absent or row.personal_only:
        lines.append(f"동일 출시판의 공개 평과 대조   공통 감지 {row.common}회 · 공개 평에 있으나 미감지 {row.absent}회"
                     f" · 내 기록에서만 감지 언급 {row.personal_only}회")
    else:
        lines.append("동일 출시판의 공개 평과 대조할 감지 응답이 없습니다.")
    if row.conditions:
        lines.append("기록한 조건별 관찰   " + "  /  ".join(
            f"{k} 좋음 {yes}회·아쉬움 {no}회" for k, yes, no in row.conditions))
    return "\n".join(lines)


def validation_text(result):
    lines = [f"첫 시음 {len(result.trials)}건으로 검증 · 당시보다 앞선 날짜의 기록만 사용", ""]
    for label, (a, b) in result.metrics.items():
        lines.append(f"{label}    {a}/{b}  ({percent(a / b)})" if b else f"{label}    평가 자료 없음")
    lines += ["", "현재 카탈로그로 과거 순위를 다시 계산합니다. 가격과 검색 조건은 적용하지 않습니다.",
              "실제로 화면에 노출됐던 추천의 성공률은 아닙니다. 시음한 제품만 평가하므로 선택 편향이 있습니다.",
              "제품을 연결하거나 정확한 제품명을 쓰고 첫 시음 메모에 ‘전체 4/5’처럼 적어 주세요.",
              "4점 이상은 좋음, 2점 이하는 아쉬움입니다. ‘해석 확인’에서 전체 평가를 직접 남길 수도 있습니다."]
    if result.skipped:
        lines += ["", "제외한 기록   " + " · ".join(f"{k} {n}건" for k, n in result.skipped)]
    for row in result.trials:
        position = f"{row.rank}위" if row.rank else "후보 밖"
        lines.append(f"\n{row.day}   {row.product}   {'좋음' if row.positive else '아쉬움'}   {position}"
                     f"   ·   과거 시음 {row.prior_count}회 / 후보 {row.candidate_count}개")
    return "\n".join(lines)
