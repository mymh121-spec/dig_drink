"""Interpret supported drink requests against the local catalog."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from catalog import Product, catalog_key, matching_releases
from discovery import flavor_key


@dataclass(frozen=True)
class DrinkResult:
    products: tuple[Product, ...]
    message: str
    needs_clarification: bool = False
    release_query: str = ""
    excluded: tuple[str, ...] = ()


def _compact(text: str) -> str:
    return re.sub(r"[\s.,!?·'’“”()~…]+", "", catalog_key(text))


_ORDINALS = {"첫": 1, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6,
             "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}


def selection_index(text: str) -> int | None:
    """Return an index only for an ordinal or number referring to a result."""
    phrase = _compact(text)
    ordinal = "|".join(_ORDINALS)
    match = re.fullmatch(
        rf"(?:후보)?(?:(\d{{1,4}})(?:번째|번|위)?|({ordinal})(?:번째|째|번))"
        r"(?:후보|제품|술|종류|것|거|걸)?(?:을|를|로|으로|이요|요)?"
        r"(?:자세히)?(?:보여줘요?|보여주세요|알려줘요?|알려주세요|열어줘요?|열어주세요|"
        r"선택할게요?|할게요?|선택|볼래요?)?", phrase,
    )
    if not match:
        return None
    number = int(match[1]) if match[1] else _ORDINALS[match[2]]
    return number - 1 if number > 0 else None


def named_choices(products: Iterable[Product], text: str) -> tuple[int, ...]:
    """Resolve a spoken product-name prefix against the displayed list."""
    phrase = _compact(text)
    name = re.sub(r"(?:을|를|으로|로)?(?:보여줘요?|보여주세요|열어줘요?|할게요?|골라줘요?)$", "", phrase)
    if len(name) < 2 or name == phrase:
        return ()
    return tuple(i for i, product in enumerate(products)
                 if any(_compact(label).startswith(name) for label in (product.korean_name, product.name)))


@dataclass(frozen=True)
class DirectRequest:
    target: str
    kihya_only: bool
    calculate: bool


def direct_request(text: str) -> DirectRequest | None:
    """Keep an explicit direct-import request out of domestic store searches."""
    raw = " ".join(catalog_key(text).split()).rstrip(".!?")
    phrase = raw.replace(" ", "")
    if not re.search(r"직구|직배송|배대지|배송대행지", phrase):
        return None
    # Preserve whitespace in the actual subject for the existing batch/cask matcher.
    raw = re.sub(r"(?:배대지|배송\s*대행지)\s*(?:없이|불필요한|필요\s*없는)", "", raw)
    if re.search(r"배대지|배송\s*대행지", raw):
        raise ValueError("현재는 한국 직배송만 지원합니다. ‘배대지 없이 위스키 직구’처럼 입력해 주세요.")
    kihya = "키햐" in phrase
    raw = re.sub(r"키햐\s*(?:에서|로)?", "", raw).strip()
    calculate = bool(re.search(r"총액|총비용|계산|가격", phrase))
    raw = re.sub(r"(?:검색해?|찾아|열어|보여|알려|계산해?)\s*(?:줘요?|주세요)?$", "", raw).strip()
    raw = re.sub(r"(?:예상\s*)?(?:총액|총\s*비용|가격)(?:을|은|이)?$", "", raw).strip()
    match = re.fullmatch(
        r"(.*?)(?:한국으로|한국|국내로)?\s*(?:해외\s*)?(?:직구|직배송)"
        r"(?:로|가(?!능)|는)?\s*(?:가능한가요|가능한|가능해요?)?\s*"
        r"(?:판매처|사이트|목록|곳|처|관)?(?:를|을|만)?\s*(.*)", raw)
    if not match or all(match.groups()):
        raise ValueError("‘맥주 직구’ 또는 ‘두 번째 술 한국 직배송’처럼 제품이나 주종을 하나 적어 주세요.")
    target = (match[1] or match[2]).strip()
    if selection_index(target) is not None and len(re.findall(r"\d+", raw)) > 1:
        raise ValueError("직구할 후보 번호를 하나만 적어 주세요.")
    return DirectRequest(target, kihya, calculate)


def retailer_request(text: str) -> tuple[str, str] | None:
    """Read an explicit search destination and the optional catalog product or ordinal."""
    phrase = re.sub(r"\s+", "", catalog_key(text)).rstrip(".!?")
    if phrase in ("판매처", "판매처보여줘", "국내판매처", "국내판매처보여줘", "어디서사", "어디서살수있어"):
        return "", ""
    search = re.fullmatch(r"(.*?)(키햐|데일리샷|네이버)(?:에서|로|에)?(.*?)"
                          r"(?:(?:가격|판매가)(?:을|를)?)?(?:검색(?:해|하기)?|찾아|열어|보여)(?:줘요?|주세요)?", phrase)
    if not search:
        return None
    before, store, after = search.groups()
    if before and after:
        return None
    return store, before or after


_PREFERENCE = re.compile(r"내\s*(?:취향\s*(?:에?\s*맞는|대로|으로)|가\s*좋아\s*(?:할(?:\s*만한)?|하는))")
_SCOPE_END = re.compile(r"(?:중\s*에서|중\s*에|중|가운데)\s*$")


def preference_query(text: str) -> str | None:
    """Return the conditions around an explicit preference phrase, or None for ordinary requests."""
    text = catalog_key(text).strip().rstrip(".!?…~").strip()
    match = _PREFERENCE.search(text)
    if not match:
        return None
    before = text[:match.start()]
    if before and before[-1].isalnum() and not _SCOPE_END.search(before):
        return None  # '국내 취향' does not refer to the user's own preferences.
    before = _SCOPE_END.sub("", before).strip()
    after = re.sub(r"(?:찾아|추천해|보여|골라)\s*(?:줘요?|주세요)?$", "", text[match.end():]).strip()
    if re.fullmatch(r"(?:술|제품|거|걸|것)?\s*(?:을|를|로)?", after):
        after = ""
    return " ".join(part for part in (before, after) if part)


# Only conversational scaffolding is discarded. An unrecognized condition must
# survive parsing so that a partial match cannot be presented as a full match.
_FILLER = tuple(sorted(set("""
    찾고싶어요 찾고싶어 찾습니다 찾아보고싶어 찾아주세요 찾아줘요 찾아줘 찾는중이야
    추천해주세요 추천해줘요 추천해줘 추천해줄래 추천부탁해 추천받고싶어 추천해 추천
    알려주세요 알려줘요 알려줘 보여주세요 보여줘요 보여줘 보고싶어요 보고싶어
    마셔보고싶어요 마셔보고싶어 마시고싶어요 마시고싶어 마시기좋은 마실 마셔볼
    뭐가있을까요 뭐가있을까 뭐가있어 뭐있어 뭐있나요 있을까요 있을까 있나요 있어요 있어 인가요
    향이나는 향이있는 향이느껴지는 향이나고 맛이나고 향도나고 향나는 맛이나는 맛이있는 느낌이나는
    향이나 향과 향의 향이 향 맛이 맛 나는 나고 느껴지는 풍미 향미 풍기는 있는
    원재료 원료 재료 사용한 사용하고 사용해 사용하여 사용해서 쓰인 쓴 썼고
    넣은 넣고 넣어서 넣어 들어있는 들어간 들어가고 들어갔고 들어가면서 들어가 들어있고
    첨가한 첨가하고 함유한 함유하고 함유된 만든 만들고 만들어진 만들어졌고
    빚고 빚은 인 이고 이며 이랑 랑 은 는 로는 으로는
    생산된 생산한 생산하는 생산 제조한 빚은 양조한 증류한 원산지 생산국
    가운데 중에서 중에 중 종류 제품으로 제품을 제품 술로 술을 술이 술 걸로 걸 거를 거
    한가지 한병 한잔 하나 어떤 오늘 나한테 나에게 내가 나는 혹시 조금 좀 원해요 원해
    모두 전체 전부 목록 후보 여러가지 그리고 함께 동시에 둘다
    에서 의 으로 로 산 는 은 을 를 이 가 와 과 하고 도 의 요
