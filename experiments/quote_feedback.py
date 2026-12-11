"""Run a local, synthetic trial of correcting the speaker of a recommendation quote."""

import hashlib
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory

from discovery import discover, history
from experiments.preference_language import make_inputs
from notebook import Note, Notebook, Observation


def revision(body):
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def correct_speaker(db, visible, command):
    """A visible item is an app Reason. A quote can support several descriptors."""
    quotes = list(dict.fromkeys((r.tasting.note_id, r.tasting.note.body, r.passage) for r in visible))
    match = re.fullmatch(r"(?:(\d+)번 근거는|그건) 친구 평이야[.!]?", command.strip())
    if not match:
        raise ValueError("지원하는 정정 문장을 확인하세요.")
    if not match[1] and len(quotes) != 1:
        raise ValueError("어느 근거인지 번호를 골라 주세요.")
    number = int(match[1] or 1)
    if not 1 <= number <= len(quotes):
        raise ValueError("표시한 근거 번호를 확인하세요.")
    save_selected(db, *quotes[number - 1])


def save_selected(db, note_id, body, quote):
    if note_id is None or body.count(quote) != 1:
        raise ValueError("시음 원문에서 어느 구절인지 확인하세요.")
    start = body.index(quote)
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT body FROM notes WHERE id=?", (note_id,)).fetchone()
        if current != (body,):
            raise ValueError("원문이 바뀌었습니다. 근거를 다시 열어 주세요.")
        db.execute("INSERT INTO other_speaker VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                   (note_id, revision(body), start, quote))


def trial_recommendations(book, db, products):
    """Mask corrected full sentences in temporary ranking inputs for this experiment."""
    originals = {record.note_id: record for record in history(book)}
    assert None not in originals, "이 실험은 앱에 저장한 가상 시음 기록만 다룹니다."
    projected = []
    for record in originals.values():
        original_body = record.note.body
        body = original_body
        saved = db.execute("""SELECT start, quote FROM other_speaker
                              WHERE note_id=? AND revision=? ORDER BY start DESC""",
                           (record.note_id, revision(original_body)))
        for start, quote in saved:
            end = start + len(quote)
            if body[start:end] != quote:
                raise AssertionError("저장한 인용문과 위치가 일치해야 합니다.")
            # Keep sentence boundaries. The original note stays in the notebook.
            body = body[:start] + "。" + body[end:]
        projected.append(replace(record, note=replace(record.note, body=body)))
    results = {}
    for suggestion in discover(products, projected):
        results[suggestion.product.flavor_tags[0]] = [
            replace(r, tasting=originals[r.tasting.note_id]) for r in suggestion.reasons]
    return results


def expect_refusal(db, visible, command, message):
    try:
        correct_speaker(db, visible, command)
    except ValueError as error:
        assert message in str(error), error
    else:
        raise AssertionError(f"정정이 보류되어야 합니다. {command}")


def compare_edits():
    quote = "감귤 향이 좋았다."
    old = f"친구의 감상\n{quote}\n시음 종료"
    start = old.index(quote)
    # A marker identifies the same person's surviving sentence, even if it occurs twice.
    # No marker means that carrying the old correction over would be wrong.
    edits = [
        old.replace(quote, "|" + quote),
        "시음회 기록\n" + old.replace(quote, "|" + quote),
        old.replace(quote, "|" + quote) + "\n실온에 보관",
        f"내 감상\n{quote}\n" + old.replace(quote, "|" + quote),
        old.replace("친구의 감상", "본인의 감상"),
        f"친구 감상은 지웠다.\n내 감상\n{quote}\n시음 종료",
        old.replace("감귤 향이 좋았다", "감귤 향은 싫었다"),
        "향미 기록을 지웠다.",
    ]
    counts = {name: [0, 0, 0] for name in ("본문 동일", "유일한 인용", "difflib")}
    for marked in edits:
        expected = marked.find("|")
        new = marked.replace("|", "")
        aligned = -1
        for block in SequenceMatcher(None, old, new, autojunk=False).get_matching_blocks():
            if block.a <= start and start + len(quote) <= block.a + block.size:
                aligned = block.b + start - block.a
                break
        matches = {"본문 동일": start if new == old else -1,
                   "유일한 인용": new.find(quote) if new.count(quote) == 1 else -1,
                   "difflib": aligned}
        for name, actual in matches.items():
            if actual < 0:
                counts[name][2] += 1
            elif actual == expected:
                counts[name][0] += 1
            else:
                counts[name][1] += 1
    for name, (correct, wrong, deferred) in counts.items():
        print(f"{name} · 정정 위치 일치 {correct}, 잘못 적용 {wrong}, 보류 {deferred}")


def run(path):
    products, _ = make_inputs()  # Each fictional product has one distinct descriptor.
    book = Notebook(path)
    hearsay = "감귤 향이 좋다고 들었다."
    own = "나는 솔향이 좋았다."
    note = Note("2026-12-01", "가상 시료 1", f"{hearsay} {own}")
    note_id = book.save(note)
    observation = Observation("구운 배", "잘 모르겠음", "미평가")
    observation_id = book.save_observation(note_id, observation)
    command = "그건 친구 평이야"
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TABLE other_speaker (
            note_id INTEGER NOT NULL, revision TEXT NOT NULL, start INTEGER NOT NULL, quote TEXT NOT NULL,
            PRIMARY KEY (note_id, revision, start))""")
        before = trial_recommendations(book, db, products)
        assert set(before) == {"감귤", "솔향"}
        displayed = before["솔향"] + before["감귤"]
        expect_refusal(db, displayed, command, "번호")
        expect_refusal(db, displayed, "3번 근거는 친구 평이야", "번호")
        assert db.execute("SELECT count(*) FROM other_speaker").fetchone() == (0,)
        correct_speaker(db, displayed, "2번 근거는 친구 평이야")
        correct_speaker(db, before["감귤"], command)
        assert db.execute("SELECT count(*) FROM other_speaker").fetchone() == (1,)

    book = Notebook(path)
    with closing(sqlite3.connect(path)) as db:
        after = trial_recommendations(book, db, products)
        assert set(after) == {"솔향"} and after["솔향"][0].passage == own
        assert book.search() == [(note_id, note)]
        assert book.observations(note_id) == [(observation_id, observation)]
        print("다시 열기 · 감귤·솔향 후보 → 솔향 후보. 원문과 향미 응답 보존.")

        correct_speaker(db, after["솔향"], command)
        assert not trial_recommendations(book, db, products)
        with db:
            db.execute("DELETE FROM other_speaker WHERE note_id=? AND quote=?", (note_id, own))
        assert set(trial_recommendations(book, db, products)) == {"솔향"}

        second = book.save(replace(note, drink="가상 시료 2"))
        same_text = trial_recommendations(book, db, products)
        assert [r.tasting.note_id for r in same_text["감귤"]] == [second]
        print("동일한 원문을 가진 다른 기록의 감귤 근거 보존.")

        duplicate = replace(note, body=f"{hearsay} {hearsay} {own}")
        book.save(duplicate, note_id)
        expect_refusal(db, before["감귤"], command, "원문이 바뀌")
        revised = trial_recommendations(book, db, products)
        repeated = [r for r in revised["감귤"] if r.tasting.note_id == note_id]
        assert len(repeated) == 2
        expect_refusal(db, repeated[:1], command, "어느 구절")
        print("원문 편집 후 기존 정정 보류. 같은 문장이 두 번 나오면 위치 확인 필요.")

        book.save(note, note_id)
        assert [r.tasting.note_id for r in trial_recommendations(book, db, products)["감귤"]] == [second]
        with db:
            db.execute("DELETE FROM other_speaker WHERE note_id=? AND revision=? AND start=?",
                       (note_id, revision(note.body), note.body.index(hearsay)))
        restored = trial_recommendations(book, db, products)
        assert {r.tasting.note_id for r in restored["감귤"]} == {note_id, second}
        print("정정 취소 후 두 기록의 감귤 근거 복원.")

        # A false negative preference can keep a product off the results page entirely.
        negative_quote = "배 향이 싫다고 들었다."
        counter = replace(note, body=negative_quote)
        book.save(counter, note_id)
        other = replace(note, drink="가상 시료 2", body="배 향이 좋았다.")
        book.save(other, second)
        hidden = trial_recommendations(book, db, products)
        assert "배" not in hidden
        save_selected(db, note_id, counter.body, negative_quote)
        unlocked = trial_recommendations(book, db, products)
        assert set(unlocked) == {"배"} and [r.tasting.note_id for r in unlocked["배"]] == [second]
        print("남의 불호로 숨은 배 후보를 원문에서 정정. 직접 말한 배 선호로 다시 추천.")

        same_flavor = replace(note, body=f"{hearsay} 나는 감귤 향이 좋았다.")
        book.save(same_flavor, note_id)
        save_selected(db, note_id, same_flavor.body, hearsay)
        assert [r.passage for r in trial_recommendations(book, db, products)["감귤"]] == ["나는 감귤 향이 좋았다."]
        print("같은 메모·같은 향미에서도 직접 말한 문장은 추천 근거로 보존.")
        book.save_observation(note_id, Observation("감귤", "잘 모르겠음", "미평가"))
        regular = discover(products, history(book))
        assert not any("감귤" in s.product.flavor_tags for s in regular)
        print("현재 앱의 향미 단위 피드백을 쓰면 같은 메모의 감귤 선호도 함께 빠짐.")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        run(Path(folder) / "synthetic.sqlite3")
    compare_edits()
