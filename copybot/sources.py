"""Read-only market data clients. Each returns plain dicts in one shape, so the
rest of the bot never touches raw API fields. Every client takes `http` (an
object with get(url) and post(url, payload)) so tests and the simulator can
swap in fake data.

Field names follow the public docs of each API. `python run.py --check MINT`
prints what each one returns, so a field that changed shows up at once.
"""
import time
import urllib.parse

from . import net

SOL_MINT = "So11111111111111111111111111111111111111112"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
BURN_OWNERS = {"1nc1nerator11111111111111111111111111111111"}
# Wallets that hold pool liquidity, not a person's tokens (excluded from holder concentration).
POOL_AUTHORITIES = {
    "5Q544fKrFoe6tsEbD7S8EmxGTJYAKtTVhAW5Q5pge4j1",  # Raydium AMM v4 authority
    "GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL",  # Raydium CPMM authority
}


class Http:
    def get(self, url):
        return net.get(url)

    def post(self, url, payload):
        return net.post(url, payload)


def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- DexScreener
BONDING_DEXES = {"pumpfun", "moonshot", "launchlab", "boop", "believe"}


class DexScreener:
    def __init__(self, base, http):
        self.base = base.rstrip("/")
        self.http = http

    def pairs(self, mints):
        """Best (most liquid) Solana pair per mint -> {mint: pair dict}."""
        out = {}
        mints = [m for m in mints if m]
        for i in range(0, len(mints), 30):
            chunk = ",".join(mints[i:i + 30])
            data = self.http.get(f"{self.base}/tokens/v1/solana/{chunk}") or []
            if isinstance(data, dict):          # older shape: {"pairs": [...]}
                data = data.get("pairs") or []
            for p in data:
                pair = self._parse(p)
                m = pair["mint"]
                if m and (m not in out or pair["liquidity_usd"] > out[m]["liquidity_usd"]):
                    out[m] = pair
        return out

    def pair(self, mint):
        return self.pairs([mint]).get(mint)

    def search(self, query):
        """Solana pairs matching a symbol or name (used by the copycat check)."""
        q = urllib.parse.quote(query)
        data = self.http.get(f"{self.base}/latest/dex/search?q={q}") or {}
        return [self._parse(p) for p in (data.get("pairs") or []) if p.get("chainId", "solana") == "solana"]

    @staticmethod
    def _parse(p):
        base = p.get("baseToken") or {}
        quote = p.get("quoteToken") or {}
        info = p.get("info") or {}
        txns = p.get("txns") or {}
        vol = p.get("volume") or {}
        chg = p.get("priceChange") or {}
        liq = p.get("liquidity") or {}
        created = p.get("pairCreatedAt")
        age_min = (time.time() * 1000 - created) / 60000 if created else None
        return {
            "mint": base.get("address", ""),
            "symbol": base.get("symbol", "?"),
            "name": base.get("name", ""),
            "pair_address": p.get("pairAddress", ""),
            "dex": p.get("dexId", ""),
            "quote_mint": quote.get("address", ""),
            "price_usd": _f(p.get("priceUsd")),
            "price_native": _f(p.get("priceNative")),
            "liquidity_usd": _f(liq.get("usd")),
            "mcap_usd": _f(p.get("marketCap") or p.get("fdv")),
            "age_min": age_min,
            "chg_m5": _f(chg.get("m5")), "chg_h1": _f(chg.get("h1")), "chg_h24": _f(chg.get("h24")),
            "vol_m5": _f(vol.get("m5")), "vol_h1": _f(vol.get("h1")), "vol_h24": _f(vol.get("h24")),
            "buys_m5": int(_f((txns.get("m5") or {}).get("buys"))),
            "sells_m5": int(_f((txns.get("m5") or {}).get("sells"))),
            "buys_h1": int(_f((txns.get("h1") or {}).get("buys"))),
            "sells_h1": int(_f((txns.get("h1") or {}).get("sells"))),
            "has_socials": bool(info.get("socials") or info.get("websites")),
            "links": sorted({(x.get("url") or "").lower().rstrip("/") for x in
                             (info.get("socials") or []) + (info.get("websites") or []) if x.get("url")}),
            "bonding_curve": p.get("dexId", "") in BONDING_DEXES,
        }


