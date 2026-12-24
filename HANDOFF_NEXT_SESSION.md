# HANDOFF — STATUS TERBARU & PANDUAN SESI BERIKUTNYA (2026-12-24 / S-74)

> Dokumen ringkas agar sesi berikutnya langsung nyambung tanpa kehilangan konteks.
> Detail lengkap historis dan angka terverifikasi ada di `PRE_COMPACT.md` (**S-70..S-74**) dan `docs/FIXED_LEDGER.md`.

---

## WAJIB BACA DULU DI AWAL SESI

1. `PRE_COMPACT.md` — baca **SNAPSHOT S-72, S-73, S-74** di bagian paling bawah.
2. `SECURITY_POLICY.md` — scraping/heavy pipeline = VPS only (`TOPWALLET_RUN_ENV=vps`); jangan sentuh repo luar (`CalloutTracker/`, `TokenSniper/` tetap read-only); jangan pernah pakai solver CAPTCHA/2captcha.
3. `docs/FIXED_LEDGER.md` — daftar bug yang sudah tuntas & terverifikasi (JANGAN re-open).
4. Konvensi laporan: selalu tag **[VPS]** (78.31.250.202, `/opt/topwallet`) atau **[PC]** (lokal Windows `C:\Users\ROG\Documents\ClaudeCode\AlphaIntel\WalletIntel`, `.venv\Scripts\python.exe`). Jangan pernah mencetak raw key `.env`. Jangan pernah meninggalkan background task berjalan saat membalas user.

---

## KONDISI SAAT INI (terverifikasi 2026-12-24 23:36 WIB / S-74)

- **GitHub PAT & Tests `[PC]` + `[VPS]`**: PAT terbaru aktif (`papatora`, `push=True, admin=True`), remote `origin main` sinkron (`83ea314`). Unit tests `.venv\Scripts\python.exe -m pytest -q`: **`130 passed, 2 warnings`**.
- **Engine `[VPS]` kembali AKTIF dalam MODE HEMAT CU (`RPC 8` `alch_2...bSBN`)**:
  - 6 bug pemboros CU Alchemy sudah diperbaiki & di-deploy (`83ea314`): free public RPC (`EVM_RPC_ENDPOINTS=https://rpc.mainnet.chain.robinhood.com`) dipisah dari `ALCHEMY_API_KEYS` (`RPC 8` saja), circuit breaker 24 jam pada `401/403/429 quota`, `stage_discover` reuse DB decimals + skip duplicate `token_holders()`, `enrich_wallets` pakai 1 all-token incremental fetch (`fromBlock`).
  - Jadwal hemat `[VPS]`: `SUPERVISOR_CHECK_INTERVAL=21600` (6 jam), `ENRICH_REFRESH_LIMIT=120`, `ENRICH_MAX_PAGES_PER_WALLET=3`, `TRADER_PAGES_PER_TOKEN=1`, `MAX_TOKENS=150`, `volume_sweep.py` `0 */2 * * *`, `trending_scanner.py` `15 */3 * * *`.
  - Startup terverifikasi: `topwallet-supervisor.service` = **`active`**, **`NRestarts=0`**, RSS **`16 MB`**, `stage_discover` tuntas **5 detik**, **`0` error `429`/`403`**, disk **`12 GB Avail`**, RAM avail **`4,561 MB`**.
- **Data & Verifikasi Terbaru (`[VPS]` + `[PC]`)**:
  - Baseline DB sebelum siklus `RPC 8` pertama: `max_swap = 2026-12-20 11:57:33` (`449,020` wallets, `6,660,695` swaps, `149` verified `wallet_scores`, **`64 ELITE_EDGE`**).
  - Audit EOA `ELITE_EDGE` (`results/onchain_verification_20261224.json`): **`64/64` valid EOA (`56` EOA murni + `8` EIP-7702 EOA, `0` CONTRACT, `0` ERR)**.
  - GMGN `wallet_pool.json`: **`12,448` wallets** (`1,853` runs, `24 Des`).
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
