"""Replay unsupported follow-ups and test source-scoped exclusions on the local demo."""

import argparse
from dataclasses import dataclass
from datetime import date
from unittest.mock import patch

from catalog import BottlePrice, load_catalog
from demo import demo_notebook
from drink_request import recommend
from test_drink_conversation import DrinkConversationTests


@dataclass(frozen=True)
class Statement:
    product: str
    sign: str
    term: str = "솔향"
    edition: str = "제품"
    role: str = "향미"
    author: str = "생산자"


def evidence_sets(products, statements):
    matching = [s for s in statements if (s.term, s.edition, s.role, s.author) == ("솔향", "제품", "향미", "생산자")]
    mentions = {s.product for s in matching if s.sign == "언급"}
    denies = {s.product for s in matching if s.sign == "부정"}
    return set(products) - mentions, denies - mentions, mentions & denies, set(products) - (mentions | denies)


def sparql_sets(products, statements):
    from rdflib import BNode, Graph, Literal, Namespace
    from rdflib.namespace import RDF

    v = Namespace("urn:dig-drink:claim:")
    graph = Graph()
    for product in products:
        graph.add((v[product], RDF.type, v.Product))
    for statement in statements:
        claim = BNode()
        graph.add((claim, v.product, v[statement.product]))
        for field in ("sign", "term", "edition", "role", "author"):
            graph.add((claim, v[field], Literal(getattr(statement, field))))
    context = '?s v:product ?p ; v:term "솔향" ; v:edition "제품" ; v:role "향미" ; v:author "생산자" ; v:sign '
    positive = "EXISTS { " + context + '"언급" }'
    negative = "EXISTS { " + context + '"부정" }'
    filters = ("NOT " + positive, negative + " && NOT " + positive,
               positive + " && " + negative, "NOT " + positive + " && NOT " + negative)
    sets = []
    for condition in filters:
        query = "SELECT DISTINCT ?p WHERE { ?p a v:Product . FILTER (" + condition + ") }"
        sets.append({str(p).removeprefix(str(v)) for p, in graph.query(query, initNs={"v": v})})
    return tuple(sets)


def capture(dialog):
    return [(p.catalog_id, dialog.discoveries[p.key].evidence_text()) for p in dialog.matches]


def try_refinement(dialog, query):
    """Trial only: keep the previous list if the actual parser asks to clarify this follow-up."""
    assert query.startswith("그중에서 ") and dialog.discovery_mode
    fields = ("matches", "discoveries", "release_matches", "preference_matches", "discovery_pool", "discovery_bounds")
    previous = {key: getattr(dialog, key) for key in fields}
    find = dialog.find_candidates

    def tentative(text):
        outcomes = []

        def track(*args):
            result = recommend(*args)
            outcomes.append(result)
            return result

        with patch("app.recommend", track):
            message = find(text)
        if any(result.needs_clarification for result in outcomes):
            for key, value in previous.items():
                setattr(dialog, key, value)
            dialog.auto_select = False
            return message + " 직전 후보를 유지했습니다."
        return message

    with patch.object(dialog, "find_candidates", tentative):
        dialog.submit_request(query)


