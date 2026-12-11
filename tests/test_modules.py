"""Tests for the v14 / v15 / million modules (no internet)."""
import json
import os
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "sim"))

from copybot import config, net, research, sizing, strategist  # noqa: E402
from copybot.analyst import Analyst, parse_json  # noqa: E402
from copybot.brain import Brain  # noqa: E402
from copybot.moi import Moi  # noqa: E402
from copybot.revival import RevivalScanner  # noqa: E402
from copybot.social import NarrativeTracker  # noqa: E402
from copybot.store import StateError, Store  # noqa: E402
from copybot.trader import PaperTrader  # noqa: E402


def cfg():
    return config.load(None, env_path="/nonexistent")


class TestPaperLock(unittest.TestCase):
    def test_swap_endpoints_blocked(self):
        for url in ("https://api.jup.ag/swap/v1/swap", "https://lite-api.jup.ag/ultra/v1/execute",
                    "https://mainnet.block-engine.jito.wtf/api/v1/bundles"):
            with self.assertRaises(net.PaperLockError):
                net.paper_lock(url, {})

    def test_send_transaction_blocked(self):
        with self.assertRaises(net.PaperLockError):
            net.paper_lock("https://rpc.example", {"method": "sendTransaction", "params": []})

    def test_quote_allowed(self):
        net.paper_lock("https://lite-api.jup.ag/swap/v1/quote?x=1", None)

    def test_private_key_dropped(self):
        os.environ["PRIVATE_KEY"] = "abc"
        c = cfg()
        self.assertNotIn("PRIVATE_KEY", os.environ)
        self.assertTrue(c["private_key_found"])


class FakeResp:
    def __init__(self, text, stop="end_turn", searches=0):
        self.content = [types.SimpleNamespace(type="text", text=text)]
        self.stop_reason = stop
        self.usage = types.SimpleNamespace(input_tokens=1000, output_tokens=200,
                                           server_tool_use=types.SimpleNamespace(web_search_requests=searches))


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return self.replies.pop(0)


class TestAnalyst(unittest.TestCase):
    def mk(self, replies, budget=5.0):
        c = cfg()
        c["ai_daily_budget_usd"] = budget
        store = Store(tempfile.mkdtemp())
        fc = FakeClient(replies)
        return Analyst(c, store, client=fc), fc

    def test_buy_answer_parsed_and_charged(self):
        a, fc = self.mk([FakeResp('ok {"decision":"BUY","conviction":81,"reason":"strong"}', searches=2)])
        r = a.research({"symbol": "X"}, [])
        self.assertEqual((r["decision"], r["conviction"]), ("BUY", 81))
        self.assertEqual(fc.calls[0]["model"], "claude-opus-5-5")
        self.assertEqual(fc.calls[0]["output_config"], {"effort": "low"})
        self.assertAlmostEqual(a.spent_today(), 1000 * 4 / 1e6 + 200 * 20 / 1e6 + 0.02, places=6)

    def test_refusal_is_no_answer(self):
        a, _ = self.mk([FakeResp("", stop="refusal")])
        self.assertIsNone(a.research({}, []))

    def test_pause_turn_continues_once(self):
        a, fc = self.mk([FakeResp("", stop="pause_turn"), FakeResp('{"decision":"SKIP","conviction":10}')])
        self.assertEqual(a.research({}, [])["decision"], "SKIP")
        self.assertEqual(len(fc.calls), 2)

    def test_budget_stops_calls(self):
        a, fc = self.mk([FakeResp('{"decision":"BUY","conviction":90}')], budget=0.0)
        self.assertIsNone(a.research({}, []))
        self.assertEqual(fc.calls, [])

    def test_bad_decision_rejected(self):
        a, _ = self.mk([FakeResp('{"decision":"YOLO","conviction":99}')])
        self.assertIsNone(a.research({}, []))

    def test_parse_json(self):
        self.assertEqual(parse_json('x {"a": {"b": 1}} y'), {"a": {"b": 1}})
        self.assertIsNone(parse_json("no json"))


class TestSizing(unittest.TestCase):
    def test_cold_market_halves_and_no_boost(self):
        c = cfg()
        size, info = sizing.size_position(c, 60, 60, "cold", {"elite": True, "strong_sources": 3, "ai_conviction": 90},
                                          10, 1e6, 150, 0)
        self.assertEqual(size, 0.05)
        self.assertFalse(info["high_conviction"])

    def test_high_conviction_cap(self):
        c = cfg()
        ctx = {"elite": True, "strong_sources": 3, "ai_conviction": 90, "trend_score": 80, "mood": "hot"}
        size, info = sizing.size_position(c, 90, 60, "hot", ctx, 10, 1e7, 150, 0)
        self.assertTrue(info["high_conviction"])
        self.assertEqual(size, c["high_conviction_max_sol"])

    def test_capacity_guard(self):
        c = cfg()
        size, _ = sizing.size_position(c, 60, 60, "normal", {}, 10, 1500, 150, 0)   # 1% of $1500 = $15 = 0.1 SOL
        self.assertAlmostEqual(size, 0.1)

    def test_precision_needs_two_strong(self):
        c = cfg()
        self.assertFalse(sizing.precision_aplus(c, 1, 99, 99, True)[0])
        self.assertTrue(sizing.precision_aplus(c, 2, 80, 60, True)[0])
        self.assertTrue(sizing.precision_aplus(c, 2, None, 60, False)[0])    # no AI key: AI part skipped


