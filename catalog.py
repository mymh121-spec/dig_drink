import json
import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import MISSING, dataclass, fields, replace
from datetime import date, datetime, timezone
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit

from notebook import PERCEPTION, PREFERENCE, FlavorSummary, Observation, RecipeSource, edition_label, label_key, search_key
from taste_profile import FlavorCounts


@dataclass(frozen=True)
class Release:
    label: str
    event: str
    when: str
    details: str
    identifiers: tuple[str, ...]
    url: str
    checked_on: str


@dataclass(frozen=True)
class PublicReview:
    reviewer: str
    published_on: str
    summary: str
    descriptors: tuple[str, ...]
    url: str
    edition: str = ""


@dataclass(frozen=True)
class UnitBudget:
    """KRW per 100 mL. Compare the exact fraction, including strict limits."""
    low: int = 0
    high: int | None = None
    low_open: bool = False
    high_open: bool = False

    def includes(self, amount):
        above = amount > self.low if self.low_open else amount >= self.low
        return above and (self.high is None or (amount < self.high if self.high_open else amount <= self.high))

    def intersect(self, other):
        low, low_open = max((b.low, b.low_open) for b in (self, other))
        high, inclusive = min(((b.high, not b.high_open) for b in (self, other) if b.high is not None),
                              default=(None, True))
        if high is not None and (high <= 0 or high < low or (high == low and (low_open or not inclusive))):
            raise ValueError("100mL당 예산 범위가 겹치지 않습니다. 금액을 확인해 주세요.")
        return UnitBudget(low, high, low_open, not inclusive)


@dataclass(frozen=True)
class BottlePrice:
    krw: int
    ml: int
    shop: str
    url: str
    checked_on: str
    available: bool
    bottles: int = 1
    edition: str = ""
    kind: str = "public"
    valid_from: str = ""
    valid_until: str = ""
    confirmed: bool = False

    @property
    def offer_key(self):
        return label_key(self.shop), self.ml, self.bottles, label_key(self.edition)

    def validate(self):
        if (any(type(value) is not int or not 0 < value <= 2**63 - 1 for value in (self.krw, self.ml, self.bottles))
                or type(self.available) is not bool or not isinstance(self.shop, str) or not self.shop.strip()
                or not isinstance(self.edition, str) or not isinstance(self.checked_on, str) or not isinstance(self.url, str)):
            raise ValueError("가격, 용량, 판매처, 날짜 및 출처를 확인해 주세요.")
        _validate_day(self.checked_on, "가격")
        _validate_address(self.url, "가격")
        if self.kind not in ("public", "member", "coupon") or type(self.confirmed) is not bool:
            raise ValueError("가격 구분과 할인 자격을 확인해 주세요.")
        if self.kind == "public":
            if self.valid_from or self.valid_until or self.confirmed:
                raise ValueError("일반가는 할인 조건을 비워 주세요.")
        else:
            try:
                start, end = map(datetime.fromisoformat, (self.valid_from, self.valid_until))
                if not start.tzinfo or not end.tzinfo or start > end:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError("할인가의 시작·종료 시각과 시간대를 확인해 주세요.") from None

    def eligible(self, now=None):
        if self.kind == "public":
            return True
        now = now or datetime.now(timezone.utc)
        return (self.confirmed and self.kind in ("member", "coupon")
                and datetime.fromisoformat(self.valid_from) <= now <= datetime.fromisoformat(self.valid_until))

    def comparable(self, today: date) -> bool:
        return self.available and self.eligible() and 0 <= (today - date.fromisoformat(self.checked_on)).days <= 30

    @property
    def per_100_ml(self):
        return Fraction(self.krw * 100, self.ml * self.bottles)

    def description(self, today: date) -> str:
        state = "관측 당시 구매 가능" if self.comparable(today) else "가격 재확인 필요"
        if not self.available:
            state = "관측 당시 품절"
        edition = f" · {self.edition}" if self.edition else ""
        per_100_ml = rounded_won(self.per_100_ml)
        kind = {"public": "", "member": "회원가 ", "coupon": "쿠폰가 "}[self.kind]
        return (f"{kind}{self.krw:,}원 / {self.ml}mL {self.bottles}병{edition} · 100mL당 약 {per_100_ml:,}원"
                f" · {self.shop} · {self.checked_on} · {state}")

    def fits_budget(self, bounds, today):
        if isinstance(bounds, UnitBudget):
            return self.bottles == 1 and self.comparable(today) and bounds.includes(self.per_100_ml)
        low, high = bounds or (0, None)
        return self.bottles == 1 and self.comparable(today) and low <= self.krw and (high is None or self.krw <= high)


