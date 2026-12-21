"""Replay consecutive Korean one-bottle budgets with synthetic offers and tasting notes.

python -m experiments.budget_dialog [--z3] [--tk]
"""

import argparse
from dataclasses import replace
from datetime import date, timedelta
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from catalog import BottlePrice
from discovery import budget_query
from experiments.repeat_evidence import BASE
from notebook import Note, Notebook
from test_drink_conversation import DrinkConversationTests


# Independent readings of the ten test expressions. A tuple means all constraints apply.
CASES = {
    "4만원 이상": lambda p: (p >= 40000,),
    "4만원 초과": lambda p: (p > 40000,),
    "5만 원 이하": lambda p: (p <= 50000,),
    "5만 원 미만": lambda p: (p < 50000,),
    "5만 원 초과": lambda p: (p > 50000,),
    "5만 원 이상": lambda p: (p >= 50000,),
    "5만원대": lambda p: (p >= 50000, p < 60000),
    "35,000~50,000원": lambda p: (p >= 35000, p <= 50000),
    "3만 5천원 이하": lambda p: (p <= 35000,),
    "50,001원 미만": lambda p: (p < 50001,),
}


def intersect(left, right):
    lower = max(left[0], right[0])
    upper = min((v for v in (left[1], right[1]) if v is not None), default=None)
    return lower, upper


def read_limits(text):
    """Accept only a complete budget phrase. Leave ambiguous remainders for clarification."""
    limits = (0, None)
    for _ in range(2):
        text, bounds = budget_query(text)
        if bounds is None:
            return None
        limits = intersect(limits, bounds)
        if not text:
            return limits
    return None


def quote(won, ml=700, *, days=0, available=True, bottles=1):
    return BottlePrice(won, ml, "가상 매장", "https://example.invalid/offer",
                       (date.today() - timedelta(days=days)).isoformat(), available, bottles=bottles)


def sample(code, category="맥주", flavor="감귤"):
    return replace(BASE, catalog_id=code, name="Sample " + code, korean_name="가상 제품 " + code,
                   category=category, flavor_tags=(flavor,))


def fixture(book):
    offers = [
        (sample("A"), [quote(35000, 375), quote(56000)]),
        (sample("B"), [quote(50000)]),
        (sample("C"), [quote(60000)]),
        (sample("D"), [quote(49999)]),
        (sample("E"), [quote(41000, days=31), quote(42000, 375, available=False), quote(45000, bottles=2)]),
        (sample("F", category="진"), [quote(43000)]),
        (sample("G", flavor="피트"), [quote(44000)]),
        (sample("H"), [quote(46000)]),
    ]
    for item, prices in offers:
        for price in prices:
            book.save_bottle_price(item, price)
    book.save(Note("2026-05-10", "가상 제품 H", "감귤 향이 좋았다."))
    return book.catalog_with_prices([p for p, _ in offers])


def dialog(book, products, first):
    case = DrinkConversationTests()
    case.setUp()
    d = case.dialog
    d.notebook, d.products = book, products
    d.conversational, d.release_matches, d.open_at = True, {}, None
    d.submit_request(f"아직 안 마신 맥주 {first} 추천해줘")
    return d


def prices(d):
    return {p.catalog_id: p.price.krw for p in d.matches}


def snapshot(d):
    return (prices(d), d.discovery_bounds, tuple(d.listing.rows), d.listing.curselection(),
            {k: v.evidence_text() for k, v in d.discoveries.items()})


class Trial:
    """Only budget follow-ups; keep the pre-price category pool for explicit replacements."""

    def __init__(self, d):
        self.d = d
        self.scope = tuple(d.discovery_pool)

    def follow(self, text):
        d = self.d
        within = text.startswith("그중에서 ")
        phrase = text.removeprefix("그중에서 ")
        if within and phrase == "더 저렴한 걸로":
            selected = d.listing.curselection()
            if not selected:
                return "비교 기준 확인"
            anchor = d.matches[selected[0]].price
            if not anchor or not anchor.fits_budget(d.discovery_bounds, date.today()):
                return "비교 기준 확인"
            bounds = 0, anchor.krw - 1
        elif within or phrase.startswith("예산 "):
            try:
                bounds = read_limits(phrase)
            except ValueError:
                return "금액 확인"
            if bounds is None:
                return "금액 확인"
        else:
            return "금액 확인"
        pool = self.scope
        if within:
            bounds = intersect(d.discovery_bounds or (0, None), bounds)
            keys = {p.key for p in d.matches}
            pool = tuple(p for p in pool if p.key in keys)
        if bounds[1] is not None and bounds[1] < max(1, bounds[0]):
            return "동시에 가능한 금액 없음"
        # Reuse the real price reader, taste ranking, evidence and result-list renderer.
        message = d.find_new_drinks("", pool, bounds)
        d.display_candidates(text, message)
        return "조회"


