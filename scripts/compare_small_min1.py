"""소액 계좌: 금액배분으로 0주인 신호도 1주 가격이 상한 이하면 1주는 산다 (2026-12-10).

변형
  A   금액배분(현재 엔진)
  A'  금액배분을 '주문 수량 고정' 방식으로 다시 구현(대조군. A와 거의 같아야 함)
  G20 A' + 전 단계 0주이고 1단계 주문가 ≤ 20만원이면 1단계 1주
  G20e 실제 옵션 Reversal(min1_cap=200000) — 금액배분 엔진 경로 그대로
  G10 같은 규칙, 상한 10만원
  B   주식수배분
1주 포지션은 tp_left 상 +8%에서 전량 익절된다(러너 없음) — 백테스트도 같은 함수를 쓴다.

  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_small_min1.py > data/backtest_small_min1_2026-12-10.txt
"""
import importlib.util
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd

from kis_trader.backtest import Costs, Panel, run_panel
from kis_trader.cli import load_cfg
from kis_trader.data import load_marcap, market_proxy
from kis_trader.strategies import Reversal

# compare_small_qty.py 의 extend_with_daily 만 가져온다(모듈 전체 실행 방지: 소스에서 함수만 추출)
_src = open("scripts/compare_small_qty.py", encoding="utf-8").read()
_ns = {"os": __import__("os"), "pd": pd}
exec(_src[_src.index("def extend_with_daily"):_src.index("t0 = time.time()")], _ns)
extend_with_daily = _ns["extend_with_daily"]


@dataclass
class Fixed(Reversal):
    """주문 수량을 신호 시점에 금액배분으로 정하고, 옵션으로 1주 보장."""
    min1_cap: float = 0.0

    def ladder_qty(self, budget, prices):
        q = [int(budget * w // p) for w, p in zip(self.ladder_weights, prices)]
        if not any(q) and self.min1_cap and prices[0] <= min(self.min1_cap, budget):
            q[0] = 1
        return q


base = dict(max_positions=4, pos_weight=0.20, drop5=-0.15, rsi_max=30, mkt_ret5=-0.04, mkt_dd20=-0.07,
            ladder_ticks=(-3, -6, -10), ladder_weights=(0.4, 0.3, 0.3), max_hold=20,
            tp_levels=((0.08, 0.3), (0.12, 0.3)), stop_pct=0.15, runner_slot=0.5)
VARIANTS = [
    ("A 금액배분(현재)", Reversal(**base)),
    ("A' 금액배분·고정수량", Fixed(**base, ladder_alloc="shares")),
    ("G20 +1주보장 20만", Fixed(**base, ladder_alloc="shares", min1_cap=200_000)),
    ("G20e 엔진 min1_cap", Reversal(**base, min1_cap=200_000)),
    ("G10 +1주보장 10만", Fixed(**base, ladder_alloc="shares", min1_cap=100_000)),
    ("B 주식수배분", Reversal(**base, ladder_alloc="shares")),
]
PERIODS = [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None), ("2025-01-01", None)]

t0 = time.time()
cfg = load_cfg("config.yaml")
data, _ = load_marcap("data/marcap", markets=("KOSPI",))
n_ext = extend_with_daily(data)
idx = market_proxy(data)["close"]
costs = Costs(**(cfg.get("costs") or {}))
P = Panel(data, [VARIANTS[0][1]], idx)
print(f"# 패널 준비 ({time.time() - t0:.0f}초), 마지막 날 {idx.index[-1].date()}, 연장 {n_ext}종목", flush=True)

rows = []
for eq in (1_000_000, 1_500_000):
    for name, s in VARIANTS:
        for st, en in PERIODS:
            r = run_panel(P, [s], cash=eq, costs=costs, start=st, end=en)
            sm, t = r.summary(), r.trades
            if len(t):
                g = t.groupby(["code", "date_in"]).agg(pnl=("pnl", "sum"), qty=("qty", "sum") if "qty" in t else ("pnl", "size"))
            else:
                g = pd.DataFrame({"pnl": [], "qty": []})
            rows.append({"계좌": f"{eq/1e4:.0f}만", "변형": name, "구간": f"{st[:7]}~{(en or '현재')[:7]}",
                         "연환산": sm["연환산"], "MDD": sm["MDD"], "최악의달": sm["최악의달"],
                         "포지션수": len(g), "승률": (g.pnl > 0).mean() if len(g) else np.nan,
                         "평균비중": r.exposure.mean(), "주문/체결": "{}/{}".format(*r.orders.get("reversal", (0, 0)))})
        print(f"# {eq/1e4:.0f}만 {name} 완료 ({time.time() - t0:.0f}초)", flush=True)

out = pd.DataFrame(rows)
pd.set_option("display.width", 240)
for (eq, per), g in out.groupby(["계좌", "구간"], sort=False):
    print(f"\n##### 계좌 {eq} · {per}")
    print(g.drop(columns=["계좌", "구간"]).to_string(index=False, float_format=lambda x: f"{x:,.3f}"))
