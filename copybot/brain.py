"""Pro Brain (v1-million, SHADOW ONLY): expected value per setup.

A setup is (lane, strongest signal type, market mood). For each setup the brain keeps the
closed paper trades' % results and computes a shrunk average (pulled toward the overall
average until there are enough trades) with a 95% band. Verdicts:
  LEARNING  fewer than brain_min_n trades
  TAKE      whole band above 0
  SKIP      whole band below 0
  UNSURE    band crosses 0
It only writes its verdict next to each buy (data/brain.jsonl). It never blocks or sizes a trade.
"""
import math

ORDER = ("leader_buy", "hub_child_buy", "fresh_whale_buy", "smart_hold", "revival", "kol_hold",
         "social", "narrative", "trending")


def setup_key(lane, signal_types, mood):
    top = next((t for t in ORDER if t in signal_types), "other")
    return f"{lane}|{top}|{mood}"


class Brain:
    def __init__(self, store, min_n=5, prior_n=10):
        self.store, self.min_n, self.prior_n = store, min_n, prior_n
        self.data = store.load("brain.json", {})

    def learn(self, key, pnl_pct):
        self.data.setdefault(key, []).append(round(pnl_pct, 2))
        self.data[key] = self.data[key][-500:]
        self.store.save("brain.json", self.data)

    def _all(self):
        return [x for v in self.data.values() for x in v]

    def ev(self, key):
        xs = self.data.get(key, [])
        allx = self._all()
        g = sum(allx) / len(allx) if allx else 0.0
        n = len(xs)
        if n == 0:
            return {"n": 0, "ev": g, "low": None, "high": None, "verdict": "LEARNING"}
        mean = sum(xs) / n
        shrunk = (n * mean + self.prior_n * g) / (n + self.prior_n)
        sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1)) if n > 1 else abs(mean) or 50.0
        half = 1.96 * sd / math.sqrt(n)
        low, high = shrunk - half, shrunk + half
        if n < self.min_n:
            v = "LEARNING"
        elif low > 0:
            v = "TAKE"
        elif high < 0:
            v = "SKIP"
        else:
            v = "UNSURE"
        return {"n": n, "ev": round(shrunk, 2), "low": round(low, 2), "high": round(high, 2), "verdict": v}

    def report(self):
        return {k: self.ev(k) for k in sorted(self.data)}
