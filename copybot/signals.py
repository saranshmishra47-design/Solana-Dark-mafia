"""Signal book (who is pointing at which token) and scoreboard (how good each source has been).

Rules from the v14 report:
* every source counts once per token; social points are capped (default 50 in total)
* ELITE sources and very large whale buys are worth x1.3
* trending and narrative alone never start a buy
* each source's quality (0 to 1.5) is learned from its "calls": every token it points at
  is checked after 1 hour and 6 hours. +50% counts as a hit, -70% as a rug.
"""
import time
from collections import defaultdict

LEADER_TYPES = {"leader_buy", "hub_child_buy"}          # sources that start at quality 1.0
WEAK_TYPES = {"trending", "narrative"}                   # can never start a buy on their own
STRONG_TYPES = {"leader_buy", "hub_child_buy", "fresh_whale_buy", "smart_hold", "revival", "kol_hold"}
FAST_LANE_TYPES = {"leader_buy", "hub_child_buy"}


class SignalBook:
    def __init__(self, weights, window_min=60, big_mult=1.3, elite_mult=1.3, social_cap=50):
        self.weights = weights
        self.window = window_min * 60
        self.big_mult = big_mult
        self.elite_mult = elite_mult
        self.social_cap = social_cap
        self.items = defaultdict(dict)       # mint -> {(type, source_id): signal}

    def add(self, mint, stype, source_id, now=None, **info):
        now = now or time.time()
        key = (stype, source_id)
        if key not in self.items[mint]:
            self.items[mint][key] = {"type": stype, "source": source_id, "at": now, **info}
            return True
        return False

    def prune(self, now=None):
        now = now or time.time()
        for mint in list(self.items):
            self.items[mint] = {k: v for k, v in self.items[mint].items() if now - v["at"] <= self.window}
            if not self.items[mint]:
                del self.items[mint]

    def signals(self, mint):
        return list(self.items.get(mint, {}).values())

    def first_at(self, mint):
        s = self.signals(mint)
        return min(x["at"] for x in s) if s else 0

    def points(self, sig, scoreboard):
        w = self.weights.get(sig["type"], 0)
        if sig.get("big"):
            w *= self.big_mult
        if sig.get("elite"):
            w *= self.elite_mult
        return w * scoreboard.quality(sig["type"], sig["source"])

    def confidence(self, mint, scoreboard):
        total, social = 0.0, 0.0
        for s in self.live(mint, scoreboard):
            pts = self.points(s, scoreboard)
            if s["type"] == "social":
                pts = min(pts, max(self.social_cap - social, 0))
                social += pts
            total += pts
        return round(total, 1)

    def live(self, mint, scoreboard):
        # ELITE sources are never muted
        return [s for s in self.signals(mint) if s.get("elite") or not scoreboard.muted(s["type"], s["source"])]

    def can_trigger(self, mint, scoreboard):
        """True when at least one signal is something other than trending/narrative."""
        return any(s["type"] not in WEAK_TYPES for s in self.live(mint, scoreboard))

    def strong_sources(self, mint, scoreboard):
        """Independent strong sources for precision A+ (an ELITE source counts as 2)."""
        n = 0
        for s in self.live(mint, scoreboard):
            if s["type"] in STRONG_TYPES:
                n += 2 if s.get("elite") else 1
        return n

    def fast_lane(self, mint, scoreboard):
        """A trusted (quality >= 1.0) or ELITE leader / hub-child buy."""
        return any(s["type"] in FAST_LANE_TYPES and (s.get("elite") or scoreboard.quality(s["type"], s["source"]) >= 1.0)
                   for s in self.live(mint, scoreboard))

    def has_elite(self, mint, scoreboard):
        return any(s.get("elite") for s in self.live(mint, scoreboard))

    def clear(self, mint):
        self.items.pop(mint, None)


