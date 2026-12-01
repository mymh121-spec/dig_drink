import tkinter as tk
from tkinter import ttk

from notebook import label_key, perception_groups


def render_tasting_evidence(view, evidence, empty_message=""):
    view.configure(state="normal")
    view.delete("1.0", "end")
    if evidence is None:
        view.insert("end", empty_message)
    else:
        note = evidence.note
        view.insert("end", f"{note.tasted_on} · {note.drink}\n", "heading")
        view.insert("end", f"판·배치·캐스크   {note.edition or '미확인'}\n")
        view.insert("end", f"마신 방식·그날의 상태   {note.conditions or '미기록'}\n\n")
        view.insert("end", "시음 메모 (원문)\n", "heading")
        view.insert("end", note.body)
        for item in evidence.observations:
            view.insert("end", f"\n\n{item.descriptor}\n", "heading")
            view.insert("end", f"감지 여부   {item.perceived}\n선호   {item.preference}")
            if item.source_text:
                view.insert("end", f"\n공개 자료의 표현   {item.source_text}\n출처   {item.source_url}")
    view.configure(state="disabled")
    view.yview_moveto(0)


def show_flavor_conditions(parent, summary):
    groups = perception_groups(summary)
    perceived, unperceived = groups["느꼈음"], groups["못 느꼈음"]
    by_drink = {}
    for item in unperceived:
        by_drink.setdefault(label_key(item.note.drink), []).append(item)

    window = tk.Toplevel(parent)
    window.title(f"{summary.descriptor} · 시음 조건 비교")
    window.transient(parent)
    window.geometry("860x530")
    window.minsize(600, 350)
    window.bind("<Escape>", lambda event: window.destroy())
    frame = ttk.Frame(window, padding=14)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure((0, 1), weight=1, uniform="evidence")
    frame.rowconfigure(3, weight=1)
    ttk.Label(frame, text=summary.descriptor, font=("맑은 고딕", 13, "bold")).grid(row=0, column=0, sticky="w")
    only_same = tk.BooleanVar(window, False)
    left_label = tk.StringVar(window, f"느꼈음 · 시음 {len(perceived)}건")
    right_label = tk.StringVar(window)
    selectors, views = [], []
    for column, title in enumerate((left_label, right_label)):
        panel = ttk.Frame(frame)
        padx = (0, 6) if column == 0 else (6, 0)
        ttk.Label(frame, textvariable=title).grid(row=1, column=column, sticky="w", padx=padx, pady=(8, 2))
        selector = ttk.Combobox(frame, state="readonly", width=1)
        selector.grid(row=2, column=column, sticky="ew", padx=padx, pady=(0, 6))
        panel.grid(row=3, column=column, sticky="nsew", padx=padx)
        view = tk.Text(panel, wrap="word", width=1, padx=8, pady=8, font=("맑은 고딕", 10))
        view.tag_configure("heading", font=("맑은 고딕", 10, "bold"))
        scroll = ttk.Scrollbar(panel, orient="vertical", command=view.yview)
        view.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        view.pack(fill="both", expand=True)
        selectors.append(selector)
        views.append(view)
    left, right = selectors
    eligible = None

    def set_choices(selector, items, previous_id=None):
        selector.configure(state="readonly" if items else "disabled", values=[
            f"{item.note.tasted_on} · {item.note.drink} · {item.note.edition or '출시판 미확인'} · 기록 {item.note_id}"
            for item in items
        ])
        if items:
            index = next((i for i, item in enumerate(items) if item.note_id == previous_id), 0)
            selector.current(index)
        else:
            selector.set("")

    def render_right(event=None):
        index = right.current()
        missing = ("같은 술 이름으로 ‘못 느꼈음’을 기록한 시음이 없습니다." if only_same.get()
                   else "이 향미를 ‘못 느꼈음’으로 기록한 시음이 없습니다.")
        render_tasting_evidence(views[1], eligible[index] if index >= 0 else None, missing)

    def refresh_pair(event=None):
        nonlocal eligible
        left_item = perceived[left.current()] if left.current() >= 0 else None
        render_tasting_evidence(views[0], left_item, "이 향미를 ‘느꼈음’으로 기록한 시음이 없습니다.")
        if only_same.get() and left_item is not None:
            choices = by_drink.get(label_key(left_item.note.drink), ())
        else:
            choices = unperceived
        if choices is not eligible:
            previous_id = eligible[right.current()].note_id if right.current() >= 0 else None
            eligible = choices
            set_choices(right, eligible, previous_id)
            render_right()
        elif not eligible:
            render_right()
        right_label.set(f"못 느꼈음 · 시음 {len(eligible)}건")

    ttk.Checkbutton(frame, text="오른쪽에 같은 술 이름만 표시", variable=only_same, command=refresh_pair,
                    state="normal" if perceived and unperceived else "disabled").grid(row=0, column=1, sticky="e")
    ttk.Button(frame, text="닫기", command=window.destroy).grid(row=4, column=1, sticky="e", pady=(8, 0))
    left.bind("<<ComboboxSelected>>", refresh_pair)
    right.bind("<<ComboboxSelected>>", render_right)
    set_choices(left, perceived)
    refresh_pair()
