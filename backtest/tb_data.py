"""
텐배거 백테스트 — 데이터 층 (프로젝트가 만든 DART·KRX 데이터만 쓴다. 네이버 등 외부 시세는 쓰지 않는다)

1) 시세 경로 (KRX 일별매매정보, derived/krx_cache — krxMarketCap 과 같은 캐시)
   - 시작일~종료일의 모든 거래일 시세를 쓴다. 캐시에 없는 날만 KRX에서 새로 받는다 (하루 2건 호출, 약 0.9MB).
   - 종목 목록 = 시작일 KRX 스냅샷의 전 종목. 지금은 상장폐지된 종목도 그대로 들어 있다(생존편향 방지).
   - KRX 종가는 수정주가가 아니다. 대신 날마다 '종가 ÷ 기준가'를 이어 곱한다 (price_paths).
     기준가(종가 − 전일 대비)는 KRX가 권리락·분할·병합·감자를 반영해 정한 값이라 수정주가와 같은 결과가 된다.
     (월 단위 시세로 주식수 변화만 보고 조정하면 전환사채 전환·합병 신주를 분할로 잘못 본다 — 2026-11-29 확인)
   - 중간에 사라진 종목은 상장폐지로 보고 마지막 거래일 값에서 멈춘다.

2) 시작일 시점의 재무·전략 입력 (point-in-time)
   - 사업연도: 결산월 말 + 제출 기한(기본 90일)이 시작일보다 앞선 가장 최근 사업연도.
     예) 시작일 2020-03-19 → 2018 사업연도, 2020-04-01 → 2019 사업연도 (12월 결산)
   - 재무비율·주당 지표: dartRatio.collectRatio, 손익·현금흐름: dartIncome.collectFinance,
     재무상태표: dartFinance.parseBalance, 팩터 점수: krxFactor.collectFactorAll — 프로젝트 함수를 그대로 부른다.
     '오늘'을 시작일로 바꾸려고 아래 다섯 곳만 잠시 갈아 끼운다 (as_of):
       dartIncome._fetch_reports   시작일에 볼 수 있던 사업보고서 1건만 돌려준다
       dartRatio.latest_close      최근 거래일 종가 → 시작일 종가
       dartRatio.shares_by_year    DART 주식의 총수 현황 → KRX 상장주식수 (보통주 + 같은 회사 우선주. DART 호출을
                                   종목당 4건 줄인다. 자기주식을 빼지 못해 BPS가 조금 낮게 나온다)
       dartRatio.fetch_statement   2018 사업연도까지의 옛 표준계정 ID('ifrs_…')를 지금 꼴('ifrs-full_…')로 맞춘다
       dartXbrl                    감가상각비 XBRL 조회를 끈다 (EV/EBITDA 만 비고, Greenblatt 는 EV/EBIT 를 쓴다)
   - 금융업(은행·증권·보험)은 2022 사업연도 무렵까지 DART 전체 재무제표가 제공되지 않아 재무 자료가 없다.
   - DART 응답은 derived/dart_cache 에 남으므로 같은 시작일은 다시 받지 않는다.
     새 시작일(사업연도)은 종목당 2~3건, 전 종목 약 5천 건을 받는다 (DART 하루 한도 2만 건).

이 모듈을 import 하면 작업 폴더가 저장소 루트로 바뀐다 (프로젝트 모듈이 'derived/...' 상대 경로를 쓴다).
"""
import calendar
import contextlib
import datetime as dt
import glob
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.chdir(ROOT)

import pandas as pd
import requests

import dartIncome as D
import dartRatio as R
import krxFactor
import krxMarketCap as K
from dartFinance import fetch_statement, get_corp_map, parseBalance
from fin_utils import save_styled_excel

TB_CACHE = os.path.join('derived', 'tb_cache')
DAYS_FILE = os.path.join(TB_CACHE, 'krx_days.json')
_SPAC = re.compile(r'스팩|SPAC|기업인수목적')
_DAYS = None


