"""Runs the whole bot against the fake market (no internet)."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "sim"))

import simulate  # noqa: E402
from fake_market import Token  # noqa: E402


class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bot, cls.tg, cls.store, cls.mkt = simulate.run(hours=8)
        cls.trades = {r["symbol"]: r for r in cls.store.read_csv("trades.csv")}
        cls.rejects = {r["features"].get("symbol"): r["reason"]
                       for r in cls.store.read_jsonl("shadow.jsonl") if r["decision"] == "rejected"}

    def test_runner_bought_and_profitable(self):
        self.assertIn("RUNNER", self.trades)
        self.assertGreater(float(self.trades["RUNNER"]["pnl_sol"]), 0.5)

    def test_unsafe_tokens_never_bought(self):
        for sym in ("HONEY", "TAXED", "PRINTER", "WHALEY"):
            self.assertNotIn(sym, self.trades, sym)
            self.assertIn(sym, self.rejects, sym)
        self.assertIn("HONEYPOT", self.rejects["HONEY"])
        self.assertIn("transfer fee", self.rejects["TAXED"])
        self.assertIn("mint authority", self.rejects["PRINTER"])

    def test_no_open_positions_left(self):
        self.assertEqual(self.bot.positions, {})

    def test_state_saved(self):
        self.assertTrue(os.path.exists(os.path.join(self.store.dir, "state.json")))

    def test_rug_exit(self):
        p = 0.0001
        orig = simulate.scenario
        simulate.scenario = lambda: ([Token("RUGmint", "RUGGY", [(0, p), (10, 1.4 * p), (19, 1.5 * p)], rug_at=20)],
                                     [(5, "RUGmint", 1.5)])
        try:
            bot, tg, store, mkt = simulate.run(hours=1)
        finally:
            simulate.scenario = orig
        rows = store.read_csv("trades.csv")
        self.assertEqual(len(rows), 1)
        self.assertTrue(any("liquidity pulled" in m or "rug" in m.lower() for m in tg.msgs), tg.msgs)


if __name__ == "__main__":
    unittest.main()
