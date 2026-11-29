"""
텐배거 백테스트 — 시작일에 상장돼 있던 종목 가운데 종료일까지 주가가 N배(기본 10배)가 된 종목을 찾고,
그 종목들이 시작일 시점에 어떤 상태였는지(재무 지표·프로젝트 전략값)를 정리한다.

사용 (어느 폴더에서 실행해도 된다 — 저장소 루트로 옮겨 가서 돈다):
  python backtest/tenbagger.py                                   # 2020-03-19(코로나 저점) ~ 2025-12-30
  python backtest/tenbagger.py --start 2020-03-19 --end 2025-12-30
  python backtest/tenbagger.py --start 2022-10-04 --end 2026-11-26 --mult 5
  python backtest/tenbagger.py --no-strategy                     # 주가·생존편향만 (DART 호출 없음)

옵션:
  --start, --end   YYYY-MM-DD. 거래일이 아니면 시작일은 다음 거래일, 종료일은 직전 거래일로 옮긴다
  --mult           텐배거로 보는 배수 (기본 10)
  --lag            사업보고서 제출 기한(일). 결산월 말 + 이 일수가 시작일보다 앞선 사업연도만 쓴다 (기본 90)
  --no-strategy    시작일 시점 재무·전략값 계산을 건너뛴다
  --refresh        재무 수집 진행 기록을 무시하고 다시 집계한다 (DART 응답 캐시는 그대로 쓴다)
  --workers        DART 동시 호출 수 (기본 3)

결과: derived/tenbagger_{시작일}_{종료일}.xlsx
  요약 / 텐배거(전략값 포함) / 텐배거_기간별 / 전략별_성과 / 텐배거_전략요약 / 지표별_구간 / 규칙별 /
  생존편향_점검 / 상장폐지_종목 / 제외_종목 / 전체

데이터와 계산 방법은 backtest/tb_data.py 머리말 참고.
전략값은 프로젝트 전략 코드(strat_*.py, agent_config)를 시작일 시점 데이터에 그대로 적용한 값이다.
가치함정 필터(dart_risk)는 과거 시점 자료가 없어 적용하지 않는다.
"""
import argparse
import contextlib
import datetime as dt
import io
import sys

import numpy as np
import pandas as pd

if __package__:
    from . import tb_data as T
else:
    import tb_data as T          # python backtest/tenbagger.py

import krxMarketCap as K
from agent_config import COMMON_FILTERS, COMPOSITE_WEIGHTS, STRATEGY_CONFIG
from agent_strategies import build_composite_score
from fin_utils import save_styled_excel_multisheet
from strat_greenblatt import strategy_greenblatt
from strat_multifactor import strategy_multifactor
from strat_ncav_nfav import calc_ncav, calc_nfav
from strat_peg import strategy_peg
from strat_piotroski import strategy_piotroski
from strat_utils import apply_common_filters, merge_base

INF = float('inf')
STRATS = ['PEG', 'Piotroski', 'Greenblatt', '멀티팩터', 'NCAV', 'NFAV']


def _quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def _iso(day):
    return f'{day[:4]}-{day[4:6]}-{day[6:]}'


# ── 시작일 시점의 전략값 ─────────────────────────────────────

