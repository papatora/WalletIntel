"""Rapikan GENERALIST (mandat user 2026-10-05): GENERALIST = label UNTUK wallet
yang TIDAK punya label lain. Wallet multi-label tidak boleh membawa GENERALIST.

S-51 tambahan: pecah GENERALIST besar jadi bucket yang lebih bermakna & rapi:
  - DORMANT  : swap 1-2 dan tidak aktif >= 30 hari (blok) — bukan NOISE (bukan
               tepat 1 swap / masih ada tx), hanya tidur.
  - ACTIVE_MIN : swap >= 3 dan aktif <= 30 hari, tanpa label khusus — trader
               aktif kecil yang belum lolos klasifikasi.
Semua idempoten. Jalankan SETELAH night_delta.

Pemakaian: python scripts/dedupe_generalist.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DB = REPO / "data" / "topwallet.db"
IDLE_DAYS = 30
# Note: Robinhood Chain testnet blocks ~0.1-0.25s; block offsets are misleading
# compared to SwapEvent.ts wall-clock timestamps. Use SwapEvent.ts directly!


def main() -> int:
    conn = sqlite3.connect(DB, timeout=60)
    conn.execute("pragma busy_timeout=60000")
    now = datetime.now(timezone.utc).isoformat()

    # ---- 1. buang GENERALIST dari wallet multi-label --------------------
    multi = [r[0] for r in conn.execute("""
        select wallet_address from wallet_labels
        group by wallet_address
        having count(distinct label) > 1
           and sum(case when label='GENERALIST' then 1 else 0 end) > 0
    """)]
    conn.executemany(
        "delete from wallet_labels where wallet_address=? and label='GENERALIST'",
        [(a,) for a in multi])
    print(f"GENERALIST duplikat dihapus: {len(multi)} wallet")

    # S-51h (audit): bucket sisa (ACTIVE_MIN/DORMANT) juga TIDAK BOLEH menempel
    # di wallet yang punya label khusus (21 kasus CT+ACTIVE_MIN ditemukan audit).
    for bucket in ("ACTIVE_MIN", "DORMANT"):
        multi2 = [r[0] for r in conn.execute("""
            select wallet_address from wallet_labels
            group by wallet_address
            having sum(case when label = ? then 1 else 0 end) > 0
               and sum(case when label not in (?, 'GENERALIST') then 1 else 0 end) > 0
        """, (bucket, bucket))]
        conn.executemany(
            "delete from wallet_labels where wallet_address=? and label=?",
            [(a, bucket) for a in multi2])
        if multi2:
            print(f"{bucket} duplikat dgn label khusus dihapus: {len(multi2)}")

    # ---- 2. bucket GENERALIST: DORMANT / ACTIVE_MIN (single-scan in Python, index-free) ---
    swap_cnt: dict[str, int] = {}
    swap_max: dict[str, str] = {}
    global_max_ts = ""
    for wa, ts_s in conn.execute("select lower(wallet_address), ts from swap_events"):
        if not wa:
            continue
        swap_cnt[wa] = swap_cnt.get(wa, 0) + 1
        tstr = str(ts_s or "")
        if tstr > swap_max.get(wa, ""):
            swap_max[wa] = tstr
        if tstr > global_max_ts:
            global_max_ts = tstr

    if global_max_ts:
        ref_dt = datetime.strptime(global_max_ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    else:
        ref_dt = datetime.now(timezone.utc)
    cutoff_ts = (ref_dt - timedelta(days=IDLE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")

    lbls_by_w: dict[str, set[str]] = {}
    raw_addr_by_lower: dict[str, set[str]] = {}
    for raw_wa, lbl in conn.execute("select wallet_address, label from wallet_labels"):
        wa = (raw_wa or "").lower()
        lbls_by_w.setdefault(wa, set()).add(lbl)
        raw_addr_by_lower.setdefault(wa, set()).add(raw_wa)

    # Demote expired ACTIVE_MIN labels using exact indexed wallet_address=? (no lower() scan!)
    stale_active = [
        a for a, sset in lbls_by_w.items()
        if "ACTIVE_MIN" in sset and swap_max.get(a, "") < cutoff_ts
    ]
    if stale_active:
        delete_rows = [
            (raw_a,)
            for a in stale_active
            for raw_a in raw_addr_by_lower.get(a, (a,))
        ]
        conn.executemany(
            "delete from wallet_labels where wallet_address=? and label='ACTIVE_MIN'",
            delete_rows,
        )
        for a in stale_active:
            lbls_by_w[a].discard("ACTIVE_MIN")
        print(f"ACTIVE_MIN kedaluwarsa (>30h) dihapus: {len(stale_active)} wallet")

    dormant = [
        a for a, sset in lbls_by_w.items()
        if sset == {"GENERALIST"} and 1 <= swap_cnt.get(a, 0) <= 2 and swap_max.get(a, "") < cutoff_ts
    ]
    if dormant:
        ev_dormant = json.dumps({"rule": "1-2 swap, max ts < cutoff 30d", "cutoff_ts": cutoff_ts})
        conn.executemany(
            """insert into wallet_labels (wallet_address, label, confidence,
                 evidence, assigned_at)
               values (?, 'DORMANT', 0.9, ?, ?)
               on conflict(wallet_address, label) do nothing""",
            [(a, ev_dormant, now) for a in dormant],
        )
    print(f"DORMANT dicatat: {len(dormant)} wallet")

    active = [
        a for a, sset in lbls_by_w.items()
        if sset == {"GENERALIST"} and swap_cnt.get(a, 0) >= 3 and swap_max.get(a, "") >= cutoff_ts
    ]
    if active:
        ev_active = json.dumps({"rule": ">=3 swap & aktif <=30 hari; belum lolos klasifikasi lain",
                                "cutoff_ts": cutoff_ts})
        conn.executemany(
            """insert into wallet_labels (wallet_address, label, confidence,
                 evidence, assigned_at)
               values (?, 'ACTIVE_MIN', 0.9, ?, ?)
               on conflict(wallet_address, label) do nothing""",
            [(a, ev_active, now) for a in active],
        )
    print(f"ACTIVE_MIN dicatat: {len(active)} wallet")
    conn.commit()
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
