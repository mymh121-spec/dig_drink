"""Check the same product names across dialogs, discovery and local tasting lookup.

python -m experiments.product_names [--marisa] [--timing]
"""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from timeit import repeat
import unicodedata
from unittest.mock import patch

from catalog import load_catalog, search_products
from discovery import Tasting, discover, history
from drink_request import named_choices
from experiments.producer_reference import current_records
from notebook import Notebook, Note
from producer import TastingChoices, resolve_brief
from test_drink_conversation import DrinkConversationTests


def normalize(label):
    # Preserve non-Latin marks (e.g. Japanese voicing) and numeric punctuation.
    text = unicodedata.normalize("NFKD", label.casefold())
    result = []
    latin = False
    for char in text:
        if not unicodedata.combining(char):
            latin = unicodedata.name(char, "").startswith("LATIN ")
        elif latin:
            continue
        if char.isspace() or char in "'’":
            continue
        result.append(char)
    return unicodedata.normalize("NFC", "".join(result))


# Explicitly reviewed category terms for this fixture. Do not infer a brand from them.
STYLE = {normalize(label) for label in ("슬로 진", "Sloe Gin")}


def labels(product):
    return (product.korean_name, product.name, *product.aliases)


class NameIndex:
    def __init__(self, products):
        self.ids = defaultdict(set)
        self.products = {p.key: p for p in products}
        for product in products:
            for label in labels(product):
                if label:
                    self.ids[normalize(label)].add(product.key)

    def unique(self, label):
        term = normalize(label)
        keys = self.ids.get(term, ())
        if term not in STYLE and len(keys) == 1:
            return next(iter(keys))
        return None

    def tasting_candidates(self, notes, query):
        key = self.unique(query)
        # A TXT/Markdown row has no database id. Retain the individual source and date.
        rows = [replace(row, linked_product=self.products.get(row.key)) for row in notes
                if key and (row.key or self.unique(row.note.drink)) == key]
        return sorted(rows, key=lambda row: (row.note.tasted_on, row.note_id or 0), reverse=True)


def selected(book, products, label, show_all):
    case = DrinkConversationTests()
    case.setUp()
    dialog = case.dialog
    dialog.notebook, dialog.products = book, products
    dialog.conversational, dialog.release_matches, dialog.open_at = True, {}, None
    if show_all:
        dialog.matches = list(products)
        dialog.display_candidates("", "")
    dialog.submit_request(label + " 보여줘")
    return [dialog.matches[i].key for i in dialog.listing.curselection()]


def producer_key(products, label):
    try:
        ref, goal = resolve_brief(products, f"{label}처럼 여운을 더 길게", "")
    except ValueError as error:
        if "여러 개" in str(error) or "찾지 못했습니다" in str(error):
            return None
        raise
    assert goal == "여운을 더 길게"
    return ref.key


def check_labels(book, products, index):
    stats = defaultdict(Counter)
    misses = []
    for product in products:
        for i, label in enumerate(labels(product)):
            kind = "style" if normalize(label) in STYLE else "names" if i < 2 else "aliases"
            tally = stats[kind]
            tally["total"] += 1
            tally["search"] += search_products(products, label) == [product]
            tally["first"] += selected(book, products, label, False) == [product.key]
            tally["shown"] += selected(book, products, label, True) == [product.key]
            tally["producer"] += producer_key(products, label) == product.key
            candidate = index.unique(label)
            assert candidate == (None if kind == "style" else product.key)
            if candidate and not named_choices(products, label + " 보여줘"):
                misses.append(label)
    for kind, results in stats.items():
        print(kind, dict(results))
    print("Unrecognized by named_choices alone:", ", ".join(misses))
    assert sum(row["total"] for row in stats.values()) == sum(len(labels(p)) for p in products)
    assert index.unique("Kyro Gin") == index.unique("Kyrö Gin") is not None
    assert index.unique("Saracco Moscato d’Asti") == index.unique("Saracco Moscato d'Asti") is not None
    assert index.unique("킬호만") is None


