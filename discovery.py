"""Local, evidence-backed discovery from tasting notes and observed bottle prices."""

import hashlib
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from catalog import Product, UnitBudget, catalog_key, catalog_profiles, price_edition_key
from lab_data import LabSample
from notebook import Note, RecipeSource, import_key_for, label_key, notes_from_markdown, tasting_response, tasting_revision
from product_data import matching_release, product_facts
from sensory import requested_terms
from taste_profile import Recommendation, Signal, rank
from taste_reading import BOTTLE, ScopeIndex, interpret, level_opinion


def _requested_flavors(products, request):
    """Limit custom names to flavor terms that also occur in the user's request."""
    terms = {tag for p in products for tag in p.flavor_tags if tag in request}
    terms.update(requested_terms(request))
    for match in re.finditer(r"(?<![가-힣])([가-힣]{1,10})(\s*)(향|맛)(?=[은는이가을를과와도\s,.]|$)", request):
        terms.add(match[0])
        if match[2]:
            terms.add(match[1])
    return terms


@dataclass(repr=False)
class Tasting:
    note: Note
    source: str
    key: str | None = None
    feedback: list = field(default_factory=list)
    note_id: int | None = None
    linked_product: Product | None = None
    decisions: dict = field(default_factory=dict)

    @property
    def day(self):
        if "기본일 적용" in self.source or len(self.note.tasted_on) != 10:
            return None
        return date.fromisoformat(self.note.tasted_on)

    def recipe_reference(self, vocabulary, linked_product=None, *, index=None):
        """Keep only local picker metadata and known terms, never a copy of the journal."""
        note = self.note
        if self.note_id is not None:
            key = f"note:{self.note_id}"
            source = f"앱 기록 {self.note_id}번"
        else:
            fields = (import_key_for(note), note.edition, note.conditions)
            key = "journal:" + hashlib.sha256("\0".join(fields).encode("utf-8")).hexdigest()
            source = "연결한 기록 파일" + (" (기본일 적용)" if "기본일 적용" in self.source else "")
        terms = []
        if vocabulary:
            reading = interpret(self, index or ScopeIndex([linked_product] if linked_product else []))
            terms.extend(item.term for item in reading.observations
                         if item.perceived == "느꼈음")
            # Preserve custom expressions without adding back a negated known descriptor.
            custom = [term for term, perceived, _ in self.feedback if perceived == "느꼈음"]
            custom.extend(re.findall(r"(?<![가-힣])([가-힣]{1,10}(?:향|맛))(?=[은는이가을를과와도\s,.]|$)", reading.body))
            terms.extend(term for term in custom if term in vocabulary and not requested_terms(term))
        tags = tuple(dict.fromkeys(term for term in terms if term in vocabulary))
        label = TastingLabel(note.drink, note.tasted_on, note.edition)
        return RecipeReference(label, self.note_id, source, key, tags, linked_product or self.linked_product)

    def reference_for_goal(self, goal):
        products = (self.linked_product,) if self.linked_product else ()
        return self.recipe_reference(_requested_flavors(products, goal))

    @property
    def recipe_source(self):
        return self.recipe_reference(()).recipe_source


@dataclass(frozen=True, slots=True, repr=False)
class TastingLabel:
    drink: str
    tasted_on: str
    edition: str


@dataclass(frozen=True, slots=True, repr=False)
class LocalPreview:
    """The label and note ID are only for selecting a sample in the local viewer."""
    label: TastingLabel
    note_id: int | None
    sample: LabSample
    references: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True, slots=True, repr=False)
