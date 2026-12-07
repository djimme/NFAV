# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 투자 준비 사항 점검 (먼저 읽기)

이 저장소는 투자 준비(데이터·코드·스킬) 작업의 일부다. 진행상황과 결정사항은 아래 점검표(대시보드)를 기준으로 한다. 정보 하나는 한 파일에만 적는다 (2026-12-07 정리).

- 점검표(대시보드): `E:\Investment\투자 준비 사항 점검.html` — 단계별 상태, 지금 할 일, 정기 일정, **결정 대기(여기에만)**, 최근 이력 10줄
- 장부: `docs/NFAV 데이터 전환 현황.xlsx` — 데이터 현황, 할 일(진행 중인 것만), 작업 기록(이력 전체), 커밋 내역, 완료한 일
- 데이터 구조: `docs/NFAV 데이터 기반 재설계 검토 요약.html` — 층별 데이터·파일·쓰는 곳·점검 기준, 전략별 데이터, 전환 결과
- 근거 보관: `docs/데이터 소스 참고.html` — 검증 수치, FnGuide 이용안내·수집 범위, 업종 분류
- 운영 규칙: `E:\Investment\PROJECT_GUIDE.md`. 12/6 이전 판 관리 파일은 `docs/_보관/`

확정 결정 (2026-11-24):
- 매매 증권사는 **KB증권**. 자동 매매는 종목 발굴 체계가 갖춰진 뒤 진행. `agent_main.py`·`agent_kis_api.py`(KIS)는 기존 코드로 두되 주 경로 아님. KIS API는 데이터 검증용
- **FnGuide 컨센서스 수집 유지** (`fngCollect.py consensus`). 대체 소스 검증 후에도 대비용으로 계속 수집. 개인 분석용, 배포 금지
- 기업분석 기본 스킬은 `company-analysis-kr`

최우선 목표: 스크리닝 결과를 기업·산업 분석 스킬(`industry-map-korean`, `company-analysis-kr`, `price-decoder-korean`)과 하나로 연결.

> 현재 수집 엔트리는 `apiCollect.py`(DART·KRX·ECOS), `sectorCollect.py`(업종), `fngCollect.py`(FnGuide 보조)이고, 전략은 `strat_*.py`, API 키는 `.env`(`fin_utils.get_env`)다.

폴더·전략 (2026-11-25):
- 로컬 폴더 이름을 `invest_sec` (`E:\Github\invest_sec`)로 바꾸기로 확정. GitHub 저장소 이름(`djimme/NFAV`)과 원격 이름(`NFAV`)은 그대로 둔다 (git은 폴더 이름과 무관). 폴더·저장소 이름을 직접 바꾸는 순서는 `docs/폴더·저장소 이름 변경 안내.html`
- 전략 설명: `docs/종목 선정 전략 설명.html`(풀어 쓴 설명), `strategy.md`(파라미터 레퍼런스)
- 전략 입력은 모두 DART·KRX (2026-11-28): 종목 목록 = KRX 리스트(`corpCode/corplist_merged_*.xlsx`), 재무비율 = `dart_ratio`, 팩터 점수 = `python apiCollect.py factor`(`krxFactor.py`) → `derived/factor_YYYY_MM.xlsx`. FnGuide 파일은 읽지 않는다(되돌리기: `.env` 의 `NFAV_BASE_SOURCE`·`NFAV_RATIO_SOURCE`·`NFAV_FACTOR_SOURCE` = `fnguide`). Greenblatt는 EV/EBIT 기준으로 사용
- Greenblatt는 EV 음수(순현금 > 시가총액) 영업흑자 종목을 수익수익률 공동 1위로 넣고 결과의 `비고` 열에 적는다 (2026-12-03, `include_negative_ev = True`). 후보 전체는 결과 엑셀의 `Greenblatt_EV음수` 시트
- FnGuide 정기 수집은 컨센서스 하나다 (2026-12-03). snapshot·finance·ratio·investidx는 DART·KRX로 대체돼 달마다 받지 않는다. 코드는 남겨 두고 DART 집계 규칙을 고친 뒤 대조할 때만 `python fngCollect.py compare`로 받는다. 항목별 대체 경로와 차이는 `docs/데이터 소스 참고.html`의 'FnGuide 수집 범위' 절
- 가치함정 필터: `python apiCollect.py dart_risk`(`dartRisk.py`) → `derived/dart_risk_YYYY_MM.xlsx` → `strat_utils.apply_value_trap_filter`. 설정은 `agent_config.COMMON_FILTERS["value_trap"]`

