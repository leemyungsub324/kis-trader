"""투매 반등(reversal) 슬롯 규칙 비교 (2026-12-06).

근거: reports/retro_2026-11-19_2026-12-04.md — 11/20~26 급락 바닥에서 슬롯 4개가 꽉 차 신호 10종목을 놓침,
익절을 끝낸 잔여 물량(tp_done)이 슬롯을 계속 차지.

  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_slots.py > data/backtest_slots_2026-12-06.txt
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
            tp_levels=((0.08, 0.3), (0.12, 0.3)), stop_pct=0.15)
VARIANTS = {
    "S4 현재(4×20%)": {},
    "R0 잔여물량 슬롯제외(4×20%)": dict(runner_slot=0.0),
    "R¼ 잔여물량 0.25슬롯": dict(runner_slot=0.25),
    "R½ 잔여물량 반슬롯(4×20%)": dict(runner_slot=0.5),
    "R¾ 잔여물량 0.75슬롯": dict(runner_slot=0.75),
    "S5 5×20%": dict(max_positions=5),
    "S6 6×20%": dict(max_positions=6),
    "S5w 5×16%": dict(max_positions=5, pos_weight=0.16),
    "S6w 6×15%": dict(max_positions=6, pos_weight=0.15),
    "S8w 8×12%": dict(max_positions=8, pos_weight=0.12),
    "S6w+R0 6×15%·잔여제외": dict(max_positions=6, pos_weight=0.15, runner_slot=0.0),
    "S5w+R0 5×16%·잔여제외": dict(max_positions=5, pos_weight=0.16, runner_slot=0.0),
}
PERIODS = [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None),
           ("2024-01-01", "2024-12-31"), ("2025-01-01", None),
           ("2020-02-01", "2020-06-30"), ("2026-10-01", None)]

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
panel = Panel(data, [Reversal(**base)], idx)        # 진입 신호는 모든 변형이 같다
print(f"# 패널 준비 ({time.time() - t0:.0f}초), 데이터 마지막 날 {idx.index[-1].date()} "
      f"(2026-11-13 이후는 일봉 캐시로 {n_ext}종목 연장)", flush=True)
rows = []
for name, kw in VARIANTS.items():
    s = Reversal(**{**base, **kw})
    for start, end in PERIODS:
        r = run_panel(panel, [s], cash=30_000_000, costs=costs, start=start, end=end)
        sm, t = r.summary(), r.trades
        g = t.groupby(["code", "date_in"]).agg(pnl=("pnl", "sum")) if len(t) else pd.DataFrame({"pnl": []})
        ex = r.exposure
        rows.append({"변형": name, "구간": f"{start[:7]}~{(end or '현재')[:7]}",
                     "연환산": sm["연환산"], "총수익": sm["총수익률"], "MDD": sm["MDD"], "최악의달": sm["최악의달"],
                     "포지션수": len(g), "승률": (g.pnl > 0).mean() if len(g) else float("nan"),
                     "평균비중": ex.mean() if ex is not None and len(ex) else float("nan"),
                     "최대비중": ex.max() if ex is not None and len(ex) else float("nan"),
                     "주문/체결": "{}/{}".format(*r.orders.get("reversal", (0, 0)))})
    print(f"# {name} 완료 ({time.time() - t0:.0f}초)", flush=True)

out = pd.DataFrame(rows)
pd.set_option("display.width", 240)
pd.set_option("display.float_format", lambda x: f"{x:,.3f}")
for per, g in out.groupby("구간", sort=False):
    print(f"\n##### {per}")
    print(g.drop(columns="구간").to_string(index=False))