class RecipeReference:
    """Local selection and provenance only. Never pass this label to external helpers."""
    note: TastingLabel
    note_id: int | None
    source: str
    local_key: str
    flavor_tags: tuple[str, ...]
    linked_product: Product | None

    @property
    def recipe_source(self):
        note = self.note
        lines = [f"{note.tasted_on} · {note.edition or '출시판 미확인'} · {self.source}"]
        if self.linked_product:
            public = self.linked_product.recipe_source
            lines.extend(("", f"연결한 제품 · {public.name} · {public.kind} (제품 전체 기준)", public.summary))
            return RecipeSource(self.local_key, note.drink, f"내 시음 기록 + {public.kind}", public.url, "\n".join(lines))
        return RecipeSource(self.local_key, note.drink, "내 시음 기록", "", "\n".join(lines))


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
    for ident, revision, term, decision in book.tasting_decisions(note_id):
        record = by_id.get(ident)
        if record and revision == tasting_revision(record.note, record.key, record.feedback):
            record.decisions[term] = decision
    if note_id is not None:
        return records
    def identity(note):
        return note.tasted_on, name_key(note.drink), " ".join(note.body.split()), note.edition, note.conditions
    seen = {identity(r.note) for r in records}
    for position, path in enumerate(book.recommendation_files(), 1):
        source = path.name
        if path.suffix.lower() == ".txt" and not re.search(r"_\d{6}_\d{6}(?:\.txt의 사본)?$", path.stem):
            source += " (파일명에 날짜가 없어 기본일 적용)"
        try:
            notes = read_journal(path)
        except (OSError, ValueError):
            if skipped_files is None:
                raise
            skipped_files.append(position)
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
                         r"(?:지만|는데|은데|인데|한데|으나|(?:았|었|였|웠|했|됐|났|있|없|나|좋|싫|느껴지|강하|약하|진하)고)(?=[\s,，]|$)|"
                         r"[\n;!。?]+|\.(?!\d)")
_SCORE = re.compile(r"(?<![\d./])([0-4](?:\.\d)?|5(?:\.0)?)\s*/\s*5(?![\d./])")
_ATTRIBUTE_SCORE = re.compile(r"(?:강도|선호도?)\s*(?:는|가)?\s*[:=]?\s*$")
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
        # A high bitterness intensity is not a high bottle rating.
        rating = next((m for m in _SCORE.finditer(clause.rstrip(".!?。"))
                       if not _ATTRIBUTE_SCORE.search(clause, 0, m.start())), None)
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


@dataclass(frozen=True, repr=False)
class Reason:
    tasting: Tasting
    term: str
    passage: str
    positive: bool
    bottle_rating: bool = False


@dataclass(repr=False)
class Suggestion:
    """Private comparison view, built only when the local user requests sources."""
    product: Product
    reasons: list[Reason]
    context: list
    summary: Recommendation

    @property
    def release_count(self):
        return self.summary.release_count

    @property
    def ungrouped_count(self):
        return self.summary.ungrouped_count

    def matching_terms(self):
        return self.summary.matching_terms()

    def preference_label(self):
        return self.summary.preference_label()

    def evidence_text(self):
        grouped = defaultdict(list)
        for reason in self.reasons:
            grouped[id(reason.tasting)].append(reason)
        lines = [self.summary.evidence_text()]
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


def _untried(products, records):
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
    return [p for p in products if p.key not in seen_keys
            and not any(name_key(n) in seen_names for n in (p.name, p.korean_name, *p.aliases))]


def recent_samples(records):
    days = [r.day for r in records]
    last = max((day for day in days if day), default=None)
    return {i for i, day in enumerate(days) if day and (last - day).days < 90}


