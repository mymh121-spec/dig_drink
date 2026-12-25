"""Local recipe sketches anchored to a known product and a producer's stated goal."""

import math
import re
from dataclasses import replace

from catalog import catalog_key
from discovery import PrivateTastingStore, RecipeReference, Tasting
from notebook import RecipeDraft, calculation_source


_UNIT = r"밀리리터|센티리터|리터|mL|cL|L"
_AMOUNT = rf"[-+−]?(?:\d[\d.,~/–-]*|\.\d+)\s*(?:{_UNIT})"
_BATCH_SIZE = re.compile(rf"(?:(?P<first>{_AMOUNT})\s*배치|배치(?:당|[ ]*용량(?:은|을)?)\s*(?P<last>{_AMOUNT}))(?:씩|에서|로|를|는)?", re.I)
_COUNTS = {word: i for i, word in enumerate("한 두 세 네 다섯 여섯 일곱 여덟 아홉 열 열한 열두".split(), 1)}
_BOTTLES = rf"(?:\s*(?:씩|[x×*])?\s*(?P<count>\d{{1,6}}|{'|'.join(_COUNTS)})\s*병(?!입))?"
_ODD_PACK = re.compile(r"^\s*(?:씩\s*)?(?:[x×*+~–-]|또는|혹은|[\d.,/~–-]+\s*병(?!입)"
                       rf"|[가-힣]{{1,6}}\s*병(?!입)|(?:과|와|하고|그리고|,|및|/)\s*(?:{_AMOUNT}(?!\s*병입)|\d+\s*병))", re.I)
_QUANTITY = re.compile(rf"{_AMOUNT}{_BOTTLES}", re.I)


def _volume_liters(amount, before, after):
    number = re.fullmatch(rf"(\d+(?:\.\d+)?|\.\d+)\s*({_UNIT})", amount, re.I)
    if (not number or re.search(r"[~–/−-]\s*$", before)
            or re.match(r"\s*(?:[~–/−-]|또는|혹은|부터)\s*[\d.]", after)
            or re.match(rf"\s*에서\s*{_AMOUNT}\s*(?:사이|까지)", after, re.I)):
        raise ValueError("용량은 ‘500mL’처럼 양수 한 개로 입력해 주세요.")
    divisor = {"ml": 1000, "밀리리터": 1000, "cl": 100, "센티리터": 100}.get(number[2].casefold(), 1)
    liters = float(number[1]) / divisor
    if not math.isfinite(liters) or liters <= 0:
        raise ValueError("용량은 0보다 큰 수로 입력해 주세요.")
    return liters


def _batch_liters(goal):
    volumes = set()
    for match in _BATCH_SIZE.finditer(goal):
        amount = match["first"] or match["last"]
        volumes.add(_volume_liters(amount, goal[:match.start()], goal[match.end():]))
    if len(volumes) > 1:
        raise ValueError("한 시험안에 사용할 배치 용량을 하나로 정해 주세요.")
    return next(iter(volumes), None)


def _volume_measurements(text, pattern):
    volumes = {}
    def read(match):
        key = "완성량" if match["output"] or match["bottled"] else "기주"
        group = "bottled" if match["bottled"] else "amount"
        liters = _volume_liters(match[group], text[:match.start(group)], text[match.end(group):])
        raw_count = match["count"]
        count = _COUNTS.get(raw_count) or int(raw_count or 1)
        if not count or _ODD_PACK.match(text[match.end():]):
            raise ValueError("병 수는 ‘330mL씩 12병’처럼 한 규격과 양의 정수로 적어 주세요.")
        liters *= count
        if not math.isfinite(liters * 1000):
            raise ValueError("총 용량과 병 수를 확인해 주세요.")
        if key in volumes and volumes[key] != liters:
            raise ValueError(f"{key} 용량을 하나로 정해 주세요.")
        volumes[key] = liters
        return " "

    remaining = pattern.sub(read, text)
    return volumes, remaining


