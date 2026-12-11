"""Offline producer trial for substituting one Cascade addition in a public pale ale recipe."""

import argparse
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from catalog import HopSchedule, Product, load_catalog
from notebook import Note, Notebook
from producer import recipe_sketch


AHA = "https://homebrewersassociation.org/homebrew-recipe/nearly-nirvana-pale-ale/"
HAAS = "https://hopsconnect.com/wp-content/uploads/2025/"


@dataclass(frozen=True)
class Lot:
    code: str
    crop: int
    form: str
    alpha: float
    source: str
    oil_ml_per_100g: float | None = None


LEAF = Lot("26-ID108-017", 2026, "홀콘", 8.4,
           "https://cdn.shopify.com/s/files/1/0365/4598/6693/files/Cascade_26-ID108-017.pdf?v=1791848892")
FIRST = Lot("PE03108", 2024, "T90 펠릿", 6.6, HAAS + "02/2024-Cascade-PE03108.pdf", 0.7)
SECOND = Lot("PE03154", 2024, "T90 펠릿", 6.6, HAAS + "01/2024-Cascade-PE03154.pdf", 1.2)
LOTS = {lot.code: lot for lot in (LEAF, FIRST, SECOND)}


@dataclass(frozen=True)
class Reference:
    product: Product
    alpha: float | None
    form: str


def references():
    brewery = next(p for p in load_catalog() if p.catalog_id == "sierra-nevada-pale-ale")
    aha = Product(name="Nearly Nirvana Pale Ale", korean_name="니얼리 너바나 페일 에일",
                  producer="Chris P. Frey", country="미국", category="맥주", evidence="홈브루 배합",
                  tags=(), url=AHA, checked_on="2026-12-11", recipe_url=AHA,
                  recipe_summary="원문 작성자가 최근 사용한 캐스케이드 홀콘의 알파산은 5.5%.",
                  hop_schedule=HopSchedule("캐스케이드 홀콘 홉", 5, ((75, 1), (60, 1), (15, 1), (5, 1))))
    return {"brewery": Reference(brewery, None, "홀콘"), "aha": Reference(aha, 5.5, "홀콘")}


def substitution(reference, lot, liters, addition, change="match"):
    """Compare one early bittering or last aroma addition; other additions keep their original lot."""
    if not math.isfinite(liters) or liters <= 0:
        raise ValueError("배치 용량은 0보다 큰 유한한 수로 입력해 주세요.")
    grams = reference.product.hop_schedule.for_liters(liters)
    minute = max(grams) if addition == "early" else min(grams)
    original = grams[minute]
    if not math.isfinite(original) or original <= 0:
        raise ValueError("홉 투입량을 계산할 수 있는 배치 용량을 입력해 주세요.")
    if addition == "last":
        return minute, original, None, "향 비교용 마지막 투입은 원문 무게를 대조값으로 보관한다."
    if reference.alpha is None:
        return minute, original, None, "참고 배합의 알파산 미확인. 원문 무게만 표시한다."
    if lot.form != reference.form:
        return minute, original, None, "홉 형태가 달라 같은 이용률을 가정한 환산을 보류한다."
    target = 0.90 if change == "reduce10" else 1.0
    reason = ("이 투입분의 알파산 질량을 10% 줄이는 시험값." if change == "reduce10"
              else "이 투입분의 알파산 질량을 맞춘 시험값.")
    return minute, original, original * (reference.alpha / lot.alpha) * target, reason


def report(reference, lot, liters, addition, change="match"):
    minute, original, adjusted, reason = substitution(reference, lot, liters, addition, change)
    target = f" → 시험 {adjusted:.2f}g" if adjusted is not None else ""
    reference_alpha = f"{reference.alpha:g}%" if reference.alpha is not None else "미확인"
    timing = f"끓임 종료 {minute}분 전" if minute else "끓임 종료 시점"
    lines = [
        f"참고 배합 · {reference.product.name} · {liters:g}L · 기준 알파산 {reference_alpha}",
        reference.product.recipe_url,
        f"선택한 원료 · Cascade · {lot.crop}년 · {lot.form} · 로트 {lot.code} · 알파산 {lot.alpha:g}%",
        lot.source,
        f"{timing} · 원문 부피 환산 {original:.2f}g{target}",
        reason,
        "이번 비교는 선택한 한 시점에만 적용한다. 다른 투입분은 원래 로트와 무게를 유지한다.",
    ]
    if lot.oil_ml_per_100g is not None:
        lines.append(f"성적서의 총 오일 · {lot.oil_ml_per_100g:g}mL/100g")
    return "\n".join(lines)


