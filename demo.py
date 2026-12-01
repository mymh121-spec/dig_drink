from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

from catalog import load_catalog
from notebook import Note, Notebook, Observation, RecipeDraft


@contextmanager
def demo_notebook() -> Iterator[Notebook]:
    """Open an isolated, disposable notebook of fictional tasting records."""
    product = next((item for item in load_catalog()
                    if item.catalog_id == "sierra-nevada-pale-ale"), None)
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
            "첫 향은 귤껍질처럼 산뜻해서 좋았다. 뒤이어 남는 솔향은 내게 조금 강했다.",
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
            "잔을 잠시 두니 감귤 향이 살아나서 좋았다. 이번 잔에서 솔향은 잘 느껴지지 않았다. "
            "마지막에는 구운 빵 향이 은은하게 남았다.",
            "시연 배치 B", "식사 후, 잔에 따른 뒤 10분",
        ))
        book.save_observation(second_tasting, Observation("감귤", "느꼈음", "좋았음"))
        book.save_observation(second_tasting, Observation("솔향", "못 느꼈음"))
        book.save_observation(second_tasting, Observation("구운 빵 향", "느꼈음"))
        book.link_recipe_tasting(second.recipe_id, second.version, second_tasting)
        yield book
