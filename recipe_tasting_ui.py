import re
import sqlite3
import tkinter as tk
from functools import partial
from tkinter import messagebox, ttk

from drink_request import selection_index
from note_search_ui import NoteSearchPager


class LinkedTastingsDialog(tk.Toplevel):
    def __init__(self, parent, notebook, *, title, heading, list_linked, link, unlink,
                 initial_mode, on_update=None, numbered_commands=False):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.geometry("680x500")
        self.minsize(500, 380)
        self.previous_grab = parent.grab_current()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda event: self.close())
        self.heading = heading
        self.list_linked = list_linked
        self.link = link
        self.unlink = unlink
        self.on_update = on_update
        self.mode = tk.StringVar(self, initial_mode)
        self.last_mode = None
        self.query = tk.StringVar(self)
        self.status = tk.StringVar(self)
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=heading, wraplength=540,
                  font=("맑은 고딕", 12, "bold")).pack(anchor="w")
        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=(8, 4))
        for value, label in (("linked", "연결한 기록"), ("search", "연결할 기록 찾기")):
            ttk.Radiobutton(controls, text=label, variable=self.mode, value=value,
                            command=self.refresh).pack(side="left", padx=(0, 8))
        ttk.Button(controls, text="다시 읽기", command=self.refresh).pack(side="right")
        self.search_bar = ttk.Frame(frame)
        self.search_bar.pack(fill="x", pady=(0, 4))
        search_row = ttk.Frame(self.search_bar)
        search_row.pack(fill="x")
        ttk.Label(search_row, text="시음 기록과 향미 피드백 표현 검색").pack(side="left", padx=(0, 6))
        self.search_entry = ttk.Entry(search_row, textvariable=self.query)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.link_command = None
        if numbered_commands:
            command_row = ttk.Frame(self.search_bar)
            command_row.pack(fill="x", pady=(4, 0))
            ttk.Label(command_row, text="현재 페이지에서 연결 (‘2번 기록 연결’ 후 Enter)").pack(side="left", padx=(0, 6))
            self.link_command = tk.StringVar(self)
            self.command_entry = ttk.Entry(command_row, textvariable=self.link_command)
            self.command_entry.pack(side="left", fill="x", expand=True)
            self.command_entry.bind("<Return>", self.commit_command)
            self.link_command.trace_add("write", self.preview_command)

        actions = ttk.Frame(frame)
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(actions, text="닫기", command=self.close).pack(side="right")
        self.action = ttk.Button(actions, command=self.change_link)
        self.action.pack(side="right", padx=(0, 6))
        ttk.Label(frame, textvariable=self.status, wraplength=480).pack(side="bottom", anchor="w")
        self.list_frame = ttk.Frame(frame)
        self.list_frame.pack(fill="x")
        self.pager = NoteSearchPager(frame, notebook, self.query, self.show_rows)
        self.listing = tk.Listbox(self.list_frame, height=5, exportselection=False)
        self.listing.bind("<<ListboxSelect>>", self.preview)
        preview_frame = ttk.Frame(frame)
        preview_frame.pack(fill="both", expand=True, pady=(6, 0))
        self.detail = tk.Text(preview_frame, wrap="word", height=5, font=("맑은 고딕", 10))
        for container, widget in ((self.list_frame, self.listing), (preview_frame, self.detail)):
            scroll = ttk.Scrollbar(container, orient="vertical", command=widget.yview)
            widget.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            widget.pack(fill="both", expand=True)
        self.query.trace_add("write", self.queue_search)
        self.refresh()
        self.grab_set()
        (self.search_entry if initial_mode == "search" else self.listing).focus_set()

    def refresh(self, select_id=None):
        searching = self.mode.get() == "search"
        changed_mode = self.mode.get() != self.last_mode
        self.last_mode = self.mode.get()
        self.pager.cancel()
        self.action.configure(text="선택한 기록 연결" if searching else "연결 해제")
        if searching:
            self.search_bar.pack(before=self.list_frame, fill="x", pady=(0, 4))
            self.pager.pack(before=self.list_frame, fill="x", pady=(0, 4))
            self.search_entry.focus_set()
        else:
            self.search_bar.pack_forget()
            self.pager.pack_forget()
        try:
            linked = self.list_linked()
        except (ValueError, sqlite3.Error) as error:
            self.linked_ids = None
            self.pager.clear("")
            self.status.set(f"연결한 기록을 읽지 못했습니다. {error}")
            return False
        self.linked_ids = {note_id for note_id, _ in linked}
        if searching:
            self.status.set("")
            return self.pager.reload(reset=changed_mode)
        else:
            self.show_rows(linked, select_id)
            self.status.set(f"연결한 시음 기록 {len(linked)}건")
        return True

    def queue_search(self, *_):
        if self.mode.get() == "search" and self.linked_ids is not None:
            self.status.set("")
            self.pager.query_changed()

    def show_rows(self, rows, select_id=None):
        self.rows = rows
        self.listing.delete(0, "end")
        if self.link_command is not None:
            self.link_command.set("")
        for number, (note_id, note) in enumerate(rows, 1):
            prefix = f"{number}번  " if self.link_command is not None and self.mode.get() == "search" else ""
            self.listing.insert("end", f"{prefix}{note.tasted_on} · {note.drink} · {note.edition or '출시판 미확인'} · 기록 {note_id}")
        if rows and self.mode.get() == "linked":
            index = next((i for i, (note_id, _) in enumerate(rows) if note_id == select_id), 0)
            self.listing.selection_set(index)
            self.listing.see(index)
        self.preview()

    def command_index(self):
        if self.mode.get() != "search" or self.pager.pending is not None or not self.rows:
            return None
        match = re.fullmatch(
            r"([\d가-힣\s]+?(?:번째|째|번)|\d+)\s*기록(?:을|으로)?\s*연결(?:\s*해\s*(?:줘요?|주세요))?[.!]?",
            self.link_command.get().strip(),
        )
        index = selection_index(match[1]) if match else None
        return index if index is not None and 0 <= index < len(self.rows) else None

    def preview_command(self, *_):
        if self.mode.get() != "search":
            return
        self.listing.selection_clear(0, "end")
        index = self.command_index()
        if index is not None:
            self.listing.selection_set(index)
            self.listing.see(index)
        self.preview()

    def commit_command(self, event=None):
        index = self.command_index()
        if index is None:
            self.status.set("현재 페이지의 한 항목을 ‘2번 기록 연결’처럼 지정해 주세요.")
        elif self.listing.curselection() != (index,):
            self.preview_command()
            self.status.set("표시된 기록을 확인하고 Enter를 눌러 연결하세요.")
        elif self.action.instate(["!disabled"]):
            self.change_link()
        else:
            self.status.set("이미 연결한 시음 기록입니다.")
        return "break"

    def preview(self, event=None):
        selection = self.listing.curselection()
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        enabled = bool(selection)
        if selection:
            note_id, note = self.rows[selection[0]]
            self.detail.insert("end", f"{note.tasted_on} · {note.drink}\n판·배치·캐스크   {note.edition or '미확인'}\n")
            self.detail.insert("end", f"마신 방식·그날의 상태   {note.conditions or '미기록'}\n\n시음 메모\n{note.body}")
            if self.mode.get() == "search" and note_id in self.linked_ids:
                self.detail.insert("end", "\n\n이미 연결한 시음 기록입니다.")
                enabled = False
        self.detail.configure(state="disabled")
        self.detail.yview_moveto(0)
        self.action.configure(state="normal" if enabled else "disabled")

    def change_link(self):
        selection = self.listing.curselection()
        if not selection:
            return
        note_id, note = self.rows[selection[0]]
        attach = self.mode.get() == "search"
        if not attach and not messagebox.askyesno(
            "시음 기록 연결 해제", f"{note.tasted_on} · {note.drink}\n이 시음 기록과 ‘{self.heading}’의 연결을 해제할까요?",
            parent=self, default=messagebox.NO,
        ):
            return
        try:
            if attach:
                changed = self.link(note_id)
                result = "시음 기록을 연결했습니다." if changed else "이미 연결한 시음 기록입니다."
            else:
                changed = self.unlink(note_id)
                result = "연결을 해제했습니다." if changed else "이미 해제된 연결입니다."
        except (ValueError, sqlite3.Error) as error:
            self.status.set(f"연결을 변경하지 못했습니다. {error}")
            return
        self.mode.set("linked")
        if self.refresh(note_id):
            self.status.set(result)
        if self.on_update is not None:
            self.on_update()

    def close(self):
        self.destroy()
        if self.previous_grab is not None and self.previous_grab.winfo_exists():
            self.previous_grab.grab_set()
            self.previous_grab.focus_set()
        if self.on_update is not None and self.master.winfo_exists():
            self.on_update()


class RecipeTastingsDialog(LinkedTastingsDialog):
    def __init__(self, parent, notebook, version):
        self.version_key = (version.recipe_id, version.version)
        super().__init__(
            parent, notebook, title="레시피 시음 결과", heading=f"{version.draft.title} · 저장된 버전 {version.version}",
            list_linked=partial(notebook.recipe_tastings, *self.version_key),
            link=partial(notebook.link_recipe_tasting, *self.version_key),
            unlink=partial(notebook.unlink_recipe_tasting, *self.version_key), initial_mode="linked",
        )


class InterestTastingsDialog(LinkedTastingsDialog):
    def __init__(self, parent, notebook, interest, on_update):
        super().__init__(
            parent, notebook, title="관심 제품 · 기존 시음 연결",
            heading=f"{interest.korean_name} · {interest.name} · {interest.producer}",
            list_linked=partial(notebook.interest_tastings, interest.id),
            link=partial(notebook.link_interest_tasting, interest.id),
            unlink=partial(notebook.unlink_interest_tasting, interest.id),
            initial_mode="search", on_update=on_update, numbered_commands=True,
        )
