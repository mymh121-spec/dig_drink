"""Local taste timeline, attribution review and first-tasting validation."""
import re
import sqlite3
import tkinter as tk
from tkinter import ttk

from discovery import PrivateTastingStore
from taste_insights import percent, trend_detail, validation_text
from taste_reading import BOTTLE


def insight_request(text):
    command = re.sub(r"[\s.!?]+", "", text)
    if re.fullmatch(r"(?:내)?추천(?:의)?(?:정확도|성적|검증|결과검증)(?:를|을)?(?:보여줘|알려줘|확인해줘|검증해줘|해줘)?", command):
        return "검증"
    if re.fullmatch(r"(?:내|이)?(?:시음|메모|향미|기록|시음기록)?(?:해석|강도|평가자|화자)(?:을|를)?(?:확인|정정|분리)?(?:보여줘|해줘|확인해줘)?", command):
        return "해석"
    if re.fullmatch(r"(?:내|나의)?(?:취향(?:변화|분석|추세|이력|기록)?|감각특성|감지기록|재시음분석)(?:을|를|이|가)?(?:보여줘|분석해줘|알려줘|어떻게바뀌었어|해줘)?", command):
        return "취향"
    return None


def _panel(parent, columns, height):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True, pady=4)
    tree = ttk.Treeview(frame, show="headings", selectmode="browse", columns=tuple(range(len(columns))), height=height)
    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)
    for n, (title, width) in enumerate(columns):
        tree.heading(n, text=title)
        tree.column(n, width=width, minwidth=45)
    return tree


def _viewer(parent, height=9):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True, pady=4)
    box = tk.Text(frame, height=height, width=45, wrap="word", padx=12, pady=8, borderwidth=0,
                  spacing3=4, font=("맑은 고딕", 10), state="disabled")
    scroll = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    box.pack(side="left", fill="both", expand=True)
    return box


def _write(box, text):
    box.configure(state="normal")
    box.delete("1.0", "end")
    box.insert("1.0", text)
    box.configure(state="disabled")


def _select(tree, index):
    item = str(index)
    tree.selection_set(item)
    tree.focus(item)
    tree.see(item)


