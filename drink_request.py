"""Interpret supported drink requests against the local catalog."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from catalog import Product, catalog_key


@dataclass(frozen=True)
class DrinkResult:
    products: tuple[Product, ...]
    message: str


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


# Only conversational scaffolding is discarded. An unrecognized condition must
# survive parsing so that a partial match cannot be presented as a full match.
_FILLER = tuple(sorted(set("""
    찾고싶어요 찾고싶어 찾습니다 찾아보고싶어 찾아주세요 찾아줘요 찾아줘 찾는중이야
    추천해주세요 추천해줘요 추천해줘 추천해줄래 추천부탁해 추천받고싶어 추천해 추천
    알려주세요 알려줘요 알려줘 보여주세요 보여줘요 보여줘 보고싶어요 보고싶어
    마셔보고싶어요 마셔보고싶어 마시고싶어요 마시고싶어 마시기좋은 마실 마셔볼
    뭐가있을까요 뭐가있을까 뭐가있어 뭐있어 뭐있나요 있을까요 있을까 있나요 있어요 있어 인가요
    향이나는 향이있는 향이느껴지는 향나는 맛이나는 맛이있는 느낌이나는
    향이나 향과 향의 향이 향 맛이 맛 나는 나고 느껴지는 풍미 풍기는 있는
    원료로 재료로 사용한 넣은 들어있는 들어간 만든 넣어서 사용해서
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
_SENSORY = re.compile(r"(?:(?:의|같은)?(?:향|맛|풍미)|(?:가|이)?(?:나는|느껴지))")
_INGREDIENT = re.compile(r"(?:을|를|이|가|로|으로)?(?:원료|재료|사용|넣|들어|만든|만들|빚)")


def _ingredient_question() -> DrinkResult:
    return DrinkResult((), "카탈로그의 일반 검색어만으로 실제 원재료 사용을 확인할 수 없습니다. "
                           "제품 탐색에서 재료 이름을 검색해 생산자 원문을 확인하거나, 원하는 향미를 알려 주세요.")


def recommend(products: Iterable[Product], text: str) -> DrinkResult:
    """Match every recognized condition; ask for clarification on the rest."""
    products = tuple(products)
    request = _compact(text)
    name_request = re.sub(r"(?:을|를)?(?:보여줘요?|보여주세요|알려줘요?|알려주세요)$", "", request)
    exact = tuple(p for p in products if name_request and
                  name_request in (_compact(p.name), _compact(p.korean_name)))
    if exact:
        return DrinkResult(exact, f"제품명이 일치하는 카탈로그 항목 {len(exact)}개입니다.")
    if re.search(r"달지않|안달|안단|덜달|단맛이?없", request):
        return DrinkResult((), "단맛의 강도나 단맛이 없는지는 현재 자료로 확인하기 어렵습니다. 다른 향미를 알려 주세요.")
    for pattern, constraint in _UNSUPPORTED:
        if re.search(pattern, request):
            return DrinkResult((), f"현재 자료로 확인하기 어려운 조건입니다 ({constraint}). "
                                   "원하는 나라, 주종 또는 향미를 알려 주세요.")
    if re.search(r"원료|재료|첨가|넣은|들어간|들어있는", request):
        return _ingredient_question()
    # A catalog term can occur in different roles in different products.
    vocabulary: dict[str, dict[str, set[int]]] = {}
    labels: dict[str, str] = {}
    for idx, product in enumerate(products):
        for role, values in (
            ("제품", (product.name, product.korean_name)), ("생산자", (product.producer,)),
            ("나라", (product.country,)), ("주종", (product.category,)),
            ("향미", product.flavor_tags), ("검색어", product.tags),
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
    candidates = set(range(len(products)))
    conditions = []
    used = {"나라": set(), "주종": set()}
    position = 0
    while position < len(request):
        word = next((term for term in words if request.startswith(term, position)), "")
        filler = next((term for term in _FILLER if request.startswith(term, position)), "")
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
                                       "다른 향미나 주종으로 찾아볼까요?")
            return DrinkResult((), f"‘{remainder}’ 부분을 카탈로그 조건과 연결하지 못했습니다. "
                                   "나라, 주종, 제품명이나 원하는 향미로 다시 알려 주세요.")

        roles = vocabulary[word]
        position += len(word)
        after = request[position:]
        if any(role in roles for role in ("제품", "주종", "나라", "생산자")):
            role = next(role for role in ("제품", "주종", "나라", "생산자") if role in roles)
        elif _INGREDIENT.match(after):
            return _ingredient_question()
        elif (_SENSORY.match(after) or "향미" in roles or
              re.match(r"(?:과|와|하고).+?(?:향|맛|풍미)(?:이?나는|이?있|을?느낄)", after)):
            role = "향미"
        else:
            role = "검색어"
        if role not in roles:
            return DrinkResult((), f"‘{labels[word]}’의 {role} 근거를 찾지 못했습니다. 다른 조건을 알려 주세요.")
        if role in used:
            used[role].add(word)
            if len(used[role]) > 1:
                return DrinkResult((), f"{role} 조건이 둘 이상입니다. 먼저 찾을 {role} 하나를 알려 주세요.")
        candidates.intersection_update(roles[role])
        label = f"{role} ‘{labels[word]}’"
        if label not in conditions:
            conditions.append(label)

    if not conditions:
        if request and any(word in request for word in ("전체", "전부", "모두", "목록")):
            return DrinkResult(products, f"현재 카탈로그에 제품 {len(products)}개가 있습니다.")
        return DrinkResult((), "어떤 술을 찾으세요? ‘솔향 나는 미국 맥주’처럼 나라, 주종, 향미 중 하나를 알려 주세요.")
    result = tuple(product for idx, product in enumerate(products) if idx in candidates)
    reason = ", ".join(conditions)
    if not result:
        return DrinkResult((), f"{reason} 조건을 모두 만족하는 제품을 현재 카탈로그에서 찾지 못했습니다.")
    return DrinkResult(result, f"{reason} 조건에 맞는 제품 {len(result)}개입니다.")