# ── KRX 거래일·일별 시세 ─────────────────────────────────────

def _days():
    global _DAYS
    if _DAYS is None:
        _DAYS = json.load(open(DAYS_FILE, encoding='utf-8')) if os.path.exists(DAYS_FILE) else {'closed': []}
        _DAYS['closed'] = set(_DAYS.get('closed', []))
    return _DAYS


def _save_days():
    os.makedirs(TB_CACHE, exist_ok=True)
    json.dump({'closed': sorted(_days()['closed'])}, open(DAYS_FILE, 'w', encoding='utf-8'))


def trading_days(start, end):
    """start~end(포함)의 거래일 목록 'YYYYMMDD'. 캐시에 없는 날은 KRX에서 받아 derived/krx_cache 에 남긴다.

    KRX는 휴장일에 빈 응답을 준다. 휴장일로 확인한 날은 derived/tb_cache/krx_days.json 에 적어 다시 묻지 않는다.
    """
    closed, out, today, new = _days()['closed'], [], dt.date.today(), 0
    d = start
    while d <= min(end, today):
        s = d.strftime('%Y%m%d')
        if d.weekday() < 5 and s not in closed:
            if K._fetch(K.SERVICES['KOSPI'], s):
                out.append(s)
            elif d < today - dt.timedelta(days=7):      # 최근 일주일은 아직 제공 전일 수 있어 휴장일로 적지 않는다
                closed.add(s)
                new += 1
                if new % 20 == 0:
                    _save_days()
        d += dt.timedelta(days=1)
    if new:
        _save_days()
    if not out:
        raise SystemExit(f'KRX 시세가 없는 기간입니다: {start} ~ {end}')
    return out


def snapshot(day):
    """{종목코드: dict(종가, 기준가, 시총, 주식수, 거래량, 거래대금, 종목명, 시장)} — 유가증권 + 코스닥.

    기준가 = 종가 − 전일 대비. 권리락·분할·병합·감자가 있던 날은 KRX가 기준가를 조정해 전일 종가와 다르다.
    """
    out = {}
    for mkt, svc in K.SERVICES.items():
        rows = K._fetch(svc, day)
        if not rows:
            raise RuntimeError(f'KRX {mkt} {day} 시세가 비어 있습니다 (휴장일이거나 아직 제공 전).')
        for r in rows:
            close = K._num(r.get('TDD_CLSPRC')) or 0.0
            out[str(r.get('ISU_CD', '')).zfill(6)] = dict(
                종가=close, 기준가=close - (K._num(r.get('CMPPREVDD_PRC')) or 0.0), 시총=K._num(r.get('MKTCAP')) or 0.0,
                주식수=K._num(r.get('LIST_SHRS')) or 0.0, 거래량=K._num(r.get('ACC_TRDVOL')) or 0.0,
                거래대금=K._num(r.get('ACC_TRDVAL')) or 0.0, 종목명=r.get('ISU_NM') or '', 시장=mkt)
    return out


def daily_quotes(days):
    """{거래일: {종목코드: (종가, 기준가, 주식수, 시총)}} — 연도별로 derived/tb_cache/krx_daily_{연도}.pkl 에 묶어 둔다
    (일별 원본 JSON 1,400여 개를 매번 읽지 않으려고. 원본은 derived/krx_cache 에 그대로 있다)."""
    out = {}
    for year in sorted({d[:4] for d in days}):
        path = os.path.join(TB_CACHE, f'krx_daily_{year}.pkl')
        pack = pd.read_pickle(path) if os.path.exists(path) else {}
        need = [d for d in days if d[:4] == year and d not in pack]
        for i, d in enumerate(need, 1):
            pack[d] = {c: (v['종가'], v['기준가'], v['주식수'], v['시총']) for c, v in snapshot(d).items()}
            if i % 50 == 0:
                print(f'  KRX 일별 시세 {year}: {i}/{len(need)}', flush=True)
        if need:
            pd.to_pickle(pack, path)
        out.update({d: pack[d] for d in days if d[:4] == year})
    return out


