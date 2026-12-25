"""Offline Korean tasting descriptors. No free text is returned by this module."""

import re
from collections import defaultdict
from dataclasses import dataclass, replace

from notebook import PERCEPTION, PREFERENCE, label_key, tasting_response
from product_data import sensory_text


# Aliases are input only. Only canonical labels may leave the notebook.
_ALIASES = {
    "감귤": ("시트러스", "귤껍질", "귤", "citrus"),
    "구운 빵": ("구운빵", "토스트"),
    "솔향": ("솔잎", "소나무", "솔향기", "pine"),
    "주니퍼": ("juniper",), "회향": ("펜넬", "fennel"), "생강": ("ginger",),
    "레몬 껍질": ("레몬껍질", "lemon peel"), "후추": ("흑후추", "검은 후추", "pepper", "black pepper"),
    "고추": ("청양고추", "칠리", "chili", "chilli"), "산초": (), "화자오": ("쓰촨 페퍼",),
    "꽃향": ("꽃", "플로럴", "floral"), "오렌지": ("orange",),
    "사과": ("apple",), "파인애플": ("pineapple",), "배": ("pear", "서양배"),
    "복숭아": ("peach",), "바나나": ("banana",), "체리": ("cherry",),
    "말린 과일": ("건과일", "말린과일", "dried fruit"),
    "말린 살구": ("건살구", "말린살구", "dried apricot"),
    "말린 사과": ("건사과", "말린사과", "dried apple"),
    "피트": ("피티드", "peat", "peated", "peaty"), "스모키": ("훈연", "연기", "smoky", "smoke", "스모크"),
    "바닐라": ("vanilla",), "오크": ("oak", "oak wood"), "캐러멜": ("카라멜", "caramel"),
    "초콜릿": ("초콜렛", "chocolate"), "다크초콜릿": ("다크 초콜릿", "다크초콜렛"),
    "밀크초콜릿": ("밀크 초콜릿", "밀크초콜렛"), "견과류": ("견과", "nutty"),
    "당밀": ("molasses",), "약재 향": ("약재", "약재향"),
    "쓴맛": ("쌉쌀", "쌉쌀함", "쌉싸름", "쌉싸름함", "쌉사름", "쌉사름함", "씁쓸", "bitterness", "쓴 맛"),
    "단맛": ("달콤", "달달", "달콤함", "달달함", "단 맛", "단내", "sweetness"),
    "산미": ("신맛", "새콤", "acidity"), "짠맛": ("염미",), "감칠맛": ("감칠 맛",),
    "떫은맛": ("떫은 맛", "떫음", "떫다", "떫은", "수렴감"),
    "타닌": ("탄닌", "tannin"), "탄산감": ("탄산",),
    "알코올 자극": ("알콜감", "알코올감", "알콜 자극", "알코올자극", "알콜자극", "알코올의 자극",
                "알코올성 자극", "알콜성 자극", "alcohol burn"),
    "향신료 자극": ("향신료의 자극", "향신료자극", "spice burn"),
    "향신료": ("스파이시", "스파이시한", "spicy", "spice"),
    "매운 향": ("매운향", "매운 냄새", "매콤한 향", "매콤한향"),
    "알코올 향": ("알코올향", "알콜 향", "알콜향", "알코올 냄새", "알콜 냄새"),
    "매운맛": ("매운 맛", "매움", "맵다", "맵네", "맵네요", "맵고", "맵게", "맵지만", "맵더라",
            "맵지", "맵지는", "맵진", "맵기도", "맵고", "매워", "매워요", "매워서", "매웠다", "매웠음",
            "매웠어요", "매웠고", "매웠는데", "매운데", "맵습니다", "매운 편", "매운 느낌", "매콤", "매콤한", "매콤함"),
    "화끈거림": ("화끈", "화끈함", "화끈한", "화끈하다", "화끈했다", "열감", "작열감"),
    "따끔거림": ("따끔", "따끔함", "따끔한", "따갑다", "따가웠다", "따가움", "따끔따끔",
             "따갑지", "따갑진", "따가워", "따가워요", "따가웠어요", "따가웠고", "따갑고"),
    "칼칼함": ("칼칼", "칼칼한", "칼칼하다", "칼칼해", "칼칼해요", "칼칼한데", "칼칼했다", "칼칼했어요",
            "칼칼하지", "칼칼하진", "칼칼하고"),
    "얼얼함": ("얼얼", "얼얼한", "얼얼하다", "얼얼했다", "얼얼해요"),
    "바디": ("바디감", "텍스처", "텍스쳐", "텍스춰", "질감", "무게감", "body"),
    "여운": ("피니시", "피니쉬", "뒷맛", "끝맛", "finish"),
    "농향형": ("농향형의 향", "농향", "strong aroma"),
    "장향형": ("장향", "sauce aroma"), "청향형": ("청향", "light aroma"),
    "레몬": ("lemon",), "라임": ("lime",), "자몽": ("grapefruit",), "유자": ("yuzu",),
    "오렌지 껍질": ("오렌지껍질", "오렌지 필", "orange peel"),
    "청사과": ("풋사과", "green apple"), "청포도": ("green grape",),
    "배 껍질": ("배껍질", "pear skin"), "사과 껍질": ("사과껍질", "apple skin"),
    "망고": ("mango",), "코코넛": ("코코넛 밀크", "coconut"), "멜론": ("메론", "melon"),
    "패션프루트": ("패션후르츠", "백향과", "passion fruit"), "열대 과일": ("열대과일", "tropical fruit"),
    "리치 열매": ("lychee",), "블루베리": ("blueberry",), "블랙베리": ("blackberry",),
    "라즈베리": ("산딸기", "raspberry"), "크랜베리": ("cranberry",),
    "건포도": ("raisin", "raisins"), "건자두": ("prune",), "무화과": ("fig",),
    "꿀": ("벌꿀", "honey"), "흑설탕": ("brown sugar",), "메이플 시럽": ("메이플시럽", "maple syrup"),
    "토피": ("toffee",), "버터": ("butter",), "버터스카치": ("butterscotch",),
    "크림": ("cream",), "비스킷": ("비스켓", "biscuit"), "누룽지": ("구운 쌀",),
    "효모": ("이스트", "yeast"), "누룩": ("nuruk",), "맥아": ("malt",), "홉": ("hops", "hop"),
    "보리": ("barley",), "호밀": ("rye",), "곡물": ("grain", "cereal"), "쌀": ("rice",),
    "커피": ("coffee",), "카카오": ("코코아", "cocoa", "cacao"), "에스프레소": ("espresso",),
    "아몬드": ("almond",), "호두": ("walnut",), "헤이즐넛": ("헤이즐넛트", "hazelnut"),
    "홍차": ("black tea",), "녹차": ("green tea",), "민트": ("박하", "mint"),
    "계피": ("시나몬", "cinnamon"), "정향": ("clove",), "육두구": ("넛맥", "nutmeg"),
    "감초": ("licorice", "liquorice"), "로즈메리": ("rosemary",), "허브": ("herbal", "herbs"),
    "장미": ("rose",), "라벤더": ("lavender",), "재스민": ("자스민", "jasmine"),
    "풀": ("풀내", "잔디", "grass", "grassy"), "건초": ("hay",), "송진": ("pine resin",),
    "삼나무": ("cedar",), "젖은 나무": ("젖은나무", "wet wood"), "숯": ("charcoal",),
    "흙": ("흙내", "earthy", "soil"), "이끼": ("moss",), "가죽": ("leather",), "담배": ("tobacco",),
    "해풍": ("바닷바람", "sea breeze"), "해조류": ("해초", "seaweed"), "소금기": ("염분감", "brine"),
    "요오드": ("아이오딘", "iodine"), "소독약": ("소독약 냄새", "antiseptic"),
    "고무": ("rubber",), "비닐": ("새 비닐", "vinyl"), "유황": ("황 냄새", "sulfur", "sulphur"),
    "접착제": ("본드", "glue"), "매니큐어": ("네일 폴리시", "nail polish"),
    "금속": ("쇠맛", "금속성", "metallic"), "종이": ("종이 냄새", "cardboard"),
    "기름짐": ("오일리", "기름진", "oily"), "부드러움": ("부드럽다", "부드러운", "부드럽고", "smooth"),
    "크리미함": ("크리미", "creamy"), "점성": ("점도", "viscosity"),
    "화한 느낌": ("화한", "화함", "화하다", "화하고"), "알싸함": ("알싸", "알싸한", "알싸하다"),
    "드라이함": ("드라이", "드라이한", "드라이하다", "dry"),
    "셰리": ("쉐리", "sherry"), "버번": ("버본", "bourbon"),
}
_SPICES = ("향신료", "후추", "흑후추", "고추", "청양고추", "생강", "계피", "화자오", "산초", "정향")
_ALIASES["향신료 자극"] += tuple(spice + suffix for spice in _SPICES for suffix in (" 자극", "의 자극"))
for _stem in ("화끈", "따끔"):
    _ALIASES[_stem + "거림"] += tuple(_stem + suffix for suffix in (
        "거린다", "거려", "거려요", "거렸다", "거렸음", "거렸어요", "거렸고", "거리고", "거리는",
        "거리지", "거리는지", "거려서", "거렸는데", "거린", "거리다", "거립니다"))
