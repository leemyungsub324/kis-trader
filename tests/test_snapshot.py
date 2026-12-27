import json
from datetime import datetime

import pytest

from kis_trader.engine import Engine


class Broker:
    fail = False
    calls = 0

    def balance(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("조회 실패")
        return {"cash": 1000.0, "equity": 5000.0,
                "holdings": {"000010": {"qty": 2, "avg": 100.0, "name": "테스트", "price": 110.0, "pnl_rt": 10.0}}}


def test_snapshot_writes_balance_and_throttles(tmp_path):
    b = Broker()
    e = Engine(b, [], {}, data_dir=str(tmp_path))
    e._snapshot()
    e._snapshot()
    d = json.loads((tmp_path / "public" / "snapshot.json").read_text())
    assert d["equity"] == 5000 and d["holdings"][0]["code"] == "000010" and d["trades"] == []
    assert b.calls == 1


def test_snapshot_failure_is_swallowed(tmp_path):
    b = Broker()
    b.fail = True
    e = Engine(b, [], {}, data_dir=str(tmp_path))
    e._snapshot()
    assert not (tmp_path / "public" / "snapshot.json").exists()


class Stop(BaseException):
    pass


def test_run_loop_snapshots_on_weekend(tmp_path, monkeypatch):
    def stop(_):
        raise Stop

    monkeypatch.setattr("time.sleep", stop)
    e = Engine(Broker(), [], {}, data_dir=str(tmp_path), now=lambda: datetime(2026, 12, 27, 20, 0))
    with pytest.raises(Stop):
        e.run(lambda: None)
    assert (tmp_path / "public" / "snapshot.json").exists()
