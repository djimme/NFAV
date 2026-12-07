"""
텐베거 백테스트 2차 분석 — derived/tenbagger_2020-03-19_2025-12-30.xlsx (backtest/tenbagger.py 산출물)를 읽어
업종×저평가 상호작용, 고점 10배 vs 끝까지 10배, 반년 단위 경로를 계산하고 Excel로 저장한다.

사용: python backtest/tb_v2_analysis.py [입력 xlsx] [출력 xlsx]
"""
import os, sys
import numpy as np, pandas as pd
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from fin_utils import save_styled_excel_multisheet

TAIL = ['조선', '기계', '반도체', '상사,자본재']   # 결과를 보고 묶은 순풍 업종 (예측 신호 아님)

def main(src, dst):
    x = pd.ExcelFile(src)
    A = x.parse('전체', dtype={'종목코드': str}); A['종목코드'] = A['종목코드'].str.zfill(6)
    A['순풍업종'] = np.where(A['WI26분야'].isin(TAIL), '순풍 업종', '그 외 업종')
    A['R1'] = A.PSR <= 0.5
    A['R4'] = A['R1'] & A['부채비율(%)'].between(150, 500) & (A['영업이익률(%)'] <= 7) & (A['시작일_시가총액_억원'] >= 1000)
    rows = []
    for f in ['R1', 'R4']:
        for t in ['순풍 업종', '그 외 업종']:
            for v in [True, False]:
                g = A[(A['순풍업종'] == t) & (A[f] == v)]
                rows.append({'필터': f, '업종': t, '통과': v, '종목수': len(g), '텐배거수': int(g['텐배거'].sum()),
                             '텐배거비율(%)': round(g['텐배거'].mean() * 100, 2) if len(g) else np.nan,
                             '중앙배수': round(g['주가배수'].median(), 2), '평균배수': round(g['주가배수'].mean(), 2),
                             '손실비율(%)': round((g['주가배수'] < 1).mean() * 100, 1)})
    inter = pd.DataFrame(rows)
    P = A[A['고점텐배거']].copy(); P['고점연도'] = P['고점일'].astype(str).str[:4]
    py = P.groupby('고점연도').agg(끝까지10배=('텐배거', 'sum'), 고점후반납=('텐배거', lambda s: int((~s).sum()))).reset_index()
    fd = P[~P['텐배거']].assign(고점대비=lambda d: (d['주가배수'] / d['고점배수'] - 1).round(3)).sort_values('고점배수', ascending=False)
    fd = fd[['종목코드', '종목명', 'WI26분야', '고점일', '고점배수', '주가배수', '고점대비']]
    B = x.parse('텐배거_기간별', dtype={'종목코드': str}); B['종목코드'] = B['종목코드'].str.zfill(6)
    cols = [c for c in B.columns if str(c)[:2] == '20' and len(str(c)) == 10]
    B = B.merge(A[['종목코드', '텐배거']], on='종목코드')
    E, F = B[B['텐배거']], B[~B['텐배거']]
    path = pd.DataFrame({'날짜': cols, '유지_중앙배수': E[cols].median().round(2).values, '반납_중앙배수': F[cols].median().round(2).values,
                         '유지_25%': E[cols].quantile(.25).round(2).values, '유지_75%': E[cols].quantile(.75).round(2).values,
                         '유지_로그상승비중': (np.log(E[cols].astype(float)).div(np.log(E['주가배수']), axis=0)).median().round(2).values})
    save_styled_excel_multisheet([('업종x저평가', inter), ('고점연도별', py), ('경로_반년', path), ('고점후반납', fd.round(2))], dst)
    print(inter.to_string()); print(py.to_string())

if __name__ == '__main__':
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'derived', 'tenbagger_2020-03-19_2025-12-30.xlsx')
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, 'derived', 'tenbagger_2020-03-19_analysis.xlsx')
    main(src, dst)
