"""Compare review passages across editions, reprints and translations using public examples."""

import argparse
import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import PublicReview, load_catalog
from notebook import Note, Notebook, Observation
from public_review_ui import comparison_sections


WINE_COM = "https://www.wine.com/product/saracco-moscato-dasti-2024/3078059"
NICKS = "https://www.nicks.com.au/products/2024-saracco-moscato-dasti-750ml"
FLATIRON = "https://sf.flatiron-wines.com/collections/still/products/saracco-moscato-d-asti-2025-750ml"
PORTER_2025 = PublicReview(
    "Jeff Porter · Wine Enthusiast", "2026-05-01", "백도와 민트, 재스민을 언급했다.",
    ("백도", "민트", "재스민"),
    "https://www.wineenthusiast.com/buying-guide/saracco-2025-moscato-moscato-dasti/", "빈티지 2025",
)


def review_key(review):
    return review.url, review.reviewer, review.edition, review.published_on


def comparison_preview(saved, product, verified):
    """verified maps individual saved passage IDs to editorially checked original reviews."""
    originals = {review_key(review): review for review in product.reviews}
    citations = defaultdict(list)
    pending = []
    responses = []
    for passage_id, obs in saved:
        responses.append(replace(obs, source_text="", source_url=""))
        if not obs.source_url:
            continue
        if passage_id in verified:
            original = verified[passage_id]
            key = review_key(original)
            originals[key] = original
            citations[key].append((obs.source_text, obs.source_url))
        else:
            pending.append((obs.source_text, obs.source_url))
    scoped = replace(product, reviews=tuple(originals.values()))
    return responses, scoped, citations, pending


def wine_comparison():
    product = next(p for p in load_catalog() if p.catalog_id == "saracco-moscato-dasti")
    porter_2024 = next(r for r in product.reviews if r.edition == "빈티지 2024")
    note = Note("2026-06-01", product.name, "꽃향이 났다.", "2024년산")
    # One retailer URL appears twice. Only its attributed passage was checked.
    passages = [
        (Observation("꽃향", "느꼈음", source_text="Wine Enthusiast 평의 꽃향", source_url=WINE_COM), porter_2024),
        (Observation("꽃향", "느꼈음", source_text="Wine Enthusiast 평의 꽃향", source_url=NICKS), porter_2024),
        (Observation("재스민", "못 느꼈음", source_text="Jeff Porter 평의 재스민", source_url=FLATIRON), PORTER_2025),
        (Observation("민트", source_text="작성자를 적지 않은 발췌 메모", source_url=NICKS), None),
    ]
    with TemporaryDirectory() as folder:
        book = Notebook(Path(folder) / "demo.sqlite3")
        interest_id, _ = book.save_interest(product)
        note_id = book.save(note, interest_id=interest_id)
        verified = {}
        for observation, original in passages:
            passage_id = book.save_observation(note_id, observation)
            if original is not None:
                verified[passage_id] = original
        [(_, saved_note)] = book.interest_tastings(interest_id)
        saved = book.observations(note_id)
        before, _, old_public = comparison_sections(saved_note, [obs for _, obs in saved], product)
        responses, scoped, citations, pending = comparison_preview(saved, product, verified)
        after, _, public = comparison_sections(saved_note, responses, scoped)
        expanded = comparison_sections(saved_note, responses, scoped, include_other_editions=True)[2]
        assert before == after and book.observations(note_id) == saved
        assert old_public.count("이 시음에 직접 저장한 출처 · 출시판 미확인") == len(passages)
        assert "재스민  ｜  내 감지 못 느꼈음" in old_public
        assert public.count(porter_2024.url) == 1 and PORTER_2025.url not in public
        assert PORTER_2025.url in expanded and "재스민  ｜  내 감지 못 느꼈음" not in expanded
        assert set(url for _, url in citations[review_key(porter_2024)]) == {WINE_COM, NICKS}
        assert pending == [(passages[-1][0].source_text, NICKS)]
        print("2024년산 원문 1편에 판매처 인용 2곳을 연결했습니다.")
        print("2025년산 재스민 평은 다른 판으로 표시하고 개인의 감지 응답은 보존했습니다.")
        print("작성자를 확인하지 않은 문단 1건은 원래 주소와 함께 보류했습니다.")


