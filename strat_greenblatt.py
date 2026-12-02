# strat_greenblatt.py
# Greenblatt Magic Formula 전략
#
# 이론:
#   Joel Greenblatt "The Little Book That Beats the Market" (2005).
#   두 개의 랭킹 합산으로 '좋은 기업을 싸게 사는' 종목 선정.
#
# 두 지표:
#   1. 수익수익률 (Earnings Yield) = EBIT ÷ EV = 1 / (EV/EBIT)  → 높을수록 저평가
#      (EV/EBIT가 낮으면 → 기업가치 대비 영업이익이 크다 → 싸다)
#      cfg["ev_metric"] 을 "EV/EBITDA" 로 두면 EBITDA 기준으로 계산한다 (감가상각비가 있는 종목만)
#   2. 자본수익률 (ROIC)          → 높을수록 우량 기업
#
# 선정 방식:
#   두 지표를 각각 랭킹 → 랭킹 합산이 낮은 상위 N개 종목 선정
#   (Greenblatt 원본: 시장 전체 대상, 금융·유틸리티 제외 권고)
#
# 필터 조건 (STRATEGY_CONFIG["greenblatt"] 참조):
#   - ROIC > 0, EV/EBIT 값 있음 (빈 값 = 영업적자 → 제외)
#   - EV/EBIT < 0 (영업흑자인데 EV 음수) 종목은 수익수익률 공동 1위로 넣고 '비고' 열에 적는다 (include_negative_ev)
#   - 부채비율 <= max_debt_ratio (기본값 150%)
#   - Top N 선정 (기본값 30)

import pandas as pd
from strat_utils import _recent_cols, _best_col, _normalize