## 관리 파일 갱신 규칙 (2026-11-30)

코드·데이터·결정이 바뀌는 작업을 하면, 따로 요청받지 않아도 그 작업과 관련된 관리 파일을 같은 작업 안에서 갱신하고, 마무리 답변에 **갱신한 관리 파일과 바꾼 내용**을 적어 알린다. 갱신할 것이 없으면 "갱신할 관리 파일 없음"이라고 적는다.

| 관리 파일 | 갱신하는 경우 | 갱신 내용 |
|-----------|--------------|-----------|
| `E:\Investment\투자 준비 사항 점검.html` | 단계 상태·할 일·결정·정기 일정이 바뀌는 작업 | 해당 칸을 고쳐 쓴다(덧붙이지 않음). "최근 이력" 맨 위에 100자 이내 한 줄, 10건 넘으면 맨 아래 줄 삭제. 결정 대기는 이 문서에만 두고, 정하면 지우고 '확정된 결정'·규칙 파일로 옮긴다 |
| `docs/NFAV 데이터 전환 현황.xlsx` | 커밋, 데이터 수집·생성, 할 일 변화, 모든 작업의 기록 | `작업 기록`(작업마다 맨 위 한 줄: 날짜·내용·커밋 — 상세는 여기), `커밋 내역`(커밋마다 한 줄), `데이터 현황`(파일·기준일·종목 수), `할 일`(진행 중인 것만, 메모는 현재 상태만 — 끝나면 행을 `완료한 일`로 옮김). `(완) 전환 계획`은 고치지 않음 |
| `docs/NFAV 데이터 기반 재설계 검토 요약.html` | 데이터 구조(층·소스·파일·쓰는 곳)가 바뀔 때만 | 층별 데이터 표, 전략별 데이터 표, 한눈에 보기 그림. 날짜별 경과는 적지 않음 |
| `docs/데이터 소스 참고.html` | 새 데이터 소스를 조사·검증했을 때 | 해당 절 |
| `docs/종목 선정 전략 설명.html`, `strategy.md` | 전략 로직·파라미터 변경 | 해당 전략 설명 |
| `docs/(완) 파일 정리 검토.html`, `E:\Investment\(완) 투자 작업 현황 중복 점검 2026-12-04.html` | 갱신하지 않는다 (종료. 별도 지시가 있을 때만) | — |
| `CLAUDE.md` | 실행 방법·코드 구조·캐시·규칙 변경 | 해당 절 |

- `docs/NFAV 데이터 전환 현황.xlsx`는 Excel(COM)로 열어 고친다. openpyxl로 저장하면 상태 드롭다운(데이터 유효성)이 사라진다. 파일이 Excel에 열려 있어 저장하지 못하면 그 사실을 알린다.
  - Excel(COM)은 반드시 `scripts/excel_com.ps1`의 `Invoke-ExcelWorkbook`으로 연다 (`. .\scripts\excel_com.ps1` 후 `Invoke-ExcelWorkbook -Path '...' -Action { param($wb) ... }`). `New-Object -ComObject Excel.Application`·`win32com`으로 Excel을 직접 띄우지 않는다 — `Quit()`·COM 해제가 빠지면 닫히지 않은 EXCEL.EXE(`/automation -Embedding`)가 쌓인다 (2026-12-01).
