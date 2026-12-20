"""소액 계좌(100만원) 공격형: 슬롯 수 × 종목 비중, 그리고 노는 현금 지수 파킹(근사) (2026-12-20).

파킹은 백테스트 엔진에 없어 사후 근사: 매일 수익 += 전날 현금 비중 × park_frac × 지수 당일 수익 (비용 무시, 복리 재구성).
  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_small_aggr.py > data/backtest_small_aggr_2026-12-20.txt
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
            tp_levels=((0.08, 0.3), (0.12, 0.3)), stop_pct=0.15, runner_slot=0.5, min1_cap=200_000)
VARIANTS = [("4슬롯×20% (현재)", 4, 0.20), ("4슬롯×25%", 4, 0.25), ("4슬롯×30%", 4, 0.30), ("4슬롯×40%", 4, 0.40),
            ("3슬롯×33%", 3, 0.33), ("3슬롯×40%", 3, 0.40), ("2슬롯×50%", 2, 0.50)]
PARKS = [0.0, 0.5, 1.0]
PERIODS = [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None)]

def stats(e):
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    tot = e.iloc[-1] / e.iloc[0] - 1
    m = e.resample("ME").last().pct_change().dropna()
    cagr = (1 + tot) ** (1 / yrs) - 1
    dd = (e / e.cummax() - 1).min()
    return cagr, dd, m.min()

t0 = time.time()
cfg = load_cfg("config.yaml")
data, _ = load_marcap("data/marcap", markets=("KOSPI",))
extend_with_daily(data)
idx = market_proxy(data)["close"]
costs = Costs(**(cfg.get("costs") or {}))
P = Panel(data, [Reversal(**base)], idx)
print(f"# 패널 준비 ({time.time() - t0:.0f}초), 마지막 날 {idx.index[-1].date()}", flush=True)

rows, yearly = [], {}
for name, n, w in VARIANTS:
    s = Reversal(**base, max_positions=n, pos_weight=w)
    for st, en in PERIODS:
        r = run_panel(P, [s], cash=1_000_000, costs=costs, start=st, end=en)
        e, x = r.equity, r.exposure
        rs = e.pct_change().fillna(0)
        ri = idx.reindex(e.index).pct_change().fillna(0)
        for pf in PARKS:
            ep = (1 + rs + (1 - x.shift(1).fillna(0)) * pf * ri).cumprod() * e.iloc[0]
            cagr, dd, wm = stats(ep)
            label = f"{name} 파킹{pf:.0%}"
            rows.append({"변형": label, "구간": f"{st[:7]}~{(en or '현재')[:7]}", "연환산": cagr, "MDD": dd,
                         "연환산/MDD": cagr / -dd, "최악의달": wm,
                         "평균투자비중": (x + (1 - x) * pf).mean(), "종목만비중": x.mean()})
            if st == "2019-07-01" and en is None:
                ye = ep.resample("YE").last()
                yearly[label] = ye.pct_change().fillna(ye.iloc[0] / ep.iloc[0] - 1)
    print(f"# {name} 완료 ({time.time() - t0:.0f}초)", flush=True)

ix = idx.loc["2019-07-01":]
c, d, wm = stats(ix)
print(f"\n# 참고: 지수(KODEX200 대용) 단순보유 2019-07~ 연환산 {c:.3f} MDD {d:.3f} 최악의달 {wm:.3f}")
ye = ix.resample("YE").last(); yearly["지수 보유"] = ye.pct_change().fillna(ye.iloc[0] / ix.iloc[0] - 1)
out = pd.DataFrame(rows)
pd.set_option("display.width", 240)
for per, g in out.groupby("구간", sort=False):
    print(f"\n##### 계좌 100만 · {per}")
    print(g.drop(columns=["구간"]).to_string(index=False, float_format=lambda x: f"{x:,.3f}"))
yr = pd.DataFrame(yearly); yr.index = yr.index.year
print("\n##### 연도별 (2019-07~현재)")
print(yr.T.to_string(float_format=lambda x: f"{x:+.1%}"))
