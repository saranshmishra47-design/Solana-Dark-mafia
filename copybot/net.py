"""Small HTTP helper: per-host rate limits, retries with backoff, and redaction of secrets.

Fix from the audit: a Telegram bot token sits in the URL *path* (/bot<token>/...),
and an RPC key often sits in the query (?api-key=...). redact() removes both, and
every error message that leaves this module goes through it.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "dark-mafia-paper-bot/15"

_TG_PATH = re.compile(r"/bot\d+:[A-Za-z0-9_-]+")
_KEYED = re.compile(r"(?i)([?&](?:api[-_]?key|key|token|apikey)=)[^&#\s]+")


def redact(text):
    s = str(text)
    s = _TG_PATH.sub("/bot<hidden>", s)
    s = _KEYED.sub(r"\1<hidden>", s)
    return s


def safe_url(url):
    """URL fit for logs: no query string, no Telegram token."""
    p = urllib.parse.urlsplit(url)
    return redact(f"{p.scheme}://{p.netloc}{p.path}")


class HttpError(Exception):
    def __init__(self, status, url, body=""):
        self.status = status
        self.body = body[:300]
        super().__init__(f"HTTP {status} from {safe_url(url)}")


class _Bucket:
    def __init__(self, per_minute):
        self.gap = 60.0 / max(per_minute, 1)
        self.next_at = 0.0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            if now < self.next_at:
                time.sleep(self.next_at - now)
                now = self.next_at
            self.next_at = now + self.gap


# Free-tier limits (requests per minute). GeckoTerminal keyless is about 30/min;
# we stay well under it because several scanners share it.
LIMITS = {
    "api.geckoterminal.com": 20,
    "api.dexscreener.com": 250,
    "api.rugcheck.xyz": 60,
    "lite-api.jup.ag": 50,
    "api.jup.ag": 50,
    "www.reddit.com": 20,
    "api.telegram.org": 60,
}
_buckets = {}
_blk = threading.Lock()


def _bucket(host):
    with _blk:
        if host not in _buckets:
            _buckets[host] = _Bucket(LIMITS.get(host, 120))
        return _buckets[host]


class PaperLockError(RuntimeError):
    """Raised when anything tries to reach an endpoint that could move money."""


# PAPER LOCK: this build can never send a swap or a transaction, even by mistake.
_LOCKED_PATHS = ("/execute", "/swap-instructions", "/swap/v1/swap", "/ultra/v1/order", "/ultra/v1/execute")
_LOCKED_RPC = {"sendTransaction", "sendRawTransaction", "sendBundle", "simulateBundle", "requestAirdrop"}


def paper_lock(url, payload=None):
    u = urllib.parse.urlsplit(url)
    path = u.path.rstrip("/")
    if any(path.endswith(x) for x in _LOCKED_PATHS) or "jito" in u.netloc.lower():
        raise PaperLockError(f"PAPER LOCK: blocked call to {safe_url(url)}")
    if isinstance(payload, dict) and payload.get("method") in _LOCKED_RPC:
        raise PaperLockError(f"PAPER LOCK: blocked RPC {payload.get('method')}")


def request(url, payload=None, timeout=15, retries=3, headers=None):
    """GET (payload None) or POST JSON. Returns parsed JSON. Raises HttpError."""
    paper_lock(url, payload)
    host = urllib.parse.urlsplit(url).netloc
    data = None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode()
        hdrs["Content-Type"] = "application/json"
    last = None
    for attempt in range(retries + 1):
        _bucket(host).wait()
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode("utf-8", "replace")
                try:
                    return json.loads(body) if body else None
                except json.JSONDecodeError:
                    raise HttpError(r.status, url, "invalid JSON: " + body[:80]) from None
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")
            except Exception:
                pass
            last = HttpError(e.code, url, body)
            if e.code == 429 or e.code >= 500:
                time.sleep(10 * (attempt + 1) if e.code == 429 else 2 * (attempt + 1))
                continue
            raise last from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = HttpError(0, url, redact(e))
            time.sleep(2 * (attempt + 1))
    raise last


def get(url, **kw):
    return request(url, None, **kw)


def post(url, payload, **kw):
    return request(url, payload, **kw)
