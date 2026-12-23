import re
import sqlite3
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from urllib.parse import urlsplit

from catalog import load_catalog
from notebook import RecipeDraft
from producer import TastingChoices, recipe_sketch, resolve_brief
from recipe_tasting_ui import RecipeTastingsDialog


class ProducerPanel(ttk.Frame):
    def __init__(self, parent, notebook, open_recipes):
        super().__init__(parent, padding=18)
        self.notebook = notebook
        self.reference = tk.StringVar(self)
        self.change = tk.StringVar(self)
        self.status = tk.StringVar(self)
        self.choices = None
        self.selected_tasting = None
        self.search_notice = ""
        ttk.Label(self, text="기준 술에서 내 레시피 만들기", font=("맑은 고딕", 16, "bold")).pack(anchor="w")
        ttk.Label(self, text="기준 술 이름이나 구상 문장 · 내 시음을 쓰려면 ‘내 기록에서 술 이름처럼 …’").pack(anchor="w", pady=(14, 2))
        self.picker = ttk.Combobox(self, textvariable=self.reference)
        self.picker.pack(fill="x")
        self.picker.bind("<Return>", self.propose)
        ttk.Label(self, text="예: 시에라 네바다 페일 에일처럼 5L 배치로 감귤 향은 더하고 쓴맛은 줄이고 싶어").pack(anchor="w", pady=(3, 10))
        ttk.Label(self, text="원하는 변화 (위에 술 이름만 적었다면 입력)").pack(anchor="w")
        self.change_entry = ttk.Entry(self, textvariable=self.change)
        self.change_entry.pack(fill="x", pady=(2, 10))
        self.change_entry.bind("<Return>", self.propose)
        actions = ttk.Frame(self)
        actions.pack(fill="x")
        ttk.Button(actions, text="시험 레시피 구상", command=self.propose).pack(side="left")
        ttk.Button(actions, text="직접 작성", command=self.write_draft).pack(side="left", padx=(6, 0))
        ttk.Button(actions, text="저장한 레시피와 시음 결과", command=open_recipes).pack(side="left", padx=6)
        ttk.Label(self, textvariable=self.status, wraplength=620).pack(anchor="w", pady=8)
        self.refresh_catalog()

    def refresh_catalog(self):
        try:
            self.products = load_catalog()
        except (OSError, ValueError) as error:
            self.products = []
            self.status.set(f"기준 술 자료를 읽지 못했습니다. {error}")
        self.picker.configure(values=[p.korean_name for p in self.products])

    def propose(self, event=None):
        self.open_draft(manual=False)
        return "break"

    def write_draft(self):
        self.open_draft(manual=True)

    def open_draft(self, *, manual):
        if not self.products:
            self.refresh_catalog()
        text, goal = self.reference.get().strip(), self.change.get().strip()
        if self.choices and text in ("다음", "이전"):
            self.choices.move(1 if text == "다음" else -1)
            self.status.set(self.choices_message(self.choices))
            self.picker.selection_range(0, "end")
            return
        number = re.fullmatch(r"(\d{1,10})\s*번(?:\s*기록)?", text)
        if number and self.choices:
            index = int(number[1]) - 1
            if index not in self.choices.visible:
                self.status.set(self.choices_message(self.choices))
                self.picker.selection_range(0, "end")
                return
            chosen = self.choices.records[index]
            self.selected_tasting = chosen
            text = "내 기록에서 " + " ".join(filter(None, (chosen.note.drink, chosen.note.tasted_on, chosen.note.edition)))
            self.selected_label = text
            if goal == self.choice_field:
                goal = self.choices.goal
            self.reference.set(text)
            self.change.set(goal)
            manual = manual or self.choice_manual
        self.choices = None
        skipped = []
        try:
            if self.selected_tasting is not None and text == self.selected_label:
                product = self.selected_tasting
            else:
                self.selected_tasting = None
                self.search_notice = ""
                try:
                    product, goal = resolve_brief(self.products, text, goal, require_goal=not manual,
                                                  notebook=self.notebook, skipped_files=skipped)
                finally:
                    if skipped:
                        numbers = ", ".join(f"{i}번" for i in skipped[:3]) + (" 외" if len(skipped) > 3 else "")
                        self.search_notice = f"읽지 못한 기록 파일 {len(skipped)}개 · 추천용 기록 파일 목록의 {numbers}"
            draft = RecipeDraft("", goal) if manual else recipe_sketch(product, goal)
        except TastingChoices as choices:
            self.choices, self.choice_field, self.choice_manual = choices, self.change.get().strip(), manual
            self.status.set(self.choices_message(choices))
            self.picker.focus_set()
            self.picker.selection_range(0, "end")
            return
        except (ValueError, OSError, sqlite3.Error) as error:
            self.status.set(self.choices_message(error))
            return
        self.status.set(self.search_notice)
        editor = RecipeDialog(self.winfo_toplevel(), self.notebook, product=product, draft=draft)
        if self.search_notice:
            editor.status.set(self.search_notice)

    def choices_message(self, error):
        return "\n".join(filter(None, (self.search_notice, str(error))))


