"""Local, evidence-backed discovery from tasting notes and observed bottle prices."""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from catalog import Product, catalog_key, price_edition_key
from notebook import Note, RecipeSource, import_key_for, notes_from_markdown, tasting_response


@dataclass
class Tasting:
    note: Note
    source: str
    key: str | None = None
    feedback: list = field(default_factory=list)
    note_id: int | None = None
    linked_product: Product | None = None

    @property
    def recipe_source(self):
        note = self.note
        lines = [f"{note.tasted_on} · {note.edition or '출시판 미확인'} · {self.source}"]
        if self.note_id is not None:
            key = f"note:{self.note_id}"
            lines[0] += f" · 기록 {self.note_id}번"
        else:
            fields = (import_key_for(note), note.edition, note.conditions)
            key = "journal:" + hashlib.sha256("\0".join(fields).encode("utf-8")).hexdigest()
        if note.conditions:
            lines.append("시음 조건 · " + note.conditions)
        lines.append(note.body)
        lines.extend(f"향미 피드백 · {term} · {perceived} · {preference}" for term, perceived, preference in self.feedback)
        if self.linked_product:
            public = self.linked_product.recipe_source
            lines.extend(("", f"연결한 제품 · {public.name} · {public.kind} (제품 전체 기준)", public.summary))
            return RecipeSource(key, note.drink, f"내 시음 기록 + {public.kind}", public.url, "\n".join(lines))
        return RecipeSource(key, note.drink, "내 시음 기록", "", "\n".join(lines))


def read_journal(path: Path):
    raw = path.read_bytes()
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        text = raw.decode('utf-16')
    else:
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('cp949')
    if path.suffix.lower() == ".md":
        return notes_from_markdown(text)
    if path.suffix.lower() != ".txt":
        raise ValueError(f"지원하지 않는 확장자입니다 ({path.name}).")
    stem = re.sub(r"\.txt의 사본$", "", path.stem, flags=re.I)
    match = re.fullmatch(r"(.+?)_(\d{6})_\d{6}", stem)
    name = match[1].strip() if match else stem
    day = datetime.strptime("20" + match[2], "%Y%m%d").date().isoformat() if match else "2026-12-01"
    lines = text.strip().splitlines()
    if lines and (lines[0].strip() == name or name.lower() == "notes"):
        name = lines.pop(0).strip()
    body = "\n".join(lines).strip()
    return [Note(day, name, body)] if body else []


def history(book, *, note_id=None, skipped_files=None):
    by_id = {}
    imported = set()
    for ident, day, name, body, edition, original, key, descriptor, perceived, preference, conditions in book.discovery_history(note_id):
        if ident not in by_id:
            by_id[ident] = Tasting(Note(day, name, body, edition, conditions), "앱 시음 기록", key, note_id=ident)
            if original:
                imported.add(original)
        if descriptor:
            by_id[ident].feedback.append((descriptor, perceived, preference))
    records = list(by_id.values())
    if note_id is not None:
        return records
    def identity(note):
        return note.tasted_on, name_key(note.drink), " ".join(note.body.split()), note.edition, note.conditions
    seen = {identity(r.note) for r in records}
    for path in book.recommendation_files():
        source = path.name
        if path.suffix.lower() == ".txt" and not re.search(r"_\d{6}_\d{6}(?:\.txt의 사본)?$", path.stem):
            source += " (파일명에 날짜가 없어 기본일 적용)"
        try:
            notes = read_journal(path)
        except (OSError, ValueError):
            if skipped_files is None:
                raise
            skipped_files.append(path.name)
            continue
        for note in notes:
            fingerprint = identity(note)
            if fingerprint not in seen and (not imported or import_key_for(note) not in imported):
                seen.add(fingerprint)
                records.append(Tasting(note, source))
    return records


def name_key(value):
    return "".join(c for c in catalog_key(value) if c.isalnum())


