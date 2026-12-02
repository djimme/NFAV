"""
4층 검증 — 수집·계산한 데이터를 한 번에 점검한다 (목표 데이터 구조의 '정기 대조')

수집을 마친 뒤(달마다, 분기 보고서 반영 뒤) 실행한다. 결과는 derived/verify_YYYY_MM.xlsx 한 파일이고,
'요약' 시트에 점검 항목마다 한 줄(값·기준·판정), 나머지 시트에 확인이 필요한 종목 목록이 들어간다.

사용:
  python verifyData.py              # 내부 점검 + 이미 있는 파일끼리의 외부 대조 (API 호출 없음)
  python verifyData.py kb           # + KB증권 EPS·BPS·PER·PBR 표본 대조 (종목 60개, KB API 호출)
  python verifyData.py fnguide      # + DART↔FnGuide 칸 단위 대조 (scripts/compare_*.py 실행)
                                    #   2026-12-03 부터 FnGuide 재무·비율은 달마다 받지 않는다. DART 집계 규칙을 고쳤을 때만
                                    #   python fngCollect.py compare 로 새로 받아 대조한다. 받지 않으면 마지막 파일(2026-11)과 대조한다
  python verifyData.py kb fnguide   # 전부

점검 항목:
  [1층 원천]  종목 리스트 대비 파일별 종목 수 · 재무상태표 기준기간 분포 · 부채총계 없음 · 이자부부채 > 부채총계 ·
              유동 금융자산 > 유동자산 · 재무상태표와 손익의 기준기간 불일치 · 시가총액 기준일
  [2층 파생]  DART 주식수 × 종가와 KRX 시가총액이 20% 넘게 다른 종목 · PER·PBR 빈칸 · 팩터 점수 종목 수
  [3층 외부]  FnGuide 컨센서스 종목 수 · KIS 투자의견 목표주가와 FnGuide 컨센서스 목표주가 대조 ·
              KIS 추정실적(매출액·영업이익·EPS·순이익)과 FnGuide 컨센서스 추정치 대조 ·
              컨센서스 추정치 검증(check_consensus): 파일 안 일관성 · 실적 칸 ↔ DART · 지난달 파일과의 연속성 ·
              과거 실적의 컨센서스 대비 차이 · 3분기 누적 진행률 · 3개월 전 대비 추정치 변화
  [4층 대조]  KB 주당 지표 표본(선택) · DART↔FnGuide 재무·재무비율 일치율(선택)

판정은 '정상' / '확인 필요' 두 가지다. '확인 필요'가 곧 오류라는 뜻은 아니고, 해당 시트의 종목을 한 번 봐야 한다는 뜻이다
(DART 원본에 재무상태표가 비어 있는 종목처럼 고칠 수 없는 것도 여기 남는다).
"""
import datetime as dt
import glob
import os
import re
import subprocess
import sys

import pandas as pd

from fin_utils import save_styled_excel_multisheet

KB_SAMPLE = 60


def _latest(pattern):
    files = sorted(f for f in glob.glob(pattern) if not f.endswith('_test.xlsx') and 'ETF' not in f)
    return files[-1] if files else None


def _read(pattern, **kw):
    """패턴의 가장 최근 파일 → (DataFrame, 경로). 시트가 여러 개면 모두 이어 붙인다. 없으면 (None, None)."""
    path = _latest(pattern)
    if not path:
        return None, None
    sheets = pd.read_excel(path, sheet_name=None, dtype={'종목코드': str, 'scode': str}, **kw)
    df = pd.concat(sheets.values(), ignore_index=True) if len(sheets) > 1 else next(iter(sheets.values()))
    for c in ('종목코드', 'scode'):
        if c in df.columns:
            df[c] = df[c].str.zfill(6)
    return df, path


def _main_year(rat):
    """재무비율 파일에서 PBR 값이 가장 많은 연도 (결산월이 다른 몇 종목만 있는 최신 연도 열을 피한다)."""
    years = {int(m.group(1)): rat[c].notna().sum() for c in rat.columns if (m := re.match(r'^(\d{4})_PBR\(배\)$', c))}
    return max(years, key=lambda y: (years[y], y))


class Report:
    def __init__(self):
        self.rows, self.sheets = [], []

    def add(self, layer, item, value, rule='', ok=True, memo='', detail=None, sheet=None):
        self.rows.append({'층': layer, '점검 항목': item, '값': value, '기준': rule,
                          '판정': '정상' if ok else '확인 필요', '메모': memo, '상세 시트': sheet or ''})
        if detail is not None and len(detail) and sheet:
            self.sheets.append((sheet[:31], detail.reset_index(drop=True)))
        print(f"  [{'정상' if ok else '확인'}] {layer} · {item}: {value}" + (f' — {memo}' if memo else ''))

    def save(self, path):
        summary = pd.DataFrame(self.rows)
        save_styled_excel_multisheet([('요약', summary)] + self.sheets, path)


