"""Paper trader: pretends to buy and sell using real Jupiter *quotes* only.

A fill happens only when Jupiter gives a quote (with paper_slippage_bps taken off and the
fee added). No quote means no fill: a buy is skipped, and a sell is retried next loop.
After sell_fail_writeoff failed sells in a row the position is written off at zero.
This build cannot trade for real: no signing code, no wallet, no private key.
"""
from .sources import SOL_MINT


class PaperTrader:
    def __init__(self, cfg, jupiter):
        self.cfg = cfg
        self.jup = jupiter

    def _quote(self, a, b, amount):
        try:
            return self.jup.quote(a, b, int(amount), slippage_bps=self.cfg["paper_slippage_bps"])
        except Exception:
            return None

    def _cut(self, raw):
        return int(raw * (1 - self.cfg["paper_slippage_bps"] / 10000))

    def buy(self, mint, size_sol):
        """Returns (tokens_raw, cost_sol) or (0, 0) when there is no quote."""
        q = self._quote(SOL_MINT, mint, size_sol * 1e9)
        if not q or q["out"] <= 0:
            return 0, 0.0
        return self._cut(q["out"]), size_sol + self.cfg["paper_fee_sol"]

    def sell(self, mint, raw):
        """Returns SOL received, or None when there is no quote (sell failed)."""
        if raw <= 0:
            return 0.0
        q = self._quote(mint, SOL_MINT, raw)
        if not q or q["out"] <= 0:
            return None
        return max(self._cut(q["out"]) / 1e9 - self.cfg["paper_fee_sol"], 0.0)
