"""A pretend Solana market that answers the same URLs the bot calls.
Used by the tests and by `python sim/simulate.py` to run the whole bot end to end
without internet. Prices follow scripted paths (a runner, a rug, a dud)."""
import time
import urllib.parse

SOL = "So11111111111111111111111111111111111111112"
T22 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
SPL = "TokenkegQfeZyiNwAJbNTGh8w8DsBpSqf5WQd3vjZnCh"


class Token:
    def __init__(self, mint, symbol, path, *, program=SPL, extensions=None, mint_auth=None,
                 honeypot=False, liq=60000, rug_at=None, top1=3.0, decimals=6, supply=1_000_000_000):
        self.mint, self.symbol, self.path = mint, symbol, path      # path: list of (minute, usd_price)
        self.program, self.extensions, self.mint_auth = program, extensions or [], mint_auth
        self.honeypot, self.liq, self.rug_at, self.top1 = honeypot, liq, rug_at, top1
        self.decimals, self.supply = decimals, supply * 10 ** decimals

    def price(self, minute):
        pts = self.path
        if minute <= pts[0][0]:
            return pts[0][1]
        for (m0, p0), (m1, p1) in zip(pts, pts[1:]):
            if m0 <= minute <= m1:
                return p0 + (p1 - p0) * (minute - m0) / (m1 - m0)
        return pts[-1][1]