def conversations(book, products):
    for first, second, expected in (
        ("5만 원 이하", "4만원 이상", {"B": 50000, "D": 49999}),
        ("4만원 이상", "5만 원 이하", {"B": 50000, "D": 49999}),
        ("5만 원 미만", "4만원 이상", {"D": 49999}),
        ("5만 원 이하", "4만원 초과 5만 원 미만", {"D": 49999}),
        ("5만 원 이하", "5만 원 이상", {"B": 50000}),
    ):
        d = dialog(book, products, first)
        text = "그중에서 " + second
        d.submit_request(text)
        original = prices(d)
        assert original == expected
        d.submit_request("예산 7만원")
        assert prices(d) == {"A": 35000, "B": 50000, "C": 60000, "D": 49999}
        print(first, "→", second, "현재", original, "→ 예산 변경", prices(d), "· 교집합", expected)
        test = Trial(dialog(book, products, first))
        d = test.d
        reasons = snapshot(d)[-1]
        status = test.follow(text)
        assert status == "조회" and prices(d) == expected
        assert all(reasons[k] == v.evidence_text() for k, v in d.discoveries.items())
        for i, item in enumerate(d.matches):
            assert item.key in d.discoveries and item.price.ml == 700
            d.submit_request(f"{i + 1}번")
            d.submit_request("가격은?")
            assert item.price.description(date.today()) in d.reply.set.call_args.args[0]
            d.submit_request("왜 추천했어?")
            d.detail.yview.assert_called_with("recommendation_reason")
        status = test.follow("예산 7만원")
        assert status == "조회" and prices(d) == {"A": 35000, "B": 50000, "C": 60000, "D": 49999}

    d = dialog(book, products, "5만 원 미만")
    d.submit_request("그중에서 더 저렴한 걸로")
    print("현재 앱 · 기준 가격 없는 후속 질문 뒤 후보와 근거", len(d.matches), len(d.discoveries))
    d = dialog(book, products, "5만 원 미만")
    trial = Trial(d)
    for text in ("그중에서 5만 원 초과", "그중에서 더 저렴한 걸로", "그중에서 100mL당 5천원 이하",
                 "그중에서 3~5", "그중에서 5만원대 초반"):
        before = snapshot(d)
        status = trial.follow(text)
        assert status != "조회" and snapshot(d) == before
    d.submit_request("2번")
    assert d.matches[d.listing.curselection()[0]].price.krw == 49999
    status = trial.follow("그중에서 더 저렴한 걸로")
    assert status == "조회" and prices(d) == {"A": 35000}
    d.design_product, d.destroy = Mock(), Mock()
    d.start_recipe()
    chosen, = d.design_product.call_args.args
    assert chosen.catalog_id == "A" and chosen.price == quote(35000, 375)
    print("예산 변경 5건, 되묻기 5건, 선택가 미만 검색과 레시피 시작 콜백 확인")


