"""Check printed hop quantities against explicitly annotated producer requests."""

import argparse
import operator
import re
from decimal import Decimal

from catalog import load_catalog
from producer import recipe_sketch


# The scope, relation and bounds are human annotations, independent of the app's text parser.
# A stage is minutes before the end of the boil. None as a bound means the control quantity.
CASES = [
    ("마지막 홉 양은 그대로 두고 감귤 향만 더해줘", 0, "=", None),
    ("초반 홉은 그대로 두고 감귤 향은 더해줘", 90, "=", None),
    ("홉 총량은 그대로 두고 쓴맛은 줄여줘", "total", "=", None),
    ("홉 총량을 늘리지 말고 쓴맛은 줄여줘", "total", "<=", None),
    ("마지막 홉을 줄이지 말고 감귤 향은 줄여줘", 0, ">=", None),
    ("마지막 홉을 늘리지 말고 감귤 향을 줄여줘", 0, "<=", None),
    ("마지막 홉은 15g 이하로 하고 감귤 향은 더해줘", 0, "<=", "15"),
    ("마지막 홉은 17g 이하로 하고 감귤 향은 더해줘", 0, "<=", "17"),
    ("초반 홉은 3.5g 이상으로 두고 쓴맛은 줄여줘", 90, ">=", "3.5"),
    ("초반 홉은 3.37g 이상으로 두고 쓴맛은 줄여줘", 90, ">=", "3.37"),
    ("마지막 홉은 16.48g 이하로 하고 감귤 향은 더해줘", 0, "<=", "16.48"),
    ("홉 총량을 늘리지 말고 감귤 향은 더하고 쓴맛은 줄여줘", "total", "<=", None),
]

BASE = re.compile(r"  끓임 종료 (?:(\d+)분 전|시점)\s+([\d.]+)g")
CHANGE = re.compile(r"• 시험 (\d+) · .+?\s+끓임 (?:초반\(종료 (\d+)분 전\)|종료 시점)의 .+?"
                    r" 대조 ([\d.]+)g에서 시험 ([\d.]+)g으로")
COMPARE = {"=": operator.eq, "<=": operator.le, ">=": operator.ge}


def centigrams(text):
    scaled = Decimal(text) * 100
    if scaled != scaled.to_integral_value():
        raise ValueError(f"이 실험은 0.01g 단위로 표시한 양을 다룹니다. {text}")
    return int(scaled)


def read_schedule(plan):
    control = {}
    trials = []
    for line in plan.splitlines():
        base = BASE.fullmatch(line)
        if base:
            control[int(base[1] or 0)] = centigrams(base[2])
        if line.startswith("• 시험 "):
            change = CHANGE.match(line)
            if not change:
                raise ValueError(f"홉 한 시점의 변경량을 확인할 수 없습니다. {line}")
            stage = int(change[2] or 0)
            assert control[stage] == centigrams(change[3])
            # Each trial changes a single addition relative to the original control.
            trial = control.copy()
            trial[stage] = centigrams(change[4])
            trials.append(trial)
    assert len(control) == 4 and trials
    return control, trials


def quantity(schedule, scope):
    return sum(schedule.values()) if scope == "total" else schedule[scope]


def solver_accepts(kiwi, schedule, scope, relation, limit):
    solver = kiwi.Solver()
    stages = {m: kiwi.Variable(str(m)) for m in schedule}
    for m, amount in schedule.items():
        solver.addConstraint(stages[m] == amount)
    try:
        solver.addConstraint(COMPARE[relation](quantity(stages, scope), limit))
    except kiwi.UnsatisfiableConstraint:
        return False
    return True


def test_reallocation(kiwi, ale):
    control, [aroma_trial] = read_schedule(recipe_sketch(ale, "5L 배치로 감귤 향만 더해줘").plan)
    increase = aroma_trial[0] - control[0]
    assert increase > 0
    for allow_transfer in (False, True):
        solver = kiwi.Solver()
        amounts = {m: kiwi.Variable(str(m)) for m in control}
        for stage, variable in amounts.items():
            solver.addConstraint(variable >= 0)
            if stage == 0:
                solver.addConstraint(variable == aroma_trial[stage])
            elif stage != 30 or not allow_transfer:
                solver.addConstraint(variable == control[stage])
        try:
            solver.addConstraint(sum(amounts.values()) == sum(control.values()))
        except kiwi.UnsatisfiableConstraint:
            assert not allow_transfer
            print("총량 고정, 마지막 홉 증가, 다른 투입량 고정 · 동시 충족 불가")
        else:
            assert allow_transfer
            solver.updateVariables()
            assert amounts[30].value() == control[30] - increase
            print(f"30분 전 홉에서 옮기도록 명시한 경우 · "
                  f"30분 전 {control[30]/100:.2f} → {amounts[30].value()/100:.2f}g, "
                  f"마지막 {control[0]/100:.2f} → {aroma_trial[0]/100:.2f}g")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--solver", action="store_true", help="also validate with installed kiwisolver")
    args = parser.parse_args()
    kiwi = None
    if args.solver:
        try:
            import kiwisolver as kiwi
        except ModuleNotFoundError as error:
            if error.name != "kiwisolver":
                raise
            parser.error("--solver에는 별도 환경의 kiwisolver가 필요합니다.")
        print("kiwisolver", kiwi.__version__)

    ale = next(p for p in load_catalog() if p.catalog_id == "sierra-nevada-pale-ale")
    allowed = rejected = 0
    for goal, scope, relation, bound in CASES:
        control, trials = read_schedule(recipe_sketch(ale, "5L 배치로 " + goal).plan)
        limit = quantity(control, scope) if bound is None else centigrams(bound)
        outcomes = []
        for trial in trials:
            accepted = COMPARE[relation](quantity(trial, scope), limit)
            if kiwi:
                assert solver_accepts(kiwi, trial, scope, relation, limit) == accepted
            if accepted:
                allowed += 1
            else:
                rejected += 1
            outcomes.append("충족" if accepted else "위반")
        print(f"{goal} · {', '.join(outcomes)}")
    print(f"요청 {len(CASES)}개 · 제시된 시험 {allowed + rejected}개 · 수량 조건 충족 {allowed}, 위반 {rejected}")
    if kiwi:
        test_reallocation(kiwi, ale)


if __name__ == "__main__":
    main()
