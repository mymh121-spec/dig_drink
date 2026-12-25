"""Pure ranking over catalog terms, votes and temporary, per-query group numbers."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True, slots=True)
class FlavorCounts:
    descriptor: str
    perception: tuple[tuple[str, int], ...]
    preference: tuple[tuple[str, int], ...]

    @property
    def perceived_counts(self):
        return dict(self.perception)

    @property
    def preference_counts(self):
        return dict(self.preference)


@dataclass(frozen=True, slots=True)
class Signal:
    sample: int
    term: str
    positive: bool
    bottle_rating: bool = False
    recent: bool = False


@dataclass(frozen=True, slots=True)
class FlavorVotes:
    term: str
    liked: int
    disliked: int
    mixed: int
    preferred: bool

    def description(self):
        counts = (("좋았음", self.liked), ("아쉬웠음", self.disliked), ("한 시음에서 엇갈림", self.mixed))
        return self.term + " · " + " · ".join(f"{label} {n}회" for label, n in counts if n)


@dataclass(frozen=True, slots=True)
class Recommendation:
    """A value object. No notebook, file, product, source text or lookup callback."""
    product_key: str
    tasting_count: int
    release_count: int
    ungrouped_count: int
    flavors: tuple[FlavorVotes, ...]

    def matching_terms(self):
        return tuple(v.term for v in self.flavors if v.preferred)

    def preference_label(self):
        terms = self.matching_terms()
        return "선호와 일치 · " + ", ".join(terms) if terms else "선호가 뚜렷한 개별 향미 없음"

    def evidence_text(self):
        lines = [f"선호 계산에 쓴 시음 {self.tasting_count}회 · 확인한 출시판 {self.release_count}개 · "
                 f"판을 묶지 않은 시음 {self.ungrouped_count}회"]
        if self.tasting_count > self.release_count + self.ungrouped_count:
            lines.append("같은 제품·출시판의 재시음은 평가를 평균해 한 번 반영했습니다.")
        lines.append("순위는 출시판별 평가에 중립 사전값을 적용하고, 날짜가 분명한 최근 90일의 평가를 함께 봅니다.")
        if self.flavors:
            lines.append("향미별 시음 횟수 (전체 평점 제외)\n" + "\n".join(v.description() for v in self.flavors))
        return "\n\n".join(lines)


def _votes(signals):
    votes = defaultdict(set)
    for signal in signals:
        votes[signal.sample].add(1 if signal.positive else -1)
    return {sample: sum(signs) for sample, signs in votes.items()}


def _score(votes, groups):
    # One net vote per tasting, then one mean per identifiable release.
    releases = defaultdict(list)
    singles = []
    for sample, vote in votes.items():
        group = groups[sample]
        if group is None:
            singles.append(vote)
        else:
            releases[group].append(vote)
    total = sum(singles) + sum(Fraction(sum(v), len(v)) for v in releases.values())
    return total, len(releases), len(singles)


def estimate(votes, groups):
    """Beta(1, 1) posterior mean with fractional votes for mixed releases."""
    total, releases, singles = _score(votes, groups)
    return (1 + Fraction(total, releases + singles + 2)) / 2


def learned_preference(votes, groups, recent):
    long_term = estimate(votes, groups)
    current = {k: v for k, v in votes.items() if k in recent}
    if not current or len(current) == len(votes):
        return long_term
    return (3 * long_term + estimate(current, groups)) / 4


def rank(candidates: dict[str, frozenset[str]], signals: tuple[Signal, ...],
         groups: dict[int, int | None]) -> tuple[Recommendation, ...]:
    """Whole-bottle ratings affect rank but never imply a preference for each aroma."""
    by_flavor = defaultdict(list)
    recent = {s.sample for s in signals if s.recent}
    for signal in signals:
        if not signal.bottle_rating:
            by_flavor[signal.term].append(signal)
    flavors = {}
    for term, entries in by_flavor.items():
        votes = _votes(entries)
        counts = Counter(votes.values())
        preferred = (counts[1] > counts[-1] and _score(votes, groups)[0] > 0
                     and learned_preference(votes, groups, recent) > Fraction(1, 2))
        flavors[term] = FlavorVotes(term, counts[1], counts[-1], counts[0], preferred)

    ranked = []
    for key, tags in candidates.items():
        votes = _votes(s for s in signals if s.term in tags)
        total, releases, singles = _score(votes, groups)
        score = learned_preference(votes, groups, recent)
        if total > 0 and score > Fraction(1, 2):
            summary = tuple(v for term, v in flavors.items() if term in tags)
            ranked.append((score, Recommendation(key, len(votes), releases, singles, summary)))
    return tuple(row for _, row in sorted(ranked, key=lambda item: -item[0]))
