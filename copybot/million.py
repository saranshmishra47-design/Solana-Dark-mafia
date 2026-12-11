"""Million meter and strategy capacity (v1-million). Estimates only, from paper results."""
import math
import statistics


def capacity(trades, positions_liq, cfg, sol_usd, days):
    """How much money the strategy could use before it moves prices too much:
    capacity_pool_pct of the median entry pool liquidity, per trade, times trades per day."""
    liqs = [x for x in positions_liq if x] or [cfg["min_liquidity_usd"]]
    per_trade_usd = statistics.median(liqs) * cfg["capacity_pool_pct"] / 100
    per_day = len(trades) / max(days, 1)
    return {"per_trade_usd": round(per_trade_usd), "trades_per_day": round(per_day, 2),
            "per_trade_sol": round(per_trade_usd / sol_usd, 3) if sol_usd else None}


def meter(trades, cfg, sol_usd, days):
    pnl = sum(float(r["pnl_sol"]) for r in trades)
    start = cfg["budget_sol"]
    now_usd = (start + pnl) * sol_usd if sol_usd else 0
    goal = cfg["million_goal_usd"]
    out = {"paper_value_usd": round(now_usd, 2), "goal_usd": goal,
           "progress_pct": round(now_usd / goal * 100, 6) if goal else 0}
    if days >= 3 and pnl > 0 and start > 0:
        daily = (1 + pnl / start) ** (1 / days) - 1
        if daily > 0 and now_usd > 0:
            out["daily_growth_pct"] = round(daily * 100, 3)
            out["days_to_goal_if_it_holds"] = math.ceil(math.log(goal / now_usd) / math.log(1 + daily))
    return out


def fmt(m, cap):
    lines = [f"💰 Million meter (PAPER): ${m['paper_value_usd']:,.2f} / ${m['goal_usd']:,} "
             f"({m['progress_pct']:.4f}%)"]
    if "days_to_goal_if_it_holds" in m:
        lines.append(f"Roz ki growth {m['daily_growth_pct']}%. Agar aisi hi rahe to ~{m['days_to_goal_if_it_holds']} din "
                     "(sirf andaza, paper result pe).")
    else:
        lines.append("Andaze ke liye 3+ din ka munafa chahiye.")
    lines.append(f"Capacity: ek trade mein ~${cap['per_trade_usd']:,} tak bina price hilaye, "
                 f"{cap['trades_per_day']} trade/din.")
    return "\n".join(lines)