def strategy_values(universe, state, asof, asof_day, lag):
    """프로젝트 전략을 시작일 시점 데이터에 적용 → 종목별 전략값·선정 여부 DataFrame."""
    ratio, fin, bal, extra = T.pit_tables(state, universe)
    if ratio.empty:
        return extra
    factor = T.pit_factor(ratio, asof, asof_day, lag)
    corplist = universe[['종목코드', '종목명', '업종', '주요제품']].assign(마켓분야=universe['시장'])
    data = {'corplist': corplist, 'finance': fin, 'dart_balance': bal, 'factor': factor,
            'market_cap': K.collectMarketCapAll(asof_day), 'dart_ratio': ratio, 'dart_price_basis': 'current'}
    merged = merge_base(data)
    base = apply_common_filters(merged.copy(), COMMON_FILTERS)
    cfg = STRATEGY_CONFIG

    # 선정: 프로젝트 설정 그대로
    sel = {'PEG': strategy_peg(base, cfg['peg']), 'Piotroski': strategy_piotroski(base, cfg['piotroski']),
           'Greenblatt': strategy_greenblatt(base, cfg['greenblatt']),
           '멀티팩터': strategy_multifactor(base, cfg['multifactor']),
           'NCAV': calc_ncav(base, cfg['ncav']), 'NFAV': calc_nfav(base, cfg['nfav'])}
    comp = build_composite_score(base, sel['PEG'], sel['Piotroski'], sel['Greenblatt'], sel['멀티팩터'],
                                 sel['NCAV'], sel['NFAV'], COMPOSITE_WEIGHTS)

    # 값: 기준을 풀어 대상 종목 전체의 값을 얻는다 (선정 기준과 상관없이 텐배거의 위치를 보려고)
    peg = _quiet(strategy_peg, base, {**cfg['peg'], 'max_peg': INF, 'max_debt_ratio': INF, 'min_eps_growth': -INF})
    pio = _quiet(strategy_piotroski, base, {'min_score': 0})
    gb = _quiet(strategy_greenblatt, base, {**cfg['greenblatt'], 'top_n': 10 ** 9})
    mf = _quiet(strategy_multifactor, base, {**cfg['multifactor'], 'top_n': 10 ** 9})
    ncav = _quiet(calc_ncav, base, {'min_ncav_r': -INF, 'require_positive_income': False})
    nfav = _quiet(calc_nfav, base, {'min_nfav_b_r': -INF, 'min_nfav_a_r': None, 'max_debt_ratio': None,
                                    'require_positive_income': False, 'top_n': None})

    out = merged[['종목코드']].copy()
    out['공통필터_통과'] = out['종목코드'].isin(base['종목코드'])

    def add(df, cols):
        nonlocal out
        if df is not None and not df.empty:
            keep = {k: v for k, v in cols.items() if k in df.columns}
            out = out.merge(df[['종목코드'] + list(keep)].rename(columns=keep), on='종목코드', how='left')

    if not peg.empty:
        per_c = next((c for c in peg.columns if c.startswith('PER(')), None)
        eps_c = next((c for c in peg.columns if c.startswith('EPS증가율(')), None)
        add(peg, {per_c: 'PEG_PER', eps_c: 'PEG_EPS증가율(%)', 'PEG': 'PEG'})
    add(pio, {'F_Score': 'F_Score'})
    if not gb.empty:
        gb = gb.assign(Greenblatt_순위=gb['Magic_랭크합'].rank(method='min'))
        add(gb, {'수익수익률': '수익수익률', 'ROIC(%)': 'ROIC(%)', 'Greenblatt_순위': 'Greenblatt_순위'})
    if not mf.empty:
        mf = mf.assign(멀티팩터_순위=mf['멀티팩터_점수'].rank(ascending=False, method='min'))
        add(mf, {'멀티팩터_순위': '멀티팩터_순위', '수익건전성_종목': '수익건전성_종목', '성장성_종목': '성장성_종목',
                 '밸류_종목': '밸류_종목', '모멘텀_종목': '모멘텀_종목', '변동성_종목': '변동성_종목'})
    add(ncav, {'NCAV_R': 'NCAV_R'})
    add(nfav, {'NFAV_A_R': 'NFAV_A_R', 'NFAV_B_R': 'NFAV_B_R'})
    add(comp, {'종합점수': '종합점수', '참여전략수': '참여전략수'})
    for name in STRATS:
        s = sel[name]
        out[f'선정_{name}'] = out['종목코드'].isin(s['종목코드']) if not s.empty else False
    out['참여전략수'] = out.get('참여전략수', pd.Series(np.nan, index=out.index)).fillna(0).astype(int)

    # 구간 분석에 쓰는 기본 지표 (재무비율 파일의 최근 사업연도 값)
    r = ratio.set_index('종목코드')
    basic = pd.DataFrame(index=r.index)
    year = pd.to_numeric(r.get('현재가_기준연도'), errors='coerce')
    for label, sfx in [('부채비율(%)', '(누적)_부채비율'), ('영업이익률(%)', '(누적)_영업이익률'), ('ROE(%)', '(누적)_ROE'),
                       ('ROA(%)', '(누적)_ROA'), ('매출증가율(%)', '(누적)_매출증가율'), ('EPS증가율(%)', '(누적)_EPS증가율')]:
        col = pd.Series(np.nan, index=r.index)
        for y in year.dropna().unique():
            c = f'{int(y)}{sfx}'
            if c in r.columns:
                col[year == y] = pd.to_numeric(r.loc[year == y, c], errors='coerce')
        basic[label] = col
    for label, c in [('PER', '현재가_PER(배)'), ('PBR', '현재가_PBR(배)')]:
        basic[label] = pd.to_numeric(r[c], errors='coerce') if c in r.columns else np.nan
    out = out.merge(basic.reset_index(), on='종목코드', how='left')
    out = out.merge(factor[['종목코드', '팩터_모멘텀_12-1(%)', '팩터_월변동성(%)']].rename(
        columns={'팩터_모멘텀_12-1(%)': '모멘텀_12-1(%)', '팩터_월변동성(%)': '월변동성(%)'}), on='종목코드', how='left')
    return out.merge(extra, on='종목코드', how='left')


