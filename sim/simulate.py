#!/usr/bin/env python3
"""Run the whole bot for 8 pretend hours on a fake market and print what happened.

  python sim/simulate.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "sim"))

from copybot import config, stats  # noqa: E402
from copybot.bot import Bot, make_clients  # noqa: E402
from copybot.store import Store, setup_logging  # noqa: E402
from fake_market import T22, FakeMarket, Token  # noqa: E402

LEADER = "LeaderWa11et1111111111111111111111111111111"


class NoteTg:
    enabled = False

    def __init__(self):
        self.msgs = []

    def send(self, text):
        self.msgs.append(text)

    def commands(self):
        return []


def scenario():
    p = 0.0001
    tokens = [
        Token("RUNNERmint", "RUNNER", [(0, p), (6, p), (40, 2.2 * p), (100, 6 * p), (200, 26 * p), (260, 60 * p), (420, 8 * p)]),
        Token("RUGmint", "RUGGY", [(0, p), (20, 1.3 * p), (45, 1.1 * p)], rug_at=50),
        Token("HONEYmint", "HONEY", [(0, p), (400, 3 * p)], honeypot=True),
        Token("FEEmint", "TAXED", [(0, p), (400, 3 * p)], program=T22, extensions=[
            {"extension": "transferFeeConfig", "state": {"newerTransferFee": {"transferFeeBasisPoints": 500}}}]),
        Token("MINTmint", "PRINTER", [(0, p), (400, 3 * p)], mint_auth="SomeDev111"),
        Token("WHALEmint", "WHALEY", [(0, p), (400, 3 * p)], top1=25),
        Token("DUDmint", "DUD", [(0, p), (480, 1.02 * p)]),
    ]
    buys = [(5, "RUNNERmint", 2.0), (12, "RUGmint", 1.5), (14, "HONEYmint", 1.0), (16, "FEEmint", 1.0),
            (18, "MINTmint", 1.0), (20, "WHALEmint", 1.0), (22, "DUDmint", 1.0)]
    return tokens, buys


def run(hours=8, quiet=True):
    tokens, buys = scenario()
    mkt = FakeMarket(tokens, LEADER, buys)
    tmp = tempfile.mkdtemp(prefix="dm-sim-")
    cfg = config.load(None, env_path="/nonexistent")
    cfg["data_dir"] = tmp   # default preset: max_probability
    if not quiet:
        setup_logging(tmp)
    store = Store(tmp)
    store.save("leaders.json", {LEADER: {"manual": True, "elite": True, "pnl_sol": 400, "closed": 20, "five_x": 4}})
    tg = NoteTg()
    bot = Bot(cfg, clients=make_clients(cfg, http=mkt), clock=mkt.clock, telegram=tg, store=store)
    steps = int(hours * 3600 / 10)
    for _ in range(steps):
        bot.step()
        mkt.now += 10
    return bot, tg, store, mkt


if __name__ == "__main__":
    bot, tg, store, mkt = run(quiet=True)
    print("\n".join(m for m in tg.msgs))
    print("\n=== RESULT (paper, fake market) ===")
    rows = store.read_csv("trades.csv")
    print(stats.fmt(stats.summary(rows)))
    print("Cash left:", round(bot.cash, 4), "SOL (started with", bot.cfg["budget_sol"], ")")
    print("Rejected:")
    seen = {}
    for r in store.read_jsonl("shadow.jsonl"):
        if r["decision"] == "rejected":
            seen.setdefault((r["features"].get("symbol"), r["reason"]), 0)
            seen[(r["features"].get("symbol"), r["reason"])] += 1
    for (sym, why), n in seen.items():
        print(f"  {sym} -> {why}  (x{n})")
