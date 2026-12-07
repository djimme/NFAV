import json, glob, re, sys
import pandas as pd
W = sys.argv[1]
def cells(t): return [c.strip() for c in t.split('|') if c.strip()]
def num(s):
    try: return float(s.replace(',', '').replace('%', '').strip())
    except Exception: return None
def find(cs, labels, start=0, stop=None):
    stop = stop or len(cs)
    for i in range(start, stop):
        k = cs[i].replace(' ', '')
        if any(k.startswith(l) for l in labels):
            return i
    return None
def val(cs, i):
    return cs[i + 1] if i is not None and i + 1 < len(cs) else None
rows = []
for p in sorted(glob.glob(f'{W}/docs_fix/*.json')):
    for r in json.load(open(p)):
        if not r.get('ok'): rows.append({'rcept': r['rcept'], 'ok': False}); continue
        cs = cells(r['text'])
        a = find(cs, ['2.계약내역', '2.계약']) or 0
        b = find(cs, ['3.계약상대', '3.계약'], a + 1) or len(cs)
        amt = num(val(cs, find(cs, ['계약금액총액', '계약금액(원)', '계약금액'], a, b)) or '')
        if amt is None:
            amt = num(val(cs, find(cs, ['확정계약금액'], a, b)) or '')
        sales = num(val(cs, find(cs, ['최근매출액', '최근매출'], a, b)) or '')
        ratio = num(val(cs, find(cs, ['매출액대비', '매출(%)', '매출%'], a, b)) or '')
        cond = val(cs, find(cs, ['조건부계약여부'], a, b))
        party = val(cs, b) if b < len(cs) else None
        rel = val(cs, find(cs, ['-회사와의관계', '회사와의관계', '-회사와의', '-'], b + 1, min(len(cs), b + 4) if b < len(cs) else None))
        region = val(cs, find(cs, ['4.판매ㆍ공급지역', '4.판매·공급지역', '판매ㆍ공급지역', '4.매ㆍ공급']))
        i = find(cs, ['5.계약기간'])
        ds_ = [c for c in (cs[i + 1:i + 7] if i is not None else []) if re.match(r'^\d{4}[-.]\d{2}[-.]\d{2}', c)]
        st = ds_[0][:10].replace('.', '-') if len(ds_) > 0 else None; en = ds_[1][:10].replace('.', '-') if len(ds_) > 1 else None
        cdate = val(cs, find(cs, ['7.계약(수주)일자', '8.계약(수주)일자', '계약(수주)일자']))
        reserve = val(cs, find(cs, ['유보기한']))
        kind = val(cs, find(cs, ['1.판매ㆍ공급계약구분', '1.판매ㆍ공급계약내용']))
        cname = val(cs, find(cs, ['-체결계약명']))
        rows.append(dict(rcept=r['rcept'], ok=True, amount=amt, sales=sales, ratio=ratio, cond=cond, party=party, rel=rel, region=region,
                         start=st, end=en, cdate=cdate, reserve=reserve, kind=kind, cname=cname, title=cs[0][:80] if cs else None))
D = pd.DataFrame(rows)
if 'amount' in D:
    D['ratio_calc'] = D.amount / D.sales * 100
    D['ratio_f'] = D.ratio.fillna(D.ratio_calc)
D.to_pickle(f'{W}/docs_parsed.pkl')
print(len(D), D.ok.mean().round(3), D[D.ok][['amount', 'sales', 'ratio', 'ratio_f']].notna().mean().round(3).to_dict())
print(D[D.ok].head(8)[['rcept', 'amount', 'sales', 'ratio', 'party', 'rel', 'region', 'start', 'end']].to_string())
