"""
FnGuide 기반 투자지표 수집 공통 Entry

krxStocks 종목 기본정보 + FnGuide 각 페이지 투자지표를 결합하여
전체 종목 DataFrame을 생성하고 Excel로 저장한다.

수집 범위 (2026-12-03 축소): 달마다 받는 것은 FnGuide 에서만 구할 수 있는 컨센서스 하나다.
나머지 네 모듈은 DART·KRX 로 같은 값을 만들 수 있어 정기 수집에서 뺐다. 코드는 남겨 두고,
DART 집계 규칙을 고친 뒤 대조가 필요할 때만 받는다 (항목별 대체 경로와 차이: docs/NFAV 데이터 기반 재설계 검토 요약.html
의 'FnGuide 수집 범위' 절).

정기 수집 (달마다 — 그 달에 받지 않으면 다시 구할 수 없다):
  consensus - FnGuide 컨센서스 (추정 실적 평균·목표주가·투자의견, 1·3·6개월·1년 전 값, 실적의 컨센서스 대비 차이)
  all       - 정기 수집 모듈 전체 (지금은 consensus 하나)

대조용 (필요할 때만 — 정기 수집 아님):
  snapshot  - FnGuide Snapshot (SVD_Main)            → DART 재무비율(dart_ratio)·KRX 시가총액으로 대체
  finance   - FnGuide Finance (SVD_Finance)          → DART 손익·현금흐름(dart_finance)으로 대체
  ratio     - FnGuide Finance Ratio (SVD_FinanceRatio) → DART 재무비율(dart_ratio)로 대체
  investidx - FnGuide Investment Index (SVD_Invest)  → 팩터 점수 직접 계산(factor), 주당 지표는 dart_ratio 로 대체
  compare   - 위 대조용 네 모듈을 차례로 수집 (python verifyData.py fnguide 를 새로 돌리기 전에)
"""
import os
import re
import pandas as pd
from datetime import datetime
import multiprocessing as mp
import krxStocks
from fin_utils import save_styled_excel, save_styled_excel_multisheet


# ── 모듈 설정 ──────────────────────────────────────────────

