"""Open paper positions and the exit engine (v14: three exit profiles).

Profiles: "normal", "revival" (tighter, quicker) and "moonshot" (wide, patient).
A position is split at entry into a trading part and a moonbag. The ladder and the
trailing stop sell the trading part; the moonbag rides big runners on a wide trail.
Danger exits sell everything: stop-loss, liquidity pulled, heavy selling while red,
dead token, 2+ smart wallets selling, AI EXIT, max hold time. If the copied leader
or hub child sells, the bot mirrors the same fraction.
"""
from dataclasses import dataclass, field, asdict, fields


@dataclass
class Position:
    mint: str
    symbol: str
    opened_at: float
    entry_price_usd: float
    cost_sol: float
    tokens_raw: int
    decimals: int
    entry_liquidity_usd: float
    sources: list                   # [[type, source_id], ...]
    profile: str = "normal"
    lane: str = "research"          # research / fast / moonshot / rules
    moon_raw: int = 0
    trade_raw: int = 0
    peak_mult: float = 1.0
    ladder_done: int = 0
    proceeds_sol: float = 0.0
    dead_since: float = 0.0
    missing: int = 0                # price lookups in a row with no pair
    sell_fails: int = 0
    high_conviction: bool = False
    ai_conviction: int = 0
    strategy_version: int = 1
    notes: list = field(default_factory=list)

    @classmethod
    def new(cls, moon_fraction, **kw):
        p = cls(**kw)
        p.moon_raw = int(p.tokens_raw * moon_fraction)
        p.trade_raw = p.tokens_raw - p.moon_raw
        return p

    @property
    def left_raw(self):
        return self.moon_raw + self.trade_raw

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


def _tier(table, peak):
    val = None
    for thr, v in table:
        if peak >= thr:
            val = v
    return val


def profile_of(cfg, name):
    return cfg["profiles"].get(name) or cfg["profiles"]["normal"]


def exit_decision(pos, mkt, now, cfg):
    """mkt: price_usd, liquidity_usd, vol_m5, buys_m5, sells_m5 and optional
    leader_sold_fraction, smart_sellers, ai_exit. Returns [(part, fraction, reason)];
    part is "all", "trade" or "moon"."""
    pr = profile_of(cfg, pos.profile)
    price = mkt.get("price_usd") or 0
    if price <= 0 or pos.entry_price_usd <= 0:
        return []
    m = price / pos.entry_price_usd
    pos.peak_mult = max(pos.peak_mult, m)
    peak = pos.peak_mult
    age_min = (now - pos.opened_at) / 60

    # ---- danger exits: sell everything
    if m <= 1 - pr["stop_loss_pct"] / 100:
        return [("all", 1.0, f"stop-loss ({(m - 1) * 100:.0f}%)")]
    liq = mkt.get("liquidity_usd") or 0
    if pos.entry_liquidity_usd and liq < pos.entry_liquidity_usd * (1 - cfg["liquidity_drop_exit_pct"] / 100):
        return [("all", 1.0, "liquidity pulled (rug warning)")]
    sells, buys = mkt.get("sells_m5", 0), mkt.get("buys_m5", 0)
    if m < 1 and sells >= cfg["sell_pressure_min_sells"] and sells >= cfg["sell_pressure_ratio"] * max(buys, 1):
        return [("all", 1.0, "heavy selling while red")]
    if (mkt.get("vol_m5") or 0) < cfg["dead_volume_5m_usd"]:
        pos.dead_since = pos.dead_since or now
        if now - pos.dead_since >= cfg["dead_minutes"] * 60:
            return [("all", 1.0, "dead token (no volume)")]
    else:
        pos.dead_since = 0.0
    if (mkt.get("smart_sellers") or 0) >= cfg["smart_sellers_exit"]:
        return [("all", 1.0, f"{mkt['smart_sellers']} smart wallets are selling")]
    if mkt.get("ai_exit"):
        return [("all", 1.0, "AI says exit: " + str(mkt["ai_exit"])[:80])]
    frac = mkt.get("leader_sold_fraction") or 0
    if frac > 0:
        if frac >= 0.9:
            return [("all", 1.0, "copied wallet sold everything")]
        return [("all", round(frac, 3), f"copied wallet sold {frac * 100:.0f}%, mirroring")]

    acts = []
    ladder = pr["tp_ladder"]
    if pos.ladder_done < len(ladder) and m >= ladder[pos.ladder_done][0] and pos.trade_raw > 0:
        mult, fr = ladder[pos.ladder_done]
        acts.append(("trade", fr, f"take profit at {mult:g}x"))
        pos.ladder_done += 1

    if not acts:
        if peak >= 1 + pr["breakeven_after_pct"] / 100 and m <= 1.0 and not pos.ladder_done:
            return [("all", 1.0, "back to entry after a gain (breakeven stop)")]
        if age_min >= pr["no_momentum_min"] and peak < 1 + pr["no_momentum_peak_pct"] / 100:
            return [("all", 1.0, "no momentum")]
        trail = _tier(pr["trail_tiers"], peak)
        if trail is not None and pos.trade_raw > 0 and m <= peak * (1 - trail / 100):
            acts.append(("trade", 1.0, f"trailing stop ({trail}% from peak {peak:.1f}x)"))
        if age_min >= cfg["max_hold_hours"] * 60 and trail is None:
            return [("all", 1.0, "max hold time")]

    if pos.ladder_done and pos.moon_raw > 0:
        mtrail = _tier(pr["moonbag_trail"], peak)
        if mtrail is not None and m <= peak * (1 - mtrail / 100):
            acts.append(("moon", 1.0, f"moonbag trail ({mtrail}% from peak {peak:.1f}x)"))
    return acts
