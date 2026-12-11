#!/usr/bin/env python3
"""Project Dark Mafia - paper trading bot (v1-million build). Asli paisa nahi lagta.

  python run.py                  bot chalao (paper mode)
  python run.py --readiness      14 checks; sab theek ho to "PAPER TRADING READY"
  python run.py --doctor         connection check (same as --apicheck)
  python run.py --safety         saboot ki isme koi wallet / signing code nahi hai
  python run.py --check MINT     ek token ki poori jaanch
  python run.py --stats          paper trades ka hisaab
  python run.py --report         poori report (data/report.txt)
  python run.py --dashboard      data/dashboard.html banao
  python run.py --backtest       5 exit tarike purane tokens pe aazmao
  python run.py --missed         reject kiye tokens jo baad mein bhaage
  python run.py --moi            MOI report      --moi-html   data/moi.html
  python run.py --brain          Pro Brain (shadow) report
  python run.py --backup         data/ ka zip backups/ mein
  python run.py --restore FILE   backup se wapas (pehle current ka backup banta hai)
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)

from copybot import config, stats, tools  # noqa: E402
from copybot.bot import Bot, make_clients  # noqa: E402
from copybot.brain import Brain  # noqa: E402
from copybot.doctor import check_token, doctor  # noqa: E402
from copybot.moi import Moi  # noqa: E402
from copybot.shadow import missed_report  # noqa: E402
from copybot.store import StateError, Store, setup_logging  # noqa: E402
from copybot.telegram import Telegram  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    for f in ("doctor", "apicheck", "readiness", "safety", "stats", "report", "dashboard", "backtest",
              "missed", "moi", "moi-html", "brain", "backup"):
        ap.add_argument("--" + f, action="store_true")
    ap.add_argument("--check", metavar="MINT")
    ap.add_argument("--restore", metavar="ZIP")
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    cfg = config.load(a.config)
    setup_logging(cfg["data_dir"], a.verbose)
    tg = Telegram(cfg["tg_token"], cfg["tg_chat_id"])
    d = cfg["data_dir"]
    if cfg.get("private_key_found"):
        print("CHETAVNI: .env mein PRIVATE_KEY mila. Ye paper bot use kabhi nahi padhta. Wo line hata do.")
    if a.doctor or a.apicheck:
        sys.exit(0 if doctor(cfg, make_clients(cfg), tg) else 1)
    if a.safety:
        rows = tools.safety_scan()
        tools.print_rows(rows)
        sys.exit(0 if all(s != "BAD" for s, _, _ in rows) else 1)
    if a.readiness:
        rows, ok = tools.readiness(cfg, make_clients(cfg), tg)
        tools.print_rows(rows)
        print("\nPAPER TRADING READY" if ok else "\nABHI READY NAHI: upar BAD wali lines theek karo")
        sys.exit(0 if ok else 1)
    if a.check:
        check_token(cfg, make_clients(cfg), a.check)
        return
    if a.backup:
        print("Backup:", tools.backup(d))
        return
    if a.restore:
        print("Restore ho gaya. Pehle wala data yahan rakha:", tools.restore(a.restore, d) or "(kuch nahi tha)")
        return
    store = Store(d)
    if a.stats:
        rows = store.read_csv("trades.csv")
        print(stats.fmt(stats.summary(rows)))
        print(json.dumps(stats.summary(rows).get("by_reason", {}), indent=1))
        return
    if a.report:
        print(tools.report(d, cfg))
        return
    if a.dashboard:
        print("Dashboard:", tools.dashboard(d, cfg))
        return
    if a.backtest:
        print(json.dumps(tools.backtest(d, cfg), indent=1))
        return
    if a.missed:
        print(json.dumps(missed_report(store), indent=1))
        return
    if a.moi or a.moi_html:
        m = Moi(store.path("moi.sqlite"), cfg["moi_checks_min"])
        if a.moi_html:
            p = store.path("moi.html")
            open(p, "w", encoding="utf-8").write(m.html_report(cfg))
            print("MOI report:", p)
        else:
            r = m.analyse(cfg["moi_pump_pct"], cfg["moi_missed_pct"])
            for v in r["by_key"].values():
                v.pop("rows", None)
            print(json.dumps(r, indent=1))
        return
    if a.brain:
        print(json.dumps(Brain(store).report(), indent=1))
        return
    try:
        Bot(cfg, telegram=tg, store=store).run()
    except StateError as e:
        print(f"State file kharab hai aur backup bhi nahi chala: {e}\n`python run.py --restore backups/<file>.zip` chalao.")
        sys.exit(2)


if __name__ == "__main__":
    main()
