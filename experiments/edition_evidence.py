"""Keep a public tasting, a budget and an available bottle on the same edition.

python -m experiments.edition_evidence [--example]
All prices, inventory and personal feedback are synthetic. The catalog supplies the review URLs.
"""
import argparse
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import Product, PublicReview, load_catalog, review_edition_relation
from discovery import discover, history, in_budget
from experiments.budget_dialog import intersect, read_limits
from experiments.release_handoff import offer
from notebook import Note, Notebook, Observation, RecipeSource, label_key
from price_comparison import compare_prices
from producer import recipe_sketch


CATALOG = {p.catalog_id: p for p in load_catalog()}
MALT = CATALOG["kilchoman-comraich"]
WINE = CATALOG["saracco-moscato-dasti"]
BOUNDS = intersect(read_limits("5만원 이하"), read_limits("4만원 이상"))

# Selected terms checked in the cited public passages, not claims about the liquid.
# https://www.kilchomania.com/en/comparison-tasting-comraich-batch-no-1-4/ (HPN)
# https://www.wineenthusiast.com/buying-guide/saracco-2022-moscato-moscato-dasti/
# https://www.wineenthusiast.com/buying-guide/saracco-2024-moscato-moscato-dasti/
MATRIX = (
    (MALT, ("체리", "사과"), (
        ("배치 1", {"체리"}), ("Batch No. 2", {"사과"}))),
    (WINE, ("민트", "기포", "핵과류", "산미"), (
        ("2022년산", {"민트", "핵과류", "산미"}), ("2024년산", {"기포", "핵과류", "산미"}))),
)


def reviewed(review):
    # Additional descriptors transcribed manually from these two particular reviews.
    additions = {
        "https://www.wineenthusiast.com/buying-guide/saracco-2022-moscato-moscato-dasti/": "핵과류",
        "https://www.wineenthusiast.com/buying-guide/saracco-2024-moscato-moscato-dasti/": "산미",
    }
    term = additions.get(review.url)
    if not term or term in review.descriptors:
        return review
    return replace(review, descriptors=(*review.descriptors, term),
                   summary=f"{review.summary} 원문 추가 확인 · {term}")


@dataclass(frozen=True, kw_only=True)
class Edition(Product):
    review: PublicReview

    @property
    def recipe_source(self):
        r = self.review
        return RecipeSource(self.key, f"{self.korean_name} · {r.edition}", "공개 시음평", r.url,
                            f"{r.reviewer} · {r.published_on} · {r.edition}\n{r.summary}")


def suggestions(item, records, *, supplement=True):
    """A small comparison on two products with edition-specific reviews and no public recipes."""
    assert item.key in (MALT.key, WINE.key) and not item.recipe_url
    rows = compare_prices([item], date.today())
    for review in item.reviews:
        if not review.edition:
            continue
        if supplement:
            review = reviewed(review)
        offers = [q for row in rows for q in row.quotes
                  if label_key(q.shop) not in row.conflicts and q.fits_budget(BOUNDS, date.today())
                  and review_edition_relation(item, q.edition, review.edition) == "표기 동일"]
        if not offers:
            continue
        # The key and names are unchanged so a previously tasted product stays excluded.
        scoped = replace(item, flavor_tags=review.descriptors, reviews=(review,),
                         price=None, other_prices=(), releases=tuple(
                             r for r in item.releases
                             if review_edition_relation(item, r.label, review.edition) == "표기 동일"))
        scoped = scoped.with_prices(offers, date.today(), BOUNDS)
        yield from discover([Edition(**vars(scoped), review=review)], records)


def tasting(book, term):
    ident = book.save(Note("2026-10-01", "가상 시료", "가상 시음 기록"))
    answer = book.save_observation(ident, Observation(term, "느꼈음", "좋았음"))
    return ident, answer