MODULE_CONFIG = {
    'snapshot': {
        'extra_base_fields': ['마켓분야', 'WI26분야', '결산월'],
        'skip_keys': {'종목명', '마켓분야', 'WI26분야', '결산월'},
        'indicator_order': [
            '영업이익률(%)', '부채비율(%)', '유보율(%)', '순이익률(지배)(%)',
            'PER(배)', 'EPS(원)', 'PBR(배)', 'BPS(원)',
            'ROA(배)', 'ROE(배)', '현금배당수익률(%)', '발행주식수(천주)',
        ],
        'description': 'FnGuide Snapshot (SVD_Main)',
        'output_prefix': 'snapshot',
    },
    'finance': {
        'extra_base_fields': ['마켓분야', 'WI26분야', '결산월'],
        'skip_keys': {'종목명', '마켓분야', 'WI26분야', '결산월'},
        'indicator_order': [
            # 손익계산서 — 비금융
            '매출액', '매출원가', '매출총이익',
            # 손익계산서 — 은행/금융지주
            '순영업이익',
            # 손익계산서 — 보험
            '영업수익', '영업비용',
            # 손익계산서 — 공통 ('법인세비용차감전계속사업이익'을 '법인세비용'보다 앞에 둔다: 부분문자열 매칭)
            '판관비', '영업이익', '법인세비용차감전계속사업이익', '법인세비용', '당기순이익',
            # 현금흐름표 — 공통
            '영업활동현금흐름', '투자활동현금흐름', '재무활동현금흐름', '현금성자산증가',
        ],
        'description': 'FnGuide Finance (SVD_Finance)',
        'output_prefix': 'finance',
    },
    'ratio': {
        'extra_base_fields': ['마켓분야', 'WI26분야', '결산월'],
        'skip_keys': {'종목명', '마켓분야', 'WI26분야', '결산월'},
        'indicator_order': [
            # 안정성
            '유동비율', '당좌비율', '부채비율', '유보율', '순부채비율', '이자보상배율', '자기자본비율',
            '예대율', '유가증권보유율', '운용자산비율',
            # 성장성
            '매출액증가율', '판매비와관리비증가율', 'EPS증가율', '영업이익증가율',
            'EBITDA증가율', '당기순이익증가율(지배)', '총자산증가율', '대출채권증가율', '예수부채증가율',
            # 수익성 (ROIC → ROE 순서: 부분문자열 매칭 오작동 방지)
            '매출총이익률', '세전계속사업이익률', '영업이익률', 'EBITDA마진율',
            'ROIC', 'ROA', 'ROE',
            '순이자마진율', '예대마진율', '영업수지율',
            '당기순이익이익률(지배)', '손해율', '순사업비율',
            # 활동성
            '총자산회전율', '총부채회전율', '자기자본회전율', '순운전자본회전율',
        ],
        'description': 'FnGuide Finance Ratio (SVD_FinanceRatio)',
        'output_prefix': 'finance_ratio',
    },
    'investidx': {
        'extra_base_fields': ['마켓분야', 'WI26분야', '결산월'],
        'skip_keys': {'종목명', '마켓분야', 'WI26분야', '결산월'},
        'indicator_order': [
            # 멀티팩터 스타일 분석 — 팩터별 (종목, 업종) 쌍 순서
            '팩터_업종명',
            '베타_종목', '베타_업종',
            '배당성_종목', '배당성_업종',
            '수익건전성_종목', '수익건전성_업종',
            '성장성_종목', '성장성_업종',
            '기업투자_종목', '기업투자_업종',
            '거시경제 민감도_종목', '거시경제 민감도_업종',
            '모멘텀_종목', '모멘텀_업종',
            '단기 Return_종목', '단기 Return_업종',
            '기업규모_종목', '기업규모_업종',
            '거래도_종목', '거래도_업종',
            '밸류_종목', '밸류_업종',
            '변동성_종목', '변동성_업종',
            # 기업가치 Per Share
            'EPS', 'EBITDAPS', 'CFPS', 'SPS', 'BPS', '수정DPS', '현금배당성향',
            # 기업가치 Multiples
            'PER', 'PCR', 'PSR', 'PBR', 'EV',
            # 기업가치 FCF
            '영업활동으로인한현금흐름', 'CAPEX', 'FCF',
        ],
        'description': 'FnGuide Investment Index (SVD_Invest)',
        'output_prefix': 'invest_idx',
    },
    # 컨센서스(추정 실적) — 2026년 개편 후 생긴 페이지. FnGuide 에서만 구할 수 있어 달마다 받는 유일한 모듈
    'consensus': {
        'extra_base_fields': ['마켓분야', 'WI26분야', '결산월'],
        'skip_keys': {'종목명', '마켓분야', 'WI26분야', '결산월'},
        'indicator_order': [
            '추정연도', '추정기준일', '리포트수',
            '매출액', '영업이익', '당기순이익(지배)', '당기순이익(비지배)', '당기순이익',
            '자산총계', '부채총계', '자본총계(지배)', '자본총계(비지배)', '자본총계', '자본금',
            'EPS(원)', 'BPS(원)', '현금DPS(원)', 'PER(Fwd. 12M)', 'PER', 'PBR',
            '목표주가(원)', '투자의견(점수)',
        ],
        'description': 'FnGuide Consensus (CompanyInfo/Consensus)',
        'output_prefix': 'consensus',
    },
    'all': {
        'description': 'FnGuide 정기 수집 (컨센서스 — FnGuide 에서만 구할 수 있는 값)',
        'output_prefix': 'investment_indicators',
    },
    'compare': {
        'description': 'FnGuide 대조용 수집 (Snapshot + Finance + Ratio + InvestIdx) — 정기 수집 아님',
        'output_prefix': 'investment_indicators',
    },
}

# 묶음 모드에서 차례로 처리할 모듈 목록
_MONTHLY_MODULES = ['consensus']                                  # all: 달마다 받는 것
_COMPARE_MODULES = ['snapshot', 'finance', 'ratio', 'investidx']  # compare: DART·KRX 로 대체한 것 (대조가 필요할 때만)
_GROUPS = {'all': _MONTHLY_MODULES, 'compare': _COMPARE_MODULES}
_ALL_MODULES = _COMPARE_MODULES                                   # 예전 이름 (다른 코드가 참조할 수 있어 남긴다)


def _get_module_fns(module_name):
    """모듈명에 해당하는 collect_fn(code) 반환 (worker 프로세스 내에서 import)"""
    if module_name == 'snapshot':
        from fnguideSnapshot import collectSnapshot
        return collectSnapshot
    elif module_name == 'finance':
        from fnguideFinance import collectFinance
        return collectFinance
    elif module_name == 'ratio':
        from fnguideFinanceRatio import collectFinanceRatio
        return collectFinanceRatio
    elif module_name == 'investidx':
        from fnguideInvestIdx import collectInvestIdx
        return collectInvestIdx
    elif module_name == 'consensus':
        from fnguideConsensus import collectConsensus
        return collectConsensus
    else:
        raise ValueError(f"Unknown module: {module_name}")