def _infusion_volumes(product, goal):
    base = re.escape(product.fruit_infusion.base)
    product_names = "|".join(re.escape(n) for n in (product.korean_name, *product.aliases, product.name))
    finished = (rf"완성(?:된|할)?\s*(?:{product_names}|{base}|술|용량|목표|양)|완성(?:품|량|주)|"
                rf"(?:최종|병입)\s*(?:목표|용량|량)|{product_names}")
    role = rf"(?P<output>{finished})|(?:담금용\s*|베이스\s*)?{base}|기주|베이스"
    pattern = re.compile(rf"(?:(?<![가-힣])(?:{role})(?:\s*(?:투입량|용량))?\s*(?:[은는을를이가만]\s*)?"
                         rf"(?P<amount>{_AMOUNT})|(?P<bottled>{_AMOUNT})\s*병입){_BOTTLES}"
                         rf"(?:씩|으로|로|를|는)?", re.I)

    previous = {}
    past = re.search(rf"(?:지난번|지난\s*배치|이전\s*배치)(?:에(?:는|서)?|는)?\s*(?=기주|{base}|베이스|병입량|완성량|{_AMOUNT})",
                     goal, re.I)
    if past:
        # Only a separately labelled previous batch is valid evidence for its bottling yield.
        segments = re.split(r"이번(?:에는|엔|\s*배치(?:는|에서)?)?\s*", goal[past.end():], maxsplit=1)
        if len(segments) != 2:
            raise ValueError("지난 배치와 이번 요청을 ‘지난번 기주 700mL, 병입량 560mL. 이번 완성량 400mL’처럼 구분해 주세요.")
        if re.search(r"예상|추정|목표|예정|계획|가정", segments[0]):
            raise ValueError("지난 배치에서 실제로 병입한 양을 적어 주세요.")
        previous, _ = _volume_measurements(segments[0], pattern)
        if previous.keys() != {"기주", "완성량"}:
            raise ValueError("지난 배치의 기주 투입량과 실제 병입량을 각각 적어 주세요.")
        goal = goal[:past.start()] + " " + segments[1]
    volumes, remaining = _volume_measurements(goal, pattern)
    return volumes, previous, remaining


def _infusion_plan(infusion, volumes, previous, batch_liters):
    lines = []
    if "완성량" in volumes:
        lines.append(f"목표 완성량   {volumes['완성량'] * 1000:g}mL")
    base_liters = volumes.get("기주")
    if previous:
        lines.append(f"입력한 지난 배치 실측 · 기주 {previous['기주'] * 1000:g}mL에서 "
                     f"{previous['완성량'] * 1000:g}mL 병입")
        if base_liters is None and "완성량" in volumes:
            base_liters = volumes["완성량"] * previous["기주"] / previous["완성량"]
            lines.append("지난번의 병입 비율로 기주량을 추정한다. 과실, 여과, 가당량이 달라지면 실제 병입량도 달라진다.")
    if base_liters is not None:
        ml = base_liters * 1000
        low, high = infusion.fruit_grams(ml)
        if not all(math.isfinite(value) and value > 0 for value in (ml, low, high)):
            raise ValueError("환산할 수 있는 범위를 벗어났습니다. 용량과 단위를 확인해 주세요.")
        qualifier = "약 " if "기주" not in volumes else ""
        lines.append(f"담금에 쓸 {infusion.base} {qualifier}{ml:g}mL 기준 · {infusion.fruit} 약 {low:.4g}~{high:.4g}g")
    elif batch_liters or "완성량" in volumes:
        lines.append(f"과실 무게를 환산하려면 ‘{infusion.base} 500mL로’처럼 기주 용량을 적거나 "
                     "지난 배치의 기주와 실제 병입량을 함께 적는다.")
    lines.append("과실을 거른 뒤 회수한 침출액, 첨가한 시럽, 실제 병입량을 각각 mL로 기록한다.")
    return lines


def _reference_matches(products, reference):
    key = "".join(catalog_key(reference).split())
    if not key:
        return []
    exact, prefixes = [], []
    for product in products:
        names = ["".join(catalog_key(n).split()) for n in (product.name, product.korean_name, *product.aliases)]
        if key in names:
            exact.append(product)
        elif any(name.startswith(key) for name in names):
            prefixes.append(product)
    return exact or prefixes