def check_layer1(rep, corp):
    n_corp = len(corp)
    codes = set(corp['scode'])
    bal, p_bal = _read('derived/dart_balance_2*.xlsx')
    fin, p_fin = _read('derived/dart_finance_2*.xlsx')
    cap, p_cap = _read('derived/market_cap_2*.xlsx')
    rep.add('1층', '종목 리스트', n_corp, memo=_latest('corpCode/corplist_merged_[0-9]*.xlsx'))
    for name, df, path in (('재무상태표', bal, p_bal), ('손익·현금흐름', fin, p_fin), ('시가총액', cap, p_cap)):
        if df is None:
            rep.add('1층', f'{name} 파일', '없음', ok=False)
            continue
        miss = corp[~corp['scode'].isin(df['종목코드'])][['scode', 'sname']].rename(
            columns={'scode': '종목코드', 'sname': '종목명'})
        rep.add('1층', f'{name} 종목 수', f'{df["종목코드"].isin(codes).sum()} / {n_corp}',
                '빠진 종목 30개 이하', len(miss) <= 30, os.path.basename(path), miss, f'빠진종목_{name}')
    if bal is not None:
        dist = bal['기준기간'].value_counts()
        newest = sorted(dist.index)[-1]
        old = bal[bal['기준기간'] != newest][['종목코드', '종목명', '기준기간', '보고서', '연결구분']]
        rep.add('1층', '재무상태표 기준기간', ' · '.join(f'{k} {v}' for k, v in dist.sort_index(ascending=False).items()),
                f'{newest} 이 아닌 종목 5% 이하', len(old) <= len(bal) * 0.05,
                '결산월이 다른 회사, 늦게 공시한 회사, DART 원본에 재무상태표가 빈 회사', old, '기준기간_지난종목')
        liab = pd.to_numeric(bal['부채총계'], errors='coerce')
        debt = pd.to_numeric(bal['이자부부채'], errors='coerce').fillna(0)
        x = bal[liab.isna() | (liab == 0)][['종목코드', '종목명', '기준기간', '부채총계', '자본총계']]
        rep.add('1층', '부채총계가 없거나 0', len(x), '0개', len(x) == 0, detail=x, sheet='부채총계_없음')
        x = bal[debt > liab.fillna(0) * 1.001][['종목코드', '종목명', '부채총계', '이자부부채', '이자부부채_구성']]
        rep.add('1층', '이자부부채 > 부채총계', len(x), '0개 (소계·세부 중복 집계 의심)', len(x) == 0,
                detail=x, sheet='이자부부채_초과')
        ca = pd.to_numeric(bal['유동자산'], errors='coerce')
        fa = pd.to_numeric(bal['현금및현금성자산'], errors='coerce').fillna(0) + pd.to_numeric(bal['유동금융자산'], errors='coerce').fillna(0)
        x = bal[ca.notna() & (fa > ca * 1.001)][['종목코드', '종목명', '유동자산', '현금및현금성자산', '유동금융자산', '금융자산_구성']]
        rep.add('1층', '현금 + 유동금융자산 > 유동자산', len(x), '0개 (소계·세부 중복 집계 의심)', len(x) == 0,
                detail=x, sheet='금융자산_초과')
        if '소계제외' in bal.columns:
            x = bal[bal['소계제외'].notna() & (bal['소계제외'] != '')][['종목코드', '종목명', '소계제외', '금융자산_구성', '이자부부채_구성']]
            rep.add('1층', '소계·세부 중복을 걸러 낸 종목', len(x), '참고', True,
                    '소계와 세부가 함께 공시돼 한쪽을 뺀 종목', x, '소계제외_종목')
    if bal is not None and fin is not None and '최근보고서' in fin.columns:
        m = bal[['종목코드', '종목명', '기준기간', '보고서']].merge(fin[['종목코드', '최근보고서']], on='종목코드')
        x = m[m['기준기간'] != m['최근보고서']].rename(columns={'기준기간': '재무상태표_기준기간', '최근보고서': '손익_최근보고서'})
        rep.add('1층', '재무상태표·손익 기준기간 불일치', len(x), '5개 이하', len(x) <= 5,
                'DART 원본에 한쪽 표가 비어 있으면 남는다. 많으면 두 모듈을 refresh 로 다시 집계', x, '기준기간_불일치')
    if cap is not None:
        day = str(cap['기준일'].iloc[0])[:10]
        age = (dt.date.today() - dt.date.fromisoformat(day)).days
        rep.add('1층', '시가총액 기준일', day, '7일 이내', age <= 7, f'{age}일 전. python apiCollect.py krx_marketcap')
    return bal, cap


