"""The main loop (v1-million): collect signals, pick a lane, research, paper-trade,
manage exits, learn, report. Single-threaded with timed jobs, so nothing races."""
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import research, sizing, stats, million, strategist
from .analyst import Analyst
from .brain import Brain, setup_key
from .moi import Moi
from .net import redact
from .portfolio import Position, exit_decision, profile_of
from .revival import RevivalScanner
from .scanners import TrendScanner, WhaleScanner, market_mood
from .shadow import Shadow
from .signals import Scoreboard, SignalBook, LEADER_TYPES
from .social import NarrativeTracker, SocialScanner
from .sources import SOL_MINT, DexScreener, Gecko, Http, Jupiter, Reddit, Rpc, RugCheck
from .store import Store
from .telegram import Telegram
from .trader import PaperTrader
from .wallets import Discovery, FundingTracker, InsiderTracker, WalletWatcher

log = logging.getLogger("copybot")
IST = timezone(timedelta(hours=5, minutes=30))


@dataclass
class Clients:
    dex: DexScreener
    gecko: Gecko
    rugcheck: RugCheck
    jupiter: Jupiter
    rpc: Rpc
    reddit: Reddit


def make_clients(cfg, http=None):
    http = http or Http()
    return Clients(DexScreener(cfg["dexscreener_url"], http), Gecko(cfg["gecko_url"], http),
                   RugCheck(cfg["rugcheck_url"], http), Jupiter(cfg["jupiter_quote_url"], http),
                   Rpc(cfg["rpc_url"], http), Reddit(cfg["reddit_url"], http))


def apply_overrides(cfg, store):
    """Settings changed by /approve live in data/overrides.json (TUNABLE keys only)."""
    ov = store.load("overrides.json", {})
    for k, v in ov.items():
        if k in strategist.TUNABLE:
            cfg[k] = v
    return len(store.read_jsonl("strategy_versions.jsonl")) + 1