# ── 집계 ─────────────────────────────────────────────────────

def summ(g, base_rate=None):
    m = g['주가배수']
    d = {'종목수': len(g), '텐배거수': int(g['텐배거'].sum()),
         '텐배거비율(%)': round(g['텐배거'].mean() * 100, 2) if len(g) else np.nan,
         '5배이상비율(%)': round((m >= 5).mean() * 100, 2) if len(g) else np.nan,
         '고점텐배거수': int(g['고점텐배거'].sum()),
         '중앙배수': round(m.median(), 2) if len(g) else np.nan, '평균배수': round(m.mean(), 2) if len(g) else np.nan,
         '손실비율(%)': round((m < 1).mean() * 100, 1) if len(g) else np.nan,
         '상장폐지비율(%)': round(g['상장폐지'].mean() * 100, 1) if len(g) else np.nan}
    if base_rate:
        d['텐배거_배율(전체 대비)'] = round(g['텐배거'].mean() * 100 / base_rate, 2) if len(g) else np.nan
    return d


def sector_sheet(ds, cols, base_rate):
    """업종 분류별 집계 (WI26분야 또는 KRICS섹터·산업그룹) — 텐배거 수가 많은 순. 분류가 없는 종목은 '분류 없음'으로 묶는다."""
    if (ds[cols[0]] == '').all():
        return None
    g0 = ds[cols].replace('', '분류 없음(상장폐지·합병)')
    rows = [{**dict(zip(cols, k if isinstance(k, tuple) else (k,))), **summ(ds.loc[idx], base_rate)}
            for k, idx in g0.groupby(cols).groups.items()]
    return pd.DataFrame(rows).sort_values(['텐배거수', '텐배거비율(%)'], ascending=False)