class TasteDialog(tk.Toplevel):
    def __init__(self, parent, book, products, page="취향", current=None, on_change=None):
        super().__init__(parent)
        self.title("dig_drink · 내 취향과 추천 검증")
        self.transient(parent)
        self.geometry("890x660")
        self.minsize(680, 540)
        self.book, self.products, self.on_change = book, tuple(products), on_change
        self.bind("<Escape>", lambda event: self.destroy())
        self.status = tk.StringVar(self)
        self.period = tk.StringVar(self)
        header = ttk.Frame(self, padding=(14, 10))
        header.pack(fill="x")
        ttk.Label(header, text="내 취향과 추천 검증", font=("맑은 고딕", 13, "bold")).pack(side="left")
        ttk.Button(header, text="새로 읽기", command=self.reload).pack(side="right")
        ttk.Label(header, text="저장한 시음과 연결 파일만 사용 · PC에서 분석   ").pack(side="right")
        ttk.Label(self, textvariable=self.status, padding=(14, 6), wraplength=650).pack(side="bottom", fill="x")
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, padx=12)
        self.pages = {}
        for key, label in (("취향", "취향 변화와 감지"), ("해석", "해석 확인"), ("검증", "추천 검증")):
            panel = ttk.Frame(self.tabs, padding=10)
            self.tabs.add(panel, text=label)
            self.pages[key] = panel
        trends = self.pages["취향"]
        ttk.Label(trends, textvariable=self.period).pack(anchor="w")
        self.trends = _panel(trends, [("향미", 135), ("시음", 65), ("감지", 65), ("미감지", 70),
                                      ("이전", 95), ("최근", 95), ("전체 추정", 95)], 7)
        self.detail = _viewer(trends)
        self.trends.bind("<<TreeviewSelect>>", self.show_trend)
        ttk.Label(trends, wraplength=640, text="선호 추정치는 좋음과 아쉬움에 각 1건씩 더해 소수 평가의 영향을 줄입니다. "
                  "언급하지 않은 향미는 미감지로 세지 않습니다. 조건별 차이는 원인이나 감각 능력을 확정하지 않습니다.").pack(anchor="w")

        review = self.pages["해석"]
        ttk.Label(review, text="시음 한 건의 향미 또는 전체 평가를 선택하세요. 다른 제품과 다른 사람의 평은 따로 표시합니다.").pack(anchor="w")
        self.review = _panel(review, [("시음일", 110), ("술", 200), ("향미", 130), ("해석 · 직접 정정 우선", 295)], 6)
        self.review.bind("<<TreeviewSelect>>", self.show_review)
        self.context = _viewer(review, 7)
        self.prompt = tk.StringVar(self)
        ttk.Label(review, textvariable=self.prompt, wraplength=645).pack(anchor="w")
        form = ttk.Frame(review)
        form.pack(fill="x", pady=(5, 0))
        self.answer = ttk.Entry(form)
        self.answer.pack(side="left", fill="x", expand=True)
        self.answer.bind("<Return>", self.correct)
        self.save_button = ttk.Button(form, text="해석 저장", command=self.correct)
        self.save_button.pack(side="right", padx=(6, 0))
        self.validation = _viewer(self.pages["검증"], 20)
        self.tabs.select(self.pages[page])
        self.tabs.bind("<<NotebookTabChanged>>", self.show_validation)
        self.reload(current=current)

    def reload(self, current=None, selected=None):
        try:
            data = PrivateTastingStore(self.book).insights(self.products)
        except (sqlite3.Error, ValueError, OSError):
            self.status.set("저장된 시음이나 연결 파일을 읽지 못했습니다. 파일 연결을 확인한 뒤 다시 읽어 주세요.")
            self.trends.delete(*self.trends.get_children())
            self.review.delete(*self.review.get_children())
            self.checked = True
            self.period.set("")
            for box in (self.detail, self.context, self.validation):
                _write(box, "")
            self.save_button.state(["disabled"])
            return False
        self.data, self.checked = data, False
        self.period.set(f"최근 90일   {data.start} ~ {data.last}    ·    월 단위와 기본 날짜는 전체에만 포함"
                        if data.last else "정확한 시음일이 없어 전체 기록만 비교합니다.")
        self.trends.delete(*self.trends.get_children())
        self.review.delete(*self.review.get_children())
        for i, row in enumerate(data.trends):
            counts = dict(row.counts)
            self.trends.insert("", "end", iid=str(i), values=(row.term, row.reports, counts.get("느꼈음", 0),
                               counts.get("못 느꼈음", 0), percent(row.earlier), percent(row.recent), percent(row.long_term)))
        _write(self.detail, "향미를 기록하면 감지와 선호 변화를 확인할 수 있습니다.")
        if data.trends:
            _select(self.trends, 0)
            self.show_trend()
        self.rows = []
        preferred = None
        for i in sorted(range(len(data.records)), key=lambda k: data.records[k].note.tasted_on, reverse=True):
            record, reading = data.records[i], data.readings[i]
            labels = {}
            for obs in reading.observations:
                label = reading.levels.get(obs.term) or f"{obs.perceived} · {obs.preference}"
                if obs.conflict or obs.uncertain:
                    label = "확인 필요 · " + label
                labels.setdefault(obs.term, []).append(label)
            labels[BOTTLE] = [{True: "좋았음", False: "아쉬웠음", None: "미평가"}[reading.overall]]
            for term, decision in record.decisions.items():
                labels[term] = ["직접 정정 · " + decision]
            for term, labels_here in labels.items():
                idx = len(self.rows)
                self.rows.append((i, term))
                if current is not None and current == record.note_id and (preferred is None or selected == term):
                    preferred = idx
                self.review.insert("", "end", iid=str(idx), values=(record.note.tasted_on, record.note.drink,
                                   term, " / ".join(dict.fromkeys(labels_here))))
        if self.rows:
            _select(self.review, preferred or 0)
            self.show_review()
        else:
            _write(self.context, "아직 저장된 시음이 없습니다.")
            self.save_button.state(["disabled"])
        _write(self.validation, "")
        self.show_validation()
        self.status.set(f"시음 {len(data.records)}건 · 향미 {len(data.trends)}개   |   정정은 원문과 별도로 보관합니다.")
        return True

    def show_validation(self, event=None):
        if hasattr(self, "data") and not self.checked and self.tabs.select() == str(self.pages["검증"]):
            _write(self.validation, validation_text(self.data.evaluate()))
            self.checked = True

    def show_trend(self, event=None):
        if self.trends.selection():
            _write(self.detail, trend_detail(self.data.trends[int(self.trends.selection()[0])]))

    def show_review(self, event=None):
        if not self.review.selection():
            return
        i, term = self.rows[int(self.review.selection()[0])]
        record, reading = self.data.records[i], self.data.readings[i]
        lines = [f"{record.note.drink} · {record.note.edition or '출시판 미확인'} · {record.note.conditions or '조건 미기록'}"]
        for passage in reading.passages:
            flag = "대상" if passage.included else "제외"
            lines.append(f"[{flag}] {passage.product} · {passage.speaker}   {passage.text}")
        for item in reading.observations:
            if item.term == term:
                strength = f"{item.intensity_5}/5" if item.intensity_5 is not None else item.intensity or "미기록"
                lines.append(f"{item.stage} · {term}   {item.perceived} · 강도 {strength} · 향미 선호 {item.preference}")
        if term in reading.levels:
            lines.append(f"강도 평가   {reading.levels[term]}   ·   강도에 대한 평은 향미 호불호와 분리합니다.")
        _write(self.context, "\n".join(lines))
        self.answer.delete(0, "end")
        if record.note_id is None:
            self.prompt.set("연결 파일은 읽기 전용입니다. 앱에 가져온 뒤 정정할 수 있습니다.")
            self.save_button.state(["disabled"])
        else:
            self.save_button.state(["!disabled"])
            self.prompt.set("이 술 전체가 어땠나요?   예) 좋았어 / 별로였어 / 보류 / 초기화" if term == BOTTLE else
                            f"‘{term}’ 자체인가요, 강도인가요?   예) 향 자체가 싫었어 / 너무 약했어 / 강해서 좋았어 / 친구 평이야 / 보류 / 초기화")

    def correct(self, event=None):
        if not self.review.selection() or self.save_button.instate(["disabled"]):
            return "break"
        i, term = self.rows[int(self.review.selection()[0])]
        record = self.data.records[i]
        try:
            decision = self.book.confirm_taste(record, term, self.answer.get())
        except ValueError as exc:
            self.status.set(str(exc))
            return "break"
        except sqlite3.Error:
            self.status.set("정정을 저장하지 못했습니다. 로컬 DB를 확인해 주세요.")
            return "break"
        if self.reload(record.note_id, term):
            self.status.set(f"{term} · {decision}   |   시음 원문은 그대로 두었습니다.")
        if self.on_change:
            self.on_change()
        return "break"
