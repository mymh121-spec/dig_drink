"""Offline tests for the analysis export. All notebooks and notes are synthetic."""

import csv
import io
import json
import tempfile
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from app import App
from catalog import load_catalog
from demo import demo_notebook
from discovery import PrivateTastingStore
from freellmapi import private_input
from lab_data import LabSample, lab_csv, lab_json, save_samples
from lab_ui import LabDialog, extraction_request
from notebook import Note, Notebook, Observation
from product_data import FIELDS, ProductFact, product_facts
from sensory import Sensation, extract_sensory


def facts(text, name="", edition=""):
    return {row.field: row for row in product_facts(Note("", name, text, edition))}


def parse(text):
    return list(csv.DictReader(io.StringIO(text, newline="")))


class VocabularyTests(unittest.TestCase):
    def test_mixed_product_and_tasting_sentences(self):
        from experiments.extraction_quality import comparisons
        for number, kind, expected, actual in comparisons():
            with self.subTest(number=number, kind=kind):
                self.assertEqual(expected, actual)

    def test_spice_names_ranges_and_serving_sizes_are_not_observations(self):
        self.assertFalse(extract_sensory("원료: 고추, 정향, 회향, 생강."))
        for text in ("도수 42%~46%.", "도수 40에서 45도.", "용량 0.5L-1L.", "숙성 10 ~ 12년."):
            self.assertFalse(facts(text), text)
        self.assertEqual(facts("위스키 40%, 시음 온도 18도, 한 잔 20mL.")["abv_pct"].values, (40,))
        self.assertNotIn("volume_ml", facts("위스키 40%, 시음 온도 18도, 한 잔 20mL."))

    def test_independent_specs_survive_dashes_pours_and_negative_tasting_clauses(self):
        for text in ("도수 43% - 700mL, 자몽 향이 강했다.", "위스키 43%, 700mL에서 30mL 한 잔.",
                     "도수 43%, 용량 700mL, 사과 향은 강하지 않았다.",
                     "도수 43%, 용량 700mL, 사과 향은 아마 강했던 듯."):
            with self.subTest(text=text):
                rows = facts(text)
                self.assertEqual(rows["abv_pct"], facts("도수 43%.")["abv_pct"])
                self.assertEqual(rows["volume_ml"], facts("용량 700mL.")["volume_ml"])
        self.assertFalse(facts("숙성 10~12 years old. 용량 33cL에서 0.5L."))
        self.assertFalse(facts("도수 43%가 아니었다."))

    def test_new_terms_across_stages(self):
        rows = extract_sensory("향: 농향형, 청포도와 장미\n맛: 카카오, 헤이즐넛, 쌉싸름함\n"
                               "N: 라벤더, sea breeze, iodine, leather\nP: maple syrup, 토피, 버터스카치\n"
                               "F: cedar, 숯, smoke. 크리미함과 점성.")
        self.assertEqual([row.term for row in rows], [
            "농향형", "청포도", "장미", "카카오", "헤이즐넛", "쓴맛", "라벤더", "해풍", "요오드", "가죽",
            "메이플 시럽", "토피", "버터스카치", "삼나무", "숯", "스모키", "크리미함", "점성"])
        self.assertEqual((rows[2].stage, rows[4].stage, rows[14].stage, rows[-1].stage), ("향", "맛", "여운", "질감"))

    def test_aliases_are_normalized_before_direct_feedback_and_negation(self):
        a, b = extract_sensory("민트 향이 좋았다. 접착제 냄새는 못 느꼈다.", [("박하", "느꼈음", "좋았음")])
        self.assertEqual((a.term, a.quality), ("민트", "직접 평가"))
        self.assertEqual((b.term, b.stage, b.perceived), ("접착제", "향", "못 느꼈음"))

    def test_conflicting_numbers_and_direct_overrides_are_flagged(self):
        a, b, c = extract_sensory("토피 향 강도 1/5. 토피 향 강도 4/5. 감귤 향은 좋았다. 아마 해풍이 강한 듯.",
                                  [("감귤", "못 느꼈음", "미평가")])
        self.assertEqual((a.quality, a.intensity_5), ("상충", None))
        self.assertEqual((b.quality, b.perceived, b.preference), ("상충", "못 느꼈음", "미평가"))
        self.assertEqual(c.quality, "확인 필요")
        self.assertEqual(extract_sensory("탄산감은 모르겠다.")[0].quality, "확인 필요")

    def test_recipe_words_do_not_become_sensations_or_vice_versa(self):
        text = ("원재료: 보리, 호밀, 꿀. 버번 캐스크 숙성 후 셰리 캐스크 피니시. "
                "향: 코코넛, 아몬드. 맛: 사과와 초콜릿.")
        self.assertEqual([o.term for o in extract_sensory(text)], ["코코넛", "아몬드", "사과", "초콜릿"])
        self.assertEqual(facts(text)["ingredients"].values, ("보리", "호밀", "꿀"))
        self.assertEqual(facts("셰리 향이 좋았다. 달콤한 꿀과 호밀 향. 오크와 바닐라 맛."), {})
        self.assertFalse(extract_sensory("Ex-bourbon casks. Sherry cask finish."))
        self.assertFalse(facts("셰리 캐스크를 썼으면 좋겠다. 오크 캐스크를 쓰고 싶다."))


