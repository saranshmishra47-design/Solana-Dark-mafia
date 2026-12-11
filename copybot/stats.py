"""Results from trades.csv, and the growth ladder (when paper results are good enough)."""


def summary(rows):
    pnls = [float(r["pnl_sol"]) for r in rows]
    if not pnls:
        return {"trades": 0}
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_win, gross_loss = sum(wins), -sum(losses)
    eq, peak, dd = 0.0, 0.0, 0.0
    for p in pnls:
        eq += p
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    by_reason = {}
    for r in rows:
        k = r.get("reason", "?")
        by_reason.setdefault(k, [0, 0.0])
        by_reason[k][0] += 1
        by_reason[k][1] += float(r["pnl_sol"])
    return {
        "trades": len(pnls),
        "win_rate": round(len(wins) / len(pnls) * 100, 1),
        "avg_win": round(gross_win / len(wins), 4) if wins else 0,
        "avg_loss": round(-gross_loss / len(losses), 4) if losses else 0,
        "expectancy": round(sum(pnls) / len(pnls), 4),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else float("inf"),
        "total_pnl": round(sum(pnls), 4),
        "max_drawdown": round(dd, 4),
        "best": round(max(pnls), 4),
        "worst": round(min(pnls), 4),
        "by_reason": {k: [v[0], round(v[1], 4)] for k, v in by_reason.items()},
    }


def ladder(rows, days_running, budget):
    s = summary(rows)
    if not s["trades"]:
        return "Paper test (abhi koi trade nahi)"
    ok = (s["trades"] >= 50 and days_running >= 14 and s["profit_factor"] >= 1.3
          and s["expectancy"] > 0 and s["max_drawdown"] <= 0.35 * budget)
    if ok:
        return "Paper proven: ab live ke baare mein soch sakte hain (par pehle review)"
    need = []
    if s["trades"] < 50: need.append(f"{50 - s['trades']} aur trades")
    if days_running < 14: need.append(f"{14 - days_running:.0f} aur din")
    if s["profit_factor"] < 1.3: need.append(f"profit factor {s['profit_factor']} (1.3 chahiye)")
    if s["expectancy"] <= 0: need.append("har trade ka average munafa positive hona chahiye")
    if s["max_drawdown"] > 0.35 * budget: need.append("girawat 35% se kam honi chahiye")
    return "Paper test. Baaki: " + ", ".join(need)


def fmt(s):
    if not s.get("trades"):
        return "Abhi tak koi trade band nahi hua."
    return (f"Trades: {s['trades']} | Jeet: {s['win_rate']}%\n"
            f"Kul munafa/nuksaan: {s['total_pnl']:+.4f} SOL | Har trade avg: {s['expectancy']:+.4f}\n"
            f"Profit factor: {s['profit_factor']} | Sabse badi girawat: {s['max_drawdown']:.4f} SOL\n"
            f"Best: {s['best']:+.4f} | Worst: {s['worst']:+.4f}")
