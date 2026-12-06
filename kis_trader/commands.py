"""텔레그램 명령 응답. 엔진 상태(state.json)·체결 기록(trades.csv)·일봉 캐시를 읽기만 하고 주문은 내지 않는다.

  /help            명령 목록
  /balance         계좌 잔고(증권사 조회)
  /pos             보유 포지션: 평단·현재가·수익률·보유일·익절/손절가
  /orders          오늘 미체결 주문
  /trades [N]      최근 N거래일 체결 내역 (기본 3)
  /pnl [N]         최근 N거래일 실현손익(매도 체결별) + 누적 실현·현재 평가손익 (기본 3)
  /daily [N]       최근 N거래일 일별 평가손익·실현손익·하루 변화 (기본 3)
  /plans           다음 거래일 매수 후보
  /status          엔진 상태: 날짜·국면·진행 단계·매수 중단 여부·마지막 동작 시각
  /stop            [안전장치] 신규 매수 중단 + 미체결 매수 취소 (보유 종목 익절·손절은 계속, /resume 까지 유지)
  /resume          /stop 해제 (오늘 이미 멈췄으면 다음 거래일 개장부터 매수)
  /sellall         [안전장치] 보유 전 종목 시장가 매도 + /stop. 장중에만, 60초 안에 "/sellall 확인" 을 다시 보내야 실행

조회 명령은 주문을 내지 않는다. /stop·/sellall 은 파일(data/STOP, data/SELLALL)만 남기고 매매 루프가 20초 안에 처리한다.
손익은 trades.csv 의 체결가로 이동평균 평단을 계산하고 수수료·거래세(지수 ETF 는 세금 없음)를 뺀 추정치다.
"""
from __future__ import annotations

import csv
import os
import time
from collections import defaultdict
from datetime import datetime

from .ticks import shift

HELP = __doc__.split("\n\n")[1]


def _won(x: float) -> str:
    return f"{x:+,.0f}" if x else "0"


def _n(args, default=3) -> int:
    try:
        return max(1, min(int(args[0]), 20))
    except (IndexError, ValueError):
        return default


