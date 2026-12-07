"""매출·시총 대비 계약 신호와 실패 요인 표 생성 (amount_ds.pkl → csv/*)"""
import sys, datetime as dt
import numpy as np, pandas as pd
S = sys.argv[1]; W = f'{S}/v4'
A = pd.read_pickle(f'{W}/amount_ds.pkl'); X = pd.read_pickle(f'{W}/contracts_full.pkl')
X['amt_eok'] = X.amount / 1e8
by = {c: g.sort_values('dt') for c, g in X.groupby('code')}
def addm(d, m):
    t = dt.datetime.strptime(d, '%Y%m%d'); y, mm = divmod(t.month - 1 + m, 12); return dt.date(t.year + y, mm + 1, min(t.day, 28)).strftime('%Y%m%d')
def tot(c, a, b):
    g = by.get(c)
    if g is None: return 0.0
    return float(g[(g.dt > a) & (g.dt <= b)].amt_eok.fillna(0).sum())
A['abs6'] = [tot(c, addm(d, -6), d) for c, d in zip(A.code, A.date)]; A['abs6p'] = [tot(c, addm(d, -18), addm(d, -12)) for c, d in zip(A.code, A.date)]
A['amt6_mcap'] = A.abs6 / A.mcap
A['low'] = A.psr <= 0.5; A['nc'] = A.sector != '건설'; A['c2'] = (A.cnt6 >= 2) & (A.cnt6 > A.cnt6p)
A['top_sh'] = np.where(A.amt6 > 0, A.amt6_max / A.amt6, np.nan); A['long_sh'] = np.where(A.amt6 > 0, A.long6 / A.amt6, np.nan)
A['sig'] = A.c2 & A.low & A.nc; A['clean'] = (A.mcap >= 1000) & ~(A.top_sh >= 0.7) & (A.op_loss != True)
A.to_pickle(f'{W}/amount_ds2.pkl')
def s(U, m, key, lab):
    g = U[m]; return dict(key=key, label=lab, n=len(g), uniq=g.code.nunique(), tb5=round(g.tb5_end.mean() * 100, 1), tb10=round(g.tb10_end.mean() * 100, 1), lose=round((g.m_end < 1).mean() * 100, 1), med=round(g.m_end.median(), 2))
al = A.index == A.index; M20 = (A.amt6 >= 20) & (A.amt6 >= 1.5 * A.amt6p)
amt = pd.DataFrame([s(A, al, 'ALL', '전체'), s(A, A.c2, 'CNT', '[건수] 공급계약 증가'), s(A, M20, 'AMT', '[매출 대비] 6개월 계약 ≥ 매출 20%, 1년 전의 1.5배↑'),
    s(A, (A.amt6 >= 50) & (A.amt6 >= 1.5 * A.amt6p), 'AMT50', '[매출 대비] ≥ 매출 50%, 1.5배↑'), s(A, M20 & (A.cnt6 == 1), 'AMT1', '[매출 대비] 그중 한 건짜리 대형계약'),
    s(A, (A.amt6_mcap >= 1) & (A.abs6 >= 1.5 * A.abs6p) & A.nc, 'MCAP', '[시총 대비] 6개월 계약 ≥ 시총, 1.5배↑ (건설 제외)'),
    s(A, A.sig, 'SIG', '[건수] PSR≤0.5 + 공급계약 증가 (건설 제외)'), s(A, M20 & A.low & A.nc, 'AMTSIG', '[매출 대비] PSR≤0.5 + 매출 20%↑ 증가 (건설 제외)'),
    s(A, M20 & A.low & ~A.nc, 'AMTCON', '[매출 대비] PSR≤0.5 + 매출 20%↑ 증가 (건설만)')])
amt.to_csv(f'{W}/csv/amount_sig.csv', index=False)
U = A[A.sig]; B = A[A.c2 & A.nc]; rows = []
for key, lab, f in [('BASE', '기본', lambda u: u.index == u.index), ('LONG', '2년 넘는 장기계약 위주', lambda u: u.long_sh >= 0.5), ('CONC', '한 건이 70%↑ (쏠림)', lambda u: u.top_sh >= 0.7),
                    ('SMALL', '시총 1천억 미만', lambda u: u.mcap < 1000), ('BIG', '시총 3천억↑', lambda u: u.mcap >= 3000), ('LOSS', '신호 시점 영업적자', lambda u: u.op_loss == True),
                    ('DEBT', '부채비율 200%↑', lambda u: u.debt >= 2), ('EXP', '계약 절반↑ 해외', lambda u: u.exp6 / u.amt6.replace(0, np.nan) >= 0.5)]:
    a = s(U, f(U), key, lab); b = s(B, f(B), key, lab)
    rows.append(dict(key=key, label=lab, sig_n=a['n'], sig_tb5=a['tb5'], sig_lose=a['lose'], all_n=b['n'], all_tb5=b['tb5'], all_lose=b['lose']))
