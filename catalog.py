import json
import re
import unicodedata
from dataclasses import MISSING, dataclass, fields
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from notebook import label_key, search_key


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

    @property
    def key(self) -> str:
        if self.catalog_id:
            return "id:" + self.catalog_id
        identity = [label_key(part) for part in (self.country, self.producer, self.name)]
        return "legacy:" + json.dumps(identity, ensure_ascii=False, separators=(",", ":"))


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
        tags = record.get("tags")
        if not isinstance(tags, list) or not tags or not all(isinstance(tag, str) and tag.strip() for tag in tags):
            raise ValueError(f"제품 {number}번의 검색어 목록을 확인해 주세요.")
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
                url = urlsplit(address)
                # Accessing port validates a supplied port number.
                _ = url.port
                if url.scheme not in ("http", "https") or not url.hostname or any(c.isspace() for c in address):
                    raise ValueError(f"제품 {number}번의 출처 주소를 확인해 주세요.")
        if date.fromisoformat(values["checked_on"]).isoformat() != values["checked_on"]:
            raise ValueError(f"제품 {number}번의 확인일을 YYYY-MM-DD로 입력해 주세요.")
        catalog_id = record.get("catalog_id", "")
        if "catalog_id" in record and (
            not isinstance(catalog_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", catalog_id)
        ):
            raise ValueError(f"제품 {number}번의 식별자는 영문 소문자와 숫자, 붙임표로 입력해 주세요.")
        product = Product(**values, tags=tuple(tag.strip() for tag in tags), catalog_id=catalog_id)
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


def search_products(products: list[Product], query: str = "", country: str = "",
                    category: str = "") -> list[Product]:
    terms = catalog_key(query).split()
    matches = []
    for product in products:
        if (country and country != product.country) or (category and category != product.category):
            continue
        searchable = catalog_key(" ".join((
            product.name, product.korean_name, product.producer, product.country, product.category,
            product.evidence, *product.tags,
        )))
        if all(term in searchable for term in terms):
            matches.append(product)
    return matches