def strategy_greenblatt(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """
    Magic Formula = 수익수익률(Earnings Yield) 랭킹 + 자본수익률(ROIC) 랭킹
    두 랭킹의 합이 낮은 종목이 우량.

    수익수익률 = 1 / (EV/EBIT)   (높을수록 좋음. ev_metric 으로 EV/EBITDA 선택 가능)
    자본수익률 = ROIC             (높을수록 좋음)
    """
    result = df.copy()

    ev_metric = cfg.get("ev_metric", "EV/EBIT")         # "EV/EBIT" 또는 "EV/EBITDA"
    ev_col   = _best_col(result, _recent_cols(result, "_" + ev_metric))
    roic_col = _best_col(result, _recent_cols(result, "(누적)_ROIC"))
    debt_col = _best_col(result, _recent_cols(result, "(누적)_부채비율"))

    if not ev_col or not roic_col:
        print(f"  ⚠️ Greenblatt 전략: 필요 컬럼 없음 ({ev_metric} 또는 ROIC)")
        return pd.DataFrame()

    result["EV배수_사용"] = pd.to_numeric(result[ev_col], errors="coerce")
    result["ROIC_사용"] = pd.to_numeric(result[roic_col], errors="coerce")

    # EV 배수가 빈 값이면 영업적자(또는 자료 없음), 음수이면 영업흑자인데 EV가 음수(순현금 > 시가총액)인 종목이다.
    #   include_negative_ev = True (2026-12-03 부터 기본): EV 음수 종목을 수익수익률 1위(공동)로 넣고 '비고' 열에 적는다.
    #     이론상 가장 싼 종목이지만 이자부부채가 덜 잡힌 종목일 수도 있어, 비고를 보고 종목마다 확인한다.
    #   False 면 뺀다.
    neg_ev = result["EV배수_사용"] < 0
    ok_ev = (result["EV배수_사용"] > 0) | (neg_ev if cfg.get("include_negative_ev", True) else False)
    result = result[
        result["ROIC_사용"].notna() & ok_ev & (result["ROIC_사용"] > 0)
    ].copy()

    # 부채비율 필터
    if debt_col:
        max_debt = cfg.get("max_debt_ratio", 150.0)
        result["부채비율_사용"] = pd.to_numeric(result[debt_col], errors="coerce")
        result = result[result["부채비율_사용"].fillna(999) <= max_debt]

    if len(result) == 0:
        return pd.DataFrame()

    # 수익수익률: 1 / EV 배수 → 높을수록 좋음
    result["수익수익률"] = 1.0 / result["EV배수_사용"]
    result["EV_음수"] = result["EV배수_사용"] < 0

    # 랭킹 (낮을수록 = 상위권). EV 음수 종목은 공동 1위
    result["EY_랭크"] = result["수익수익률"].where(~result["EV_음수"], float("inf")).rank(ascending=False)
    result.loc[result["EV_음수"], "수익수익률"] = float("nan")
    result["ROIC_랭크"] = result["ROIC_사용"].rank(ascending=False)
    result["Magic_랭크합"] = result["EY_랭크"] + result["ROIC_랭크"]

    # 비고: 종목마다 따로 알아야 할 것을 적는 열 (지금은 EV 음수 종목)
    #   참고 숫자(억원)는 전략 입력 표에 있는 최근 분기 재무상태표·최근 거래일 시가총액이다.
    def _amt(idx, col):
        v = pd.to_numeric(result.at[idx, col], errors="coerce") if col in result.columns else float("nan")
        return None if pd.isna(v) else float(v)

    #   EV 배수는 최근 사업연도 말 재무상태표와 최근 종가로 계산한 값이라(dartRatio.py), 그 뒤 분기에 현금이 줄었으면
    #   지금은 EV 가 양수일 수 있다. 그래서 최근 분기 값으로 다시 계산한 EV 를 함께 적는다.
    def _note(idx):
        if not result.at[idx, "EV_음수"]:
            return ""
        note = "EV 음수(최근 사업연도 말 재무 + 최근 종가 기준): 순현금이 시가총액보다 큰 영업흑자 종목 → 수익수익률 공동 1위로 넣음."
        if str(result.at[idx, "종목코드"]).startswith("9"):
            return note + " 외국 기업(외화 표시 재무제표)이라 환산·주식수 조정이 맞는지 확인 필요"
        cap, cash, debt = _amt(idx, "시가총액_억원"), _amt(idx, "DART_현금및현금성자산"), _amt(idx, "DART_이자부부채")
        if None in (cap, cash, debt):
            return note + " 이자부부채가 덜 잡혔거나 현금이 묶여 있는지 확인"
        ev_q = cap + debt + (_amt(idx, "DART_비지배지분") or 0) - cash
        note += f" 최근 분기: 시가총액 {cap:,.0f}억 · 현금 {cash:,.0f}억 · 이자부부채 {debt:,.0f}억 → EV {ev_q:+,.0f}억."
        if ev_q > 0:
            return note + " 최근 분기 기준으로는 EV 양수 — 연말 이후 현금이 줄었거나 부채가 늘었다. 싸다고 보기 전에 확인 필요"
        return note + " 최근 분기 기준으로도 음수. 이자부부채가 덜 잡혔거나 현금이 묶여 있는지(자회사 현금·예수금) 확인"
    result["비고"] = [_note(i) for i in result.index]
    n_neg_all = int(result["EV_음수"].sum())

    # Top N 선정
    top_n = cfg.get("top_n", 30)
    result = result.nsmallest(top_n, "Magic_랭크합")

    # 정규화 점수 (랭크합이 낮을수록 좋음 → 역수)
    result["Greenblatt_점수"] = _normalize(1 / result["Magic_랭크합"])

    output_cols = ["종목코드", "종목명", "마켓분야", "WI26분야", "KRICS섹터", "KRICS산업그룹",
                   "수익수익률", "ROIC_사용", "EY_랭크", "ROIC_랭크",
                   "Magic_랭크합", "Greenblatt_점수", "비고"]
    if "부채비율_사용" in result.columns:
        output_cols.insert(output_cols.index("수익수익률") + 1, "부채비율_사용")
    output_cols = [c for c in output_cols if c in result.columns]

    print(f"  📊 Greenblatt 전략: {len(result)}개 종목 선정 ({ev_metric} 기준). "
          f"EV 음수 영업흑자 종목: 후보 {n_neg_all}개 중 {int(result['EV_음수'].sum())}개 선정")
    return result[output_cols].rename(columns={
        "ROIC_사용": "ROIC(%)",
        "부채비율_사용": "부채비율(%)",
    })
