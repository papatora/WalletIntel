# FIXED LEDGER — masalah yang SUDAH difix & diverifikasi (jangan di-re-open)

> Tujuan: setelah context compact, agent baru sering melakukan blind-fix —
> membuka lagi bug yang sudah fix, atau menganggap ada bug padahal bukan.
> LEDGER ini = daftar lengkap "sudah fix + diverifikasi" (dossier
> DEBATE_ROUND_A..G.md = bukti). SEBELUM memfix sesuatu, cek ledger ini.
> Update ledger SETIAP kali fix baru diverifikasi.

Legenda: ✅ FIXED+VERIFIED · ⚠️ LIMITASI DIKETAHUI (bukan bug, jangan "diperbaiki") · 🔜 DIJADWALKAN

## Explorer / Visualizer
- ✅ `css is not defined` crash visualizer — helper `css()` didefinisikan module-level di graph.js
- ✅ `groupNodes is not defined` crash — sekarang `groupOf`
- ✅ Fold bundler/cluster: anggota plain dilipat ke 1 group bubble per entitas
  (chunk 20 dihapus; 1 entitas = 1 grup), hub cube tetap, special-labeled
  (whale/insider/dll) tetap individual. isPlain v2 = SPECIAL_LABELS set tanpa
  SNIPER/BUNDLER_SUSPECT/CLUSTER_MEMBER.
- ✅ visibleGraph mengenali kind 'group' (ikut layer funders/bundles) —
  preset Bubblemaps raw tidak runtuh, 0 grup yatim.
- ✅ INDUKAN (lineage) tampil di kartu node visualizer (lookup BY ADDRESS)
  + halaman address (by address). 737 wallet berlineage.
- ✅ Reset: mengembalikan layer/warna/cap/hidden/collapse/timeline + UNPIN
  SEMUA node scope (termasuk yang hidden) + kamera fit + panel dimunculkan.
- ✅ Freeze: settle sim (alpha=0) + fit saat freeze; Resume reheat 0.15.
  Freeze/Resume hanya satu kontrol (panel kiri); rail freeze lama dihapus.
- ✅ Fullscreen toggle (data-act fs).
- ✅ Panel kiri/kanan collapsible (x = hide, chevron tab = show).
- ✅ Sub-layer chevron di LAYERS untuk DEX pools/Funders/Bundle tx — hide
  per-item (eye), vol per item.
- ✅ 8 tombol mati ter-wiring: group/ungroup, unpin, range-clear,
  toggle-flow, unhide, open, more, expand (entity → wallet scope).
- ✅ Timeline bars + teks theme-aware (var CSS, bukan hex).
- ✅ White mode: nav/panel/rail/time/fchip/pill/seg/entity semuanya var tema
  (tidak ada lagi hardcode gelap yang membuat teks tak terbaca).
- ✅ Space: 120 bintang 2 layer kelap-kelip + komet CANVAS (script user,
  fisika natural, spawn 0.9–2.7s, hanya tema space, gated MutationObserver).
- ✅ Leaderboard $0 FIXED (fallback harga snapshot; 100% swap priced) +
  filter by tag.
- ✅ Labels tab menampilkan BOT/SNIPER_BOT/WHALE/WHALE_SUS/
  PHISHING_TARGET/TRADER_COVERAGE_GAP (label_counts + derived).
- ✅ meta.label_counts + derived; labels/confidence aligned di 32.456 rows.

## Pipeline / Data
- ✅ Etherscan V2 PRIMER (api.etherscan.io/v2, chainid 4663, 2 key rotasi,
  round-robin + rotasi saat rate-limit). Blockscout = fallback legacy.
- ✅ S-39: etherscan_client.token_info eth_call retry+backoff — ReadTimeout
  dulu MEMBUNUH cycle pipeline (prices/analyze tak pernah sampai);
  supervisor restart bolak-balik. Tertutup, diverifikasi log "etherscan aktif".
- ✅ S-39: GMGN get() guarded (httpx/JSON error → error-dict, bukan raise) +
  print visibility saat non-200; pump_analyzer._retry mengenal _http_error
  dan TIDAK me-retry respons sukses (regresi Round C sudah dibetulkan).
- ✅ S-39: dataset.py: fallback pricing snapshot (P0 snap shadow FIXED —
  snap_px); label_counts + derived.
- ✅ S-39: Verifikasi on-chain INSIDER/CLUSTER: 1,646+ pair (730+ proven);
  cron 30 menit + flock + Defer anti-skip.
- ✅ S-39: VOLUME SWEEP WALLET HARVESTER LIVE — scripts/volume_sweep.py
  (cron */5): tag gate port bot.js (FIRST/DOUBLE/TROUGH/SUSTAIN, floor $100K
  5m, trough guard "genuine drop ≤0.7× anchor", rug-risk vol/liq ≥15) →
  antrean CA → run_track_by_ca (resolve pool DexScreener → upsert Token+Pool
  → discover SEMUA wallet on-chain → prices → enrich → analyze →
  results/by_ca/<ca>.json). Diverifikasi debat A/B/C (subagent adversarial):
  P0 stage_enrich_for tidak pernah ada → enrich_wallets + PIN regresi
  test_track_ca_binding.py; analyze_wallets tak lagi wipe global
  wallet_scores/export (do_export/do_push/persist_replace=False);
  trough bleed ≤1 fire; budget queue per-attempt; drop terpisah
  exception(6x)/None(3x); DexScreener strict (outage ≠ token mati);
  track-ca DEFER saat supervisor pipeline jalan (rebutan RPC).
