"""소액 계좌(100만원): 종목 비중 20/25/30% × 사다리 배분(금액/주식 수) 6조합 (2026-12-20).

  금액   ladder_alloc 기본(단계별 금액 = 예산 × 40/30/30%) + min1_cap 20만 (현재 실전)
  주식수 ladder_alloc: shares (예산 ÷ 평균 주문가 = 총 주식 수를 40/30/30%로 나눔)
주식 수 배분은 예산 ≥ 1주 값이면 최소 1주라 min1_cap 이 바뀌는 게 없다(같은 값을 넣어 둠).
백테스트는 config 의 limits 를 적용하지 않는다 → 30% 는 position_frac 을 30% 이상으로 올린다는 전제.

  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_small_weight.py > data/backtest_small_weight_2026-12-20.txt
"""
import time

import numpy as np
import pandas as pd

from kis_trader.backtest import Costs, Panel, run_panel
from kis_trader.cli import load_cfg
from kis_trader.data import load_marcap, market_proxy
from kis_trader.strategies import Reversal

_src = open("scripts/compare_small_qty.py", encoding="utf-8").read()
_ns = {"os": __import__("os"), "pd": pd}
exec(_src[_src.index("def extend_with_daily"):_src.index("t0 = time.time()")], _ns)
extend_with_daily = _ns["extend_with_daily"]

base = dict(max_positions=4, drop5=-0.15, rsi_max=30, mkt_ret5=-0.04, mkt_dd20=-0.07,
            ladder_ticks=(-3, -6, -10), ladder_weights=(0.4, 0.3, 0.3), max_hold=20,
            tp_levels=((0.08, 0.3), (0.12, 0.3)), stop_pct=0.15, runner_slot=0.5, min1_cap=200_000)
VARIANTS = []
for w in (0.20, 0.25, 0.30):
    VARIANTS.append((f"{w:.0%} 금액" + (" (현재)" if w == 0.20 else ""), Reversal(**base, pos_weight=w)))
    VARIANTS.append((f"{w:.0%} 주식수", Reversal(**base, pos_weight=w, ladder_alloc="shares")))
PERIODS = [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None), ("2025-01-01", None)]
EQ = 1_000_000

t0 = time.time()
cfg = load_cfg("config.yaml")
data, _ = load_marcap("data/marcap", markets=("KOSPI",))
n_ext = extend_with_daily(data)
idx = market_proxy(data)["close"]
costs = Costs(**(cfg.get("costs") or {}))
P = Panel(data, [VARIANTS[0][1]], idx)
print(f"# 패널 준비 ({time.time() - t0:.0f}초), 마지막 날 {idx.index[-1].date()}, 연장 {n_ext}종목", flush=True)

rows, yearly = [], {}
for name, s in VARIANTS:
    for st, en in PERIODS:
        r = run_panel(P, [s], cash=EQ, costs=costs, start=st, end=en)
        sm, t = r.summary(), r.trades
        if len(t):
            t = t.assign(amt=(t.pnl / t.ret.replace(0, np.nan)).abs())
            g = t.groupby(["code", "date_in"]).agg(pnl=("pnl", "sum"), amt=("amt", "max"))
        else:
            g = pd.DataFrame({"pnl": [], "amt": []})
        rows.append({"변형": name, "구간": f"{st[:7]}~{(en or '현재')[:7]}",
                     "연환산": sm["연환산"], "MDD": sm["MDD"], "연환산/MDD": sm["연환산"] / -sm["MDD"] if sm["MDD"] else np.nan,
                     "최악의달": sm["최악의달"], "포지션수": len(g), "승률": (g.pnl > 0).mean() if len(g) else np.nan,
                     "평균비중": r.exposure.mean(), "최대비중": r.exposure.max(),
                     "투입평균(만)": g.amt.mean() / 1e4 if len(g) else np.nan,
                     "최악거래(만)": g.pnl.min() / 1e4 if len(g) else np.nan,
                     "최종(만)": r.equity.iloc[-1] / 1e4,
                     "주문/체결": "{}/{}".format(*r.orders.get("reversal", (0, 0)))})
        if en is None and st == "2019-07-01":
            e = r.equity
            yearly[name] = e.resample("YE").last().pct_change().fillna(e.resample("YE").last().iloc[0] / e.iloc[0] - 1)
    print(f"# {name} 완료 ({time.time() - t0:.0f}초)", flush=True)

out = pd.DataFrame(rows)
pd.set_option("display.width", 260)
fmt = lambda x: f"{x:,.3f}"
for per, g in out.groupby("구간", sort=False):
    print(f"\n##### 계좌 100만 · {per}")
    print(g.drop(columns=["구간"]).to_string(index=False, float_format=fmt))
yr = pd.DataFrame(yearly)
yr.index = yr.index.year
print("\n##### 연도별 수익률 (2019-07~현재 한 번의 실행, 2019는 7월부터, 2026은 현재까지)")
print(yr.T.to_string(float_format=lambda x: f"{x:+.1%}"))
