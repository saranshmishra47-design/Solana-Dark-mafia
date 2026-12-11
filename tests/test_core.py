import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "sim"))

from copybot import config, net, safety  # noqa: E402
from copybot.portfolio import Position, exit_decision  # noqa: E402
from copybot.signals import Scoreboard, SignalBook  # noqa: E402
from copybot.sources import SOL_MINT, TOKEN_2022, token_buys_in_tx, token_sells_in_tx  # noqa: E402


def cfg():
    return config.load(None, env_path="/nonexistent")


class TestRedact(unittest.TestCase):
    def test_telegram_token_in_path(self):
        s = net.redact("POST https://api.telegram.org/bot123456:AAH-xyz_987/sendMessage failed")
        self.assertNotIn("AAH-xyz_987", s)
        self.assertIn("/bot<hidden>", s)

    def test_rpc_key_in_query(self):
        s = net.redact("https://mainnet.helius-rpc.com/?api-key=abcd-1234&x=1")
        self.assertNotIn("abcd-1234", s)

    def test_safe_url_drops_query(self):
        self.assertEqual(net.safe_url("https://a.com/p?api-key=SECRET"), "https://a.com/p")

    def test_http_error_message_is_clean(self):
        e = net.HttpError(401, "https://api.telegram.org/bot1:SECRET/getMe")
        self.assertNotIn("SECRET", str(e))

    def test_live_mode_refused(self):
        import tempfile
        p = os.path.join(tempfile.mkdtemp(), "c.toml")
        with open(p, "w") as f:
            f.write('mode = "live"\n')
        with self.assertRaises(ValueError):
            config.load(p, env_path="/nonexistent")


class TestToken2022(unittest.TestCase):
    def mi(self, exts):
        return {"found": True, "program": TOKEN_2022, "extensions": exts}

    def test_plain_spl_ok(self):
        self.assertTrue(safety.token2022({"program": "TokenkegQfeZyiNwAJbNTGh8w8DsBpSqf5WQd3vjZnCh"})[0])

    def test_fee_rejected(self):
        ok, why, _ = safety.token2022(self.mi([{"extension": "transferFeeConfig",
                                                "state": {"newerTransferFee": {"transferFeeBasisPoints": 300}}}]))
        self.assertFalse(ok)
        self.assertIn("transfer fee", why)

    def test_fee_switchable_rejected(self):
        ok, why, _ = safety.token2022(self.mi([{"extension": "transferFeeConfig",
                                                "state": {"transferFeeConfigAuthority": "Dev"}}]))
        self.assertFalse(ok)

    def test_hook_with_program_rejected(self):
        self.assertFalse(safety.token2022(self.mi([{"extension": "transferHook", "state": {"programId": "X"}}]))[0])

    def test_empty_hook_ok(self):
        self.assertTrue(safety.token2022(self.mi([{"extension": "transferHook", "state": {"programId": None}}]))[0])

    def test_permanent_delegate_rejected(self):
        self.assertFalse(safety.token2022(self.mi([{"extension": "permanentDelegate", "state": {"delegate": "X"}}]))[0])

    def test_frozen_default_rejected(self):
        self.assertFalse(safety.token2022(self.mi([{"extension": "defaultAccountState",
                                                    "state": {"accountState": "frozen"}}]))[0])

    def test_metadata_only_ok(self):
        self.assertTrue(safety.token2022(self.mi([{"extension": "metadataPointer", "state": {}},
                                                  {"extension": "tokenMetadata", "state": {}}]))[0])


class TestOtherSafety(unittest.TestCase):
    def test_authorities(self):
        self.assertFalse(safety.authorities({"found": True, "mint_authority": "X"})[0])
        self.assertFalse(safety.authorities({"found": True, "freeze_authority": "X"})[0])
        self.assertTrue(safety.authorities({"found": True})[0])

    def test_holders_skips_pool(self):
        rows = [{"owner": "POOL", "amount": 300}, {"owner": "a", "amount": 5}, {"owner": "b", "amount": 5}]
        ok, _, d = safety.holders(rows, 1000, "POOL", 45, 10)
        self.assertTrue(ok)
        self.assertEqual(d["top1_pct"], 0.5)

    def test_holders_whale(self):
        ok, why, _ = safety.holders([{"owner": "a", "amount": 200}], 1000, "", 45, 10)
        self.assertFalse(ok)

    class Jup:
        def __init__(self, sell):
            self.sell = sell

        def quote(self, a, b, amt):
            if a == SOL_MINT:
                return {"out": 1000, "impact_pct": 1}
            return self.sell

    def test_honeypot(self):
        ok, why, _ = safety.sell_route(self.Jup(None), "M", 0.1)
        self.assertFalse(ok)
        self.assertIn("HONEYPOT", why)

    def test_hidden_tax(self):
        ok, why, _ = safety.sell_route(self.Jup({"out": int(0.06e9), "impact_pct": 2}), "M", 0.1)
        self.assertFalse(ok)

    def test_good_route(self):
        ok, _, d = safety.sell_route(self.Jup({"out": int(0.095e9), "impact_pct": 2}), "M", 0.1)
        self.assertTrue(ok)
        self.assertEqual(d["buy_tokens_raw"], 1000)


