import argparse
import re
import sqlite3
import sys
import tkinter as tk
import webbrowser
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from at_catalog import AtCatalogDialog, at_request
from catalog import (BottlePrice, UnitBudget, catalog_key, has_preference, load_catalog, match_preferences,
                     matching_releases, rounded_won, search_products)
from comparison_ui import show_comparison
from demo import demo_notebook
from discovery import (DISCOVERY, UNIT_PRICE, PrivateTastingStore, budget_label, combined_budget, in_budget,
                       read_journal)
from drink_request import (direct_request, exclusion_notice, named_choices, preference_query, recommend,
                           retailer_request, selection_index)
from flavor_conditions_ui import render_tasting_evidence, show_flavor_conditions
from lab_ui import LabDialog, extraction_request
from taste_insights_ui import TasteDialog, insight_request
from taste_reading import level_opinion
from note_search_ui import NoteSearchPager
from public_review_ui import show_public_comparison, show_recommendation
from price_comparison import PriceComparisonDialog, compare_prices, comparison_request, comparison_shops
from notebook import PERCEPTION, PREFERENCE, Note, Notebook, Observation, label_key, local_database
from recipe_tasting_ui import InterestTastingsDialog
from recipe_ui import ProducerPanel, RecipeDialog
from release_ui import show_release_history
from retailer_ui import open_retailer_link, show_direct_routes, show_retailers
from retailers import DIRECT_CATEGORIES, direct_routes, retailer_links
from search_assistant_ui import SearchAssistant


def show_flavor_summary(root, rows, *, title="내 향미 경향"):
    window = tk.Toplevel(root)
    window.title(title)
    window.transient(root)
    window.bind("<Escape>", lambda event: window.destroy())
    frame = ttk.Frame(window, padding=14)
    frame.pack(fill="both", expand=True)
    close = ttk.Button(frame, text="닫기", command=window.destroy)
    close.pack(side="bottom", anchor="e", pady=(10, 0))
    if not rows:
        ttk.Label(frame, text="저장한 향미 피드백이 없습니다.\n시음 기록을 열고 ‘향미 피드백’에서 첫 향이나 맛을 기록해 보세요.").pack()
        return

    window.geometry("700x570")
    window.minsize(500, 420)
    ttk.Label(frame, text="향미").pack(anchor="w")
    flavor = ttk.Combobox(frame, state="readonly", values=[row.descriptor for row in rows])
    flavor.pack(fill="x")
    counts = tk.StringVar(window)
    ttk.Label(frame, textvariable=counts, justify="left").pack(anchor="w", pady=10)
    ttk.Button(frame, text="느낀 날과 못 느낀 날 비교",
               command=lambda: show_flavor_conditions(window, rows[flavor.current()])).pack(anchor="w", pady=(0, 8))
    ttk.Label(frame, text="근거가 된 시음 기록").pack(anchor="w")
    tasting = ttk.Combobox(frame, state="readonly")
    tasting.pack(fill="x", pady=(0, 5))
    panel = ttk.Frame(frame)
    panel.pack(fill="both", expand=True)
    view = tk.Text(panel, width=1, wrap="word", padx=8, pady=8, font=("맑은 고딕", 10))
    view.tag_configure("heading", font=("맑은 고딕", 10, "bold"))
    scrollbar = ttk.Scrollbar(panel, orient="vertical", command=view.yview)
    view.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    view.pack(fill="both", expand=True)

    def render_tasting(event=None):
        evidence = rows[flavor.current()].tastings[tasting.current()]
        render_tasting_evidence(view, evidence)

    def render_flavor(event=None):
        row = rows[flavor.current()]
        lines = [f"시음 기록 {len(row.tastings)}건"]
        for label, grouped in (("감지 여부", row.perceived_counts), ("선호", row.preference_counts)):
            lines.append(label + "   " + " · ".join(f"{answer} {count}회" for answer, count in grouped.items()))
        if "응답 혼재" in row.perceived_counts or "응답 혼재" in row.preference_counts:
            lines.append("‘응답 혼재’는 한 번의 시음에 서로 다른 응답을 남긴 경우입니다.")
        counts.set("\n".join(lines))
        tasting.configure(values=[
            f"{entry.note.tasted_on} · {entry.note.drink} · {entry.note.edition or '출시판 미확인'} · 기록 {entry.note_id}"
            for entry in row.tastings
        ])
        tasting.current(0)
        render_tasting()

    flavor.bind("<<ComboboxSelected>>", render_flavor)
    tasting.bind("<<ComboboxSelected>>", render_tasting)
    flavor.current(0)
    render_flavor()
    flavor.focus_set()


class FeedbackDialog(tk.Toplevel):
    def __init__(self, root, notebook, note_id, note, records, on_save=None, *, reference_product=None):
        super().__init__(root)
        self.notebook = notebook
        self.note_id = note_id
        self.on_save = on_save
        self.reference_product = reference_product
        self.records = dict(records)
        self.title(f"{note.drink} · {note.tasted_on} · 향미 피드백")
        self.transient(root)
        self.minsize(520, 360)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda event: self.close())

        form = ttk.Frame(self, padding=14)
        form.pack(fill="both", expand=True)
        form.columnconfigure(0, weight=1)
        form.rowconfigure(2, weight=1)
        ttk.Label(form, text="저장한 향미").grid(row=0, column=0, sticky="w")
        self.selector = ttk.Combobox(form, state="readonly")
        self.selector.grid(row=1, column=0, sticky="ew", padx=(0, 6))
        self.selector.bind("<<ComboboxSelected>>", self.select)
        ttk.Button(form, text="새 향미", command=self.new).grid(row=1, column=1)

        original = ttk.LabelFrame(form, text="시음 메모 (저장본)", padding=6)
        original.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        original.columnconfigure(0, weight=1)
        original.rowconfigure(0, weight=1)
        self.original = tk.Text(original, height=3, width=1, wrap="word", exportselection=False,
                                font=("맑은 고딕", 10))
        scrollbar = ttk.Scrollbar(original, orient="vertical", command=self.original.yview)
        self.original.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.original.grid(row=0, column=0, sticky="nsew")
        self.original.insert("1.0", note.body)
        self.original.configure(state="disabled")
        ttk.Button(original, text="선택한 표현으로 피드백", command=self.use_selected_phrase).grid(
            row=1, column=0, columnspan=2, sticky="e", pady=(4, 0)
        )

        personal = ttk.LabelFrame(form, text="내 시음", padding=8)
        personal.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        personal.columnconfigure(1, weight=1)
        self.fields = {}
        for row, (name, label, choices) in enumerate((
            ("descriptor", "기록할 향이나 맛", None),
            ("perceived", "이번에 느꼈나요?", PERCEPTION),
            ("preference", "어땠나요?", PREFERENCE),
        )):
            field = self.fields[name] = tk.StringVar(self)
            ttk.Label(personal, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10))
            if choices:
                control = ttk.Combobox(personal, textvariable=field, state="readonly", values=choices)
            else:
                self.descriptor_entry = control = ttk.Entry(personal, textvariable=field)
            control.grid(row=row, column=1, sticky="ew", pady=2)

        public = ttk.LabelFrame(form, text="비교할 공개 시음 자료 (선택)", padding=8)
        public.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        public.columnconfigure(1, weight=1)
        for row, (name, label) in enumerate((
            ("source_text", "자료에 나온 향미 표현"), ("source_url", "출처 URL"),
        )):
            field = self.fields[name] = tk.StringVar(self)
            ttk.Label(public, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10))
            ttk.Entry(public, textvariable=field).grid(row=row, column=1, sticky="ew", pady=2)

        if reference_product is not None and reference_product.flavor_tags:
            source = ttk.LabelFrame(form, text="관심 제품에 연결된 생산자 자료", padding=8)
            source.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
            source.columnconfigure(0, weight=1)
            name = reference_product.korean_name or reference_product.name
            ttk.Label(source, text=f"{name} · 제품 전체 설명 · 확인일 {reference_product.checked_on}").grid(
                row=0, column=0, columnspan=2, sticky="w"
            )
            summary = tk.Text(source, height=3, width=1, wrap="word", font=("맑은 고딕", 10))
            summary_scroll = ttk.Scrollbar(source, orient="vertical", command=summary.yview)
            summary.configure(yscrollcommand=summary_scroll.set)
            summary.grid(row=1, column=0, sticky="ew", pady=4)
            summary_scroll.grid(row=1, column=1, sticky="ns", pady=4)
            summary.insert("1.0", reference_product.evidence)
            summary.configure(state="disabled")
            choices = ttk.Frame(source)
            choices.grid(row=2, column=0, columnspan=2, sticky="ew")
            self.producer_selector = ttk.Combobox(choices, state="readonly", values=reference_product.flavor_tags)
            self.producer_selector.pack(side="left", fill="x", expand=True)
            self.producer_selector.current(0)
            ttk.Button(choices, text="생산자 표현으로 피드백", command=self.use_producer_phrase).pack(
                side="left", padx=(6, 0)
            )
            self.minsize(560, 550)

        actions = ttk.Frame(form)
        actions.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.status = tk.StringVar(self)
        ttk.Label(actions, textvariable=self.status).pack(side="left")
        ttk.Button(actions, text="닫기", command=self.close).pack(side="right")
        ttk.Button(actions, text="저장", command=self.save).pack(side="right", padx=(0, 6))
        self.update_choices()
        self.load(next(iter(self.records), None))
        self.grab_set()
        self.descriptor_entry.focus_set()

    def update_choices(self):
        self.selector.configure(values=[
            f"{item.descriptor} · {item.perceived} · {item.preference} · 기록 {item_id}"
            for item_id, item in self.records.items()
        ])

    def load(self, item_id):
        self.item_id = item_id
        self.producer_draft = None
        self.saved = self.records[item_id] if item_id is not None else Observation("")
        self.restore_selection()
        for name, field in self.fields.items():
            field.set(getattr(self.saved, name))
        self.status.set("")

    def restore_selection(self):
        if self.item_id is None:
            self.selector.set("새 향미")
        else:
            self.selector.current(list(self.records).index(self.item_id))

    def form_value(self):
        return Observation(**{name: field.get().strip() for name, field in self.fields.items()})

    def can_leave(self):
        return self.form_value() == self.saved or messagebox.askyesno(
            "저장하지 않은 향미 피드백", "수정한 향미 피드백을 저장하지 않고 계속할까요?",
            parent=self, default=messagebox.NO,
        )

    def select(self, event):
        index = self.selector.current()
        if index >= 0:
            selected = list(self.records)[index]
            if selected != self.item_id:
                if self.can_leave():
                    self.load(selected)
                else:
                    self.restore_selection()

    def new(self):
        if self.can_leave():
            self.load(None)
            self.descriptor_entry.focus_set()

    def use_selected_phrase(self):
        selection = self.original.tag_ranges("sel")
        phrase = " ".join(self.original.get(*selection).split()) if selection else ""
        if not phrase:
            self.status.set("위 시음 메모에서 향이나 맛을 나타내는 표현을 선택해 주세요.")
            return
        key = label_key(phrase)
        if label_key(self.fields["descriptor"].get()) == key:
            self.status.set("현재 열려 있는 향미입니다.")
            self.descriptor_entry.focus_set()
            return
        if not self.can_leave():
            return
        matches = [item_id for item_id, item in self.records.items() if label_key(item.descriptor) == key]
        if matches:
            self.load(max(matches))
            self.status.set("이 시음에 저장한 같은 표현의 피드백을 열었습니다." if len(matches) == 1
                            else f"같은 표현 {len(matches)}건 중 가장 최근에 추가한 피드백을 열었습니다.")
        else:
            self.load(None)
            self.fields["descriptor"].set(phrase)
            self.status.set("선택한 표현을 옮겼습니다. 응답을 고른 뒤 저장해 주세요.")
        self.descriptor_entry.focus_set()

    def use_producer_phrase(self):
        try:
            reference = self.reference_product.reference_observation(self.producer_selector.get())
        except ValueError as error:
            self.status.set(str(error))
            return
        identity = (label_key(reference.descriptor), reference.source_url)
        matches = [item_id for item_id, item in self.records.items()
                   if (label_key(item.descriptor), item.source_url) == identity]
        if self.item_id in matches or self.producer_draft == identity:
            self.status.set("이 생산자 표현의 피드백이 열려 있습니다.")
            return
        if not self.can_leave():
            return
        if matches:
            self.load(max(matches))
            self.status.set("같은 생산자 출처에 저장한 피드백을 열었습니다.")
        else:
            self.load(None)
            self.producer_draft = identity
            for name, field in self.fields.items():
                field.set(getattr(reference, name))
            self.status.set("생산자 표현과 출처를 옮겼습니다. 내 응답을 입력해 저장하세요.")
        self.descriptor_entry.focus_set()

    def save(self):
        item = self.form_value()
        try:
            item_id = self.notebook.save_observation(self.note_id, item, self.item_id)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("향미 피드백 저장 실패", str(error), parent=self)
            return
        self.records[item_id] = item
        self.update_choices()
        self.load(item_id)
        self.status.set("향미 피드백을 저장했습니다.")
        if self.on_save is not None:
            self.on_save()

    def close(self):
        if self.can_leave():
            self.destroy()


