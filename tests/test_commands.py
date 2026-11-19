import csv
from datetime import datetime

import pandas as pd

from kis_trader.commands import Commands
from kis_trader.engine import Engine
from kis_trader.notify import Notifier
from kis_trader.strategies import Reversal


class B:
    def balance(self):
        return {"cash": 0, "equity": 0, "holdings": {"000010": {"qty": 60, "avg": 10000, "price": 10500}}}


def setup(tmp_path, now="2026-11-19 16:00:00"):
    e = Engine(B(), [Reversal(tp_levels=((0.08, 0.3), (0.12, 0.3)))], {"index_code": "069500"},
               data_dir=str(tmp_path), now=lambda: datetime.fromisoformat(now))
    idx = pd.DataFrame({"close": [100.0] * 3}, index=pd.Index(["2026-11-17", "2026-11-18", "2026-11-19"], name="date"))
    idx.to_csv(tmp_path / "daily" / "069500.csv")
    pd.DataFrame({"close": [10000.0, 9800.0, 10500.0]},
                 index=pd.Index(["2026-11-17", "2026-11-18", "2026-11-19"], name="date")).to_csv(tmp_path / "daily" / "000010.csv")
    with open(tmp_path / "trades.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "strat", "code", "side", "qty", "price", "why"])
        w.writerow(["2026-11-17 10:00:00", "reversal", "000010", "buy", 100, 10000, "entry"])
        w.writerow(["2026-11-19 10:00:00", "reversal", "000010", "sell", 40, 10800, "익절1"])
    (tmp_path / "universe.csv").write_text("code,name\n000010,테스트전자\n")
    e.st["positions"] = {"000010": {"strat": "reversal", "qty": 60, "entry": 10000.0, "days": 2, "atr": 300,
                                    "date_in": "2026-11-17", "high": 10800, "tp_done": False, "exiting": False,
                                    "stop": 8500.0, "base": 100, "tp_sold": [30]}}
    return e, Commands(e)


def test_trades_and_pnl(tmp_path):
    e, c = setup(tmp_path)
    t = c.trades(["3"])
    assert "테스트전자 매수 100주 @10,000" in t and "매도 40주 @10,800 (익절1)" in t
    p = c.pnl([])
    expect = 40 * (10800 * (1 - 0.00015 - 0.002) - 10000 * 1.00015)
    assert f"{expect:+,.0f}원" in p and "현재 평가손익 +30,000원" in p


def test_daily_unrealized_and_change(tmp_path):
    e, c = setup(tmp_path)
    d = c.daily(["2"]).splitlines()
    assert d[1].startswith("11/18 평가 -20,000 (1종목) | 실현 0 | 하루 -20,000")
    real = 40 * (10800 * (1 - 0.00015 - 0.002) - 10000 * 1.00015)
    assert d[2].startswith(f"11/19 평가 +30,000 (1종목) | 실현 {real:+,.0f} | 하루 {30000 + real + 20000:+,.0f}")


def test_pos_shows_staged_tp(tmp_path):
    e, c = setup(tmp_path)
    s = c.pos()
    assert "테스트전자(000010) 60주 평단 10,000 → 10,500 (+5.00%)" in s
    assert "익절 10,800(완료) / 11,200(30주)" in s and "손절 8,500" in s
    assert "합계 매입 600,000 → 평가 630,000" in s
    assert "오늘 주문 없음" in c.orders()


def test_unknown_command_gets_help(tmp_path):
    e, c = setup(tmp_path)
    n = Notifier("t", "1")
    sent = []
    n.send = sent.append
    n.handle("/foo", c.handlers())
    assert sent[0].startswith("모르는 명령: /foo") and "/trades [N]" in sent[0]
    n.handle("/trades@KIS_bot 2", c.handlers())
    assert sent[1].startswith("[최근 2거래일 체결]")
    for cmd in ("/orders", "/plans", "/status", "/help"):
        n.handle(cmd, c.handlers())
    assert len(sent) == 6 and not any("처리 실패" in x for x in sent)