class ProductTests(unittest.TestCase):
    def test_korean_labels_units_maturation_and_finish(self):
        rows = facts("원산지: 스코틀랜드 / 주종: 싱글 몰트 위스키 / 알코올 43.5% / 용량 70cL\n"
                     "원재료: 보리, 맥아. 14년 숙성. 버번 캐스크에서 숙성 후 올로로소 쉐리 캐스크 피니시. 단식 증류.",
                     edition="빈티지 2018")
        self.assertEqual({k: v.display for k, v in rows.items()},
                         dict(category="위스키", country="영국", abv_pct="43.5", volume_ml="700",
                              ingredients="보리 | 맥아", age_months="168", casks="버번", finish_casks="올로로소 셰리",
                              processes="단식 증류", vintage="2018"))
        self.assertEqual(rows["vintage"].sources, ("제품 표기",))

    def test_compact_and_english_specs(self):
        for text, category, alcohol, volume in [("위스키 43% 700ml", "위스키", 43, 700),
                                                ("소주 20도, 360ml", "소주", 20, 360),
                                                ("미국산 럼 40도, 750mL", "럼", 40, 750)]:
            f = facts(text)
            self.assertEqual((f["category"].values[0], f["abv_pct"].values[0], f["volume_ml"].values[0]),
                             (category, alcohol, volume))
        r = facts("ABV 43% vol 0.7 L. Aged 12 years. Ex-bourbon casks. Sherry cask finish. Double distilled.")
        self.assertEqual((r["volume_ml"].display, r["age_months"].display, r["processes"].display),
                         ("700", "144", "이중 증류"))
        self.assertEqual((r["casks"].display, r["finish_casks"].display), ("버번", "셰리"))
        self.assertEqual(facts("최소 18개월 숙성")["min_age_months"].values, (18,))

    def test_materials_and_origin_in_prose_have_distinct_roles(self):
        text = ("스코틀랜드산 싱글 몰트 위스키다. 도수는 46도, 용량은 700ml이고 보리와 호밀로 만들었다. "
                "버번 캐스크에서 12년간 숙성한 뒤 올로로소 셰리 캐스크에서 6개월 피니시했다.")
        data = facts(text)
        self.assertEqual(data["ingredients"].values, ("보리", "호밀"))
        self.assertEqual((data["country"].display, data["category"].display), ("영국", "위스키"))
        self.assertEqual(data["finish_casks"].values, ("올로로소 셰리",))
        self.assertFalse(extract_sensory(text))
        self.assertNotIn("country", facts("미국산 홉과 보리로 만든 맥주."))
        self.assertEqual(facts("원료: 쌀과 솔잎, 향은 사과.")["ingredients"].values, ("쌀", "솔잎"))

    def test_no_implicit_age_vintage_dose_or_serving_temperature(self):
        self.assertFalse(facts("시음 온도 15도에서 30mL 마셨다. 2025년 7월 1일 시음. 할인 30%.", "테스트 14", "배치 2024"))
        self.assertNotIn("abv_pct", facts("원재료: 맥아 92%, 캐러멜 맥아 8%."))
        self.assertNotIn("age_months", facts("빈티지 2015년산"))

    def test_review_decisions_and_missing_values(self):
        rows = facts("도수 43%. 도수 45%. 용량 -500ml. 아마 버번 캐스크인 듯. 최소 10년 숙성.")
        self.assertEqual([rows[k].status for k in ("abv_pct", "volume_ml", "casks", "min_age_months")],
                         ["상충", "범위 오류", "추정", "자동 추출"])
        sample = LabSample(None, None, (), tuple(rows.values()))
        (out,) = parse(lab_csv([sample]))
        self.assertEqual((out["row_type"], out["term"], out["min_age_months"]), ("product", "", "120"))
        for k in ("abv_pct", "volume_ml", "casks"):
            self.assertEqual(out[k], "")
            self.assertEqual(out[k + "_status"], rows[k].status)
        self.assertEqual(facts("도수 101%")["abv_pct"].status, "범위 오류")
        self.assertEqual(facts("도수 43%", "가상 43%")["abv_pct"].status, "자료 일치")
        ages = facts("최소 12년 숙성. 8년 숙성.")
        self.assertEqual((ages["age_months"].status, ages["min_age_months"].status), ("상충", "상충"))


class AnalysisIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.marker = "PRIVATE_SENTINEL_3817"
        self.book = Notebook(self.home / "temp.db")
        self.catalog = {p.catalog_id: p for p in load_catalog()}
        blocker = patch("http.client.HTTPConnection.request", side_effect=AssertionError("unexpected network call"))
        blocker.start()
        self.addCleanup(blocker.stop)

    def previews(self, catalog=None):
        return PrivateTastingStore(self.book).lab_previews(self.catalog.values() if catalog is None else catalog)

    def test_csv_command_respects_other_tasting_actions(self):
        self.assertTrue(extraction_request("시음 데이터를 CSV 파일로 만들어줘"))
        self.assertTrue(extraction_request("내 시음 기록을 csv로 변환해 주세요"))
        self.assertFalse(extraction_request("시음 기록 저장해줘"))
        self.assertFalse(extraction_request("마셔보니 생강 향이 강해. CSV로 저장해줘"))

    def test_batch_requires_a_unique_match_and_v1_does_not_change(self):
        p = self.catalog["kilchoman-comraich"]
        link, _ = self.book.save_interest(p)
        for label in ("배치 1", "Batch No. 2", "배치 99", "", "배치 1 · 캐스크 101"):
            self.book.save(Note("2025-10", self.marker, "사과 향.", label), interest_id=link)
        previews = self.previews()
        samples = [row.sample for row in previews]
        self.assertEqual([len(p.references) for p in previews], [2, 2, 1, 1, 1])
        rows = parse(lab_csv(samples))
        self.assertEqual([r["abv_pct"] for r in rows], ["55.5", "55.3", "", "", ""])
        self.assertEqual([r["casks"] for r in rows], ["버번 | 올로로소 셰리", "버번", "", "", ""])
        self.assertEqual((rows[0]["abv_pct_source"], rows[0]["abv_pct_status"]), ("출시판 자료", "카탈로그"))
        self.assertEqual(lab_json(samples), lab_json([replace(s, facts=()) for s in samples]))

    def test_exact_name_only_and_no_false_title_inference(self):
        gin = self.catalog["sipsmith-sloe-gin"]
        whisky = self.catalog["tamnavulin-sherry-cask"]
        for name in (gin.name, whisky.korean_name, whisky.korean_name[:3]):
            self.book.save(Note("2025-11", name, "사과 향."))
        samples = [row.sample for row in self.previews()]
        a, b, c = parse(lab_csv(samples))
        self.assertEqual((a["category"], a["category_source"], a["processes"]), ("리큐르", "제품명 일치", "침출"))
        self.assertEqual((b["casks"], b["finish_casks"]), ("버번", "셰리"))
        self.assertFalse(c["country"])
        self.assertTrue(all(s.category is None for s in samples))
        dup = replace(whisky, catalog_id="duplicate")
        self.assertFalse(self.previews([whisky, dup])[1].references)

    def test_disjoint_ingredient_lists_are_not_merged_into_a_recipe(self):
        gin = self.catalog["kyro-gin"]
        link, _ = self.book.save_interest(gin)
        self.book.save(Note("2025-10", gin.name, "원재료: 쌀, 누룩. 꿀 향."), interest_id=link)
        (row,) = parse(lab_csv([self.previews()[0].sample]))
        self.assertEqual((row["ingredients"], row["ingredients_status"]), ("", "확인 필요"))
        self.assertEqual(row["ingredients_source"], "연결 제품 | 메모")
        self.assertEqual(row["term"], "꿀")

    def test_all_catalog_products_and_releases_are_serializable(self):
        for p in self.catalog.values():
            link, _ = self.book.save_interest(p)
            self.book.save(Note("2025-10", p.korean_name, "향: 바닐라"), interest_id=link)
            for release in p.releases:
                self.book.save(Note("2025-10", p.name, "향: 바닐라", release.label), interest_id=link)
        rows = parse(lab_csv(p.sample for p in self.previews()))
        for row in rows:
            self.assertTrue(row["category"] and row["country"])
            self.assertEqual(row["category_status"], "카탈로그")
            self.assertNotIn("상충", row.values())
        self.assertIn("120", [r["min_age_months"] for r in rows])
        self.assertIn("캐스케이드 홉", " ".join(r["ingredients"] for r in rows))

    def test_csv_selection_zero_missing_and_private_metadata(self):
        note = Note("2025-07-01", "=SUM(1,2)" + self.marker,
                    "원재료: 쌀, " + self.marker + ". 향: 라임 강도 0/5, 선호도 3/5. 여운: 0초.",
                    "배치 A " + self.marker, self.marker)
        ident = self.book.save(note)
        self.book.save_observation(ident, Observation(self.marker, "느꼈음", "좋았음"))
        self.book.save(replace(note, tasted_on="2025-07-02"))
        self.book.save(replace(note, edition="배치 B"))
        samples = [r.sample for r in self.previews()]
        before = self.book.path.read_bytes()
        output = save_samples(self.home / "lab", samples, as_csv=True, draft=True)
        self.assertTrue(output.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r\r\n", output.read_bytes())
        text = output.read_text(encoding="utf-8-sig")
        self.assertTrue(private_input(text.splitlines()[1]))
        self.assertTrue(private_input(output.name))
        self.assertEqual(before, self.book.path.read_bytes())
        for private in (self.marker, "SUM", "2025-07", "배치 A", "원재료:", "라임 강도", "시음일", "temp.db"):
            self.assertNotIn(private, text)
        rows = parse(text)
        self.assertEqual([r["sample"] for r in rows], list("112233"))
        self.assertEqual([r["batch_group"] for r in rows], list("111122"))
        self.assertEqual((rows[0]["intensity_5"], rows[0]["duration_seconds"], rows[1]["duration_seconds"]),
                         ("0", "", "0"))
        self.assertEqual((rows[0]["draft"], rows[0]["demo"], rows[0]["ingredients"]), ("1", "0", "쌀"))
        self.assertEqual(parse(lab_csv([samples[-1]]))[0]["batch_group"], "1")

    def test_reject_unsafe_values_before_creating_a_directory(self):
        directory = self.home / "lab"
        sample = LabSample(None, 1, (Sensation("민트", "향"),))
        valid = ProductFact("country", ("한국",), ("메모",), "자동 추출")
        for fact in (replace(valid, field="=URL()"), replace(valid, values=("=NOW()",)),
                     replace(valid, status=self.marker), replace(valid, sources=(self.marker,)),
                     replace(valid, field="abv_pct", values=(True,))):
            with self.assertRaises(ValueError):
                save_samples(directory, [replace(sample, facts=(fact,))], as_csv=True)
        with self.assertRaises(ValueError):
            save_samples(directory, [replace(sample, observations=(Sensation("=1+1", "향"),))], as_csv=True)
        with self.assertRaises(ValueError):
            save_samples(directory, [], as_csv=True)
        self.assertFalse(directory.exists())
        with self.assertRaises(ValueError):
            save_samples(Path(__file__).parent, [sample], as_csv=True)

    def test_csv_dialog_preview_and_review_selection(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        app = App(root, self.book, demo=True)
        note = Note("2025-05", self.marker, "주종: 맥주. 도수 4%. 도수 7%. 향: 민트.")
        ident = self.book.save(note)
        self.book.save(Note("2025-06", "다른 시료", "사과 향."))
        self.book.save(Note("2025-07", "제조 정보만", "원재료: 호밀, 보리. 3회 증류."))
        app.load_note(ident, note)
        app.request_text.set("내 시음 기록을 CSV로 내보내줘")
        app.ask_for_drink()
        window, = (w for w in root.winfo_children() if isinstance(w, LabDialog))
        window.withdraw()
        self.assertEqual(window.tabs.tab(window.tabs.select(), "text"), "저장할 CSV")
        self.assertFalse((self.home / "lab").exists())
        window.select_all()
        window.render()
        self.assertEqual(len(parse(window.csv_text.get("1.0", "end-1c"))), 3)
        self.assertEqual(len(json.loads(window.json_text.get("1.0", "end-1c"))["samples"]), 2)
        window.select_review()
        window.render()
        preview = window.csv_text.get("1.0", "end-1c")
        self.assertEqual(len(window.products.get_children()), 2)
        self.assertEqual(parse(preview)[0]["abv_pct_status"], "상충")
        self.assertNotIn(self.marker, preview)
        with patch("lab_ui.messagebox.showinfo"):
            window.csv_button.invoke()
        saved, = (self.home / "lab").glob("*.dig-drink-lab.csv")
        self.assertEqual(saved.read_text(encoding="utf-8-sig"), preview)
        window.listing.selection_set("2")
        window.render()
        self.assertTrue(window.save_button.instate(["disabled"]))
        self.assertTrue(window.csv_button.instate(["!disabled"]))
        window.destroy()

    def test_demo_csv_cleans_up_on_close(self):
        with demo_notebook() as book:
            previews = PrivateTastingStore(book).lab_previews(self.catalog.values())
            samples = [p.sample for p in previews if p.label.drink == "가상 물결 에일"]
            output = save_samples(book.path.parent / "lab", samples, as_csv=True, demo=True)
            rows = parse(output.read_text(encoding="utf-8-sig"))
            self.assertEqual([r["duration_seconds"] for r in rows if r["term"] == "쓴맛"], ["18", "9"])
            self.assertEqual([(r["abv_pct"], r["abv_pct_status"]) for r in rows if r["term"] == "쓴맛"],
                             [("5.4", "자동 추출"), ("", "추정")])
            self.assertTrue(all(r["processes"] == "상면 발효" for r in rows))
            self.assertTrue(all(r["demo"] == "1" and r["draft"] == "0" for r in rows))
            self.assertTrue(set(FIELDS) <= set(rows[0]))
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
