"""Read the user's copy of aT's traditional-drink CSV for offline exploration."""

import csv
import io
import re
import tkinter as tk
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, ttk

from notebook import label_key


DATASET_URL = "https://www.data.go.kr/data/15048755/fileData.do"
_STYLES = {"과실주", "리큐르", "약주", "증류주", "청주", "탁주(고도)", "탁주(저도)"}


def at_request(text):
    match = re.fullmatch(r"(?:aT\s*)?전통주\s*(?:공공\s*)?(?:자료|CSV|데이터)(?:에서|를|로)?\s*(.*?)\s*[.!?]*",
                         text.strip(), re.I)
    if match:
        return re.sub(r"\s*(?:찾아|검색해|보여|열어)\s*(?:줘요?|주세요)?$", "", match[1]).strip()
    return None


@dataclass(frozen=True)
class PublicDrink:
    row_number: int
    name: str
    brewery: str
    styles: tuple[str, ...]
    strengths: tuple[str, ...]
    volumes: tuple[str, ...]
    description: str
    unclassified: tuple[str, ...]


def _numbered(row, prefix, count):
    return tuple(value for i in range(1, count + 1) if (value := row.get(f"{prefix}{i}", "").strip()))


def read_at_csv(path):
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp949")
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    required = {"제품명", "양조장", "성분1", "알콜도수1", "용량1"}
    columns = reader.fieldnames or []
    if not required.issubset(columns) or len(columns) != len(set(columns)):
        raise ValueError("제품명·양조장·성분1·알콜도수1·용량1 열이 있는 aT 전통주정보 CSV를 선택해 주세요.")
    records = []
    for number, row in enumerate(reader, 1):
        if None in row or None in row.values():
            raise ValueError(f"자료 순번 {number}의 열 수가 머리글과 다릅니다.")
        labels = _numbered(row, "성분", 2)
        records.append(PublicDrink(number, row["제품명"].strip(), row["양조장"].strip(),
                                   tuple(value for value in labels if value in _STYLES),
                                   _numbered(row, "알콜도수", 3), _numbered(row, "용량", 3),
                                   row.get("제품소개", "").strip(), tuple(value for value in labels if value not in _STYLES)))
    return records


def search_at(records, query):
    terms = label_key(query).split()
    if not terms:
        return records
    def matching(words):
        matches = []
        for row in records:
            fields = [label_key(value).replace(" ", "") for value in (row.name, row.brewery, *row.styles)]
            if all(any(term in field for field in fields) for term in words):
                matches.append(row)
        return matches

    matches = matching(terms)
    if not matches and terms[-1].endswith(("을", "를")) and len(terms[-1]) > 1:
        return matching([*terms[:-1], terms[-1][:-1]])
    return matches


class AtCatalogDialog(tk.Toplevel):
    def __init__(self, root):
        super().__init__(root)
        self.title("aT 전통주 공공자료")
        self.geometry("830x515")
        self.transient(root)
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        self.bind("<Escape>", lambda event: self.withdraw())
        self.records = []
        self.path = None
        self.query = tk.StringVar(self)
        self.status = tk.StringVar(self)
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        actions = ttk.Frame(frame)
        actions.pack(fill="x")
        ttk.Label(actions, text="제품명·양조장·주종").pack(side="left")
        self.entry = ttk.Entry(actions, textvariable=self.query)
        self.entry.pack(side="left", fill="x", expand=True, padx=7)
        self.entry.bind("<Return>", lambda event: self.refresh())
        ttk.Button(actions, text="검색", command=self.refresh).pack(side="left")
        ttk.Button(actions, text="CSV 선택", command=self.select_file).pack(side="left", padx=5)
        ttk.Button(actions, text="공공데이터포털 열기", command=self.open_portal).pack(side="left")
        ttk.Label(frame, textvariable=self.status, wraplength=760).pack(anchor="w", pady=(7, 3))
        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True)
        columns = ("순번", "제품명", "양조장", "주종 표기", "도수 표기", "용량 표기")
        self.tree = ttk.Treeview(table, columns=columns, show="headings", selectmode="browse")
        for column, width in zip(columns, (45, 165, 160, 100, 90, 105)):
            self.tree.heading(column, text=column)
            self.tree.column(column, width=width, minwidth=38)
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.describe)
        detail_panel = ttk.Frame(frame)
        detail_panel.pack(fill="x", pady=(6, 0))
        self.detail = tk.Text(detail_panel, height=4, wrap="word", state="disabled")
        detail_scroll = ttk.Scrollbar(detail_panel, orient="vertical", command=self.detail.yview)
        detail_scroll.pack(side="right", fill="y")
        self.detail.configure(yscrollcommand=detail_scroll.set)
        self.detail.pack(side="left", fill="x", expand=True)

    def show_query(self, text):
        self.query.set(text)
        self.refresh()
        self.deiconify()
        self.lift()
        self.entry.focus_set()

    def open_portal(self):
        try:
            opened = webbrowser.open_new_tab(DATASET_URL)
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            self.status.set(f"브라우저에서 공공데이터포털 주소를 열어 주세요. {DATASET_URL}")

    def select_file(self):
        path = filedialog.askopenfilename(parent=self, title="aT 전통주정보 파일 선택", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            records = read_at_csv(path)
        except (OSError, ValueError, csv.Error) as error:
            self.status.set(f"CSV를 읽지 못했습니다. {error}")
            return
        self.records, self.path = records, Path(path)
        self.refresh()

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self.describe()
        if self.path is None:
            self.status.set("공공데이터포털에서 전통주정보 CSV를 내려받고 ‘CSV 선택’으로 여세요.")
            return
        matches = search_at(self.records, self.query.get())
        for row in matches:
            columns = (row.row_number, row.name, row.brewery, " / ".join(row.styles),
                       " / ".join(row.strengths), " / ".join(row.volumes))
            self.tree.insert("", "end", iid=str(row.row_number), values=[v or "미기록" for v in columns])
        self.status.set(f"{self.path.name} · 전체 {len(self.records):,}행 중 {len(matches):,}행")

    def describe(self, event=None):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        selected = self.tree.selection()
        if selected:
            row = self.records[int(selected[0]) - 1]
            self.detail.insert("end", f"원본 자료 {row.row_number}번째 항목 · {row.description or '제품소개 미기록'}")
            if len(row.strengths) > 1 or len(row.volumes) > 1:
                self.detail.insert("end", "\n도수와 용량이 어떤 병에 해당하는지는 병 라벨이나 생산자 자료에서 확인하세요.")
            if row.unclassified:
                self.detail.insert("end", "\n성분 열의 미분류 표기   " + " / ".join(row.unclassified))
        self.detail.configure(state="disabled")
