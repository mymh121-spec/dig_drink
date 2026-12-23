"""생산자 모드에서 기주 용량을 바꿀 때 자동 문구와 직접 적은 메모를 구분한다.

python -m experiments.recipe_refresh [--tk] [--patch]
임시 DB와 공개 카탈로그, 가상 시음만 쓴다. 앱에는 자동 재계산을 추가하지 않는다.
"""

import argparse
from dataclasses import asdict, replace
from fractions import Fraction
from itertools import permutations
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

from catalog import load_catalog
from discovery import RecipeReference, Tasting
from notebook import Note, Notebook
from producer import recipe_sketch, resolve_brief


OLD = "기주 500mL로 단맛을 줄여줘"
NEW = "기주 1L로 단맛을 줄여줘"
MEMO = "\n직접 쓴 메모 · 지난번 500mL 시료와 색상표 비교"
AMOUNT = re.compile(r"기주 \d+(?:\.\d+)?(?:mL|cL|L)로 단맛을 줄여줘")


def snapshot(reference, generated):
    """실험에서 자동 작성 직후만 별도 보관하는 정보. 기존 레시피에 이 정보가 있다고 가정하지 않는다."""
    product = reference.linked_product if isinstance(reference, (RecipeReference, Tasting)) else reference
    return {
        "source": dict(reference.recipe_source._asdict()),
        "catalog_id": product.catalog_id,
        "parameters": asdict(product.fruit_infusion),
        "generated": asdict(generated),
    }


def preview(reference, origin, form):
    """고정된 구상 문장에서 용량만 바뀌는 경우에만 새 문구를 제안한다."""
    if not origin or not AMOUNT.fullmatch(form.goal):
        return None
    product = reference.linked_product if isinstance(reference, (RecipeReference, Tasting)) else reference
    if not product or not product.fruit_infusion:
        return None
    old_goal = origin["generated"]["goal"]
    if not AMOUNT.fullmatch(old_goal):
        return None
    old = recipe_sketch(reference, old_goal)
    if origin != snapshot(reference, old):
        return None
    # 본문 중간의 직접 수정은 재작성하지 않는다. 끝에 덧붙인 메모는 원문으로 보존한다.
    if form.plan != old.plan and not form.plan.startswith(old.plan + "\n"):
        return None
    fresh = recipe_sketch(reference, form.goal)
    title = fresh.title if form.title == old.title else form.title
    return replace(form, title=title, plan=fresh.plan + form.plan[len(old.plan):])


def save_as_editor(book, reference, draft, use_tk):
    if not use_tk:
        v1 = book.create_recipe(reference, draft)
        book.revise_recipe(v1.recipe_id, v1.version, replace(draft, goal=NEW))
        return v1.recipe_id

    import tkinter as tk
    from recipe_ui import RecipeDialog

    root = tk.Tk()
    root.withdraw()
    callback_errors = []
    root.report_callback_exception = lambda _, error, tb: callback_errors.append(error)
    try:
        with patch("recipe_ui.messagebox.showerror") as errors, \
                patch("recipe_ui.messagebox.askyesno", return_value=False) as confirms:
            editor = RecipeDialog(root, book, product=reference, draft=draft)
            editor.withdraw()
            editor.save_button.invoke()
            editor.goal_var.set(NEW)
            editor.save_button.invoke()
            errors.assert_not_called()
            confirms.assert_not_called()
            assert editor.versions[0].version == 2
            recipe_id = editor.versions[0].recipe_id
            editor.close()
            check_editor(root, book, reference, draft)
            assert not callback_errors, callback_errors
            errors.assert_not_called()
            confirms.assert_not_called()
            return recipe_id
    finally:
        root.destroy()