def survivorship_sheet(allrows, ds, has_fin):
    """생존편향·자료 누락 점검표."""
    rows = [{'구분': '1. 종목 수', '항목': '시작일 KRX 전 종목', '종목수': len(allrows)}]
    for why, n in allrows.loc[allrows['제외사유'] != '', '제외사유'].value_counts().items():
        rows.append({'구분': '1. 종목 수', '항목': f'제외: {why}', '종목수': int(n)})
    rows.append({'구분': '1. 종목 수', '항목': '백테스트 대상', '종목수': len(ds)})
    rows.append({'구분': '1. 종목 수', '항목': '  그중 종료일까지 상장 유지', '종목수': int((~ds['상장폐지']).sum())})
    rows.append({'구분': '1. 종목 수', '항목': '  그중 중간에 사라짐(상장폐지·합병 등)', '종목수': int(ds['상장폐지'].sum())})

    def case(group, label, df):
        rows.append({'구분': group, '항목': label, **summ(df)})

    alive, dead = ds[~ds['상장폐지']], ds[ds['상장폐지']]
    zero = ds.assign(주가배수=ds['주가배수'].where(~ds['상장폐지'], 0.0), 텐배거=ds['텐배거'] & ~ds['상장폐지'],
                     고점텐배거=ds['고점텐배거'] & ~ds['상장폐지'])
    case('2. 상장폐지 종목 처리에 따른 차이', '대상 전체 (폐지 종목은 마지막 거래일 값에서 멈춤) ← 이 파일의 기준', ds)
    case('2. 상장폐지 종목 처리에 따른 차이', '생존 종목만 (지금 종목 리스트로 백테스트한 경우)', alive)
    case('2. 상장폐지 종목 처리에 따른 차이', '폐지 종목을 0배로 가정 (가장 나쁜 경우)', zero)
    case('2. 상장폐지 종목 처리에 따른 차이', '폐지 종목만', dead)
    if len(alive) and len(ds):
        rows.append({'구분': '2. 상장폐지 종목 처리에 따른 차이', '항목': '생존편향 크기 (생존 종목만 − 대상 전체)',
                     '텐배거비율(%)': round((alive['텐배거'].mean() - ds['텐배거'].mean()) * 100, 2),
                     '중앙배수': round(alive['주가배수'].median() - ds['주가배수'].median(), 2),
                     '평균배수': round(alive['주가배수'].mean() - ds['주가배수'].mean(), 2),
                     '손실비율(%)': round(((alive['주가배수'] < 1).mean() - (ds['주가배수'] < 1).mean()) * 100, 1)})
    if has_fin:
        fin_ok = ds['재무_사업연도'].notna()
        case('3. 재무 자료 유무에 따른 차이', '재무 자료 있음 (전략값을 계산한 종목)', ds[fin_ok])
        case('3. 재무 자료 유무에 따른 차이', '재무 자료 없음 (DART 고유번호·사업보고서 없음)', ds[~fin_ok])
        case('3. 재무 자료 유무에 따른 차이', '  그중 상장폐지 종목', ds[~fin_ok & ds['상장폐지']])
        late = ds['재무_사후접수'].fillna(False).astype(bool)
        case('4. 시점 편향 점검', '접수일이 시작일 이전 (당시에 볼 수 있던 값)', ds[fin_ok & ~late])
        case('4. 시점 편향 점검', '접수일이 시작일 이후 (정정·지연 제출 — 사후 수정 값일 수 있음)', ds[late])
    adj = ds['기준가조정'] != ''
    case('5. 기준가 조정', '권리락·분할·병합·감자로 기준가가 조정된 적이 있는 종목', ds[adj])
    case('5. 기준가 조정', '  그중 텐배거', ds[adj & ds['텐배거']])
    case('5. 기준가 조정', '확인필요: 주가배수가 시총배수보다 15% 넘게 큰 종목 (감자·자본 환급·인적분할)', ds[ds['확인필요']])
    return pd.DataFrame(rows)


def bucket_sheet(ds, cols, base_rate):
    """지표를 5구간으로 나눠 구간별 텐배거 비율을 본다 (값이 없는 종목은 '값 없음')."""
    out = []
    for c in cols:
        if c not in ds.columns:
            continue
        s, order = ds[c], {}
        if s.dtype == bool or s.dropna().nunique() <= 10:
            key = s.astype(object).where(s.notna(), '값 없음').astype(str)
        else:
            v = pd.to_numeric(s, errors='coerce').replace([np.inf, -np.inf], np.nan)
            if v.notna().sum() < 50:
                continue
            q = pd.qcut(v, 5, duplicates='drop')
            key = q.astype(str).where(v.notna(), '값 없음')
            order = {str(iv): i for i, iv in enumerate(q.cat.categories)}
        groups = ds.groupby(key)
        for k in sorted(groups.groups, key=lambda k: (k == '값 없음', order.get(k, 0), k)):
            out.append({'지표': c, '구간': k, **summ(groups.get_group(k), base_rate)})
    return pd.DataFrame(out)