def check_layer2(rep, corp, cap):
    rat, p_rat = _read('derived/dart_ratio_2*.xlsx')
    fac, p_fac = _read('derived/factor_2*.xlsx')
    if rat is None:
        rep.add('2층', '재무비율 파일', '없음', ok=False)
        return None
    rep.add('2층', '재무비율 종목 수', f'{len(rat)} / {len(corp)}', '빠진 종목 60개 이하',
            len(corp) - len(rat) <= 60, os.path.basename(p_rat) + ' (신규 상장·외국 법인 등은 사업보고서가 없다)')
    y = _main_year(rat)
    for metric in ('PER(배)', 'PBR(배)', 'EPS(원)', 'BPS(원)'):
        n = rat[f'{y}_{metric}'].notna().sum()
        rep.add('2층', f'{y}_{metric} 값 있는 종목', f'{n} / {len(rat)}', '', True,
                'PER 은 적자 기업에서 비어 있다' if metric.startswith('PER') else '')
    if cap is not None and '발행주식수(천주)' in rat.columns:
        m = rat[['종목코드', '종목명', '발행주식수(천주)', '현재가']].merge(
            cap[['종목코드', '시가총액_억원', '상장주식수']], on='종목코드')
        m['DART_시가총액_억원'] = m['발행주식수(천주)'] * 1000 * m['현재가'] / 1e8
        m['차이(%)'] = ((m['DART_시가총액_억원'] / m['시가총액_억원'] - 1) * 100).round(1)
        x = m[m['차이(%)'].abs() > 20].sort_values('차이(%)')
        rep.add('2층', 'DART 주식수 기준 시가총액이 KRX와 20% 넘게 다른 종목', len(x), '50개 이하', len(x) <= 50,
                '우선주가 큰 회사, 결산 뒤 증자·감자, 분할·병합 조정이 안 된 종목', x, '시가총액_차이')
    if fac is not None:
        cols = [c for c in fac.columns if c.endswith('_종목')]
        rep.add('2층', '팩터 점수 종목 수', f'{len(fac)} (다섯 팩터 모두 있는 종목 {int(fac[cols].notna().all(axis=1).sum())})',
                memo=os.path.basename(p_fac))
    else:
        rep.add('2층', '팩터 점수 파일', '없음', ok=False)
    return rat


def check_layer3(rep, corp):
    con, p_con = _read('derived/consensus_2*.xlsx')
    kis, p_kis = None, _latest('derived/kis_opinion_2*.xlsx')
    if p_kis:
        kis = pd.read_excel(p_kis, sheet_name='요약', dtype={'종목코드': str})
        kis['종목코드'] = kis['종목코드'].str.zfill(6)
    if con is None:
        rep.add('3층', 'FnGuide 컨센서스 파일', '없음', ok=False, memo='python fngCollect.py consensus')
        return
    months = sorted(glob.glob('derived/consensus_2*.xlsx'))
    tp = '추정_목표주가(원)_현재'
    has = con[con[tp].notna()] if tp in con.columns else con.iloc[0:0]
    rep.add('3층', 'FnGuide 컨센서스', f'{len(con)}종목 중 목표주가 있는 종목 {len(has)}', memo=os.path.basename(p_con))
    rep.add('3층', '컨센서스 월별 파일', f'{len(months)}개', '달마다 1개씩 늘어야 한다', True,
            ', '.join(os.path.basename(m) for m in months[-6:]) + ' — 그 달에 받지 않으면 다시 구할 수 없다')
    if kis is None:
        rep.add('3층', 'KIS 투자의견 파일', '없음', ok=False, memo='python apiCollect.py kis_opinion')
        return
    k = kis[kis['KIS_증권사수'] > 0]
    rep.add('3층', 'KIS 투자의견', f'{len(kis)}종목 중 최근 3개월 목표주가 있는 종목 {len(k)}', memo=os.path.basename(p_kis))
    m = has[['종목코드', '종목명', '추정기준일', '리포트수', tp]].merge(
        kis[['종목코드', 'KIS_증권사수', 'KIS_목표주가_평균', 'KIS_최근의견일']], on='종목코드', how='outer')
    both = m[m[tp].notna() & m['KIS_목표주가_평균'].notna()].copy()
    both['차이(%)'] = ((both['KIS_목표주가_평균'] / both[tp] - 1) * 100).round(1)
    only_f = m[m[tp].notna() & m['KIS_목표주가_평균'].isna()]
    only_k = m[m[tp].isna() & m['KIS_목표주가_평균'].notna()]
    rep.add('3층', '목표주가 대상 종목 (FnGuide·KIS)', f'둘 다 {len(both)} · FnGuide만 {len(only_f)} · KIS만 {len(only_k)}',
            memo='KIS만 있는 종목의 종목명은 KIS 파일에서 본다')
    if len(both):
        w5, w10 = (both['차이(%)'].abs() <= 5).mean() * 100, (both['차이(%)'].abs() <= 10).mean() * 100
        rho = both[tp].rank().corr(both['KIS_목표주가_평균'].rank())
        multi = both[both['KIS_증권사수'] >= 3]
        w10m = (multi['차이(%)'].abs() <= 10).mean() * 100 if len(multi) else float('nan')
        rep.add('3층', 'KIS 목표주가 평균 vs FnGuide 컨센서스 목표주가',
                f'5% 이내 {w5:.0f}% · 10% 이내 {w10:.0f}% · 순위상관 {rho:.3f}', '10% 이내 80% 이상', w10 >= 80,
                f'증권사 3곳 이상인 {len(multi)}종목은 10% 이내 {w10m:.0f}%. 두 소스의 수집일·증권사 범위가 달라 완전히 같지는 않다',
                both.sort_values('차이(%)', key=lambda s: -s.abs()), '목표주가_대조')
    if len(only_f) or len(only_k):
        x = pd.concat([only_f.assign(구분='FnGuide만'), only_k.assign(구분='KIS만')])
        rep.sheets.append(('목표주가_한쪽만', x.reset_index(drop=True)))
    check_estimate(rep, con)
    check_consensus(rep, con)


