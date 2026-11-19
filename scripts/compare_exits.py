"""투매 반등(reversal) 청산 규칙 비교: 전량 익절·손절 vs 분할 익절·손절 (2026-11-20).

  docker run --rm -v "$PWD":/app -w /app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_exits.py > data/backtest_exits_2026-11-20.txt
"""
import time

import pandas as pd

from kis_trader.backtest import Costs, Panel, run_panel
from kis_trader.cli import load_cfg
from kis_trader.data import load_marcap, market_proxy
from kis_trader.strategies import Reversal

base = dict(max_positions=4, pos_weight=0.20, drop5=-0.15, rsi_max=30, mkt_ret5=-0.04, mkt_dd20=-0.07,
            ladder_ticks=(-3, -6, -10), ladder_weights=(0.4, 0.3, 0.3), max_hold=20)
TP2 = ((0.08, 0.3), (0.12, 0.3))
VARIANTS = {
    "A 이전(익절10%전량·손절15%)": dict(tp_pct=0.10, stop_pct=0.15),
    "B 새 규칙(분할익절+분할손절)": dict(tp_levels=TP2, stop_levels=((0.05, 0.5), (0.12, 1.0))),
    "C 분할익절만(손절15%)": dict(tp_levels=TP2, stop_pct=0.15),
    "D 분할손절만(익절10%)": dict(tp_pct=0.10, stop_levels=((0.05, 0.5), (0.12, 1.0))),
    "E 분할익절+손절 -8%절반/-15%": dict(tp_levels=TP2, stop_levels=((0.08, 0.5), (0.15, 1.0))),
}
PERIODS = [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None)]

t0 = time.time()
cfg = load_cfg("config.yaml")
data, _ = load_marcap("data/marcap", markets=("KOSPI",))
idx = market_proxy(data)["close"]
costs = Costs(**(cfg.get("costs") or {}))
panel = Panel(data, [Reversal(**base)], idx)        # 진입 신호는 모든 변형이 같다
print(f"# 패널 준비 ({time.time() - t0:.0f}초)", flush=True)
rows = []
for name, kw in VARIANTS.items():
    s = Reversal(**{**base, **kw})
    for start, end in PERIODS:
        r = run_panel(panel, [s], cash=30_000_000, costs=costs, start=start, end=end)
        sm, t = r.summary(), r.trades
        # 분할 매도는 한 포지션에 여러 줄 → 포지션(종목·진입일) 단위로 묶어 승률을 본다
        g = t.groupby(["code", "date_in"]).agg(pnl=("pnl", "sum"), cost=("entry", "first"))
        pos_n = len(g)
        why = t.why.str.replace(r"\d", "", regex=True).value_counts()
        rows.append({"변형": name, "구간": f"{start[:4]}~{(end or '현재')[:4]}",
                     "연환산": sm["연환산"], "MDD": sm["MDD"], "최악의달": sm["최악의달"],
                     "포지션수": pos_n, "포지션승률": (g.pnl > 0).mean() if pos_n else float("nan"),
                     "손익합(백만)": t.pnl.sum() / 1e6,
                     "손절줄": int(why.get("손절", 0)), "익절줄": int(why.get("익절", 0)),
                     "만료줄": int(why.get("기간만료", 0))})
    print(f"# {name} 완료 ({time.time() - t0:.0f}초)", flush=True)

out = pd.DataFrame(rows)
pd.set_option("display.width", 220)
pd.set_option("display.float_format", lambda x: f"{x:,.3f}")
for per, g in out.groupby("구간", sort=False):
    print(f"\n##### {per}")
    print(g.drop(columns="구간").to_string(index=False))