def _get_indicator_order(module_name):
    """모듈에 해당하는 indicator_order 반환 ('all'이면 전체 합산)"""
    if module_name in _GROUPS:
        combined = []
        for mod in _GROUPS[module_name]:
            combined.extend(MODULE_CONFIG[mod]['indicator_order'])
        return combined
    return MODULE_CONFIG[module_name]['indicator_order']


# ── 단일 종목 처리 ─────────────────────────────────────────

def process_single_stock(args):
    """
    단일 종목 처리 (multiprocessing용)

    Args:
        args: (stock_row, module_name) 튜플
              stock_row - scode, sname, industry, products 키를 가진 딕셔너리
              module_name - MODULE_CONFIG 키 ('all' 포함)

    Returns:
        dict 또는 None
    """
    stock_row, module_name = args

    modules_to_process = _GROUPS.get(module_name, [module_name])

    code = stock_row['scode']

    # krxStocks 기본정보 + FnGuide 파싱 데이터 합치기
    row = {
        '종목코드': code,
        '종목명': stock_row.get('sname', ''),
        '업종': stock_row.get('industry', ''),
        '주요제품': stock_row.get('products', ''),
    }

    has_data = False

    for mod in modules_to_process:
        config = MODULE_CONFIG[mod]
        try:
            collect_fn = _get_module_fns(mod)
            indicators = collect_fn(code)
            if indicators is None:
                continue

            has_data = True

            # 종목명 보완 (krxStocks에 없을 경우 파싱 데이터에서 가져오기)
            if not row['종목명']:
                row['종목명'] = indicators.get('종목명', '')

            # 모듈별 추가 기본 필드 (예: snapshot의 마켓분야, WI26분야)
            for field in config['extra_base_fields']:
                row[field] = indicators.get(field, '')

            # 파싱 데이터 중 skip_keys를 제외한 나머지 추가
            for k, v in indicators.items():
                if k not in config['skip_keys']:
                    row[k] = v

        except Exception as e:
            print(f"  ERROR [{mod}] - {stock_row.get('sname', '')}({code}): {e}")

    if not has_data:
        return None

    return row


# ── 컬럼 정렬 ──────────────────────────────────────────────

def _col_sort_key(col):
    """컬럼 정렬 키: 연간 데이터가 분기 데이터보다 먼저 오도록 정렬

    예: 2023(연간)_매출액 → (0, 2023, 0, ...)   ← 연간 타입=0 으로 분기보다 항상 앞
        2024/1Q_매출액    → (1, 2024, 1, ...)   ← 분기 타입=1
        2025(연간)_매출액 → (0, 2025, 0, ...)   ← 연도가 커도 연간은 분기보다 앞
    """
    m_annual = re.match(r'^(\d{4})\(연간\)', col)
    if m_annual:
        return (0, int(m_annual.group(1)), 0, col)
    m_quarter = re.match(r'^(\d{4})/(\d)Q', col)
    if m_quarter:
        return (1, int(m_quarter.group(1)), int(m_quarter.group(2)), col)
    return (2, 0, 0, col)


def _col_matches_indicator(col, indicator):
    """컬럼명이 해당 지표에 속하는지 판별

    매칭 패턴:
      - 정확히 일치: '발행주식수(천주)' == '발행주식수(천주)'
      - {indicator}_{suffix}: 'EPS_y-3', '당기순이익_2022/09'
      - {year}_{indicator}: '2023_영업이익률(%)'
    """
    if col == indicator:
        return True
    if col.startswith(f'{indicator}_'):
        return True
    if f'_{indicator}' in col:
        return True
    return False


def _order_columns(df, indicator_order):
    """
    최종 DataFrame의 컬럼 순서 정렬

    indicator_order에 지정된 지표 순서대로 컬럼을 배치한다.
    각 지표 내에서는 컬럼명 알파벳순(연도순/기간순)으로 정렬된다.
    """
    base_cols = ['종목코드', '종목명', '업종', '주요제품', '마켓분야', 'WI26분야', '결산월']
    ordered = [c for c in base_cols if c in df.columns]

    remaining = [c for c in df.columns if c not in ordered]

    for indicator in indicator_order:
        matched = sorted((c for c in remaining if _col_matches_indicator(c, indicator)), key=_col_sort_key)
        ordered.extend(matched)
        remaining = [c for c in remaining if c not in matched]

    # indicator_order에 포함되지 않은 나머지 컬럼 추가
    ordered.extend(sorted(remaining, key=_col_sort_key))

    return df[ordered]


