"""Export Fase 3 ELITE_EDGE copy-trade contract (`results/elite_copytrade_wallets.json`).

Uses deterministic exact FIFO lot accounting, no-future-price series lookups
with <=3600s max gap and S-66 outlier filter, +30s copy-trade latency + 2% RT
friction, Wilson LCB (z=1.645), Leave-Top-1-Out, horizon & capital tiers, and
attaches on-chain EOA/funder proof from `results/onchain_verification_20261213.json`.
"""
from __future__ import annotations

import argparse
import bisect
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from config.settings import settings  # noqa: E402
from src.analyze.anti_gaming import apply_filters  # noqa: E402
from src.analyze.position_calculator import PricedEvent, build_positions_detailed  # noqa: E402
from src.analyze.tag_overrides import load_overrides  # noqa: E402
from src.analyze.wallet_scorer import (  # noqa: E402
    compute_metrics,
    evaluate_elite_edge,
)
from src.enrich.price_fetcher import MAX_PRICE_GAP_SECONDS, SeriesPoint, filter_series_outliers  # noqa: E402
from src.rank.export import eip55  # noqa: E402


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


def build_contract(db_path: Path, results_dir: Path) -> dict:
    weights = settings.load_weights()
    elite_cfg = weights.get("elite_edge", {})
    rt_friction = float(elite_cfg.get("rt_friction_pct", 0.02))
    lat_sec = float(elite_cfg.get("latency_seconds", 30))

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.execute("PRAGMA busy_timeout=60000")
    try:
        excluded_tokens = _load_skip_tokens(conn)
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
        for ta, pa in token_pool.items():
            pool_to_toks[pa].append(ta)

        series_by_tok: dict[str, tuple[list[int], list[float], list[float]]] = {}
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
        for ow, ov in load_overrides(results_dir).items():
            if not isinstance(ov, dict):
                continue
            s = labels_by_w[ow.lower()]
            s.difference_update(ov.get("remove_labels", []) or [])
            s.update(ov.get("add_labels", []) or [])

        db_scores_count = conn.execute("SELECT count(*) FROM wallet_scores").fetchone()[0]
        total_wallets = conn.execute("SELECT count(*) FROM wallets").fetchone()[0]
        total_swaps = conn.execute("SELECT count(*) FROM swap_events").fetchone()[0]
        max_ts = conn.execute("SELECT max(ts) FROM swap_events").fetchone()[0]
        now_dt = _dt(max_ts) if max_ts else datetime.now(timezone.utc)

        first_block_by_tok = {tok: blks[0] for tok, (blks, _eps, _pxs) in series_by_tok.items() if blks}

        by_wallet: dict[str, dict[str, list[PricedEvent]]] = defaultdict(lambda: defaultdict(list))
        for w, tok, side, amt, blk, ts_s in conn.execute(
            "SELECT lower(wallet_address), lower(token_address), side, token_amount, block_num, ts "
            "FROM swap_events ORDER BY block_num, id"
        ):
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
    finally:
        conn.close()

    onchain_proof_map: dict[str, dict] = {}
    verif_file = results_dir / "onchain_verification_20261213.json"
    if verif_file.exists():
        try:
            vdata = json.loads(verif_file.read_text(encoding="utf-8"))
            for row in vdata.get("wallets", []):
                if isinstance(row, dict) and row.get("wallet"):
                    onchain_proof_map[row["wallet"].lower()] = row
        except Exception:
            pass

    elite_rows: list[dict] = []
    tier_counts: dict[str, int] = defaultdict(int)
    horizon_counts: dict[str, int] = defaultdict(int)
    n_basic_fifo = 0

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
        filters = apply_filters(
            m, positions, [e for evs in tok_map.values() for e in evs],
            weights, first_block_by_tok,
        )
        if filters.excluded:
            continue
        if m.closed_positions >= 5 and m.distinct_tokens >= 3 and m.no_top1_pnl_usd > 0:
            n_basic_fifo += 1

        passed, _reasons = evaluate_elite_edge(m, filters.flags, labels_by_w.get(w), weights, now=now_dt)
        if not passed:
            continue

        proof = onchain_proof_map.get(w) or {}
        if proof.get("is_contract"):
            continue

        tier_counts["ELITE_EDGE"] += 1
        tier_counts[m.capital_tier] += 1
        horizon_counts[m.horizon_style] += 1

        copy_delay = 15 if m.horizon_style == "HUMAN_SCALPER" else 30
        kelly_frac = 0.25
        max_alloc = 0.03 if m.capital_tier == "WHALE_ASLI" else (0.02 if m.capital_tier == "MID" else 0.01)

        elite_rows.append({
            "address": eip55(w),
            "tier": "ELITE_EDGE",
            "horizon_style": m.horizon_style,
            "capital_tier": m.capital_tier,
            "fifo_pnl_usd": round(m.total_realized_pnl_usd, 2),
            "no_top1_pnl_usd": round(m.no_top1_pnl_usd, 2),
            "lat30_pnl_usd": round(m.lat30_pnl_usd, 2),
            "lat30_no_top1_pnl_usd": round(m.lat30_no_top1_pnl_usd, 2),
            "win_rate": m.win_rate,
            "wilson_lcb": m.wilson_lcb,
            "profit_factor": m.profit_factor,
            "closed_positions": m.closed_positions,
            "distinct_tokens": m.distinct_tokens,
            "median_hold_min": round(m.median_hold_hours * 60.0, 2),
            "last_active": m.last_active.isoformat() if m.last_active else None,
            "onchain_proof": {
                "is_eoa": proof.get("is_eoa"),
                "funder": (proof.get("funder") or {}).get("funder"),
                "sybil_cluster": proof.get("sybil_cluster"),
                "unmatched_sell_usd": round(unmatched_sell, 2),
                "same_block_rts": m.same_block_rts,
                "gmgn_status": (proof.get("gmgn") or {}).get("status"),
            },
            "copytrade_params": {
                "delay_s": copy_delay,
                "kelly_fraction": kelly_frac,
                "max_alloc_pct": round(max_alloc * 100.0, 2),
                "max_price_impact_pct": 1.0,
            },
        })

    elite_rows.sort(
        key=lambda r: (r["lat30_no_top1_pnl_usd"], r["wilson_lcb"], r["fifo_pnl_usd"]),
        reverse=True,
    )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "methodology": (
            "ELITE_EDGE_V1: Exact FIFO lot accounting, non-clairvoyant pricing "
            "(<=3600s gap + S-66 outlier filter, stock tokens excluded), "
            "Wilson LCB z=1.645 >= 0.45, Profit Factor >= 1.5, Leave-Top-1-Out > 0, "
            "+30s latency + 2% RT friction > 0 (total & no-top1), <=30d recency, "
            "MICRO_SCALPER_BOT (<5m / same-block) excluded, zero penalty tags."
        ),
        "audit_summary": {
            "total_wallets_in_db": total_wallets,
            "total_swaps_in_db": total_swaps,
            "wallet_scores_in_db": db_scores_count,
            "basic_fifo_candidates": n_basic_fifo,
            "elite_edge_count": len(elite_rows),
            "db_max_ts": max_ts,
        },
        "tier_counts": dict(sorted(tier_counts.items())),
        "horizon_counts": dict(sorted(horizon_counts.items())),
        "wallets": elite_rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(REPO / "data" / "topwallet.db"))
    ap.add_argument("--out", default=str(REPO / "results" / "elite_copytrade_wallets.json"))
    args = ap.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    contract = build_contract(Path(args.db), out_path.parent)
    out_path.write_text(json.dumps(contract, indent=2) + "\n", encoding="utf-8")
    print(
        f"Exported {contract['audit_summary']['elite_edge_count']} ELITE_EDGE wallets -> {out_path} "
        f"| horizons={contract['horizon_counts']} | tiers={contract['tier_counts']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
