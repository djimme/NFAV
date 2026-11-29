"""
KIS OpenAPI 종목투자의견 수집 (3층 외부 고유값 — FnGuide 컨센서스의 목표주가·투자의견 검증과 날짜별 보관용)

TR: FHKST663300C0 국내주식 종목투자의견 (GET /uapi/domestic-stock/v1/quotations/invest-opinion, 종목 1개씩)
    증권사별 리포트 한 건이 한 줄: 영업일, 증권사, 투자의견, 직전 투자의견, 목표주가, 전일종가
    모의투자 키로 조회된다(2026-11-30 확인). 한 번에 최근 100건까지 준다.

    같은 날 확인한 것: 종목추정실적(HHKST668300C0, 추정 매출·영업이익·EPS)은 모의투자 키로 부르면
    정상 응답이지만 값이 비어 온다. 추정실적 검증은 실전 앱키가 있어야 한다.

만드는 값 (종목당 한 줄, '요약' 시트):
  KIS_증권사수        최근 3개월 안에 목표주가를 낸 증권사 수
  KIS_목표주가_평균   증권사별 가장 최근 목표주가의 평균 (FnGuide 컨센서스와 같은 '최근 3개월' 기준)
  KIS_목표주가_최고·최저, KIS_최근의견일, KIS_전일종가
  KIS_목표주가_괴리율(%) = (목표주가 평균 − 전일종가) ÷ 전일종가 × 100
  KIS_목표주가_상향·하향·유지   최근 3개월 리포트 가운데, 같은 증권사의 직전 목표주가보다 올린·내린·그대로인 건수
  KIS_투자의견_변경   최근 3개월 리포트 가운데 직전 투자의견과 글자가 다른 건수
                      (KIS 의견 구분코드는 의견이 같아도 직전 값이 다르게 와서 방향 판단에 쓰지 않는다)
  KIS_의견건수_1년    조회된 1년치 리포트 건수 (최대 100)
'의견목록' 시트에는 리포트 한 건씩을 그대로 둔다. 컨센서스는 그 시점에 받아 두지 않으면 다시 구할 수 없어서
월별 파일(kis_opinion_YYYY_MM.xlsx)로 쌓는다.

- 응답은 derived/kis_cache/{YYYY-MM-DD}/{code}.json 에 하루 단위로 저장한다(다시 받을 수 있다).
- 모의투자 서버는 초당 호출 수가 적어 0.5초 간격으로 부른다(전 종목 약 25분).
- 개인 분석용. 리포트 제목·본문은 받지 않는다.

Public API:
  fetch_opinion(code)         : 종목코드 → 리포트 목록(list of dict)
  summarize(rows, today)      : 리포트 목록 → 요약 dict
  collectOpinionAll(codes)    : 전 종목 → {'요약': DataFrame, '의견목록': DataFrame}
"""
import datetime as dt
import json
import os
import time

import pandas as pd
import requests

CACHE_DIR = os.path.join('derived', 'kis_cache')
URL = '/uapi/domestic-stock/v1/quotations/invest-opinion'
TR_ID = 'FHKST663300C0'
WINDOW_DAYS = 92        # 최근 3개월
DELAY = 0.5
_API = None


def _api():
    """KIS 인증은 기존 agent_kis_api.KISApi 를 그대로 쓴다(토큰 캐시 공유)."""
    global _API
    if _API is None:
        from agent_config import KIS_CONFIG
        from agent_kis_api import KISApi
        _API = KISApi(KIS_CONFIG)
        if not _API.authenticate():
            raise RuntimeError('KIS 인증 실패 (.env 의 KIS_APP_KEY / KIS_APP_SECRET 확인)')
    return _API


def fetch_opinion(code, today=None):
    """최근 1년 투자의견 리포트 목록. 정상 응답만 하루 단위로 캐시한다."""
    today = today or dt.date.today()
    path = os.path.join(CACHE_DIR, today.isoformat(), f'{code}.json')
    if os.path.exists(path):
        return json.load(open(path, encoding='utf-8'))
    api = _api()
    params = {'FID_COND_MRKT_DIV_CODE': 'J', 'FID_COND_SCR_DIV_CODE': '16633', 'FID_INPUT_ISCD': code,
              'FID_INPUT_DATE_1': f'{today - dt.timedelta(days=365):%Y%m%d}', 'FID_INPUT_DATE_2': f'{today:%Y%m%d}'}
    for attempt in range(3):
        r = requests.get(api.base_url + URL, headers=api._headers(TR_ID), params=params, timeout=20)
        j = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
        if r.status_code == 200 and j.get('rt_cd') == '0':
            break
        if 'EGW00201' in r.text:        # 초당 호출 한도 초과: 잠깐 쉬고 다시
            time.sleep(1.5)
            continue
        raise RuntimeError(f"KIS {r.status_code} {j.get('msg_cd')} {j.get('msg1') or r.text[:100]}")
    else:
        raise RuntimeError('KIS 호출 한도 초과가 계속됨')
    rows = j.get('output') or []
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(rows, open(path, 'w', encoding='utf-8'), ensure_ascii=False)
    time.sleep(DELAY)
    return rows


