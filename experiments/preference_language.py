"""Compare local preference evidence on synthetic notes. Run with -m experiments.preference_language."""
import argparse
import re
from dataclasses import replace

from catalog import Product
from discovery import Tasting, discover
from notebook import Note


ORDINARY = [
    ('감귤 향이 좋았어.', {'+감귤'}),
    ('솔향이 좋더라.', {'+솔향'}),
    ('구운 배 향은 별로였다.', {'-구운 배'}),
    ('피트 향은 내 취향이 아니었다.', {'-피트'}),
    ('사과 향이 마음에 들었다.', {'+사과'}),
    ('나는 배 향이 좋다고 생각했다.', {'+배'}),
    ('솔향이 싫다고 느꼈다.', {'-솔향'}),
    ('감귤 향이 좋았다고 동생한테 말했다.', {'+감귤'}),
    ('배 향이 싫었다는 리뷰를 읽었다.', set()),
    ('피트 향이 좋았다는 얘기를 들었다.', set()),
    ('사과 향이 좋다고들 한다.', set()),
    ('라벨에는 솔향이 좋다고 적혀 있었다.', set()),
    ('감귤 향이 좋았다는 평이 많았다.', set()),
    ('피트 향이 좋았으면 샀을 텐데.', set()),
    ('솔향이 좋으면 한 병 사야겠다.', set()),
    ('사과 향이 좋을지 궁금하다.', set()),
    ('구운 배 향을 느끼지 못했다.', set()),
    ('감귤 향은 안 나서 좋았다.', set()),
    ('피트 향이 있다고는 못하겠다.', set()),
    ('솔향이 전혀 없지는 않았다.', set()),
    ('배 향은 좋았고 피트 향은 싫었다.', {'+배', '-피트'}),
    ('평론가는 사과 향을 좋아했다. 나는 솔향이 별로였다.', {'-솔향'}),
    ('피트 향이 좋다고 들었지만 나는 감귤 향이 좋았다.', {'+감귤'}),
    ('사과 향을 더 넣으면 좋겠다. 지금은 배 향이 좋다.', {'+배'}),
]

CONTRASTS = [
('내가 사과 향이 좋다고 했다.',{'+사과'}),
('배가 좋다고 한 건 시음회 진행자였다.',set()),
('피트 향이 좋다고 하길래 샀다.',set()),
('감귤 향이 좋다길래 샀다.',set()),
('솔향이 좋다던데 나는 잘 모르겠다.',set()),
('감귤 향이 좋았다고 후기에 내가 직접 썼다.',{'+감귤'}),
('피트 향이 좋았다는 평과 달리 나는 피트 향이 싫었다.',{'-피트'}),
('식으면 배 향이 좋았다.',{'+배'}),
('사과 향이 좋으면 좋겠다고 들었다.',set()),
('솔향이 좋았다고 쓰려다 다시 맡고 지웠다.',set()),
('구운 배 향이 아주 좋더라.',{'+구운 배'}),
('피트 향은 안 느껴졌는데 사과 향은 좋았다.',{'+사과'}),
('감귤 향은 별로다. 동생은 배 향이 좋았대.',{'-감귤'}),
('구운 배 향은 마음에 들지 않았다.',{'-구운 배'}),
('피트가 좋다고, 내가 말했잖아.',{'+피트'}),
('나는 어제 솔향이 좋다고 들었다.',set()),
]

WORD_SENSES = [
    ('배 향이 은은해서 좋았다.', {'+배'}),
    ('구운 배 향이 좋았다.', {'+구운 배'}),
    ('이번 잔은 두 배로 좋았다.', set()),
    ('안주 덕에 배가 불러서 좋았다.', set()),
    ('배를 타고 마셔서 좋았다.', set()),
    ('구운배 향이 좋았다.', {'+구운 배'}),
    ('피트 향이 좋았다.', {'+피트'}),
    ('숙소의 피트니스 시설이 좋았다.', set()),
]

