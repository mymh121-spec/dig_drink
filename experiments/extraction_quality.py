"""Small fixed Korean regression set. Run with python -m experiments.extraction_quality."""

from collections import Counter

from notebook import Note
from product_data import product_facts
from sensory import extract_sensory


# Fictional notes only. Score tuples within each note so independent tastes cannot
# cancel each other's errors. Numeric product values use the export units.
CASES = (
    ("도수 46%, 용량 700mL, 자몽 향이 강했고 단맛은 약했다.",
     (("자몽", "향", "느꼈음"), ("단맛", "맛", "느꼈음")), {"abv_pct": 46, "volume_ml": 700}),
    ("도수 46도에 비해 알코올 자극이 약하고 청포도 향이 강했다.",
     (("알코올 자극", "질감", "느꼈음"), ("청포도", "향", "느꼈음")), {"abv_pct": 46}),
    ("원료: 호밀, 쌀, 사과 향은 전혀 없었다.",
     (("사과", "향", "못 느꼈음"),), {"ingredients": ("호밀", "쌀")}),
    ("도수 45%, 시음 온도 15도, 30mL 한 잔.", (), {"abv_pct": 45}),
    ("맥주 5%, 원재료: 맥아 90%, 보리 10%.", (), {"category": "맥주", "abv_pct": 5, "ingredients": ("맥아", "보리")}),
    ("도수 4.5~5.0%. 용량 700~750mL.", (), {}),
    ("주종: 위스키. 12년 숙성. 맛: 토피.",
     (("토피", "맛", "느꼈음"),), {"category": "위스키", "age_months": 144}),
    ("도수 41%, 단맛은 약하고 여운은 짧았다.",
     (("단맛", "맛", "느꼈음"), ("여운", "여운", "느꼈음")), {"abv_pct": 41}),
    ("원재료: 사과, 물, 꿀. 향: 민트.", (("민트", "향", "느꼈음"),), {"ingredients": ("사과", "물", "꿀")}),
    ("도수 40%, 병 용량 500mL, 시음량 25mL.", (), {"abv_pct": 40, "volume_ml": 500}),
    ("원재료: 꿀, 생강, 향은 레몬. 맛은 커피.",
     (("레몬", "향", "느꼈음"), ("커피", "맛", "느꼈음")), {"ingredients": ("꿀", "생강")}),
    ("오렌지 향은 안 났고 바닐라 향은 뚜렷했다.",
     (("오렌지", "향", "못 느꼈음"), ("바닐라", "향", "느꼈음")), {}),
    ("위스키 43% 700mL, 청사과 향이 은은했다.",
     (("청사과", "향", "느꼈음"),), {"category": "위스키", "abv_pct": 43, "volume_ml": 700}),
    ("후추를 넣지 않았다. 목은 칼칼하다.", (("칼칼함", "질감", "느꼈음"),), {}),
    ("주종: 맥주, 바디는 가볍고 탄산감이 강했다.",
     (("바디", "질감", "느꼈음"), ("탄산감", "질감", "느꼈음")), {"category": "맥주"}),
    ("용량 330mL, 생강 향은 잘 모르겠다.", (("생강", "향", "잘 모르겠음"),), {"volume_ml": 330}),
    ("도수 0.0%, 용량 0.33L. N: mint. P: coffee.",
     (("민트", "향", "느꼈음"), ("커피", "맛", "느꼈음")), {"abv_pct": 0, "volume_ml": 330}),
    ("셰리 캐스크에서 숙성. 피니시: 오크가 길게 남았다.",
     (("오크", "여운", "느꼈음"),), {"casks": "셰리"}),
)


def comparisons():
    for i, (text, expected, facts) in enumerate(CASES, 1):
        observations = extract_sensory(text)
        yield i, "향미", Counter(expected), Counter((o.term, o.stage, o.perceived) for o in observations)
        values = ((key, v) for key, entry in facts.items()
                  for v in (entry if isinstance(entry, tuple) else (entry,)))
        extracted = product_facts(Note("", "", text))
        yield i, "제품", Counter(values), Counter((f.field, v) for f in extracted for v in f.values)


if __name__ == "__main__":
    totals = {"향미": Counter(), "제품": Counter()}
    for number, kind, expected, observed in comparisons():
        totals[kind].update(correct=(expected & observed).total(), given=observed.total(), expected=expected.total())
        if expected != observed:
            print(number, kind, "누락", list(expected - observed), "추가", list(observed - expected))
    print(f"가상 메모 {len(CASES)}건")
    for kind, counts in totals.items():
        print(f"{kind} 정밀도 {counts['correct']}/{counts['given']} · 재현율 {counts['correct']}/{counts['expected']}")