_ALIASES = {
    "시트러스": "감귤", "귤껍질": "감귤", "피티드": "피트", "훈연": "스모키",
    "건과일": "말린과일", "초콜렛": "초콜릿", "다크초콜렛": "다크초콜릿",
    "달콤함": "단맛", "달달함": "단맛", "달달": "단맛", "달콤": "단맛",
}
_LIKE = re.compile(r"좋(?:았|다|음|아|고|은데|네요|더라|습니다)|맛있|맛잇|재구매\s*의사\s*있|다시\s*먹을\s*만|내\s*취향")
_DISLIKE = re.compile(r"불호|싫|별로|아쉽|아쉬|물린|안\s*(?:삼|사|먹)|재구매.{0,6}없|맛없|좋지\s*않|안\s*좋아|좋아하지\s*않|맛있지\s*않")
_UNCERTAIN = re.compile(r"않|아니|아님|없|못\s*느|안\s*느|덜\s*나|좋겠|좋았을|좋을\s*것|싶|\?")
_NOT_PERCEIVED = re.compile(r"(?:못|안)\s*(?:찾|느끼|느꼈|느껴|맡|났|나서)|(?:찾|느끼|맡|나|느껴지)지(?:는)?\s*(?:못|않)")
_OTHER_SPEAKER = re.compile(r"(?:친구|동행|평론가|리뷰어)(?:는|은|가|이)|(?:리뷰|시음평|생산자\s*설명)(?:에서|에는|에선|에\s*따르)")
_SELF = re.compile(r"(?:^|[\s,])(?:나는|난|내가|내게는|나한테는|저는|제가)(?=\s|$)")
_CLAUSE_END = re.compile(r"(?P<contrast>반면|그런데|다만)|(?P<comma>[,，])|"
                         r"(?:지만|는데|은데|인데|한데|으나|(?:았|었|였|했|됐|났|있|없|나|좋|싫|느껴지|강하|약하|진하)고)(?=[\s,，]|$)|"
                         r"[\n;!。?]+|\.(?!\d)")
_SCORE = re.compile(r"(?<![\d./])([0-4](?:\.\d)?|5(?:\.0)?)\s*/\s*5(?![\d./])")
_STANDALONE = re.compile(r"(?:재구매\s*의사(?:\s*있\S*)?|맛있\S*|좋았\S*|[0-5](?:\.\d)?\s*/\s*5)[\s\d./]*")


def flavor_key(term):
    key = name_key(term)
    return _ALIASES.get(key, key)


def _flavor_pattern(products):
    terms = {catalog_key(t) for p in products for t in p.flavor_tags}
    keys = {flavor_key(t) for t in terms}
    terms.update(keys)
    terms.update(alias for alias, key in _ALIASES.items() if key in keys)
    ordered = sorted(filter(None, terms), key=lambda t: (-len(t), t))
    variants = [r"\s*".join(re.escape(word) for word in term.split()) for term in ordered]
    if not variants:
        return None
    suffix = (r"(?=(?:향미|향기?|맛|껍질|류)?(?:으로는|에서는|으로|처럼|에서|에는|에도|까지|하고|"
              r"해서|하다|하게|함|한|은|는|이|가|을|를|에|와|과|도|만|의|로)?(?!\w))")
    return re.compile(r"(?<!\w)(?:" + "|".join(variants) + ")" + suffix)


def _clause_spans(body):
    start = 0
    for stop in _CLAUSE_END.finditer(body):
        left = body[start:stop.start()]
        if stop.lastgroup == "comma" and not (_LIKE.search(left) or _DISLIKE.search(left) or
                re.search(r"났다|있다|없다|느꼈다|보통|무난|미묘|못\s*찾", left)):
            continue  # Keep descriptor lists such as '사과, 배 향이 좋았다' together.
        end = stop.start() if stop.lastgroup == "contrast" else stop.end()
        if body[start:end].strip():
            yield start, end
        start = stop.end()
    if body[start:].strip():
        yield start, len(body)


def signed_passages(body):
    previous = None
    other_speaker = False
    for start, end in _clause_spans(body):
        clause = body[start:end].strip()
        if _SELF.search(clause):
            other_speaker = False
        if _OTHER_SPEAKER.search(clause):
            other_speaker = True
        if other_speaker:
            other_speaker = not body[start:end].rstrip(" \t").endswith((".", "!", "?", "。", "\n", ";"))
            previous = None
            continue
        rating = _SCORE.search(clause.rstrip(".!?。"))
        score = float(rating[1]) if rating else None
        negative = bool(_DISLIKE.search(clause)) or (score is not None and score <= 2)
        if "?" in clause or _NOT_PERCEIVED.search(clause) or re.search(r"싫지(?:는)?\s*않|싫어하지\s*않|나쁘지\s*않", clause):
            previous = None
            continue
        if _UNCERTAIN.search(clause) and not negative:
            previous = None
            continue
        positive = bool(_LIKE.search(_DISLIKE.sub("", clause))) or (score is not None and score >= 4)
        if negative and positive:
            previous = None
            continue
        if positive or negative:
            if previous is not None and _STANDALONE.fullmatch(clause.rstrip(".!。")):
                start = previous
            yield bool(positive), body[start:end].strip(), rating is not None
            previous = None
        else:
            previous = start if not re.search(r"\n\s*\n", body[start:end]) else None


@dataclass(frozen=True)
class Reason:
    tasting: Tasting
    term: str
    passage: str
    positive: bool
    bottle_rating: bool = False


