"""Market scanners. They run inside the main loop on their own timers (no threads,
so there is no race between scanners and trading)."""
import logging
from datetime import datetime

log = logging.getLogger("copybot")


def iso_ts(ts):
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


class TrendScanner:
    """GeckoTerminal trending pools -> 'trending' signals (never enough to buy alone).
    Also keeps buyer/seller counts for the fake-volume check and the market mood."""

    def __init__(self, clients, cfg):
        self.c, self.cfg = clients, cfg
        self.latest = []            # last trending list, shared with other scanners
        self.flow = {}              # mint -> buyers/sellers stats
        self.ok_at = 0

    def run(self, book, now):
        self.latest = self.c.gecko.trending(self.cfg["trend_top_n"])
        self.ok_at = now
        for p in self.latest:
            if p["mint"]:
                self.flow[p["mint"]] = {**p, "at": now}
                book.add(p["mint"], "trending", "gecko", now)
        return len(self.latest)

    def green_share(self):
        if not self.latest:
            return None
        return sum(1 for p in self.latest if p.get("chg_h24", 0) > 0) / len(self.latest)

    def prune(self, now):
        for m in [m for m, v in self.flow.items() if now - v.get("at", now) > 6 * 3600]:
            self.flow.pop(m, None)


def market_mood(sol_chg_h24, green_share):
    """cold / cool / normal / hot from SOL's 24h move and how many trending tokens are green."""
    g = 0.5 if green_share is None else green_share
    s = sol_chg_h24 or 0
    if s <= -5 or g < 0.3:
        return "cold"
    if s < 0 or g < 0.45:
        return "cool"
    if s >= 5 and g >= 0.6:
        return "hot"
    return "normal"


class WhaleScanner:
    """Big buys ($3k+) on trending pools by brand-new wallets -> 'fresh_whale_buy',
    then the funding trail of that wallet (hubs, dev bundles)."""

    def __init__(self, clients, cfg, trend, funding=None):
        self.c, self.cfg, self.trend, self.funding = clients, cfg, trend, funding
        self.i = 0
        self.seen_tx = set()
        self.fresh_cache = {}
        self.bundles = []           # mints flagged as dev bundles, read by the bot

    def _fresh(self, wallet, now):
        if wallet in self.fresh_cache:
            return self.fresh_cache[wallet]
        sigs = self.c.rpc.signatures(wallet, self.cfg["fresh_wallet_max_txs"] + 1)
        fresh = False
        if 0 < len(sigs) <= self.cfg["fresh_wallet_max_txs"]:
            oldest = min((s.get("blockTime") or now) for s in sigs)
            fresh = now - oldest <= self.cfg["fresh_wallet_max_age_h"] * 3600
        self.fresh_cache[wallet] = fresh
        return fresh

    def run(self, book, now, price_of=None):
        pools = [p for p in self.trend.latest[:8] if p["pool"]]
        if not pools:
            return 0
        p = pools[self.i % len(pools)]
        self.i += 1
        n = 0
        for t in self.c.gecko.big_buys(p["pool"], self.cfg["whale_min_usd"]):
            if t["tx"] in self.seen_tx or now - (iso_ts(t["time"]) or now) > 600:
                continue
            self.seen_tx.add(t["tx"])
            if t["wallet"] and self._fresh(t["wallet"], now):
                big = t["usd"] >= 2 * self.cfg["whale_min_usd"]
                if book.add(p["mint"], "fresh_whale_buy", t["wallet"], now, usd=t["usd"], big=big):
                    n += 1
                    log.info("fresh whale %s bought $%.0f of %s", t["wallet"][:6], t["usd"], p["name"])
                if self.funding is not None:
                    price = price_of(p["mint"]) if price_of else 0
                    if self.funding.on_fresh_buy(t["wallet"], p["mint"], now, price, book) == "bundle":
                        self.bundles.append(p["mint"])
        if len(self.seen_tx) > 5000:
            self.seen_tx = set(list(self.seen_tx)[-2000:])
        if len(self.fresh_cache) > 5000:
            self.fresh_cache.clear()
        return n
