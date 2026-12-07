import json, bisect, sys, numpy as np, pandas as pd
S = sys.argv[1]; W = f'{S}/c9'
C = json.load(open(f'{W}/cand9.json'))
NAMES = {'083650': '비에이치아이', '237690': '에스티팜', '099320': '쎄트렉아이', '432720': '퀄리타스반도체', '062040': '산일전기', '214450': '파마리서치', '257720': '실리콘투', '011790': 'SKC', '108490': '로보티즈'}
num = lambda s: float(str(s).replace(',', '')) if str(s).replace(',', '').lstrip('-').replace('.', '').isdigit() else np.nan
F = {}
for key, rows in C['fin'].items():
    for r in rows:
        F.setdefault((r['stock_code'], key), {}).setdefault(r['fs_div'], {})[r['account_nm']] = (num(r.get('thstrm_amount')), num(r.get('thstrm_add_amount')), num(r.get('frmtrm_amount')), num(r.get('frmtrm_add_amount')))
def g(code, key, acct, i=0):
    d = F.get((code, key), {}); f = d.get('CFS') if d.get('CFS', {}).get(acct) else d.get('OFS', {})
    v = f.get(acct); return v[i] / 1e8 if v and v[i] == v[i] else np.nan
sm = pd.read_excel(f'{S}/v3/sector_map_2026_11_18.xlsx', sheet_name='종목분류', dtype=str).set_index('종목코드')['WI26분야'].to_dict()
cs = pd.read_excel(f'{S}/v3/consensus_2026_11.xlsx', dtype={'종목코드': str}).set_index('종목코드')
X = pd.read_pickle(f'{S}/v4/contracts_full.pkl')
tb59 = set(pd.read_pickle(f'{S}/v2/all.pkl').query('텐배거').종목코드)
peak59 = pd.read_pickle(f'{S}/v2/all.pkl').set_index('종목코드')
def rd(v, k=None):
    return np.nan if v != v else (round(v, k) if k is not None else round(v))