- `docs/`와 `E:\Investment`는 git 밖이라 커밋 뒤에 커밋 해시까지 넣어 갱신한다.
- 결과 엑셀(`derived/*.xlsx`)을 만드는 코드를 고쳤으면 다시 실행해 결과 파일도 새로 만든다.

## Project Overview

NFAV는 한국 주식 가치투자용 종목 선별 도구다. DART·KRX 원천 데이터로 재무 지표를 직접 계산하고, 다섯 가지 전략(PEG, Piotroski, Greenblatt, 멀티팩터, NCAV·NFAV)으로 순위를 매겨 엑셀로 낸다.

## Excel 저장 규칙

데이터를 파일로 저장할 때는 반드시 Excel(.xlsx) 형식을 사용하고, `fin_utils.save_styled_excel()` 함수를 통해 저장한다. CSV 저장은 사용하지 않는다.

적용되는 서식:
- 글꼴: 맑은 고딕, 10pt
- 맞춤: 상하 가운데, 좌우 가운데

```python
from fin_utils import save_styled_excel
save_styled_excel(df, "derived/output.xlsx")
```

## 커밋 메세지 포맷

1. **기능: [간단한 설명]**
2. **변경사항 (사용자: X% | Claude: Y%)**
   - 사용자 작성 (X%): [사용자가 작성한 변경사항들]
   - Claude 작성 (Y%): [Claude가 작성한 변경사항들 (파일 경로 포함)]

   🤖 Generated with Claude Code / Co-Authored-By: Claude <noreply@anthropic.com>

<!--
## Code Quality Tools

After modifying code, always run linting and type checking:

```bash
# Run all checks (recommended)
ruff check .              # Fast linter (checks style, imports, bugs)
mypy .                    # Type checker
flake8 .                  # Traditional linter

# Auto-fix issues with ruff
ruff check --fix .        # Auto-fix linting issues
ruff format .             # Auto-format code

# Run specific file checks
ruff check strat_utils.py
mypy strat_utils.py
```

Configuration files:

- [pyproject.toml](pyproject.toml) - ruff and mypy settings
- [.flake8](.flake8) - flake8 settings

All tools are configured to:

- Allow Korean variable names (한글 변수명 허용)
- Use 120 character line length
- Exclude venv, derived, and corpCode directories
-->

## 실행 방법

```bash
# 1) 종목 리스트 (달마다 한 번) → corpCode/corplist_merged_YYYYMM.xlsx
python krxStocks.py

# 2) 원천 데이터 수집 (DART·KRX) → derived/*.xlsx
python apiCollect.py dart_balance     # 재무상태표
python apiCollect.py dart_finance     # 손익계산서·현금흐름표
python apiCollect.py dart_ratio       # 재무비율·EPS·BPS·PER·PBR
python apiCollect.py dart_risk        # 가치함정 점검 자료
python apiCollect.py krx_marketcap    # 시가총액
python apiCollect.py factor           # 팩터 점수 (dart_ratio 다음에 실행)
python sectorCollect.py               # 업종 분류 (WI26·KRICS)

# 3) 컨센서스 (달마다 — 그 달에 받지 않으면 다시 구할 수 없다)
python fngCollect.py consensus        # FnGuide 컨센서스 (유지 — FnGuide에서 달마다 받는 유일한 모듈. `all`도 같다)
python apiCollect.py kis_opinion      # KIS 증권사별 목표주가·투자의견 → derived/kis_opinion_YYYY_MM.xlsx
python apiCollect.py kis_estimate     # KIS 추정실적(한국투자증권이 맡은 약 130종목) → derived/kis_estimate_YYYY_MM.xlsx

# 3-1) 검증 (수집을 마친 뒤) → derived/verify_YYYY_MM.xlsx
python verifyData.py                  # 내부 점검 + KIS·FnGuide 목표주가 대조 + 컨센서스 추정치 검증 (API 호출 없음)
python verifyData.py kb               # + KB 주당 지표 표본
python verifyData.py kb fnguide       # + DART↔FnGuide 칸 단위 대조 (DART 집계 규칙을 고친 뒤에만. 먼저 python fngCollect.py compare)

# 4) 전략 실행 → derived/agent_result_YYYYMMDD_HHMM.xlsx
python agent_main.py

# 5) 텐배거 백테스트 → derived/tenbagger_{시작일}_{종료일}.xlsx
python backtest/tenbagger.py --start 2020-03-19 --end 2025-12-30
```

