"""
DART 정기보고서(사업·반기·분기보고서) 원문 다운로드

두 가지 형식을 받는다.
  pdf : DART 웹사이트의 'PDF 다운로드'와 같은 파일 (본문 + 첨부 합본, 사람이 읽거나 스킬에 올리기 좋음)
  xml : OpenDART API document.xml (공시서류원본파일 zip → 본문·첨부 XML, 코드로 파싱하기 좋음)

  기본은 pdf 하나. 기업분석 스킬(company-analysis-kr 등)은 페이지 출처가 필요해 PDF만 쓴다 (2026-12-04 검토).
  PDF = 사업보고서 본문 전체(사업의 내용·재무제표·주석·감사인 의견 요약 포함, 하단 'Page N' 표기).
  XML에만 있는 것은 별첨 감사보고서·연결감사보고서(본문 재무제표·주석과 거의 같은 내용)뿐이고 페이지 번호가 없다.
  → xml은 표를 코드로 파싱할 때만 따로 받는다. 둘 다 받으면 본문이 중복된다.

순서: 종목코드/회사명 → DART 고유번호(get_corp_map) → list.json(정기공시, 최종본만) → 접수번호별 다운로드
  - 정정 공시가 있으면 최종 정정본만 받는다 (last_reprt_at=Y).
  - 이미 받은 파일은 건너뛴다. 공시 원본은 바뀌지 않는다.
  - 저장 위치 기본값: E:\\Investment\\gen\\{회사명}\\DART공시\\  (.env 의 INVEST_GEN_DIR 로 바꿀 수 있음)
  - PDF는 OpenAPI가 아니라 DART 웹 경로(dart.fss.or.kr/pdf/download)라 요청 사이에 간격을 둔다.

사용 예:
  python dartReport.py 005930                         # 삼성전자 최근 사업보고서 1건, PDF
  python dartReport.py 삼성전자 SK하이닉스 -n 3         # 회사명도 가능, 최근 3개년
  python dartReport.py 005930 --kind 사업 반기 분기 -n 4 --fmt pdf xml
  python dartReport.py 005930 --from 2020 --to 2025 --out D:\\tmp

스킬 입력용 텍스트 (2026-12-04): PDF를 받으면 옆에 같은 이름의 .txt 를 만든다.
  - 맨 위: 문서 정보 + 목차(섹션 → 쪽). 스킬은 목차를 먼저 보고 필요한 섹션 쪽으로 바로 간다.
  - 본문: 쪽마다 '===== p.N =====' 구분선. N은 PDF 하단의 'Page N' 표기(목차 쪽 번호와 같음) —
    PDF 뷰어 쪽 번호와는 앞 목차만큼 차이가 나므로, 출처는 이 N으로 적는다.
  - pypdf 로 추출하고, 없으면 pdftotext(poppler) 를 쓴다. 이미 .txt 가 있으면 다시 만들지 않는다.

Public API:
  find_corp(query)                       : (고유번호, 회사명, 종목코드)
  list_reports(corp, kinds, bgn, end)    : 정기보고서 목록 (list.json rows, 최신순)
  download_pdf(rcept_no, path)           : PDF 1건
  fetch_document(rcept_no)               : 원본 XML zip 바이트 (backtest 공용)
  download_xml(rcept_no, folder)         : 원본 XML zip 풀어 저장
  make_text(pdf_path, meta)              : 쪽 번호 텍스트 + 목차 (.txt)
"""
import argparse
import datetime as dt
import io
import os
import re
import time
import zipfile
import xml.etree.ElementTree as ET

import requests

from dartFinance import API, CACHE_DIR, _key, get_corp_map
from fin_utils import get_env

KIND = {'사업': 'A001', '반기': 'A002', '분기': 'A003'}
WEB = 'https://dart.fss.or.kr'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36'}
WEB_DELAY = 1.5   # 웹 경로(PDF) 요청 간격(초)

_NAMES = None


