# HANDOFF — STATUS TERBARU & PANDUAN SESI BERIKUTNYA (2026-12-29 / S-77)

> Dokumen ringkas agar sesi berikutnya langsung nyambung tanpa kehilangan konteks.
> Detail lengkap historis dan angka terverifikasi ada di `PRE_COMPACT.md` (**S-70..S-77**) dan `docs/FIXED_LEDGER.md`.

---

## WAJIB BACA DULU DI AWAL SESI

1. `PRE_COMPACT.md` — baca **SNAPSHOT S-74..S-77** di bagian paling bawah.
2. `SECURITY_POLICY.md` — scraping/heavy pipeline = VPS only (`TOPWALLET_RUN_ENV=vps`); jangan sentuh repo luar (`CalloutTracker/`, `TokenSniper/` tetap read-only); jangan pernah pakai solver CAPTCHA/2captcha.
3. `docs/FIXED_LEDGER.md` — daftar bug yang sudah tuntas & terverifikasi (JANGAN re-open).
4. Konvensi laporan: selalu tag **[VPS]** (78.31.250.202, `/opt/topwallet`) atau **[PC]** (lokal Windows `C:\Users\ROG\Documents\ClaudeCode\AlphaIntel\WalletIntel`, `.venv\Scripts\python.exe`). Jangan pernah mencetak raw key `.env`. Jangan pernah meninggalkan background task berjalan saat membalas user.

---

## KONDISI SAAT INI (terverifikasi 2026-12-29 sore / S-77)

- **GitHub & Tests `[PC]`**: `origin main` sinkron; `.venv\Scripts\python.exe -m pytest -q` → **`132 passed, 2 warnings in 15.51s`**.
- **Engine `[VPS]` SEHAT & HEMAT CU (terbukti 5 hari / 13 siklus penuh)**:
  - `RPC 8` (`alch_2...bSBN`): **`200 OK`**, **`0` error `429`/`403`/parked** di `supervisor_pipeline.log`.
  - `topwallet-supervisor.service` = **`active`**, **`NRestarts=0`**, **`0` OOM**, **`phase="pipeline_done"` (`cycle=13`, `last_exit=0`, `elite_export_exit=0`)**.
  - Resource VPS: Mem avail **`4,934 MB`**, Swap `629/2,047 MB`, Disk **`11 GB Avail`**.
- **Data, Ranking & Verifikasi Terbaru (`29 Des`, `[VPS]` + `[PC]`)**:
  - DB VPS & PC: **`451,329` wallets · `6,748,804` swaps · `11,971,356` `price_points` · `148` verified `wallet_scores` · `max_ts 2026-12-29 05:40:18`**.
  - `night_delta.py` sekarang hanya **`1h5m46s`** (`post_delta_reapply.py` **`559s` tanpa timeout**, bug `sys.path` sudah diperbaiki); DB lokal `[PC]` **`5,471.7 MB` (−1,724.5 MB)**; `wallet_labels.json`: **`178,531` wallets / `200,437` rows**.
  - **`ELITE_EDGE` (`results/elite_copytrade_wallets.json`)**: naik **`64 → 65` wallet** (`WHALE_ASLI: 8`, `MID: 36`, `MICRO: 21`; `HUMAN_SCALPER: 50`, `SWING_TRADER: 11`, `MOONBAG_DIAMOND: 4`). Baru #65: `0x51A84a9B5dA62a7BdBEdA577347A7C0C7C5464B9` (`MID / HUMAN_SCALPER`, FIFO `$622.50`, lat30 no-top1 `$202.54`, LCB `0.4820`, PF `7.99`).
  - Audit EOA (`results/onchain_verification_20261229.json`): **`65/65` valid EOA (`57` EOA murni + `8` EIP-7702 EOA, `0` CONTRACT, `0` ERR)**.
  - Playbook `[PC]`: **`SMART (net>0): 575` (bersih `195`)**, **`confluence: 158`**, `priced_fallback: 0`.
  - Explorer `dataset.py` `[PC]`: `pricing_mode="historical"`, `priced_fallback=0`, **`calibrated: 5` pool**, `price_points=11,265,060`.
- **Tindak Lanjut Opsional (Prioritas Rendah)**:
  - Segarkan remote URL auth VPS agar `src.utils.github_pusher` tidak gagal push per siklus.
  - `trending_scan.log` masih mencatat temp ban GMGN `429 RATE_LIMIT_BANNED` meskipun `wallet_pool.json` ter-update (`runs=1,895`, `12,448` wallets).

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