def rounded_won(amount):
    return int(amount + Fraction(1, 2))


@dataclass(frozen=True)
class HopSchedule:
    hop: str
    batch_us_gallons: float
    additions_oz: tuple[tuple[int, float], ...]  # (minutes left in the boil, US weight ounces)

    def for_liters(self, liters):
        factor = liters / (self.batch_us_gallons * 3.785411784) * 28.349523125
        return {minutes: ounces * factor for minutes, ounces in self.additions_oz}


def _positive(value):
    return type(value) in (float, int) and 0 < value < math.inf


@dataclass(frozen=True)
class FruitInfusion:
    base: str
    fruit: str
    base_ml: float
    fruit_min_g: float
    fruit_max_g: float

    def fruit_grams(self, base_ml):
        ratio = base_ml / self.base_ml
        return self.fruit_min_g * ratio, self.fruit_max_g * ratio


def _read_infusion(data, category, recipe_url):
    if data is None:
        return None
    if isinstance(data, dict) and category == "리큐르" and recipe_url:
        base, fruit = data.get("base"), data.get("fruit")
        amounts = [data.get(k) for k in ("base_ml", "fruit_min_g", "fruit_max_g")]
        if (all(isinstance(s, str) and s.strip() for s in (base, fruit))
                and all(_positive(n) for n in amounts) and amounts[1] <= amounts[2]):
            return FruitInfusion(base.strip(), fruit.strip(), *amounts)
    raise ValueError("공개 리큐르 레시피의 기주·과실 이름, 기주 용량과 과실 무게 범위를 확인해 주세요.")


def _read_hop_schedule(data, category, recipe_url):
    if data is None:
        return None
    error = "홉 배합에 공개 맥주 레시피, 기준 용량과 시간별 투입량을 확인해 주세요."
    if not isinstance(data, dict) or category != "맥주" or not recipe_url:
        raise ValueError(error)
    name, volume, additions = (data.get(k) for k in ("hop", "batch_us_gallons", "additions_oz"))
    if not isinstance(name, str) or not name.strip() or not _positive(volume) or not isinstance(additions, list) or not additions:
        raise ValueError(error)
    amounts = {}
    for addition in additions:
        if not isinstance(addition, list) or len(addition) != 2:
            raise ValueError(error)
        minutes, ounces = addition
        if type(minutes) is not int or minutes < 0 or minutes in amounts or not _positive(ounces):
            raise ValueError(error)
        amounts[minutes] = ounces
    return HopSchedule(name.strip(), volume, tuple(sorted(amounts.items(), reverse=True)))


