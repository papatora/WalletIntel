"""Pipeline orchestrator — discover → prices → enrich → analyze(+rank/export).

Checkpoint/resume model:
  * discovery is idempotent (tokens/pools/wallets upserted, unique keys)
  * wallet enrichment state lives in wallets.status (pending → in_progress →
    enriched/failed/skipped) — an interrupted run simply resumes on `pending`
    and `in_progress` rows
  * price points and swap events are keyed so re-runs replace, not duplicate
"""
from __future__ import annotations

import asyncio
import bisect
import gc
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import settings, STABLE_SYMBOLS
from src.analyze.anti_gaming import apply_filters, cluster_wallets
from src.analyze.position_calculator import (
    CalcPosition,
    PricedEvent,
    PriceWindowLookup,
    attach_timing,
    build_positions,
    build_positions_detailed,
)
from src.analyze.wallet_scorer import (
    composite_score,
    compute_metrics,
    evaluate_elite_edge,
)
from src.db.database import get_session_factory, init_db
from src.db.models import (
    PipelineCheckpoint,
    Pool,
    PricePoint,
    SwapEvent,
    Token,
    Wallet,
    WalletLabel,
    WalletScore,
    WalletTokenInterest,
)
from src.discover.dex_scraper import TokenDiscovery
from src.discover.holder_scraper import (
    BlockscoutClient,
    WalletHit,
    extract_wallet_hits,
)
from src.discover.leaderboard_scraper import fetch_leaderboard_wallets
from src.enrich.price_fetcher import MAX_PRICE_GAP_SECONDS, PriceService
from src.enrich.tx_fetcher import TxFetcher, TradeEvent
from src.rank.export import export_results, eip55
from src.rank.ranker import rank_wallets
from src.utils.db_write_lock import db_write_lock
from src.utils.logger import jlog, setup_logging
from src.utils.rpc_client import EvmRpcClient, V3_SWAP_TOPIC0, v4_swap_topic0

log = logging.getLogger(__name__)

ALL_STAGES = ["discover", "enrich", "prices", "analyze"]
# S-43: jeda tanpa kunci tulis antar stage (detik) — giliran writer latar.
STAGE_YIELD_S = 90


async def _commit_locked(session: AsyncSession, reapply=None, pre_commit=None) -> None:
    """Single DB write door for pipeline: rollback on lock, backoff, optional reapply/pre_commit, retry."""
    last_err: Exception | None = None
    for attempt in range(5):
        async with db_write_lock():
            try:
                if pre_commit is not None:
                    await pre_commit()
                await session.commit()
                return
            except OperationalError as e:
                if "database is locked" not in str(e).lower():
                    raise
                last_err = e
                await session.rollback()
        await asyncio.sleep(min(90.0, 20.0 * (attempt + 1)))
        if reapply is not None:
            await reapply()
    log.error("commit gagal setelah retry (db locked): %s", str(last_err)[:120])
    raise last_err  # type: ignore[misc]