def rule_sheet(ds, base_rate):
    """2026-11-10 1차 분석에서 결과를 본 뒤 정한 규칙(가설). 다른 기간에서 다시 확인하는 용도."""
    need = ['PSR', '부채비율(%)', '영업이익률(%)', '매출증가율(%)', 'NCAV_R', '영업이익_억원', '영업이익_전년_억원']
    if any(c not in ds.columns for c in need):
        return pd.DataFrame()
    cap, psr, debt, opm = ds['시작일_시가총액_억원'], ds['PSR'], ds['부채비율(%)'], ds['영업이익률(%)']
    r3 = (psr <= 0.5) & debt.between(150, 500) & (opm <= 7)
    rules = {
        '대상 전체': pd.Series(True, index=ds.index),
        'R1 저PSR(≤0.5)': psr <= 0.5,
        'R2 R1 + 부채비율 150~500%': (psr <= 0.5) & debt.between(150, 500),
        'R3 R2 + 영업이익률 ≤7%': r3,
        'R4 R3 + 시총 ≥1000억': r3 & (cap >= 1000),
        'R5 R4 + 영업이익 개선': r3 & (cap >= 1000) & (ds['영업이익_억원'] > ds['영업이익_전년_억원']),
        'C 시총 1조~5조': cap.between(10000, 50000),
        'S 소형주(<1000억)': cap < 1000,
        'G 고성장(매출 +30%·영업흑자)': (ds['매출증가율(%)'] >= 30) & (ds['영업이익_억원'] > 0),
        'Q 고마진(영업이익률 ≥15%)': opm >= 15,
        'N NCAV_R > 0': ds['NCAV_R'] > 0,
    }
    return pd.DataFrame([{'규칙': k, **summ(ds[m.fillna(False)], base_rate)} for k, m in rules.items()])


def strategy_sheets(ds, base_rate):
    """(전략별 선정 종목의 성과, 텐배거와 전체의 전략값 비교)."""
    perf = [{'집단': '대상 전체', **summ(ds, base_rate)},
            {'집단': '재무 자료 있음', **summ(ds[ds['재무_사업연도'].notna()], base_rate)},
            {'집단': '공통 필터 통과 (시총 100억 이상 등)', **summ(ds[ds['공통필터_통과'].fillna(False)], base_rate)}]
    for name in STRATS:
        perf.append({'집단': f'{name} 선정', **summ(ds[ds[f'선정_{name}'].fillna(False)], base_rate)})
    for n in (1, 2, 3):
        perf.append({'집단': f'{n}개 이상 전략에 선정', **summ(ds[ds['참여전략수'].fillna(0) >= n], base_rate)})
    if '종합점수' in ds.columns:
        perf.append({'집단': '종합점수 상위 30', **summ(ds.nlargest(30, '종합점수'), base_rate)})

    tb = ds[ds['텐배거']]
    comp = []
    for c in ['시작일_시가총액_억원', 'PSR', 'PER', 'PBR', '부채비율(%)', '영업이익률(%)', 'ROE(%)', '매출증가율(%)',
              '모멘텀_12-1(%)', '월변동성(%)', 'PEG', 'F_Score', 'ROIC(%)', '수익수익률', 'Greenblatt_순위', '멀티팩터_순위',
              '수익건전성_종목', '성장성_종목', '밸류_종목', '모멘텀_종목', '변동성_종목', 'NCAV_R', 'NFAV_A_R', 'NFAV_B_R',
              '종합점수']:
        if c in ds.columns:
            a, t = pd.to_numeric(ds[c], errors='coerce'), pd.to_numeric(tb[c], errors='coerce')
            comp.append({'항목': c, '구분': '값(중앙값)', '텐배거': round(t.median(), 2), '대상 전체': round(a.median(), 2),
                         '텐배거_값있는종목수': int(t.notna().sum()), '전체_값있는종목수': int(a.notna().sum())})
    for c in ['영업흑자', '흑자전환', '공통필터_통과'] + [f'선정_{s}' for s in STRATS]:
        if c in ds.columns:
            comp.append({'항목': c, '구분': '해당 비율(%)', '텐배거': round(tb[c].fillna(False).astype(bool).mean() * 100, 1),
                         '대상 전체': round(ds[c].fillna(False).astype(bool).mean() * 100, 1),
                         '텐배거_값있는종목수': int(tb[c].fillna(False).astype(bool).sum()),
                         '전체_값있는종목수': int(ds[c].fillna(False).astype(bool).sum())})
    return pd.DataFrame(perf), pd.DataFrame(comp)