class RecipeDialog(tk.Toplevel):
    def __init__(self, root, notebook, *, product=None, recipes=(), draft=None):
        super().__init__(root)
        self.title("레시피 구상" if product else "내 레시피")
        self.transient(root)
        self.notebook = notebook
        self.product = product
        self.recipes = list(recipes)
        self.versions = []
        self.recipe_index = self.version_index = -1
        self.saved = RecipeDraft("")
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        if not product and not recipes:
            ttk.Label(frame, text="저장한 레시피가 없습니다. 생산자 모드에서 기준 술과 원하는 변화를 입력해 보세요.").pack()
            ttk.Button(frame, text="닫기", command=self.destroy).pack(anchor="e", pady=(8, 0))
            return

        self.geometry("710x590")
        self.minsize(520, 470)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda event: self.close())
        selectors = ttk.Frame(frame)
        selectors.pack(fill="x")
        selectors.columnconfigure(0, weight=1)
        self.recipe_box = ttk.Combobox(selectors, state="readonly")
        self.version_box = ttk.Combobox(selectors, state="readonly", width=15)
        self.recipe_box.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.version_box.grid(row=0, column=1)
        self.recipe_box.bind("<<ComboboxSelected>>", self.select_recipe)
        self.version_box.bind("<<ComboboxSelected>>", self.select_version)
        self.reload_button = ttk.Button(selectors, text="최신본 다시 읽기", command=self.reload)
        self.reload_button.grid(row=0, column=2, padx=(6, 0))

        reference = ttk.LabelFrame(frame, text="기준으로 삼은 자료", padding=6)
        reference.pack(fill="x", pady=(8, 0))
        self.source = self.text_area(reference, height=4)
        mine = ttk.LabelFrame(frame, text="내 레시피", padding=8)
        mine.pack(fill="both", expand=True, pady=(8, 0))
        self.title_var = tk.StringVar(self)
        self.goal_var = tk.StringVar(self)
        self.entries = []
        for label, field in (("제목", self.title_var), ("목표 향미", self.goal_var)):
            ttk.Label(mine, text=label).pack(anchor="w")
            entry = ttk.Entry(mine, textvariable=field)
            entry.pack(fill="x", pady=(0, 4))
            self.entries.append(entry)
        ttk.Label(mine, text="사용할 재료, 해 볼 방법과 변경점").pack(anchor="w")
        plan_area = ttk.Frame(mine)
        plan_area.pack(fill="both", expand=True)
        self.plan = self.text_area(plan_area, height=6)

        self.status = tk.StringVar(self)
        ttk.Label(frame, textvariable=self.status, wraplength=470).pack(anchor="w", pady=(6, 0))
        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=(3, 0))
        ttk.Button(actions, text="닫기", command=self.close).pack(side="right")
        self.save_button = ttk.Button(actions, text="버전 저장", command=self.save)
        self.save_button.pack(side="right", padx=(0, 6))
        self.source_button = ttk.Button(actions, text="생산자 원문 열기", command=self.open_source)
        self.source_button.pack(side="right", padx=(0, 6))
        self.tastings_button = ttk.Button(actions, text="시음 결과", command=self.open_tastings, state="disabled")
        self.tastings_button.pack(side="right", padx=(0, 6))
        if product:
            self.recipe_box.set("새 레시피")
            self.version_box.set("작성 중")
            for control in (self.recipe_box, self.version_box, self.reload_button):
                control.configure(state="disabled")
            source = product.recipe_source
            self.set_source(source.name, source.kind, source.summary, source.url)
            if draft is not None:
                self.title_var.set(draft.title)
                self.goal_var.set(draft.goal)
                self.plan.insert("1.0", draft.plan)
                if draft.plan:
                    self.status.set("시험안을 수정한 뒤 버전으로 저장할 수 있습니다.")
        elif not self.load_recipe(0):
            self.destroy()
            return
        self.grab_set()
        self.entries[0].focus_set()

    @staticmethod
    def text_area(parent, height):
        text = tk.Text(parent, height=height, width=1, wrap="word", font=("맑은 고딕", 10))
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=text.yview)
        scrollbar.pack(side="right", fill="y")
        text.configure(yscrollcommand=scrollbar.set)
        text.pack(fill="both", expand=True)
        return text

    def set_source(self, name, kind, summary, url):
        self.source.configure(state="normal")
        self.source.delete("1.0", "end")
        self.source.insert("1.0", "\n".join(filter(None, (f"{name} · {kind}", summary, url))))
        self.source.configure(state="disabled")
        try:
            parts = urlsplit(url)
            valid = parts.scheme in ("http", "https") and parts.hostname and not parts.username and not parts.password
        except ValueError:
            valid = False
        self.source_url = url if valid and not any(c.isspace() or ord(c) < 32 for c in url) else ""
        self.source_button.configure(state="normal" if self.source_url else "disabled")

    def open_source(self):
        if not self.source_url:
            return
        try:
            opened = webbrowser.open_new_tab(self.source_url)
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            self.status.set("브라우저를 열지 못했습니다. 출처 URL을 복사해 주세요.")

    def open_tastings(self):
        if self.version_index >= 0:
            RecipeTastingsDialog(self, self.notebook, self.versions[self.version_index])

    def form_draft(self):
        return RecipeDraft(self.title_var.get().strip(), self.goal_var.get().strip(),
                           self.plan.get("1.0", "end-1c").strip())

    def can_leave(self):
        return self.form_draft() == self.saved or messagebox.askyesno(
            "저장하지 않은 레시피", "작성한 변경을 저장하지 않고 계속할까요?",
            parent=self, default=messagebox.NO,
        )

    def restore_selection(self):
        if self.recipe_index >= 0:
            self.recipe_box.current(self.recipe_index)
            self.version_box.current(self.version_index)

    def load_recipe(self, index):
        try:
            versions = self.notebook.recipe_versions(self.recipes[index].recipe_id)
            if not versions:
                raise ValueError("저장된 버전을 찾을 수 없습니다.")
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("레시피 열기 실패", str(error), parent=self)
            self.restore_selection()
            return False
        if not self.can_leave():
            self.restore_selection()
            return False
        self.recipe_index = index
        self.versions = versions
        self.render_choices()
        return True

    def render_choices(self):
        self.recipes[self.recipe_index] = self.versions[0]
        self.recipe_box.configure(state="readonly", values=[
            f"{r.draft.title} · {r.product_name} · 레시피 {r.recipe_id}" for r in self.recipes
        ])
        self.version_box.configure(state="readonly", values=[
            f"버전 {v.version}" + (" (최신)" if i == 0 else " (이전)") for i, v in enumerate(self.versions)
        ])
        self.reload_button.configure(state="normal")
        self.display(0)

    def display(self, index):
        self.version_index = index
        version = self.versions[index]
        self.restore_selection()
        self.set_source(version.product_name, version.source_kind, version.source_summary, version.source_url)
        self.saved = version.draft
        self.title_var.set(self.saved.title)
        self.goal_var.set(self.saved.goal)
        self.plan.configure(state="normal")
        self.plan.delete("1.0", "end")
        self.plan.insert("1.0", self.saved.plan)
        self.plan.configure(state="normal" if index == 0 else "disabled")
        for entry in self.entries:
            entry.configure(state="normal" if index == 0 else "readonly")
        self.save_button.configure(state="normal" if index == 0 else "disabled")
        self.tastings_button.configure(state="normal")
        self.status.set("" if index == 0 else "이전 버전을 읽고 있습니다.")

    def select_recipe(self, event):
        index = self.recipe_box.current()
        if index >= 0 and index != self.recipe_index:
            self.load_recipe(index)

    def select_version(self, event):
        index = self.version_box.current()
        if index >= 0 and index != self.version_index:
            if self.can_leave():
                self.display(index)
            else:
                self.restore_selection()

    def reload(self):
        if self.recipe_index >= 0:
            self.load_recipe(self.recipe_index)

    def save(self):
        if self.version_index > 0:
            return
        try:
            draft = self.form_draft()
            if self.product is not None:
                version = self.notebook.create_recipe(self.product, draft)
            else:
                previous = self.versions[0]
                version = self.notebook.revise_recipe(previous.recipe_id, previous.version, draft)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("레시피 저장 실패", str(error), parent=self)
            return
        if self.product is not None:
            self.product = None
            self.recipe_index = 0
            self.recipes = [version]
        changed = not self.versions or version.version != self.versions[0].version
        if changed:
            self.versions.insert(0, version)
        self.render_choices()
        self.status.set(f"버전 {version.version}을 저장했습니다." if changed else "이미 저장한 내용입니다.")

    def close(self):
        child = self.grab_current()
        if isinstance(child, RecipeTastingsDialog) and child.master is self:
            child.lift()
            child.focus_set()
            return
        if self.can_leave():
            self.destroy()
