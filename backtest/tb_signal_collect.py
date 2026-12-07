"""
업종 순풍 사전신호 검증 — 원천데이터 수집
1) DART 공시목록(list.json, 거래소공시 I) 월별 전수 → 보고서명에 '공급계약'이 든 것만 저장
   derived/tb_cache/contracts/{YYYYMM}.json
2) DART 다중회사 주요계정 분기·반기 보고서 (2020~2023, 11013·11014·11012) 
   derived/tb_cache/dart_multi_{FY}_{reprt}_{batch}.json
사용: python backtest/tb_signal_collect.py contracts | quarterly
"""
import json, os, sys, time, datetime as dt
from concurrent.futures import ThreadPoolExecutor
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import requests
from fin_utils import get_env
KEY = get_env('DART_API_KEY'); API = 'https://opendart.fss.or.kr/api'
C = 'derived/tb_cache'; CD = f'{C}/contracts'; os.makedirs(CD, exist_ok=True)

def get(url, params, tries=4):
    for a in range(tries):
        try:
            j = requests.get(url, params=dict(crtfc_key=KEY, **params), timeout=60).json()
            if j.get('status') in ('000', '013'): return j
            if j.get('status') == '020': raise SystemExit('DART 한도 초과')
            time.sleep(2 + a * 3)
        except SystemExit: raise
        except Exception: time.sleep(2 + a * 3)
    raise RuntimeError(f'DART 실패 {params}')

def month(ym):
    p = f'{CD}/{ym}.json'
    if os.path.exists(p): return
    y, m = int(ym[:4]), int(ym[4:])
    last = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).day
    out, page, total = [], 1, 1
    while page <= total:
        j = get(f'{API}/list.json', dict(bgn_de=f'{ym}01', end_de=f'{ym}{last:02d}', pblntf_ty='I', page_count=100, page_no=page))
        total = j.get('total_page', 0) or 0
        out += [[r['rcept_dt'], r['stock_code'], r['corp_code'], r['corp_name'], r['report_nm'], r['rcept_no']]
                for r in j.get('list', []) if '공급계약' in r['report_nm']]
        page += 1
    json.dump(out, open(p + '.tmp', 'w', encoding='utf-8'), ensure_ascii=False); os.replace(p + '.tmp', p)
    print(ym, total, len(out), flush=True)

def contracts():
    yms = [f'{y}{m:02d}' for y in range(2018, 2026) for m in range(1, 13) if f'{y}{m:02d}' >= '201807']
    with ThreadPoolExecutor(6) as ex: list(ex.map(month, yms))
    print('contracts done', flush=True)

def quarterly():
    corps = sorted(set(json.load(open(f'{C}/corp_map.json'))['map'].values()))
    jobs = [(fy, rc, i) for fy in (2020, 2021, 2022, 2023) for rc in ('11013', '11012', '11014') for i in range(0, len(corps), 100)]
    def one(job):
        fy, rc, i = job; p = f'{C}/dart_multi_{fy}_{rc}_{i//100:03d}.json'
        if os.path.exists(p): return
        j = get(f'{API}/fnlttMultiAcnt.json', dict(corp_code=','.join(corps[i:i+100]), bsns_year=str(fy), reprt_code=rc))
        json.dump(j.get('list', []), open(p, 'w', encoding='utf-8'), ensure_ascii=False)
    with ThreadPoolExecutor(3) as ex: list(ex.map(one, jobs))
    print('quarterly done', len(jobs), flush=True)

if __name__ == '__main__':
    if 'quarterly' in sys.argv: quarterly()
    if 'contracts' in sys.argv: contracts()
