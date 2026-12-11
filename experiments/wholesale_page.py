"""Inspect a page of a Provisions wholesale PDF using its printed column headings."""

import argparse
import re
from pathlib import Path


PACK_SIZE = re.compile(r"(?:^|\s)(\d+)\s+(\d*\.?\d+L)\s+\$")
VOLUME = re.compile(r"\d*\.?\d+L")


def matching_count(rows, lines):
    count = 0
    for code, name, pack, size, _, _ in rows:
        for line in lines:
            match = PACK_SIZE.search(line)
            if name in line and (not code or code in line) and match and match.groups() == (pack, size):
                count += 1
                break
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("page", type=int, help="printed PDF page position, starting at 1")
    parser.add_argument("--name", default="Loch Gorm", help="substring of product name to display")
    args = parser.parse_args()
    try:
        import pdfplumber
        from pypdf import PdfReader
    except ModuleNotFoundError as error:
        parser.error(f"이 PDF 실험에는 pypdf와 pdfplumber가 필요합니다 ({error.name}).")

    with pdfplumber.open(args.pdf) as document, args.pdf.open("rb") as source:
        if not 1 <= args.page <= len(document.pages):
            parser.error("페이지가 PDF 범위를 벗어납니다.")
        headers = [row for table in document.pages[0].extract_tables() for row in table if "COLA" in row]
        if len(headers) != 1:
            parser.error("첫 페이지에서 COLA 표 머리글을 하나로 정할 수 없습니다.")
        header = headers[0]
        start = header.index("COLA")
        if header[start:start + 5] != ["COLA", "", "Config", "Size", "Case Price"] or len(header) != start + 6:
            parser.error("이 실험에서 확인한 열 구성과 다릅니다.")
        rows = []
        for table in document.pages[args.page - 1].extract_tables():
            for row in table:
                if len(row) != len(header):
                    continue
                fields = [cell or "" for cell in row[start:]]
                _, name, pack, size, price, _ = fields
                if name and pack.isdigit() and VOLUME.fullmatch(size) and price.startswith("$"):
                    rows.append(fields)
        page = PdfReader(source).pages[args.page - 1]
        print(f"규격과 케이스 가격이 있는 행 {len(rows)}개")
        for mode in ("plain", "layout"):
            lines = page.extract_text(extraction_mode=mode).splitlines()
            print(f"pypdf {mode} · 표와 같은 병 수·용량을 읽은 행 {matching_count(rows, lines)}개")
        print(" | ".join(["COLA", "제품 표기", "병 수", "한 병 용량", "Case Price", header[-1]]))
        for row in rows:
            if args.name.casefold() in row[1].casefold():
                print(" | ".join(row))


if __name__ == "__main__":
    main()
