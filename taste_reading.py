"""Local attribution and interpretation of a tasting. No remote lookups or writes."""
import re
from collections import defaultdict
from dataclasses import dataclass, replace

from notebook import label_key, tasting_response
from sensory import extract_sensory, requested_terms


@dataclass(frozen=True, repr=False)
class Passage:
    product: str
    speaker: str
    text: str
    included: bool


_SPEAKERS = re.compile(
    r"(?<!\w)(?:(?P<other>친구|동행|지인|평론가|리뷰어|다른\s*사람|친구들)(?:는|은|가|이|의\s*평|[ ]*[:：])"
    r"|(?P<review>리뷰|(?:공개\s*)?시음평|공개\s*평가?|(?:생산자|제조사)(?:\s*설명)?)"
    r"(?:에서는?|에선|에는|에\s*따르\w*|은|는|\s*[:：])"
    r"|(?P<me>(?:나는|난|내가|내게는|나한테는|저는|제가)(?=\s|$)|(?:나|본인|내\s*평|내\s*시음평)\s*[:：]))")
_SUFFIX = r"(?:(?:에서는|에선|은|는|이|가|도)(?=[\s,]|$)|\s*[:：])"
# When two unknown names head contrasting clauses, keep their text apart even
# without a catalog hit. Do not try to guess the bottle from the flavor.
_HEAD = re.compile(r"(?:^|[.,\n]|(?:았고|었고|지만|인데|했고|강하고)\s+)\s*([가-힣]{2,12})(?:은|는)\s+")
_COMMON = frozenset("오늘 이번 지난번 처음 첫잔 한잔 이건 그건 아직 다른 향기 향미 느낌 전체 목넘김 "
                    "다음 마지막 입안 친구 동행 나는 저는 맛 향 여운 원료 재료 주종 도수 용량 색상 솔직히 "
                    "피니시 피니쉬 노즈 팔레트 리뷰 시음평 생산자".split())


class ScopeIndex:
    """Only an exact, unambiguous heading may name the current product."""
    def __init__(self, products):
        aliases = defaultdict(set)
        self.names = {}
        for p in products:
            self.names[p.key] = p.korean_name or p.name
            for name in (p.korean_name, p.name, *p.aliases):
                if name.strip():
                    aliases[label_key(name)].add(p.key)
        self.aliases = aliases
        self.catalog = self._pattern(aliases)

    @staticmethod
    def _pattern(names):
        if not names:
            return None
        ordered = sorted(names, key=lambda s: (-len(s), s))
        return re.compile(r"(?<!\w)(" + "|".join(re.escape(n) for n in ordered) + ")" + _SUFFIX, re.I)

    def identify(self, name):
        keys = self.aliases.get(label_key(name), ())
        return next(iter(keys)) if len(keys) == 1 else None

    def split(self, record):
        note = record.note
        body, name = note.body, note.drink
        main = record.key or self.identify(name)
        extra = {s.strip() for s in re.split(r"\s*(?:/|[·,]| vs\.? |와 |과 )\s*", name, flags=re.I) if s.strip()}
        extra.update(re.findall(r"(?<!\w)([A-D])(?:은|는|가|도|\s*[:：])", body))
        heads = {v for v in _HEAD.findall(body) if v not in _COMMON and not requested_terms(v)}
        if len(heads) > 1 or heads & extra:
            extra.update(heads)
        extra = {n for n in extra if n in body and not requested_terms(n) and n not in _COMMON}
        events = []
        for m in _SPEAKERS.finditer(body):
            # In '은은하게 나는 향', 나는 is a verb, not a change of speaker.
            if m["me"] == "나는" and re.match(r"\s*(?:향|맛|냄새|느낌|술)", body[m.end():]):
                continue
            events.append((m.start(), m.end(), "speaker", m["other"] or m["review"] or "본인"))
        for pattern in (self.catalog, self._pattern(extra)):
            if pattern:
                events.extend((m.start(), m.end(), "product", m[1]) for m in pattern.finditer(body))
        if not events:
            return (Passage(name, "본인", body, True),)

        product, speaker, primary = name, "본인", True
        start, parts = 0, []

        def emit(end):
            text = body[start:end].strip()
            if text and text.strip(" ,，.。;"):
                parts.append(Passage(product, speaker, text, primary and speaker == "본인"))

        for begin, end, kind, value in sorted(events, key=lambda e: (e[0], -e[1])):
            if begin < start:
                continue
            emit(begin)
            if kind == "speaker":
                speaker = value
            else:
                key = self.identify(value)
                product = self.names.get(key, value)
                primary = bool(key and key == main) or (
                    not key and label_key(value) == label_key(name)
                    and len(self.aliases.get(label_key(value), ())) < 2)
            start = end
        emit(len(body))
        return tuple(parts)


