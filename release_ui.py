import tkinter as tk
import webbrowser
from tkinter import ttk


def show_release_history(parent, product, matched):
    window = tk.Toplevel(parent)
    window.title(f"{product.korean_name or product.name} · 출시 이력")
    window.transient(parent)
    window.geometry("680x460")
    window.minsize(470, 340)
    window.bind("<Escape>", lambda event: window.destroy())
    frame = ttk.Frame(window, padding=14)
    frame.pack(fill="both", expand=True)
    controls = ttk.Frame(frame)
    controls.pack(fill="x")
    count = tk.StringVar(window)
    ttk.Label(controls, textvariable=count).pack(side="left")
    show_all = tk.BooleanVar(window, False)
    selector = tk.Listbox(frame, height=4, exportselection=False)
    selector.pack(fill="x", pady=(5, 8))
    actions = ttk.Frame(frame)
    actions.pack(side="bottom", fill="x", pady=(8, 0))
    status = tk.StringVar(window)
    ttk.Label(actions, textvariable=status).pack(side="left")
    ttk.Button(actions, text="닫기", command=window.destroy).pack(side="right")
    panel = ttk.Frame(frame)
    panel.pack(fill="both", expand=True)
    detail = tk.Text(panel, width=1, wrap="word", padx=8, pady=8, font=("맑은 고딕", 10))
    detail.tag_configure("heading", font=("맑은 고딕", 10, "bold"))
    scroll = ttk.Scrollbar(panel, orient="vertical", command=detail.yview)
    detail.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    detail.pack(fill="both", expand=True)
    rows = ()

    def open_source():
        chosen = selector.curselection()
        if not chosen:
            return
        try:
            opened = webbrowser.open_new_tab(rows[chosen[0]].url)
        except (OSError, webbrowser.Error):
            opened = False
        status.set("" if opened else "브라우저를 열지 못했습니다. 출처 URL을 복사해 주세요.")

    source = ttk.Button(actions, text="이 이력의 원문 열기", command=open_source)
    source.pack(side="right", padx=(0, 6))

    def render(event=None):
        chosen = selector.curselection()
        source.configure(state="normal" if chosen else "disabled")
        status.set("")
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        if chosen:
            release = rows[chosen[0]]
            detail.insert("end", f"{release.label}\n", "heading")
            detail.insert("end", f"이 출시판의 사건   {release.event}\n사건 날짜   {release.when or '미확인'}")
            if release.identifiers:
                detail.insert("end", "\n식별 표기   " + ", ".join(release.identifiers))
            detail.insert("end", "\n\n생산자 자료 요약\n", "heading")
            detail.insert("end", release.details)
            detail.insert("end", "\n\n출처\n", "heading")
            detail.insert("end", f"{release.url}\n확인일   {release.checked_on}")
        detail.configure(state="disabled")
        detail.yview_moveto(0)

    def populate():
        nonlocal rows
        chosen = selector.curselection()
        previous = rows[chosen[0]] if chosen else None
        rows = product.releases if show_all.get() else matched
        count.set(f"표시한 출시 이력 {len(rows)}건 · 전체 {len(product.releases)}건")
        selector.delete(0, "end")
        for release in rows:
            selector.insert("end", f"{release.label} · {release.event} · {release.when or '날짜 미확인'}")
        if rows:
            index = rows.index(previous) if previous in rows else 0
            selector.selection_set(index)
            selector.see(index)
        render()

    if len(matched) < len(product.releases):
        ttk.Checkbutton(controls, text="전체 출시 이력 보기", variable=show_all, command=populate).pack(side="right")
    selector.bind("<<ListboxSelect>>", render)
    populate()
    selector.focus_set()
