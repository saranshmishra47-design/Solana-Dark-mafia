"""Wallet intelligence: leaders, ELITE tier, early insiders, funding trails (hubs and their
child wallets) and dev-bundle detection. Everything here only READS the chain.

Rules (v14 report):
* Discovery: wallets buying big in today's runners (+100% in 24h) are kept as leaders only with
  10+ closed trades, win rate 50-90%, PnL 5+ SOL, ROI 30%+, median hold 5+ min, at least one 5x,
  at most 100 swaps a day and 8 swaps per token (bots are rejected). At most 12 auto leaders.
* Leader watcher: copy buys under 60 s old, 0.3+ SOL and at least 0.4x the leader's median buy.
  Mirror leader sells by fraction. A leader who dumps within 90 s twice is dropped (never ELITE ones).
* Early insiders: for tokens up 300%+ in 24h, replay the pool from its first transaction and note
  wallets that bought 30 s - 30 min after launch. Early in 2+ runners -> full history check.
* Funding trail: a fresh wallet making a $3k+ buy is traced to the wallet that first sent it SOL
  (the "mother"). A mother with 3+ calls and 50%+ hits becomes a HUB. When a hub sends 1+ SOL to a
  brand-new wallet, that child is watched for 48h and its buys are copied. Exchange wallets are ignored.
  One unproven funder feeding 3+ fresh buyers of the same token = dev bundle: block the token 6h.
* ELITE: leader with 300+ SOL PnL over 15+ closed trades and 3+ five-x winners, or early in 3+
  runners; hub with 4+ calls and 60%+ hits.
"""
import logging
import statistics

from .sources import sol_transfers, swap_deltas, token_buys_in_tx, token_sells_in_tx, tx_signer

log = logging.getLogger("copybot")


# ---------------------------------------------------------------- scoring a wallet
def score_wallet(c, wallet, max_txs=100):
    """Record of a wallet from its last swaps."""
    per, times = {}, []
    swaps = 0
    for s in c.rpc.signatures(wallet, max_txs):
        if s.get("err"):
            continue
        bt = s.get("blockTime") or 0
        d = swap_deltas(c.rpc.transaction(s["signature"]), wallet)
        if not d or not d["tokens"]:
            continue
        swaps += 1
        if bt:
            times.append(bt)
        for mint, amt in d["tokens"].items():
            r = per.setdefault(mint, {"in": 0.0, "out": 0.0, "bought": 0.0, "sold": 0.0, "swaps": 0,
                                      "first_buy": 0, "last_sell": 0, "sizes": []})
            r["swaps"] += 1
            if amt > 0 and d["sol"] < 0:
                r["in"] += -d["sol"]
                r["bought"] += amt
                r["sizes"].append(-d["sol"])
                r["first_buy"] = min(r["first_buy"] or bt, bt) if bt else r["first_buy"]
            elif amt < 0 and d["sol"] > 0:
                r["out"] += d["sol"]
                r["sold"] += -amt
                r["last_sell"] = max(r["last_sell"], bt)
    closed = [r for r in per.values() if r["bought"] and r["sold"] >= 0.9 * r["bought"] and r["in"] > 0]
    wins = sum(r["out"] > r["in"] for r in closed)
    pnl = sum(r["out"] - r["in"] for r in closed)
    cost = sum(r["in"] for r in closed) or 1
    holds = [(r["last_sell"] - r["first_buy"]) / 60 for r in closed if r["first_buy"] and r["last_sell"]]
    sizes = [x for r in per.values() for x in r["sizes"]]
    span_days = max((max(times) - min(times)) if len(times) > 1 else 0, 3600) / 86400
    return {"closed": len(closed), "wins": wins, "win_rate": round(wins / len(closed), 3) if closed else 0.0,
            "pnl_sol": round(pnl, 2), "roi": round(pnl / cost, 3),
            "five_x": sum(r["out"] >= 5 * r["in"] for r in closed),
            "median_hold_min": round(statistics.median(holds), 1) if holds else 0.0,
            "swaps_per_day": round(swaps / span_days, 1),
            "max_swaps_token": max((r["swaps"] for r in per.values()), default=0),
            "median_buy_sol": round(statistics.median(sizes), 4) if sizes else 0.0}


def good_leader(r, cfg):
    lo, hi = cfg["discovery_win_rate"]
    return (r["closed"] >= cfg["discovery_min_closed"] and lo <= r["win_rate"] <= hi
            and r["pnl_sol"] >= cfg["discovery_min_pnl_sol"] and r["roi"] >= cfg["discovery_min_roi"]
            and r["median_hold_min"] >= cfg["discovery_min_median_hold_min"] and r["five_x"] >= 1
            and r["swaps_per_day"] <= cfg["discovery_max_swaps_day"]
            and r["max_swaps_token"] <= cfg["discovery_max_swaps_token"])