class Bot:
    def __init__(self, cfg, clients=None, clock=time.time, telegram=None, store=None, ai_client=None):
        self.cfg = cfg
        self.c = clients or make_clients(cfg)
        self.now = clock
        self.store = store or Store(cfg["data_dir"])
        self.strategy_version = apply_overrides(cfg, self.store)
        st = self.store.load("state.json", {}, critical=True)
        self.positions = {m: Position.from_dict(d) for m, d in st.get("positions", {}).items()}
        self.cash = st.get("cash", cfg["budget_sol"])
        self.started_at = st.get("started_at", self.now())
        self.paused_until = st.get("paused_until", 0)
        self.manual_pause = st.get("manual_pause", False)
        self.closed_tokens = st.get("closed_tokens", {})
        self.day = st.get("day", "")
        self.day_pnl = st.get("day_pnl", 0.0)
        self.loss_streak = st.get("loss_streak", 0)
        self.last_summary_day = st.get("last_summary_day", "")
        self.last_learn_day = st.get("last_learn_day", "")
        self.blocked = st.get("blocked", {})                 # mint -> until (dev bundles)

        self.leaders = self.store.load("leaders.json", {})
        for w in cfg.get("leader_wallets") or []:
            self.leaders.setdefault(w, {"manual": True})
        self.intel = self.store.load("intel.json", {})
        self.score = Scoreboard(self.store.load("scoreboard.json", {}))
        self.book = SignalBook(cfg["weights"], cfg["signal_window_min"], cfg["big_whale_multiplier"],
                               cfg["elite_multiplier"], cfg["social_points_cap"])
        self.trend = TrendScanner(self.c, cfg)
        self.funding = FundingTracker(self.c, cfg, self.intel, self.score)
        self.whale = WhaleScanner(self.c, cfg, self.trend, self.funding)
        self.watch = WalletWatcher(self.c, cfg, self.leaders, "leader_buy", self.score)
        self.kids = WalletWatcher(self.c, cfg, self.funding.children, "hub_child_buy", self.score)
        self.discovery = Discovery(self.c, cfg, self.trend, self.leaders)
        self.insiders = InsiderTracker(self.c, cfg, self.trend, self.intel, self.discovery)
        self.revival = RevivalScanner(self.c, cfg, self.trend, self.smart_wallets)
        self.narrative = NarrativeTracker()
        self.social = SocialScanner(self.c, cfg, self.trend, self.narrative)
        self.analyst = Analyst(cfg, self.store, client=ai_client, clock=clock)
        self.brain = Brain(self.store, cfg["brain_min_n"], cfg["brain_prior_n"])
        self.moi = Moi(self.store.path("moi.sqlite"), cfg["moi_checks_min"])
        self.shadow = Shadow(self.store, cfg["shadow_checks_min"])
        self.trader = PaperTrader(cfg, self.c.jupiter)
        self.tg = telegram or Telegram(cfg["tg_token"], cfg["tg_chat_id"])
        self.proposals = self.store.load("proposals.json", {})
        self.rejected_until = {}
        self.timers = {}
        self.sol_usd, self.sol_chg = 0.0, 0.0
        self.mood = "normal"
        self.errors = []
        self.pending_sell = None
        self.ai_brief = ""
        self.stop = False

    # ------------------------------------------------------------ helpers
    def every(self, name, seconds):
        now = self.now()
        if now - self.timers.get(name, 0) >= seconds:
            self.timers[name] = now
            return True
        return False

    def save(self):
        self.store.save("state.json", {
            "positions": {m: p.to_dict() for m, p in self.positions.items()},
            "cash": self.cash, "started_at": self.started_at, "paused_until": self.paused_until,
            "manual_pause": self.manual_pause, "closed_tokens": self.closed_tokens, "day": self.day,
            "day_pnl": self.day_pnl, "loss_streak": self.loss_streak, "blocked": self.blocked,
            "last_summary_day": self.last_summary_day, "last_learn_day": self.last_learn_day})
        self.store.save("leaders.json", self.leaders)
        self.store.save("intel.json", self.intel)
        self.store.save("scoreboard.json", self.score.data)

    def say(self, text):
        log.info(text.replace("\n", " | "))
        if self.cfg.get("alerts", True):
            self.tg.send(text)

    def smart_wallets(self):
        out = {w: {"elite": bool(i.get("elite"))} for w, i in self.leaders.items() if not i.get("dropped")}
        for h, i in self.funding.hubs.items():
            if not i.get("dropped"):
                out[h] = {"elite": bool(i.get("elite"))}
        return out

    def refresh_sol(self):
        p = self.c.dex.pair(SOL_MINT)
        if p and p["price_usd"] > 0:
            self.sol_usd, self.sol_chg = p["price_usd"], p.get("chg_h24", 0)
        self.mood = market_mood(self.sol_chg, self.trend.green_share())

    def _today(self):
        return datetime.fromtimestamp(self.now(), IST).strftime("%Y-%m-%d")

    # ------------------------------------------------------------ risk
    def can_open(self):
        now = self.now()
        if self._today() != self.day:
            self.day, self.day_pnl = self._today(), 0.0
        if os.path.exists(self.store.path("STOP")):
            return False, "STOP file present"
        if self.manual_pause:
            return False, "paused by owner"
        if now < self.paused_until:
            return False, "tilt pause"
        if self.day_pnl <= -self.cfg["daily_loss_limit_sol"]:
            return False, "daily loss limit"
        if sum(1 for p in self.positions.values() if p.lane != "moonshot") >= self.cfg["max_open_positions"]:
            return False, "max open positions"
        return True, ""

    # ------------------------------------------------------------ decisions
    def consider(self):
        now = self.now()
        self.book.prune(now)
        ok, why = self.can_open()
        if not ok:
            if self.every("skip_log", 600):
                log.info("no new buys: %s", why)
            return
        for mint in list(self.book.items):
            if mint in self.positions or mint == SOL_MINT or now < self.rejected_until.get(mint, 0):
                continue
            if now < self.blocked.get(mint, 0):
                continue
            if not self.book.can_trigger(mint, self.score):
                continue
            elite = self.book.has_elite(mint, self.score)
            if now - self.closed_tokens.get(mint, 0) < self.cfg["reentry_block_hours"] * 3600 and not elite:
                continue
            self.decide(mint)
            if self.stop or not self.can_open()[0]:
                return

    def min_conf(self):
        return self.cfg["min_confidence"] + (self.cfg["cold_extra_confidence"] if self.mood == "cold" else 0)

    def decide(self, mint):
        now, cfg = self.now(), self.cfg
        sigs = self.book.live(mint, self.score)
        conf = self.book.confidence(mint, self.score)
        min_conf = self.min_conf()
        insiders = {w for w, i in self.leaders.items() if i.get("insider")}
        moon_open = sum(1 for p in self.positions.values() if p.lane == "moonshot")
        maybe_moon = any(s["type"] in LEADER_TYPES and (s.get("elite") or s.get("wallet") in insiders) for s in sigs)
        pair = None
        if maybe_moon:
            pair = self.c.dex.pair(mint)
            if sizing.moonshot_ok(cfg, sigs, pair, now, moon_open, cfg["budget_sol"], insiders):
                return self.buy(mint, pair, sigs, conf, "moonshot")
        if self.book.fast_lane(mint, self.score) and conf >= min_conf:
            return self.buy(mint, pair or self.c.dex.pair(mint), sigs, conf, "fast")
        if conf < cfg["research_lane_min"]:
            return
        if not self.analyst.can_spend() and conf < min_conf:
            return
        return self.buy(mint, pair or self.c.dex.pair(mint), sigs, conf,
                        "research" if self.analyst.can_spend() else "rules")

    def _reject(self, mint, v, conf, note=None):
        now = self.now()
        wait = self.cfg["hard_reject_hours"] * 3600 if v.hard else self.cfg["reject_cooldown_min"] * 60
        self.rejected_until[mint] = now + wait
        reason = note or v.reason
        v.features["reason"] = reason
        self.shadow.record(now, mint, "rejected", reason, v.features, conf)
        self.moi.record(now, mint, "rejected", v.features, conf)
        log.info("reject %s (%s, %s lane): %s", v.features.get("symbol", mint[:6]), conf,
                 v.features.get("lane"), reason)

    def buy(self, mint, pair, sigs, conf, lane):
        now, cfg = self.now(), self.cfg
        if not self.sol_usd:
            self.refresh_sol()
        hc_open = sum(1 for p in self.positions.values() if p.high_conviction)
        free = self.cash
        if lane == "moonshot":
            size, sinfo = cfg["moonshot_size_sol"], {"points": 0, "boost": 1.0, "high_conviction": False}
        else:
            ctx = {"elite": self.book.has_elite(mint, self.score),
                   "strong_sources": self.book.strong_sources(mint, self.score),
                   "trend_score": 0, "mood": self.mood,
                   "narrative_hot": any(s["type"] == "narrative" for s in sigs)}
            size, sinfo = sizing.size_position(cfg, conf, self.min_conf(), self.mood, ctx, free,
                                               (pair or {}).get("liquidity_usd"), self.sol_usd, hc_open)
            if size <= 0:
                return
        leader_prices = [s.get("price_usd") for s in sigs if s["type"] in LEADER_TYPES and s.get("price_usd")]
        ref = min(leader_prices) if leader_prices else None
        n_leaders = sum(1 for s in sigs if s["type"] in LEADER_TYPES)
        rlane = {"rules": "research"}.get(lane, lane)
        v = research.evaluate(mint, pair, self.c, cfg, size, flow=self.trend.flow.get(mint), ref_price_usd=ref,
                              extra_leaders=max(n_leaders - 1, 0), lane=rlane)
        v.features["lane"] = lane
        if not v.ok:
            return self._reject(mint, v, conf)

        # KOL / smart holders enrichment (adds signals for later, never blocks)
        self._kol_hold(mint, now)

        ai = None
        if lane == "research":
            ai = self.analyst.research(v.features, [{k: s.get(k) for k in ("type", "elite", "big", "sol", "usd")}
                                                    for s in sigs])
            if not ai:
                if conf < self.min_conf():
                    return self._reject(mint, v, conf, "AI gave no answer and confidence is under the rules bar")
            else:
                v.features["ai"] = ai
                bar = cfg["ai_buy_conviction"]
                if ai["decision"] != "BUY" or ai["conviction"] < bar:
                    return self._reject(mint, v, conf, f"AI {ai['decision']} {ai['conviction']} (needs BUY {bar}+): {ai['reason']}")
            pair2 = self.c.dex.pair(mint)
            if not pair2 or (pair["price_usd"] and abs(pair2["price_usd"] / pair["price_usd"] - 1) * 100 > cfg["ai_drift_pct"]):
                return self._reject(mint, v, conf, "price moved too much while the AI was thinking")
            pair = pair2

        # liquidity re-check after research
        pair3 = self.c.dex.pair(mint) if lane != "research" else pair
        if not pair3 or pair3["liquidity_usd"] < pair["liquidity_usd"] * (1 - cfg["liquidity_recheck_drop_pct"] / 100):
            return self._reject(mint, v, conf, "liquidity dropped during research")
        pair = pair3

        # precision A+ gate (not for moonshots)
        strong = self.book.strong_sources(mint, self.score)
        aplus, why_not = sizing.precision_aplus(cfg, strong, (ai or {}).get("conviction"),
                                                v.features.get("trend_score"), self.analyst.enabled)
        v.features["aplus"] = aplus
        if lane != "moonshot" and cfg["precision_mode"] == "on" and not aplus:
            return self._reject(mint, v, conf, f"not an A+ setup ({why_not})")

        # high-conviction points now that research and AI are known
        if lane != "moonshot":
            ctx.update({"trend_score": v.features.get("trend_score"), "ai_conviction": (ai or {}).get("conviction"),
                        "holders_ok": (v.features.get("top10_pct") or 100) <= cfg["max_top10_pct"] * 0.75})
            size, sinfo = sizing.size_position(cfg, conf, self.min_conf(), self.mood, ctx, free,
                                               pair["liquidity_usd"], self.sol_usd, hc_open)
            if size <= 0:
                return
        raw, cost = self.trader.buy(mint, size)
        if raw <= 0:
            return self._reject(mint, v, conf, "no Jupiter quote for the paper buy")
        types = sorted({s["type"] for s in sigs})
        profile = "moonshot" if lane == "moonshot" else ("revival" if "revival" in types and
                                                         not any(t in LEADER_TYPES for t in types) else "normal")
        wallets = sorted({s.get("wallet") for s in sigs if s.get("wallet")})
        pos = Position.new(profile_of(cfg, profile)["moonbag_fraction"], mint=mint, symbol=pair["symbol"],
                           opened_at=now, entry_price_usd=pair["price_usd"], cost_sol=cost, tokens_raw=raw,
                           decimals=v.features["decimals"], entry_liquidity_usd=pair["liquidity_usd"],
                           sources=[[s["type"], s["source"]] for s in sigs], profile=profile, lane=lane,
                           high_conviction=sinfo["high_conviction"], ai_conviction=(ai or {}).get("conviction", 0),
                           strategy_version=self.strategy_version)
        pos.notes = [{"wallets": wallets}]
        self.positions[mint] = pos
        self.cash -= cost
        self.book.clear(mint)
        bk = setup_key(lane, types, self.mood)
        verdict = self.brain.ev(bk)
        self.store.append_jsonl("brain.jsonl", {"at": now, "mint": mint, "setup": bk, **verdict})
        v.features.update({"reason": "", "size_sol": size, "profile": profile})
        self.shadow.record(now, mint, "bought", "", v.features, conf)
        self.moi.record(now, mint, "bought", v.features, conf)
        if lane == "fast" and self.analyst.can_spend():
            self.timers[f"ai_fast:{mint}"] = now - cfg["ai_exit_every_min"] * 60 + cfg["ai_fast_review_s"]
        extra = " | HIGH CONVICTION" if sinfo["high_conviction"] else ""
        aitxt = f" | AI {ai['conviction']}" if ai else ""
        self.say(f"🟢 PAPER BUY {pair['symbol']} {cost:.3f} SOL @ ${pair['price_usd']:.8g}\n"
                 f"Lane {lane} | Confidence {conf}{aitxt}{extra} | Brain {verdict['verdict']}\n"
                 f"Signals: {', '.join(types)}\nhttps://dexscreener.com/solana/{mint}")
        self.save()

    def _kol_hold(self, mint, now):
        kols = set(self.cfg.get("kol_wallets") or [])
        if not kols:
            return
        try:
            held = [r["owner"] for r in self.c.rpc.largest_holders(mint) if r.get("owner") in kols]
        except Exception:
            return
        for w in held:
            self.book.add(mint, "kol_hold", w, now)

    # ------------------------------------------------------------ exits
    def _mirror_fraction(self, pos):
        wallets = (pos.notes[0].get("wallets") if pos.notes and isinstance(pos.notes[0], dict) else []) or []
        left = 1.0
        for w in wallets:
            for watcher in (self.watch, self.kids):
                for f in watcher.take_sells(w, pos.mint):
                    left *= (1 - max(0.0, min(1.0, f)))
        return round(1 - left, 3)

    def manage(self):
        if not self.positions:
            return
        now, cfg = self.now(), self.cfg
        pairs = self.c.dex.pairs(list(self.positions))
        win = cfg["smart_sellers_window_min"] * 60
        for mint, pos in list(self.positions.items()):
            pair = pairs.get(mint)
            if not pair:
                pos.missing += 1
                if pos.missing >= 3:
                    self._writeoff(pos, "pair disappeared (rug)")
                continue
            pos.missing = 0
            mkt = dict(pair)
            mkt["leader_sold_fraction"] = self._mirror_fraction(pos)
            mkt["smart_sellers"] = len(self.watch.smart_sellers(mint, now, win) | self.kids.smart_sellers(mint, now, win))
            if self.analyst.can_spend() and self.every(f"ai_fast:{mint}", cfg["ai_exit_every_min"] * 60):
                r = self.analyst.exit_check({"symbol": pos.symbol, "entry_usd": pos.entry_price_usd,
                                             "peak_mult": pos.peak_mult, "age_min": round((now - pos.opened_at) / 60)},
                                            {k: pair.get(k) for k in ("price_usd", "liquidity_usd", "chg_m5", "chg_h1",
                                                                       "buys_m5", "sells_m5", "vol_m5")})
                if r and r["decision"] == "EXIT" and r["conviction"] >= cfg["ai_exit_conviction"]:
                    mkt["ai_exit"] = r["reason"] or "exit"
            for part, frac, reason in exit_decision(pos, mkt, now, cfg):
                self._sell(pos, part, frac, reason, mkt)
                if mint not in self.positions:
                    break
        self.save()

    def _sell(self, pos, part, frac, reason, mkt):
        if part == "all":
            take_t, take_m = int(pos.trade_raw * frac), int(pos.moon_raw * frac)
        elif part == "trade":
            take_t, take_m = int(pos.trade_raw * frac), 0
        else:
            take_t, take_m = 0, int(pos.moon_raw * frac)
        raw = take_t + take_m
        if raw <= 0:
            if pos.left_raw <= 0:
                self._close(pos, reason)
            return
        got = self.trader.sell(pos.mint, raw)
        if got is None:
            pos.sell_fails += 1
            log.info("paper sell of %s failed (no quote) %d/%d", pos.symbol, pos.sell_fails, self.cfg["sell_fail_writeoff"])
            if pos.sell_fails >= self.cfg["sell_fail_writeoff"]:
                self._writeoff(pos, f"could not sell {pos.sell_fails} times (written off)")
            return
        pos.sell_fails = 0
        pos.trade_raw -= take_t
        pos.moon_raw -= take_m
        pos.proceeds_sol += got
        self.cash += got
        mult = mkt["price_usd"] / pos.entry_price_usd if mkt.get("price_usd") else 0
        self.say(f"🔴 PAPER SELL {pos.symbol} ({reason}) {mult:.2f}x, +{got:.4f} SOL")
        if pos.left_raw <= 0:
            self._close(pos, reason)

    def _writeoff(self, pos, reason):
        pos.trade_raw = pos.moon_raw = 0
        self.say(f"⚫ WRITE-OFF {pos.symbol}: {reason}")
        self._close(pos, reason)

    def _close(self, pos, reason):
        now = self.now()
        pnl = pos.proceeds_sol - pos.cost_sol
        pnl_pct = pnl / pos.cost_sol * 100 if pos.cost_sol else 0
        self.positions.pop(pos.mint, None)
        self.closed_tokens[pos.mint] = now
        self.day_pnl += pnl
        self.loss_streak = self.loss_streak + 1 if pnl <= 0 else 0
        if self.loss_streak >= self.cfg["tilt_losses_in_row"]:
            self.paused_until = now + self.cfg["tilt_pause_hours"] * 3600
            self.loss_streak = 0
            self.say(f"⏸ {self.cfg['tilt_losses_in_row']} haar lagatar: naye buy {self.cfg['tilt_pause_hours']} ghante band")
        self.score.record_copy([tuple(s) for s in pos.sources], pnl)
        self.brain.learn(setup_key(pos.lane, {t for t, _ in pos.sources}, self.mood), pnl_pct)
        self.store.append_csv("trades.csv", {
            "opened": datetime.fromtimestamp(pos.opened_at, IST).isoformat(timespec="seconds"),
            "closed": datetime.fromtimestamp(now, IST).isoformat(timespec="seconds"),
            "symbol": pos.symbol, "mint": pos.mint, "lane": pos.lane, "profile": pos.profile,
            "cost_sol": round(pos.cost_sol, 5), "proceeds_sol": round(pos.proceeds_sol, 5),
            "pnl_sol": round(pnl, 5), "pnl_pct": round(pnl_pct, 1), "peak_mult": round(pos.peak_mult, 2),
            "reason": reason, "strategy_version": pos.strategy_version,
            "entry_liquidity_usd": round(pos.entry_liquidity_usd),
            "sources": "|".join(f"{t}:{s[:8]}" for t, s in pos.sources)})
        self.say(f"✅ CLOSED {pos.symbol}: {pnl:+.4f} SOL ({pnl_pct:+.0f}%), peak {pos.peak_mult:.1f}x")
        self.save()

    # ------------------------------------------------------------ learning jobs
    def calls(self):
        """Record each new signal as a 'call' of its source, and check old calls at 1h / 6h."""
        now = self.now()
        mints = list(self.book.items)[:60]
        need = sorted(set(mints) | set(self.score.open_call_mints()[:120]))
        if not need:
            return
        pairs = self.c.dex.pairs(need)
        for m in mints:
            p = pairs.get(m)
            for s in self.book.signals(m):
                if p and not s.get("called"):
                    s["called"] = True
                    s.setdefault("price_usd", p["price_usd"])
                    self.score.add_call(s["type"], s["source"], m, now, p["price_usd"])
        self.score.update_calls(now, {m: p["price_usd"] for m, p in pairs.items()})

    def bundles(self):
        for m in self.whale.bundles:
            self.blocked[m] = self.now() + self.cfg["bundle_block_h"] * 3600
        self.whale.bundles.clear()
        self.blocked = {m: t for m, t in self.blocked.items() if t > self.now()}

    def outcome_checks(self):
        now = self.now()
        due = self.shadow.due(now)
        mdue = self.moi.due(now)
        mints = sorted(set(due) | set(mdue))
        if not mints:
            return
        pairs = self.c.dex.pairs(mints)
        self.shadow.update(now, pairs)
        self.moi.update(now, mdue, {m: p["price_usd"] for m, p in pairs.items()})

    def brief(self):
        r = self.analyst.brief([p.get("name", "") for p in self.trend.latest], self.narrative.rising(self.now()))
        if r:
            self.narrative.add_ai(r["hot_words"], self.now())
            self.ai_brief = r["summary"]

    def learn(self):
        today = self._today()
        if self.last_learn_day == today:
            return
        self.last_learn_day = today
        trades = self.store.read_csv("trades.csv")
        strategist.Tuner(self.cfg, self.store).run(self.cfg, trades, today)
        if not self.proposals:
            p = strategist.propose(self.cfg, trades, self.store.read_jsonl("shadow.jsonl"),
                                   self.store.read_jsonl("shadow_outcomes.jsonl"))
            m = self.moi.proposals(self.cfg, self.cfg["moi_min_episodes"])
            for name, prop in (("strategist", p), ("moi", m)):
                if prop:
                    self.proposals[name] = prop
                    cmd = "/approve" if name == "strategist" else "/moiapprove"
                    self.say(f"🧠 {name} sujhav: " + ", ".join(f"{k} {self.cfg[k]} → {v}" for k, v in prop["changes"].items())
                             + "\nKyun: " + "; ".join(prop["why"]) + f"\nLagana hai to {cmd}, nahi to /reject")
            self.store.save("proposals.json", self.proposals)

    def approve(self, name):
        prop = self.proposals.pop(name, None)
        if not prop:
            return "Koi sujhav pending nahi hai."
        ok, why = strategist.validate(prop["changes"], self.cfg)
        if not ok:
            return f"Sujhav galat tha ({why}), nahi lagaya."
        ov = self.store.load("overrides.json", {})
        old = {k: self.cfg[k] for k in prop["changes"]}
        ov.update(prop["changes"])
        self.cfg.update(prop["changes"])
        self.store.save("overrides.json", ov)
        self.strategy_version += 1
        self.store.append_jsonl("strategy_versions.jsonl", {"version": self.strategy_version, "at": self.now(),
                                                            "by": name, "old": old, "new": prop["changes"]})
        self.store.save("proposals.json", self.proposals)
        return f"Laga diya. Strategy version {self.strategy_version}."

    # ------------------------------------------------------------ health / watchdog
    def health(self):
        now = self.now()
        h = {"at": now, "paper": True, "open": len(self.positions), "cash_sol": round(self.cash, 4),
             "mood": self.mood, "leaders": sum(1 for v in self.leaders.values() if not v.get("dropped")),
             "hubs": len(self.funding.hubs), "ai": self.analyst.enabled,
             "ai_spent_today_usd": round(self.analyst.spent_today(), 3),
             "data_age_min": {n: round((now - t) / 60, 1) if t else None for n, t in
                              (("trending", self.trend.ok_at), ("leaders", self.watch.ok_at),
                               ("social", self.social.ok_at))},
             "errors_10min": len([t for t in self.errors if now - t < 600]),
             "strategy_version": self.strategy_version}
        self.store.save("health.json", h)
        return h

    def watchdog(self):
        h = self.health()
        age = h["data_age_min"]["trending"]
        if (age is None and self.now() - self.started_at > 1800) or (age and age > self.cfg["stale_data_alert_min"]):
            if self.every("stale_alert", 3600):
                self.say(f"⚠️ Market data {age or '?'} minute se nahi aaya. Internet ya API check karo (`python run.py --apicheck`).")
        if os.path.exists(self.store.path("STOP")) and self.every("stop_note", 3600):
            log.info("STOP file present: no new buys")

    # ------------------------------------------------------------ owner commands
    def handle(self, cmd):
        parts = cmd.split()
        c = parts[0].lower() if parts else ""
        if c == "/status":
            s = stats.summary(self.store.read_csv("trades.csv"))
            self.tg.send(f"Mode: PAPER | Cash {self.cash:.4f} SOL | Open {len(self.positions)} | Mood {self.mood}\n"
                         f"Aaj {self.day_pnl:+.4f} SOL | Trades {s['trades']} | "
                         f"{'ROKA HUA' if self.manual_pause else 'chal raha'} | Strategy v{self.strategy_version}")
        elif c == "/positions":
            lines = [f"{p.symbol} [{p.lane}/{p.profile}]: {p.cost_sol:.3f} SOL, peak {p.peak_mult:.2f}x"
                     for p in self.positions.values()]
            self.tg.send("\n".join(lines) or "Koi position khuli nahi hai.")
        elif c == "/stats":
            rows = self.store.read_csv("trades.csv")
            self.tg.send(stats.fmt(stats.summary(rows)))
        elif c == "/ladder":
            rows = self.store.read_csv("trades.csv")
            days = (self.now() - self.started_at) / 86400
            cap = million.capacity(rows, [float(r.get("entry_liquidity_usd") or 0) for r in rows], self.cfg,
                                   self.sol_usd, days)
            self.tg.send(stats.ladder(rows, days, self.cfg["budget_sol"]) + "\n" +
                         million.fmt(million.meter(rows, self.cfg, self.sol_usd, days), cap))
        elif c == "/leaders":
            self.tg.send("\n".join(f"{w[:6]}…{' ELITE' if v.get('elite') else ''}{' (hata diya)' if v.get('dropped') else ''}: "
                                   f"{v.get('closed', '?')} trades, {v.get('pnl_sol', '?')} SOL"
                                   for w, v in list(self.leaders.items())[:30]) or "Abhi koi leader wallet nahi.")
        elif c == "/health":
            self.tg.send(json.dumps(self.health(), indent=1, default=str)[:3500])
        elif c == "/brain":
            r = self.brain.report()
            self.tg.send("\n".join(f"{k}: {v['verdict']} (n={v['n']}, EV {v['ev']}%)" for k, v in r.items())
                         or "Brain abhi seekh raha hai (koi trade nahi).")
        elif c == "/moi":
            a = self.moi.analyse(self.cfg["moi_pump_pct"], self.cfg["moi_missed_pct"])
            self.tg.send(f"MOI: {a['episodes']} tokens check hue. Chhoote runners {a['false_negatives']}, "
                         f"khareed ke ghaata {a['false_positives']}.\n" +
                         "\n".join(f"{k}: {r['n']} reject, {r['missed']} baad mein upar, {r['saved']} rug bache"
                                   for k, r in a["by_key"].items()))
        elif c == "/ai":
            self.tg.send(f"AI: {'chalu' if self.analyst.enabled else 'band (ANTHROPIC_API_KEY nahi hai)'}, "
                         f"aaj ${self.analyst.spent_today():.2f} / ${self.cfg['ai_daily_budget_usd']}\n{self.ai_brief}")
        elif c == "/proposals":
            self.tg.send(json.dumps(self.proposals, indent=1, default=str)[:3500] if self.proposals else "Koi sujhav nahi.")
        elif c == "/approve":
            self.tg.send(self.approve("strategist"))
        elif c == "/moiapprove":
            self.tg.send(self.approve("moi"))
        elif c == "/reject":
            self.proposals.clear()
            self.store.save("proposals.json", self.proposals)
            self.tg.send("Sujhav hata diye.")
        elif c == "/sell":
            arg = parts[1] if len(parts) > 1 else ""
            if arg.lower() == "confirm" and self.pending_sell and self.now() - self.pending_sell[1] < 120:
                pos = self.positions.get(self.pending_sell[0])
                self.pending_sell = None
                if pos:
                    p = self.c.dex.pair(pos.mint) or {"price_usd": 0}
                    self._sell(pos, "all", 1.0, "sold by owner", p)
                    self.tg.send("Paper sell ho gaya." if pos.mint not in self.positions else "Quote nahi mila, dobara try karo.")
            else:
                pos = next((p for p in self.positions.values() if p.symbol.lower() == arg.lower() or p.mint == arg), None)
                if pos:
                    self.pending_sell = (pos.mint, self.now())
                    self.tg.send(f"{pos.symbol} poora becha jayega (paper). 2 minute mein /sell confirm bhejo.")
                else:
                    self.tg.send("Aisi koi position nahi. /positions dekho.")
        elif c == "/pause":
            self.manual_pause = True
            self.tg.send("Naye buy band. Khuli positions ki exit chalti rahegi. /resume se wapas.")
        elif c == "/resume":
            self.manual_pause = False
            self.paused_until = 0
            self.tg.send("Naye buy chalu.")
        elif c == "/stopbot":
            self.tg.send("Bot band ho raha hai.")
            self.stop = True
        else:
            self.tg.send("Commands: /status /positions /stats /ladder /leaders /health /brain /moi /ai "
                         "/proposals /approve /moiapprove /reject /sell <symbol> /pause /resume /stopbot")
        self.save()

    def daily_summary(self):
        now = datetime.fromtimestamp(self.now(), IST)
        today = now.strftime("%Y-%m-%d")
        if now.hour >= self.cfg["daily_summary_hour_ist"] and self.last_summary_day != today:
            self.last_summary_day = today
            rows = self.store.read_csv("trades.csv")
            days = (self.now() - self.started_at) / 86400
            self.say("☀️ Roz ki report (PAPER)\n" + stats.fmt(stats.summary(rows)) + "\n" +
                     stats.ladder(rows, days, self.cfg["budget_sol"]))

    # ------------------------------------------------------------ loop
    def jobs(self):
        cfg, n = self.cfg, self.now
        return [
            ("sol", 60, self.refresh_sol),
            ("trend", cfg["trend_every_s"], lambda: self.trend.run(self.book, n())),
            ("whale", cfg["whale_every_s"], lambda: self.whale.run(self.book, n(), self._price_of)),
            ("leaders", cfg["leader_poll_every_s"],
             lambda: self.watch.run(self.book, n(), on_drop=lambda w, i: log.info("leader %s dropped", w[:6]))),
            ("kids", cfg["leader_poll_every_s"],
             lambda: self.kids.run(self.book, n(), on_drop=self.funding.drop_hub)),
            ("hubs", 60, lambda: (self.funding.promote(n()), self.funding.watch_hubs(n()))),
            ("discovery", cfg["discovery_every_min"] * 60, lambda: self.discovery.run(self.book, n())),
            ("insiders", 10 * 60, lambda: self.insiders.run(n())),
            ("revival", cfg["revival_every_min"] * 60, lambda: self.revival.run(self.book, n())),
            ("social", cfg["social_every_min"] * 60, lambda: self.social.run(self.book, n())),
            ("narrative", 300, lambda: self.narrative.tag(self.book, self.trend.latest, n())),
            ("brief", cfg["ai_brief_every_min"] * 60, self.brief),
            ("bundles", 30, self.bundles),
            ("prices", cfg["price_check_every_s"], self.manage),
            ("decide", 1, self.consider),
            ("calls", 120, self.calls),
            ("outcomes", 60, self.outcome_checks),
            ("learn", 3600, self.learn),
            ("tg", 3, lambda: [self.handle(c) for c in self.tg.commands()]),
            ("summary", 300, self.daily_summary),
            ("watchdog", 60, self.watchdog),
            ("prune", 900, self.prune),
        ]

    def _price_of(self, mint):
        p = self.c.dex.pair(mint)
        return p["price_usd"] if p else 0

    def prune(self):
        now = self.now()
        self.trend.prune(now)
        self.watch.prune(now)
        self.kids.prune(now)
        self.funding.prune(now)
        self.rejected_until = {m: t for m, t in self.rejected_until.items() if t > now}
        self.closed_tokens = {m: t for m, t in self.closed_tokens.items() if now - t < 7 * 86400}

    def step(self):
        if os.path.exists(self.store.path("STOP")) and not self.positions:
            pass                      # no new buys; exits keep running for open positions
        for name, secs, fn in self.jobs():
            if self.stop:
                break
            if self.every(name, secs):
                try:
                    fn()
                except Exception as e:
                    self._error(name, e)

    def _error(self, name, e):
        now = self.now()
        log.warning("%s failed: %s", name, redact(e))
        self.errors = [t for t in self.errors if now - t < 600] + [now]
        if len(self.errors) >= 20 and self.every("err_alert", 3600):
            self.say("⚠️ 10 minute mein 20+ errors. bot.log dekho ya `python run.py --doctor` chalao.")

    def run(self):
        ai = "AI chalu" if self.analyst.enabled else "AI band (sirf rules)"
        self.say(f"🤖 Dark Mafia bot chalu (PAPER mode, budget {self.cfg['budget_sol']} SOL, preset "
                 f"{self.cfg['preset']}, {ai}). Asli paisa nahi lag raha.")
        while not self.stop:
            self.step()
            time.sleep(self.cfg["loop_seconds"])
        self.save()
