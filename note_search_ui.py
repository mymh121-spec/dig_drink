import sqlite3
from tkinter import StringVar, ttk


class NoteSearchPager(ttk.Frame):
    page_size = 50

    def __init__(self, parent, notebook, query, display):
        super().__init__(parent)
        self.notebook = notebook
        self.query = query
        self.display = display
        self.offset = 0
        self.pending = None
        self.range = StringVar(self)
        ttk.Label(self, textvariable=self.range, wraplength=165).pack(side="left")
        self.next_button = ttk.Button(self, text="다음", width=5, command=lambda: self.move(1))
        self.next_button.pack(side="right")
        self.previous_button = ttk.Button(self, text="이전", width=5, command=lambda: self.move(-1))
        self.previous_button.pack(side="right", padx=(0, 4))
        self.bind("<Destroy>", self.on_destroy)

    def cancel(self):
        if self.pending is not None:
            self.after_cancel(self.pending)
            self.pending = None

    def on_destroy(self, event):
        if event.widget is self:
            self.cancel()

    def clear(self, message):
        self.display([])
        self.previous_button.configure(state="disabled")
        self.next_button.configure(state="disabled")
        self.range.set(message)

    def query_changed(self, *_):
        self.cancel()
        self.offset = 0
        self.clear("검색 중…")
        self.pending = self.after(180, self.run_pending)

    def run_pending(self):
        self.pending = None
        self.reload()

    def move(self, direction):
        button = self.previous_button if direction < 0 else self.next_button
        if button.instate(["!disabled"]):
            self.offset += direction * self.page_size
            self.reload()

    def reload(self, *, reset=False):
        self.cancel()
        if reset:
            self.offset = 0
        try:
            rows = self.notebook.search(self.query.get(), limit=self.page_size + 1, offset=self.offset)
            if not rows and self.offset:
                self.offset = 0
                rows = self.notebook.search(self.query.get(), limit=self.page_size + 1, offset=0)
        except (ValueError, sqlite3.Error) as error:
            self.clear(f"검색 실패 · {error}")
            return False
        page = rows[:self.page_size]
        more = len(rows) > self.page_size
        self.display(page)
        self.previous_button.configure(state="normal" if self.offset else "disabled")
        self.next_button.configure(state="normal" if more else "disabled")
        if page:
            end = self.offset + len(page)
            suffix = "다음 있음" if more else f"전체 {end}건"
            self.range.set(f"{self.offset + 1}–{end}번째 · {suffix}")
        else:
            self.range.set("검색 결과 없음")
        return True
