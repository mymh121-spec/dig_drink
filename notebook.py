import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from catalog import Product
    from discovery import RecipeReference, Tasting


HEADING = re.compile(r"^##[ \t]+(.+)$", re.MULTILINE)
DATED_HEADING = re.compile(
    r"(\d{4})년\s+(\d{1,2})월(?:\s+(\d{1,2})일)?\s+·\s+(.+)"
)
TEMPLATE_HEADING = "[마신 날짜] · [제품명]"
PERCEPTION = ("미평가", "느꼈음", "못 느꼈음", "잘 모르겠음")
PREFERENCE = ("미평가", "좋았음", "중립", "아쉬웠음")


@dataclass(frozen=True, repr=False)
class Note:
    tasted_on: str
    drink: str
    body: str
    edition: str = ""
    conditions: str = ""

    def validate(self) -> None:
        if not self.drink.strip() or not self.body.strip():
            raise ValueError("술 이름과 시음 메모를 입력해 주세요.")
        if not re.fullmatch(r"\d{4}-\d{2}(?:-\d{2})?", self.tasted_on):
            raise ValueError("날짜를 YYYY-MM-DD 또는 YYYY-MM으로 입력해 주세요.")
        try:
            date.fromisoformat(
                self.tasted_on if len(self.tasted_on) == 10 else self.tasted_on + "-01"
            )
        except ValueError as error:
            raise ValueError("달력에 있는 날짜를 입력해 주세요.") from error


@dataclass(frozen=True)
class Interest:
    id: int
    product_key: str
    name: str
    korean_name: str
    producer: str
    country: str
    category: str
    source_url: str
    reason: str
    added_on: str
    tasting_count: int


@dataclass(frozen=True)
class RecipeDraft:
    title: str
    goal: str = ""
    plan: str = ""

    def validate(self) -> None:
        if not self.title.strip() or not (self.goal.strip() or self.plan.strip()):
            raise ValueError("제목과 함께 목표 향미나 시도할 내용을 입력해 주세요.")


class RecipeSource(NamedTuple):
    key: str
    name: str
    kind: str
    url: str
    summary: str


def calculation_source(reference):
    """Only the public formula behind a recipe, never a tasting or the editor's text."""
    product = getattr(reference, "linked_product", reference)
    if not product or not (product.fruit_infusion or product.hop_schedule):
        return None
    return json.dumps({
        "key": product.key,
        "infusion": asdict(product.fruit_infusion) if product.fruit_infusion else None,
        "hops": asdict(product.hop_schedule) if product.hop_schedule else None,
    }, ensure_ascii=False, sort_keys=True)


@dataclass(frozen=True)
class RecipeVersion:
    recipe_id: int
    version: int
    product_key: str
    product_name: str
    source_kind: str
    source_url: str
    source_summary: str
    draft: RecipeDraft

    @classmethod
    def from_row(cls, row):
        recipe_id, version, key, name, kind, url, summary, title, goal, plan = row
        return cls(recipe_id, version, key, name, kind, url, summary, RecipeDraft(title, goal, plan))


RECIPE_ROWS = """
    SELECT r.id, v.version, r.product_key, r.product_name, r.source_kind, r.source_url,
           r.source_summary, v.title, v.goal, v.plan
    FROM recipes r JOIN recipe_versions v ON v.recipe_id=r.id
"""


def _insert_recipe_version(db: sqlite3.Connection, item: RecipeVersion) -> None:
    db.execute(
        "INSERT INTO recipe_versions (recipe_id, version, title, goal, plan) VALUES (?, ?, ?, ?, ?)",
        (item.recipe_id, item.version, item.draft.title, item.draft.goal, item.draft.plan),
    )


def _require_recipe_version(db: sqlite3.Connection, recipe_id: int, version: int) -> None:
    found = db.execute("SELECT 1 FROM recipe_versions WHERE recipe_id=? AND version=?",
                       (recipe_id, version)).fetchone()
    if not found:
        raise ValueError("저장된 레시피 버전을 찾을 수 없습니다.")


def _require_tasting_note(db: sqlite3.Connection, note_id: int) -> None:
    if not db.execute("SELECT 1 FROM notes WHERE id=?", (note_id,)).fetchone():
        raise ValueError("시음 기록을 찾을 수 없습니다.")


def _require_interest(db: sqlite3.Connection, interest_id: int) -> None:
    if not db.execute("SELECT 1 FROM interests WHERE id=?", (interest_id,)).fetchone():
        raise ValueError("관심 목록에서 제품을 찾을 수 없습니다.")


@dataclass(frozen=True, repr=False)
class Observation:
    descriptor: str
    perceived: str = "미평가"
    preference: str = "미평가"
    source_text: str = ""
    source_url: str = ""

    def validate(self) -> None:
        if not self.descriptor.strip():
            raise ValueError("기록할 향미를 입력해 주세요.")
        if self.perceived not in PERCEPTION or self.preference not in PREFERENCE:
            raise ValueError("느낌과 선호를 목록에서 선택해 주세요.")
        if bool(self.source_text.strip()) != bool(self.source_url.strip()):
            raise ValueError("공개 시음평의 표현과 출처 주소를 함께 입력해 주세요.")
        if self.source_url.strip():
            try:
                url = urlsplit(self.source_url)
                valid = (url.scheme in ("http", "https") and url.hostname
                         and not any(char.isspace() for char in self.source_url))
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("출처 주소는 http 또는 https로 시작하는 웹 주소를 입력해 주세요.")


