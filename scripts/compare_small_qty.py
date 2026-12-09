"""소액 계좌에서 사다리 단계별 주문 수량 측정 (2026-12-10).

질문: 100만원 계좌(슬롯당 20% = 20만원)에서 4:3:3 금액 배분(현재 설정)이면 1단계(8만원)가 0주가 되는
신호가 얼마나 되나. 그 신호들은 어떻게 처리되고(일부 단계만 주문 / 통째로 건너뜀) 사후 성과는 어땠나.

모든 과거 reversal 신호(지수 조건 포함, 슬롯 제한 없이)에 대해 다음날 사다리(전일 종가 -3/-6/-10틱) 수량을
현재 엔진 함수(ladder_prices, ladder_qty)로 계산한다. 사후 성과는 신호일 종가 → 10거래일 뒤 종가(방향 판단용 근사).
마지막에 run_panel 로 금액배분 vs 주식수배분을 최신 일봉까지 다시 돌린다.

  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_small_qty.py > data/backtest_small_qty_2026-12-10.txt
"""
import os
import time

import numpy as np
import pandas as pd

from kis_trader.backtest import Costs, Panel, run_panel
from kis_trader.cli import load_cfg
from kis_trader.data import load_marcap, market_proxy
from kis_trader.strategies import Reversal

base = dict(max_positions=4, pos_weight=0.20, drop5=-0.15, rsi_max=30, mkt_ret5=-0.04, mkt_dd20=-0.07,
            ladder_ticks=(-3, -6, -10), ladder_weights=(0.4, 0.3, 0.3), max_hold=20,
            tp_levels=((0.08, 0.3), (0.12, 0.3)), stop_pct=0.15, runner_slot=0.5)
EQUITIES = [1_000_000, 1_500_000, 3_000_000]
HORIZON = 10


def extend_with_daily(data, folder="data/daily"):
    """compare_small.py 와 같음: marcap 이후 구간을 data/daily 로 이어 붙인다."""
    n = 0
    for code, d in data.items():
        p = os.path.join(folder, f"{code}.csv")
        if not os.path.exists(p):
            continue
        x = pd.read_csv(p, parse_dates=["date"]).set_index("date").sort_index()
        last = d.index[-1]
        if last not in x.index or x.index[-1] <= last:
            continue
        k = d.at[last, "close"] / x.at[last, "close"]
        new = x[x.index > last]
        add = pd.DataFrame({
            "open": new["open"] * k, "high": new["high"] * k, "low": new["low"] * k, "close": new["close"] * k,
            "volume": new["volume"] / k, "value": new["value"],
            "admin": bool(d["admin"].iloc[-1]), "mcap": d["mcap"].iloc[-1] * new["close"] / x.at[last, "close"],
        }, index=new.index)
        add = add[(add["volume"] > 0) & (add["open"] > 0)]
        data[code] = pd.concat([d, add])
        n += 1
    return n


t0 = time.time()
cfg = load_cfg("config.yaml")
data, _ = load_marcap("data/marcap", markets=("KOSPI",))
n_ext = extend_with_daily(data)
idx = market_proxy(data)["close"]
costs = Costs(**(cfg.get("costs") or {}))
amt_s = Reversal(**base)
shr_s = Reversal(**{**base, "ladder_alloc": "shares"})
P = Panel(data, [amt_s], idx)
print(f"# 패널 준비 ({time.time() - t0:.0f}초), 마지막 날 {idx.index[-1].date()}, 연장 {n_ext}종목", flush=True)
print("# 주의: marcap 은 수정주가라 과거 가격 수준이 실제 주문 당시와 다를 수 있다(액면분할 등).")

# ---------- 1) 신호별 사다리 수량 ----------
start = np.searchsorted(P.dates, pd.Timestamp("2019-07-01"))
rows = []
ks, js = np.nonzero(P.sig[amt_s.name])
for k, j in zip(ks, js):
    if k < start or k + 1 >= len(P.dates):
        continue
    pc = P.C[k, j]
    if pc != pc:
        continue
    lims = amt_s.ladder_prices(pc, P.ATR[k, j])
    fwd = P.C[k + HORIZON, j] / pc - 1 if k + HORIZON < len(P.dates) else np.nan
    r = {"date": P.dates[k], "code": P.codes[j], "close": pc, "fwd": fwd}
    for eq in EQUITIES:
        budget = eq * amt_s.pos_weight
        qa = amt_s.ladder_qty(budget, lims)
        qs = shr_s.ladder_qty(budget, lims)
        r[f"a1_{eq}"] = qa[0]
        r[f"astate_{eq}"] = "전부" if all(qa) else ("건너뜀" if not any(qa) else "일부")
        r[f"ause_{eq}"] = sum(q * p for q, p in zip(qa, lims)) / budget
        r[f"sstate_{eq}"] = "건너뜀" if not any(qs) else ("1주만" if sum(qs) == 1 else "2주+")
        r[f"suse_{eq}"] = sum(q * p for q, p in zip(qs, lims)) / budget
    rows.append(r)