def bot_like(r, cfg):
    return r["swaps_per_day"] > cfg["discovery_max_swaps_day"] or r["max_swaps_token"] > cfg["discovery_max_swaps_token"]


def is_elite_leader(info, cfg):
    if info.get("elite_manual"):
        return True
    rec = (info.get("pnl_sol", 0) >= cfg["elite_leader_pnl_sol"] and info.get("closed", 0) >= cfg["elite_leader_min_closed"]
           and info.get("five_x", 0) >= cfg["elite_leader_five_x"])
    return bool(rec or len(info.get("runners") or []) >= cfg["elite_insider_runners"])


def is_elite_hub(stats, cfg):
    return stats["resolved"] >= cfg["elite_hub_calls"] and stats["hit_rate"] >= cfg["elite_hub_hit_rate"]


def is_hub(stats, cfg):
    return stats["resolved"] >= cfg["hub_min_calls"] and stats["hit_rate"] >= cfg["hub_min_hit_rate"]


# ---------------------------------------------------------------- watching wallets
class WalletWatcher:
    """Polls a set of wallets for new swaps. Used for leaders (leader_buy) and hub children
    (hub_child_buy). Records sells for mirroring, fast dumps and the smart-sellers exit."""

    def __init__(self, clients, cfg, wallets, stype, scoreboard):
        self.c, self.cfg = clients, cfg
        self.wallets = wallets              # dict wallet -> info (shared, persisted by the bot)
        self.stype = stype
        self.score = scoreboard
        self.last_sig = {}
        self.pending_sells = {}             # (wallet, mint) -> [fraction, ...] not yet mirrored
        self.smart_sells = {}               # mint -> [(time, wallet)]
        self.bought_at = {}                 # (wallet, mint) -> time of their buy
        self.ok_at = 0                      # last time a poll worked (watchdog)

    def source_of(self, wallet, info):
        return info.get("hub", wallet) if self.stype == "hub_child_buy" else wallet

    def elite(self, wallet, info):
        return bool(info.get("elite"))

    def active(self, now):
        for w, info in list(self.wallets.items()):
            if info.get("dropped") or info.get("muted"):
                continue
            if info.get("until") and now > info["until"]:
                continue
            yield w, info

    def run(self, book, now, on_drop=None):
        n = 0
        for wallet, info in self.active(now):
            sigs = self.c.rpc.signatures(wallet, 10)
            self.ok_at = now
            if not sigs:
                continue
            prev = self.last_sig.get(wallet)
            self.last_sig[wallet] = sigs[0].get("signature")
            if prev is None and not info.get("new_child"):
                continue                      # first look: remember where we are
            info.pop("new_child", None)
            for s in sigs:
                if s.get("signature") == prev:
                    break
                if s.get("err"):
                    continue
                bt = s.get("blockTime") or now
                tx = self.c.rpc.transaction(s["signature"])
                for sell in token_sells_in_tx(tx, wallet):
                    self._sell(wallet, info, sell, bt, now, on_drop)
                if now - bt > self.cfg["leader_max_buy_age_s"]:
                    continue
                for b in token_buys_in_tx(tx, wallet):
                    if self._buy(book, wallet, info, b, bt, now):
                        n += 1
        return n

    def _buy(self, book, wallet, info, b, bt, now):
        sizes = info.setdefault("buy_sizes", [])
        med = statistics.median(sizes) if len(sizes) >= 3 else 0
        sizes.append(b["sol_spent"])
        del sizes[:-30]
        self.bought_at[(wallet, b["mint"])] = bt
        if b["sol_spent"] < self.cfg["leader_min_buy_sol"]:
            return False
        if med and b["sol_spent"] < self.cfg["leader_min_size_vs_median"] * med:
            log.info("%s %s small buy %.2f SOL (< 0.4x median %.2f): not copied", self.stype, wallet[:6], b["sol_spent"], med)
            return False
        src = self.source_of(wallet, info)
        if book.add(b["mint"], self.stype, src, now, sol=b["sol_spent"], wallet=wallet, elite=self.elite(wallet, info)):
            log.info("%s %s bought %.2f SOL of %s", self.stype, wallet[:6], b["sol_spent"], b["mint"][:6])
            return True
        return False

    def _sell(self, wallet, info, sell, bt, now, on_drop):
        mint = sell["mint"]
        self.pending_sells.setdefault((wallet, mint), []).append(sell["fraction"])
        self.smart_sells.setdefault(mint, []).append((bt, wallet))
        self.smart_sells[mint] = self.smart_sells[mint][-20:]
        t0 = self.bought_at.get((wallet, mint))
        if t0 and bt - t0 <= self.cfg["fast_dump_s"]:
            src = self.source_of(wallet, info)
            dumps = self.score.fast_dump(self.stype, src)
            info["fast_dumps"] = info.get("fast_dumps", 0) + 1
            log.info("%s %s dumped %s within %ds (%d for this source)", self.stype, wallet[:6], mint[:6], bt - t0, dumps)
            if dumps >= self.cfg["fast_dumps_to_drop"] and not self.elite(wallet, info):
                info["dropped"] = "dumped fast twice"
                if on_drop:
                    on_drop(wallet, info)

    def take_sells(self, wallet, mint):
        return self.pending_sells.pop((wallet, mint), [])

    def smart_sellers(self, mint, now, window_s):
        return {w for t, w in self.smart_sells.get(mint, []) if now - t <= window_s}

    def prune(self, now):
        for k in [k for k, v in self.bought_at.items() if now - v > 2 * 86400]:
            self.bought_at.pop(k, None)
        for m in [m for m, v in self.smart_sells.items() if not v or now - v[-1][0] > 86400]:
            self.smart_sells.pop(m, None)


