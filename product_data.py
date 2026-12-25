"""Extract bounded, attributable product facts without copying a name or a note."""

import re
from collections import defaultdict
from dataclasses import dataclass

from catalog import review_edition_relation
from notebook import label_key


def _terms(groups):
    return {alias: canonical for canonical, *other in (group.split("|") for group in groups)
            for alias in (canonical, *other)}


_CATEGORY = _terms(("맥주|beer|페일 에일|ipa|라거", "위스키|위스키류|whisky|whiskey|싱글 몰트|버번 위스키",
                    "와인|wine|포도주", "진|gin", "럼|rum", "리큐르|liqueur", "약주", "일반 증류주|증류주",
                    "소주", "막걸리", "탁주", "사케|일본주", "브랜디|꼬냑|코냑|brandy", "데킬라|테킬라|tequila",
                    "바이주|백주", "사이더|cider", "미드|mead", "메스칼|mezcal"))
_COUNTRY = _terms(("한국|대한민국|korea", "미국|usa|united states", "영국|uk|united kingdom|스코틀랜드|scotland|잉글랜드",
                   "일본|japan", "대만|taiwan", "아일랜드|ireland", "중국|china", "인도|india", "프랑스|france",
                   "독일|germany", "핀란드|finland", "자메이카|jamaica", "이탈리아|italy", "스페인|spain",
                   "캐나다|canada", "호주|australia", "칠레|chile", "쿠바|cuba", "멕시코|mexico",
                   "뉴질랜드|new zealand", "벨기에|belgium", "네덜란드|netherlands", "포르투갈|portugal"))
_MATERIAL = _terms(("맥아|몰트|malt", "페일 맥아|pale malt", "캐러멜 맥아|카라멜 맥아|caramel malt",
                    "보리|barley", "맥아 보리|보리 맥아|malted barley", "밀|wheat", "호밀|rye", "쌀|햅쌀|rice",
                    "옥수수|corn|maize", "수수", "감자", "고구마", "사탕수수|sugar cane", "당밀|molasses",
                    "포도|grapes", "사과|apple", "매실", "유자", "꿀|honey", "설탕|sugar", "아가베|agave",
                    "누룩", "효모|yeast", "홉|hops", "캐스케이드 홉|cascade hops", "시트라 홉|citra hops",
                    "블랙커런트|카시스|blackcurrant|cassis", "자작나무 잎|birch leaves", "솔잎", "송순",
                    "화자오|쓰촨 페퍼|sichuan peppercorn", "슬로 열매", "런던 드라이 진", "주니퍼|두송자",
                    "물|정제수|water", "사탕무", "대추", "찹쌀", "멥쌀", "레몬", "생강|ginger",
                    "후추|흑후추|검은 후추|black pepper|pepper", "고추|청양고추|칠리|chilli|chili",
                    "계피|시나몬|cinnamon", "정향|clove", "산초", "향신료|spices"))
_WOOD = _terms(("올로로소 셰리|올로로소 쉐리|올로로소|oloroso sherry|oloroso",
                "PX 셰리|px 셰리|px 쉐리|px|페드로 히메네스|pedro ximenez|px sherry",
                "셰리|쉐리|sherry", "버번|버본|bourbon|ex-bourbon", "포트|포트 와인|port|port wine",
                "마데이라|madeira", "소테른|sauternes", "레드 와인|red wine", "와인|wine", "럼|rum",
                "프렌치 오크|french oak", "아메리칸 오크|american oak", "버진 오크|virgin oak", "오크|oak"))
_METHOD = _terms(("단식 증류|단식증류|pot still", "연속 증류|연속증류|column still", "감압 증류|감압증류",
                  "상압 증류|상압증류", "이중 증류|2회 증류|두 번 증류|double distilled",
                  "삼중 증류|3회 증류|세 번 증류|triple distilled", "비냉각 여과|논칠필터드|non-chill filtered",
                  "저온 발효|저온발효", "상면 발효|상면발효", "하면 발효|하면발효", "침출|우려 만든",
                  "더블 매추어드|이중 숙성", "블렌딩", "드라이 호핑|드라이호핑|dry hopped"))

