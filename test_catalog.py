import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from catalog import Product, Release, load_catalog, match_preferences, matching_releases, search_products
from notebook import FlavorSummary, Note, Notebook, Observation
from taste_profile import FlavorCounts


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.gin = Product(
            name="Myrö Sample Gin", korean_name="가상 들꽃 진", producer="Straße Works",
            country="핀란드", category="진", evidence="호밀과 허브가 들어가고 귤껍질과 솔잎 향이 난다.",
            tags=("호밀", "자작나무 잎"), flavor_tags=("귤껍질", "솔잎"),
            url="https://example.org/only-in-url",
            checked_on="2026-11-09",
        )
        self.beer = replace(
            self.gin, name="Ridge Sample Ale", korean_name="가상 바위 에일",
            producer="Ridge Works", category="맥주", evidence="맥아를 썼고 헤이즐넛처럼 고소한 향이 난다.",
            tags=("맥아",), flavor_tags=("헤이즐넛",), url="https://example.org/ale",
        )
        self.other_gin = replace(
            self.gin, name="Meadow Sample Gin", korean_name="가상 연못 진",
            producer="Meadow Lab", country="인도", evidence="향신료를 사용했고 후추처럼 알싸한 여운이 있다.",
            tags=("향신료",), flavor_tags=("후추",), url="https://example.org/sample-gin",
        )
        self.products = [self.gin, self.beer, self.other_gin]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "catalog.json"

    def write_data(self, data):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def product_with_releases(self):
        first = Release(label="Batch Alpha", event="생산 종료", when="2019",
                        details="버번 캐스크 숙성", identifiers=("C-17", "Lot-X"),
                        url="https://example.org/hidden-alpha", checked_on="2026-10-27")
        second = Release(label="Batch Beta", event="한정 재출시", when="2024-02-29",
                         details="셰리 피니시", identifiers=("C-23",),
                         url="https://example.org/hidden-beta", checked_on="2026-10-28")
        return replace(self.gin, catalog_id="sample-gin", releases=(second, first))

    def test_legacy_utf8_json_preserves_full_products_and_source_fields(self):
        records = [asdict(product) for product in self.products]
        for record in records:
            del record["catalog_id"]
            del record["recipe_url"]
            del record["recipe_summary"]
            del record["releases"]
            del record["flavor_tags"]
            del record["ingredient_tags"]
            del record["traditional_liquor_source"]
        self.write_data(records)
        legacy_products = load_catalog(self.path)
        self.assertCountEqual(legacy_products, [replace(p, flavor_tags=()) for p in self.products])
        self.assertEqual(search_products(legacy_products, "자작나무 잎"), [replace(self.gin, flavor_tags=())])
        preference = FlavorSummary("자작나무 잎", (), {}, {"좋았음": 1})
        self.assertEqual(match_preferences(legacy_products, [preference]), [])
        original_key = self.gin.key
        records[0]["url"] = "https://example.org/new-source"
        self.write_data(records)
        updated = next(product for product in load_catalog(self.path) if product.name == self.gin.name)
        self.assertEqual(updated.key, original_key)

    def test_explicit_id_survives_label_changes_but_blank_and_duplicate_ids_are_rejected(self):
        record = asdict(self.gin)
        record["catalog_id"] = "sample-gin"
        self.write_data([record])
        [product] = load_catalog(self.path)
        self.assertEqual(product.catalog_id, "sample-gin")
        self.assertEqual(product.key, replace(product, name="Sample Summer Gin").key)
        for blank in ("", "   "):
            self.write_data([{**record, "catalog_id": blank}])
            with self.subTest(blank=blank), self.assertRaises(ValueError):
                load_catalog(self.path)
        self.write_data([record, {**asdict(self.beer), "catalog_id": "sample-gin"}])
        with self.assertRaises(ValueError):
            load_catalog(self.path)

    def test_traditional_liquor_classification_requires_a_domestic_product_and_source_url(self):
        domestic = {**asdict(self.gin), "country": "대한민국", "catalog_id": "example"}
        for source, country in ((True, "한국"), ("file:///tmp/ref", "한국"), ("https://example.org/source", "핀란드")):
            with self.subTest(source=source, country=country):
                self.write_data([{**domestic, "traditional_liquor_source": source, "country": country}])
                with self.assertRaises(ValueError):
                    load_catalog(self.path)

    def test_hop_schedule_requires_a_sourced_beer_and_unique_positive_additions(self):
        record = {**asdict(self.beer), "catalog_id": "sample-beer", "recipe_url": "https://example.org/recipe",
                  "recipe_summary": "가상 공개 배합"}
        schedule = {"batch_us_gallons": 5, "hop": "가상 홉", "additions_oz": [[0, 2], [90, 0.5]]}
        self.write_data([{**record, "hop_schedule": schedule}])
        self.assertEqual(load_catalog(self.path)[0].hop_schedule.additions_oz, ((90, 0.5), (0, 2)))
        for fields, change in (({"category": "진"}, {}), ({"recipe_url": "", "recipe_summary": ""}, {}),
                               ({}, {"batch_us_gallons": 0}), ({}, {"additions_oz": [[0, 2], [0, 1]]}),
                               ({}, {"additions_oz": [[2, True]]}), ({}, {"hop": " "})):
            self.write_data([{**record, **fields, "hop_schedule": {**schedule, **change}}])
            with self.subTest(fields=fields, change=change), self.assertRaises(ValueError):
                load_catalog(self.path)

    def test_fruit_infusion_requires_a_source_and_valid_weight_interval(self):
        source = {**asdict(self.gin), "catalog_id": "sample-infusion", "category": "리큐르",
                  "recipe_url": "https://example.org/infusion", "recipe_summary": "가상 공개 배합"}
        amounts = {"base": "진", "fruit": "과실", "base_ml": 700, "fruit_min_g": 250, "fruit_max_g": 300}
        self.write_data([{**source, "fruit_infusion": amounts}])
        self.assertEqual(load_catalog(self.path)[0].fruit_infusion.fruit_grams(350), (125, 150))
        for fields, change in (({"category": "진"}, {}), ({"recipe_url": "", "recipe_summary": ""}, {}),
                               ({}, {"fruit": " "}), ({}, {"base_ml": 0}), ({}, {"fruit_min_g": 301}),
                               ({}, {"fruit_min_g": True}), ({}, {"fruit_max_g": "300"})):
            self.write_data([{**source, **fields, "fruit_infusion": {**amounts, **change}}])
            with self.subTest(fields=fields, change=change), self.assertRaises(ValueError):
                load_catalog(self.path)

    def test_malformed_json_and_invalid_records_are_rejected(self):
        self.path.write_text("[", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_catalog(self.path)
        good = asdict(self.gin)
        del good["catalog_id"]
        missing = good.copy()
        del missing["evidence"]
        invalid_values = [
            {"name": " "}, {"producer": 17}, {"tags": []}, {"tags": "귤껍질"},
            {"tags": [" "]}, {"tags": [42]}, {"url": "file:///sample"},
            {"url": "https:///missing-host"}, {"checked_on": "2026-02-30"},
        ]
        invalid_documents = [good, ["invalid row"], [missing]]
        invalid_documents.extend([{**good, **fields}] for fields in invalid_values)
        for data in invalid_documents:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.write_data(data)
                load_catalog(self.path)

    def test_query_terms_can_match_separate_fields_and_ignore_accents_and_width(self):
        query = "ＭＹＲＯ 들꽃 STRASSE 핀란드 진 호밀 귤껍질 솔잎"
        self.assertEqual(search_products(self.products, query), [self.gin])
        self.assertEqual(search_products(self.products, "Myrö\t  들꽃\n솔잎"), [self.gin])
        self.assertEqual(search_products(self.products, "myro 헤이즐넛"), [])

    def test_recipe_requires_an_http_source_and_a_summary_together(self):
        record = asdict(replace(self.beer, catalog_id="sample-ale"))
        source = "https://example.org/recipe"
        for url, summary in ((source, "가상의 배합"), ("", "")):
            self.write_data([{**record, "recipe_url": url, "recipe_summary": summary}])
            [product] = load_catalog(self.path)
            self.assertEqual((product.recipe_url, product.recipe_summary), (url, summary))
            self.assertEqual(product.key, "id:sample-ale")
        for url, summary in ((source, " "), ("", "배합"), ("file:///a", "배합"),
                             ("https:///recipe", "배합"), ("https://bad host/a", "배합"),
                             ("https://example.org:99999/recipe", "배합"),
                             (None, ""), (source, 42)):
            with self.subTest(url=url, summary=summary), self.assertRaises(ValueError):
                self.write_data([{**record, "recipe_url": url, "recipe_summary": summary}])
                load_catalog(self.path)

    def test_country_and_category_apply_as_independent_exact_filters(self):
        self.assertCountEqual(search_products(self.products), self.products)
        self.assertCountEqual(search_products(self.products, country="핀란드"), [self.gin, self.beer])
        self.assertCountEqual(search_products(self.products, category="진"), [self.gin, self.other_gin])
        self.assertEqual(search_products(self.products, "향신료", country="인도", category="진"),
                         [self.other_gin])
        self.assertEqual(search_products(self.products, "들꽃", country="인도", category="진"), [])
        self.assertEqual(search_products(self.products, country="핀란"), [])
        self.assertEqual(search_products(self.products, category="맥"), [])

    def test_url_and_checked_date_are_not_searchable_product_text(self):
        for query in ("only-in-url", "example.org", "2026-11-09"):
            with self.subTest(query=query):
                self.assertEqual(search_products(self.products, query), [])

    def test_release_history_roundtrip_preserves_dates_identifiers_and_event_kinds(self):
        product = self.product_with_releases()
        second, first = product.releases
        launch = replace(first, label="앞선 판", event="출시", when="", identifiers=())
        successor = replace(second, label="후속판", event="후속판 출시")
        product = replace(product, releases=(second, first, launch, successor))
        self.write_data([asdict(product), asdict(replace(self.beer, catalog_id="sample-ale"))])
        loaded, no_history = load_catalog(self.path)
        self.assertEqual(loaded, product)
        self.assertEqual(no_history.releases, ())

    def test_release_search_combines_product_fields_with_only_one_release_at_a_time(self):
        product = self.product_with_releases()
        second, first = product.releases
        for query, expected in (
            ("", (second, first)), ("myro 호밀", (second, first)), ("batch", (second, first)),
            ("STRASSE 2019 Lot-X 종료", (first,)),
            ("들꽃 BEta C-23 2024-02-29 셰리 한정", (second,)),
            ("c-17 셰리", ()), ("Beta 2019", ()),
            ("hidden-alpha", ()), ("2026-10-28", ()),
        ):
            with self.subTest(query=query):
                self.assertEqual(tuple(matching_releases(product, query)), expected)
                self.assertEqual(search_products([product], query), [product] if expected else [])
        self.assertEqual(search_products([product], "2019", country="인도"), [])

    def test_release_data_rejects_invalid_container_fields_and_source_references(self):
        product = self.product_with_releases()
        record = asdict(product)
        valid = asdict(product.releases[0])
        invalid_fields = [
            {"label": " "}, {"details": " "}, {"event": "매장 품절"}, {"when": None},
            {"when": "2024-02"}, {"when": "2025-02-29"}, {"identifiers": "C-23"},
            {"identifiers": [" "]}, {"identifiers": [7]}, {"url": "file:///release"},
            {"url": "https:///no-host"}, {"url": "https://example.org:99999/release"},
            {"checked_on": "2025-09-31"}, {"checked_on": "2026"},
        ]
        missing = valid.copy()
        del missing["checked_on"]
        duplicate = {**valid, "label": "  ＢATCH\tBETA  "}
        invalid_releases = [None, valid, "bad", [42], [missing], [valid, duplicate]]
        invalid_releases.extend([{**valid, **fields}] for fields in invalid_fields)
        for releases in invalid_releases:
            with self.subTest(releases=releases):
                self.write_data([{**record, "releases": releases}])
                with self.assertRaises(ValueError):
                    load_catalog(self.path)

    def test_numeric_batch_and_cask_queries_match_the_whole_identifier_in_one_release(self):
        product = self.product_with_releases()
        template = product.releases[0]
        first = replace(template, label="Batch 1", when="2008", identifiers=("419/2007",))
        second = replace(template, label="Batch 2", when="2011", identifiers=("#19/2007",))
        tenth = replace(template, label="Batch 10", when="2023", identifiers=("80/2019",))
        product = replace(product, releases=(second, tenth, first))
        for query, expected in (
            ("Batch 1", (first,)), ("Batch 10", (tenth,)),
            ("배치 1", (first,)), ("Batch #1", (first,)),
            ("419/2007", (first,)), ("#419/2007", (first,)),
            ("19/2007", (second,)), ("#19/2007", (second,)),
            ("9/2007", ()), ("Batch 1 19/2007", ()), ("배치 1 #419/2007", (first,)),
        ):
            with self.subTest(query=query):
                self.assertEqual(tuple(matching_releases(product, query)), expected)
                self.assertEqual(search_products([product], query), [product] if expected else [])

    def test_preference_match_uses_exact_normalized_tags_and_counts_each_summary_once(self):
        profile = FlavorSummary("  Ｃafé   Rose  ", (), {}, {"좋았음": 2})
        tagged = replace(self.gin, flavor_tags=("Cafe\tRose", "CAFÉ ROSE"))
        text_only = replace(self.beer, name="Cafe Rose", korean_name="Café Rose",
                            evidence="Cafe Rose", recipe_summary="Cafe Rose", tags=("Cafe Rose",),
                            flavor_tags=("Cafe Rosehip",))
        short = replace(self.other_gin, flavor_tags=("Rose", "Cafe"))
        results = match_preferences([text_only, tagged, short], [profile])
        self.assertEqual([item.product for item in results], [tagged])
        [match] = results
        self.assertEqual(match.label, "좋았던 표현 일치")
        self.assertEqual(match.matches, (FlavorCounts("CAFÉ ROSE", (), (("좋았음", 2),)),))

    def test_flavor_alias_is_searchable_and_ingredient_and_pairing_terms_stay_searchable(self):
        product = replace(self.gin, tags=("밀",), flavor_tags=("Cédrat", "시트론"), ingredient_tags=("흑밀", "black wheat"),
                          evidence="흑밀을 넣었고 시트론 향이 난다. 구운 생선 요리에 곁들인다.")
        for query in ("밀", "흑밀", "black wheat", "생선", "CEDRAT", "흑밀 시트론"):
            with self.subTest(query=query):
                self.assertEqual(search_products([product], query), [product])
        profiles = [FlavorSummary(term, (), {}, {"좋았음": 1}) for term in ("흑밀", "생선", "cedrat")]
        [match] = match_preferences([product], profiles)
        self.assertEqual(match.matches, (FlavorCounts("Cédrat", (), (("좋았음", 1),)),))
        with self.assertRaises(ValueError):
            product.reference_observation("흑밀")

    def test_optional_flavor_and_ingredient_tags_require_lists_of_nonblank_strings(self):
        product = replace(self.gin, catalog_id="example-gin", flavor_tags=("귤껍질",), ingredient_tags=("호밀",))
        record = asdict(product)
        self.write_data([record])
        self.assertEqual(load_catalog(self.path), [product])
        for field in ("flavor_tags", "ingredient_tags"):
            for invalid in (None, "귤", {}, [""], ["  "], [1], ["귤", None]):
                with self.subTest(field=field, invalid=invalid):
                    self.write_data([{**record, field: invalid}])
                    with self.assertRaises(ValueError):
                        load_catalog(self.path)
            for empty in ({**record, field: []}, {key: value for key, value in record.items() if key != field}):
                self.write_data([empty])
                self.assertEqual(load_catalog(self.path), [replace(product, **{field: ()})])

    def test_bundled_pale_ale_ingredient_and_tasting_note_have_distinct_roles(self):
        pale_ale = next(p for p in load_catalog() if p.catalog_id == "sierra-nevada-pale-ale")
        hops = FlavorSummary("캐스케이드 홉", (), {}, {"좋았음": 1})
        pine = FlavorSummary("솔향", (), {}, {"아쉬웠음": 1})
        self.assertEqual(search_products([pale_ale], "캐스케이드 홉"), [pale_ale])
        [match] = match_preferences([pale_ale], [hops, pine])
        self.assertEqual(match.matches, (FlavorCounts("솔향", (), (("아쉬웠음", 1),)),))
        self.assertEqual(match.label, "아쉬웠던 표현 일치")

    def test_perception_and_neutral_ratings_do_not_become_preferences(self):
        profiles = [
            FlavorSummary("솔잎", (), {"느꼈음": 4, "응답 혼재": 2}, {"미평가": 6}),
            FlavorSummary("귤껍질", (), {"못 느꼈음": 1}, {"중립": 1}),
            FlavorSummary("후추", (), {"잘 모르겠음": 1}, {}),
        ]
        self.assertEqual(match_preferences(self.products, profiles), [])
        self.assertEqual(match_preferences(self.products, []), [])

    def test_signed_evidence_partitions_products_stably(self):
        liked = FlavorSummary("귤껍질", (), {}, {"좋았음": 3, "중립": 1})
        disliked = FlavorSummary("후추", (), {}, {"아쉬웠음": 1, "미평가": 1})
        within_tasting = FlavorSummary("허브", (), {}, {"응답 혼재": 1})
        across_tastings = FlavorSummary("솔잎", (), {}, {"좋았음": 2, "아쉬웠음": 1})
        profiles = [liked, disliked, within_tasting, across_tastings]
        rows = [
            replace(self.gin, name="N2", flavor_tags=("후추",)),
            replace(self.gin, name="M3", flavor_tags=("솔잎",)),
            replace(self.gin, name="P2", flavor_tags=("귤껍질",)),
            replace(self.gin, name="M2", flavor_tags=("허브",)),
            replace(self.gin, name="N1", flavor_tags=("후추",)),
            replace(self.gin, name="M1", flavor_tags=("후추", "귤껍질")),
            replace(self.gin, name="P1", flavor_tags=("귤껍질",)),
        ]
        matches = match_preferences(rows, profiles)
        self.assertEqual([(item.product.name, item.label) for item in matches], [
            ("P2", "좋았던 표현 일치"), ("P1", "좋았던 표현 일치"),
            ("M3", "응답 함께 확인"), ("M2", "응답 함께 확인"), ("M1", "응답 함께 확인"),
            ("N2", "아쉬웠던 표현 일치"), ("N1", "아쉬웠던 표현 일치"),
        ])
        combined = next(item for item in matches if item.product.name == "M1")
        self.assertCountEqual([(m.descriptor, m.preference_counts) for m in combined.matches],
                              [(m.descriptor, m.preference_counts) for m in (liked, disliked)])

    def test_tasting_preference_edit_refreshes_label_and_preserves_context_and_reference(self):
        notebook = Notebook(self.path.with_name("test.sqlite3"))
        note = Note("2026-08", "가상 모래 진", "감귤이 먼저 느껴졌다.", "배치 A", "실온")
        note_id = notebook.save(note)
        feedback = Observation("귤껍질", "느꼈음", "좋았음", "후추 향을 언급한 시연용 후기",
                               "https://example.org/review")
        feedback_id = notebook.save_observation(note_id, feedback)
        [before] = match_preferences(self.products, notebook.flavor_summary())
        self.assertEqual((before.product, before.label), (self.gin, "좋았던 표현 일치"))
        revised = replace(feedback, preference="아쉬웠음")
        notebook.save_observation(note_id, revised, feedback_id)

        original = notebook.flavor_summary()
        [after] = match_preferences(self.products, original)
        self.assertEqual((after.product, after.label), (self.gin, "아쉬웠던 표현 일치"))
        [profile] = after.matches
        self.assertEqual(profile.descriptor, original[0].descriptor)
        self.assertEqual(profile.preference_counts, {"아쉬웠음": 1})
        self.assertFalse(hasattr(profile, "tastings"))
        [evidence] = original[0].tastings
        self.assertEqual((evidence.note_id, evidence.note, evidence.observations), (note_id, note, (revised,)))


if __name__ == "__main__":
    unittest.main()
