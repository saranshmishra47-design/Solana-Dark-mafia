"""Research gate: every hard filter must pass before a paper buy.

evaluate() returns a Verdict with ok, the first failing reason, and a feature
snapshot that also goes into the shadow book (so rejected tokens can be
checked later for "missed opportunities", Audit item 6).
"""
from dataclasses import dataclass, field

from . import safety


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    features: dict = field(default_factory=dict)
    buy_tokens_raw: int = 0
    hard: bool = False  # True when the token itself is unsafe (no point re-checking soon)


def trend_score(pair, flow=None, extra_leaders=0):
    """0-100 score of how healthy the buying looks right now."""
    s = 0
    b1, s1 = pair["buys_h1"], pair["sells_h1"]
    if s1 and b1 / s1 >= 1.2 or (b1 and not s1):
        s += 20
    if pair["buys_m5"] >= pair["sells_m5"] and pair["buys_m5"] > 0:
        s += 10
    liq = pair["liquidity_usd"] or 1
    if pair["vol_h1"] >= 0.5 * liq:
        s += 15
    if pair["chg_m5"] > 0:
        s += 10
    if 0 < pair["chg_h1"] < 200:
        s += 15
    if pair["vol_m5"] * 12 > pair["vol_h1"] > 0:
        s += 15                                   # last 5 min busier than the hour's average
    if liq >= 2 * 15000:
        s += 15
    if flow and flow.get("buyers_h1") and flow.get("sellers_h1") is not None:
        tot = flow["buyers_h1"] + flow["sellers_h1"]
        if tot and flow["buyers_h1"] / tot >= 0.55:
            s += 10
    age = pair.get("age_min") or 0
    if 60 <= age <= 360:
        s += 5
    s += 10 * extra_leaders
    return min(s, 100)


def market_filters(pair, cfg, ref_price_usd=None):
    """Cheap checks on DexScreener data only. Returns (ok, reason, key)."""
    if cfg["reject_bonding_curve"] and pair.get("bonding_curve"):
        return False, "still on the launch bonding curve", "bonding_curve"
    if pair["liquidity_usd"] < cfg["min_liquidity_usd"]:
        return False, f"liquidity ${pair['liquidity_usd']:,.0f} too low", "liquidity"
    age = pair.get("age_min")
    if age is None or age < cfg["min_pool_age_min"]:
        return False, "pool too new", "pool_age"
    if not (cfg["min_mcap_usd"] <= pair["mcap_usd"] <= cfg["max_mcap_usd"]):
        return False, f"market cap ${pair['mcap_usd']:,.0f} out of range", "mcap"
    if pair["chg_h1"] > cfg["max_pump_1h_pct"] or pair["chg_m5"] > cfg["max_pump_5m_pct"]:
        return False, "already pumped too much", "pumped"
    if cfg["require_socials"] and not pair["has_socials"]:
        return False, "no website or socials", "no_socials"
    if ref_price_usd and pair["price_usd"] > ref_price_usd * (1 + cfg["chase_guard_pct"] / 100):
        return False, "price ran too far above the leader's entry (chase guard)", "chase_guard"
    return True, "", ""


def copycat(pair, others):
    """Another token with the same symbol that is older and bigger, or that uses the same links."""
    sym = (pair.get("symbol") or "").upper()
    links = set(pair.get("links") or [])
    for o in others:
        if not o or o.get("mint") == pair.get("mint"):
            continue
        same_sym = (o.get("symbol") or "").upper() == sym
        older = (o.get("age_min") or 0) > (pair.get("age_min") or 0)
        bigger = (o.get("mcap_usd") or 0) > (pair.get("mcap_usd") or 0)
        if same_sym and older and bigger:
            return True, f"copycat of an older ${sym}"
        if links and links & set(o.get("links") or []) and older:
            return True, "copies another token's website or socials"
    return False, ""


