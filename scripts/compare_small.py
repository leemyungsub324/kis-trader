"""소액 계좌(100만원)에서 사다리 수량 배분 비교 (2026-12-06).

근거: 종목당 20%=20만원을 4:3:3 금액으로 나누면 8만원 넘는 종목은 0주 → 신호를 못 산다.

  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_small.py > data/backtest_small_2026-12-06.txt
"""
import os
import time

import pandas as pd

from kis_trader.backtest import Costs, Panel, run_panel
from kis_trader.cli import load_cfg
from kis_trader.data import load_marcap, market_proxy
from kis_trader.strategies import Reversal

base = dict(max_positions=4, pos_weight=0.20, drop5=-0.15, rsi_max=30, mkt_ret5=-0.04, mkt_dd20=-0.07,
            ladder_ticks=(-3, -6, -10), ladder_weights=(0.4, 0.3, 0.3), max_hold=20,
            tp_levels=((0.08, 0.3), (0.12, 0.3)), stop_pct=0.15, runner_slot=0.5)
VARIANTS = [
    ("기준 3천만·금액배분", 30_000_000, {}),
    ("A 100만·금액배분(현재)", 1_000_000, {}),
    ("B 100만·주식수배분", 1_000_000, dict(ladder_alloc="shares")),
    ("C 100만·주식수배분·3×30%", 1_000_000, dict(ladder_alloc="shares", max_positions=3, pos_weight=0.30)),
    ("D 100만·주식수배분·2×45%", 1_000_000, dict(ladder_alloc="shares", max_positions=2, pos_weight=0.45)),
    ("E 300만·주식수배분", 3_000_000, dict(ladder_alloc="shares")),
    ("F 300만·금액배분", 3_000_000, {}),
]
PERIODS = [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None)]

t0 = time.time()
cfg = load_cfg("config.yaml")
data, _ = load_marcap("data/marcap", markets=("KOSPI",))


def extend_with_daily(data, folder="data/daily"):
    """marcap 이 끝난 뒤 구간을 엔진 일봉 캐시(data/daily, 수정 없는 원 가격)로 이어 붙인다.
    겹치는 날 종가 비율로 가격 수준을 맞추고, 시총은 종가 비율로 늘린다. 캐시에 없는 종목은 그대로 끝난다."""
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


n_ext = extend_with_daily(data)
idx = market_proxy(data)["close"]
costs = Costs(**(cfg.get("costs") or {}))
panel = Panel(data, [Reversal(**base)], idx)
print(f"# 패널 준비 ({time.time() - t0:.0f}초), 마지막 날 {idx.index[-1].date()}, 연장 {n_ext}종목", flush=True)
rows = []
for name, cash, kw in VARIANTS:
    s = Reversal(**{**base, **kw})
    for start, end in PERIODS:
        r = run_panel(panel, [s], cash=cash, costs=costs, start=start, end=end)
        sm, t = r.summary(), r.trades
        g = t.groupby(["code", "date_in"]).agg(pnl=("pnl", "sum")) if len(t) else pd.DataFrame({"pnl": []})
        rows.append({"변형": name, "구간": f"{start[:7]}~{(end or '현재')[:7]}",
                     "연환산": sm["연환산"], "MDD": sm["MDD"], "최악의달": sm["최악의달"],
                     "포지션수": len(g), "승률": (g.pnl > 0).mean() if len(g) else float("nan"),
                     "평균비중": r.exposure.mean(), "주문/체결": "{}/{}".format(*r.orders.get("reversal", (0, 0)))})
    print(f"# {name} 완료 ({time.time() - t0:.0f}초)", flush=True)

out = pd.DataFrame(rows)
pd.set_option("display.width", 240)
pd.set_option("display.float_format", lambda x: f"{x:,.3f}")
for per, g in out.groupby("구간", sort=False):
    print(f"\n##### {per}")
    print(g.drop(columns="구간").to_string(index=False))