class Pipeline:
    def __init__(self, overrides: dict | None = None):
        self.overrides = overrides or {}
        self.rpc = EvmRpcClient()
        from src.utils.etherscan_client import make_explorer_client

        self.blockscout = make_explorer_client()
        self.tx_fetcher = TxFetcher(self.blockscout)
        self.weights_cfg = settings.load_weights()
        self.session_factory = get_session_factory()
        self.block_time_s: float = 0.25
        self.head_block: int = 0

    def _apply_overrides(self) -> None:
        if "max_tokens" in self.overrides:
            settings.max_tokens = int(self.overrides["max_tokens"])
        if "enrich_limit" in self.overrides:
            settings.enrich_limit_per_run = int(self.overrides["enrich_limit"])
        if "lookback_days" in self.overrides:
            settings.lookback_days = int(self.overrides["lookback_days"])
            settings.price_lookback_days = int(self.overrides["lookback_days"])

    async def run(self, stages: list[str] | None = None) -> dict:
        setup_logging()
        self._apply_overrides()
        await init_db()
        stages = stages or ALL_STAGES
        started = datetime.now(timezone.utc)
        counts: dict = {}
        async with self.session_factory() as session:
            # S-42: AsyncSession TIDAK meneruskan assignment .autoflush ke
            # sync session di bawahnya — fix S-41 (session.autoflush=False)
            # cuma membuat atribut bayangan, autoflush tetap jalan → crash.
            # Yang benar: sync_session.autoflush, dan di level run() supaya
            # semua stage (discover/analyze) bebas autoflush-bomb.
            session.sync_session.autoflush = False
            for idx, stage in enumerate(stages):
                jlog(log, logging.INFO, f"=== stage: {stage} ===")
                # S-43: jeda antar stage — beri jendela writer latar (sweep).
                if idx:
                    await asyncio.sleep(STAGE_YIELD_S)
                # S-45e: TANPA kunci per-stage — kunci level stage membuat
                # track-ca menunggu 30-60 menit di sela tahap fetch panjang
                # (py-spy 2026-09-25: track-ca tidur di _acquire flock selagi
                # pipeline memegang kunci sepanjang prices). Dengan autoflush
                # off, seluruh tulisan DB lewat _commit_locked (kunci hanya
                # selama commit, detik-an) — 'database is locked' tetap
                # mustahil tanpa saling kelaparan. Retry tetap dipasang.
                for attempt in range(5):
                    try:
                        if stage == "discover":
                            counts.update(await self.stage_discover(session))
                        elif stage == "enrich":
                            counts.update(await self.stage_enrich(session))
                        elif stage == "prices":
                            counts.update(await self.stage_prices(session))
                        elif stage == "analyze":
                            counts.update(await self.stage_analyze(session, started))
                        await self._checkpoint(session, stage)
                        session.expunge_all()
                        gc.collect()
                        break
                    except OperationalError as e:
                        if "database is locked" not in str(e).lower() or attempt == 4:
                            raise
                        jlog(log, logging.WARNING, "stage kena db lock — retry",
                             stage=stage, attempt=attempt + 1,
                             err=str(e)[:120])
                        await session.rollback()
                        await asyncio.sleep(60 * (attempt + 1))
        await self.blockscout.close()
        await self.rpc.close()
        return counts

    async def _checkpoint(self, session: AsyncSession, stage: str) -> None:
        row = await session.get(PipelineCheckpoint, stage)
        if row is None:
            row = PipelineCheckpoint(stage=stage)
            session.add(row)
        row.cursor = datetime.now(timezone.utc).isoformat()
        await _commit_locked(session)

    # ---------------- Stage 1: DISCOVER ----------------

    async def stage_discover(self, session: AsyncSession) -> dict:
        tokens = await TokenDiscovery().discover()
        jlog(log, logging.INFO, "discovered tokens", count=len(tokens))

        symbols: dict[str, str] = {}
        # S-45l: commit CHUNKED tiap 40 token — commit satu-geloang
        # (ratusan UPDATE pool sekaligus) bersinggungan dgn writer lain dan
        # melampaui busy_timeout ('database is locked' saat discover,
        # 2026-09-26). Transaksi pendek-pendek, semua di dalam kunci.
        for i, t in enumerate(tokens, 1):
            existing_tok = await session.get(Token, t.address)
            if existing_tok is not None and existing_tok.decimals is not None:
                decimals = int(existing_tok.decimals)
            else:
                decimals = await self._token_decimals_free_first(t.address)
            await self._upsert_token(session, t, decimals)
            if t.pool:
                await self._upsert_pool(session, t)
            symbols[t.address] = t.symbol
            if i % 40 == 0:
                await _commit_locked(session)
        await _commit_locked(session)

        # wallet discovery per token (holders + recent traders); zero-address
        # mints/burns must never become "wallets"
        exclude = {
            settings.pool_manager, settings.weth_address, settings.usdg_address,
            "0x0000000000000000000000000000000000000000",
        }
        wallets_seen: set[str] = set()
        hits_total = 0
        hits_done = 0
        skip_dup_holders = bool(getattr(self.blockscout, "holders_derived_from_transfers", False))
        for t in tokens:
            transfers = await self.blockscout.token_transfers(t.address, settings.trader_pages_per_token)
            holders = (
                []
                if skip_dup_holders
                else await self.blockscout.token_holders(t.address, settings.holders_per_token)
            )
            hits: list[WalletHit] = extract_wallet_hits(t.address, holders, transfers, exclude)
            for hit in hits:
                await self._upsert_wallet_interest(session, hit)
                wallets_seen.add(hit.address)
                hits_total += 1
                hits_done += 1
                if hits_done % 200 == 0:
                    await _commit_locked(session)

        # optional leaderboard source (no-op unless enabled)
        for entry in await fetch_leaderboard_wallets():
            addr = (entry.get("wallet") or "").lower()
            if addr.startswith("0x"):
                hit = WalletHit(address=addr, token_address="", source="leaderboard")
                await self._upsert_wallet_interest(session, hit)
                wallets_seen.add(addr)

        # cap the universe (keep wallets active across the most tokens)
        if len(wallets_seen) > settings.max_wallets:
            stmt = (
                select(WalletTokenInterest.wallet_address, func.count().label("n"))
                .group_by(WalletTokenInterest.wallet_address)
                .order_by(func.count().desc())
                .limit(settings.max_wallets)
            )
            keep = {row[0] for row in (await session.execute(stmt)).all()}
            drop = wallets_seen - keep
            if drop:
                await session.execute(
                    delete(Wallet).where(Wallet.address.in_(drop), Wallet.status == "pending")
                )
                wallets_seen = keep

        await _commit_locked(session)
        counts = {
            "tokens": len(tokens),
            "wallet_candidates": len(wallets_seen),
            "interest_edges": hits_total,
        }
        jlog(log, logging.INFO, "discover complete", **counts)
        return counts

    async def _token_decimals_free_first(self, address: str) -> int:
        try:
            res = await self.rpc.call("eth_call", [{"to": address.lower(), "data": "0x313ce567"}, "latest"])
            if isinstance(res, str) and res.startswith("0x") and len(res) > 2:
                val = int(res, 16)
                if 0 <= val <= 36:
                    return val
        except Exception:
            pass
        return await self._token_decimals(address)

    async def _token_decimals(self, address: str) -> int:
        data = await self.blockscout.token_info(address)
        try:
            return int((data or {}).get("decimals") or 18)
        except (TypeError, ValueError):
            return 18

    async def _upsert_token(self, session: AsyncSession, t, decimals: int) -> None:
        row = await session.get(Token, t.address)
        if row is None:
            row = Token(address=t.address)
            session.add(row)
        row.symbol = t.symbol
        row.name = t.name
        row.decimals = decimals
        row.price_usd = t.price_usd
        row.liquidity_usd = t.liquidity_usd
        row.volume_24h_usd = t.volume_24h_usd

    async def _upsert_pool(self, session: AsyncSession, t) -> None:
        p = t.pool
        row = await session.get(Pool, p.address)
        if row is None:
            row = Pool(address=p.address, token_address=t.address)
            session.add(row)
        row.dex = p.dex
        row.version = p.version
        row.quote_token = p.quote_token
        row.quote_symbol = p.quote_symbol
        row.liquidity_usd = p.liquidity_usd
        row.price_usd = p.price_usd

    async def _upsert_wallet_interest(self, session: AsyncSession, hit: WalletHit) -> None:
        # S-45k: INSERT OR IGNORE level DB — ORM get()-lalu-INSERT kalah
        # balapan dengan writer lain saat snapshot baca sudah usang (loop
        # 869 wallet = puluhan detik; discover proses lain meng-insert
        # wallet yang sama). ON CONFLICT DO NOTHING kebal snapshot.
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        await session.execute(
            sqlite_insert(Wallet)
            .values(address=hit.address, status="pending")
            .on_conflict_do_nothing(index_elements=[Wallet.address]))
        if hit.source:
            await session.execute(
                sqlite_insert(WalletTokenInterest)
                .values(wallet_address=hit.address,
                        token_address=hit.token_address,
                        source=hit.source)
                .on_conflict_do_nothing())

    # ---------------- Stage 2b: PRICES (targeted) ----------------

    async def stage_prices(self, session: AsyncSession) -> dict:
        """Build price series ONLY for tokens candidate wallets actually traded,
        starting from their earliest observed trade — this bounds getLogs work
        to what scoring needs instead of the whole DEX universe."""
        self.head_block = await self.rpc.block_number()
        self.block_time_s = await self._estimate_block_time()

        service = PriceService(self.rpc, session)
        await service.load_pools()
        service.head_hint = self.head_block

        # the public RPC's log index lags the tip — never scan the last
        # SAFE_LOG_LAG blocks (they come back silently empty)
        to_block = max(self.head_block - settings.safe_log_lag_blocks, 1)

        # drop deaf indexers from getLogs rotation before the heavy scans
        from src.utils.rpc_client import v4_swap_topic0

        await self.rpc.probe_log_endpoints(settings.pool_manager, v4_swap_topic0(), to_block)

        lookback_blocks = min(
            int(settings.price_lookback_days * 86400 / max(self.block_time_s, 0.01)),
            self.head_block,
        )
        window_blocks = int(settings.dip_window_days * 86400 / max(self.block_time_s, 0.01))

        pools = (await session.execute(select(Pool))).scalars().all()
        pool_by_token: dict[str, Pool] = {}
        for p in sorted(pools, key=lambda p: p.liquidity_usd or 0, reverse=True):
            pool_by_token.setdefault(p.token_address, p)

        # scan only AROUND the blocks where trades actually happened: merge
        # each token's event blocks into clusters (gaps < CLUSTER_GAP) and
        # price each cluster with a small margin. Full-history scans of active
        # pools cost hundreds of getLogs calls; cluster scans cost 1-3 each
        # and cover exactly the blocks the scorer needs prices for.
        cluster_gap = 30_000
        margin = 5_000
        max_clusters_per_pool = settings.price_max_clusters_per_pool

        built_points = 0
        priced_pools: set[str] = set()
        quotes_needed: set[str] = set()
        tokens_rows = (await session.execute(
            select(SwapEvent.token_address,
                   func.min(SwapEvent.block_num),
                   func.max(SwapEvent.block_num))
            .group_by(SwapEvent.token_address)
        )).all()
        cutoff_block = self.head_block - min(
            int(settings.price_lookback_days * 86400 / max(self.block_time_s, 0.01)),
            self.head_block,
        )

        # ETH-quoted pools need the ETH price series FIRST (they fail otherwise);
        # the WETH/stable pool has no swap events of its own, so cluster scanning
        # never reaches it — build it explicitly over the lookback window.
        eth_needed = any(
            (pool_by_token.get(t).quote_token.lower() in
             (settings.weth_address, "0x0000000000000000000000000000000000000000"))
            for t, _mn, _mx in tokens_rows if pool_by_token.get(t)
        )
        if eth_needed and service._eth_pool:
            eth_pool_row = await session.get(Pool, service._eth_pool)
            if eth_pool_row:
                eth_pts = await service.backfill_pool_forward(
                    eth_pool_row, to_block,
                    max_calls=max(settings.price_max_calls_per_pool, 500),
                )
                built_points += eth_pts
                if eth_pts > 0:
                    await _commit_locked(session, pre_commit=service.persist_pending_timestamps)
                    service.clear_pending_timestamps()
                priced_pools.add(service._eth_pool)
        for token, min_block, max_block in tokens_rows:
            pool = pool_by_token.get(token)
            if pool is None or max_block < cutoff_block:
                continue  # no pool, or all events older than the price window
            blocks = sorted((await session.execute(
                select(SwapEvent.block_num).where(SwapEvent.token_address == token)
            )).scalars().all())
            # merge into clusters
            clusters: list[list[int]] = []
            for b in blocks:
                if clusters and b - clusters[-1][1] <= cluster_gap:
                    clusters[-1][1] = b
                else:
                    clusters.append([b, b])
            clusters = clusters[-max_clusters_per_pool:]  # keep the most recent
            for c0, c1 in clusters:
                f = max(c0 - margin, 1)
                t = min(c1 + margin, to_block)
                if f > t:
                    continue
                # skip clusters already priced (idempotent re-runs stay cheap)
                already = (await session.execute(
                    select(PricePoint.id).where(
                        PricePoint.pool_address == pool.address,
                        PricePoint.block_num >= f,
                        PricePoint.block_num <= t,
                    ).limit(1)
                )).first()
                if already:
                    continue
                try:
                    built_points += await service.build_series_for_pool(
                        pool, f, t,
                        max_calls=settings.price_max_calls_per_pool,
                    )
                    priced_pools.add(pool.address)
                    quotes_needed.add(pool.quote_token.lower())
                    quotes_needed.add(pool.quote_symbol.upper())
                except Exception as e:
                    jlog(log, logging.WARNING, "series build failed",
                         pool=pool.address, error=str(e)[:160])
                    break

        await _commit_locked(session, pre_commit=service.persist_pending_timestamps)
        service.clear_pending_timestamps()
        jlog(log, logging.INFO, "targeted price series built", points=built_points, pools=len(priced_pools))
        return {"price_points": built_points, "pools_priced": len(priced_pools)}

    async def _estimate_block_time(self) -> float:
        """Empirical: timestamps of head and head-1M blocks (no unit guessing)."""
        try:
            span = min(1_000_000, self.head_block - 1)
            ts = await self.rpc.block_timestamps([self.head_block, self.head_block - span])
            head_ts = ts.get(self.head_block)
            old_ts = ts.get(self.head_block - span)
            if head_ts and old_ts and head_ts > old_ts:
                return (head_ts - old_ts) / span
        except Exception as e:
            jlog(log, logging.WARNING, "block time estimate failed", error=str(e)[:120])
        return 0.25

    # ---------------- Stage 2b: ENRICH ----------------

    async def stage_enrich(self, session: AsyncSession) -> dict:
        query = (
            select(Wallet)
            .where(Wallet.status.in_(["pending", "in_progress"]))
            .order_by(Wallet.first_seen.asc())
        )
        wallets = (await session.execute(query)).scalars().all()
        # S-44/S-45b: kohor refresh — wallet 'enriched' dulu one-shot
        # (LB/dashboard statis, swap_max_ts mentok 16 Sep 2026). URUTAN:
        # trader token TERBARU dulu (max first_seen dari interest-nya) —
        # last_active tidak bisa melihat aktivitas pasca-beku karena baru
        # berubah saat swap ter-persist, sedangkan aktivitas kini ada di
        # token yang baru ditemukan (800 refresh pertama by last_active
        # menghasilkan NOL swap baru — bukti 2026-09-25). Tie-break:
        # enriched_at paling tua dulu; NULL = belum pernah di-refresh.
        cutoff = datetime.now(timezone.utc) - timedelta(
            hours=settings.enrich_refresh_hours)
        budget_left = (
            settings.enrich_limit_per_run - len(wallets)
            if settings.enrich_limit_per_run > 0 else settings.enrich_refresh_limit
        )
        if budget_left > 0:
            rows = (await session.execute(text(
                "select w.address from wallets w "
                "join wallet_token_interest i on i.wallet_address = w.address "
                "join tokens t on t.address = i.token_address "
                "where w.status = 'enriched' "
                "and (w.enriched_at is null or w.enriched_at < :cutoff) "
                "group by w.address "
                "order by max(t.first_seen) desc, w.enriched_at asc "
                "limit :lim"),
                {"cutoff": cutoff, "lim": budget_left})).all()
            addrs = [r[0] for r in rows]
            refresh: list[Wallet] = []
            seen: set[str] = set()
            for i in range(0, len(addrs), 500):
                chunk = addrs[i:i + 500]
                got = (await session.execute(
                    select(Wallet).where(Wallet.address.in_(chunk))
                )).scalars().all()
                refresh.extend(got)
                seen.update(chunk)
            order = {a: k for k, a in enumerate(addrs)}
            refresh.sort(key=lambda w: order.get(w.address, 1 << 30))
            wallets = list(wallets) + list(refresh)
            if refresh:
                jlog(log, logging.INFO, "enrich refresh cohort",
                     refreshed=len(refresh),
                     pending=len(wallets) - len(refresh))
        return await self.enrich_wallets(session, wallets)

    async def enrich_wallets(self, session: AsyncSession, wallets: list[Wallet]) -> dict:
        """Enrich an explicit wallet list (used by the pipeline stage AND track-by-CA).

        Blockscout-only (cheap, no RPC): classifies trades and persists them
        WITHOUT prices — the targeted prices stage attaches those later."""
        tokens = (await session.execute(select(Token))).scalars().all()
        pools = (await session.execute(select(Pool))).scalars().all()
        decimals = {t.address: t.decimals for t in tokens}
        # counterparty set per token: its pools + the v4 PoolManager singleton
        counterparties: dict[str, set[str]] = {}
        for p in pools:
            counterparties.setdefault(p.token_address, set()).add(p.address)
        for tok in list(counterparties):
            counterparties[tok].add(settings.pool_manager)
        tracked = set(counterparties)
        tracked -= {settings.usdg_address, settings.weth_address}
        counterparties = {t: cps for t, cps in counterparties.items() if t in tracked}

        # which tracked tokens each wallet was discovered through — enrichment
        # fetches per (wallet, token) via Blockscout's token-filtered endpoint
        interest_rows = (await session.execute(
            select(WalletTokenInterest.wallet_address, WalletTokenInterest.token_address)
            .where(WalletTokenInterest.token_address.in_(tracked))
        )).all()
        interest_map: dict[str, list[str]] = {}
        for wallet_addr, token_addr in interest_rows:
            interest_map.setdefault(wallet_addr, []).append(token_addr)

        wallet_specs = [
            (w.address, "desc" if w.status == "enriched" else "asc")
            for w in wallets
        ]
        # Incremental cursor for refresh wallets (avoids re-scanning from block 0)
        refresh_addrs = [addr for addr, sm in wallet_specs if sm == "desc"]
        max_block_by_wallet: dict[str, int] = {}
        for k in range(0, len(refresh_addrs), 500):
            chunk = refresh_addrs[k:k + 500]
            rows = (await session.execute(
                select(SwapEvent.wallet_address, func.max(SwapEvent.block_num))
                .where(SwapEvent.wallet_address.in_(chunk))
                .group_by(SwapEvent.wallet_address)
            )).all()
            for wa, mb in rows:
                if mb is not None and int(mb) > 0:
                    max_block_by_wallet[wa] = int(mb)

        jlog(log, logging.INFO, "enrich starting", wallets=len(wallet_specs))
        enriched = failed = 0
        for i in range(0, len(wallet_specs), settings.enrich_concurrency):
            batch_specs = wallet_specs[i:i + settings.enrich_concurrency]
            batch_addrs = [addr for addr, _ in batch_specs]
            results = await asyncio.gather(
                *[self._fetch_one(addr, interest_map.get(addr, []),
                                  counterparties, decimals,
                                  sort=sort_mode,
                                  from_block=(max_block_by_wallet[addr] + 1)
                                  if (sort_mode == "desc" and addr in max_block_by_wallet) else None)
                  for addr, sort_mode in batch_specs],
                return_exceptions=True,
            )
            missing_blocks = sorted({
                e.block_num
                for r in results if not isinstance(r, Exception)
                for e in r if e.ts is None
            })
            ts_map = await self.rpc.block_timestamps(missing_blocks) if missing_blocks else {}

            batch_enriched = batch_failed = 0
            last_err: Exception | None = None
            committed = False
            for attempt in range(5):
                batch_enriched = batch_failed = 0
                try:
                    async with db_write_lock():
                        # Drop any pre-lock WAL read snapshot so writes open on latest WAL head
                        await session.rollback()
                        for addr, result in zip(batch_addrs, results):
                            w = await session.get(Wallet, addr)
                            if w is None:
                                continue
                            if isinstance(result, Exception):
                                w.status = "failed"
                                w.error = str(result)[:300]
                                batch_failed += 1
                                continue
                            await self._persist_events(session, w, result, ts_map=ts_map)
                            batch_enriched += 1
                        await session.commit()
                    committed = True
                    break
                except OperationalError as e:
                    if "database is locked" not in str(e).lower() or attempt == 4:
                        raise
                    last_err = e
                    await session.rollback()
                    jlog(log, logging.WARNING, "enrich batch kena db lock — retry",
                         attempt=attempt + 1, batch_start=i, err=str(e)[:120])
                    await asyncio.sleep(min(60.0, 10.0 * (attempt + 1)))
            if not committed and last_err is not None:
                raise last_err
            for addr, result in zip(batch_addrs, results):
                if isinstance(result, Exception):
                    jlog(log, logging.WARNING, "wallet enrich failed",
                         wallet=addr, error=str(result)[:160])
            enriched += batch_enriched
            failed += batch_failed
            jlog(log, logging.INFO, "enrich progress", done=min(i + len(batch_specs), len(wallet_specs)),
                 total=len(wallet_specs), enriched=enriched, failed=failed)
        return {"wallets_enriched": enriched, "wallets_failed": failed}

    async def _fetch_one(self, address: str, interest_tokens: list[str],
                         counterparties: dict[str, set[str]],
                         decimals: dict[str, int], sort: str = "asc",
                         from_block: int | None = None) -> list[TradeEvent]:
        """Network-only part (safe to run concurrently): classify swaps by NET flow per tx.

        When the explorer client supports `supports_all_tokens_fetch` (Alchemy),
        pull all ERC-20 transfers in ONE from+to request (with optional `from_block`
        incremental cursor on refreshes) instead of repeating 2×N per-token queries.
        """
        address = address.lower()
        events: list[TradeEvent] = []
        from src.enrich.tx_fetcher import _parse_amount, _parse_ts

        def _classify_token_items(token: str, items: list[dict], cps: set[str]) -> None:
            by_tx: dict[str, list[dict]] = {}
            for it in items:
                tx = (it.get("transaction_hash") or "").lower()
                if tx:
                    by_tx.setdefault(tx, []).append(it)
            for tx, legs in by_tx.items():
                touched_pool = any(
                    ((leg.get("from") or {}).get("hash") or "").lower() in cps
                    or ((leg.get("to") or {}).get("hash") or "").lower() in cps
                    for leg in legs
                )
                received = sent = 0.0
                block_num = 0
                ts = None
                for leg in legs:
                    src = ((leg.get("from") or {}).get("hash") or "").lower()
                    dst = ((leg.get("to") or {}).get("hash") or "").lower()
                    amount = _parse_amount((leg.get("total") or {}).get("value") or leg.get("value")) or 0.0
                    if dst == address:
                        received += amount
                    elif src == address:
                        sent += amount
                    block_num = block_num or int(leg.get("block_number") or 0)
                    if ts is None:
                        ts = _parse_ts(leg.get("block_timestamp") or leg.get("timestamp"))
                if not touched_pool or block_num == 0:
                    continue
                dec = decimals.get(token, 18)
                net_units = received - sent
                if abs(net_units) <= 0:
                    continue
                side = "BUY" if net_units > 0 else "SELL"
                token_amount = abs(net_units) / (10 ** dec)
                if token_amount <= 0:
                    continue
                events.append(TradeEvent(
                    wallet=address, token=token, side=side, token_amount=token_amount,
                    block_num=block_num, ts=ts, tx_hash=tx,
                ))

        if getattr(self.blockscout, "supports_all_tokens_fetch", False) and interest_tokens:
            max_pg = (
                min(settings.enrich_max_pages_per_wallet, 2)
                if sort == "desc"
                else settings.enrich_max_pages_per_wallet
            )
            kwargs: dict = {"token_filter": None, "sort": sort}
            if from_block is not None and from_block > 0:
                kwargs["from_block"] = from_block
            all_items = await self.blockscout.address_token_transfers(address, max_pg, **kwargs)
            by_token: dict[str, list[dict]] = defaultdict(list)
            for it in all_items:
                tok = ((it.get("token") or {}).get("address") or "").lower()
                if tok in counterparties:
                    by_token[tok].append(it)
            for tok, tok_items in by_token.items():
                _classify_token_items(tok, tok_items, counterparties[tok])
            events.sort(key=lambda e: e.block_num)
            return events

        for token in interest_tokens:
            cps = counterparties.get(token)
            if not cps:
                continue
            items = await self.blockscout.address_token_transfers(
                address, settings.enrich_max_pages_per_wallet, token_filter=token,
                sort=sort,
            )
            _classify_token_items(token, items, cps)
        events.sort(key=lambda e: e.block_num)
        return events

    async def _persist_events(self, session: AsyncSession, wallet: Wallet,
                              events: list[TradeEvent],
                              ts_map: dict[int, float] | None = None) -> None:
        """Main-loop part: fill missing timestamps and persist unpriced swaps
        (prices are attached by the targeted prices stage + analyze lookup).

        S-45i: APPEND-ONLY dengan dedupe (wallet, token, side, tx_hash) —
        dulu delete-all + reinsert membuat refresh menjatuhkan histori lama
        yang berada di luar jendela fetch (swap 442.345→441.127 saat ronde
        pertama, 2026-09-25)."""
        existing: set[tuple] = set()
        rows = await session.execute(
            select(SwapEvent.token_address, SwapEvent.side, SwapEvent.tx_hash)
            .where(SwapEvent.wallet_address == wallet.address))
        for tok, side, tx in rows:
            existing.add((tok, side, (tx or "").lower()))
        if ts_map is None:
            missing_ts_blocks = [e.block_num for e in events if e.ts is None]
            ts_map = await self.rpc.block_timestamps(missing_ts_blocks) if missing_ts_blocks else {}
        seen: set[tuple] = set()
        added: set[tuple] = set()  # S-56b: dup-key yang sudah di-add di loop INI —
        # dua transfer di TX sama (multi-hop route) dgn amount beda lolos dari
        # `seen` tapi menabrak uq_swap (wallet,tx,token,side) saat commit
        # (IntegrityError e3q8, insiden 27 Okt setelah backend Alchemy).
        kept = 0
        for ev in events:
            key = (ev.token, ev.side, ev.block_num, round(ev.token_amount, 12))
            if key in seen:
                continue
            seen.add(key)
            # S-45i: append-only — lewati yang sudah ada (kunci unik DB:
            # wallet+tx+token+side); tanpa delete-all
            dup = (ev.token, ev.side, (ev.tx_hash or "").lower())
            if dup in existing or dup in added:
                continue
            added.add(dup)
            ts = ev.ts or (
                datetime.fromtimestamp(ts_map[ev.block_num], tz=timezone.utc)
                if ev.block_num in ts_map else None
            )
            if ts is None:
                continue
            session.add(SwapEvent(
                wallet_address=wallet.address, token_address=ev.token, ts=ts,
                block_num=ev.block_num, side=ev.side, token_amount=ev.token_amount,
                price_usd=None, usd_value=None, tx_hash=ev.tx_hash,
            ))
            kept += 1
        if kept:
            wallet.last_active = max(ev.ts for ev in events if ev.ts) or wallet.last_active
        wallet.status = "enriched"
        wallet.enriched_at = datetime.now(timezone.utc)
        jlog(log, logging.DEBUG, "wallet events persisted", wallet=wallet.address[:10], kept=kept)

    # ---------------- Stage 3: ANALYZE (+rank+export) ----------------

    async def stage_analyze(self, session: AsyncSession, started: datetime) -> dict:
        ranked = await self.analyze_wallets(session, started=started)
        counts = await self._db_counts(session)
        return counts | {"wallets_ranked": len(ranked)}

    async def analyze_wallets(
        self,
        session: AsyncSession,
        restrict_to: set[str] | None = None,
        started: datetime | None = None,
        do_export: bool = True,
        do_push: bool = True,
        persist_replace: bool = True,
    ) -> list:
        """Score enriched wallets; optionally export/push (full pipeline only).

        Returns the ranked wallet list so track-by-CA can render its own output.
        """
        started = started or datetime.now(timezone.utc)
        # S-41: stage prices meninggalkan jutaan PricePoint ORM di sesi —
        # autoflush pada SETIAP query (32K+ SELECT per-wallet) membangun
        # unitofwork raksasa berulang → beku 7 jam @40% CPU (py-spy:
        # unitofwork.__init__ via Query-invoked autoflush). Matikan
        # autoflush utk fase berat ini; commit eksplisit di bawah yang flush.
        session.sync_session.autoflush = False
        service = PriceService(self.rpc, session)
        await service.load_pools()
        self._verify_service = service  # used by the hard PnL verifier

        tokens = (await session.execute(select(Token))).scalars().all()
        symbols = {t.address: t.symbol or t.address[:8] for t in tokens}
        current_prices = {t.address: t.price_usd for t in tokens if t.price_usd}
        self._decimals = {t.address: t.decimals for t in tokens}

        # Exclude stock/ETF/commodity wrapped tokens (config/sweep_skip_tokens.json)
        # from primary memecoin ELITE_EDGE ranking.
        import json as _json
        excluded_tokens: set[str] = set()
        skip_file = Path("config/sweep_skip_tokens.json")
        if skip_file.exists():
            try:
                skip_cfg = _json.loads(skip_file.read_text(encoding="utf-8"))
                skip_addrs = {a.lower() for a in skip_cfg.get("addresses", []) if a}
                skip_syms = {s.upper() for s in skip_cfg.get("symbols", []) if s}
                excluded_tokens.update(skip_addrs)
                for t in tokens:
                    if (t.symbol or "").upper() in skip_syms:
                        excluded_tokens.add(t.address.lower())
            except Exception as e:
                jlog(log, logging.WARNING, "sweep_skip_tokens load failed", error=str(e)[:120])

        # Load existing DB + override tags so ELITE_EDGE sees penalty history
        db_tags: dict[str, set[str]] = defaultdict(set)
        for lbl_w, lbl_name in (await session.execute(
            select(WalletLabel.wallet_address, WalletLabel.label)
        )).all():
            db_tags[lbl_w.lower()].add(lbl_name)
        from src.analyze.tag_overrides import load_overrides
        for ow, ov in load_overrides(settings.results_dir).items():
            if not isinstance(ov, dict):
                continue
            wset = db_tags[ow.lower()]
            wset.difference_update(ov.get("remove_labels", []) or [])
            wset.update(ov.get("add_labels", []) or [])

        # in-memory sync lookup over active stored price series (shared cache with
        # the verifier; skipping dead pools with 0 swaps saves ~2GB RAM & minutes on VPS)
        active_swap_tokens = {
            r[0].lower()
            for r in (await session.execute(select(SwapEvent.token_address).distinct())).all()
            if r[0]
        } - excluded_tokens
        pools = (await session.execute(select(Pool))).scalars().all()
        series_by_pool: dict[str, tuple[list[int], list[float], list[float]]] = {}
        for p in pools:
            tok_l = (p.token_address or "").lower()
            if tok_l not in active_swap_tokens and p.address != service._eth_pool:
                continue
            pts = await service.get_series(p.address)
            if pts:
                series_by_pool[p.address] = (
                    [q.block for q in pts],
                    [_dt_epoch(q.ts) for q in pts],
                    [q.price_usd for q in pts],
                )
        token_pool = {p.token_address: p.address for p in pools}
        first_block_by_token: dict[str, int] = {}
        for tok, pool in token_pool.items():
            if pool in series_by_pool:
                first_block_by_token[tok] = series_by_pool[pool][0][0]

        lookup = _SeriesLookup(series_by_pool, token_pool)
        window_blocks = int(settings.dip_window_days * 86400 / max(self.block_time_s, 0.01))
        elite_cfg = self.weights_cfg.get("elite_edge", {})
        rt_friction = float(elite_cfg.get("rt_friction_pct", 0.02))
        lat_sec = float(elite_cfg.get("latency_seconds", 30))

        query = select(Wallet.address).where(Wallet.status == "enriched")
        if restrict_to:
            query = query.where(Wallet.address.in_(restrict_to))
        wallet_addrs = list((await session.execute(query)).scalars().all())
        jlog(log, logging.INFO, "analyzing wallets", wallets=len(wallet_addrs))

        scored: list[tuple] = []
        excluded = 0
        wallet_tokens: dict[str, set[str]] = {}
        buys_at: dict[tuple, set] = defaultdict(set)
        sells_at: dict[tuple, set] = defaultdict(set)
        entrants_by_token: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
        thresh_cfg = self.weights_cfg.get("thresholds", {})
        min_pos_req = int(thresh_cfg.get("min_positions", 5))
        min_tok_req = int(thresh_cfg.get("min_distinct_tokens", 3))
        min_sz_req = float(thresh_cfg.get("min_position_size_usd", 10.0))

        BATCH_W = 2000
        for b_start in range(0, len(wallet_addrs), BATCH_W):
            chunk = wallet_addrs[b_start:b_start + BATCH_W]
            ev_rows = (await session.execute(
                select(
                    SwapEvent.wallet_address,
                    SwapEvent.token_address,
                    SwapEvent.side,
                    SwapEvent.token_amount,
                    SwapEvent.price_usd,
                    SwapEvent.ts,
                    SwapEvent.block_num,
                )
                .where(SwapEvent.wallet_address.in_(chunk))
                .order_by(SwapEvent.block_num)
            )).all()
            chunk_evs: dict[str, list[tuple]] = defaultdict(list)
            for row in ev_rows:
                chunk_evs[row[0]].append(row)

            for w_addr in chunk:
                events = chunk_evs.get(w_addr)
                if not events:
                    continue  # keep wallet 'enriched' (never permanently lock out via 'skipped')
                by_token: dict[str, list[PricedEvent]] = {}
                for _wa, tok_addr, side, tok_amt, ev_px, ev_ts, ev_blk in events:
                    if tok_addr.lower() in excluded_tokens:
                        continue
                    price = ev_px or lookup.price_at(
                        tok_addr, ev_blk, at_ts=ev_ts, max_gap_seconds=MAX_PRICE_GAP_SECONDS
                    )
                    if not price:
                        continue  # trade outside any valid price window — cannot be valued
                    by_token.setdefault(tok_addr, []).append(PricedEvent(
                        token=tok_addr, side=side, token_amount=tok_amt,
                        price_usd=price, ts=ev_ts, block_num=ev_blk,
                    ))
                    key = (tok_addr, ev_blk)
                    (buys_at if side == "BUY" else sells_at)[key].add(w_addr)
                if not by_token:
                    continue
                positions: list[CalcPosition] = []
                wallet_buy_vol = 0.0
                wallet_unmatched_sell = 0.0
                for token, evs in by_token.items():
                    cur_price = current_prices.get(token) or lookup.last_price(token)
                    detail = build_positions_detailed(
                        w_addr, token, evs,
                        current_price_usd=cur_price,
                        price_lookup=None, dip_window_blocks=window_blocks,
                    )
                    positions.extend(detail.positions)
                    wallet_buy_vol += detail.buy_vol_usd
                    wallet_unmatched_sell += detail.unmatched_sell_usd

                # Include ALL priced wallet positions in Whale Entry Map (not only scored)
                for p in positions:
                    if p.entry_price_usd and p.size_usd:
                        agg = entrants_by_token[p.token][p.wallet]
                        agg[0] += p.size_usd
                        agg[1] += (p.size_usd / p.entry_price_usd) if p.entry_price_usd else 0.0

                meaningful_n = sum(1 for p in positions if (p.size_usd or 0) >= min_sz_req)
                meaningful_toks = len({p.token for p in positions if (p.size_usd or 0) >= min_sz_req})
                if meaningful_n < min_pos_req or meaningful_toks < min_tok_req:
                    continue

                attach_timing(positions, lookup, window_blocks)

                # Simulate +30s copy-trade entry latency + 2% round-trip friction
                lat30_by_pos: dict[int, float] = {}
                for p in positions:
                    if p.status != "closed":
                        continue
                    size = p.size_usd or 0.0
                    exit_px = p.exit_price_usd or 0.0
                    p_lat = lookup.price_at_ts(
                        p.token, _dt_epoch(p.entry_ts) + lat_sec, max_gap_seconds=MAX_PRICE_GAP_SECONDS
                    )
                    if p_lat and p_lat > 0 and p.entry_price_usd and p.entry_price_usd > 0 and exit_px > 0:
                        eff_entry = max(p_lat, p.entry_price_usd)
                        shares = size / eff_entry
                        proc = shares * exit_px
                        lat30_by_pos[id(p)] = proc - size - rt_friction * (size + proc)
                    else:
                        proc = size + (p.pnl_usd or 0.0)
                        lat30_by_pos[id(p)] = (p.pnl_usd or 0.0) - rt_friction * (size + max(proc, 0.0))

                metrics = compute_metrics(
                    positions, self.weights_cfg,
                    lat30_pnl_by_pos=lat30_by_pos,
                    buy_vol_usd=wallet_buy_vol,
                    unmatched_sell_usd=wallet_unmatched_sell,
                )
                filters = apply_filters(
                    metrics, positions, [e for evs in by_token.values() for e in evs],
                    self.weights_cfg, first_block_by_token,
                )
                if filters.excluded:
                    excluded += 1
                    continue
                wallet_tokens[w_addr] = set(by_token.keys())
                min_pnl = float(thresh_cfg.get("min_realized_pnl_usd", 50.0))
                if (metrics.total_realized_pnl_usd or 0) < min_pnl:
                    excluded += 1
                    continue
                evaluate_elite_edge(
                    metrics, filters.flags, db_tags.get(w_addr), self.weights_cfg,
                )
                score = composite_score(metrics, self.weights_cfg) if metrics else 0.0
                scored.append((w_addr, metrics, positions, score, filters.flags, None))

            done_cnt = min(b_start + BATCH_W, len(wallet_addrs))
            if done_cnt % 40000 == 0 or done_cnt == len(wallet_addrs):
                jlog(log, logging.INFO, "analyze progress",
                     done=done_cnt, total=len(wallet_addrs), scored=len(scored))

        # wash-pair detection (subagent-audit finding): two wallets repeatedly
        # on opposite sides of the same token in the same block
        pair_counts: dict[tuple, int] = defaultdict(int)
        for key, buyers in buys_at.items():
            for b in buyers:
                for sll in sells_at.get(key, ()):  # noqa: B007
                    if b != sll:
                        pair_counts[tuple(sorted((b, sll)))] += 1
        wash_wallets = {w for pair, n in pair_counts.items() if n >= 3 for w in pair}

        clusters = cluster_wallets(wallet_tokens)
        scored = [(w, m, p, s, f + (["WASH_PAIR"] if w in wash_wallets else []), clusters.get(w))
                  for (w, m, p, s, f, _) in scored]

        ranked = rank_wallets(scored, self.weights_cfg)

        # Whale Entry Map per token (conviction rule) from all entrants' VWAPs
        try:
            from src.analyze.whale_map import Entrant, compute_whale_entry_map

            whale_maps = {}
            for tok, wallets_agg in entrants_by_token.items():
                cur = lookup.last_price(tok)
                if not cur:
                    continue
                ents = [Entrant(w, usd / units, usd) for w, (usd, units) in wallets_agg.items()
                        if units > 0 and usd >= 10]
                m = compute_whale_entry_map(tok, ents, cur)
                if m:
                    whale_maps[tok] = {
                        "current_price_usd": m.current_price_usd,
                        "whale_count": m.whale_count,
                        "whale_avg_entry_price": m.whale_avg_entry_price,
                        "pct_whales_at_or_above_current": m.pct_whales_at_or_above_current,
                        "jumbo_above_current": m.jumbo_above_current,
                        "conviction_score": m.conviction_score,
                        "verdict": m.verdict,
                        "whales": m.whales,
                    }
            if whale_maps:
                out = settings.results_dir / "whale_entry_maps.json"
                out.write_text(_json.dumps({
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "maps": whale_maps,
                }, indent=2))
                jlog(log, logging.INFO, "whale entry maps exported", tokens=len(whale_maps))
        except Exception as e:
            jlog(log, logging.WARNING, "whale entry map failed", error=str(e)[:160])

        # --- hard PnL verification: unverified wallets do not ship ---
        if settings.verify_pnl and ranked:
            from src.analyze.pnl_verifier import verify_top_wallets

            counterparties: dict[str, set[str]] = {}
            for p in pools:
                counterparties.setdefault(p.token_address, set()).add(p.address)
            for tok in list(counterparties):
                counterparties[tok].add(settings.pool_manager)
            self._counterparties = counterparties

            await verify_top_wallets(ranked, service, self._rederive_trade)
            before = len(ranked)
            ranked = [e for e in ranked
                      if (e.verification or {}).get("verdict") == "verified"]
            for i, e in enumerate(ranked, start=1):
                e.rank = i
            jlog(log, logging.INFO, "strict verification filter",
                 before=before, shipped=len(ranked))

        await self._persist_scores(session, ranked, replace=persist_replace)
        await _commit_locked(
            session,
            reapply=lambda: self._persist_scores(session, ranked, replace=persist_replace),
        )

        # Free multi-GB price series and scoring dicts before classify_all_wallets
        # to prevent OOM on 8 GB VPS instances.
        scored_count = len(scored)
        series_by_pool.clear()
        service._series_cache.clear()
        service._ts_cache.clear()
        first_block_by_token.clear()
        buys_at.clear()
        sells_at.clear()
        wallet_tokens.clear()
        db_tags.clear()
        scored.clear()
        entrants_by_token.clear()
        token_pool.clear()
        pools.clear()
        tokens.clear()
        self._counterparties = {}
        lookup = None
        session.expunge_all()
        import gc as _gc
        _gc.collect()

        if do_export:
            # --- wallet classification (docs/WALLET_TAXONOMY.md): assign
            # labels + primary type to every wallet with swap history, before
            # the ranked list ships. Never breaks the pipeline. ---
            cls_counts: dict = {}
            try:
                from src.analyze.wallet_classifier import classify_all_wallets

                cls_counts = await classify_all_wallets(session, ranked=ranked)
                jlog(log, logging.INFO, "wallet classification complete",
                     wallets_classified=cls_counts.get("wallets_classified", 0),
                     labels_assigned=cls_counts.get("labels_assigned", 0))
            except Exception as e:
                jlog(log, logging.WARNING, "wallet classification failed",
                     error=str(e)[:200])
            # on-chain verification verdicts (tag_overrides.json) override BOTH
            # wallet_labels table and results/wallet_labels.json.
            try:
                from src.analyze.tag_overrides import apply_overrides_to_db, apply_to_labels_file

                n_db_ovr = await apply_overrides_to_db(session)
                if n_db_ovr:
                    await _commit_locked(session)
                n_ovr = apply_to_labels_file()
                if n_ovr or n_db_ovr:
                    jlog(log, logging.INFO, "on-chain tag overrides applied",
                         wallets=n_ovr, db_wallets=n_db_ovr)
            except Exception as e:
                jlog(log, logging.WARNING, "tag overrides failed",
                     error=str(e)[:160])
            counts = await self._db_counts(session)
            counts.update({"wallets_scored": scored_count, "wallets_excluded": excluded})
            counts.update({k: v for k, v in cls_counts.items() if isinstance(v, int)})
            export_results(ranked, symbols, counts, started)
            if do_push and settings.auto_push_results and settings.github_token:
                from src.utils.github_pusher import push_results

                push_results()
        session.sync_session.autoflush = True
        return ranked

    async def _rederive_trade(self, wallet: str, pos) -> float | None:
        """R2 re-derivation: recompute return multiple from fresh explorer
        transfers + RPC Swap receipt logs + series prices."""
        from src.enrich.tx_fetcher import _parse_amount

        wallet = wallet.lower()
        cps = (self._counterparties or {}).get(pos.token)
        if not cps:
            return None
        items = await self.blockscout.address_token_transfers(wallet, 12, token_filter=pos.token)
        dec = (self._decimals or {}).get(pos.token, 18)
        v4_topic = v4_swap_topic0().lower()
        swap_topics = {V3_SWAP_TOPIC0.lower(), v4_topic}
        tx_swap_cache: dict[str, bool] = {}

        async def _is_swap_tx(tx_hash: str) -> bool:
            if not tx_hash:
                return False
            if tx_hash in tx_swap_cache:
                return tx_swap_cache[tx_hash]
            ok = False
            try:
                receipt = await self.rpc.call("eth_getTransactionReceipt", [tx_hash])
                for lg in (receipt or {}).get("logs", []):
                    topics = lg.get("topics") or []
                    if topics and topics[0].lower() in swap_topics:
                        ok = True
                        break
            except Exception:
                ok = False
            tx_swap_cache[tx_hash] = ok
            return ok

        async def net_units_at(target_blocks: list[int], tol: int = 10) -> float:
            units = 0.0
            for it in items:
                bn = int(it.get("block_number") or 0)
                if not any(abs(bn - b) <= tol for b in target_blocks):
                    continue
                src = ((it.get("from") or {}).get("hash") or "").lower()
                dst = ((it.get("to") or {}).get("hash") or "").lower()
                if dst != wallet and src != wallet:
                    continue
                if not ((dst == wallet and src in cps) or (src == wallet and dst in cps)):
                    tx_hash = (it.get("transaction_hash") or "").lower()
                    if not await _is_swap_tx(tx_hash):
                        continue
                amt = _parse_amount((it.get("total") or {}).get("value") or it.get("value")) or 0.0
                if dst == wallet:
                    units += amt
                else:
                    units -= amt
            return abs(units) / (10 ** dec) if units else 0.0

        entry_blks = list(getattr(pos, "entry_blocks", None) or [])
        if pos.entry_block and pos.entry_block not in entry_blks:
            entry_blks.append(pos.entry_block)
        entry_amt = await net_units_at(entry_blks) if entry_blks else 0.0
        exit_amt = await net_units_at([pos.exit_block]) if pos.exit_block else 0.0
        if entry_amt <= 0 or exit_amt <= 0:
            return None
        svc = self._verify_service
        pe = await svc.price_at(pos.token, pos.entry_block, at_ts=getattr(pos, "entry_ts", None))
        px = await svc.price_at(pos.token, pos.exit_block, at_ts=getattr(pos, "exit_ts", None))
        if not pe or not px:
            return None
        return px / pe

    async def _persist_scores(self, session: AsyncSession, ranked,
                              replace: bool = True) -> None:
        # replace=True (pipeline global): wipe + isi ulang. replace=False
        # (track-by-CA subset): hapus skor HANYA wallet dalam subset — skor
        # global wallet lain tidak boleh hilang.
        if replace:
            await session.execute(delete(WalletScore))
        else:
            addrs = [e.wallet_address for e in ranked]
            if addrs:
                await session.execute(
                    delete(WalletScore).where(WalletScore.wallet_address.in_(addrs)))
        for entry in ranked:
            session.add(WalletScore(
                wallet_address=entry.wallet_address,
                composite_score=entry.composite_score,
                metrics=json_dumps(entry.metrics),
                trading_style=entry.trading_style,
                risk_flags=json_dumps_list(entry.risk_flags),
                cluster_id=entry.cluster_id,
            ))

    async def _db_counts(self, session: AsyncSession) -> dict:
        async def count(model):
            return (await session.execute(select(func.count()).select_from(model))).scalar() or 0

        return {
            "tokens_in_db": await count(Token),
            "pools_in_db": await count(Pool),
            "wallets_in_db": await count(Wallet),
            "swap_events": await count(SwapEvent),
        }