@dataclass
class Suggestion:
    product: Product
    reasons: list[Reason]
    release_count: int = 0
    ungrouped_count: int = 0
    context: list = field(default_factory=list)

    def matching_terms(self):
        return tuple(dict.fromkeys(r.term for r in self.reasons if r.positive))

    def evidence_text(self):
        grouped = defaultdict(list)
        for reason in self.reasons:
            grouped[id(reason.tasting)].append(reason)
        lines = [f"선호 계산에 쓴 시음 {len(grouped)}회 · 확인한 출시판 {self.release_count}개 · "
                 f"판을 묶지 않은 시음 {self.ungrouped_count}회"]
        if len(grouped) > self.release_count + self.ungrouped_count:
            lines.append("같은 제품·출시판의 재시음은 평가를 평균해 한 번 반영했습니다.")
        for reasons in grouped.values():
            record = reasons[0].tasting
            note = record.note
            parts = [f"{note.tasted_on} · {note.drink} · {note.edition or '출시판 미확인'}",
                     "시음 조건 · " + (note.conditions or "미기록")]
            for reason in reasons:
                label = "선호 근거" if reason.positive else "엇갈린 근거"
                if reason.bottle_rating:
                    label += " (시음 전체 평점과 함께 기록한 향미)"
                parts.append(f"{label} · {reason.term} · {reason.passage.splitlines()[0]}")
            parts.extend([note.body, "기록 위치 · " + record.source])
            lines.append("\n".join(parts))
        for note, term, perceived, preference in self.context:
            lines.append(f"선호 계산 제외 · {term} · {perceived} · {preference}\n"
                         f"{note.tasted_on} · {note.drink} · {note.edition or '출시판 미확인'} · "
                         f"{note.conditions or '조건 미기록'}\n{note.body}")
        return "\n\n".join(lines)


def _release_group(record, sources):
    if not record.key or not record.note.edition:
        return None
    edition = price_edition_key(sources.get(record.key), record.note.edition)
    if edition and all(kind in ("batch", "cask", "vintage") for kind, _ in edition):
        return record.key, edition
    return None


def _score(reasons, groups):
    # One net vote per tasting, then one mean per identifiable release.
    votes = defaultdict(set)
    for reason in reasons:
        votes[id(reason.tasting)].add(1 if reason.positive else -1)
    releases = defaultdict(list)
    singles = []
    for record_id, signs in votes.items():
        group = groups[record_id]
        if group is None:
            singles.append(sum(signs))
        else:
            releases[group].append(sum(signs))
    total = sum(singles) + sum(Fraction(sum(v), len(v)) for v in releases.values())
    return total, len(releases), len(singles)


def discover(products, records, *, catalog=None):
    products = tuple(products)
    records = tuple(records)
    sources = {p.key: p for p in (catalog if catalog is not None else products)}
    groups = {id(r): _release_group(r, sources) for r in records}
    seen_keys = {record.key for record in records if record.key}
    seen_names = set()
    for record in records:
        if record.key:
            continue
        note = record.note
        seen_names.add(name_key(note.drink))
        if note.edition:
            seen_names.add(name_key(note.drink + note.edition))
        basic_name = re.sub(r"\s*[(\[]?\s*(?:(?:빈티지\s*)?(?:19|20)\d{2}(?:년(?:판)?)?|(?:배치|batch|캐스크|cask)\s*#?\s*[\d/]+)\s*[)\]]?$",
                            "", note.drink, flags=re.I)
        seen_names.add(name_key(basic_name))
    candidates = [p for p in products if p.key not in seen_keys
                  and not any(name_key(n) in seen_names for n in (p.name, p.korean_name, *p.aliases))]
    pattern = _flavor_pattern(candidates)
    signals = []
    context = []
    for record in records:
        explicit = defaultdict(list)
        for feedback in record.feedback:
            explicit[flavor_key(feedback[0])].append(feedback)
        for key, entries in explicit.items():
            perceived = tasting_response(row[1] for row in entries)
            preference = tasting_response(row[2] for row in entries)
            if perceived in ("느꼈음", "미평가") and preference in ("좋았음", "아쉬웠음"):
                signals.append((key, Reason(record, entries[0][0], f"향미 피드백 · {perceived} · {preference}\n{record.note.body}",
                                            preference == "좋았음")))
            else:
                context.append((key, (record.note, entries[0][0], perceived, preference)))
        if pattern:
            for positive, passage, bottle_rating in signed_passages(record.note.body):
                terms = dict.fromkeys(flavor_key(m[0]) for m in pattern.finditer(catalog_key(passage)))
                for key in terms:
                    if key not in explicit:
                        signals.append((key, Reason(record, key, passage, positive, bottle_rating)))
    ranked = []
    for product in candidates:
        tags = {flavor_key(t) for t in product.flavor_tags}
        reasons = [r for k, r in signals if k in tags]
        score, releases, singles = _score(reasons, groups)
        if score > 0:
            extras = [row for k, row in context if k in tags]
            ranked.append((score, Suggestion(product, reasons, releases, singles, extras)))
    return [suggestion for _, suggestion in sorted(ranked, key=lambda item: -item[0])]


