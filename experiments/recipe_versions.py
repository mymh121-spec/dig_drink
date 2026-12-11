"""Compare only the displayed control hop schedule in synthetic, locally saved drafts."""

import argparse
import re
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import load_catalog
from notebook import Notebook
from producer import recipe_sketch


@dataclass
class Control:
    liters: int
    grams: dict[int, Fraction]

    def per_liter(self):
        return {minute: mass / self.liters for minute, mass in self.grams.items()}


def read_control(draft, schedule):
    # Inspect this generated template only. A partial or ambiguous row makes the comparison unknown.
    block, separator, _ = draft.plan.partition("\n\n내 시험 배합안\n")
    lines = block.splitlines()
    if not separator or len(lines) < 4 or not lines[2].startswith(f"대조 배치 · {schedule.hop} ("):
        return None
    volume = re.fullmatch(r"요청한 배치 용량\s+([1-9]\d*)L", lines[1])
    if volume is None:
        return None
    grams = {}
    for line in lines[3:]:
        row = re.fullmatch(r"\s+끓임 종료 (?:(\d+)분 전|시점)\s+(\d+\.\d{2})g", line)
        if not row:
            return None
        minute = int(row[1] or 0)
        if minute in grams:
            return None
        grams[minute] = Fraction(row[2])
    if len(grams) != len(schedule.additions_oz):
        return None
    return Control(int(volume[1]), grams)


def different_steps(left, right):
    if left is None or right is None:
        return None
    # Each displayed amount in this fixture was rounded to 0.01 g.
    # Closed bounds conservatively leave a shared rounding endpoint undecided.
    half_step = Fraction(1, 200)
    margin = half_step / left.liters + half_step / right.liters
    old, new = left.per_liter(), right.per_liter()
    changed = old.keys() ^ new.keys()
    changed.update(t for t in old.keys() & new.keys() if abs(old[t] - new[t]) > margin)
    return changed


def edit_lines(draft, edits):
    lines = draft.plan.splitlines()
    for original, edited in edits:
        assert lines.count(original) == 1
        lines[lines.index(original)] = edited
    return replace(draft, plan="\n".join(lines))


def detectable_adjustments(product, controls):
    schedule = product.hop_schedule
    for percent in (0.1, 1, 10):
        detected = comparisons = 0
        for target_minute, _ in schedule.additions_oz:
            amounts = tuple((minute, oz * (1 + percent / 100) if minute == target_minute else oz)
                            for minute, oz in schedule.additions_oz)
            trial = replace(product, hop_schedule=replace(schedule, additions_oz=amounts))
            for size in controls:
                draft = recipe_sketch(trial, f"{size.liters}L 배치로 솔향을 유지해줘")
                new = read_control(draft, schedule)
                for old in controls:
                    if old.liters != size.liters:
                        changed = different_steps(old, new)
                        assert changed in (set(), {target_minute})
                        detected += bool(changed)
                        comparisons += 1
        print(f"known +{percent}% in one addition: {detected}/{comparisons} distinguishable")


def run(use_deepdiff):
    product = next(p for p in load_catalog() if p.catalog_id == "sierra-nevada-pale-ale")
    sizes = (1, 2, 3, 5, 10, 20)
    drafts = [recipe_sketch(product, f"{volume}L 배치로 솔향을 유지해줘") for volume in sizes]
    base = drafts[sizes.index(5)]
    early = "  끓임 종료 90분 전   3.74g"
    late = "  끓임 종료 시점   14.98g"
    cases = (
        ("redistribute", edit_lines(base, [(early, early.replace("3.74", "3.24")),
                                           (late, late.replace("14.98", "15.48"))]), {90, 0}),
        ("timing", edit_lines(base, [(early, early.replace("90분", "80분"))]), {80, 90}),
        ("reordered", edit_lines(base, [(early, "@swap@"), (late, early), ("@swap@", late)]), set()),
        ("missing mass", edit_lines(base, [(early, early.replace("3.74g", "미정"))]), None),
        ("ambiguous minute", edit_lines(base, [(early, early.replace("90분", "60분"))]), None),
        ("different trial", recipe_sketch(product, "5L 배치로 감귤 향을 더해줘"), set()),
    )
    schedule = product.hop_schedule
    with TemporaryDirectory() as folder:
        path = Path(folder) / "versions.sqlite3"
        book = Notebook(path)
        version = book.create_recipe(product, drafts[0])
        all_drafts = drafts + [draft for _, draft, _ in cases]
        for draft in all_drafts[1:]:
            version = book.revise_recipe(version.recipe_id, version.version, draft)
        stored = [v.draft for v in reversed(Notebook(path).recipe_versions(version.recipe_id))]
        assert stored == all_drafts
        # A counterexample to calling two overlapping rounded ranges the "same recipe."
        alternate = replace(schedule, additions_oz=tuple(
            (minute, oz + 0.0001 if minute == 90 else oz) for minute, oz in schedule.additions_oz))
        goal = drafts[sizes.index(10)].goal
        different_input = recipe_sketch(replace(product, hop_schedule=alternate), goal)
        original = book.create_recipe(product, drafts[sizes.index(10)])
        assert schedule.for_liters(10)[90] != alternate.for_liters(10)[90]
        assert different_input == original.draft
        assert book.revise_recipe(original.recipe_id, original.version, different_input) == original
        print("two distinct source quantities: same rendered 10 L draft and version")
    controls = [read_control(draft, schedule) for draft in stored]
    scaled = controls[:len(sizes)]
    assert all(c and c.liters == size for c, size in zip(scaled, sizes))
    raw = normalized = count = 0
    if use_deepdiff:
        import deepdiff
        print(f"DeepDiff {deepdiff.__version__}")
    for left, right in combinations(scaled, 2):
        raw_change = left.grams != right.grams
        normalized_change = left.per_liter() != right.per_liter()
        if use_deepdiff:
            assert bool(deepdiff.DeepDiff(left.grams, right.grams)) == raw_change
            assert bool(deepdiff.DeepDiff(left.per_liter(), right.per_liter())) == normalized_change
        raw += raw_change
        normalized += normalized_change
        count += 1
        assert different_steps(left, right) == set()
    print(f"{count} scaled pairs: absolute grams flagged {raw}, exact g/L flagged {normalized}, "
          "changes beyond rounding bounds 0")
    reference = scaled[sizes.index(5)]
    for (name, draft, expected), actual in zip(cases, controls[len(sizes):]):
        changed = different_steps(reference, actual)
        assert changed == expected, (name, changed)
        if name in ("redistribute", "timing"):
            assert sum(reference.grams.values()) == sum(actual.grams.values())
        if name == "different trial":
            assert draft.plan.partition("내 시험 배합안")[2] != base.plan.partition("내 시험 배합안")[2]
        print(f"{name}: control hop changes {sorted(changed) if changed is not None else 'unknown'}")
    detectable_adjustments(product, scaled)
    print(f"{len(stored)} saved versions verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deepdiff", action="store_true", help="compare with optional DeepDiff")
    run(parser.parse_args().deepdiff)
