"""소액 계좌(100만원) '더 자주·더 크게' 변형: 2슬롯×50%, 하루 1종목, RSI·지수 급락 조건 완화 (2026-12-26).

  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_small_daily.py > data/backtest_small_daily_2026-12-26.txt
"""
import pandas as pd
from kis_trader.backtest import Costs, Panel, run_panel
from kis_trader.cli import load_cfg
from kis_trader.data import load_marcap, market_proxy
from kis_trader.strategies import Reversal

_src = open("scripts/compare_small_qty.py", encoding="utf-8").read()
_ns = {"os": __import__("os"), "pd": pd}
exec(_src[_src.index("def extend_with_daily"):_src.index("t0 = time.time()")], _ns)

base = dict(drop5=-0.15, rsi_max=30, mkt_ret5=-0.04, mkt_dd20=-0.07,
            ladder_ticks=(-3, -6, -10), ladder_weights=(0.4, 0.3, 0.3), max_hold=20,
            tp_levels=((0.08, 0.3), (0.12, 0.3)), stop_pct=0.15, runner_slot=0.5, min1_cap=200_000,
            gap_min=-0.10, gap_max=0.03)
NOMKT = dict(mkt_ret5=9.0, mkt_dd20=9.0)       # 지수 급락 조건 끔(항상 참)
two = dict(max_positions=2, pos_weight=0.50, max_new_per_day=1)
VARIANTS = [
    ("A 현재 4x40%", dict(max_positions=4, pos_weight=0.40)),
    ("B 같은 신호 2x50% 하루1", two),
    ("C B+RSI 조건 없음", {**two, "rsi_max": 101}),
    ("D C+지수 조건 없음", {**two, "rsi_max": 101, **NOMKT}),
    ("E D+5일 -10%", {**two, "rsi_max": 101, "drop5": -0.10, **NOMKT}),
]
PERIODS = [("2019-07-01", None), ("2019-07-01", "2023-12-31"), ("2024-01-01", None)]

cfg = load_cfg("config.yaml")
data, _ = load_marcap("data/marcap", markets=("KOSPI",))
_ns["extend_with_daily"](data)
idx = market_proxy(data)["close"]
costs = Costs(**(cfg.get("costs") or {}))
P = Panel(data, [Reversal(**base)], idx)
print(f"# 마지막 날 {idx.index[-1].date()}", flush=True)
rows, years = [], {}
for name, kw in VARIANTS:
    s = Reversal(**{**base, **kw})
    p = P if s.rsi_max == 30 and s.drop5 == -0.15 and s.mkt_ret5 < 0 else Panel(data, [s], idx)
    for st, en in PERIODS:
        r = run_panel(p, [s], cash=1_000_000, costs=costs, start=st, end=en)
        e = r.equity
        yrs = (e.index[-1] - e.index[0]).days / 365.25
        m = e.resample("ME").last().pct_change().dropna()
        rows.append({"변형": name, "구간": f"{st[:4]}~{(en or '현재')[:4]}", "연환산": (e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1,
                     "MDD": (e / e.cummax() - 1).min(), "최악의달": m.min(), "투자비중": r.exposure.mean(),
                     "청산/년": len(r.trades) / yrs, "승률": (r.trades["pnl"] > 0).mean()})
        if st == "2019-07-01" and en is None:
            ye = e.resample("YE").last()
            y = ye.pct_change().fillna(ye.iloc[0] / e.iloc[0] - 1)
            y.index = y.index.year
            years[name] = y
    print(f"# {name} 완료", flush=True)
out = pd.DataFrame(rows)
pd.set_option("display.width", 200)
for per, g in out.groupby("구간", sort=False):
    print(f"\n##### {per}")
    print(g.drop(columns=["구간"]).to_string(index=False, float_format=lambda x: f"{x:,.3f}"))
print("\n##### 연도별")
print(pd.DataFrame(years).T.to_string(float_format=lambda x: f"{x:+.1%}"))
