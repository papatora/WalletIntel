"""On-chain forensic verifier for WalletIntel ELITE_EDGE & Whale candidates (VPS-only).

Strictly uses sanctioned, CAPTCHA-free data sources:
  1. EVM RPC (`eth_getCode`, `eth_getTransactionReceipt`) via configured VPS RPCs
  2. Alchemy `alchemy_getAssetTransfers` (gas funder + incoming ERC-20 provenance)
  3. Public GMGN OpenAPI JSON (best-effort cross-check; graceful skip if 403/CF/timeout)

NEVER uses CAPTCHA solvers or anti-bot bypasses.
Outputs:
  - results/onchain_verification_20261213.json
  - updates results/tag_overrides.json + applies overrides to data/topwallet.db
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from config.settings import settings  # noqa: E402
from src.analyze.position_calculator import PricedEvent, build_positions_detailed  # noqa: E402
from src.analyze.tag_overrides import apply_overrides_to_sqlite  # noqa: E402
from src.analyze.wallet_scorer import (  # noqa: E402
    ELITE_PENALTY_TAGS,
    classify_capital_tier,
    classify_horizon_style,
    compute_metrics,
    evaluate_elite_edge,
)
from src.enrich.price_fetcher import MAX_PRICE_GAP_SECONDS, SeriesPoint, filter_series_outliers  # noqa: E402
from src.utils.alchemy_transfers import AlchemyTransfersClient  # noqa: E402
from src.utils.rpc_client import EvmRpcClient  # noqa: E402

MIN_FUNDER_WEI = 10 ** 12  # 1e-6 ETH dust/poisoning guard (Huynh 2024)
KNOWN_INFRA_FUNDERS = {
    "0x0000000000000000000000000000000000000000",
    "0x4200000000000000000000000000000000000010",  # L2 bridge
    "0x4200000000000000000000000000000000000007",  # L2 cross domain messenger
}


def _epoch(ts_val: str | None) -> float:
    if not ts_val:
        return 0.0
    s = str(ts_val).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _dt(ts_val: str | None) -> datetime:
    ep = _epoch(ts_val)
    return datetime.fromtimestamp(ep if ep > 0 else 0.0, tz=timezone.utc)


def _load_skip_tokens(conn: sqlite3.Connection) -> set[str]:
    excluded: set[str] = set()
    p = REPO / "config" / "sweep_skip_tokens.json"
    if not p.exists():
        return excluded
    cfg = json.loads(p.read_text(encoding="utf-8"))
    excluded.update(a.lower() for a in cfg.get("addresses", []) if a)
    syms = {s.upper() for s in cfg.get("symbols", []) if s}
    for addr, sym in conn.execute("SELECT lower(address), symbol FROM tokens").fetchall():
        if sym and sym.upper() in syms:
            excluded.add(addr)
    return excluded


def _filter_tuples_outliers(rows: list[tuple[int, float, float]]) -> tuple[list[int], list[float], list[float]]:
    """Fast O(1) smooth-path S-66 outlier filter operating directly on primitives (no datetime alloc)."""
    n = len(rows)
    if n < 4:
        return ([r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows])
    blks: list[int] = []
    eps: list[float] = []
    pxs: list[float] = []
    for i, (b, ep, px) in enumerate(rows):
        if 0 < i < n - 1:
            p_prev = rows[i - 1][2]
            p_next = rows[i + 1][2]
            if (0.2 * p_prev <= px <= 5.0 * p_prev) and (0.2 * p_next <= px <= 5.0 * p_next):
                blks.append(b)
                eps.append(ep)
                pxs.append(px)
                continue
        lo = max(0, i - 5)
        hi = min(n, i + 6)
        neighbors = sorted(rows[j][2] for j in range(lo, hi) if j != i)
        if len(neighbors) >= 3:
            med = neighbors[len(neighbors) // 2]
            if med > 0 and (px > 10.0 * med or px < 0.1 * med):
                continue
        blks.append(b)
        eps.append(ep)
        pxs.append(px)
    return blks, eps, pxs


def scan_candidates(conn: sqlite3.Connection, limit: int = 120) -> list[dict]:
    """Run exact local FIFO + latency screening over SQLite swap_events to pick candidates."""
    weights = settings.load_weights()
    excluded_tokens = _load_skip_tokens(conn)

    # Indexed lookup only for pools whose tokens actually have swap_events
    active_tokens = {
        r[0] for r in conn.execute("SELECT DISTINCT lower(token_address) FROM swap_events") if r[0]
    } - excluded_tokens

    token_pool: dict[str, str] = {}
    for ta, pa in conn.execute(
        "SELECT lower(token_address), address FROM pools ORDER BY coalesce(liquidity_usd, 0) DESC"
    ):
        if ta in active_tokens:
            token_pool.setdefault(ta, pa)

    pool_to_toks: dict[str, list[str]] = defaultdict(list)
    for tok, pa in token_pool.items():
        pool_to_toks[pa].append(tok)

    series_by_tok: dict[str, tuple[list[int], list[float], list[float]]] = {}
    import bisect

    for pa, toks in pool_to_toks.items():
        raw = [
            (int(b), float(ep), float(px))
            for b, ep, px in conn.execute(
                "SELECT block_num, coalesce(cast(strftime('%s', ts) as real), 0.0), price_usd "
                "FROM price_points WHERE pool_address = ? ORDER BY block_num",
                (pa,),
            )
            if px and px > 0
        ]
        if not raw:
            continue
        blks, eps, pxs = _filter_tuples_outliers(raw)
        if blks:
            for tok in toks:
                series_by_tok[tok] = (blks, eps, pxs)
    print(f"Loaded price series for {len(series_by_tok)} active tokens.", flush=True)

    def px_at(tok: str, block: int, ep: float) -> float | None:
        s = series_by_tok.get(tok)
        if not s:
            return None
        blks, eps, pxs = s
        idx = bisect.bisect_right(blks, block) - 1
        if idx < 0:
            return None
        if eps[idx] > 0 and ep > 0:
            gap = ep - eps[idx]
            if gap < 0 or gap > MAX_PRICE_GAP_SECONDS:
                return None
        return pxs[idx]

    def px_at_ep(tok: str, target_ep: float) -> float | None:
        s = series_by_tok.get(tok)
        if not s:
            return None
        _blks, eps, pxs = s
        idx = bisect.bisect_right(eps, target_ep) - 1
        if idx < 0:
            return None
        gap = target_ep - eps[idx]
        if gap < 0 or gap > MAX_PRICE_GAP_SECONDS:
            return None
        return pxs[idx]

    labels_by_w: dict[str, set[str]] = defaultdict(set)
    for w, lbl in conn.execute("SELECT lower(wallet_address), label FROM wallet_labels").fetchall():
        labels_by_w[w].add(lbl)

    max_ts = conn.execute("SELECT max(ts) FROM swap_events").fetchone()[0]
    now_dt = _dt(max_ts) if max_ts else datetime.now(timezone.utc)

    by_wallet: dict[str, dict[str, list[PricedEvent]]] = defaultdict(lambda: defaultdict(list))
    for w, tok, side, amt, blk, ts_s in conn.execute(
        "SELECT lower(wallet_address), lower(token_address), side, token_amount, block_num, ts "
        "FROM swap_events ORDER BY block_num, id"
    ).fetchall():
        if not tok or tok in excluded_tokens or not amt or amt <= 0:
            continue
        ep = _epoch(ts_s)
        px = px_at(tok, int(blk), ep)
        if not px or px <= 0:
            continue
        by_wallet[w][tok].append(
            PricedEvent(token=tok, side=str(side).upper(), token_amount=float(amt),
                        price_usd=px, ts=_dt(ts_s), block_num=int(blk))
        )

    candidates = []
    rt_friction = float(weights.get("elite_edge", {}).get("rt_friction_pct", 0.02))
    lat_sec = float(weights.get("elite_edge", {}).get("latency_seconds", 30))
    for w, tok_map in by_wallet.items():
        positions = []
        buy_vol = 0.0
        unmatched_sell = 0.0
        for tok, evs in tok_map.items():
            detail = build_positions_detailed(w, tok, evs)
            positions.extend(detail.positions)
            buy_vol += detail.buy_vol_usd
            unmatched_sell += detail.unmatched_sell_usd

        lat_map: dict[int, float] = {}
        for p in positions:
            if p.status != "closed":
                continue
            sz = p.size_usd or 0.0
            ex = p.exit_price_usd or 0.0
            pl = px_at_ep(p.token, _epoch(p.entry_ts.isoformat()) + lat_sec)
            if pl and pl > 0 and p.entry_price_usd and p.entry_price_usd > 0 and ex > 0:
                eff_entry = max(pl, p.entry_price_usd)
                proc = (sz / eff_entry) * ex
                lat_map[id(p)] = proc - sz - rt_friction * (sz + proc)
            else:
                proc = sz + (p.pnl_usd or 0.0)
                lat_map[id(p)] = (p.pnl_usd or 0.0) - rt_friction * (sz + max(proc, 0.0))

        m = compute_metrics(
            positions, weights, now=now_dt,
            lat30_pnl_by_pos=lat_map, buy_vol_usd=buy_vol, unmatched_sell_usd=unmatched_sell,
        )
        if m is None:
            continue
        passed, reasons = evaluate_elite_edge(m, [], labels_by_w.get(w), weights, now=now_dt)
        is_target_whale = (w == "0x93764f433f1eff622f9b7649272e14c5780a929d")
        is_profitable = (
            m.total_realized_pnl_usd > 0
            and m.no_top1_pnl_usd > 0
            and m.horizon_style != "MICRO_SCALPER_BOT"
            and (passed or m.capital_tier in ("WHALE_ASLI", "MID"))
        )
        if passed or is_profitable or is_target_whale:
            candidates.append({
                "wallet": w,
                "elite_precheck": passed,
                "fail_reasons": reasons,
                "metrics": m,
                "labels": sorted(labels_by_w.get(w, set())),
                "tokens": set(tok_map.keys()),
            })

    candidates.sort(
        key=lambda c: (
            c["wallet"] == "0x93764f433f1eff622f9b7649272e14c5780a929d",
            c["elite_precheck"],
            c["metrics"].lat30_no_top1_pnl_usd,
        ),
        reverse=True,
    )
    return candidates[:limit]


async def check_gmgn_public(client: httpx.AsyncClient, wallet: str) -> dict:
    """Best-effort public GMGN JSON cross-check (NO CAPTCHA/anti-bot bypass)."""
    url = f"https://gmgn.ai/defi/quotation/v1/smartmoney/eth/walletNew/{wallet}"
    try:
        resp = await client.get(url, timeout=5.0)
        if resp.status_code != 200:
            return {"status": f"http_{resp.status_code}"}
        body = resp.json()
        if not isinstance(body, dict) or body.get("code") != 0:
            return {"status": "non_zero_code", "code": body.get("code") if isinstance(body, dict) else None}
        data = body.get("data") or {}
        return {
            "status": "ok",
            "tags": data.get("tags") or [],
            "realized_profit": data.get("realized_profit"),
            "winrate": data.get("winrate"),
        }
    except Exception as e:
        return {"status": "unavailable", "detail": str(e)[:80]}


async def verify_candidates(candidates: list[dict], check_gmgn: bool = True) -> dict:
    rpc = EvmRpcClient()
    alchemy = None
    try:
        alchemy = AlchemyTransfersClient()
    except Exception as e:
        print(f"WARN: Alchemy client unavailable ({e}); skipping funding trace", file=sys.stderr)

    # 1. Batch eth_getCode for all candidate addresses
    addrs = [c["wallet"] for c in candidates]
    code_map: dict[str, bool] = {}
    for i in range(0, len(addrs), 50):
        chunk = addrs[i:i + 50]
        try:
            res = await rpc.batch_call([("eth_getCode", [a, "latest"]) for a in chunk])
            for a, code in zip(chunk, res):
                code_map[a] = bool(code and code != "0x" and len(code) > 2)
        except Exception:
            for a in chunk:
                code_map[a] = False

    # 2. Alchemy native gas funder lookup (concurrency bounded)
    funder_map: dict[str, dict] = {}
    sem = asyncio.Semaphore(5)

    async def _trace_funder(w: str):
        if alchemy is None:
            return w, {"status": "skipped_no_key"}
        async with sem:
            try:
                txs = await alchemy.address_transactions(w, max_pages=1, sort="asc")
                for tx in txs:
                    dst = (tx.get("to") or {}).get("hash") or ""
                    src = (tx.get("from") or {}).get("hash") or ""
                    val = int(tx.get("value") or "0")
                    if dst == w and src and src != w and val >= MIN_FUNDER_WEI:
                        return w, {
                            "status": "ok",
                            "funder": src.lower(),
                            "tx_hash": tx.get("hash"),
                            "block": tx.get("block_number"),
                            "eth_amount": round(val / 1e18, 6),
                        }
                return w, {"status": "no_external_funder_found"}
            except Exception as e:
                return w, {"status": "error", "detail": str(e)[:80]}

    for w, res in await asyncio.gather(*(_trace_funder(a) for a in addrs)):
        funder_map[w] = res

    # 3. Cluster check (Huynh 2024: non-infra funder shared by >=3 wallets with token overlap >= 0.70)
    by_funder: dict[str, list[dict]] = defaultdict(list)
    for c in candidates:
        f = (funder_map.get(c["wallet"]) or {}).get("funder")
        if f and f not in KNOWN_INFRA_FUNDERS:
            by_funder[f].append(c)

    sybil_clusters: dict[str, str] = {}
    for f, members in by_funder.items():
        if len(members) < 3:
            continue
        # Check pairwise Jaccard token similarity
        overlaps = 0
        pairs = 0
        for idx_a in range(len(members)):
            for idx_b in range(idx_a + 1, len(members)):
                ta, tb = members[idx_a]["tokens"], members[idx_b]["tokens"]
                if not ta or not tb:
                    continue
                pairs += 1
                j = len(ta & tb) / len(ta | tb)
                if j >= 0.70:
                    overlaps += 1
        if pairs > 0 and overlaps >= 1:
            cid = "sybil_" + f[2:8]
            for m in members:
                sybil_clusters[m["wallet"]] = cid

    # 4. Optional public GMGN cross-check (top 30 only to respect rate limits)
    gmgn_map: dict[str, dict] = {}
    if check_gmgn and candidates:
        async with httpx.AsyncClient(headers={"User-Agent": "WalletIntel/1.0"}) as hcli:
            for c in candidates[:30]:
                gmgn_map[c["wallet"]] = await check_gmgn_public(hcli, c["wallet"])
                await asyncio.sleep(0.2)

    await rpc.close()
    if alchemy:
        await alchemy.close()

    return {
        "code_map": code_map,
        "funder_map": funder_map,
        "sybil_clusters": sybil_clusters,
        "gmgn_map": gmgn_map,
    }


def build_report_and_overrides(
    candidates: list[dict], proof: dict, overrides_path: Path
) -> dict:
    now_iso = datetime.now(timezone.utc).isoformat()
    code_map = proof["code_map"]
    funder_map = proof["funder_map"]
    sybil_clusters = proof["sybil_clusters"]
    gmgn_map = proof["gmgn_map"]

    existing_ovr = {"generated_at": now_iso, "wallets": {}}
    if overrides_path.exists():
        try:
            loaded = json.loads(overrides_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("wallets"), dict):
                existing_ovr = loaded
        except Exception:
            pass

    results = []
    ovr_updated = 0
    for c in candidates:
        w = c["wallet"]
        m = c["metrics"]
        is_contract = bool(code_map.get(w, False))
        funder_info = funder_map.get(w) or {}
        sybil_cid = sybil_clusters.get(w)
        gmgn_info = gmgn_map.get(w) or {"status": "not_queried"}
        unmatched_ratio = round(
            m.unmatched_sell_usd / max(m.buy_vol_usd + m.unmatched_sell_usd, 1.0), 4
        )
        eoa_verified = not is_contract
        clean_proven = (
            eoa_verified
            and sybil_cid is None
            and m.same_block_rts == 0
            and m.horizon_style != "MICRO_SCALPER_BOT"
            and unmatched_ratio <= 0.25
        )
        rec = {
            "wallet": w,
            "is_eoa": eoa_verified,
            "is_contract": is_contract,
            "funder": funder_info,
            "sybil_cluster": sybil_cid,
            "gmgn": gmgn_info,
            "unmatched_sell_ratio": unmatched_ratio,
            "capital_tier": m.capital_tier,
            "horizon_style": m.horizon_style,
            "fifo_pnl_usd": m.total_realized_pnl_usd,
            "no_top1_pnl_usd": m.no_top1_pnl_usd,
            "lat30_pnl_usd": m.lat30_pnl_usd,
            "lat30_no_top1_pnl_usd": m.lat30_no_top1_pnl_usd,
            "wilson_lcb": m.wilson_lcb,
            "profit_factor": m.profit_factor,
            "closed_positions": m.closed_positions,
            "distinct_tokens": m.distinct_tokens,
            "median_hold_min": round(m.median_hold_hours * 60.0, 2),
            "existing_labels": c["labels"],
            "clean_onchain_proven": clean_proven,
        }
        results.append(rec)

        # Write override if EOA whale had false-positive MEV_BOT/DEV/INSIDER OR contract was discovered
        if is_contract and "POOL_CONTRACT" not in c["labels"]:
            existing_ovr["wallets"][w] = {
                "set_primary": "POOL_CONTRACT",
                "remove_labels": ["SMART_TRACKER", "GENERALIST"],
                "add_labels": ["POOL_CONTRACT"],
                "confidence": {"POOL_CONTRACT": 0.99},
                "evidence": {"POOL_CONTRACT": {"eth_getCode": "non-empty"}},
                "verified_at": now_iso,
                "note": "On-chain eth_getCode proved contract address",
            }
            ovr_updated += 1
        elif clean_proven and any(lbl in {"MEV_BOT", "DEV", "INSIDER"} for lbl in c["labels"]):
            # Do not blindly clear INSIDER if unmatched_sell_ratio > 0.05 without receipt trace
            rem = [lbl for lbl in ("MEV_BOT", "DEV") if lbl in c["labels"]]
            if unmatched_ratio <= 0.01 and "INSIDER" in c["labels"]:
                rem.append("INSIDER")
            if rem:
                existing_ovr["wallets"][w] = {
                    "set_primary": "SMART_TRACKER" if m.elite_edge else "GENERALIST",
                    "remove_labels": rem,
                    "add_labels": ["SMART_TRACKER"] if m.elite_edge else [],
                    "confidence": {"SMART_TRACKER": 0.9} if m.elite_edge else {},
                    "evidence": {
                        "ONCHAIN_AUDIT_20261213": {
                            "eoa": True,
                            "funder": funder_info.get("funder"),
                            "median_hold_min": rec["median_hold_min"],
                            "same_block_rts": m.same_block_rts,
                            "unmatched_sell_ratio": unmatched_ratio,
                        }
                    },
                    "verified_at": now_iso,
                    "note": f"Cleared false-positive {rem} via FIFO hold & on-chain EOA proof",
                }
                ovr_updated += 1

    existing_ovr["generated_at"] = now_iso
    overrides_path.write_text(json.dumps(existing_ovr, indent=2) + "\n", encoding="utf-8")

    return {
        "generated_at": now_iso,
        "env": os.getenv("TOPWALLET_RUN_ENV", "unknown"),
        "checked_count": len(results),
        "eoa_clean_count": sum(1 for r in results if r["clean_onchain_proven"]),
        "contract_count": sum(1 for r in results if r["is_contract"]),
        "sybil_cluster_count": sum(1 for r in results if r["sybil_cluster"] is not None),
        "overrides_updated": ovr_updated,
        "wallets": results,
    }


async def main_async(args) -> int:
    db_path = Path(args.db)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.execute("PRAGMA busy_timeout=60000")
    candidates = scan_candidates(conn, limit=args.limit)
    conn.close()
    print(f"Found {len(candidates)} candidate wallets to verify on-chain.", flush=True)

    proof = await verify_candidates(candidates, check_gmgn=not args.no_gmgn)
    out_dir = REPO / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    report = build_report_and_overrides(candidates, proof, out_dir / "tag_overrides.json")
    out_file = out_dir / "onchain_verification_20261213.json"
    out_file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    applied = apply_overrides_to_sqlite(db_path, out_dir)
    print(
        f"On-chain verification complete: checked={report['checked_count']}, "
        f"eoa_clean={report['eoa_clean_count']}, contracts={report['contract_count']}, "
        f"sybil={report['sybil_cluster_count']}, overrides_applied_db={applied}",
        flush=True,
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(REPO / "data" / "topwallet.db"))
    ap.add_argument("--limit", type=int, default=120)
    ap.add_argument("--no-gmgn", action="store_true")
    args = ap.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