def _num(s):
    return pd.to_numeric(s, errors='coerce')


def _pct(a, b):
    """(a / b - 1) × 100. b 가 0 이하이면 빈 값 (부호가 바뀌는 값은 비율이 뜻이 없다)."""
    a, b = _num(a), _num(b)
    return ((a / b - 1) * 100).where(b > 0).round(1)


def check_consensus(rep, con):
    """FnGuide 컨센서스 추정치 검증 — 값이 제대로 들어왔는지, 그리고 얼마나 믿을 만한지.

    ① 파일 안에서 같은 값이 두 번 나오는 칸끼리 같은가 ({Y}E_ 열과 추정_..._현재 열)
    ② 실적 칸(직전 연도)이 DART 값과 같은가 — 파싱·단위·종목 매칭 확인
    ③ 지난달 파일의 '현재' 값과 이번 달 파일의 '1개월전' 값이 이어지는가
    ④ 과거 3년 실적이 컨센서스에서 얼마나 벗어났는가 (FnGuide '컨센서스대비(%)')
    ⑤ DART 3분기 누적 실적이 올해 추정치의 몇 %인가 (진행률)
    ⑥ 3개월 전보다 추정치가 오른 종목·내린 종목 (참고)
    """
    y = con['추정연도'].dropna().astype(str).str[:4]
    y = y[y.str.isdigit()]
    if y.empty:
        rep.add('3층', '컨센서스 추정치', '추정연도가 있는 종목 없음', ok=False)
        return
    Y = y.mode().iloc[0]                                   # 가장 많은 추정연도 (12월 결산)
    c = con[con['추정연도'].astype(str).str[:4] == Y].copy()
    c = c[_num(c.get('리포트수')).fillna(0) > 0]
    PY = str(int(Y) - 1)
    key = ['종목코드', '종목명', '추정연도', '리포트수']

    # ① 파일 안 일관성
    rows = []
    for it in ('매출액', '영업이익', 'EPS(원)'):
        a, b = f'{Y}E_{it}', f'추정_{it}_현재'
        if a in c.columns and b in c.columns:
            x = c[c[a].notna() & c[b].notna()]
            rows.append((it, len(x), int(((_num(x[a]) - _num(x[b])).abs() <= _num(x[b]).abs() * 0.001 + 0.01).sum())))
    if rows:
        ok = all(n == 0 or same / n >= 0.99 for _, n, same in rows)
        rep.add('3층', f'컨센서스 {Y}E 값과 추이표 현재 값', ' · '.join(f'{it} {same}/{n}' for it, n, same in rows),
                '99% 이상 같아야 한다', ok, '같은 화면의 두 표에서 따로 읽은 값이다. 다르면 파싱이 어긋난 것')

    # ② 실적 칸 ↔ DART
    fin, _ = _read('derived/dart_finance_2*.xlsx')
    rat, _ = _read('derived/dart_ratio_2*.xlsx')
    if fin is not None and rat is not None:
        d = c[key + [k for k in (f'{PY}_매출액', f'{PY}_영업이익', f'{PY}_당기순이익(지배)', f'{PY}_EPS(원)') if k in c.columns]]
        d = d.merge(fin[['종목코드', f'{PY}(연간)_매출액', f'{PY}(연간)_영업이익']], on='종목코드', how='left')
        d = d.merge(rat[['종목코드', f'{PY}_지배주주순이익(억원)', f'{PY}_EPS(원)', f'{PY}_기본EPS(원)']],
                    on='종목코드', how='left', suffixes=('', '_DART'))
        pairs = [('매출액', f'{PY}_매출액', f'{PY}(연간)_매출액'), ('영업이익', f'{PY}_영업이익', f'{PY}(연간)_영업이익'),
                 ('순이익(지배)', f'{PY}_당기순이익(지배)', f'{PY}_지배주주순이익(억원)'),
                 ('EPS', f'{PY}_EPS(원)', f'{PY}_EPS(원)_DART'), ('기본EPS', f'{PY}_EPS(원)', f'{PY}_기본EPS(원)')]
        txt, okv = [], {}
        for name, f, k in pairs:
            if f in d.columns and k in d.columns:
                d[f'{name}_차이(%)'] = _pct(d[k], d[f])
                v = d[f'{name}_차이(%)'].dropna()
                if len(v):
                    okv[name] = (v.abs() <= 1).mean() * 100
                    txt.append(f'{name} {okv[name]:.0f}% ({len(v)})')
        rep.add('3층', f'컨센서스 {PY} 실적 칸 vs DART (1% 이내 비율)', ' · '.join(txt), '매출액·영업이익 90% 이상',
                okv.get('매출액', 0) >= 90 and okv.get('영업이익', 0) >= 90,
                'FnGuide 컨센서스 화면의 실적 값과 DART 계산값. 차이(%)는 DART ÷ FnGuide - 1. '
                'EPS 는 주식수 정의(가중평균·자기주식)가 달라 덜 맞는다',
                d.sort_values('영업이익_차이(%)', key=lambda s: -s.abs()) if '영업이익_차이(%)' in d.columns else d, '컨센서스_실적대조')

        # ⑤ 진행률: DART 3분기 누적 ÷ 올해 추정치
        q = [k for k in fin.columns if re.match(rf'^{Y}/\dQ\(누적\)_매출액$', k)]
        if q:
            last = sorted(q)[-1]
            n_q = int(last[5])
            p = c[c['추정연도'].astype(str).str[5:7] == '12'][key + [f'{Y}E_매출액', f'{Y}E_영업이익']].merge(
                fin[['종목코드', last, last.replace('매출액', '영업이익')]], on='종목코드')
            p['매출액_진행률(%)'] = (_num(p[last]) / _num(p[f'{Y}E_매출액']) * 100).where(_num(p[f'{Y}E_매출액']) > 0).round(1)
            op_e = _num(p[f'{Y}E_영업이익'])
            p['영업이익_진행률(%)'] = (_num(p[last.replace('매출액', '영업이익')]) / op_e * 100).where(op_e > 0).round(1)
            v = p['매출액_진행률(%)'].dropna()
            exp = n_q * 25
            out = p[(p['매출액_진행률(%)'] < exp - 15) | (p['매출액_진행률(%)'] > exp + 15)]
            vo = p['영업이익_진행률(%)'].dropna()
            rep.add('3층', f'{Y} {n_q}분기 누적 실적 ÷ {Y}E 추정치 (진행률)',
                    f'매출액 중앙값 {v.median():.0f}% · {exp - 15}~{exp + 15}% 밖 {len(out)}/{len(v)}종목 · 영업이익 중앙값 {vo.median():.0f}%',
                    f'매출액 진행률이 {exp - 15}~{exp + 15}% 밖인 종목 15% 이하', len(out) <= len(v) * 0.15,
                    f'{n_q}분기까지면 {exp}% 안팎이 정상. 크게 벗어나면 4분기에 실적이 몰리는 회사이거나, '
                    '추정치가 오래됐거나, 연결·별도 기준이 다른 것', p.sort_values('매출액_진행률(%)'), '컨센서스_진행률')

    # ③ 지난달 파일과 이어지는가
    files = sorted(f for f in glob.glob('derived/consensus_2*.xlsx') if not f.endswith('_test.xlsx'))
    if len(files) >= 2:
        prev = pd.read_excel(files[-2], dtype={'종목코드': str})
        prev['종목코드'] = prev['종목코드'].str.zfill(6)
        its = [it for it in ('매출액', '영업이익', 'EPS(원)', '목표주가(원)') if f'추정_{it}_1개월전' in c.columns]
        m = c[key + ['추정기준일'] + [f'추정_{it}_1개월전' for it in its]].merge(
            prev[['종목코드', '추정연도', '추정기준일'] + [f'추정_{it}_현재' for it in its]],
            on='종목코드', suffixes=('', '_지난달'))
        m = m[m['추정연도'] == m['추정연도_지난달']]
        txt = []
        for it in its:
            m[f'{it}_차이(%)'] = _pct(m[f'추정_{it}_1개월전'], m[f'추정_{it}_현재'])
            v = m[f'{it}_차이(%)'].dropna()
            txt.append(f'{it} {(v.abs() <= 5).mean() * 100:.0f}%')
        v = m['매출액_차이(%)'].dropna()
        rep.add('3층', "지난달 '현재' 값 vs 이번 달 '1개월전' 값 (5% 이내 비율)", ' · '.join(txt) + f' ({len(m)}종목)',
                '매출액 90% 이상', (v.abs() <= 5).mean() >= 0.9 if len(v) else False,
                f'{os.path.basename(files[-2])} 와 {os.path.basename(files[-1])}. 두 시점이 정확히 한 달 차이는 아니라 '
                '조금씩 다르다. 크게 다르면 FnGuide 가 지난 값을 고쳐 쓴 것',
                m.sort_values('영업이익_차이(%)', key=lambda s: -s.abs()), '컨센서스_월간연속')

    # ④ 과거 적중도: 실적이 컨센서스에서 벗어난 정도
    rows = []
    for yr in range(int(Y) - 3, int(Y)):
        for it in ('매출액', '영업이익', '당기순이익'):
            k = f'{yr}_{it}_컨센서스대비(%)'
            if k in con.columns:
                v = _num(con[k]).dropna()
                if len(v):
                    rows.append({'연도': yr, '항목': it, '종목 수': len(v), '중앙값(%)': round(v.median(), 1),
                                 '절댓값 중앙값(%)': round(v.abs().median(), 1),
                                 '5% 이내(%)': round((v.abs() <= 5).mean() * 100), '10% 이내(%)': round((v.abs() <= 10).mean() * 100),
                                 '20% 넘게 밑돈 종목(%)': round((v < -20).mean() * 100), '20% 넘게 웃돈 종목(%)': round((v > 20).mean() * 100)})
    if rows:
        acc = pd.DataFrame(rows)
        last = acc[acc['연도'] == acc['연도'].max()].set_index('항목')
        rep.add('3층', f'과거 실적의 컨센서스 대비 차이 ({acc["연도"].min()}~{acc["연도"].max()})',
                f'{acc["연도"].max()}년 10% 이내: ' + ' · '.join(f'{it} {int(last.loc[it, "10% 이내(%)"])}%' for it in last.index)
                + ' / 중앙값: ' + ' · '.join(f'{it} {last.loc[it, "중앙값(%)"]:+.1f}%' for it in last.index),
                '참고', True,
                "FnGuide 가 주는 '컨센서스대비(%)' = 실적이 발표 직전 컨센서스보다 얼마나 높았나. "
                '발표 직전 값 기준이라 1년 전에 본 추정치의 오차는 이보다 크다', acc, '컨센서스_과거적중')

    # ⑥ 3개월 전 대비 추정치 변화 (참고)
    if '추정_영업이익_3개월전' in c.columns:
        ch = _pct(c['추정_영업이익_현재'], c['추정_영업이익_3개월전']).dropna()
        if len(ch):
            rep.add('3층', f'{Y}E 영업이익 추정치: 3개월 전 대비',
                    f'5% 넘게 상향 {(ch > 5).mean() * 100:.0f}% · 5% 넘게 하향 {(ch < -5).mean() * 100:.0f}% · 중앙값 {ch.median():+.1f}% ({len(ch)}종목)',
                    '참고', True, '추정치가 얼마나 움직이는지 보는 값. 월별 파일이 쌓이면 상·하향 비율을 종목별로 볼 수 있다')