# ── 전종목 수집 ────────────────────────────────────────────

def collect_all_stocks(module_name='snapshot', use_multiprocessing=True):
    """
    KRX 전체 종목에 대해 투자지표 수집

    Args:
        module_name: MODULE_CONFIG 키 (snapshot, finance, ratio, investidx, all)
        use_multiprocessing: 멀티프로세싱 사용 여부

    Returns:
        DataFrame 또는 None
    """
    config = MODULE_CONFIG[module_name]

    print("=" * 50)
    print("종목 리스트 가져오기")
    print("=" * 50)

    stock_list, _ = krxStocks.getCorpList()
    print(f"\n총 {len(stock_list)}개 종목 발견")

    # market 컬럼을 제외한 dict 리스트 생성
    stock_rows = stock_list.drop(columns=['market'], errors='ignore').to_dict('records')
    args_list = [(row, module_name) for row in stock_rows]

    print("\n" + "=" * 50)
    print(f"{config['description']} 데이터 수집 시작")
    print("=" * 50)

    # 요청 속도 제한: 프로세스 수는 FNGUIDE_WORKERS(기본 2), 프로세스마다 요청 전 fin_utils.FNGUIDE_DELAY(기본 1초) 쉰다.
    # → 초당 약 1.5건. CPU 수만큼 띄워 간격 없이 요청하던 예전 방식은 쓰지 않는다.
    workers = max(1, int(os.environ.get('FNGUIDE_WORKERS', '2'))) if use_multiprocessing else 1
    results = []
    with mp.Pool(processes=workers) as pool:
        for i, r in enumerate(pool.imap(process_single_stock, args_list, chunksize=5), 1):
            results.append(r)
            if i % 100 == 0 or i == len(args_list):
                print(f"  [{datetime.now():%H:%M:%S}] {i}/{len(args_list)} 처리, 성공 {sum(x is not None for x in results)}", flush=True)

    valid_results = [r for r in results if r is not None]
    print(f"\n성공: {len(valid_results)}개 / 전체: {len(stock_list)}개")

    if not valid_results:
        print("수집된 데이터가 없습니다.")
        return None

    df = pd.DataFrame(valid_results)
    return _order_columns(df, _get_indicator_order(module_name))


# ── Excel 저장 ─────────────────────────────────────────────

def _filter_industry_columns(df, indicators):
    """업종 지표 목록에 매칭되는 컬럼만 추출 (기본 컬럼 포함, 정렬 유지)"""
    base_cols = [c for c in ['종목코드', '종목명', '업종', '주요제품', '마켓분야', 'WI26분야', '결산월'] if c in df.columns]
    remaining = [c for c in df.columns if c not in base_cols]

    ordered = []
    for indicator in indicators:
        matched = sorted((c for c in remaining if _col_matches_indicator(c, indicator)), key=_col_sort_key)
        ordered.extend(matched)
        remaining = [c for c in remaining if c not in matched]

    return base_cols + ordered


def _build_ratio_sheets(df):
    """
    Finance Ratio DataFrame을 업종별 시트 리스트로 분리

    Returns:
        [(sheet_name, DataFrame), ...] — 데이터가 있는 업종만 포함
    """
    from fnguideFinanceRatio import (
        detect_industry_type, INDUSTRY_INDICATORS,
        INDUSTRY_TYPE_MANUFACTURING, INDUSTRY_TYPE_BANKING,
        INDUSTRY_TYPE_SECURITIES, INDUSTRY_TYPE_INSURANCE,
    )

    industry_order = [
        INDUSTRY_TYPE_MANUFACTURING,
        INDUSTRY_TYPE_BANKING,
        INDUSTRY_TYPE_SECURITIES,
        INDUSTRY_TYPE_INSURANCE,
    ]

    market_col = '마켓분야' if '마켓분야' in df.columns else None
    fics_col   = 'WI26분야' if 'WI26분야' in df.columns else None

    def get_type(row):
        market = row[market_col] if market_col else ''
        fics   = row[fics_col]   if fics_col   else ''
        return detect_industry_type(market, fics)

    df = df.copy()
    df['_itype'] = df.apply(get_type, axis=1)

    sheets = []
    for itype in industry_order:
        idf = df[df['_itype'] == itype].drop(columns=['_itype']).reset_index(drop=True)
        if idf.empty:
            continue
        cols = _filter_industry_columns(idf, INDUSTRY_INDICATORS.get(itype, []))
        # 값이 하나라도 있는 컬럼만 유지 (기본 컬럼은 항상 포함)
        base = [c for c in ['종목코드', '종목명', '업종', '주요제품', '마켓분야', 'WI26분야', '결산월'] if c in cols]
        indicator_cols = [c for c in cols if c not in base and idf[c].notna().any()]
        sheets.append((itype, idf[base + indicator_cols]))

    return sheets


