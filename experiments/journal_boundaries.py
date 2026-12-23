"""가상 파일에서 예시·인용이 취향이나 레시피 기준으로 섞이는지 확인한다.

python -m experiments.journal_boundaries
별도 환경에 markdown-it-py==4.0.0, mdurl==0.1.2를 설치하고 --markdown-it 옵션으로 비교한다.
"""
import argparse
from dataclasses import replace

from catalog import Product, price_edition_key, review_edition_relation
from demo import demo_notebook
from discovery import discover, history
from experiments.producer_reference import GOAL, current_records, fields
from notebook import label_key, notes_from_markdown
from producer import recipe_sketch


JOURNAL = """## 2026년 6월 14일 · 가상 에일 14 배치 2
사과 향이 좋았다.

> 복숭아 향이 좋았다.

~~~markdown
## 2026년 6월 15일 · 가상 에일 14 배치 1
솔향이 좋았다.
~~~

<!--
## 2026년 6월 16일 · 가상 에일 14 배치 3
바닐라 향이 좋았다.
-->

    초콜릿 향이 좋았다.

## 2026년 6월 17일 · 가상 에일 1 배치 2
첫 향을 기록했다.
"""
SAMPLE = Product("Example Ale 14", "가상 에일 14", "가상 양조장", "한국", "맥주", "", (),
                 "https://example.invalid/14", "2026-12-12", catalog_id="example-14")
OTHER = replace(SAMPLE, name="Example Ale 1", korean_name="가상 에일 1", catalog_id="example-1")
FLAVORS = ("사과", "복숭아", "솔향", "바닐라", "초콜릿")


def analysis_text(text):
    """분석용 사본에서만 제외한다. 인용한 본인의 글인지 모를 때도 자동 선호에서 뺀다."""
    from markdown_it import MarkdownIt

    lines = text.splitlines(keepends=True)
    for token in MarkdownIt("commonmark").parse(text):
        if token.type in {"blockquote_open", "code_block", "fence", "html_block"}:
            start, end = token.map
            lines[start:end] = ["\n"] * (end - start)
        elif token.type == "inline" and any(c.type in {"html_inline", "code_inline"} for c in token.children):
            raise ValueError("본문 안에 HTML이나 코드가 섞여 있어 해당 문단을 확인해야 합니다.")
    return "".join(lines)


def candidates(product, records, text):
    """명시한 제품명 전체와 배치 표기만 분리한다. 파일과 카탈로그를 자동 연결하지 않는다."""
    name, day, edition = fields(product, text)
    for record in records:
        note = record.note
        if day and not (note.tasted_on == day or note.tasted_on.startswith(day + "-")):
            continue
        title = label_key(note.drink)
        prefix = label_key(name)
        if title == prefix:
            part = note.edition
        elif title.startswith(prefix + " "):
            part = note.drink.split(maxsplit=len(name.split()))[-1]
            key = price_edition_key(product, part)
            if len(key) != 1 or key[0][0] != "batch":
                continue
        else:
            continue
        if edition and review_edition_relation(product, edition, part) != "표기 동일":
            continue
        yield replace(record, note=replace(note, edition=part))


