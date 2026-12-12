"""Check if feedback about a pear turns a barrel or batch into a flavor goal.

python -m experiments.pear_terms [--kiwi]
"""
import argparse
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

from experiments.review_coverage import fixture, MALT, YES, NO, EMPTY
from notebook import Notebook
import producer


# Each expected tuple specifies only the requested pear flavor changes, in order.
CASES = {
    "향미": {
        "배 향은 더 강하게": ("강화",),
        "배향을 그대로 유지해줘": ("유지",),
        "배 맛은 줄여줘": ("감소",),
        "배맛을 더 또렷하게": ("강화",),
        "배의 향은 그대로 두고 단맛만 줄여줘": ("유지",),
        "말린 배 향을 줄여줘": ("감소",),
        "서양배 향을 더 강하게": ("강화",),
        "배 풍미를 줄여줘": ("감소",),
    },
    "다른 뜻": {
        "배치는 그대로 두고 단맛만 줄여줘": (),
        "배합 비율을 유지하고 싶어": (),
        "배럴 향은 더 강하게": (),
        "다음 배치에서는 더 달게": (),
        "원두의 배전 정도는 더 낮게": (),
        "생산량만 두 배로 늘려줘": (),
        "양을 2배 늘려줘": (),
        "재배 환경은 그대로 두고 산미는 줄여줘": (),
    },
    "한 문장에 두 뜻": {
        "배 향은 그대로 두고 배치 양은 늘려줘": ("유지",),
        "배럴은 그대로 두고 배 향만 줄여줘": ("감소",),
        "다음 배치에서 배 맛을 더 강하게": ("강화",),
        "배합을 유지하고 배 풍미를 더 강하게": ("강화",),
    },
}
PEAR = re.compile(r"(?<!\w)(배)(?:의)?\s*(?:향|맛|풍미)")


def explicit(text):
    return {m.start(1) for m in PEAR.finditer(text)}


def boundary_filter(allowed):
    # Only change what the existing parser sees. Keep the request and the tasting intact.
    original = producer._changes

    def filtered(clause, flavors, ingredients):
        keep = allowed(clause)
        masked = "".join("□" if ch == "배" and i not in keep else ch for i, ch in enumerate(clause))
        return original(masked, flavors, ingredients)

    return patch.object(producer, "_changes", filtered)


def directions(draft):
    return tuple(re.findall(r"^• .*? · 배 (\S+)", draft.plan, re.M))


def evaluate(book, ident, rules):
    ref, _ = producer.resolve_brief([MALT], f"내 기록에서 기록 {ident}번", "배 향은 그대로", notebook=book)
    assert ref.feedback == [("배", YES, EMPTY)]
    for status in (YES, NO, EMPTY):
        changed = replace(ref, feedback=[("배", status, EMPTY)])
        assert directions(producer.recipe_sketch(changed, "배럴 향은 더 강하게")) == ("강화",)
    assert not directions(producer.recipe_sketch(replace(ref, feedback=[]), "배럴 향은 더 강하게"))
    for label, rule in rules.items():
        matched, failed = [], []
        with boundary_filter(rule) if rule else nullcontext():
            for group, cases in CASES.items():
                correct = 0
                for text, expected in cases.items():
                    draft = producer.recipe_sketch(ref, text)
                    assert text == draft.goal and "□" not in draft.plan
                    if directions(draft) == expected:
                        correct += 1
                    else:
                        failed.append(text)
                matched.append(f"{group} {correct}/{len(cases)}")
            if rule == explicit:
                assert failed == ["서양배 향을 더 강하게"]
                mixed = producer.recipe_sketch(ref, "배 향은 그대로 두고 배치 양은 늘려줘")
                assert directions(mixed) == ("유지",) and "배치 양은 늘려줘" in mixed.plan
                other = producer.recipe_sketch(ref, "배치는 그대로 두고 단맛만 줄여줘")
                assert not directions(other) and "단맛 감소" in other.plan
        print(label, " · ".join(matched), "· 불일치", len(failed))
        if rule:
            print("  ", failed)
    goal = "배럴 향은 더 강하게"
    before = producer.recipe_sketch(ref, goal)
    with boundary_filter(explicit):
        after = producer.recipe_sketch(ref, goal)
    assert directions(after) == () and "미정" in after.plan
    for draft in (before, after):
        saved = book.create_recipe(ref, draft)
        version, = Notebook(book.path).recipe_versions(saved.recipe_id)
        assert version.draft == draft and version.product_key == f"note:{ident}"
        print(next(line.split("   ")[0] for line in draft.plan.splitlines() if line.startswith("•")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kiwi", action="store_true")
    options = {"현재 앱": None, "향미 표현 확인": explicit}
    if parser.parse_args().kiwi:
        from kiwipiepy import Kiwi

        analyzer = Kiwi(num_workers=1)

        def nouns(text):
            return {t.start for t in analyzer.tokenize(text) if t.form == "배" and t.tag == "NNG"}

        options["Kiwi 일반명사"] = nouns
    with TemporaryDirectory() as tmp:
        notebook = Notebook(Path(tmp) / "demo.sqlite3")
        evaluate(notebook, fixture(notebook)["배만 평가"], options)
