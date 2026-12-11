"""MOI: Missed Opportunity Intelligence (v15).

Every token the bot researched (bought or rejected) is an "episode" in data/moi.sqlite.
Its price is checked at 1, 5, 15, 60, 360 and 1440 minutes. From that the MOI finds:
* false negatives: rejected tokens that later pumped (moi_pump_pct, default +100%),
* false positives: tokens we bought that went down,
* per reject reason: missed runners vs rugs avoided, plus a simple counterfactual
  ("if we had bought at 0.1 SOL with the normal stop-loss and first take-profit"),
* proposals to loosen a filter, only if a 70/30 walk-forward split agrees on both parts.
Proposals wait for /moiapprove on Telegram. Nothing changes on its own.
"""
import html
import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
  id INTEGER PRIMARY KEY, at REAL, mint TEXT, symbol TEXT, decision TEXT, key TEXT, reason TEXT,
  lane TEXT, confidence REAL, price REAL, features TEXT);
CREATE TABLE IF NOT EXISTS checks (
  episode INTEGER, after_min INTEGER, mult REAL, PRIMARY KEY (episode, after_min));
"""


class Moi:
    def __init__(self, path, checks_min):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)
        self.checks = list(checks_min)

    def record(self, now, mint, decision, verdict_features, confidence):
        f = verdict_features or {}
        price = f.get("price_usd") or 0
        self.db.execute("INSERT INTO episodes (at,mint,symbol,decision,key,reason,lane,confidence,price,features)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (now, mint, f.get("symbol", ""), decision, f.get("key", ""), f.get("reason", ""),
                         f.get("lane", ""), confidence, price, json.dumps(f, default=str)[:4000]))
        self.db.commit()

    def due(self, now):
        out = {}
        for c in self.checks:
            rows = self.db.execute(
                "SELECT e.id, e.mint FROM episodes e WHERE e.price > 0 AND ? - e.at >= ? AND NOT EXISTS "
                "(SELECT 1 FROM checks k WHERE k.episode = e.id AND k.after_min = ?) AND ? - e.at < ?",
                (now, c * 60, c, now, c * 60 + 6 * 3600)).fetchall()
            for eid, mint in rows:
                out.setdefault(mint, []).append((eid, c))
        return out

    def update(self, now, due, prices):
        for mint, items in due.items():
            p = prices.get(mint)
            for eid, c in items:
                base = self.db.execute("SELECT price FROM episodes WHERE id=?", (eid,)).fetchone()[0]
                mult = (p / base) if (p and base) else 0.0
                self.db.execute("INSERT OR REPLACE INTO checks VALUES (?,?,?)", (eid, c, round(mult, 4)))
        self.db.commit()

    def episodes(self):
        rows = self.db.execute("SELECT id, at, mint, symbol, decision, key, reason FROM episodes").fetchall()
        paths = {}
        for eid, c, m in self.db.execute("SELECT episode, after_min, mult FROM checks ORDER BY after_min"):
            paths.setdefault(eid, []).append((c, m))
        return [{"id": r[0], "at": r[1], "mint": r[2], "symbol": r[3], "decision": r[4], "key": r[5],
                 "reason": r[6], "path": paths.get(r[0], [])} for r in rows]

    @staticmethod
    def counterfactual(path, stop=0.70, tp=2.0):
        """Walk the checked prices in time order: stop-loss first hit loses, take-profit first hit wins."""
        for _, m in path:
            if m <= stop:
                return stop - 1
            if m >= tp:
                return tp - 1
        return (path[-1][1] - 1) if path else 0.0

    def analyse(self, pump_pct=100, missed_pct=30):
        eps = [e for e in self.episodes() if e["path"]]
        pump = 1 + pump_pct / 100
        by_key = {}
        fn, fp = [], []
        for e in eps:
            best = max(m for _, m in e["path"])
            last = e["path"][-1][1]
            if e["decision"] == "rejected":
                r = by_key.setdefault(e["key"] or "?", {"n": 0, "missed": 0, "saved": 0, "cf_sum": 0.0, "rows": []})
                r["n"] += 1
                r["missed"] += best >= pump
                r["saved"] += last <= 0.3 or best <= 0.5
                r["cf_sum"] += self.counterfactual(e["path"])
                r["rows"].append({"at": e["at"], "best": best})
                if best >= pump:
                    fn.append(e)
            elif e["decision"] == "bought" and last < 1 - missed_pct / 100:
                fp.append(e)
        return {"episodes": len(eps), "by_key": by_key, "false_negatives": len(fn), "false_positives": len(fp)}

    def proposals(self, cfg, min_episodes):
        from ..strategist import REASON_KEY, _walk_forward, step
        a = self.analyse(cfg["moi_pump_pct"], cfg["moi_missed_pct"])
        if a["episodes"] < min_episodes:
            return None
        changes, why = {}, []
        for k, r in sorted(a["by_key"].items(), key=lambda kv: -kv[1]["cf_sum"]):
            if len(changes) >= 3:
                break
            if k not in REASON_KEY or r["cf_sum"] <= 0 or not _walk_forward(r["rows"], k):
                continue
            key = REASON_KEY[k]
            changes[key] = step(cfg, key, False, 0.10)
            why.append(f"'{k}' filter: {r['missed']} missed runners vs {r['saved']} rugs avoided, "
                       f"counterfactual {r['cf_sum']:+.2f}x total")
        return {"changes": changes, "why": why, "made_at": time.time(), "by": "moi"} if changes else None

    def html_report(self, cfg):
        a = self.analyse(cfg["moi_pump_pct"], cfg["moi_missed_pct"])
        rows = "".join(
            f"<tr><td>{html.escape(k)}</td><td>{r['n']}</td><td>{r['missed']}</td><td>{r['saved']}</td>"
            f"<td>{r['cf_sum']:+.2f}</td></tr>" for k, r in sorted(a["by_key"].items()))
        return ("<!doctype html><meta charset=utf-8><title>MOI report</title>"
                "<style>body{font-family:sans-serif;margin:2em}td,th{padding:4px 10px;border-bottom:1px solid #ccc}</style>"
                f"<h1>Missed Opportunity report (PAPER)</h1><p>Episodes checked: {a['episodes']}. "
                f"Missed runners: {a['false_negatives']}. Bought and lost: {a['false_positives']}.</p>"
                "<table><tr><th>Reject reason</th><th>Tokens</th><th>Later pumped</th><th>Rugs avoided</th>"
                f"<th>If bought (sum)</th></tr>{rows}</table>")
