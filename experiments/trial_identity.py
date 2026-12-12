"""Distinguish a trial from its commercial reference, using disposable notebooks only."""

import argparse
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import load_catalog
from discovery import discover, history
from experiments.recipe_branches import branch, key
from notebook import Note, Notebook, Observation
from producer import recipe_sketch, resolve_brief


def scratch_notebook(path):
    book = Notebook(path)
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("""
            CREATE TABLE sample_roles (
                note_id INTEGER PRIMARY KEY REFERENCES notes(id),
                role TEXT NOT NULL CHECK(role IN ('trial', 'trial_no_recs', 'commercial'))
            )
        """)
    return book


def classify(book, ident, role):
    """Simulate an explicit answer. A recipe link alone does not identify the bottle."""
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT OR REPLACE INTO sample_roles VALUES (?, ?)", (ident, role))


def preview(book):
    """Return suggested discovery input and records needing a decision, without editing links."""
    with closing(sqlite3.connect(book.path)) as db:
        roles = dict(db.execute("SELECT note_id, role FROM sample_roles"))
        trials = {i: (r, v) for i, r, v in db.execute(
            "SELECT note_id, recipe_id, version FROM recipe_tastings")}
    records, review = [], set()
    for item in history(book):
        ident = item.note_id
        role = roles.get(ident)
        if role is None and ident in trials:
            review.add(ident)
        if role in ("trial", "trial_no_recs"):
            if item.key:
                review.add(ident)
            if role == "trial_no_recs":
                continue
            label = f"직접 만든 시험 · 기록 {ident}번"
            if ident in trials:
                r, v = trials[ident]
                label += f" · 레시피 {r} · 버전 {v}"
            item = replace(item, key=f"trial:{ident}", linked_product=None, source=label)
        records.append(item)
    return records, review


def suggestions(products, records):
    return {s.product.key: s.evidence_text() for s in discover(products, records)}


def comparisons(folder, products):
    count = 0
    for index, p in enumerate(products):
        if not p.flavor_tags:
            continue
        book = scratch_notebook(folder / f"product-{index}.db")
        first = book.create_recipe(p, recipe_sketch(p, "감귤 향을 유지해줘"))
        trial = Note("2026-10-03", "가상 시험", "시료 A", "시험 1")
        ident = book.save(trial)
        book.save_observation(ident, Observation(p.flavor_tags[0], "느꼈음", "좋았음"))
        assert book.link_recipe_tasting(*key(first), ident)
        assert p.key in suggestions(products, history(book))
        assert preview(book) == (history(book), {ident})
        classify(book, ident, "trial")
        for name in (p.korean_name, p.name):
            book.save(replace(trial, drink=name), ident)
            assert p.key not in suggestions(products, history(book))
            projected, review = preview(Notebook(book.path))
            assert not review
            evidence = suggestions(products, projected)[p.key]
            assert "직접 만든 시험" in evidence and "버전 1" in evidence
            count += 1

        classify(book, ident, "trial_no_recs")
        assert not suggestions(products, preview(book)[0])
        assert book.recipe_tastings(*key(first))[0][0] == ident
        classify(book, ident, "trial")
        assert book.unlink_recipe_tasting(*key(first), ident)
        assert "버전" not in suggestions(products, preview(book)[0])[p.key]
        later = book.revise_recipe(*key(first), replace(first.draft, title="가상 시험 B"))
        assert book.link_recipe_tasting(*key(later), ident)
        assert "버전 2" in suggestions(products, preview(book)[0])[p.key]
        interest, _ = book.save_interest(p)
        bottle = Note("2026-10-05", "가상 병 B", "시판품 시음")
        commercial = book.save(bottle, interest_id=interest)
        assert p.key not in suggestions(products, preview(book)[0])
        book.save(replace(bottle, drink=p.name), commercial)
        assert [i for i, _ in book.other_tastings(commercial, p.name)] == [ident]
    print(f"same names hidden in app and recovered in preview={count}, "
          f"opt-outs, relinks and commercial controls={count // 2} each")


def from_note(book, products, ident):
    ref, goal = resolve_brief(products, f"내 기록에서 기록 {ident}번처럼 감귤 향을 유지해줘",
                              "", notebook=book)
    version = book.create_recipe(ref, recipe_sketch(ref, goal))
    assert version.product_key == f"note:{ident}"
    return version


def version_id(item):
    return f"version:{item.recipe_id}:{item.version}"


