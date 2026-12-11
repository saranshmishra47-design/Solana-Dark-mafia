"""Telegram alerts and owner-only commands. The token is never written to logs."""
import logging
import urllib.parse

from . import net

log = logging.getLogger("copybot")


class Telegram:
    def __init__(self, token, chat_id, http=None):
        self.token = token
        self.chat_id = str(chat_id or "")
        self.offset = 0
        self.enabled = bool(token and chat_id)
        self.http = http or net

    def _url(self, method):
        return f"https://api.telegram.org/bot{self.token}/{method}"

    def send(self, text):
        if not self.enabled:
            return
        try:
            self.http.post(self._url("sendMessage"), {"chat_id": self.chat_id, "text": text[:4000]})
        except Exception as e:                       # never let alerts crash the bot
            log.warning("telegram send failed: %s", net.redact(e))

    def commands(self):
        """New commands from the owner's chat only: list of strings like '/status'."""
        if not self.enabled:
            return []
        q = urllib.parse.urlencode({"offset": self.offset, "timeout": 0})
        try:
            d = self.http.get(self._url("getUpdates") + "?" + q) or {}
        except Exception as e:
            log.warning("telegram poll failed: %s", net.redact(e))
            return []
        out = []
        for u in d.get("result") or []:
            self.offset = max(self.offset, u.get("update_id", 0) + 1)
            msg = u.get("message") or {}
            if str((msg.get("chat") or {}).get("id")) != self.chat_id:
                continue                             # ignore everyone except the owner
            text = (msg.get("text") or "").strip()
            if text.startswith("/"):
                out.append(text.split("@")[0])
        return out
