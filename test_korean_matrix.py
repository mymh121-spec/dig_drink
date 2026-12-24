"""Generated Korean regression sentences. Coverage checks, not real-world accuracy."""

import csv
import io
import json
import unittest

from lab_data import LabSample, lab_csv, lab_json
from notebook import Note
from product_data import product_facts
from sensory import extract_sensory


def cases():
    for term in ("감귤", "후추", "생강", "계피", "꿀", "캐러멜", "솔잎", "복숭아", "오크", "바닐라",
                 "정향", "사과", "레몬", "홉", "청포도", "맥아", "바나나", "시나몬", "시트러스", "풋사과"):
        canonical = {"솔잎": "솔향", "시나몬": "계피", "시트러스": "감귤", "풋사과": "청사과"}.get(term, term)
        for stage in ("향", "맛"):
            for particle in ("은", "이"):
                for predicate, flag in (
                    ("분명하게 느껴졌다", "느꼈음"), ("약했다", "느꼈음"), ("강하지 않았다", "느꼈음"),
                    ("전혀 안 난다", "못 느꼈음"), ("나지 않았다", "못 느꼈음"), ("거의 느껴지지 않았다", "못 느꼈음"),
                    ("안 느껴졌다", "못 느꼈음"), ("없었다", "못 느꼈음"), ("전혀 못 느꼈다", "못 느꼈음"),
                    ("잘 모르겠다", "잘 모르겠음"), ("없진 않다", "잘 모르겠음")):
                    yield f"{term} {stage}{particle} {predicate}.", canonical, stage, flag, None
            for rating in range(6):
                yield f"{term} {stage} 강도 {rating}/5.", canonical, stage, "느꼈음", rating
    for term in ("매운맛", "알싸함", "화끈거림", "따끔거림", "얼얼함", "칼칼함", "알코올 자극", "향신료 자극"):
        for prefix in ("", "처음에 ", "마신 뒤 ", "입안에서 "):
            for phrase, flag in (("이 강했다", "느꼈음"), ("이 없었다", "못 느꼈음"),
                                 ("은 전혀 안 난다", "못 느꼈음"), ("은 잘 모르겠다", "잘 모르겠음")):
                yield prefix + term + phrase, term, "질감", flag, None
    for noun in ("목", "입안", "입술"):
        for form, term in (("따갑다", "따끔거림"), ("화끈거렸다", "화끈거림"), ("얼얼했다", "얼얼함"),
                           ("칼칼하다", "칼칼함"), ("맵다", "매운맛")):
            for particle in ("이", "은"):
                for adverb, flag in (("조금", "느꼈음"), ("전혀 안", "못 느꼈음")):
                    yield f"{noun}{particle} {adverb} {form}.", term, "질감", flag, None


class KoreanMatrix(unittest.TestCase):
    def test_generated_phrases_and_both_serializers(self):
        expected = list(cases())
        self.assertEqual(len({s for s, *_ in expected}), len(expected))
        samples = []
        errors = []
        for text, term, stage, flag, score in expected:
            obs = extract_sensory(text)
            actual = [(o.term, o.stage, o.perceived, o.intensity_5) for o in obs]
            if actual != [(term, stage, flag, score)]:
                errors.append((text, actual))
            samples.append(LabSample(None, None, obs))
        self.assertFalse(errors, (len(errors), errors[:5]))
        rows = list(csv.DictReader(io.StringIO(lab_csv(samples, demo=True))))
        payload = json.loads(lab_json(samples, demo=True))["samples"]
        self.assertGreater(len(expected), 1200)
        for case, row, record in zip(expected, rows, payload, strict=True):
            for item in (row, record["observations"][0]):
                self.assertEqual((item["term"], item["stage"], item["perceived"]), case[1:4], case[0])

    def test_ingredients_negation_is_local(self):
        for name in ("생강", "후추", "계피", "고추", "정향", "산초", "화자오"):
            for verb in ("넣지 않는다", "넣지 않았다", "넣지는 않았다", "안 넣었다", "사용하지 않는다", "첨가하지 않는다"):
                particle = "을" if (ord(name[-1]) - ord("가")) % 28 else "를"
                text = f"{name}{particle} {verb}. 매운맛이 강하다."
                self.assertFalse(product_facts(Note("", "", text)), text)
                self.assertEqual([o.term for o in extract_sensory(text)], ["매운맛"], text)
        for text in ("생강을 넣지 않았고 쌀을 넣었다.", "원료: 쌀, 생강 무첨가."):
            self.assertEqual(product_facts(Note("", "", text))[0].values, ("쌀",))

    def test_contrast_companions_and_outside_food(self):
        rows = extract_sensory("후추 향은 안 나지만 목이 칼칼하다. 친구는 맵다.")
        self.assertEqual([(r.term, r.perceived) for r in rows],
                         [("후추", "못 느꼈음"), ("칼칼함", "느꼈음")])
        self.assertEqual(extract_sensory("매운 안주를 먹어서 맵게 느껴졌다.")[0].quality, "확인 필요")
        self.assertFalse(extract_sensory("칼칼함을 줄여줘. 맵지 않았으면 좋겠다."))

    def test_local_negation_without_space_and_attribution(self):
        for text in ("목은 안맵고 입술은 따갑다.", "목은 안 맵고 입술은 따갑다."):
            self.assertEqual([(r.term, r.perceived) for r in extract_sensory(text)],
                             [("매운맛", "못 느꼈음"), ("따끔거림", "느꼈음")])
        self.assertFalse(extract_sensory("후추는 전혀 안 들어갔다."))
        self.assertEqual(extract_sensory("칼칼한 향")[0].stage, "향")
        self.assertEqual([r.term for r in extract_sensory("알코올 때문에 목이 칼칼하다.")],
                         ["알코올 자극", "칼칼함"])
        self.assertEqual([r.perceived for r in extract_sensory("목이 칼칼하고 입안은 안따갑다.")],
                         ["느꼈음", "못 느꼈음"])