class CatalogDialog(tk.Toplevel):
    _tasting = re.compile(r"(?:(?:이|그)\s*술(?:을)?\s*)?(?:다시\s*)?마셔\s*보니[,\s]*(.*)", re.S)
    tasting_draft: tuple[tk.StringVar, str] | None = None

    def __init__(self, root, products, favorites, notebook, *, initial_request=None, design_product=None,
                 open_at=None, start_tasting=None, assistant=None, preview_tastings=None):
        super().__init__(root)
        self.title("국내외 술 탐색")
        self.transient(root)
        self.geometry("970x610")
        self.minsize(640, 400)
        self.bind("<Escape>", lambda event: self.destroy())
        self.products = products
        self.design_product = design_product
        self.open_at = open_at
        self.start_tasting = start_tasting
        self.preview_tastings = preview_tastings
        self.notebook = notebook
        self.conversational = initial_request is not None
        self.release_matches = {}
        self.discoveries = {}
        self.discovery_mode = False
        self.discovery_pool = products
        self.discovery_bounds = None
        self.excluded = ()
        self.preference_mode = tk.BooleanVar(self, False)
        self.summaries = []
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        filters = ttk.Frame(frame)
        filters.pack(fill="x")
        filters.columnconfigure(0, weight=1)
        self.query = tk.StringVar(self)
        search = ttk.Entry(filters, textvariable=self.query)
        self.country = ttk.Combobox(filters, state="readonly", width=12,
                                    values=["전체 국가", *sorted({p.country for p in products})])
        self.category = ttk.Combobox(filters, state="readonly", width=12,
                                     values=["전체 주종", *sorted({p.category for p in products})])
        for column, (label, control) in enumerate((
            ("제품명, 생산자, 향미, 원재료, 배치·캐스크 검색", search), ("국가", self.country), ("주종", self.category),
        )):
            ttk.Label(filters, text=label).grid(row=0, column=column, sticky="w")
            control.grid(row=1, column=column, sticky="ew", padx=(0, 6))
        ttk.Button(filters, text="초기화", command=self.reset).grid(row=1, column=3)
        self.country.bind("<<ComboboxSelected>>", self.refresh)
        self.category.bind("<<ComboboxSelected>>", self.refresh)
        shortcuts = ttk.Frame(frame)
        shortcuts.pack(fill="x", pady=(8, 0))
        self.compare_button = ttk.Checkbutton(shortcuts, text="내 취향과 대조", variable=self.preference_mode,
                                              command=self.toggle_preferences)
        self.compare_button.pack(side="left", padx=(0, 12))
        self.evidence_button = ttk.Button(shortcuts, text="내 시음 근거", command=self.open_evidence)
        if favorites:
            ttk.Label(shortcuts, text="좋았던 향미로 검색").pack(side="left", padx=(0, 6))
            picker = ttk.Combobox(shortcuts, values=favorites, state="readonly")
            picker.pack(side="left")

            def use_favorite(event):
                self.query.set(picker.get())
                picker.set("")

            picker.bind("<<ComboboxSelected>>", use_favorite)

        if self.conversational:
            filters.pack_forget()
            shortcuts.pack_forget()
            self.title("문장으로 술 찾기")
            self.request_text = tk.StringVar(self)
            self.reply = tk.StringVar(self)
            ttk.Label(frame, text="찾을 술이나 결과에서 고를 제품을 적고 Enter를 누르세요.").pack(anchor="w")
            self.request_entry = ttk.Entry(frame, textvariable=self.request_text)
            self.request_entry.pack(fill="x", pady=(4, 0))
            self.request_entry.bind("<Return>", self.send_request)
            ttk.Label(frame, textvariable=self.reply, wraplength=760).pack(anchor="w", pady=(6, 0))
            followups = ttk.Frame(frame)
            followups.pack(fill="x", pady=(6, 0))
            self.card_button = ttk.Button(followups, text="추천 근거 비교", command=self.open_card)
            self.card_button.pack(side="left")
            self.taste_button = ttk.Button(followups, text="이 술 시음 기록", command=self.record_candidate)
            self.taste_button.pack(side="left", padx=6)
            if assistant:
                ttk.Button(followups, text="FreeLLMAPI로 조건 정리",
                           command=lambda: assistant.open(self, self.request_text, self.request_entry)).pack(side="right")
            ttk.Label(followups, text="제품을 고른 뒤 ‘왜 이 술이야?’ 또는 ‘마셔보니 …’").pack(side="left")

        actions = ttk.Frame(frame)
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        self.status = tk.StringVar(self)
        ttk.Label(actions, textvariable=self.status).pack(side="left")
        ttk.Button(actions, text="닫기", command=self.destroy).pack(side="right")
        self.source = ttk.Button(actions, text="생산자 원문 열기", command=self.open_source)
        self.source.pack(side="right", padx=(0, 6))
        self.interest_button = ttk.Button(actions, text="마셔보고 싶다", command=self.save_interest)
        self.interest_button.pack(side="right", padx=(0, 6))
        self.recipe_button = ttk.Button(actions, text="레시피 구상", command=self.start_recipe)
        self.recipe_button.pack(side="right", padx=(0, 6))
        results = ttk.Panedwindow(frame, orient="horizontal")
        results.pack(fill="both", expand=True, pady=(10, 0))
        names, detail = ttk.Frame(results), ttk.Frame(results)
        results.add(names, weight=1)
        results.add(detail, weight=2)
        self.listing = tk.Listbox(names, width=22, exportselection=False)
        product_actions = ttk.Frame(detail)
        product_actions.pack(fill="x", pady=(0, 4))
        self.retailers_button = ttk.Button(product_actions, text="국내 판매처", command=self.open_retailers)
        self.retailers_button.pack(side="right")
        ttk.Button(product_actions, text="해외직구", width=8, command=self.open_direct_routes).pack(
            side="right", padx=(0, 6))
        self.releases_button = ttk.Button(product_actions, text="출시 이력", command=self.open_releases)
        self.releases_button.pack(side="right", padx=(0, 6))
        self.price_button = ttk.Button(product_actions, text="확인한 가격 기록", command=self.edit_price)
        self.price_button.pack(side="right", padx=(0, 6))
        detail_body = ttk.Frame(detail)
        detail_body.pack(fill="both", expand=True)
        self.detail = tk.Text(detail_body, width=1, wrap="word", padx=8, pady=8, font=("맑은 고딕", 10))
        self.detail.tag_configure("heading", font=("맑은 고딕", 11, "bold"))
        for parent, widget in ((names, self.listing), (detail_body, self.detail)):
            scroll = ttk.Scrollbar(parent, orient="vertical", command=widget.yview)
            widget.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            widget.pack(fill="both", expand=True)
        self.listing.bind("<<ListboxSelect>>", self.render)
        if self.conversational:
            self.matches = []
            self.preference_matches = []
            if initial_request:
                self.submit_request(initial_request)
            else:
                self.render()
            self.request_entry.focus_set()
        else:
            self.query.trace_add("write", self.refresh)
            self.reset()
            search.focus_set()

    def send_request(self, event=None):
        self.submit_request(self.request_text.get())
        return "break"

    def select_candidate(self, index):
        self.listing.selection_clear(0, "end")
        if not 0 <= index < len(self.matches):
            self.render()
            self.reply.set(f"현재 후보는 {len(self.matches)}개입니다. 목록에 있는 번호나 제품명을 알려 주세요.")
            return False
        self.listing.selection_set(index)
        self.listing.see(index)
        self.render()
        return True

    def selected_evidence(self):
        selected = self.listing.curselection()
        product = self.matches[selected[0]] if selected else None
        summary = self.discoveries.get(product.key) if product else None
        if summary is None:
            self.reply.set("미시음 추천 목록에서 비교할 제품을 먼저 골라 주세요.")
            return
        try:
            return PrivateTastingStore(self.notebook).local_evidence(
                summary, product, self.discovery_pool, catalog=self.products)
        except (OSError, ValueError, sqlite3.Error):
            self.reply.set("시음 근거가 바뀌었거나 읽을 수 없습니다. 연결 파일을 확인하고 ‘다시 추천해줘’를 입력하세요.")

    def open_card(self):
        evidence = self.selected_evidence()
        if evidence is not None:
            show_recommendation(self, evidence)

    def record_candidate(self, body=None):
        pending = self.tasting_draft
        if body is None and pending:
            # The user may have edited the draft before clicking the button.
            draft = self._tasting.fullmatch(pending[0].get().strip())
            if draft:
                body = draft[1]
        selected = self.listing.curselection()
        if not selected or not self.start_tasting:
            self.reply.set("시음을 기록할 제품을 먼저 골라 주세요. 제품을 고른 뒤 초안을 다시 보내세요.")
            return False
        if not self.start_tasting(self.matches[selected[0]], body or ""):
            self.reply.set("기존 메모를 그대로 두었습니다. 준비되면 시음 기록을 다시 요청하세요.")
            return False
        if pending and body is not None:
            pending[0].set("")
        self.tasting_draft = None
        self.withdraw()
        return True

    def refresh_discovery(self):
        """Re-rank from the pre-price scope. Never silently transfer a selection by row number."""
        if not self.discovery_mode:
            return
        selected = self.listing.curselection()
        key = self.matches[selected[0]].key if selected else None
        before = set(self.discoveries)
        self.auto_select = False
        message = self.find_new_drinks("", self.discovery_pool, self.discovery_bounds, continuing=True)
        after = set(self.discoveries)
        if before != after:
            message = f"새 후보 {len(after - before)}개 · 빠진 후보 {len(before - after)}개. " + message
        self.display_candidates("시음 기록으로 추천 갱신", message)
        for index, product in enumerate(self.matches):
            if product.key == key:
                self.select_candidate(index)
                break

    def submit_request(self, text, *, source=None):
        source = self.request_text if source is None else source
        text = text.strip()
        if not text:
            if self.tasting_draft and self.tasting_draft[0] is source:
                self.tasting_draft = None
            return
        command = re.sub(r"[\s.!?]+", "", text)
        # Handle tasting prose before looking for shopping or other actions in the note.
        tasting = self._tasting.fullmatch(text)
        if tasting:
            self.tasting_draft = (source, text)
            if not self.record_candidate(tasting[1]):
                source.set(text)
            return
        # A numbered choice or a new search may have temporarily replaced the draft.
        if self.tasting_draft and self.tasting_draft[0] is source:
            source.set(self.tasting_draft[1])
        if command in ("시음기록", "이술시음기록", "재시음기록", "이술재시음기록"):
            if self.record_candidate() and source.get().strip() == text:
                source.set("")
            return
        if source.get().strip() == text:
            source.set("")
        if extraction_request(text) and self.preview_tastings:
            self.preview_tastings(prefer_csv="csv" in text.casefold())
            return
        insights = insight_request(text)
        if insights:
            TasteDialog(self, self.notebook, self.products, insights, on_change=self.refresh_discovery)
            return
        if command in ("추천근거비교", "추천근거비교해줘", "공개시음평과비교해줘", "왜이술이야"):
            self.open_card()
            return
        if command in ("다시추천해줘", "추천갱신", "추천새로고침") and self.discovery_mode:
            self.refresh_discovery()
            return
        order = re.fullmatch(
            r"(?:(?:그|이)중(?:에서|에)?|현재후보(?:를)?)?(?:가격(?:이|을)?|판매가)?"
            r"(낮은순|싼순|저렴한순|오름차순|높은순|비싼순|내림차순)(?:으로|대로)?"
            r"(?:(?:정렬해?|보여|나열해)(?:줘요?|주세요)?)?", command)
        if order:
            self.sort_prices(text, descending=order[1] in ("높은순", "비싼순", "내림차순"))
            return
        public_query = at_request(text)
        if public_query is not None and self.open_at:
            self.open_at(public_query)
            return
        try:
            direct = direct_request(text)
        except ValueError as error:
            self.reply.set(str(error))
            return
        if direct:
            self.answer_retailer_request("", direct.target, direct=direct)
            return
        compare_target = comparison_request(text)
        if compare_target is not None:
            self.compare_offer_prices(compare_target)
            return
        search = retailer_request(text)
        if search is not None:
            self.answer_retailer_request(*search)
            return
        if self.answer_ingredient_question(command):
            return
        if re.fullmatch(r"(?:(?:이|그)(?:술|제품|건|거)(?:은|는|의)?)?(?:얼마(?:야|예요|인가요)?|가격(?:대)?(?:은|는|이|가)?(?:얼마(?:야|예요)?|어떻게돼|알려줘|보여줘)?)", command):
            selected = self.listing.curselection()
            if not selected:
                per_unit = self.discovery_mode and isinstance(self.discovery_bounds, UnitBudget)
                known = [rounded_won(p.price.per_100_ml) if per_unit else p.price.krw
                         for p in self.matches if p.price and p.price.comparable(date.today())]
                if known:
                    basis = "100mL당" if per_unit else "한 병"
                    self.reply.set(f"{basis} 가격이 확인된 후보 {len(known)}개 · {min(known):,}~{max(known):,}원. "
                                   "후보를 고른 뒤 물으면 판매처와 확인일도 볼 수 있습니다.")
                else:
                    self.reply.set("현재 후보에서 최근 30일 안에 구매 가능으로 확인한 한 병 가격이 없습니다.")
            else:
                product = self.matches[selected[0]]
                quote = product.price
                info = quote.description(date.today()) if quote else "확인한 한 병 가격이 없습니다."
                if product.other_prices:
                    info += f" · 제품 상세에서 판매 조건 {len(product.observed_prices)}건을 비교할 수 있습니다."
                self.reply.set(f"{product.korean_name} · {info}")
                self.render()
            return
        index = selection_index(text)
        named = named_choices(self.matches, text) if index is None else ()
        if len(named) == 1:
            index = named[0]
        if index is not None:
            if self.select_candidate(index):
                self.reply.set(f"{index + 1}번 {self.matches[index].korean_name}을 열었습니다.")
            return

        save = re.fullmatch(r"(.*?)관심목록에?(?:담아|넣어|추가해|저장해)(?:줘요?|주세요)?", command)
        if save:
            target = re.sub(r"[을를]$", "", save[1])
            if target and target not in ("이술", "그술", "이제품", "그제품", "이거", "그거", "이걸", "그걸"):
                position = selection_index(target)
                if position is None:
                    names = named_choices(self.matches, target + "보여줘")
                    if len(names) != 1:
                        self.listing.selection_clear(0, "end")
                        self.render()
                        self.reply.set("담을 제품을 하나로 정할 수 없습니다. 현재 후보의 번호를 알려 주세요.")
                        return
                    position = names[0]
                if not self.select_candidate(position):
                    return
            selected = self.listing.curselection()
            if not selected:
                self.reply.set("담을 술을 먼저 골라 주세요. 예를 들어 ‘두 번째 술 보여줘’라고 입력하세요.")
                return
            product = self.matches[selected[0]]
            try:
                _, created = self.notebook.save_interest(product)
            except (ValueError, sqlite3.Error) as error:
                self.reply.set(f"관심 목록에 저장하지 못했습니다. {error}")
            else:
                self.reply.set(f"{product.korean_name} · " + ("관심 목록에 담았습니다." if created else "이미 관심 목록에 있습니다."))
            return

        if command in ("왜추천했어", "왜추천했어요", "왜골랐어", "이유는", "추천이유알려줘",
                       "추천근거보여줘", "내시음근거보여줘", "어떤기록때문에골랐어", "어떤기록때문에추천했어"):
            if not self.listing.curselection():
                self.reply.set("근거를 볼 제품의 번호나 제품명을 먼저 알려 주세요.")
            elif self.discovery_mode and self.matches[self.listing.curselection()[0]].key in self.discoveries:
                evidence = self.selected_evidence()
                self.render(evidence=evidence)
                if evidence is None:
                    return
                self.detail.yview("recommendation_reason")
                self.reply.set("이 제품을 고른 시음 기록의 날짜, 표현과 원문을 표시했습니다.")
            elif self.preference_matches:
                self.open_evidence()
            else:
                self.render()
                self.reply.set("요청한 조건과 일치한 제품입니다. 아래에서 생산자 설명과 출처를 확인할 수 있습니다.")
            return

        self.auto_select = True
        if named:
            self.matches = [self.matches[i] for i in named]
            if self.discovery_mode:
                self.discovery_pool = self.matches
                self.discoveries = {p.key: self.discoveries[p.key] for p in self.matches}
            if self.preference_matches:
                self.preference_matches = [self.preference_matches[i] for i in named]
            message = "이 이름으로 시작하는 제품이 여럿입니다. 번호로 골라 주세요."
        else:
            message = self.find_candidates(text)

        self.display_candidates(text, message)

    def sort_prices(self, text, *, descending):
        if not self.matches:
            self.reply.set("가격순으로 정렬할 후보가 없습니다. 먼저 원하는 술을 찾아 주세요.")
            return
        selected = self.listing.curselection()
        key = self.matches[selected[0]].key if selected else None
        today = date.today()
        per_unit = self.discovery_mode and isinstance(self.discovery_bounds, UnitBudget)

        def price_key(product):
            quote = product.price
            if not quote or quote.bottles != 1 or not quote.comparable(today):
                return (1, 0)
            amount = quote.per_100_ml if per_unit else quote.krw
            return (0, -amount if descending else amount)

        self.matches = sorted(self.matches, key=price_key)
        if self.preference_matches:
            by_key = {item.product.key: item for item in self.preference_matches}
            self.preference_matches = [by_key[p.key] for p in self.matches]
        self.auto_select = False
        basis = "100mL당" if per_unit else "한 병"
        direction = "높은" if descending else "낮은"
        self.display_candidates(text, f"{basis} 가격이 {direction} 순입니다. 최근 구매 가능한 가격이 없는 후보는 뒤에 표시합니다.")
        if key is not None:
            self.select_candidate(next(i for i, p in enumerate(self.matches) if p.key == key))

    def display_candidates(self, text, message):
        self.listing.delete(0, "end")
        for index, product in enumerate(self.matches, start=1):
            label = f"{index}. {product.korean_name} · {product.country} {product.category}"
            if self.discovery_mode:
                price = product.price
                if price and price.comparable(date.today()):
                    label += f" · {price.krw:,}원 / {price.ml}mL"
                    if isinstance(self.discovery_bounds, UnitBudget):
                        label += f" · 100mL당 약 {rounded_won(price.per_100_ml):,}원"
                else:
                    label += " · 관측 당시 품절" if price and not price.available else " · 가격 확인 필요"
            self.listing.insert("end", label)
        if len(self.matches) == 1 and self.auto_select:
            self.listing.selection_set(0)
        self.reply.set(f"“{text}”\n{message}")
        budget = f" · {budget_label(self.discovery_bounds)}" if self.discovery_mode and self.discovery_bounds else ""
        self.status.set(f"후보 {len(self.matches)}개{budget}")
        self.render()

    def compare_offer_prices(self, target):
        target, shops = comparison_shops(target)
        if re.search(r"소규모|소량\s*생산|대량\s*생산|생산\s*규모", target):
            self.reply.set("생산 규모를 확인한 제품군별 표본이 없어 규모별 가격 차이를 계산할 수 없습니다. "
                           "‘맥주 100mL당 가격 비교’처럼 주종을 적으면 제품 규격별 판매가를 볼 수 있습니다.")
            return
        within = re.match(r"^(?:(?:그|이)\s*중(?:에서|에)?|(?:현재|이)\s*후보(?:들)?(?:의|에서|는)?)\s*", target)
        query = target[within.end():].strip() if within else target
        pool = self.matches if within else self.products
        releases = self.release_matches if within else {}
        scope = query or ("현재 후보" if within else "전체 카탈로그")
        number = selection_index(query)
        if number is not None:
            if not 0 <= number < len(self.matches):
                self.reply.set(f"현재 후보는 {len(self.matches)}개입니다. 목록에 있는 번호를 골라 주세요.")
                return
            pool, releases = [self.matches[number]], self.release_matches
            scope = pool[0].korean_name
        elif re.fullmatch(r"(?:이|그)\s*(?:술|제품|거)(?:의|은|는)?", query):
            selected = self.listing.curselection()
            if not selected:
                self.reply.set("비교할 제품을 먼저 고르거나 ‘위스키 100mL당 가격 비교’처럼 주종을 적어 주세요.")
                return
            pool = [self.matches[selected[0]]]
            releases = self.release_matches
            scope = pool[0].korean_name
        elif query:
            result = recommend(pool, re.sub(r"(?:의|은|는|을|를)$", "", query))
            if not result.products:
                self.reply.set(result.message)
                return
            pool = result.products
            if result.release_query:
                releases = {p.key: tuple(r for r in matching_releases(p, result.release_query)
                                         if r in releases.get(p.key, p.releases)) for p in pool}
        elif not within and self.matches:
            pool, releases, scope = self.matches, self.release_matches, "현재 후보"
        if shops:
            scope += " · " + ", ".join(shops)
        if not pool:
            self.reply.set("비교할 후보가 없습니다. ‘맥주 100mL당 가격 비교’처럼 주종이나 제품명을 적어 주세요.")
            return
        try:
            today = date.today()
            rows = compare_prices(self.notebook.catalog_with_prices(pool), today, releases, shops)
        except (ValueError, sqlite3.Error) as error:
            self.reply.set(f"판매 가격을 비교할 수 없습니다. {error}")
            return
        PriceComparisonDialog(self, rows, today, scope)
        self.reply.set(f"{scope} · 제품 규격별로 판매처 관측값을 비교하는 표를 열었습니다.")

    def display_retailer_candidates(self, target, candidates, message, releases=None):
        self.matches = candidates
        self.discovery_mode = False
        self.discoveries = {}
        self.preference_matches = []
        self.release_matches = releases or {}
        self.auto_select = True
        self.display_candidates(target, message)

    def answer_retailer_request(self, store, target, *, direct=None):
        target = re.sub(r"\s+", "", target)
        subject = re.sub(r"[을를]$", "", target)
        if direct and subject in ("술", "제품", "상품", "상품목록"):
            if direct.kihya_only:
                self.open_direct_routes(category="", request=direct)
                return
            candidates = [p for p in self.products if any(r.product_page for r in direct_routes(p))]
            self.display_retailer_candidates("해외직구 상품", candidates, (
                f"상품 페이지를 확인한 제품 {len(candidates)}개입니다. 재고와 한국 배송 여부는 판매처에서 확인하세요. "
                "‘첫 번째 술 직구’처럼 입력하면 링크를 볼 수 있습니다."))
            return
        if direct and (not subject or subject in DIRECT_CATEGORIES):
            self.open_direct_routes(category=subject, request=direct)
            return
        current = ("", "이술", "그술", "이제품", "그제품", "이거", "그거", "이걸", "그걸")
        index = selection_index(subject)
        if index is not None:
            if not self.select_candidate(index):
                return
        elif subject not in current:
            releases = {}
            if subject == "전통주":
                candidates = [p for p in self.products if p.traditional_liquor_source]
            else:
                candidates = [p for p in self.products if any(
                    re.sub(r"\s+", "", catalog_key(n)) in (target, subject) for n in (p.korean_name, p.name, *p.aliases))]
            if direct and not candidates:
                query = re.sub(r"[을를]$", "", direct.target)
                parsed = recommend(self.products, query)
                if parsed.release_query:
                    candidates = list(parsed.products)
                    releases = {p.key: matching_releases(p, parsed.release_query) for p in candidates}
                else:
                    candidates = [self.products[i] for i in named_choices(self.products, subject + "보여줘")]
            if not candidates:
                self.reply.set("검색할 카탈로그 제품을 찾지 못했습니다. 제품명이나 현재 후보의 번호를 알려 주세요.")
                return
            current_index = next((i for i, product in enumerate(self.matches)
                                  if len(candidates) == 1 and product.key == candidates[0].key), None)
            if current_index is not None:
                if releases:
                    self.release_matches.update(releases)
                self.select_candidate(current_index)
            else:
                self.display_retailer_candidates(target, candidates, "검색할 후보를 골라 주세요.", releases)
        selected = self.listing.curselection()
        if not selected:
            example = "두 번째 술 직구" if direct else "두 번째 술 데일리샷에서 찾아줘"
            self.reply.set(f"검색할 제품을 먼저 골라 주세요. ‘{example}’처럼 입력할 수 있습니다.")
            return
        product = self.matches[selected[0]]
        if direct:
            self.open_direct_routes(request=direct)
            return
        if not store:
            self.open_retailers()
            return
        link = next((item for item in retailer_links(product) if item.name == store), None)
        if link is None:
            self.reply.set(f"{product.korean_name}의 전통주 분류를 확인한 자료가 없습니다. 키햐와 데일리샷에서 검색할 수 있습니다.")
            return
        self.reply.set(f"{product.korean_name} · {open_retailer_link(link)}")

    def find_candidates(self, text):
        prefix = re.match(r"^(?:그|이)\s*중(?:에서|에)?\s*", text)
        pool = self.matches if prefix else self.products
        query = text[prefix.end():] if prefix else text
        budget_first = re.match(r"^(?:(?:예산(?:은|이)?|(?:한|1)\s*병(?:에|당)?)\s*)?\d[\d,.]*\s*(?:만|천|원|~|～)", query)
        unit_price = UNIT_PRICE.search(query)
        budget_first = budget_first or (unit_price and unit_price.start() == 0)
        conditions = preference_query(query)
        price_request = unit_price or re.search(r"예산|\d\s*(?:만|천|원)", query)
        if self.discovery_mode and (prefix or (not DISCOVERY.search(query) and
                (price_request or re.search(r"빼|제외|더\s*저렴", query)))):
            # A new budget may bring back products hidden only by price.
            replace_budget = not prefix and bool(budget_first or re.fullmatch(r"예산\s*해제", query))
            return self.find_new_drinks(query, self.discovery_pool,
                                        None if replace_budget else self.discovery_bounds,
                                        within=not replace_budget, continuing=True)
        if DISCOVERY.search(query) or (budget_first and not prefix) or unit_price or (conditions is not None and price_request):
            return self.find_new_drinks(query, pool, within=bool(prefix))
        candidates = pool
        message = ""
        if conditions != "":
            result = recommend(self.products, query if conditions is None else conditions)
            if result.needs_clarification and (self.discovery_mode or (prefix and pool) or
                                               (self.matches and re.search(r"순으로|정렬", query))):
                self.auto_select = False
                return result.message + " 직전 후보와 조건을 유지했습니다."
            candidates = list(result.products)
            if prefix:
                eligible = {p.key for p in candidates}
                candidates = [p for p in pool if p.key in eligible]
            message = result.message
            if not prefix:
                self.release_matches = {}
            if result.release_query:
                next_releases = {}
                for product in candidates:
                    prior = self.release_matches.get(product.key, product.releases)
                    releases = tuple(r for r in matching_releases(product, result.release_query) if r in prior)
                    if releases:
                        next_releases[product.key] = releases
                candidates = [p for p in candidates if p.key in next_releases]
                self.release_matches = next_releases
            if prefix and len(candidates) != len(result.products):
                message = f"직전 후보에서 조건과 일치한 제품 {len(candidates)}개입니다."
                if result.excluded:
                    message += " " + exclusion_notice(result.excluded)
        elif not prefix:
            self.release_matches = {}

        self.discovery_mode = False
        self.discoveries = {}
        if conditions is not None and candidates:
            try:
                profiles = PrivateTastingStore(self.notebook).preferences(candidates)
                ranked = match_preferences(candidates, profiles)
            except sqlite3.Error as error:
                self.matches = []
                self.preference_matches = []
                return f"시음 피드백을 읽지 못했습니다. {error}"
            self.preference_matches = [item for item in ranked if item.label == "좋았던 표현 일치"]
            self.matches = [item.product for item in self.preference_matches]
            if self.matches:
                return f"요청 범위에서 내가 좋았다고 기록한 향미가 일치하는 제품 {len(self.matches)}개입니다."
            return "이 범위에서 좋았던 향미만 일치하는 제품을 찾지 못했습니다."

        if prefix and self.preference_matches and conditions is None:
            keys = {product.key for product in candidates}
            self.preference_matches = [item for item in self.preference_matches if item.product.key in keys]
        else:
            self.preference_matches = []
        self.matches = candidates
        return message or "이 범위에서 취향과 대조할 후보가 없습니다."

    def find_new_drinks(self, query, pool, prior_bounds=None, *, within=False, continuing=False):
        # Prepare a complete result before replacing anything visible in the conversation.
        catalog = getattr(self, "products", pool)
        exclusions = self.excluded if continuing else ()
        releases = dict(self.release_matches) if continuing else {}
        visible = {p.key for p in self.matches} if within else None
        try:
            if within and re.fullmatch(r"더\s*저렴한\s*(?:걸로|술|제품)(?:\s*추천해줘)?", query):
                if isinstance(prior_bounds, UnitBudget):
                    raise ValueError("‘그중에서 100mL당 1천원 이하’처럼 새 단가를 적어 주세요.")
                selected = self.listing.curselection()
                quote = self.matches[selected[0]].price if selected else None
                if not quote or not quote.fits_budget(prior_bounds, date.today()):
                    raise ValueError("비교할 한 병 가격이 확인된 후보를 먼저 골라 주세요.")
                query = f"{quote.krw}원 미만"
            if continuing and not within and re.fullmatch(r"예산\s*해제", query):
                query = ""
            query, bounds = combined_budget(DISCOVERY.sub(" ", query), prior_bounds)
            conditions = preference_query(query)
            if conditions is not None:
                query = conditions
            query = re.sub(r"(?:추천해|찾아|골라|보여|좁혀)\s*(?:줘요?|주세요)?[.!?\s]*$", "", query).strip()
            query = re.sub(r"^(?:으로|로|인)\s*", "", query)
            query = re.sub(r"^내가\s*", "", query)
            query = re.sub(r"^(?:술|제품)\s*중(?:에서|에)?\s*", "", query)
            if query and not re.fullmatch(r"(?:술|제품|거|걸|것)\s*(?:을|를|로)?", query):
                parsed = recommend(catalog, query)
                if parsed.needs_clarification:
                    raise ValueError(parsed.message)
                eligible = {p.key for p in parsed.products}
                pool = [p for p in pool if p.key in eligible]
                exclusions = tuple(dict.fromkeys((*exclusions, *parsed.excluded)))
                if parsed.release_query:
                    releases = {p.key: tuple(r for r in matching_releases(p, parsed.release_query)
                                             if r in releases.get(p.key, p.releases)) for p in pool}
                    pool = [p for p in pool if releases[p.key]]
            priced = self.notebook.catalog_with_prices(pool, bounds, releases=releases)
            by_key = {p.key: p for p in priced}
            has_records, ranked = PrivateTastingStore(self.notebook).recommend(priced, catalog=catalog)
            if visible is not None:
                ranked = [s for s in ranked if s.product_key in visible]
            today = date.today()
            found = {s.product_key: s for s in ranked if in_budget(by_key[s.product_key], bounds, today)}
        except (OSError, ValueError, sqlite3.Error) as error:
            self.auto_select = False
            message = f"추천 조건이나 기록을 확인해 주세요. {error}"
            if continuing or within or self.discovery_mode:
                return message + " 직전 후보와 조건을 유지했습니다."
            self.matches, self.preference_matches, self.discoveries, self.release_matches = [], [], {}, {}
            self.discovery_mode = False
            return message

        self.discovery_mode = True
        self.discovery_pool, self.discovery_bounds = pool, bounds
        self.excluded, self.release_matches = exclusions, releases
        self.preference_matches = []
        self.discoveries = found
        self.matches = [by_key[key] for key in found]
        notice = " " + exclusion_notice(exclusions) if exclusions else ""
        if not has_records:
            return "저장한 시음이 없습니다. 시음 기록을 작성하거나 첫 화면에서 추천용 기록 파일을 연결해 주세요."
        if not ranked:
            return "이 범위에는 긍정적으로 평가한 표현과 연결되는 미시음 후보가 없습니다." + notice
        if bounds:
            prices = (by_key[s.product_key].price for s in ranked)
            unknown = sum(not (price and price.comparable(today)) for price in prices)
            basis = "" if isinstance(bounds, UnitBudget) else "한 병 "
            return (f"미시음 후보 {len(ranked)}개 중 {basis}가격이 {budget_label(bounds)}인 제품 {len(found)}개. "
                    f"가격 미확인·품절·30일 경과 {unknown}개." + notice)
        return f"시음 기록에 없는 제품 중 긍정적인 표현과 연결된 후보 {len(found)}개입니다." + notice

    def answer_ingredient_question(self, command):
        noun = r"(?:원재료|원료|재료)"
        question = re.fullmatch(
            rf"(.*?)(?:{noun}(?:를|가|는|은)?(?:좀)?(?:알려줘요?|알려주세요|보여줘요?|보여주세요|뭐야|뭐예요|뭔가요)"
            rf"|(?:뭐로|무엇으로|(?:무슨|어떤){noun}로)(?:만들었|만들어졌|빚었)(?:어(?:요)?|나요|지)?"
            rf"|(?:무슨|어떤){noun}(?:가|를)?(?:들어갔|들었|쓰였|사용했)(?:어(?:요)?|나요|지)?)",
            command,
        )
        if not question:
            return False
        target = re.sub(r"(?:의|은|는)$", "", question[1])
        if target not in ("", "이건", "그건", "이거", "그거", "이술", "그술", "이제품", "그제품"):
            index = selection_index(target)
            if index is None:
                names = named_choices(self.matches, target + "보여줘")
                if len(names) != 1:
                    self.listing.selection_clear(0, "end")
                    self.render()
                    self.reply.set("원재료를 확인할 후보의 번호나 제품명을 하나 골라 주세요.")
                    return True
                index = names[0]
            if not self.select_candidate(index):
                return True
        selected = self.listing.curselection()
        if not selected:
            self.reply.set("원재료를 확인할 제품을 먼저 골라 주세요. ‘두 번째 술 원재료 알려줘’처럼 물을 수 있습니다.")
            return True
        product = self.matches[selected[0]]
        if product.ingredient_tags:
            answer = "확인한 원재료 (부분 목록) · " + ", ".join(product.ingredient_tags)
        else:
            answer = "현재 제품 자료에서 확인한 원재료 표기가 없습니다."
        self.reply.set(f"{product.korean_name} · {answer}\n{product.producer} 제품 설명 · 확인일 {product.checked_on}")
        self.render()
        self.detail.yview("producer_evidence")
        return True

    def reset(self):
        self.country.current(0)
        self.category.current(0)
        self.query.set("")

    def toggle_preferences(self):
        if self.preference_mode.get():
            try:
                profiles = PrivateTastingStore(self.notebook).preferences(self.products)
                self.summaries = [row for row in profiles if has_preference(row)]
            except sqlite3.Error as error:
                self.preference_mode.set(False)
                self.summaries = []
                self.evidence_button.pack_forget()
                self.refresh()
                self.status.set(f"내 선호 기록을 읽지 못했습니다. {error}")
                return
            self.evidence_button.pack(side="right")
        else:
            self.summaries = []
            self.evidence_button.pack_forget()
        self.refresh()

    def refresh(self, *_):
        filtered = search_products(
            self.products, self.query.get(), self.country.get() if self.country.current() > 0 else "",
            self.category.get() if self.category.current() > 0 else "",
        )
        self.listing.delete(0, "end")
        if self.preference_mode.get():
            self.preference_matches = match_preferences(filtered, self.summaries)
            self.matches = [row.product for row in self.preference_matches]
            for row in self.preference_matches:
                self.listing.insert("end", f"{row.product.korean_name or row.product.name} · {row.label}")
        else:
            self.preference_matches = []
            self.matches = filtered
            for product in self.matches:
                self.listing.insert("end", product.korean_name or product.name)
        if self.matches:
            self.listing.selection_set(0)
        self.status.set(f"제품 {len(self.matches)}개")
        self.render()

    def render(self, event=None, *, evidence=None):
        selected = self.listing.curselection()
        if self.conversational:
            self.card_button.configure(state="normal" if selected and self.discovery_mode else "disabled")
            self.taste_button.configure(state="normal" if selected and self.start_tasting else "disabled")
        self.source.configure(state="normal" if selected else "disabled")
        self.interest_button.configure(state="normal" if selected else "disabled")
        self.recipe_button.configure(state="normal" if selected else "disabled")
        self.retailers_button.configure(state="normal" if selected else "disabled")
        self.price_button.configure(state="normal" if selected else "disabled")
        self.releases_button.configure(state="normal" if selected and self.matches[selected[0]].releases else "disabled")
        self.evidence_button.configure(state="normal" if selected and self.preference_matches else "disabled")
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if selected:
            product = self.matches[selected[0]]
            self.detail.insert("end", product.name + "\n", "heading")
            self.detail.insert("end", f"{product.korean_name}\n{product.producer} · {product.country} · {product.category}\n\n")
            self.detail.insert("end", "판매처·규격별 가격\n", "heading")
            for quote in product.observed_prices:
                self.detail.insert("end", quote.description(date.today()) + "\n" + quote.url + "\n")
            if not product.observed_prices:
                self.detail.insert("end", "확인한 가격 없음 · 국내 판매처 또는 해외직구에서 확인\n")
            self.detail.insert("end", "\n")
            if self.discovery_mode and product.key in self.discoveries:
                self.detail.mark_set("recommendation_reason", "end-1c")
                self.detail.mark_gravity("recommendation_reason", "left")
                suggestion = self.discoveries[product.key]
                self.detail.insert("end", suggestion.preference_label() + "\n", "heading")
                self.detail.insert("end", f"{product.producer} · {product.evidence}\n"
                                   f"공개 시음평 {len(product.reviews)}건 · ‘추천 근거 비교’에서 원문과 나란히 보기\n\n")
                if evidence is not None and evidence.summary == suggestion:
                    self.detail.insert("end", "이 제품을 고른 내 시음 기록\n", "heading")
                    self.detail.insert("end", evidence.evidence_text() + "\n\n")
                else:
                    self.detail.insert("end", "이 제품을 고른 이유\n", "heading")
                    self.detail.insert("end", suggestion.evidence_text() + "\n")
                    self.detail.insert("end", "‘왜 추천했어?’를 입력하면 이 PC에서 시음 원문을 엽니다.\n\n")
            if product.releases:
                found = self.visible_releases(product)
                if (self.conversational and product.key in self.release_matches) or len(found) < len(product.releases):
                    self.detail.insert("end", f"검색과 일치하는 출시 이력 {len(found)}건 (전체 {len(product.releases)}건)\n")
                    if found:
                        for release in found:
                            identifiers = ", ".join(release.identifiers)
                            self.detail.insert("end", f"{release.label} · {release.event}\n{identifiers}\n"
                                               f"{release.url} · 확인일 {release.checked_on}\n")
                else:
                    self.detail.insert("end", f"확인한 출시 이력 {len(product.releases)}건\n")
                self.detail.insert("end", "\n")
            else:
                self.detail.insert("end", "확인한 출시 이력 없음\n\n")
            if self.preference_matches:
                row = self.preference_matches[selected[0]]
                self.detail.insert("end", row.label + "\n", "heading")
                for summary in row.matches:
                    counts = " · ".join(f"{label} {count}회" for label, count in summary.preference_counts.items())
                    self.detail.insert("end", f"{summary.descriptor}   {counts}\n")
                self.detail.insert("end", "\n")
            self.detail.mark_set("producer_evidence", "end-1c")
            self.detail.mark_gravity("producer_evidence", "left")
            self.detail.insert("end", "생산자가 공개한 내용\n", "heading")
            self.detail.insert("end", product.evidence)
            self.detail.insert("end", "\n\n생산자 자료에서 확인한 원재료 (부분 목록)\n", "heading")
            self.detail.insert("end", ", ".join(product.ingredient_tags) or "현재 제품 자료에서 확인한 원재료 표기가 없습니다.")
            self.detail.insert("end", "\n\n출처\n", "heading")
            self.detail.insert("end", f"{product.url}\n확인일   {product.checked_on}")
            if product.traditional_liquor_source:
                self.detail.insert("end", "\n전통주 분류 출처   " + product.traditional_liquor_source)
            self.detail.insert("end", "\n\n취향 대조에 쓰는 향미\n", "heading")
            self.detail.insert("end", ", ".join(product.flavor_tags) or "확인한 향미 표현 없음")
            shown_terms = {label_key(tag) for tag in (*product.flavor_tags, *product.ingredient_tags)}
            other_tags = [tag for tag in product.tags if label_key(tag) not in shown_terms]
            if other_tags:
                self.detail.insert("end", "\n\n그 밖의 제품 검색어\n", "heading")
                self.detail.insert("end", ", ".join(other_tags))
        elif self.conversational:
            if self.matches:
                self.detail.insert("end", "‘두 번째 술 보여줘’처럼 번호나 제품명을 입력하면 생산자 설명과 출처가 열립니다.")
        elif self.preference_mode.get():
            if self.summaries:
                self.detail.insert("end", "현재 검색 조건에서 생산자가 밝힌 향미와 내 선호 표현이 일치하는 제품을 찾지 못했습니다.")
            else:
                self.detail.insert("end", "대조할 선호 응답이 없습니다. 시음 기록의 ‘향미 피드백’에 좋았거나 아쉬웠던 향미를 남겨 보세요.")
            self.detail.insert("end", "\n‘내 취향과 대조’를 끄면 일반 탐색으로 돌아갑니다.")
        elif self.products:
            self.detail.insert("end", "조건에 맞는 제품이 없습니다. 검색어나 필터를 바꿔 보세요.")
        else:
            self.detail.insert("end", "탐색할 제품 자료가 아직 없습니다.")
        self.detail.configure(state="disabled")
        self.detail.yview_moveto(0)

    def open_evidence(self):
        selected = self.listing.curselection()
        if selected and self.preference_matches:
            row = self.preference_matches[selected[0]]
            try:
                evidence = PrivateTastingStore(self.notebook).local_preferences(row.matches)
            except sqlite3.Error:
                self.status.set("시음 근거를 읽을 수 없습니다.")
                return
            show_flavor_summary(self, evidence, title=f"{row.product.korean_name} · 내 시음 근거")
            if self.conversational:
                self.reply.set("제품 향미와 연결된 내 시음 기록을 열었습니다.")

    def open_source(self):
        selected = self.listing.curselection()
        if selected:
            try:
                opened = webbrowser.open_new_tab(self.matches[selected[0]].url)
            except (OSError, webbrowser.Error):
                opened = False
            if not opened:
                self.status.set("브라우저를 열지 못했습니다. 출처 URL을 복사해 주세요.")

    def edit_price(self):
        selected = self.listing.curselection()
        if not selected:
            return
        product = self.matches[selected[0]]
        window = tk.Toplevel(self)
        window.title(f"{product.korean_name} · 판매 가격 기록")
        window.transient(self)
        window.grab_set()
        frame = ttk.Frame(window, padding=12)
        frame.pack(fill="both", expand=True)
        old = product.price
        defaults = (("전체 판매 가격 (원)", ""), ("한 병 용량 (mL)", old.ml if old else ""),
                    ("확인한 매장·지점", ""), ("판매 페이지 URL", ""), ("확인일", date.today().isoformat()),
                    ("판매 단위 (병 수)", 1), ("빈티지·배치·캐스크 (선택)", ""),
                    ("할인 시작 (한국 YYYY-MM-DD HH:MM)", ""), ("할인 종료 (한국 YYYY-MM-DD HH:MM)", ""))
        entries = []
        for row, (label, value) in enumerate(defaults):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=2)
            entry = ttk.Entry(frame, width=44)
            entry.insert(0, str(value))
            entry.grid(row=row, column=1, sticky="ew")
            entries.append(entry)
        available = tk.BooleanVar(window, True)
        ttk.Checkbutton(frame, text="확인 당시 구매 가능", variable=available).grid(row=len(entries), column=1, sticky="w")
        kinds = {"일반가": "public", "회원가": "member", "쿠폰가": "coupon"}
        kind = tk.StringVar(window, "일반가")
        confirmed = tk.BooleanVar(window, False)
        ttk.Combobox(frame, textvariable=kind, values=tuple(kinds), state="readonly").grid(
            row=len(entries) + 1, column=0)
        ttk.Checkbutton(frame, text="내 할인 자격 확인 (개인 예산에만 적용)", variable=confirmed).grid(
            row=len(entries) + 1, column=1, sticky="w")

        def save():
            cost, volume, shop, url, day, bottles, edition, start, end = (entry.get().strip() for entry in entries)
            try:
                if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)", cost) or not volume.isdecimal() or not bottles.isdecimal():
                    raise ValueError("가격, 용량, 병 수를 양의 정수로 입력해 주세요.")
                def kst(value):
                    if not value:
                        return ""
                    return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(
                        tzinfo=timezone(timedelta(hours=9))).isoformat()
                price = BottlePrice(int(cost.replace(",", "")), int(volume), shop, url, day, available.get(),
                                    int(bottles), edition, kinds[kind.get()], kst(start), kst(end), confirmed.get())
                self.notebook.save_bottle_price(product, price)
                self.products = self.notebook.catalog_with_prices(self.products)
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror("가격을 기록하지 못했습니다", str(error), parent=window)
                return
            window.destroy()
            if self.discovery_mode:
                message = self.find_new_drinks("", self.discovery_pool, self.discovery_bounds, continuing=True)
                self.display_candidates("가격 갱신 후 예산 재확인", message)
                for index, candidate in enumerate(self.matches):
                    if candidate.key == product.key:
                        self.select_candidate(index)
                        break
            elif self.conversational:
                self.listing.selection_clear(0, "end")
                self.matches = []
                self.submit_request(product.korean_name)
            else:
                self.refresh()
            self.status.set("이 PC에 판매 가격을 저장했습니다.")

        ttk.Button(frame, text="저장", command=save).grid(row=len(entries) + 2, column=1, sticky="e", pady=(6, 0))
        entries[0].focus_set()

    def open_direct_routes(self, *, category="", request=None):
        selected = self.listing.curselection()
        product = self.matches[selected[0]] if selected and not category else None
        releases = self.visible_releases(product) if product and product.releases else ()
        routes = direct_routes(product, category=category)
        if request and request.kihya_only:
            routes = [route for route in routes if route.name == "키햐 해외직구"]
        if self.conversational:
            name = product.korean_name if product else category or "전체 주종"
            self.reply.set(f"{name} · 한국 직배송 안내 {len(routes)}곳. 상품별 배송 가능 여부는 판매처에서 확인하세요.")
        show_direct_routes(self, product, routes, category=category,
                           release=releases[0].label if len(releases) == 1 else "",
                           bounds=self.discovery_bounds if self.discovery_mode and not category
                           and not isinstance(self.discovery_bounds, UnitBudget) else None,
                           calculate=bool(request and request.calculate))

    def open_retailers(self):
        selected = self.listing.curselection()
        if not selected:
            return
        product = self.matches[selected[0]]
        try:
            links = retailer_links(product)
        except (OSError, ValueError) as error:
            self.status.set(f"국내 판매처 정보를 열지 못했습니다. {error}")
            return
        show_retailers(self, product, links)

    def visible_releases(self, product):
        if self.conversational:
            return self.release_matches.get(product.key, product.releases)
        return matching_releases(product, self.query.get())

    def open_releases(self):
        selected = self.listing.curselection()
        if selected:
            product = self.matches[selected[0]]
            if product.releases:
                show_release_history(self, product, self.visible_releases(product))

    def save_interest(self):
        selected = self.listing.curselection()
        if not selected:
            return
        product = self.matches[selected[0]]
        reason = simpledialog.askstring(
            "마셔보고 싶다", f"{product.korean_name}\n관심을 가진 이유 (선택)", parent=self,
        )
        if reason is None:
            return
        try:
            _, created = self.notebook.save_interest(product, reason.strip())
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("관심 제품 저장 실패", str(error), parent=self)
            return
        self.status.set("관심 목록에 담았습니다." if created else "이미 관심 목록에 있는 제품입니다.")

    def start_recipe(self):
        selected = self.listing.curselection()
        if selected:
            product = self.matches[selected[0]]
            if self.design_product is None:
                RecipeDialog(self.master, self.notebook, product=product)
            else:
                self.design_product(product)
                self.destroy()