FIELDS = {"category": "주종", "country": "생산국", "abv_pct": "도수 (%)", "volume_ml": "용량 (mL)",
          "vintage": "빈티지", "age_months": "숙성 (개월)", "min_age_months": "최소 숙성 (개월)",
          "ingredients": "원료", "casks": "숙성 캐스크", "finish_casks": "피니시 캐스크", "processes": "제조법"}
_VOCAB = {"category": _CATEGORY, "country": _COUNTRY, "ingredients": _MATERIAL,
          "casks": _WOOD, "finish_casks": _WOOD, "processes": _METHOD}
_BOUNDS = {"abv_pct": (0, 100), "volume_ml": (1, 100000), "vintage": (1000, 2199),
           "age_months": (1, 2400), "min_age_months": (1, 2400)}
_MANY = {"ingredients", "casks", "finish_casks", "processes"}
_SOURCES = ("연결 제품", "제품명 일치", "출시판 자료", "제품 표기", "메모")
REVIEW = {"추정", "상충", "범위 오류", "확인 필요"}
_STATUS = {"카탈로그", "자동 추출", "자료 일치"} | REVIEW


def _valid(field, value):
    if field in _VOCAB:
        return type(value) is str and value in _VOCAB[field].values()
    lo, hi = _BOUNDS[field]
    return (type(value) is int or (field == "abv_pct" and type(value) is float)) and lo <= value <= hi


@dataclass(frozen=True, slots=True)
class ProductFact:
    field: str
    values: tuple
    sources: tuple[str, ...]
    status: str

    def validate(self):
        if (self.field not in FIELDS or self.status not in _STATUS or not self.sources
                or any(s not in _SOURCES for s in self.sources)
                or any(not _valid(self.field, v) for v in self.values)
                or (not self.values and self.status != "범위 오류")
                or (self.field not in _MANY and len(self.values) > 1 and self.status not in REVIEW)):
            raise ValueError("제품 정보의 항목, 값과 출처를 확인해 주세요.")

    @property
    def display(self):
        return " | ".join(map(str, self.values))


def _pattern(terms):
    return "|".join(map(re.escape, sorted(terms, key=len, reverse=True)))


_CASK = re.compile(r"(?<!\w)(" + _pattern(_WOOD) + r")\s*(?:캐스크|캐스트|배럴|버트|오크통|casks?|barrels?|butts?)")
_FINISH = re.compile(r"(?:에서|로|으로|에)?\s*(?:\d+\s*(?:개월|년)(?:간)?\s*)?(?:피니시|피니쉬|마무리|후숙|finish)")
_PROCESS = re.compile(r"(?<!\w)(" + _pattern(_METHOD) + r")(?=한|하|했|을|를|으로|이|에|\W|$)")
_INGREDIENT = re.compile(r"(?<!\w)(?:원재료명?|원료|재료|ingredients?)(?:\s*[:=]\s*|(?:는|은)?\s+)(.+)")
_MAT = re.compile(r"(?<!\w)(" + _pattern(_MATERIAL) + r")(?=과|와|을|를|로|으로|\W|$)"
                  r"(?!\s*(?:향|냄새|맛|느낌|무첨가|미사용|제외|없))")
_MADE_FROM = re.compile(r"(?<!\w)(?:" + _pattern(_MATERIAL) + r")"
                        r"(?:(?:과|와|,|·)\s*(?:" + _pattern(_MATERIAL) + r"))*"
                        r"(?:으로|로|을|를)\s*(?:만들|만든|만들었|빚|사용|넣|증류|발효)")
_OMITTED = re.compile(
    r"(?<!\w)(?:" + _pattern(_MATERIAL) + r")"
    r"(?:(?:과|와|·)\s*(?:" + _pattern(_MATERIAL) + r"))*"
    r"(?:을|를|은|는|이|가|도)?\s*(?:"
    r"(?:전혀\s*)?안\s*(?:넣|쓰|사용|첨가|들어가|들어갔|들어간)\w*|"
    r"(?:넣|쓰|사용하|첨가하|넣으|들어가)(?:지|지는|진|지도)\s*(?:않|못)\w*|"
    r"(?:빼고|없이|무첨가|미사용|제외))")