def whisky_article(path):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(path.read_bytes(), "html.parser")
    language = soup.html["lang"].split("-")[0]
    editions = {link["hreflang"]: link["href"] for link in soup.select('link[rel~="alternate"][hreflang][href]')}
    body = soup.select_one("article div.entry")
    if body is None or not {"en", "de"} <= editions.keys():
        raise ValueError(f"{path.name}: 기사 본문 또는 번역판 링크를 찾을 수 없습니다.")
    passages = {}
    batch = None
    for heading in body.find_all(["h4", "h5"], recursive=False):
        title = "".join(heading.stripped_strings)
        if heading.name == "h4":
            match = re.fullmatch(r"Comraich\s*Batch\s*No\.\s*(\d+)", title)
            batch = int(match[1]) if match else None
        elif batch is not None:
            author = title.rstrip(": ").strip()
            paragraphs = []
            for sibling in heading.find_next_siblings():
                if sibling.name in ("h4", "h5"):
                    break
                if sibling.name == "p":
                    paragraphs.append(" ".join(sibling.stripped_strings))
            body_text = " ".join(" ".join(paragraphs).split())
            if body_text:
                if (batch, author) in passages:
                    raise ValueError(f"{path.name}: 배치 {batch}의 {author} 서명이 두 번 나옵니다.")
                passages[batch, author] = body_text
    return language, editions, passages


def anchor_trial(blocks):
    # Keep the short source context in memory. The fixture stores no article excerpts.
    section = blocks[2, "HPN"]
    word = "apple"
    starts = [match.start() for match in re.finditer(r"\bapple\b", section)]
    assert len(starts) == 2
    assert re.search(r"\bapple\b", blocks[2, "Archer"], re.IGNORECASE)
    start = starts[0]
    end = start + len(word)
    prefix, suffix = section[start - 24:start], section[end:end + 24]

    def unique_position(text):
        needle = prefix + word + suffix
        first = text.find(needle)
        if first < 0 or text.find(needle, first + 1) >= 0:
            return None
        return first + len(prefix)

    assert unique_position(section) == start
    intro = "Editorial update. "
    shifted = intro + section
    assert shifted[start:end] != word and unique_position(shifted) == start + len(intro)
    assert unique_position(section[:start] + "pear" + section[end:]) is None
    assert unique_position(section + " " + section) is None
    print("배치 2 HPN 평에서 apple 두 곳을 구별했습니다. 앞문장 추가 후 재연결했고, 인용 수정·중복은 보류했습니다.")


def whisky_comparison(folder):
    editions = {}
    passages = {}
    for language in ("en", "de"):
        actual, editions[language], passages[language] = whisky_article(folder / f"{language}.html")
        assert actual == language
    assert editions["en"] == editions["de"] and editions["en"]["en"] != editions["en"]["de"]
    expected = {(batch, author) for batch in range(1, 5) for author in ("HPN", "Archer")}
    for language, blocks in passages.items():
        assert len(blocks) == len(expected) and set(blocks) == expected, (language, blocks)
    print("공식 번역 링크로 서로 연결된 페이지 2개에서 서명 문단 16개를 읽었습니다.")
    print("배치와 시음자를 대조하면 평은 8건입니다. 배치 2의 작성자는 HPN과 Archer입니다.")
    anchor_trial(passages["en"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html-dir", type=Path, help="Kilchomania 기사 영어판과 독일어판을 en.html, de.html로 저장한 폴더")
    args = parser.parse_args()
    wine_comparison()
    if args.html_dir:
        whisky_comparison(args.html_dir)