# ---------------------------------------------------------------- discovery
class Discovery:
    """Every 45 min: wallets that made big buys in today's big runners, kept only if their own record is good."""

    def __init__(self, clients, cfg, trend, leaders):
        self.c, self.cfg, self.trend, self.leaders = clients, cfg, trend, leaders
        self.checked = set()

    def auto_count(self):
        return sum(1 for v in self.leaders.values() if v.get("auto") and not v.get("dropped"))

    def consider(self, wallet, now, extra=None):
        if wallet in self.leaders or wallet in self.checked:
            return False
        self.checked.add(wallet)
        r = score_wallet(self.c, wallet)
        good = good_leader(r, self.cfg)
        log.info("discovery %s: %s -> %s", wallet[:6], r, "LEADER" if good else "skip")
        if good and self.auto_count() < self.cfg["max_auto_leaders"]:
            info = {"auto": True, "added": now, **r, **(extra or {})}
            info["elite"] = is_elite_leader(info, self.cfg)
            self.leaders[wallet] = info
            return True
        return False

    def run(self, book, now, per_run=4):
        added = 0
        runners = [p for p in self.trend.latest if p.get("chg_h24", 0) >= 100 and p.get("pool")]
        cands = []
        for p in runners[:3]:
            for t in self.c.gecko.big_buys(p["pool"], 1000):
                w = t["wallet"]
                if w and w not in self.leaders and w not in self.checked and w not in cands:
                    cands.append(w)
        for w in cands[:per_run]:
            added += self.consider(w, now)
        return added