def show_interests(root, notebook, interests, start_tasting):
    window = tk.Toplevel(root)
    window.title("관심 목록")
    window.transient(root)

    def close():
        child = window.grab_current()
        if child is not None and child.winfo_toplevel().master is window:
            child.winfo_toplevel().lift()
            child.focus_set()
            return
        window.destroy()

    window.protocol("WM_DELETE_WINDOW", close)
    window.bind("<Escape>", lambda event: close())
    frame = ttk.Frame(window, padding=14)
    frame.pack(fill="both", expand=True)
    actions = ttk.Frame(frame)
    actions.pack(side="bottom", fill="x", pady=(10, 0))
    ttk.Button(actions, text="닫기", command=close).pack(side="right")
    if not interests:
        ttk.Label(frame, text="아직 관심 제품이 없습니다.\n첫 화면에서 원하는 술을 찾고 ‘관심 목록에 담아줘’라고 입력하세요.").pack()
        return

    window.geometry("660x490")
    window.minsize(460, 310)
    ttk.Label(frame, text="마셔보고 싶은 제품").pack(anchor="w")
    selector = ttk.Combobox(frame, state="readonly", values=[
        f"{item.korean_name} · {item.producer} · {item.country} · 기록 {item.id}" for item in interests
    ])
    selector.pack(fill="x", pady=(0, 8))
    panel = ttk.Frame(frame)
    panel.pack(fill="both", expand=True)
    view = tk.Text(panel, width=1, wrap="word", padx=8, pady=8, font=("맑은 고딕", 10))
    view.tag_configure("heading", font=("맑은 고딕", 11, "bold"))
    scrollbar = ttk.Scrollbar(panel, orient="vertical", command=view.yview)
    view.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    view.pack(fill="both", expand=True)

    def render(event=None):
        item = interests[selector.current()]
        view.configure(state="normal")
        view.delete("1.0", "end")
        view.insert("end", f"{item.korean_name} · {item.name}\n", "heading")
        view.insert("end", f"{item.producer} · {item.country} · {item.category}\n관심 목록에 담은 날   {item.added_on}")
        view.insert("end", f"\n출처   {item.source_url}\n\n관심을 가진 이유\n")
        view.insert("end", item.reason or "미기록")
        try:
            tastings = notebook.interest_tastings(item.id)
        except (ValueError, sqlite3.Error) as error:
            view.insert("end", f"\n\n연결한 시음 기록을 읽지 못했습니다. {error}")
        else:
            view.insert("end", f"\n\n연결한 시음 기록 {len(tastings)}건", "heading")
            for _, note in tastings:
                view.insert("end", f"\n\n{note.tasted_on} · {note.drink}\n", "heading")
                view.insert("end", f"판·배치·캐스크   {note.edition or '미확인'}\n")
                view.insert("end", f"마신 방식·그날의 상태   {note.conditions or '미기록'}\n{note.body}")
        view.configure(state="disabled")
        view.yview_moveto(0)

    def write_tasting():
        if start_tasting(interests[selector.current()]):
            window.destroy()

    def link_tasting():
        InterestTastingsDialog(window, notebook, interests[selector.current()], on_update=render)

    ttk.Button(actions, text="시음 기록 쓰기", command=write_tasting).pack(side="right", padx=(0, 6))
    ttk.Button(actions, text="기존 시음 연결", command=link_tasting).pack(side="right", padx=(0, 6))
    selector.current(0)
    selector.bind("<<ComboboxSelected>>", render)
    render()
    selector.focus_set()