# ---------------------------------------------------------------- GeckoTerminal
class Gecko:
    def __init__(self, base, http):
        self.base = base.rstrip("/")
        self.http = http

    def trending(self, top_n=20):
        data = self.http.get(f"{self.base}/networks/solana/trending_pools?page=1") or {}
        out = []
        for d in (data.get("data") or [])[:top_n]:
            a = d.get("attributes") or {}
            rel = ((d.get("relationships") or {}).get("base_token") or {}).get("data") or {}
            mint = (rel.get("id") or "").split("_", 1)[-1]
            tx_h1 = ((a.get("transactions") or {}).get("h1")) or {}
            out.append({
                "pool": a.get("address", ""),
                "mint": mint,
                "name": a.get("name", ""),
                "chg_h24": _f((a.get("price_change_percentage") or {}).get("h24")),
                "buyers_h1": int(_f(tx_h1.get("buyers"))),
                "sellers_h1": int(_f(tx_h1.get("sellers"))),
                "buys_h1": int(_f(tx_h1.get("buys"))),
                "sells_h1": int(_f(tx_h1.get("sells"))),
                "vol_h1": _f((a.get("volume_usd") or {}).get("h1")),
            })
        return out

    def big_buys(self, pool, min_usd):
        q = urllib.parse.urlencode({"trade_volume_in_usd_greater_than": int(min_usd)})
        data = self.http.get(f"{self.base}/networks/solana/pools/{pool}/trades?{q}") or {}
        out = []
        for d in data.get("data") or []:
            a = d.get("attributes") or {}
            if a.get("kind") != "buy":
                continue
            out.append({
                "wallet": a.get("tx_from_address", ""),
                "usd": _f(a.get("volume_in_usd")),
                "tx": a.get("tx_hash", ""),
                "time": a.get("block_timestamp", ""),
            })
        return out


    def trades(self, pool, min_usd=0):
        """Recent trades of a pool (both sides): [{wallet, usd, kind, tx, time}]."""
        q = urllib.parse.urlencode({"trade_volume_in_usd_greater_than": int(min_usd)})
        data = self.http.get(f"{self.base}/networks/solana/pools/{pool}/trades?{q}") or {}
        out = []
        for d in data.get("data") or []:
            a = d.get("attributes") or {}
            out.append({"wallet": a.get("tx_from_address", ""), "usd": _f(a.get("volume_in_usd")),
                        "kind": a.get("kind", ""), "tx": a.get("tx_hash", ""), "time": a.get("block_timestamp", "")})
        return out

    def ohlcv(self, pool, timeframe="minute", aggregate=15, limit=200, before_ts=None):
        """Candles oldest first: [[ts, open, high, low, close, volume_usd], ...]."""
        params = {"aggregate": aggregate, "limit": limit, "currency": "usd"}
        if before_ts:
            params["before_timestamp"] = int(before_ts)
        q = urllib.parse.urlencode(params)
        data = self.http.get(f"{self.base}/networks/solana/pools/{pool}/ohlcv/{timeframe}?{q}") or {}
        rows = (((data.get("data") or {}).get("attributes") or {}).get("ohlcv_list")) or []
        out = []
        for r in rows:
            if isinstance(r, (list, tuple)) and len(r) >= 6:
                out.append([int(_f(r[0])), _f(r[1]), _f(r[2]), _f(r[3]), _f(r[4]), _f(r[5])])
        out.sort(key=lambda r: r[0])
        return out


    def token_info(self, mint):
        """Holder count from GeckoTerminal token info (None when it does not say)."""
        data = self.http.get(f"{self.base}/networks/solana/tokens/{mint}/info") or {}
        a = (data.get("data") or {}).get("attributes") or {}
        h = a.get("holders") or {}
        cnt = h.get("count")
        return {"holders": int(cnt) if isinstance(cnt, (int, float)) else None}


