"""Audit MFDS product reports and ingredient records without opening a personal notebook."""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import urlopen

from catalog import load_catalog
from drink_request import recommend
from notebook import label_key
from retailers import retailer_links


SAMPLE_TERMS = ("솔송주", "안동소주", "문배술", "감홍로")
SAMPLE_IDS = ("201300160657", "201300160653", "200600150571")
API = "https://openapi.foodsafetykorea.go.kr/api/sample/"
COMMON = ("PRDLST_REPORT_NO", "LCNS_NO", "PRDLST_NM", "BSSH_NM", "PRDLST_DCNM")
FIELDS = {"I1250": COMMON + ("PRODUCTION", "LAST_UPDT_DTM"),
          "C002": COMMON + ("RAWMTRL_NM", "RAWMTRL_ORDNO", "CHNG_DT")}


def read_rows(payload, db, service_name="I1250"):
    service = payload.get(service_name, payload)
    code = service.get("RESULT", {}).get("CODE")
    if code == "INFO-200":
        return []
    if code != "INFO-000" or not isinstance(service.get("row"), list):
        raise ValueError(f"{service_name} 응답 확인 필요 · {code}")
    rows = service["row"]
    fields = FIELDS[service_name]
    columns = ", ".join(f"json_extract(value, '$.{field}')" for field in fields)
    values = db.execute(f"SELECT {columns} FROM json_each(?, '$.row') ORDER BY key",
                        (json.dumps(service, ensure_ascii=False),)).fetchall()
    assert values == [tuple(row.get(field) for field in fields) for row in rows]
    if any(not isinstance(row.get("PRDLST_REPORT_NO"), str) or not row["PRDLST_REPORT_NO"] for row in rows):
        raise ValueError("문자열 품목제조번호 필요")
    return rows


def maker_key(value):
    # Only legal forms seen in the two bundled traditional-drink records.
    return re.sub(r"농업회사법인|주식회사|\(주\)|\s+", "", label_key(value))


def shortlist(product, reports):
    names = {label_key(n) for n in (product.korean_name, *product.aliases)}
    return [row for row in reports
            if label_key(row.get("PRDLST_NM") or "") in names
            and maker_key(row.get("BSSH_NM") or "") == maker_key(product.producer)
            and label_key(row.get("PRDLST_DCNM") or "").replace(" ", "") == label_key(product.category).replace(" ", "")]


def exercise_shortlist(product):
    first = {"PRDLST_NM": "솔송주", "BSSH_NM": product.producer, "PRDLST_DCNM": "약주", "PRDLST_REPORT_NO": "001"}
    second = dict(first, PRDLST_REPORT_NO="002")
    rows = [first, second, dict(first, BSSH_NM="시험 제조사"), dict(first, PRDLST_DCNM="리큐르"),
            dict(first, BSSH_NM=None)]
    assert shortlist(product, rows) == [first, second]


def reported_identity(row):
    fields = ("PRDLST_REPORT_NO", "LCNS_NO", "PRDLST_NM", "PRDLST_DCNM")
    key = tuple(row.get(field) for field in fields)
    return key if all(isinstance(value, str) and value.strip() for value in key) else None


def exercise_errors(db):
    assert read_rows({"I1250": {"RESULT": {"CODE": "INFO-200"}}}, db) == []
    for result in ({"RESULT": {"CODE": "INFO-310"}},
                   {"I1250": {"RESULT": {"CODE": "INFO-110"}}},
                   {"I1250": {"RESULT": {"CODE": "INFO-000"}}}):
        try:
            read_rows(result, db)
        except ValueError:
            continue
        raise AssertionError("error or malformed response treated as no matches")
    sample = {"PRDLST_REPORT_NO": "00123", "PRODUCTION": "예"}
    [row] = read_rows({"I1250": {"row": [sample], "RESULT": {"CODE": "INFO-000"}}}, db)
    assert row == sample
    reference = dict(sample, LCNS_NO="012", PRDLST_NM="예시", PRDLST_DCNM="약주")
    assert reported_identity(sample) is None
    for changed in (dict(reference, LCNS_NO="013"), dict(reference, PRDLST_REPORT_NO="00124"),
                    dict(reference, PRDLST_NM="예시 40"), dict(reference, PRDLST_DCNM="리큐르")):
        assert reported_identity(changed) != reported_identity(reference)


def summarize(payloads):
    products = load_catalog()
    [solsong] = recommend(products, "솔잎을 넣은 약주 찾아줘").products
    assert solsong.catalog_id == "solsongju-13"
    exercise_shortlist(solsong)
    report_rows = []
    ingredient_rows = []
    with closing(sqlite3.connect(":memory:")) as db:
        exercise_errors(db)
        for source, payload in payloads:
            if "C002" in payload:
                ingredient_rows.extend(read_rows(payload, db, "C002"))
                continue
            rows = read_rows(payload, db)
            print(f"{source}: {len(rows)}행, 제조업소 {len({r['LCNS_NO'] for r in rows})}곳")
            report_rows.extend(rows)
    print(f"SQLite {sqlite3.sqlite_version}, 품목번호 {len({r['PRDLST_REPORT_NO'] for r in report_rows})}개, "
          f"생산종료여부 {dict(Counter(r.get('PRODUCTION') for r in report_rows))}")
    for product in (solsong, next(p for p in products if p.catalog_id == "gamhongro-40")):
        naver = next(link.url for link in retailer_links(product) if link.name == "네이버")
        query = parse_qs(urlsplit(naver).query)["query"][0]
        matches = shortlist(product, report_rows)
        ids = sorted({r["PRDLST_REPORT_NO"] for r in matches})
        print(f"{product.korean_name}: 판매처 검색어 '{query}', 신고 품목 후보 {ids}")
    # Require both identifiers, then check the reported name and type before showing ingredients.
    known = {reported_identity(row) for row in report_rows}
    known.discard(None)
    for item in ingredient_rows:
        if reported_identity(item) in known:
            print(f"C002 {item['PRDLST_REPORT_NO']} {item['PRDLST_NM']} ({item['CHNG_DT']}) · {item['RAWMTRL_NM']}")
        else:
            print(f"C002 {item['PRDLST_REPORT_NO']} · 품목 대조 필요")


def fetch_samples():
    for term in SAMPLE_TERMS:
        with urlopen(API + "I1250/json/1/5/PRDLST_NM=" + quote(term), timeout=15) as reply:
            yield term, json.load(reply)
    for report_id in SAMPLE_IDS:
        with urlopen(API + "C002/json/1/5/PRDLST_REPORT_NO=" + report_id, timeout=15) as reply:
            yield report_id, json.load(reply)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--public-sample", action="store_true", help="request four public names and three public IDs")
    group.add_argument("--files", nargs="+", type=Path, help="replay saved I1250 and C002 JSON responses offline")
    args = parser.parse_args()
    payloads = fetch_samples() if args.public_sample else (
        (path.name, json.loads(path.read_text(encoding="utf-8-sig"))) for path in args.files)
    summarize(payloads)
