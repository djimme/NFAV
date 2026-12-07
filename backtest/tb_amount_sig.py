"""매출 대비 계약금액 신호: 시점별 직전 6·12개월 계약금액 합(최근 매출 대비 %)과 1년 전 같은 기간 비교"""
import json, bisect, datetime as dt, sys, re
import numpy as np, pandas as pd
S = sys.argv[1]; V3 = f'{S}/v3'; W = f'{S}/v4'
R = pd.read_pickle(f'{V3}/risk2.pkl')
P = json.load(open(f'{V3}/signal_pack.json')); C = json.load(open(f'{V3}/contracts_2024_2026.json'))
con = pd.DataFrame(P['contracts'] + C, columns=['dt', 'code', 'corp', 'name', 'rpt', 'rcept']).drop_duplicates('rcept')
con = con[~con.rpt.str.contains('정정|해지|철회') & (con.code != '') & con.rpt.str.contains('단일판매') & con.rpt.str.contains('공급계약체결')]
docs = pd.read_pickle(f'{W}/docs_parsed.pkl')
X = con.merge(docs, on='rcept', how='left')
X['ratio_f'] = X.ratio_f.where(X.ratio_f.between(0, 5000))
dom = re.compile(r'국내|대한민국|한국|서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청|충북|충남|전라|전북|전남|경상|경북|경남|제주|시$|군$|구$|도$')
X['export'] = X.region.fillna('').map(lambda s: bool(s) and s not in ('-', '') and not dom.search(s))
X['related'] = X.rel.fillna('').str.contains('계열|관계회사|종속|최대주주|자회사|모회사|특수관계')
def yrs(r):
    try: return (dt.date.fromisoformat(r.end[:10]) - dt.date.fromisoformat(r.start[:10])).days / 365
    except Exception: return np.nan
X['dur'] = X.apply(yrs, axis=1)
X.to_pickle(f'{W}/contracts_full.pkl')
by = {c: g.sort_values('dt') for c, g in X.groupby('code')}
def addm(d, m):
    t = dt.datetime.strptime(d, '%Y%m%d'); y, mm = divmod(t.month - 1 + m, 12)
    return dt.date(t.year + y, mm + 1, min(t.day, 28)).strftime('%Y%m%d')
def win(c, a, b):
    g = by.get(c)
    if g is None: return g
    return g[(g.dt > a) & (g.dt <= b)]
feat = []
for _, r in R.iterrows():
    d = r.date; f = {}
    for nm, (a, b) in {'6': (addm(d, -6), d), '6p': (addm(d, -18), addm(d, -12)), '12': (addm(d, -12), d), '12p': (addm(d, -24), addm(d, -12))}.items():
        g = win(r.code, a, b)
        f[f'amt{nm}'] = 0.0 if g is None else float(g.ratio_f.fillna(0).sum())
        f[f'cnt{nm}'] = 0 if g is None else int(len(g))
        if nm == '6':
            f['amt6_max'] = 0.0 if g is None or g.ratio_f.notna().sum() == 0 else float(g.ratio_f.max())
            f['amt6_missing'] = 0 if g is None else int(g.ratio_f.isna().sum())
            f['exp6'] = 0.0 if g is None or len(g) == 0 else float((g.ratio_f.fillna(0) * g.export).sum())
            f['rel6'] = 0.0 if g is None or len(g) == 0 else float((g.ratio_f.fillna(0) * g.related).sum())
            f['long6'] = 0.0 if g is None or len(g) == 0 else float((g.ratio_f.fillna(0) * (g.dur > 2)).sum())
    feat.append(f)
A = pd.concat([R.reset_index(drop=True), pd.DataFrame(feat)], axis=1)
A.to_pickle(f'{W}/amount_ds.pkl'); print(len(A), (A.amt6 > 0).mean().round(3))