rows = []
for c, nm in NAMES.items():
    s = json.load(open(f'{W}/nv/{c}.json')); ds = [x[0] for x in s]; ps = [x[1] for x in s]
    def p(d): i = bisect.bisect_right(ds, d) - 1; return ps[i] if i >= 0 else np.nan
    first = ds[0]; p0 = p('20200319') if first <= '20200319' else ps[0]
    cur, curd = ps[-1], ds[-1]
    y26 = [(d, v) for d, v in s if d >= '20260101']; pk = max(y26, key=lambda x: x[1])
    allpk = max(s, key=lambda x: x[1])
    sn = C['snap'][c]; mc_snap = float(sn['MKTCAP']) / 1e8; cl_snap = float(sn['TDD_CLSPRC'])
    mcap = mc_snap * cur / cl_snap
    s25, s24, s23 = g(c, '2025_11011', '매출액'), g(c, '2024_11011', '매출액'), g(c, '2023_11011', '매출액')
    o25, o24, o23 = g(c, '2025_11011', '영업이익'), g(c, '2024_11011', '영업이익'), g(c, '2023_11011', '영업이익')
    eq25, li25 = g(c, '2025_11011', '자본총계'), g(c, '2025_11011', '부채총계')
    ys, ysp = g(c, '2026_11014', '매출액', 1), g(c, '2026_11014', '매출액', 3)
    yo, yop = g(c, '2026_11014', '영업이익', 1), g(c, '2026_11014', '영업이익', 3)
    ttm_s = s25 + ys - ysp if ys == ys and ysp == ysp else s25
    ttm_o = o25 + yo - yop if yo == yo and yop == yop else o25
    w = X[(X.code == c) & (X.dt > '20260602')]; wp = X[(X.code == c) & (X.dt > '20250602') & (X.dt <= '20251202')]
    a = w.ratio_f.fillna(0); tot = a.sum()
    r = dict(code=c, name=nm, sector=sm.get(c), market=sn['MKT_NM'], price=cur, price_date=curd, mcap=rd(mcap),
             since=('2020-03-19' if first <= '20200319' else f'상장 {first[:4]}.{first[4:6]}'), mult_since=rd(cur / p0, 1),
             peak26=pk[1], peak26_date=pk[0], dd_peak26=rd(cur / pk[1] - 1, 3), mom6=rd(cur / p(str(int(curd[:4]) - (1 if int(curd[4:6]) <= 6 else 0)) + f'{(int(curd[4:6]) - 6 - 1) % 12 + 1:02d}' + curd[6:]) - 1, 3),
             sales25=rd(s25), op25=rd(o25), opm25=rd(o25 / s25 * 100, 1) if s25 else np.nan, sales_g25=rd((s25 / s24 - 1) * 100, 1), op24=rd(o24), op23=rd(o23),
             ytd_sales=rd(ys), ytd_sales_g=rd((ys / ysp - 1) * 100, 1) if ysp else np.nan, ytd_op=rd(yo), ytd_op_prev=rd(yop), ytd_op_g=rd((yo / yop - 1) * 100, 1) if yop and yop > 0 else np.nan,
             ttm_sales=rd(ttm_s), ttm_op=rd(ttm_o), psr=rd(mcap / ttm_s, 2), psr25=rd(mcap / s25, 2), per_op=rd(mcap / ttm_o, 1) if ttm_o > 0 else np.nan,
             debt=rd(li25 / eq25 * 100) if eq25 > 0 else np.nan,
             con_n=len(w), con_n_prev=len(wp), con_amt=rd(tot, 1), con_top=rd(a.max() / tot * 100) if tot > 0 else np.nan,
             con_long=rd((a * (w.dur > 2)).sum() / tot * 100) if tot > 0 else np.nan, con_abs=rd(w.amount.fillna(0).sum() / 1e8),
             tb_covid=(c in tb59), covid_mult=rd(peak59.loc[c, '주가배수'], 1) if c in peak59.index else np.nan)
    if c in cs.index:
        x = cs.loc[c]
        for k_, col in [('est_now', '추정_영업이익_현재'), ('est_1m', '추정_영업이익_1개월전'), ('est_3m', '추정_영업이익_3개월전'), ('est_6m', '추정_영업이익_6개월전'), ('est_1y', '추정_영업이익_1년전')]:
            r[k_] = x.get(col)
        r['reports'] = x.get('리포트수'); r['e26'] = x.get('2026E_영업이익'); r['e27'] = x.get('2027E_영업이익'); r['e28'] = x.get('2028E_영업이익')
        r['rev3m'] = round((r['est_now'] / r['est_3m'] - 1) * 100, 1) if pd.notna(r.get('est_now')) and pd.notna(r.get('est_3m')) and r['est_3m'] > 0 else np.nan
        r['rev1y'] = round((r['est_now'] / r['est_1y'] - 1) * 100, 1) if pd.notna(r.get('est_now')) and pd.notna(r.get('est_1y')) and r['est_1y'] > 0 else np.nan
        r['fwd_per27'] = round(mcap / r['e27'], 1) if pd.notna(r.get('e27')) and r['e27'] > 0 else np.nan
    rows.append(r)
D = pd.DataFrame(rows)
D['R4'] = (D.psr <= 0.5) & D.debt.between(150, 500) & (D.opm25 <= 7) & (D.mcap >= 1000)
D['contract_sig'] = (D.con_n >= 2) & (D.con_n > D.con_n_prev)
D['risk'] = D.apply(lambda r: ', '.join([x for x, cnd in [('소형주', r.mcap < 1000), ('영업적자', r.ttm_op <= 0), ('계약 한 건 쏠림', r.con_top >= 70)] if cnd]) or '없음', axis=1)
D.to_pickle(f'{W}/cand.pkl')
pd.set_option('display.width', 250); pd.set_option('display.max_columns', 60)
print(D.T.to_string())
