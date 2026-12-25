"""제품명만 고쳤을 때 공개 평, 미시음 추천, 새 레시피가 어느 제품을 쓰는지 검사한다.

python -m experiments.tasting_reassignment [--tk] [--hypothesis]
모든 쓰기는 임시 DB에서만 실행한다. 실제 사용자가 제품을 바꿨는지는 이름만으로 추정하지 않는다.
"""

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import astuple, dataclass, replace
from datetime import date
from itertools import permutations
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch

from catalog import load_catalog
from discovery import discover, flavor_key, history, in_budget
from experiments.product_names import NameIndex, labels
from notebook import Note, Notebook, Observation
from producer import recipe_sketch, resolve_brief
from public_review_ui import comparison_sections


PRODUCTS = load_catalog()
INDEX = NameIndex(PRODUCTS)
A, B = [next(p for p in PRODUCTS if p.catalog_id == key)
        for key in ("sierra-nevada-pale-ale", "gorilla-busan-pale-ale")]
BASE = Note("2026-07-17", A.korean_name, "감귤 향이 좋았다.", conditions="가상 시음")
CORRECTED = replace(BASE, drink=B.korean_name)


@dataclass(frozen=True)
class State:
    ident: int
    note: Note
    link: tuple
    trial: tuple
    feedback: tuple


def read(db, ident):
    rows = db.execute("""
        SELECT n.tasted_on, n.drink, n.body, n.edition, n.conditions, i.id, i.product_key,
               r.recipe_id, r.version, o.id, o.descriptor, o.perceived, o.preference, o.source_text, o.source_url
        FROM notes n
        LEFT JOIN interest_tastings t ON t.note_id=n.id
        LEFT JOIN interests i ON i.id=t.interest_id
        LEFT JOIN recipe_tastings r ON r.note_id=n.id
        LEFT JOIN observations o ON o.note_id=n.id
        WHERE n.id=? ORDER BY o.id
    """, (ident,)).fetchall()
    if not rows:
        return None
    row = rows[0]
    return State(ident, Note(*row[:5]), row[5:7], row[7:9],
                 tuple(r[9:] for r in rows if r[9] is not None))


def opened(book, ident):
    with closing(sqlite3.connect(book.path)) as db:
        return read(db, ident)


def decision(current_key, name):
    suggested = INDEX.unique(name)
    if not suggested:
        return "직접 확인"
    return "같은 제품" if current_key == suggested else "연결 확인"


def confirmed_change(book, expected, draft, chosen):
    """확인한 대상만 반영한다. chosen=None은 사용자가 연결 해제를 따로 선택한 경우다."""
    draft.validate()
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        if read(db, expected.ident) != expected:
            return False
        if chosen and not db.execute(
                "SELECT 1 FROM interests WHERE id=? AND product_key=?", chosen).fetchone():
            return False
        db.execute("UPDATE notes SET tasted_on=?, drink=?, body=?, edition=?, conditions=? WHERE id=?",
                   (*astuple(draft), expected.ident))
        if chosen is None:
            db.execute("DELETE FROM interest_tastings WHERE note_id=?", (expected.ident,))
        else:
            db.execute("""INSERT INTO interest_tastings(note_id,interest_id) VALUES (?,?)
                          ON CONFLICT(note_id) DO UPDATE SET interest_id=excluded.interest_id""",
                       (expected.ident, chosen[0]))
    return True


def targets(book, products):
    return {p.key: (book.save_interest(p)[0], p.key) for p in products}


def suggested_keys(book, ident, pair):
    return [s.product.key for s in discover(pair, history(book, note_id=ident))]


def reference(book, ident):
    source, goal = resolve_brief(PRODUCTS, f"내 기록에서 기록 {ident}번", "감귤 향을 유지해줘", notebook=book)
    return source, recipe_sketch(source, goal)


def inspect(book, ident, correct):
    """이 실험에서는 사용자가 실제 마신 제품을 부산 페일 에일이라고 확인했다."""
    target, other = (B, A) if correct else (A, B)
    item = opened(book, ident)
    assert item.note.drink == B.korean_name and item.link[1] == target.key
    feedback, key = book.tasting_feedback(ident)
    personal, producer, public = comparison_sections(item.note, [o for _, o in feedback], INDEX.products[key])
    assert B.korean_name in personal[0] and target.url in producer
    assert (A.reviews[0].url in public) == (not correct)
    [suggestion] = discover([A, B], history(book, note_id=ident))
    assert suggestion.product.key == other.key and B.korean_name in suggestion.evidence_text()
    tasting, draft = reference(book, ident)
    assert tasting.linked_product == target and tasting.recipe_source.url == target.recipe_source.url
    assert B.korean_name in draft.title
    return tasting, draft


