# HANDOFF — STATUS TERBARU & PANDUAN SESI BERIKUTNYA (2026-12-27 / S-75)

> Dokumen ringkas agar sesi berikutnya langsung nyambung tanpa kehilangan konteks.
> Detail lengkap historis dan angka terverifikasi ada di `PRE_COMPACT.md` (**S-70..S-75**) dan `docs/FIXED_LEDGER.md`.

---

## WAJIB BACA DULU DI AWAL SESI

1. `PRE_COMPACT.md` — baca **SNAPSHOT S-74, S-75** di bagian paling bawah.
2. `SECURITY_POLICY.md` — scraping/heavy pipeline = VPS only (`TOPWALLET_RUN_ENV=vps`); jangan sentuh repo luar (`CalloutTracker/`, `TokenSniper/` tetap read-only); jangan pernah pakai solver CAPTCHA/2captcha.
3. `docs/FIXED_LEDGER.md` — daftar bug yang sudah tuntas & terverifikasi (JANGAN re-open).
4. Konvensi laporan: selalu tag **[VPS]** (78.31.250.202, `/opt/topwallet`) atau **[PC]** (lokal Windows `C:\Users\ROG\Documents\ClaudeCode\AlphaIntel\WalletIntel`, `.venv\Scripts\python.exe`). Jangan pernah mencetak raw key `.env`. Jangan pernah meninggalkan background task berjalan saat membalas user.

---

## KONDISI SAAT INI (terverifikasi 2026-12-27 / S-75)

- **GitHub & Tests `[PC]`**: `origin main` sinkron dengan PAT terbaru; `.venv\Scripts\python.exe -m pytest -q` → **`130 passed, 2 warnings`**.
- **Engine `[VPS]` SEHAT & HEMAT CU (terbukti 3 hari penuh)**:
  - `RPC 8` (`alch_2...bSBN`): **`200 OK`**, **`0` error `429`/`403`/parked** di `supervisor_pipeline.log`.
  - `topwallet-supervisor.service` = **`active`**, **`NRestarts=0`**, **`0` OOM**, **`phase="pipeline_done"` (`cycle=8`, `last_exit=0`, `elite_export_exit=0`)**.
  - Resource VPS: Mem avail **`5,008 MB`**, Swap `540/2,047 MB`, Disk **`11 GB Avail`**.
- **Data, Ranking & Verifikasi Terbaru (`27 Des`, `[VPS]` + `[PC]`)**:
  - DB VPS & PC: **`451,007` wallets · `6,716,754` swaps · `11,933,385` `price_points` · `149` verified `wallet_scores` · `max_ts 2026-12-27 11:00:30`**.
  - DB lokal `[PC]` pasca `kerucutkan.py`: **`5,464.8 MB` (−1,689.2 MB)**; `wallet_labels.json`: **`187,603` wallets / `241,785` rows**.
  - **`ELITE_EDGE` (`results/elite_copytrade_wallets.json`)**: **`64` wallet** (`WHALE_ASLI: 8`, `MID: 35`, `MICRO: 21`; `HUMAN_SCALPER: 49`, `SWING_TRADER: 11`, `MOONBAG_DIAMOND: 4`).
  - Audit EOA (`results/onchain_verification_20261227.json`): **`64/64` valid EOA (`56` EOA murni + `8` EIP-7702 EOA, `0` CONTRACT, `0` ERR)**.
  - Playbook `[PC]`: **`SMART (net>0): 573` (bersih `189`)**, **`confluence: 158`**, `priced_fallback: 0`.
  - Explorer `dataset.py` `[PC]`: `pricing_mode="historical"`, `priced_fallback=0`, **`calibrated: 5` pool**, `price_points=11,223,678`.
- **Tindak Lanjut Opsional (Prioritas Rendah)**:
  - Segarkan remote URL auth VPS agar `src.utils.github_pusher` tidak gagal push per siklus.
  - Percepat/batasi `classify_contracts_noise.py --mode contracts` agar tidak timeout 3600s di `post_delta_reapply.py`.
  - `trending_scan.log` masih mencatat temp ban GMGN `429 RATE_LIMIT_BANNED` meskipun `wallet_pool.json` ter-update (`runs=1,881`, `12,448` wallets).

---

## LANGKAH SAAT KEY ALCHEMY BARU / RESET KUOTA TERSEDIA

1. **Aktifkan `ROBINHOOD_MAINNET` pada `RPC 0`** (jika masih punya kuota) atau siapkan key Alchemy baru.
2. Masukkan key yang sehat ke `EVM_RPC_ENDPOINTS` di VPS `/opt/topwallet/.env` (bersama `https://rpc.mainnet.chain.robinhood.com`), **lalu throttle jadwal** agar kuota bulanan tidak habis dalam 5 hari:
   - Set `SUPERVISOR_CHECK_INTERVAL=14400` (4 jam) di unit systemd / `.env`.
   - Ubah cron `volume_sweep.py` dari `*/5` menjadi `*/30` atau `0 * * * *`.
3. Un-comment cron `watchdog.py` & `volume_sweep.py`, lalu `systemctl start topwallet-supervisor`.
4. (Opsional perbaikan kecil) Update `night_delta.py` agar skip `classify_contracts_noise --mode noise` selama Etherscan free plan nonaktif di chain 4663, dan perbarui/hapus fallback `GITHUB_TOKEN` basi di `.env`.

---

## ATURAN KERAS

- **JANGAN bunuh proses VPS sembarangan** (`/opt/seine`, `callout-history`/chrome, `bigshort-bot`, `alpha_scout` bukan milik WalletIntel).
- **Backup pre-audit** ada di `backups/pre-audit-20261213/` (lokal) & `/opt/topwallet/backups/pre-audit-20261213/` (VPS).
- **Jangan timpa `results/elite_copytrade_wallets.json`** hasil full-DB VPS dengan run pada DB lokal yang sudah di-prune `kerucutkan.py`.
- **Zero Dangling Background Tasks**: wajib cek `manage_task(Action="list")` kosong sebelum mengakhiri balasan.