# ---------------------------------------------------------------- Reddit (public JSON, no key)
class Reddit:
    def __init__(self, base, http):
        self.base = base.rstrip("/")
        self.http = http

    def new_posts(self, sub, limit=50):
        d = self.http.get(f"{self.base}/r/{sub}/new.json?limit={int(limit)}") or {}
        out = []
        for c in ((d.get("data") or {}).get("children") or []):
            p = c.get("data") or {}
            out.append({"id": p.get("id", ""), "author": p.get("author", ""), "created": _f(p.get("created_utc")),
                        "text": f"{p.get('title', '')} {p.get('selftext', '')}"[:2000], "sub": sub})
        return out


# ---------------------------------------------------------------- RugCheck
class RugCheck:
    def __init__(self, base, http):
        self.base = base.rstrip("/")
        self.http = http

    def summary(self, mint):
        d = self.http.get(f"{self.base}/v1/tokens/{mint}/report/summary") or {}
        risks = d.get("risks") or []
        return {
            "score": _f(d.get("score_normalised", d.get("score")), 100.0),
            "danger": [r.get("name", "") for r in risks if (r.get("level") or "").lower() == "danger"],
            "warnings": [r.get("name", "") for r in risks if (r.get("level") or "").lower() == "warn"],
        }


# ---------------------------------------------------------------- Jupiter (quote only)
class Jupiter:
    """Only asks for a price quote. It never builds, signs or sends a swap."""

    def __init__(self, quote_url, http):
        self.url = quote_url
        self.http = http

    def quote(self, in_mint, out_mint, amount_raw, slippage_bps=500):
        q = urllib.parse.urlencode({
            "inputMint": in_mint, "outputMint": out_mint,
            "amount": int(amount_raw), "slippageBps": slippage_bps,
        })
        try:
            d = self.http.get(f"{self.url}?{q}") or {}
        except net.HttpError as e:
            if e.status == 400:              # COULD_NOT_FIND_ANY_ROUTE and friends
                return None
            raise
        if not d.get("outAmount") or not d.get("routePlan"):
            return None
        return {"out": int(_f(d.get("outAmount"))), "impact_pct": _f(d.get("priceImpactPct")) * 100}