# ---------------------------------------------------------------- early insiders
class InsiderTracker:
    def __init__(self, clients, cfg, trend, intel, discovery):
        self.c, self.cfg, self.trend, self.intel, self.discovery = clients, cfg, trend, intel, discovery

    def run(self, now, max_fetch=40):
        pools = self.intel.setdefault("pools_checked", [])
        insiders = self.intel.setdefault("insiders", {})
        runners = [p for p in self.trend.latest
                   if p.get("chg_h24", 0) >= self.cfg["insider_min_runner_pct"] and p.get("pool") and p["pool"] not in pools]
        if not runners:
            return 0
        p = runners[0]
        pools.append(p["pool"])
        del pools[:-300]
        sigs, total = self.c.rpc.oldest_signatures(p["pool"], max_pages=max(1, self.cfg["insider_max_pool_txs"] // 1000))
        if sigs is None:
            log.info("insiders: %s has over %d txs, skipped", p.get("name"), self.cfg["insider_max_pool_txs"])
            return 0
        times = [s.get("blockTime") for s in sigs if s.get("blockTime")]
        if not times:
            return 0
        launch = min(times)
        lo, hi = self.cfg["insider_window_s"]
        early = [s for s in sigs if s.get("blockTime") and lo <= s["blockTime"] - launch <= hi and not s.get("err")]
        found = 0
        for s in early[:max_fetch]:
            tx = self.c.rpc.transaction(s["signature"])
            w = tx_signer(tx)
            if not w:
                continue
            if any(b["mint"] == p["mint"] for b in token_buys_in_tx(tx, w)):
                rec = insiders.setdefault(w, {"runners": []})
                if p["mint"] not in rec["runners"]:
                    rec["runners"].append(p["mint"])
                    found += 1
        for w, rec in insiders.items():
            if len(rec["runners"]) >= 2 and not rec.get("checked"):
                rec["checked"] = now
                self._promote(w, rec, now)
        return found

    def _promote(self, w, rec, now):
        leaders = self.discovery.leaders
        if w in leaders:
            leaders[w]["runners"] = rec["runners"]
            leaders[w]["elite"] = is_elite_leader(leaders[w], self.cfg)
            return
        r = score_wallet(self.c, w)
        if bot_like(r, self.cfg) or r["pnl_sol"] <= 0:
            log.info("insider %s rejected after history check: %s", w[:6], r)
            return
        info = {"auto": True, "insider": True, "added": now, "runners": rec["runners"], **r}
        info["elite"] = is_elite_leader(info, self.cfg)
        leaders[w] = info
        log.info("insider %s added as leader (early in %d runners)%s", w[:6], len(rec["runners"]),
                 " ELITE" if info["elite"] else "")


# ---------------------------------------------------------------- funding trail / hubs
class FundingTracker:
    def __init__(self, clients, cfg, intel, scoreboard):
        self.c, self.cfg, self.intel, self.score = clients, cfg, intel, scoreboard
        self.funders = intel.setdefault("funders", {})
        self.hubs = intel.setdefault("hubs", {})
        self.children = intel.setdefault("children", {})
        self.exchange_cache = {}
        self.hub_last_sig = {}

    def is_exchange(self, wallet):
        if wallet in set(self.cfg.get("exchange_wallets") or []):
            return True
        if wallet not in self.exchange_cache:
            sigs = self.c.rpc.signatures(wallet, 1000)
            self.exchange_cache[wallet] = len(sigs) >= 1000       # very busy wallets = exchanges / services
        return self.exchange_cache[wallet]

    def first_funder(self, wallet):
        sigs, _ = self.c.rpc.oldest_signatures(wallet, max_pages=1, page=50)
        for s in reversed(sigs or []):
            for t in sol_transfers(self.c.rpc.transaction(s["signature"])):
                if t["to"] == wallet and t["from"] != wallet and t["sol"] > 0:
                    return t["from"]
        return ""

    def on_fresh_buy(self, wallet, mint, now, price, book):
        """A fresh wallet bought big. Returns "bundle" when it looks like a dev bundle."""
        mother = self.first_funder(wallet)
        if not mother or self.is_exchange(mother):
            return ""
        f = self.funders.setdefault(mother, {"buyers": {}})
        buyers = f["buyers"].setdefault(mint, [])
        if wallet not in buyers:
            buyers.append(wallet)
        self.score.add_call("hub_child_buy", mother, mint, now, price)
        hub = self.hubs.get(mother)
        if hub and not hub.get("dropped"):
            book.add(mint, "hub_child_buy", mother, now, wallet=wallet, elite=bool(hub.get("elite")))
            return ""
        if len(buyers) >= self.cfg["bundle_min_children"]:
            log.info("dev bundle: %s funded %d fresh buyers of %s", mother[:6], len(buyers), mint[:6])
            return "bundle"
        return ""

    def promote(self, now):
        for mother in list(self.funders):
            st = self.score.stats("hub_child_buy", mother)
            hub = self.hubs.get(mother)
            if is_hub(st, self.cfg) and not hub:
                self.hubs[mother] = {"since": now, "elite": is_elite_hub(st, self.cfg)}
                log.info("new HUB %s (%d calls, %.0f%% hits)", mother[:6], st["resolved"], st["hit_rate"] * 100)
            elif hub:
                hub["elite"] = is_elite_hub(st, self.cfg)

    def watch_hubs(self, now):
        """Hubs sending 1+ SOL to brand-new wallets -> children to watch for 48h."""
        new = 0
        for hub, info in self.hubs.items():
            if info.get("dropped"):
                continue
            sigs = self.c.rpc.signatures(hub, 10)
            if not sigs:
                continue
            prev = self.hub_last_sig.get(hub)
            self.hub_last_sig[hub] = sigs[0].get("signature")
            if prev is None:
                continue
            for s in sigs:
                if s.get("signature") == prev:
                    break
                for t in sol_transfers(self.c.rpc.transaction(s["signature"])):
                    if t["from"] != hub or t["sol"] < self.cfg["hub_child_min_sol"] or t["to"] in self.children:
                        continue
                    if len(self.c.rpc.signatures(t["to"], 5)) <= 2:
                        self.children[t["to"]] = {"hub": hub, "until": now + self.cfg["hub_child_watch_h"] * 3600,
                                                  "elite": bool(info.get("elite")), "new_child": True}
                        new += 1
                        log.info("hub %s funded new wallet %s with %.1f SOL: watching it", hub[:6], t["to"][:6], t["sol"])
        return new

    def drop_hub(self, child, info):
        hub = info.get("hub")
        h = self.hubs.get(hub)
        if h and not h.get("elite"):
            h["dropped"] = "children dumped fast"
            log.info("hub %s dropped: its children dumped fast twice", hub[:6])

    def prune(self, now):
        for w in [w for w, v in self.children.items() if v.get("until", 0) < now - 86400]:
            self.children.pop(w, None)