# ── 종목 목록 (시작일 기준) ──────────────────────────────────

def load_industry():
    """{종목코드: (KRX 업종, 주요제품)} — corpCode 의 종목 리스트를 모두 읽어 최신 값이 남게 한다.
    상장폐지된 종목은 리스트에 없어 빈 값이다 (업종구분은 '제조업'으로 계산된다)."""
    m = {}
    for f in sorted(glob.glob('corpCode/corplist_merged_[0-9]*.xlsx')):
        if 'ETF' in f:
            continue
        x = pd.read_excel(f, dtype=str).fillna('')
        prod = x['products'] if 'products' in x.columns else [''] * len(x)
        for c, i, p in zip(x['scode'].str.zfill(6), x['industry'], prod):
            m[c] = (i, p)
    return m


SECTOR_COLS = ['WI26분야', 'KRICS섹터', 'KRICS산업그룹']


def load_sector():
    """({종목코드: (WI26분야, KRICS섹터, KRICS산업그룹)}, 파일 경로) — 가장 최근 derived/sector_map_*.xlsx (sectorCollect.py).
    지금 시점의 분류다. 수집일에 상장돼 있지 않은 종목(상장폐지)은 없다. 파일이 없으면 빈 dict."""
    files = sorted(glob.glob('derived/sector_map_2*.xlsx'))
    if not files:
        return {}, ''
    x = pd.read_excel(files[-1], dtype=str).fillna('')
    cols = [x[c] if c in x.columns else [''] * len(x) for c in SECTOR_COLS]
    return dict(zip(x['종목코드'].str.zfill(6), zip(*cols))), files[-1]


def build_universe(day):
    """시작일 KRX 전 종목 DataFrame. '제외사유'가 빈 종목이 백테스트 대상이다."""
    ind = load_industry()
    sec = load_sector()[0]
    rows = []
    for c, v in snapshot(day).items():
        if c[-1] != '0':
            why = '우선주 등(종목코드 끝자리가 0이 아님)'
        elif _SPAC.search(v['종목명']):
            why = '스팩'
        elif v['종가'] <= 0 or v['시총'] <= 0:
            why = '종가·시가총액 없음'
        elif v['거래량'] == 0:
            why = '시작일 거래 없음(거래정지 등)'
        else:
            why = ''
        rows.append({'종목코드': c, '종목명': v['종목명'], '시장': v['시장'], **dict(zip(SECTOR_COLS, sec.get(c, ('', '', '')))), '업종': ind.get(c, ('', ''))[0],
                     '주요제품': ind.get(c, ('', ''))[1], '시작일_종가': v['종가'],
                     '시작일_시가총액_억원': round(v['시총'] / 1e8, 1), '시작일_거래대금_억원': round(v['거래대금'] / 1e8, 2),
                     '제외사유': why})
    return pd.DataFrame(rows)


# ── 주가 경로 ────────────────────────────────────────────────