@dataclass(frozen=True, repr=False)
class TastingEvidence:
    note_id: int
    note: Note
    observations: tuple[Observation, ...]


@dataclass(frozen=True, repr=False)
class FlavorSummary:
    descriptor: str
    tastings: tuple[TastingEvidence, ...]
    perceived_counts: dict[str, int]
    preference_counts: dict[str, int]


@dataclass(frozen=True)
class FlavorResponse:
    perceived: str
    preference: str

    @classmethod
    def from_observations(cls, observations: Sequence[Observation]) -> "FlavorResponse":
        return cls(
            tasting_response(item.perceived for item in observations),
            tasting_response(item.preference for item in observations),
        )


@dataclass(frozen=True)
class FlavorComparison:
    descriptor: str
    first: FlavorResponse | None
    second: FlavorResponse | None


def tasting_response(responses: Iterable[str]) -> str:
    assessed = set(responses) - {"미평가"}
    if len(assessed) > 1:
        return "응답 혼재"
    return next(iter(assessed), "미평가")


def perception_groups(summary: FlavorSummary) -> dict[str, tuple[TastingEvidence, ...]]:
    groups = {"느꼈음": [], "못 느꼈음": []}
    for tasting in summary.tastings:
        perceived = tasting_response(item.perceived for item in tasting.observations)
        if perceived in groups:
            groups[perceived].append(tasting)
    return {answer: tuple(entries) for answer, entries in groups.items()}


def local_database() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return base / "dig_drink" / "notebook.sqlite3"


def import_key_for(note: Note) -> str:
    identity = json.dumps((note.tasted_on, note.drink, note.body), ensure_ascii=False)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def notes_from_markdown(markdown: str) -> list[Note]:
    markdown = markdown.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    headings = list(HEADING.finditer(markdown))
    notes = []
    for index, heading in enumerate(headings):
        label = heading[1].strip()
        if label == TEMPLATE_HEADING:
            continue
        match = DATED_HEADING.fullmatch(label)
        if not match:
            raise ValueError(f"가져올 수 없는 제목 형식입니다. {label}")
        year, month, day, drink = match.groups()
        tasted_on = f"{year}-{int(month):02d}"
        if day is not None:
            tasted_on += f"-{int(day):02d}"
        end = headings[index + 1].start() if index + 1 < len(headings) else len(markdown)
        note = Note(tasted_on, drink.strip(), markdown[heading.end():end].strip())
        note.validate()
        notes.append(note)
    return notes


