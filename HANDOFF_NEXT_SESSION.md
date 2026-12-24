# HANDOFF — STATUS TERBARU & PANDUAN SESI BERIKUTNYA (2026-12-24 / S-73)

> Dokumen ringkas agar sesi berikutnya langsung nyambung tanpa kehilangan konteks.
> Detail lengkap historis dan angka terverifikasi ada di `PRE_COMPACT.md` (**S-70, S-71, S-72, S-73**) dan `docs/FIXED_LEDGER.md`.

---

## WAJIB BACA DULU DI AWAL SESI

1. `PRE_COMPACT.md` — baca **SNAPSHOT S-71, S-72, S-73** di bagian paling bawah.
2. `SECURITY_POLICY.md` — scraping/heavy pipeline = VPS only (`TOPWALLET_RUN_ENV=vps`); jangan sentuh repo luar (`CalloutTracker/`, `TokenSniper/` tetap read-only); jangan pernah pakai solver CAPTCHA/2captcha.
3. `docs/FIXED_LEDGER.md` — daftar bug yang sudah tuntas & terverifikasi (JANGAN re-open).
4. Konvensi laporan: selalu tag **[VPS]** (78.31.250.202, `/opt/topwallet`) atau **[PC]** (lokal Windows `C:\Users\ROG\Documents\ClaudeCode\AlphaIntel\WalletIntel`, `.venv\Scripts\python.exe`). Jangan pernah mencetak raw key `.env`. Jangan pernah meninggalkan background task berjalan saat membalas user.

---

## KONDISI SAAT INI (terverifikasi 2026-12-24 / S-73)

- **GitHub PAT & Tests `[PC]` + `[VPS]`**: PAT terbaru aktif (`papatora`, `push=True, admin=True`), diperbarui di `.env` PC/VPS & `origin main` (backlog `836332f..254d341` sudah ter-push penuh). Unit tests `.venv\Scripts\python.exe -m pytest -q`: **`127 passed, 2 warnings`**.
- **Engine `[VPS]` masih DIJEDA (menunggu reset kuota Alchemy / key baru)**:
  - Per **24 Des**: `RPC 2..7` masih `429 Monthly capacity limit exceeded`, `RPC 0` `403` (`ROBINHOOD_MAINNET` belum aktif), `RPC 1` `403` (`team inactive`).
  - `topwallet-supervisor.service` = **`inactive`**, cron `watchdog.py` & `volume_sweep.py` di-pause (`# PAUSED_20261221_ALCHEMY_FULL`). Disk kosong VPS = **`12 GB Avail`**.
  - **Peringatan GMGN `trending_scanner.py`**: cron `*/30` tetap aktif (`wallet_pool.json` ter-sync **`12,448` wallet / `1,853` runs** per `24 Des 14:00 UTC`), namun `trending_scan.log` mencatat `429 RATE_LIMIT_BANNED` sementara pada IP VPS — disarankan throttle ke tiap 2–4 jam (`rps=0.5`).
- **Data & Verifikasi Terbaru (`[VPS]` + `[PC]`)**:
  - DB VPS & PC identik di `max_swap = 2026-12-20 11:57:33` (`449,020` wallets, `6,660,695` swaps, `149` verified `wallet_scores`, **`64 ELITE_EDGE`**).
  - **Audit EOA `ELITE_EDGE` 24 Des (`results/onchain_verification_20261224.json`)**: **`64/64` valid EOA (`56` EOA murni + `8` EIP-7702 EOA, `0` CONTRACT, `0` ERR)** via free Public Robinhood RPC.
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
