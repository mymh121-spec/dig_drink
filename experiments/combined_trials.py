"""Compare a combined beer trial with its separate changes using synthetic tasting scores."""

import argparse
from dataclasses import replace
from fractions import Fraction
from itertools import product
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from catalog import load_catalog
from experiments.recipe_versions import read_control
from notebook import Note, Notebook
from producer import recipe_sketch, resolve_brief


# Each label denotes one fixed physical sample. Re-tasting it adds a session, not a new brew.
CELLS = ("대조", "마지막 홉만 변경", "초반 홉만 변경", "두 변경 함께")
SIGNS = (1, -1, -1, 1)
DAYS = ("2026-12-01", "2026-12-02")


def interaction(scores):
    """Difference of differences for four batches, allowing a common additive day shift."""
    if any(not by_day for by_day in scores):
        return None
    shared = [row[1] - row[0] for row in scores if 0 in row and 1 in row]
    if shared:
        shift = Fraction(sum(shared), len(shared))
    else:
        # A day shift cancels only if the signed weights on that day sum to zero.
        if sum(sign for sign, row in zip(SIGNS, scores) if 1 in row):
            return None
        shift = 0
    means = [Fraction(sum(value - day * shift for day, value in row.items()), len(row))
             for row in scores]
    return sum(sign * mean for sign, mean in zip(SIGNS, means))


def numpy_estimate(scores):
    import numpy as np

    design, response = [], []
    for cell, row in enumerate(scores):
        for day, rating in row.items():
            design.append([int(i == cell) for i in range(4)] + [day])
            response.append(rating)
    if not design:
        return None
    contrast = np.array([*SIGNS, 0])
    if np.linalg.matrix_rank(design) != np.linalg.matrix_rank([*design, contrast]):
        return None
    estimates, *_ = np.linalg.lstsq(design, response, rcond=None)
    return float(contrast @ estimates)


def compare_layouts(use_numpy):
    # Each of four samples can be missing, on day 1, on day 2, or on both days.
    available = 0
    for layout in product(range(4), repeat=4):
        scores = [{day: (4, 6, 5, 8)[cell] + 2 * day for day in (0, 1) if mask & (1 << day)}
                  for cell, mask in enumerate(layout)]
        estimate = interaction(scores)
        if estimate is not None:
            assert estimate == 1
            available += 1
        if use_numpy:
            other = numpy_estimate(scores)
            assert (other is None) == (estimate is None), layout
            if estimate is not None:
                assert abs(other - estimate) < 1e-9, layout
    assert available == 71
    return available


def read_scores(book, version):
    scores = [{} for _ in CELLS]
    for _, note in book.recipe_tastings(version.recipe_id, version.version):
        match = re.fullmatch(r"가상 감귤 향 강도 (10|[0-9])/10", note.body)
        assert match and note.edition in CELLS and note.tasted_on in DAYS
        by_day = scores[CELLS.index(note.edition)]
        day = DAYS.index(note.tasted_on)
        assert day not in by_day
        by_day[day] = int(match[1])
    return scores


def combined_hops(draft, schedule):
    """Read two explicit quantity changes from this generated 5 L hop template only."""
    control = read_control(draft, schedule)
    rows = [line for line in draft.plan.splitlines() if line.startswith("•")]
    if control is None or control.liters != 5 or len(rows) != 2:
        return "unresolved", {}
    pattern = (r"• 시험 \d+ · .+?   (?:끓임 종료 시점|끓임 초반\(종료 (\d+)분 전\))의 "
               + re.escape(schedule.hop) + r"만 대조 (\d+\.\d+)g에서 시험 (\d+\.\d+)g으로 "
               r"10% (?:늘린다|줄인다)\. 다른 시점의 홉과 맥아 배합은 그대로 둔다\.")
    changes = {}
    for line in rows:
        row = re.fullmatch(pattern, line)
        if not row:
            return "unresolved", {}
        minute, old, new = int(row[1] or 0), Fraction(row[2]), Fraction(row[3])
        if control.grams.get(minute) != old:
            return "unresolved", {}
        if minute in changes and changes[minute] != new:
            return "conflict", {}
        changes[minute] = new
    return "ready", changes