def search_key(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def label_key(label: str) -> str:
    return " ".join(search_key(label).split())


def same_drink(left_name, left_interest, right_name, right_interest) -> bool:
    if left_interest is not None and right_interest is not None:
        return left_interest == right_interest
    return label_key(left_name) == label_key(right_name)


def edition_label(value: str) -> str:
    label = label_key(value)
    return "" if label in {"미확인", "출시판 미확인", "미기록", "모름", "unknown", "n/a"} else label


def edition_relation(first: Note, second: Note) -> str:
    first_label, second_label = edition_label(first.edition), edition_label(second.edition)
    if not first_label or not second_label:
        return "표기 미확인"
    return "표기 동일" if first_label == second_label else "표기 다름"


def _install_note_search(db: sqlite3.Connection) -> None:
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='note_search'").fetchone():
        return
    # NULL marks a document for rebuilding. Older clients can still write without Python SQL functions.
    db.execute("CREATE TABLE note_search (note_id INTEGER PRIMARY KEY, normalized TEXT)")
    db.execute("CREATE INDEX note_search_pending ON note_search(note_id) WHERE normalized IS NULL")
    db.execute("CREATE INDEX notes_by_date ON notes(tasted_on DESC, id DESC)")
    db.execute("INSERT INTO note_search(note_id) SELECT id FROM notes")
    db.execute("""
        CREATE TRIGGER note_search_insert AFTER INSERT ON notes BEGIN
            INSERT OR REPLACE INTO note_search(note_id) VALUES (NEW.id);
        END
    """)
    db.execute("""
        CREATE TRIGGER note_search_edit AFTER UPDATE OF id, tasted_on, drink, body, edition, conditions ON notes BEGIN
            DELETE FROM note_search WHERE note_id=OLD.id AND OLD.id<>NEW.id;
            INSERT OR REPLACE INTO note_search(note_id) VALUES (NEW.id);
        END
    """)
    db.execute("""
        CREATE TRIGGER note_search_delete AFTER DELETE ON notes BEGIN
            DELETE FROM note_search WHERE note_id=OLD.id;
        END
    """)
    db.execute("""
        CREATE TRIGGER note_search_add_descriptor AFTER INSERT ON observations BEGIN
            UPDATE note_search SET normalized=NULL WHERE note_id=NEW.note_id;
        END
    """)
    db.execute("""
        CREATE TRIGGER note_search_edit_descriptor AFTER UPDATE OF descriptor, note_id ON observations BEGIN
            UPDATE note_search SET normalized=NULL WHERE note_id IN (OLD.note_id, NEW.note_id);
        END
    """)
    db.execute("""
        CREATE TRIGGER note_search_delete_descriptor AFTER DELETE ON observations BEGIN
            UPDATE note_search SET normalized=NULL WHERE note_id=OLD.note_id;
        END
    """)


def _refresh_note_search(db: sqlite3.Connection) -> None:
    db.execute("BEGIN")
    if not db.execute("SELECT 1 FROM note_search WHERE normalized IS NULL LIMIT 1").fetchone():
        return
    # Recheck pending rows under a writer lock. The final SELECT then uses the same snapshot.
    db.rollback()
    db.execute("BEGIN IMMEDIATE")
    db.create_function("search_key", 1, search_key, deterministic=True)
    db.execute("""
        UPDATE note_search SET normalized=(
            SELECT search_key(n.tasted_on || ' ' || n.drink || ' ' || n.body || ' ' ||
                              n.edition || ' ' || n.conditions || ' ' ||
                              COALESCE((SELECT group_concat(o.descriptor, ' ') FROM observations o
                                        WHERE o.note_id=n.id), ''))
            FROM notes n WHERE n.id=note_search.note_id
        ) WHERE normalized IS NULL
    """)


def _install_price_observations(db):
    # Keep existing public observations intact, including legacy databases.
    db.execute("""CREATE TABLE IF NOT EXISTS discount_observations (
        product_key TEXT NOT NULL, shop_key TEXT NOT NULL, ml INTEGER NOT NULL, bottles INTEGER NOT NULL,
        edition_key TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('member','coupon')),
        checked_on TEXT NOT NULL, krw INTEGER NOT NULL, shop TEXT NOT NULL, edition TEXT NOT NULL,
        url TEXT NOT NULL, available INTEGER NOT NULL, valid_from TEXT NOT NULL, valid_until TEXT NOT NULL,
        confirmed INTEGER NOT NULL,
        PRIMARY KEY(product_key, shop_key, ml, bottles, edition_key, kind, checked_on DESC))""")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='price_observations'").fetchone():
        return
    db.execute("""CREATE TABLE price_observations (
        product_key TEXT NOT NULL, shop_key TEXT NOT NULL, ml INTEGER NOT NULL, bottles INTEGER NOT NULL,
        edition_key TEXT NOT NULL, checked_on TEXT NOT NULL, krw INTEGER NOT NULL, shop TEXT NOT NULL,
        edition TEXT NOT NULL, url TEXT NOT NULL, available INTEGER NOT NULL,
        PRIMARY KEY (product_key, shop_key, ml, bottles, edition_key, checked_on DESC))""")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bottle_prices'").fetchone():
        rows = db.execute("SELECT product_key, ml, checked_on, krw, shop, url, available FROM bottle_prices")
        db.executemany("INSERT INTO price_observations VALUES (?,?,?,1,'',?,?,?,'',?,?)",
                       ((key, label_key(shop), ml, day, krw, shop, url, available)
                        for key, ml, day, krw, shop, url, available in rows))


def tasting_revision(note, product_key, feedback):
    data = json.dumps([asdict(note), product_key, list(feedback)], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


class Notebook:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY,
                    tasted_on TEXT NOT NULL,
                    drink TEXT NOT NULL,
                    body TEXT NOT NULL,
                    edition TEXT NOT NULL,
                    conditions TEXT NOT NULL,
                    import_key TEXT UNIQUE
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY,
                    note_id INTEGER NOT NULL REFERENCES notes(id),
                    descriptor TEXT NOT NULL,
                    perceived TEXT NOT NULL,
                    preference TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    source_url TEXT NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS observations_by_note ON observations(note_id)")
            db.execute("""CREATE TABLE IF NOT EXISTS tasting_decisions (
                note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
                revision TEXT NOT NULL, term TEXT NOT NULL, decision TEXT NOT NULL,
                PRIMARY KEY(note_id, term))""")
            db.execute("""
                CREATE TABLE IF NOT EXISTS interests (
                    id INTEGER PRIMARY KEY, product_key TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL, korean_name TEXT NOT NULL, producer TEXT NOT NULL,
                    country TEXT NOT NULL, category TEXT NOT NULL, source_url TEXT NOT NULL,
                    reason TEXT NOT NULL, added_on TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS interest_tastings (
                    note_id INTEGER PRIMARY KEY REFERENCES notes(id),
                    interest_id INTEGER NOT NULL REFERENCES interests(id)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS tastings_by_interest ON interest_tastings(interest_id)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS recipes (
                    id INTEGER PRIMARY KEY, product_key TEXT NOT NULL, product_name TEXT NOT NULL,
                    source_kind TEXT NOT NULL, source_url TEXT NOT NULL, source_summary TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS recipe_calculations (
                    recipe_id INTEGER PRIMARY KEY REFERENCES recipes(id), source TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS recipe_versions (
                    recipe_id INTEGER NOT NULL REFERENCES recipes(id), version INTEGER NOT NULL,
                    title TEXT NOT NULL, goal TEXT NOT NULL, plan TEXT NOT NULL,
                    PRIMARY KEY (recipe_id, version)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS recipe_tastings (
                    note_id INTEGER PRIMARY KEY REFERENCES notes(id),
                    recipe_id INTEGER NOT NULL,
                    version INTEGER NOT NULL,
                    FOREIGN KEY (recipe_id, version) REFERENCES recipe_versions(recipe_id, version)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS tastings_by_recipe_version ON recipe_tastings(recipe_id, version)")
            db.execute("CREATE TABLE IF NOT EXISTS recommendation_files (path TEXT PRIMARY KEY)")
            _install_price_observations(db)
            _install_note_search(db)

    def recommendation_files(self) -> list[Path]:
        with closing(sqlite3.connect(self.path)) as db:
            return [Path(path) for path, in db.execute("SELECT path FROM recommendation_files ORDER BY path")]

    def catalog_with_prices(self, products, bounds=None, *, releases=None):
        from catalog import BottlePrice
        products = list(products)
        keys = list(dict.fromkeys(p.key for p in products))
        today = date.today()
        quotes = defaultdict(list)
        with closing(sqlite3.connect(self.path)) as db:
            for offset in range(0, len(keys), 500):
                batch = keys[offset:offset + 500]
                marks = ",".join("?" for _ in batch)
                rows = db.execute(f"""SELECT product_key, krw, ml, shop, url, checked_on, available, bottles, edition
                    FROM (SELECT *, ROW_NUMBER() OVER (
                        PARTITION BY product_key, shop_key, ml, bottles, edition_key ORDER BY checked_on DESC
                    ) AS position FROM price_observations WHERE product_key IN ({marks}) AND checked_on <= ?)
                    WHERE position=1""", (*batch, today.isoformat()))
                for key, krw, ml, shop, url, day, available, bottles, edition in rows:
                    quotes[key].append(BottlePrice(krw, ml, shop, url, day, bool(available), bottles, edition))
                discounts = db.execute(f"""SELECT product_key, krw, ml, shop, url, checked_on, available,
                        bottles, edition, kind, valid_from, valid_until, confirmed
                    FROM (SELECT *, ROW_NUMBER() OVER (
                        PARTITION BY product_key, shop_key, ml, bottles, edition_key, kind ORDER BY checked_on DESC
                    ) AS position FROM discount_observations WHERE product_key IN ({marks}) AND checked_on <= ?)
                    WHERE position=1""", (*batch, today.isoformat()))
                for key, krw, ml, shop, url, day, stock, bottles, edition, kind, start, end, ok in discounts:
                    quotes[key].append(BottlePrice(krw, ml, shop, url, day, bool(stock), bottles, edition,
                                                   kind, start, end, bool(ok)))
        return [p.with_prices(quotes[p.key], today, bounds, releases=(releases or {}).get(p.key)) for p in products]

    def save_bottle_price(self, product, price):
        price.validate()
        if price.checked_on > date.today().isoformat():
            raise ValueError("확인일은 오늘 또는 이전 날짜로 입력해 주세요.")
        if any(q.kind == price.kind and q.offer_key == price.offer_key
               and price.checked_on < q.checked_on <= date.today().isoformat()
               for q in product.observed_prices):
            raise ValueError("같은 판매 조건에 이미 더 최근 가격이 있습니다.")
        identity = (product.key, *price.offer_key)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if price.kind != "public":
                latest, = db.execute("""SELECT MAX(checked_on) FROM discount_observations
                    WHERE product_key=? AND shop_key=? AND ml=? AND bottles=? AND edition_key=? AND kind=?""",
                    (*identity, price.kind)).fetchone()
                if latest and latest > price.checked_on:
                    raise ValueError("같은 할인 조건에 이미 더 최근 가격이 있습니다.")
                db.execute("""INSERT INTO discount_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(product_key, shop_key, ml, bottles, edition_key, kind, checked_on) DO UPDATE SET
                    krw=excluded.krw, shop=excluded.shop, edition=excluded.edition, url=excluded.url,
                    available=excluded.available, valid_from=excluded.valid_from, valid_until=excluded.valid_until,
                    confirmed=excluded.confirmed""", (*identity, price.kind, price.checked_on, price.krw, price.shop,
                    price.edition, price.url, price.available, price.valid_from, price.valid_until, price.confirmed))
                return
            latest, = db.execute("""SELECT MAX(checked_on) FROM price_observations
                WHERE product_key=? AND shop_key=? AND ml=? AND bottles=? AND edition_key=?""", identity).fetchone()
            if latest and latest > price.checked_on:
                raise ValueError("같은 판매 조건에 이미 더 최근 가격이 있습니다.")
            db.execute("""INSERT INTO price_observations VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(product_key, shop_key, ml, bottles, edition_key, checked_on) DO UPDATE SET
                krw=excluded.krw, shop=excluded.shop, edition=excluded.edition, url=excluded.url,
                available=excluded.available""",
                (*identity, price.checked_on, price.krw, price.shop, price.edition, price.url, price.available))

    def set_recommendation_files(self, paths: list[Path]):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM recommendation_files")
            db.executemany("INSERT OR IGNORE INTO recommendation_files VALUES (?)",
                           [(str(path.resolve()),) for path in paths])

    def tasting_decisions(self, note_id=None):
        with closing(sqlite3.connect(self.path)) as db:
            query = "SELECT note_id, revision, term, decision FROM tasting_decisions"
            if note_id is None:
                return db.execute(query).fetchall()
            return db.execute(query + " WHERE note_id=?", (note_id,)).fetchall()

    def confirm_taste(self, record, term, reply):
        """Store only a normalized local answer. A stale dialog cannot change newer evidence."""
        from taste_reading import parse_reply

        if record.note_id is None:
            raise ValueError("연결 파일은 읽기 전용입니다. 앱에 가져온 뒤 정정해 주세요.")
        answer = parse_reply(reply, term)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = self._edit_state(db, record.note_id)
            revision = tasting_revision(state[1], state[3], [row[2:5] for row in state[-1]])
            if revision != tasting_revision(record.note, record.key, record.feedback):
                raise ValueError("시음이나 연결이 바뀌었습니다. 다시 열어 주세요.")
            current = dict(db.execute("SELECT term,decision FROM tasting_decisions WHERE note_id=? AND revision=?",
                                      (record.note_id, revision)))
            if current != record.decisions:
                raise ValueError("다른 창에서 정정했습니다. 다시 열어 주세요.")
            if answer == "초기화":
                db.execute("DELETE FROM tasting_decisions WHERE note_id=? AND term=?", (record.note_id, term))
            else:
                db.execute("INSERT OR REPLACE INTO tasting_decisions VALUES (?,?,?,?)",
                           (record.note_id, revision, term, answer))
        return answer

    def discovery_history(self, note_id=None):
        """One row per tasting and optional explicit assessment, without public reviews."""
        with closing(sqlite3.connect(self.path)) as db:
            query = """SELECT n.id, n.tasted_on, n.drink, n.body, n.edition, n.import_key, i.product_key,
                                        o.descriptor, o.perceived, o.preference, n.conditions
                                 FROM notes n LEFT JOIN interest_tastings t ON t.note_id=n.id
                                 LEFT JOIN interests i ON i.id=t.interest_id
                                 LEFT JOIN observations o ON o.note_id=n.id """
            if note_id is not None:
                query += "WHERE n.id=? "
            return db.execute(query + "ORDER BY n.id, o.id", () if note_id is None else (note_id,)).fetchall()

    def create_recipe(self, product: "Product | Tasting | RecipeReference", draft: RecipeDraft) -> RecipeVersion:
        draft.validate()
        source = product.recipe_source
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            inserted = db.execute(
                "INSERT INTO recipes (product_key, product_name, source_kind, source_url, source_summary) "
                "VALUES (?, ?, ?, ?, ?)", source,
            )
            item = RecipeVersion(inserted.lastrowid, 1, *source, draft)
            calculation = calculation_source(product)
            if calculation is not None:
                db.execute("INSERT INTO recipe_calculations(recipe_id, source) VALUES (?, ?)",
                           (item.recipe_id, calculation))
            _insert_recipe_version(db, item)
            return item

    def recipe_calculation(self, recipe_id):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT source FROM recipe_calculations WHERE recipe_id=?", (recipe_id,)).fetchone()
        return row[0] if row else None

    def revise_recipe(self, recipe_id: int, expected_version: int, draft: RecipeDraft) -> RecipeVersion:
        draft.validate()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(RECIPE_ROWS + "WHERE r.id=? ORDER BY v.version DESC LIMIT 1",
                             (recipe_id,)).fetchone()
            if row is None:
                raise ValueError("레시피를 찾을 수 없습니다.")
            current = RecipeVersion.from_row(row)
            if current.version != expected_version:
                raise ValueError("다른 창에서 새 버전을 저장했습니다. 최신 버전을 확인해 주세요.")
            if current.draft == draft:
                return current
            revised = replace(current, version=current.version + 1, draft=draft)
            _insert_recipe_version(db, revised)
            return revised

    def recipes(self) -> list[RecipeVersion]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(RECIPE_ROWS + """
                WHERE v.version=(SELECT MAX(latest.version) FROM recipe_versions latest WHERE latest.recipe_id=r.id)
                ORDER BY r.id DESC
            """)
            return [RecipeVersion.from_row(row) for row in rows]

    def recipe_versions(self, recipe_id: int) -> list[RecipeVersion]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(RECIPE_ROWS + "WHERE r.id=? ORDER BY v.version DESC", (recipe_id,))
            return [RecipeVersion.from_row(row) for row in rows]

    def recipe_tastings(self, recipe_id: int, version: int) -> list[tuple[int, Note]]:
        with closing(sqlite3.connect(self.path)) as db:
            _require_recipe_version(db, recipe_id, version)
            rows = db.execute(
                "SELECT n.id, n.tasted_on, n.drink, n.body, n.edition, n.conditions "
                "FROM recipe_tastings t JOIN notes n ON n.id=t.note_id "
                "WHERE t.recipe_id=? AND t.version=? ORDER BY n.tasted_on DESC, n.id DESC",
                (recipe_id, version),
            )
            return [(note_id, Note(*values)) for note_id, *values in rows]

    def link_recipe_tasting(self, recipe_id: int, version: int, note_id: int) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            _require_recipe_version(db, recipe_id, version)
            _require_tasting_note(db, note_id)
            linked = db.execute(
                "SELECT recipe_id, version FROM recipe_tastings WHERE note_id=?", (note_id,),
            ).fetchone()
            if linked == (recipe_id, version):
                return False
            if linked is not None:
                raise ValueError(f"레시피 {linked[0]}의 버전 {linked[1]}에 이미 연결된 시음입니다. "
                                 "그 버전에서 연결을 해제한 뒤 다시 선택해 주세요.")
            db.execute("INSERT INTO recipe_tastings (note_id, recipe_id, version) VALUES (?, ?, ?)",
                       (note_id, recipe_id, version))
            return True

    def unlink_recipe_tasting(self, recipe_id: int, version: int, note_id: int) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            _require_recipe_version(db, recipe_id, version)
            _require_tasting_note(db, note_id)
            deleted = db.execute("DELETE FROM recipe_tastings WHERE note_id=? AND recipe_id=? AND version=?",
                                 (note_id, recipe_id, version))
            return deleted.rowcount == 1

    def save_interest(self, product: "Product", reason: str = "") -> tuple[int, bool]:
        with closing(sqlite3.connect(self.path)) as db, db:
            return self._ensure_interest(db, product, reason)

    @staticmethod
    def _ensure_interest(db, product, reason=""):
        inserted = db.execute(
            "INSERT INTO interests "
            "(product_key, name, korean_name, producer, country, category, source_url, reason, added_on) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(product_key) DO NOTHING",
            (product.key, product.name, product.korean_name, product.producer, product.country,
             product.category, product.url, reason.strip(), date.today().isoformat()),
        )
        if inserted.rowcount:
            return inserted.lastrowid, True
        existing = db.execute("SELECT id FROM interests WHERE product_key=?", (product.key,)).fetchone()
        return existing[0], False

    def tasting_interest_id(self, note_id):
        with closing(sqlite3.connect(self.path)) as db:
            _require_tasting_note(db, note_id)
            row = db.execute("SELECT interest_id FROM interest_tastings WHERE note_id=?", (note_id,)).fetchone()
            return row[0] if row else None

    @staticmethod
    def _edit_state(db, note_id):
        row = db.execute("""SELECT n.tasted_on,n.drink,n.body,n.edition,n.conditions,
                            t.interest_id,i.product_key,r.recipe_id,r.version
                            FROM notes n LEFT JOIN interest_tastings t ON t.note_id=n.id
                            LEFT JOIN interests i ON i.id=t.interest_id
                            LEFT JOIN recipe_tastings r ON r.note_id=n.id WHERE n.id=?""", (note_id,)).fetchone()
        if not row:
            raise ValueError("수정할 기록을 찾을 수 없습니다.")
        feedback = tuple(db.execute("SELECT * FROM observations WHERE note_id=? ORDER BY id", (note_id,)))
        return (note_id, Note(*row[:5]), *row[5:], feedback)

    def edit_state(self, note_id):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN")
            return self._edit_state(db, note_id)

    def revise_tasting(self, expected, note, *, target=None, keep_link=False):
        """Commit the confirmed link and note together. Never rewrite past recipe versions."""
        note.validate()
        note_id = expected[0]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            if self._edit_state(db, note_id) != expected:
                raise ValueError("시음이나 연결 정보가 변경되었습니다. 기록을 다시 열어 주세요.")
            if not keep_link:
                if target is None:
                    db.execute("DELETE FROM interest_tastings WHERE note_id=?", (note_id,))
                else:
                    if label_key(note.drink) not in {label_key(n) for n in
                            (target.korean_name, target.name, *target.aliases)}:
                        raise ValueError("선택한 제품과 시음 이름이 일치하지 않습니다.")
                    interest_id, _ = self._ensure_interest(db, target)
                    db.execute("""INSERT INTO interest_tastings(note_id,interest_id) VALUES (?,?)
                                  ON CONFLICT(note_id) DO UPDATE SET interest_id=excluded.interest_id""",
                               (note_id, interest_id))
            db.execute("""UPDATE notes SET tasted_on=?, drink=?, body=?, edition=?, conditions=? WHERE id=?""",
                       (note.tasted_on, note.drink, note.body, note.edition, note.conditions, note_id))
        return note_id

    def interests(self) -> list[Interest]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT i.id, i.product_key, i.name, i.korean_name, i.producer, i.country, "
                "i.category, i.source_url, i.reason, i.added_on, "
                "(SELECT count(*) FROM interest_tastings t WHERE t.interest_id=i.id) "
                "FROM interests i ORDER BY i.added_on DESC, i.id DESC"
            )
            return [Interest(*row) for row in rows]

    def interest_tastings(self, interest_id: int) -> list[tuple[int, Note]]:
        with closing(sqlite3.connect(self.path)) as db:
            _require_interest(db, interest_id)
            rows = db.execute(
                "SELECT n.id, n.tasted_on, n.drink, n.body, n.edition, n.conditions "
                "FROM interest_tastings t JOIN notes n ON t.note_id=n.id "
                "WHERE t.interest_id=? ORDER BY n.tasted_on DESC, n.id DESC",
                (interest_id,),
            )
            return [(note_id, Note(*values)) for note_id, *values in rows]

    def link_interest_tasting(self, interest_id: int, note_id: int) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            _require_interest(db, interest_id)
            _require_tasting_note(db, note_id)
            linked = db.execute(
                "SELECT i.id, i.korean_name, i.name FROM interest_tastings t "
                "JOIN interests i ON i.id=t.interest_id WHERE t.note_id=?", (note_id,),
            ).fetchone()
            if linked:
                if linked[0] == interest_id:
                    return False
                raise ValueError(f"이미 {linked[1] or linked[2]} (관심 기록 {linked[0]})에 연결한 시음입니다. "
                                 "해당 제품에서 연결을 해제한 뒤 다시 선택해 주세요.")
            db.execute("INSERT INTO interest_tastings(note_id, interest_id) VALUES (?, ?)", (note_id, interest_id))
            return True

    def unlink_interest_tasting(self, interest_id: int, note_id: int) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            _require_interest(db, interest_id)
            _require_tasting_note(db, note_id)
            deleted = db.execute("DELETE FROM interest_tastings WHERE interest_id=? AND note_id=?",
                                 (interest_id, note_id))
            return deleted.rowcount == 1

    def save(self, note: Note, note_id: int | None = None, *, interest_id: int | None = None,
             product: "Product | None" = None) -> int:
        note.validate()
        if product is not None and (note_id is not None or interest_id is not None or
                                    note.drink != (product.korean_name or product.name)):
            raise ValueError("선택한 제품의 새 시음만 연결할 수 있습니다. 다른 술은 ‘새 기록’으로 작성해 주세요.")
        if note_id is not None and interest_id is not None:
            raise ValueError("저장된 기록을 연결하려면 관심 목록에서 ‘기존 시음 연결’을 선택해 주세요.")
        values = (note.tasted_on, note.drink, note.body, note.edition, note.conditions)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            if note_id is None:
                if product is not None:
                    interest_id, _ = self._ensure_interest(db, product)
                result = db.execute(
                    "INSERT INTO notes (tasted_on, drink, body, edition, conditions) "
                    "VALUES (?, ?, ?, ?, ?)",
                    values,
                )
                saved_id = result.lastrowid
                if interest_id is not None:
                    link = db.execute(
                        "INSERT INTO interest_tastings (note_id, interest_id) "
                        "SELECT ?, id FROM interests WHERE id=?",
                        (saved_id, interest_id),
                    )
                    if link.rowcount != 1:
                        raise ValueError("연결할 관심 제품을 찾을 수 없습니다.")
                return saved_id
            # Spelling changes are allowed. A recognized product change needs confirmation.
            db.execute("BEGIN IMMEDIATE")
            current = self._edit_state(db, note_id)
            if current[2] is not None and label_key(current[1].drink) != label_key(note.drink):
                from catalog import load_catalog
                matched = {p.key for p in load_catalog() if label_key(note.drink) in
                           {label_key(n) for n in (p.korean_name, p.name, *p.aliases)}}
                if matched and matched != {current[3]}:
                    raise ValueError("제품이 달라졌습니다. 시음 기록 수정에서 연결할 제품을 확인하세요.")
            result = db.execute(
                "UPDATE notes SET tasted_on=?, drink=?, body=?, edition=?, conditions=? "
                "WHERE id=?",
                (*values, note_id),
            )
            if result.rowcount != 1:
                raise ValueError("수정할 기록을 찾을 수 없습니다.")
            return note_id

    def search(self, query: str = "", *, limit: int | None = None, offset: int = 0) -> list[tuple[int, Note]]:
        if offset < 0 or (limit is not None and limit < 0):
            raise ValueError("검색 범위에는 0 이상의 수를 입력해 주세요.")
        if limit == 0:
            return []
        terms = sorted(set(search_key(query).split()), key=len, reverse=True)
        sql = "SELECT n.id, n.tasted_on, n.drink, n.body, n.edition, n.conditions FROM notes n "
        params = []
        with closing(sqlite3.connect(self.path)) as db, db:
            if terms:
                _refresh_note_search(db)
                sql += "JOIN note_search s ON s.note_id=n.id WHERE instr(s.normalized, ?) > 0 "
                params.append(terms[0])
                if len(terms) > 1:
                    remaining = terms[1:]
                    db.create_function("has_terms", 1, lambda value: all(term in value for term in remaining))
                    sql += "AND has_terms(s.normalized) "
            sql += "ORDER BY n.tasted_on DESC, n.id DESC LIMIT ? OFFSET ?"
            params.extend((-1 if limit is None else limit, offset))
            return [(note_id, Note(*values)) for note_id, *values in db.execute(sql, params)]

    def other_tastings(self, note_id: int, drink: str) -> list[tuple[int, Note]]:
        with closing(sqlite3.connect(self.path)) as db:
            db.create_function("same_drink", 4, same_drink, deterministic=True)
            rows = db.execute(
                """SELECT n.id, n.tasted_on, n.drink, n.body, n.edition, n.conditions FROM notes n
                   LEFT JOIN interest_tastings t ON t.note_id=n.id
                   WHERE n.id <> ? AND same_drink(n.drink, t.interest_id, ?,
                       (SELECT interest_id FROM interest_tastings WHERE note_id=?))
                   ORDER BY n.tasted_on DESC, n.id DESC""",
                (note_id, drink, note_id),
            ).fetchall()
        return [(other_id, Note(*values)) for other_id, *values in rows]

    def compare_flavors(self, first_note_id: int, second_note_id: int) -> list[FlavorComparison]:
        if first_note_id == second_note_id:
            raise ValueError("서로 다른 두 시음 기록을 선택해 주세요.")
        drinks = {}
        by_note = {first_note_id: defaultdict(list), second_note_id: defaultdict(list)}
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT n.id, n.drink, t.interest_id, o.descriptor, o.perceived, o.preference "
                "FROM notes n LEFT JOIN observations o ON o.note_id=n.id "
                "LEFT JOIN interest_tastings t ON t.note_id=n.id "
                "WHERE n.id IN (?, ?) ORDER BY n.id, o.id", (first_note_id, second_note_id),
            )
            for note_id, drink, interest, descriptor, perceived, preference in rows:
                drinks[note_id] = (drink, interest)
                if descriptor is not None:
                    by_note[note_id][label_key(descriptor)].append(
                        Observation(descriptor, perceived, preference)
                    )
        if len(drinks) != 2:
            raise ValueError("비교할 시음 기록을 찾을 수 없습니다.")
        if not same_drink(*drinks[first_note_id], *drinks[second_note_id]):
            raise ValueError("같은 술의 시음 기록을 선택해 주세요.")

        first, second = by_note[first_note_id], by_note[second_note_id]
        comparison = []
        for key in sorted(first.keys() | second.keys()):
            left, right = first.get(key), second.get(key)
            descriptor = (left or right)[0].descriptor.strip()
            comparison.append(FlavorComparison(
                descriptor,
                FlavorResponse.from_observations(left) if left else None,
                FlavorResponse.from_observations(right) if right else None,
            ))
        return comparison

    def tasting_feedback(self, note_id: int) -> tuple[list[tuple[int, Observation]], str | None]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                """SELECT i.product_key, o.id, o.descriptor, o.perceived, o.preference, o.source_text, o.source_url
                   FROM notes n
                   LEFT JOIN interest_tastings t ON t.note_id=n.id
                   LEFT JOIN interests i ON i.id=t.interest_id
                   LEFT JOIN observations o ON o.note_id=n.id
                   WHERE n.id=? ORDER BY o.id""", (note_id,),
            ).fetchall()
        if not rows:
            raise ValueError("시음 기록을 찾을 수 없습니다.")
        records = [(row_id, Observation(*values)) for _, row_id, *values in rows if row_id is not None]
        return records, rows[0][0]

    def observations(self, note_id: int) -> list[tuple[int, Observation]]:
        records, _ = self.tasting_feedback(note_id)
        return records

    def save_observation(self, note_id: int, observation: Observation,
                         observation_id: int | None = None) -> int:
        observation.validate()
        values = (observation.descriptor, observation.perceived, observation.preference,
                  observation.source_text, observation.source_url)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            if observation_id is None:
                result = db.execute(
                    "INSERT INTO observations "
                    "(descriptor, perceived, preference, source_text, source_url, note_id) "
                    "SELECT ?, ?, ?, ?, ?, id FROM notes WHERE id=?",
                    (*values, note_id),
                )
                if result.rowcount != 1:
                    raise ValueError("시음 기록을 찾을 수 없습니다.")
                return result.lastrowid
            result = db.execute(
                "UPDATE observations SET descriptor=?, perceived=?, preference=?, "
                "source_text=?, source_url=? WHERE note_id=? AND id=?",
                (*values, note_id, observation_id),
            )
            if result.rowcount != 1:
                raise ValueError("이 시음 기록에 해당하는 향미 피드백을 찾을 수 없습니다.")
            return observation_id

    def flavor_summary(self, *, include_evidence=True, descriptor_filter=None) -> list[FlavorSummary]:
        """Only the local evidence viewer needs the note and observation source fields."""
        notes: dict[int, Note] = {}
        by_flavor: dict[str, dict[int, list[Observation]]] = defaultdict(dict)
        columns = "n.id, o.descriptor, o.perceived, o.preference"
        if include_evidence:
            columns += ", n.tasted_on, n.drink, n.body, n.edition, n.conditions, o.source_text, o.source_url"
        with closing(sqlite3.connect(self.path)) as db:
            where = ""
            if descriptor_filter is not None:
                db.create_function("wanted_term", 1, descriptor_filter)
                where = "WHERE wanted_term(o.descriptor) "
            rows = db.execute(
                f"SELECT {columns} "
                f"FROM observations o JOIN notes n ON n.id = o.note_id {where}"
                "ORDER BY n.tasted_on DESC, n.id DESC, o.id"
            )
            for note_id, descriptor, perceived, preference, *detail in rows:
                if include_evidence and note_id not in notes:
                    notes[note_id] = Note(*detail[:5])
                observation = Observation(descriptor, perceived, preference, *detail[5:])
                by_note = by_flavor[label_key(observation.descriptor)]
                by_note.setdefault(note_id, []).append(observation)

        summaries = []
        for by_note in by_flavor.values():
            tastings = tuple(
                TastingEvidence(note_id, notes[note_id], tuple(observations))
                for note_id, observations in by_note.items()
            ) if include_evidence else ()
            perceived = Counter()
            preference = Counter()
            for observations in by_note.values():
                response = FlavorResponse.from_observations(observations)
                perceived[response.perceived] += 1
                preference[response.preference] += 1
            descriptor = next(iter(by_note.values()))[0].descriptor.strip()
            summaries.append(FlavorSummary(descriptor, tastings, dict(perceived), dict(preference)))
        return sorted(summaries, key=lambda item: (-sum(item.perceived_counts.values()), label_key(item.descriptor)))

    def import_markdown(self, markdown: str) -> tuple[int, int]:
        notes = notes_from_markdown(markdown)
        inserted = 0
        with closing(sqlite3.connect(self.path)) as db, db:
            for note in notes:
                result = db.execute(
                    "INSERT INTO notes (tasted_on, drink, body, edition, conditions, import_key) "
                    "VALUES (?, ?, ?, '', '', ?) ON CONFLICT(import_key) DO NOTHING",
                    (note.tasted_on, note.drink, note.body, import_key_for(note)),
                )
                inserted += result.rowcount
        return inserted, len(notes) - inserted
