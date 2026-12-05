"""
DART 기업 팩 — 기업분석 스킬에 넣을 '숫자'를 API로 미리 뽑아 둔다 (2026-12-05)

왜 필요한가 (8월 설계초안 vs 12/4 PDF 방식 비교의 결론):
  - 사업보고서 PDF·쪽번호 텍스트(dartReport.py)는 서술·해자·리스크처럼 '글'을 쪽 출처와 함께 읽는 데 좋다.
  - 5년 재무·FCF·배당·자사주·주식수·최대주주처럼 '숫자'는 OpenAPI 값이 정확하고, 스킬 규칙(계산은 코드로)에 맞다.
    PDF 3개를 읽어 표를 옮겨 적는 것보다 빠르고 틀릴 여지가 적다.
  → 숫자는 팩(이 파일), 글은 PDF 텍스트. 설계초안의 '팩'과 '배치' 중 남길 가치가 있는 부분만 구현했다.

출력: E:\\Investment\\gen\\{회사명}\\DART공시\\DART팩_FY{연도}.md  (+ 같은 이름 .json)
  ① 기업개황  ② 핵심 재무 5년(억원, YoY, 영업이익률, FCF = 영업활동현금흐름 − 유형·무형자산 취득, 순차입금)
  ③ 배당 3년  ④ 주식 총수·자기주식 3년(주식수가 실제로 줄었나)  ⑤ 최대주주  ⑥ 원문 쪽 찾기(.txt 목차)
  - 연도별 값은 그 해 사업보고서의 당기 값(공시 당시 값). 연결(CFS) 우선, 없으면 별도(OFS).
  - 응답은 derived/dart_cache 에 캐시한다(dartFinance 와 같은 캐시 — NFAV 수집분을 그대로 재사용).
  - 금융업은 매출·영업이익 계정이 달라 빈칸('확인 필요')이 생길 수 있다.

사용 예:
  python dartPack.py 삼성전기                       # 사업보고서 PDF(3개년)도 없으면 받고, 팩 생성
  python dartPack.py 005930 000660 --no-report      # 팩만
  python dartPack.py --result latest --top 10       # 최신 전략 결과(종합랭킹) 상위 10종목 일괄 준비
  python dartPack.py --result latest --sheet NFAV --top 5

Public API:
  build_pack(query, fetch_report=True) : 팩 경로(.md)
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import time

import requests

from dartFinance import API, CACHE_DIR, _key, fetch_statement, parseBalance
from dartIncome import company_info
from dartRatio import fetch_shares
import dartReport as R

ACC = {  # 지표: (재무제표 구분, [account_id], [계정명 일부])
    '매출액': (('IS', 'CIS'), ['ifrs-full_Revenue'], ['매출액', '영업수익']),
    '영업이익': (('IS', 'CIS'), ['dart_OperatingIncomeLoss'], ['영업이익']),
    '당기순이익': (('IS', 'CIS'), ['ifrs-full_ProfitLoss'], ['당기순이익']),
    '지배주주순이익': (('IS', 'CIS'), ['ifrs-full_ProfitLossAttributableToOwnersOfParent'], ['지배기업']),
    '영업활동현금흐름': (('CF',), ['ifrs-full_CashFlowsFromUsedInOperatingActivities'], ['영업활동현금흐름', '영업활동순현금흐름', '영업활동으로']),
    '유형자산취득': (('CF',), ['ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities',
                           'ifrs-full_PurchaseOfPropertyPlantAndEquipment'], ['유형자산의 취득', '유형자산의취득']),
    '무형자산취득': (('CF',), ['ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities',
                           'ifrs-full_PurchaseOfIntangibleAssets'], ['무형자산의 취득', '무형자산의취득']),
}
TOC_KEYS = ['사업의 개요', '주요 제품', '원재료', '매출 및 수주', '요약재무정보', '연결 손익계산서', '연결 현금흐름표',
            '부문', '배당', '주식의 총수', '최대주주', '경영진단', '임원', '위험관리']


def _won(v):
    try:
        return float(str(v).replace(',', ''))
    except (TypeError, ValueError):
        return None


def _pick(rows, key):
    sj, ids, names = ACC[key]
    rows = [r for r in rows if r.get('sj_div') in sj]
    for r in rows:
        if r.get('account_id') in ids and _won(r.get('thstrm_amount')) is not None:
            return _won(r['thstrm_amount'])
    for r in rows:
        nm = re.sub(r'\s', '', r.get('account_nm', ''))
        if any(re.sub(r'\s', '', n) in nm for n in names) and _won(r.get('thstrm_amount')) is not None:
            return _won(r['thstrm_amount'])
    return None


def _cached(endpoint, corp, year):
    path = os.path.join(CACHE_DIR, f'{corp}_{year}_11011_{endpoint}.json')
    if os.path.exists(path):
        return json.load(open(path, encoding='utf-8'))
    j = requests.get(f'{API}/{endpoint}.json', timeout=60, params=dict(
        crtfc_key=_key(), corp_code=corp, bsns_year=str(year), reprt_code='11011')).json()
    if j.get('status') not in ('000', '013'):
        raise RuntimeError(f"DART {endpoint} {j.get('status')} {j.get('message')}")
    json.dump(j, open(path, 'w', encoding='utf-8'), ensure_ascii=False)
    time.sleep(0.2)
    return j


def financials(corp, fy, n=5):
    """연도별 핵심 재무 (억원). 각 연도 사업보고서의 당기 값."""
    out = {}
    for y in range(fy - n + 1, fy + 1):
        rows, fs = None, None
        for fs_try in ('CFS', 'OFS'):
            j = fetch_statement(corp, y, '11011', fs_try)
            if j.get('status') == '000' and j.get('list'):
                rows, fs = j['list'], fs_try
                break
        if not rows:
            continue
        d = {k: _pick(rows, k) for k in ACC}
        d = {k: (v / 1e8 if v is not None else None) for k, v in d.items()}
        if d['지배주주순이익'] is None and d['당기순이익'] is not None:   # 비지배지분이 없어 지배 구분을 안 한 회사
            d['지배주주순이익'], d['순이익_대체'] = d['당기순이익'], True
        b = parseBalance(rows)
        d.update(부채총계=b.get('부채총계'), 자본총계=b.get('자본총계'), 현금성자산=b.get('현금및현금성자산'),
                 이자부부채=b.get('이자부부채'), 연결구분=fs, 접수번호=rows[0].get('rcept_no'))
        capex = sum(v for v in (d['유형자산취득'], d['무형자산취득']) if v is not None)
        d['CapEx'] = capex if (d['유형자산취득'] is not None or d['무형자산취득'] is not None) else None
        d['FCF'] = d['영업활동현금흐름'] - d['CapEx'] if d['영업활동현금흐름'] is not None and d['CapEx'] is not None else None
        d['순차입금'] = d['이자부부채'] - d['현금성자산'] if d['이자부부채'] is not None and d['현금성자산'] is not None else None
        d['영업이익률'] = d['영업이익'] / d['매출액'] * 100 if d['영업이익'] is not None and d['매출액'] else None
        out[y] = d
    return out


def _fmt(v, pct=False):
    if v is None:
        return '확인 필요'
    return f'{v:,.1f}%' if pct else f'{v:,.0f}'


def _yoy(cur, prev):
    if cur is None or prev in (None, 0):
        return ''
    return f' ({(cur / prev - 1) * 100:+.0f}%)' if prev > 0 else ''


def _toc_pages(txt_path):
    if not txt_path or not os.path.exists(txt_path):
        return []
    lines = open(txt_path, encoding='utf-8').read().split('## 본문')[0].splitlines()
    return [ln for ln in lines if '→ p.' in ln and any(k in ln for k in TOC_KEYS)]


def build_pack(query, fetch_report=True, out=None):
    corp, name, code = R.find_corp(query)
    base = out or R._default_gen()
    folder = os.path.join(base, R._safe(name), 'DART공시')
    if fetch_report:
        R.run([code], ['사업'], 3, ['pdf'], out=base)
    reps = R.list_reports(corp, ['사업'])
    if not reps:
        raise RuntimeError(f'{name}: 사업보고서 없음')
    latest = reps[0]
    fy = int(re.search(r'\((\d{4})\.\d{2}\)', latest['report_nm']).group(1))
    fin = financials(corp, fy)
    info = company_info(corp) or {}
    alot = _cached('alotMatter', corp, fy).get('list', [])
    holders = _cached('hyslrSttus', corp, fy).get('list', [])
    tess = _cached('tesstkAcqsDspsSttus', corp, fy).get('list', [])
    shares = {}
    for y in range(fy - 2, fy + 1):
        rows = fetch_shares(corp, y).get('list', [])
        tot = next((r for r in rows if r.get('se') == '합계'), None) or next((r for r in rows if '보통주' in r.get('se', '')), None)
        if tot:
            shares[y] = dict(발행주식총수=_won(tot.get('istc_totqy')), 자기주식수=_won(tot.get('tesstk_co')),
                             유통주식수=_won(tot.get('distb_stock_co')))
    txts = sorted(glob.glob(os.path.join(folder, '*사업보고서*.txt')), reverse=True)
    txt = next((t for t in txts if latest['rcept_no'] in t), txts[0] if txts else None)

    os.makedirs(folder, exist_ok=True)
    stem = os.path.join(folder, f'DART팩_FY{fy}')
    url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={latest['rcept_no']}"
    L = [f'# DART 팩 — {name} ({code}) · FY{fy}',
         f'- 기준 보고서: {latest["report_nm"]} · 접수 {latest["rcept_dt"]} · {url}',
         f'- 생성: {dt.datetime.now(dt.timezone(dt.timedelta(hours=9))):%Y-%m-%d %H:%M} KST · dartPack.py · 값은 DART OpenAPI(각 연도 사업보고서 당기 값), 단위 억원',
         '- 출처 표기: 숫자는 `DART API · 사업보고서 FY{연도}(접수 {접수번호})`, 글은 같은 폴더 .txt 의 쪽(p.N)', '',
         '## ① 기업개황',
         f"- 대표이사 {info.get('ceo_nm', '확인 필요')} · 설립 {info.get('est_dt', '-')} · 결산월 {info.get('acc_mt', '-')}월 · "
         f"업종코드 {info.get('induty_code', '-')} · {info.get('hm_url', '')}", '',
         '## ② 핵심 재무 (억원, 괄호는 전년 대비)', '',
         '| 연도 | 매출액 | 영업이익 | 영업이익률 | 지배주주순이익 | 영업활동CF | CapEx | FCF | 이자부부채 | 현금성자산 | 순차입금 | 부채총계 | 구분 | 접수번호 |',
         '|---|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    ys = sorted(fin)
    for i, y in enumerate(ys):
        d, p = fin[y], fin.get(ys[i - 1]) if i else {}
        p = p or {}
        L.append(f"| {y} | {_fmt(d['매출액'])}{_yoy(d['매출액'], p.get('매출액'))} | {_fmt(d['영업이익'])}{_yoy(d['영업이익'], p.get('영업이익'))} "
                 f"| {_fmt(d['영업이익률'], True)} | {_fmt(d['지배주주순이익'])} | {_fmt(d['영업활동현금흐름'])} | {_fmt(d['CapEx'])} "
                 f"| {_fmt(d['FCF'])} | {_fmt(d['이자부부채'])} | {_fmt(d['현금성자산'])} | {_fmt(d['순차입금'])} | {_fmt(d['부채총계'])} "
                 f"| {d['연결구분']} | {d['접수번호']} |")
    L += ['', '- FCF = 영업활동현금흐름 − (유형자산 취득 + 무형자산 취득). 순차입금 = 이자부부채(차입금·사채·리스부채) − 현금및현금성자산.',
          '- 연도별 값은 그 해 보고서의 공시 당시 값이라, 다음 해 보고서의 재작성 값과 다를 수 있다.']
    alt = [y for y in ys if fin[y].get('순이익_대체')]
    if alt:
        L.append(f"- 지배주주순이익 칸: {', '.join(map(str, alt))}년은 지배·비지배 구분이 없어 당기순이익을 넣었다")
    gap = [y for y in ys if fin[y]['영업이익'] and fin[y]['FCF'] is not None and fin[y]['영업이익'] > 0 and fin[y]['FCF'] < 0.5 * fin[y]['영업이익']]
    if gap:
        L.append(f"- ⚠️ 영업이익 대비 FCF가 절반 미만인 해: {', '.join(map(str, gap))} — 투자 확대·운전자본 증가 여부를 원문에서 확인")
    L += ['', '## ③ 배당 (사업보고서 FY%d 「배당에 관한 사항」)' % fy, '', f'| 항목 | FY{fy} | FY{fy - 1} | FY{fy - 2} |', '|---|---|---|---|']
    for r in alot:
        if r.get('se') in ('주당 현금배당금(원)', '(연결)현금배당성향(%)', '현금배당수익률(%)', '현금배당금총액(백만원)') and r.get('stock_knd') in ('-', '보통주'):
            L.append(f"| {r['se']} | {r.get('thstrm', '-')} | {r.get('frmtrm', '-')} | {r.get('lwfr', '-')} |")
    L += ['', '## ④ 주식 수·자기주식 (주식수가 실제로 줄었나)', '', '| 연도 | 발행주식총수 | 자기주식수 | 유통주식수 |', '|---|---|---|---|']
    for y in sorted(shares):
        s = shares[y]
        L.append(f"| {y} | {_fmt(s['발행주식총수'])} | {_fmt(s['자기주식수'])} | {_fmt(s['유통주식수'])} |")
    for r in tess:
        if r.get('acqs_mth1') == '총계':
            L.append(f"- 자기주식 변동 FY{fy} ({r.get('stock_knd')}): 기초 {r.get('bsis_qy')} · 취득 {r.get('change_qy_acqs')} · "
                     f"처분 {r.get('change_qy_dsps')} · 소각 {r.get('change_qy_incnr')} · 기말 {r.get('trmend_qy')}")
    L += ['', '## ⑤ 최대주주 및 특수관계인 (보통주, 기말)', '']
    for r in holders:
        if r.get('stock_knd') == '보통주' and (r.get('nm') == '계' or _won(r.get('trmend_posesn_stock_qota_rt')) and _won(r.get('trmend_posesn_stock_qota_rt')) >= 0.5):
            L.append(f"- {r.get('nm')} ({r.get('relate', '합계')}) {r.get('trmend_posesn_stock_qota_rt')}%")
    L += ['', '## ⑥ 원문 쪽 찾기 (사업보고서 .txt 목차)', '']
    L += [f'- 텍스트: `{os.path.basename(txt)}`' if txt else '- 사업보고서 텍스트 없음 — `python dartReport.py {회사} -n 3` 실행']
    L += [f'  - {ln.strip()}' for ln in _toc_pages(txt)]
    md = '\n'.join(L) + '\n'
    open(stem + '.md', 'w', encoding='utf-8').write(md)
    json.dump(dict(company=name, code=code, corp=corp, fy=fy, report=latest, info=info, financials=fin,
                   shares=shares), open(stem + '.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1, default=str)
    return stem + '.md'


def from_result(path, sheet, top):
    import pandas as pd
    if path == 'latest':
        path = sorted(glob.glob(os.path.join('derived', 'agent_result_2*.xlsx')))[-1]
    df = pd.read_excel(path, sheet_name=sheet, dtype={'종목코드': str})
    return path, df['종목코드'].str.zfill(6).head(top).tolist()


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='DART 기업 팩(스킬용 숫자) 생성')
    ap.add_argument('queries', nargs='*', help='종목코드 또는 회사명')
    ap.add_argument('--result', help="전략 결과 엑셀 경로 또는 'latest'")
    ap.add_argument('--sheet', default='종합랭킹')
    ap.add_argument('--top', type=int, default=10)
    ap.add_argument('--no-report', action='store_true', help='사업보고서 PDF를 받지 않음')
    ap.add_argument('--out', help='저장 폴더 (기본: dartReport 와 같음)')
    a = ap.parse_args()
    qs = list(a.queries)
    if a.result:
        src, codes = from_result(a.result, a.sheet, a.top)
        print(f'{src} [{a.sheet}] 상위 {len(codes)}종목')
        qs += codes
    if not qs:
        ap.error('종목코드·회사명 또는 --result 를 주세요')
    for q in qs:
        try:
            print('  팩', build_pack(q, not a.no_report, a.out))
        except Exception as e:
            print(f'  실패 {q}: {e}')