_TYPE = re.compile(r"(?<!\w)(" + _pattern(_CATEGORY) + r")(?=입니다|이다|다|를|을|로|이|의|\W|$)")
_ORIGIN = re.compile(r"(?<!\w)(" + _pattern(_COUNTRY) + r")(?=산|\W|$)")
_ABV = re.compile(r"(?:도수|알코올(?:\s*도수)?|알콜|abv|alc\.?)\s*(?:는|가|를|이|[:=])?\s*"
                  r"(-?\d{1,4}(?:\.\d+)?)(?![\d.]|\s*(?:[mc]?l|년|초|잔))")
_ABV_AFTER = re.compile(r"(?<![\d.\-])(\d{1,3}(?:\.\d+)?)\s*(?:%\s*(?:abv|alc|로\s*병입)|도(?=\s*(?:제품|위스키|증류주|소주|약주|럼|진)))")
_STRENGTH = re.compile(r"(?<![\d.\-])(-?\d{1,3}(?:\.\d+)?)\s*(?:%|도)(?![a-z]|씨|쯤|에서|로\s*마)")
_VOLUME = re.compile(r"(?<![\d.\-])(-?\d{1,6}(?:\.\d+)?)\s*(ml|cl|l|밀리리터|리터)(?![a-z])")
# A separator in '43% - 700mL' joins two fields. Only mask compatible units.
_MEASURE_RANGE = re.compile("|".join(
    rf"(?<![\d.])\d+(?:\.\d+)?\s*(?:{units})?\s*(?:[~–—-]|에서|부터)\s*"
    rf"\d+(?:\.\d+)?\s*(?:{units})(?![a-z])"
    for units in ("%|도", "ml|cl|l|밀리리터|리터", "년|개월|years?|months?|yo")
))
_POUR_BEFORE = re.compile(r"(?:시음량|시음|마신\s*양|한\s*잔|가수|따른\s*양|샘플|시료)\s*[:=]?\s*$")
_POUR_AFTER = re.compile(r"\s*(?:정도|씩|를|을)?\s*(?:마셨|마시|따라|따랐|가수|시음|한\s*잔|씩|샘플|시료)")
_VINTAGE = re.compile(r"(?:빈티지|vintage)\s*[:=]?\s*(\d{4})(?!\d)|(?<!\d)(\d{4})\s*(?:빈티지|vintage|년산)")
_AGE = re.compile(r"(?<![\d.~\-])(?:(최소|at least)\s*)?(\d{1,3})\s*(년|개월|years?|months?|yo)"
                  r"(?:간)?\s*(이상)?\s*(숙성|old|aged)?(?![a-z])")
_UNCERTAIN = re.compile(r"아마|추정|같다|같은|같음|일듯|인\s*듯|불확실|미확인|[?？]|maybe|probably")
_SKIP = re.compile(r"싶|했으면|좋겠|예정|목표|추천해|아니|아님|사용하지|않았|하지\s*않|비교하면|친구는")
_SPEC = re.compile(r"^(?:주종|원산지|생산국|제조국|알코올(?=\s*(?:도수|[:=\d]))|알콜(?=\s*(?:도수|[:=\d]))|도수|용량|숙성|제조법|공정|원재료명?|원료|재료|"
                   r"ingredients?|country|category|abv|alc|캐스크|cask|빈티지|vintage)\s*(?:[:=]|\s)")
_TASTING_MARKER = re.compile(
    r"(?:^|[,|/]\s*|(?:에\s*비해|치고는?)\s+)(?:(?:향|맛|여운|질감|nose|palate|finish)(?:\s*:|[은는]\s)"
    r"|(?=(?:입안|목이|목은|혀가|맵|매운맛|매워|매웠|화끈|알싸|따끔|따갑|칼칼|얼얼|알(?:코올|콜)\s*(?:자극|감)"
    r"|바디|탄산감|산미|텍스[처쳐]|[가-힣a-z]{1,12}(?:\s+[가-힣a-z]{1,10})?\s*(?:(?<!정)(?<!회)향기?|냄새|맛)"
    r"(?=이|은|을|도|과|만|가|는|를|와|\W|$))))")
_SPLIT = re.compile(r"[\n;。!]+|\.(?!\d)")