# ---------------------------------------------------------------- Solana RPC
class Rpc:
    def __init__(self, url, http):
        self.url = url
        self.http = http
        self._id = 0

    def call(self, method, params):
        self._id += 1
        d = self.http.post(self.url, {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}) or {}
        if d.get("error"):
            raise net.HttpError(0, self.url, str(d["error"])[:200])
        return d.get("result")

    def mint_info(self, mint):
        r = self.call("getAccountInfo", [mint, {"encoding": "jsonParsed"}]) or {}
        v = r.get("value") or {}
        info = ((v.get("data") or {}).get("parsed") or {}).get("info") or {}
        return {
            "program": v.get("owner", ""),
            "decimals": int(info["decimals"]) if isinstance(info.get("decimals"), (int, float)) else None,
            "supply": int(_f(info.get("supply"))),
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "extensions": info.get("extensions") or [],
            "found": bool(v),
        }

    def largest_holders(self, mint):
        """Top token accounts with their owner wallet: [{owner, amount}]."""
        r = self.call("getTokenLargestAccounts", [mint]) or {}
        accts = r.get("value") or []
        addrs = [a.get("address") for a in accts if a.get("address")]
        owners = {}
        if addrs:
            m = self.call("getMultipleAccounts", [addrs, {"encoding": "jsonParsed"}]) or {}
            for addr, v in zip(addrs, m.get("value") or []):
                info = (((v or {}).get("data") or {}).get("parsed") or {}).get("info") or {}
                owners[addr] = info.get("owner", "")
        return [{"owner": owners.get(a.get("address"), ""), "amount": int(_f(a.get("amount")))} for a in accts]

    def signatures(self, wallet, limit=10, before=None):
        opts = {"limit": limit}
        if before:
            opts["before"] = before
        return self.call("getSignaturesForAddress", [wallet, opts]) or []

    def oldest_signatures(self, address, max_pages=20, page=1000):
        """Walk back to the first transactions of an address. Returns (oldest page, total seen),
        or (None, total) when the history is longer than max_pages * page."""
        before, total, last = None, 0, []
        for _ in range(max_pages):
            sigs = self.signatures(address, page, before)
            if not sigs:
                return last, total
            total += len(sigs)
            last = sigs
            if len(sigs) < page:
                return sigs, total
            before = sigs[-1].get("signature")
        return None, total

    def transaction(self, sig):
        return self.call("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])


def swap_deltas(tx, wallet):
    """How one parsed transaction changed `wallet`: SOL change (incl. wrapped SOL)
    and raw token amount change per mint. None if the tx failed or is unreadable."""
    if not tx or (tx.get("meta") or {}).get("err"):
        return None
    meta = tx.get("meta") or {}
    keys = ((tx.get("transaction") or {}).get("message") or {}).get("accountKeys") or []
    keys = [k.get("pubkey") if isinstance(k, dict) else k for k in keys]
    sol = 0.0
    if wallet in keys:
        i = keys.index(wallet)
        pre, post = meta.get("preBalances") or [], meta.get("postBalances") or []
        if i < len(pre) and i < len(post):
            sol = (post[i] - pre[i]) / 1e9

    def bal(rows):
        out = {}
        for b in rows or []:
            if b.get("owner") == wallet:
                amt = _f((b.get("uiTokenAmount") or {}).get("amount"))
                out[b.get("mint")] = out.get(b.get("mint"), 0) + amt
        return out

    pre_t, post_t = bal(meta.get("preTokenBalances")), bal(meta.get("postTokenBalances"))
    tokens = {}
    for m in set(pre_t) | set(post_t):
        d = post_t.get(m, 0) - pre_t.get(m, 0)
        if m == SOL_MINT:
            sol += d / 1e9
        elif d:
            tokens[m] = d
    return {"sol": sol, "tokens": tokens, "time": tx.get("blockTime")}


def tx_signer(tx):
    keys = ((tx or {}).get("transaction") or {}).get("message", {}).get("accountKeys") or []
    if not keys:
        return ""
    k = keys[0]
    return k.get("pubkey", "") if isinstance(k, dict) else k


def sol_transfers(tx):
    """Plain SOL transfers in a parsed tx: [{"from", "to", "sol"}] (System program transfers)."""
    out = []
    if not tx or (tx.get("meta") or {}).get("err"):
        return out
    ins = list(((tx.get("transaction") or {}).get("message") or {}).get("instructions") or [])
    for inner in (tx.get("meta") or {}).get("innerInstructions") or []:
        ins += inner.get("instructions") or []
    for i in ins:
        p = i.get("parsed") if isinstance(i, dict) else None
        if not isinstance(p, dict) or i.get("program") != "system":
            continue
        if p.get("type") in ("transfer", "transferWithSeed"):
            info = p.get("info") or {}
            out.append({"from": info.get("source", ""), "to": info.get("destination", ""),
                        "sol": _f(info.get("lamports")) / 1e9})
    return out


def token_buys_in_tx(tx, wallet):
    """Tokens `wallet` bought in this tx: [{"mint", "sol_spent"}]."""
    d = swap_deltas(tx, wallet)
    if not d or d["sol"] > -0.01:
        return []
    return [{"mint": m, "sol_spent": round(-d["sol"], 4)} for m, amt in d["tokens"].items() if amt > 0]


def token_sells_in_tx(tx, wallet):
    """Tokens `wallet` sold in this tx: [{"mint", "sol_got", "raw_sold", "fraction"}].
    fraction = share of the wallet's holding of that token sold in this tx."""
    d = swap_deltas(tx, wallet)
    if not d or d["sol"] < 0.005:
        return []
    pre = {}
    for b in ((tx.get("meta") or {}).get("preTokenBalances") or []):
        if b.get("owner") == wallet:
            pre[b.get("mint")] = pre.get(b.get("mint"), 0) + _f((b.get("uiTokenAmount") or {}).get("amount"))
    out = []
    for m, amt in d["tokens"].items():
        if amt < 0:
            held = pre.get(m) or -amt
            out.append({"mint": m, "sol_got": round(d["sol"], 4), "raw_sold": -amt,
                        "fraction": max(0.0, min(1.0, -amt / held)) if held else 1.0})
    return out
