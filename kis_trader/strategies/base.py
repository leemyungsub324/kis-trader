"""전략 공통 정의. 신호는 '당일 종가 확정 후' 계산하고 진입은 다음 거래일에 한다."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


@dataclass
class Strategy:
    name: str = "base"
    label: str = ""
    max_positions: int = 3
    pos_weight: float = 0.10            # 종목당 계좌 자산 대비 비중
    regimes: tuple = ("BULL", "NEUTRAL", "BEAR")
    regime_scale: dict = field(default_factory=dict)   # 국면별 비중 배수
    # --- 진입 ---
    entry: str = "ladder"               # ladder(지정가 분할) | open(시가) | close(종가) | vb(변동성 돌파)
    ladder_ref: str = "close"           # close: 전일 종가 기준 / open: 당일 시가(현재가) 기준
    ladder_ticks: tuple = (-3, -6, -10)
    ladder_weights: tuple = (0.4, 0.3, 0.3)
    # amount: 단계별 금액(예산×비중)을 각각 주 단위로 내림 → 소액 계좌에선 비싼 종목의 단계가 0주가 됨
    # shares: 예산으로 살 수 있는 총 주식 수를 먼저 정하고 비중대로 단계에 정수 배분(최대 나머지 방식)
    # (엔진·백테스트 공통. 기본 amount — data/backtest_small_2026-12-06.txt 에서 shares 의 일관된 개선이 없어 미적용)
    ladder_alloc: str = "amount"
    # amount 배분에서 전 단계가 0주일 때, 1단계 주문가 ≤ min(min1_cap, 예산)이면 1단계 1주는 산다(0=끔).
    # data/backtest_small_min1_2026-12-10.txt: 100만원 계좌에서 장기 성과 같음, 2024~ 개선(경로 민감)
    min1_cap: float = 0.0
    gap_min: float = -0.05              # 시가 갭이 이 범위를 벗어나면 그날 진입 포기
    gap_max: float = 0.05
    ladder_atr: tuple | None = None     # 지정 시 틱 대신 ATR 배수로 주문가 계산 (예: (-0.3, -0.6, -1.0))
    max_new_per_day: int = 99           # 하루 신규 진입 종목 수 상한(진입 시점 분산)
    runner_slot: float = 1.0            # 익절 단계를 다 마친 잔여 물량(tp_done)이 차지하는 슬롯(0=슬롯에서 제외)
    vol_target: float | None = None     # 지정 시 종목 일변동성(ATR/종가)에 반비례해 비중 조절
    vb_k: float = 0.5
    # --- 청산 ---
    stop_pct: float | None = 0.05       # 평단 대비 손절폭
    stop_atr: float | None = None       # ATR 배수 손절(지정 시 stop_pct는 상한으로 사용)
    tp_pct: float | None = None         # 익절 지정가
    tp_frac: float = 1.0                # 익절 시 매도 비율
    # 분할 익절: ((수익률, 비율), ...). 비율은 진입 수량 대비. 지정 시 tp_pct·tp_frac 대신 쓴다.
    # 예: ((0.08, 0.3), (0.12, 0.3)) → +8%에 30%, +12%에 30%, 나머지 40%는 손절·기간만료까지 보유
    tp_levels: tuple | None = None
    # 분할 손절: ((손실률, 비율), ...). 비율은 그 시점 보유 수량 대비, 마지막 단계는 전량.
    # 예: ((0.05, 0.5), (0.12, 1.0)) → -5%에 절반, -12%에 나머지 전부. 지정 시 stop_pct·stop_atr·trail_atr 대신 쓴다.
    stop_levels: tuple | None = None
    trail_atr: float | None = None      # 고점 대비 ATR 배수 추적손절
    max_hold: int = 5                   # 최대 보유 거래일
    exit_next_open: bool = False        # 다음날 시가 청산(변동성 돌파)

    def tps(self) -> list:
        """익절 단계 [(수익률, 진입 수량 대비 비율), ...]."""
        if self.tp_levels:
            return sorted((float(a), float(b)) for a, b in self.tp_levels)
        return [(self.tp_pct, self.tp_frac)] if self.tp_pct else []

    def stops(self) -> list:
        """분할 손절 단계 [(손실률, 보유 수량 대비 비율), ...]. 비어 있으면 stop_price 한 단계 손절."""
        if not self.stop_levels:
            return []
        lv = sorted((float(a), float(b)) for a, b in self.stop_levels)
        lv[-1] = (lv[-1][0], 1.0)               # 마지막 단계는 항상 전량
        return lv

    def prepare(self, f: pd.DataFrame, m: pd.DataFrame | None = None):
        """f=add_features 결과, m=market_features 결과(f와 같은 날짜 인덱스).
        (신호 bool, 점수, 종가기준 청산 bool) Series 반환."""
        raise NotImplementedError

    def quick(self, q: dict) -> bool:
        """장 마감 스캔에서 현재가 한 건(q)만으로 탈락시킬 수 있으면 False. API 호출·계산을 줄인다."""
        return True

    def weight(self, close: float, atr: float) -> float:
        """종목당 비중. vol_target이 있으면 변동성 큰 종목은 덜, 작은 종목은 더(최대 1.5배) 산다."""
        if self.vol_target and atr == atr and atr > 0 and close > 0:
            return self.pos_weight * min(1.5, self.vol_target / (atr / close))
        return self.pos_weight

    def ladder_qty(self, budget: float, prices: list) -> list:
        """사다리 단계별 주문 수량."""
        w = list(self.ladder_weights)
        if self.ladder_alloc != "shares":
            q = [int(budget * wi // px) for wi, px in zip(w, prices)]
            if not any(q) and self.min1_cap and 0 < prices[0] <= min(self.min1_cap, budget):
                q[0] = 1
            return q
        avg = sum(wi * px for wi, px in zip(w, prices)) / sum(w)
        n = int(budget // avg)
        raw = [n * wi / sum(w) for wi in w]
        q = [int(x) for x in raw]
        for k in sorted(range(len(w)), key=lambda k: (-(raw[k] - q[k]), k))[: n - sum(q)]:
            q[k] += 1
        return q

    def ladder_prices(self, ref: float, atr: float) -> list:
        from ..ticks import shift
        if self.ladder_atr and atr == atr and atr > 0:
            return [shift(ref + k * atr, 0) for k in self.ladder_atr]
        return [shift(ref, n) for n in self.ladder_ticks]

    def stop_price(self, entry: float, atr: float) -> float:
        """첫 손절선(분할 손절이면 첫 단계 가격)."""
        if self.stop_levels:
            return entry * (1 - self.stops()[0][0])
        if self.stop_atr and atr == atr and atr > 0:
            s = entry - self.stop_atr * atr
            if self.stop_pct:
                s = max(s, entry * (1 - self.stop_pct))
            return s
        return entry * (1 - (self.stop_pct or 0.99))


def tp_left(qty: int, base: float, sold: list, levels: list) -> list:
    """익절 단계별 남은 매도 수량. 단계 수량 = 진입 수량(base) × 비율(1 이상이면 전량), 합계는 보유 수량 이하."""
    out, left = [], qty
    for i, (_, frac) in enumerate(levels):
        done = sold[i] if i < len(sold) else 0
        want = qty + sum(sold) if frac >= 1 else max(1, int(base * frac + 0.5))
        q = max(min(want - done, left), 0)
        out.append(q)
        left -= q
    return out


def tradable(f: pd.DataFrame, min_price: float = 1000) -> pd.Series:
    ok = f["close"] >= min_price
    if "admin" in f:
        ok &= ~f["admin"].astype(bool)
    return ok
