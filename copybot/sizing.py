"""Position sizing, the Precision A+ gate and the moonshot sleeve (v14).

size = base x confidence factor x market-mood factor x high-conviction boost,
then capped (normal cap, high-conviction cap, free cash, 1% of pool liquidity).
"""
from .signals import STRONG_TYPES


def confidence_factor(conf, min_conf):
    return max(0.5, min(1.5, conf / max(min_conf, 1)))


def conviction_points(ctx):
    """ctx keys: elite, strong_sources, ai_conviction, trend_score, narrative_hot, holders_ok, mood."""
    pts = 0
    pts += 1 if ctx.get("elite") else 0
    pts += 1 if (ctx.get("strong_sources") or 0) >= 2 else 0
    pts += 1 if (ctx.get("ai_conviction") or 0) >= 80 else 0
    pts += 1 if (ctx.get("trend_score") or 0) >= 70 else 0
    pts += 1 if ctx.get("narrative_hot") else 0
    pts += 1 if ctx.get("holders_ok") else 0
    pts += 1 if ctx.get("mood") == "hot" else 0
    return pts


def boost(points, table, mood):
    if mood == "cold":
        return 1.0
    best = 1.0
    for k, v in table.items():
        if points >= int(k):
            best = max(best, float(v))
    return best


def size_position(cfg, conf, min_conf, mood, ctx, free_sol, liquidity_usd, sol_usd, hc_open):
    """Returns (size_sol, info). size 0 means do not buy."""
    pts = conviction_points(ctx)
    b = boost(pts, cfg["high_conviction_boost"], mood)
    hc = b > 1.0 and hc_open < cfg["high_conviction_max_open"]
    if not hc:
        b = 1.0
    size = cfg["base_size_sol"] * confidence_factor(conf, min_conf) * cfg["mood_factor"].get(mood, 1.0) * b
    cap = cfg["high_conviction_max_sol"] if hc else cfg["max_size_sol"]
    size = min(size, cap, max(free_sol, 0))
    if liquidity_usd and sol_usd:
        size = min(size, liquidity_usd * cfg["capacity_pool_pct"] / 100 / sol_usd)
    size = round(size, 4)
    return (size if size >= 0.005 else 0.0), {"points": pts, "boost": b, "high_conviction": hc}


def precision_aplus(cfg, strong_sources, ai_conviction, trend_score, ai_enabled):
    """A+ setup: 2+ strong sources (ELITE counts as 2), AI conviction and trend over the bar.
    With no AI key the AI part is skipped (documented in docs/PAPER_TRADING.md)."""
    if strong_sources < 2:
        return False, "fewer than 2 strong sources"
    if ai_enabled and (ai_conviction or 0) < cfg["precision_ai_min"]:
        return False, f"AI conviction under {cfg['precision_ai_min']}"
    if (trend_score or 0) < cfg["precision_trend_min"]:
        return False, f"trend under {cfg['precision_trend_min']}"
    return True, ""


def moonshot_ok(cfg, sigs, pair, now, open_moonshots, budget_sol, insiders):
    """Proven-insider or ELITE leader signal on an ultra-early token."""
    if not cfg["moonshot_enabled"] or open_moonshots >= cfg["moonshot_max_open"]:
        return False
    if (open_moonshots + 1) * cfg["moonshot_size_sol"] > budget_sol * cfg["moonshot_max_budget_pct"] / 100:
        return False
    proven = any(s["type"] in ("leader_buy", "hub_child_buy") and
                 (s.get("elite") or s.get("wallet") in insiders) for s in sigs)
    if not proven or not pair:
        return False
    age = pair.get("age_min")
    return bool(pair.get("bonding_curve") or (age is not None and age < cfg["moonshot_max_age_min"])
                or (pair.get("mcap_usd") or 0) < cfg["moonshot_max_mcap_usd"])


__all__ = ["STRONG_TYPES", "size_position", "precision_aplus", "moonshot_ok", "conviction_points"]
