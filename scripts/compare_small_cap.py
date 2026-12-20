"""소액 계좌(100만원): 비중을 올릴 때 min1_cap(1주 보장 상한)도 올려야 하나 (2026-12-20).

min1_cap: 사다리(금액배분) 전 단계 0주일 때 1단계 주문가 ≤ min(min1_cap, 예산)이면 1주.
  '20만' = 현재 값, '예산' = 1e9 (사실상 예산까지 1주 허용).
  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_small_cap.py > data/backtest_small_cap_2026-12-20.txt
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

base = dict(drop5=-0.15, rsi_max=30, mkt_ret5=-0.04, mkt_dd20=-0.07,
            ladder_ticks=(-3, -6, -10), ladder_weights=(0.4, 0.3, 0.3), max_hold=20,
            tp_levels=((0.08, 0.3), (0.12, 0.3)), stop_pct=0.15, runner_slot=0.5)
VARIANTS = [("4×20% cap20만 (현재)", 4, 0.20, 200_000), ("4×20% cap예산", 4, 0.20, 1e9),
            ("4×40% cap20만", 4, 0.40, 200_000), ("4×40% cap예산", 4, 0.40, 1e9),
            ("3×33% cap20만", 3, 0.33, 200_000), ("3×33% cap예산", 3, 0.33, 1e9)]
PERIODS = [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None), ("2025-01-01", None)]

t0 = time.time()
cfg = load_cfg("config.yaml")
data, _ = load_marcap("data/marcap", markets=("KOSPI",))
extend_with_daily(data)
idx = market_proxy(data)["close"]
costs = Costs(**(cfg.get("costs") or {}))
P = Panel(data, [Reversal(**base)], idx)
print(f"# 패널 준비 ({time.time() - t0:.0f}초), 마지막 날 {idx.index[-1].date()}", flush=True)

rows, yearly = [], {}
for name, n, w, cap in VARIANTS:
    s = Reversal(**base, max_positions=n, pos_weight=w, min1_cap=cap)
    for st, en in PERIODS:
        r = run_panel(P, [s], cash=1_000_000, costs=costs, start=st, end=en)
        sm, t = r.summary(), r.trades
        if len(t):
            t = t.assign(amt=(t.pnl / t.ret.replace(0, np.nan)).abs())
            g = t.groupby(["code", "date_in"]).agg(pnl=("pnl", "sum"), amt=("amt", "max"), entry=("entry", "first"))
        else:
            g = pd.DataFrame({"pnl": [], "amt": [], "entry": []})
        rows.append({"변형": name, "구간": f"{st[:7]}~{(en or '현재')[:7]}", "연환산": sm["연환산"], "MDD": sm["MDD"],
                     "연환산/MDD": sm["연환산"] / -sm["MDD"], "최악의달": sm["최악의달"], "포지션수": len(g),
                     "20만+포지션": int((g.entry > 200_000).sum()) if len(g) else 0,
                     "승률": (g.pnl > 0).mean() if len(g) else np.nan, "평균비중": r.exposure.mean(),
                     "손익합(만)": g.pnl.sum() / 1e4, "주문/체결": "{}/{}".format(*r.orders.get("reversal", (0, 0)))})
        if st == "2019-07-01" and en is None:
            ye = r.equity.resample("YE").last()
            yearly[name] = ye.pct_change().fillna(ye.iloc[0] / r.equity.iloc[0] - 1)
    print(f"# {name} 완료 ({time.time() - t0:.0f}초)", flush=True)

out = pd.DataFrame(rows)
pd.set_option("display.width", 240)
for per, g in out.groupby("구간", sort=False):
    print(f"\n##### 계좌 100만 · {per}")
    print(g.drop(columns=["구간"]).to_string(index=False, float_format=lambda x: f"{x:,.3f}"))
yr = pd.DataFrame(yearly); yr.index = yr.index.year
print("\n##### 연도별 (2019-07~현재)")
print(yr.T.to_string(float_format=lambda x: f"{x:+.1%}"))