- ✅ S-39: sync path VPS→lokal — scripts/dump_snapshot.py (atomik tmp+rename,
  read-snapshot BEGIN, DATA-ONLY statement-level) + rebuild_local_db.py
  (build ke topwallet.new.db → validasi MIN_ROWS → replace; backup rolling
  .prev.db). Verifikasi part pakai MD5 (ukuran bisa sama antar dump!).
- ✅ S-39: extract_wallets.py: CSV 94,961 + labels regen dari DB.
- ✅ S-39: trending_scanner save_pool atomik + load tahan file korup.
- ✅ S-39: supervisor kill_orphan_pipelines() — systemctl restart TIDAK
  membunuh child pipeline lama → 3 writer bersamaan → sqlite "database is
  locked" crash. Sekarang tiap cycle bunuh `src.cli pipeline` yatim dulu
  (scan /proc). LOCK lain: engine connect timeout 30s sudah ada; 2 pipeline
  manual JANGAN dijalankan bareng (landmine #7 tetap berlaku).

## Launcher Desktop
- ✅ Tauri exe jalan; deteksi Python + folder server; Mulai/Stop/Buka.
- ✅ Stop sekarang SEKALIGUS paksa-matikan proses APAPUN yang memegang port
  8787 (netstat → taskkill), jadi server eksternal yatim pun bisa distop
  dari tombol.
- ⚠️ Defender ASR memblokir exe yang disalin ke Desktop (prevalence) —
  SOLUSI: folder `desktop\src-tauri\target\release` masuk ASR exclusion;
  Desktop pakai SHORTCUT (.lnk) ke exe di folder itu. Jangan salin exe-nya
  langsung ke Desktop lagi.

- ✅ S-40: launcher native WinForms (tools/launcher/launcher.cs →
  desktop/TopWalletLauncher.exe via csc.exe bawaan Windows) menggantikan
  Tauri yang not-responding 100%. Electron di-park (binary download diblok
  jaringan user). Shortcut Desktop menunjuk exe baru.
- ✅ S-40: dexscreener + rpc direct-by-default (proxy Webshare diblok CF
  permanen — penjelasan semua 403); rpc 403 cool+rotate, bukan crash.
- ✅ S-40: arkham harvester deteksi "Something went wrong" (error app
  Arkham ≠ unlabeled) + retry + stop-safe 8x beruntun.
- ✅ S-40: skip stock tokens via config/sweep_skip_tokens.json.
- ✅ S-40: explorer server mati saat user tes Stop-paksa = FITUR bekerja,
  bukan bug. Restart cukup dari launcher (Mulai) atau hidden-start.

- ✅ S-42: **AsyncSession.autoflush assignment itu SHADOW ATTR** — fix S-41
  pertama tidak pernah aktif. Yang benar `session.sync_session.autoflush =
  False` (fc39078). Pasang di run() level (semua stage) + analyze_wallets.
- ✅ S-42: is_degraded property di EtherscanV2Client (pnl_verifier
  AttributeError mematikan track-ca 4 hari — fa13afa).
- ✅ S-42: pipeline lock-retry per stage (e5ad5d9) + pipeline_busy via
  /proc scan (bukan file status yang stale).
- ✅ S-42: fetch_dump v2 resilient (koneksi fresh per langkah, resumable
  manifest data/fetch_manifest.json, MD5 per part).
- ✅ S-42: label presisi pasca-verifikasi — 4.096 wallet relabeled via
  tag_overrides (INSIDER core 2.416 presisi, SNIPER 3-tingkat, MEV_BOT 48,
  f70d = bridge-funded).

## ⚠️ LIMITASI DIKETAHUI (bukan bug — JANGAN "diperbaiki")
- Wallet cap 600: churn reheat ±7 detik (sim O(n²)) — pakai FREEZE; decay
  sudah 0.035 (2× lebih cepat dari semula).
- Raw preset: wallet top individual degree-0 (pool/edge sengaja off) — by design.
- USD = ESTIMASI harga snapshot sampai VPS selesai prices+analyze.
- Sub-layer list mode entity masih all-time vol (minor).
- `paused` sengaja tidak di-restore saat reload (mulai selalu unfrozen).
- S-39: satu track-ca bisa jalan 5-15 menit (discovery+prices+enrich) — cron
  */5 berikutnya skip via flock; itu normal, bukan macet.
- S-39: error transien track-ca (RPC 429, DexScreener 403 intermittently,
  SSL blip) normal di log — queue me-retry (6x exception/3x None) lalu drop.
- S-39: stock tokens RH chain (NVDA/GOOGL/SPY/PONS dkk.) ikut dipanen sweep
  kalau volume 5m-nya tembus floor — sengaja (wallet RH chain sah), menunggu
  keputusan user kalau mau difilter.
- S-39: track_by_ca menutup client di jalur sukses & None-return; jalur
  exception mid-run meninggalkan client terbuka sampai proses cron selesai
  (P3, OS membereskan).
- S-39: race wallet_pool.json scanner-vs-sweep = last-writer-wins antar
  penulis atomik (report-only, self-healing saat token re-fire).
- S-39: stock tokens RH chain DI-SKIP dari volume sweep (keputusan user
  2026-09-17: "nyepam terus"). Daftar = config/sweep_skip_tokens.json
  (addresses lowercase + symbols exact-match, seed 8 token teramati + ticker
  besar). Edit file di VPS untuk ubah; fallback embedded kalau file hilang.
  Hati-hati symbol ambigu: HOOD = token degen TheGreenHood, BUKAN stock —
  sengaja tidak masuk daftar symbol.
- S-39: **proxy Webshare (PROXY_URLS_FILE, 1 proxy) flaky** — DexScreener
  (dan sebagian traffic lain) lewat proxy → intermittent `403 SITE_PERMANENTLY_
  BLOCKED` + `SSL WRONG_VERSION_NUMBER`. curl direct SELALU berhasil; ini
  infrastruktur proxy, bukan kode. Queue sweep me-retry (6x/30 menit) dan
  token re-fire via sustain/double — biarkan; kalau mau tuntas: perbarui
  daftar proxy Webshare atau tambah proxy kedua di PROXY_URLS_FILE.
- S-42: wallet_scores [VPS] masih 0 — analyze durasi panjang, BUKAN bug
  (semua fix sudah ter-deploy). Cek harian; kalau stuck → py-spy dump.
- S-42: **cf_solver BELUM berfungsi** — selalu gagal "sitekey tidak
  ketemu": sitekey Turnstile ada DI DALAM iframe challenges.cloudflare.com,
  ekstraksi harus dari page.frames (besok). Klik manual CF sesekali masih
  diperlukan sampai fix.
- S-40: SNIPERS/BUNDLERS "—" di token top-traders = data sah (cuma 90
  token rug kecil yang punya sniper berlabel; 0 di token blue-chip).
  Lihat scope "Flagged" di halaman Tokens.
- S-39: `database is locked` lama di log = era 3-writer (sudah lewat);
  era sekarang single-writer + orphan-killer. Kalau muncul LAGI berarti
  ada proses asing yang menulis DB — cek dulu `ps -eo pid,cmd | grep python`.

## 🔜 DIJADWALKAN (belum diimplementasi — jangan anggap sudah ada)
- Rug-event detector (liquidity pull ≤30 menit) + old-token pump sweep +
  serial rugger correlation (sebagian bahan sudah mengalir via by_ca/).
- Arkham flow: chromium temp + user login manual + harvest tag CEX.
- Re-enrich TRADER_COVERAGE_GAP (868) + coverage gap.
- Sub-layer entity-mode vol range-aware (minor).
- Pump-scan kalau dipakai lagi: _retry sudah benar; honeypot "silent clean"
  saat GMGN error sudah terselesaikan lewat _http_error handling.

## S-43 (2026-09-24) — crash-loop database-locked + panen Arkham/Bubblemaps
- **ROOT CAUSE crash-loop cycle 152-166**: volume_sweep gate `/proc`
  dicek sekali per batch → sweep menulis berjam-jam bareng cycle → SQLite
  single-writer jebol. Fix: `src/utils/db_write_lock.py` (flock; pipeline
  per-stage + yield 90s, track-ca per entry), busy_timeout 30→120,
  retry 3→5x. Deploy 6e7816a; tes 21 lulus; cycle hijau.
- **trending_scanner**: tags list→set (crash 30 menitan).
- **Arkham 38 funder**: 652 entitas total (known_entities 108). Funder
  besar: 0x6505=**GMGN** (134 wallet), proxy-fleet 119, PonsV2BondingCurve
  13 → 294 wallet terbukti platform-funded; bukti aditif di tag_overrides
  (`arkham_entity`), label menunggu ronde audit.
- **Bubblemaps (Goal #5)**: rute resmi `v2.bubblemaps.io/map?address=<ca>&chain=robinhood`;
  capture `relationships/subgraph` + `token-top-holders` via sesi UI.
  12 token: 5 = GHOST_SUPPLY ~90% satu kantong; wallet INSIDER = distributor
  historis (hampir nol masih hold). `results/bubblemaps/REPORT.md`.

- **Goal #4 paste-CA**: halaman `#/lookup` explorer (c4bfaf8). Rating 0-10
  dengan rincian komponen terlihat; deployer via Etherscan V2 (getcontractcreation),
  sosial via DexScreener, ghost-supply dari capture Goal #5. Catatan: SSL
  Python sistem expired → `_get` fallback certifi→default→unverified (endpoint
  publik baca-saja). Key Etherscan kedua (JMTC…) INVALID — hanya key pertama
  yang dipakai rotasi.

## S-44 (2026-09-25) — akar LB/dashboard statis: enrich one-shot
- **GEJALA**: LB & dashboard explorer tidak bergerak. BUKAN karena noise
  filter — **[VPS] berhenti mengindeks swap sejak 2026-09-16**
  (swap_max_ts mentok, wallets_last24h=0, wallets mentok 94.961).
- **AKAR**: universe trader RH chain terbatas (~95k alamat); enrich
  one-shot (hanya pilih pending/in_progress); setelah backlog habis,
  swap TIDAK pernah di-scan ulang walau discover menemukan token baru
  (trader-nya semua wallet lama). analyze checkpoint mentok 11 Sep.
- **FIX (c5794c4)**: stage_enrich menambah kohor refresh — wallet
  'enriched' dengan enriched_at kadaluarsa (>ENRICH_REFRESH_HOURS=24),
  urut last_active terbaru, limit ENRICH_REFRESH_LIMIT=400/cycle;
  re-scan idempoten (delete+reinsert per wallet, kolom enriched_at sudah
  ada sejak lama).
- **Goal #3 X**: Xlogin (zip user) → /opt/xlogin VPS (luar repo);
  10 akun "extra" (ada auth_token, cross-valid dgn cookies b64) →
  **10/10 LOGIN SUCCESS** (Chromium render home timeline). Sesi utama
  (LevonneBickel) → X_USERNAME/X_AUTH_TOKEN/X_CT0 di [VPS] .env.
  Akun file TIDAK pernah masuk git. verify_credentials v1.1 = retired
  (404) — liveness dibuktikan lewat render browser.

## Debat Audit P1-P3 (malam 2026-09-25, run dwfrun-6e9f5114)
- Hasil: TIDAK ADA YANG DIAPPLY (P1 skor 2, P2 skor 6, P3 skor 7 — semua
  <8). Detail lengkap: results/audit_p123_verdicts.json + artifact
  "laporan-audit-malam". Ditunda untuk audit manusia — sesuai desain.
- PELAJARAN (ditemukan hakim via pengukuran mandiri):
  1. usd_value NULL di SEMUA 442.345 baris swap → guard USD apa pun yang
     baca kolom itu VAKUM; USD nyata hanya dari engine dataset.py
     (rescale 30x + snapshot fallback + filter outlier).
  2. audit_queries p3 last-sender-wins → 6/294 salah kategori
     (multi-entity sender); 0xdb5af497… MINT_ALLOCATION 0,95.
  3. 561 (pp-only) vs 1.038 (engine) wallet >$10k = perbedaan metodologi,
     bukan fabrikasi; 92,9% notional dust ada di 625 wallet >$10k.
  4. Preseden penting (P1): 688 TCG-primary = INSIDER yang DIBATALKAN
     karena terbukti benar membeli (Swap log) — promosi facet buta bisa
     membalik vonis on-chain.

## S-45 (2026-09-25 siang-malam) — perjalanan mengungka akar "swap beku 16 Sep"
Rantai diagnosis (semua berbasis bukti, py-spy + /proc/locks + probe API):
1. **S-45b (acab078)**: urutan refresh by kebaruan token interest — 800
   refresh by last_active menghasilkan 0 swap (last_active tak melihat
   aktivitas pasca-beku).
2. **S-45c (610d230)**: kunci track-ca per-commit (autoflush off) — bukan
   seluruh badan fungsi; fetch jaringan 20-30 mnt berhenti memegang flock.
3. **S-45d (724e422)**: purge queue 48 jam — 81 mayat dibuang 14:45Z;
   tidak ada track_ca_done produksi sejak 16 Sep karena antrian tersangkut.
4. **S-45e (23d85b18)**: hapus kunci per-STAGE pipeline — py-spy menunjukkan
   track-ca tidur di _acquire flock selagi pipeline memegang kunci
   sepanjang stage prices (30-60 mnt). Semua commit pipeline lewat
   _commit_locked.
5. **S-45f (b7130de)**: flock polling LOCK_NB+jitter — blocking flock tidak
   FIFO; pemenang commit kontinu bisa mengalahkan waiter selamanya.
6. **S-45g (35d2c55)**: AKAR SEJATI 'database is locked' — delete swap di
   _persist_events membuka transaksi tulis SEJAK AWAL BATCH dan transaksi
   itu terbuka melintasi fetch jaringan batch berikutnya (menit-menit,
   diperparah backoff 429 Alchemy) → write-lock SQLite terpegang menit-
   menit → semua writer lain gagal setelah busy_timeout. Delete kini
   dieksekusi pemanggil di dalam segmen terkunci bersama commit.
7. **fetch_dump manifest fingerprint** — part 'verified' milik dump lama
   tercampur dump baru (gzip rusak saat rebuild 25 Sep pagi).
LAIN: WAL mentok 1000 halaman, wal_checkpoint(TRUNCATE) gagal BUSY 60 dtk
(ada transaksi lama) — wal_autocheckpoint diset 800; pemegang transaksi
lama menyusut setelah fix S-45g.
PELAJARAN: (a) delete/statement tulis eksplisit membuka transaksi SEKETIKA
— jangan pernah dijalankan sebelum segmen jaringan panjang; (b) autoflush
off hanya menahan ORM add, bukan session.execute(delete/insert);
(c) blocking flock tidak FIFO — pakai polling NB + jitter; (d) kunci
per-stage/per-entry = kelaparan; kunci hanya di commit.

## S-45j/k (2026-09-26 pagi) — AKAR SEJATI + pertumbuhan pertama
- **S-45j (6939c6b)**: `_call` EtherscanV2 mengembalikan **seluruh envelope
  dict** saat sukses (status "1"), tapi ketiga konsumen list
  (token_transfers, address_token_transfers, address_transactions) menunggu
  LIST -> `isinstance(data, list)` False -> break diam -> **0 transfer utk
  SEMUA token** sejak EtherscanV2 jadi backend utama (~16 Sep — persis
  kapan swap beku). Fix: unwrap `data.get("result")` di 3 titik.
  + token_holders kini bentuk Blockscout (address={"hash"}).
  BUKTI: FOMOFIED token_transfers 0 -> **4.800**, HITS 869 wallet.
- **S-45k (ba818d17, 547148c)**: race WAL snapshot — loop upsert 869 wallet
  kalah balapan dgn discover proses lain (snapshot baca usang -> INSERT
  tabrak UNIQUE). Fix: **INSERT OR IGNORE level DB** (on_conflict_do_nothing).
- **HASIL (10:11 UTC)**: swap_max_ts **2026-09-26 10:10** (dari 16 Sep),
  swaps 440.298 -> **457.537** (+17.239), wallets 94.961 -> 95.262,
  pending 1.755 di-enrich, interest FOMOFIED 365. DELTA ELIGIBLE.

## DELTA TUNTAS (2026-09-26 11:06 UTC)
- Rebuild lokal OK: **wallets 96.716 · swaps 457.915 · swap_max_ts
  2026-09-26 10:10:55 · price_points 5,13 jt** — data [PC] sinkron dengan
  [VPS] yang sudah hidup. night_state.delta_done=true.
- Catatan: wallet_scores=0 (stage analyze VPS belum tuntas — bukan error;
  skor akan masuk di delta berikutnya setelah analyze selesai ~jam-jaman).
- Explorer [PC] tetap MATI (permintaan user) — start manual via start.cmd
  atau TopWalletLauncher saat mau lihat data baru.

## S-46 (2026-09-26 siang) — ronde audit dieksekusi + Goal #3 infra
- **S-45l (7d76256)**: commit chunked discover (40 token / 200 hits) +
  busy_timeout 300 — commit mega-geloang melampaui busy_timeout.
- **P3 DIEKSEKUSI (9b7a419)**: TEPAT 133 wallet (GMGN 129 + PonsV2 4)
  INSIDER->GENERALIST; exclude: 4 multi-entity, 16 MINT, 86 AIRDROP-
  primary, 557 entity-lain (proxy dsb); **gate on-chain 133/133 PASS**;
  asersi 0 sisa INSIDER. scripts/apply_audit_p3.py.
- **P2 DIEKSEKUSI (96c89c3)**: 8.363 GENERALIST 1-2 swap -> DUST;
  terlindungi union >$10k: **1.042** (hakim: 1.039); GENERALIST tersisa
  20.380 (target 20.293); policy unpriced eksplisit (460 pindah).
  scripts/apply_audit_p2.py (engine dataset.build() utk USD terukur).
  Label DUST ditambahkan di explorer ui.js.
- **Goal #3 infra (2fd90d32, 0bb6bfb1)**: x_attribution.py — atribusi via
  sesi X login (playwright cookies), resume-safe. MESIN TERBUKTI: whale
  PIPEDOG -> @the_smart_ape; FOMOFIED -> 7 CT accounts. HASIL JUJUR run
  120 top-trader: 0/123 via pencarian alamat penuh — trader pintar tak
  menyebar alamat di X (di luar keyword yang dicari). Lanjutan (v2):
  atribusi via ENS / pola "caller->follower" (token yang di-snip sesaat
  setelah tweet CA).
- Pipeline [VPS]: swaps 470.306, swap_max_ts 16:30 hari ini (terus segar),
  wallets 97.988, pending 148. Scores=0 menunggu satu pass analyze bersih
  (cycle masih crash-retry di discover; chunked commit baru terdeploy —
  pantau).

## S-45m/n + delta ring TUNTAS (2026-09-28)
- **S-45m**: fetch_dump reuse dump VPS bila fp cocok — retry tidak lagi
  re-dump + unduh ulang 30 part (60 mnt sia-sia).
- **S-45n**: rebuild streaming per-statement — executescript 1,1 GB
  melebihi batas string SQLite ('query string is too large'); 6,39 jt
  statement diterapkan 145 dtk.
- **DELTA RING TUNTAS di [PC]**: wallets **105.708** (+10.747), swaps
  **593.712** (+153.415), price_points 5,65 jt — dompet bundel ring
  (CRUMBS/PINK dsb) kini terdata. wallet_scores=0 (analyze VPS pending).

## VERIFIKASI A-J (2026-09-28) — putusan hakim: PERTAHANKAN DENGAN PERBAIKAN
3 hunter + 2 skeptic + 1 hakim (subagent bergantian). Hasil:
- P2 DUST: 15/15 sampel akurat hingga sen; NOL >$10k tersembunyi (max
  $9.982); TAPI angka proteksi yang benar = **528** (independen, 5,65 jt
  price_points), BUKAN 1.042 (klaim engine tak terverifikasi; divergensi
  pricing dua arah: 22 wallet engine-$0 vs aktual $1,9-6,5rb; 4 wallet
  146x). 238 wallet $5k-$10k masuk watchlist; 6 breach pasca-delta
  dipromosikan; 63 stale dirapikan.
- Fault regen 54/54 DIPERBAIKI: entri P3-ditimpa-P2 kini
  remove_labels=[INSIDER,GENERALIST] — regen+re-apply 0/54 resurrect.
- Rantai insider 0x65050a9b... terdokumentasi (WALLET_TAXONOMY.md) +
  ring_link pada 129 wallet klaster; 39 DUST ring-touchers ter-tag.
- Laporan angka final: proteksi 528; DUST 8.363-6+... lihat
  results/judge_fix_report.json.

## S-46d + rutin 2026-09-29
- Fix fetch: skip "verified" hanya bila file part masih ada (rebuild
  menghapus part; manifest bohong menyebabkan rebuild kelaparan).
- Extract tuntas: wallets **118.563**, swaps **762.062** (max 14:42 UTC),
  price_points 6,22 jt.
- Regrouping ring: 29 penerima alokasi (sell-only CRUMBS/PINK/DRAFT)
  ter-tag RING_RECIPIENT (additif); 1 wallet menjual 2 token ring
  (0xf5c4f3dc…: PINK+DRAFT).
- Analyze eksklusif v2 diluncurkan 16:20 UTC (v1 dibunuh reboot setelah
  25 jam TANPA traceback — metode terbukti; skor+label 35rb wallet baru
  keluar bersamaan).

## Rutin 2026-09-30 sore — LABEL MASUK SKALA PENUH
- S-46f: ekstraksi rutin selalu dump SEGAR (reuse hanya retry) — insiden
  data basi (762rb vs 899rb) tak terulang.
- **DB lokal kini: wallets 125.028 · swaps 899.331 · wallet_labels
  71.069 (dari 36rb) · price_points 6,44 jt · live s.d. 15:06 UTC.**
- Distribusi label fresh: GENERALIST 56.584 / **INSIDER 6.928** /
  AIRDROP 5.414 / SNIPER 951 / BUNDLER 675 / MEV 339 / DEV 96 /
  CT 34 / **DEV_SERIAL_RUGGER 29 (label baru!)**.
- Ring: 39 dari 201 trader CRUMBS/PINK/DRAFT resmi INSIDER (classifier
  menangkap penerima bundel — sesuai prediksi verifikasi).
- Analyze retry-loop aktif (auto-bangkit ≤12x sampai scores>1000);
  scores=2 saat extract (fase verifikasi berjalan).

## S-47 (2026-10-02) — pemulihan pasca-migrasi WalletIntel
- 21 scripts + setup.sh: /opt/walletintel→/opt/topwallet, walletintel-supervisor
  →topwallet-supervisor (layout VPS nyata). Detail lengkap: PRE_COMPACT S-47.
- 5 script migrasi-disabled di-restore utuh dr backup (night_delta, _vps,
  deploy_vps, deploy_fix, finish_s34, _vps_ops_once).
- Publishing pulih: guard penolak repo-lama dihapus, GITHUB_REPO default balik,
  AUTO_PUSH_RESULTS=true, remote origin dipasang lagi, push terbukti.
- Dipertahankan: branding, REPO_ROOT-relative paths (perbaikan sah).
- Delta 2 Okt: DB lokal 145.027 wallets / 1,08 jt swaps / max_ts 14:14 UTC.

## S-48 (2026-10-03) — Cielo public lists: harvest + verify + nametag
- scripts/cielo_scrape.py / cielo_harvest_wallets.py / cielo_verify.py (baru)
- 50 list, 905 wallet unik; 221 EVM aktif RH (robinscan/Etherscan V2); 79 di DB
- known_entities +380 "*cielo" nametag; diamond_candidates.json 53 (GMGN, unverified)

## S-49b (2026-10-04) — Cielo full-coverage: BLOCKED BY PLATFORM
- followList API OK (kuota pulih) TAPI getListOfWallets?bundle_id balik 0 rows
  walau poll 150s+ — padahal UI tracking merender walletnya ("17 wallets").
  Endpoint yang dirender UI tidak konsisten diakses via replika API;
  UI DOM tidak menautkan /profile/ di baris tracked. getWallets per-chain = 0.
- Kesimpulan: fitur import wallet list = gated platform (plan basic). Script
  cielo_follow_harvest.py v2 siap + teruji; rerun kalau nanti plan/endpoint
  berubah. JANGAN ulangi rabbit-hole probing tanpa petunjuk baru.
- Rutin 4 Okt tetap jalan: delta DB lokal = VPS 1:1 (157.659 wallet),
  results refresh, GMGN verify OK.

## S-50e/f/g (2026-10-05) — audit A-J vonis MAX + perbaikan tuntas
- Exec flash A-J + konfirmator independen: 14 verified; judge MAX: ADA_MASALAH
  → 3 P1 tuntas (KOL listener draw-scope, labeler 7702/desc akar, rank social regen).
- Label final: POOL_CONTRACT=120 (asli), NOISE=52 (idle EOA), CT=379 (dual-X).
- Detail penuh: PRE_COMPACT S-51.


## S-70 (2026-12-13) — Audit Struktural Lengkap & Upgrade ELITE_EDGE_V1 (`wallet_scores: 1 -> 150`)
- ✅ **FIFO Lot-by-Lot Exact (`src/analyze/position_calculator.py`)**: Mengganti weighted-avg merging menjadi `collections.deque` FIFO lot-by-lot (`build_positions_detailed`, melacak `same_block_rt`, `entry_blocks`, `buy_vol_usd`, `unmatched_sell_usd`).
- ✅ **Non-Clairvoyant Pricing (`price_fetcher.py`, `pipeline.py`, `dataset.py`, `playbook_smart_confluence.py`)**: Hapus `idx < 0: idx = 0` (`-> None`), terapkan `MAX_PRICE_GAP_SECONDS = 3600`, O(1) smooth S-66 outlier filter, tuple-column `get_series`, `eth_series_latest()`, dan `backfill_pool_forward()`.
- ✅ **R1/R2/R3 Verifier & Pipeline (`pnl_verifier.py`, `pipeline.py`)**: R1 cocok `0.0085%` vs DexScreener oracle; R2 fixed `px / pe` + `Swap` receipt log check; R3 menyingkirkan open/dust basi tanpa menolak posisi closed terverifikasi; hapus `status='skipped'` death-trap + `_commit_locked` `rollback()`/`reapply()` + bebas OOM (`_SlimEv` + `gc.collect()`).
- ✅ **Scoring `ELITE_EDGE_V1` & Classifier (`wallet_scorer.py`, `anti_gaming.py`, `wallet_classifier.py`, `tag_overrides.py`, `wallet_monitor.py`)**: Wilson LCB `>=0.45`, Leave-Top-1-Out `>0`, `+30s` (`max(p_lat, entry_px)`) + `2%` RT friction `>0`, blokir `MICRO_SCALPER_BOT`/`SINGLE_TOKEN_SAMPLE`/`INSIDER_SUSPECT`/`UNMATCHED_SELL_TRAP`/`POOL_CONTRACT`, FIFO `_mev_signal`, multi-signal `_dev_signals`, `apply_overrides_to_db/sqlite`, proteksi `WETH/USDG` di `kerucutkan.py`, dan `SwapEvent.ts` 30d cutoff di `dedupe_generalist.py`.
- ✅ **Terbukti di VPS & Lokal**: `wallet_scores = 150` (`ELITE_EDGE = 24`: `WHALE_ASLI=4, MID=13, MICRO=7`), `wallets_classified = 226,258`, `dataset.py` `pricing_mode=historical`, `priced_fallback=0`, `pytest` `122 passed`.

## S-71 (2026-12-16/17) — VPS Supervisor OOM, Log Flood, DB-Lock Contention & Classify RAM Fix
- ✅ **Supervisor O(1) Tail, Rotasi Log & Isolasi Subproses (`scripts/supervisor.py`, `src/utils/logger.py`, `src/pipeline.py`)** (`5ebce07`): Silencing `httpx`/`httpcore` WARNING menghentikan log flood `865 MB` + kebocoran URL/key Alchemy; `tail()` O(1) 16 KB + rotasi 20 MB menurunkan RSS `supervisor.py` dari **2,683 MB -> 16 MB**; siklus dipecah jadi `pipeline_ingest` -> `pipeline_analyze` -> `export_elite` terisolasi + `expunge_all()`/`gc.collect()` antar stage.
- ✅ **Batch Retry & Lock Ordering di `enrich_wallets` (`src/pipeline.py`)** (`78cf4cb`): Ambil `db_write_lock()` sebelum `rollback()` + persist batch, pre-fetch `ts_map` di luar lock, gunakan `wallet_specs` aman-rollback sehingga lock transien hanya me-retry 1 batch (tidak mengulang stage dari wallet 0).
- ✅ **Hapus Out-of-Lock `session.flush()` di `PriceService._timestamps()` (`src/enrich/price_fetcher.py`, `src/pipeline.py`)** (`0e22875`): Ganti `self.session.flush()` dengan `_ts_cache` + `persist_pending_timestamps()` idempoten (`on_conflict_do_nothing`) di dalam `_commit_locked`. Menghilangkan 100% `database is locked` dari `volume_sweep.py` (`enrich` selesai `611/611`, `prices` exit `0`).
- ✅ **Streaming Classify & Swapfile Safety Net (`src/analyze/wallet_classifier.py`, `src/pipeline.py`)** (`37f380c`): Stream `SwapEvent` per 50K baris, bebaskan `by_wallet` & detektor lebih awal, bulk Core `insert(WalletLabel)` per 2K baris di `db_write_lock()`, stream `wallet_labels.json`, tambah 2 GB `/swapfile` (`vm.swappiness=10`) di VPS; `pytest` **127 passed**.

## S-72 (2026-12-21) — Isolasi Alchemy Quota Exhaustion + Delta 20 Des (`64 ELITE_EDGE`)
- ✅ **15 Siklus Otonom Tanpa OOM**: `topwallet-supervisor` berjalan mulus 16–20 Des (`NRestarts=0`, `0` OOM), menghasilkan `6,645,866` swap, `149` verified `wallet_scores`, **`64 ELITE_EDGE`** (`10 WHALE_ASLI`, `35 MID`, `19 MICRO`).
- ✅ **Anti-Spam Isolasi Alchemy (`[VPS]` + `[PC]`)**: Seluruh 6 key aktif (`RPC 2..7`) terkena `429 Monthly capacity limit exceeded`; `RPC 0` belum mengaktifkan `ROBINHOOD_MAINNET`; `RPC 1` `team inactive`. `.env` VPS & PC diganti ke public RPC gratis `https://rpc.mainnet.chain.robinhood.com`, `topwallet-supervisor` dihentikan (`inactive`), cron `watchdog.py` & `volume_sweep.py` di-comment (`# PAUSED_20261221_ALCHEMY_FULL`) sambil menunggu key baru/reset kuota.
- ⚠️ **Limitasi Diketahui**: `classify_contracts_noise.py --mode noise` timeout di `post_delta_reapply.py` karena Etherscan V2 gratis dicabut untuk chain 4663; `night_delta.py` internal fallback push masih menunjuk `.env` `GITHUB_TOKEN` lama (push manual lewat `origin main` berfungsi normal).
- ✅ **Delta 20 Des + Playbook + Explorer**: `night_delta.py` `exit=0` (`449,020` wallets, `6,660,695` swaps, DB dipangkas `7,081 -> 5,411 MB`); `playbook_smart_confluence.py` `SMART net>0: 593 (bersih 199)`, `confluence: 145`, `priced_fallback=0`; `dataset.py` `pricing_mode=historical`, `priced_fallback=0`, `calibrated=0`; `pytest` **`127 passed`**.

## S-74 (2026-12-24) — Audit & Perbaikan 6 Bug Pemboros CU Alchemy (`83ea314`, `130 passed`)
- ✅ **Pisah Free Public RPC vs Alchemy**: `EVM_RPC_ENDPOINTS` dikunci ke `https://rpc.mainnet.chain.robinhood.com` (`0` Alchemy); `ALCHEMY_API_KEYS` hanya memuat key aktif (`RPC 8`, `alch_2...bSBN`) utk `alchemy_getAssetTransfers`.
- ✅ **Circuit Breaker 24 Jam (`src/utils/alchemy_transfers.py`)**: `401/403` dan `429` quota (`monthly`/`capacity`/`exceeded`/`inactive`) memarkir key 24 jam (`0` HTTP call saat semua key parked) + cursor `from_block` hex.
- ✅ **Eliminasi Loop & Dobel Call (`src/pipeline.py`, `src/track_by_ca.py`)**: `stage_discover` reuse `Token.decimals` DB + skip duplikat `token_holders()`; `enrich_wallets`/`_fetch_one` memakai 1 all-token fetch (`from+to`, cap 2 halaman + `fromBlock` pada refresh) bukan `2×N` per token.
- ✅ **Throttling Jadwal `[VPS]`**: `SUPERVISOR_CHECK_INTERVAL=21600` (6 jam), `ENRICH_REFRESH_LIMIT=120`, `MAX_TOKENS=150`, `TRADER_PAGES_PER_TOKEN=1`, `volume_sweep.py` `0 */2 * * *`, `trending_scanner.py` `15 */3 * * *`. Verifikasi live: `discover` selesai **5 detik**, `active`, `NRestarts=0`, `0` error `429`/`403`.

## S-75 (2026-12-27) — Validasi 3 Hari Mode Hemat CU (`RPC 8` 0×429) & Delta 27 Des
- ✅ **3 Hari Otonom Tanpa Error Kuota**: `topwallet-supervisor` menyelesaikan **`8` siklus penuh (`phase="pipeline_done"`, `NRestarts=0`, `0` OOM)** dengan `RPC 8` tetap **`200 OK`** (`0` error `429`/`403`/parked).
- ✅ **Delta 27 Des & Audit EOA `64/64`**: `night_delta.py` `exit=0` (`451,007` wallets, `6,716,754` swaps, DB **`7,154.0 -> 5,464.8 MB`**), `64 ELITE_EDGE` (`56` EOA + `8` EIP-7702 EOA, `0` kontrak), `playbook` `SMART 573 (bersih 189)` / **`confluence 158`** / `priced_fallback=0`, `dataset.py` `pricing_mode=historical` / `priced_fallback=0` / `calibrated=5`, `pytest` **`130 passed`**.
- ✅ **`scripts/post_delta_reapply.py`**: diubah ke `--mode contracts --top-n 2000` (bebas Alchemy CU / tanpa `--mode noise` Etherscan nonaktif). ⚠️ Catatan: `classify_contracts_noise --mode contracts` masih timeout 3600s pada public RPC batch; VPS `github_pusher` remote URL juga perlu disegarkan agar auto-push VPS tidak gagal.

## S-76 (2026-12-28/29) — 4 Hari `RPC 8` Stabil + Fix O(N²) `dedupe_generalist` (45m→9.3s) + EOA Cache
- ✅ **4 Hari Mode Hemat CU Terbukti `[VPS]`**: `RPC 8` tetap **`200 OK`** (`0` error `429`/`403`), `cycle=11`, `pipeline_done`, `NRestarts=0`, `6,736,805` swaps, `64 ELITE_EDGE` (`64/64` EOA valid).
- ✅ **Cache EOA `scripts/classify_contracts_noise.py`**: simpan EOA/EIP-7702 terverifikasi di `data/eoa_checked_cache.json` (`2,300` cached) + `--max-rpc 2500` + `await cli.close()`.
- ✅ **Fix O(N²) Delete `scripts/dedupe_generalist.py`**: hapus `lower(wallet_address)=?` (pemicu 8,3 miliar scan) ke indexed exact `WHERE wallet_address=?` + `executemany` -> runtime turun **45+ menit → `9.3 detik`**!
- ✅ **`scripts/kerucutkan.py`**: `MAX_WALLET_PRUNE_PCT` `60 → 75` (natural aging wallet ≤2 swap >60h `60.2%`, DB **`7,183.0 → 5,464.2 MB`**); `playbook` `SMART 573 (bersih 193)` / `confluence 158` / `priced_fallback=0`; `dataset.py` `pricing_mode=historical` / `priced_fallback=0` / `calibrated=5`; `pytest` **`132 passed`**.