for _stem, _label in (("알싸", "알싸함"), ("매콤", "매운맛"), ("얼얼", "얼얼함"),
                      ("화끈", "화끈거림"), ("따끔", "따끔거림")):
    _ALIASES[_label] += tuple(
        _stem + suffix for suffix in ("해", "해요", "했음", "했어요", "하지", "하진", "하다", "했다", "하고"))
for _term in ("유자 자몽 레몬 청포도 포도 청사과 자두 살구 망고 베리 딸기 레드커런트 카시스 "
              "건포도 건자두 대추야자 무화과 과실 과일 꿀 커피 계피 향신료 허브 나무 "
              "이끼 흙 고무 비닐 가죽 담배 견과류 맥아 몰트 홉 셰리 버번").split():
    _ALIASES.setdefault(_term, ())

_WORDS = {alias: key for key, aliases in _ALIASES.items() for alias in (key, *aliases)}
TERMS = frozenset(_ALIASES)
_TERM = re.compile(
    r"(?<!\w)(" + "|".join(map(re.escape, sorted(_WORDS, key=len, reverse=True))) + r")"
    r"(?P<stage>\s*(?:향기?|맛|냄새))?"
    r"(?=(?:에서|처럼|으로|하고|이랑|랑|까지|이나|나|함|한|하다|해서|해도|했다|했다가|한데|인(?=\s+듯)|인지|이다|일지도)?"
    r"(?:은|는|을|를|이|가|과|와|만|의|에|도|로)?(?!\w))")
