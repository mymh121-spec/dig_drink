"""Compare two official Kerala BEVCO price lists offline. Neither file is a stock feed."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re


# The coordinates and expected last serial refer to these two specific IMFL/BEER/WINE editions.
EDITIONS = {
    "6baa0ea029e38f874ffbf04ac955763a037f10ee6ea776c65d81f0771b4a26bc": ("24-Nov-26", 4414),
    "293d62ed5ea06275fbf28023492c4066663fa4a10c08862bcb91914d77438687": ("01-Dec-26", 4415),
}
SAMPLE = (11, 48, 66)
SAMPLE_DIGEST = {
    "24-Nov-26": "5050b61c0bba75cae03c1553981c05b7cda6fe732b89b255e358e798de53f133",
    "01-Dec-26": "d4e569dee8b023c52353d0af553eff325a2ab05c52e856d8378129f1b542ed54",
}


@dataclass(frozen=True)
class Listing:
    page: int
    serial: int
    code: str
    ml: int
    case_bottles: int
    warehouse_inr: Decimal
    shop_inr: Decimal

    @property
    def shop_per_100ml(self):
        return self.shop_inr * 100 / self.ml


def read_table(rows, page):
    def normalize(value):
        return " ".join((value or "").split())

    if (rows[0][-2:] != ["Selling Price at Warehouse", "Selling Price at FL1 Shop"]
            or [normalize(v) for v in rows[1][-2:]] != ["Before Tax Tax* After Tax"] * 2):
        raise ValueError(f"Unrecognized price columns on page {page}")
    for cells in rows[2:]:
        serial = cells[0] or ""
        if not serial.isdigit():
            continue
        ml, bottles, _proof = cells[3].split()
        _, _, warehouse = cells[6].split()
        _, _, retail = cells[7].split()
        row = Listing(page, int(serial), cells[1], int(ml), int(bottles), Decimal(warehouse), Decimal(retail))
        yield row, normalize(cells[2])


def read_words(doc, number, day):
    import pymupdf

    page = doc[number - 1]
    raw = page.get_text()
    if not all(x in raw for x in (day, "11-05-2026", "Selling Price at Warehouse", "Selling Price at FL1 Shop")):
        raise ValueError(f"Cannot identify the dated price columns on page {number}")
    rotation = page.rotation_matrix
    lines = defaultdict(list)
    serials = []
    for x0, y0, x1, y1, value, *_ in page.get_text("words"):
        box = pymupdf.Rect(x0, y0, x1, y1) * rotation
        center = (box.x0 + box.x1) / 2
        lines[round(box.y0)].append((center, box.y0, value))
        if 24 <= center < 49 and box.y0 > 65 and value.isdigit():
            serials.append((int(value), box.y0))
    for serial, top in serials:
        band = [w for k in range(round(top) - 2, round(top) + 3) for w in lines[k] if abs(w[1] - top) < 1.8]

        def field(left, right, pattern):
            values = [word for center, _, word in band if left <= center < right]
            if len(values) != 1 or not re.fullmatch(pattern, values[0]):
                raise ValueError(f"Ambiguous column on page {number}, serial {serial}")
            return values[0]

        yield Listing(number, serial, field(49, 97, r"[A-Z0-9]+"), int(field(425, 445, r"\d+")),
                      int(field(445, 465, r"\d+")), Decimal(field(677, 714, r"\d+\.\d{2}")),
                      Decimal(field(786, 824, r"\d+\.\d{2}")))


def extract(path, engine):
    digest = sha256(path.read_bytes()).hexdigest()
    if digest not in EDITIONS:
        raise ValueError("Use one of the two original BEVCO PDFs linked in the README.")
    day, count = EDITIONS[digest]
    rows, names = {}, {}

    def add(row):
        if row.code in rows or min(row.ml, row.case_bottles, row.shop_inr, row.warehouse_inr) <= 0:
            raise ValueError(f"Duplicate code or invalid price or size: {row.code}")
        rows[row.code] = row

    if engine == "pdfplumber":
        import pdfplumber
        with pdfplumber.open(path, pages=SAMPLE) as pdf:
            for page in pdf.pages:
                table, = page.extract_tables()
                for row, name in read_table(table, page.page_number):
                    add(row)
                    names[row.code] = name
    else:
        import pymupdf
        with pymupdf.open(path) as pdf:
            for number in range(1, len(pdf) + 1):
                for row in read_words(pdf, number, day):
                    add(row)
                if number in SAMPLE:
                    page = pdf[number - 1]
                    table, = page.find_tables().tables
                    for row, name in read_table(table.extract(), number):
                        assert rows[row.code] == row
                        names[row.code] = name
        assert len(rows) == count and {row.serial for row in rows.values()} == set(range(1, count + 1))
    assert {k for k, row in rows.items() if row.page in SAMPLE} == names.keys()
    sample_lines = [f"{rows[k]}|{names[k]}\n" for k in sorted(names)]
    sample_digest = sha256("".join(sample_lines).encode()).hexdigest()
    assert sample_digest == SAMPLE_DIGEST[day]
    print(f"{day}: {len(rows)} codes; {len(names)} sample rows, {sum(not n for n in names.values())} blank names; "
          f"sample SHA-256 {sample_digest}")
    return day, rows, names


def main(older, newer, engine, code):
    first, old, _ = extract(older, engine)
    second, new, names = extract(newer, engine)
    if (first, second) != ("24-Nov-26", "01-Dec-26"):
        raise ValueError("Supply the November list first, then the December list.")
    common = old.keys() & new.keys()
    moved = sum(old[k].serial != new[k].serial for k in common)
    same_size = {k for k in common if old[k].ml == new[k].ml and old[k].case_bottles == new[k].case_bottles}
    changes = sum(old[k].shop_inr != new[k].shop_inr for k in same_size)
    scope = "pages 11, 48, 66 only" if engine == "pdfplumber" else "entire reports"
    print(f"{scope}: shared {len(common)}; same size/pack {len(same_size)}; changed serial {moved}; "
          f"changed FL1 price for same size/pack {changes}; "
          f"only in later selection {sorted(new.keys() - old.keys())}; "
          f"only in earlier selection {sorted(old.keys() - new.keys())}")
    if engine == "pymupdf":
        assert (len(common), len(same_size), moved, changes) == (4414, 4414, 3221, 0)
        assert new.keys() - old.keys() == {"12272091Q"} and not old.keys() - new.keys()
        assert (old["13272143S"].page, new["13272143S"].page) == (48, 49)
    # This price search uses only directly named items on the visually checked Amrut page.
    rum = [new[k] for k, name in names.items() if new[k].page == 11 and new[k].ml == 750
           and re.search(r"\bRUM\b", name)]
    counts = [sum(r.shop_inr <= limit for r in rum) for limit in (2199, 2200)]
    assert counts == [5, 8]
    print(f"Amrut supplier p11, directly named 750 mL rum: INR 2,199 or less {counts[0]}, INR 2,200 or less {counts[1]}.")
    if code not in new:
        raise ValueError("Code outside the extracted pages.")
    row = new[code]
    name = names.get(code, "(name not inspected)") or "(name cell empty)"
    print(f"{code} | {name} | Kerala FL1, INR {row.shop_inr} per {row.ml} mL bottle | "
          f"INR {row.shop_per_100ml:.2f}/100 mL | warehouse INR {row.warehouse_inr}/{row.case_bottles} bottles | "
          f"published {second}, page {row.page} | local shop stock unknown")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("november", type=Path)
    cli.add_argument("december", type=Path)
    cli.add_argument("--engine", choices=("pymupdf", "pdfplumber"), default="pymupdf",
                     help="PyMuPDF checks all pages; pdfplumber independently checks pages 11, 48 and 66")
    cli.add_argument("--code", default="120130913")
    args = cli.parse_args()
    main(args.november, args.december, args.engine, args.code)
