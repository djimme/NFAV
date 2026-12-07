"""신호 종목의 성패 요인: 시점 정보(사전) + 사후 경로(이익·희석·계약해지·상장폐지)"""
import json, bisect, datetime as dt, sys
import numpy as np, pandas as pd
S = sys.argv[1]; V = f'{S}/v3'
D = pd.read_pickle(f'{V}/stocks.pkl'); D = D[D.sector.notna()].copy()
k = json.load(open(f'{S}/data/derived/tb_cache/krx_pack.json')); px = k['px']; kd = k['dates']
dp = json.load(open(f'{S}/data/derived/tb_cache/dart_pack.json'))
cm = json.load(open(f'{S}/data/derived/tb_cache/corp_map.json'))['map']
num = lambda s: float(str(s).replace(',', '')) if str(s).replace(',', '').lstrip('-').replace('.', '').isdigit() else np.nan
fin = {}
for corp, sc, fy, fs, ac, th, fr, bf, rc in dp:
    fin.setdefault((corp, int(fy)), {}).setdefault(fs, {})[ac] = num(th)
def F(corp, fy):
    d = fin.get((corp, fy), {}); return d.get('CFS') if d.get('CFS', {}).get('자본총계') else d.get('OFS', {})
P = json.load(open(f'{V}/signal_pack.json')); C = json.load(open(f'{V}/contracts_2024_2026.json'))
con = pd.DataFrame(P['contracts'] + C, columns=['dt', 'code', 'corp', 'name', 'rpt', 'rcept']).drop_duplicates('rcept')
cancel = con[con.rpt.str.contains('해지')]; cby = {c: sorted(g.dt) for c, g in cancel.groupby('code')}
def ncan(c, a, b): ds = cby.get(c, []); return bisect.bisect_right(ds, b) - bisect.bisect_right(ds, a)
def addm(d, m):
    t = dt.datetime.strptime(d, '%Y%m%d'); y, mm = divmod(t.month - 1 + m, 12)
    return dt.date(t.year + y, mm + 1, min(t.day, 28)).strftime('%Y%m%d')
months = sorted(v for v in kd.values() if v)
def shares(c, d):
    p = px.get(c, {}).get('p', {}); ds = [m for m in months if m <= d and m in p]
    return p[ds[-1]][2] if ds else np.nan
ind = pd.read_excel(f'{S}/data/corpCode/corplist_merged_202604.xlsx', dtype=str).set_index('scode')['industry'].to_dict()
fy_of = lambda d: int(d[:4]) - 1
out = []
for _, r in D.iterrows():
    corp = cm.get(r.code); f0 = F(corp, fy_of(r.date)) if corp else {}; f24 = F(corp, 2024) if corp else {}
    eq, li, sa, op = [f0.get(a, np.nan) for a in ('자본총계', '부채총계', '매출액', '영업이익')]
    s0, s1 = shares(r.code, r.date), shares(r.code, '20251230')
    out.append(dict(debt=li / eq if eq and eq > 0 else np.nan, opm=op / sa if sa and sa > 0 else np.nan, equity_neg=(eq <= 0) if eq == eq else np.nan,
                    op_fy=op / 1e8 if op == op else np.nan, op_24=f24.get('영업이익', np.nan) / 1e8 if f24 else np.nan,
                    sales_fy=sa / 1e8 if sa == sa else np.nan, sales_24=f24.get('매출액', np.nan) / 1e8 if f24 else np.nan,
                    holding=('지주' in str(ind.get(r.code, '')) or '기타 금융' in str(ind.get(r.code, '')) or '홀딩스' in r['name']),
                    can_before=ncan(r.code, addm(r.date, -12), r.date), can_after=ncan(r.code, r.date, addm(r.date, 24)),
                    dil=s1 / s0 - 1 if s0 and s0 > 0 and s1 == s1 else np.nan))
R = pd.concat([D.reset_index(drop=True), pd.DataFrame(out)], axis=1)
R['cr2'] = (R.con_now >= 2) & (R.con_now > R.con_prev); R['low'] = R.psr <= 0.5; R['nc'] = R.sector != '건설'
R['sig'] = R.cr2 & R.low & R.nc
R['op_rise'] = R.op_now > R.op_prev; R['op_loss'] = R.op_now <= 0
R['op_conv'] = np.where(R.op_fy > 0, R.op_24 / R.op_fy, np.where(R.op_24 > 0, 99, np.nan))
R['grp'] = np.select([R.m_end >= 5, R.m_end >= 2, R.m_end >= 1], ['5배 이상', '2~5배', '1~2배'], '손실')
R.to_pickle(f'{V}/risk.pkl'); print(R.sig.sum(), R[R.sig].grp.value_counts().to_dict())