def _name_rows():
    """CORPCODE.xml에서 상장사 (고유번호, 회사명, 종목코드) 목록."""
    global _NAMES
    if _NAMES is None:
        get_corp_map()   # 이번 달 CORPCODE.xml을 받아 둔다
        path = os.path.join(CACHE_DIR, f'CORPCODE_{dt.date.today():%Y%m}.xml')
        _NAMES = [(el.findtext('corp_code').strip(), el.findtext('corp_name').strip(),
                   (el.findtext('stock_code') or '').strip())
                  for el in ET.parse(path).getroot().iter('list')]
        _NAMES = [r for r in _NAMES if r[2]]
    return _NAMES


_LISTED = None


def _listed_codes():
    """지금 상장된 종목코드 (KRX 종목 목록 corpCode/corplist_merged_YYYYMM.xlsx 최신 파일, 전략과 같은 기준).
    파일이 없으면 None — 그때는 DART 목록 전체(상장폐지 포함)로 찾는다."""
    global _LISTED
    if _LISTED is None:
        import glob
        here = os.path.dirname(os.path.abspath(__file__))
        files = sorted(f for f in glob.glob(os.path.join(here, 'corpCode', 'corplist_merged_*.xlsx')) if 'ETF' not in f)
        if not files:
            _LISTED = set()
        else:
            from openpyxl import load_workbook
            ws = load_workbook(files[-1], read_only=True).worksheets[0]
            rows = ws.iter_rows(values_only=True)
            head = list(next(rows))
            i = head.index('scode')
            _LISTED = {str(r[i]).zfill(6) for r in rows if r[i]}
    return _LISTED or None


def find_corp(query):
    """종목코드(6자리) 또는 회사명 → (고유번호, 회사명, 종목코드). 회사명은 정확히 일치를 먼저 찾는다.
    2026-12-05: 지금 상장된 종목(KRX 목록)을 먼저 찾고, 없을 때만 상장폐지 회사까지 본다."""
    q = query.strip()
    rows = _name_rows()
    listed = _listed_codes()
    if listed:
        now = [r for r in rows if r[2] in listed]
        if re.fullmatch(r'[0-9A-Z]{6}', q):
            hit = [r for r in now if r[2] == q]
        else:
            hit = [r for r in now if r[1] == q] or [r for r in now if q in r[1]]
        if len(hit) == 1:
            return hit[0]
        if len(hit) > 1:
            raise ValueError(f'"{query}" 후보가 여럿입니다 — 종목코드로 지정하세요: '
                             + ', '.join(f'{n}({s})' for _, n, s in hit[:10]))
    if re.fullmatch(r'[0-9A-Z]{6}', q):
        hit = [r for r in rows if r[2] == q]
    else:
        hit = [r for r in rows if r[1] == q] or [r for r in rows if q in r[1]]
    if not hit:
        raise ValueError(f'상장사에서 찾지 못함: {query}')
    if len(hit) > 1:
        raise ValueError(f'"{query}" 후보가 여럿입니다 — 종목코드로 지정하세요: '
                         + ', '.join(f'{n}({s})' for _, n, s in hit[:10]))
    return hit[0]


def list_reports(corp, kinds=('사업',), bgn='19990101', end=None):
    """정기보고서 최종본 목록 (최신순)."""
    end = end or f'{dt.date.today():%Y%m%d}'
    out = []
    for k in kinds:
        page = 1
        while True:
            j = requests.get(f'{API}/list.json', timeout=30, params=dict(
                crtfc_key=_key(), corp_code=corp, bgn_de=bgn, end_de=end, pblntf_detail_ty=KIND[k],
                last_reprt_at='Y', page_no=page, page_count=100)).json()
            if j.get('status') == '013':
                break
            if j.get('status') != '000':
                raise RuntimeError(f"DART {j.get('status')} {j.get('message')}")
            out += j['list']
            if page >= j['total_page']:
                break
            page += 1
            time.sleep(0.2)
    return sorted(out, key=lambda r: r['rcept_no'], reverse=True)


def _session(rcept_no):
    s = requests.Session()
    s.headers.update(UA)
    html = s.get(f'{WEB}/dsaf001/main.do', params={'rcpNo': rcept_no}, timeout=30).text
    m = re.search(r"dcmNo['\"]?\]?\s*=\s*['\"]?(\d+)", html)
    if not m:
        raise RuntimeError(f'문서번호(dcmNo)를 찾지 못함: {rcept_no}')
    return s, m.group(1)