def path_sheet(ds, paths, days, mult):
    """텐배거(종료일 또는 고점 기준)의 기간별 누적 배수 — 시작일, 1월·7월 첫 거래일, 종료일."""
    pick = [i for i, d in enumerate(days) if i == 0 or i == len(days) - 1
            or (d[4:6] in ('01', '07') and days[i - 1][4:6] != d[4:6])]
    rows = []
    for r in ds[ds['텐배거'] | ds['고점텐배거']].sort_values('주가배수', ascending=False).itertuples(index=False):
        p = paths[r.종목코드]
        rows.append({'종목코드': r.종목코드, '종목명': r.종목명, '시장': r.시장, '주가배수': r.주가배수, '최종일_종가': r.최종일_종가,
                     '고점배수': r.고점배수, '고점일_주가': r.고점일_주가, '고점일': r.고점일, **{_iso(days[i]): (round(p[i], 2) if p[i] is not None else None) for i in pick}})
    return pd.DataFrame(rows)


# ── 실행 ─────────────────────────────────────────────────────

def run(start, end, mult=10.0, lag=90, strategy=True, refresh=False, workers=3):
    days = T.trading_days(start, end)
    s_day, e_day = days[0], days[-1]
    print(f'기간: {_iso(s_day)} ~ {_iso(e_day)} (거래일 {len(days)}일), 기준 배수 {mult:g}배', flush=True)
    allrows = T.build_universe(s_day)
    uni = allrows[allrows['제외사유'] == ''].drop(columns='제외사유').reset_index(drop=True)
    px, paths = T.price_paths(days, list(uni['종목코드']))
    ds = uni.merge(px, on='종목코드')
    ds['텐배거'] = ds['주가배수'] >= mult
    ds['고점텐배거'] = ds['고점배수'] >= mult
    # 주가배수가 시총배수보다 15% 넘게 크면 감자·자본 환급·인적분할 등으로 주식수가 줄어든 경우다 — 배수를 직접 확인할 것
    ds['확인필요'] = (ds['주가배수'] / ds['시총배수'] > 1.15) & ~ds['상장폐지']
    print(f"대상 {len(ds)}종목 (시작일 전 종목 {len(allrows)}), 상장폐지 {int(ds['상장폐지'].sum())}, "
          f"{mult:g}배 이상 {int(ds['텐배거'].sum())} (고점 기준 {int(ds['고점텐배거'].sum())})", flush=True)

    state, has_fin = None, False
    if strategy:
        asof = dt.date(int(s_day[:4]), int(s_day[4:6]), int(s_day[6:]))
        state = T.collect_pit(uni, asof, s_day, lag, workers, refresh)
        sv = strategy_values(uni, state, asof, s_day, lag)
        ds = ds.merge(sv, on='종목코드', how='left')
        has_fin = '재무_사업연도' in ds.columns and ds['재무_사업연도'].notna().any()
    if has_fin:
        ds['PSR'] = (ds['시작일_시가총액_억원'] / ds['매출액_억원']).where(ds['매출액_억원'] > 0).round(2)
        ds['영업흑자'] = ds['영업이익_억원'] > 0
        ds['흑자전환'] = (ds['영업이익_전년_억원'] <= 0) & (ds['영업이익_억원'] > 0)
        ds['재무_사후접수'] = ds['재무_접수일'].fillna('') > s_day
        for c in ['공통필터_통과'] + [f'선정_{s}' for s in STRATS]:
            ds[c] = ds[c].fillna(False).astype(bool)
        # 재무 자료가 없는 종목은 F-Score 가 0점으로 계산된다 → 빈 값으로 둔다
        ds.loc[ds['재무_사업연도'].isna(), 'F_Score'] = np.nan
    for c in ('고점일', '저점일', '마지막관측일', '재무_접수일'):       # 20251103 → 2025-11-03
        if c in ds.columns:
            ds[c] = ds[c].map(lambda v: _iso(v) if isinstance(v, str) and len(v) == 8 else v)
    base_rate = ds['텐배거'].mean() * 100 or None

    head = ['종목코드', '종목명', '시장', 'WI26분야', 'KRICS섹터', 'KRICS산업그룹', '시작일_종가', '시작일_시가총액_억원', '주가배수', '최종일_종가', '고점배수',
            '고점일_주가', '고점일', '저점배수', '저점일_주가', '저점일', '시총배수', '확인필요', '상장폐지', '마지막관측일', '기준가조정']
    ds = ds[head + [c for c in ds.columns if c not in head]]
    tb = ds[ds['텐배거']].sort_values('주가배수', ascending=False)
    summary = [
        ('기간', f'{_iso(s_day)} ~ {_iso(e_day)}'), ('기준 배수', f'{mult:g}배'),
        ('시작일 KRX 전 종목', len(allrows)), ('백테스트 대상', len(ds)),
        ('종료일까지 상장 유지', int((~ds['상장폐지']).sum())), ('중간에 사라진 종목', int(ds['상장폐지'].sum())),
        (f'{mult:g}배 이상 (종료일 기준)', len(tb)), (f'{mult:g}배 이상 (기간 중 고점 기준)', int(ds['고점텐배거'].sum())),
        ('텐배거 비율(%)', round(ds['텐배거'].mean() * 100, 2)), ('5배 이상', int((ds['주가배수'] >= 5).sum())),
        ('중앙 배수', round(ds['주가배수'].median(), 2)), ('평균 배수', round(ds['주가배수'].mean(), 2)),
        ('손실 종목 비율(%)', round((ds['주가배수'] < 1).mean() * 100, 1)),
        ('시세', f'KRX 일별매매정보 (derived/krx_cache), 거래일 {len(days)}일'),
        ('주가 조정', '날마다 종가 ÷ 기준가를 이어 곱한 수정주가 기준 배수. 권리락·분할·병합·감자는 KRX 기준가에 반영돼 있다 (기준가조정 열). 현금배당은 미반영'),
        ('고점·저점', '종가 기준'),
        ('최종일_종가·고점일_주가·저점일_주가', '종료일(상장폐지 종목은 마지막 거래일)·고점일·저점일의 KRX 종가 그대로(수정주가 아님). 분할·병합·증자가 있던 종목은 시작일_종가 × 배수와 다르다'),
        ('시총배수', '참고용. 유상증자·전환·합병으로 주식수가 늘면 주가배수보다 크다'),
        ('업종 분류', f"WI26·KRICS — {T.load_sector()[1] or '파일 없음(python sectorCollect.py)'} 의 지금 시점 분류. "
                      f"분류 없는 종목 {int((ds['WI26분야'] == '').sum())}개(기간 중 또는 종료일 이후 상장폐지·합병)"),
        ('상장폐지 종목', '마지막 거래일 값에서 멈춘다 (생존편향_점검 시트의 0배 가정과 비교)'),
    ]
    if has_fin:
        fy = ds['재무_사업연도'].dropna().astype(int)
        summary += [
            ('재무 기준', f'결산월 말 + {lag}일이 시작일보다 앞선 가장 최근 사업연도 (가장 많은 연도: {int(fy.mode().iloc[0])})'),
            ('재무 자료 있는 종목', int(ds['재무_사업연도'].notna().sum())),
            ('재무 수집 실패(다시 실행하면 재시도)', len(state['fail'])),
            ('전략값', '프로젝트 전략(strat_*.py, agent_config)을 시작일 시점 DART·KRX 값에 적용. 가치함정 필터는 과거 자료가 없어 미적용'),
            ('주식수', 'KRX 상장주식수(보통주 + 우선주) 사용. 자기주식을 빼지 못해 BPS가 현재 수집 파일보다 조금 낮다'),
            ('재무 자료 없는 종목', '금융업(과거 DART 전체 재무제표 미제공)·외화 공시 기업(환율 없음) 등 — 전략값이 비어 있다'),
        ]
    sheets = [('요약', pd.DataFrame(summary, columns=['항목', '내용']).astype(str)), ('텐배거', tb),
              ('텐배거_기간별', path_sheet(ds, paths, days, mult))]
    if has_fin:
        perf, comp = strategy_sheets(ds, base_rate)
        metrics = ['시작일_시가총액_억원', '시작일_거래대금_억원', '시장', 'PSR', 'PER', 'PBR', '부채비율(%)', '영업이익률(%)',
                   'ROE(%)', 'ROA(%)', '매출증가율(%)', 'EPS증가율(%)', '영업흑자', '흑자전환', '모멘텀_12-1(%)', '월변동성(%)',
                   'PEG', 'F_Score', 'ROIC(%)', '수익수익률', 'Greenblatt_순위', '멀티팩터_순위', 'NCAV_R', 'NFAV_A_R',
                   'NFAV_B_R', '참여전략수']
        sheets += [('전략별_성과', perf), ('텐배거_전략요약', comp), ('지표별_구간', bucket_sheet(ds, metrics, base_rate)),
                   ('규칙별', rule_sheet(ds, base_rate))]
    else:
        sheets.append(('지표별_구간', bucket_sheet(ds, ['시작일_시가총액_억원', '시작일_거래대금_억원', '시장'], base_rate)))
    dead = ds[ds['상장폐지']].sort_values('마지막관측일')[
        ['종목코드', '종목명', '시장', '시작일_시가총액_억원', '마지막관측일', '주가배수', '최종일_종가', '고점배수',
         '고점일_주가', '고점일', '기준가조정']]
    sheets += [('WI26별', sector_sheet(ds, ['WI26분야'], base_rate)),
               ('KRICS별', sector_sheet(ds, ['KRICS섹터', 'KRICS산업그룹'], base_rate)), ('생존편향_점검', survivorship_sheet(allrows, ds, has_fin)), ('상장폐지_종목', dead),
               ('제외_종목', allrows[allrows['제외사유'] != ''][['종목코드', '종목명', '시장', '시작일_시가총액_억원', '제외사유']]),
               ('전체', ds.sort_values('주가배수', ascending=False))]
    sheets = [(n, d) for n, d in sheets if d is not None and not d.empty]
    out = f'derived/tenbagger_{_iso(s_day)}_{_iso(e_day)}.xlsx'
    save_styled_excel_multisheet(sheets, out)
    print('저장:', out)
    return ds, dict(sheets)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):      # 전략 모듈이 이모지를 찍는다 (윈도우 콘솔 cp949 대비)
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    p = argparse.ArgumentParser(description='텐배거 백테스트 (KRX 시세 + 시작일 시점 DART 재무·전략값)')
    p.add_argument('--start', default='2020-03-19', help='시작일 YYYY-MM-DD (기본: 코로나 저점 2020-03-19)')
    p.add_argument('--end', default='2025-12-30', help='종료일 YYYY-MM-DD (기본 2025-12-30)')
    p.add_argument('--mult', type=float, default=10.0, help='텐배거로 보는 배수 (기본 10)')
    p.add_argument('--lag', type=int, default=90, help='사업보고서 제출 기한(일, 기본 90)')
    p.add_argument('--no-strategy', action='store_true', help='시작일 시점 재무·전략값 계산을 건너뛴다')
    p.add_argument('--refresh', action='store_true', help='재무 수집 진행 기록을 무시하고 다시 집계')
    p.add_argument('--workers', type=int, default=3, help='DART 동시 호출 수 (기본 3)')
    a = p.parse_args(argv)
    try:
        start, end = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    except ValueError:
        p.error('날짜는 YYYY-MM-DD 형식으로 적는다 (예: --start 2020-03-19)')
    run(start, end, a.mult, a.lag, not a.no_strategy, a.refresh, a.workers)


if __name__ == '__main__':
    main()
