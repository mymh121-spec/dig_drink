"""Local preview and explicit save of selected sensory measurements."""

import re
import tkinter as tk
from tkinter import messagebox, ttk

from lab_data import csv_rows, lab_csv, lab_json, save_samples
from product_data import FIELDS, REVIEW


def extraction_request(text):
    return bool(re.fullmatch(r"(?:내\s*)?(?:시음|향미|랩|lab)\s*(?:기록|데이터|정보)?(?:을|를)?\s*"
                             r"(?:(?:추출|분석|내보내기)|csv(?:\s*파일)?(?:로)?\s*"
                             r"(?:추출|변환|저장|내보내기|내보내|만들어))"
                             r"\s*(?:해\s*)?(?:줘요?|주세요)?[.!?]?", text, re.I))


def _review_count(sample):
    return (sum(f.status in REVIEW for f in sample.facts)
            + sum(o.quality in REVIEW for o in sample.observations))


def _viewer(tabs, label):
    panel = ttk.Frame(tabs)
    tabs.add(panel, text=label)
    view = tk.Text(panel, wrap="none", height=7, width=60, font=("맑은 고딕", 10))
    vertical = ttk.Scrollbar(panel, command=view.yview)
    horizontal = ttk.Scrollbar(panel, orient="horizontal", command=view.xview)
    view.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
    vertical.pack(side="right", fill="y")
    horizontal.pack(side="bottom", fill="x")
    view.pack(fill="both", expand=True)
    return view


def _show(view, data):
    view.configure(state="normal")
    view.delete("1.0", "end")
    view.insert("1.0", data)
    view.configure(state="disabled")