def _analyze(products, records, catalog, *, evidence_for=(), readings=None):
    """Translate private data to catalog vocabulary before calling the pure scorer."""
    sources = {p.key: p for p in (catalog if catalog is not None else products)}
    index = ScopeIndex(sources.values()) if readings is None else None
    recent = recent_samples(records)
    candidates = _untried(products, records)
    pattern = _flavor_pattern(candidates)
    tags = {p.key: frozenset(flavor_key(t) for t in p.flavor_tags) for p in candidates}
    vocabulary = set().union(*tags.values())
    requested = set().union(*(tags[k] for k in evidence_for if k in tags))
    signals, reasons, context = [], [], []
    samples, releases, groups = {}, {}, {}
    for position, record in enumerate(records):
        reading = interpret(record, index) if readings is None else readings[position]
        sample = samples.get(id(record), len(samples))
        before = len(signals)
        explicit = defaultdict(list)
        for feedback in record.feedback:
            key = flavor_key(feedback[0])
            if key in vocabulary:
                explicit[key].append(feedback)
        for term, decision in {**reading.levels, **reading.inferred, **record.decisions}.items():
            key = flavor_key(term)
            if term == BOTTLE or key not in vocabulary:
                continue
            if decision in ("좋았음", "아쉬웠음"):
                perception = tasting_response(o.perceived for o in reading.observations if o.term == term)
                explicit[key] = [(term, perception, decision)]
            else:
                explicit[key] = [(term, "선호 보류", decision)]
        for key, entries in explicit.items():
            perceived = tasting_response(row[1] for row in entries)
            preference = tasting_response(row[2] for row in entries)
            if perceived in ("느꼈음", "미평가") and preference in ("좋았음", "아쉬웠음"):
                positive = preference == "좋았음"
                signals.append(Signal(sample, key, positive, recent=position in recent))
                if key in requested:
                    origin = "메모 분석" if entries[0][0] in reading.inferred else "향미 피드백"
                    passage = f"{origin} · {perceived} · {preference}\n{record.note.body}"
                    reasons.append((key, Reason(record, entries[0][0], passage, positive)))
            elif key in requested:
                context.append((key, (record.note, entries[0][0], perceived, preference)))
        if pattern:
            for positive, passage, bottle_rating in signed_passages(reading.body):
                if level_opinion(passage) or (bottle_rating and BOTTLE in record.decisions):
                    continue
                terms = dict.fromkeys(flavor_key(m[0]) for m in pattern.finditer(catalog_key(passage)))
                for key in terms:
                    if key in vocabulary and key not in explicit:
                        signals.append(Signal(sample, key, positive, bottle_rating, position in recent))
                        if key in requested:
                            reasons.append((key, Reason(record, key, passage, positive, bottle_rating)))
        if len(signals) > before and sample not in groups:
            samples[id(record)] = sample
            release = _release_group(record, sources)
            groups[sample] = releases.setdefault(release, len(releases)) if release else None
    ranked = rank(tags, tuple(signals), groups)
    details = {}
    for row in ranked:
        if row.product_key in evidence_for:
            keys = tags[row.product_key]
            details[row.product_key] = ([r for k, r in reasons if k in keys],
                                        [item for k, item in context if k in keys])
    return ranked, details


def discover(products, records, *, catalog=None):
    """Full local evidence for callers already holding raw records, including offline experiments."""
    products = tuple(products)
    by_key = {p.key: p for p in products}
    ranked, details = _analyze(products, tuple(records), catalog, evidence_for=by_key)
    return [Suggestion(by_key[r.product_key], *details[r.product_key], r) for r in ranked]


