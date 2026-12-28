"""Label POOL_CONTRACT & NOISE — bersihkan leaderboard dari non-trader (S-50c).

POOL_CONTRACT: eth_getCode != 0x → kontrak (pool/arb/router) yang ikut
  tertelan enrichment. Target: top-N |net| + semua labeled non-GENERALIST.
  conf 0.98, evidence {code_len}.
NOISE: total swap == 1 DAN on-chain tidak ada transaksi terbaru (Etherscan V2,
  max_pages=1: blok tx terakhir < cutoff → NOISE). conf 0.90.

Idempoten; hasil → wallet_labels (label POOL_CONTRACT / NOISE).
Setelah jalan: refresh_results_local + POST /api/rebuild.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

DB = REPO / "data" / "topwallet.db"
EOA_CACHE = REPO / "data" / "eoa_checked_cache.json"
PRIORITY = ("INSIDER", "CT_ATTRIBUTED", "WHALE", "WHALE_SUS", "DEV",
            "DEV_SERIAL_RUGGER", "SNIPER", "MEV_BOT", "BOT", "SNIPER_BOT")


def _load_eoa_cache(path: Path) -> set[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {str(a).lower() for a in data if a}
    except (OSError, json.JSONDecodeError):
        pass
    return set()


def _save_eoa_cache(path: Path, checked: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(sorted(checked)), encoding="utf-8")
    tmp.replace(path)


def upsert_label(conn, addr, label, conf, ev, now):
    conn.execute(
        """insert into wallet_labels (wallet_address, label, confidence,
             evidence, assigned_at)
           values (?, ?, ?, ?, ?)
           on conflict(wallet_address, label) do update set
             confidence=excluded.confidence,
             evidence=excluded.evidence,
             assigned_at=excluded.assigned_at""",
        (addr, label, conf, json.dumps(ev), now))


async def pool_contracts(conn, top_n: int, max_rpc: int = 2500,
                         eoa_cache_path: Path | None = EOA_CACHE) -> int:
    from config.settings import settings
    from src.utils.rpc_client import EvmRpcClient

    now = datetime.now(timezone.utc).isoformat()
    have = {r[0].lower() for r in conn.execute(
        "select lower(wallet_address) from wallet_labels where label='POOL_CONTRACT'")}

    # 0. Auto-tag any pools/tokens/infra address present in swap_events without RPC cost
    infra = {r[0].lower() for r in conn.execute("select address from pools") if r[0]}
    infra |= {r[0].lower() for r in conn.execute("select address from tokens") if r[0]}
    infra |= {settings.pool_manager.lower(), settings.weth_address.lower()}
    swap_addrs = {r[0].lower() for r in conn.execute(
        "select distinct lower(wallet_address) from swap_events") if r[0]}
    n_infra = 0
    for addr in sorted((infra & swap_addrs) - have):
        upsert_label(conn, addr, "POOL_CONTRACT", 0.99,
                     {"source": "db_infra_match"}, now)
        have.add(addr)
        n_infra += 1
    if n_infra:
        conn.commit()
        print(f"auto-tagged infra POOL_CONTRACT: {n_infra}", flush=True)

    # 1. Kandidat RPC check: swap_events.usd_value is 100% NULL, rank by active swap count + labeled priority
    eoa_checked = _load_eoa_cache(eoa_cache_path) if eoa_cache_path else set()
    top = [r[0].lower() for r in conn.execute(
        "select lower(wallet_address), count(*) c from swap_events "
        "group by 1 order by c desc limit ?", (top_n,))]
    labeled = [r[0].lower() for r in conn.execute(
        "select distinct lower(wallet_address) from wallet_labels "
        "where label in (" + ",".join("?" * len(PRIORITY)) + ")", PRIORITY)]
    skip = have | eoa_checked
    all_candidates = [a for a in dict.fromkeys(top + labeled) if a not in skip]
    candidates = all_candidates[:max_rpc] if max_rpc > 0 else all_candidates
    print(f"pool-contract check: {len(candidates)} wallet "
          f"(pending={len(all_candidates)}, cached_eoa={len(eoa_checked)}, max_rpc={max_rpc})",
          flush=True)

    if not candidates:
        return n_infra

    cli = EvmRpcClient()
    n_contract = n_infra
    try:
        CH = 100
        for i in range(0, len(candidates), CH):
            chunk = candidates[i:i + CH]
            try:
                res = await cli.batch_call(
                    [("eth_getCode", [a, "latest"]) for a in chunk])
            except Exception as e:
                print(f"  batch {i} err {str(e)[:80]}", flush=True)
                continue
            for a, code in zip(chunk, res):
                code = code if isinstance(code, str) else None
                if not code or code == "0x":
                    eoa_checked.add(a)
                    continue
                # S-50e audit F: EIP-7702 delegated EOA (0xef0100 + 20-byte
                # impl = 23 byte) adalah SMART ACCOUNT, bukan kontrak pool —
                # jangan dilabel (re-run dulu menghasilkan 561 FP).
                if code.startswith("0xef0100") and len(code) == 48:
                    eoa_checked.add(a)
                    continue  # S-51h: 0x + 6 hex + 40 hex = 48 chars (audit F/P0)
                upsert_label(conn, a, "POOL_CONTRACT", 0.98,
                             {"code_len_bytes": (len(code) - 2) // 2}, now)
                n_contract += 1
            conn.commit()
            if eoa_cache_path:
                _save_eoa_cache(eoa_cache_path, eoa_checked)
            print(f"  [{i + len(chunk)}/{len(candidates)}] contracts so far: {n_contract}",
                  flush=True)
    finally:
        await cli.close()
    return n_contract


async def noise(conn, limit: int, idle_days: int) -> int:
    from src.utils.etherscan_client import make_explorer_client
    now = datetime.now(timezone.utc).isoformat()
    cutoff_block = None
    rows = conn.execute("""
        select lower(se.wallet_address), max(se.block_num), count(*)
        from swap_events se
        group by lower(se.wallet_address)
        having count(*) = 1
        order by max(se.block_num) asc
        limit ?
    """, (limit,)).fetchall()
    cand = [r for r in rows if r[0]]
    print(f"noise check: {len(cand)} wallet 1-swap (oldest first)", flush=True)
    cli = make_explorer_client()
    from src.utils.rpc_client import EvmRpcClient
    bn_cli = EvmRpcClient()
    current_block = await bn_cli.block_number()
    cutoff_block = current_block - idle_days * 864_000
    print(f"current_block={current_block:,} cutoff(idle {idle_days}d)={cutoff_block:,}",
          flush=True)
    n_noise = 0
    try:
        for i, (addr, blk, _n) in enumerate(cand, 1):
            try:
                # S-50e audit G: WAJIB sort desc — asc (default lama) mengambil
                # tx TERLAMA sehingga wallet aktif salah dilabel NOISE.
                txs = await cli.address_transactions(addr, max_pages=1, sort="desc")
                last_blk = max((int(t.get("block_number") or 0) for t in txs or []),
                               default=0)
                if last_blk and last_blk < cutoff_block:
                    upsert_label(conn, addr, "NOISE", 0.90,
                                 {"last_onchain_block": last_blk,
                                  "cutoff_block": cutoff_block,
                                  "reason": "1 swap di DB, tidak ada tx on-chain terbaru"},
                                 now)
                    n_noise += 1
            except Exception as e:
                print(f"  [{i}] {addr[:12]} ERR {str(e)[:60]}", flush=True)
            if i % 25 == 0:
                conn.commit()
                print(f"  [{i}/{len(cand)}] noise so far: {n_noise}", flush=True)
            await asyncio.sleep(0.12)
    finally:
        conn.commit()
    return n_noise


async def _noop():
    return None


async def main_async(args):
    conn = sqlite3.connect(DB, timeout=60)
    conn.execute("pragma busy_timeout=60000")
    if args.mode in ("contracts", "all"):
        n = await pool_contracts(conn, args.top_n, max_rpc=args.max_rpc)
        print(f"POOL_CONTRACT baru: {n}")
    if args.mode in ("noise", "all"):
        n = await noise(conn, args.noise_limit, args.idle_days)
        print(f"NOISE baru: {n}")
    conn.close()
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["contracts", "noise", "all"], default="all")
    ap.add_argument("--top-n", type=int, default=2000)
    ap.add_argument("--max-rpc", type=int, default=2500)
    ap.add_argument("--noise-limit", type=int, default=400)
    ap.add_argument("--idle-days", type=int, default=30)
    args = ap.parse_args()
    sys.exit(asyncio.run(main_async(args)))
