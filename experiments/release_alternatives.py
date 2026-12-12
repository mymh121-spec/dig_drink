"""같은 제품의 다른 배치 찾기. 가상 시음과 콤라익 연번 1~6만 사용한다.

python -m experiments.release_alternatives --cask 207/2011
선택 비교는 별도 환경에 networkx==3.4.2 설치 후 --networkx를 붙인다.
"""
import argparse
from dataclasses import dataclass, replace

from catalog import load_catalog, matching_releases, review_edition_relation
from demo import demo_notebook
from discovery import discover, history


@dataclass(frozen=True)
class Batch:
    numbers: tuple[str, ...]
    woods: frozenset[str]
    finish: str = ""


# https://www.kilchomandistillery.com/comraich/
# https://www.kilchomania.com/en/kilchoman-general-and-small-batch-releases/
# 통의 종류만 비교한다. 숙성 기간, 사용 횟수, 배합 비율은 같다고 가정하지 않는다.
BOURBON = frozenset({"버번"})
MIXED = BOURBON | {"올로로소"}
BATCHES = {
    1: Batch(("146/2007", "265/2007", "419/2007"), MIXED),
    2: Batch(("206/2011", "207/2011", "208/2011"), BOURBON),
    3: Batch(("524/2008", "528/2008", "275/2010"), MIXED),
    4: Batch(("205/2011", "467/2011", "775/2011"), BOURBON),
    5: Batch(("460/2014", "479/2014", "480/2014", "484/2014"), frozenset({"포트"})),
    6: Batch(("177/2011", "179/2011", "505/2012", "506/2012"), BOURBON, "칼바도스"),
}
# https://www.kilchomandistillery.com/distillery-news/kilchoman-comraich-live-tasting/
# https://www.kilchomania.com/en/releases/kilchoman-comraich-batch-no-3/
# 콤라익 3에 한해 대조한 표기. 다른 생산자나 임의 연도에 뒤집기 규칙을 적용하지 않는다.
ALIASES = {"08/524": "524/2008", "08/528": "528/2008", "10/275": "275/2010"}
# https://www.kilchomania.com/en/releases/kilchoman-comraich-batch-no-4/
# 두 시음평의 사과 언급을 수작업으로 구분했다.
MENTIONS = ((4, "Archer", "사과", "직접 맡은 향"), (4, "HPN", "사과", "앞선 배치와 비교"))


def lookup(code):
    number = ALIASES.get(code, code)
    return {i for i, batch in BATCHES.items() if number in batch.numbers}


def alternatives(anchor):
    ref = BATCHES[anchor]
    others = set(BATCHES) - {anchor}
    return {
        "숙성 통 종류 일부 겹침": {i for i in others if ref.woods & BATCHES[i].woods},
        "숙성 통 종류와 피니시 일치": {
            i for i in others if ref.woods == BATCHES[i].woods and ref.finish == BATCHES[i].finish
        },
        "공개 캐스크 번호 겹침": {i for i in others if set(ref.numbers).intersection(BATCHES[i].numbers)},
    }


def untried(product, editions):
    """해당 제품에 연결된 시음만 비교한다. 판을 모르면 미시음으로 단정하지 않는다."""
    return {i for i in BATCHES if all(
        review_edition_relation(product, seen, f"Comraich Batch {i}") == "표기 다름"
        for seen in editions
    )}


def direct_evidence(record, candidates):
    liked = {term for term, sense, pref in record.feedback if (sense, pref) == ("느꼈음", "좋았음")}
    return [(i, author, term) for i, author, term, context in MENTIONS
            if i in candidates and term in liked and context == "직접 맡은 향"]