def _table(parent, columns, height, *, multiple=False):
    panel = ttk.Frame(parent)
    panel.pack(fill="both", expand=True)
    table = ttk.Treeview(panel, show="headings", columns=[c[0] for c in columns], height=height,
                         selectmode="extended" if multiple else "none")
    for name, width in columns:
        table.heading(name, text=name)
        table.column(name, width=width, minwidth=40, anchor="center")
    scroll = ttk.Scrollbar(panel, command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    return table


class LabDialog(tk.Toplevel):
    def __init__(self, parent, previews, directory, *, current=None, demo=False, draft=False, skipped=0,
                 prefer_csv=False):
        super().__init__(parent)
        self.title("시음 데이터 추출 · dig_drink_lab")
        self.geometry("1030x690")
        self.minsize(860, 570)
        self.transient(parent)
        self.previews, self.directory = previews, directory
        self.demo, self.draft = demo, draft
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        title = "작성 중인 메모  ·  저장된 평가와 합치지 않습니다." if draft else (
            "저장한 시음과 연결 파일  ·  Ctrl 또는 Shift로 여러 기록을 선택하세요.")
        if skipped:
            title += f"  읽지 못한 파일 {skipped}개 제외"
        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=(0, 6))
        ttk.Label(controls, text=title).pack(side="left")
        ttk.Button(controls, text="추출된 기록 모두 선택", command=self.select_all).pack(side="right")
        ttk.Button(controls, text="검토할 기록 선택", command=self.select_review).pack(side="right", padx=6)
        self.listing = _table(frame, (("시음일", 120), ("술 이름 · 이 창에서만 표시", 285),
                                      ("판·배치·캐스크", 190), ("주종", 92), ("향미", 62),
                                      ("제품 정보", 76), ("검토", 58)), 6, multiple=True)
        focus = None
        for i, preview in enumerate(previews):
            label, sample = preview.label, preview.sample
            category = next((fact for fact in sample.facts if fact.field == "category"), None)
            label_type = (category.display if category.status not in REVIEW else "검토 필요") if category else sample.category
            self.listing.insert("", "end", iid=str(i), values=(
                label.tasted_on or "—", label.drink or "작성 중", label.edition or "—",
                label_type or "미확인", len(sample.observations), len(sample.facts), _review_count(sample)))
            if current is not None and current == preview.note_id:
                focus = str(i)
        self.summary = tk.StringVar(self)
        ttk.Label(frame, textvariable=self.summary).pack(anchor="w", pady=(12, 4))
        tabs = self.tabs = ttk.Notebook(frame)
        tabs.pack(fill="both", expand=True)
        detail = ttk.Frame(tabs)
        tabs.add(detail, text="향미")
        self.results = _table(detail, (("시료", 46), ("배치", 46), ("단계", 64), ("항목", 93),
                                       ("감지", 92), ("선호", 105), ("강도", 78), ("무게", 72),
                                       ("지속", 89), ("근거", 121), ("판정", 82)), 7)
        facts = ttk.Frame(tabs)
        tabs.add(facts, text="제품·제조 정보")
        self.products = _table(facts, (("시료", 55), ("항목", 140), ("추출 후보", 330), ("출처", 180),
                                       ("판정", 98), ("CSV 반영", 90)), 7)
        for table in (self.products, self.results):
            table.tag_configure("review", foreground="#973b07", background="#fff2df")
        self.sources = _viewer(tabs, "공개 자료 출처")
        self.csv_text = _viewer(tabs, "저장할 CSV")
        self.json_text = _viewer(tabs, "저장할 JSON")
        if prefer_csv:
            tabs.select(self.csv_text.master)
        ttk.Label(frame, text="주황색은 검토 대상입니다. CSV에서 검토 대상인 제품 값은 비워 둡니다. JSON은 향미가 있는 시음만 담습니다.\n"
                  "화면 번호는 CSV 기준입니다. 파일마다 번호를 새로 매깁니다. 메모 원문, 이름, 날짜, 경로는 저장하지 않습니다.").pack(
                      anchor="w", pady=(8, 6))
        footer = ttk.Frame(frame)
        footer.pack(fill="x")
        self.csv_button = ttk.Button(footer, text="분석용 CSV 저장", command=lambda: self.save(as_csv=True))
        self.csv_button.pack(side="right")
        self.save_button = ttk.Button(footer, text="시음 JSON 저장", command=self.save)
        self.save_button.pack(side="right")
        ttk.Button(footer, text="닫기", command=self.destroy).pack(side="right", padx=6)
        hint = "시연용 파일은 앱을 닫을 때 삭제됩니다." if demo else "이 PC의 시음 노트 폴더에만 저장됩니다."
        ttk.Label(footer, text=hint).pack(side="left")
        self.listing.bind("<<TreeviewSelect>>", self.render)
        if focus is not None or draft:
            self.listing.selection_set(focus or "0")
            self.listing.see(focus or "0")
        self.render()

    def select_all(self):
        self.listing.selection_set([str(i) for i, r in enumerate(self.previews)
                                    if r.sample.observations or r.sample.facts])

    def select_review(self):
        self.listing.selection_set([str(i) for i, r in enumerate(self.previews) if _review_count(r.sample)])

    def _selected(self, as_csv=False):
        return [self.previews[int(i)].sample for i in self.listing.selection()
                if self.previews[int(i)].sample.observations or (as_csv and self.previews[int(i)].sample.facts)]

    def render(self, event=None):
        selected = [self.previews[int(i)] for i in self.listing.selection()]
        selected = [r for r in selected if r.sample.facts or r.sample.observations]
        samples = [r.sample for r in selected]
        sensory = [s for s in samples if s.observations]
        empty = len(self.listing.selection()) - len(samples)
        self.results.delete(*self.results.get_children())
        self.products.delete(*self.products.get_children())
        _show(self.json_text, lab_json(sensory, demo=self.demo, draft=self.draft) if sensory else "")
        _show(self.csv_text, lab_csv(samples, demo=self.demo, draft=self.draft).replace("\r\n", "\n") if samples else "")
        _show(self.sources, "\n\n".join(f"시료 {n} · {source} · {day} 확인\n{url}"
              for n, row in enumerate(selected, 1) for source, day, url in row.references)
              or "선택한 시음에 연결된 공개 자료가 없습니다.")
        self.save_button.configure(state="normal" if sensory else "disabled")
        self.csv_button.configure(state="normal" if samples else "disabled")
        if not samples:
            self.summary.set("인식한 향미나 제품 정보가 없습니다. 향미 피드백에서 직접 평가할 수 있습니다." if empty else
                             "위 목록에서 확인할 시음을 고르세요.")
            return
        for number, sample in enumerate(samples, 1):
            for fact in sample.facts:
                check = fact.status in REVIEW
                self.products.insert("", "end", values=(number, FIELDS[fact.field], fact.display or "—",
                    " · ".join(fact.sources), fact.status, "빈칸" if check else "포함"), tags=("review",) if check else ())
        for item in csv_rows(samples):
            if item["row_type"] == "observation":
                preference = item["preference"]
                if item["preference_5"] is not None:
                    label = "" if preference == "미평가" else preference + " "
                    preference = f"{label}{item['preference_5']}/5"
                strength = item["intensity"] or ""
                if item["intensity_5"] is not None:
                    strength += f" {item['intensity_5']}/5"
                duration = item["duration"] or ""
                if item["duration_seconds"] is not None:
                    duration += f" {item['duration_seconds']}초"
                self.results.insert("", "end", values=(
                    item["sample"], item["batch_group"] or "—", item["stage"], item["term"],
                    item["perceived"], preference, strength.strip() or "—", item["weight"] or "—",
                    duration.strip() or "—", item["source"], item["quality"]),
                    tags=("review",) if item["quality"] in REVIEW else ())
        count = sum(len(sample.observations) for sample in samples)
        reviews = sum(_review_count(s) for s in samples)
        self.summary.set(f"CSV {len(samples)}건 · JSON {len(sensory)}건 · 향미 {count}개 · "
                         f"제품 정보 {sum(len(s.facts) for s in samples)}개 · 검토 {reviews}개" +
                         (f" · 추출 항목이 없는 {empty}건 제외" if empty else ""))

    def save(self, *, as_csv=False):
        try:
            path = save_samples(self.directory, self._selected(as_csv), demo=self.demo, draft=self.draft, as_csv=as_csv)
        except (ValueError, OSError):
            messagebox.showerror("저장 실패", "시음 선택과 이 PC의 저장 폴더를 확인해 주세요.", parent=self)
            return
        messagebox.showinfo("시음 데이터 저장", f"선택한 추출값을 이 PC에 저장했습니다.\n{path}", parent=self)