def _build_finance_sheets(df):
    """
    Finance DataFrame을 업종별 시트 리스트로 분리

    업종별 손익계산서 계정 구조:
      비금융 : 매출액, 매출원가, 매출총이익, 판관비 + 공통
      은행/증권: 순영업이익, 판관비 + 공통   (두 업종 동일 template)
      보험   : 영업수익, 영업비용 + 공통
    은행업 시트에는 WI26 '은행'의 기타금융 회사(창투사 등)도 들어오는데 이들은 다른 업종 양식을 쓴다.
    그래서 다른 업종의 항목도 뒤에 붙여 두고, 값이 없는 열은 시트에서 뺀다.

    Returns:
        [(sheet_name, DataFrame), ...] — 데이터가 있는 업종만 포함
    """
    from fnguideFinanceRatio import (
        detect_industry_type,
        INDUSTRY_TYPE_MANUFACTURING, INDUSTRY_TYPE_BANKING,
        INDUSTRY_TYPE_SECURITIES, INDUSTRY_TYPE_INSURANCE,
    )

    _COMMON = [
        '영업이익', '법인세비용차감전계속사업이익', '법인세비용', '당기순이익',
        '영업활동현금흐름', '투자활동현금흐름', '재무활동현금흐름', '현금성자산증가',
    ]

    finance_indicators = {
        INDUSTRY_TYPE_MANUFACTURING: ['매출액', '매출원가', '매출총이익', '판관비'] + _COMMON,
        INDUSTRY_TYPE_BANKING:       ['순영업이익', '판관비'] + _COMMON,
        INDUSTRY_TYPE_SECURITIES:    ['순영업이익', '판관비'] + _COMMON,
        INDUSTRY_TYPE_INSURANCE:     ['영업수익', '영업비용'] + _COMMON,
    }
    _all = list(dict.fromkeys(i for v in finance_indicators.values() for i in v))
    for _v in finance_indicators.values():
        _v.extend(i for i in _all if i not in _v)

    industry_order = [
        INDUSTRY_TYPE_MANUFACTURING,
        INDUSTRY_TYPE_BANKING,
        INDUSTRY_TYPE_SECURITIES,
        INDUSTRY_TYPE_INSURANCE,
    ]

    market_col = '마켓분야' if '마켓분야' in df.columns else None
    fics_col   = 'WI26분야' if 'WI26분야' in df.columns else None

    def get_type(row):
        market = row[market_col] if market_col else ''
        fics   = row[fics_col]   if fics_col   else ''
        return detect_industry_type(market, fics)

    df = df.copy()
    df['_itype'] = df.apply(get_type, axis=1)

    sheets = []
    for itype in industry_order:
        idf = df[df['_itype'] == itype].drop(columns=['_itype']).reset_index(drop=True)
        if idf.empty:
            continue
        cols = _filter_industry_columns(idf, finance_indicators.get(itype, []))
        base = [c for c in ['종목코드', '종목명', '업종', '주요제품', '마켓분야', 'WI26분야', '결산월'] if c in cols]
        indicator_cols = [c for c in cols if c not in base and idf[c].notna().any()]
        sheets.append((itype, idf[base + indicator_cols]))

    return sheets


def save_to_excel(df, module_name='snapshot', filename=None, test=False):
    """DataFrame을 Excel 파일로 저장 (ratio/finance 모듈은 업종별 멀티시트)

    test=True 면 파일 이름에 _test 를 붙인다 — 몇 종목만 받은 시험 결과가 그 달의 전 종목 파일을 덮어쓰지 않게 한다.
    """
    if filename is None:
        config = MODULE_CONFIG[module_name]
        now = datetime.now()
        filename = f"./derived/{config['output_prefix']}_{now.year}_{now.month:02d}{'_test' if test else ''}.xlsx"

    if module_name == 'ratio':
        sheets = _build_ratio_sheets(df)
        if sheets:
            save_styled_excel_multisheet(sheets, filename)
        else:
            save_styled_excel(df, filename)
    elif module_name == 'finance':
        sheets = _build_finance_sheets(df)
        if sheets:
            save_styled_excel_multisheet(sheets, filename)
        else:
            save_styled_excel(df, filename)
    else:
        save_styled_excel(df, filename)

    print(f"Excel 파일 저장 완료: {filename}")
    return filename