class PrivateTastingStore:
    """Read the current PC's notebook and journals. Never cache source text on search results."""
    __slots__ = ("_book",)

    def __init__(self, book):
        self._book = book

    def _records(self, *, note_id=None, skipped_files=None):
        try:
            return history(self._book, note_id=note_id, skipped_files=skipped_files)
        except (OSError, ValueError, sqlite3.Error):
            raise ValueError("시음 기록이나 연결 파일을 읽지 못했습니다. 추천용 기록 파일을 확인해 주세요.") from None

    def recipe_references(self, products, request, *, note_id=None, skipped_files=None):
        catalog = {p.key: p for p in products}
        vocabulary = _requested_flavors(catalog.values(), request)
        records = self._records(note_id=note_id, skipped_files=skipped_files)
        index = ScopeIndex(catalog.values())
        return [r.recipe_reference(vocabulary, catalog.get(r.key), index=index) for r in records]

    def lab_previews(self, products, *, draft=None, skipped_files=None):
        """Keep re-tastings separate. Group only explicitly labelled editions of the same drink."""
        catalog = {p.key: p for p in products}
        index = ScopeIndex(catalog.values())
        aliases = defaultdict(set)
        for p in catalog.values():
            for name in (p.name, p.korean_name, *p.aliases):
                if name.strip():
                    aliases[label_key(name)].add(p.key)
        records = ([Tasting(draft, "")] if draft is not None
                   else self._records(skipped_files=skipped_files))
        groups, previews = {}, []
        for record in records:
            note = record.note
            label = TastingLabel(note.drink, note.tasted_on, note.edition)
            group = None
            product = catalog.get(record.key)
            edition = price_edition_key(product, note.edition)
            # For longer labels like '시연 배치 A', retain the entire normalized
            # label locally. A vintage, a cask or an unknown batch alone is insufficient.
            batch = any(kind == "batch" or (kind == "label" and re.search(
                r"(?<!\w)(?:배치|batch)\s*(?:(?:no\.?|번호)\s*)?#?\s*(?:[a-z]|[a-z0-9-]*\d[a-z0-9-]*)(?!\w)",
                value)) for kind, value in edition)
            if (record.key or note.drink.strip()) and batch:
                identity = ("key", record.key) if record.key else ("name", label_key(note.drink))
                group = groups.setdefault((identity, edition), len(groups) + 1)
            # A unique exact title may supply context for CSV. Never persist that guess
            # as a notebook link or silently change the v1 contract for unlinked notes.
            match = product
            names = aliases.get(label_key(note.drink))
            if not record.key and names and len(names) == 1:
                match = catalog[next(iter(names))]
            release = matching_release(match, note.edition)
            refs = []
            if match:
                refs.append(("연결 제품" if product else "제품명 일치", match.checked_on, match.url))
            if release:
                refs.append(("출시판 자료", release.checked_on, release.url))
            reading = interpret(record, index)
            facts = product_facts(replace(note, body=reading.body), match, by_name=not product, release=release)
            sample = LabSample(product.category if product else None, group, reading.observations, facts)
            previews.append(LocalPreview(label, record.note_id, sample, tuple(refs)))
        return tuple(previews)

    def preferences(self, products):
        rows = self._book.flavor_summary(include_evidence=False)
        return tuple(catalog_profiles(products, rows))

    def local_preferences(self, matches):
        """Resolve the selected catalog terms only when the user opens their sources."""
        wanted = {" ".join(catalog_key(row.descriptor).split()) for row in matches}
        if not wanted:
            return ()

        def selected(term):
            return " ".join(catalog_key(term).split()) in wanted

        rows = self._book.flavor_summary(descriptor_filter=selected)
        return tuple(row for row in rows if selected(row.descriptor))

    def recommend(self, products, *, catalog=None):
        records = self._records()
        ranked, _ = _analyze(tuple(products), records, catalog)
        return bool(records), ranked

    def insights(self, products):
        """Read the full local view only on explicit request, outside the ranking DTOs."""
        from taste_insights import TasteInsights
        return TasteInsights(self._records(), products)

    def local_evidence(self, summary, product, pool, *, catalog=None):
        """Explicit local read. Refuse evidence for a stale rank or a different selection."""
        if summary.product_key != product.key:
            raise ValueError("추천한 제품을 다시 선택해 주세요.")
        ranked, details = _analyze(tuple(pool), self._records(), catalog, evidence_for=(product.key,))
        if summary not in ranked:
            raise ValueError("시음 근거가 바뀌었습니다. ‘다시 추천해줘’로 목록을 갱신해 주세요.")
        return Suggestion(product, *details[product.key], summary)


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


_VOLUME = r"(?:m[lℓ]|밀리리터|밀리|미리|㎖|cc|리터|[lℓ])"
UNIT_PRICE = re.compile(r"(?<!\d)(?<!\d[.,])100\s*(?:m[lℓ]|밀리리터|밀리|미리|㎖|cc)\s*(?:당|기준(?:으로)?)", re.I)
_BOTTLE = re.compile(r"(?<!\d)(?<!\d[.,])(?:한|1)\s*병\s*(?:에|당|씩|짜리|기준(?:으로)?)?")
_OTHER_UNIT = re.compile(rf"\d\s*{_VOLUME}|묶음|세트|팩|박스|상자|다스|"
                         r"(?:\d+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:병|캔|잔|개|입)|[잔캔]당", re.I)