def _split_brief(reference, goal, lookup):
    reference, goal = reference.strip(), goal.strip()
    leading_size = _BATCH_SIZE.match(reference)
    if leading_size:
        reference = reference[leading_size.end():].lstrip(" ,")
        goal = " ".join(filter(None, (leading_size[0], goal)))
    parts = re.split(r"(?:처럼|같이|(?:[와과]|이?랑|하고|\s+)\s*비슷하게|"
                     r"\s+같은\s*(?:느낌으로|스타일로|술에(?:다가|는)?)|[을를]\s*(?:기준|바탕)으로)",
                     reference, maxsplit=1)
    if len(parts) == 1 and re.search(r"에(?:다가|는)?\s", reference) and not lookup(reference):
        # A name may contain 에 itself. Try the longest matching reference first.
        for particle in reversed(list(re.finditer(r"(?<=\S)에(?:다가|는)?\s+(?=\S)", reference))):
            if lookup(reference[:particle.start()]):
                parts = [reference[:particle.start()], reference[particle.end():]]
                break
    if len(parts) == 2:
        reference = parts[0].strip()
        change = re.sub(r"^[\s,]*(?:만들(?:면서|되|고|지만)\s*[,，]?\s*)?", "", parts[1]).strip()
        goal = ", ".join(value for value in (change, goal) if value)
    if not reference:
        raise ValueError("기준이 될 술 이름을 입력해 주세요.")
    return reference, goal


class TastingChoices(ValueError):
    page_size = 5

    def __init__(self, records, goal):
        super().__init__("참고할 시음 기록을 선택해 주세요.")
        self.records = records
        self.goal = goal
        self.page = 0

    @property
    def visible(self):
        start = self.page * self.page_size
        return range(start, min(start + self.page_size, len(self.records)))

    def move(self, step):
        last = (len(self.records) - 1) // self.page_size
        self.page = min(last, max(0, self.page + step))

    def __str__(self):
        choices = []
        for index in self.visible:
            record = self.records[index]
            note = record.note
            source = f"앱 기록 {record.note_id}" if record.note_id is not None else record.source
            choices.append(f"{index + 1}번  {note.tasted_on} · {note.drink} · {note.edition or '출시판 미확인'} · {source}")
        commands = []
        if self.page:
            commands.append("이전")
        if self.visible.stop < len(self.records):
            commands.append("다음")
        hint = "목록 이동 · " + " / ".join(commands) if commands else ""
        return "\n".join(filter(None, ("참고할 시음을 번호로 입력해 주세요.", *choices, hint)))


def resolve_brief(products, reference, goal, *, require_goal=True, notebook=None, skipped_files=None):
    local = re.match(r"^\s*내\s*(?:시음\s*)?기록에서\s*", reference)
    if local:
        if notebook is None:
            raise ValueError("내 시음 기록을 열 수 없습니다.")
        reference = reference[local.end():]
        ident = re.match(r"기록\s*(\d{1,18})번(?=\s|처럼|같이|에|[을과]|$)", reference)
        records = PrivateTastingStore(notebook).recipe_references(
            products, f"{reference} {goal}", note_id=int(ident[1]) if ident else None, skipped_files=skipped_files)

        def lookup(label):
            key = catalog_key(label).strip()
            number = re.fullmatch(r"기록\s*(\d+)번", key)
            if number:
                return [r for r in records if str(r.note_id) == number[1]]
            terms = key.split()
            matches = []
            for row in records:
                identity = catalog_key(f"{row.note.drink} {row.note.tasted_on} {row.note.edition}")
                if terms and all(term in identity for term in terms):
                    matches.append(row)
            return matches
    else:
        def lookup(label):
            return _reference_matches(products, label)

    label, goal = _split_brief(reference, goal, lookup)
    matches = lookup(label)
    if not matches:
        if local:
            raise ValueError("앱 시음 기록과 연결한 기록 파일에서 찾지 못했습니다. 술 이름이나 시음일을 확인해 주세요.")
        raise ValueError("카탈로그에서 기준 술을 찾지 못했습니다. 시음한 술이면 ‘내 기록에서 술 이름처럼 …’으로 입력해 주세요.")
    if len(matches) > 1:
        if local:
            raise TastingChoices(sorted(matches, key=lambda r: (r.note.tasted_on, r.note_id or 0), reverse=True), goal)
        raise ValueError("기준 술이 여러 개입니다. 다음 중 하나를 지정해 주세요. " +
                         ", ".join(p.korean_name for p in matches))
    if not goal and require_goal:
        raise ValueError("기준 술에서 더하거나 줄이고 싶은 향이나 맛을 적어 주세요.")
    return matches[0], goal