def check_estimate(rep, con):
    """KIS 추정실적(한국투자증권 1곳) ↔ FnGuide 컨센서스 추정치. 종목마다 FnGuide '추정연도'의 값을 비교한다."""
    est, p_est = _read('derived/kis_estimate_2*.xlsx')
    if est is None:
        rep.add('3층', 'KIS 추정실적 파일', '없음', ok=False, memo='python apiCollect.py kis_estimate')
        return
    rep.add('3층', 'KIS 추정실적', f'{len(est)}종목 (한국투자증권이 맡은 종목)', memo=os.path.basename(p_est))
    m = con.merge(est, on='종목코드', suffixes=('', '_KIS'))
    items = ['매출액', '영업이익', 'EPS(원)']
    rows = []
    for r in m.to_dict('records'):
        y = str(r.get('추정연도') or '')[:4]
        if not y.isdigit():
            continue
        row = {'종목코드': r['종목코드'], '종목명': r['종목명'], '추정연도': r['추정연도'], '리포트수': r.get('리포트수'),
               'FnGuide_추정기준일': r.get('추정기준일'), 'KIS_추정일': r.get('KIS_추정일')}
        for it in items:
            f, k = pd.to_numeric(r.get(f'{y}E_{it}'), errors='coerce'), pd.to_numeric(r.get(f'{y}E_{it}_KIS'), errors='coerce')
            row[f'FnGuide_{it}'], row[f'KIS_{it}'] = f, k
            row[f'{it}_차이(%)'] = round((k / f - 1) * 100, 1) if pd.notna(f) and pd.notna(k) and f > 0 else None
        # 순이익: KIS 당기순이익은 지배주주 기준이라 FnGuide 당기순이익(지배)와 비교한다
        f, k = pd.to_numeric(r.get(f'{y}E_당기순이익(지배)'), errors='coerce'), pd.to_numeric(r.get(f'{y}E_당기순이익_KIS'), errors='coerce')
        row['FnGuide_순이익(지배)'], row['KIS_순이익'] = f, k
        row['순이익_차이(%)'] = round((k / f - 1) * 100, 1) if pd.notna(f) and pd.notna(k) and f > 0 else None
        py = str(int(y) - 1)        # 직전 연도 실적: 단위·종목 매칭·정의가 같은지 보는 값
        for it, name in (('매출액', '매출액'), ('EPS(원)', 'EPS')):
            f, k = pd.to_numeric(r.get(f'{py}_{it}'), errors='coerce'), pd.to_numeric(r.get(f'{py}_{it}_KIS'), errors='coerce')
            row[f'직전연도_{name}_차이(%)'] = round((k / f - 1) * 100, 1) if pd.notna(f) and pd.notna(k) and f > 0 else None
        rows.append(row)
    d = pd.DataFrame(rows)
    if d.empty:
        rep.add('3층', 'KIS 추정실적 vs FnGuide 컨센서스', '겹치는 종목 없음', ok=False)
        return
    within = {it: (d[f'{it}_차이(%)'].dropna().abs() <= 10).mean() * 100 for it in items}
    n = {it: int(d[f'{it}_차이(%)'].notna().sum()) for it in items}
    prev = d['직전연도_매출액_차이(%)'].dropna()
    prev_eps = d['직전연도_EPS_차이(%)'].dropna()
    ni = d['순이익_차이(%)'].dropna()
    rep.add('3층', 'KIS 추정실적 vs FnGuide 컨센서스 (10% 이내 비율)',
            ' · '.join(f'{it} {within[it]:.0f}% ({n[it]}종목)' for it in items)
            + f' · 순이익(지배) {(ni.abs() <= 10).mean() * 100:.0f}% ({len(ni)}종목)', '매출액 10% 이내 80% 이상',
            within['매출액'] >= 80,
            f'직전 연도 실적이 1% 이내로 같은 종목: 매출액 {(prev.abs() <= 1).mean() * 100:.0f}% ({len(prev)}종목) · '
            f'EPS {(prev_eps.abs() <= 1).mean() * 100:.0f}% ({len(prev_eps)}종목). 이미 나온 실적의 EPS 도 다르면 '
            '추정이 아니라 EPS 정의(주식수)가 다른 것이다. KIS는 증권사 1곳의 추정이고 추정일이 달라 컨센서스와 똑같지는 않다',
            d.sort_values('영업이익_차이(%)', key=lambda s: -s.abs()), '추정실적_대조')