def _budget_basis(text):
    unit = UNIT_PRICE.search(text)
    bottle = _BOTTLE.search(text) or "병당" in text
    if unit and bottle:
        raise ValueError("한 병 가격과 100mL당 가격 중 한 기준만 선택해 주세요.")
    text = _BOTTLE.sub(" ", UNIT_PRICE.sub(" ", text)).strip()
    if _OTHER_UNIT.search(text) and (unit or re.search(r"예산|가격|\d\s*[만천백십원]", text)):
        raise ValueError("묶음이나 다른 규격의 예산은 지원하지 않습니다. 한 병 가격 또는 100mL당 가격을 알려 주세요.")
    return text.replace("병당", " ").strip(), bool(unit)


def _budget_clause(text, per_unit):
    ranges = list(re.finditer(_MONEY + r"\s*(?:~|～|부터|에서)\s*" + _MONEY + r"(?:\s*까지)?", text))
    span = next((r for r in ranges if re.search(r"[만천백십원]", r[1] + r[2])), None)
    singles = re.finditer(_MONEY + r"\s*(이하|이내|미만|이상|초과|대|까지)", text)
    single = next((r for r in singles if re.search(r"[만천백십원]", r[1])), None)
    budget = re.search(r"예산(?:은|이)?\s*" + _MONEY, text)
    low_open = high_open = False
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
            low, high = value, value + step
            high_open = True
        elif bound in ("이상", "초과"):
            low_open = bound == "초과"
            low = value
        else:
            high_open = bound == "미만"
            high = value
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
    remaining = re.sub(r"예산(?:은|이|으로)?", "", text[:match.start()] + " " + tail).strip()
    if per_unit:
        return remaining, UnitBudget(low, high, low_open, high_open)
    return remaining, (low + low_open, None if high is None else high - high_open)


def budget_query(text):
    """Parse a single KRW condition, preserving the stated price basis."""
    text, per_unit = _budget_basis(text)
    return _budget_clause(text, per_unit)


def combined_budget(text, prior=None):
    """Intersect consecutive limits before testing any single bottle offer."""
    text, per_unit = _budget_basis(text)
    bounds = prior
    parsed = False
    while True:
        text, new = _budget_clause(text, per_unit)
        if new is None:
            if per_unit and not parsed:
                raise ValueError("100mL당 금액을 ‘100mL당 2천원 이하’처럼 적어 주세요.")
            return text, bounds
        parsed = True
        if bounds is not None and per_unit != isinstance(bounds, UnitBudget):
            raise ValueError("한 병 예산과 100mL당 예산을 합칠 수 없습니다. 같은 기준을 쓰거나 예산을 해제해 주세요.")
        if per_unit:
            bounds = (bounds or UnitBudget()).intersect(new)
            continue
        low, high = new
        if bounds is not None:
            low = max(low, bounds[0])
            high = min((n for n in (high, bounds[1]) if n is not None), default=None)
        if high is not None and high < max(low, 1):
            raise ValueError("앞선 예산과 겹치는 금액이 없습니다. ‘예산 7만원’처럼 새 예산을 알려 주세요.")
        bounds = low, high


def budget_label(bounds):
    if isinstance(bounds, UnitBudget):
        parts = ["100mL당"]
        if bounds.low or bounds.low_open or bounds.high is None:
            parts.append(f"{bounds.low:,}원 " + ("초과" if bounds.low_open else "이상"))
        if bounds.high is not None:
            parts.append(f"{bounds.high:,}원 " + ("미만" if bounds.high_open else "이하"))
        return " ".join(parts)
    low, high = bounds
    if high is None:
        return f"{low:,}원 이상"
    return f"{low:,}~{high:,}원" if low else f"{high:,}원 이하"


def in_budget(product, bounds, today: date):
    if bounds is None:
        return True
    return any(quote.fits_budget(bounds, today) for quote in product.observed_prices)