def price_paths(days, codes):
    """종목별 누적 주가배수 경로 → (요약 DataFrame, {종목코드: [거래일별 누적배수 또는 None]}).

    하루 수익률 = 종가 ÷ 기준가. 기준가는 KRX가 권리락(유·무상증자)·주식배당·액면분할·병합·감자를 반영해 정한
    그날의 비교 가격이라, 이것을 날마다 이어 곱하면 수정주가 기준 누적 배수가 된다 (현금배당은 반영하지 않는다).
    기준가가 전일 종가와 3% 넘게 다른 날은 '기준가조정' 열에 '날짜 배수'로 남긴다 (배수 = 전일 종가 ÷ 기준가).
    '최종일_종가'·'고점일_주가'·'저점일_주가'는 그날 KRX 종가 그대로다(수정주가 아님). 분할·병합·증자가 있었으면
    시작일 종가 × 배수와 다르다.
    """
    q = daily_quotes(days)
    last = q[days[-1]]
    state = {c: [q[days[0]][c], 1.0, [1.0], [], days[0], True] for c in codes}   # 직전 시세, 누적, 경로, 조정, 마지막일, 전일 있음
    for d in days[1:]:
        day = q[d]
        for c, st in state.items():
            s = day.get(c)
            if s is None or s[0] <= 0:
                st[2].append(None)
                st[5] = False
                continue
            prev = st[0]
            base = s[1] if s[1] > 0 else prev[0]
            if st[5] and abs(base / prev[0] - 1) > 0.03:
                st[3].append(f'{d} {prev[0] / base:.3g}배')
            st[1] *= s[0] / base
            st[0], st[4], st[5] = s, d, True
            st[2].append(st[1])
    first = q[days[0]]
    rows, paths = [], {}
    for c, (prev, cum, path, adj, seen, _) in state.items():
        got = [(v, d) for v, d in zip(path, days) if v is not None]
        peak, peak_day = max(got)
        low, low_day = min(got)
        rows.append({'종목코드': c, '주가배수': round(cum, 3), '최종일_종가': prev[0], '고점배수': round(peak, 3),
                     '고점일_주가': q[peak_day][c][0], '고점일': peak_day,
                     '저점배수': round(low, 3), '저점일_주가': q[low_day][c][0], '저점일': low_day, '시총배수': round(prev[3] / first[c][3], 3),
                     '상장폐지': c not in last, '마지막관측일': seen, '기준가조정': ', '.join(adj)})
        paths[c] = path
    return pd.DataFrame(rows), paths


# ── 시작일 시점의 재무 (point-in-time) ───────────────────────

def fy_end_year(asof, fm, lag_days=90):
    """asof 에 사업보고서를 볼 수 있는 가장 최근 사업연도(종료 연도): 결산월 말 + lag_days ≤ asof."""
    y = asof.year
    while dt.date(y, fm, calendar.monthrange(y, fm)[1]) + dt.timedelta(days=lag_days) > asof:
        y -= 1
    return y


def fetch_statement_std(corp, year, reprt, fs, recheck_nodata_days=None):
    """dartFinance.fetch_statement + 옛 표준계정 ID 맞추기.

    2018 사업연도까지의 공시는 표준계정 ID가 'ifrs_Assets' 꼴이고 그 뒤는 'ifrs-full_Assets' 꼴이다.
    프로젝트 파서(parseBalance 등)는 뒤의 꼴만 알아보므로, 읽을 때 앞의 꼴을 뒤의 꼴로 바꿔 준다 (캐시 파일은 그대로).
    """
    j = fetch_statement(corp, year, reprt, fs, recheck_nodata_days)
    rows = j.get('list')
    if rows and any((r.get('account_id') or '').startswith('ifrs_') for r in rows):
        j = {**j, 'list': [{**r, 'account_id': 'ifrs-full_' + r['account_id'][5:]}
                           if (r.get('account_id') or '').startswith('ifrs_') else r for r in rows]}
    return j


def _pit_fetch_reports(asof, lag_days):
    def fetch(corp, fm, today=None):
        """dartIncome._fetch_reports 대신: asof 에 볼 수 있던 가장 최근 사업보고서 1건."""
        want = fy_end_year(asof, fm, lag_days)
        for by in ([want] if fm == 12 else [want, want - 1]):
            for fs in ('CFS', 'OFS'):
                j = fetch_statement_std(corp, by, D.Q_REPRT[4], fs)
                if j.get('status') != '000' or not any(r.get('sj_div') in ('IS', 'CIS', 'CF') for r in j['list']):
                    continue
                rows, key = j['list'], by
                if fm != 12:        # 12월 결산이 아니면 사업연도 표기가 어긋날 수 있어 접수일로 종료 연도를 확인한다
                    _, e = D._fy_end_guess(rows, 4, fm)
                    if e and e > want:
                        break       # asof 뒤에 끝난 사업연도 → 한 해 앞 보고서를 본다
                    key = e or by
                return ({(key, 4): dict(fs=fs, rows=rows, **D.parse_report(rows, 4))}, fs,
                        {rows[0].get('currency') or 'KRW'})
        return {}, None, set()
    return fetch