def check_local(book, products, index):
    by_key = {}
    for product in products:
        note = Note("2026-07-01", product.korean_name, "가상 시음")
        by_key[product.key] = book.save(note)
    records = history(book)
    current = proposed = unlinked = linked = after = 0
    for p in products:
        expected = {by_key[p.key]}
        current += {r.note_id for r in current_records(book, p, p.name)} == expected
        proposed += {r.note_id for r in index.tasting_candidates(records, p.name)} == expected
    for p in products:
        korean = by_key[p.key]
        other = book.save(Note("2026-07-02", p.name, "가상 재시음"))
        unlinked += [n for n, _ in book.other_tastings(korean, p.korean_name)] == [other]
        interest, _ = book.save_interest(p)
        for ident in (korean, other):
            book.link_interest_tasting(interest, ident)
        linked += [n for n, _ in book.other_tastings(korean, p.korean_name)] == [other]
    records = history(book)
    sizes = Counter()
    for p in products:
        expected = {r.note_id for r in records if r.key == p.key}
        assert len(expected) == 2
        for label in labels(p):
            candidates = index.tasting_candidates(records, label)
            if normalize(label) in STYLE:
                assert not candidates
            else:
                assert {r.note_id for r in candidates} == expected
                assert all(r.linked_product == p for r in candidates)
        found = {r.note_id for r in current_records(book, p, p.name)}
        sizes[len(found)] += 1
        after += found == expected
    print(f"Local producer lookup {current}/{len(products)} before links, {after} complete pairs after;"
          f" sizes {dict(sizes)}; repeat comparison {unlinked} -> {linked}; exact-name candidate sets {proposed}")
    assert proposed == linked == len(products)


def check_sources(book, index, use_tk):
    p = index.products[index.unique("탐나불린 쉐리 캐스크")]
    folder = book.path.parent
    txt = folder / "탐나불린 쉐리 캐스크_260703_152030.txt"
    md = folder / "시연.md"
    txt.write_text("가상 시음 파일 첫째", encoding="utf-8")
    md.write_text("## 2026년 7월 4일 · Tamnavulin Sherry Cask\n\n가상 시음 파일 둘째", encoding="utf-8")
    book.set_recommendation_files([txt, md])
    rows = index.tasting_candidates(history(book), "탐나불린 쉐리 캐스크")
    assert [r.note.tasted_on for r in rows] == [f"2026-07-0{i}" for i in (4, 3, 2, 1)]
    assert [r.linked_product for r in rows] == [None, None, p, p]
    assert len({r.recipe_source.key for r in rows}) == 4
    if not use_tk:
        return

    import tkinter as tk
    from recipe_ui import ProducerPanel, RecipeDialog

    root = tk.Tk()
    root.withdraw()
    try:
        goal = "사과 향을 더해줘"
        for number, row in enumerate(rows, 1):
            panel = ProducerPanel(root, book, lambda: None)
            panel.reference.set("내 기록에서 탐나불린 쉐리 캐스크처럼 " + goal)
            # Substitute only the proposed match list. Use existing selection, draft and save paths.
            with patch("recipe_ui.resolve_brief", side_effect=TastingChoices(rows, goal)):
                panel.propose()
            assert panel.choices and row.note.tasted_on in panel.status.get()
            panel.reference.set(f"{number}번")
            panel.propose()
            editor, = (c for c in root.winfo_children() if isinstance(c, RecipeDialog))
            editor.withdraw()
            assert editor.product == row
            editor.save()
            editor.destroy()
            panel.destroy()
        saved = {v.product_key: v for v in Notebook(book.path).recipes()}
        assert set(saved) == {r.recipe_source.key for r in rows}
        for row in rows:
            version = saved[row.recipe_source.key]
            assert (version.source_summary, version.source_url) == (row.recipe_source.summary, row.recipe_source.url)
            assert row.note.tasted_on in version.draft.plan and goal in version.draft.goal
        print("Tk with prototype choices: saved four different references (TXT, Markdown, 2 linked notes)")
    finally:
        root.destroy()


def ranked(products, label, key=""):
    signal = Tasting(Note("2026-07-01", "가상 기록", "원하는 향"), "시연",
                     feedback=[("체리", "느꼈음", "좋았음")])
    record = Tasting(Note("2026-07-03", label, "시음"), "시연", key)
    return [r.product.key for r in discover(products, [signal, record])]


