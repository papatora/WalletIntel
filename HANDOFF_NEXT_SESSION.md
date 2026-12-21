# HANDOFF — STATUS TERBARU & PANDUAN SESI BERIKUTNYA (2026-12-21 / S-72)

> Dokumen ringkas agar sesi berikutnya langsung nyambung tanpa kehilangan konteks.
> Detail lengkap historis dan angka terverifikasi ada di `PRE_COMPACT.md` (**S-70, S-71, S-72**) dan `docs/FIXED_LEDGER.md`.

---

## WAJIB BACA DULU DI AWAL SESI

1. `PRE_COMPACT.md` — baca **SNAPSHOT S-71** dan **SNAPSHOT S-72** di bagian paling bawah.
2. `SECURITY_POLICY.md` — scraping/heavy pipeline = VPS only (`TOPWALLET_RUN_ENV=vps`); jangan sentuh repo luar (`CalloutTracker/`, `TokenSniper/` tetap read-only); jangan pernah pakai solver CAPTCHA/2captcha.
3. `docs/FIXED_LEDGER.md` — daftar bug yang sudah tuntas & terverifikasi (JANGAN re-open).
4. Konvensi laporan: selalu tag **[VPS]** (78.31.250.202, `/opt/topwallet`) atau **[PC]** (lokal Windows `C:\Users\ROG\Documents\ClaudeCode\AlphaIntel\WalletIntel`, `.venv\Scripts\python.exe`). Jangan pernah mencetak raw key `.env`. Jangan pernah meninggalkan background task berjalan saat membalas user.

---

## KONDISI SAAT INI (terverifikasi 2026-12-21 / S-72)

- **Tests `[PC]`**: `.venv\Scripts\python.exe -m pytest -q` → **`127 passed, 2 warnings`**.
- **Engine `[VPS]` sengaja DIJEDA sementara (anti-spam Alchemy)**:
  - Selama 16–20 Des, `topwallet-supervisor` menyelesaikan **15 siklus penuh tanpa OOM (`NRestarts=0`, `0` OOM)**.
  - Seluruh 6 key Alchemy aktif (`RPC 2..7`) penuh kuota bulanan (`429 Monthly capacity limit exceeded`), `RPC 0` belum mengaktifkan `ROBINHOOD_MAINNET`, `RPC 1` `team inactive`.
  - `.env` di `[VPS]` (backup `/opt/topwallet/.env.bak.20261221`) dan `[PC]` (backup `backups/env.bak.20261221`) kini hanya berisi `EVM_RPC_ENDPOINTS=https://rpc.mainnet.chain.robinhood.com` (`0` Alchemy aktif).
  - `topwallet-supervisor.service` = **`inactive`**, cron `watchdog.py` & `volume_sweep.py` di-pause (`# PAUSED_20261221_ALCHEMY_FULL`). `trending_scanner.py` (GMGN) dan layanan VPS lain tidak disentuh. Disk kosong VPS = **`12 GB Avail`**.
- **Data & Ranking Terbaru (`20 Des`, tersinkron `[VPS]` + `[PC]`)**:
  - VPS full DB / `results/stats.json`: `448,085` wallets (raw `449,020`), `6,645,866` swaps (raw `6,660,695`), **`149` verified `wallet_scores`**, **`64 ELITE_EDGE`** (`10 WHALE_ASLI`, `35 MID`, `19 MICRO`; `48 HUMAN_SCALPER`, `10 SWING_TRADER`, `6 MOONBAG_DIAMOND`).
  - Local DB `[PC]` (pasca `night_delta.py` + `kerucutkan.py`): `5,411.1 MB` (`−1,670.3 MB`), `max_ts 2026-12-20 11:57:33`, `wallet_labels.json`: `187,465` wallets / `241,522` rows.
  - Playbook `[PC]`: **`SMART (net>0): 593` (bersih `199`)**, `confluence: 145`, `priced_fallback: 0`.
  - Explorer `dataset.py` `[PC]`: `pricing_mode="historical"`, `priced_fallback=0`, `calibrated=[]`, `price_points=11,090,528`.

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