def preview_panel(editor, reference, origin):
    """실험 창의 입력란만 변경한다. 저장은 기존 버전 저장 버튼을 사용한다."""
    from tkinter import ttk

    saved = editor.versions[0]
    before = editor.form_draft()
    after = preview(reference, origin, before)
    assert after is not None and editor.version_index == 0
    box = ttk.LabelFrame(editor, text="용량 변경 미리보기", padding=6)
    box.pack(fill="x", before=editor.winfo_children()[0])
    left = [before.title, *before.plan.splitlines()]
    right = [after.title, *after.plan.splitlines()]
    assert len(left) == len(right)
    for col, name in enumerate(("현재", "변경 후")):
        rows = [pair[col] for pair in zip(left, right) if pair[0] != pair[1]]
        ttk.Label(box, text="\n".join([name, *rows]), wraplength=320).grid(row=0, column=col, sticky="nw")

    def apply():
        latest = editor.notebook.recipe_versions(saved.recipe_id)[0]
        if (editor.version_index != 0 or editor.versions[0] != saved or latest != saved
                or editor.form_draft() != before):
            editor.status.set("초안이나 저장된 버전이 바뀌었습니다. 다시 확인해 주세요.")
        else:
            editor.title_var.set(after.title)
            editor.plan.delete("1.0", "end")
            editor.plan.insert("1.0", after.plan)
            editor.status.set("입력란에 반영했습니다. 확인한 뒤 버전으로 저장하세요.")
        box.destroy()

    cancel = ttk.Button(box, text="취소", command=box.destroy)
    accept = ttk.Button(box, text="초안에 반영", command=apply)
    cancel.grid(row=1, column=0)
    accept.grid(row=1, column=1)
    return cancel, accept


def check_editor(root, book, reference, draft):
    from recipe_ui import RecipeDialog

    saved = book.create_recipe(reference, draft)
    origin = snapshot(reference, recipe_sketch(reference, OLD))
    editor = RecipeDialog(root, book, recipes=[saved])
    editor.withdraw()
    editor.goal_var.set(NEW)
    before = editor.form_draft()
    cancel, _ = preview_panel(editor, reference, origin)
    labels = [item.cget("text") for item in cancel.master.winfo_children() if item.winfo_class() == "TLabel"]
    assert "500mL 기준" in labels[0] and "1000mL 기준" in labels[1]
    assert all("색상표" not in label for label in labels)
    cancel.invoke()
    assert editor.form_draft() == before
    _, accept = preview_panel(editor, reference, origin)
    editor.plan.insert("end", "\n추가 메모")
    edited = editor.form_draft()
    accept.invoke()
    assert "다시 확인" in editor.status.get() and editor.form_draft() == edited
    _, accept = preview_panel(editor, reference, origin)
    accept.invoke()
    fresh = recipe_sketch(reference, NEW)
    expected = replace(fresh, plan=fresh.plan + MEMO + "\n추가 메모")
    assert editor.form_draft() == expected
    assert book.recipe_versions(saved.recipe_id) == [saved]
    editor.save_button.invoke()
    second, first = Notebook(book.path).recipe_versions(saved.recipe_id)
    assert first == saved and second.draft == expected
    editor.goal_var.set(OLD)
    pending = editor.form_draft()
    _, accept = preview_panel(editor, reference, snapshot(reference, fresh))
    latest = Notebook(book.path).revise_recipe(saved.recipe_id, second.version, replace(expected, title="다른 창"))
    accept.invoke()
    assert "다시 확인" in editor.status.get() and editor.form_draft() == pending
    assert book.recipe_versions(saved.recipe_id) == [latest, second, first]
    print("실험용 편집창 · 취소, 추가 메모, 명시적 저장, 다른 창에서 먼저 저장한 경우 확인")


def baseline(folder, reference, use_tk):
    generated = recipe_sketch(reference, OLD)
    draft = replace(generated, plan=generated.plan + MEMO)
    book = Notebook(folder / "editor.db")
    recipe_id = save_as_editor(book, reference, draft, use_tk)
    v2, v1 = Notebook(book.path).recipe_versions(recipe_id)
    assert v1.draft == draft and v2.draft == replace(draft, goal=NEW)
    assert "500mL" in v2.draft.title and "500mL 기준" in v2.draft.plan
    replacement = recipe_sketch(reference, v2.draft.goal)
    assert "1000mL 기준" in replacement.plan and MEMO not in replacement.plan
    print("Tk 저장" if use_tk else "DB 저장", "· 목표 1L, 제목·본문 500mL · 전체 재작성 시 직접 쓴 메모 누락")