class App:
    def __init__(self, root: tk.Tk, notebook: Notebook, *, demo=False):
        self.root = root
        self.notebook = notebook
        self.demo = demo
        self.open_id = None
        self.open_note = None
        self.visible = {}
        self.fields = {name: tk.StringVar(root) for name in (
            "tasted_on", "drink", "edition", "conditions"
        )}
        self.query = tk.StringVar(root)
        self.status = tk.StringVar(root)
        self.editor_title = tk.StringVar(root)
        self.request_text = tk.StringVar(root)
        self.request_window = None
        self.at_window = None
        self.assistant = SearchAssistant()

        root.title("dig_drink · 시연 모드" if demo else "dig_drink · 시음 기록")
        root.geometry("1020x680")
        root.minsize(740, 530)
        root.protocol("WM_DELETE_WINDOW", self.close)

        if demo:
            ttk.Label(root, text="시연 모드 · 가상 기록을 사용합니다. 창을 닫으면 이번 변경은 사라집니다.",
                      padding=(18, 4)).pack(fill="x")
        self.modes = ttk.Notebook(root)
        self.modes.pack(fill="both", expand=True)
        consumer = ttk.Frame(self.modes)
        self.modes.add(consumer, text="소비자 모드")
        self.producer = ProducerPanel(self.modes, notebook, self.open_recipes)
        self.modes.add(self.producer, text="생산자 모드")

        header = ttk.Frame(consumer, padding=(18, 14))
        header.pack(fill="x")
        ttk.Label(header, text="시음 기록", font=("맑은 고딕", 19, "bold")).pack(side="left")
        self.import_button = ttk.Button(header, text="Markdown 가져오기", command=self.import_file,
                                        state="disabled" if demo else "normal")
        self.import_button.pack(side="right")
        self.summary_button = ttk.Button(header, text="내 향미 경향", command=self.flavor_summary)
        self.summary_button.pack(side="right", padx=(0, 6))
        self.catalog_button = ttk.Button(header, text="국내외 술 탐색", command=self.open_catalog)
        self.catalog_button.pack(side="right", padx=(0, 6))
        self.interests_button = ttk.Button(header, text="관심 목록", command=self.open_interests)
        self.interests_button.pack(side="right", padx=(0, 6))
        self.recipes_button = ttk.Button(header, text="내 레시피", command=self.open_recipes)
        self.recipes_button.pack(side="right", padx=(0, 6))
        request = ttk.Frame(consumer, padding=(18, 0, 18, 10))
        request.pack(fill="x")
        bar = ttk.Frame(request)
        bar.pack(fill="x")
        ttk.Label(bar, text="어떤 술을 찾으세요?    예: 아직 안 마신 술 5만원 이하로 추천해줘").pack(side="left")
        if not demo:
            ttk.Button(bar, text="추천용 기록 파일", command=self.choose_journals).pack(side="right")
        ttk.Button(bar, text="FreeLLMAPI로 조건 정리",
                   command=lambda: self.assistant.open(root, self.request_text, self.request_entry)).pack(
                       side="right", padx=(0, 6))
        self.request_entry = ttk.Entry(request, textvariable=self.request_text)
        self.request_entry.pack(fill="x", pady=(3, 0))
        self.request_entry.bind("<Return>", self.ask_for_drink)
        self.request_entry.focus_set()

        panes = ttk.Panedwindow(consumer, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=18)
        library = ttk.Frame(panes, padding=(0, 0, 12, 0))
        editor = ttk.Frame(panes, padding=(12, 0, 0, 0))
        panes.add(library, weight=1)
        panes.add(editor, weight=2)
        library.columnconfigure(0, weight=1)
        library.rowconfigure(2, weight=1)
        editor.columnconfigure(0, weight=1)
        editor.rowconfigure(10, weight=1)

        ttk.Label(library, text="시음 기록 검색 · 메모, 배치, 향미 피드백 표현").grid(row=0, column=0, sticky="w")
        ttk.Entry(library, textvariable=self.query).grid(row=1, column=0, sticky="ew", pady=(4, 8))
        listing = ttk.Frame(library)
        listing.grid(row=2, column=0, sticky="nsew")
        self.tree = ttk.Treeview(listing, columns=("date",), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="술 이름")
        self.tree.heading("date", text="시음일")
        self.tree.column("#0", width=180, minwidth=110)
        self.tree.column("date", width=96, minwidth=96, stretch=False)
        list_scroll = ttk.Scrollbar(listing, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=list_scroll.set)
        list_scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self.open_selected)
        self.tree.bind("<Return>", self.open_selected)
        self.pager = NoteSearchPager(library, notebook, self.query, self.display_results)
        self.pager.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        self.count = self.pager.range
        self.open_button = ttk.Button(library, text="선택한 기록 열기", command=self.open_selected)
        self.open_button.grid(row=4, column=0, sticky="e", pady=(4, 0))
        self.retaste_button = ttk.Button(library, text="열린 술 재시음", command=self.retaste)
        self.retaste_button.grid(row=4, column=0, sticky="w", pady=(4, 0))

        ttk.Label(editor, textvariable=self.editor_title, font=("맑은 고딕", 14, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )
        self.design_note_button = ttk.Button(editor, text="저장한 시음으로 레시피", command=self.design_from_note)
        self.design_note_button.grid(row=0, column=0, columnspan=2, sticky="e", pady=(0, 6))
        labels = (
            ("drink", "술 이름"),
            ("tasted_on", "시음일 (YYYY-MM-DD 또는 YYYY-MM)"),
            ("edition", "판·배치·캐스크 표기 (선택)"),
            ("conditions", "마신 방식·그날의 상태 (선택)"),
        )
        for row, (name, label) in enumerate(labels, start=1):
            ttk.Label(editor, text=label).grid(row=2 * row - 1, column=0, columnspan=2, sticky="w")
            ttk.Entry(editor, textvariable=self.fields[name]).grid(
                row=2 * row, column=0, columnspan=2, sticky="ew", pady=(2, 5)
            )
        memo_header = ttk.Frame(editor)
        memo_header.grid(row=9, column=0, columnspan=2, sticky="ew")
        ttk.Label(memo_header, text="시음 메모").pack(side="left")
        ttk.Button(memo_header, text="시음 데이터 추출", command=self.preview_tastings).pack(side="right")
        ttk.Button(memo_header, text="취향 분석", command=self.open_insights).pack(side="right", padx=5)
        self.body = tk.Text(editor, height=6, wrap="word", undo=True, font=("맑은 고딕", 10))
        body_scroll = ttk.Scrollbar(editor, orient="vertical", command=self.body.yview)
        self.body.configure(yscrollcommand=body_scroll.set)
        self.body.grid(row=10, column=0, sticky="nsew", pady=(3, 0))
        body_scroll.grid(row=10, column=1, sticky="ns", pady=(3, 0))
        actions = ttk.Frame(editor)
        actions.grid(row=11, column=0, columnspan=2, sticky="e", pady=(10, 0))
        self.compare_button = ttk.Button(actions, text="같은 술 기록 비교", command=self.compare)
        self.compare_button.pack(side="left", padx=(0, 6))
        self.feedback_button = ttk.Button(actions, text="향미 피드백", command=self.feedback)
        self.feedback_button.pack(side="left", padx=(0, 6))
        self.review_button = ttk.Button(actions, text="공개 시음평 비교", command=self.compare_public)
        self.review_button.pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="새 기록", command=self.new_note).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="저장", command=self.save).pack(side="left")

        ttk.Label(consumer, textvariable=self.status, padding=(18, 8)).pack(fill="x")
        self.query.trace_add("write", self.pager.query_changed)
        self.refresh()
        self.load_note(None, Note(date.today().isoformat(), "", ""))

    def form_note(self) -> Note:
        return Note(**{name: field.get().strip() for name, field in self.fields.items()},
                    body=self.body.get("1.0", "end-1c").strip())

    def refresh(self, *, reset=False):
        self.pager.reload(reset=reset)

    def display_results(self, rows):
        self.visible = dict(rows)
        self.tree.delete(*self.tree.get_children())
        for note_id, note in self.visible.items():
            self.tree.insert("", "end", iid=str(note_id), text=note.drink, values=(note.tasted_on,))
        if self.open_id in self.visible:
            self.tree.selection_set(str(self.open_id))
            self.tree.see(str(self.open_id))
        self.open_button.configure(state="normal" if rows else "disabled")

    def load_note(self, note_id: int | None, note: Note):
        self.open_id, self.open_note = note_id, note
        self.edit_snapshot = self.notebook.edit_state(note_id) if note_id is not None else None
        self.pending_interest_id = None
        self.pending_product = None
        self.retaste_button.configure(state="disabled" if note_id is None else "normal")
        self.compare_button.configure(state="disabled" if note_id is None else "normal")
        self.feedback_button.configure(state="disabled" if note_id is None else "normal")
        self.review_button.configure(state="disabled" if note_id is None else "normal")
        self.design_note_button.configure(state="disabled" if note_id is None else "normal")
        self.editor_title.set("새 시음 기록" if note_id is None else "시음 기록 수정")
        for name, field in self.fields.items():
            field.set(getattr(note, name))
        self.body.delete("1.0", "end")
        self.body.insert("1.0", note.body)
        self.body.edit_reset()

    def can_leave(self) -> bool:
        return self.form_note() == self.open_note or messagebox.askyesno(
            "저장하지 않은 메모", "저장하지 않은 변경이 있습니다. 이 기록을 닫을까요?",
            parent=self.root,
        )

    def new_note(self):
        if self.can_leave():
            self.load_note(None, Note(date.today().isoformat(), "", ""))
            self.status.set("")

    def start_product_tasting(self, product, body=""):
        if not self.can_leave():
            return False
        self.modes.select(0)
        self.load_note(None, Note(date.today().isoformat(), product.korean_name or product.name, ""))
        self.pending_product = product
        self.body.insert("1.0", body)
        self.body.focus_set()
        self.status.set("실제 마신 판과 조건을 적어 주세요. 저장하면 관심 제품에 연결하고 추천을 갱신합니다.")
        return True

    def retaste(self):
        if self.open_id is None or not self.can_leave():
            return
        try:
            interest_id = self.notebook.tasting_interest_id(self.open_id)
        except (ValueError, sqlite3.Error) as error:
            self.status.set(f"이전 시음의 제품 연결을 확인하지 못했습니다. {error}")
            return
        self.load_note(None, Note(date.today().isoformat(), self.open_note.drink, ""))
        self.pending_interest_id = interest_id
        self.editor_title.set("재시음 기록")
        self.status.set("새 기록으로 저장합니다. 이번에 마신 출시판과 조건을 적어 주세요.")
        self.body.focus_set()

    def refresh_recommendations(self):
        window = self.request_window
        if window is not None and window.winfo_exists():
            window.refresh_discovery()

    def feedback_saved(self):
        self.refresh()
        self.refresh_recommendations()

    def open_selected(self, event=None):
        if event is not None and event.type == tk.EventType.ButtonPress:
            item = self.tree.identify_row(event.y)
        else:
            selection = self.tree.selection()
            item = selection[0] if selection else ""
        if item and int(item) in self.visible and self.can_leave():
            self.load_note(int(item), self.visible[int(item)])
            self.status.set("")

    def save(self):
        note = self.form_note()
        created = self.open_id is None
        product = self.pending_product
        try:
            if product is not None:
                note_id = self.notebook.save(note, product=product)
            elif self.open_id is not None:
                state = self.edit_snapshot
                if state[1] != self.open_note:
                    raise ValueError("기록이 변경되었습니다. 다시 열어 주세요.")
                target, keep = None, True
                if state[2] is not None and label_key(note.drink) != label_key(self.open_note.drink):
                    choices = [p for p in load_catalog() if label_key(note.drink) in
                               {label_key(n) for n in (p.korean_name, p.name, *p.aliases)}]
                    target = choices[0] if len(choices) == 1 else None
                    if not target or target.key != state[3]:
                        action = (f"‘{target.korean_name or target.name}’에 연결" if target else
                                  "제품을 하나로 확인할 수 없어 기존 연결 해제")
                        decision = messagebox.askyesnocancel("시음 제품 확인",
                            f"제품명 변경 시 어떻게 저장할까요?\n예 — {action}\n아니요 — 표기만 바꾸고 기존 제품 유지"
                            "\n취소 — 수정 화면으로 돌아가기", parent=self.root)
                        if decision is None:
                            return
                        keep = not decision
                note_id = self.notebook.revise_tasting(state, note, target=target, keep_link=keep)
            elif self.pending_interest_id is None:
                note_id = self.notebook.save(note, self.open_id)
            else:
                if note.drink != self.open_note.drink:
                    raise ValueError("연결한 술의 이름이 바뀌었습니다. 다른 술은 ‘새 기록’으로 작성해 주세요.")
                note_id = self.notebook.save(note, interest_id=self.pending_interest_id)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("저장 실패", str(error), parent=self.root)
            return
        self.load_note(note_id, note)
        self.status.set("시음 기록을 저장했습니다.")
        if level_opinion(note.body):
            self.status.set("시음을 저장했습니다. ‘취향 분석 → 해석 확인’에서 향미 자체와 강도에 대한 평가를 구분할 수 있습니다.")
        self.refresh(reset=created)
        self.refresh_recommendations()
        if product is not None and self.request_window is not None and self.request_window.winfo_exists():
            self.request_window.deiconify()

    def compare(self):
        if self.open_id is None:
            return
        try:
            others = self.notebook.other_tastings(self.open_id, self.open_note.drink)
        except (ValueError, sqlite3.Error) as error:
            self.status.set(f"비교할 기록을 읽지 못했습니다. {error}")
            return
        if not others:
            self.status.set("같은 술로 비교할 다른 시음 기록이 없습니다.")
            return
        self.status.set("저장된 시음 기록을 비교합니다.")
        show_comparison(self.root, self.notebook, self.open_id, self.open_note, others)

    def feedback(self):
        self.show_tasting_feedback(compare_public=False)

    def compare_public(self):
        self.show_tasting_feedback(compare_public=True)

    def show_tasting_feedback(self, *, compare_public):
        if self.open_id is None:
            return
        try:
            records, key = self.notebook.tasting_feedback(self.open_id)
        except (ValueError, sqlite3.Error) as error:
            self.status.set(f"향미 피드백을 읽지 못했습니다. {error}")
            return
        reference_product = None
        try:
            if key:
                reference_product = next((product for product in load_catalog() if product.key == key), None)
                if reference_product is None:
                    self.status.set("연결한 제품을 현재 제품 자료에서 찾지 못했습니다. 향미 피드백은 직접 작성할 수 있습니다.")
        except (OSError, ValueError) as error:
            self.status.set(f"연결된 생산자 자료를 읽지 못했습니다. {error}")
        if compare_public:
            show_public_comparison(self.root, self.open_note, [item for _, item in records], reference_product)
        else:
            FeedbackDialog(self.root, self.notebook, self.open_id, self.open_note, records, on_save=self.feedback_saved,
                           reference_product=reference_product)

    def flavor_summary(self):
        try:
            rows = self.notebook.flavor_summary()
        except sqlite3.Error as error:
            self.status.set(f"향미 경향을 읽지 못했습니다. {error}")
            return
        show_flavor_summary(self.root, rows)

    def choose_journals(self):
        try:
            journals = self.notebook.recommendation_files()
        except sqlite3.Error as error:
            self.status.set(f"연결한 파일 목록을 읽지 못했습니다. {error}")
            return
        window = tk.Toplevel(self.root)
        window.title("추천용 기록 파일")
        window.transient(self.root)
        window.grab_set()
        frame = ttk.Frame(window, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="추천할 때마다 아래 파일의 시음 기록을 읽습니다.").pack(anchor="w")
        listing = tk.Listbox(frame, width=72, height=8, selectmode="extended")
        listing.pack(fill="both", expand=True, pady=6)

        def refresh_files():
            listing.delete(0, "end")
            for number, path in enumerate(journals, 1):
                listing.insert("end", f"{number}번  {path}")

        refresh_files()

        def add():
            paths = filedialog.askopenfilenames(parent=window, title="시음 파일 추가",
                                                filetypes=[("시음 기록", "*.md *.txt")])
            try:
                additions = [Path(p) for p in paths if Path(p) not in journals]
                for path in additions:
                    if not read_journal(path):
                        raise ValueError(f"시음 기록을 읽을 수 없습니다 ({path.name}).")
            except (OSError, ValueError) as error:
                messagebox.showerror("파일을 읽지 못했습니다", str(error), parent=window)
                return
            journals.extend(additions)
            refresh_files()

        def unlink():
            for index in reversed(listing.curselection()):
                del journals[index]
            refresh_files()

        def save():
            try:
                self.notebook.set_recommendation_files(journals)
            except sqlite3.Error as error:
                messagebox.showerror("연결 목록을 저장하지 못했습니다", str(error), parent=window)
                return
            self.status.set(f"추천용 파일 {len(journals)}개를 연결했습니다.")
            self.refresh_recommendations()
            window.destroy()

        actions = ttk.Frame(frame)
        actions.pack(fill="x")
        ttk.Button(actions, text="파일 추가", command=add).pack(side="left")
        ttk.Button(actions, text="선택한 파일 연결 해제", command=unlink).pack(side="left")
        ttk.Button(actions, text="저장", command=save).pack(side="right")

    def preview_tastings(self, *, prefer_csv=False):
        note = self.form_note()
        draft = note if note != self.open_note and note.body else None
        skipped = []
        try:
            rows = PrivateTastingStore(self.notebook).lab_previews(
                load_catalog(), draft=draft, skipped_files=skipped)
        except (ValueError, OSError, sqlite3.Error):
            self.status.set("시음 기록이나 제품 자료를 읽을 수 없습니다.")
            return
        if not rows:
            self.status.set("읽을 수 있는 시음이 없습니다. 시음 메모를 적거나 추천용 기록 파일을 확인해 주세요.")
            return
        return LabDialog(self.root, rows, self.notebook.path.parent / "lab", current=self.open_id,
                         draft=draft is not None, demo=self.demo, skipped=len(skipped), prefer_csv=prefer_csv)

    def open_insights(self, page="취향"):
        try:
            return TasteDialog(self.root, self.notebook, load_catalog(), page, current=self.open_id,
                               on_change=self.refresh_recommendations)
        except (OSError, ValueError, sqlite3.Error):
            self.status.set("저장된 시음과 제품 자료를 확인해 주세요.")

    def ask_for_drink(self, event=None):
        text = self.request_text.get().strip()
        if not text:
            if self.request_window is not None and self.request_window.winfo_exists():
                self.request_window.submit_request("", source=self.request_text)
            return "break"
        if extraction_request(text):
            self.preview_tastings(prefer_csv="csv" in text.casefold())
            self.request_text.set("")
            return "break"
        insights = insight_request(text)
        if insights:
            self.open_insights(insights)
            self.request_text.set("")
            return "break"
        design_note = re.fullmatch(r"이\s*(?:시음\s*)?기록(?:으로|을\s*기준으로)\s*레시피(?:를)?"
                                   r"(?:\s*(?:만들어|구상해)\s*(?:줘요?|주세요)?)?\s*[,，]?\s*(.*)", text)
        if design_note:
            self.design_from_note(design_note[1].strip())
            self.request_text.set("")
            return "break"
        public_query = at_request(text)
        if public_query is not None:
            self.show_at_data(public_query)
            self.request_text.set("")
            return "break"
        if self.request_window is not None and self.request_window.winfo_exists():
            self.request_window.deiconify()
        else:
            try:
                products = self.notebook.catalog_with_prices(load_catalog())
            except (OSError, ValueError, sqlite3.Error) as error:
                self.status.set(f"제품 자료를 열지 못했습니다. {error}")
                return "break"
            self.request_window = CatalogDialog(self.root, products, (), self.notebook, initial_request="",
                                                design_product=self.design_from_product, open_at=self.show_at_data,
                                                start_tasting=self.start_product_tasting, assistant=self.assistant,
                                                preview_tastings=self.preview_tastings)
        self.request_window.submit_request(text, source=self.request_text)
        if self.request_window.state() != "withdrawn":
            self.request_window.lift()
            self.request_window.request_entry.focus_set()
        return "break"

    def show_at_data(self, query):
        if self.at_window is None or not self.at_window.winfo_exists():
            self.at_window = AtCatalogDialog(self.root)
        self.at_window.show_query(query)

    def open_catalog(self):
        try:
            products = self.notebook.catalog_with_prices(load_catalog())
        except (OSError, ValueError, sqlite3.Error) as error:
            self.status.set(f"제품 자료를 열지 못했습니다. {error}")
            return
        try:
            favorites = [row.descriptor for row in PrivateTastingStore(self.notebook).preferences(products)
                         if row.preference_counts.get("좋았음", 0) > 0]
        except sqlite3.Error:
            favorites = []
            self.status.set("저장한 향미를 읽지 못했습니다. 제품명이나 향미를 입력해 검색해 주세요.")
        CatalogDialog(self.root, products, favorites, self.notebook, design_product=self.design_from_product,
                      open_at=self.show_at_data)

    def design_from_product(self, product):
        self.modes.select(self.producer)
        self.producer.choices = None
        self.producer.reference.set(product.korean_name)
        self.producer.status.set("")
        self.producer.change_entry.focus_set()

    def design_from_note(self, goal=""):
        if self.open_id is None:
            self.status.set("참고할 시음 기록을 먼저 열어 주세요.")
            return
        self.modes.select(self.producer)
        self.producer.choices = None
        self.producer.reference.set(f"내 기록에서 기록 {self.open_id}번")
        self.producer.change.set(goal)
        self.producer.status.set(f"{self.open_note.tasted_on} · {self.open_note.drink} · "
                                 f"{self.open_note.edition or '출시판 미확인'}의 저장된 시음을 사용합니다.")
        self.producer.change_entry.focus_set()
        if goal:
            self.producer.propose()

    def open_interests(self):
        try:
            interests = self.notebook.interests()
        except sqlite3.Error as error:
            self.status.set(f"관심 목록을 읽지 못했습니다. {error}")
            return
        show_interests(self.root, self.notebook, interests, self.start_interest_tasting)

    def open_recipes(self):
        try:
            recipes = self.notebook.recipes()
        except sqlite3.Error as error:
            self.status.set(f"레시피 목록을 읽지 못했습니다. {error}")
            return
        RecipeDialog(self.root, self.notebook, recipes=recipes)

    def start_interest_tasting(self, interest):
        if not self.can_leave():
            return False
        self.load_note(None, Note(date.today().isoformat(), interest.korean_name, ""))
        self.pending_interest_id = interest.id
        self.editor_title.set(f"새 시음 기록 · 관심 제품 {interest.korean_name}")
        self.status.set("시음 메모를 저장하면 이 관심 제품에 연결됩니다.")
        self.body.focus_set()
        return True

    def import_file(self):
        if self.demo:
            self.status.set("개인 Markdown 가져오기는 일반 모드에서 사용할 수 있습니다.")
            return
        filename = filedialog.askopenfilename(
            parent=self.root,
            title="시음기록 Markdown 선택",
            filetypes=[("Markdown 파일", "*.md")],
        )
        if not filename:
            return
        try:
            added, skipped = self.notebook.import_markdown(Path(filename).read_text(encoding="utf-8-sig"))
        except (ValueError, OSError, sqlite3.Error) as error:
            messagebox.showerror("가져오기 실패", str(error), parent=self.root)
            return
        self.status.set(f"가져온 기록 {added}건 · 이미 가져온 기록 {skipped}건")
        self.refresh()
        self.refresh_recommendations()

    def close(self):
        dialog = self.root.grab_current()
        if dialog is not None and dialog.winfo_toplevel() != self.root:
            window = dialog.winfo_toplevel()
            window.lift()
            window.focus_set()
            return
        if self.can_leave():
            self.root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description="dig_drink 개인 시음 노트")
    parser.add_argument("--demo", action="store_true", help="임시 가상 기록으로 프로그램을 체험합니다.")
    args = parser.parse_args(argv)
    try:
        root = tk.Tk()
    except tk.TclError as error:
        print(f"화면을 열지 못했습니다. {error}", file=sys.stderr)
        return 1
    try:
        session = demo_notebook() if args.demo else nullcontext(Notebook(local_database()))
        with session as notebook:
            App(root, notebook, demo=args.demo)
            root.mainloop()
    except (OSError, ValueError, sqlite3.Error, tk.TclError) as error:
        title = "시연 모드 실행 실패" if args.demo else "시음 기록 열기 실패"
        try:
            messagebox.showerror(title, str(error), parent=root)
        except tk.TclError:
            print(f"{title}. {error}", file=sys.stderr)
        return 1
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass  # 창의 닫기 버튼에서 이미 종료한 경우
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