_CITRUS = ("감귤", "유자", "자몽", "오렌지", "레몬")
_FOOD = r"(?:감귤|유자|자몽|오렌지|레몬)\s*(?:껍질|제스트|과즙|즙)|커피\s*원두|바닐라\s*빈|계피\s*스틱|(?<![가-힣])(?:벌꿀|꿀)"
_FLAVORS = re.compile(rf"(?P<food>{_FOOD})|시트러스|감귤|유자|자몽|오렌지|레몬|쓴맛|쌉쌀|단맛|당도|달게|달콤|달달|"
                      r"바디|질감|피트|훈연|스모키|오크|나무향|산미|신맛|복숭아|사과|과일\s*향|"
                      r"바닐라|초콜릿|초콜렛|커피|계피|고소한\s*향")
# A tasting can introduce a single-syllable fruit tag. Keep it out of 배치, 배럴 and 두 배로.
_PEAR = r"(?<!\w)(?:서양)?배(?=(?:의)?\s*(?:향|맛|풍미)|(?:은|는|을|를|만|와|가|과|도)(?!\w)|\s*[,·])"
_INTENSITY = r"(?:약하게|약한\s*채로|강하게|강한\s*채로|은은하게)"
_GOAL_JOIN = re.compile(
    rf"((?:유지하|살리|늘리|높이|줄이|낮추|강화하|더하|추가하|넣|빼|(?:그대로|{_INTENSITY})\s*두)(?:고|되|면서))"
    r"(?:\s*[,，]\s*|\s+)(?!\s|싶|있|보(?:고|면|자)|두(?:고|면|자))"
)


def _changes(goal, flavor_tags, ingredient_tags):
    tags = sorted({tag for tag in (*flavor_tags, *ingredient_tags) if re.search("[가-힣]", tag)},
                  key=lambda tag: (-len(tag), tag))
    pattern = _FLAVORS
    if tags:
        aliases = (_PEAR if tag == "배" else re.escape(tag) for tag in tags)
        pattern = re.compile(_FLAVORS.pattern + "|" + "|".join(aliases))
    matches = list(pattern.finditer(goal))
    for i, match in enumerate(matches):
        last = i
        while last + 1 < len(matches) and re.fullmatch(r"\s*(?:향|맛)?\s*(?:과|와|이?랑|하고|,|·)\s*",
                                                        goal[matches[last].end():matches[last + 1].start()]):
            last += 1
        after = goal[matches[last].end():matches[last+1].start() if last+1 < len(matches) else len(goal)]
        if last + 1 < len(matches):
            after = re.sub(r"(?<=\s)(?:덜|더)\s*$", "", after)
        before = goal[:match.start()]
        if re.search(r"유지하?지\s*(?:는\s*)?(?:않|말)|지금보다.*유지", after):
            direction = "확인"
        elif re.search(r"(?:지|지는)\s*(?:않|말)|지\s*는\s*말", after):
            direction = "유지" if re.search(r"유지|그대로", after) else "확인"
        elif re.search(rf"{_INTENSITY}\s*(?:유지|두|둬)", after):
            direction = "유지"
        # A modifier immediately before the flavor belongs to it, e.g. '덜 달게'.
        elif re.search(r"덜\s*$", before):
            direction = "감소"
        elif re.search(r"(?:말고|제외|빼|없애|줄|덜|낮|약하|약한|약하게|가볍|가벼)", after):
            direction = "감소"
        elif re.search(r"유지|그대로|살려|살리", after):
            direction = "유지"
        elif re.search(r"더|추가|강하|강한|강하게|강화|늘|높|진하|진한|보강|또렷|강조|넣|올리", after) or re.search(r"더\s*$", before):
            direction = "강화"
        else:
            direction = "확인"
        term = "배" if match.group() == "서양배" else match.group()
        # '유자 향을 더해' names an aroma, while '유자를 넣어' names an ingredient.
        ingredient = bool(match.group("food"))
        if re.match(r"\s*(?:향|맛)", after):
            ingredient = False
        elif (term in _CITRUS or term in ingredient_tags) and re.match(
            r"\s*(?:[을를은는]\s*)?(?:(?:조금|더)\s*)?(?:넣|추가|빼|제외|더해|더하)", after
        ):
            ingredient = True
        omit = re.search(r"넣지\s*(?:말|않)", after) or (
            direction == "감소" and re.search(r"빼|제외|없애", after)
        )
        if ingredient and omit:
            direction = "제외"
        yield term, direction, ingredient