class Scoreboard:
    """Quality per source, learned from its calls (1h and 6h checks) and from copied trades."""

    CHECKS = (("h1", 3600), ("h6", 6 * 3600))

    def __init__(self, data=None, min_calls=8, hit=0.5, rug=-0.7):
        self.data = data or {}
        self.min_calls = min_calls
        self.hit, self.rug = hit, rug

    @staticmethod
    def key(stype, source):
        if stype in LEADER_TYPES or stype == "social":
            return f"{stype}:{source}"
        return stype

    def _rec(self, k):
        return self.data.setdefault(k, {"calls": [], "resolved": 0, "hits": 0, "rugs": 0, "copies": 0,
                                        "copy_pnl": 0.0, "fast_dumps": 0, "muted": ""})

    # ------------------------------------------------------------ calls
    def add_call(self, stype, source, mint, now, price):
        if not price:
            return False
        r = self._rec(self.key(stype, source))
        if any(c["mint"] == mint and now - c["at"] < 6 * 3600 for c in r["calls"]):
            return False
        r["calls"].append({"mint": mint, "at": now, "price": price, "done": False})
        r["calls"] = r["calls"][-60:]
        return True

    def open_call_mints(self):
        return sorted({c["mint"] for r in self.data.values() for c in r["calls"] if not c["done"]})

    def update_calls(self, now, prices):
        """prices: {mint: usd}. A call whose token vanished before any check counts as a rug."""
        for r in self.data.values():
            for c in r["calls"]:
                if c["done"]:
                    continue
                p = prices.get(c["mint"])
                age = now - c["at"]
                if p:
                    for name, secs in self.CHECKS:
                        if age >= secs and name not in c:
                            c[name] = round(p / c["price"], 3)
                if age >= self.CHECKS[-1][1]:
                    seen = [c.get(n) for n, _ in self.CHECKS if c.get(n) is not None]
                    c["done"] = True
                    r["resolved"] += 1
                    if not seen:
                        r["rugs"] += 1
                    elif max(seen) >= 1 + self.hit:
                        r["hits"] += 1
                    elif min(seen) <= 1 + self.rug:
                        r["rugs"] += 1

    # ------------------------------------------------------------ quality
    def stats(self, stype, source):
        r = self.data.get(self.key(stype, source))
        if not r:
            return {"resolved": 0, "hit_rate": 0.0, "rug_rate": 0.0, "copies": 0, "copy_pnl": 0.0, "fast_dumps": 0}
        n = r["resolved"]
        return {"resolved": n, "hit_rate": r["hits"] / n if n else 0.0, "rug_rate": r["rugs"] / n if n else 0.0,
                "copies": r["copies"], "copy_pnl": r["copy_pnl"], "fast_dumps": r["fast_dumps"]}

    def quality(self, stype, source):
        st = self.stats(stype, source)
        q = 1.0 if stype in LEADER_TYPES else 0.7
        if st["resolved"] >= self.min_calls:
            q = 0.3 + 2 * st["hit_rate"] - st["rug_rate"]
        if st["copies"] >= 3:
            q *= 1.2 if st["copy_pnl"] > 0 else 0.6
        return round(max(0.0, min(1.5, q)), 3)

    def mute_reason(self, stype, source):
        st = self.stats(stype, source)
        r = self.data.get(self.key(stype, source)) or {}
        if r.get("muted"):
            return r["muted"]
        if st["fast_dumps"] >= 2:
            return "dumped fast twice"
        if st["resolved"] >= 10 and st["hit_rate"] < 0.15:
            return "hit rate under 15%"
        if st["copies"] >= 4 and st["copy_pnl"] < -0.5:
            return "copies lost more than 0.5 SOL"
        return ""

    def muted(self, stype, source):
        return bool(self.mute_reason(stype, source))

    # ------------------------------------------------------------ copies and dumps
    def record_copy(self, sources, pnl_sol):
        seen = set()
        for stype, source in sources:
            k = self.key(stype, source)
            if k in seen:
                continue
            seen.add(k)
            r = self._rec(k)
            r["copies"] += 1
            r["copy_pnl"] = round(r["copy_pnl"] + pnl_sol, 5)

    def fast_dump(self, stype, source):
        r = self._rec(self.key(stype, source))
        r["fast_dumps"] += 1
        return r["fast_dumps"]

    def reset(self):
        self.data.clear()
