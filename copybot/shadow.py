"""Shadow book: every researched token (bought or rejected) is saved with its
features, then its price is checked again at 30m / 2h / 6h / 24h. This shows
which filter would have saved us and which one made us miss a runner."""
import logging

log = logging.getLogger("copybot")


class Shadow:
    def __init__(self, store, checks_min):
        self.store = store
        self.checks = checks_min
        self.pending = store.load("shadow_pending.json", [])

    def record(self, now, mint, decision, reason, features, confidence):
        row = {"at": now, "mint": mint, "decision": decision, "reason": reason,
               "confidence": confidence, "features": features}
        self.store.append_jsonl("shadow.jsonl", row)
        price = features.get("price_usd")
        if price:
            self.pending.append({"at": now, "mint": mint, "decision": decision, "reason": reason,
                                 "price": price, "done": []})

    def due(self, now):
        mints = set()
        for p in self.pending:
            for c in self.checks:
                if c not in p["done"] and now - p["at"] >= c * 60:
                    mints.add(p["mint"])
        return list(mints)

    def update(self, now, pairs):
        keep = []
        for p in self.pending:
            pair = pairs.get(p["mint"])
            for c in self.checks:
                if c in p["done"] or now - p["at"] < c * 60:
                    continue
                p["done"].append(c)
                mult = (pair["price_usd"] / p["price"]) if pair and pair["price_usd"] else 0.0
                self.store.append_jsonl("shadow_outcomes.jsonl", {
                    "mint": p["mint"], "decision": p["decision"], "reason": p["reason"],
                    "after_min": c, "mult": round(mult, 3)})
            if len(p["done"]) < len(self.checks):
                keep.append(p)
        self.pending = keep[-5000:]
        self.store.save("shadow_pending.json", self.pending)


def missed_report(store, min_mult=2.0):
    """Rejected tokens that later went up min_mult times or more, grouped by the reason we rejected them."""
    best = {}
    for o in store.read_jsonl("shadow_outcomes.jsonl"):
        if o["decision"] != "rejected":
            continue
        k = (o["mint"], o["reason"])
        best[k] = max(best.get(k, 0), o["mult"])
    by_reason = {}
    for (mint, reason), mult in best.items():
        r = by_reason.setdefault(reason, {"checked": 0, "missed_runners": 0, "rugs_avoided": 0})
        r["checked"] += 1
        r["missed_runners"] += mult >= min_mult
        r["rugs_avoided"] += mult <= 0.3
    return by_reason
