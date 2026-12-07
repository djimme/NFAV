"""
공급계약 공시 원문에서 계약금액·최근매출액·매출액대비(%)·계약상대·지역·기간을 뽑는다.
입력: derived/tb_cache/doc_need.json (접수번호 목록)
출력: derived/tb_cache/contract_docs/{접수번호앞6}.json  (월 단위 묶음, 재실행 시 이어받기)
사용: python backtest/tb_contract_docs.py   (한 번에 끝나지 않으면 다시 실행)
"""
import io, json, os, re, sys, time, zipfile
from concurrent.futures import ThreadPoolExecutor
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
import requests
from fin_utils import get_env
from dartReport import fetch_document
KEY = get_env('DART_API_KEY'); OUT = 'derived/tb_cache/contract_docs2'; os.makedirs(OUT, exist_ok=True)

def text(rcept):
    """원문 zip은 dartReport.fetch_document 로 받는다 (2026-12-05 공용화 — 재시도·한도 초과 처리 같음)."""
    try:
        b = fetch_document(rcept, retries=4, timeout=60)
    except RuntimeError as e:
        raise SystemExit(str(e))
    except Exception:
        return None
    if b is None:
        return None
    z = zipfile.ZipFile(io.BytesIO(b)); raw = z.read(z.namelist()[0])
    s = raw.decode('cp949', 'ignore') if b'euc-kr' in raw[:300].lower() or b'EUC-KR' in raw[:300] else raw.decode('utf-8', 'ignore')
    s = re.sub(r'<style.*?</style>', ' ', s, flags=re.S | re.I)
    t = re.sub(r'<[^>]+>', ' | ', s).replace('&nbsp;', ' ')
    return re.sub(r'(\s*\|\s*)+', ' | ', t)

def after(t, label, n=1):
    i = t.find(label)
    if i < 0: return None
    cells = [c.strip() for c in t[i + len(label):].split('|')]
    cells = [c for c in cells if c]
    return cells[:n] if n > 1 else (cells[0] if cells else None)

def num(s):
    try: return float(str(s).replace(',', '').replace('%', '').strip())
    except Exception: return None

def parse(rcept):
    t = text(rcept)
    if t is None: return {'rcept': rcept, 'ok': False}
    period = after(t, '계약기간', 4) or []
    return {'rcept': rcept, 'ok': True,
            'name': after(t, '체결계약명'),
            'amount': num(after(t, '계약금액')),
            'sales': num(after(t, '최근매출액')),
            'ratio': num(after(t, '매출액대비')),
            'party': after(t, '계약상대'),
            'region': after(t, '판매ㆍ공급지역') or after(t, '공급지역'),
            'period': period,
            'contract_date': after(t, '계약(수주)일자') or after(t, '계약일자'),
            'raw': t[:6000]}

def main():
    need = json.load(open('derived/tb_cache/doc_need.json'))
    done = set()
    for f in os.listdir(OUT):
        if f.endswith('.json'):
            try: done |= {r['rcept'] for r in json.load(open(f'{OUT}/{f}', encoding='utf-8'))}
            except Exception: pass
    todo = [r for r in need if r not in done]
    print('todo', len(todo), flush=True)
    t0 = time.time()
    with ThreadPoolExecutor(6) as ex:
        for k in range(0, len(todo), 300):
            if time.time() - t0 > 130: break
            batch = list(ex.map(parse, todo[k:k + 300]))
            json.dump(batch, open(f'{OUT}/part_{batch[0]["rcept"]}.json', 'w', encoding='utf-8'), ensure_ascii=False)
            print('saved', k + len(batch), 'ok', sum(r['ok'] for r in batch), round(time.time() - t0), flush=True)

if __name__ == '__main__':
    main()
