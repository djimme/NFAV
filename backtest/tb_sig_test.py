import sys, numpy as np, pandas as pd
from scipy.stats import spearmanr
S = sys.argv[1]; V = f'{S}/v3'
D = pd.read_pickle(f'{V}/stocks.pkl'); D = D[D.sector.notna()].copy()
D['op_up'] = np.where(D.op_now.notna() & D.op_prev.notna(), (D.op_now > D.op_prev).astype(float), np.nan)
D['con_up'] = np.sign(D.con_now - D.con_prev)
def agg(g):
    o = g.dropna(subset=['op_now', 'op_prev'])
    sp = o.op_prev.abs().sum()
    return pd.Series(dict(
        n=len(g),
        con_g=np.log((g.con_now.sum() + 3) / (g.con_prev.sum() + 3)),
        con_g12=np.log((g.con_12.sum() + 3) / (g.con_12p.sum() + 3)),
        con_breadth=g.con_up.mean(),
        con_per=g.con_now.sum() / len(g),
        op_g=(o.op_now.sum() - o.op_prev.sum()) / sp if sp > 0 else np.nan,
        op_breadth=o.op_up.mean(),
        mom6=g.mom6.median(),
        y_tb5=g.tb5_end.mean(), y_tb10=g.tb10_end.mean(), y_med24=g.m_24.median(), y_x3_24=g.x3_24.mean()))
I = D.groupby(['date', 'sector']).apply(agg).reset_index()
I = I[I.n >= 10].copy()
SIG = ['con_g', 'con_g12', 'con_breadth', 'op_g', 'op_breadth', 'mom6']
I['combo'] = I.groupby('date')[['con_breadth', 'op_breadth']].rank(pct=True).mean(axis=1)
SIG.append('combo')
I.to_pickle(f'{V}/industry.pkl')
pd.set_option('display.width', 250)
# A) 시점별 순위상관
out = []
for s in SIG:
    for y in ['y_med24', 'y_tb5', 'y_x3_24']:
        rs = [spearmanr(g[s], g[y], nan_policy='omit')[0] for _, g in I.groupby('date')]
        out.append(dict(signal=s, outcome=y, mean_rho=np.nanmean(rs), pos=sum(r > 0 for r in rs), dates=len(rs), rhos=[round(r, 2) for r in rs]))
A = pd.DataFrame(out); print(A.round(3).to_string())
A.to_pickle(f'{V}/rank_corr.pkl')
# B) 상위 5개 업종 vs 나머지 (종목 단위, 시점 합산)
rows = []
for s in SIG:
    top = I.sort_values(s, ascending=False).groupby('date').head(5)[['date', 'sector']]
    T = D.merge(top.assign(top=True), on=['date', 'sector'], how='left'); T['top'] = T['top'].fillna(False).astype(bool)
    for flag, g in T.groupby('top'):
        rows.append(dict(signal=s, group='상위5업종' if flag else '나머지', n=len(g), tb5=g.tb5_end.mean(), tb10=g.tb10_end.mean(),
                         x3_24=g.x3_24.mean(), med24=g.m_24.median(), lose24=(g.m_24 < 1).mean()))
    # 저PSR 결합
    for nm, m in [('상위5업종+PSR≤0.5', T.top & (T.psr <= 0.5)), ('전체 PSR≤0.5', T.psr <= 0.5)]:
        g = T[m]; rows.append(dict(signal=s, group=nm, n=len(g), tb5=g.tb5_end.mean(), tb10=g.tb10_end.mean(), x3_24=g.x3_24.mean(), med24=g.m_24.median(), lose24=(g.m_24 < 1).mean()))
B = pd.DataFrame(rows); print(B.round(3).to_string()); B.to_pickle(f'{V}/topk.pkl')