def check_kb(rep, rat, cap):
    """KB증권 EPS·BPS·PER·PBR 표본 대조. 시가총액 순으로 고르게 60종목을 뽑는다."""
    from kbMarketCap import collectMarketCap
    y = _main_year(rat)
    pool = rat.merge(cap[['종목코드', '시가총액_억원']], on='종목코드').dropna(subset=[f'{y}_PBR(배)'])
    pool = pool.sort_values('시가총액_억원', ascending=False).reset_index(drop=True)
    pick = pool.iloc[[int(i * (len(pool) - 1) / (KB_SAMPLE - 1)) for i in range(KB_SAMPLE)]]
    rows = []
    for r in pick.itertuples(index=False):
        try:
            kb = collectMarketCap(r.종목코드) or {}
        except Exception as e:
            kb = {'오류': str(e)[:80]}
        rows.append({'종목코드': r.종목코드, '종목명': r.종목명, '시가총액_억원': r.시가총액_억원,
                     'KB_PER': kb.get('PER'), 'KB_PBR': kb.get('PBR'), 'KB_EPS': kb.get('EPS'),
                     'KB_BPS': kb.get('BPS'), 'KB_전일종가': kb.get('전일종가'), '오류': kb.get('오류', '')})
    x = pd.DataFrame(rows).merge(
        pick[['종목코드', f'{y}_PER(배)', f'{y}_PBR(배)', f'{y}_EPS(원)', f'{y}_BPS(원)']], on='종목코드')
    x = x.rename(columns={f'{y}_PER(배)': 'DART_PER', f'{y}_PBR(배)': 'DART_PBR',
                          f'{y}_EPS(원)': 'DART_EPS', f'{y}_BPS(원)': 'DART_BPS'})
    for a in ('PER', 'PBR', 'EPS', 'BPS'):
        x[f'{a}_차이(%)'] = ((x[f'DART_{a}'] / x[f'KB_{a}'].where(x[f'KB_{a}'] != 0) - 1) * 100).round(1)
    got = x[x['KB_EPS'].notna() & (x['KB_EPS'] != 0) & x['DART_EPS'].notna()]
    if not len(got):
        rep.add('4층', 'KB 주당 지표 표본 대조', 'KB 응답 없음', ok=False, detail=x, sheet='KB_표본')
        return
    eps5 = (got['EPS_차이(%)'].abs() <= 5).mean() * 100
    bps = x[x['KB_BPS'].notna() & (x['KB_BPS'] > 0)]
    bps10 = (bps['BPS_차이(%)'].abs() <= 10).mean() * 100 if len(bps) else float('nan')
    pbr = x[x['KB_PBR'].notna() & (x['KB_PBR'] > 0)]
    pbr10 = (pbr['PBR_차이(%)'].abs() <= 10).mean() * 100 if len(pbr) else float('nan')
    rep.add('4층', f'KB 주당 지표 표본 대조 ({len(got)}종목)',
            f'EPS 5% 이내 {eps5:.0f}% · BPS 10% 이내 {bps10:.0f}% · PBR 10% 이내 {pbr10:.0f}%',
            'EPS 5% 이내 70% 이상', eps5 >= 70,
            'EPS 는 같은 사업연도 값이라 맞아야 한다. BPS 는 KB가 최근 분기 자본을 쓰고, PER·PBR 은 KB의 주가 기준일이 달라 참고만 한다',
            x, 'KB_표본')