def check_pairs(path):
    book = Notebook(path)
    links = targets(book, PRODUCTS)
    same = unknown = different = common = 0
    for p in PRODUCTS:
        for label in labels(p):
            status = decision(p.key, label)
            same += status == "같은 제품"
            unknown += status == "직접 확인"
            assert status != "연결 확인"
    assert decision(A.key, "내가 붙인 별명") == "직접 확인"
    for p, q in permutations(PRODUCTS, 2):
        assert decision(p.key, q.korean_name) == "연결 확인"
        different += 1
        shared = {flavor_key(t) for t in p.flavor_tags} & {flavor_key(t) for t in q.flavor_tags}
        if not shared:
            continue
        common += 1
        term = next(t for t in p.flavor_tags if flavor_key(t) in shared)
        one = replace(BASE, drink=p.korean_name, body="가상 시음")
        ident = book.save(one, interest_id=links[p.key][0])
        book.save_observation(ident, Observation(term, "느꼈음", "좋았음"))
        two = replace(one, drink=q.korean_name)
        try:
            book.save(two, ident)
        except ValueError as exc:
            assert "제품이 달라졌습니다" in str(exc)
        else:
            raise AssertionError("제품 확인 없는 이름 변경")
        before = opened(book, ident)
        book.revise_tasting(book.edit_state(ident), two, target=q)
        assert suggested_keys(book, ident, [p, q]) == [p.key]
        assert opened(book, ident).feedback == before.feedback
    print(f"이름 확인 · 같은 제품 {same}, 직접 확인 {unknown}, 다른 한글명 {different}")
    print(f"공통 향미가 있는 {common}쌍 · 무확인 변경 차단, 연결 정정 후 모두 추천에서 제외")


def continuity(path):
    book = Notebook(path)
    links = targets(book, [A, B])
    ident = book.save(BASE, interest_id=links[A.key][0])
    obs = Observation("감귤", "느꼈음", "좋았음", "가상으로 직접 추가한 자료", "https://example.invalid/source")
    book.save_observation(ident, obs)
    saved = book.create_recipe(*reference(book, ident))
    before = opened(book, ident)
    assert confirmed_change(book, before, CORRECTED, links[B.key])
    book = Notebook(path)
    tasting, draft = inspect(book, ident, True)
    second = book.create_recipe(tasting, draft)
    assert saved.source_url == A.recipe_url and second.source_url == B.url
    assert book.recipe_versions(saved.recipe_id) == [saved]
    assert [n for n, _ in book.search(B.korean_name)] == [ident]
    assert not book.search(A.korean_name)
    assert book.interest_tastings(links[A.key][0]) == []
    assert book.interest_tastings(links[B.key][0]) == [(ident, CORRECTED)]
    assert opened(book, ident).feedback == before.feedback
    assert obs.source_url in comparison_sections(CORRECTED, [obs], B)[2]
    print("연결 정정 후 이전 초안은 A, 공개 비교·새 초안은 B · 개인 응답과 직접 저장한 URL 보존")


