import argparse
import re
import sqlite3
import sys
import tkinter as tk
import webbrowser
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from catalog import has_preference, load_catalog, match_preferences, matching_releases, search_products
from comparison_ui import show_comparison
from demo import demo_notebook
from drink_request import named_choices, recommend, selection_index
from flavor_conditions_ui import render_tasting_evidence, show_flavor_conditions
from note_search_ui import NoteSearchPager
from notebook import PERCEPTION, PREFERENCE, Note, Notebook, Observation, label_key, local_database
from recipe_tasting_ui import InterestTastingsDialog
from recipe_ui import RecipeDialog
from release_ui import show_release_history
from retailer_ui import show_retailers
from retailers import retailer_links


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
    def __init__(self, root, products, favorites, notebook, *, initial_request=None):
        super().__init__(root)
        self.title("국내외 술 탐색")
        self.transient(root)
        self.geometry("850x510")
        self.minsize(640, 400)
        self.bind("<Escape>", lambda event: self.destroy())
        self.products = products
        self.notebook = notebook
        self.conversational = initial_request is not None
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
            ttk.Label(frame, textvariable=self.reply, wraplength=600).pack(anchor="w", pady=(6, 0))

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
        self.releases_button = ttk.Button(product_actions, text="출시 이력", command=self.open_releases)
        self.releases_button.pack(side="right", padx=(0, 6))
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
            self.submit_request(initial_request)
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

    def submit_request(self, text):
        text = text.strip()
        self.request_text.set("")
        if not text:
            return
        command = re.sub(r"[\s.!?]+", "", text)
        if self.answer_ingredient_question(command):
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

        if command in ("왜추천했어", "왜추천했어요", "추천근거보여줘", "내시음근거보여줘"):
            if not self.listing.curselection():
                self.reply.set("근거를 볼 제품의 번호나 제품명을 먼저 알려 주세요.")
            elif self.preference_matches:
                self.open_evidence()
                self.reply.set("제품 향미와 연결된 내 시음 기록을 열었습니다.")
            else:
                self.render()
                self.reply.set("요청한 조건과 일치한 제품입니다. 아래에서 생산자 설명과 출처를 확인할 수 있습니다.")
            return

        prefix = re.match(r"^(?:그|이)\s*중(?:에서|에)?\s*", text)
        pool = self.matches if prefix else self.products
        query = text[prefix.end():] if prefix else text
        self.preference_matches = []
        if named:
            self.matches = [self.matches[i] for i in named]
            message = "이 이름으로 시작하는 제품이 여럿입니다. 번호로 골라 주세요."
        elif re.fullmatch(r"내(?:취향(?:에?맞는|대로|으로)|가좋아(?:할(?:만한)?|하는))(?:술|제품)?(?:을|를)?"
                          r"(?:(?:찾아|추천해|보여|골라)(?:줘요?|주세요)?)?", command):
            try:
                ranked = match_preferences(self.products, self.notebook.flavor_summary())
                self.preference_matches = [item for item in ranked if item.label == "좋았던 표현 일치"]
            except sqlite3.Error as error:
                message = f"시음 피드백을 읽지 못했습니다. {error}"
            else:
                message = ("내가 좋았다고 기록한 향미와 생산자 설명이 일치합니다." if self.preference_matches
                           else "좋았다고 기록한 향미만 일치하는 제품이 아직 없습니다.")
            self.matches = [item.product for item in self.preference_matches]
        else:
            result = recommend(pool, query)
            self.matches = list(result.products)
            message = result.message

        self.listing.delete(0, "end")
        for index, product in enumerate(self.matches, start=1):
            self.listing.insert("end", f"{index}. {product.korean_name} · {product.country} {product.category}")
        if len(self.matches) == 1:
            self.listing.selection_set(0)
        self.reply.set(f"“{text}”\n{message}")
        self.status.set(f"후보 {len(self.matches)}개")
        self.render()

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
                self.summaries = [row for row in self.notebook.flavor_summary() if has_preference(row)]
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

    def render(self, event=None):
        selected = self.listing.curselection()
        self.source.configure(state="normal" if selected else "disabled")
        self.interest_button.configure(state="normal" if selected else "disabled")
        self.recipe_button.configure(state="normal" if selected else "disabled")
        self.retailers_button.configure(state="normal" if selected else "disabled")
        self.releases_button.configure(state="normal" if selected and self.matches[selected[0]].releases else "disabled")
        self.evidence_button.configure(state="normal" if selected and self.preference_matches else "disabled")
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if selected:
            product = self.matches[selected[0]]
            self.detail.insert("end", product.name + "\n", "heading")
            self.detail.insert("end", f"{product.korean_name}\n{product.producer} · {product.country} · {product.category}\n\n")
            if product.releases:
                found = matching_releases(product, self.query.get())
                if len(found) < len(product.releases):
                    self.detail.insert("end", f"검색과 일치하는 출시 이력 {len(found)}건 (전체 {len(product.releases)}건)\n")
                    if found:
                        self.detail.insert("end", f"{found[0].label} · {found[0].event}\n")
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
            show_flavor_summary(self, row.matches, title=f"{row.product.korean_name} · 내 시음 근거")

    def open_source(self):
        selected = self.listing.curselection()
        if selected:
            try:
                opened = webbrowser.open_new_tab(self.matches[selected[0]].url)
            except (OSError, webbrowser.Error):
                opened = False
            if not opened:
                self.status.set("브라우저를 열지 못했습니다. 출처 URL을 복사해 주세요.")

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

    def open_releases(self):
        selected = self.listing.curselection()
        if selected:
            product = self.matches[selected[0]]
            if product.releases:
                show_release_history(self, product, matching_releases(product, self.query.get()))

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
            RecipeDialog(self.master, self.notebook, product=self.matches[selected[0]])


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

        root.title("dig_drink · 시연 모드" if demo else "dig_drink · 시음 기록")
        root.geometry("1020x680")
        root.minsize(740, 530)
        root.protocol("WM_DELETE_WINDOW", self.close)

        header = ttk.Frame(root, padding=(18, 14))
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
        if demo:
            ttk.Label(root, text="시연 모드 · 가상 기록을 사용합니다. 창을 닫으면 이번 변경은 사라집니다.",
                      padding=(18, 0, 18, 8)).pack(fill="x")

        request = ttk.Frame(root, padding=(18, 0, 18, 10))
        request.pack(fill="x")
        ttk.Label(request, text="어떤 술을 찾으세요?    ‘솔향 나는 미국 맥주 찾아줘’처럼 적고 Enter를 누르세요.").pack(anchor="w")
        self.request_entry = ttk.Entry(request, textvariable=self.request_text)
        self.request_entry.pack(fill="x", pady=(3, 0))
        self.request_entry.bind("<Return>", self.ask_for_drink)
        self.request_entry.focus_set()

        panes = ttk.Panedwindow(root, orient="horizontal")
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

        ttk.Label(editor, textvariable=self.editor_title, font=("맑은 고딕", 14, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
        )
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
        ttk.Label(editor, text="시음 메모").grid(row=9, column=0, sticky="w")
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
        ttk.Button(actions, text="새 기록", command=self.new_note).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="저장", command=self.save).pack(side="left")

        ttk.Label(root, textvariable=self.status, padding=(18, 8)).pack(fill="x")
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
        self.pending_interest_id = None
        self.compare_button.configure(state="disabled" if note_id is None else "normal")
        self.feedback_button.configure(state="disabled" if note_id is None else "normal")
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
        try:
            if self.pending_interest_id is None:
                note_id = self.notebook.save(note, self.open_id)
            else:
                note_id = self.notebook.save(note, interest_id=self.pending_interest_id)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("저장 실패", str(error), parent=self.root)
            return
        self.load_note(note_id, note)
        self.status.set("시음 기록을 저장했습니다.")
        self.refresh(reset=created)

    def compare(self):
        if self.open_id is None:
            return
        try:
            others = self.notebook.other_tastings(self.open_id, self.open_note.drink)
        except (ValueError, sqlite3.Error) as error:
            self.status.set(f"비교할 기록을 읽지 못했습니다. {error}")
            return
        if not others:
            self.status.set("같은 술 이름으로 저장한 다른 시음 기록이 없습니다.")
            return
        self.status.set("저장된 시음 기록을 비교합니다.")
        show_comparison(self.root, self.notebook, self.open_id, self.open_note, others)

    def feedback(self):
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
        FeedbackDialog(self.root, self.notebook, self.open_id, self.open_note, records, on_save=self.refresh,
                       reference_product=reference_product)

    def flavor_summary(self):
        try:
            rows = self.notebook.flavor_summary()
        except sqlite3.Error as error:
            self.status.set(f"향미 경향을 읽지 못했습니다. {error}")
            return
        show_flavor_summary(self.root, rows)

    def ask_for_drink(self, event=None):
        text = self.request_text.get().strip()
        if not text:
            return "break"
        if self.request_window is not None and self.request_window.winfo_exists():
            self.request_window.submit_request(text)
        else:
            try:
                products = load_catalog()
            except (OSError, ValueError) as error:
                self.status.set(f"제품 자료를 열지 못했습니다. {error}")
                return "break"
            self.request_window = CatalogDialog(self.root, products, (), self.notebook, initial_request=text)
        self.request_text.set("")
        self.request_window.lift()
        self.request_window.request_entry.focus_set()
        return "break"

    def open_catalog(self):
        try:
            products = load_catalog()
        except (OSError, ValueError) as error:
            self.status.set(f"제품 자료를 열지 못했습니다. {error}")
            return
        try:
            favorites = [row.descriptor for row in self.notebook.flavor_summary()
                         if row.preference_counts.get("좋았음", 0) > 0]
        except sqlite3.Error:
            favorites = []
            self.status.set("저장한 향미를 읽지 못했습니다. 제품명이나 향미를 입력해 검색해 주세요.")
        CatalogDialog(self.root, products, favorites, self.notebook)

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