def check_app(refs):
    official, aha = refs["brewery"], refs["aha"]
    goals = [f"5L 배치로 이번 캐스케이드 홉 알파산 {value}%로 바꾸고 쓴맛을 줄여줘" for value in (6.6, 8.4)]
    drafts = [recipe_sketch(official.product, g) for g in goals]
    assert drafts[0].goal != drafts[1].goal and drafts[0].plan == drafts[1].plan
    assert "3.74g에서 시험 3.37g" in drafts[0].plan
    assert substitution(official, LEAF, 5, "early")[2] is None
    assert substitution(aha, LEAF, 5, "last")[2] is None
    assert substitution(aha, FIRST, 5, "early")[2] is None
    assert FIRST.alpha == SECOND.alpha and FIRST.oil_ml_per_100g != SECOND.oil_ml_per_100g
    minute, original, adjusted, _ = substitution(aha, LEAF, 5, "early")
    assert minute == 75 and f"{original:.2f}" == "7.49" and f"{adjusted:.2f}" == "4.90"
    reduced = substitution(aha, LEAF, 5, "early", "reduce10")[2]
    assert f"{reduced:.2f}" == "4.41" and math.isclose(reduced * LEAF.alpha / (original * aha.alpha), 0.9)
    mass_only = original * 0.90
    assert f"시험 {mass_only:.2f}g" in recipe_sketch(aha.product, goals[1]).plan
    overshoot = (mass_only * LEAF.alpha / (original * aha.alpha) - 1) * 100
    print(f"협회 배합에 앱의 10% 무게 감소만 적용하면 {mass_only:.2f}g, 이 투입분의 알파산 질량은"
          f" 종전보다 {overshoot:.1f}% 증가. 알파산 질량을 10% 줄일 때는 {reduced:.2f}g.")

    with TemporaryDirectory() as folder:
        book = Notebook(Path(folder) / "fiction.sqlite3")
        base = recipe_sketch(aha.product, "5L 배치로 감귤 향을 유지해줘")
        v1 = book.create_recipe(aha.product, base)
        detail = report(aha, LEAF, 5, "early")
        v2 = book.revise_recipe(v1.recipe_id, v1.version, replace(base, plan=base.plan + "\n\n" + detail))
        note = book.save(Note("2026-12-11", "가상 로트 비교 시료", "쓴맛의 차이는 아직 판단하기 어렵다."))
        book.link_recipe_tasting(v2.recipe_id, v2.version, note)
        reopened = Notebook(book.path)
        new, old = reopened.recipe_versions(v1.recipe_id)
        assert new.source_url == old.source_url == AHA and detail in new.draft.plan and LEAF.code not in old.draft.plan
        assert not reopened.recipe_tastings(old.recipe_id, old.version)
        assert [i for i, _ in reopened.recipe_tastings(new.recipe_id, new.version)] == [note]
    print("기존 앱의 6.6%·8.4% 요청은 같은 시험량 3.37g. 로트 시험안과 가상 시음을 해당 버전에서 재확인.")


def check_brauhaus(module, reference):
    """Check whether the same-form mass correction preserves one modelled IBU contribution."""
    js = """
const fs = require('fs');
const library = require(process.argv[1]);
const jobs = JSON.parse(fs.readFileSync(0, 'utf8'));
const values = jobs.map(({method, sg, liters, minutes, alpha, grams, form}) =>
  new library.Spice({aa: alpha, weight: grams / 1000, time: minutes, form})
    .bitterness(method, sg, liters));
process.stdout.write(JSON.stringify(values));
"""
    jobs = []
    for method in ("tinseth", "rager"):
        for liters in (2, 5, 20):
            minute, grams, adjusted, _ = substitution(reference, LEAF, liters, "early")
            reduced = substitution(reference, LEAF, liters, "early", "reduce10")[2]
            for sg in (1.040, 1.050, 1.060):
                for alpha, weight in ((reference.alpha, grams), (LEAF.alpha, grams),
                                      (LEAF.alpha, adjusted), (LEAF.alpha, reduced)):
                    jobs.append(dict(method=method, sg=sg, liters=liters, minutes=minute,
                                     alpha=alpha, grams=weight, form="whole"))
    # Also expose the package's form assumption with otherwise identical inputs.
    jobs.extend([dict(jobs[0], form=form) for form in ("whole", "pellet")])
    raw = subprocess.run(["node", "-e", js, str(module.resolve())], input=json.dumps(jobs), text=True,
                         capture_output=True, timeout=15, check=True)
    results = json.loads(raw.stdout)
    assert len(results) == len(jobs)
    for i in range(0, len(jobs) - 2, 4):
        baseline, unchanged_mass, adjusted_mass, reduced_mass = results[i:i+4]
        assert baseline > 0 and math.isclose(unchanged_mass / baseline, LEAF.alpha / reference.alpha)
        assert math.isclose(baseline, adjusted_mass, rel_tol=1e-10)
        assert math.isclose(reduced_mass, baseline * 0.9, rel_tol=1e-10)
    assert math.isclose(results[-1] / results[-2], 1.15)
    print(f"Brauhaus · 두 모델과 세 배치 용량·세 가정 비중에서 {(len(jobs) - 2) // 4}개 조합 일치."
          " 같은 입력에서 이 버전의 펠릿 계수는 홀콘의 1.15배.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--reference", choices=("brewery", "aha"), default="brewery")
    cli.add_argument("--lot", choices=LOTS, default=LEAF.code)
    cli.add_argument("--liters", default=5, type=float)
    cli.add_argument("--addition", choices=("early", "last"), default="early")
    cli.add_argument("--change", choices=("match", "reduce10"), default="match",
                     help="keep or reduce the early addition's alpha-acid mass by 10 percent")
    cli.add_argument("--check", action="store_true", help="replay the comparison in a temporary notebook")
    cli.add_argument("--brauhaus", type=Path, help="path to an isolated installation of brauhaus 1.1.1")
    args = cli.parse_args()
    if args.addition == "last" and args.change != "match":
        cli.error("알파산 질량 감소 시험은 초반 투입분에서 선택해 주세요.")
    refs = references()
    try:
        print(report(refs[args.reference], LOTS[args.lot], args.liters, args.addition, args.change))
    except ValueError as error:
        cli.error(str(error))
    if args.check:
        check_app(refs)
    if args.brauhaus:
        check_brauhaus(args.brauhaus, refs["aha"])
