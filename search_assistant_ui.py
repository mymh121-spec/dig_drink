"""Explicit preview and approval for the optional FreeLLMAPI search helper."""

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from freellmapi import SearchError, Settings, private_input, suggest_query


def _request(results, phrase, settings):
    try:
        results.put((True, suggest_query(phrase, settings)))
    except SearchError as error:
        results.put((False, str(error)))
    except Exception:
        # Never expose raw provider errors, including headers, in a Tk callback.
        results.put((False, "검색 조건을 해석하지 못했습니다."))


class SearchAssistant:
    """One settings instance per running notebook, with no file or database access."""

    def __init__(self):
        self.settings = Settings()

    def open(self, parent, target, entry):
        if private_input(target.get()):
            messagebox.showinfo("개인 기록 보호", "시음 기록과 파일 경로는 이 PC에서만 사용합니다. "
                                "기록을 마친 뒤 검색할 조건만 입력해 주세요.", parent=parent)
            return
        window = tk.Toplevel(parent)
        window.title("FreeLLMAPI · 검색 문장 정리")
        window.transient(parent)
        window.resizable(True, False)
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="검색 문장과 공개 향미·주종·나라 목록을 본인의 FreeLLMAPI로 보냅니다.\n"
                  "연결한 외부 모델에 전달될 수 있습니다. 시음 메모와 개인정보는 입력하지 마세요.\n"
                  "기본 검색은 키 없이 동작합니다. 키는 앱을 닫으면 지워집니다.").grid(
                      row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        ports = {"데스크톱 · 31415": 31415, "로컬 서버 · 3001": 3001}
        port = ttk.Combobox(frame, state="readonly", values=list(ports))
        port.current(list(ports.values()).index(self.settings.port))
        key = ttk.Entry(frame, show="*", width=48)
        key.insert(0, self.settings.key)
        model = ttk.Entry(frame)
        model.insert(0, self.settings.model)
        phrase = ttk.Entry(frame)
        phrase.insert(0, target.get())
        for row, (name, control) in enumerate((("연결", port), ("내 통합 키", key),
                                               ("모델 ID", model), ("보낼 검색 문장", phrase)), 1):
            ttk.Label(frame, text=name).grid(row=row, column=0, sticky="w", padx=(0, 12))
            control.grid(row=row, column=1, sticky="ew", pady=3)
        status = tk.StringVar(window, "예시  그중에서 귤껍질처럼 상큼한 향이 나는 술")
        ttk.Label(frame, textvariable=status, wraplength=470).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=10)
        actions = ttk.Frame(frame)
        actions.grid(row=6, column=0, columnspan=2, sticky="ew")
        results = queue.SimpleQueue()

        def close():
            window.destroy()
            entry.focus_set()

        def forget():
            self.settings = Settings()
            key.delete(0, "end")
            status.set("이번 실행에서 기억한 키를 지웠습니다.")
            accept.configure(state="disabled")

        def copy(text):
            if key.get().strip() and key.get().strip() in text:
                status.set("통합 키는 키 입력란에만 넣어 주세요.")
                return
            target.set(text)
            close()

        def busy(active):
            for control in (key, model, phrase, send, clear, offline):
                control.configure(state="disabled" if active else "normal")
            port.configure(state="disabled" if active else "readonly")

        def poll():
            try:
                ok, result = results.get_nowait()
            except queue.Empty:
                window.after(80, poll)
                return
            busy(False)
            if ok:
                status.set(f"제안  {result}\n검색창에 넣고 내용을 확인한 뒤 Enter를 누르세요.")
                accept.configure(state="normal", command=lambda: copy(result))
            else:
                status.set(result + " 원래 문장으로 기본 검색을 이용할 수 있습니다.")

        def submit():
            if not key.get().strip():
                status.set("본인 통합 키를 입력하거나 기본 검색을 이용하세요.")
                return
            self.settings = Settings(key.get().strip(), ports[port.get()], model.get().strip())
            busy(True)
            accept.configure(state="disabled")
            status.set("검색 조건을 정리하고 있습니다…")
            threading.Thread(target=_request, args=(results, phrase.get(), self.settings), daemon=True).start()
            window.after(80, poll)

        clear = ttk.Button(actions, text="키 지우기", command=forget)
        clear.pack(side="left")
        accept = ttk.Button(actions, text="제안을 검색창에 넣기", state="disabled")
        accept.pack(side="right")
        send = ttk.Button(actions, text="문장 전송", command=submit)
        send.pack(side="right", padx=6)
        offline = ttk.Button(actions, text="원문으로 기본 검색 준비", command=lambda: copy(phrase.get()))
        offline.pack(side="right")
        phrase.bind("<KeyPress>", lambda _: accept.configure(state="disabled"))
        window.bind("<Escape>", lambda _: close())
        window.grab_set()
        (phrase if self.settings.key else key).focus_set()