class FakeMarket:
    def __init__(self, tokens, leader, leader_buys, start=None):
        self.t0 = start or time.time()
        self.now = self.t0
        self.tokens = {t.mint: t for t in tokens}
        self.leader = leader
        self.leader_buys = leader_buys           # list of (minute, mint, sol)
        self.sol_usd = 150.0
        self.calls = []
        self.holders = 1500
        self.reddit_posts = []

    def clock(self):
        return self.now

    def minute(self):
        return (self.now - self.t0) / 60

    # --------------------------------------------------- helpers
    def _pair(self, t):
        m = self.minute()
        p = t.price(m)
        p5 = t.price(m - 5)
        p60 = t.price(m - 60)
        liq = 500 if (t.rug_at is not None and m >= t.rug_at) else t.liq
        return {
            "chainId": "solana", "dexId": "raydium", "pairAddress": "POOL" + t.mint,
            "baseToken": {"address": t.mint, "symbol": t.symbol, "name": t.symbol},
            "quoteToken": {"address": SOL},
            "priceUsd": str(p), "priceNative": str(p / self.sol_usd),
            "liquidity": {"usd": liq}, "marketCap": p * 1e9, "fdv": p * 1e9,
            "pairCreatedAt": (self.t0 - 3 * 3600) * 1000,
            "priceChange": {"m5": (p / p5 - 1) * 100 if p5 else 0, "h1": (p / p60 - 1) * 100 if p60 else 0},
            "volume": {"m5": 4000, "h1": 30000, "h24": 300000},
            "txns": {"m5": {"buys": 40, "sells": 20}, "h1": {"buys": 400, "sells": 250}},
            "info": {"websites": [{"url": "https://example.org"}]},
        }

    # --------------------------------------------------- HTTP surface
    def get(self, url):
        self.calls.append(url)
        u = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if "dexscreener" in u.netloc:
            if "/search" in u.path:
                return {"pairs": []}
            mints = u.path.rsplit("/", 1)[-1].split(",")
            out = []
            for mnt in mints:
                if mnt == SOL:
                    out.append({"baseToken": {"address": SOL, "symbol": "SOL"}, "priceUsd": str(self.sol_usd),
                                "liquidity": {"usd": 1e8}, "pairAddress": "SOLPOOL"})
                elif mnt in self.tokens:
                    t = self.tokens[mnt]
                    if t.rug_at is not None and self.minute() >= t.rug_at + 30:
                        continue
                    out.append(self._pair(t))
            return out
        if "geckoterminal" in u.netloc:
            if u.path.endswith("trending_pools"):
                return {"data": [{"attributes": {"address": "POOL" + t.mint, "name": t.symbol,
                                                 "price_change_percentage": {"h24": 50},
                                                 "transactions": {"h1": {"buys": 400, "sells": 250, "buyers": 220, "sellers": 120}},
                                                 "volume_usd": {"h1": 30000}},
                                  "relationships": {"base_token": {"data": {"id": "solana_" + t.mint}}}}
                                 for t in self.tokens.values()]}
            if "/tokens/" in u.path and u.path.endswith("/info"):
                return {"data": {"attributes": {"holders": {"count": self.holders}}}}
            return {"data": []}
        if "reddit" in u.netloc:
            return {"data": {"children": self.reddit_posts}}
        if "rugcheck" in u.netloc:
            return {"score_normalised": 10, "risks": []}
        if "jup.ag" in u.netloc:
            a, b, amt = q["inputMint"], q["outputMint"], int(q["amount"])
            if a == SOL:
                t = self.tokens[b]
                tokens = amt / 1e9 * self.sol_usd / t.price(self.minute()) * 10 ** t.decimals
                return {"outAmount": str(int(tokens * 0.99)), "priceImpactPct": "0.01", "routePlan": [{}]}
            if b == SOL and a in self.tokens:
                t = self.tokens[a]
                if t.honeypot:
                    raise _http400(url)
                if t.rug_at is not None and self.minute() >= t.rug_at:
                    sol = amt / 10 ** t.decimals * t.price(self.minute()) / self.sol_usd * 0.05
                    return {"outAmount": str(int(sol * 1e9)), "priceImpactPct": "0.9", "routePlan": [{}]}
                sol = amt / 10 ** t.decimals * t.price(self.minute()) / self.sol_usd * 0.99
                return {"outAmount": str(int(sol * 1e9)), "priceImpactPct": "0.01", "routePlan": [{}]}
            raise _http400(url)
        if "telegram" in u.netloc:
            return {"result": []}
        raise AssertionError("unexpected GET " + url)

    def post(self, url, payload):
        self.calls.append(url)
        if "telegram" in url:
            return {"ok": True}
        method, params = payload["method"], payload["params"]
        if method == "getSlot":
            return {"result": 1}
        if method == "getAccountInfo":
            t = self.tokens.get(params[0])
            if not t:
                return {"result": {"value": None}}
            return {"result": {"value": {"owner": t.program, "data": {"parsed": {"info": {
                "decimals": t.decimals, "supply": str(t.supply), "mintAuthority": t.mint_auth,
                "freezeAuthority": None, "extensions": t.extensions}}}}}}
        if method == "getTokenLargestAccounts":
            t = self.tokens[params[0]]
            accts = [{"address": "POOLACCT" + t.mint, "amount": str(int(t.supply * 0.3))}] + \
                    [{"address": f"H{i}", "amount": str(int(t.supply * t.top1 / 100 / (1 + i * 0.1)))} for i in range(19)]
            return {"result": {"value": accts}}
        if method == "getMultipleAccounts":
            return {"result": {"value": [{"data": {"parsed": {"info": {"owner": ("POOL" + a[8:]) if a.startswith("POOLACCT") else "W" + a}}}}
                                         for a in params[0]]}}
        if method == "getSignaturesForAddress":
            if params[0] != self.leader:
                return {"result": []}
            m = self.minute()
            sigs = [{"signature": f"sig{i}", "blockTime": int(self.t0 + mm * 60), "err": None}
                    for i, (mm, _, _) in enumerate(self.leader_buys) if mm <= m]
            sigs.append({"signature": "sig-old", "blockTime": int(self.t0 - 3600), "err": None})
            return {"result": list(reversed(sigs[:-1])) + [sigs[-1]]}
        if method == "getTransaction":
            sig = params[0]
            if sig == "sig-old":
                return {"result": None}
            i = int(sig[3:])
            _, mint, sol = self.leader_buys[i]
            return {"result": {"blockTime": 0, "meta": {
                "err": None, "preBalances": [int(10e9)], "postBalances": [int(10e9 - sol * 1e9)],
                "preTokenBalances": [], "postTokenBalances": [
                    {"owner": self.leader, "mint": mint, "uiTokenAmount": {"amount": "1000000000"}}]},
                "transaction": {"message": {"accountKeys": [{"pubkey": self.leader}]}}}}
        raise AssertionError("unexpected RPC " + method)


def _http400(url):
    from copybot.net import HttpError
    return HttpError(400, url, '{"errorCode":"COULD_NOT_FIND_ANY_ROUTE"}')