def sensory_text(text):
    """Do not turn a list of ingredients, a cask type or a finish into a tasting."""
    result = []
    for part in _SPLIT.split(text):
        part = label_key(part)
        if _SPEC.match(part) or _INGREDIENT.search(part):
            marker = _TASTING_MARKER.search(part)
            if marker:
                part = part[marker.start():].lstrip(",|/ ")
            elif _SPEC.match(part):
                continue
        if _CASK.search(part):
            part = _CASK.sub(" ", part)
            part = re.sub(r"(?:에서|로|으로)?\s*(?:피니[시쉬]|finish)(?:한|했\w*|함|ed|\s*$)", " ", part)
        part = _MADE_FROM.sub(" ", _INGREDIENT.sub(" ", _OMITTED.sub(" ", part)))
        if _STRENGTH.search(part) or "위스키" in part:
            part = _TYPE.sub(" ", part)
        result.append(part)
    return "\n".join(result)


def matching_release(product, edition):
    if not product or not edition:
        return None
    hits = [r for r in product.releases if any(review_edition_relation(product, edition, text) == "표기 동일"
            for text in (r.label, *r.identifiers))]
    return hits[0] if len(hits) == 1 else None


def _read_specs(text, source, add):
    public = source in _SOURCES[:3]
    label = source == "제품 표기"
    for part in _SPLIT.split(label_key(text)):
        if not public:
            part = _OMITTED.sub(" ", part)
            # Negation or uncertainty in a tasting clause does not qualify a labelled spec.
            if _SPEC.match(part):
                marker = _TASTING_MARKER.search(part)
                if marker and marker.start() and (_SKIP.search(part, marker.start())
                                                   or _UNCERTAIN.search(part, marker.start())):
                    part = part[:marker.start()]
        if not part.strip() or (not public and _SKIP.search(part)):
            continue
        uncertain = bool(_UNCERTAIN.search(part))

        def put(field, value):
            add(field, value, source, uncertain)

        if not public:
            typed = label or bool(re.search(r"주종|category", part))
            for m in _TYPE.finditer(part):
                after = part[m.end():].strip()
                if typed or _STRENGTH.match(after) or after in ("", "다", "이다", "입니다"):
                    put("category", _CATEGORY[m[1]])
            for m in _ORIGIN.finditer(part):
                after = part[m.end():]
                if (label or re.search(r"생산국|제조국|원산지|country", part[:m.start()])
                        or (after.startswith("산") and _TYPE.match(after[1:].strip()))):
                    put("country", _COUNTRY[m[1]])
            for m in _MADE_FROM.finditer(part):
                for term in _MAT.finditer(m[0]):
                    put("ingredients", _MATERIAL[term[1]])
            for m in _INGREDIENT.finditer(part):
                material_list = _TASTING_MARKER.split(m[1], maxsplit=1)[0]
                ingredients = re.split(r"(?:[,/|]|\s)\s*(?:제조법|도수|용량|숙성|피니시|공정|주종|빈티지|캐스크)\s*[:=]", material_list)[0]
                for term in _MAT.finditer(ingredients):
                    put("ingredients", _MATERIAL[term[1]])
        # '700mL에서 30mL 한 잔' describes a pour from one bottle, not a range.
        def mask_range(match):
            if "에서" in match[0] and _POUR_AFTER.match(part[match.end():]):
                return match[0]
            return " "

        measures = _MEASURE_RANGE.sub(mask_range, part)
        for pattern in (_ABV, _ABV_AFTER):
            for m in pattern.finditer(measures):
                put("abv_pct", float(m[1]))
        compact = not public and _STRENGTH.search(measures) and (
            _TYPE.search(measures) or _VOLUME.search(measures) or _STRENGTH.fullmatch(measures.strip()))
        if (label or compact) and not _ABV.search(measures):
            # Do not let ingredient percentages hide or replace the bottle's ABV.
            label_text = _INGREDIENT.sub(" ", measures)
            for m in _STRENGTH.finditer(label_text):
                context = re.split(r"[,|/]", label_text[:m.start()])[-1]
                if re.search(r"할인|맥아|함량|비율|시음\s*온도|실온|냉장", context):
                    continue
                if re.search(r"할인|함유|배합", label_text[m.end():].lstrip()[:3]):
                    continue
                put("abv_pct", float(m[1]))
        for m in _VOLUME.finditer(measures):
            if _POUR_BEFORE.search(measures[:m.start()]) or _POUR_AFTER.match(measures[m.end():]):
                continue
            if not (public or label or compact or re.search(r"용량|병입|한 병|volume|bottle|abv|도수", part)
                    or m[0] == part.strip()):
                continue
            amount = float(m[1]) * {"l": 1000, "리터": 1000, "cl": 10}.get(m[2], 1)
            put("volume_ml", int(amount) if amount.is_integer() else amount)
        for m in _VINTAGE.finditer(part):
            put("vintage", int(m[1] or m[2]))
        for m in _AGE.finditer(measures):
            if not (m[5] or m[3] == "yo" or re.search(r"(?:숙성(?:기간)?|aged|age)\s*[:=]?\s*$", measures[:m.start()])
                    or (label and m[3] == "년" and not measures[m.end():].startswith("산"))):
                continue
            months = int(m[2]) * (1 if m[3] in ("개월", "month", "months") else 12)
            put("min_age_months" if m[1] or m[4] else "age_months", months)
        for m in _CASK.finditer(part):
            before, after = part[:m.start()], part[m.end():]
            if re.match(r"\s*(?:같은|느낌|향|맛|인\s*것\s*같)", after):
                continue
            finish = _FINISH.match(after) or re.search(r"(?:피니시|피니쉬|후숙|finish)\s*[:=]\s*$", before)
            put("finish_casks" if finish else "casks", _WOOD[m[1]])
        for m in _PROCESS.finditer(part):
            put("processes", _METHOD[m[1]])


