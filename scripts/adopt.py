"""엔진이 사지 않은 보유 종목을 엔진 관리로 넘긴다(매도 규칙만 적용하는 legacy 전략). 컨테이너를 멈춘 상태에서 실행.

  python3 scripts/adopt.py 005930 4 213250            # 종목 수량 평단 [전략=legacy]

- data/state.json 에 포지션을 추가하고(보유일 0부터 → max_hold 거래일 뒤 기간만료),
  data/trades.csv 에 '이관' 매수 줄을 넣어 /pnl 손익 계산의 평단이 되게 한다. 두 파일은 먼저 백업한다.
- 수량·평단은 증권사 잔고와 같아야 한다(다르면 다음 개장 때 잔고 대조가 차이를 외부 매도로 기록함).
"""
import csv
import json
import shutil
import sys
import time

D = "data"
code, qty, entry = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
strat = sys.argv[4] if len(sys.argv) > 4 else "legacy"
stamp = time.strftime("%Y%m%d%H%M%S")
for f in ("state.json", "trades.csv"):
    shutil.copy(f"{D}/{f}", f"{D}/{f}.bak-{stamp}")
st = json.load(open(f"{D}/state.json"))
if code in st["positions"]:
    sys.exit(f"{code} 는 이미 엔진 보유 중 → 중단")
today = time.strftime("%Y-%m-%d")
st["positions"][code] = {"strat": strat, "qty": qty, "entry": entry, "days": 0, "atr": float("nan"),
                         "date_in": today, "high": entry, "tp_done": False, "tp_orders": {}, "exiting": False,
                         "base": qty, "tp_sold": [], "sl_done": 0, "stop": entry * 0.85}
json.dump(st, open(f"{D}/state.json", "w"), ensure_ascii=False, indent=1)
with open(f"{D}/trades.csv", "a", newline="") as f:
    csv.writer(f).writerow([time.strftime("%Y-%m-%d %H:%M:%S"), strat, code, "buy", qty, entry, "이관(기존 보유 평단)"])
print(f"등록: {code} {qty}주 평단 {entry:,.0f} 전략 {strat} (백업 {stamp})")