df = pd.DataFrame(rows)
print(f"\n## 1. 신호별 사다리 수량 (2019-07~, 신호 {len(df)}건, 신호일 수 {df.date.nunique()}, 슬롯 제한 없이 전부)")
print("가격대별 신호 수:", pd.cut(df.close, [0, 20e3, 50e3, 80e3, 200e3, 1e9],
                            labels=["<2만", "2~5만", "5~8만", "8~20만", "20만+"]).value_counts(sort=False).to_dict())
for eq in EQUITIES:
    b = eq * amt_s.pos_weight
    print(f"\n### 계좌 {eq/1e4:,.0f}만원 (슬롯 {b/1e4:,.0f}만원, 1단계 {b*0.4/1e4:,.0f}만원)")
    print(f"- 금액배분(현재): 1단계 0주 {(df[f'a1_{eq}'] == 0).mean():.1%}  · 상태 "
          + ", ".join(f"{k} {v:.1%}" for k, v in df[f'astate_{eq}'].value_counts(normalize=True).items())
          + f"  · 주문 금액/슬롯예산 평균 {df[f'ause_{eq}'].mean():.0%}")
    print(f"- 주식수배분:     상태 "
          + ", ".join(f"{k} {v:.1%}" for k, v in df[f'sstate_{eq}'].value_counts(normalize=True).items())
          + f"  · 주문 금액/슬롯예산 평균 {df[f'suse_{eq}'].mean():.0%}")
    g = df.groupby(f"astate_{eq}")["fwd"].agg(["count", "mean", "median", lambda x: (x > 0).mean()])
    g.columns = ["건수", f"{HORIZON}일 평균", "중앙값", "상승비율"]
    print(f"- 금액배분 상태별 사후 {HORIZON}일 수익(신호일 종가 기준, 근사):")
    print(g.to_string(float_format=lambda x: f"{x:.3f}"))

# 최근 구간(2024~) 만 따로
rec = df[df.date >= "2024-01-01"]
print(f"\n### 2024~ 만 ({len(rec)}건), 계좌 100만원")
print(f"- 금액배분 1단계 0주 {(rec['a1_1000000'] == 0).mean():.1%}, 상태 "
      + ", ".join(f"{k} {v:.1%}" for k, v in rec['astate_1000000'].value_counts(normalize=True).items()))
print(f"- 주식수배분 상태 "
      + ", ".join(f"{k} {v:.1%}" for k, v in rec['sstate_1000000'].value_counts(normalize=True).items()))

# ---------- 2) 전체 백테스트 재실행 (최신 일봉까지) ----------
print("\n## 2. run_panel: 금액배분 vs 주식수배분 (슬롯·현금·체결 반영)")
out = []
for name, eq, s in [("100만·금액배분(현재)", 1_000_000, amt_s), ("100만·주식수배분", 1_000_000, shr_s),
                    ("150만·금액배분", 1_500_000, amt_s), ("150만·주식수배분", 1_500_000, shr_s),
                    ("3천만·금액배분(기준)", 30_000_000, amt_s)]:
    for st, en in [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None)]:
        r = run_panel(P, [s], cash=eq, costs=costs, start=st, end=en)
        sm, t = r.summary(), r.trades
        g = t.groupby(["code", "date_in"]).agg(pnl=("pnl", "sum")) if len(t) else pd.DataFrame({"pnl": []})
        out.append({"변형": name, "구간": f"{st[:7]}~{(en or '현재')[:7]}", "연환산": sm["연환산"], "MDD": sm["MDD"],
                    "최악의달": sm["최악의달"], "포지션수": len(g), "승률": (g.pnl > 0).mean() if len(g) else np.nan,
                    "평균비중": r.exposure.mean(), "주문/체결": "{}/{}".format(*r.orders.get("reversal", (0, 0)))})
    print(f"# {name} 완료 ({time.time() - t0:.0f}초)", flush=True)
o = pd.DataFrame(out)
pd.set_option("display.width", 240)
for per, g in o.groupby("구간", sort=False):
    print(f"\n##### {per}")
    print(g.drop(columns="구간").to_string(index=False, float_format=lambda x: f"{x:,.3f}"))
