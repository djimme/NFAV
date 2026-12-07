import io, json, os, re, sys, time, zipfile, threading
from concurrent.futures import ThreadPoolExecutor
import requests
W = sys.argv[1]; KEY = open(f'{W}/.k').read().strip(); OUT = f'{W}/docs'
need = json.load(open(f'{W}/doc_need.json'))
done = set()
for f in os.listdir(OUT):
    try: done |= {r['rcept'] for r in json.load(open(f'{OUT}/{f}'))}
    except Exception: pass
todo = [r for r in need if r not in done]
print('todo', len(todo), flush=True)
lock = threading.Lock(); last = [0.0]
def pace():
    with lock:
        w = 0.25 - (time.time() - last[0])
        if w > 0: time.sleep(w)
        last[0] = time.time()
def get(rc):
    for a in range(5):
        pace()
        try:
            b = requests.get('https://opendart.fss.or.kr/api/document.xml', params=dict(crtfc_key=KEY, rcept_no=rc), timeout=60).content
            if b[:2] != b'PK':
                s = b[:300].decode('utf-8', 'ignore')
                if '"020"' in s or '<status>020' in s: print('LIMIT', s, flush=True); os._exit(2)
                return {'rcept': rc, 'ok': False, 'err': s[:120]}
            z = zipfile.ZipFile(io.BytesIO(b)); names = z.namelist(); raw = z.read(names[0])
            head = raw[:400].lower()
            s = raw.decode('cp949', 'ignore') if (b'euc-kr' in head or b'ks_c_5601' in head) else raw.decode('utf-8', 'ignore')
            s = re.sub(r'<style.*?</style>', ' ', s, flags=re.S | re.I)
            t = re.sub(r'<[^>]+>', ' | ', s).replace('&nbsp;', ' ')
            t = re.sub(r'(\s*\|\s*)+', ' | ', t)
            return {'rcept': rc, 'ok': True, 'text': t[:8000]}
        except Exception as e:
            time.sleep(3 + a * 5)
    return {'rcept': rc, 'ok': False, 'err': 'fail'}
with ThreadPoolExecutor(5) as ex:
    for k in range(0, len(todo), 200):
        batch = list(ex.map(get, todo[k:k + 200]))
        json.dump(batch, open(f'{OUT}/p_{batch[0]["rcept"]}.json', 'w'), ensure_ascii=False)
        print(time.strftime('%H:%M:%S'), k + len(batch), 'ok', sum(r['ok'] for r in batch), flush=True)
print('DONE', flush=True)