def _dt_epoch(dt: datetime | None) -> float:
    if dt is None:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


class _SeriesLookup(PriceWindowLookup):
    """Sync view over per-pool price series for percentile + valuation math."""

    def __init__(self, series_by_pool, token_pool):
        self.series = series_by_pool
        self.token_pool = token_pool

    def _blocks_prices(self, token: str) -> tuple[list[int], list[float], list[float]] | None:
        pool = self.token_pool.get(token)
        if not pool or pool not in self.series:
            return None
        row = self.series[pool]
        if len(row) == 2:
            b, p = row
            return b, [0.0] * len(b), p
        return row

    def window_prices(self, token: str, block: int, window_blocks: int) -> list[float]:
        bp = self._blocks_prices(token)
        if not bp:
            return []
        blocks, _epochs, prices = bp
        lo = bisect.bisect_left(blocks, block - window_blocks)
        hi = bisect.bisect_right(blocks, block + window_blocks)
        span = hi - lo
        if span > 256:
            step = max(1, span // 256)
            return prices[lo:hi:step]
        return prices[lo:hi]

    def price_at(
        self,
        token: str,
        block: int,
        at_ts: datetime | None = None,
        max_gap_seconds: int = MAX_PRICE_GAP_SECONDS,
    ) -> float | None:
        """Nearest series price at or before `block` (None if future or stale > max_gap_seconds)."""
        bp = self._blocks_prices(token)
        if not bp:
            return None
        blocks, epochs, prices = bp
        idx = bisect.bisect_right(blocks, block) - 1
        if idx < 0:
            return None
        if at_ts is not None and max_gap_seconds > 0 and epochs[idx] > 0:
            gap = _dt_epoch(at_ts) - epochs[idx]
            if gap < 0 or gap > max_gap_seconds:
                return None
        return prices[idx]

    def price_at_ts(
        self,
        token: str,
        target_epoch: float,
        max_gap_seconds: int = MAX_PRICE_GAP_SECONDS,
    ) -> float | None:
        """Nearest series price at or after/before target epoch within max_gap_seconds (for +30s latency)."""
        bp = self._blocks_prices(token)
        if not bp:
            return None
        _blocks, epochs, prices = bp
        if not epochs or epochs[-1] <= 0:
            return None
        idx = bisect.bisect_right(epochs, target_epoch) - 1
        if idx < 0:
            return None
        gap = target_epoch - epochs[idx]
        if gap < 0 or gap > max_gap_seconds:
            return None
        return prices[idx]

    def last_price(self, token: str) -> float | None:
        bp = self._blocks_prices(token)
        return bp[2][-1] if bp else None

    def percentile(self, value: float, window: list[float]) -> float | None:
        if not window:
            return None
        below = sum(1 for p in window if p < value)
        return below / len(window)


def json_dumps(metrics) -> str:
    import json

    d = metrics.__dict__.copy()
    for k, v in list(d.items()):
        if isinstance(v, datetime):
            d[k] = v.isoformat()
    return json.dumps(d, default=str)


def json_dumps_list(items: list[str]) -> str:
    import json

    return json.dumps(items)
