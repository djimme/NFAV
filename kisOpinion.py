"""
KIS OpenAPI 종목투자의견 수집 (3층 외부 고유값 — FnGuide 컨센서스의 목표주가·투자의견 검증과 날짜별 보관용)

TR: FHKST663300C0 국내주식 종목투자의견 (GET /uapi/domestic-stock/v1/quotations/invest-opinion, 종목 1개씩)
    증권사별 리포트 한 건이 한 줄: 영업일, 증권사, 투자의견, 직전 투자의견, 목표주가, 전일종가
    한 번에 최근 100건까지 준다.
TR: HHKST668300C0 국내주식 종목추정실적 (GET .../quotations/estimate-perform, 종목 1개씩)
    한국투자증권 리서치가 맡은 종목만 값이 온다(증권사 1곳의 추정이지 컨센서스가 아니다).
    과거 3년 실적 + 추정 2년: 매출액·영업이익·당기순이익·EPS·PER·ROE 등 → collectEstimateAll

조회는 실전 서버로 한다(2026-12-01). .env 의 키가 실전 앱키라 KIS_PAPER 값과 무관하게 실전 서버 토큰이 나온다.
KIS_PAPER 는 주문 코드(agent_kis_api)의 모의·실전 구분이라 바꾸지 않는다.
11-30 에 "추정실적은 모의투자 키라서 빈 값"이라고 적었던 것은 틀렸다: 시험한 삼성전자가 원래 값이 없는 종목이었다
(실전 서버에서도 삼성전자·SK하이닉스는 비어 오고 NAVER·현대차는 온다).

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
- 실전 서버는 0.1초 간격으로 부른다(전 종목 약 10분). 모의 서버로 넘어가면 0.5초 간격(약 25분).
- 개인 분석용. 리포트 제목·본문은 받지 않는다.

Public API:
  fetch_opinion(code)         : 종목코드 → 리포트 목록(list of dict)
  summarize(rows, today)      : 리포트 목록 → 요약 dict
  collectOpinionAll(codes)    : 전 종목 → {'요약': DataFrame, '의견목록': DataFrame}
  fetch_estimate(code)        : 종목코드 → 추정실적 응답 원본
  collectEstimateAll(codes)   : 전 종목 → {'추정실적': DataFrame} (값이 있는 종목만)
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


class _Quote:
    """조회 전용 KIS 연결. 실전 서버를 쓴다(.env 의 KIS_PAPER 와 무관 — 주문 코드 agent_kis_api 는 건드리지 않는다).

    실전 서버가 토큰을 주지 않으면(모의투자 전용 키) 기존 KISApi(모의 서버)로 넘어간다.
    토큰은 derived/kis_cache/token_real.json 에 따로 둔다(주문 쪽 .kis_token_cache.json 과 섞이지 않게).
    """
    TOKEN_FILE = os.path.join(CACHE_DIR, 'token_real.json')

    def __init__(self):
        from agent_config import KIS_CONFIG as C
        self.key, self.secret, self.base, self.delay, self.paper = C['app_key'], C['app_secret'], C['base_url_real'], 0.1, None
        self.token = self._real_token()
        if not self.token:
            from agent_kis_api import KISApi
            self.paper = KISApi(C)
            if not self.paper.authenticate():
                raise RuntimeError('KIS 인증 실패 (.env 의 KIS_APP_KEY / KIS_APP_SECRET 확인)')
            self.base, self.delay = self.paper.base_url, DELAY
            print('  KIS 조회: 실전 서버 인증이 안 되어 모의투자 서버를 쓴다 (추정실적은 비어 온다)')

    def _real_token(self):
        try:
            d = json.load(open(self.TOKEN_FILE))
            if dt.datetime.now() < dt.datetime.fromisoformat(d['expire']):
                return d['token']
        except (OSError, ValueError, KeyError):
            pass
        for attempt in range(2):
            r = requests.post(self.base + '/oauth2/tokenP', timeout=15, json={
                'grant_type': 'client_credentials', 'appkey': self.key, 'appsecret': self.secret})
            if r.status_code == 200 and r.json().get('access_token'):
                tok = r.json()['access_token']
                os.makedirs(CACHE_DIR, exist_ok=True)
                json.dump({'token': tok, 'expire': (dt.datetime.now() + dt.timedelta(hours=20)).isoformat()},
                          open(self.TOKEN_FILE, 'w'))
                return tok
            if 'EGW00133' in r.text and attempt == 0:      # 토큰 발급은 1분에 1번
                time.sleep(61)
                continue
            return None

    def get(self, url, tr_id, params):
        """정상 응답(rt_cd 0)의 JSON. 초당 한도 초과는 쉬었다 다시 부른다."""
        for attempt in range(4):
            if self.paper:
                h = self.paper._headers(tr_id)
            else:
                h = {'content-type': 'application/json; charset=utf-8', 'authorization': f'Bearer {self.token}',
                     'appkey': self.key, 'appsecret': self.secret, 'tr_id': tr_id, 'custtype': 'P'}
            r = requests.get(self.base + url, headers=h, params=params, timeout=20)
            j = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
            if r.status_code == 200 and j.get('rt_cd') == '0':
                time.sleep(self.delay)
                return j
            if 'EGW00201' in r.text:        # 초당 호출 한도 초과
                time.sleep(1.5)
                continue
            raise RuntimeError(f"KIS {r.status_code} {j.get('msg_cd')} {j.get('msg1') or r.text[:100]}")
        raise RuntimeError('KIS 호출 한도 초과가 계속됨')


def _api():
    global _API
    if _API is None:
        _API = _Quote()
    return _API


def _cached(path, fetch):
    if os.path.exists(path):
        return json.load(open(path, encoding='utf-8'))
    data = fetch()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(data, open(path, 'w', encoding='utf-8'), ensure_ascii=False)
    return data


def fetch_opinion(code, today=None):
    """최근 1년 투자의견 리포트 목록. 정상 응답만 하루 단위로 캐시한다."""
    today = today or dt.date.today()
    params = {'FID_COND_MRKT_DIV_CODE': 'J', 'FID_COND_SCR_DIV_CODE': '16633', 'FID_INPUT_ISCD': code,
              'FID_INPUT_DATE_1': f'{today - dt.timedelta(days=365):%Y%m%d}', 'FID_INPUT_DATE_2': f'{today:%Y%m%d}'}
    return _cached(os.path.join(CACHE_DIR, today.isoformat(), f'{code}.json'),
                   lambda: _api().get(URL, TR_ID, params).get('output') or [])


# ----------------------------------------------------------------------
# 종목추정실적 (HHKST668300C0) — 한국투자증권 리서치가 맡은 종목만 값이 온다
# ----------------------------------------------------------------------
EST_URL = '/uapi/domestic-stock/v1/quotations/estimate-perform'
EST_TR = 'HHKST668300C0'
# (이름, 나눌 값). 금액은 억원 그대로, 비율·EPS·배수는 10배로 온다(2026-12-01 NAVER 로 확인: EPS 66610 → 6,661원)
EST_ROWS2 = [('매출액', 1), ('매출액_전년대비(%)', 10), ('영업이익', 1), ('영업이익_전년대비(%)', 10),
             ('당기순이익', 1), ('당기순이익_전년대비(%)', 10)]
EST_ROWS3 = [('EBITDA', 1), ('EPS(원)', 10), ('EPS_전년대비(%)', 10), ('PER', 10), ('EV/EBITDA', 10), ('ROE(%)', 10),
             ('부채비율(%)', 10), ('이자보상배율', 10)]


def fetch_estimate(code, today=None):
    """추정실적 응답 원본(dict). 맡은 애널리스트가 없는 종목은 output2 가 빈 목록이다."""
    today = today or dt.date.today()

    def fetch():
        j = _api().get(EST_URL, EST_TR, {'SHT_CD': code})
        return {k: j.get(k) for k in ('output1', 'output2', 'output3', 'output4')}
    return _cached(os.path.join(CACHE_DIR, today.isoformat(), f'est_{code}.json'), fetch)


def tidy_estimate(raw):
    """추정실적 응답 → 한 줄 dict. 열 이름은 FnGuide 컨센서스와 같게 '2026E_매출액' 꼴(E = 추정). 값이 없으면 None."""
    o1, o2, o3, o4 = (raw.get(k) or [] for k in ('output1', 'output2', 'output3', 'output4'))
    if not o2 or not o4 or len(o2) < len(EST_ROWS2) or len(o3) < len(EST_ROWS3):
        return None
    d = (o1 or {}).get('estdate') or ''
    out = {'KIS_추정일': f'{d[:4]}-{d[4:6]}-{d[6:]}' if len(d) == 8 else None, 'KIS_투자의견': (o1 or {}).get('rcmd_name'),
           '결산월': None}
    for i, p in enumerate(o4, 1):
        label = (p.get('dt') or '').strip()             # '2026.12E'
        if len(label) < 7:
            continue
        out['결산월'] = label[5:7]
        col = label[:4] + ('E' if label.endswith('E') else '')
        for (name, div), row in zip(EST_ROWS2 + EST_ROWS3, o2 + o3):
            try:
                out[f'{col}_{name}'] = round(float(row.get(f'data{i}')) / div, 1)
            except (TypeError, ValueError):
                out[f'{col}_{name}'] = None
    return out


def collectEstimateAll(codes=None):
    """종목 리스트 전체의 KIS 추정실적 → {'추정실적': DataFrame}. 값이 있는 종목만 담는다."""
    from apiCollect import latest_corp_list
    base = latest_corp_list()
    if codes:
        base = base[base['scode'].isin(codes)]
    today = dt.date.today()
    rows, fail = [], {}
    for i, r in enumerate(base.itertuples(index=False), 1):
        try:
            t = tidy_estimate(fetch_estimate(r.scode, today))
        except Exception as e:
            fail[r.scode] = str(e)[:120]
            if i == 20 and len(fail) == 20:
                raise SystemExit(f'처음 20종목이 모두 실패해 중단합니다. 원인: {str(e)[:200]}')
            continue
        if t:
            rows.append({'종목코드': r.scode, '종목명': r.sname, **t, '기준일': today.isoformat()})
        if i % 500 == 0 or i == len(base):
            print(f'  {i}/{len(base)} (추정실적 있는 종목 {len(rows)}, 실패 {len(fail)})', flush=True)
    if fail:
        print(f'   실패 {len(fail)}개 (다시 실행하면 받은 종목은 캐시에서 읽는다):', list(fail.items())[:5])
    df = pd.DataFrame(rows)
    if len(df):
        head = ['종목코드', '종목명', 'KIS_추정일', 'KIS_투자의견', '결산월']
        df = df[head + sorted(c for c in df.columns if c not in head and c != '기준일') + ['기준일']]
    print(f'KIS 추정실적: 전체 {len(base)}종목 중 값이 있는 종목 {len(df)}개')
    return {'추정실적': df}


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