class TestTrader(unittest.TestCase):
    def test_no_quote_no_fill(self):
        jup = types.SimpleNamespace(quote=lambda *a, **k: None)
        t = PaperTrader(cfg(), jup)
        self.assertEqual(t.buy("M", 0.1), (0, 0.0))
        self.assertIsNone(t.sell("M", 1000))

    def test_quote_fill_with_slippage(self):
        jup = types.SimpleNamespace(quote=lambda a, b, amt, slippage_bps=0: {"out": 1_000_000, "impact_pct": 0})
        t = PaperTrader(cfg(), jup)
        raw, cost = t.buy("M", 0.1)
        self.assertEqual(raw, 970_000)
        self.assertAlmostEqual(cost, 0.1005)


class TestResearch(unittest.TestCase):
    def setUp(self):
        from fake_market import FakeMarket, Token
        from copybot.bot import make_clients
        self.mkt = FakeMarket([Token("GOODmint", "GOOD", [(0, 0.0001), (500, 0.0002)])], "L", [])
        self.c = cfg()
        self.cl = make_clients(self.c, http=self.mkt)
        self.mkt.now += 3600

    def test_good_passes(self):
        v = research.evaluate("GOODmint", self.cl.dex.pair("GOODmint"), self.cl, self.c, 0.1, lane="fast")
        self.assertTrue(v.ok, v.reason)

    def test_holder_count_unknown_rejects(self):
        self.mkt.holders = None
        flow = {"buyers_h1": 300, "sellers_h1": 100, "buys_h1": 600, "sells_h1": 200}
        v = research.evaluate("GOODmint", self.cl.dex.pair("GOODmint"), self.cl, self.c, 0.1, flow=flow)
        self.assertFalse(v.ok)
        self.assertEqual(v.features["key"], "holder_count")

    def test_error_means_reject(self):
        class Boom:
            def __getattr__(self, n):
                raise RuntimeError("x")
        v = research.evaluate("GOODmint", self.cl.dex.pair("GOODmint"), Boom(), self.c, 0.1)
        self.assertFalse(v.ok)

    def test_bonding_curve_rejected(self):
        pair = dict(self.cl.dex.pair("GOODmint"), bonding_curve=True)
        self.assertEqual(research.market_filters(pair, self.c)[2], "bonding_curve")

    def test_copycat(self):
        me = {"mint": "A", "symbol": "PEPE", "age_min": 60, "mcap_usd": 1e5, "links": []}
        old = {"mint": "B", "symbol": "pepe", "age_min": 9000, "mcap_usd": 1e8, "links": []}
        self.assertTrue(research.copycat(me, [old])[0])


class TestStrategist(unittest.TestCase):
    def test_validate_limits(self):
        c = cfg()
        self.assertTrue(strategist.validate({"min_confidence": c["min_confidence"] * 1.2}, c)[0])
        self.assertFalse(strategist.validate({"min_confidence": c["min_confidence"] * 1.3}, c)[0])
        self.assertFalse(strategist.validate({"budget_sol": 5}, c)[0])

    def test_needs_15_trades(self):
        self.assertIsNone(strategist.propose(cfg(), [{"pnl_sol": "-0.1", "reason": "x"}] * 14, [], []))

    def test_losing_run_proposes_stricter(self):
        c = cfg()
        p = strategist.propose(c, [{"pnl_sol": "-0.1", "reason": "stop-loss"}] * 20, [], [])
        self.assertGreater(p["changes"]["min_confidence"], c["min_confidence"])


class TestBrainMoi(unittest.TestCase):
    def test_brain_verdicts(self):
        b = Brain(Store(tempfile.mkdtemp()), min_n=5, prior_n=2)
        self.assertEqual(b.ev("x")["verdict"], "LEARNING")
        for v in (80, 90, 70, 85, 95, 75):
            b.learn("good", v)
        self.assertEqual(b.ev("good")["verdict"], "TAKE")

    def test_moi_counterfactual_and_due(self):
        d = tempfile.mkdtemp()
        m = Moi(os.path.join(d, "moi.sqlite"), [1, 5])
        m.record(0, "M", "rejected", {"price_usd": 1.0, "key": "trend", "symbol": "M"}, 40)
        due = m.due(400)
        self.assertIn("M", due)
        m.update(400, due, {"M": 2.5})
        a = m.analyse(100, 30)
        self.assertEqual(a["false_negatives"], 1)
        self.assertEqual(Moi.counterfactual([(1, 0.6), (5, 3.0)]), 0.7 - 1)


class TestScanners(unittest.TestCase):
    def test_revival_candles(self):
        base = [[i, 1, 1, 1, 1.0, 100] for i in range(30)]
        spike = base[:-3] + [[27, 1.0, 1, 1, 1.2, 900], [28, 1.2, 1, 1, 1.3, 900], [29, 1.3, 1, 1, 1.4, 900]]
        ok, why, d = RevivalScanner.check_candles(spike, 1.4)
        self.assertTrue(ok, why)
        self.assertFalse(RevivalScanner.check_candles(base, 1.0)[0])

    def test_narrative_rising(self):
        n = NarrativeTracker()
        for _ in range(4):
            n.feed("the frog king returns", 7200)
        self.assertIn("frog", n.rising(7200))
        self.assertEqual(n.match("FROG / SOL", 7200), ["frog"])


class TestStore(unittest.TestCase):
    def test_broken_file_falls_back_to_backup(self):
        s = Store(tempfile.mkdtemp())
        s.save("state.json", {"v": 1})
        s.save("state.json", {"v": 2})
        with open(s.path("state.json"), "w") as f:
            f.write("{broken")
        self.assertEqual(s.load("state.json", {}, critical=True), {"v": 1})

    def test_critical_with_no_good_copy_raises(self):
        s = Store(tempfile.mkdtemp())
        with open(s.path("state.json"), "w") as f:
            f.write("{broken")
        with self.assertRaises(StateError):
            s.load("state.json", {}, critical=True)


if __name__ == "__main__":
    unittest.main()
