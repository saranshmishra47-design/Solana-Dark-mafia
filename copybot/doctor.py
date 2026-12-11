"""Self-check (`python run.py --doctor`) and single-token check (`python run.py --check MINT`)."""
import json
import sys

from . import net, research
from .sources import SOL_MINT

USDC = "EPjFWdd5AufqSSqeM2qJ1xiEBkGkyEmEqv8WoYHoBkq"
BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"


def doctor(cfg, clients, tg):
    rows = []

    def check(name, fn, fix):
        try:
            detail = fn()
            rows.append(("OK ", name, detail))
        except Exception as e:
            rows.append(("BAD", name, f"{net.redact(e)}  -> {fix}"))

    check("Python 3.11+", lambda: sys.version.split()[0] if sys.version_info >= (3, 11) else 1 / 0,
          "Python 3.11 ya naya install karo")
    check("Solana RPC", lambda: f"slot {clients.rpc.call('getSlot', [])}",
          "RPC_URL .env mein daalo (Helius ka link). Free public RPC bahut jaldi rok deta hai")
    if "mainnet-beta.solana.com" in cfg["rpc_url"]:
        rows.append(("!  ", "RPC", "public RPC chal raha hai; leader watch ke liye Helius key lagao"))
    check("DexScreener", lambda: f"SOL ${clients.dex.pair(SOL_MINT)['price_usd']:.2f}", "internet / firewall dekho")
    check("GeckoTerminal", lambda: f"{len(clients.gecko.trending(5))} trending pools", "thodi der baad dobara chalao")
    check("RugCheck", lambda: f"BONK score {clients.rugcheck.summary(BONK)['score']}", "thodi der baad dobara")
    check("Jupiter quote", lambda: f"0.1 SOL = {clients.jupiter.quote(SOL_MINT, USDC, 10**8)['out'] / 1e6:.2f} USDC",
          "jupiter_quote_url config.toml mein dekho")
    check("Gecko holders", lambda: f"BONK holders {clients.gecko.token_info(BONK)['holders']}",
          "thodi der baad dobara (research lane isse holder count leta hai)")
    check("Reddit", lambda: f"{len(clients.reddit.new_posts(cfg['reddit_subs'][0], 5))} naye posts", "Reddit kabhi kabhi rokta hai; bot iske bina bhi chalta hai")
    if cfg.get("anthropic_key"):
        rows.append(("OK ", "AI analyst", f"key mili, roz ka budget ${cfg['ai_daily_budget_usd']}"))
    else:
        rows.append(("!  ", "AI analyst", "ANTHROPIC_API_KEY khaali: bot bina AI ke rules se chalega (theek hai)"))
    check("Token-2022 read", lambda: clients.rpc.mint_info(BONK)["program"][:8] + "…", "RPC theek karo")
    if tg.enabled:
        check("Telegram", lambda: tg.http.get(tg._url("getMe"))["result"]["username"],
              "TGBOT_TOKEN galat hai; BotFather se dobara copy karo")
    else:
        rows.append(("!  ", "Telegram", "TGBOT_TOKEN / TGBOT_CHAT_ID khaali: alerts sirf bot.log mein aayenge"))
    for s, n, d in rows:
        print(f"[{s}] {n:16} {d}")
    return all(s != "BAD" for s, _, _ in rows)


def check_token(cfg, clients, mint):
    pair = clients.dex.pair(mint)
    print("DexScreener pair:", json.dumps(pair, indent=1, default=str))
    v = research.evaluate(mint, pair, clients, cfg, cfg["base_size_sol"])
    print("\nFeatures:", json.dumps(v.features, indent=1, default=str))
    print("\nNATEEJA:", "PASS - bot ise khareed sakta hai" if v.ok else f"REJECT - {v.reason}")
    return v