def compare_rounding(product):
    """이 고정 표본에서만 유효숫자 네 자리로 반올림해 표시값 재사용과 원자료 환산을 비교한다."""
    def rounded(amount):
        assert 1 <= amount < 1000
        digits = len(str(int(amount)))
        return round(amount, 4 - digits)

    sizes = (100, 125, 200, 250, 330, 375, 500, 700, 750, 1000, 1250, 1500)
    source = product.fruit_infusion
    shown, drafts, origins = {}, {}, {}
    for ml in sizes:
        drafts[ml] = recipe_sketch(product, OLD.replace("500mL", f"{ml}mL"))
        origins[ml] = snapshot(product, drafts[ml])
        row = re.search(r"슬로 열매 약 ([\d.]+)~([\d.]+)g", drafts[ml].plan)
        assert row
        shown[ml] = tuple(Fraction(v) for v in row.groups())
        assert shown[ml] == tuple(rounded(Fraction(v) * ml / Fraction(source.base_ml))
                                  for v in (source.fruit_min_g, source.fruit_max_g))
    different, via_float = {}, 0
    for before, after in permutations(sizes, 2):
        changed = replace(drafts[before], goal=drafts[after].goal, plan=drafts[before].plan + MEMO)
        assert preview(product, origins[before], changed) == replace(drafts[after], plan=drafts[after].plan + MEMO)
        old = shown[before]
        rescaled = tuple(rounded(v * after / before) for v in old)
        via_float += tuple(Fraction(f"{float(v) * after / before:.4g}") for v in old) != shown[after]
        if rescaled != shown[after]:
            different[before, after] = max(abs(a - b) for a, b in zip(rescaled, shown[after]))
    assert different[500, 1000] == Fraction(1, 10)
    total = len(sizes) * (len(sizes) - 1)
    print(f"표시값 재환산 시 원자료와 차이 · 분수 {len(different)}/{total}, 최대 {float(max(different.values()))}g"
          f" · 부동소수점 {via_float}/{total}")


def guard_comparison(saved, reference, form, candidate, use_patch):
    """미리보기를 연 뒤에도 편집 중인 초안이나 기준이 달라질 수 있다."""
    before = {"id": saved.recipe_id, "version": saved.version, "form": asdict(form),
              "source": snapshot(reference, recipe_sketch(reference, OLD))}
    after = dict(before, form=asdict(candidate))
    changes = [
        ("같은 입력", before),
        ("메모 추가", dict(before, form=asdict(replace(form, plan=form.plan + "\n추가 메모")))),
        ("제목 변경", dict(before, form=asdict(replace(form, title="내 제목")))),
        ("목표 변경", dict(before, form=asdict(replace(form, goal=OLD)))),
        ("기준 변경", dict(before, source=None)),
        ("다른 레시피", dict(before, id=saved.recipe_id + 1)),
        ("새 버전", dict(before, version=saved.version + 1)),
    ]
    if use_patch:
        import jsonpatch
        plain = jsonpatch.make_patch(before, after)
        guarded = jsonpatch.JsonPatch([{"op": "test", "path": "", "value": before}, *plain.patch])
    unguarded_changes = []
    for i, (label, live) in enumerate(changes):
        original = json.dumps(live, sort_keys=True)
        expected = after if i == 0 else None
        assert (after if live == before else None) == expected
        if use_patch:
            changed = plain.apply(live)
            if i and changed != live:
                unguarded_changes.append(label)
            try:
                updated = guarded.apply(live)
            except jsonpatch.JsonPatchTestFailed:
                updated = None
            assert updated == expected and json.dumps(live, sort_keys=True) == original
    print("미리보기 후 Python 전체 비교 · 동일 1건 적용, 변경 6건 보류")
    if use_patch:
        assert len(unguarded_changes) == 6
        print(f"jsonpatch {jsonpatch.__version__} · 사전 검사 없이 6건 반영, test 추가 시 6건 보류")


