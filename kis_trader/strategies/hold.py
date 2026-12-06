"""이관 보유 — 엔진이 직접 사지 않은 종목(예: v1 잔여 삼성전자)을 넘겨받아 매도 규칙(익절·손절·기간만료)만 적용한다.

신호를 내지 않으므로 새로 사지 않고, 전략 이름이 달라 다른 전략의 보유 슬롯을 차지하지 않는다.
"""
from dataclasses import dataclass

from .base import Strategy


@dataclass
class Hold(Strategy):
    name: str = "legacy"
    label: str = "이관 보유(매도 규칙만)"
    regimes: tuple = ()                 # 어떤 국면에서도 장후 스캔 대상이 아님
    max_positions: int = 0
    entry: str = "none"
    stop_pct: float = 0.15
    tp_pct: float = 0.12
    max_hold: int = 20

    def prepare(self, f, m=None):
        never = f["close"] < 0
        return never, f["close"] * 0, never