# ── CLI ────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    # python fngCollect.py consensus                    -> 컨센서스 전종목 수집 (달마다)
    # python fngCollect.py all                          -> 정기 수집 모듈 전체 (지금은 consensus 하나)
    # python fngCollect.py compare                      -> 대조용 네 모듈(snapshot·finance·ratio·investidx) 차례로 수집
    # python fngCollect.py snapshot | finance | ratio | investidx -> 대조용 모듈 하나만 수집
    # python fngCollect.py consensus test               -> 삼성전자만 테스트
    # python fngCollect.py consensus test 005930 000660 -> 지정 종목 테스트

    available = list(MODULE_CONFIG.keys())
    args = sys.argv[1:]

    if not args or args[0] not in available:
        print(f"사용법: python fngCollect.py <module> [test [codes...]]")
        print(f"  module: {', '.join(available)}")
        sys.exit(1)

    module_name = args[0]
    rest = args[1:]

    print(f"모듈: {MODULE_CONFIG[module_name]['description']}")

    if module_name in _COMPARE_MODULES or module_name == 'compare':
        print("  ※ 대조용 모듈입니다. 정기 수집 대상이 아니며(2026-12-03), 전략은 이 파일을 읽지 않습니다.")

    # 묶음 모드(all·compare): 각 모듈을 독립적으로 수집하여 개별 파일로 저장
    if module_name in _GROUPS:
        target_modules = _GROUPS[module_name]
        test_codes = rest[1:] if (rest and rest[0] == "test" and len(rest) > 1) else (['005930'] if (rest and rest[0] == "test") else None)
        is_test = rest and rest[0] == "test"

        for mod in target_modules:
            print(f"\n{'='*50}")
            print(f"모듈: {MODULE_CONFIG[mod]['description']}")
            print(f"{'='*50}")

            if is_test:
                print(f"테스트 모드: {test_codes}개 종목")
                results = []
                for code in test_codes:
                    row = process_single_stock(
                        ({'scode': code, 'sname': '', 'industry': '', 'products': ''}, mod)
                    )
                    if row is not None:
                        results.append(row)
                mod_df = _order_columns(pd.DataFrame(results), _get_indicator_order(mod)) if results else None
            else:
                mod_df = collect_all_stocks(module_name=mod, use_multiprocessing=True)

            if mod_df is not None:
                print(f"\n=== 추출된 데이터 ===")
                print(f"전체 종목 수: {len(mod_df)}")
                print(f"전체 컬럼 수: {len(mod_df.columns)}")
                print(f"\n=== Excel 저장 ===")
                filename = save_to_excel(mod_df, module_name=mod, test=bool(is_test))
                print(f"OK 완료: {filename}")
            else:
                print(f"ERROR [{mod}] 데이터 추출에 실패했습니다.")

    else:
        if rest and rest[0] == "test":
            test_codes = rest[1:] if len(rest) > 1 else ['005930']
            print(f"테스트 모드: {len(test_codes)}개 종목")

            results = []
            for code in test_codes:
                row = process_single_stock(
                    ({'scode': code, 'sname': '', 'industry': '', 'products': ''}, module_name)
                )
                if row is not None:
                    results.append(row)

            final_df = _order_columns(pd.DataFrame(results), _get_indicator_order(module_name)) if results else None
        else:
            final_df = collect_all_stocks(module_name=module_name, use_multiprocessing=True)

        if final_df is not None:
            print(f"\n=== 추출된 데이터 ===")
            print(f"전체 종목 수: {len(final_df)}")
            print(f"전체 컬럼 수: {len(final_df.columns)}")

            print(f"\n=== Excel 저장 ===")
            filename = save_to_excel(final_df, module_name=module_name, test=bool(rest and rest[0] == "test"))

            print(f"\nOK 성공적으로 완료되었습니다!")
            print(f"  파일: {filename}")
        else:
            print("\nERROR 데이터 추출에 실패했습니다.")