def compare_networkx():
    import networkx as nx

    graph = nx.DiGraph()
    for i, batch in BATCHES.items():
        for code in batch.numbers:
            graph.add_edge(i, ("번호", code))
        for wood in batch.woods:
            graph.add_edge(i, ("숙성", wood))
        if batch.finish:
            graph.add_edge(i, ("피니시", batch.finish))
    for alias, code in ALIASES.items():
        graph.add_edge(("번호", code), ("번호", alias))
    for i, author, term, context in MENTIONS:
        graph.add_edge(i, (i, author))
        graph.add_edge((i, author), ("향", term), context=context)

    queries = [code for batch in BATCHES.values() for code in batch.numbers]
    queries.extend(ALIASES)
    queries.extend(["207", "207/2010", "11/207", "0207/2011"])
    for code in queries:
        node = ("번호", code)
        result = nx.ancestors(graph, node) & BATCHES.keys() if node in graph else set()
        assert result == lookup(code), code

    def edges(i, *kinds):
        return {node for node in graph[i] if node[0] in kinds}

    for i in BATCHES:
        other = set(BATCHES) - {i}
        found = {
            "숙성 통 종류 일부 겹침": {j for j in other if edges(i, "숙성") & edges(j, "숙성")},
            "숙성 통 종류와 피니시 일치": {
                j for j in other if edges(i, "숙성", "피니시") == edges(j, "숙성", "피니시")
            },
            "공개 캐스크 번호 겹침": {j for j in other if edges(i, "번호") & edges(j, "번호")},
        }
        assert found == alternatives(i), i
    direct = nx.subgraph_view(graph, filter_edge=lambda u, v: graph[u][v].get("context") != "앞선 배치와 비교")
    assert set(direct.predecessors(("향", "사과"))) == {(4, "Archer")}
    print(f"NetworkX {nx.__version__} 대조 일치 · 번호 {len(queries)}건, 배치 조건 {len(BATCHES)*3}건, 직접 언급 1명")


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--networkx", action="store_true")
    parser.add_argument("--cask", default="207/2011")
    args = parser.parse_args()
    product = next(p for p in load_catalog() if p.catalog_id == "kilchoman-comraich")
    enriched = replace(product, releases=tuple(
        replace(r, identifiers=tuple(dict.fromkeys((*r.identifiers, *BATCHES[2].numbers))))
        if r.label == "Comraich Batch 2" else r for r in product.releases
    ))

    def hits(p):
        return {code for i in (1, 2) for code in BATCHES[i].numbers
                if [r.label for r in matching_releases(p, f"킬호만 {code}")] == [f"Comraich Batch {i}"]}

    before, after = hits(product), hits(enriched)
    assert len(after) == 6
    assert not matching_releases(enriched, "킬호만 207/2010")
    print(f"기존 1·2번 캐스크 검색 {len(before)}/6 → 개별 번호 보강 {len(after)}/6 · 추가 {sorted(after - before)}")
    print(f"{args.cask} → 콤라익 배치 {sorted(lookup(args.cask)) or '확인 불가'}")
    assert lookup("08/524") == lookup("524/2008") == {3}
    assert not lookup("11/207") and not lookup("207/2010")
    assert alternatives(1)["숙성 통 종류와 피니시 일치"] == {3}
    with demo_notebook() as book:
        original = next(t for t in history(book) if t.key == product.key)
        assert not direct_evidence(original, {4})
        obs_id, apple = next((i, o) for i, o in book.observations(original.note_id) if o.descriptor == "사과")
        book.save_observation(original.note_id, replace(apple, preference="좋았음"), obs_id)
        records = history(book)
        linked = [t for t in records if t.key == product.key]
        seen = [t.note.edition for t in linked]
        assert seen == ["배치 2"]
        print("가상 시음 · 배치 2 사과 선호 후 기존 제품 추천 수", len(discover([product], records)))
        assert not untried(product, [*seen, "미확인"])
        assert 4 not in untried(product, [*seen, "Batch No. 4"])
        assert 2 not in untried(product, ["배치 02"])
        choices = {condition: ids & untried(product, seen) for condition, ids in alternatives(2).items()}
        assert choices == {"숙성 통 종류 일부 겹침": {1, 3, 4, 6},
                           "숙성 통 종류와 피니시 일치": {4}, "공개 캐스크 번호 겹침": set()}
        for condition, ids in choices.items():
            print(condition, sorted(ids) or "확인된 다른 배치 없음")
        matches = direct_evidence(linked[0], choices["숙성 통 종류와 피니시 일치"])
        assert matches == [(4, "Archer", "사과")]
        print("배치 4에서 사과를 직접 맡았다고 쓴 사람", matches[0][1], f"· 언급 {len(MENTIONS)}명 중 {len(matches)}명")
    if args.networkx:
        compare_networkx()


if __name__ == "__main__":
    run()