_MULTIPLIER = re.compile(r"(?:^|\s)(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|몇|\d+)\s+$")
_PHASE = {"향": "향", "노즈": "향", "코": "향", "nose": "향", "n": "향",
          "맛": "맛", "입": "맛", "팔레트": "맛", "palate": "맛", "p": "맛",
          "여운": "여운", "피니시": "여운", "피니쉬": "여운", "finish": "여운", "f": "여운"}
_HEADER = re.compile(r"(?:^|[,，;|.]\s*)(?:(" + "|".join(_PHASE) + r")\s*[:：]|(향|맛)(?:은|는)\s+)")
_CLAUSE = re.compile(r"(?:(?<=지만|는데|한데|으며|했고|았고|었고|하며|좋고|짧고|길고|맵고)|"
                     r"(?<=강하고|약하고|가볍고|무겁고|했으며|했지만|하지만))\s+|\s*(?:반면|다만|그런데)\s*")
_OTHER = re.compile(r"(?:친구|동행|평론가|리뷰어|다른 사람)(?:는|은|가|이)|(?:리뷰|시음평|생산자(?:\s*설명)?)(?:에서|에는|에선|에\s*따르|은|는|:)")
_SELF = re.compile(r"(?:^|[\s,])(?:나는|난|내가|내게는|나한테는|저는|제가)(?=\s|$)")
_WISH = re.compile(r"싶|좋겠|좋았을|었으면|았으면|했으면|면 좋|예상|기대했|목표|줄여|늘려|유지해|강화해|추가해|추천해|[?？]")
_MAYBE = re.compile(r"아마|추정|인\s*듯|한\s*듯|같기도|일지도|같다|확신이?\s*없")
_ABSENT = re.compile(r"(?<!\w)(?:못|안)\s*(?:찾|느|맡|났|나(?!쁘)|난다|납니다|보이|잡히|올라오)|"
                     r"(?:느끼|느껴지|찾|맡|나|보이|감지되|올라오|잡히)(?:지|진|지는|지도)\s*(?:못|않)|"
                     r"(?<!맛)없(?:다|음|었|고|네|어|는)")
_DOUBLE_NEGATIVE = re.compile(r"(?:없|못 느끼|안 나|안 느껴지|안 맵)(?:지|진|지는)\s*않|"
                              r"(?:없|않)는\s*(?:것|건)\s*아니")