def _trial(product, term, direction, ingredient, hop_grams):
    if direction == "제외":
        return (f"모든 시험 배치에서 {term} 투입량을 0으로 둔다. 기준 배합에 이 재료가 들어 있다면 "
                "해당 재료를 뺀 대조 시료도 마련해 다른 변경점과 따로 비교한다.")
    if direction == "유지":
        return f"기준 시료와 같은 강도로 {term} 특성을 유지할 수 있는지 함께 평가한다."
    if direction == "확인":
        return f"기준 시료에서 {term} 강도를 먼저 평가하고 보강·감소·유지 중 하나를 기록한다."
    stronger = direction == "강화"
    change = "늘린다" if stronger else "줄인다"
    if ingredient:
        if stronger:
            return (f"같은 자체 기준 배치를 같은 양으로 나눈다. 대조 시료의 배합은 유지하고 "
                    f"시험 시료에만 {term} 한 가지를 더한다. 시료 용량, 추가한 양(g 또는 mL), "
                    "투입 시점과 접촉 시간을 기록해 같은 조건에서 비교한다.")
        return (f"자체 기준 배합에 {term} 재료가 들어가는지 먼저 확인한다. 사용 중이면 같은 크기의 "
                "시험 배치에서 해당 재료만 줄이고 두 배치의 실제 투입량을 기록한다.")
    citrus = term == "시트러스" or term.startswith(_CITRUS)
    if product is None:
        return (f"직접 만든 기준 시료와 {term} 특성이 더 {'강한' if stronger else '약한'} 자체 시료를 같은 조건에서 "
                "비교한다. 바꿀 원료나 공정 한 가지와 실제 사용량을 기록한다.")
    if product.category == "맥주":
        minutes = None
        if citrus:
            minutes = 0
        elif term in ("쓴맛", "쌉쌀"):
            minutes = max((m for m in hop_grams if m > 0), default=None)
        if minutes in hop_grams:
            grams = hop_grams[minutes]
            when = "끓임 종료 시점" if minutes == 0 else f"끓임 초반(종료 {minutes}분 전)"
            adjusted = grams * (1.1 if stronger else 0.9)
            return (f"{when}의 {product.hop_schedule.hop}만 대조 {_grams(grams)}에서 시험 {_grams(adjusted)}으로 "
                    f"10% {change}. 다른 시점의 홉과 맥아 배합은 그대로 둔다.")
        if citrus:
            return (f"{term} 계열의 향을 목표로, 같은 홉 품종을 쓰고 끓임 종료 시점의 홉만 "
                    f"자체 기준 투입량에서 10% {change}. 맥아 배합과 앞선 홉 투입 조건을 고정한다.")
        if term in ("쓴맛", "쌉쌀"):
            return f"같은 홉을 쓰고 끓임 초반 투입량만 자체 기준에서 10% {change}. 마지막 향미 홉은 같은 양을 쓴다."
        if term in ("단맛", "당도", "달게", "달콤", "달달"):
            return (f"맥아 시험 배치에서 캐러멜 맥아 비중을 총 맥아의 1%p {'높이고' if stronger else '낮추고'} "
                    "나머지를 기본 맥아로 맞춘다. 기준 배합과 최종 비중, 체감 단맛을 비교한다."
                    if stronger or "캐러멜" in (product.recipe_summary + product.evidence)
                    else "자체 기준 배합의 캐러멜 맥아 사용 여부를 확인한다. 사용량이 있다면 일부를 기본 맥아로 바꿔 체감 단맛을 비교한다.")
    if product.category == "진" and citrus and stronger:
        return ("자체 진 베이스를 대조 시료와 시험 시료에 각각 100mL씩 담는다. "
                f"시험 시료에만 식용 {term if term in ('유자','자몽','오렌지','레몬') else '감귤'} 껍질 침출액을 소량 더해 "
                "투입량을 mL로 기록하고 주니퍼 향과의 균형을 비교한다.")
    if product.category in ("맥주", "리큐르") and term in ("커피", "계피", "바닐라") and stronger:
        return (f"자체 기준 배치에서 100mL씩 두 시료를 준비한다. 시험 시료에만 식용 {term} 추출액을 "
                "소량씩 더해 목표 향에 도달한 누적 투입량(mL)을 기록한다. 다음 배치는 같은 원료와 농도로 비교한다.")
    if product.category == "리큐르" and term in ("단맛", "당도", "달게", "달콤", "달달"):
        if product.fruit_infusion:
            return (f"거른 침출액을 같은 양씩 나눠 한쪽을 대조 시료로 삼는다. 같은 농도의 시럽을 써서 "
                    f"시험 시료에 넣는 양만 대조 시료보다 {'많게' if stronger else '적게'} 조절한다. "
                    "각 시료에 넣은 시럽 양(mL)과 체감 단맛을 기록한다.")
        return f"같은 과실 침출 원액과 같은 최종 용량을 기준으로, 시험 배치의 당 투입량만 자체 배합보다 10% {change}."
    # A blend trial needs no assumptions about the producer's original formula.
    lot = "숙성 원액" if product.category in ("럼", "위스키") else "시험 원액"
    return (f"자체 기준 원액 100mL를 대조 시료로 둔다. 시험 시료는 기준 원액 90mL와 "
            f"{term} 특성이 더 {'강한' if stronger else '약한'} {lot} 10mL로 구성한다. "
            "두 원액의 도수와 사용량을 적고 같은 온도에서 비교한다.")


