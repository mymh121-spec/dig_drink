import tkinter as tk
import webbrowser
from datetime import date
from tkinter import ttk

from retailers import landed_won


def open_retailer_link(link):
    return open_shop_page(link.name, link.url)


def open_shop_page(name, url):
    try:
        opened = webbrowser.open_new_tab(url)
    except (OSError, webbrowser.Error):
        opened = False
    return f"{name} 페이지를 열었습니다." if opened else f"{name} 페이지를 열지 못했습니다."


def _name_fields(frame, window, product, status):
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

    _name_fields(frame, window, product, status)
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


def _cost_form(frame, bounds):
    result = tk.StringVar(frame)
    values = []

    def calculate(event=None):
        try:
            total = landed_won(*(value.get() for value in values))
        except ValueError as error:
            result.set(str(error))
            return
        message = f"입력 기준 예상 총액 {total:,}원"
        if bounds:
            low, high = bounds
            if high is not None and total > high:
                message += f" · 추천 예산 상한보다 {total - high:,}원 초과"
            elif total < low:
                message += f" · 추천 예산 하한보다 {low - total:,}원 낮음"
            else:
                message += " · 추천 예산 범위 안"
        result.set(message)

    ttk.Label(frame, wraplength=500, text=(
        "상품가와 배송비는 같은 통화로 입력하세요. 원화 결제라면 환율은 1입니다.\n"
        "별도 비용은 원화로 입력하세요. 이미 포함됐거나 무료인 항목에는 0을 적으세요.\n"
        "환율과 세금은 직접 확인해 주세요. 계산값은 가격 기록에 저장되지 않습니다."
    )).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    for row, label in enumerate(("한 병 상품가", "한국 직배송비", "환율 (통화 1단위당 원)", "별도 세금·수수료 등 (원)"), 1):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12))
        value = tk.StringVar(frame)
        value.trace_add("write", lambda *_: result.set(""))
        values.append(value)
        entry = ttk.Entry(frame, textvariable=value, width=22)
        entry.grid(row=row, column=1, sticky="w", pady=2)
        entry.bind("<Return>", calculate)
    ttk.Button(frame, text="총액 계산", command=calculate).grid(row=5, column=1, sticky="w", pady=8)
    ttk.Label(frame, textvariable=result, wraplength=500).grid(row=6, column=0, columnspan=2, sticky="w")


def show_direct_routes(parent, product, routes, *, category="", release="", bounds=None, calculate=False):
    window = tk.Toplevel(parent)
    subject = (product.korean_name or product.name) if product else (category or "전체 주종")
    window.title(f"{subject} · 해외직구")
    window.transient(parent)
    window.bind("<Escape>", lambda event: window.destroy())
    status = tk.StringVar(window)
    title = subject + (f" · 확인할 출시판 {release}" if release else "")
    ttk.Label(window, text=title, wraplength=550).pack(anchor="w", padx=14, pady=(12, 4))
    tabs = ttk.Notebook(window)
    tabs.pack(fill="both", expand=True, padx=14)
    stores = ttk.Frame(tabs, padding=12)
    costs = ttk.Frame(tabs, padding=12)
    tabs.add(stores, text="한국 직배송")
    tabs.add(costs, text="직구 총액 계산")
    stores.columnconfigure(1, weight=1)
    info = (f"한국 배송 안내 확인 {min(route.checked_on for route in routes)} · 배대지 전용 경로 제외\n"
            "출시판과 용량, 재고, 개별 상품의 한국 배송 여부와 결제 총액은 판매처에서 확인하세요.")
    if product and not any(route.product_page for route in routes):
        info += "\n이 제품의 판매 페이지는 미확인입니다. 원어 제품명을 복사해 검색해 보세요."
    ttk.Label(stores, text=info, wraplength=560).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
    if product:
        _name_fields(stores, window, product, status)
    ttk.Separator(stores).grid(row=3, column=0, columnspan=4, sticky="ew", pady=8)
    for row, route in enumerate(routes, 4):
        ttk.Label(stores, text=route.name).grid(row=row, column=0, sticky="w", padx=(0, 10))
        ttk.Label(stores, text=route.hint, wraplength=265).grid(row=row, column=1, sticky="w", pady=6)
        ttk.Button(stores, text=route.action, command=lambda r=route: status.set(open_retailer_link(r))).grid(
            row=row, column=2, sticky="ew", padx=(6, 0))
        ttk.Button(stores, text="배송 안내", command=lambda r=route: status.set(
            open_shop_page(r.name + " 배송 안내", r.shipping_url))).grid(row=row, column=3, sticky="ew", padx=(6, 0))
    _cost_form(costs, bounds)
    if calculate:
        tabs.select(costs)
    footer = ttk.Frame(window, padding=(14, 8))
    footer.pack(fill="x")
    ttk.Label(footer, textvariable=status).pack(side="left")
    ttk.Button(footer, text="닫기", command=window.destroy).pack(side="right")
    return window