def _num(v):
    try:
        x = float(v)
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


def tidy(code, rows):
    """KIS 응답 → 리포트 한 건씩의 표 (날짜 오름차순)."""
    out = []
    for r in rows:
        d = r.get('stck_bsop_date') or ''
        if len(d) != 8:
            continue
        out.append({'종목코드': code, '영업일': f'{d[:4]}-{d[4:6]}-{d[6:]}', '증권사': (r.get('mbcr_name') or '').strip(),
                    '투자의견': r.get('invt_opnn'), '투자의견코드': r.get('invt_opnn_cls_code'),
                    '직전_투자의견': r.get('rgbf_invt_opnn'), '직전_투자의견코드': r.get('rgbf_invt_opnn_cls_code'),
                    '목표주가': _num(r.get('hts_goal_prc')), '전일종가': _num(r.get('stck_prdy_clpr'))})
    return sorted(out, key=lambda x: (x['영업일'], x['증권사']))


def summarize(items, today=None):
    """리포트 목록(tidy 결과) → 요약 dict. 최근 3개월 안에 목표주가가 하나도 없으면 증권사수 0."""
    today = today or dt.date.today()
    cut = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    last_target, latest = {}, {}
    up = down = same = op_chg = 0
    for it in items:                       # 날짜 오름차순
        b, tp, recent = it['증권사'], it['목표주가'], it['영업일'] >= cut
        if tp:
            prev = last_target.get(b)
            if recent and prev:
                up, down, same = up + (tp > prev), down + (tp < prev), same + (tp == prev)
            last_target[b] = tp
            if recent:
                latest[b] = it
        if recent and it['투자의견'] and it['직전_투자의견']:
            op_chg += it['투자의견'].strip().upper() != it['직전_투자의견'].strip().upper()
    out = {'KIS_의견건수_1년': len(items), 'KIS_증권사수': len(latest)}
    if latest:
        tps = [x['목표주가'] for x in latest.values()]
        newest = max(latest.values(), key=lambda x: x['영업일'])
        close = newest['전일종가']
        avg = sum(tps) / len(tps)
        out.update({'KIS_목표주가_평균': round(avg), 'KIS_목표주가_최고': max(tps), 'KIS_목표주가_최저': min(tps),
                    'KIS_최근의견일': newest['영업일'], 'KIS_전일종가': close,
                    'KIS_목표주가_괴리율(%)': round((avg - close) / close * 100, 1) if close else None,
                    'KIS_목표주가_상향': up, 'KIS_목표주가_하향': down, 'KIS_목표주가_유지': same,
                    'KIS_투자의견_변경': op_chg})
    return out


def collectOpinionAll(codes=None):
    """종목 리스트 전체의 투자의견을 받아 {'요약', '의견목록'} 을 돌려준다. 실패 종목은 건너뛰고 끝에 알린다."""
    from apiCollect import latest_corp_list
    base = latest_corp_list()
    if codes:
        base = base[base['scode'].isin(codes)]
    today = dt.date.today()
    summ, detail, fail = [], [], {}
    for i, r in enumerate(base.itertuples(index=False), 1):
        try:
            items = tidy(r.scode, fetch_opinion(r.scode, today))
        except Exception as e:
            fail[r.scode] = str(e)[:120]
            if i == 20 and len(fail) == 20:
                raise SystemExit(f'처음 20종목이 모두 실패해 중단합니다. 원인: {str(e)[:200]}')
            continue
        summ.append({'종목코드': r.scode, '종목명': r.sname, **summarize(items, today), '기준일': today.isoformat()})
        detail += [{'종목명': r.sname, **it} for it in items]
        if i % 200 == 0 or i == len(base):
            print(f'  {i}/{len(base)} (의견 있는 종목 {sum(1 for s in summ if s["KIS_의견건수_1년"])}, 실패 {len(fail)})',
                  flush=True)
    if fail:
        print(f'   실패 {len(fail)}개 (다시 실행하면 받은 종목은 캐시에서 읽는다):', list(fail.items())[:5])
    s = pd.DataFrame(summ)
    d = pd.DataFrame(detail)
    if len(d):
        d = d[['종목코드', '종목명'] + [c for c in d.columns if c not in ('종목코드', '종목명')]]
    covered = int((s['KIS_증권사수'] > 0).sum()) if len(s) else 0
    print(f'KIS 투자의견: 전체 {len(s)}종목, 최근 3개월 목표주가 있는 종목 {covered}개, 리포트 {len(d)}건')
    return {'요약': s, '의견목록': d}
