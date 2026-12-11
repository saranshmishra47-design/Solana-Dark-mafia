"""Settings: defaults, the max_probability preset, config.toml overrides, .env secrets."""
import copy
import os
import tomllib

DEFAULTS = {
    "mode": "paper",                 # only "paper" exists in this build
    "preset": "max_probability",     # "balanced" or "max_probability" (env BOT_PRESET overrides)
    "loop_seconds": 10,
    # ---------------- money (all simulated)
    "budget_sol": 1.0,
    "compound_profits": False,
    "base_size_sol": 0.1,
    "max_size_sol": 0.2,
    "high_conviction_max_sol": 0.25,
    "high_conviction_max_open": 2,
    "max_open_positions": 5,
    "daily_loss_limit_sol": 0.3,
    "tilt_losses_in_row": 5,
    "tilt_pause_hours": 6,
    "reentry_block_hours": 24,       # no double dip, unless an ELITE signal
    "paper_slippage_bps": 300,       # slippage asked from Jupiter quotes
    "paper_fee_sol": 0.0005,         # per fill (network + priority fee estimate)
    "paper_exec_delay_s": 2,         # recorded, entries quoted after the delay
    "sell_fail_writeoff": 10,        # failed paper sells in a row before a write-off
    "capacity_pool_pct": 1.0,        # capacity guard: never more than 1% of pool liquidity
    # ---------------- signals
    "signal_window_min": 60,
    "min_confidence": 50,
    "research_lane_min": 30,
    "weights": {
        "leader_buy": 50, "hub_child_buy": 45, "fresh_whale_buy": 30, "social": 25, "revival": 25,
        "smart_hold": 25, "kol_hold": 20, "narrative": 12, "trending": 10,
    },
    "social_points_cap": 50,
    "big_whale_multiplier": 1.3,
    "elite_multiplier": 1.3,
    # ---------------- research filters
    "min_liquidity_usd": 15000,
    "min_pool_age_min": 25,
    "min_mcap_usd": 20000,
    "max_mcap_usd": 50_000_000,
    "max_pump_1h_pct": 300,
    "max_pump_5m_pct": 60,
    "require_socials": True,
    "reject_bonding_curve": True,
    "copycat_check": True,
    "max_rugcheck_score": 50,        # normalised 0-100, lower is safer
    "max_rugcheck_warnings": 4,
    "max_top10_pct": 45,
    "max_single_holder_pct": 10,
    "min_holders": 200,
    "fake_volume_min_vol_h1": 50000,
    "max_usd_per_trader": 2000,
    "max_trades_per_trader": 12,
    "min_traders_h1": 40,
    "min_trend_score": 40,
    "chase_guard_pct": 20,
    "reject_cooldown_min": 10,
    "hard_reject_hours": 6,
    "liquidity_recheck_drop_pct": 30,
    # risk veto (v15): honeypot / sell-route test and Token-2022 traps. Nothing is signed.
    "honeypot_check": True,
    "max_sell_price_impact_pct": 15,
    "max_roundtrip_loss_pct": 15,
    "max_transfer_fee_bps": 100,     # >1% transfer fee, or a fee that can be raised later, rejects
    # ---------------- scanners and wallet intelligence
    "trend_every_s": 90,
    "trend_top_n": 20,
    "whale_every_s": 8,
    "whale_min_usd": 3000,
    "fresh_wallet_max_txs": 15,
    "fresh_wallet_max_age_h": 72,
    "leader_wallets": [],            # wallets you choose to copy (optional; bot also finds its own)
    "kol_wallets": [],               # famous wallets; holding a token gives a kol_hold signal
    "leader_poll_every_s": 20,
    "leader_max_buy_age_s": 60,
    "leader_min_buy_sol": 0.3,
    "leader_min_size_vs_median": 0.4,
    "fast_dump_s": 90,
    "fast_dumps_to_drop": 2,
    "discovery_every_min": 45,
    "discovery_min_closed": 10,
    "discovery_win_rate": [0.5, 0.9],
    "discovery_min_pnl_sol": 5,
    "discovery_min_roi": 0.3,
    "discovery_min_median_hold_min": 5,
    "discovery_max_swaps_day": 100,
    "discovery_max_swaps_token": 8,
    "max_auto_leaders": 12,
    "insider_min_runner_pct": 300,
    "insider_window_s": [30, 1800],
    "insider_max_pool_txs": 20000,
    "hub_min_calls": 3,
    "hub_min_hit_rate": 0.5,
    "hub_child_min_sol": 1.0,
    "hub_child_watch_h": 48,
    "bundle_min_children": 3,
    "bundle_block_h": 6,
    "elite_leader_pnl_sol": 300,
    "elite_leader_min_closed": 15,
    "elite_leader_five_x": 3,
    "elite_insider_runners": 3,
    "elite_hub_calls": 4,
    "elite_hub_hit_rate": 0.6,
    "revival_every_min": 15,
    "revival_min_age_days": 7,
    "revival_spike_x": 5,
    "revival_max_rise_pct": 150,
    "social_reddit": True,
    "reddit_subs": ["solana", "SolanaMemeCoins"],
    "social_every_min": 10,
    "price_check_every_s": 10,
    # ---------------- AI analyst (optional: needs ANTHROPIC_API_KEY, costs money per call)
    "ai_model": "claude-opus-5-5",
    "ai_daily_budget_usd": 5.0,
    "ai_buy_conviction": 65,
    "ai_exit_conviction": 70,
    "ai_drift_pct": 15,
    "ai_brief_every_min": 60,
    "ai_exit_every_min": 30,         # AI looks at each open position this often
    "ai_fast_review_s": 30,          # fast-lane buys get an AI review this soon after entry
    "ai_price_in_per_mtok": 4.0,     # Claude Opus 5.5 list price, USD
    "ai_price_out_per_mtok": 20.0,
    "ai_web_search_usd": 0.01,
    "ai_max_searches": 3,
    # ---------------- sizing
    "mood_factor": {"cold": 0.5, "cool": 0.75, "normal": 1.0, "hot": 1.2},
    "cold_extra_confidence": 15,
    "high_conviction_boost": {"3": 1.5, "4": 2.0, "5": 2.5},
    "precision_mode": "shadow",      # on / shadow / off
    "precision_ai_min": 72,
    "precision_trend_min": 50,
    # ---------------- moonshot sleeve
    "moonshot_enabled": True,
    "moonshot_size_sol": 0.01,
    "moonshot_max_open": 5,
    "moonshot_max_budget_pct": 5,
    "moonshot_max_mcap_usd": 20000,
    "moonshot_max_age_min": 30,
    # ---------------- exits (three profiles)
    "profiles": {
        "normal": {
            "stop_loss_pct": 30,
            "tp_ladder": [[2.0, 0.50], [5.0, 0.30], [20.0, 0.20]],
            "moonbag_fraction": 0.25,
            "moonbag_trail": [[1.0, 55], [10.0, 65], [50.0, 75]],
            "trail_tiers": [[1.4, 30], [3.0, 25], [6.0, 20], [11.0, 15]],
            "breakeven_after_pct": 30,
            "no_momentum_min": 25, "no_momentum_peak_pct": 15,
        },
        "revival": {
            "stop_loss_pct": 20,
            "tp_ladder": [[1.6, 0.40], [2.5, 0.40]],
            "moonbag_fraction": 0.15,
            "moonbag_trail": [[1.0, 55], [10.0, 65], [50.0, 75]],
            "trail_tiers": [[1.25, 20], [4.0, 15]],
            "breakeven_after_pct": 20,
            "no_momentum_min": 15, "no_momentum_peak_pct": 15,
        },
        "moonshot": {
            "stop_loss_pct": 50,
            "tp_ladder": [[3.0, 0.35]],
            "moonbag_fraction": 0.65,
            "moonbag_trail": [[1.0, 60], [10.0, 70], [50.0, 80]],
            "trail_tiers": [[2.0, 45], [4.0, 40]],
            "breakeven_after_pct": 150,
            "no_momentum_min": 45, "no_momentum_peak_pct": 30,
        },
    },
    "liquidity_drop_exit_pct": 35,
    "dead_volume_5m_usd": 150,
    "dead_minutes": 20,
    "max_hold_hours": 4,
    "sell_pressure_ratio": 3.0,
    "sell_pressure_min_sells": 20,
    "smart_sellers_exit": 2,
    "smart_sellers_window_min": 15,
    # ---------------- learning
    "learn_min_trades": 8,
    "tuner_mode": "shadow",          # paper trading: tuner only proposes
    "tuner_max_step": 0.10,
    "strategist_min_trades": 15,
    "strategist_auto": False,
    # MOI (missed opportunity intelligence)
    "moi_checks_min": [1, 5, 15, 60, 360, 1440],
    "moi_pump_pct": 100,
    "moi_missed_pct": 30,
    "moi_min_episodes": 60,
    # Pro Brain (EV engine, shadow only)
    "brain_min_n": 5,
    "brain_prior_n": 10,
    # outcome tracking of researched tokens
    "shadow_checks_min": [30, 120, 360, 1440],
    # watchdog
    "stale_data_alert_min": 30,
    # Telegram
    "daily_summary_hour_ist": 9,
    "alerts": True,
    # million meter
    "million_goal_usd": 1_000_000,
    # endpoints
    "dexscreener_url": "https://api.dexscreener.com",
    "gecko_url": "https://api.geckoterminal.com/api/v2",
    "rugcheck_url": "https://api.rugcheck.xyz",
    "jupiter_quote_url": "https://lite-api.jup.ag/swap/v1/quote",
    "anthropic_url": "https://api.anthropic.com/v1/messages",
    "reddit_url": "https://www.reddit.com",
    "data_dir": "data",
}

