"""
OpenDART 재무제표 수집 및 파싱 (1층 원천 데이터)

종목 단위 collect 함수가 dict를 반환하고, 전 종목 수집과 Excel 저장은 apiCollect.py가 맡는다.

수집 데이터 (재무상태표 + 당기순이익, 최신 공시 기준):
  유동자산, 부채총계, 자본총계, 비지배지분
  현금및현금성자산, 유동금융자산, 장기금융자산      → NFAV 금융자산
  유동금융자산_기타, 장기금융자산_기타              → 그중 계정명에 '기타'가 붙은 금액 (대여금 등 성격이 섞일 수 있음)
  이자부부채(차입금·차입부채·사채·유동성장기부채·리스부채, '단기금융부채'처럼 묶어 공시한 금융부채), 그중 리스부채 → NFAV B
  당기순이익(누적) — 해당 보고서의 연초 누적값
  메타: 기준기간, 기준일, 보고서코드, 사업연도, 연결구분(CFS/OFS), 접수번호, 유동구분여부
    기준기간은 기간말이 속한 달력 분기다(dart_finance 의 '최근보고서'와 같은 표기).
    3월 결산사의 반기보고서(9월 말)는 2026/3Q 로 적는다. 2026-11-30 이전에는 DART 보고서 종류(2Q)로 적었다
  소계제외: 소계와 그 세부 계정이 함께 공시돼 한쪽을 뺀 계정 (금융자산·이자부부채 중복 집계 방지)

API: fnlttSinglAcntAll (단일회사 전체 재무제표). 단위는 억원으로 변환.
캐시: derived/dart_cache/ — 공시 원본은 바뀌지 않으므로 삭제하지 않는다.

Public API:
  get_corp_map()          : {종목코드: DART 고유번호}
  latest_report(corp)     : 최신 공시 보고서(list rows + meta)
  parseBalance(rows)      : 재무상태표 rows → dict
  collectBalance(code)    : 종목코드 → dict (실패 시 None)
"""
import calendar
import datetime as dt
import io
import json
import os
import re
import time
import zipfile
import xml.etree.ElementTree as ET

import requests

from fin_utils import get_env

CACHE_DIR = os.path.join('derived', 'dart_cache')
API = 'https://opendart.fss.or.kr/api'
REPRT_NAME = {'11013': '1Q', '11012': '2Q', '11014': '3Q', '11011': '4Q'}
# 이자부부채로 보는 계정 이름 (부채 구간에서 이름에 이 말이 들어간 계정)
#   2026-11-28: '차입부채'(단기차입부채·장기차입부채 등), 유동화채무, 유동성장기채무, 리스유동부채 계열을 더했다
DEBT_KEYS = ('차입금', '차입부채', '사채', '유동성장기부채', '유동성장기채무', '유동장기부채', '유동화채무',
             '리스부채', '리스유동부채', '리스비유동부채')
# 차입금·사채를 '금융부채' 한 줄로 묶어 공시하는 회사 (예: GS건설 단기금융부채·장기금융부채).
#   이름이 딱 이 꼴일 때만 이자부부채로 본다. 기타금융부채·파생금융부채·당기손익인식금융부채 등은 넣지 않는다
_PLAIN_FIN_DEBT = re.compile(r'^(유동성?|비유동|단기|장기)?금융부채$')
_CORP_MAP = None
RECHECK_NODATA_DAYS = 7     # 최근 보고서의 '데이터 없음' 캐시를 다시 조회하는 기준 일수 (dartIncome 과 같은 값)


def _key():
    k = get_env('DART_API_KEY')
    if not k:
        raise RuntimeError('.env 에 DART_API_KEY 가 없습니다.')
    return k


def get_corp_map():
    """종목코드 → DART 고유번호. CORPCODE.xml은 한 달에 한 번 갱신."""
    global _CORP_MAP
    if _CORP_MAP is not None:
        return _CORP_MAP
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f'CORPCODE_{dt.date.today():%Y%m}.xml')
    if not os.path.exists(path):
        r = requests.get(f'{API}/corpCode.xml', params={'crtfc_key': _key()}, timeout=60)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            open(path, 'wb').write(z.read('CORPCODE.xml'))
    m = {}
    for el in ET.parse(path).getroot().iter('list'):
        sc = (el.findtext('stock_code') or '').strip()
        if sc:
            m[sc] = el.findtext('corp_code').strip()
    _CORP_MAP = m   # 다 채운 뒤에 공개한다 (동시 호출 시 다른 스레드가 채우는 중인 dict를 보지 않게)
    return _CORP_MAP


