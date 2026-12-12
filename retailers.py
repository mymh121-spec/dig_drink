from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
from urllib.parse import urlencode

from catalog import Product


@dataclass(frozen=True)
class RetailerLink:
    name: str
    url: str
    action: str
    hint: str


@dataclass(frozen=True)
class DirectRoute(RetailerLink):
    """The retailer lists South Korea. An individual offer is never assumed shippable."""
    shipping_url: str
    checked_on: str = "2026-12-12"
    product_page: bool = False


_PASSION = "https://www.passionforwhisky.com/en/"
_DEPARTMENTS = {
    "위스키": "whisky/", "진": "spirits/others/gin/",
    "럼": "spirits/rum/", "리큐르": "spirits/others/liqueur/",
}
_KIHYA = {
    "위스키": ("022004", "위스키"),
    "와인": ("022009", "와인"),
    "사케": ("022005", "사케·소주"),
    "일본소주": ("022005", "사케·소주"),
    "리큐르사케": ("022006", "리큐르 사케"),
    "중국술": ("022010", "중국술"),
    "바이주": ("022010", "중국술"),
}
DIRECT_CATEGORIES = set(_DEPARTMENTS) | set(_KIHYA) | {"맥주"}
_DIRECT_PAGES = {
    "tamnavulin-sherry-cask": ("Whiskybase Shop", "https://shop.whiskybase.com/us/tamnavulin-sherry-cask-edition.html",
                               "Sherry Cask Edition"),
    "redbreast-lustau": ("The Whisky Shop", "https://www.whiskyshop.com/redbreast-lustau", "700mL · 46%"),
    "saracco-moscato-dasti": ("Callmewine", "https://www.callmewine.com/en/moscato-dasti-paolo-saracco-2026-P70796.htm",
                              "2026 빈티지 · 750mL · 5.5%"),
}


def direct_routes(product: Product | None = None, *, category="") -> list[DirectRoute]:
    """Curated Korea delivery routes. Never use user-entered queries or tasting data."""
    if product:
        category = product.category
    routes = []
    if category in ("", "위스키"):
        base = "https://shop.whiskybase.com/us/"
        title = product.name.strip() if product else ""
        url, action = base + "whisky/", "위스키 목록"
        if title:
            url, action = base + "search/?" + urlencode({"q": title}), "원어명 검색"
        routes.append(DirectRoute(
            "Whiskybase Shop", url, action, "한국은 Zone 1입니다. 포장 무게를 포함한 배송비를 확인하세요.",
            base + "service/shipping-rates/"))
        shop = "https://www.whiskyshop.com/"
        routes.append(DirectRoute(
            "The Whisky Shop", shop, "판매처 홈", "South Korea를 선택해 병 수별 배송비를 확인하세요.",
            shop + "international-delivery"))
    if not category or category in _DEPARTMENTS:
        routes.append(DirectRoute(
            "Passion for Whisky", _PASSION + _DEPARTMENTS.get(category, "spirits/"),
            f"{category or '증류주'} 목록", "한국 직배송을 안내합니다. 포장 크기에 따라 운임이 달라질 수 있습니다.",
            _PASSION + "whisky/14-shipping-cost-outside-europe"))
    if category in ("", "맥주"):
        routes.append(DirectRoute(
            "Belgian Whalez", "https://www.belgianwhalez.com/shop", "맥주 목록",
            "한국 배송을 안내하는 벨기에 맥주 전문점입니다. 무게별 운임을 확인하세요.",
            "https://www.belgianwhalez.com/faq"))
    if category in ("", "와인"):
        routes.append(DirectRoute(
            "Callmewine", "https://www.callmewine.com/en", "판매처 홈",
            "배송 국가를 South Korea로 설정하고 배송료와 별도 청구 비용을 확인하세요.",
            "https://us.callmewine.com/contact/shipping"))
    code, department = _KIHYA.get(category.replace(" ", ""), ("022", "전체"))
    routes.append(DirectRoute(
        "키햐 해외직구", "https://m.kihya.com/goods/goods_list.php?cateCd=" + code, department + " 직구관",
        "해외직구 표시와 주소지 배송 조건을 확인하세요.", "https://m.kihya.com/service/faq_list.php"))
    if product and product.catalog_id in _DIRECT_PAGES:
        shop, url, spec = _DIRECT_PAGES[product.catalog_id]
        routes = [replace(route, url=url, action="상품 페이지", product_page=True,
                          hint=f"{spec}\n{route.hint}") if route.name == shop else route for route in routes]
    return sorted(routes, key=lambda route: not route.product_page)


def landed_won(price: str, shipping: str, rate: str, extras: str) -> int:
    """One bottle plus shipping in the same currency, plus user-supplied KRW charges."""
    values = []
    for text in (price, shipping, rate, extras):
        text = text.strip()
        if not re.fullmatch(r"(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})(?:\.[0-9]{1,6})?", text):
            raise ValueError("네 칸 모두 숫자로 입력하세요. 비용이 없거나 이미 포함됐다면 0을 적어 주세요.")
        values.append(Decimal(text.replace(",", "")))
    amount, freight, fx, fees = values
    if not amount or not fx:
        raise ValueError("상품가와 환율은 0보다 커야 합니다.")
    with localcontext() as context:
        context.prec = 40
        return int(((amount + freight) * fx + fees).to_integral_value(rounding=ROUND_HALF_UP))


def retailer_links(product: Product) -> list[RetailerLink]:
    name = product.korean_name.strip() or product.name.strip()
    searches = [
        RetailerLink(
            "키햐",
            "https://m.kihya.com/goods/goods_search.php?" + urlencode({"keyword": name}),
            "제품 검색 열기", "키햐에서 제품명으로 검색합니다. 용량과 수령 매장을 확인하세요.",
        ),
        RetailerLink(
            "데일리샷",
            "https://dailyshot.co/m/search/result?" + urlencode({"q": name}),
            "제품 검색 열기", "데일리샷에서 제품명으로 검색합니다. 출시판과 판매처를 확인하세요.",
        ),
    ]
    if product.traditional_liquor_source:
        searches.append(RetailerLink(
            "네이버", "https://search.naver.com/search.naver?" + urlencode({"query": f"{name} 전통주"}),
            "전통주 검색 열기", "네이버에서 제품명과 ‘전통주’로 검색합니다.",
        ))
    return searches + [
        RetailerLink(
            "이마트 와인그랩",
            "https://play.google.com/store/apps/details?hl=ko&id=com.emart.today",
            "앱 안내 열기", "이마트 앱의 Google Play 안내입니다. 앱에서 와인그랩을 열어 제품명을 검색하세요.",
        ),
        RetailerLink(
            "롯데마트 보틀벙커",
            "https://play.google.com/store/apps/details?hl=ko&id=com.lottemart.bottlebunker",
            "앱 안내 열기", "보틀벙커 앱의 Google Play 안내입니다. 앱에서 제품명을 검색하고 점포를 확인하세요.",
        ),
    ]