PRESETS = {
    "balanced": {},
    "max_probability": {
        "min_confidence": 60,
        "min_liquidity_usd": 20000,
        "max_pump_1h_pct": 200,
        "max_pump_5m_pct": 45,
        "max_rugcheck_score": 40,
        "max_top10_pct": 40,
        "min_traders_h1": 60,
        "min_trend_score": 50,
        "chase_guard_pct": 15,
        "ai_buy_conviction": 72,
        "daily_loss_limit_sol": 0.2,
        "tilt_losses_in_row": 4,
        "precision_mode": "on",
        "precision_ai_min": 75,
        "precision_trend_min": 55,
        "profiles": {"normal": {"stop_loss_pct": 25}},
    },
}
PRESETS["base"] = PRESETS["balanced"]

SECRET_KEYS = ("RPC_URL", "TGBOT_TOKEN", "TGBOT_CHAT_ID", "ANTHROPIC_API_KEY", "JUP_API_KEY")
PUBLIC_RPC = "https://api.mainnet-beta.solana.com"


def load_env(path=".env"):
    """Read KEY=VALUE lines into os.environ (does not overwrite existing values)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


def load(path="config.toml", env_path=".env"):
    cfg = copy.deepcopy(DEFAULTS)
    user = {}
    if path and os.path.exists(path):
        with open(path, "rb") as f:
            user = tomllib.load(f)
    load_env(env_path)
    preset = os.environ.get("BOT_PRESET") or user.get("preset", cfg["preset"])
    if preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r}")
    _merge(cfg, PRESETS[preset])
    _merge(cfg, user)              # explicit settings beat the preset
    cfg["preset"] = preset
    if cfg["mode"] != "paper":
        raise ValueError("This build is paper-only. Set mode = \"paper\".")
    if os.environ.get("PRIVATE_KEY"):
        os.environ.pop("PRIVATE_KEY", None)      # paper build: a key is never kept in memory
        cfg["private_key_found"] = True
    cfg["rpc_url"] = os.environ.get("RPC_URL") or PUBLIC_RPC
    cfg["tg_token"] = os.environ.get("TGBOT_TOKEN", "")
    cfg["tg_chat_id"] = os.environ.get("TGBOT_CHAT_ID", "")
    cfg["anthropic_key"] = os.environ.get("ANTHROPIC_API_KEY", "")
    cfg["jup_key"] = os.environ.get("JUP_API_KEY", "")
    if cfg["jup_key"] and "lite-api" in cfg["jupiter_quote_url"]:
        cfg["jupiter_quote_url"] = "https://api.jup.ag/swap/v1/quote"
    return cfg