_POSITIVE = re.compile(r"좋(?:았|다|음|아|고|은|네|습니다)|마음에\s*(?:들|든)|선호한다|만족|맛있|내\s*취향")
_NEGATIVE = re.compile(r"싫|불호|별로|아쉽|아쉬|거슬|부담|불편|맛없|맛있지\s*않|좋지\s*않|안\s*좋|좋아하지\s*않")
_SECONDS = re.compile(r"(?<![\d.])(\d{1,3})\s*초(?!콜릿|콜렛|\s*(?:뒤|후|전))")
_FIVE = r"\s*(?:는|가)?\s*[:=]?\s*([0-5])\s*/\s*5(?!\d|\.\d)"
_STRENGTH = re.compile(r"강도" + _FIVE)
_LIKING = re.compile(r"선호도?" + _FIVE)
_PREFIX = re.compile(r"(?:강한|약한|은은한|희미한|묵직한|가벼운|무거운|진한|긴|짧은|옅은|뚜렷한|(?<!\w)안)\s*$")
_JOINED_NEGATION = re.compile(r"(?<!\w)안(?=맵|매워|매웠|매콤|화끈|따끔|따갑|따가|알싸|얼얼|칼칼)")
_TASTES = {"쓴맛", "단맛", "산미", "짠맛", "감칠맛"}
IRRITANTS = {"매운맛", "화끈거림", "따끔거림", "칼칼함", "얼얼함", "화한 느낌", "알싸함", "알코올 자극", "향신료 자극"}
_TEXTURES = IRRITANTS | {"타닌", "떫은맛", "바디", "탄산감", "기름짐", "부드러움", "크리미함", "점성", "드라이함"}
_ORIGIN = r"(알코올|알콜|" + "|".join(_SPICES) + r")"
_ATTRIBUTION = re.compile(
    r"(?<!\w)" + _ORIGIN + r"\s*(?:때문에|때문인지|탓인지|로 인한|에서 오는|특유의|의)\s*"
    r"(?:(?:목|혀|입안)[이가은는]?\s*)?(?=매운\s*맛|맵|매워|매웠|알싸|얼얼|따끔|따갑|따가|화끈|칼칼|열감)")
_EXPLANATION = re.compile(
    r"(?<!\w)(매운\s*맛|화끈거림|따끔거림|칼칼함|얼얼함|알싸함|열감)[은는이가]?\s+" + _ORIGIN
    + r"\s*(?:때문|탓)(?:이다|이었다|임|입니다|이야)\s*$")
_NO_IRRITATION = re.compile(
    r"(?<!\w)안\s*(?:맵|매워|매웠|매콤|화끈|따끔|따갑|따가|알싸|얼얼|칼칼)|"
    r"(?:맵|화끈거리|따끔거리|따갑|알싸하|얼얼하|매콤하|화끈하|따끔하|칼칼하)(?:지|진|지는|지도)\s*않|"
    r"(?:자극|매운\s*맛|열감|화끈거림|따끔거림|알싸함|얼얼함)(?:이|은|도)?\s*(?:전혀\s*)?없")


@dataclass(frozen=True, slots=True)
class Sensation:
    term: str
    stage: str
    perceived: str = "미평가"
    preference: str = "미평가"
    intensity: str | None = None
    intensity_5: int | None = None
    preference_5: int | None = None
    weight: str | None = None
    duration: str | None = None
    duration_seconds: int | None = None
    source: str = "메모"
    conflict: bool = False
    uncertain: bool = False

    @property
    def quality(self):
        if self.conflict or "응답 혼재" in (self.perceived, self.preference):
            return "상충"
        if self.uncertain or self.perceived == "잘 모르겠음" or (self.perceived == self.preference == "미평가"):
            return "확인 필요"
        if self.source == "직접 평가":
            return "직접 평가"
        return "혼합" if self.source == "메모+직접 평가" else "자동 추출"


def _stage(term, suffix, hint):
    if term in {"매운 향", "알코올 향"}:
        return "향"
    if term in {"알싸함", "화한 느낌", "칼칼함"} and suffix and suffix.strip() in ("향", "향기", "냄새"):
        return "향"
    if term in _TEXTURES:
        return "질감"
    if term == "여운":
        return "여운"
    if suffix:
        return "맛" if suffix.strip() == "맛" else "향"
    if hint:
        return hint
    if term in {"솔향", "꽃향", "약재 향", "농향형", "장향형", "청향형"}:
        return "향"
    return "맛" if term in _TASTES else "미구분"


