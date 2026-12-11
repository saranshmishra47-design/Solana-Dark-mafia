"""Token safety checks. Each returns (ok: bool, reason: str, details: dict).

New in this build (Audit items 3 and 4):
* Token-2022 traps: transfer fee, transfer hook, permanent delegate,
  non-transferable, frozen-by-default accounts, pausable mints.
* Honeypot / sell-route test: a Jupiter *quote* for buying the planned size and
  then selling it straight back. No route, a big price impact or a big round-trip
  loss means we could not get out, so we do not get in. Nothing is signed or sent.
"""
from .sources import SOL_MINT, TOKEN_2022, BURN_OWNERS, POOL_AUTHORITIES

BAD_EXTENSIONS = {
    "transferHook": "transfer hook (code runs on every transfer, can block sells)",
    "permanentDelegate": "permanent delegate (someone can move or burn your tokens)",
    "nonTransferable": "non-transferable token",
    "pausableConfig": "creator can pause all transfers",
}


def authorities(mi):
    if not mi.get("found"):
        return False, "mint account not found", {}
    if mi.get("mint_authority"):
        return False, "mint authority not revoked (more tokens can be printed)", {}
    if mi.get("freeze_authority"):
        return False, "freeze authority not revoked (your tokens can be frozen)", {}
    return True, "", {}


def token2022(mi, max_fee_bps=100):
    if mi.get("program") != TOKEN_2022:
        return True, "", {"program": "spl-token"}
    names = []
    for ext in mi.get("extensions") or []:
        name = ext.get("extension", "")
        state = ext.get("state") or {}
        names.append(name)
        if name in BAD_EXTENSIONS:
            if name == "transferHook" and not state.get("programId"):
                continue          # hook extension present but empty = harmless
            if name == "permanentDelegate" and not state.get("delegate"):
                continue
            return False, f"Token-2022: {BAD_EXTENSIONS[name]}", {"extensions": names}
        if name == "transferFeeConfig":
            bps = max(int((state.get("newerTransferFee") or {}).get("transferFeeBasisPoints") or 0),
                      int((state.get("olderTransferFee") or {}).get("transferFeeBasisPoints") or 0))
            if bps > max_fee_bps:
                return False, f"Token-2022: transfer fee {bps / 100:.2f}%", {"extensions": names}
            if state.get("transferFeeConfigAuthority"):
                # someone can raise the fee after we buy
                return False, "Token-2022: transfer fee can be raised later", {"extensions": names}
        if name == "defaultAccountState" and (state.get("accountState") or "").lower() == "frozen":
            return False, "Token-2022: new accounts start frozen", {"extensions": names}
    return True, "", {"program": "token-2022", "extensions": names}


def holders(rows, supply, pair_address="", max_top10_pct=45, max_single_pct=10):
    if not supply:
        return False, "supply unknown", {}
    if not rows:
        return False, "holder list unknown", {}
    skip = BURN_OWNERS | POOL_AUTHORITIES | {pair_address}
    people = [r for r in rows if r.get("owner") and r["owner"] not in skip]
    pcts = sorted((r["amount"] / supply * 100 for r in people), reverse=True)
    top10 = sum(pcts[:10])
    top1 = pcts[0] if pcts else 0.0
    d = {"top10_pct": round(top10, 1), "top1_pct": round(top1, 1)}
    if top1 > max_single_pct:
        return False, f"one wallet holds {top1:.1f}%", d
    if top10 > max_top10_pct:
        return False, f"top-10 wallets hold {top10:.1f}%", d
    return True, "", d


def rugcheck(summary, max_score=50, max_warnings=4):
    d = {"rc_score": summary["score"], "rc_danger": summary["danger"], "rc_warn": len(summary["warnings"])}
    if summary["danger"]:
        return False, "RugCheck danger: " + ", ".join(summary["danger"][:3]), d
    if summary["score"] > max_score:
        return False, f"RugCheck score {summary['score']:.0f} > {max_score}", d
    if len(summary["warnings"]) > max_warnings:
        return False, f"RugCheck: {len(summary['warnings'])} warnings", d
    return True, "", d


def sell_route(jup, mint, size_sol, max_impact_pct=15, max_roundtrip_loss_pct=15):
    """Quote buy size_sol of the token, then quote selling all of it back."""
    lamports = int(size_sol * 1e9)
    buy = jup.quote(SOL_MINT, mint, lamports)
    if not buy:
        return False, "no buy route on Jupiter", {}
    sell = jup.quote(mint, SOL_MINT, buy["out"])
    if not sell:
        return False, "HONEYPOT: no sell route on Jupiter", {"buy_out": buy["out"]}
    loss = (1 - sell["out"] / lamports) * 100
    d = {"buy_tokens_raw": buy["out"], "buy_impact_pct": round(buy["impact_pct"], 2),
         "sell_impact_pct": round(sell["impact_pct"], 2), "roundtrip_loss_pct": round(loss, 2)}
    if sell["impact_pct"] > max_impact_pct:
        return False, f"sell price impact {sell['impact_pct']:.1f}%", d
    if loss > max_roundtrip_loss_pct:
        return False, f"buy+sell would lose {loss:.1f}% (hidden tax or thin pool)", d
    return True, "", d