def windows(book, products):
    import tkinter as tk
    from tkinter import ttk
    from app import App, CatalogDialog
    from recipe_ui import ProducerPanel, RecipeDialog

    root = tk.Tk()
    root.withdraw()
    try:
        start = "아직 안 마신 맥주 5만 원 이하 추천해줘"
        second = "그중에서 4만원 이상"
        d = CatalogDialog(root, products, [], book, initial_request=start)
        d.withdraw()
        d.submit_request(second)
        d.submit_request("1번")
        d.submit_request("가격은?")
        print("Tk · 현재 가격 답변", d.reply.get().splitlines()[0])
        d.destroy()

        app = object.__new__(App)
        app.modes = ttk.Notebook(root)
        app.producer = ProducerPanel(app.modes, book, lambda: None)
        app.producer.products = products
        app.modes.add(app.producer)
        d = CatalogDialog(root, products, [], book, initial_request=start,
                          design_product=app.design_from_product)
        d.withdraw()
        trial = Trial(d)
        status = trial.follow(second)
        assert status == "조회" and prices(d) == {"B": 50000, "D": 49999}
        d.submit_request("1번")
        d.submit_request("가격은?")
        assert "50,000원 / 700mL" in d.reply.get()
        status = trial.follow("그중에서 더 저렴한 걸로")
        assert status == "조회" and prices(d) == {"D": 49999}
        assert "49,999원 / 700mL" in d.listing.get(0)
        d.submit_request("왜 추천했어?")
        assert "감귤 향이 좋았다." in d.detail.get("recommendation_reason", "end")
        d.submit_request("가격은?")
        assert "49,999원 / 700mL" in d.reply.get()
        chosen, = d.matches
        d.start_recipe()
        assert app.producer.reference.get() == chosen.korean_name
        app.producer.change.set("감귤 향을 유지해줘")
        app.producer.propose()
        editor, = (w for w in root.winfo_children() if isinstance(w, RecipeDialog))
        editor.withdraw()
        editor.save()
        saved, = Notebook(book.path).recipes()
        assert saved.product_key == chosen.key and saved.draft.goal == "감귤 향을 유지해줘"
        print("Tk · 50,000원 선택 → 49,999원과 추천 근거 표시 → 같은 제품과 목표로 레시피 저장")
    finally:
        root.destroy()


def cross_check(book, use_z3):
    if use_z3:
        import z3
        a, b = z3.Ints("a b")
        solver = z3.Solver()
        solver.set(timeout=3000)

    boundaries = (1, 34999, 35000, 35001, 39999, 40000, 40001,
                  49999, 50000, 50001, 50002, 59999, 60000, 60001)
    reproduced = impossible = 0
    for left, right in product(CASES, repeat=2):
        lower, upper = intersect(read_limits(left), read_limits(right))

        def accepted(value):
            return (value >= lower,) if upper is None else (value >= lower, value <= upper)

        for price in boundaries:
            assert all(accepted(price)) == all(CASES[left](price) + CASES[right](price))
        if not use_z3:
            continue
        solver.reset()
        solver.add(a > 0, z3.Xor(z3.And(*accepted(a)), z3.And(*(CASES[left](a) + CASES[right](a)))))
        assert solver.check() == z3.unsat
        # Can one SKU satisfy only the first limit, and another only the second?
        solver.reset()
        solver.add(a >= 20000, b >= 20000, a <= 90000, b <= 90000,
                   *CASES[left](a), z3.Not(z3.And(*CASES[right](a))),
                   *CASES[right](b), z3.Not(z3.And(*CASES[left](b))))
        result = solver.check()
        if result == z3.unsat:
            continue
        assert result == z3.sat
        model = solver.model()
        x, y = model[a].as_long(), model[b].as_long()
        item = replace(sample("witness"), price=quote(x, 375), other_prices=(quote(y),))
        d = dialog(book, [item], left)
        assert prices(d) == {"witness": x}
        d.submit_request("그중에서 " + right)
        assert prices(d) == ({"witness": x} if upper is not None and lower > upper else {})
        assert not any(q.fits_budget((lower, upper), date.today()) for q in item.observed_prices)
        trial = Trial(dialog(book, [item], left))
        status = trial.follow("그중에서 " + right)
        if upper is not None and lower > upper:
            assert status == "동시에 가능한 금액 없음" and prices(trial.d) == {"witness": x}
            impossible += 1
        else:
            assert status == "조회" and not trial.d.matches
        reproduced += 1
    print(f"{len(CASES)**2}개 조건 순서 × 경계값 {len(boundaries)}개 일치")
    if use_z3:
        print(f"Z3 {z3.get_version_string()} · 양의 정수 가격에서 교집합 불일치 0 · 두 규격 반례 {reproduced}건 방지")
        print(f"조건 자체가 충돌한 경우 {impossible}건 · 범위 안에 판매 규격이 없는 경우 {reproduced-impossible}건")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--z3", action="store_true", help="verify integer boundaries and replay witnesses")
    parser.add_argument("--tk", action="store_true", help="include hidden catalog and producer forms")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        db = Notebook(Path(temp) / "budget.sqlite3")
        catalog = fixture(db)
        conversations(db, catalog)
        if args.tk:
            windows(db, catalog)
        cross_check(db, args.z3)
