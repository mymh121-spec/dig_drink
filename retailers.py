from dataclasses import dataclass
from urllib.parse import urlencode

from catalog import Product


@dataclass(frozen=True)
class RetailerLink:
    name: str
    url: str
    action: str
    hint: str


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
