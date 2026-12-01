import tkinter as tk
import webbrowser
from tkinter import ttk


def show_retailers(parent, product, links):
    window = tk.Toplevel(parent)
    window.title(f"{product.korean_name or product.name} · 국내 판매처")
    window.transient(parent)
    window.resizable(True, False)
    window.bind("<Escape>", lambda event: window.destroy())
    frame = ttk.Frame(window, padding=14)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(1, weight=1)
    status = tk.StringVar(window)
    ttk.Label(frame, text="국내 재고와 가격은 미확인입니다.").grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 8)
    )

    def copy_name(name):
        try:
            window.clipboard_clear()
            window.clipboard_append(name)
        except tk.TclError:
            status.set("복사하지 못했습니다. 제품명 칸에서 직접 선택해 주세요.")
            return
        status.set("제품명을 복사했습니다.")

    for row, (label, name) in enumerate((("한글 제품명", product.korean_name), ("원어 제품명", product.name)), 1):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10))
        entry = ttk.Entry(frame, width=39)
        entry.insert(0, name)
        entry.configure(state="readonly")
        entry.grid(row=row, column=1, sticky="ew", pady=2)
        ttk.Button(frame, text="복사", command=lambda value=name: copy_name(value)).grid(
            row=row, column=2, sticky="ew", padx=(8, 0)
        )

    def open_link(link):
        try:
            opened = webbrowser.open_new_tab(link.url)
        except (OSError, webbrowser.Error):
            opened = False
        status.set(f"{link.name} 페이지를 열었습니다." if opened else "브라우저를 열지 못했습니다.")

    ttk.Separator(frame).grid(row=3, column=0, columnspan=3, sticky="ew", pady=10)
    for row, link in enumerate(links, 4):
        ttk.Label(frame, text=link.name).grid(row=row, column=0, sticky="w", padx=(0, 10))
        ttk.Label(frame, text=link.hint, wraplength=320).grid(row=row, column=1, sticky="w", pady=5)
        ttk.Button(frame, text=link.action, command=lambda selected=link: open_link(selected)).grid(
            row=row, column=2, sticky="ew", padx=(8, 0)
        )
    footer = len(links) + 4
    ttk.Label(frame, textvariable=status).grid(row=footer, column=0, columnspan=2, sticky="w", pady=(8, 0))
    ttk.Button(frame, text="닫기", command=window.destroy).grid(row=footer, column=2, sticky="e", pady=(8, 0))