def experiment(folder, reference, use_patch):
    book = Notebook(folder / "preview.db")
    generated = recipe_sketch(reference, OLD)
    origin_path = folder / "generated.json"
    origin_path.write_text(json.dumps(snapshot(reference, generated), ensure_ascii=False), encoding="utf-8")
    draft = replace(generated, plan=generated.plan + MEMO)
    first = book.create_recipe(reference, draft)
    note = Note("2026-10-12", "가상 시료", "색상이 밝았다.", "시험 A")
    note_id = book.save(note)
    book.link_recipe_tasting(first.recipe_id, first.version, note_id)
    book = Notebook(book.path)
    origin = json.loads(origin_path.read_text(encoding="utf-8"))
    [saved] = book.recipe_versions(first.recipe_id)
    assert saved == first
    form = replace(saved.draft, goal=NEW)
    candidate = preview(reference, origin, form)
    fresh = recipe_sketch(reference, NEW)
    assert candidate == replace(fresh, plan=fresh.plan + MEMO)
    assert candidate.plan.count(MEMO) == 1 and NEW in candidate.title
    assert preview(reference, origin, replace(form, title="직접 쓴 제목")).title == "직접 쓴 제목"
    equivalent = preview(reference, origin, replace(form, goal=OLD.replace("500mL", "50cL")))
    assert equivalent.plan == draft.plan
    assert preview(reference, origin, replace(form, goal=OLD)).plan == draft.plan

    # 같은 URL 및 요약이라도 계산에 사용한 구조화된 수치가 달라질 수 있다.
    altered = replace(reference, fruit_infusion=replace(reference.fruit_infusion, fruit_min_g=249))
    assert reference.recipe_source == altered.recipe_source
    assert recipe_sketch(altered, NEW).plan != fresh.plan
    review = [
        (reference, None, form),
        (reference, origin, replace(form, plan=form.plan.replace("500mL 기준", "실측량 기준"))),
        (reference, origin, replace(form, goal="완성량 1L로 단맛을 줄여줘")),
        (reference, origin, replace(form, goal="기주 1L로 단맛을 더해줘")),
        (altered, origin, form),
        (replace(reference, recipe_url="https://example.invalid/other"), origin, form),
    ]
    assert all(preview(*case) is None for case in review)
    assert book.recipe_versions(first.recipe_id) == [first]
    guard_comparison(saved, reference, form, candidate, use_patch)
    second = book.revise_recipe(first.recipe_id, first.version, candidate)
    assert book.revise_recipe(second.recipe_id, second.version, candidate) == second
    try:
        book.revise_recipe(first.recipe_id, first.version, form)
    except ValueError as error:
        assert "다른 창" in str(error)
    else:
        raise AssertionError("이전 버전으로 덮어씀")
    book = Notebook(book.path)
    assert book.recipe_versions(first.recipe_id) == [second, first]
    assert book.recipe_tastings(first.recipe_id, first.version) == [(note_id, note)]
    assert not book.recipe_tastings(second.recipe_id, second.version)
    # 두 번째 버전의 갱신 기준도 사용자가 추가한 메모와 구별한다.
    restored = preview(reference, snapshot(reference, fresh), replace(second.draft, goal=OLD))
    assert restored == first.draft
    third = book.revise_recipe(second.recipe_id, second.version, restored)
    assert Notebook(book.path).recipe_versions(first.recipe_id) == [third, second, first]
    assert not book.recipe_tastings(third.recipe_id, third.version)
    print(f"갱신 미리보기 · 직접 쓴 제목·메모 유지, 확인 필요 {len(review)}건 보류, 첫 시음은 첫 버전에만 남음")


def linked_tasting(folder, reference):
    book = Notebook(folder / "linked.db")
    interest, _ = book.save_interest(reference)
    note = Note("2026-10-12", "가상 기준 시음", "색상이 밝았다.", "시연")
    note_id = book.save(note, interest_id=interest)

    def read_source():
        tasting, _ = resolve_brief([reference], f"내 기록에서 기록 {note_id}번", OLD, notebook=Notebook(book.path))
        return tasting

    tasting = read_source()
    assert tasting.linked_product == reference
    initial = recipe_sketch(tasting, OLD)
    saved = book.create_recipe(tasting, initial)
    source = snapshot(tasting, initial)
    modified = replace(initial, goal=NEW, plan=initial.plan + MEMO)
    assert preview(tasting, source, modified).plan == recipe_sketch(tasting, NEW).plan + MEMO
    book.save(replace(note, body="가상 메모 정정"), note_id)
    edited = read_source()
    assert recipe_sketch(edited, OLD) == initial
    assert preview(edited, source, modified) == preview(tasting, source, modified)
    book.save(note, note_id)
    assert preview(read_source(), source, modified) is not None
    assert book.unlink_interest_tasting(interest, note_id)
    assert preview(read_source(), source, modified) is None
    assert Notebook(book.path).recipe_versions(saved.recipe_id) == [saved]
    assert note.body not in saved.source_summary
    print("기준 시음 · 본문은 초안에서 제외하고 제품 연결이 풀리면 재확인")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tk", action="store_true", help="숨긴 Tk 창의 저장 버튼으로 동작 확인")
    parser.add_argument("--patch", action="store_true", help="별도 환경의 jsonpatch와 비교")
    args = parser.parse_args()
    product = next(p for p in load_catalog() if p.catalog_id == "sipsmith-sloe-gin")
    with TemporaryDirectory() as tmp:
        baseline(Path(tmp), product, args.tk)
        compare_rounding(product)
        experiment(Path(tmp), product, args.patch)
        linked_tasting(Path(tmp), product)