def download_pdf(rcept_no, path):
    s, dcm = _session(rcept_no)
    ref = f'{WEB}/pdf/download/main.do?rcp_no={rcept_no}&dcm_no={dcm}'
    s.get(ref, timeout=30)
    r = s.get(f'{WEB}/pdf/download/pdf.do', params=dict(rcp_no=rcept_no, dcm_no=dcm),
              headers={'Referer': ref}, timeout=300)
    if not r.content.startswith(b'%PDF'):
        raise RuntimeError(f'PDF가 아닌 응답 ({len(r.content)} bytes): {rcept_no}')
    tmp = path + '.part'
    open(tmp, 'wb').write(r.content)
    os.replace(tmp, path)
    return len(r.content)


def fetch_document(rcept_no, retries=1, timeout=300):
    """공시서류원본파일(document.xml) zip 바이트. 원문이 없으면 None, 일일 한도 초과(020)면 RuntimeError.
    dartReport.download_xml 과 backtest/tb_contract_docs.py 가 함께 쓴다 (2026-12-05 공용화)."""
    for a in range(retries):
        try:
            b = requests.get(f'{API}/document.xml', params=dict(crtfc_key=_key(), rcept_no=rcept_no), timeout=timeout).content
        except requests.RequestException:
            if a == retries - 1:
                raise
            time.sleep(1 + a * 2)
            continue
        if b[:2] == b'PK':
            return b
        if b'020' in b[:200]:
            raise RuntimeError('DART 한도 초과(020)')
        return None
    return None


def download_xml(rcept_no, folder):
    b = fetch_document(rcept_no)
    if b is None:
        raise RuntimeError(f'원문 zip 없음: {rcept_no}')
    os.makedirs(folder, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        z.extractall(folder)
        return len(z.namelist())


def _pdf_pages(path):
    """PDF → 쪽별 텍스트 목록."""
    try:
        import pypdf
        return [pg.extract_text() or '' for pg in pypdf.PdfReader(path).pages]
    except ImportError:
        import subprocess
        out = subprocess.run(['pdftotext', '-enc', 'UTF-8', path, '-'], capture_output=True, check=True).stdout
        return out.decode('utf-8', 'ignore').split('\f')


_FOOT = re.compile(r'Page\s+(\d+)\s*$')
_TOC = re.compile(r'^\s*(.+?)\s*\.{4,}\s*(\d+)\s*$')


def make_text(pdf_path, meta=''):
    """PDF 옆에 '.txt' — 목차(섹션→쪽) + 쪽별 본문. 쪽 번호는 하단 'Page N' 표기 기준."""
    txt = os.path.splitext(pdf_path)[0] + '.txt'
    if os.path.exists(txt):
        return txt
    pages = _pdf_pages(pdf_path)
    toc, body = [], []
    for i, t in enumerate(pages):
        lines = t.rstrip().splitlines()
        m = _FOOT.search(lines[-1]) if lines else None
        no = m.group(1) if m else f'pdf{i + 1}'
        if m:
            lines = lines[:-1]
        if not toc or i < 6:   # 목차는 앞쪽 몇 쪽에만 있다
            for ln in lines:
                tm = _TOC.match(ln)
                if tm:
                    toc.append(f'{tm.group(1).strip()}  → p.{tm.group(2)}')
        body.append(f'===== p.{no} =====\n' + '\n'.join(lines))
    head = [f'# {os.path.basename(pdf_path)}', meta,
            '# 쪽 번호(p.N)는 PDF 하단 "Page N" 표기 = 목차 쪽 번호. 출처는 이 번호로 적는다.',
            f'# 전체 {len(pages)}쪽', '', '## 목차'] + toc + ['', '## 본문', '']
    tmp = txt + '.part'
    open(tmp, 'w', encoding='utf-8').write('\n'.join(head) + '\n'.join(body) + '\n')
    os.replace(tmp, txt)
    return txt


def _safe(name):
    return re.sub(r'[\\/:*?"<>|]', '_', name).strip()


def _default_gen():
    """저장 위치: .env INVEST_GEN_DIR → E:\\Investment\\gen → (원격 연결처럼 폴더가 나란히 붙은 경우) ../Investment/gen"""
    env = get_env('INVEST_GEN_DIR')
    if env:
        return env
    if os.path.isdir(r'E:\Investment'):
        return r'E:\Investment\gen'
    sib = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'Investment')
    if os.path.isdir(sib):
        return os.path.join(sib, 'gen')
    raise RuntimeError('저장 위치를 찾지 못함 — --out 을 주거나 .env 에 INVEST_GEN_DIR 를 넣으세요')