DISCOVERY = re.compile(r"(?:(?:아직\s*)?안\s*(?:마셔\s*본|마신|먹어\s*본|먹은)|"
                       r"(?:아직\s*)?(?:마셔\s*본\s*적\s*없는|마셔\s*보지\s*않은|마시지\s*않은)|"
                       r"처음\s*마실|새로운\s*(?=술)|"
                       r"내\s*(?:로컬\s*)?(?:시음\s*)?기록(?:을?\s*보고|으로|을?\s*바탕으로|에\s*맞는))")
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_MONEY = rf"((?:{_NUMBER}\s*[만천백십]\s*)+(?:{_NUMBER}\s*원|원)?|{_NUMBER}(?:\s*원)?)"
_WON_UNITS = {"만": 10000, "천": 1000, "백": 100, "십": 10, "원": 1}


def _read_won(amount, shared_unit="원"):
    parts = re.findall(rf"({_NUMBER})\s*([만천백십원]?)", amount)
    total = Decimal(0)
    previous = None
    for number, unit in parts:
        number = Decimal(number.replace(",", ""))
        factor = _WON_UNITS[unit or (shared_unit if number < 1000 else "원")]
        if previous is not None and factor >= previous:
            raise ValueError("예산 금액의 만, 천, 백, 십 단위를 큰 순서로 적어 주세요.")
        total += number * factor
        previous = factor
    if total != int(total):
        raise ValueError("예산은 1원 단위로 입력해 주세요.")
    return int(total)


def budget_query(text):
    """Return the remaining request and inclusive minimum/maximum in KRW."""
    ranges = list(re.finditer(_MONEY + r"\s*(?:~|～|부터|에서)\s*" + _MONEY + r"(?:\s*까지)?", text))
    span = next((r for r in ranges if re.search(r"[만천백십원]", r[1] + r[2])), None)
    singles = re.finditer(_MONEY + r"\s*(이하|이내|미만|이상|초과|대|까지)", text)
    single = next((r for r in singles if re.search(r"[만천백십원]", r[1])), None)
    budget = re.search(r"예산(?:은|이)?\s*" + _MONEY, text)
    if span:
        first, last = span.groups()
        units = re.findall(r"[만천백십원]", first + last)
        low, high = _read_won(first, units[0]), _read_won(last, units[0])
        match = span
    elif single:
        amount, bound = single.groups()
        value = _read_won(amount)
        low, high = 0, None
        if bound == "대":
            digits = str(value)
            step = 10 ** (len(digits) - len(digits.rstrip("0"))) if value else 1
            last_unit = re.search(r"([만천백십])\s*원?\s*$", amount)
            if last_unit:
                step = min(step, _WON_UNITS[last_unit[1]])
            low, high = value, value + step - 1
        elif bound in ("이상", "초과"):
            low = value + (bound == "초과")
        else:
            high = value - (bound == "미만")
        match = single
    elif budget and re.search(r"[만천백십원]", budget[1]):
        low, high = 0, _read_won(budget[1])
        match = budget
    else:
        if ranges and not re.match(r"\s*(?:년|도|%|m[lL]|병|잔|개|번)", text[ranges[0].end():]):
            raise ValueError("예산 단위를 원 또는 만원으로 적어 주세요.")
        return text, None
    if high is not None and low > high:
        raise ValueError("예산 범위의 시작 금액과 끝 금액을 확인해 주세요.")
    tail = re.sub(r"^(?:으로|로|인)(?=\s|$)", "", text[match.end():])
    before = re.sub(r"(?:한|1)\s*병(?:에|당)?\s*$", "", text[:match.start()])
    remaining = (before + " " + tail).strip()
    return re.sub(r"예산(?:은|이|으로)?", "", remaining).strip(), (low, high)


def combined_budget(text, prior=None):
    """Intersect consecutive limits before testing any single bottle offer."""
    bounds = prior
    while True:
        text, new = budget_query(text)
        if new is None:
            return text, bounds
        low, high = new
        if bounds is not None:
            low = max(low, bounds[0])
            high = min((n for n in (high, bounds[1]) if n is not None), default=None)
        if high is not None and high < max(low, 1):
            raise ValueError("앞선 예산과 겹치는 금액이 없습니다. ‘예산 7만원’처럼 새 예산을 알려 주세요.")
        bounds = low, high


def budget_label(bounds):
    low, high = bounds
    if high is None:
        return f"{low:,}원 이상"
    return f"{low:,}~{high:,}원" if low else f"{high:,}원 이하"


def in_budget(product, bounds, today: date):
    if bounds is None:
        return True
    return any(quote.fits_budget(bounds, today) for quote in product.observed_prices)
