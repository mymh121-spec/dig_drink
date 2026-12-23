"""Synthetic tasting notes only."""

import csv
import io
import json
import unittest

from lab_data import LabSample, lab_csv, lab_json
from notebook import Note
from product_data import product_facts
from sensory import extract_sensory, requested_terms


def sample(text):
    facts = product_facts(Note("", "가상 시료", text))
    return LabSample(None, None, extract_sensory(text), facts)


class IrritationExtraction(unittest.TestCase):
    def test_common_phrases_are_irritation_not_basic_tastes(self):
        for term, phrases in {
            "매운맛": ("매운맛이 난다", "맵다", "매워요", "입안이 매웠다", "매콤했다", "매운 맛"),
            "화끈거림": ("목이 화끈거렸다", "입천장이 화끈해요", "열감이 강했다"),
            "따끔거림": ("혀가 따끔거린다", "입술이 따가웠다"),
            "얼얼함": ("혀가 얼얼했다", "얼얼해요"),
        }.items():
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    row, = extract_sensory(phrase)
                    self.assertEqual((row.term, row.stage, row.perceived), (term, "질감", "느꼈음"))
                    self.assertEqual(requested_terms(phrase), {term})

    def test_aroma_separate_from_ingredient_and_heat(self):
        item = sample("후추 향 강도 4/5. 매운맛 강도 3/5, 12초간 지속.")
        a, b = item.observations
        self.assertEqual((a.term, a.stage, a.intensity_5), ("후추", "향", 4))
        self.assertEqual((b.term, b.stage, b.intensity_5, b.duration_seconds), ("매운맛", "질감", 3, 12))
        self.assertFalse(item.facts)
        self.assertTrue(all(x.stage == "향" for x in extract_sensory("알코올 향. 매운 향. 알싸한 향.")))
        self.assertFalse(extract_sensory("원료: 고추, 정향, 생강, 계피, 산초, 후추."))

    def test_specs_and_sensations_on_same_line(self):
        item = sample("원료: 쌀, 고추, 후추 향이 났다. 알코올 20%, 알코올 자극이 강했다.")
        self.assertEqual([o.term for o in item.observations], ["후추", "알코올 자극"])
        self.assertEqual({f.field: f.values for f in item.facts},
                         {"ingredients": ("쌀", "고추"), "abv_pct": (20.0,)})
        for term in ("알코올 자극", "알콜 자극", "알코올감", "알코올자극"):
            s = sample(term + "이 강하다.")
            self.assertEqual(s.observations[0].term, "알코올 자극")
            self.assertFalse(s.facts)

    def test_expressed_origin_is_a_perception(self):
        for note, cause in [("알코올 때문에 목이 화끈거렸다", "알코올 자극"),
                            ("매운맛은 알코올 때문이다.", "알코올 자극"),
                            ("후추 자극이 강하다.", "향신료 자극"),
                            ("생강 때문에 매워요", "향신료 자극"), ("후추 특유의 매운맛", "향신료 자극")]:
            s = sample(note)
            self.assertIn(cause, [o.term for o in s.observations])
            self.assertFalse(s.facts)

    def test_negatives_and_review(self):
        for text in ("맵지 않았다", "맵진 않다", "안 매워요", "매운맛이 전혀 없다",
                     "화끈거리지 않았다", "알싸하지 않았다"):
            self.assertEqual(extract_sensory(text)[0].perceived, "못 느꼈음", text)
        self.assertEqual(extract_sensory("알코올 때문인지 매웠다")[0].quality, "확인 필요")
        self.assertEqual([o.perceived for o in extract_sensory("알코올 때문에 목이 화끈거리지 않았다.")],
                         ["못 느꼈음", "못 느꼈음"])
        self.assertEqual(extract_sensory("아마 알코올 자극인 듯")[0].quality, "확인 필요")
        alcohol, spice = extract_sensory("알코올 자극이 아닌 향신료 자극이다.")
        self.assertEqual((alcohol.quality, spice.term), ("확인 필요", "향신료 자극"))
        self.assertFalse(extract_sensory("매운 안주와 잘 어울린다. 친구는 맵다. 매운맛을 줄여줘."))
        self.assertEqual([o.perceived for o in extract_sensory("후추 향은 나지만 맵지 않았다.")],
                         ["느꼈음", "못 느꼈음"])

    def test_review_survives_both_exports_without_raw_note(self):
        s = sample("PRIVATE_SENTINEL. 매운맛 강도 2/5. 매운맛 강도 4/5.")
        out = lab_json([s])
        tab = lab_csv([s])
        self.assertNotIn("PRIVATE_SENTINEL", out + tab)
        self.assertEqual(json.loads(out)["samples"][0]["observations"][0]["perceived"], "응답 혼재")
        self.assertEqual(next(csv.DictReader(io.StringIO(tab)))["quality"], "상충")
