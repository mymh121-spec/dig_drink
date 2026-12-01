import unittest

from demo import demo_notebook
from notebook import FlavorSummary, Note, Observation, TastingEvidence, perception_groups


class FlavorConditionsTests(unittest.TestCase):
    def test_only_clear_perceptions_are_grouped_once_with_original_evidence_in_order(self):
        descriptor = "구운 보리"

        def evidence(note_id, *observations):
            note = Note("2026-05", "가상 에일", f"시음 {note_id} 원문", f"배치 {note_id}")
            return TastingEvidence(note_id, note, observations)

        yes = Observation(descriptor, "느꼈음", "아쉬웠음",
                          "시연용 공개 설명", "https://example.org/ale")
        no = Observation(descriptor, "못 느꼈음", "좋았음")
        unassessed = Observation(descriptor)
        unsure = Observation(descriptor, "잘 모르겠음")
        first = evidence(81, unassessed, yes, yes)
        second = evidence(10, no)
        third = evidence(55, yes, Observation(descriptor, "느꼈음", "좋았음"))
        fourth = evidence(7, unassessed, no)
        unresolved = (evidence(80, unassessed), evidence(42, unsure),
                      evidence(25, yes, no), evidence(20, unsure, yes), evidence(5))
        ordered = (first, unresolved[0], second, third, *unresolved[1:], fourth)
        summary = FlavorSummary(descriptor, ordered, {"느꼈음": 2, "못 느꼈음": 2}, {})
        self.assertEqual(perception_groups(summary), {
            "느꼈음": (first, third),
            "못 느꼈음": (second, fourth),
        })

    def test_empty_summary_retains_both_empty_groups(self):
        summary = FlavorSummary("시연용 향", (), {}, {})
        self.assertEqual(perception_groups(summary), {"느꼈음": (), "못 느꼈음": ()})

    def test_disposable_demo_shows_two_different_conditions_for_the_same_drink(self):
        with demo_notebook() as notebook:
            summaries = {item.descriptor: item for item in notebook.flavor_summary()}
            pine = perception_groups(summaries["솔향"])
            [detected] = pine["느꼈음"]
            [not_detected] = pine["못 느꼈음"]
            self.assertEqual(detected.note.drink, not_detected.note.drink)
            self.assertEqual((detected.note.edition, not_detected.note.edition),
                             ("시연 배치 A", "시연 배치 B"))
            self.assertTrue(detected.note.conditions)
            self.assertTrue(not_detected.note.conditions)
            self.assertNotEqual(detected.note.conditions, not_detected.note.conditions)

            citrus = perception_groups(summaries["감귤"])
            self.assertEqual([item.note_id for item in citrus["느꼈음"]],
                             [not_detected.note_id, detected.note_id])
            self.assertEqual(citrus["못 느꼈음"], ())
            self.assertTrue(all(ob.descriptor == "솔향" for item in (detected, not_detected)
                                for ob in item.observations))


if __name__ == "__main__":
    unittest.main()