def compare(folder, matrix, total):
    counts = {method: Counter() for method in ("현재 제품 태그", "모든 판 합침", "판별 대조", "원문 보완")}
    folder.mkdir()
    for item, terms, editions in matrix:
        for ix, (label, supported) in enumerate(editions):
            book = Notebook(folder / f"{item.catalog_id}-{ix}.sqlite3")
            other = editions[1 - ix][0]
            # Other editions can be above or below the selected range. Only one row fits.
            for price in (offer(label, 46000), offer(other, 56000), offer(other, 35000, ml=375)):
                book.save_bottle_price(item, price)
            priced, = book.catalog_with_prices([item], BOUNDS)
            combined = replace(priced, flavor_tags=tuple(t for rev in priced.reviews for t in rev.descriptors))
            ident, answer = tasting(book, terms[0])
            for term in terms:
                book.save_observation(ident, Observation(term, "느꼈음", "좋았음"), answer)
                records = history(book)
                values = (
                    bool(discover([priced], records)) and in_budget(priced, BOUNDS, date.today()),
                    bool(discover([combined], records)) and in_budget(combined, BOUNDS, date.today()),
                    bool(list(suggestions(priced, records, supplement=False))),
                    bool(list(suggestions(priced, records))),
                )
                for counter, proposed in zip(counts.values(), values):
                    if proposed:
                        counter["근거 있음" if term in supported else "근거 부족"] += 1
                    elif term in supported:
                        counter["누락"] += 1
                    else:
                        counter["보류"] += 1
                if values[-1]:
                    assert term in supported, (term, label)
    for name, count in counts.items():
        assert sum(count.values()) == total
        print(name, *(f"{k} {count[k]}" for k in ("근거 있음", "근거 부족", "누락", "보류")))
    return counts


def coverage(folder):
    print("사라코와 콤라익 · 판별로 선별한 표현")
    result = compare(folder / "selected", MATRIX, 12)
    assert result["원문 보완"] == {"근거 있음": 8, "보류": 4}
    # Additional source mentions not used in reviewed(). HPN says the last three
    # stand out especially with water in Batch 1. Do not infer how they taste neat.
    terms = ("피트 연기", "바닐라", "꿀", "감귤")
    more = ((MALT, terms, (("배치 1", set(terms)), ("배치 2", set(terms)))),)
    print("추가 대조 · 콤라익 두 배치의 공통 표현")
    other = compare(folder / "additional", more, 8)
    assert other["원문 보완"] == other["판별 대조"]


def current(book):
    fresh, = book.catalog_with_prices([MALT], BOUNDS)
    return list(suggestions(fresh, history(book)))


def review_draft(item, goal):
    # This experiment introduces a source kind that the regular editor does not yet know.
    draft = recipe_sketch(replace(item, korean_name=item.recipe_source.name), goal)
    intro = f"{item.review.reviewer}의 {item.review.edition} 공개 시음평을 향미 기준으로 삼는다."
    plan = draft.plan.replace("공개 자료는 제품 설명이다.", intro, 1)
    assert item.review.edition in draft.title and intro in plan
    return replace(draft, plan=plan)


def handoff(folder, example):
    book = Notebook(folder / "handoff.db")
    ident, answer = tasting(book, "사과")
    other = offer("배치 1", 43000)
    selected = offer("배치 2", 47000)
    book.save_bottle_price(MALT, other)
    assert not current(book)
    book.save_bottle_price(MALT, selected)
    chosen, = current(book)
    item = chosen.product
    assert item.price == selected and item.review.edition == "Comraich Batch 2"
    assert item.observed_prices == (selected,) and len(item.releases) == 1
    assert chosen.reasons[0].tasting.note_id == ident
    if example:
        print("가상 사례 ·", item.recipe_source.name, f"{item.price.krw:,}원")
        print("내 선호", chosen.evidence_text())
        print("공개 평", item.recipe_source.summary, item.recipe_source.url)
    goal = "사과 향은 유지하고 단맛은 줄여줘"
    draft = review_draft(item, goal)
    assert "사과 유지" in draft.plan and "단맛 감소" in draft.plan
    saved = book.create_recipe(item, draft)
    writer = Notebook(book.path)
    writer.save_bottle_price(MALT, replace(selected, available=False))
    assert not current(book)  # never use the available Batch 1 to satisfy the Batch 2 review
    writer.save_bottle_price(MALT, replace(selected, krw=51000))
    assert not current(book)
    writer.save_bottle_price(MALT, selected)
    writer.save_observation(ident, Observation("사과", "못 느꼈음"), answer)
    assert not current(book)
    writer.save_observation(ident, Observation("사과", "느꼈음", "좋았음"), answer)
    assert len(current(book)) == 1
    interest, _ = writer.save_interest(MALT)
    writer.save(Note("2026-11-01", "별명", "시음함", "배치 2"), interest_id=interest)
    assert not current(book)
    version, = Notebook(book.path).recipe_versions(saved.recipe_id)
    assert version == saved and version.source_kind == "공개 시음평" and version.source_url == item.review.url
    assert item.review.edition in version.product_name and item.review.reviewer in version.source_summary
    assert "제품 설명" not in version.draft.plan and "공개 시음평" in version.draft.plan
    assert "가상 시료" not in version.source_summary and version.draft.goal == goal
    print("선택한 배치 품절·예산 초과·선호 정정·시음 추가 후 추천 제외, 기존 레시피 출처 유지")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        coverage(Path(tmp))
        handoff(Path(tmp), args.example)
