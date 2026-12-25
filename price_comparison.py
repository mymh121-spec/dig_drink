"""Compare documented Korean retail offers at the same bottle size, pack and release."""

import re
import tkinter as tk
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from statistics import median
from tkinter import ttk
from urllib.parse import urlsplit

from catalog import BottlePrice, Product, price_edition_key, review_edition_relation, rounded_won
from notebook import label_key
from retailer_ui import open_shop_page


def comparison_request(text):
    unit = r"(?:100\s*(?:m[lℓ]|밀리리터|미리|㎖)\s*(?:당|기준)?|단위)"
    statistic = r"(?:비교|중앙값|차이(?:율)?|얼마(?:야|예요)?)"
    unit_question = rf"{unit}\s*(?:(?:가격|단가)\s*(?:[을를의이가은는]|으로|로)?\s*{statistic}?|{statistic})"
    price_question = rf"(?:판매처별\s*)?가격\s*(?:을\s*)?(?:비교|중앙값|차이(?:율)?)"
    match = re.fullmatch(
        rf"(.*?)\s*(?:{unit_question}|{price_question})"
        r"\s*(?:가|이|을|를)?\s*(?:어때|얼마(?:야)?|해|알려|보여)?\s*(?:줘요?|주세요)?[.!? ]*",
        text.strip(), re.I)
    return match[1].strip() if match else None


_SHOPS = {"키햐": "kihya.com", "데일리샷": "dailyshot.co"}


def comparison_shops(target):
    pattern = r"(키햐|데일리\s*샷)(?:에서|의|이랑|랑|하고|와|과)?"
    shops = tuple(dict.fromkeys(re.sub(r"\s+", "", m[1]) for m in re.finditer(pattern, target)))
    return re.sub(pattern, " ", target).strip(" ,+·"), shops


def _at_shop(quote, shops):
    host = urlsplit(quote.url).hostname or ""
    return any(host == _SHOPS[name] or host.endswith("." + _SHOPS[name])
               or re.match(re.escape(name) + r"(?:\s|$|[-·])", quote.shop) for name in shops)


@dataclass(frozen=True)
class PriceRow:
    product: Product
    edition: str
    quotes: tuple[BottlePrice, ...]
    samples: int
    unit_median: Fraction | None
    conflicts: frozenset[str] = frozenset()


def compare_prices(products, today, releases=None, shops=()):
    rows = []
    for product in products:
        selected = (releases or {}).get(product.key)
        groups = defaultdict(dict)
        for quote in product.observed_prices:
            if quote.kind != "public":
                continue
            if quote.checked_on > today.isoformat() or (shops and not _at_shop(quote, shops)):
                continue
            if selected is not None and not any(
                    review_edition_relation(product, release.label, quote.edition) == "표기 동일" for release in selected):
                continue
            store = label_key(quote.shop)
            edition = price_edition_key(product, quote.edition)
            # Unidentified releases in different stores cannot establish a common bottling.
            key = (edition or (("store", store),), quote.ml, quote.bottles)
            previous = groups[key].get(store)
            if previous is None or quote.checked_on > previous[0].checked_on:
                groups[key][store] = [quote]
            elif quote.checked_on == previous[0].checked_on:
                previous.append(quote)
        if not groups:
            scope = " / ".join(r.label for r in selected) if selected else ""
            rows.append(PriceRow(product, scope, (), 0, None))
        for by_store in groups.values():
            sources, prices, conflicts = [], [], set()
            for store, offers in by_store.items():
                if len({(q.available, q.krw) for q in offers}) > 1:
                    conflicts.add(store)
                    sources.extend(offers)
                else:
                    offer = offers[0]
                    sources.append(offer)
                    if offer.comparable(today):
                        prices.append(offer.per_100_ml)
            quotes = tuple(sorted(sources, key=lambda q: (label_key(q.shop) in conflicts, not q.comparable(today), q.krw, q.shop)))
            rows.append(PriceRow(product, quotes[0].edition, quotes, len(prices),
                                 median(prices) if prices else None, frozenset(conflicts)))
    return sorted(rows, key=lambda r: (r.product.category, r.unit_median is None, r.unit_median or 0,
                                       r.product.korean_name, r.edition, r.quotes[0].offer_key if r.quotes else ()))