def fake_volume(pair, flow, cfg):
    if not flow or pair["vol_h1"] < cfg["fake_volume_min_vol_h1"]:
        return False, {}
    traders = (flow.get("buyers_h1") or 0) + (flow.get("sellers_h1") or 0)
    trades = (flow.get("buys_h1") or 0) + (flow.get("sells_h1") or 0)
    d = {"traders_h1": traders}
    bad = (traders < cfg["min_traders_h1"] or pair["vol_h1"] / max(traders, 1) > cfg["max_usd_per_trader"]
           or trades / max(traders, 1) > cfg["max_trades_per_trader"])
    return bad, d


def evaluate(mint, pair, clients, cfg, size_sol, flow=None, ref_price_usd=None, extra_leaders=0,
             lane="research"):
    """lane: "research" (all checks), "fast" (skips flow and holder-count checks),
    "moonshot" (safety checks only). Any error during a check is a reject."""
    try:
        return _evaluate(mint, pair, clients, cfg, size_sol, flow, ref_price_usd, extra_leaders, lane)
    except Exception as e:     # an incomplete check never lets a token through
        return Verdict(False, f"check could not finish ({type(e).__name__})", {"mint": mint, "key": "error"})


def _no(why, f, key, hard=False):
    f["key"] = key
    return Verdict(False, why, f, hard=hard)


def _evaluate(mint, pair, clients, cfg, size_sol, flow, ref_price_usd, extra_leaders, lane):
    f = {"mint": mint, "lane": lane}
    if not pair:
        return _no("no DEX pair", f, "no_pair")
    f.update({k: pair.get(k) for k in ("symbol", "liquidity_usd", "mcap_usd", "age_min", "chg_m5", "chg_h1",
                                        "vol_h1", "buys_h1", "sells_h1", "price_usd", "bonding_curve")})
    if lane != "moonshot":
        ok, why, key = market_filters(pair, cfg, ref_price_usd)
        if not ok:
            return _no(why, f, key)
        ts = trend_score(pair, flow, extra_leaders)
        f["trend_score"] = ts
        if ts < cfg["min_trend_score"]:
            return _no(f"trend score {ts} < {cfg['min_trend_score']}", f, "trend")
        if lane == "research":
            bad, d = fake_volume(pair, flow, cfg)
            f.update(d)
            if bad:
                return _no("fake volume (too few real traders)", f, "fake_volume")
        if cfg["copycat_check"] and pair.get("symbol"):
            cc, why = copycat(pair, clients.dex.search(pair["symbol"]))
            if cc:
                return _no(why, f, "copycat", hard=True)
    else:
        f["trend_score"] = trend_score(pair, flow, extra_leaders)

    mi = clients.rpc.mint_info(mint)
    for key, check in (("authority", safety.authorities(mi)),
                       ("token2022", safety.token2022(mi, cfg["max_transfer_fee_bps"]))):
        ok, why, d = check
        f.update(d)
        if not ok:
            return _no(why, f, key, hard=True)

    ok, why, d = safety.holders(clients.rpc.largest_holders(mint), mi["supply"], pair["pair_address"],
                                cfg["max_top10_pct"], cfg["max_single_holder_pct"])
    f.update(d)
    if not ok:
        return _no(why, f, "holders")
    if lane == "research":
        cnt = clients.gecko.token_info(mint).get("holders")
        f["holder_count"] = cnt
        if cnt is None:
            return _no("holder count unknown", f, "holder_count")
        if cnt < cfg["min_holders"]:
            return _no(f"only {cnt} holders", f, "holder_count")

    ok, why, d = safety.rugcheck(clients.rugcheck.summary(mint), cfg["max_rugcheck_score"],
                                 cfg["max_rugcheck_warnings"])
    f.update(d)
    if not ok:
        return _no(why, f, "rugcheck")

    raw = 0
    if cfg["honeypot_check"]:
        ok, why, d = safety.sell_route(clients.jupiter, mint, size_sol,
                                       cfg["max_sell_price_impact_pct"], cfg["max_roundtrip_loss_pct"])
        f.update(d)
        if not ok:
            return _no(why, f, "sell_route", hard="HONEYPOT" in why)
        raw = d.get("buy_tokens_raw", 0)
    if mi.get("decimals") is None:
        return _no("token decimals unknown", f, "decimals")
    f["decimals"] = mi["decimals"]
    f["key"] = "ok"
    return Verdict(True, "", f, raw)