def replay(path):
    book = Notebook(path)
    catalog = load_catalog()
    reference = "시에라 네바다 페일 에일"
    goal = "5L 배치로 감귤 향은 더하고 쓴맛은 줄여줘. "
    def save_request(intent):
        base, request = resolve_brief(catalog, reference, goal + intent, notebook=book)
        saved = book.create_recipe(base, recipe_sketch(base, request))
        return Notebook(path).recipe_versions(saved.recipe_id)[0]

    first = save_request("각각 따로 시험하고 싶어")
    second = save_request("두 변경을 같은 배치에 적용해줘")
    assert first.draft.goal != second.draft.goal and first.draft.plan == second.draft.plan
    plan = second.draft.plan
    assert plan.count("• 시험 ") == 2 and plan.count("다른 시점의 홉과 맥아 배합은 그대로 둔다") == 2
    base = next(p for p in catalog if p.catalog_id == "sierra-nevada-pale-ale")
    ready, changes = combined_hops(second.draft, base.hop_schedule)
    assert ready == "ready" and changes == {90: Fraction("3.37"), 0: Fraction("16.48")}
    for wanted, expected, grams in [
        ("감귤 향은 더하고 레몬 향도 더해줘", "ready", {0: Fraction("16.48")}),
        ("감귤 향은 더하고 레몬 향은 줄여줘", "conflict", {}),
        ("감귤 향은 더하고 솔향은 줄여줘", "unresolved", {}),
    ]:
        draft = recipe_sketch(base, f"5L 배치로 {wanted}. 두 변경을 같은 배치에 적용해줘")
        assert combined_hops(draft, base.hop_schedule) == (expected, grams)
    # Trial only: add the combined arm using the same editable plan field available in the app.
    quantities = f"초반 홉 {float(changes[90]):.2f}g, 마지막 홉 {float(changes[0]):.2f}g"
    plan = plan.replace("\n\n시음 기록", f"\n• 추가 시험 · 두 변경 함께   {quantities}\n\n시음 기록")
    version = book.revise_recipe(second.recipe_id, second.version, replace(second.draft, plan=plan))
    assert version.version == 2

    def record(cell, day, rating):
        note = Note(DAYS[day], "가상 시험 맥주", f"가상 감귤 향 강도 {rating}/10", CELLS[cell], "같은 잔과 온도")
        assert book.link_recipe_tasting(version.recipe_id, version.version, book.save(note))

    record(0, 0, 4)
    record(1, 1, 8)
    record(2, 1, 7)
    assert interaction(read_scores(Notebook(path), version)) is None
    record(3, 0, 8)
    four = read_scores(Notebook(path), version)
    pooled = sum(sign * next(iter(row.values())) for sign, row in zip(SIGNS, four))
    assert pooled == -3 and interaction(four) is None
    record(0, 1, 6)
    reopened = Notebook(path)
    assert interaction(read_scores(reopened, version)) == 1
    assert reopened.recipe_versions(second.recipe_id) == [version, second]
    assert not reopened.recipe_tastings(second.recipe_id, second.version)
    print("Two distinct requests produce identical separate arms. Trial combined arm survives reopening.")
    print("Four generated plans: merged distinct steps, counted a duplicate once, held a conflict and a non-hop plan.")
    print("Four batches across two days: pooled contrast -3, day-adjusted contrast unresolved.")
    print("Re-tasting the control on the second day restores the known +1 contrast under a common day shift.")


def main(use_numpy):
    with TemporaryDirectory() as folder:
        replay(Path(folder) / "trial.sqlite3")
    # Identical single-change scores admit opposite conclusions about the missing fourth batch.
    singles = [{0: 4}, {0: 6}, {0: 5}]
    assert interaction([*singles, {}]) is None
    assert [interaction([*singles, {0: value}]) for value in (4, 8)] == [-3, 1]
    count = compare_layouts(use_numpy)
    print(f"Among 256 synthetic two-day layouts, the interaction is estimable in {count}.")
    if use_numpy:
        import numpy
        print(f"NumPy {numpy.__version__}: rank and least squares agree for all 256 layouts.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--numpy", action="store_true", help="check each layout with optional NumPy")
    main(parser.parse_args().numpy)