정기보고서 원문 다운로드 (2026-12-04, `dartReport.py`): 종목코드나 회사명으로 사업·반기·분기보고서 최종본을 받아 `E:\Investment\gen\{회사명}\DART공시\`에 둔다(`.env`의 `INVEST_GEN_DIR`로 변경). `pdf`는 DART 웹의 PDF 다운로드(본문+첨부 합본, 스킬 입력용), `xml`은 OpenAPI `document.xml` 원본. 이미 받은 파일은 건너뛴다. **스킬 입력용은 PDF만 받는다**(페이지 출처 필요, XML은 본문 중복 + 별첨 감사보고서뿐 → 코드 파싱이 필요할 때만).
PDF 옆에 같은 이름의 `.txt`(맨 위 목차 섹션→쪽, 쪽마다 `===== p.N =====`, N = PDF 하단 'Page N')를 함께 만든다(`pypdf`, 없으면 `pdftotext`; `--no-text`로 끔). `company-analysis-kr` 스킬은 한국 기업이면 이 폴더를 먼저 보고, 없으면 `dartReport.py {회사} -n 3`을 실행해 `.txt`로 모드 B(쪽 출처) 분석을 한다. 저장 위치 기본값: `INVEST_GEN_DIR` → `E:\Investment\gen` → NFAV 옆 `Investment/gen`(원격 연결 환경).
```bash
python dartReport.py 005930                                  # 최근 사업보고서 1건, PDF
python dartReport.py 삼성전자 SK하이닉스 -n 3                # 최근 3개년 PDF
python dartReport.py 005930 --kind 사업 반기 분기 --from 2023 --to 2025
```

DART 팩 (2026-12-05, `dartPack.py`): 스킬에 넣을 숫자를 API로 뽑는다 → `gen\{회사명}\DART공시\DART팩_FY{연도}.md`(+ .json). 기업개황, 핵심 재무 5년(각 연도 사업보고서 당기 값, 연결 우선: 매출·영업이익·지배주주순이익·영업CF·CapEx·FCF·이자부부채·현금·순차입금·부채총계), 배당 3년, 주식 수·자기주식 3년, 최대주주, 사업보고서 .txt 목차 쪽. 사업보고서 PDF(3개년)도 없으면 받는다. 캐시는 `derived/dart_cache`(dartFinance와 공유). 글은 PDF 텍스트, 숫자는 팩으로 나눈 이유는 `E:\Investment\dart-투자정보-자동화-설계초안.md` 머리 표시.
```bash
python dartPack.py 삼성전기                    # 사업보고서 PDF 3개년 + 팩
python dartPack.py 005930 000660 --no-report   # 팩만
python dartPack.py --result latest --top 10    # 최신 전략 결과(종합랭킹) 상위 10종목 일괄 (--sheet NFAV 등)
```
- `dartReport.find_corp`는 KRX 상장 목록(`corpCode/corplist_merged_*.xlsx` 최신)을 먼저 찾고, 없을 때만 상장폐지 회사까지 본다(2026-12-05).
- `dartReport.fetch_document(rcept_no)`: 공시 원문 zip 바이트(한도 초과 020은 RuntimeError). `backtest/tb_contract_docs.py`도 이것을 쓴다(2026-12-05 공용화).

모듈 뒤에 `test 종목코드`를 붙이면 그 종목만 시험 수집한다(결과 파일 이름에 `_test`가 붙고 전략은 읽지 않는다). 예: `python apiCollect.py dart_ratio test 005930`. `fngCollect.py`도 같다(2026-12-03부터 — 그전에는 `_test`가 붙지 않아 시험 실행이 그 달 파일을 덮어썼다).

DART 모듈은 진행 기록이 있으면 "남은 종목 0"으로 끝난다. 새 분기 보고서를 반영하거나 집계 규칙을 고친 뒤에는 `refresh`를 붙인다(응답 캐시는 그대로 쓴다). 순서: `dart_balance refresh` → `dart_finance refresh` → `dart_ratio refresh` → `factor`.

## 코드 구조

| 구분 | 파일 | 역할 |
|------|------|------|
| 종목 리스트 | `krxStocks.py` | KRX 종목 리스트(스팩 제외, ETF·ETN 분리) |
| 수집 엔트리 | `apiCollect.py` | DART·KRX·KB 수집 모듈 실행, 중간 저장·이어받기 |
| DART | `dartFinance.py`(재무상태표), `dartIncome.py`(손익·현금흐름), `dartRatio.py`(재무비율·주당 지표), `dartRisk.py`(가치함정), `dartXbrl.py`(감가상각 XBRL) | OpenDART API |
| KRX·기타 | `krxMarketCap.py`(시가총액·시세), `krxFactor.py`(팩터 점수), `ecosFx.py`(환율), `kbMarketCap.py`(KB증권 시가총액, 대체 소스) | |
| 컨센서스 검증 | `kisOpinion.py` | KIS 종목투자의견(증권사별 목표주가·투자의견)과 종목추정실적(한국투자증권 1곳의 추정 매출·영업이익·EPS, 맡은 종목만 값이 온다). 조회는 `.env`의 `KIS_PAPER`와 무관하게 실전 서버를 쓴다. `KIS_PAPER`는 주문 코드(`agent_kis_api.py`)의 모의·실전 구분이라 조회 때문에 바꾸지 않는다 |
| 검증 | `verifyData.py` | 4층 검증: 1·2층 내부 점검, KIS↔FnGuide 목표주가·추정실적, 컨센서스 추정치 검증(실적 칸↔DART, 지난달 파일과의 연속성, 과거 실적의 컨센서스 대비 차이, 3분기 진행률), KB 주당 지표 표본, DART↔FnGuide 대조(`scripts/compare_*.py` 호출) |
| 업종 | `sectorCollect.py` | WI26·KRICS 업종 분류 → `sector_map` |
| FnGuide(보조) | `fngCollect.py`, `fnguideConsensus.py`, `fnguideSnapshot.py`, `fnguideFinance.py`, `fnguideFinanceRatio.py`, `fnguideInvestIdx.py` | 달마다 받는 것은 컨센서스(`consensus`)뿐. 나머지 네 모듈은 대조용(`compare`)으로 코드만 남김 |
| 전략 | `strat_peg.py`, `strat_piotroski.py`, `strat_greenblatt.py`, `strat_multifactor.py`, `strat_ncav_nfav.py`, `strat_utils.py`(입력 로딩·공통 필터) | 파라미터는 `agent_config.py`, 설명은 `strategy.md` |
| 실행 | `agent_main.py`, `agent_strategies.py`, `agent_config.py`, `agent_kis_api.py`(KIS, 주 경로 아님) | |
| 공통 | `fin_utils.py` | 엑셀 저장, `.env` 읽기, FnGuide 페이지 받기 |
| 백테스트 | `backtest/tenbagger.py`(실행·집계), `backtest/tb_data.py`(KRX 일별 시세·시작일 시점 재무) | 텐배거 백테스트. 시작일 시점 값에 `strat_*.py` 를 그대로 적용한다. 업종 집계는 `sector_map`의 WI26·KRICS 기준. 2026-11-10 1차 분석 스크립트(`tb_*.py` 9개)는 옮기지 않고 지웠다 |
| 로컬 전용(git 밖) | `scripts/`, `docs/` | DART↔FnGuide 대조 스크립트, 문서 |

옛 NCAV·PEG 스크립트(`calc_NCAV.py`, `calc_NFAV.py`, `ncav_*.py`, `nfav.py`, `plpeg_*.py`)와 `temp_comp/`는 2026-11-29 삭제했다. 필요하면 git 이력(`7d92e31` 이전)에서 꺼낸다.

## 데이터 파일과 캐시

전략이 읽는 파일은 `agent_config.DATA_CONFIG`에 패턴으로 적혀 있고, 패턴마다 가장 최근 파일 하나만 읽는다(`strat_utils._latest_file`).

`derived/` 아래 캐시:

| 폴더 | 내용 | 지워도 되는가 |
|------|------|--------------|
| `dart_cache/` | DART 응답 원본 | 지우지 않는다 (공시 원본은 바뀌지 않고 다시 받는 데 오래 걸린다) |
| `krx_cache/` | KRX 일별 시세 | 지우지 않는다 (팩터 점수·백테스트가 함께 쓴다. 백테스트는 기간 안의 모든 거래일을 받는다 — 하루 약 0.9MB) |
| `tb_cache/` | 백테스트 캐시: 연도별 일별 시세 묶음(`krx_daily_*.pkl`), 시작일 시점 재무 진행 기록(`pit_*.pkl`), 휴장일(`krx_days.json`) | 다시 만들 수 있다 (원본은 `krx_cache`·`dart_cache`). `dart_multi_*`·`*_pack.json` 은 1차 분석 자료로 지금 코드는 읽지 않는다 |
| `ecos_cache/`, `kb_cache/` | 환율, KB 토큰·하루 단위 응답 | 다시 받을 수 있다 |
| `kis_cache/` | KIS 투자의견·추정실적(`est_*.json`) 하루 단위 응답, 조회용 토큰(`token_real.json`) | 지워도 된다. 다만 지난 날짜의 의견은 1년이 지나면 다시 받을 수 없으니 `kis_opinion_YYYY_MM.xlsx`는 남긴다 |
| `_api_tmp/` | 수집 진행 기록(`*.pkl`) | 지우면 다음 수집이 처음부터 다시 돈다 (응답 캐시는 그대로 사용) |
| `fnguide_{종류}_{YYYY-MM}/` | FnGuide 페이지 원본. 컨센서스는 달마다 새 폴더, 나머지는 2026-11이 마지막(대조용으로 받을 때만 생긴다) | 컨센서스는 남긴다(엑셀을 다시 만들 수 있는 유일한 원본). 나머지는 엑셀로 만든 뒤 지워도 된다 |

- 2026-04 FnGuide 원본(개편 전 화면)은 2026-11-29 삭제했다. 그때 뽑은 값은 `derived/*_2026_04*.xlsx`에 남아 있다.
- `corpCode/corplist_merged_*.xlsx`는 지난 달 파일도 지우지 않는다. `backtest/`가 모두 읽어 업종을 붙인다(지난 리스트에만 있는 상장폐지 종목의 업종이 남는다).

## API 키

키는 코드에 넣지 않고 `.env`에 둔다(`fin_utils.get_env`로 읽는다. 템플릿은 `.env.example`). `.env`는 커밋하지 않는다.

## 데이터 형식

- 종목코드는 6자리 문자열이다(예: `'005930'`). 엑셀에서 읽을 때 `dtype=str`로 읽고 `zfill(6)` 한다.
- 컬럼 이름과 값은 한글이다. 고칠 때 이름을 그대로 유지한다. DART에서 온 값은 DART 컬럼 이름을 쓴다.
- `기준기간`·`최근보고서`는 기간말이 속한 달력 분기다(`2026/3Q` = 2026년 7~9월에 끝난 기간). 3월 결산사의 반기보고서(9월 말)도 `2026/3Q`로 적는다. DART 보고서 종류는 `보고서` 열(11013 1분기·11012 반기·11014 3분기·11011 사업)에 있다.
- FnGuide 지표 접미사: `_y-N`(N년 전 연간), `_q-N`(N분기 전).
