import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import MISSING, dataclass, fields
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from notebook import FlavorSummary, Observation, label_key, search_key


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
        product = Product(**values, tags=tags, catalog_id=catalog_id, releases=releases,
                          flavor_tags=flavor_tags, ingredient_tags=ingredient_tags)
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
    matches: tuple[FlavorSummary, ...]
    label: str


def _preference_signals(summary: FlavorSummary) -> set[str]:
    return {answer for answer in ("좋았음", "아쉬웠음", "응답 혼재")
            if summary.preference_counts.get(answer, 0) > 0}


def has_preference(summary: FlavorSummary) -> bool:
    return bool(_preference_signals(summary))


def _tag_key(text: str) -> str:
    return " ".join(catalog_key(text).split())


def match_preferences(products: list[Product], summaries: list[FlavorSummary]) -> list[PreferenceMatch]:
    profiles = defaultdict(list)
    for index, summary in enumerate(summaries):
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