def check_fnguide(rep):
    """DART↔FnGuide 칸 단위 대조 (scripts/compare_*.py). 가장 최근 dart 파일을 가장 최근 FnGuide 대조용 파일과 맞춘다.

    FnGuide 재무·비율은 2026-12-03 부터 달마다 받지 않는다(python fngCollect.py compare 로 필요할 때만).
    그래서 dart 파일과 달이 다를 수 있고, 그때는 메모에 FnGuide 파일의 달을 적는다.
    """
    def fng_month(prefixes):
        """prefixes 의 FnGuide 파일이 모두 있는 가장 최근 달 ('2026_11'). 없으면 None."""
        months = None
        for p in prefixes:
            found = {m.group(1) for f in glob.glob(f'derived/{p}_2*.xlsx')
                     if (m := re.fullmatch(rf'{p}_(\d{{4}}_\d{{2}})\.xlsx', os.path.basename(f)))}
            months = found if months is None else months & found
        return max(months) if months else None

    p_fin, p_rat = _latest('derived/dart_finance_2*.xlsx'), _latest('derived/dart_ratio_2*.xlsx')
    jobs = []
    if p_fin:
        fm = fng_month(['finance'])
        jobs.append(('재무(손익·현금흐름)', 'scripts/compare_dart_fnguide.py', [p_fin, f'derived/finance_{fm}.xlsx'], fm,
                     re.search(r'(\d{4}_\d{2})', p_fin).group(1), 'derived/dart_finance_compare_*.xlsx'))
    if p_rat:
        fm = fng_month(['finance_ratio', 'snapshot', 'invest_idx'])
        jobs.append(('재무비율·주당 지표', 'scripts/compare_dart_ratio.py', [p_rat, fm], fm,
                     re.search(r'(\d{4}_\d{2})', p_rat).group(1), 'derived/dart_ratio_compare_*.xlsx'))
    for name, script, args, fm, dm, out_glob in jobs:
        if fm is None or not os.path.exists(script):
            rep.add('4층', f'DART↔FnGuide {name}', '건너뜀', ok=False,
                    memo=f'{script} 또는 FnGuide 대조용 파일이 없다 — python fngCollect.py compare 로 받는다')
            continue
        started = dt.datetime.now().timestamp() - 1
        r = subprocess.run([sys.executable, script] + args, capture_output=True, text=True, encoding='utf-8',
                           errors='replace', env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        made = sorted((f for f in glob.glob(out_glob) if os.path.getmtime(f) >= started), key=os.path.getmtime)
        if r.returncode != 0 or not made:
            rep.add('4층', f'DART↔FnGuide {name}', '실패', ok=False, memo=(r.stderr or r.stdout)[-200:])
            continue
        out = made[-1]
        s = pd.read_excel(out, sheet_name='요약')
        rep.sheets.append((f'FnGuide대조_{name[:6]}'[:31], s))
        txt = ' · '.join(f'{a}: {b}' for a, b in zip(s.iloc[:, 0].astype(str), s.iloc[:, 1].astype(str)))[:400]
        if fm != dm:
            txt = f'FnGuide 는 마지막 대조용 수집분({fm})이다 (정기 수집 중단, DART 파일은 {dm}). ' + txt
        rep.add('4층', f'DART↔FnGuide {name}', os.path.basename(out), memo=txt)


def main(args):
    corp, _ = _read('corpCode/corplist_merged_[0-9]*.xlsx')
    if corp is None:
        raise SystemExit('corpCode/corplist_merged_*.xlsx 가 없습니다. krxStocks.py 로 먼저 만드세요.')
    rep = Report()
    print('4층 검증 시작')
    bal, cap = check_layer1(rep, corp)
    rat = check_layer2(rep, corp, cap)
    check_layer3(rep, corp)
    if 'kb' in args and rat is not None and cap is not None:
        check_kb(rep, rat, cap)
    else:
        rep.add('4층', 'KB 주당 지표 표본 대조', '실행 안 함', memo='python verifyData.py kb')
    if 'fnguide' in args:
        check_fnguide(rep)
    else:
        rep.add('4층', 'DART↔FnGuide 대조', '실행 안 함', memo='python verifyData.py fnguide')
    out = f'derived/verify_{dt.date.today():%Y_%m}.xlsx'
    rep.save(out)
    n_bad = sum(1 for r in rep.rows if r['판정'] == '확인 필요')
    print(f'저장: {out} (점검 {len(rep.rows)}개 중 확인 필요 {n_bad}개)')


if __name__ == '__main__':
    main(sys.argv[1:])