class Commands:
    def __init__(self, engine):
        self.e = engine
        c = engine.cfg.get("costs") or {}
        self.fee, self.tax = float(c.get("fee", 0.00015)), float(c.get("tax", 0.0020))
        self._names = None
        self._sellall_at = 0.0

    def handlers(self) -> dict:
        return {"/help": self.help, "/start": self.help, "/balance": lambda a: self.e.balance_text(),
                "/pos": self.pos, "/orders": self.orders, "/trades": self.trades, "/pnl": self.pnl,
                "/daily": self.daily, "/plans": self.plans, "/status": self.status,
                "/stop": self.stop, "/resume": self.resume, "/sellall": self.sellall}

    # ------------------------------------------------------------------ 공통
    def name(self, code: str) -> str:
        if self._names is None:
            self._names = {}
            path = os.path.join(self.e.data_dir, "universe.csv")
            if os.path.exists(path):
                with open(path, newline="", encoding="utf-8") as f:
                    self._names = {r["code"]: r.get("name", "") for r in csv.DictReader(f)}
            self._names.setdefault(self.e.index_code, "KODEX 200")
        return self._names.get(code) or code

    def _rows(self) -> list:
        if not os.path.exists(self.e.trades_path):
            return []
        with open(self.e.trades_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            r["qty"], r["price"] = int(r["qty"]), float(r["price"])
        return sorted(rows, key=lambda r: r["time"])

    def _ledger(self):
        """체결을 순서대로 따라가며 (매도별 실현손익 목록, 날짜별 장 마감 보유 {날짜: {code: (qty, 평단)}}) 계산."""
        hold = {}                                   # code -> [qty, avg]
        sells, snaps = [], {}
        for r in self._rows():
            h = hold.setdefault(r["code"], [0, 0.0])
            if r["side"] == "buy":
                h[1] = (h[0] * h[1] + r["qty"] * r["price"]) / (h[0] + r["qty"])
                h[0] += r["qty"]
            else:
                q = min(r["qty"], h[0]) or r["qty"]
                tax = 0 if r["strat"] == "park" else self.tax
                pnl = q * (r["price"] * (1 - self.fee - tax) - h[1] * (1 + self.fee))
                sells.append({**r, "avg": h[1], "pnl": pnl, "ret": r["price"] / h[1] - 1 if h[1] else 0})
                h[0] = max(h[0] - r["qty"], 0)
            snaps[r["time"][:10]] = {c: (v[0], v[1]) for c, v in hold.items() if v[0] > 0}
        return sells, snaps

    def _days(self, n: int) -> list:
        """최근 n 거래일(지수 일봉 기준, 오늘 장중이면 오늘 포함) 'YYYY-MM-DD' 목록."""
        days = []
        path = os.path.join(self.e.daily_dir, f"{self.e.index_code}.csv")
        if os.path.exists(path):
            with open(path, newline="") as f:
                days = [r["date"][:10] for r in csv.DictReader(f)]
        today = self.e.now().strftime("%Y-%m-%d")
        traded_today = any(r["time"].startswith(today) for r in self._rows())
        if today not in days and (self.e.st.get("date") == today and "open" in self.e.st.get("done", [])
                                  and not self.e.st.get("holiday") or traded_today):
            days.append(today)
        days += sorted({r["time"][:10] for r in self._rows()} - set(days))
        return sorted(days)[-n:]

    def _close(self, code: str, day: str, live: dict):
        path = os.path.join(self.e.daily_dir, f"{code}.csv")
        if os.path.exists(path):
            with open(path, newline="") as f:
                for r in csv.DictReader(f):
                    if r["date"][:10] == day:
                        return float(r["close"])
        if day == self.e.now().strftime("%Y-%m-%d") and code in live:
            return live[code]
        return None

    def _live(self) -> dict:
        try:
            return {c: h["price"] for c, h in self.e.b.balance()["holdings"].items() if h.get("price")}
        except Exception:
            return {}

    # ------------------------------------------------------------------ 명령
    def help(self, args=()) -> str:
        return "[명령]\n" + HELP

    def pos(self, args=()) -> str:
        ps = self.e.st["positions"]
        if not ps:
            return "[보유] 엔진이 관리하는 보유 종목 없음"
        live = self._live()
        lines = [f"[보유 {self.e.now():%m/%d %H:%M}]"]
        tot_c = tot_v = 0.0
        for code, p in ps.items():
            s = self.e.S.get(p["strat"])
            px = live.get(code, 0)
            if px:
                tot_c += p["qty"] * p["entry"]
                tot_v += p["qty"] * px
            ret = f"{px:,.0f} ({px / p['entry'] - 1:+.2%})" if px else "현재가 조회 실패"
            lines.append(f"• {self.name(code)}({code}) {p['qty']}주 평단 {p['entry']:,.0f} → {ret}")
            extra = [f"보유 {p['days']}/{s.max_hold if s else '?'}일"]
            if s:
                sold = p.get("tp_sold") or []
                tps = [f"{shift(p['entry'] * (1 + pct), 0):,}({'완료' if i < len(sold) and q == 0 else f'{q}주'})"
                       for i, ((pct, _), q) in enumerate(zip(s.tps(), self.e._tp_left(p, s)))]
                if tps:
                    extra.append("익절 " + " / ".join(tps))
                lv = s.stops()
                if lv:
                    extra.append("손절 " + " / ".join(f"{p['entry'] * (1 - a):,.0f}" for a, _ in lv[p.get("sl_done", 0):]))
                else:
                    extra.append(f"손절 {p.get('stop', 0):,.0f}")
            lines.append("  " + " | ".join(extra))
        if tot_c:
            lines.append(f"합계 매입 {tot_c:,.0f} → 평가 {tot_v:,.0f} ({_won(tot_v - tot_c)}원, {tot_v / tot_c - 1:+.2%})")
        return "\n".join(lines)

    def orders(self, args=()) -> str:
        today = self.e.now().strftime("%Y-%m-%d")
        if self.e.st.get("date") != today:
            return f"[미체결 주문] 오늘 주문 없음 (마지막 기록 {self.e.st.get('date')}, 당일 주문은 장 마감에 소멸)"
        od = [o for o in self.e.st["orders"] if o["open"]]
        if not od:
            return f"[미체결 주문 {self.e.st.get('date', '')}] 없음"
        lines = [f"[미체결 주문 {self.e.st.get('date', '')}] {len(od)}건"]
        for o in od:
            side = "매수" if o["side"] == "buy" else "매도"
            px = f"{o['price']:,}" if o["price"] else "시장가"
            lines.append(f"• {self.name(o['code'])} {side} {o['qty']}주 @{px} 체결 {o['filled']}주 ({o.get('why') or o['kind']})")
        return "\n".join(lines)

    def trades(self, args=()) -> str:
        n = _n(args)
        days = set(self._days(n))
        rows = [r for r in self._rows() if r["time"][:10] in days]
        if not rows:
            return f"[최근 {n}거래일 체결] 없음"
        lines = [f"[최근 {n}거래일 체결] {len(rows)}건"]
        cur = None
        for r in rows:
            if r["time"][:10] != cur:
                cur = r["time"][:10]
                lines.append(f"— {cur[5:].replace('-', '/')}")
            side = "매수" if r["side"] == "buy" else "매도"
            lines.append(f"{r['time'][11:16]} {self.name(r['code'])} {side} {r['qty']}주 @{r['price']:,.0f} ({r['why']})")
        return "\n".join(lines)

    def pnl(self, args=()) -> str:
        n = _n(args)
        days = set(self._days(n))
        sells, _ = self._ledger()
        recent = [s for s in sells if s["time"][:10] in days]
        lines = [f"[실현손익 최근 {n}거래일]"]
        if recent:
            for s in recent:
                lines.append(f"{s['time'][5:16].replace('-', '/')} {self.name(s['code'])} {s['qty']}주 "
                             f"{s['avg']:,.0f}→{s['price']:,.0f} ({s['ret']:+.1%}) {_won(s['pnl'])}원 [{s['why']}]")
            lines.append(f"기간 합계 {_won(sum(s['pnl'] for s in recent))}원 ({len(recent)}건)")
        else:
            lines.append("기간 중 매도 체결 없음")
        allp = sum(s["pnl"] for s in sells)
        wins = sum(1 for s in sells if s["pnl"] > 0)
        lines.append(f"누적 실현 {_won(allp)}원 (매도 {len(sells)}건" + (f", 이익 {wins}건)" if sells else ")"))
        live = self._live()
        un = [(p["qty"] * (live[c] - p["entry"])) for c, p in self.e.st["positions"].items() if c in live]
        if un:
            lines.append(f"현재 평가손익 {_won(sum(un))}원 (보유 {len(un)}종목)")
        lines.append("※ 수수료·거래세 차감 추정치")
        return "\n".join(lines)

    def daily(self, args=()) -> str:
        n = _n(args)
        days = self._days(n + 1)                    # 첫날의 하루 변화를 구하려고 하루 더
        sells, snaps = self._ledger()
        live = self._live() if days and days[-1] == self.e.now().strftime("%Y-%m-%d") else {}
        rows, prev_total = [], None
        snap = {}
        all_days = sorted(set(snaps))
        for d in days:
            for sd in all_days:                     # d 장 마감 시점의 보유
                if sd <= d:
                    snap = snaps[sd]
            unreal, miss = 0.0, []
            for code, (q, avg) in snap.items():
                c = self._close(code, d, live)
                if c is None:
                    miss.append(self.name(code))
                    continue
                unreal += q * (c - avg)
            real_day = sum(s["pnl"] for s in sells if s["time"][:10] == d)
            real_cum = sum(s["pnl"] for s in sells if s["time"][:10] <= d)
            total = unreal + real_cum
            chg = None if prev_total is None or miss else total - prev_total
            rows.append((d, unreal, len(snap), real_day, chg, miss))
            prev_total = None if miss else total
        rows = rows[-n:]
        if not rows:
            return f"[일별 손익 최근 {n}거래일] 기록 없음"
        lines = [f"[일별 손익 최근 {n}거래일]"]
        for d, unreal, k, real_day, chg, miss in rows:
            line = f"{d[5:].replace('-', '/')} 평가 {_won(unreal)} ({k}종목) | 실현 {_won(real_day)} | 하루 {('%s' % _won(chg)) if chg is not None else '-'}"
            if miss:
                line += f" (종가 없음: {', '.join(miss)})"
            lines.append(line)
        lines.append("※ 장 마감 종가 기준(오늘 장중은 현재가), 하루 = 평가+실현 합계의 전일 대비 변화")
        return "\n".join(lines)

    def plans(self, args=()) -> str:
        st = self.e.st
        pl = st.get("plans", [])
        head = f"[매수 후보] 기준일 {st.get('plan_date', '?')} | 국면 {st.get('regime', '?')}"
        if not pl:
            return head + "\n후보 없음"
        lines = [head]
        for p in pl[:15]:
            held = " (보유 중 → 건너뜀)" if p["code"] in st["positions"] else ""
            lines.append(f"• {p['strat']} {self.name(p['code'])}({p['code']}) 종가 {p['close']:,.0f}{held}")
        return "\n".join(lines)

    def status(self, args=()) -> str:
        st = self.e.st
        hb = os.path.join(self.e.data_dir, "heartbeat")
        age = ""
        if os.path.exists(hb):
            age = f"{time.time() - os.path.getmtime(hb):.0f}초 전"
        flags = []
        if st.get("halt_entries"):
            flags.append("신규 매수 중단")
        if st.get("holiday"):
            flags.append("휴장 판단")
        if st.get("wait_open"):
            flags.append("개장 대기")
        if os.path.exists(os.path.join(self.e.data_dir, "STOP")):
            flags.append("STOP 파일")
        return (f"[상태 {datetime.now():%m/%d %H:%M}] env={self.e.cfg.get('env')} | 상태일 {st.get('date')} | 국면 {st.get('regime')}\n"
                f"진행: {', '.join(st.get('done', [])) or '없음'}\n"
                f"보유 {len(st['positions'])}종목 | 미체결 {sum(1 for o in st['orders'] if o['open'])}건 | "
                f"후보 {len(st.get('plans', []))}건 | 마지막 동작 {age or '?'}"
                + (f"\n⚠ {', '.join(flags)}" if flags else ""))


    # ------------------------------------------------------------------ 안전장치
    def _path(self, name: str) -> str:
        return os.path.join(self.e.data_dir, name)

    def stop(self, args=()) -> str:
        with open(self._path("STOP"), "w") as f:
            f.write(self.e.now().isoformat())
        n = sum(1 for o in self.e.st["orders"] if o["open"] and o["side"] == "buy")
        return (f"[STOP] 신규 매수를 멈춥니다. 미체결 매수 {n}건은 20초 안에 취소됩니다(장 시간 중).\n"
                f"보유 {len(self.e.st['positions'])}종목의 익절·손절 매도는 계속합니다. 해제: /resume")

    def resume(self, args=()) -> str:
        if not os.path.exists(self._path("STOP")):
            return "STOP 상태가 아닙니다."
        os.remove(self._path("STOP"))
        today = self.e.st.get("halt_entries") and "open" in self.e.st.get("done", [])
        return ("[재개] STOP 해제. " + ("오늘은 이미 매수 단계가 지나 다음 거래일 개장부터 매수합니다."
                                         if today else "다음 매수 단계부터 정상 동작합니다."))

    def sellall(self, args=()) -> str:
        pos = self.e.st["positions"]
        if not pos:
            return "보유 종목이 없습니다. 매수만 멈추려면 /stop"
        if self.e.phase(self.e.now().strftime("%H:%M")) not in ("intraday", "closing") \
                or self.e.now().weekday() >= 5:
            return "전량 매도는 장중(09:01~15:20)에만 가능합니다. 매수만 멈추려면 /stop"
        names = ", ".join(f"{self.name(c)} {p['qty']}주" for c, p in pos.items())
        if [a.strip() for a in args][:1] == ["확인"] and time.time() - self._sellall_at <= 60:
            self._sellall_at = 0.0
            with open(self._path("SELLALL"), "w") as f:
                f.write(self.e.now().isoformat())
            return f"[전량 매도] 20초 안에 시장가 매도 주문을 냅니다: {names}\n이후 신규 매수도 중단(STOP). 재개: /resume"
        self._sellall_at = time.time()
        return f"⚠ 보유 전 종목을 시장가로 팝니다: {names}\n실행하려면 60초 안에 \"/sellall 확인\" 을 보내세요."
