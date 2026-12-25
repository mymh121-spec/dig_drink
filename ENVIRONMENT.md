# dig_drink 실행 환경과 의존성

**시연과 개인 노트에는 Windows용 Python만 있으면 됩니다.** 기본 검색, 시음 기록, 가격 비교와 추천은 인터넷, 외부 API 키, Rust/Cargo 없이 작동합니다.

## 필수 의존성

| 항목 | 필요한 이유 |
|---|---|
| Windows와 Python 3.10 이상 | [앱](app.py) 실행에 사용합니다. [CI](.github/workflows/notebook.yml)는 Windows에서 Python 3.10과 3.12를 검사합니다. |
| Tkinter와 Tcl/Tk | 데스크톱 창을 표시합니다. `tkinter`를 불러오지 못하면 Python 설치 관리자의 Tcl/Tk 구성 요소를 확인합니다. |
| Python의 `sqlite3` | 노트와 가격 기록을 로컬에 저장합니다. 별도 DB 서버나 SQLite 명령줄 프로그램은 필요하지 않습니다. |

## 기본 실행

저장소 루트에서 실행합니다. 기본 앱용으로 pip에서 추가 설치할 패키지는 없습니다.

```powershell
python -B app.py --demo
```

[시연 모드](demo.py)는 실행할 때마다 임시 DB와 가상 기록을 만듭니다. 창을 닫으면 시연 중 변경 사항이 사라집니다. 개인 Markdown 가져오기는 비활성화됩니다.

개인 기록을 계속 저장하려면 시연 창을 닫고 다음 명령을 실행합니다.

```powershell
python -B app.py
```

개인 시음 원문과 DB는 PC에 보관하고 Git에 올리지 않습니다.

## 선택 의존성

| 기능 | 추가로 준비할 항목 |
|---|---|
| 제품과 자료의 원본 보기 | 외부 링크를 열 때 사용할 기본 브라우저와 인터넷 연결 |
| 자연어 검색 조건 정리 | FreeLLMAPI 데스크톱 앱 또는 로컬 서버 중 하나 |
| [기사 HTML 분석](experiments/review_origins.py) | 로컬 HTML 파일을 분석할 때 `beautifulsoup4` |
| [어휘표 교환](experiments/review_vocabulary.py)과 [가격 조건 실험](experiments/price_conditions.py) | RDF 변환과 비교를 사용할 때 `rdflib` |
| [시음 정정 이력](experiments/review_corrections.py)과 [레시피 변경 비교](experiments/recipe_versions.py) | 라이브러리와 비교하는 실험에 각각 `sqlite-history`와 `deepdiff` |

실험 전용 패키지는 해당 실험을 재현할 때만 별도 가상환경에 설치합니다. 실험별 버전과 실행 옵션은 [README](README.md)에 있습니다.

## 외부 API와 키

[FreeLLMAPI 연동](freellmapi.py)을 쓰려면 앱의 **FreeLLMAPI로 조건 정리**에서 데스크톱 앱(포트 `31415`) 또는 로컬 서버(포트 `3001`)를 선택하고 본인 통합 키와 모델 ID를 입력합니다. 모델 기본값은 `auto`입니다.

**문장 전송**을 누르면 검색 문장과 공개 카탈로그의 조건 목록이 전송됩니다. 연결한 모델 제공자가 검색 문장을 받을 수 있으므로 개인 메모를 넣지 않습니다. 키는 실행 중에만 유지됩니다. 서비스 연결이 없어도 앱에서 검색 조건을 직접 지정할 수 있습니다.

## 설치 확인과 테스트

```powershell
python -B -c "import tkinter, sqlite3; print(tkinter.TkVersion, sqlite3.sqlite_version)"
python -B -m unittest discover -q
python -B -m experiments.tasting_reassignment
python -B -m experiments.price_conditions
```

첫 명령에서 두 버전이 나오면 기본 모듈을 불러올 수 있습니다. 뒤의 세 명령은 CI와 같은 회귀 검사와 가상 기록 실험입니다. 개인 DB와 API 키는 필요하지 않습니다.

[README로 돌아가기](README.md)
