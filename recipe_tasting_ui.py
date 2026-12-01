import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from note_search_ui import NoteSearchPager


class RecipeTastingsDialog(tk.Toplevel):
    def __init__(self, parent, notebook, version):
        super().__init__(parent)
        self.title("레시피 시음 결과")
        self.transient(parent)
        self.geometry("680x500")
        self.minsize(500, 380)
        self.previous_grab = parent.grab_current()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda event: self.close())
        self.notebook = notebook
        self.version_key = (version.recipe_id, version.version)
        self.mode = tk.StringVar(self, "linked")
        self.last_mode = None
        self.query = tk.StringVar(self)
        self.status = tk.StringVar(self)
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"{version.draft.title} · 저장된 버전 {version.version}",
                  font=("맑은 고딕", 12, "bold")).pack(anchor="w")
        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=(8, 4))
        for value, label in (("linked", "연결한 기록"), ("search", "연결할 기록 찾기")):
            ttk.Radiobutton(controls, text=label, variable=self.mode, value=value,
                            command=self.refresh).pack(side="left", padx=(0, 8))
        ttk.Button(controls, text="다시 읽기", command=self.refresh).pack(side="right")
        self.search_bar = ttk.Frame(frame)
        self.search_bar.pack(fill="x", pady=(0, 4))
        ttk.Label(self.search_bar, text="시음 기록과 향미 피드백 표현 검색").pack(side="left", padx=(0, 6))
        self.search_entry = ttk.Entry(self.search_bar, textvariable=self.query)
        self.search_entry.pack(side="left", fill="x", expand=True)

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
        self.listing.focus_set()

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
            linked = self.notebook.recipe_tastings(*self.version_key)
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
        for note_id, note in rows:
            self.listing.insert("end", f"{note.tasted_on} · {note.drink} · {note.edition or '출시판 미확인'} · 기록 {note_id}")
        if rows and self.mode.get() == "linked":
            index = next((i for i, (note_id, _) in enumerate(rows) if note_id == select_id), 0)
            self.listing.selection_set(index)
            self.listing.see(index)
        self.preview()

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
                self.detail.insert("end", "\n\n이 버전에 연결한 기록입니다.")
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
            "시음 기록 연결 해제", f"{note.tasted_on} · {note.drink}\n이 시음 기록과 버전 {self.version_key[1]}의 연결을 해제할까요?",
            parent=self, default=messagebox.NO,
        ):
            return
        try:
            if attach:
                changed = self.notebook.link_recipe_tasting(*self.version_key, note_id)
                result = "시음 기록을 연결했습니다." if changed else "이미 연결한 시음 기록입니다."
            else:
                changed = self.notebook.unlink_recipe_tasting(*self.version_key, note_id)
                result = "연결을 해제했습니다." if changed else "이미 해제된 연결입니다."
        except (ValueError, sqlite3.Error) as error:
            self.status.set(f"연결을 변경하지 못했습니다. {error}")
            return
        self.mode.set("linked")
        if self.refresh(note_id):
            self.status.set(result)

    def close(self):
        self.destroy()
        if self.previous_grab is not None and self.previous_grab.winfo_exists():
            self.previous_grab.grab_set()
            self.previous_grab.focus_set()
