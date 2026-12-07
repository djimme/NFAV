# 사용: python tb_sig_build.py <작업폴더> — 작업폴더/v3 에 signal_pack.json·sector_map, 작업폴더/data/derived/tb_cache 에 krx_pack·dart_pack·corp_map, 작업폴더/nv 에 수정주가 필요
"""업종 순풍 사전신호 — 시점별 종목·업종 데이터셋 (point-in-time)"""
import json, os, sys, bisect, datetime as dt
import numpy as np, pandas as pd
S = sys.argv[1]; V = f'{S}/v3'
sm = pd.read_excel(f'{V}/sector_map_2026_11_18.xlsx', sheet_name='종목분류', dtype=str).set_index('종목코드')['WI26분야'].to_dict()
k = json.load(open(f'{S}/data/derived/tb_cache/krx_pack.json')); px = k['px']; kd = k['dates']
pack = json.load(open(f'{V}/signal_pack.json'))
dp = json.load(open(f'{S}/data/derived/tb_cache/dart_pack.json'))
cm = json.load(open(f'{S}/data/derived/tb_cache/corp_map.json'))['map']; c2s = {}
for s_, c_ in cm.items(): c2s.setdefault(c_, s_)
END = '20251230'
DATES = [('20200520', 2020, '11013'), ('20201120', 2020, '11014'), ('20210520', 2021, '11013'), ('20211119', 2021, '11014'),
         ('20220520', 2022, '11013'), ('20221118', 2022, '11014'), ('20230519', 2023, '11013'), ('20231120', 2023, '11014')]
num = lambda s: float(str(s).replace(',', '')) if str(s).replace(',', '').lstrip('-').replace('.', '').isdigit() else np.nan

nv = {}
def ser(c):
    if c not in nv:
        p = f'{S}/nv/{c}.json'; s = json.load(open(p)) if os.path.exists(p) else []
        nv[c] = ([r[0] for r in s], [r[1] for r in s])
    return nv[c]
def px_on(c, d):
    ds, ps = ser(c); i = bisect.bisect_right(ds, d) - 1
    return (ps[i], ds[i]) if i >= 0 else (np.nan, None)
def addm(d, m):
    t = dt.datetime.strptime(d, '%Y%m%d'); y, mm = divmod(t.month - 1 + m, 12)
    return dt.date(t.year + y, mm + 1, min(t.day, 28)).strftime('%Y%m%d')

# 분기 YTD 영업이익 (CFS 우선)
q = {}
for corp, sc, fy, rc, fs, ac, th, tha, fr, fra, rn in pack['quarterly']:
    if ac not in ('영업이익', '매출액'): continue
    cur = num(tha) if num(tha) == num(tha) else num(th); prev = num(fra) if num(fra) == num(fra) else num(fr)
    q.setdefault((corp, int(fy), rc), {}).setdefault(fs, {})[ac] = (cur, prev, rn[:8])
# 연간 매출(직전 사업연도) — PSR용
ann = {}
for corp, sc, fy, fs, ac, th, fr, bf, rc in dp:
    if ac == '매출액': ann.setdefault((corp, int(fy)), {})[fs] = num(th)
# 공급계약 (정정·해지 제외)
con = pd.DataFrame(pack['contracts'], columns=['dt', 'code', 'corp', 'name', 'rpt', 'rcept'])
con = con[~con.rpt.str.contains('정정|해지|철회') & (con.code != '')]
con_by = {c: sorted(g.dt.tolist()) for c, g in con.groupby('code')}
def ncon(c, a, b):
    ds = con_by.get(c, []); return bisect.bisect_right(ds, b) - bisect.bisect_right(ds, a)

rows = []
for d, fy, rc in DATES:
    mkey = d[:6] + '01'; snap = kd.get(mkey)
    for c, v in px.items():
        if not snap or snap not in v['p'] or c[-1] != '0' or '스팩' in v['n']: continue
        p0, pd0 = px_on(c, d)
        if pd0 is None or (dt.datetime.strptime(d, '%Y%m%d') - dt.datetime.strptime(pd0, '%Y%m%d')).days > 10: continue
        cl, mcap, sh, tv = v['p'][snap]; psnap = px_on(c, snap)[0]
        mcap_d = mcap / 1e8 * (p0 / psnap) if psnap == psnap and psnap > 0 else mcap / 1e8
        ds, ps = ser(c); last = ds[-1]
        pend = px_on(c, END)[0]; p24 = px_on(c, addm(d, 24))[0]; p6b = px_on(c, addm(d, -6))
        seg = ps[bisect.bisect_left(ds, d): bisect.bisect_right(ds, END)]
        corp = cm.get(c)
        r = dict(date=d, code=c, name=v['n'], sector=sm.get(c), mcap=mcap_d, p0=p0,
                 m_end=pend / p0, m_24=p24 / p0, m_peak=max(seg) / p0 if seg else np.nan, delisted=last < END,
                 mom6=p0 / p6b[0] - 1 if p6b[1] and ds[0] <= addm(d, -6) else np.nan)
        qq = q.get((corp, fy, rc)) if corp else None
        if qq:
            f = qq['CFS'] if qq.get('CFS', {}).get('영업이익') else qq.get('OFS', {})
            if f.get('영업이익'):
                r['op_now'], r['op_prev'], r['op_rcept'] = f['영업이익']
                r['op_late'] = r['op_rcept'] > d
        a = ann.get((corp, fy - 1), {}) if corp else {}
        s_ = a.get('CFS') if a.get('CFS') == a.get('CFS') and a.get('CFS') else a.get('OFS')
        r['psr'] = mcap_d / (s_ / 1e8) if s_ and s_ == s_ and s_ > 0 else np.nan
        r['con_now'] = ncon(c, addm(d, -6), d); r['con_prev'] = ncon(c, addm(d, -18), addm(d, -12))
        r['con_12'] = ncon(c, addm(d, -12), d); r['con_12p'] = ncon(c, addm(d, -24), addm(d, -12))
        rows.append(r)
D = pd.DataFrame(rows)
D['tb5_end'] = D.m_end >= 5; D['tb10_end'] = D.m_end >= 10; D['x3_24'] = D.m_24 >= 3
D.to_pickle(f'{V}/stocks.pkl')
print(D.groupby('date').agg(n=('code', 'size'), sec=('sector', lambda s: s.notna().mean()), op=('op_now', lambda s: s.notna().mean()),
      psr=('psr', lambda s: s.notna().mean()), con=('con_now', 'sum'), tb5=('tb5_end', 'sum'), tb10=('tb10_end', 'sum'), med24=('m_24', 'median')))