def _grams(value):
    return (f"{value:.2f}" if value >= 0.01 else f"{value:.2g}") + "g"


def recipe_sketch(reference, goal):
    goal = goal.strip()
    if not goal:
        raise ValueError("원하는 변화를 입력해 주세요.")
    if isinstance(reference, Tasting):
        reference = reference.reference_for_goal(goal)
    if isinstance(reference, RecipeReference):
        product = reference.linked_product
        note = reference.note
        name = note.drink
        base = f"{note.tasted_on}에 남긴 내 시음 기록({note.edition or '출시판 미확인'})을 향미 기준으로 삼는다."
        flavor_tags = reference.flavor_tags
    else:
        product = reference
        name = product.korean_name
        base = ""
        flavor_tags = ()
    plan = _recipe_plan(product, goal, flavor_tags)
    return RecipeDraft(f"{name} 변형 · {goal[:44]}", goal, "\n".join(filter(None, (base, plan))))


def quantities_changed(old, new):
    def quantities(text):
        return [m[0] for m in _QUANTITY.finditer(text)]
    return quantities(old) != quantities(new)


def resize_reference(book, products, source, goal, calculation):
    """Resolve just the saved source. A stale or removed tasting link cannot supply a new formula."""
    local = re.fullmatch(r"note:(\d+)", source.key)
    if local:
        references = PrivateTastingStore(book).recipe_references(products, goal, note_id=int(local[1]))
    else:
        references = [p for p in products if p.key == source.key]
    if len(references) != 1 or references[0].recipe_source != source:
        raise ValueError("기준 제품이나 시음 연결이 바뀌었습니다. 원자료를 다시 확인해 주세요.")
    reference = references[0]
    if calculation is not None and calculation_source(reference) != calculation:
        raise ValueError("원자료의 계산 수치가 변경됐습니다. 새 초안에서 확인해 주세요.")
    return reference


def resize_recipe(reference, old_goal, form):
    """Regenerate only a recognizable calculation. Do not scale rounded numbers or user text."""
    product = getattr(reference, "linked_product", reference)
    if not product or not (product.hop_schedule or product.fruit_infusion):
        raise ValueError("용량을 환산할 공개 배합이 없습니다.")
    if not quantities_changed(old_goal, form.goal):
        raise ValueError("목표에서 바꿀 기주·완성량 또는 배치 용량을 입력해 주세요.")

    def inputs(goal):
        amounts, previous, rest = _infusion_volumes(product, goal) if product.fruit_infusion else ({}, {}, goal)
        return (amounts, _batch_liters(rest)), (previous, _BATCH_SIZE.sub(" ", rest).split())

    old_amounts, old_context = inputs(old_goal)
    new_amounts, new_context = inputs(form.goal)
    if (old_context != new_context or old_amounts[0].keys() != new_amounts[0].keys()
            or (old_amounts[1] is None) != (new_amounts[1] is None)
            or _QUANTITY.sub("#", old_goal) != _QUANTITY.sub("#", form.goal)):
        raise ValueError("목표나 이전 실측값이 달라졌습니다. 같은 문장에서 이번 용량만 변경해 주세요.")
    if not new_amounts[0] and new_amounts[1] is None:
        raise ValueError("기주·완성량 또는 배치 용량을 확인해 주세요.")
    old = recipe_sketch(reference, old_goal)
    if form.plan != old.plan and not form.plan.startswith(old.plan + "\n"):
        raise ValueError("자동 작성한 본문과 다른 부분이 있어 직접 쓴 내용을 유지했습니다.")
    fresh = recipe_sketch(reference, form.goal)
    title = fresh.title if form.title == old.title else form.title
    return replace(form, title=title, plan=fresh.plan + form.plan[len(old.plan):])