def install_edges(db):
    """Reference snapshot -> version -> result. Include earlier branch prototype lineage."""
    db.execute("""
        CREATE TEMP VIEW edges(src, dst) AS
        SELECT r.product_key, 'version:' || v.recipe_id || ':' || v.version
          FROM recipes r JOIN recipe_versions v ON v.recipe_id=r.id
         WHERE r.product_key LIKE 'note:%'
           AND NOT EXISTS(SELECT 1 FROM trial_origins t WHERE t.child=r.id)
        UNION ALL
        SELECT 'version:' || recipe_id || ':' || version, 'note:' || note_id
          FROM recipe_tastings
        UNION ALL
        SELECT 'version:' || t.parent || ':' || t.version,
               'version:' || t.child || ':' || v.version
          FROM trial_origins t JOIN recipe_versions v ON v.recipe_id=t.child
    """)


def needs_review(db, ident, item):
    # UNION visits each ID once, even if a saved chain already contains a loop.
    return bool(db.execute("""
        WITH RECURSIVE seen(node) AS (
            VALUES (?)
            UNION
            SELECT dst FROM edges JOIN seen ON src=node
        )
        SELECT EXISTS(SELECT 1 FROM seen WHERE node=?)
    """, (f"note:{ident}", version_id(item))).fetchone()[0])


def check_links(book, products, nx):
    beer = next(p for p in products if p.catalog_id == "sierra-nevada-pale-ale")
    commercial = book.create_recipe(beer, recipe_sketch(beer, "감귤 향을 유지해줘"))
    original = Note("2026-10-03", beer.korean_name, "감귤 향이 좋았다.", "시험 1")
    a = book.save(original)
    b = book.save(replace(original, edition="시험 2"))
    fresh = book.save(replace(original, tasted_on="2026-10-04"))
    interest, _ = book.save_interest(beer)
    assert book.link_interest_tasting(interest, a)
    assert book.link_recipe_tasting(*key(commercial), a)
    records, review = preview(book)
    assert review == {a} and records == history(book)
    classify(book, a, "commercial")
    assert preview(book) == (history(book), set())
    classify(book, a, "trial")
    projected, review = preview(book)
    assert review == {a}
    assert next(t for t in projected if t.note_id == a).key == f"trial:{a}"
    first = from_note(book, products, a)
    assert "공개 레시피" in first.source_kind
    assert book.unlink_recipe_tasting(*key(commercial), a)
    assert book.link_recipe_tasting(*key(first), b)
    later = book.revise_recipe(*key(first), replace(first.draft, title="다음 시험"))
    other = branch(book, first, replace(first.draft, title="다른 시험"))
    second = from_note(book, products, b)
    versions = [commercial, first, later, other, second]
    with closing(sqlite3.connect(book.path)) as db:
        install_edges(db)
        if nx:
            graph = nx.DiGraph()
            graph.add_nodes_from(version_id(v) for v in versions)
            graph.add_nodes_from(f"note:{i}" for i in (a, b, fresh))
            graph.add_edges_from(db.execute("SELECT src, dst FROM edges"))
            assert nx.is_directed_acyclic_graph(graph)
        checks = warnings = 0
        for ident in (a, fresh):
            for v in versions:
                expected = ident == a and v != commercial
                flag = needs_review(db, ident, v)
                assert flag == expected
                if nx:
                    candidate = graph.copy()
                    candidate.add_edge(version_id(v), f"note:{ident}")
                    assert flag == nx.has_path(graph, f"note:{ident}", version_id(v))
                    assert flag == (not nx.is_directed_acyclic_graph(candidate))
                checks += 1
                warnings += flag

        for v in (first, second):
            assert book.link_recipe_tasting(*key(v), a)
            assert needs_review(db, a, v)
            assert not needs_review(db, a, commercial)
            assert book.recipe_versions(first.recipe_id)[-1] == first
            assert book.unlink_recipe_tasting(*key(v), a)
        assert book.unlink_recipe_tasting(*key(first), b)
        assert not needs_review(db, a, second)
        assert book.tasting_feedback(a)[1] == beer.key
    print(f"dual link retained, direct + indirect accepted, reviews={warnings}/{checks}, "
          f"NetworkX={nx.__version__ if nx else 'off'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--networkx", action="store_true")
    nx = None
    if parser.parse_args().networkx:
        import networkx as nx
    catalog = load_catalog()
    with TemporaryDirectory() as tmp:
        comparisons(Path(tmp), catalog)
        check_links(scratch_notebook(Path(tmp) / "roles.db"), catalog, nx)
