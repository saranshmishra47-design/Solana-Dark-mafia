"""Revival scanner (v14): old tokens (7+ days) waking up again.

A token qualifies when its last-3h volume is 5x+ its normal hourly volume, the price is up
but less than +150% since the spike began, it trades above its 7-day median, and more
unique wallets are buying than selling. Smart-holder check: did known leaders, ELITE
wallets or hubs already hold it before the spike? That adds a 'smart_hold' signal.
"""
import logging
import statistics

log = logging.getLogger("copybot")


class RevivalScanner:
    def __init__(self, clients, cfg, trend, smart_wallets):
        self.c, self.cfg, self.trend = clients, cfg, trend
        self.smart_wallets = smart_wallets      # callable -> {wallet: {"elite": bool}}
        self.checked = {}
        self.extra = {}                         # mint -> time, candidates from social / narrative
        self.found = {}                         # mint -> time flagged

    def candidates(self, now):
        mints = [p["mint"] for p in self.trend.latest if p.get("mint")]
        mints += [m for m, t in self.extra.items() if now - t < 6 * 3600]
        return [m for m in dict.fromkeys(mints) if now - self.checked.get(m, 0) > 3600]

    @staticmethod
    def check_candles(candles, price_now, spike_x=5, max_rise_pct=150):
        """candles: hourly [[ts,o,h,l,c,v]] oldest first. Returns (ok, reason, details)."""
        if len(candles) < 24:
            return False, "not enough history", {}
        base = [r[5] for r in candles[:-3] if r[5] > 0]
        if not base:
            return False, "no volume history", {}
        normal = statistics.median(base)
        recent = sum(r[5] for r in candles[-3:]) / 3
        spike = recent / normal if normal else 0
        start = candles[-3][1] or candles[-4][4]
        rise = (price_now / start - 1) * 100 if start else 0
        median_close = statistics.median(r[4] for r in candles)
        d = {"spike_x": round(spike, 1), "rise_pct": round(rise, 1), "above_median": price_now > median_close}
        if spike < spike_x:
            return False, "no volume spike", d
        if rise <= 0:
            return False, "price not rising", d
        if rise >= max_rise_pct:
            return False, "already up too much since the spike", d
        if price_now <= median_close:
            return False, "below its 7-day median", d
        return True, "", d

    def run(self, book, now, per_run=3):
        cands = self.candidates(now)[:10]
        if not cands:
            return 0
        pairs = self.c.dex.pairs(cands)
        n = 0
        for mint in cands:
            pair = pairs.get(mint)
            self.checked[mint] = now
            if not pair or (pair.get("age_min") or 0) < self.cfg["revival_min_age_days"] * 1440:
                continue
            if per_run <= 0:
                break
            per_run -= 1
            candles = self.c.gecko.ohlcv(pair["pair_address"], "hour", 1, 168)
            ok, why, d = self.check_candles(candles, pair["price_usd"], self.cfg["revival_spike_x"],
                                            self.cfg["revival_max_rise_pct"])
            flow = self.trend.flow.get(mint) or {}
            buyers, sellers = flow.get("buyers_h1"), flow.get("sellers_h1")
            if buyers is None:
                buyers, sellers = pair["buys_h1"], pair["sells_h1"]
            if ok and buyers <= sellers:
                ok, why = False, "more sellers than buyers"
            if not ok:
                continue
            book.add(mint, "revival", "scanner", now, profile="revival", **d)
            self.found[mint] = now
            n += 1
            log.info("revival: %s volume %sx, +%s%% since spike", pair["symbol"], d["spike_x"], d["rise_pct"])
            self.smart_holders(book, mint, now)
        for m in [m for m, t in self.checked.items() if now - t > 86400]:
            self.checked.pop(m, None)
        return n

    def smart_holders(self, book, mint, now):
        smart = self.smart_wallets()
        if not smart:
            return 0
        rows = self.c.rpc.largest_holders(mint)
        held = [r["owner"] for r in rows if r.get("owner") in smart]
        if held:
            elite = any(smart[w].get("elite") for w in held)
            book.add(mint, "smart_hold", "holders", now, wallets=held[:5], elite=elite)
            log.info("smart holders in %s: %d known wallets", mint[:6], len(held))
        return len(held)