class PriceComparisonDialog(tk.Toplevel):
    def __init__(self, parent, rows, today, scope):
        super().__init__(parent)
        self.title("100mL당 가격 비교")
        self.transient(parent)
        self.geometry("920x500")
        self.minsize(550, 350)
        self.bind("<Escape>", lambda _: self.destroy())
        self.rows = rows
        self.today = today
        self.sources = ()
        self.status = tk.StringVar(self)
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=scope, wraplength=740).pack(anchor="w")
        included = {r.product.key for r in rows if r.samples}
        total = len({r.product.key for r in rows})
        start = today - timedelta(days=30)
        ttk.Label(frame, text=f"{start} ~ {today}  ·  최근 30일 이내 구매 가능으로 기록된 제품 {len(included)}/{total}개"
                  ).pack(anchor="w", pady=(2, 5))
        ttk.Label(frame, text="같은 출시판과 규격에서 판매처별 최신 가격을 한 번씩 집계합니다. "
                  "출시판 미확인 가격은 매장별로 표시합니다. 배송비·쿠폰 적용 여부는 판매처에서 확인하세요.",
                  wraplength=800).pack(anchor="w", pady=(0, 5))
        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True)
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        columns = ("주종", "제품명", "출시판", "판매 단위", "유효 판매처", "100mL당 가격")
        self.table = ttk.Treeview(table, columns=columns, show="headings", selectmode="browse", height=7)
        for name, width in zip(columns, (65, 180, 135, 115, 83, 130)):
            self.table.heading(name, text=name)
            self.table.column(name, width=width, minwidth=58, anchor="w")
        self.table.grid(row=0, column=0, sticky="nsew")
        for orient, axis in (("vertical", "y"), ("horizontal", "x")):
            scroll = ttk.Scrollbar(table, orient=orient, command=getattr(self.table, axis + "view"))
            self.table.configure(**{axis + "scrollcommand": scroll.set})
            scroll.grid(row=0 if axis == "y" else 1, column=1 if axis == "y" else 0, sticky="ns" if axis == "y" else "ew")
        for i, row in enumerate(rows):
            quote = row.quotes[0] if row.quotes else None
            pack = f"{quote.ml}mL × {quote.bottles}병" if quote else "—"
            price = "자료 없음" if row.unit_median is None else f"{rounded_won(row.unit_median):,}원"
            self.table.insert("", "end", iid=str(i), values=(row.product.category, row.product.korean_name,
                              row.edition or "미확인", pack, f"{row.samples}곳", price))
        ttk.Label(frame, text="2곳 이상은 중앙값, 1곳은 해당 판매처의 관측값입니다. "
                  "행을 선택하면 총액과 출처를 볼 수 있습니다.", wraplength=780).pack(anchor="w", pady=4)
        offer_panel = ttk.Frame(frame)
        offer_panel.pack(fill="x")
        self.offers = tk.Listbox(offer_panel, height=4, exportselection=False)
        scrollbar = ttk.Scrollbar(offer_panel, command=self.offers.yview)
        self.offers.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.offers.pack(fill="x")
        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=(6, 0))
        ttk.Button(actions, text="닫기", command=self.destroy).pack(side="right")
        self.open_button = ttk.Button(actions, text="선택한 판매처 원문", command=self.open_source, state="disabled")
        self.open_button.pack(side="right", padx=5)
        ttk.Label(actions, textvariable=self.status, wraplength=440).pack(side="left")
        self.table.bind("<<TreeviewSelect>>", self.show_offers)
        self.offers.bind("<<ListboxSelect>>", self.select_source)
        if rows:
            self.table.selection_set("0")
        self.show_offers()

    def show_offers(self, event=None):
        selected = self.table.selection()
        row = self.rows[int(selected[0])] if selected else None
        self.sources = row.quotes if row else ()
        self.offers.delete(0, "end")
        for quote in self.sources:
            flag = "같은 날 기록 상충 · 집계 제외 · " if label_key(quote.shop) in row.conflicts else ""
            self.offers.insert("end", flag + quote.description(self.today))
        if self.sources:
            self.offers.selection_set(0)
        self.select_source()

    def select_source(self, event=None):
        choice = self.offers.curselection()
        url = self.sources[choice[0]].url if choice else ""
        demo = (urlsplit(url).hostname or "").endswith(".invalid")
        self.open_button.configure(state="normal" if (url and not demo) else "disabled")
        self.status.set("시연용 가상 가격입니다." if demo else url or "이 조건으로 확인한 가격 기록이 없습니다.")

    def open_source(self):
        choice = self.offers.curselection()
        if choice and self.open_button.instate(["!disabled"]):
            quote = self.sources[choice[0]]
            self.status.set(open_shop_page(quote.shop, quote.url))
