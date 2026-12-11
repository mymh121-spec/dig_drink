import tkinter as tk
import webbrowser
from datetime import date
from tkinter import ttk


def open_retailer_link(link):
    return open_shop_page(link.name, link.url)


def open_shop_page(name, url):
    try:
        opened = webbrowser.open_new_tab(url)
    except (OSError, webbrowser.Error):
        opened = False
    return f"{name} 페이지를 열었습니다." if opened else f"{name} 페이지를 열지 못했습니다."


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
    price = (f"기록한 한 병 가격 · {product.price.description(date.today())}" if product.price
             else "기록한 한 병 가격이 없습니다.")
    if product.other_prices:
        price += f"\n제품 상세에서 매장·규격별 관측 {len(product.observed_prices)}건을 볼 수 있습니다."
    ttk.Label(frame, text=price + "\n현재 가격과 재고는 판매 페이지에서 확인하세요.", wraplength=520).grid(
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

    ttk.Separator(frame).grid(row=3, column=0, columnspan=3, sticky="ew", pady=10)
    for row, link in enumerate(links, 4):
        ttk.Label(frame, text=link.name).grid(row=row, column=0, sticky="w", padx=(0, 10))
        ttk.Label(frame, text=link.hint, wraplength=320).grid(row=row, column=1, sticky="w", pady=5)
        ttk.Button(frame, text=link.action, command=lambda selected=link: status.set(open_retailer_link(selected))).grid(
            row=row, column=2, sticky="ew", padx=(8, 0)
        )
    footer = len(links) + 4
    ttk.Label(frame, textvariable=status).grid(row=footer, column=0, columnspan=2, sticky="w", pady=(8, 0))
    ttk.Button(frame, text="닫기", command=window.destroy).grid(row=footer, column=2, sticky="e", pady=(8, 0))
