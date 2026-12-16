# HANDOFF — STATUS TERBARU & PANDUAN SESI BESOK (2026-12-17 / S-71)

> Dokumen ringkas agar sesi berikutnya langsung nyambung tanpa kehilangan konteks.
> Detail lengkap historis dan angka terverifikasi ada di `PRE_COMPACT.md` (snapshot **S-70 & S-71**) dan `docs/FIXED_LEDGER.md`.

---

## WAJIB BACA DULU DI AWAL SESI

1. `PRE_COMPACT.md` — baca **SNAPSHOT S-70** dan **SNAPSHOT S-71** di bagian paling bawah.
2. `SECURITY_POLICY.md` — scraping/heavy pipeline = VPS only (`TOPWALLET_RUN_ENV=vps`); jangan sentuh repo luar (`CalloutTracker/`, `TokenSniper/` tetap read-only); jangan pernah pakai solver CAPTCHA/2captcha.
3. `docs/FIXED_LEDGER.md` — daftar bug yang sudah tuntas & terverifikasi (JANGAN re-open).
4. Konvensi laporan: selalu pakai tag **[VPS]** (78.31.250.202, `/opt/topwallet`) atau **[PC]** (lokal Windows `C:\Users\ROG\Documents\ClaudeCode\AlphaIntel\WalletIntel`, `.venv\Scripts\python.exe`). Semua angka wajib dari hasil query/command nyata. Jangan pernah tinggalkan background task berjalan saat mengakhiri jawaban.

---

## KONDISI SAAT INI (terverifikasi 2026-12-16 20:55 UTC / 2026-12-17 03:55 WIB)

- **Repo & Tests `[PC]`**: `origin main` di commit `37f380c` (plus update dokumen S-71). Full unit test suite `.venv\Scripts\python.exe -m pytest -q`: **127 passed, 2 warnings**.
- **Engine `[VPS]` berjalan OTONOM semalaman**:
  - `topwallet-supervisor.service` = **`active`**, **`NRestarts=0`**, RSS `supervisor.py` = **16 MB** (OOM 98× & DB-lock sudah diatasi total).
  - `/swapfile` **2 GB** aktif (`vm.swappiness=10`), disk kosong `/` = **13 GB Avail**.
  - Posisi terakhir terpantau `20:55 UTC`: `discover` -> `enrich` (611/611 tanpa lock) -> `prices` (exit `0`) sudah selesai; saat ini sedang menjalankan `phase="pipeline_analyze"` (`analyzing wallets`) dan otomatis akan lanjut ke `export_elite` (`scripts/export_elite_contract.py`) lalu `pipeline_done` & loop periodik tiap jam (`CHECK_INTERVAL=3600`).
- **DB & Results `[PC]`**:
  - DB lokal (`data/topwallet.db`) & `results/night_state.json` masih snapshot **2026-12-07** (`406,089` wallets / `4,093,694` swaps), tertunda delta harian karena fokus audit S-70 & perbaikan VPS S-71.
  - Kontrak `ELITE_EDGE_V1` & hasil audit S-70 (`Dec 13`): `results/elite_copytrade_wallets.json` (`24` wallet), `results/onchain_verification_20261213.json`.

---

## YANG HARUS DILANJUTKAN BESOK (`[PC]` + `[VPS]`)

1. **Verifikasi hasil run otonom semalaman `[VPS]`**:
   - Cek `systemctl is-active topwallet-supervisor`, `NRestarts`, `dmesg -T | grep -i oom | tail -n 10`, `free -m`, `df -h /`.
   - Cek `results/supervisor_status.json` (`phase` / `top_wallets` / `elite_wallets`) dan mtime terbaru `results/stats.json`, `results/top_wallets_latest.json`, `results/elite_copytrade_wallets.json`.
   - SFTP download `results/` terbaru dari VPS ke lokal.
2. **Jalankan Delta Harian `[VPS] -> [PC]`**:
   - Pastikan disk VPS masih cukup (`> 10 GB` free untuk dump+split).
   - Jalankan `.venv\Scripts\python.exe scripts/night_delta.py` (dump VPS -> download -> rebuild `data/topwallet.db` -> `post_delta_reapply.py` -> `kerucutkan.py --apply` -> git push).
3. **Refresh Lokal & Explorer `[PC]`**:
   - Jalankan `.venv\Scripts\python.exe scripts/playbook_smart_confluence.py` pada DB baru.
   - Verifikasi `"Database Local only/html/dataset.py"` menghasilkan `pricing_mode=historical`, `priced_fallback=0`, `calibrated=0`.
   - Re-verify `results/elite_copytrade_wallets.json` terbaru, update `PRE_COMPACT.md` (`S-72`), commit & push ke `origin main`.

---

## ATURAN KERAS ANTI-KESALAHAN (RINGKAS)

- **JANGAN bunuh proses VPS sembarangan**; di VPS ada layanan user lain (`/opt/seine`, `callout-history`/chrome, `bigshort-bot`, `alpha_scout`). Sentuh hanya unit/proses WalletIntel (`topwallet-supervisor`, `src.cli`, `volume_sweep.py`).
- **Semua penulisan SQLite** harus melalui `db_write_lock()` + `session.rollback()` setelah lock; jangan panggil `session.flush()` di luar write lock (kasus `PriceService._timestamps()`).
- **Backup pre-audit** ada di `backups/pre-audit-20261213/` (lokal) & `/opt/topwallet/backups/pre-audit-20261213/` (VPS `6.3G`) — jangan hapus sebelum verifikasi delta & siklus VPS baru aman.
- **Zero Dangling Background Tasks**: sebelum mengirim balasan akhir ke user, WAJIB cek `manage_task(Action="list")` = kosong.
