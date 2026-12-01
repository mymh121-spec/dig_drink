import sqlite3
import tkinter as tk
from tkinter import ttk

from notebook import edition_relation


def show_comparison(root, notebook, note_id, current, others):
    window = tk.Toplevel(root)
    window.title(f"{current.drink} · 시음 기록 비교")
    window.transient(root)
    window.geometry("840x510")
    window.minsize(600, 350)
    window.bind("<Escape>", lambda event: window.destroy())
    frame = ttk.Frame(window, padding=14)
    frame.pack(fill="both", expand=True)
    controls = ttk.Frame(frame)
    controls.pack(fill="x")
    controls.columnconfigure(2, weight=1)
    selected_relation = tk.StringVar(window)
    for index, name in enumerate(("기준 기록 (저장본)", "라벨 표기 필터", "비교할 기록")):
        ttk.Label(controls, text=name).grid(row=0, column=index, sticky="w")
    ttk.Label(controls, text=f"{current.tasted_on} · {current.drink}", wraplength=235).grid(
        row=1, column=0, sticky="w", padx=(0, 12)
    )
    relation_filter = ttk.Combobox(controls, state="readonly", width=11,
                                   values=("전체", "표기 동일", "표기 다름", "표기 미확인"))
    relation_filter.grid(row=1, column=1, sticky="w", padx=(0, 8))
    selector = ttk.Combobox(controls, state="readonly", width=12)
    selector.grid(row=1, column=2, sticky="ew")
    ttk.Label(frame, textvariable=selected_relation).pack(anchor="w", pady=(6, 8))
    ttk.Button(frame, text="닫기", command=window.destroy).pack(side="bottom", anchor="e", pady=(8, 0))
    tabs = ttk.Notebook(frame)
    tabs.pack(fill="both", expand=True)
    notes = ttk.Frame(tabs, padding=6)
    feedback = ttk.Frame(tabs, padding=6)
    tabs.add(notes, text="시음 메모 원문")
    tabs.add(feedback, text="향미 피드백 비교")
    notes.columnconfigure((0, 1), weight=1, uniform="notes")
    notes.rowconfigure(1, weight=1)
    pages = []
    for column, name in enumerate(("기준 기록", "비교 기록")):
        ttk.Label(notes, text=name).grid(row=0, column=column, sticky="w")
        panel = ttk.Frame(notes)
        panel.grid(row=1, column=column, sticky="nsew", padx=(0, 6) if column == 0 else 0)
        text = tk.Text(panel, width=1, wrap="word", padx=8, pady=8, font=("맑은 고딕", 10))
        text.tag_configure("label", font=("맑은 고딕", 10, "bold"))
        scroll = ttk.Scrollbar(panel, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)
        pages.append(text)

    feedback_status = tk.StringVar(window)
    ttk.Label(feedback, textvariable=feedback_status).pack(anchor="w")
    columns = ("향미", "기준 감지", "기준 선호", "비교 감지", "비교 선호")
    table = ttk.Treeview(feedback, columns=columns, show="headings", selectmode="none")
    for name in columns:
        table.heading(name, text=name)
        table.column(name, width=135 if name == "향미" else 94, minwidth=70)
    scroll = ttk.Scrollbar(feedback, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)

    def render_note(view, note):
        view.configure(state="normal")
        view.delete("1.0", "end")
        if note is not None:
            for label, value in (
                ("시음일", note.tasted_on),
                ("판·배치·캐스크", note.edition or "출시판 미확인"),
                ("마신 방식·그날의 상태", note.conditions or "미기록"),
                ("시음 메모", note.body),
            ):
                if view.compare("end-1c", ">", "1.0"):
                    view.insert("end", "\n\n")
                view.insert("end", label + "\n", "label")
                view.insert("end", value)
        view.configure(state="disabled")
        view.yview_moveto(0)

    candidates = []

    def render_pair(event=None):
        index = selector.current()
        table.delete(*table.get_children())
        if index < 0:
            render_note(pages[1], None)
            selected_relation.set("이 라벨 표기 조건에 맞는 비교 기록이 없습니다.")
            feedback_status.set("비교할 기록을 선택해 주세요.")
            return
        other_id, other = candidates[index]
        render_note(pages[1], other)
        selected_relation.set(f"두 메모에 적힌 판·배치·캐스크   {edition_relation(current, other)}")
        try:
            rows = notebook.compare_flavors(note_id, other_id)
        except (ValueError, sqlite3.Error) as error:
            feedback_status.set(f"향미 피드백을 읽지 못했습니다. {error}")
            return
        feedback_status.set(f"기록한 향미 {len(rows)}개" if rows else "두 시음에 저장한 향미 피드백이 없습니다.")
        for row in rows:
            values = [row.descriptor]
            for response in (row.first, row.second):
                values.extend((response.perceived, response.preference) if response else ("미기록", "미기록"))
            table.insert("", "end", values=values)

    def filter_notes(event=None):
        nonlocal candidates
        index = selector.current()
        previous_id = candidates[index][0] if index >= 0 else None
        relation = relation_filter.get()
        candidates = [(key, note) for key, note in others
                      if relation == "전체" or edition_relation(current, note) == relation]
        selector.configure(state="readonly" if candidates else "disabled", values=[
            f"{note.tasted_on} · {note.edition or '출시판 미확인'} · 기록 {key}" for key, note in candidates
        ])
        if candidates:
            selector.current(next((i for i, (key, _) in enumerate(candidates) if key == previous_id), 0))
        else:
            selector.set("")
        render_pair()

    render_note(pages[0], current)
    relation_filter.current(0)
    relation_filter.bind("<<ComboboxSelected>>", filter_notes)
    selector.bind("<<ComboboxSelected>>", render_pair)
    filter_notes()
    selector.focus_set()