class TestExits(unittest.TestCase):
    def pos(self):
        return Position.new(0.25, mint="M", symbol="M", opened_at=0, entry_price_usd=1.0, cost_sol=0.1,
                            tokens_raw=1000, decimals=6, entry_liquidity_usd=50000, sources=[])

    def mkt(self, price, **kw):
        d = {"price_usd": price, "liquidity_usd": 50000, "vol_m5": 5000, "buys_m5": 10, "sells_m5": 5}
        d.update(kw)
        return d

    def test_split(self):
        p = self.pos()
        self.assertEqual((p.moon_raw, p.trade_raw), (250, 750))

    def test_stop_loss(self):
        acts = exit_decision(self.pos(), self.mkt(0.7), 60, cfg())
        self.assertEqual(acts[0][0], "all")
        self.assertIn("stop-loss", acts[0][2])

    def test_rug(self):
        acts = exit_decision(self.pos(), self.mkt(1.05, liquidity_usd=10000), 60, cfg())
        self.assertIn("liquidity", acts[0][2])

    def test_ladder_first_rung(self):
        p = self.pos()
        acts = exit_decision(p, self.mkt(2.1), 600, cfg())
        self.assertEqual(acts[0][:2], ("trade", 0.5))
        self.assertEqual(p.ladder_done, 1)

    def test_breakeven(self):
        p = self.pos()
        exit_decision(p, self.mkt(1.4), 60, cfg())
        acts = exit_decision(p, self.mkt(0.99), 120, cfg())
        self.assertIn("breakeven", acts[0][2])

    def test_no_momentum(self):
        acts = exit_decision(self.pos(), self.mkt(1.02), 26 * 60, cfg())
        self.assertIn("no momentum", acts[0][2])

    def test_leader_sold(self):
        acts = exit_decision(self.pos(), self.mkt(1.1, leader_sold_fraction=1.0), 60, cfg())
        self.assertEqual(acts[0][:2], ("all", 1.0))

    def test_leader_partial_sell_is_mirrored(self):
        acts = exit_decision(self.pos(), self.mkt(1.1, leader_sold_fraction=0.4), 60, cfg())
        self.assertEqual(acts[0][:2], ("all", 0.4))

    def test_smart_sellers_exit(self):
        acts = exit_decision(self.pos(), self.mkt(1.1, smart_sellers=2), 60, cfg())
        self.assertIn("smart wallets", acts[0][2])

    def test_revival_profile_tighter_stop(self):
        p = self.pos()
        p.profile = "revival"
        acts = exit_decision(p, self.mkt(0.79), 60, cfg())
        self.assertIn("stop-loss", acts[0][2])

    def test_moonshot_profile_wide_stop(self):
        p = self.pos()
        p.profile = "moonshot"
        self.assertEqual(exit_decision(p, self.mkt(0.6), 60, cfg()), [])


class TestSignals(unittest.TestCase):
    def test_leader_alone_not_enough_for_max_probability(self):
        c = cfg()
        book, sb = SignalBook(c["weights"]), Scoreboard()
        book.add("M", "leader_buy", "L1", now=1)
        self.assertTrue(book.can_trigger("M", sb))
        self.assertLess(book.confidence("M", sb), c["min_confidence"])

    def test_social_points_capped(self):
        book, sb = SignalBook({"social": 25}, social_cap=50), Scoreboard()
        for i in range(5):
            book.add("M", "social", f"reddit:u{i}", now=1)
        self.assertEqual(book.confidence("M", sb), 50)

    def test_elite_counts_twice_and_never_muted(self):
        book, sb = SignalBook({"leader_buy": 50}), Scoreboard()
        book.add("M", "leader_buy", "L1", now=1, elite=True)
        sb._rec("leader_buy:L1")["muted"] = "test"
        self.assertEqual(book.strong_sources("M", sb), 2)
        self.assertTrue(book.fast_lane("M", sb))

    def test_trending_alone_is_not_strong(self):
        book, sb = SignalBook({"trending": 10}), Scoreboard()
        book.add("M", "trending", "g", now=1)
        self.assertFalse(book.can_trigger("M", sb))


class TestSwapParse(unittest.TestCase):
    def tx(self, sol_pre, sol_post, tok_pre, tok_post):
        return {"blockTime": 1, "meta": {"err": None, "preBalances": [sol_pre], "postBalances": [sol_post],
                                         "preTokenBalances": [{"owner": "W", "mint": "M", "uiTokenAmount": {"amount": str(tok_pre)}}],
                                         "postTokenBalances": [{"owner": "W", "mint": "M", "uiTokenAmount": {"amount": str(tok_post)}}]},
                "transaction": {"message": {"accountKeys": [{"pubkey": "W"}]}}}

    def test_buy(self):
        self.assertEqual(token_buys_in_tx(self.tx(2e9, 1.5e9, 0, 900), "W"), [{"mint": "M", "sol_spent": 0.5}])

    def test_sell(self):
        r = token_sells_in_tx(self.tx(1e9, 1.8e9, 900, 0), "W")
        self.assertEqual(r[0]["mint"], "M")
        self.assertEqual(r[0]["raw_sold"], 900)

    def test_failed_tx_ignored(self):
        t = self.tx(2e9, 1.5e9, 0, 900)
        t["meta"]["err"] = {"x": 1}
        self.assertEqual(token_buys_in_tx(t, "W"), [])


if __name__ == "__main__":
    unittest.main()