def compare(book, stage, structured=False):
    records = [r for r in history(book) if r.note_id is None]
    pool = [replace(SAMPLE, name=f"Candidate {i}", korean_name=f"가상 후보 {i}",
                    catalog_id=f"candidate-{i}", flavor_tags=(term,)) for i, term in enumerate(FLAVORS)]
    suggested = {s.product.flavor_tags[0] for s in discover(pool, records)}
    print(stage, "· 시음", len(records), "· 추천된 가상 후보의 향미", sorted(suggested))
    if structured:
        assert len(records) == 6 and suggested == {"사과"}
    # 각 가상 시음 날짜는 고유하다. 파일에는 앱 기록 번호가 없다.
    a, b, c, d, e, f = ("2026-06-14", "2026-06-17", "2026-07-02",
                         "2026-07-03", "2026-07-04", "2026-07-05")
    cases = [
        (OTHER, "", {b}), (OTHER, "배치 2", {b}), (OTHER, "배치 14", set()),
        (SAMPLE, "", {a, c, d, e, f}), (SAMPLE, "배치 1", set()), (SAMPLE, "배치 3", set()),
        (SAMPLE, "배치 2", {a, c}), (SAMPLE, "Batch No. 2", {a, c}), (SAMPLE, "배치 02", {f}),
        (SAMPLE, "배치 12", {d}), (SAMPLE, "2026-06 배치 2", {a}), (SAMPLE, "2026-07 배치 2", {c}),
        (SAMPLE, "2026-07-04 배치 2", set()), (SAMPLE, "2026-07-04", {e}),
    ]
    for method in ("현재 검색", "제품명·날짜·배치 분리"):
        failed = []
        for product, suffix, expected in cases:
            query = f"{product.korean_name} {suffix}".strip()
            results = (current_records(book, product, query) if method == "현재 검색"
                       else candidates(product, records, query))
            actual = {r.note.tasted_on for r in results}
            if actual != expected:
                failed.append(query)
        print(method, f"{len(cases)-len(failed)}/{len(cases)}", failed)
        if structured and method != "현재 검색":
            assert not failed
    if structured:
        reference, = candidates(SAMPLE, records, "가상 에일 14 2026-06 배치 2")
        assert not reference.linked_product and not reference.key
        item = book.create_recipe(reference, recipe_sketch(reference, GOAL))
        saved, = book.recipe_versions(item.recipe_id)
        assert "2026-06-14 · 배치 2" in saved.source_summary and "사과 향이 좋았다." not in saved.source_summary
        assert all(term not in saved.source_summary for term in FLAVORS[1:])
        assert saved.source_kind == "내 시음 기록" and not saved.source_url


def same_day(book):
    second = book.path.parent / "가상 에일 14 배치 2_260614_210000.txt"
    copy = second.with_name(second.name + "의 사본.txt")
    second.write_text("두 번째 잔은 단맛이 약했다.", encoding="utf-8")
    copy.write_bytes(second.read_bytes())
    book.set_recommendation_files([*book.recommendation_files(), second, copy])
    records = [r for r in history(book) if r.note_id is None]
    matches = list(candidates(SAMPLE, records, "가상 에일 14 2026-06-14 배치 2"))
    assert len(matches) == 2 and len({r.recipe_source.key for r in matches}) == 2
    assert {r.note.body for r in matches} == {"사과 향이 좋았다.", "두 번째 잔은 단맛이 약했다."}
    chosen, = [r for r in matches if "두 번째 잔" in r.note.body]
    saved = book.create_recipe(chosen, recipe_sketch(chosen, GOAL))
    loaded, = book.recipe_versions(saved.recipe_id)
    assert loaded.product_key == chosen.recipe_source.key
    assert chosen.note.body not in loaded.source_summary and "사과 향이 좋았다." not in loaded.source_summary
    print("같은 날 같은 배치 · 메모 두 건 유지 · 동일 사본 한 건 제외 · 선택한 메모의 식별자만 저장")


def run(use_markdown_it):
    with demo_notebook() as book:
        root = book.path.parent
        original = root / "가상 시음.md"
        original.write_text(JOURNAL, encoding="utf-8-sig")
        fixtures = [
            ("가상 에일 14 Batch No. 2_260702_100000.txt", "두 번째 시음", "cp949"),
            ("Notes_260703_100000.txt", "가상 에일 14 배치 12\n세 번째 시음", "utf-16"),
            ("가상 에일 14_260704_100000.txt", "배치를 모르는 날", "utf-8"),
            ("가상 에일 14 배치 02_260705_100000.txt", "앞자리 0 확인 필요", "utf-8"),
        ]
        paths = []
        for filename, content, encoding in fixtures:
            path = root / filename
            path.write_text(content, encoding=encoding)
            paths.append(path)
        book.set_recommendation_files([original, *paths])
        compare(book, "원문")
        if use_markdown_it:
            before = original.read_bytes()
            cleaned = root / "분석용 시음.md"
            text = analysis_text(original.read_text(encoding="utf-8-sig"))
            assert len(notes_from_markdown(text)) == 2
            cleaned.write_text(text, encoding="utf-8")
            book.set_recommendation_files([cleaned, *paths])
            compare(book, "블록 분리", structured=True)
            same_day(book)
            assert before == original.read_bytes()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--markdown-it", action="store_true")
    run(parser.parse_args().markdown_it)