@contextlib.contextmanager
def as_of(asof, asof_day, lag_days=90):
    """프로젝트 수집 함수가 asof(시작일) 시점의 값을 내도록 잠시 갈아 끼운다. 끝나면 되돌린다."""
    code_of = {corp: code for code, corp in get_corp_map().items()}
    closes = R._closes(asof_day)
    iso = f'{asof_day[:4]}-{asof_day[4:6]}-{asof_day[6:]}'

    family = {}        # {(연, 월): {종목코드 앞 5자리: 보통주 + 우선주 상장주식수}}

    def krx_shares(corp, fm, years, today=None):
        out, code = {}, code_of.get(corp)
        for y in years:
            ym = D.period_end(y, 4, fm)
            closes_ym = R.month_end_close(*ym)
            if code not in closes_ym:
                continue
            if ym not in family:
                tot = {}
                for c, (_, n) in closes_ym.items():
                    tot[c[:5]] = tot.get(c[:5], 0) + (n or 0)
                family[ym] = tot
            n = family[ym].get(code[:5])
            if n:
                out[y] = {'총': n, '자사': 0}
        return out

    saved = (D._fetch_reports, R.latest_close, R.shares_by_year, R.dartXbrl.fetch_da_facts, R.dartXbrl.depreciation,
             R.fetch_statement)
    D._fetch_reports = _pit_fetch_reports(asof, lag_days)
    R.fetch_statement = fetch_statement_std
    R.latest_close = lambda: (iso, closes)
    R.shares_by_year = krx_shares
    R.dartXbrl.fetch_da_facts = lambda corp, rcept_no: []
    R.dartXbrl.depreciation = lambda facts, fs: {}
    try:
        yield
    finally:
        (D._fetch_reports, R.latest_close, R.shares_by_year,
         R.dartXbrl.fetch_da_facts, R.dartXbrl.depreciation, R.fetch_statement) = saved


def _collect_one(code, name, industry, asof):
    """한 종목의 시작일 시점 재무 → dict(ratio, fin, bal, extra) 또는 None(공시 없음). as_of 안에서 부른다."""
    corp = get_corp_map().get(code)
    if not corp:
        return None
    ratio = R.collectRatio(code, name, industry, today=asof)
    if not ratio:
        return None
    fin = D.collectFinance(code, name, industry, today=asof) or {}
    fm = int(ratio.get('결산월') or 12)
    reports, fs, _ = D._fetch_reports(corp, fm, asof)
    (key, _q), rep = next(iter(reports.items()))
    rcept = (rep['rows'][0].get('rcept_no') or '')
    bal = {'기준기간': f'{key}/4Q', '연결구분': fs, '접수번호': rcept, **parseBalance(rep['rows'])}
    extra = {'재무_사업연도': key, '재무_접수일': rcept[:8],
             '매출액_억원': fin.get(f'{key}(연간)_매출액'), '영업이익_억원': fin.get(f'{key}(연간)_영업이익'),
             '영업이익_전년_억원': fin.get(f'{key - 1}(연간)_영업이익'),
             '매출액_전년_억원': fin.get(f'{key - 1}(연간)_매출액')}
    return dict(ratio=ratio, fin=fin, bal=bal, extra=extra)