def _recipe_plan(product, goal, terms):
    """Generate the plan from a public product and the requested flavor terms only."""
    flavor_tags = list(terms)
    if product and product.recipe_url:
        formula = "대조 배치는 위의 공개 레시피를 기준으로 잡는다."
    elif product:
        formula = "공개 자료는 제품 설명이다. 같은 주종으로 직접 만든 기준 시료의 재료와 배합을 기록해 대조 배치로 삼는다."
    else:
        formula = "직접 만든 대조 시료의 재료와 배합을 먼저 적는다."
    if product:
        flavor_tags.extend(product.flavor_tags)
    ingredient_tags = product.ingredient_tags if product else ()
    infusion = product.fruit_infusion if product else None
    volumes, previous, remaining = _infusion_volumes(product, goal) if infusion else ({}, {}, goal)
    liters = _batch_liters(remaining)
    flavor_goal = _BATCH_SIZE.sub(" ", remaining).strip(" ,.")
    if not flavor_goal and not (infusion and (volumes or liters)):
        raise ValueError("배치 용량과 함께 더하거나 줄이고 싶은 향이나 맛을 입력해 주세요.")
    # Keep a new requested ingredient from changing the direction of the previous goal.
    changes, unresolved = [], []
    for clause in _GOAL_JOIN.sub(r"\1\n", flavor_goal).splitlines():
        clause = clause.strip(" ,，.")
        if clause:
            parsed = list(_changes(clause, flavor_tags, ingredient_tags))
            changes.extend(parsed)
            if not parsed:
                unresolved.append(clause)
    lines = [formula]
    hop_grams = {}
    if infusion:
        lines.extend(_infusion_plan(infusion, volumes, previous, liters))
    if liters is not None:
        lines.append(f"요청한 배치 용량   {liters:g}L")
        schedule = product.hop_schedule if product is not None else None
        if schedule:
            hop_grams = schedule.for_liters(liters)
            lines.append(f"대조 배치 · {schedule.hop} (공개 {schedule.batch_us_gallons:g} US gal 배합을 부피에 비례해 환산)")
            for minutes, grams in hop_grams.items():
                when = f"끓임 종료 {minutes}분 전" if minutes else "끓임 종료 시점"
                lines.append(f"  {when}   {_grams(grams)}")
        elif not infusion:
            lines.append("이 용량에 쓸 원료별 투입량은 직접 확인해 입력한다.")
    if changes or flavor_goal:
        lines.extend(["", "내 시험 배합안"])
    trial = 0
    for term, direction, ingredient in dict.fromkeys(changes):
        if direction in ("강화", "감소"):
            trial += 1
            heading = f"시험 {trial}"
        elif direction == "제외":
            heading = "공통 배합 조건"
        else:
            heading = "비교 조건"
        lines.append(f"• {heading} · {term} {direction}   {_trial(product, term, direction, ingredient, hop_grams)}")
    for clause in dict.fromkeys(unresolved):
        lines.append(f"• 목표 ‘{clause}’에 대응할 재료·공정은 미정이다. 대조 배치와 비교할 변수 한 가지와 사용량을 입력한다.")
    lines.extend(["", "시음 기록", "대조 배치와 각 시험 배치를 같은 조건에서 비교한다. 목표 향미의 강도, 그대로 남기고 싶은 특성, 다음에 바꿀 양을 적는다."])
    return "\n".join(lines)