DESCRIPTORS = ("감귤", "피트", "사과", "배", "솔향", "구운 배")


def make_inputs():
    example = Product("Demo", "시연 후보", "가상 생산자", "한국", "맥주", "", (),
                      "https://example.org/demo", "2026-04-01")
    products = [replace(example, catalog_id=f"example-{i}", flavor_tags=(term,))
                for i, term in enumerate(DESCRIPTORS)]
    # Two positive controls keep even a negative reason visible after the app ranks candidates.
    controls = [Tasting(Note("2026-03", f"가상 기준 시료 {i}", "시연"), "시연",
                        feedback=[(term, "느꼈음", "좋았음") for term in DESCRIPTORS])
                for i in range(2)]
    return products, controls


def evidence(products, controls, text):
    sample = Tasting(Note("2026-04", "가상 입력", text), "시연")
    reasons = []
    for suggestion in discover(products, [*controls, sample]):
        for reason in suggestion.reasons:
            if reason.tasting is sample:
                sign = "+" if reason.positive else "-"
                reasons.append((sign + suggestion.product.flavor_tags[0], reason.passage))
    return reasons


def defer_by_text(passage):
    if re.search(r"(?:좋|싫|맛있|맛없)(?:았|었)?(?:으?면|다면)", passage):
        return True
    quote = re.search(r"다고|다는|라고|라는", passage)
    if not quote:
        return False
    rest = passage[quote.end():]
    if re.search(r"들었|듣|적혀|쓰여|읽|평이|평을|후기|리뷰|얘기|이야기|소문", rest):
        return True
    return (bool(re.match(r"\s*(?:들\s*)?(?:한다|하더라|해요|했다)", rest))
            and not re.search(r"나는|제가|내가|저는|난\s", passage))


def defer_by_tokens(tokens):
    for i, token in enumerate(tokens):
        before = tokens[:i]
        if token.tag == "EC" and token.form in ("면", "으면", "다면"):
            predicate = next((t.form for t in reversed(before) if t.tag != "EP"), "")
            if predicate in ("좋", "싫", "맛있", "맛없"):
                return True
        if token.form not in ("다고", "다는", "라고", "라는") or token.tag not in ("EC", "ETM", "EF"):
            continue
        after = tokens[i + 1:]
        if any(t.form in ("듣", "적히", "쓰이", "읽", "평", "후기", "리뷰", "얘기", "이야기", "소문") for t in after):
            return True
        verb = next((t for t in after if t.tag.startswith(("VV", "VA", "VX"))), None)
        if verb and verb.form == "하" and not any(t.form in ("나", "저") and t.tag == "NP" for t in before):
            return True
    return False


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--kiwi", action="store_true", help="also evaluate an installed kiwipiepy model")
    options = args.parse_args()
    filters = {"기존": lambda passage: False, "문자열 규칙": defer_by_text}
    if options.kiwi:
        try:
            from kiwipiepy import Kiwi
        except ModuleNotFoundError as exc:
            if exc.name != "kiwipiepy":
                raise
            args.error("--kiwi 사용에는 kiwipiepy가 필요합니다. 이 실험의 검증 버전은 0.25.1입니다.")

        analyzer = Kiwi(num_workers=1)
        filters["Kiwi 규칙"] = lambda passage: defer_by_tokens(analyzer.tokenize(passage))

    products, controls = make_inputs()
    for label, cases in (("기본 표현", ORDINARY), ("구어체·인용 대조", CONTRASTS), ("단어 뜻", WORD_SENSES)):
        observed = [(expected, evidence(products, controls, text)) for text, expected in cases]
        for name, defer in filters.items():
            exact = extra = missed = 0
            for expected, reasons in observed:
                actual = {term for term, passage in reasons if not defer(passage)}
                exact += expected == actual
                extra += len(actual - expected)
                missed += len(expected - actual)
            print(f"{label} / {name}   일치 {exact}/{len(cases)}   잘못 붙인 향미·선호 {extra}   누락 {missed}")


if __name__ == "__main__":
    main()
