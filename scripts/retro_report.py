"""기간 회고용 사실 모음: 그날 알고리즘이 본 것(로그·신호) + 그 뒤 실제로 일어난 일(현재까지 일봉).

  python3 scripts/retro_report.py 2026-11-19              # 그날부터 일봉 캐시의 마지막 날까지
  python3 scripts/retro_report.py 2026-11-19 2026-12-04   # 기간 지정

표준 라이브러리만 사용(호스트 python3, API 호출 없음). 판단은 하지 않고 숫자만 낸다.
해석은 .claude/skills/trade-retro 가 맡는다.

읽는 것: logs/kis-trader.log, data/trades.csv, data/state.json, data/daily/*.csv, data/universe.csv, config.yaml(strategies.reversal 숫자만)

신호 재구성은 kis_trader/strategies/reversal.py + engine.scan 을 표준 라이브러리로 옮긴 것이다
(5일 -15% 이하, Wilder RSI14<30, 당일 악재성 폭락 제외, 지수 급락 조건, 20일 평균 거래대금 50억 이상, 1,000원 이상).
일봉 캐시는 현재 유니버스 기준이라 과거 그날의 후보 수와 조금 다를 수 있다 → 로그의 '스캔 완료' 건수와 대조할 것.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import os
import re
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
LOG = os.path.join(ROOT, "logs", "kis-trader.log")
INDEX = "069500"

_spec = importlib.util.spec_from_file_location("ticks", os.path.join(ROOT, "kis_trader", "ticks.py"))
ticks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ticks)

# 기본값 = 2026-11-20 config. config.yaml 의 reversal 블록에 숫자가 있으면 덮어쓴다.
P = {"drop5": -0.15, "rsi_max": 30.0, "crash_chg": -0.08, "crash_vol": 3.0, "mkt_ret5": -0.04,
     "mkt_dd20": -0.07, "min_val20": 5e9, "max_positions": 4, "gap_min": -0.10, "gap_max": 0.03,
     "stop_pct": 0.15, "max_hold": 20}
LADDER = ([-3, -6, -10], [0.4, 0.3, 0.3])
TPS = [(0.08, 0.3), (0.12, 0.3)]


def load_config():
    p = os.path.join(ROOT, "config.yaml")
    if not os.path.exists(p):
        return
    block, txt = False, []
    with open(p, encoding="utf-8") as f:
        for line in f:
            if re.match(r"^\s{2}reversal:", line):
                block = True
                continue
            if block and re.match(r"^\s{2}\S", line):
                break
            if block:
                txt.append(line.split("#")[0].strip())
    for t in txt:
        m = re.match(r"(\w+):\s*(.+)$", t)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        try:
            val = json.loads(v)
        except ValueError:
            continue
        if k == "ladder_ticks":
            LADDER[0][:] = val
        elif k == "ladder_weights":
            LADDER[1][:] = val
        elif k == "tp_levels":
            TPS[:] = [tuple(x) for x in val]
        elif k in P and isinstance(val, (int, float)):
            P[k] = float(val)


def pct(x):
    return "n/a" if x is None else f"{x * 100:+.1f}%"


def won(x):
    return f"{x:,.0f}"


def load_bars(code):
    p = os.path.join(DATA, "daily", f"{code}.csv")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return [{k: (v if k == "date" else float(v)) for k, v in r.items()} for r in csv.DictReader(f)]


def universe():
    out = {}
    p = os.path.join(DATA, "universe.csv")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                out[r["code"].zfill(6)] = r["name"]
    return out


def wilder_rsi(closes, n=14):
    """pandas ewm(alpha=1/n, adjust=False, min_periods=n) 와 같은 계산. 리스트 반환(None=미정)."""
    out, up, dn = [None] * len(closes), None, None
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        u, w = max(d, 0.0), max(-d, 0.0)
        up = u if up is None else up + (u - up) / n
        dn = w if dn is None else dn + (w - dn) / n
        if i >= n:
            out[i] = 100.0 if dn == 0 else 100 - 100 / (1 + up / dn)
    return out


class Stock:
    def __init__(self, code, bars):
        self.code, self.bars = code, bars
        self.idx = {b["date"]: i for i, b in enumerate(bars)}
        c = [b["close"] for b in bars]
        self.rsi = wilder_rsi(c)

    def signal(self, day, mkt_panic):
        i = self.idx.get(day)
        if i is None or i < 129 or i < 21:
            return None
        b, c = self.bars, [x["close"] for x in self.bars]
        ret5 = c[i] / c[i - 5] - 1
        chg = c[i] / c[i - 1] - 1
        vol20 = sum(x["volume"] for x in b[i - 20:i]) / 20
        val20 = sum(x["value"] for x in b[i - 20:i]) / 20
        vr = b[i]["volume"] / vol20 if vol20 else 0
        r = self.rsi[i]
        crash = chg <= P["crash_chg"] and vr >= P["crash_vol"]
        ok = (ret5 <= P["drop5"] and r is not None and r < P["rsi_max"] and not crash and mkt_panic
              and val20 >= P["min_val20"] and c[i] >= 1000)
        return {"ok": ok, "ret5": ret5, "rsi": r, "chg": chg, "vr": vr, "val20": val20, "close": c[i], "i": i}


def sim_entry(st: Stock, i_sig):
    """신호 다음날 사다리 매수 → 익절 단계·손절·기간만료 규칙으로 현재까지 따라간다(일봉 근사).
    같은 날 저가·고가 순서는 모르므로 매수일에는 익절을 보지 않는다(보수적)."""
    b = st.bars
    if i_sig + 1 >= len(b):
        return {"state": "다음날 데이터 없음"}
    prev, d1 = b[i_sig]["close"], b[i_sig + 1]
    gap = d1["open"] / prev - 1
    if gap < P["gap_min"] or gap > P["gap_max"]:
        return {"state": f"갭 {pct(gap)} 로 건너뜀"}
    filled, cost = 0.0, 0.0
    lv = []
    for t, w in zip(*LADDER):
        px = ticks.shift(prev, int(t))
        lv.append(px)
        if d1["low"] <= px:
            filled += w
            cost += w * min(px, d1["open"])
    if filled == 0:
        return {"state": f"미체결(저가 {won(d1['low'])} > 1단 {won(lv[0])})"}
    entry = cost / filled
    left, realized, events = 1.0, 0.0, []
    stop = entry * (1 - P["stop_pct"])
    done_tp = [False] * len(TPS)
    last = i_sig + 1
    for k in range(i_sig + 2, len(b)):
        x, held = b[k], k - (i_sig + 1)
        last = k
        if x["low"] <= stop:
            px = min(stop, x["open"])
            realized += left * (px / entry - 1)
            events.append(f"{x['date']} 손절 {pct(px / entry - 1)}")
            left = 0
            break
        for j, (tp, frac) in enumerate(TPS):
            if not done_tp[j] and x["high"] >= entry * (1 + tp):
                px = max(entry * (1 + tp), x["open"])
                q = min(frac, left)
                realized += q * (px / entry - 1)
                left -= q
                done_tp[j] = True
                events.append(f"{x['date']} 익절{j + 1} {pct(px / entry - 1)}")
        if held >= P["max_hold"] and left > 0:
            realized += left * (x["close"] / entry - 1)
            events.append(f"{x['date']} 기간만료 {pct(x['close'] / entry - 1)}")
            left = 0
            break
    lastc = b[last]["close"]
    total = realized + left * (lastc / entry - 1)
    hi = max(x["high"] for x in b[i_sig + 1:]) / entry - 1
    lo = min(x["low"] for x in b[i_sig + 1:]) / entry - 1
    return {"state": "체결", "fill": filled, "entry": entry, "total": total, "open_left": left,
            "events": events, "hi": hi, "lo": lo, "last": b[last]["date"]}


def fwd(st: Stock, i, n):
    j = min(i + n, len(st.bars) - 1)
    return st.bars[j]["close"] / st.bars[i]["close"] - 1 if j > i else None


def load_log(days):
    by = defaultdict(list)
    if not os.path.exists(LOG):
        return by
    with open(LOG, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            d = r.get("ts", "")[:10]
            if d in days and "일봉 갱신" not in r.get("msg", ""):
                by[d].append(r)
    return by


def load_trades():
    p = os.path.join(DATA, "trades.csv")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main():
    load_config()
    idx = load_bars(INDEX)
    if not idx:
        sys.exit("지수 일봉(data/daily/069500.csv)이 없습니다")
    start = sys.argv[1] if len(sys.argv) > 1 else idx[-1]["date"]
    end = sys.argv[2] if len(sys.argv) > 2 else idx[-1]["date"]
    days = [b["date"] for b in idx if start <= b["date"] <= end]
    names = universe()
    ic = [b["close"] for b in idx]
    ipos = {b["date"]: i for i, b in enumerate(idx)}
    trades = load_trades()
    logs = load_log(set(days))

    stocks = {}
    for fn in os.listdir(os.path.join(DATA, "daily")):
        code = fn[:-4]
        if code == INDEX or (names and code not in names):
            continue
        bars = load_bars(code)
        if bars:
            stocks[code] = Stock(code, bars)

    def nm(c):
        return f"{c} {names.get(c, '?')}"

    last_day = idx[-1]["date"]
    print(f"# 기간 회고 자료 {days[0] if days else start} ~ {days[-1] if days else end} (일봉 최신 {last_day})")
    print(f"규칙: 5일 {pct(P['drop5'])} 이하·RSI<{P['rsi_max']:.0f}·지수 5일 {pct(P['mkt_ret5'])} 또는 20일고점 {pct(P['mkt_dd20'])}, "
          f"슬롯 {P['max_positions']:.0f}, 익절 {TPS}, 손절 {pct(-P['stop_pct'])}, 보유 {P['max_hold']:.0f}일, 사다리 {LADDER}")

    # 1. 지수 경로
    print("\n## 1. 지수(KODEX 200) 경로")
    print("날짜 | 종가 | 당일 | 5일 | 20일고점대비 | 국면 | 이후~최신")
    for d in days:
        i = ipos[d]
        ret5 = ic[i] / ic[i - 5] - 1
        dd20 = ic[i] / max(ic[max(0, i - 19):i + 1]) - 1
        ma20 = sum(ic[i - 19:i + 1]) / 20
        ma60 = sum(ic[i - 59:i + 1]) / 60
        reg = "BULL" if ic[i] > ma60 and ma20 > ma60 else "BEAR" if ic[i] < ma60 and ma20 < ma60 else "NEUTRAL"
        print(f"{d} | {won(ic[i])} | {pct(ic[i] / ic[i - 1] - 1)} | {pct(ret5)} | {pct(dd20)} | {reg} | {pct(ic[-1] / ic[i] - 1)}")

    # 2. 날짜별 로그 사실
    print("\n## 2. 날짜별 운영·주문 (로그)")
    for d in days:
        rs = logs.get(d, [])
        starts = [r["ts"][11:16] for r in rs if r["msg"].startswith("시작")]
        warn = sum(1 for r in rs if r["level"] == "WARNING")
        err = [r["msg"][:80] for r in rs if r["level"] in ("ERROR", "CRITICAL")]
        brief = sum(1 for r in rs if "시황 브리핑 전송" in r["msg"])
        scan = [r["msg"] for r in rs if "스캔 완료" in r["msg"]]
        hol = [r["msg"][:60] for r in rs if "휴장" in r["msg"]]
        fills = [r["ts"][11:16] + " " + r["msg"] for r in rs if r["msg"].startswith("체결")]
        buys = sum(1 for r in rs if re.search(r"주문 \w+ buy", r["msg"]))
        expire = [r["msg"][:80] for r in rs if "미체결" in r["msg"]]
        print(f"- {d}: 시작 {starts or '없음'} · 경고 {warn} · 오류 {len(err)} · 브리핑 {brief}/7 · 매수주문 {buys}"
              f" · {scan[0] if scan else '스캔 기록 없음'}")
        for x in err + hol + expire:
            print(f"    ! {x}")
        for x in fills:
            print(f"    {x}")

    # 3. 보유 경로 (trades.csv 재생)
    print("\n## 3. 보유 경로 (trades.csv 재생, 종가 평가)")
    pos = {}
    realized_total = 0.0
    tr_by_day = defaultdict(list)
    for t in trades:
        tr_by_day[t["time"][:10]].append(t)
    for t in trades:                                       # 시작일 이전 체결은 미리 반영
        if t["time"][:10] < days[0]:
            q, px = int(t["qty"]), float(t["price"])
            p = pos.setdefault(t["code"], {"qty": 0, "cost": 0.0, "first": t["time"][:10]})
            if t["side"] == "buy":
                p["cost"] += q * px
                p["qty"] += q
            else:
                avg = p["cost"] / p["qty"]
                p["qty"] -= q
                p["cost"] -= q * avg
    print("날짜 | 보유 종목(수량, 평가%) | 매입 → 평가 | 당일 실현")
    for d in days:
        real = 0.0
        for t in tr_by_day.get(d, []):
            q, px = int(t["qty"]), float(t["price"])
            p = pos.setdefault(t["code"], {"qty": 0, "cost": 0.0, "first": d})
            if t["side"] == "buy":
                p["cost"] += q * px
                p["qty"] += q
            else:
                avg = p["cost"] / p["qty"]
                real += q * (px - avg)
                p["qty"] -= q
                p["cost"] -= q * avg
        realized_total += real
        items, cost, val = [], 0.0, 0.0
        for c, p in sorted(pos.items()):
            if p["qty"] <= 0:
                continue
            st = stocks.get(c)
            i = st.idx.get(d) if st else None
            close = st.bars[i]["close"] if i is not None else p["cost"] / p["qty"]
            cost += p["cost"]
            val += p["qty"] * close
            items.append(f"{names.get(c, c)} {p['qty']} {pct(close * p['qty'] / p['cost'] - 1)}")
        print(f"{d} | {', '.join(items) or '없음'} | {won(cost)} → {won(val)} | {won(real)}")
    print(f"- 기간 실현손익(세전, 평단 기준) {won(realized_total)}")

    # 4. 매도 뒤 가격 (일찍 판 것인가)
    print("\n## 4. 매도 체결 뒤 가격 경로")
    for t in trades:
        d = t["time"][:10]
        if t["side"] != "sell" or not (days[0] <= d <= days[-1]):
            continue
        st = stocks.get(t["code"])
        if not st or d not in st.idx:
            continue
        i, px = st.idx[d], float(t["price"])
        after = st.bars[i + 1:]
        hi = max((x["high"] for x in after), default=None)
        print(f"- {d} {nm(t['code'])} {t['qty']}주 @{won(px)} [{t['why']}] → 이후 최고 "
              f"{won(hi) if hi else 'n/a'} ({pct(hi / px - 1) if hi else 'n/a'}), 최신 종가 {won(st.bars[-1]['close'])} ({pct(st.bars[-1]['close'] / px - 1)})")

    # 5. 보유 종목의 현재 위치
    print("\n## 5. 최신 보유(state.json) 와 최신 일봉")
    try:
        state = json.load(open(os.path.join(DATA, "state.json"), encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    print(f"- state.json 날짜 {state.get('date')} · equity0 {won(state.get('equity0') or 0)}")
    for c, p in (state.get("positions") or {}).items():
        st = stocks.get(c)
        last = st.bars[-1] if st else None
        base = p.get("base")
        print(f"- {nm(c)} {p['qty']}주 평단 {won(p['entry'])} 최신 {won(last['close']) if last else '?'} "
              f"({pct(last['close'] / p['entry'] - 1) if last else 'n/a'}) 보유 {p.get('days')}일 진입 {p.get('date_in')} "
              f"고가 {won(p.get('high') or 0)} 손절 {won(p.get('stop') or 0)} 익절완료 {p.get('tp_done')} "
              f"익절매도 {p.get('tp_sold')} base {base if base is not None else '없음(익절 단계 수량을 현재 수량으로 계산)'}")
        if st:
            print(f"    가치 {won(p['qty'] * last['close'])} = equity0 의 {p['qty'] * last['close'] / (state.get('equity0') or 1) * 100:.1f}%")

    # 6. 신호 재구성 + 사후 성과
    print("\n## 6. 날짜별 신호 재구성과 사후 성과 (신호일 종가 기준, 다음날 사다리 매수 가정)")
    held_codes = defaultdict(set)
    for t in trades:
        if t["side"] == "buy":
            held_codes[t["code"]].add(t["time"][:10])
    rows_all = []
    for d in days:
        i = ipos[d]
        mret5 = ic[i] / ic[i - 5] - 1
        mdd20 = ic[i] / max(ic[max(0, i - 19):i + 1]) - 1
        panic = mret5 <= P["mkt_ret5"] or mdd20 <= P["mkt_dd20"]
        sigs = []
        for c, st in stocks.items():
            s = st.signal(d, panic)
            if s and s["ok"]:
                sigs.append((c, st, s))
        sigs.sort(key=lambda x: -x[2]["val20"])
        nxt = idx[i + 1]["date"] if i + 1 < len(idx) else None
        print(f"\n### {d} 지수급락조건 {'O' if panic else 'X'} (5일 {pct(mret5)}, 20일고점 {pct(mdd20)}) → 재구성 후보 {len(sigs)}건")
        for c, st, s in sigs:
            bought_next = nxt in held_codes.get(c, set())
            sim = sim_entry(st, s["i"])
            f1, f5, f10 = fwd(st, s["i"], 1), fwd(st, s["i"], 5), fwd(st, s["i"], 10)
            tag = "→ 다음날 매수" if bought_next else ""
            line = (f"- {nm(c)} 종가 {won(s['close'])} 5일 {pct(s['ret5'])} RSI {s['rsi']:.0f} 거래량 {s['vr']:.1f}배 "
                    f"| 이후 종가 1일 {pct(f1)} 5일 {pct(f5)} 10일 {pct(f10)} 최신 {pct(st.bars[-1]['close'] / s['close'] - 1)} {tag}")
            print(line)
            if sim["state"] == "체결":
                print(f"    가상 매수 {sim['fill'] * 100:.0f}% @{won(sim['entry'])} → 규칙대로면 {pct(sim['total'])}"
                      f"{' (진행 중, 남은 비중 ' + str(round(sim['open_left'] * 100)) + '%)' if sim['open_left'] > 0 else ''}"
                      f" · 이후 최고 {pct(sim['hi'])} 최저 {pct(sim['lo'])} · {'; '.join(sim['events']) or '청산 없음'}")
                rows_all.append((d, c, bought_next, sim["total"]))
            else:
                print(f"    가상 매수: {sim['state']}")

    if rows_all:
        print("\n## 7. 신호 요약 (가상 체결분, 같은 종목 중복 신호 포함)")
        taken = [r[3] for r in rows_all if r[2]]
        skip = [r[3] for r in rows_all if not r[2]]
        for lab, xs in (("실제 매수한 신호", taken), ("매수하지 않은 신호", skip)):
            if xs:
                print(f"- {lab} {len(xs)}건: 평균 {pct(sum(xs) / len(xs))}, 플러스 {sum(1 for x in xs if x > 0)}건")
        uniq = {}
        for d, c, b, t in rows_all:
            if not b and c not in uniq:
                uniq[c] = (d, t)
        if uniq:
            xs = [t for _, t in uniq.values()]
            print(f"- 매수하지 않은 신호(종목별 첫 신호만) {len(xs)}종목: 평균 {pct(sum(xs) / len(xs))}, 플러스 {sum(1 for x in xs if x > 0)}종목")
    print(f"\n지수 기간 수익률 {days[0]} → {last_day}: {pct(ic[-1] / ic[ipos[days[0]]] - 1)}")


if __name__ == "__main__":
    main()