def _level(text, levels):
    if re.search(r"(?:지|진|지는|지는요|지도)\s*않|아니|아님", text):
        return None
    found = [label for label, pattern in levels if re.search(pattern, text)]
    return found[0] if len(found) == 1 else None


def _read(term, stage, text):
    if _DOUBLE_NEGATIVE.search(text):
        return Sensation(term, stage, "잘 모르겠음")
    if term in IRRITANTS:
        if _MAYBE.search(text) or re.search(
                r"인지|일까|듯하다|같아요|같음|(?:자극|매운\s*맛)(?:이|은)?\s*(?:아니|아닌|아님)", text):
            return Sensation(term, stage, "잘 모르겠음")
        if _NO_IRRITATION.search(text):
            return Sensation(term, stage, "못 느꼈음")
        if re.search(r"안주|곁들인 음식|같이 먹은|먹어서|음식 때문에", text):
            return Sensation(term, stage, "잘 모르겠음")
    if re.search(r"모르겠|기억이?\s*안|불분명|확실하지", text):
        return Sensation(term, stage, "잘 모르겠음")
    if _ABSENT.search(text):
        return Sensation(term, stage, "못 느꼈음")
    positive = _POSITIVE.search(text)
    negative = _NEGATIVE.search(text)
    preference = "미평가"
    if not re.search(r"싫지|싫어하지|나쁘지|아쉽지", text):
        if negative:
            preference = "아쉬웠음"
        elif positive:
            preference = "좋았음"
        elif re.search(r"중립|무난", text):
            preference = "중립"
    intensity = _level(text, (("강함", r"강하|강했|강한|강함|강해|진하|진한|진했|진함|뚜렷|또렷|강렬|세다|셌다"),
                              ("약함", r"약하|약했|약한|약함|약해|은은|희미|미약|옅|약간|살짝"),
                              ("보통", r"보통|중간|적당")))
    body = term == "바디"
    weight = _level(text, (("가벼움", "가벼|가볍|라이트"), ("무거움", "무겁|무거|묵직|풀바디"),
                           ("중간", "중간|미디엄|보통"))) if body else None
    duration = _level(text, (("긺", r"길[다게었고이어며]|긴\s*여운|기네|오래|김\b|한참"),
                             ("짧음", r"짧|금방\s*(?:사라|끝)|빨리\s*사라")))
    timed = stage == "여운" or re.search(r"여운|지속|남[았아는]|이어|갔|가다|가고|가량|동안|초간", text)
    numbers = {"intensity_5": _STRENGTH, "preference_5": _LIKING}
    if timed:
        numbers["duration_seconds"] = _SECONDS
    readings = {field: {int(v) for v in pattern.findall(text)} for field, pattern in numbers.items()}
    return Sensation(term, stage, "느꼈음", preference, intensity=None if body else intensity,
                     uncertain=bool(_MAYBE.search(text)),
                     weight=weight, duration=duration, conflict=any(len(v) > 1 for v in readings.values()),
                     **{k: next(iter(v)) for k, v in readings.items() if len(v) == 1})


def _matches(text):
    for match in _TERM.finditer(text):
        if match[1] == "배" and _MULTIPLIER.search(text, 0, match.start()):
            continue
        yield match


def _descriptions(text, hint):
    """Share a predicate only across a list such as '감귤과 솔향이 강했다'."""
    if _WISH.search(text):
        return
    matches = []
    for match in _matches(text):
        # In '쓴맛의 여운이 길다', duration and liking describe the bitter finish.
        if matches and match[1] == "여운" and re.fullmatch(r"의\s*|\s+", text[matches[-1].end():match.start()]):
            continue
        matches.append(match)
    if not matches:
        return
    first = start = 0
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        between = text[match.end():end]
        if i + 1 < len(matches) and re.fullmatch(r"\s*(?:[와과·,，/+]|하고|이?랑|및)?\s*", between):
            continue
        prefix = _PREFIX.search(between) if i + 1 < len(matches) else None
        if prefix:
            end = match.end() + prefix.start()
        part = text[start:end]
        phase = hint
        if re.search(r"입안|입에|마실 때", part):
            phase = "맛"
        elif re.search(r"코에|향에서|맡으|(?:^|\s)향[은이]", part):
            phase = "향"
        elif re.search(r"삼킨 뒤|마신 뒤|마지막에|여운", part):
            phase = "여운"
        suffixes = {_stage(_WORDS[m[1]], m["stage"], None) for m in matches[first:i + 1]}
        suffixes.discard("미구분")
        if len(suffixes) == 1 and not phase:
            phase = next(iter(suffixes))
        for item in matches[first:i + 1]:
            term = _WORDS[item[1]]
            yield _read(term, _stage(term, item["stage"], phase), part)
        first, start = i + 1, end


