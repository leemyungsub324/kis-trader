"""텔레그램 알림 (v1 notify/telegram.py 이식). 토큰이 없으면 아무것도 하지 않는다.

전송 실패는 매매에 영향을 주지 않는다. 설정은 환경변수 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID
(docker compose 의 env_file .env) 또는 config.yaml 의 telegram: {bot_token, chat_id}.
"""
from __future__ import annotations

import logging
import os
import threading
import time

import requests

from .logging_setup import mask

log = logging.getLogger("notify")


class Notifier:
    def __init__(self, token: str = "", chat_id: str = "", session=None):
        self._token, self._chat = token or "", str(chat_id or "")
        self._http = session or requests.Session()

    @property
    def enabled(self) -> bool:
        return bool(self._token and self._chat)

    @classmethod
    def from_cfg(cls, cfg: dict) -> "Notifier":
        t = cfg.get("telegram") or {}
        return cls(os.environ.get("TELEGRAM_BOT_TOKEN") or t.get("bot_token", ""),
                   os.environ.get("TELEGRAM_CHAT_ID") or t.get("chat_id", ""))

    def send(self, text: str) -> None:
        if not self.enabled:
            return
        try:
            r = self._http.post(f"https://api.telegram.org/bot{self._token}/sendMessage",
                                json={"chat_id": self._chat, "text": mask(text)[:3500]}, timeout=10)
            if r.status_code != 200:
                log.warning("텔레그램 전송 실패 HTTP %s", r.status_code)
        except requests.RequestException as e:
            # 예외 문자열에 URL(토큰)이 들어갈 수 있어 타입만 기록한다.
            log.warning("텔레그램 전송 오류: %s", type(e).__name__)

    def start_commands(self, handlers: dict) -> None:
        """텔레그램 명령(/balance 등)을 백그라운드 스레드에서 받아 handlers[명령]() 의 문자열로 답한다.
        설정된 chat_id 에서 온 메시지만 처리한다. 스레드는 데몬이라 매매 루프와 무관하게 돈다."""
        if self.enabled and handlers:
            threading.Thread(target=self._poll, args=(handlers,), daemon=True, name="tg-commands").start()

    def handle(self, text: str, handlers: dict) -> None:
        """'/명령 인자...' 한 줄을 처리해 답을 보낸다. 모르는 명령이나 일반 글에는 /help 로 답한다."""
        words = text.strip().split()
        if not words:
            return
        cmd, args = words[0].split("@")[0].lower(), words[1:]
        fn = handlers.get(cmd) or handlers.get("/help")
        log.info("텔레그램 명령 %s %s", cmd, " ".join(args)[:30])
        if fn is None:
            return
        try:
            out = fn(args)
            if cmd not in handlers:
                out = f"모르는 명령: {cmd[:20]}\n\n{out}"
            self.send(out)
        except Exception as e:
            log.exception("명령 처리 실패 %s", cmd)
            self.send(f"{cmd} 처리 실패: {type(e).__name__}")

    def _poll(self, handlers: dict) -> None:
        url = f"https://api.telegram.org/bot{self._token}/getUpdates"
        offset = None
        try:                                    # 시작 전에 쌓인 메시지는 건너뛴다
            r = self._http.get(url, params={"offset": -1}, timeout=10).json()
            if r.get("result"):
                offset = r["result"][-1]["update_id"] + 1
        except Exception as e:
            log.warning("텔레그램 명령 초기화 오류: %s", type(e).__name__)
        while True:
            try:
                params = {"timeout": 25, **({"offset": offset} if offset is not None else {})}
                r = self._http.get(url, params=params, timeout=35).json()
                for u in r.get("result", []):
                    offset = u["update_id"] + 1
                    m = u.get("message") or {}
                    if str((m.get("chat") or {}).get("id", "")) != self._chat:
                        continue
                    self.handle(m.get("text") or "", handlers)
            except Exception as e:
                log.warning("텔레그램 명령 수신 오류: %s", type(e).__name__)
                time.sleep(10)


class NullNotifier:
    enabled = False

    def send(self, text: str) -> None:
        pass

    def start_commands(self, handlers: dict) -> None:
        pass