def compare_flow(products, book):
    case = DrinkConversationTests()
    case.setUp()
    d = case.dialog
    d.notebook, d.products = book, products
    initial = "아직 안 마신 술 추천해줘"
    excluded = "그중에서 솔향이 있는 술은 빼고 추천해줘"
    supported = "그중에서 감귤 향 나는 술 추천해줘"
    d.submit_request(initial)
    baseline = capture(d)
    d.submit_request(excluded)
    assert "제외 조건" in d.reply.set.call_args.args[0] and not d.matches and not d.discoveries
    d.submit_request(supported)
    assert not d.matches
    # Control: narrow the original list without the failed intermediate request.
    d.submit_request(initial)
    assert capture(d) == baseline
    d.submit_request(supported)
    narrowed = capture(d)
    assert 0 < len(narrowed) < len(baseline)
    assert all(entry in baseline for entry in narrowed)
    # The ordinary catalog already keeps its previous results for the same unsupported follow-up.
    d.submit_request("감귤 향이 나는 술 찾아줘")
    before = [p.key for p in d.matches]
    d.submit_request(excluded)
    assert before and before == [p.key for p in d.matches] and "직전 후보" in d.reply.set.call_args.args[0]
    assert recommend(products, excluded.removeprefix("그중에서 ")).needs_clarification
    print(f"Discovery: {len(baseline)} -> 0 -> 0; direct supported refinement: {len(narrowed)}")
    print(f"Ordinary search after unsupported follow-up: {len(before)} -> {len(d.matches)}")
    d.submit_request(initial)
    try_refinement(d, excluded)
    assert capture(d) == baseline and not d.listing.curselection()
    d.submit_request(supported)
    assert capture(d) == narrowed
    d.submit_request(initial)
    try_refinement(d, "그중에서 핀란드 맥주")
    assert not d.matches and "직전 후보" not in d.reply.set.call_args.args[0]
    gin = next(p for p in products if p.catalog_id == "kyro-gin")
    price = BottlePrice(32000, 500, "가상 매장", "https://example.invalid/gin", date.today().isoformat(), True)
    book.save_bottle_price(gin, price)
    d.submit_request("아직 안 마신 술 3만 5천원 이하로 추천해줘")
    priced, bounds = capture(d), d.discovery_bounds
    assert gin.catalog_id in dict(priced) and bounds == (0, 35000)
    try_refinement(d, excluded)
    assert capture(d) == priced and bounds == d.discovery_bounds
    d.submit_request("그중에서 핀란드 진")
    assert capture(d) == [(gin.catalog_id, dict(priced)[gin.catalog_id])]
    d.submit_request("왜 추천했어?")
    d.detail.yview.assert_called_with("recommendation_reason")
    d.submit_request("가격은?")
    assert "32,000원 / 500mL" in d.reply.set.call_args.args[0]
    print(f"Guarded follow-up: {len(baseline)} -> {len(baseline)} -> {len(narrowed)}; "
          "legitimate empty result retained, budget and reason verified.")
    return {product for product, _ in baseline}


def main(use_rdf):
    catalog = load_catalog()
    products = {p.catalog_id for p in catalog}
    public = [Statement(p.catalog_id, "언급") for p in catalog if "솔향" in p.flavor_tags]
    with demo_notebook() as book:
        candidates = compare_flow(catalog, book)
    # The catalog contains positive descriptor tags, with no structured negative assertions.
    not_mentioned, explicit_no, conflicts, unknown = evidence_sets(products, public)
    assert candidates <= unknown and not explicit_no and not conflicts
    print(f"Bundled catalog: {len(products)} products; not mentioned {len(not_mentioned)}, "
          f"explicit negative {len(explicit_no)}, unknown among suggestions {len(candidates & unknown)}")
    fixtures = {"silent", "positive", "negative", "mixed", "other-edition", "ingredient", "reviewer", "other-term"}
    statements = [Statement("positive", "언급"), Statement("negative", "부정"),
                  Statement("mixed", "언급"), Statement("mixed", "부정"),
                  Statement("other-edition", "부정", edition="배치 1"), Statement("ingredient", "부정", role="원료"),
                  Statement("reviewer", "부정", author="시음자"), Statement("other-term", "부정", term="송진")]
    unmentioned, strict, conflict, unresolved = evidence_sets(fixtures, statements)
    assert strict == {"negative"} and conflict == {"mixed"} and unmentioned == strict | unresolved
    assert unresolved == {"silent", "other-edition", "ingredient", "reviewer", "other-term"}
    print(f"Synthetic claims: no positive mention {len(unmentioned)}, explicit negative only {len(strict)}, "
          f"conflict {len(conflict)}, unknown {len(unresolved)}")
    if use_rdf:
        import rdflib
        for group, claims in ((products, public), (fixtures, statements)):
            assert sparql_sets(group, claims) == evidence_sets(group, claims)
        print(f"RDFLib {rdflib.__version__}: all four result sets agree on both datasets.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rdf", action="store_true", help="compare with optional RDFLib SPARQL queries")
    main(parser.parse_args().rdf)
