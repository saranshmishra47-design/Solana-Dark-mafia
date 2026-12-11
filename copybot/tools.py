"""v1-paper command-line tools: backup / restore / safety / readiness / backtest / report / dashboard."""
import html
import json
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile

from . import net, stats
from .brain import Brain
from .moi import Moi
from .sources import SOL_MINT
from .store import Store

PKG = os.path.dirname(os.path.abspath(__file__))
FORBIDDEN = [r"\bKeypair\b", r"\bsolders\b", r"sign_transaction", r"signTransaction", r"b58decode",
             r"from_seed", r"mnemonic", r"VersionedTransaction", r"\bnacl\b", r"ed25519"]


# ---------------------------------------------------------------- backup / restore
def backup(data_dir, out_dir="backups", tag=""):
    os.makedirs(out_dir, exist_ok=True)
    name = os.path.join(out_dir, time.strftime("darkmafia-%Y%m%d-%H%M%S") + tag + ".zip")
    with zipfile.ZipFile(name, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(data_dir):
            for f in files:
                if f == "STOP" or f.endswith(".log"):
                    continue
                p = os.path.join(root, f)
                z.write(p, os.path.relpath(p, data_dir))
    return name


def restore(zip_path, data_dir):
    with zipfile.ZipFile(zip_path) as z:
        for n in z.namelist():                     # refuse paths that leave the data folder
            if n.startswith("/") or ".." in n.split("/"):
                raise ValueError(f"unsafe path in backup: {n}")
        tmp = tempfile.mkdtemp(prefix="dm-restore-")
        z.extractall(tmp)
    if os.path.exists(os.path.join(tmp, "state.json")):          # backup must hold a readable state
        with open(os.path.join(tmp, "state.json"), encoding="utf-8") as f:
            json.load(f)
    safety_copy = backup(data_dir, tag="-before-restore") if os.path.isdir(data_dir) else ""
    if os.path.isdir(data_dir):
        shutil.rmtree(data_dir)
    shutil.move(tmp, data_dir)
    return safety_copy


# ---------------------------------------------------------------- safety scan
def safety_scan():
    """Proves the build is paper-only: no signing code, and the paper lock blocks every send."""
    rows = []
    hits = []
    for root, _, files in os.walk(PKG):
        for f in files:
            if not f.endswith(".py") or f == "tools.py":
                continue
            text = open(os.path.join(root, f), encoding="utf-8").read()
            for pat in FORBIDDEN:
                if re.search(pat, text):
                    hits.append(f"{f}: {pat}")
    rows.append(("OK " if not hits else "BAD", "no signing / wallet code", ", ".join(hits) or "none found"))
    blocked = 0
    tests = [("https://api.jup.ag/swap/v1/swap", {}), ("https://lite-api.jup.ag/ultra/v1/execute", {}),
             ("https://mainnet.block-engine.jito.wtf/api/v1/bundles", {}),
             ("https://rpc.example", {"method": "sendTransaction"}), ("https://rpc.example", {"method": "sendBundle"})]
    for url, body in tests:
        try:
            net.paper_lock(url, body)
        except net.PaperLockError:
            blocked += 1
    rows.append(("OK " if blocked == len(tests) else "BAD", "paper lock", f"{blocked}/{len(tests)} send routes blocked"))
    env_key = any(os.path.exists(p) and re.search(r"^\s*(PRIVATE_KEY|SEED|MNEMONIC)\s*=\s*\S",
                                                  open(p, encoding="utf-8").read(), re.M | re.I)
                  for p in (".env",))
    rows.append(("BAD" if env_key else "OK ", ".env has no wallet key", "a key was found: delete that line" if env_key else "clean"))
    return rows


# ---------------------------------------------------------------- readiness
def readiness(cfg, clients, tg):
    rows = []

    def chk(name, fn, critical=True):
        try:
            rows.append(("OK ", name, str(fn())))
        except Exception as e:
            rows.append(("BAD" if critical else "!  ", name, net.redact(e)[:160]))

    def need(cond, msg):
        if not cond:
            raise RuntimeError(msg)
        return "ok"

    chk("1 Python 3.11+", lambda: need(sys.version_info >= (3, 11), "Python 3.11+ chahiye"))
    chk("2 mode = paper", lambda: need(cfg["mode"] == "paper", "mode paper nahi hai"))
    for s, n, d in safety_scan():
        chk("3-5 " + n, lambda s=s, d=d: need(s.strip() == "OK", d))
    chk("6 preset", lambda: cfg["preset"])
    def writable():
        os.makedirs(cfg["data_dir"], exist_ok=True)
        p = os.path.join(cfg["data_dir"], ".w")
        open(p, "w").write("x")
        os.remove(p)
        return cfg["data_dir"]
    chk("7 data folder writable", writable)
    chk("8 state file readable", lambda: len(Store(cfg["data_dir"]).load("state.json", {}, critical=True).get("positions", {})))
    chk("9 Solana RPC", lambda: f"slot {clients.rpc.call('getSlot', [])}")
    chk("10 DexScreener", lambda: f"SOL ${clients.dex.pair(SOL_MINT)['price_usd']:.2f}")
    chk("11 GeckoTerminal", lambda: need(len(clients.gecko.trending(5)) > 0, "no trending pools"))
    chk("12 Jupiter quote", lambda: need(clients.jupiter.quote(SOL_MINT, "EPjFWdd5AufqSSqeM2qJ1xiEBkGkyEmEqv8WoYHoBkq",
                                                               10**8) is not None, "no quote"))
    chk("13 RugCheck", lambda: clients.rugcheck.summary("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263")["score"], False)
    chk("14 Telegram", lambda: need(tg.enabled, "TGBOT_TOKEN / TGBOT_CHAT_ID khaali (alerts sirf log mein)"), False)
    ready = all(s != "BAD" for s, _, _ in rows)
    return rows, ready


def print_rows(rows):
    for s, n, d in rows:
        print(f"[{s}] {n:32} {d}")


# ---------------------------------------------------------------- backtest (exit variants on MOI paths)
VARIANTS = {
    "A stop 30 / tp 2x": (0.70, 2.0), "B stop 25 / tp 2x": (0.75, 2.0), "C stop 30 / tp 3x": (0.70, 3.0),
    "D stop 40 / tp 5x": (0.60, 5.0), "E stop 20 / tp 1.6x": (0.80, 1.6),
}


# rejected for safety: these could not be sold or were scams, so they are never "missed chances"
UNTRADEABLE = {"authority", "token2022", "sell_route", "copycat", "rugcheck", "holders", "decimals", "error"}


def backtest(data_dir, cfg):
    m = Moi(os.path.join(data_dir, "moi.sqlite"), cfg["moi_checks_min"])
    eps = [e for e in m.episodes() if e["path"]]
    out = {"episodes": len(eps)}
    for decision in ("bought", "rejected"):
        group = [e for e in eps if e["decision"] == decision and e.get("key") not in UNTRADEABLE]
        res = {}
        for name, (stop, tp) in VARIANTS.items():
            xs = [Moi.counterfactual(e["path"], stop, tp) for e in group]
            res[name] = {"n": len(xs), "avg_pct": round(sum(xs) / len(xs) * 100, 1) if xs else None,
                         "wins": sum(1 for x in xs if x > 0)}
        out[decision] = res
    return out


# ---------------------------------------------------------------- report / dashboard
def report(data_dir, cfg):
    store = Store(data_dir)
    rows = store.read_csv("trades.csv")
    s = stats.summary(rows)
    lanes = {}
    for r in rows:
        k = r.get("lane", "?")
        lanes.setdefault(k, []).append(float(r["pnl_sol"]))
    lines = ["PROJECT DARK MAFIA - PAPER REPORT", time.strftime("%Y-%m-%d %H:%M"), "", stats.fmt(s), ""]
    lines.append("Lane ke hisaab se:")
    for k, v in lanes.items():
        lines.append(f"  {k}: {len(v)} trades, {sum(v):+.4f} SOL")
    if s.get("by_reason"):
        lines.append("Exit reason:")
        for k, (n, p) in s["by_reason"].items():
            lines.append(f"  {k}: {n} trades, {p:+.4f} SOL")
    a = Moi(os.path.join(data_dir, "moi.sqlite"), cfg["moi_checks_min"]).analyse(cfg["moi_pump_pct"], cfg["moi_missed_pct"])
    lines.append(f"MOI: {a['episodes']} tokens checked, missed runners {a['false_negatives']}, bought-and-lost {a['false_positives']}")
    b = Brain(store).report()
    if b:
        lines.append("Pro Brain (shadow):")
        for k, v in b.items():
            lines.append(f"  {k}: {v['verdict']} n={v['n']} EV {v['ev']}%")
    ai = store.load("ai_budget.json", {})
    if ai:
        lines.append(f"AI kharcha ({ai.get('day')}): ${ai.get('usd', 0):.2f}, {ai.get('calls', 0)} calls")
    vers = store.read_jsonl("strategy_versions.jsonl")
    lines.append(f"Strategy versions: {len(vers) + 1}")
    text = "\n".join(lines)
    with open(os.path.join(data_dir, "report.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    return text


def dashboard(data_dir, cfg):
    store = Store(data_dir)
    rows = store.read_csv("trades.csv")
    s = stats.summary(rows)
    h = store.load("health.json", {})
    st = store.load("state.json", {})
    eq, pts = 0.0, []
    for r in rows:
        eq += float(r["pnl_sol"])
        pts.append(eq)
    w, hgt = 600, 160
    if pts:
        lo, hi = min(pts + [0]), max(pts + [0])
        span = (hi - lo) or 1
        poly = " ".join(f"{i * w / max(len(pts) - 1, 1):.1f},{hgt - (p - lo) / span * hgt:.1f}" for i, p in enumerate(pts))
    else:
        poly = ""
    trs = "".join(f"<tr><td>{html.escape(r['symbol'])}</td><td>{html.escape(r.get('lane', ''))}</td>"
                  f"<td>{float(r['pnl_sol']):+.4f}</td><td>{html.escape(r['reason'])}</td></tr>" for r in rows[-30:][::-1])
    pos = "".join(f"<li>{html.escape(p['symbol'])} ({html.escape(p.get('lane', ''))}): {p['cost_sol']:.3f} SOL, "
                  f"peak {p['peak_mult']:.2f}x</li>" for p in st.get("positions", {}).values())
    page = f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">
<title>Dark Mafia (PAPER)</title><style>body{{font-family:sans-serif;margin:1.5em;max-width:720px}}
td,th{{padding:3px 8px;border-bottom:1px solid #ddd}}.k{{font-size:1.4em;font-weight:600}}</style>
<h1>Dark Mafia bot - PAPER</h1><p>Asli paisa nahi. Cash {st.get('cash', cfg['budget_sol']):.4f} SOL,
open {len(st.get('positions', {}))}, mood {html.escape(str(h.get('mood', '?')))}.</p>
<p class=k>{s.get('trades', 0)} trades, {s.get('total_pnl', 0):+.4f} SOL, jeet {s.get('win_rate', 0)}%</p>
<svg width={w} height={hgt} style="border:1px solid #ccc"><polyline fill=none stroke=#2a7 stroke-width=2 points="{poly}"/></svg>
<h2>Khuli positions</h2><ul>{pos or '<li>koi nahi</li>'}</ul>
<h2>Pichhle trades</h2><table><tr><th>Token</th><th>Lane</th><th>SOL</th><th>Exit</th></tr>{trs}</table>"""
    out = os.path.join(data_dir, "dashboard.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    return out