# A causal evaluation of strength is different from an appraisal of the flavor.
_LEVEL = re.compile(
    r"(?P<weak>(?:약|은은|희미)(?:해서|하니(?:까)?|했기에|한 게|했던 게)|옅(?:어서|으니(?:까)?|었기에|은 게))"
    r"|(?P<strong>(?:강|진)(?:해서|하니(?:까)?|했기에|한 게|했던 게)|짙(?:어서|으니(?:까)?|었기에|은 게)"
    r"|세(?:서|니(?:까)?)|셌(?:기에|으니(?:까)?|던 게))")
_SENTIMENT = re.compile(r"아쉬|아쉽|별로|싫|부담|불호|좋|마음에\s*들|적당|만족")
_NEGATED = re.compile(r"아니|않|못\s*느|안\s*느|좋겠|으면|[?？]|좋지는|싫지")
_TOO = re.compile(r"(?:너무|지나치게|과하게)\s*(약|강|진|옅|짙|세|셌|희미)")


def level_opinion(text):
    match = _LEVEL.search(text) or _TOO.search(text)
    if not match:
        return ""
    if _NEGATED.search(text):
        return "보류"
    rating = _SENTIMENT.search(text, match.end())
    weak = match.lastgroup == "weak" or (match.re == _TOO and match[1] in ("약", "옅", "희미"))
    if rating and re.match(r"좋|마음|적당|만족", rating[0]):
        return "약해서 좋음" if weak else "강해서 좋음"
    if rating or match.re == _TOO:
        return "너무 약함" if weak else "너무 강함"
    return ""


def level_terms(text):
    """A separate '피트가 좋았다' can coexist with '너무 약해서 아쉬웠다'."""
    if not (_LEVEL.search(text) or _TOO.search(text)):
        return {}, {}
    levels, separate = defaultdict(set), defaultdict(set)
    for sentence in re.split(r"[.!。;\n]", text):
        previous = set()
        for clause in re.split(r"(?:았고|었고|웠고|지만|했고|는데|좋고|싫고|반면)\s+|[,，]\s*", sentence):
            observed = extract_sensory(clause)
            terms = {o.term for o in observed}
            opinion = level_opinion(clause)
            if opinion:
                for term in terms or (previous if len(previous) == 1 else ()):
                    levels[term].add(opinion)
            else:
                for o in observed:
                    if o.perceived == "느꼈음" and not o.uncertain and not o.conflict:
                        separate[o.term].add(o.preference)
            previous = terms
    return ({term: next(iter(values)) if len(values) == 1 else "보류" for term, values in levels.items()},
            {term: tasting_response(values) for term, values in separate.items() if term in levels})