@dataclass(frozen=True)
class Product:
    name: str
    korean_name: str
    producer: str
    country: str
    category: str
    evidence: str
    tags: tuple[str, ...]
    url: str
    checked_on: str
    catalog_id: str = ""
    recipe_url: str = ""
    recipe_summary: str = ""
    releases: tuple[Release, ...] = ()
    flavor_tags: tuple[str, ...] = ()
    ingredient_tags: tuple[str, ...] = ()
    reviews: tuple[PublicReview, ...] = ()
    price: BottlePrice | None = None
    aliases: tuple[str, ...] = ()
    traditional_liquor_source: str = ""
    other_prices: tuple[BottlePrice, ...] = ()
    hop_schedule: HopSchedule | None = None
    fruit_infusion: FruitInfusion | None = None

    @property
    def recipe_source(self):
        if self.recipe_url:
            return RecipeSource(self.key, self.korean_name or self.name, "공개 레시피", self.recipe_url, self.recipe_summary)
        return RecipeSource(self.key, self.korean_name or self.name, "제품 설명", self.url, self.evidence)

    @property
    def observed_prices(self):
        return ((self.price,) if self.price else ()) + self.other_prices

    def with_prices(self, local, today, bounds=None, *, releases=None):
        latest = {}
        # Refresh personal offers from the ledger. Never inherit expired discounts
        # from a previous search result.
        public = [q for q in self.observed_prices if q.kind == "public"]
        for quote in (*public, *local):
            if releases is not None and not any(
                    review_edition_relation(self, r.label, quote.edition) == "표기 동일" for r in releases):
                continue
            key = (*quote.offer_key, quote.kind)
            previous = latest.get(key)
            if quote.checked_on <= today.isoformat() and (previous is None or previous.checked_on <= quote.checked_on):
                latest[key] = quote

        def priority(q):
            amount = q.per_100_ml if isinstance(bounds, UnitBudget) else q.krw
            return (q.bottles != 1, not q.fits_budget(bounds, today), not q.comparable(today),
                    amount if q.comparable(today) else 0, -date.fromisoformat(q.checked_on).toordinal(), q.offer_key,
                    q.kind != "public", q.kind)

        def usable(q):
            if q.kind == "public":
                return True
            regular = latest.get((*q.offer_key, "public"))
            return q.eligible() and q.available and not (
                regular and regular.checked_on >= q.checked_on and not regular.available)

        ordered = sorted((q for q in latest.values() if usable(q)), key=priority)
        primary = ordered.pop(0) if ordered and ordered[0].bottles == 1 else None
        return replace(self, price=primary, other_prices=tuple(ordered))

    @property
    def key(self) -> str:
        if self.catalog_id:
            return "id:" + self.catalog_id
        identity = [label_key(part) for part in (self.country, self.producer, self.name)]
        return "legacy:" + json.dumps(identity, ensure_ascii=False, separators=(",", ":"))

    @property
    def search_tags(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(self.tags + self.flavor_tags + self.ingredient_tags))

    @property
    def origin_terms(self) -> tuple[str, ...]:
        """Korean search terms for the production location in this catalog."""
        if self.country in ("한국", "대한민국"):
            return ("국내", "국산", "한국", "대한민국")
        if self.country in ("미확인", "불명"):
            return ()
        return ("해외", "외국")

    def reference_observation(self, descriptor: str) -> Observation:
        if descriptor not in self.flavor_tags:
            raise ValueError("이 제품의 생산자 설명에서 확인한 향미를 선택해 주세요.")
        source_text = (f"{self.evidence} [{self.producer} · {self.name} · "
                       f"제품 설명 요약 · {self.checked_on} 확인]")
        return Observation(descriptor, source_text=source_text, source_url=self.url)


def _validate_address(address: str, context: str) -> None:
    url = urlsplit(address)
    _ = url.port  # URL parsing checks an explicit port when this attribute is read.
    if url.scheme not in ("http", "https") or not url.hostname or any(c.isspace() for c in address):
        raise ValueError(f"{context}의 출처 주소를 확인해 주세요.")


def _validate_day(value: str, context: str) -> None:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"{context}의 날짜를 YYYY-MM-DD로 입력해 주세요.")


def _read_tags(values, context: str) -> tuple[str, ...]:
    if not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values):
        raise ValueError(f"{context} 목록을 확인해 주세요.")
    return tuple(value.strip() for value in values)


def _read_releases(entries, number: int) -> tuple[Release, ...]:
    if not isinstance(entries, list):
        raise ValueError(f"제품 {number}번의 출시 이력은 배열이어야 합니다.")
    releases = []
    labels = set()
    for index, entry in enumerate(entries, start=1):
        context = f"제품 {number}번 출시 이력 {index}번"
        keys = ("label", "event", "when", "details", "url", "checked_on")
        if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) for key in keys):
            raise ValueError(f"{context}의 필수 항목을 확인해 주세요.")
        values = {key: entry[key].strip() for key in keys}
        label = label_key(values["label"])
        if not label or label in labels or not values["details"]:
            raise ValueError(f"{context}의 출시판 표기와 설명을 확인해 주세요.")
        if values["event"] not in ("출시", "생산 종료", "한정 재출시", "후속판 출시"):
            raise ValueError(f"{context}의 이력 종류를 확인해 주세요.")
        when = values["when"]
        if when:
            _validate_day(when + "-01-01" if re.fullmatch(r"[0-9]{4}", when) else when, context)
        _validate_day(values["checked_on"], context)
        _validate_address(values["url"], context)
        identifiers = entry.get("identifiers")
        if not isinstance(identifiers, list) or not all(isinstance(i, str) and i.strip() for i in identifiers):
            raise ValueError(f"{context}의 식별 표기 목록을 확인해 주세요.")
        releases.append(Release(**values, identifiers=tuple(i.strip() for i in identifiers)))
        labels.add(label)
    return tuple(releases)


