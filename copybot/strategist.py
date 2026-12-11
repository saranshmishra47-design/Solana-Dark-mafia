"""Strategist (v14) and Tuner (shadow).

Strategist: after 15+ closed paper trades it looks at the results and at the shadow book
(what happened to tokens we rejected) and proposes up to 3 changes to the TUNABLE settings,
each at most +/-20%. Nothing changes until you send /approve on Telegram (or /reject).
Approved changes go to data/overrides.json and a new line in data/strategy_versions.jsonl.

Tuner: shadow only. Once a day it writes what it *would* change (+/-10% a day, never outside
0.5x-1.5x of the original value) to data/tuner.jsonl. It never changes the live settings.
"""
import time

from . import stats

TUNABLE = {
    # key: (direction that makes the bot STRICTER, is_int)
    "min_confidence": (+1, True), "min_liquidity_usd": (+1, True), "min_trend_score": (+1, True),
    "chase_guard_pct": (-1, False), "max_pump_1h_pct": (-1, False), "max_pump_5m_pct": (-1, False),
    "base_size_sol": (-1, False), "ai_buy_conviction": (+1, True), "max_top10_pct": (-1, False),
    "min_traders_h1": (+1, True), "research_lane_min": (+1, True), "dead_minutes": (-1, True),
    "max_hold_hours": (-1, False), "min_pool_age_min": (+1, True),
}
REASON_KEY = {   # research reject key -> setting that loosens it
    "trend": "min_trend_score", "pumped": "max_pump_1h_pct", "chase_guard": "chase_guard_pct",
    "liquidity": "min_liquidity_usd", "fake_volume": "min_traders_h1", "holders": "max_top10_pct",
    "pool_age": "min_pool_age_min",
}
MAX_STEP = 0.20


def step(cfg, key, stricter, frac):
    sign, is_int = TUNABLE[key]
    d = sign if stricter else -sign
    frac = min(frac, MAX_STEP)
    new = cfg[key] * (1 + d * frac)
    return int(round(new)) if is_int else round(new, 4)


def validate(changes, base_cfg):
    """Only TUNABLE keys, at most 3, each within +/-20% of the current value."""
    if len(changes) > 3:
        return False, "more than 3 changes"
    for k, v in changes.items():
        if k not in TUNABLE:
            return False, f"{k} cannot be tuned"
        cur = base_cfg[k]
        if cur and abs(v - cur) / abs(cur) > MAX_STEP + 1e-9:
            return False, f"{k} moves more than 20%"
    return True, ""


def _walk_forward(rows, key):
    """Rejected-by-key outcomes split 70/30 by time; loosening only passes if BOTH halves
    show more missed runners than rugs avoided."""
    rows = sorted(rows, key=lambda r: r["at"])
    if len(rows) < 6:
        return False
    cut = int(len(rows) * 0.7)
    def good(part):
        miss = sum(1 for r in part if r["best"] >= 2.0)
        rug = sum(1 for r in part if r["best"] <= 0.3)
        return miss > rug and miss >= 1
    return good(rows[:cut]) and good(rows[cut:])


def propose(cfg, trades, shadow_rows, outcomes):
    """Returns {"changes": {...}, "why": [...]} or None."""
    if len(trades) < cfg["strategist_min_trades"]:
        return None
    s = stats.summary(trades)
    changes, why = {}, []
    if s["win_rate"] < 35 or s["profit_factor"] < 1.0:
        changes["min_confidence"] = step(cfg, "min_confidence", True, 0.10)
        why.append(f"win rate {s['win_rate']}% / profit factor {s['profit_factor']}: be pickier")
    reasons = s.get("by_reason", {})
    nm = reasons.get("no momentum", [0, 0])
    if nm[0] >= max(5, s["trades"] * 0.3) and nm[1] < 0 and len(changes) < 3:
        changes["min_trend_score"] = step(cfg, "min_trend_score", True, 0.10)
        why.append(f"{nm[0]} trades ended with no momentum: ask for a stronger trend")
    best = {}
    for o in outcomes:
        best[o["mint"]] = max(best.get(o["mint"], 0), o["mult"])
    by_key = {}
    for r in shadow_rows:
        k = (r.get("features") or {}).get("key")
        if r.get("decision") == "rejected" and k in REASON_KEY and r["mint"] in best:
            by_key.setdefault(k, []).append({"at": r["at"], "best": best[r["mint"]]})
    for k, rows in sorted(by_key.items(), key=lambda kv: -len(kv[1])):
        if len(changes) >= 3:
            break
        key = REASON_KEY[k]
        if key in changes or not _walk_forward(rows, k):
            continue
        changes[key] = step(cfg, key, False, 0.10)
        why.append(f"the '{k}' filter missed more runners than rugs it saved (checked on both halves)")
    if not changes:
        return None
    ok, _ = validate(changes, cfg)
    return {"changes": changes, "why": why, "made_at": time.time()} if ok else None


class Tuner:
    """Shadow tuner: writes suggestions only."""
    KEYS = ("min_confidence", "min_trend_score", "chase_guard_pct")

    def __init__(self, base_cfg, store):
        self.base = {k: base_cfg[k] for k in self.KEYS}
        self.store = store
        self.state = store.load("tuner_state.json", {"day": "", "values": dict(self.base)})

    def run(self, cfg, trades, day):
        if self.state["day"] == day or len(trades) < cfg["learn_min_trades"]:
            return None
        recent = trades[-20:]
        s = stats.summary(recent)
        stricter = s["win_rate"] < 40
        looser = s["win_rate"] > 60 and s["expectancy"] > 0
        out = {}
        for k in self.KEYS:
            cur = self.state["values"].get(k, self.base[k])
            if not (stricter or looser):
                continue
            sign, is_int = TUNABLE[k]
            d = sign if stricter else -sign
            new = cur * (1 + d * cfg["tuner_max_step"])
            new = max(self.base[k] * 0.5, min(self.base[k] * 1.5, new))
            out[k] = int(round(new)) if is_int else round(new, 4)
        self.state = {"day": day, "values": {**self.state["values"], **out}}
        self.store.save("tuner_state.json", self.state)
        self.store.append_jsonl("tuner.jsonl", {"day": day, "mode": "shadow", "would_set": out,
                                                "win_rate_last20": s.get("win_rate")})
        return out
