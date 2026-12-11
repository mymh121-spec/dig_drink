"""Read a saved tasting alongside its linked producer and attributed reviews."""

import tkinter as tk
import webbrowser
from collections import defaultdict
from tkinter import ttk

from catalog import review_edition_relation
from notebook import FlavorResponse, label_key


def comparison_sections(note, observations, product, *, include_other_editions=False):
    """Build the three columns from this tasting's explicit feedback and sources."""
    grouped = defaultdict(list)
    for obs in observations:
        grouped[label_key(obs.descriptor)].append(obs)
    responses = {key: FlavorResponse.from_observations(items) for key, items in grouped.items()}
    personal = [f"{note.drink} · {note.tasted_on}", f"판·배치·캐스크   {note.edition or '미확인'}",
                f"마신 조건   {note.conditions or '미기록'}", note.body]
    for key, response in responses.items():
        personal.append(f"{grouped[key][0].descriptor} · {response.perceived} · {response.preference}")

    def compare_terms(terms):
        lines = []
        for term in terms:
            response = responses.get(label_key(term))
            lines.append(f"{term}  ｜  내 감지 {response.perceived if response else '미기록'}")
        return "\n".join(lines)

    producer = []
    public = []
    if product:
        producer.extend([f"{product.producer} · 제품 전체 설명", product.evidence, compare_terms(product.flavor_tags),
                         f"자료 확인 {product.checked_on}", product.url])
        groups = defaultdict(list)
        for review in product.reviews:
            groups[review_edition_relation(product, note.edition, review.edition)].append(review)
        for relation in ("표기 동일", "표기 미확인", "표기 다름"):
            if relation == "표기 다름" and not include_other_editions:
                if groups[relation]:
                    public.append(f"다른 출시판 시음평 {len(groups[relation])}건을 접어 두었습니다.")
                continue
            for review in groups[relation]:
                scope = (f"{review.edition} · 내 기록과 {relation}" if review.edition
                         else "제품 단위 시음평 · 출시판 미확인")
                if review.edition and relation != "표기 동일":
                    terms = "시음자가 쓴 표현   " + ", ".join(review.descriptors) if review.descriptors else ""
                else:
                    terms = compare_terms(review.descriptors)
                public.extend([scope, f"{review.reviewer} · {review.published_on}", review.summary, terms, review.url])
    if not producer:
        producer.append("관심 목록에서 이 시음을 제품에 연결하면 생산자 자료를 볼 수 있습니다.")
    for obs in observations:
        if obs.source_text and obs.source_url:
            public.extend(["이 시음에 직접 저장한 출처 · 출시판 미확인", obs.source_text, compare_terms([obs.descriptor]), obs.source_url])
    if not public:
        public.append("등록된 공개 시음평이 없습니다. 향미 피드백에서 시음평과 출처 URL을 함께 저장할 수 있습니다.")
    return personal, producer, public


def show_public_comparison(parent, note, observations, product):
    window = tk.Toplevel(parent)
    window.title(f"{note.drink} · 공개 시음평 비교")
    window.geometry("1040x490")
    window.transient(parent)
    window.bind("<Escape>", lambda event: window.destroy())
    frame = ttk.Frame(window, padding=10)
    frame.pack(fill="both", expand=True)
    frame.rowconfigure(0, weight=1)
    headings = ("내 시음 기록 (저장본)", "생산자 설명", "공개 시음평과 저장한 출처")
    sections = comparison_sections(note, observations, product)
    status = tk.StringVar(window)

    def open_source(url):
        try:
            opened = webbrowser.open_new_tab(url)
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            status.set("브라우저를 열지 못했습니다. 출처 주소를 복사해 주세요.")

    def open_at_click(event):
        index = f"@{event.x},{event.y}"
        open_source(event.widget.get(index + " linestart", index + " lineend"))

    def fill_column(view, column, paragraphs):
        view.configure(state="normal")
        view.delete("1.0", "end")
        for idx, paragraph in enumerate(filter(None, paragraphs)):
            if idx:
                view.insert("end", "\n\n", ())
            if column and paragraph.startswith(("https://", "http://")) and not any(c.isspace() for c in paragraph):
                view.insert("end", paragraph, "source")
            else:
                view.insert("end", paragraph, ())
        view.configure(state="disabled")
        view.yview_moveto(0)

    for column, (heading, paragraphs) in enumerate(zip(headings, sections)):
        frame.columnconfigure(column, weight=1, uniform="reviews")
        panel = ttk.LabelFrame(frame, text=heading, padding=5)
        panel.grid(row=0, column=column, sticky="nsew", padx=3)
        view = tk.Text(panel, width=1, wrap="word", padx=5, pady=5)
        scroll = ttk.Scrollbar(panel, orient="vertical", command=view.yview)
        view.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        view.pack(fill="both", expand=True)
        view.tag_configure("source", foreground="#075985", underline=True)
        view.tag_bind("source", "<Button-1>", open_at_click)
        fill_column(view, column, paragraphs)
        if column == 2:
            public_view = view
    ttk.Label(frame, textvariable=status).grid(row=1, column=0, columnspan=2, sticky="w")
    if product and any(review_edition_relation(product, note.edition, review.edition) == "표기 다름"
                       for review in product.reviews):
        include_others = tk.BooleanVar(window, False)

        def toggle():
            public = comparison_sections(note, observations, product, include_other_editions=include_others.get())[2]
            fill_column(public_view, 2, public)
        ttk.Checkbutton(frame, text="다른 출시판 시음평도 보기", variable=include_others,
                        command=toggle).grid(row=2, column=0, columnspan=2, sticky="w")
    ttk.Button(frame, text="닫기", command=window.destroy).grid(row=1, column=2, sticky="e", pady=(6, 0))