def _read_reviews(entries, number: int) -> tuple[PublicReview, ...]:
    context = f"제품 {number}번의 공개 시음평"
    if not isinstance(entries, list):
        raise ValueError(f"{context} 목록을 확인해 주세요.")
    reviews = []
    for entry in entries:
        keys = ("reviewer", "published_on", "summary", "url")
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) and entry[k].strip() for k in keys):
            raise ValueError(f"{context}의 작성자, 날짜, 요약, 출처를 확인해 주세요.")
        values = {key: entry[key].strip() for key in keys}
        edition = entry.get("edition", "")
        if not isinstance(edition, str):
            raise ValueError(f"{context}의 출시판 표기를 확인해 주세요.")
        _validate_address(values["url"], context)
        _validate_day(values["published_on"], context)
        reviews.append(PublicReview(**values, descriptors=_read_tags(entry.get("descriptors", []), context),
                                    edition=edition.strip()))
    return tuple(reviews)


def load_catalog(path: Path | None = None) -> list[Product]:
    if path is None:
        path = Path(__file__).with_name("catalog_data.json")
    records = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(records, list):
        raise ValueError("제품 목록은 JSON 배열이어야 합니다.")

    products = []
    text_fields = [field.name for field in fields(Product) if field.default is MISSING and field.name != "tags"]
    keys = set()
    for number, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            raise ValueError(f"제품 {number}번 정보를 읽을 수 없습니다.")
        if not all(isinstance(record.get(key), str) and record[key].strip() for key in text_fields):
            raise ValueError(f"제품 {number}번의 필수 항목을 확인해 주세요.")
        tags = _read_tags(record.get("tags"), f"제품 {number}번의 검색어")
        if not tags:
            raise ValueError(f"제품 {number}번의 검색어 목록을 확인해 주세요.")
        flavor_tags = _read_tags(record.get("flavor_tags", []), f"제품 {number}번의 향미 표현")
        ingredient_tags = _read_tags(record.get("ingredient_tags", []), f"제품 {number}번의 확인된 원재료")
        values = {key: record[key].strip() for key in text_fields}
        for key in ("recipe_url", "recipe_summary"):
            value = record.get(key, "")
            if not isinstance(value, str):
                raise ValueError(f"제품 {number}번의 레시피 주소와 요약은 문자열이어야 합니다.")
            values[key] = value.strip()
        if bool(values["recipe_url"]) != bool(values["recipe_summary"]):
            raise ValueError(f"제품 {number}번의 레시피 주소와 요약을 함께 입력해 주세요.")
        for address in (values["url"], values["recipe_url"]):
            if address:
                _validate_address(address, f"제품 {number}번")
        _validate_day(values["checked_on"], f"제품 {number}번")
        catalog_id = record.get("catalog_id", "")
        if "catalog_id" in record and (
            not isinstance(catalog_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", catalog_id)
        ):
            raise ValueError(f"제품 {number}번의 식별자는 영문 소문자와 숫자, 붙임표로 입력해 주세요.")
        releases = _read_releases(record.get("releases", []), number)
        source = record.get("traditional_liquor_source", "")
        if not isinstance(source, str):
            raise ValueError(f"제품 {number}번의 전통주 분류 출처는 URL이어야 합니다.")
        if source:
            _validate_address(source, f"제품 {number}번 전통주 분류")
            if values["country"] not in ("한국", "대한민국"):
                raise ValueError(f"제품 {number}번의 전통주 분류와 생산국을 확인해 주세요.")
        price = None
        quote = record.get("price")
        if quote is not None:
            context = f"제품 {number}번의 가격"
            price_fields = ("krw", "ml", "shop", "url", "checked_on", "available")
            if not isinstance(quote, dict) or not all(k in quote for k in price_fields):
                raise ValueError(f"{context} 관측 정보를 확인해 주세요.")
            price = BottlePrice(**{k: quote[k] for k in (*price_fields, "bottles", "edition") if k in quote})
            price.validate()
        product = Product(**values, tags=tags, catalog_id=catalog_id, releases=releases,
                          flavor_tags=flavor_tags, ingredient_tags=ingredient_tags,
                          reviews=_read_reviews(record.get("reviews", []), number), price=price,
                          aliases=_read_tags(record.get("aliases", []), f"제품 {number}번의 별칭"),
                          traditional_liquor_source=source,
                          hop_schedule=_read_hop_schedule(record.get("hop_schedule"), values["category"], values["recipe_url"]),
                          fruit_infusion=_read_infusion(record.get("fruit_infusion"), values["category"], values["recipe_url"]))
        key = product.key
        if key in keys:
            raise ValueError(f"제품 {number}번의 식별자가 다른 제품과 중복됩니다.")
        keys.add(key)
        products.append(product)
    return products


def catalog_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", search_key(text))
    unaccented = "".join(char for char in decomposed if not unicodedata.combining(char))
    return unicodedata.normalize("NFC", unaccented)


_BATCH = re.compile(r"(?:batch|배치)\s*(?:(?:no\.?|번호)\s*)?#?\s*"
                    r"([a-z]|(?=[a-z0-9-]*\d)[a-z0-9]+(?:-[a-z0-9]+)*)\s*(?:번)?")
_CASK = re.compile(r"(?:cask|캐스크)\s*(?:(?:no\.?|번호)\s*)?#?\s*"
                   r"((?=[a-z0-9/-]*\d)[a-z0-9]+(?:[-/][a-z0-9]+)*)")


def _edition_part(product, label):
    # A historical product key can survive removal from the current catalog.
    for name in ((product.name, product.korean_name, *product.aliases) if product else ()):
        prefix = label_key(name) + " "
        if label.startswith(prefix):
            label = label[len(prefix):]
            break
    for release in (product.releases if product else ()):
        release_name = label_key(release.label)
        batch_ids = [m for value in release.identifiers if (m := _BATCH.fullmatch(label_key(value)))]
        if len(batch_ids) != 1:
            continue
        batch = batch_ids[0]
        if label == release_name:
            return "batch", batch[1]
        if release_name.endswith(" " + batch[0]):
            prefix = release_name[:-len(batch[0])]
            if label.startswith(prefix) and (match := _BATCH.fullmatch(label[len(prefix):])):
                return "batch", match[1]
    for kind, pattern in (("batch", _BATCH), ("cask", _CASK)):
        match = pattern.fullmatch(label)
        if match:
            return kind, match[1]
    year = re.fullmatch(r"(?:빈티지|vintage)\s*(\d{4})", label)
    if not year:
        year = re.fullmatch(r"(\d{4})\s*(?:빈티지|vintage)", label)
    if not year and product and product.category == "와인":
        year = re.fullmatch(r"(\d{4})(?:\s*년산|\s*년)?", label)
    return ("vintage", year[1]) if year else None


def _edition_parts(product, label):
    parts = {}
    for piece in re.split(r"\s*(?:[·,;|]|\s/\s|/\s*(?=배치|batch|캐스크|cask|빈티지|vintage))\s*", label):
        item = _edition_part(product, piece)
        if item is None or item[0] in parts:
            return {}
        parts[item[0]] = item[1]
    return parts


def price_edition_key(product, edition):
    label = edition_label(edition)
    if not label or re.fullmatch(r"(?:(?:빈티지|배치|캐스크|출시판)\s*)?(?:미지정|미확인|미상|미표기|미기재)", label):
        return ()
    return tuple(sorted(_edition_parts(product, label).items())) or (("label", label),)


def review_edition_relation(product, note_edition, review_edition):
    left, right = edition_label(note_edition), edition_label(review_edition)
    if not left or not right:
        return "표기 미확인"
    if left == right:
        return "표기 동일"
    first, second = _edition_parts(product, left), _edition_parts(product, right)
    if first and first == second:
        return "표기 동일"
    for kind in first.keys() & second.keys():
        # Producers may or may not use leading zeroes as a significant part of a code.
        a = re.sub(r"(?<!\d)0+(?=\d)", "", first[kind])
        b = re.sub(r"(?<!\d)0+(?=\d)", "", second[kind])
        if a != b:
            return "표기 다름"
    return "표기 미확인"


def _release_search_text(text: str) -> str:
    return re.sub(r"(?:\bbatch|배치)\s*#?\s*(\d+)(?![a-z0-9])", r"batch-\1", catalog_key(text))


def _contains_term(text: str, term: str) -> bool:
    if re.fullmatch(r"batch-\d+|#?\d+/\d{4}", term):
        identifier = re.escape(term.lstrip("#"))
        return re.search(r"(?<![a-z0-9])" + identifier + r"(?![a-z0-9])", text) is not None
    return term in text


def _match_product(product: Product, terms: list[str]) -> tuple[bool, tuple[Release, ...]]:
    if not terms:
        return True, product.releases
    base = _release_search_text(" ".join((product.name, product.korean_name, product.producer,
                                         product.country, product.category, product.evidence,
                                         *product.search_tags, *product.origin_terms)))
    remaining = [term for term in terms if not _contains_term(base, term)]
    if not remaining:
        return True, product.releases

    matching = []
    for release in product.releases:
        event = "생산 종료 단종" if release.event == "생산 종료" else release.event
        text = _release_search_text(" ".join((release.label, event, release.when, release.details, *release.identifiers)))
        if all(_contains_term(text, term) for term in remaining):
            matching.append(release)
    return bool(matching), tuple(matching)


def matching_releases(product: Product, query: str = "") -> tuple[Release, ...]:
    return _match_product(product, _release_search_text(query).split())[1]


def search_products(products: list[Product], query: str = "", country: str = "",
                    category: str = "") -> list[Product]:
    terms = _release_search_text(query).split()
    matches = []
    for product in products:
        if (country and country != product.country) or (category and category != product.category):
            continue
        found, _ = _match_product(product, terms)
        if found:
            matches.append(product)
    return matches


@dataclass(frozen=True)
class PreferenceMatch:
    product: Product
    matches: tuple[FlavorCounts, ...]
    label: str


def _preference_signals(summary: FlavorCounts) -> set[str]:
    counts = summary.preference_counts
    return {answer for answer in ("좋았음", "아쉬웠음", "응답 혼재")
            if counts.get(answer, 0) > 0}


def has_preference(summary: FlavorCounts) -> bool:
    return bool(_preference_signals(summary))


def _tag_key(text: str) -> str:
    return " ".join(catalog_key(text).split())


def catalog_profiles(products, summaries):
    """Use the catalog spelling. User-written descriptors and source data stay private."""
    vocabulary = {_tag_key(tag): tag for product in products for tag in product.flavor_tags}

    def counts(values, allowed):
        return tuple((label, values[label]) for label in (*allowed, "응답 혼재")
                     if type(values.get(label)) is int and values[label] > 0)

    for summary in summaries:
        tag = vocabulary.get(_tag_key(summary.descriptor))
        if tag is not None:
            yield FlavorCounts(tag, counts(summary.perceived_counts, PERCEPTION),
                               counts(summary.preference_counts, PREFERENCE))


def match_preferences(products: list[Product], summaries: list[FlavorSummary | FlavorCounts]) -> list[PreferenceMatch]:
    profiles = defaultdict(list)
    for index, summary in enumerate(catalog_profiles(products, summaries)):
        signals = _preference_signals(summary)
        if signals:
            profiles[_tag_key(summary.descriptor)].append((index, summary, signals))
    if not profiles:
        return []

    groups: dict[str, list[PreferenceMatch]] = {
        "좋았던 표현 일치": [], "응답 함께 확인": [], "아쉬웠던 표현 일치": [],
    }
    for product in products:
        keys = {_tag_key(tag) for tag in product.flavor_tags}
        hits = [hit for key in keys for hit in profiles.get(key, ())]
        if not hits:
            continue
        # Preserve the evidence order even when several spellings normalize to the same key.
        hits.sort(key=lambda hit: hit[0])
        matched = tuple(summary for _, summary, _ in hits)
        responses = {signal for _, _, signals in hits for signal in signals}
        if responses == {"좋았음"}:
            label = "좋았던 표현 일치"
        elif responses == {"아쉬웠음"}:
            label = "아쉬웠던 표현 일치"
        else:
            label = "응답 함께 확인"
        groups[label].append(PreferenceMatch(product, matched, label))
    return [item for group in groups.values() for item in group]
