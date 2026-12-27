"""4슬롯×40% 에서 거래를 늘리는 조건 완화 비교 (2026-12-26).

  docker run --rm -v "$PWD":/app -w /app -e PYTHONPATH=/app --user 1000:1000 --entrypoint python kis-trader:local \
      scripts/compare_small_loose.py > data/backtest_small_loose_2026-12-26.txt
"""
exec(open("scripts/compare_small_daily.py", encoding="utf-8").read()
     .split("VARIANTS = [")[0])
VARIANTS = [
    ("A 현재", {}),
    ("B 낙폭 -12%", {"drop5": -0.12}),
    ("C 낙폭 -10%", {"drop5": -0.10}),
    ("D RSI<35", {"rsi_max": 35}),
    ("E RSI<40", {"rsi_max": 40}),
    ("F 지수 -3%/-5%", {"mkt_ret5": -0.03, "mkt_dd20": -0.05}),
    ("G -12%+RSI35", {"drop5": -0.12, "rsi_max": 35}),
    ("H -12%+RSI35+지수완화", {"drop5": -0.12, "rsi_max": 35, "mkt_ret5": -0.03, "mkt_dd20": -0.05}),
]
exec("PERIODS" + open("scripts/compare_small_daily.py", encoding="utf-8").read()
     .split("\nPERIODS", 1)[1]
     .replace("s = Reversal(**{**base, **kw})", "s = Reversal(**{**base, 'max_positions': 4, 'pos_weight': 0.40, **kw})")
     .replace("p = P if s.rsi_max == 30 and s.drop5 == -0.15 and s.mkt_ret5 < 0 else Panel(data, [s], idx)", "p = Panel(data, [s], idx)"))
