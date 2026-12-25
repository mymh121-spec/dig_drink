import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from catalog import load_catalog
from notebook import Note, Notebook, Observation
from producer import TastingChoices, recipe_sketch, resolve_brief
from recipe_ui import ProducerPanel


class ProducerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.products = load_catalog()
        cls.ale = next(p for p in cls.products if p.catalog_id == "sierra-nevada-pale-ale")

    def test_full_reference_and_two_independent_trials(self):
        request = "시에라 네바다 페일 에일처럼 만들되 감귤 향은 더하고 쓴맛은 줄이고 싶어"
        reference, goal = resolve_brief(self.products, request, "")
        self.assertEqual(reference, self.ale)
        self.assertEqual(goal, "감귤 향은 더하고 쓴맛은 줄이고 싶어")
        draft = recipe_sketch(reference, goal)
        self.assertIn("시험 1 · 감귤 강화", draft.plan)
        self.assertIn("끓임 종료 시점", draft.plan)
        self.assertIn("시험 2 · 쓴맛 감소", draft.plan)
        self.assertIn("끓임 초반", draft.plan)
        self.assertIn("10% 줄인다", draft.plan)
        self.assertNotIn("10%", reference.recipe_summary)

    def test_alias_and_unpublished_formula_keep_the_base_and_trial_distinct(self):
        reference, goal = resolve_brief(self.products, "Redbreast Lustau", "오크 향을 줄이고 싶다")
        self.assertFalse(reference.recipe_url)
        draft = recipe_sketch(reference, goal)
        self.assertIn("공개 자료는 제품 설명", draft.plan)
        self.assertIn("90mL", draft.plan)
        self.assertIn("약한 숙성 원액 10mL", draft.plan)

    def test_ambiguous_or_unknown_reference_and_missing_change(self):
        for name, goal in (("킬호만", "오크를 줄이고 싶어"), ("없는 제품", "단맛을 줄여줘"), ("감홍로", "")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                resolve_brief(self.products, name, goal)

    def test_manual_draft_can_start_with_only_a_reference(self):
        product, goal = resolve_brief(self.products, "Sierra Nevada Pale Ale", "", require_goal=False)
        self.assertEqual((product, goal), (self.ale, ""))

    def test_volume_in_one_sentence_scales_only_documented_hop_additions(self):
        for phrase in ("5L 배치로 시에라 네바다 페일 에일처럼 감귤 향은 더하고 쓴맛은 줄여줘",
                       "시에라 네바다 페일 에일처럼 배치당 5000mL로 감귤 향은 더하고 쓴맛은 줄여줘"):
            with self.subTest(phrase=phrase):
                product, goal = resolve_brief(self.products, phrase, "")
                plan = recipe_sketch(product, goal).plan
                self.assertIn("요청한 배치 용량   5L", plan)
                self.assertIn("끓임 종료 60분 전   5.62g", plan)
                self.assertIn("대조 14.98g에서 시험 16.48g", plan)
                self.assertIn("대조 3.74g에서 시험 3.37g", plan)
        self.assertAlmostEqual(self.ale.hop_schedule.for_liters(5 * 3.785411784)[0], 2 * 28.349523125)
        self.assertNotIn("요청한 배치 용량", recipe_sketch(self.ale, "레몬즙 5mL를 넣고 싶어").plan)

    def test_unclear_batch_sizes_do_not_generate_a_scaled_recipe(self):
        for goal in ("0L 배치로 쓴맛을 줄여줘", "-2리터 배치로 감귤을 더해줘", "5~10L 배치로 쓴맛을 줄여줘",
                     "2L 배치와 4L 배치로 쓴맛을 줄여줘", "5L 배치로"):
            with self.subTest(goal=goal), self.assertRaises(ValueError):
                recipe_sketch(self.ale, goal)

    def test_fruit_range_scales_from_spirit_volume_and_sweetening_is_a_separate_trial(self):
        for quantity in ("진 500mL", "기주 50cL", "진 0.5리터"):
            with self.subTest(quantity=quantity):
                product, goal = resolve_brief(self.products, "십스미스 슬로 진처럼 " + quantity + "로 체리 향은 유지하고 덜 달게", "")
                plan = recipe_sketch(product, goal).plan
                self.assertIn("진 500mL 기준 · 슬로 열매 약 178.6~214.3g", plan)
                self.assertIn("체리 유지", plan)
                self.assertIn("달게 감소", plan)
                self.assertIn("대조 시료보다 적게", plan)
                self.assertNotIn("10%", plan)
        self.assertEqual(product.fruit_infusion.fruit_grams(350), (125, 150))
        self.assertEqual(product.fruit_infusion.fruit_grams(700), (250, 300))
        self.assertNotIn("미정", recipe_sketch(product, "기주 700mL로").plan)

    def test_target_bottles_require_input_volume_or_observed_yield(self):
        product = next(p for p in self.products if p.catalog_id == "sipsmith-sloe-gin")
        for target in ("완성된 술 500mL", "목표 완성량 500mL", "슬로 진 500mL", "500mL 병입", "5L 배치로"):
            with self.subTest(target=target):
                plan = recipe_sketch(product, target + " 단맛을 줄여줘").plan
                self.assertIn("기주 용량을 적거나", plan)
                self.assertNotIn("기준 · 슬로 열매", plan)
        plan = recipe_sketch(product, "지난번 진 700mL에서 560mL 병입했고 이번 완성량 400mL").plan
        self.assertIn("진 약 500mL 기준 · 슬로 열매 약 178.6~214.3g", plan)
        self.assertIn("입력한 지난 배치 실측", plan)
        explicit = recipe_sketch(product, "지난번 진 700mL, 병입량 560mL. 이번 진 350mL, 완성량 400mL").plan
        self.assertIn("진 350mL 기준 · 슬로 열매 약 125~150g", explicit)
        self.assertNotIn("진 약 500mL", explicit)
        increased = recipe_sketch(product, "지난 배치 기주 500mL, 병입량 750mL. 이번 완성량 300mL").plan
        self.assertIn("진 약 200mL", increased)

    def test_ambiguous_or_unmeasured_infusion_amounts_are_not_used(self):
        product = next(p for p in self.products if p.catalog_id == "sipsmith-sloe-gin")
        for goal in ("진 -3mL", "진 0mL", "기주 200mL~500mL", "기주 20cL 또는 50cL",
                     "진 300mL, 진 500mL", "지난번 기주 700mL. 이번 완성량 300mL",
                     "지난번 진 700mL, 예상 병입량 600mL. 이번 완성량 300mL"):
            with self.subTest(goal=goal), self.assertRaises(ValueError):
                recipe_sketch(product, goal)
        self.assertNotIn("기준 · 슬로 열매", recipe_sketch(product, "시럽 30mL를 넣어줘").plan)

    def test_style_reference_can_preserve_a_maker_descriptor_and_add_one_ingredient(self):
        product, goal = resolve_brief(self.products, "솔송주처럼 2.5리터 배치로 솔향은 유지하고 유자 껍질을 더해줘", "")
        draft = recipe_sketch(product, goal)
        self.assertIn("솔향 유지", draft.plan)
        self.assertIn("시험 시료에만 유자 껍질 한 가지", draft.plan)
        self.assertIn("요청한 배치 용량   2.5L", draft.plan)
        self.assertIn("투입량은 직접 확인", draft.plan)
        self.assertNotIn("캐스케이드", draft.plan)
        remove = recipe_sketch(product, "솔잎은 빼고 유자 껍질은 더해줘").plan
        self.assertIn("공통 배합 조건 · 솔잎 제외", remove)

    def test_reference_plus_ingredient_as_a_single_sentence(self):
        for label in ("시에라 네바다 페일 에일에", "시에라 네바다 페일 에일 같은 술에",
                      "시에라 네바다 페일 에일 같은 스타일로"):
            with self.subTest(label=label):
                product, goal = resolve_brief(self.products, label + " 유자 껍질을 더해줘", "")
                self.assertEqual(product, self.ale)
                self.assertEqual(goal, "유자 껍질을 더해줘")

    def test_keep_negation_and_unrecognized_change_are_not_converted_to_extra_ingredients(self):
        p = self.ale
        for goal in ("감귤은 유지하고 쓴맛은 줄여줘", "감귤은 더하지 말고 그대로 두고 쓴맛은 줄여줘"):
            plan = recipe_sketch(p, goal).plan
            self.assertIn("감귤 유지", plan)
            self.assertNotIn("감귤 강화", plan)
        unsupported = recipe_sketch(p, "더 분필 같은 느낌으로")
        self.assertIn("분필", unsupported.goal)
        self.assertIn("미정", unsupported.plan)
        self.assertNotIn("10%", unsupported.plan)

    def test_coordinated_goals_and_an_added_ingredient_get_separate_trials(self):
        draft = recipe_sketch(self.ale, "쓴맛과 단맛은 줄이고 커피 향을 더해보고 싶다")
        self.assertIn("시험 1 · 쓴맛 감소", draft.plan)
        self.assertIn("시험 2 · 단맛 감소", draft.plan)
        self.assertIn("시험 3 · 커피 강화", draft.plan)
        self.assertIn("식용 커피 추출액", draft.plan)

    def test_mixed_goals_keep_unrecognized_requests_for_manual_design(self):
        for goal, unresolved in (("감귤 향은 줄이고 얼그레이 찻잎도 더해보고 싶어", "얼그레이 찻잎도 더해보고 싶어"),
                                 ("얼그레이 찻잎을 더하고 감귤 향은 줄여줘", "얼그레이 찻잎을 더하고")):
            with self.subTest(goal=goal):
                plan = recipe_sketch(self.ale, goal).plan
                self.assertIn("시험 1 · 감귤 감소", plan)
                self.assertIn(f"목표 ‘{unresolved}’에 대응할 재료·공정은 미정", plan)
                self.assertNotIn("시험 2", plan)
        self.assertNotIn("미정", recipe_sketch(self.ale, "유자 껍질을 넣고 싶어").plan)

    def test_citrus_aroma_and_an_explicit_ingredient_have_different_trials(self):
        aroma = recipe_sketch(self.ale, "유자 향을 더하고 싶어").plan
        self.assertIn("같은 홉 품종", aroma)
        for term, goal in (("유자 껍질", "유자 껍질을 넣고 싶어"), ("레몬", "레몬을 넣어줘"),
                           ("커피 원두", "커피 원두를 추가해줘")):
            with self.subTest(goal=goal):
                plan = recipe_sketch(self.ale, goal).plan
                self.assertIn(f"시험 시료에만 {term} 한 가지", plan)
                self.assertNotIn("같은 홉 품종", plan)
        omit = recipe_sketch(self.ale, "유자 껍질을 넣지 말고 레몬즙을 넣어줘").plan
        self.assertIn("공통 배합 조건 · 유자 껍질 제외", omit)
        self.assertIn("모든 시험 배치에서 유자 껍질 투입량을 0", omit)
        self.assertIn("시험 1 · 레몬즙 강화", omit)
        self.assertIn("시험 시료에만 레몬즙 한 가지", omit)
        self.assertNotIn("꿀 강화", recipe_sketch(self.ale, "쓴맛을 바꿀 거야").plan)

    def test_local_reference_disambiguates_editions_and_keeps_the_selected_source_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            book = Notebook(Path(directory) / "demo.db")
            first = Note("2026-05", "가상 물결 진", "꽃향이 약했다.", "시연 A", "식사 전")
            second = Note("2026-05", first.drink, "꽃향이 또렷했다.", "시연 B", "식사 후")
            aid, bid = (book.save(note) for note in (first, second))
            book.save_observation(bid, Observation("구운 빵 향", "못 느꼈음"))
            book.save(Note("2026-06", "다른 술", "가상 물결 진 시연 B와 비교했다."))
            with self.assertRaises(TastingChoices) as caught:
                resolve_brief(self.products, "내 기록에서 가상 물결 진처럼 유자 껍질을 더해줘", "", notebook=book)
            self.assertEqual([r.note_id for r in caught.exception.records], [bid, aid])
            self.assertIn("시연 B", str(caught.exception))
            request = "내 시음 기록에서 가상 물결 진 시연 B처럼 꽃향은 유지하고 유자 껍질을 더해줘"
            selected, goal = resolve_brief(self.products, request, "", notebook=book)
            self.assertEqual((selected.note.drink, selected.note.edition, selected.note.tasted_on),
                             (second.drink, second.edition, second.tasted_on))
            self.assertFalse(hasattr(selected.note, "body"))
            draft = recipe_sketch(selected, goal)
            self.assertIn("꽃향 유지", draft.plan)
            self.assertIn("시험 시료에만 유자 껍질", draft.plan)
            self.assertNotIn("구운 빵", draft.plan)
            saved = book.create_recipe(selected, draft)
            self.assertEqual((saved.product_key, saved.source_kind, saved.source_url), (f"note:{bid}", "내 시음 기록", ""))
            for text in (second.edition, second.tasted_on):
                self.assertIn(text, saved.source_summary)
            for text in (second.body, second.conditions, "못 느꼈음", "구운 빵 향"):
                self.assertNotIn(text, saved.source_summary)
            book.save(replace(second, body="나중에 수정한 메모"), bid)
            revised = book.revise_recipe(saved.recipe_id, 1, replace(draft, plan="두 번째 시험"))
            reopened = Notebook(book.path)
            self.assertEqual(reopened.recipe_versions(saved.recipe_id), [revised, saved])
            self.assertEqual(revised.source_summary, saved.source_summary)
            self.assertEqual(reopened.recipe_tastings(saved.recipe_id, 1), [])

    def test_only_explicitly_linked_tasting_supplies_a_public_recipe_and_preserves_both_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            book = Notebook(Path(directory) / "demo.db")
            interest, _ = book.save_interest(self.ale)
            note = Note("2026-05-02", self.ale.korean_name, "잔에서 꽃향이 났다.", "시연 A", "식사 전")
            linked = book.save(note, interest_id=interest)
            book.save(replace(note, edition="시연 B"))
            request = f"내 기록에서 {note.drink}처럼 5L 배치로 꽃향은 유지하고 감귤 향은 더해줘"
            with self.assertRaises(TastingChoices) as found:
                resolve_brief(self.products, request, "", notebook=book)
            unlinked, reference = found.exception.records
            goal = found.exception.goal
            self.assertIsNone(unlinked.linked_product)
            self.assertEqual(unlinked.recipe_source.url, "")
            self.assertNotIn("16.48g", recipe_sketch(unlinked, goal).plan)
            self.assertEqual(reference.note_id, linked)
            draft = recipe_sketch(reference, goal)
            for detail in ("꽃향 유지", "14.98g", "16.48g", "시연 A"):
                self.assertIn(detail, draft.plan)
            saved = book.create_recipe(reference, draft)
            self.assertEqual(saved.product_key, f"note:{linked}")
            self.assertEqual((saved.source_kind, saved.source_url), ("내 시음 기록 + 공개 레시피", self.ale.recipe_url))
            for detail in (note.edition, self.ale.recipe_summary):
                self.assertIn(detail, saved.source_summary)
            for detail in (note.body, note.conditions):
                self.assertNotIn(detail, saved.source_summary)
            book.unlink_interest_tasting(interest, linked)
            current, _ = resolve_brief(self.products, f"내 기록에서 기록 {linked}번", goal, notebook=book)
            self.assertIsNone(current.linked_product)
            self.assertEqual(Notebook(book.path).recipe_versions(saved.recipe_id), [saved])

    def test_linked_product_description_supplies_no_unpublished_recipe(self):
        with tempfile.TemporaryDirectory() as directory:
            book = Notebook(Path(directory) / "demo.db")
            product = next(p for p in self.products if p.category == "위스키" and not p.recipe_url)
            interest, _ = book.save_interest(product)
            ident = book.save(Note("2026-05", "내가 적은 별명", "오크 향이 났다."), interest_id=interest)
            reference, goal = resolve_brief(self.products, f"내 기록에서 기록 {ident}번", "오크 향을 줄여줘", notebook=book)
            self.assertEqual((reference.recipe_source.kind, reference.recipe_source.url), ("내 시음 기록 + 제품 설명", product.url))
            self.assertIn("공개 자료는 제품 설명", recipe_sketch(reference, goal).plan)
            self.assertIn("숙성 원액", recipe_sketch(reference, goal).plan)
            missing, _ = resolve_brief([], f"내 기록에서 기록 {ident}번", goal, notebook=book)
            self.assertEqual(missing.recipe_source.kind, "내 시음 기록")

    def test_registered_file_can_be_a_source_and_an_unavailable_file_does_not_block_an_explicit_note(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            txt = folder / "가상 들꽃_260521_201530.txt"
            txt.write_text("꽃향이 오래 남았다.", encoding="cp949")
            original = txt.read_bytes()
            book = Notebook(folder / "demo.db")
            nid = book.save(Note("2026-04", "가상 한잔", "시음 메모"))
            book.set_recommendation_files([txt])
            selected, goal = resolve_brief(self.products, "내 기록에서 가상 들꽃처럼 꽃향은 유지해줘", "", notebook=book)
            saved = book.create_recipe(selected, recipe_sketch(selected, goal))
            self.assertEqual(txt.read_bytes(), original)
            self.assertTrue(saved.product_key.startswith("journal:"))
            self.assertIn("2026-05-21", saved.source_summary)
            self.assertNotIn(txt.name, saved.source_summary)
            self.assertIn("연결한 기록 파일", saved.source_summary)
            self.assertNotIn(str(folder), saved.source_summary)
            self.assertEqual(saved.source_url, "")
            txt.unlink()
            local, _ = resolve_brief([], f"내 기록에서 기록 {nid}번처럼 산미를 줄여줘", "", notebook=book)
            self.assertEqual(local.note_id, nid)
            self.assertEqual(Notebook(book.path).recipes(), [saved])

    def test_numbered_reply_keeps_the_inline_goal_and_shown_tasting(self):
        with tempfile.TemporaryDirectory() as directory:
            book = Notebook(Path(directory) / "demo.db")
            for edition in ("A", "B", "C", "D", "E", "F"):
                book.save(Note("2026-05", "시연 술", "솔향이 느껴졌다.", edition))
            panel = object.__new__(ProducerPanel)
            panel.notebook, panel.products = book, self.products
            panel.choices = panel.selected_tasting = None
            panel.reference, panel.change, panel.status, panel.picker = (Mock() for _ in range(4))
            panel.reference.get.return_value = "내 기록에서 시연 술처럼 유자 껍질을 더해줘"
            panel.change.get.return_value = ""
            panel.winfo_toplevel = Mock()
            with patch("recipe_ui.RecipeDialog") as editor:
                panel.propose()
                editor.assert_not_called()
                self.assertIn("1번", panel.status.set.call_args.args[0])
                panel.reference.get.return_value = "6번"
                panel.propose()
                editor.assert_not_called()
                panel.reference.get.return_value = "다음"
                panel.propose()
                self.assertIn("6번", panel.status.set.call_args.args[0])
                panel.reference.get.return_value = "이전"
                panel.propose()
                self.assertIn("1번", panel.status.set.call_args.args[0])
                panel.reference.get.return_value = "다음"
                panel.propose()
                panel.reference.get.return_value = "6번"
                panel.propose()
                args = editor.call_args.kwargs
                self.assertEqual(args["product"].note.edition, "A")
                self.assertEqual(args["draft"].goal, "유자 껍질을 더해줘")
            self.assertEqual(book.recipes(), [])

    def test_missing_or_invalid_journal_marks_a_partial_search_without_hiding_available_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            book = Notebook(root / "demo.db")
            local_id = book.save(Note("2026-06-08", "가상 물결", "사과 향이 났다."))
            bad = root / "가상_261399_123456.txt"
            bad.write_text("메모", encoding="utf-8")
            good = root / "가상 샘_260321_132001.txt"
            good.write_text("고소했다.", encoding="utf-8")
            book.set_recommendation_files([root / "누락.md", bad, good])
            for name, expected_id in (("가상 물결", local_id), ("가상 샘", None)):
                skipped = []
                ref, _ = resolve_brief(self.products, f"내 기록에서 {name}처럼 단맛은 줄여줘", "",
                                       notebook=book, skipped_files=skipped)
                self.assertEqual(ref.note_id, expected_id)
                expected = [i for i, path in enumerate(book.recommendation_files(), 1)
                            if path.resolve() != good.resolve()]
                self.assertEqual(len(expected), 2)
                self.assertEqual(skipped, expected)
                self.assertNotIn("누락", ref.recipe_source.summary)

    def test_sketch_is_only_persisted_on_save_and_tastings_link_to_a_version(self):
        with tempfile.TemporaryDirectory() as directory:
            book = Notebook(Path(directory) / "demo.sqlite3")
            draft = recipe_sketch(self.ale, "쓴맛을 줄이기")
            self.assertEqual(book.recipes(), [])
            v1 = book.create_recipe(self.ale, draft)
            ident = book.save(Note("2026-12-01", "가상 시연 배치", "쓴맛을 비교했다."))
            book.link_recipe_tasting(v1.recipe_id, 1, ident)
            v2 = book.revise_recipe(v1.recipe_id, 1, replace(draft, plan=draft.plan + "\n다음 시험량을 기록한다."))
            reopened = Notebook(book.path)
            self.assertEqual(reopened.recipe_versions(v1.recipe_id), [v2, v1])
            self.assertEqual(v1.source_url, self.ale.recipe_url)
            self.assertEqual(len(reopened.recipe_tastings(v1.recipe_id, 1)), 1)
            self.assertEqual(reopened.recipe_tastings(v1.recipe_id, 2), [])