def _cause_label(origin):
    # Explicit attribution describes the taster's impression, never an ingredient.
    return "알코올 자극" if origin in ("알코올", "알콜") else "향신료 자극"


def _attributed_text(line):
    # Keep the two labels adjacent so that negation covers both. Uncertainty
    # about an origin does not negate the separately reported heat.
    def expand(match):
        return _cause_label(match[1]) + (" 때문인지 " if "인지" in match[0] else " ")

    line = _ATTRIBUTION.sub(expand, line)
    return _EXPLANATION.sub(lambda m: m[1] + " " + _cause_label(m[2]), line)


def _mentions(body):
    for line in body.splitlines():
        line = _attributed_text(_JOINED_NEGATION.sub("안 ", line))
        phase = None
        for section in _HEADER.sub(lambda m: "|" + (m[1] or m[2]) + ":", label_key(line)).split("|"):
            header = _HEADER.match(section)
            if header:
                phase = _PHASE[header[1]]
                section = section[header.end():]
                if phase == "여운" and not _TERM.search(section) and re.search(r"짧|길|오래|\d\s*초|없", section):
                    section = "여운 " + section
            for sentence in re.split(r"[.。!;]+(?!\d)", section):
                part = sentence
                other = _OTHER.search(part)
                if other:
                    own = _SELF.search(part, other.end())
                    if not own:
                        continue
                    part = part[own.end():]
                # A trailing duration or opinion can refer back to the preceding term.
                chunks = []
                for clause in _CLAUSE.split(part):
                    if chunks and not _TERM.search(clause):
                        chunks[-1] += " " + clause
                    else:
                        chunks.append(clause)
                for chunk in chunks:
                    yield from _descriptions(chunk, phase)


def requested_terms(text):
    return {_WORDS[m[1]] for m in _matches(label_key(text))}


def extract_sensory(body, feedback=()):
    """Preserve conflicting reports and keep a bottle score separate from flavor ratings."""
    grouped = defaultdict(list)
    for item in _mentions(sensory_text(body)):
        grouped[item.term, item.stage].append(item)
    answers = defaultdict(list)
    for descriptor, perceived, preference in feedback:
        match = _TERM.fullmatch(label_key(descriptor))
        if match and perceived in PERCEPTION and preference in PREFERENCE:
            term = _WORDS[match[1]]
            stages = [stage for key, stage in grouped if key == term]
            stage = _stage(term, match["stage"], None)
            if not match["stage"] and len(stages) == 1:
                stage = stages[0]
            key = term, stage
            answers[key].append((perceived, preference))
            grouped.setdefault(key, [])

    result = []
    for key, mentions in grouped.items():
        explicit = answers[key]
        if explicit:
            perceived = tasting_response(x[0] for x in explicit)
            preference = tasting_response(x[1] for x in explicit)
        else:
            perceived = tasting_response(m.perceived for m in mentions)
            preference = tasting_response(m.preference for m in mentions)
        source = "메모" if not explicit else "직접 평가"
        conflict = any(m.conflict for m in mentions)
        if explicit:
            conflict |= any(direct != "미평가" and inferred not in ("미평가", direct)
                            for m in mentions for direct, inferred in
                            ((perceived, m.perceived), (preference, m.preference)))
        row = Sensation(*key, perceived, preference, source=source, conflict=conflict)
        if mentions and perceived == "느꼈음":
            values = {}
            for field in ("intensity", "intensity_5", "preference_5", "weight", "duration", "duration_seconds"):
                seen = {getattr(m, field) for m in mentions if getattr(m, field) is not None}
                if len(seen) == 1:
                    values[field] = seen.pop()
                elif len(seen) > 1:
                    values["conflict"] = True
            if mentions and (not explicit or values) and any(m.uncertain for m in mentions):
                values["uncertain"] = True
            if values and explicit:
                values["source"] = "메모+직접 평가"
            row = replace(row, **values)
        result.append(row)
    return tuple(result)
