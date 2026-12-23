from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

from catalog import BottlePrice, load_catalog
from notebook import Note, Notebook, Observation, RecipeDraft


@contextmanager
def demo_notebook() -> Iterator[Notebook]:
    """Open an isolated, disposable notebook of fictional tasting records."""
    catalog = {item.catalog_id: item for item in load_catalog()}
    product = catalog.get("sierra-nevada-pale-ale")
    if product is None or not product.recipe_url:
        raise ValueError("시연에 필요한 페일 에일 제품과 공개 레시피 자료를 찾을 수 없습니다.")

    project = Path(__file__).resolve().parent
    temp_root = Path(gettempdir()).resolve()
    if temp_root.is_relative_to(project):
        temp_root = Path.home().resolve()
        if temp_root.is_relative_to(project):
            raise ValueError("시연에 사용할 임시 폴더를 저장소 밖으로 지정해 주세요.")

    with TemporaryDirectory(prefix="dig_drink_demo_", dir=temp_root) as directory:
        book = Notebook(Path(directory) / "demo.sqlite3")
        # Keep a budget conversation reproducible even after bundled retail observations age out.
        for code, amount, ml in (("gorilla-busan-pale-ale", 5000, 355), ("kyro-gin", 46000, 500)):
            book.save_bottle_price(catalog[code], BottlePrice(
                amount, ml, "시연 가상 매장", f"https://retail.example.invalid/{code}", date.today().isoformat(), True))
        for shop, total, bottles in (("가", 4000, 1), ("나", 6000, 1), ("가", 10500, 3)):
            book.save_bottle_price(product, BottlePrice(total, 500, f"시연 가상 매장 {shop}",
                                   "https://retail.example.invalid/demo", date.today().isoformat(), True,
                                   bottles=bottles, edition="시연 배치 A"))
        whisky = catalog.get("kilchoman-comraich")
        if whisky and whisky.reviews:
            whisky_interest, _ = book.save_interest(whisky, "같은 위스키의 배치별 시음평을 비교해 보고 싶다.")
            tasting = book.save(Note("2026-06-14", whisky.korean_name, "사과 향은 느꼈고 배 향은 찾지 못했다.",
                                     "배치 2", "물 없이 첫 잔"), interest_id=whisky_interest)
            book.save_observation(tasting, Observation("사과", "느꼈음"))
            book.save_observation(tasting, Observation("배", "못 느꼈음"))
        interest_id, _ = book.save_interest(product, "감귤과 솔향을 함께 묘사한 맥주를 마셔 보고 싶다.")
        book.save(Note(
            "2026-05-02", product.korean_name, "첫 모금을 마신 뒤, 잔을 잠시 두고 향을 다시 맡았다.",
            conditions="식사 전, 작은 잔",
        ), interest_id=interest_id)
        book.import_markdown(f"## 2026년 3월 15일 · {product.name}\n\n잔에 따른 직후와 조금 뒤의 향을 비교했다.")
        first = book.create_recipe(product, RecipeDraft(
            "가상 물결 에일", "잔을 들었을 때 감귤 향이 먼저 나면 좋겠다.",
            "공개 배합을 참고한 첫 배치에서 감귤 향과 솔향을 따로 기록한다.",
        ))
        first_tasting = book.save(Note(
            "2026-05-09", "가상 물결 에일",
            "주종: 맥주. 도수: 5.4%. 용량: 330mL. 원재료: 맥아, 캐스케이드 홉. 제조법: 상면 발효.\n"
            "첫 향은 귤껍질처럼 산뜻해서 좋았다. 복숭아 향도 좋았다. 뒤이어 남는 솔향은 내게 조금 강했다.\n"
            "감귤 향 강도 3/5, 선호도 4/5. 쓴맛 강도 4/5, 18초간 지속.",
            "시연 배치 A", "식사 전, 냉장고에서 꺼낸 직후",
        ))
        book.save_observation(first_tasting, Observation("감귤", "느꼈음", "좋았음"))
        book.save_observation(first_tasting, Observation("솔향", "느꼈음", "아쉬웠음"))
        book.link_recipe_tasting(first.recipe_id, first.version, first_tasting)

        second = book.revise_recipe(first.recipe_id, first.version, RecipeDraft(
            "가상 물결 에일", "감귤 향을 살리고 솔향의 여운이 짧아지는지 살펴본다.",
            "두 번째 배치의 홉 배합을 바꿔 본다. 첫 배치와 마신 조건도 함께 기록한다.",
        ))
        second_tasting = book.save(Note(
            "2026-06-13", "가상 물결 에일",
            "주종: 맥주. 도수 5.4%로 추정. 용량: 330mL. 원재료: 맥아, 캐스케이드 홉. 제조법: 상면 발효.\n"
            "잔을 잠시 두니 감귤 향이 살아나서 좋았다. 이번 잔에서 솔향은 잘 느껴지지 않았다. "
            "마지막에는 구운 빵 향이 은은하게 남았다.\n"
            "감귤 향 강도 4/5, 선호도 5/5. 쓴맛 강도 2/5, 9초간 지속.",
            "시연 배치 B", "식사 후, 잔에 따른 뒤 10분",
        ))
        book.save_observation(second_tasting, Observation("감귤", "느꼈음", "좋았음"))
        book.save_observation(second_tasting, Observation("솔향", "못 느꼈음"))
        book.save_observation(second_tasting, Observation("구운 빵 향", "느꼈음"))
        book.link_recipe_tasting(second.recipe_id, second.version, second_tasting)
        yield book
