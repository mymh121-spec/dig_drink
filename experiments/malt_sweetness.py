"""Check a malt adjustment, perceived sweetness, and DotBeer batch measurements separately."""

import argparse
from contextlib import closing
from dataclasses import dataclass, replace
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from catalog import load_catalog
from notebook import Note, Notebook, Observation
from producer import recipe_sketch, resolve_brief


def remaining_caramel(total_g, original_g, *, chosen_g=None):
    """Apply the app's one-percentage-point trial, or an explicitly chosen smaller reduction."""
    if total_g <= 0 or not 0 <= original_g <= total_g:
        raise ValueError("총 맥아와 캐러멜 맥아의 무게를 확인하세요.")
    target = original_g - total_g / Decimal(100) if chosen_g is None else chosen_g
    return target if 0 <= target < original_g else None


def tasting_trial(folder):
    products = load_catalog()
    base = "시에라 네바다 페일 에일처럼 단맛을 줄여줘"
    product, goal = resolve_brief(products, base + ". 내 배합은 총 맥아 1kg에 캐러멜 맥아 5g이야", "")
    book = Notebook(folder / "sample.db")
    version = book.create_recipe(product, recipe_sketch(product, goal))
    assert "총 맥아의 1%p 낮추고" in version.draft.plan
    total = Decimal(1000)
    assert remaining_caramel(total, Decimal(80)) == 70
    assert remaining_caramel(total, Decimal(5)) is None
    assert remaining_caramel(total, Decimal(10)) == 0
    trial_g = remaining_caramel(total, Decimal(5), chosen_g=Decimal("2.5"))
    assert trial_g == Decimal("2.5")
    trial_plan = (f"대조 A · 총 맥아 {total}g 중 캐러멜 맥아 5g\n"
                  f"시험 B · 캐러멜 맥아 {trial_g}g, 기본 맥아 {5 - trial_g}g 추가\n"
                  "같은 조건에서 두 배치의 단맛과 선호를 각각 기록한다.")
    revised = book.revise_recipe(version.recipe_id, version.version, replace(version.draft, plan=trial_plan))
    print("총 맥아 1kg에서 80g → 70g. 5g 사용 시 1%p 감소 보류. 2.5g을 직접 고르면 계산 가능.")

    # Fictional observations from two samples. Both tasted sweet and were liked.
    notes = []
    for name in ("대조 A", "시험 B"):
        note = Note("2026-10-20", "가상 페일 에일", "단맛이 느껴졌고 좋았다.", name, "같은 온도")
        note_id = book.save(note)
        book.link_recipe_tasting(revised.recipe_id, revised.version, note_id)
        book.save_observation(note_id, Observation("단맛", "느꼈음", "좋았음"))
        notes.append(note_id)
    stored = Notebook(book.path)
    [row] = stored.compare_flavors(*notes)
    assert row.descriptor == "단맛" and row.first == row.second
    assert stored.recipe_versions(version.recipe_id) == [revised, version]
    assert not stored.recipe_tastings(version.recipe_id, version.version)
    assert {n for n, _ in stored.recipe_tastings(revised.recipe_id, revised.version)} == set(notes)
    print("두 시음 모두 '단맛 · 느꼈음 · 좋았음'. 어느 쪽이 덜 달았는지는 미기록.")
    # Each question refers to this tasting pair. NULL is unanswered, distinct from an explicit tie.
    with closing(sqlite3.connect(stored.path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE sweetness_comparisons(
            note_a INTEGER REFERENCES notes(id) NOT NULL, note_b INTEGER REFERENCES notes(id) NOT NULL,
            less_sweet TEXT CHECK(less_sweet IN ('A','B','차이 없음','모르겠음')),
            preferred TEXT CHECK(preferred IN ('A','B','차이 없음','모르겠음')),
            PRIMARY KEY(note_a, note_b), CHECK(note_a <> note_b))""")
        db.execute("INSERT INTO sweetness_comparisons(note_a,note_b) VALUES (?,?)", notes)
        read = "SELECT less_sweet, preferred FROM sweetness_comparisons WHERE note_a=? AND note_b=?"
        assert db.execute(read, notes).fetchone() == (None, None)
        db.execute("UPDATE sweetness_comparisons SET less_sweet='B' WHERE note_a=? AND note_b=?", notes)
        assert db.execute(read, notes).fetchone() == ("B", None)
        db.execute("UPDATE sweetness_comparisons SET preferred='A' WHERE note_a=? AND note_b=?", notes)
    with closing(sqlite3.connect(stored.path)) as db:
        assert db.execute(read, notes).fetchone() == ("B", "A")
    assert stored.compare_flavors(*notes) == [row]
    print("별도 비교 응답을 다시 열면 ‘덜 단 쪽 B · 더 좋았던 쪽 A’. 각각의 원래 시음 응답도 보존.")


@dataclass(frozen=True)
class BatchGravity:
    batch_number: str
    expected_fg: dict
    measured_og: dict | None
    measured_fg: dict | None
    reported_attenuation: dict | None

    @classmethod
    def read(cls, batch):
        return cls(batch["batch_number"], batch["expected_final_gravity"], batch.get("measured_original_gravity"),
                   batch.get("measured_final_gravity"), batch.get("computed_attenuation"))

    def sg_attenuation(self):
        if not self.measured_og or not self.measured_fg:
            return None
        if any(reading["unit"] != "sg" for reading in (self.measured_og, self.measured_fg)):
            return None
        og, fg = (Decimal(str(reading["value"])) for reading in (self.measured_og, self.measured_fg))
        if og <= 1:
            return None
        return (100 * (og - fg) / (og - 1)).quantize(Decimal("0.1"))


def dotbeer_trial(checkout, folder):
    scripts = checkout.resolve() / "scripts"
    sys.path.insert(0, str(scripts))
    try:
        from jsonc_parser.parser import JsoncParser
    finally:
        sys.path.pop(0)
    examples = checkout / "examples" / "recipes"

    def validate(*paths):
        return subprocess.run([sys.executable, "-X", "utf8", "-B", str(scripts / "validate.py"), *map(str, paths)],
                              capture_output=True, text=True, encoding="utf-8", timeout=45)

    checked = validate(examples)
    assert checked.returncode == 0 and "WARNING:" not in checked.stdout, checked.stdout + checked.stderr
    batches = {}
    for path in sorted(examples.glob("*.beer")):
        document = JsoncParser.parse_file(str(path))
        for index, recipe in enumerate(document["DotBeer"]["recipes"]):
            for batch in recipe["brew_logs"]:
                row = BatchGravity.read(batch)
                key = (path.stem, index, row.batch_number)
                assert key not in batches, key
                batches[key] = row
                if key == ("GermanPilsColdCrash", 0, "L-07"):
                    lager = document
                    lager_batch = batch
    assert len(batches) == 3
    pale = batches["AmericanPaleAle", 0, "2026-014"]
    pils = batches["GermanPilsColdCrash", 0, "L-07"]
    saison = batches["DrySaisonSubUnityFG", 0, "S-3"]
    assert pale.expected_fg == {"value": 1.011, "unit": "sg"} and pale.measured_fg == {"value": 1.010, "unit": "sg"}
    assert pale.sg_attenuation() == Decimal(str(pale.reported_attenuation["value"])) == Decimal("80.4")
    assert pils.expected_fg == {"value": 1.009, "unit": "sg"} and pils.measured_fg is None and pils.sg_attenuation() is None
    assert saison.measured_fg == {"value": -0.5, "unit": "plato"} and saison.sg_attenuation() is None
    assert saison.reported_attenuation == {"value": 103.4, "unit": "%"}
    print("공식 예제 3건: 페일 에일 목표/실측 구분, 필스 실측 없음, 세종 −0.5 °P·보고값 103.4% 보존.")

    # Only a disposable copy gets a fictional new reading. Keep the source's planned fields.
    lager_batch["measured_final_gravity"] = {"value": 1.012, "unit": "sg"}
    output = folder / "edited.beer"
    output.write_text(json.dumps(lager, ensure_ascii=False), encoding="utf-8")
    checked = validate(output)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    [recipe] = JsoncParser.parse_file(str(output))["DotBeer"]["recipes"]
    [reread] = map(BatchGravity.read, recipe["brew_logs"])
    assert reread.expected_fg == pils.expected_fg and reread.measured_fg == {"value": 1.012, "unit": "sg"}
    assert reread.sg_attenuation() is None

    # What if all we actually know is the batch, date and two readings?
    minimal = {"batch_number": "trial-1", "brew_date": "2026-10-03",
               "measured_original_gravity": {"unit": "sg", "value": 1.050},
               "measured_final_gravity": {"unit": "sg", "value": 1.012}}
    lager["DotBeer"]["recipes"][0]["brew_logs"] = [minimal]
    output.write_text(json.dumps(lager, ensure_ascii=False), encoding="utf-8")
    checked = validate(output)
    assert checked.returncode == 1 and "expected_final_gravity" in checked.stdout, checked.stdout + checked.stderr
    print("필스 사본에 가상 실측값을 추가해 공식 검증·재읽기 통과. 날짜·번호·OG·FG만 있는 배치는 내보내기 보류.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dotbeer", type=Path, help="DotBeer 검증기와 공식 예제가 들어 있는 로컬 체크아웃")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        tasting_trial(folder)
        if args.dotbeer:
            dotbeer_trial(args.dotbeer, folder)
