"""Compare ways to link explicit sensory feedback. Run as a module, optionally with --rdf."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from catalog import load_catalog
from discovery import Tasting, discover, flavor_key
from notebook import FlavorResponse, Note, Notebook, Observation, label_key
from public_review_ui import comparison_sections


# Small editorial fixture, scoped to sensory descriptors. Keep each source's wording.
LABELS = {
    "grapefruit_peel": ("자몽 껍질", "grapefruit peel"),
    "resin": ("송진", "pine resin"), "pine": ("솔향", "pine aroma"),
    "sweet": ("단맛", "달콤함", "sweetness"), "chocolate": ("초콜릿", "초콜렛", "chocolate"),
    "apple": ("사과", "apple"), "dried_apple": ("말린 사과", "dried apple"),
    "citrus": ("감귤류", "시트러스", "citrus"), "peel": ("귤껍질",),
    "stone_fruit": ("핵과류",), "peach": ("복숭아", "peach"),
}
BROADER = (("dried_apple", "apple"), ("peach", "stone_fruit"))
RELATED = (("peel", "citrus"), ("pine", "resin"))

# Expected direct feedback transfers. A suggested comparison never counts as a transfer.
PAIRS = (
    ("솔향", "솔향", True), ("PINE   RESIN", "pine resin", True),
    ("grapefruit peel", "자몽 껍질", True), ("pine resin", "송진", True),
    ("달콤함", "단맛", True), ("sweetness", "단맛", True),
    ("초콜렛", "초콜릿", True), ("apple", "사과", True), ("peach", "복숭아", True),
    ("말린 사과", "사과", False), ("핵과류", "복숭아", False),
    ("귤껍질", "시트러스", False), ("솔향", "송진", False),
    ("셰리", "체리", False), ("사과 껍질", "사과", False),
    ("다크초콜릿", "초콜릿", False), ("감귤류", "자몽 껍질", False),
)


def term_key(index, word):
    normalized = label_key(word)
    return ("concept", index[normalized]) if normalized in index else ("literal", normalized)


def transfer_counts(key):
    hits = missed = spurious = 0
    for left, right, expected in PAIRS:
        matched = key(left) == key(right)
        hits += matched and expected
        missed += not matched and expected
        spurious += matched and not expected
    return hits, missed, spurious


def read_skos():
    import rdflib
    from rdflib import Graph, Literal, Namespace
    from rdflib.namespace import RDF, SKOS

    vocab = Namespace("urn:dig-drink:flavor:")
    graph = Graph()
    for name, labels in LABELS.items():
        concept = vocab[name]
        graph.add((concept, RDF.type, SKOS.Concept))
        used_languages = set()
        for label in labels:
            language = "en" if label.isascii() else "ko"
            predicate = SKOS.altLabel if language in used_languages else SKOS.prefLabel
            graph.add((concept, predicate, Literal(label, lang=language)))
            used_languages.add(language)
    for pairs, predicate in ((BROADER, SKOS.broader), (RELATED, SKOS.related)):
        for left, right in pairs:
            graph.add((vocab[left], predicate, vocab[right]))

    restored = Graph().parse(data=graph.serialize(format="turtle"), format="turtle")
    assert set(restored) == set(graph)
    index = {}
    for concept in restored.subjects(RDF.type, SKOS.Concept):
        for predicate in (SKOS.prefLabel, SKOS.altLabel):
            for label in restored.objects(concept, predicate):
                key = label_key(str(label))
                assert key not in index or index[key] == concept, f"ambiguous fixture label: {label}"
                index[key] = concept
    print(f"RDFLib {rdflib.__version__}: {len(graph)} triples, {len(index)} labels")
    return index


def saved_review(index):
    product = next(p for p in load_catalog() if p.catalog_id == "sierra-nevada-pale-ale")
    note = Note("2026-05-02", product.name, "솔향은 다음에 다시 살펴보고 싶다.")
    with TemporaryDirectory() as folder:
        book = Notebook(Path(folder) / "sample.sqlite3")
        interest_id, _ = book.save_interest(product)
        note_id = book.save(note, interest_id=interest_id)
        for obs in (Observation("grapefruit peel", "못 느꼈음"),
                    Observation("송진", "느꼈음"), Observation("pine resin", "못 느꼈음")):
            book.save_observation(note_id, obs)
        [(_, saved)] = book.interest_tastings(interest_id)
        observations = [obs for _, obs in book.observations(note_id)]
        source = product.reviews[0]
        public = "\n".join(comparison_sections(saved, observations, product)[2])
        assert source.url in public
        for term, current, proposed in (
            ("자몽 껍질", "미기록", "못 느꼈음"), ("솔향", "미기록", "미기록"),
            ("송진", "느꼈음", "응답 혼재"),
        ):
            assert f"{term}  ｜  내 감지 {current}" in public
            matches = [o for o in observations if term_key(index, o.descriptor) == term_key(index, term)]
            response = FlavorResponse.from_observations(matches).perceived if matches else "미기록"
            assert response == proposed, (term, response)
            print(f"{term}: {current} -> {response}")


def catalog_coverage(index):
    products = load_catalog()
    review_terms = {term for product in products for review in product.reviews for term in review.descriptors}
    covered = sorted(term for term in review_terms if label_key(term) in index)
    print(f"catalog review labels covered: {len(covered)}/{len(review_terms)} ({', '.join(covered)})")
    # Kept separate from the editorial fixture. Both spellings occur in the catalog.
    pairs = (("시트러스", "citrus"), ("복숭아", "peach"), ("후추", "pepper"), ("주니퍼", "juniper"),
             ("레몬 껍질", "lemon peel"), ("생강", "ginger"), ("말린 살구", "dried apricot"),
             ("당밀", "molasses"), ("회향", "fennel"))
    matched = 0
    for left, right in pairs:
        assert any({left, right} <= set(p.flavor_tags) for p in products), (left, right)
        matched += term_key(index, left) == term_key(index, right)
    print(f"catalog producer translations matched: {matched}/{len(pairs)}")


def recommendation_language(index):
    products = load_catalog()
    note = Note("2026-05-03", "가상 시료", "가상 메모")
    single = [("복숭아", "느꼈음", "좋았음")]
    english = [("peach", "느꼈음", "좋았음")]
    opposed = [("peach", "느꼈음", "아쉬웠음")]
    scenarios = {"ko": single, "en": english, "both": single + english, "conflict": single + opposed}

    def collect():
        result = {}
        for label, feedback in scenarios.items():
            record = Tasting(note, "시연", feedback=feedback)
            result[label] = [(s.product.catalog_id, len(s.reasons)) for s in discover(products, [record])]
        return result

    def reviewed_key(term):
        concept = index.get(label_key(term))
        return flavor_key(LABELS[concept][0] if concept is not None else term)

    current = collect()
    with patch("discovery.flavor_key", reviewed_key):
        unified = collect()
    assert unified["ko"] == unified["en"] == unified["both"] and not unified["conflict"]
    assert len(unified["ko"]) == 2 and all(reasons == 1 for _, reasons in unified["both"])
    for label in scenarios:
        print(f"{label} (product, reasons): {current[label]} -> {unified[label]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rdf", action="store_true", help="also test RDFLib Turtle round-trip")
    args = parser.parse_args()
    index = {label_key(label): name for name, labels in LABELS.items() for label in labels}
    rules = [("comparison", label_key), ("discovery", flavor_key),
             ("review vocabulary", lambda label: term_key(index, label))]
    if args.rdf:
        restored = read_skos()
        rules.append(("SKOS round-trip", lambda label: term_key(restored, label)))
    for name, key in rules:
        counts = transfer_counts(key)
        print(f"{name}: correct transfers={counts[0]}, missed={counts[1]}, spurious={counts[2]}")
        if name in ("review vocabulary", "SKOS round-trip"):
            assert counts == (9, 0, 0)
    saved_review(index)
    catalog_coverage(index)
    recommendation_language(index)


if __name__ == "__main__":
    main()