pd.DataFrame(rows).to_csv(f'{W}/csv/risk_factors.csv', index=False)
L = A[A.sig & (A.m_end < 1)].copy(); head = {'디스플레이', '화학', '자동차', '소프트웨어'}
causes = pd.DataFrame([dict(key='IND', label='업황이 꺾인 업종 (디스플레이·화학·자동차·소프트웨어)', share=round(L.sector.isin(head).mean() * 100)),
    dict(key='EARN', label='이후 영업이익이 줄거나 적자 전환 (2024년 기준)', share=round(((L.op_conv < 1) | (L.op_24 <= 0)).mean() * 100)),
    dict(key='SMALL', label='시총 1천억 미만 소형주', share=round((L.mcap < 1000).mean() * 100)),
    dict(key='LOSS', label='신호 시점에 이미 영업적자', share=round((L.op_loss == True).mean() * 100)),
    dict(key='CONC', label='계약 한 건에 쏠림 (70%↑)', share=round((L.top_sh >= 0.7).mean() * 100)),
    dict(key='CANCEL', label='이후 2년 안에 계약 해지 공시', share=round((L.can_after > 0).mean() * 100))])
causes.to_csv(f'{W}/csv/loser_causes.csv', index=False)
order = ['5배 이상', '2~5배', '1~2배', '손실']
prof = U.groupby('grp').agg(n=('code', 'size'), mcap=('mcap', 'median'), op_conv=('op_conv', 'median'), long_sh=('long_sh', 'mean'), top_sh=('top_sh', 'mean'), op_loss=('op_loss', 'mean'), m_peak=('m_peak', 'median')).loc[order].reset_index()
for c in ['long_sh', 'top_sh']: prof[c] = (prof[c] * 100).round(0)
prof['op_loss'] = (prof.op_loss.astype(float) * 100).round(0); prof.round(2).to_csv(f'{W}/csv/outcome_profile.csv', index=False)
ref = []
for per, lab, V in [('ALL', '8개 시점 전체', A), ('EARLY', '앞 4개 시점 (2020~21)', A[A.date < '20220101']), ('LATE', '뒤 4개 시점 (2022~23)', A[A.date >= '20220101'])]:
    for k, l2, m in [('SIG', '신호', V.sig), ('CLEAN', '신호 + 리스크 3개 제외', V.sig & V.clean), ('RISK', '신호 중 리스크 해당', V.sig & ~V.clean), ('LONG', '신호 + 리스크 제외 + 장기계약 위주', V.sig & V.clean & (V.long_sh >= 0.5))]:
        d = s(V, m, f'{per}|{k}', l2); d['period'] = lab; ref.append(d)
pd.DataFrame(ref).to_csv(f'{W}/csv/refined.csv', index=False)
Lt = L[['date', 'name', 'sector', 'mcap', 'op_fy', 'op_24', 'm_peak', 'm_end']].copy(); Lt['key'] = Lt.name + '|' + Lt.date
Lt['date'] = Lt.date.str[:4] + '.' + Lt.date.str[4:6]
for c in ['mcap', 'op_fy', 'op_24']: Lt[c] = Lt[c].round(0)
Lt.round(2).sort_values('m_end').to_csv(f'{W}/csv/losers.csv', index=False)
# 현재 후보 리스크 표시
N = pd.read_csv(f'{S}/v3/csv/now.csv', dtype={'code': str})
w = X[(X.dt > '20260509') & (X.dt <= '20261109')]
def agg(d):
    a = d.ratio_f.fillna(0); t = a.sum()
    return pd.Series(dict(amt=round(t, 1), top_sh=round(a.max() / t * 100) if t > 0 else np.nan, long_sh=round((a * (d.dur > 2)).sum() / t * 100) if t > 0 else np.nan))
N = N.merge(w.groupby('code').apply(agg), left_on='code', right_index=True, how='left')
def flags(r):
    f = [x for x, c in [('소형주', r.mcap_eok < 1000), ('영업적자', r.op <= 0), ('한 건 쏠림', r.top_sh >= 70)] if c]
    return ', '.join(f) if f else '없음'
N['risk'] = N.apply(flags, axis=1); N['long'] = np.where(N.long_sh >= 50, '장기 위주', '—')
N.sort_values(['risk', 'mcap_eok'], ascending=[True, False]).to_csv(f'{W}/csv/now2.csv', index=False)
print(amt.to_string()); print(pd.read_csv(f'{W}/csv/risk_factors.csv').to_string()); print(causes.to_string()); print(prof.to_string()); print(pd.DataFrame(ref).to_string())
print(N[['name', 'mcap_eok', 'risk', 'long', 'long_sh', 'top_sh']].to_string())