def product_facts(note, product=None, *, by_name=False, release=None):
    evidence = defaultdict(list)

    def add(field, value, source, uncertain=False):
        evidence[field].append((value, source, uncertain))

    if product:
        source = "제품명 일치" if by_name else "연결 제품"
        for field, value in (("category", product.category), ("country", product.country)):
            if label_key(value) in _VOCAB[field]:
                add(field, _VOCAB[field][label_key(value)], source)
        for ingredient in product.ingredient_tags:
            if label_key(ingredient) in _MATERIAL:
                add("ingredients", _MATERIAL[label_key(ingredient)], source)
        _read_specs(product.evidence, source, add)
        if release:
            _read_specs(release.details, "출시판 자료", add)
    # A title like 'Sloe Gin' or 'Sherry Cask Edition' is not another independent
    # source, and can misrepresent the category or the primary maturation vessel.
    if not product or label_key(note.drink) not in {
            label_key(name) for name in (product.name, product.korean_name, *product.aliases)}:
        _read_specs(note.drink, "제품 표기", add)
    if not release or label_key(note.edition) != label_key(release.label):
        _read_specs(note.edition, "제품 표기", add)
    for line in note.body.splitlines():
        _read_specs(line, "메모", add)

    facts = []
    inconsistent_age = any(age < minimum for age, _, _ in evidence.get("age_months", ())
                           for minimum, _, _ in evidence.get("min_age_months", ()))
    for field in FIELDS:
        entries = evidence.get(field)
        if not entries:
            continue
        sources = tuple(dict.fromkeys(s for _, s, _ in entries))
        values = tuple(dict.fromkeys(v for v, _, _ in entries if _valid(field, v)))
        source_sets = {frozenset(v for v, s, _ in entries if s == src) for src in sources}
        if any(not _valid(field, v) for v, _, _ in entries):
            status = "범위 오류"
        elif inconsistent_age and field in ("age_months", "min_age_months"):
            status = "상충"
        elif len(values) > 1 and field not in _MANY:
            status = "상충"
        elif any(uncertain for _, _, uncertain in entries):
            status = "추정"
        elif field in _MANY and any(a.isdisjoint(b) for a in source_sets for b in source_sets):
            # Two partial lists may both be true. Avoid joining them into an invented recipe.
            status = "확인 필요"
        elif len(sources) > 1 and len(source_sets) == 1:
            status = "자료 일치"
        elif all(s in ("연결 제품", "출시판 자료") for s in sources) and not by_name:
            status = "카탈로그"
        else:
            status = "자동 추출"
        facts.append(ProductFact(field, values, sources, status))
    return tuple(facts)
