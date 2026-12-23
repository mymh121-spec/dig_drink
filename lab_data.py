"""Data-only, versioned local export. No note labels, free text, file names or database IDs."""

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from notebook import PERCEPTION, PREFERENCE
from product_data import FIELDS, REVIEW, ProductFact
from sensory import IRRITANTS, TERMS, Sensation


@dataclass(frozen=True, slots=True)
class LabSample:
    category: str | None
    batch_group: int | None
    observations: tuple[Sensation, ...]
    facts: tuple[ProductFact, ...] = ()


_VALUES = {
    "term": TERMS,
    "stage": ("향", "맛", "질감", "여운", "미구분"),
    "perceived": (*PERCEPTION, "응답 혼재"),
    "preference": (*PREFERENCE, "응답 혼재"),
    "intensity": (None, "강함", "보통", "약함"),
    "weight": (None, "가벼움", "중간", "무거움"),
    "duration": (None, "긺", "짧음"),
    "source": ("메모", "직접 평가", "메모+직접 평가"),
}
_CATEGORIES = (None, "맥주", "위스키", "럼", "진", "리큐르", "약주", "와인", "일반 증류주")


def _observation(row):
    # Explicit allowlist: adding a field to the parser must not silently widen the export.
    if type(row) is not Sensation:
        raise ValueError("시음 항목 형식을 확인해 주세요.")
    item = {}
    for field, values in _VALUES.items():
        value = getattr(row, field)
        if value not in values:
            raise ValueError("등록되지 않은 시음 항목입니다.")
        item[field] = value
    for field, maximum in (("intensity_5", 5), ("preference_5", 5), ("duration_seconds", 999)):
        value = getattr(row, field)
        if value is not None and (type(value) is not int or not 0 <= value <= maximum):
            raise ValueError("시음 수치의 범위를 확인해 주세요.")
        item[field] = value
    return item


def _numbered(samples):
    groups = {}
    for number, sample in enumerate(samples, 1):
        if type(sample) is not LabSample or sample.category not in _CATEGORIES:
            raise ValueError("시료 형식을 확인해 주세요.")
        batch = sample.batch_group
        if batch is not None:
            if type(batch) is not int:
                raise ValueError("배치 형식을 확인해 주세요.")
            batch = groups.setdefault(batch, len(groups) + 1)
        yield number, batch, sample


def _sensory_item(row):
    item = _observation(row)
    # JSON v1 has no quality column. Do not carry a disputed irritation into
    # the cause analysis as an unqualified detection. CSV retains both fields.
    if row.term in IRRITANTS and row.quality in ("상충", "확인 필요") and row.perceived == "느꼈음":
        item["perceived"] = "응답 혼재" if row.quality == "상충" else "잘 모르겠음"
    return item


def lab_payload(samples, *, demo=False, draft=False):
    rows = []
    for number, batch, sample in _numbered(samples):
        if not sample.observations:
            raise ValueError("추출한 항목이 없는 시음은 제외해 주세요.")
        rows.append({"sample": number, "batch_group": batch, "category": sample.category,
                     "observations": [_sensory_item(o) for o in sample.observations]})
    if not rows:
        raise ValueError("내보낼 시음을 선택해 주세요.")
    return {"schema": "dig_drink.sensory.v1", "demo": bool(demo), "draft": bool(draft), "samples": rows}


def format_payload(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def lab_json(samples, *, demo=False, draft=False):
    return format_payload(lab_payload(samples, demo=demo, draft=draft))


_CSV_COLUMNS = ("schema", "demo", "draft", "sample", "batch_group", "row_type", "category", "term", "stage",
                "perceived", "preference", "intensity", "intensity_5", "preference_5", "weight", "duration",
                "duration_seconds", "source", "quality", *(key for key in FIELDS if key != "category"),
                *(key + suffix for key in FIELDS for suffix in ("_source", "_status")))


def csv_rows(samples, *, demo=False, draft=False):
    """One row per descriptor. Keep product-only samples without inventing a tasting."""
    for number, batch, sample in _numbered(samples):
        base = dict(schema="dig_drink.analysis.v1", demo=int(bool(demo)), draft=int(bool(draft)),
                    sample=number, batch_group=batch, category=sample.category)
        for fact in sample.facts:
            if type(fact) is not ProductFact or fact.field + "_status" in base:
                raise ValueError("제품 항목 형식을 확인해 주세요.")
            fact.validate()
            base[fact.field] = None if fact.status in REVIEW else fact.display
            base[fact.field + "_source"] = " | ".join(fact.sources)
            base[fact.field + "_status"] = fact.status
        if not sample.observations:
            if not sample.facts:
                raise ValueError("추출할 항목이 없습니다.")
            yield dict(base, row_type="product")
        for observation in sample.observations:
            item = _observation(observation)
            yield dict(base, row_type="observation", quality=observation.quality, **item)


def lab_csv(samples, *, demo=False, draft=False):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=_CSV_COLUMNS)
    writer.writeheader()
    count = 0
    for row in csv_rows(samples, demo=demo, draft=draft):
        writer.writerow(row)
        count += 1
    if not count:
        raise ValueError("내보낼 시음을 선택해 주세요.")
    return output.getvalue()


def save_samples(directory, samples, *, demo=False, draft=False, as_csv=False):
    render = lab_csv if as_csv else lab_json
    data = render(samples, demo=demo, draft=draft)
    directory = Path(directory).resolve()
    if directory.is_relative_to(Path(__file__).resolve().parent) or directory.drive.startswith("\\\\"):
        raise ValueError("저장소 밖의 이 PC 전용 폴더를 사용해 주세요.")
    directory.mkdir(exist_ok=True, parents=True)
    suffix = ".dig-drink-lab.csv" if as_csv else ".dig-drink-lab.json"
    with NamedTemporaryFile("w", prefix="tasting-", suffix=suffix, dir=directory, newline="",
                            encoding="utf-8-sig" if as_csv else "utf-8", delete=False) as output:
        output.write(data)
    return Path(output.name)