""".split()), key=len, reverse=True))

_UNSUPPORTED = (
    (r"가격|예산|저렴|비싼|싼|비싸|가성비|최저가|[\d만천]+원", "가격과 예산"),
    (r"도수|저도|고도|무알코올|무알콜|알코올|퍼센트|%", "도수"),
    (r"재고|품절|배송|구매|판매처", "현재 판매 조건"),
    (r"말고|빼고|제외|없는|없고|없이|안나는|안드는|싫|못먹|알레르기|않", "제외 조건"),
    (r"또는|혹은|아니면|거나", "여러 선택지 중 하나"),
)
_SWEET = ("달달한", "달콤한", "단술", "단맛", "달지", "드라이한", "안단", "안달")
_SENSORY = re.compile(r"(?:(?:의|같은)?(?:향|맛|풍미)|(?:가|이)?(?:나는|나고|느껴지))")
_INGREDIENT = re.compile(r"(?:을|를|이|가|은|는|으로|로)?(?:(?:원재료|원료|재료)(?:로|인|이고|이며)|"
                         r"사용|넣|들어|만든|만들|빚|제조한|양조한|증류한|생산한|첨가|함유|쓰인|쓴|썼)")
_COORDINATOR = re.compile(r"(?:과|와|하고|그리고|이랑|랑)(?:함께)?")


def exclusion_notice(terms):
    return ("생산자 향미에 " + ", ".join(terms) + " 표기가 있는 제품을 제외했습니다. "
            "미표기 제품에도 해당 향미가 있을 수 있습니다.")


def _exclude_flavors(products, request):
    """Only remove positive producer descriptors. No inference about absence or ingredients."""
    tags = {_compact(t): t for p in products for t in p.flavor_tags if _compact(t)}
    if not tags:
        return None
    term = "|".join(map(re.escape, sorted(tags, key=len, reverse=True)))
    clause = re.compile(
        rf"({term})(?:향|맛)?(?:이|가)?(?:있는|나는|느껴지는)?(?:술|제품|것|거|걸|건)?"
        r"(?:은|는|을|를|도)?(?:빼고|빼줘요?|빼주세요|제외하고|제외해줘요?|제외해주세요|제외해?)"
    )
    excluded = []
    while match := clause.match(request):
        excluded.append(tags[match[1]])
        request = request[match.end():]
    if not excluded:
        return None
    base = DrinkResult(products, "")
    if not re.fullmatch(r"(?:술|제품|걸)?(?:을|를|로)?(?:(?:추천해?|찾아|골라|보여)(?:줘요?|주세요)?)?", request):
        base = recommend(products, request)
        if base.needs_clarification or not base.products:
            return base
    keys = {flavor_key(t) for t in excluded}
    remaining = tuple(p for p in base.products if keys.isdisjoint(map(flavor_key, p.flavor_tags)))
    return DrinkResult(remaining, f"조건에 맞는 제품 {len(remaining)}개입니다. " + exclusion_notice(excluded),
                       release_query=base.release_query, excluded=tuple(excluded))


def _explicit_roles(request: str, mentions: list[tuple[str, int, int]],
                    vocabulary: dict[str, dict[str, set[int]]]) -> list[str]:
    """Apply each predicate to its own noun phrase, including coordinated nouns."""
    roles = [""] * len(mentions)
    first = 0
    while first < len(mentions):
        last = first
        while last + 1 < len(mentions):
            gap = request[mentions[last][2]:mentions[last + 1][1]]
            if not _COORDINATOR.fullmatch(gap):
                break
            # In "미국 맥주, 솔향 나는 술" the predicate modifies 솔향, not 맥주.
            facets = {"향미", "검색어", "원재료"}
            if not all(facets.intersection(vocabulary[mentions[i][0]]) for i in (last, last + 1)):
                break
            last += 1
        before = request[mentions[first - 1][2] if first else 0:mentions[first][1]]
        after = request[mentions[last][2]:mentions[last + 1][1] if last + 1 < len(mentions) else len(request)]
        if _INGREDIENT.match(after) or re.search(r"(?:원재료|원료|재료)(?:가|는|로는|로)?$", before):
            roles[first:last + 1] = ["원재료"] * (last - first + 1)
        elif _SENSORY.match(after) or re.search(r"(?:향미|향|풍미|맛)(?:이|가|은|는)$", before):
            roles[first:last + 1] = ["향미"] * (last - first + 1)
        first = last + 1
    return roles


def recommend(products: Iterable[Product], text: str) -> DrinkResult:
    """Match every recognized condition; ask for clarification on the rest."""
    products = tuple(products)
    request = _compact(text)
    name_request = re.sub(r"(?:을|를)?(?:보여줘요?|보여주세요|알려줘요?|알려주세요)$", "", request)
    exact = tuple(p for p in products if name_request and
                  name_request in (_compact(p.name), _compact(p.korean_name)))
    if exact:
        return DrinkResult(exact, f"제품명이 일치하는 카탈로그 항목 {len(exact)}개입니다.")
    if "빼" in request or "제외" in request:
        result = _exclude_flavors(products, request)
        if result is not None:
            return result
    if re.search(r"달지않|안달|안단|덜달|단맛이?없", request):
        return DrinkResult((), "단맛의 강도나 단맛이 없는지는 현재 자료로 확인하기 어렵습니다. 다른 향미를 알려 주세요.", True)
    for pattern, constraint in _UNSUPPORTED:
        if re.search(pattern, request):
            return DrinkResult((), f"현재 자료로 확인하기 어려운 조건입니다 ({constraint}). "
                                   "원하는 나라, 주종 또는 향미를 알려 주세요.", True)
    if re.search(r"단종|생산\s*종료|재출시|후속판|배치\s*#?\d|batch\s*#?\d|\d+/\d{4}", text, re.I):
        query = re.sub(r"(?:을|를)?\s*(?:찾아|보여|알려)(?:\s*줘요?|\s*주세요)?[.!?\s]*$", "", text).strip()
        query = re.sub(r"캐스크\s*(?:번호\s*)?(?=#?\d+/\d{4})", "", query)
        query = re.sub(r"단종(?:된|됐던)(?:\s*(?:제품|출시판|술)(?=\s|$))?", "단종", query)
        matches = tuple(p for p in products if matching_releases(p, query))
        return DrinkResult(matches, f"출시 이력이 일치한 제품 {len(matches)}개입니다.", release_query=query)
    request = _compact(text.replace(",", "그리고"))
    # A catalog term can occur in different roles in different products.
    vocabulary: dict[str, dict[str, set[int]]] = {}
    labels: dict[str, str] = {}
    for idx, product in enumerate(products):
        for role, values in (
            ("제품", (product.name, product.korean_name)), ("생산자", (product.producer,)),
            ("나라", (product.country,)), ("생산지", product.origin_terms), ("주종", (product.category,)),
            ("향미", product.flavor_tags), ("원재료", product.ingredient_tags), ("검색어", product.tags),
        ):
            for value in values:
                key = _compact(value)
                if key:
                    labels.setdefault(key, value)
                    vocabulary.setdefault(key, {}).setdefault(role, set()).add(idx)

    sweet_products = set()
    for key in ("단맛", "달콤함", "달콤한", "달달함", "달달한"):
        sweet_products.update(vocabulary.get(key, {}).get("향미", ()))
    if sweet_products:
        for key in ("달콤한", "달달한"):
            labels.setdefault(key, "단맛")
            vocabulary.setdefault(key, {})["향미"] = sweet_products
    words = sorted(vocabulary, key=len, reverse=True)
    mentions = []
    position = 0
    while position < len(request):
        word = next((term for term in words if request.startswith(term, position)), "")
        filler = next((term for term in _FILLER if request.startswith(term, position)), "")
        # After whitespace removal, "향 미국" and "향 이탈리아" look like 향미 and 향이.
        # Prefer a shorter complete particle if a catalog term starts inside it.
        for length in range(1, len(filler)):
            if filler[:length] in _FILLER and any(request.startswith(t, position + length) for t in words):
                filler = filler[:length]
                break
        if filler and len(filler) > len(word):
            position += len(filler)
            continue
        if not word:
            if filler:
                position += len(filler)
                continue
            remainder = request[position:position + 18]
            if any(remainder.startswith(term) for term in _SWEET):
                return DrinkResult((), "요청한 단맛이나 드라이함을 확인할 자료가 부족합니다. "
                                       "다른 향미나 주종으로 찾아볼까요?", True)
            return DrinkResult((), f"‘{remainder}’ 부분을 카탈로그 조건과 연결하지 못했습니다. "
                                   "나라, 주종, 제품명이나 원하는 향미로 다시 알려 주세요.", True)

        mentions.append((word, position, position + len(word)))
        position += len(word)

    explicit = _explicit_roles(request, mentions, vocabulary)
    if "원재료" not in explicit and re.search(r"원료|재료|첨가|넣은|들어간|들어있는", request):
        return DrinkResult((), "원하는 원재료 이름을 알려 주세요. 생산자가 사용을 확인한 제품을 찾습니다.", True)
    candidates = set(range(len(products)))
    conditions = []
    used = {"나라": set(), "주종": set()}
    for (word, _, _), requested_role in zip(mentions, explicit):
        roles = vocabulary[word]
        role = requested_role or next(
            role for role in ("제품", "주종", "나라", "생산지", "생산자", "향미", "원재료", "검색어") if role in roles
        )
        if role not in roles:
            return DrinkResult((), f"‘{labels[word]}’의 {role} 근거를 찾지 못했습니다. 다른 조건을 알려 주세요.")
        if role in used:
            used[role].add(word)
            if len(used[role]) > 1:
                return DrinkResult((), f"{role} 조건이 둘 이상입니다. 먼저 찾을 {role} 하나를 알려 주세요.", True)
        candidates.intersection_update(roles[role])
        label = f"{role} ‘{labels[word]}’"
        if label not in conditions:
            conditions.append(label)

    if not conditions:
        if request and any(word in request for word in ("전체", "전부", "모두", "목록")):
            return DrinkResult(products, f"현재 카탈로그에 제품 {len(products)}개가 있습니다.")
        return DrinkResult((), "어떤 술을 찾으세요? ‘솔향 나는 미국 맥주’처럼 나라, 주종, 향미 중 하나를 알려 주세요.", True)
    result = tuple(product for idx, product in enumerate(products) if idx in candidates)
    reason = ", ".join(conditions)
    if not result:
        return DrinkResult((), f"{reason} 조건을 모두 만족하는 제품을 현재 카탈로그에서 찾지 못했습니다.")
    return DrinkResult(result, f"{reason} 조건에 맞는 제품 {len(result)}개입니다.")