BOTTLE = "전체 평가"
_LEVELS = ("너무 약함", "너무 강함", "약해서 좋음", "강해서 좋음", "적당함")
_CHOICES = {
    "좋았음": ("좋아", "좋았어", "향 자체가 좋았어", "향미가 좋았어", "이 술이 좋았어", "좋음"),
    "아쉬웠음": ("싫어", "싫었어", "향 자체가 싫었어", "별로였어", "이 술이 싫었어", "불호"),
    "너무 약함": ("약했어", "너무 약했어", "더 강했으면 좋겠어", "약해서 아쉬웠어"),
    "너무 강함": ("강했어", "너무 강했어", "더 약했으면 좋겠어", "강해서 아쉬웠어"),
    "약해서 좋음": ("약해서 좋았어", "은은해서 좋았어"),
    "강해서 좋음": ("강해서 좋았어", "진해서 좋았어"),
    "적당함": ("딱 맞았어", "적당했어", "강도가 좋았어"),
    "보류": ("잘 모르겠어", "모르겠어", "보류해줘"),
    "타인": ("친구 평이야", "내 평가가 아니야", "다른 사람 평가야"),
    "초기화": ("취소", "정정 취소", "원래대로", "자동 해석"),
}


def parse_reply(text, term):
    compact = re.sub(r"[\s.!?]+", "", text).removesuffix("요")
    for answer, options in _CHOICES.items():
        if compact in (v.replace(" ", "") for v in (answer, *options)):
            if term == BOTTLE and answer in _LEVELS:
                raise ValueError("한 병 전체에 대한 평가는 ‘좋았어’, ‘별로였어’, ‘보류’ 중에서 적어 주세요.")
            return answer
    raise ValueError("답을 구분하기 어렵습니다. 아래 예처럼 적어 주세요.")


def overall_rating(text, answers):
    if BOTTLE in answers:
        return {"좋았음": True, "아쉬웠음": False}.get(answers[BOTTLE])
    scores = re.findall(r"(?<!\w)(?:전체(?:\s*평점)?|종합(?:\s*평점)?|총점|이\s*술의\s*평점)\s*[:：=]?\s*"
                        r"([0-5](?:\.\d)?)\s*/\s*5(?![\d/]|\.\d|\s*(?:가?\s*아니|[?~]))", text)
    if len(set(scores)) != 1 or float(scores[0]) > 5:
        return None
    score = float(scores[0])
    return True if score >= 4 else False if score <= 2 else None


@dataclass(frozen=True, repr=False)
class Reading:
    passages: tuple
    body: str
    levels: dict
    inferred: dict
    observations: tuple
    overall: bool | None


def interpret(record, index):
    passages = index.split(record)
    body = "\n\n".join(p.text for p in passages if p.included)
    levels, separate = level_terms(body)
    explicit = set()
    for descriptor, _, preference in record.feedback:
        if preference != "미평가":
            explicit.update(requested_terms(descriptor) or {descriptor})
    for term in explicit:
        levels.pop(term, None)
    observations, inferred = [], {}
    for item in extract_sensory(body, record.feedback):
        answer = record.decisions.get(item.term)
        if answer == "타인":
            levels.pop(item.term, None)
            continue
        if answer in _LEVELS or answer == "보류":
            levels[item.term] = answer
            separate.pop(item.term, None)
        if answer in ("좋았음", "아쉬웠음"):
            levels.pop(item.term, None)
            item = replace(item, preference=answer, source="직접 평가", preference_5=None)
        elif item.term in levels:
            opinion = separate.get(item.term, "미평가")
            item = replace(item, preference=opinion, preference_5=None)
            if opinion in ("좋았음", "아쉬웠음"):
                inferred[item.term] = opinion
        elif (item.term not in explicit and item.preference_5 is not None and item.perceived == "느꼈음"
              and not item.conflict and not item.uncertain):
            vote = "좋았음" if item.preference_5 >= 4 else "아쉬웠음" if item.preference_5 <= 2 else "중립"
            if item.preference not in ("미평가", vote) or inferred.get(item.term, vote) != vote:
                vote = "응답 혼재"
            inferred[item.term] = vote
            item = replace(item, preference=vote, conflict=vote == "응답 혼재")
        observations.append(item)
    return Reading(passages, body, levels, inferred, tuple(observations), overall_rating(body, record.decisions))
