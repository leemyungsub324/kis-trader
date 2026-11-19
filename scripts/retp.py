"""보유 종목의 걸린 익절 주문을 취소하고 현재 config 의 익절 규칙(tp_levels 또는 tp_pct)으로 다시 낸다.
장중에 컨테이너를 멈춘 상태에서 1회 실행.

  docker compose run --rm --no-deps -v ./scripts/retp.py:/tmp/retp.py:ro --entrypoint python kis-trader /tmp/retp.py
"""
from kis_trader.cli import load_cfg, make_engine

e = make_engine(load_cfg("config.yaml"), notify=True)
e.sync_fills()
for code, p in e.st["positions"].items():
    e._cancel_tps(code, p)
    e._place_tp(code, p)
    print(code, p["strat"], p["qty"], "주 → 익절주문", p.get("tp_orders"))
e.save()