def collect_pit(universe, asof, asof_day, lag_days=90, workers=3, refresh=False):
    """대상 종목의 시작일 시점 재무를 모은다 → {'rows': {코드: dict}, 'nodata': {코드: 사유}, 'fail': {코드: 오류}}.

    100종목마다 derived/tb_cache/pit_{시작일}_lag{일수}.pkl 에 저장하고, 다시 실행하면 이어서 진행한다.
    DART·네트워크 오류로 실패한 종목은 다음 실행 때 다시 시도한다.
    """
    tmp = os.path.join(TB_CACHE, f'pit_{asof_day}_lag{lag_days}.pkl')
    os.makedirs(TB_CACHE, exist_ok=True)
    state = {'rows': {}, 'nodata': {}, 'fail': {}}
    if os.path.exists(tmp) and not refresh:
        state = pd.read_pickle(tmp)
    done = set(state['rows']) | set(state['nodata'])
    todo = [r for r in universe.itertuples(index=False) if r.종목코드 not in done]
    print(f'시작일 시점 재무 수집: 완료 {len(done)}, 남은 종목 {len(todo)}', flush=True)
    if not todo:
        return state
    state['fail'] = {}

    def run(r):
        try:
            return r, _collect_one(r.종목코드, r.종목명, r.업종, asof), None
        except Exception as e:      # 한 종목 실패가 전체를 멈추지 않게
            return r, None, e

    new_fail = 0
    with as_of(asof, asof_day, lag_days), ThreadPoolExecutor(max_workers=workers) as pool:
        for i, (r, d, err) in enumerate(pool.map(run, todo), 1):
            if err is None and d:
                state['rows'][r.종목코드] = d
            elif err is None:
                state['nodata'][r.종목코드] = 'DART 고유번호 없음' if r.종목코드 not in get_corp_map() else '사업보고서 없음(금융업은 과거 전체 재무제표 미제공)'
            elif isinstance(err, requests.RequestException) or str(err).startswith('DART '):
                state['fail'][r.종목코드] = str(err)[:120]       # 한도 초과·네트워크: 다음 실행 때 다시
                new_fail += 1
                if i == 20 and new_fail == 20:
                    pd.to_pickle(state, tmp)
                    raise SystemExit(f'처음 20종목이 모두 실패해 중단합니다. 원인: {str(err)[:200]}')
            else:
                state['nodata'][r.종목코드] = f'계산 오류(외화 공시 기업의 환율 없음 등): {type(err).__name__} {str(err)[:60]}'
            if i % 100 == 0 or i == len(todo):
                pd.to_pickle(state, tmp)
                print(f"  {i}/{len(todo)} (성공 {len(state['rows'])}, 자료 없음 {len(state['nodata'])}, "
                      f"실패 {len(state['fail'])})", flush=True)
    return state


def pit_tables(state, universe):
    """collect_pit 결과 → (ratio, finance, balance, extra) DataFrame. 모두 '종목코드' 열을 가진다."""
    info = universe.set_index('종목코드')
    ratio, fin, bal, extra = [], [], [], []
    for c, d in state['rows'].items():
        if c not in info.index:
            continue
        head = {'종목코드': c, '종목명': info.at[c, '종목명'], '업종': info.at[c, '업종']}
        ratio.append({**head, **d['ratio']})
        fin.append({**head, **d['fin']})
        bal.append({**head, **d['bal']})
        extra.append({'종목코드': c, **d['extra']})
    return tuple(pd.DataFrame(x) if x else pd.DataFrame(columns=['종목코드']) for x in (ratio, fin, bal, extra))


def pit_factor(ratio_df, asof, asof_day, lag_days=90):
    """시작일 시점의 팩터 점수 — krxFactor.collectFactorAll 을 시작일 기준으로 돌린다."""
    path = os.path.join(TB_CACHE, f'pit_ratio_{asof_day}_lag{lag_days}.xlsx')
    save_styled_excel(ratio_df, path)
    saved = krxFactor._latest_ratio_file
    krxFactor._latest_ratio_file = lambda: path
    try:
        with as_of(asof, asof_day, lag_days):
            return krxFactor.collectFactorAll()
    finally:
        krxFactor._latest_ratio_file = saved