def check_collisions(book, products, index):
    gin = next(p for p in products if p.catalog_id == "sipsmith-sloe-gin")
    for name in ("슬로 진", "슬로진", "Sloe Gin"):
        print(name, "unlinked recommendations", ranked([gin], name))
        assert index.unique(name) is None and not ranked([gin], name, gin.key)
    # The shared alias must stay ambiguous even if only one result is currently visible.
    fixtures = [
        ("시연 몰트 1.2", "시연 몰트 12"), ("시연 몰트 1/2", "시연 몰트 12"),
        ("시연 몰트 1-2", "시연 몰트 12"), ("시연 ガク 12", "시연 カク 12"),
        ("시연 숙성 1", "시연 숙성 12"),
    ]
    totals = Counter()
    for a, b in fixtures:
        pair = [replace(gin, catalog_id=ident, name=label, korean_name=label, aliases=("시연 공통명",))
                for ident, label in zip(("a", "b"), (a, b))]
        left, right = pair
        seen = ranked(pair, a)
        assert ranked(pair, "시연 공통명", left.key) == [right.key]
        totals["untried"] += seen == [right.key]
        totals["shown"] += selected(book, pair, a, True) == [left.key]
        totals["producer"] += producer_key(pair, a) == left.key
        fixture = NameIndex(pair)
        assert fixture.unique(a) == left.key and fixture.unique(b) == right.key
        assert fixture.unique("시연 공통명") is None
        assert not fixture.tasting_candidates([Tasting(Note("2026-07", a, "시연"), "시연", right.key,
                                                       note_id=3)], a)
    print(f"Distinct label pairs ({len(fixtures)}):", dict(totals), "index separated all")


def sorted_lookup(keys):
    ordered = sorted(keys)

    def find(prefix):
        start = bisect_left(ordered, prefix)
        for i in range(start, len(ordered)):
            if not ordered[i].startswith(prefix):
                break
            yield ordered[i]

    return find


def compare_prefixes(index, use_marisa, timing):
    builders = {"bisect": sorted_lookup}
    if use_marisa:
        from importlib.metadata import version
        from marisa_trie import Trie

        builders["marisa-trie " + version("marisa-trie")] = lambda keys: Trie(keys).iterkeys
    for copies in (1, 1000):
        prefixes = [f"시연{i:04}" if copies > 1 else "" for i in range(copies)]
        keys = [head + term for head in prefixes for term in index.ids]
        terms = ["킬호만", "S", "kyro", "사라코", "없는제품", "감", "시", "Appleton"]
        queries = [prefixes[(i * 37) % copies] + normalize(terms[i % len(terms)]) for i in range(160)]
        expected = {term: {k for k in keys if k.startswith(term)} for term in set(queries)}
        for name, build in builders.items():
            lookup = build(keys)
            assert all(set(lookup(term)) == found for term, found in expected.items())
            if timing:
                build_ms = median(repeat(lambda: build(keys), number=1, repeat=7)) * 1000
                elapsed = repeat(lambda: [list(lookup(q)) for q in queries], number=20, repeat=7)
                print(f"{name}: {len(keys)} keys, build {build_ms:.3f}ms, "
                      f"160 prefix queries {median(elapsed) * 1000 / 20:.3f}ms")
        print(f"Prefix agreement on {len(keys)} keys: {len(expected)} unique prefixes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--marisa", action="store_true", help="include optional marisa-trie")
    parser.add_argument("--tk", action="store_true", help="pass proposed matches to hidden producer forms")
    parser.add_argument("--timing", action="store_true")
    args = parser.parse_args()
    catalog = load_catalog()
    names = NameIndex(catalog)
    with TemporaryDirectory() as folder:
        demo = Notebook(Path(folder) / "names.sqlite3")
        check_labels(demo, catalog, names)
        check_collisions(demo, catalog, names)
        check_local(demo, catalog, names)
        check_sources(demo, names, args.tk)
    compare_prefixes(names, args.marisa, args.timing)