def fetch_statement(corp, year, reprt, fs, recheck_nodata_days=None):
    """전체 재무제표 1건. 정상(000)·데이터없음(013)만 캐시한다.

    recheck_nodata_days: 값을 주면, 그 일수보다 오래된 '데이터 없음(013)' 캐시는 다시 조회한다
    (아직 공시되지 않았던 최근 분기 보고서가 나중에 올라오는 경우).
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f'{corp}_{year}_{reprt}_{fs}.json')
    if os.path.exists(path):
        j = json.load(open(path, encoding='utf-8'))
        stale = (recheck_nodata_days is not None and j.get('status') == '013'
                 and time.time() - os.path.getmtime(path) > recheck_nodata_days * 86400)
        if not stale:
            return j
    r = requests.get(f'{API}/fnlttSinglAcntAll.json', timeout=60,
                     params=dict(crtfc_key=_key(), corp_code=corp, bsns_year=str(year), reprt_code=reprt, fs_div=fs))
    j = r.json()
    if j.get('status') in ('000', '013'):
        json.dump(j, open(path, 'w', encoding='utf-8'), ensure_ascii=False)
    else:
        # 키 오류(010·011)·한도 초과(020)·점검(800) 등은 조용히 넘기지 않고 원인을 알린다
        raise RuntimeError(f"DART {j.get('status')} {j.get('message')}")
    time.sleep(0.2)
    return j


def _candidates(today=None):
    """최신 → 과거 순으로 시도할 (사업연도, 보고서코드). 12월 결산 기준."""
    today = today or dt.date.today()
    y = today.year
    return [(y, '11014'), (y, '11012'), (y, '11013'), (y - 1, '11011'), (y - 1, '11014')]


def _period_end(rows, year, reprt, fm):
    """보고서의 기간말 (연, 월). DART 응답에는 기간말 날짜가 없어 보고서 종류와 결산월로 정한다.

    12월 결산은 사업연도 + 보고서 종류로 바로 정해진다. 그 외 결산월은 DART 사업연도 표기가 보고서 종류마다
    달라(3월 결산사: 사업보고서는 종료 연도, 분기보고서는 시작 연도) 접수일로 추정한다(dartIncome 과 같은 방식).
    """
    q = {'11013': 1, '11012': 2, '11014': 3, '11011': 4}[reprt]
    if fm == 12:
        return year, 3 * q
    from dartIncome import _fy_end_guess, period_end
    _, e = _fy_end_guess(rows, q, fm)
    return period_end(e, q, fm) if e is not None else None


def _usable_bs(j):
    """재무상태표로 쓸 수 있는 응답인가. 줄이 몇 개뿐인 깨진 응답(자산·자본 총계가 없음)은 건너뛴다."""
    if j.get('status') != '000':
        return False
    ids = {r.get('account_id') for r in j['list'] if r.get('sj_div') == 'BS'}
    return bool(ids & {'ifrs-full_Assets', 'ifrs-full_Equity', 'ifrs-full_EquityAndLiabilities'})


def _fiscal_month(corp):
    """결산월. dart_finance 가 받아 둔 기업개황 캐시를 쓴다(없으면 한 번 조회)."""
    try:
        from dartIncome import company_info
        return int(company_info(corp).get('acc_mt') or 12)
    except Exception:
        return 12


def latest_report(corp, prefer_fs=('CFS', 'OFS'), today=None):
    """가장 최근에 공시된 보고서를 찾는다. 연결 우선, 없으면 별도.

    - 12월 결산: 후보를 최신 순으로 보다가 처음 나온 보고서를 쓴다.
    - 그 외 결산월: DART 사업연도 표기가 보고서 종류마다 달라 후보 순서가 최신 순이 아니다.
      후보를 모두 본 뒤 기간말이 가장 늦은 보고서를 쓴다.
    - '데이터 없음' 캐시는 그 기간에 쓸 보고서가 하나도 없을 때만, RECHECK_NODATA_DAYS 가 지난 것을 다시 조회한다
      (전에는 다시 조회하지 않아, 늦게 공시된 분기보고서를 놓쳤다).
    """
    today = today or dt.date.today()
    fm = _fiscal_month(corp)
    cands = _candidates(today)
    if fm != 12:
        cands = cands + [(today.year, '11011')]
    else:       # 아직 끝나지 않은 분기는 묻지 않는다 (연초에 '데이터 없음'을 매번 다시 조회하지 않게)
        qend = {'11013': 3, '11012': 6, '11014': 9, '11011': 12}
        cands = [(y, rp) for y, rp in cands if (y, qend[rp]) <= (today.year, today.month)]
    found = []
    for year, reprt in cands:
        hit = None
        for recheck in (None, RECHECK_NODATA_DAYS):
            for fs in prefer_fs:
                j = fetch_statement(corp, year, reprt, fs, recheck_nodata_days=recheck)
                if _usable_bs(j):
                    hit = (j, fs)
                    break
            if hit:
                break
        if not hit:
            continue
        j, fs = hit
        end = _period_end(j['list'], year, reprt, fm)
        found.append((end or (0, 0), j['list'][0].get('rcept_no', ''), year, reprt, fs, j))
        if fm == 12:
            break
    if not found:
        return None, None
    end, _, year, reprt, fs, j = max(found, key=lambda t: t[:2])
    if end[0]:
        label = f'{end[0]}/{(end[1] - 1) // 3 + 1}Q'
        day = f'{end[0]}-{end[1]:02d}-{calendar.monthrange(end[0], end[1])[1]:02d}'
    else:       # 기간말을 못 정하면 예전처럼 보고서 종류로 적는다
        label, day = f'{year}/{REPRT_NAME[reprt]}', ''
    return j['list'], dict(사업연도=year, 보고서=reprt, 기준기간=label, 기준일=day,
                           연결구분=fs, 접수번호=j['list'][0].get('rcept_no', ''))


def _amt(v):
    if v in (None, '', '-'):
        return None
    try:
        return float(str(v).replace(',', '')) / 1e8
    except ValueError:
        return None


def _drop_subtotals(rows):
    """한 구간(유동자산 등) 안에서 소계와 세부가 함께 잡힌 것을 찾아, 합산에서 뺄 줄의 위치를 돌려준다.

    rows: [(계정명, 금액, 종류)] 공시 순서 그대로. 종류는 'fin'(금융자산)·'debt'(이자부부채)·None(그 밖의 계정).
    금융자산·이자부부채로 잡힌 줄의 금액이 바로 아래 1~8줄의 합과 원 단위까지 같으면 그 줄은 소계다
    (예: '차입금및사채' = 단기사채 + 단기차입금 + 유동성장기부채, '기타 유동 금융자산' = 그 아래 세부).
      - 아래 줄이 모두 같은 종류로 잡혔으면 소계를 뺀다 (세부 이름이 남는다).
      - 아래 줄에 잡히지 않은 계정이 섞여 있으면(예: '상각후원가채무증권') 소계를 남기고 잡힌 세부를 뺀다.
    아래 줄이 1개뿐일 때는 우연히 같은 금액(차입금 100억·사채 100억)일 수 있어, 금액이 억 단위로 떨어지지 않거나
    소계 이름에 '기타'·'및'이 있을 때만 소계로 본다.
    """
    drop = set()
    for i, (nm, v, kind) in enumerate(rows):
        if not kind or not v or i in drop:
            continue
        s = 0.0
        for k in range(i + 1, min(i + 9, len(rows))):
            # 대손충당금·현재가치할인차금은 차감 계정인데 양수로 공시된다
            contra = any(w in rows[k][0] for w in ('대손충당금', '손실충당금', '할인차금')) and rows[k][1] > 0
            s += -rows[k][1] if contra else rows[k][1]
            if abs(s - v) < 1e-7:      # 억원 단위 1e-7 = 10원
                single = k == i + 1
                if not single or abs(v - round(v)) > 1e-7 or '기타' in nm or '및' in nm:
                    kids = range(i + 1, k + 1)
                    if all(rows[c][2] == kind or not rows[c][1] for c in kids):
                        drop.add(i)
                    else:
                        drop.update(c for c in kids if rows[c][2] == kind)
                break
    return drop


def parseBalance(rows):
    """재무상태표를 공시 순서(ord)대로 읽어 구간(유동자산/비유동자산/유동부채/비유동부채)별로 집계한다."""
    bs = sorted([r for r in rows if r.get('sj_div') == 'BS'], key=lambda r: int(r.get('ord') or 0))
    d = dict(유동자산=None, 부채총계=None, 자본총계=None, 비지배지분=0.0, 현금및현금성자산=None,
             유동금융자산=0.0, 장기금융자산=0.0, 유동금융자산_기타=0.0, 장기금융자산_기타=0.0,
             이자부부채=0.0, 리스부채=0.0)
    sec = None
    secrows = {'ca': [], 'nca': [], 'cl': [], 'ncl': []}   # 구간별 모든 줄 [(계정명, 금액, 종류)]
    tot = {}                         # 부채총계가 비었을 때 쓸 합계들
    ids = {r.get('account_id') for r in bs}
    for r in bs:
        aid, nm, v = r.get('account_id', ''), r.get('account_nm', '').strip(), _amt(r.get('thstrm_amount'))
        if aid == 'ifrs-full_CurrentAssets':
            d['유동자산'] = v; sec = 'ca'; continue
        if aid == 'ifrs-full_NoncurrentAssets':
            sec = 'nca'; continue
        if aid == 'ifrs-full_CurrentLiabilities':
            tot['cl'] = v; sec = 'cl'; continue
        if aid == 'ifrs-full_NoncurrentLiabilities':
            tot['ncl'] = v; sec = 'ncl'; continue
        if aid in ('ifrs-full_Assets', 'ifrs-full_Equity', 'ifrs-full_EquityAndLiabilities'):
            if aid == 'ifrs-full_Equity':
                d['자본총계'] = v
            else:
                tot.setdefault(aid, v)
            sec = None; continue
        if aid == 'ifrs-full_Liabilities':
            d['부채총계'] = v; sec = None; continue
        if aid == 'ifrs-full_NoncontrollingInterests':
            d['비지배지분'] = v or 0.0; continue
        if aid == 'ifrs-full_CashAndCashEquivalents' and d['현금및현금성자산'] is None:
            d['현금및현금성자산'] = v; continue
        if v is None:
            continue
        if sec is None:
            continue
        kind = None
        if sec in ('ca', 'nca') and ('금융' in nm or '단기투자' in nm) and '리스' not in nm and '매출' not in nm:
            kind = 'fin'
        elif sec in ('cl', 'ncl') and ((any(k in nm for k in DEBT_KEYS) and '금융부채' not in nm)
                                       or _PLAIN_FIN_DEBT.match(nm.replace(' ', ''))):
            kind = 'debt'
        secrows[sec].append((nm, v, kind))
    fin_used, debt_used, dropped = [], [], []
    for s_, items in secrows.items():
        drop = _drop_subtotals(items)
        for i, (nm, v, kind) in enumerate(items):
            if kind == 'fin':
                tag = '유동' if s_ == 'ca' else '비유동'
                if i in drop:
                    dropped.append(f'{tag}:{nm}')
                    continue
                d['유동금융자산' if s_ == 'ca' else '장기금융자산'] += v
                if '기타' in nm:  # 기타유동금융자산, 기타 비유동 금융자산 등
                    d['유동금융자산_기타' if s_ == 'ca' else '장기금융자산_기타'] += v
                fin_used.append(f'{tag}:{nm}')
            elif kind == 'debt':
                if i in drop:
                    dropped.append(f'부채:{nm}')
                    continue
                d['이자부부채'] += v
                if '리스' in nm:
                    d['리스부채'] += v
                debt_used.append(nm)
    # 부채총계가 0이거나 빈 채로 공시된 회사(사조동아원 등): 유동부채 + 비유동부채, 없으면 자산총계 − 자본총계
    if not d['부채총계']:
        total_assets = tot.get('ifrs-full_Assets') or tot.get('ifrs-full_EquityAndLiabilities')
        if tot.get('cl') is not None and tot.get('ncl') is not None and (tot['cl'] or tot['ncl']):
            d['부채총계'] = tot['cl'] + tot['ncl']
        elif total_assets and d['자본총계'] is not None:
            d['부채총계'] = total_assets - d['자본총계']
    d['유동구분'] = 'ifrs-full_CurrentAssets' in ids
    d['금융자산_구성'] = ' | '.join(fin_used)
    d['이자부부채_구성'] = ' | '.join(debt_used)
    d['소계제외'] = ' | '.join(dropped)
    ni = [r for r in rows if r.get('sj_div') in ('IS', 'CIS') and r.get('account_id') == 'ifrs-full_ProfitLoss']
    if ni:
        r = ni[0]
        d['당기순이익(누적)'] = _amt(r.get('thstrm_add_amount')) if r.get('thstrm_add_amount') not in (None, '', '-') \
            else _amt(r.get('thstrm_amount'))
    else:
        d['당기순이익(누적)'] = None
    return d


def collectBalance(code):
    """종목코드 → 최신 재무상태표 dict (DART 고유번호가 없거나 공시가 없으면 None)."""
    corp = get_corp_map().get(code)
    if not corp:
        return None
    rows, meta = latest_report(corp)
    if rows is None:
        return None
    return {**meta, **parseBalance(rows)}