def run(queries, kinds, n, fmts, year_from=None, year_to=None, out=None, text=True):
    base = out or _default_gen()
    bgn = f'{year_from}0101' if year_from else '19990101'
    # 사업보고서는 다음 해 3월에 나오므로 접수일 기준 범위를 1년 늘린다
    end = f'{int(year_to) + 1}1231' if year_to else None
    for q in queries:
        corp, name, code = find_corp(q)
        rows = list_reports(corp, kinds, bgn, end)
        if year_from or year_to:
            def fy(r):   # 보고서명 '(2025.12)' 의 연도
                m = re.search(r'\((\d{4})\.\d{2}\)', r['report_nm'])
                return int(m.group(1)) if m else 0
            rows = [r for r in rows if (not year_from or fy(r) >= int(year_from)) and (not year_to or fy(r) <= int(year_to))]
        if n:
            rows = rows[:n]
        folder = os.path.join(base, _safe(name), 'DART공시')
        os.makedirs(folder, exist_ok=True)
        print(f'[{name} {code}] {len(rows)}건 → {folder}')
        for r in rows:
            title = _safe(re.sub(r'\s+', '', r['report_nm']))     # 예: 사업보고서(2025.12)
            stem = f"{title}_{r['rcept_no']}"
            for f in fmts:
                try:
                    if f == 'pdf':
                        p = os.path.join(folder, stem + '.pdf')
                        if os.path.exists(p):
                            print(f'  건너뜀 {stem}.pdf')
                        else:
                            size = download_pdf(r['rcept_no'], p)
                            print(f'  PDF {stem}.pdf ({size / 1e6:.1f}MB)')
                            time.sleep(WEB_DELAY)
                        if text:
                            had = os.path.exists(os.path.splitext(p)[0] + '.txt')
                            t = make_text(p, f"# {name}({code}) {r['report_nm']} · 접수 {r['rcept_dt']} · "
                                             f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={r['rcept_no']}")
                            if not had:
                                print(f'  TXT {os.path.basename(t)}')
                    else:
                        d = os.path.join(folder, stem + '_xml')
                        if os.path.isdir(d) and os.listdir(d):
                            print(f'  건너뜀 {stem}_xml'); continue
                        cnt = download_xml(r['rcept_no'], d)
                        print(f'  XML {stem}_xml ({cnt}개 파일)')
                        time.sleep(0.3)
                except Exception as e:
                    print(f'  실패 {stem} [{f}]: {e}')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='DART 정기보고서 원문 다운로드')
    ap.add_argument('queries', nargs='+', help='종목코드 또는 회사명')
    ap.add_argument('--kind', nargs='+', default=['사업'], choices=list(KIND), help='보고서 종류 (기본: 사업)')
    ap.add_argument('-n', type=int, default=1, help='최근 몇 건 (기본 1, 0이면 전부)')
    ap.add_argument('--fmt', nargs='+', default=['pdf'], choices=['pdf', 'xml'], help='형식 (기본 pdf)')
    ap.add_argument('--from', dest='year_from', help='사업연도 시작 (예: 2020)')
    ap.add_argument('--to', dest='year_to', help='사업연도 끝 (예: 2025)')
    ap.add_argument('--no-text', action='store_true', help='PDF 옆 쪽번호 텍스트(.txt)를 만들지 않음')
    ap.add_argument('--out', help='저장 폴더 (기본: INVEST_GEN_DIR 또는 E:\\Investment\\gen)')
    a = ap.parse_args()
    run(a.queries, a.kind, a.n, a.fmt, a.year_from, a.year_to, a.out, not a.no_text)