def conflicts(path):
    book = Notebook(path)
    write = Notebook(path)
    links = targets(book, [A, B])
    aid, bid = links[A.key][0], links[B.key][0]
    ident = book.save(BASE, interest_id=aid)
    recipe = book.create_recipe(*reference(book, ident))
    answer = Observation("감귤", "느꼈음", "좋았음")
    number = book.save_observation(ident, answer)
    missed = 0
    for operation in (
        lambda: write.save(replace(BASE, conditions="별도 조건"), ident),
        lambda: write.save_observation(ident, replace(answer, preference="아쉬웠음"), number),
        lambda: write.save_observation(ident, Observation("솔향", "못 느꼈음")),
        lambda: write.link_recipe_tasting(recipe.recipe_id, recipe.version, ident),
        lambda: write.unlink_interest_tasting(aid, ident),
        lambda: write.link_interest_tasting(bid, ident),
    ):
        before = opened(book, ident)
        operation()
        latest = opened(book, ident)
        assert before != latest
        missed += before.note == latest.note
        assert not confirmed_change(book, before, CORRECTED, links[B.key])
        assert opened(book, ident) == latest
    assert missed == 5
    write.save(CORRECTED, ident)
    before = opened(book, ident)
    assert not confirmed_change(book, before, BASE, (bid, A.key))
    assert opened(book, ident) == before
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TRIGGER simulate_failure BEFORE UPDATE OF interest_id ON interest_tastings
                      BEGIN SELECT RAISE(ABORT, 'test rollback'); END""")
    try:
        confirmed_change(book, before, BASE, links[A.key])
    except sqlite3.IntegrityError as error:
        assert "test rollback" in str(error)
    else:
        raise AssertionError("실패 주입 누락")
    assert opened(book, ident) == before
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TRIGGER simulate_failure")
    write.save(replace(BASE, body="다른 행"))
    assert confirmed_change(book, before, BASE, links[A.key])
    assert opened(book, ident) == replace(before, note=BASE, link=links[A.key])
    assert book.recipe_tastings(recipe.recipe_id, recipe.version) == [(ident, BASE)]
    print(f"시음 다섯 칸만 비교하면 놓치는 변경 {missed}/6 · 함께 확인하면 6건 모두 보류")
    print("대상 불일치 보류 · 다른 행 허용 · 저장 중 실패 시 두 변경 모두 취소")


def current_choice(dialog, index):
    """미시음 추천의 기존 번호와 재조회한 번호를 대조한다. 이전 목록과 선택은 건드리지 않는다."""
    assert dialog.discovery_mode
    book, bounds = dialog.notebook, dialog.discovery_bounds
    pool = book.catalog_with_prices(dialog.discovery_pool, bounds)
    latest = [s for s in discover(pool, history(book)) if in_budget(s.product, bounds, date.today())]
    old = dialog.matches[index]
    if index >= len(latest) or latest[index].product.key != old.key:
        return False
    return dialog.discoveries[old.key] == latest[index].summary


def numbered_import(dialog, number):
    """직구 요청에서 후보가 달라졌을 때 제품을 바꿔 열지 않고 선택지를 알린다."""
    if not 1 <= number <= len(dialog.matches):
        dialog.reply.set("현재 목록에 있는 번호를 골라 주세요.")
        return
    if not current_choice(dialog, number - 1):
        name = dialog.matches[number - 1].korean_name
        dialog.reply.set(f"추천이 바뀌었습니다. 기존 {number}번을 보려면 ‘{name} 직구’라고 입력하거나 "
                         "미시음 추천을 다시 요청해 주세요.")
        return
    dialog.submit_request(f"{number}번 직구")


def check_windows(root, folder):
    from app import App
    import tkinter as tk

    for pending in (True, False):
        book = Notebook(folder / f"form-{pending}.db")
        links = targets(book, [A, B])
        win = tk.Toplevel(root)
        win.withdraw()
        ui = App(win, book, demo=True)
        with patch("app.messagebox.showerror") as error, patch(
                "app.messagebox.askyesno", return_value=False) as confirm:
            if pending:
                item = next(i for i in book.interests() if i.product_key == A.key)
                assert ui.start_interest_tasting(item)
                ui.body.insert("end", BASE.body)
            else:
                ui.load_note(book.save(BASE, interest_id=links[A.key][0]), BASE)
            ui.fields["drink"].set(B.korean_name)
            with patch("app.messagebox.askyesnocancel", return_value=False):
                ui.save()
            if pending:
                error.assert_called_once()
                assert ui.open_id is None and not book.search(B.korean_name)
                win.destroy()
                continue
            assert ui.open_id and ui.open_note.drink == B.korean_name
            inspect(book, ui.open_id, False)
            with patch("app.show_public_comparison") as view:
                ui.compare_public()
                assert view.call_args.args[-1].key == A.key and view.call_args.args[1] == ui.open_note
            ui.design_from_note()
            ui.producer.change.set("감귤 향을 유지해줘")
            with patch("recipe_ui.RecipeDialog") as editor:
                ui.producer.propose()
                assert editor.call_args.kwargs["product"].linked_product == A
            query = "아직 안 마신 맥주 추천해줘"
            ui.request_text.set(query)
            ui.ask_for_drink()
            dialog = ui.request_window
            dialog.withdraw()
            assert [p.key for p in dialog.matches] == [B.key] and current_choice(dialog, 0)
            error.assert_not_called()
            confirm.assert_not_called()

            # 독립 실험의 확인 단계에서 B를 직접 지정한 뒤 같은 창에서 다시 읽는다.
            old = opened(book, ui.open_id)
            assert confirmed_change(book, old, old.note, links[B.key])
            ui.load_note(ui.open_id, old.note)
            inspect(book, ui.open_id, True)
            with patch("app.show_public_comparison") as view:
                ui.compare_public()
                assert view.call_args.args[-1].key == B.key
            with patch("recipe_ui.RecipeDialog") as editor:
                ui.design_from_note("감귤 향을 유지해줘")
                assert editor.call_args.kwargs["product"].linked_product == B
            assert not current_choice(dialog, 0) and dialog.matches[0].key == B.key
            with patch("app.show_direct_routes") as direct:
                dialog.submit_request("첫 번째 술 직구")
                assert direct.call_args.args[1].key == B.key
                direct.reset_mock()
                previous = (dialog.listing.get(0, "end"), dialog.listing.curselection())
                numbered_import(dialog, 1)
                direct.assert_not_called()
                assert B.korean_name in dialog.reply.get()
                assert (dialog.listing.get(0, "end"), dialog.listing.curselection()) == previous
                dialog.submit_request(f"{B.korean_name} 직구")
                assert direct.call_args.args[1].key == B.key
                dialog.submit_request(query)
                assert [p.key for p in dialog.matches] == [A.key] and current_choice(dialog, 0)
                numbered_import(dialog, 1)
                assert direct.call_args.args[1].key == A.key
                assert direct.call_count == 2
            error.assert_not_called()
        win.destroy()
    print("Tk · 관심 제품과 이름이 다른 새 시음은 보류 · 이전 시음 수정 후 연결 정정 확인")
    print("Tk · 첫 번째 술 직구는 정정 전 목록의 B 유지 · 번호 재확인으로 변경 감지 · 새 추천 후 A")


def stateful(folder):
    # Hypothesis의 보조 파일도 실험용 폴더에만 둔다.
    from hypothesis import __version__, settings
    from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, run_state_machine_as_test
    from hypothesis.strategies import booleans

    counters = Counter()

    class Edits(RuleBasedStateMachine):
        def __init__(self):
            super().__init__()
            self.space = TemporaryDirectory(dir=folder)
            self.book = Notebook(Path(self.space.name) / "sequence.db")
            self.links = targets(self.book, [A, B])
            self.ident = self.book.save(BASE, interest_id=self.links[A.key][0])
            self.note, self.link = BASE, self.links[A.key]
            self.responses = ()
            counters["cases"] += 1
            self.preview()

        @rule()
        def preview(self):
            self.pending = opened(self.book, self.ident)
            self.displayed = self.note, self.link, self.responses

        @rule()
        def external_note(self):
            self.note = replace(self.note, conditions=self.note.conditions + "!")
            self.book.save(self.note, self.ident)

        @rule()
        def external_answer(self):
            answer = Observation("감귤", "느꼈음", "좋았음")
            num = self.book.save_observation(self.ident, answer)
            self.responses += ((num, *astuple(answer)),)

        @rule()
        def external_link(self):
            if self.link:
                self.book.unlink_interest_tasting(self.link[0], self.ident)
                self.link = None
            else:
                self.link = self.links[B.key]
                self.book.link_interest_tasting(self.link[0], self.ident)

        @rule(to_b=booleans(), detach=booleans())
        def approve(self, to_b, detach):
            product = B if to_b else A
            draft = replace(self.pending.note, drink=product.korean_name)
            selected = None if detach else self.links[product.key]
            expected = self.displayed == (self.note, self.link, self.responses)
            counters["accepted" if expected else "conflicts"] += 1
            assert confirmed_change(self.book, self.pending, draft, selected) == expected
            if expected:
                self.note, self.link = draft, selected

        @invariant()
        def check(self):
            expected = State(self.ident, self.note, self.link or (None, None), (None, None), self.responses)
            assert opened(self.book, self.ident) == expected

        def teardown(self):
            self.space.cleanup()

    opts = settings(max_examples=30, stateful_step_count=12, database=None, deadline=None, derandomize=True)
    run_state_machine_as_test(Edits, settings=opts)
    assert counters["accepted"] and counters["conflicts"]
    print(f"Hypothesis {__version__} · 상태 초기화 {counters['cases']}회 · "
          f"적용 {counters['accepted']}, 보류 {counters['conflicts']} · 저장 상태 불일치 없음")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tk", action="store_true")
    parser.add_argument("--hypothesis", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        check_pairs(folder / "pairs.db")
        continuity(folder / "corrected.db")
        conflicts(folder / "conflicts.db")
        if args.tk:
            import tkinter as tk
            root = tk.Tk()
            root.withdraw()
            try:
                check_windows(root, folder)
            finally:
                root.destroy()
        if args.hypothesis:
            with patch.dict("os.environ", HYPOTHESIS_STORAGE_DIRECTORY=str(folder / "hypothesis")):
                stateful(folder)


if __name__ == "__main__":
    main()
