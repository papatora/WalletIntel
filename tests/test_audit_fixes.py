"""Regression tests for every WalletIntel audit fix and ELITE_EDGE math (no network)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from config.settings import settings
from scripts.kerucutkan import dead_pools_sql_clause, PROTECTED_POOLS
from src.analyze.pnl_verifier import verify_top_wallets
from src.analyze.position_calculator import CalcPosition, PricedEvent, build_positions_detailed
from src.analyze.tag_overrides import apply_overrides_to_db, apply_overrides_to_sqlite
from src.analyze.wallet_classifier import _mev_signal
from src.analyze.wallet_scorer import (
    classify_capital_tier,
    classify_horizon_style,
    compute_metrics,
    evaluate_elite_edge,
    wilson_lcb,
)
from src.db.models import Base, Pool, PricePoint, Token, Wallet, WalletLabel
from src.enrich.price_fetcher import PriceService, SeriesPoint, filter_series_outliers
from src.pipeline import Pipeline, _SeriesLookup, _commit_locked

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
WEIGHTS = settings.load_weights()


def test_exact_fifo_differs_from_weighted_average():
    # Buy 100 @ $1 (blk 10), Buy 100 @ $5 (blk 20), Sell 100 @ $3 (blk 30)
    # Exact FIFO: sells lot 1 ($1 cost) -> realized PnL = +$200 (3.0x), open = $500 @ $5
    events = [
        PricedEvent("0xt", "BUY", 100.0, 1.0, T0, 10),
        PricedEvent("0xt", "BUY", 100.0, 5.0, T0 + timedelta(hours=1), 20),
        PricedEvent("0xt", "SELL", 100.0, 3.0, T0 + timedelta(hours=2), 30),
    ]
    detail = build_positions_detailed("0xw", "0xt", events)
    closed = [p for p in detail.positions if p.status == "closed"]
    open_p = [p for p in detail.positions if p.status == "open"]
    assert len(closed) == 1
    assert closed[0].pnl_usd == pytest.approx(200.0)
    assert closed[0].return_multiple == pytest.approx(3.0)
    assert closed[0].entry_block == 10
    assert len(open_p) == 1
    assert open_p[0].size_usd == pytest.approx(500.0)
    assert open_p[0].entry_price_usd == pytest.approx(5.0)
    assert detail.buy_vol_usd == pytest.approx(600.0)
    assert detail.unmatched_sell_usd == 0.0


def test_series_lookup_rejects_future_price_and_stale_gap():
    pts = filter_series_outliers([
        SeriesPoint(block=100, ts=T0, price_usd=1.0),
        SeriesPoint(block=105, ts=T0 + timedelta(seconds=10), price_usd=1.1),
        SeriesPoint(block=110, ts=T0 + timedelta(seconds=20), price_usd=100.0),  # S-66 spike!
        SeriesPoint(block=115, ts=T0 + timedelta(seconds=30), price_usd=1.05),
        SeriesPoint(block=120, ts=T0 + timedelta(seconds=40), price_usd=1.08),
    ])
    assert all(p.price_usd < 10.0 for p in pts)

    lookup = _SeriesLookup(
        {"0xpool": ([p.block for p in pts], [p.ts.timestamp() for p in pts], [p.price_usd for p in pts])},
        {"0xtok": "0xpool"},
    )
    # No future price when block < first point
    assert lookup.price_at("0xtok", 50, at_ts=T0) is None
    # Valid within 3600s
    assert lookup.price_at("0xtok", 106, at_ts=T0 + timedelta(seconds=20)) == pytest.approx(1.1)
    # Rejected if >3600s gap
    assert lookup.price_at("0xtok", 106, at_ts=T0 + timedelta(seconds=5000)) is None


@pytest.mark.asyncio
async def test_price_service_no_future_and_eth_series_latest():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            s.add(Token(address=settings.weth_address, symbol="WETH", decimals=18))
            s.add(Pool(address="0xwethpool", token_address=settings.weth_address, quote_token="0xusdg", quote_symbol="USDG"))
            s.add(PricePoint(pool_address="0xwethpool", block_num=500, ts=T0, price_usd=3000.0))
            await s.commit()

            svc = PriceService(AsyncMock(), s)
            await svc.load_pools()
            assert await svc.price_at(settings.weth_address, 100) is None  # no future price fallback!
            assert await svc.price_at(settings.weth_address, 600, at_ts=T0 + timedelta(seconds=100)) == 3000.0
            assert await svc.price_at(settings.weth_address, 600, at_ts=T0 + timedelta(hours=2)) is None
            px, ts = await svc.eth_series_latest()
            assert px == 3000.0 and ts is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_verifier_r3_stale_open_does_not_kill_verified_closed(monkeypatch):
    monkeypatch.setattr("src.analyze.pnl_verifier.eth_oracle_usd", AsyncMock(return_value=3000.0))
    fake_price_lookup = SimpleNamespace(
        eth_series_latest=AsyncMock(return_value=(3000.0, datetime.now(timezone.utc))),
        last_point_ts=lambda tok: datetime(2020, 1, 1, tzinfo=timezone.utc) if tok == "0xstale" else datetime.now(timezone.utc),
    )
    closed_positions = [
        CalcPosition("0xw", f"0xt{i}", "closed", T0, T0 + timedelta(hours=2), 100 + i, 200 + i,
                     1.0, 3.0, 100.0, 200.0, 3.0, 2.0)
        for i in range(3)
    ]
    open_stale = CalcPosition("0xw", "0xstale", "open", T0, None, 90, None, 1.0, 5.0, 10.0, None, 5.0, 100.0)
    entry = SimpleNamespace(wallet_address="0xw", positions=closed_positions + [open_stale], verification=None)

    res = await verify_top_wallets([entry], fake_price_lookup, AsyncMock(return_value=3.0))
    assert res["0xw"].verdict == "verified"
    assert open_stale.return_multiple is None  # stale open unrealized stripped


@pytest.mark.asyncio
async def test_rederive_trade_partial_sell_returns_px_over_pe():
    pipe = Pipeline.__new__(Pipeline)
    pipe._counterparties = {"0xt": {"0xpool"}}
    pipe._decimals = {"0xt": 18}
    pipe.blockscout = SimpleNamespace(
        address_token_transfers=AsyncMock(return_value=[
            {
                "block_number": 100,
                "from": {"hash": "0xpool"},
                "to": {"hash": "0xw"},
                "total": {"value": str(100 * 10**18)},
                "transaction_hash": "0xtx1",
            },
            {
                "block_number": 200,
                "from": {"hash": "0xw"},
                "to": {"hash": "0xpool"},
                "total": {"value": str(25 * 10**18)},  # partial 25% sell!
                "transaction_hash": "0xtx2",
            },
        ])
    )
    pipe.rpc = SimpleNamespace(call=AsyncMock(return_value={"logs": []}))
    pipe._verify_service = SimpleNamespace(
        price_at=AsyncMock(side_effect=lambda tok, blk, at_ts=None: 1.0 if blk == 100 else 4.0)
    )
    pos = CalcPosition("0xw", "0xt", "closed", T0, T0 + timedelta(hours=1), 100, 200, 1.0, 4.0, 25.0, 75.0, 4.0, 1.0)
    mult = await pipe._rederive_trade("0xw", pos)
    assert mult == pytest.approx(4.0)  # NOT 0.25 * 4.0 = 1.0!


@pytest.mark.asyncio
async def test_commit_locked_rolls_back_and_reapplies(monkeypatch):
    monkeypatch.setattr("src.pipeline.asyncio.sleep", AsyncMock())
    attempts = {"n": 0}
    reapplied = {"n": 0}

    class FakeSession:
        def __init__(self):
            self.rolled_back = 0

        async def commit(self):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise OperationalError("COMMIT", {}, Exception("database is locked"))

        async def rollback(self):
            self.rolled_back += 1

    async def _reapply():
        reapplied["n"] += 1

    sess = FakeSession()
    await _commit_locked(sess, reapply=_reapply)
    assert attempts["n"] == 2
    assert sess.rolled_back == 1
    assert reapplied["n"] == 1


def test_mev_signal_fifo_no_whale_false_positive_and_catches_same_block():
    # Swing whale with an unmatched initial sell then 35 slow 120m round-trips
    swing_evs = [SimpleNamespace(token_address="0xt", side="SELL", token_amount=50.0, block_num=50, id=1, ts=T0)]
    for i in range(35):
        b_ts = T0 + timedelta(hours=i * 5)
        s_ts = b_ts + timedelta(minutes=120)
        swing_evs.append(SimpleNamespace(token_address="0xt", side="BUY", token_amount=10.0, block_num=100 + i * 20, id=2 + i * 2, ts=b_ts))
        swing_evs.append(SimpleNamespace(token_address="0xt", side="SELL", token_amount=10.0, block_num=110 + i * 20, id=3 + i * 2, ts=s_ts))

    bot_evs = [
        SimpleNamespace(token_address="0xt", side="BUY", token_amount=10.0, block_num=500, id=1, ts=T0),
        SimpleNamespace(token_address="0xt", side="SELL", token_amount=10.0, block_num=500, id=2, ts=T0),
    ]
    res = _mev_signal({"0xwhale": swing_evs, "0xatomicbot": bot_evs})
    assert "0xwhale" not in res
    assert "0xatomicbot" in res and res["0xatomicbot"]["same_block_rts"] == 1


def test_elite_edge_and_segmentation_math():
    assert wilson_lcb(4, 5, 1.645) == pytest.approx(0.4353, abs=1e-3)
    assert wilson_lcb(5, 5, 1.645) > 0.45
    assert classify_horizon_style(0.04, 0) == "MICRO_SCALPER_BOT"
    assert classify_horizon_style(5.0, 1) == "MICRO_SCALPER_BOT"
    assert classify_horizon_style(1.0, 0) == "HUMAN_SCALPER"
    assert classify_horizon_style(12.0, 0) == "SWING_TRADER"
    assert classify_horizon_style(48.0, 0) == "MOONBAG_DIAMOND"
    assert classify_capital_tier(12000.0, 500.0) == "WHALE_ASLI"
    assert classify_capital_tier(2500.0, 300.0) == "MID"
    assert classify_capital_tier(200.0, 50.0) == "MICRO"

    now = T0 + timedelta(days=5)
    positions = [
        CalcPosition("0xw", f"0xt{i}", "closed", T0, T0 + timedelta(hours=6),
                     100 + i, 200 + i, 1.0, 2.0, 1000.0, 1000.0, 2.0, 6.0)
        for i in range(5)
    ]
    m = compute_metrics(positions, WEIGHTS, now=now, buy_vol_usd=5000.0)
    assert m is not None
    passed, reasons = evaluate_elite_edge(m, [], set(), WEIGHTS, now=now)
    assert passed and reasons == []
    # Penalty tag blocks ELITE_EDGE
    passed_bad, reasons_bad = evaluate_elite_edge(m, [], {"DEV_CREATOR"}, WEIGHTS, now=now)
    assert not passed_bad and reasons_bad


@pytest.mark.asyncio
async def test_apply_overrides_to_db_and_sqlite(tmp_path):
    ov = {
        "generated_at": T0.isoformat(),
        "wallets": {
            "0xw1": {
                "remove_labels": ["MEV_BOT"],
                "add_labels": ["SMART_TRACKER"],
                "confidence": {"SMART_TRACKER": 0.92},
                "evidence": {"SMART_TRACKER": {"eoa": True}},
            }
        },
    }
    (tmp_path / "tag_overrides.json").write_text(json.dumps(ov), encoding="utf-8")

    # Sync SQLite test
    db_file = tmp_path / "t.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE wallet_labels (id INTEGER PRIMARY KEY, wallet_address TEXT, label TEXT, confidence REAL, evidence TEXT, assigned_at TEXT)")
    conn.execute("INSERT INTO wallet_labels VALUES (1, '0xw1', 'MEV_BOT', 0.85, '{}', '2026-12-01')")
    conn.commit()
    conn.close()
    assert apply_overrides_to_sqlite(db_file, tmp_path) == 1
    conn = sqlite3.connect(db_file)
    lbls = [r[0] for r in conn.execute("SELECT label FROM wallet_labels WHERE wallet_address='0xw1'").fetchall()]
    conn.close()
    assert lbls == ["SMART_TRACKER"]

    # Async ORM test
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as s:
            s.add(Wallet(address="0xw1"))
            s.add(WalletLabel(wallet_address="0xw1", label="MEV_BOT", confidence=0.85, evidence="{}"))
            await s.commit()
            assert await apply_overrides_to_db(s, tmp_path) == 1
            await s.commit()
            rows = (await s.execute(WalletLabel.__table__.select().where(WalletLabel.wallet_address == "0xw1"))).all()
            assert [r.label for r in rows] == ["SMART_TRACKER"]
    finally:
        await engine.dispose()


def test_kerucutkan_protects_weth_usdg_pool():
    sql = dead_pools_sql_clause()
    for p in PROTECTED_POOLS:
        assert p in sql


def test_supervisor_tail_bounded_and_rotation(tmp_path):
    from scripts.supervisor import _rotate_log_if_large, tail

    log_file = tmp_path / "supervisor_pipeline.log"
    filler = ("x" * 1023 + "\n") * 1100  # > 1 MB
    log_file.write_text(filler + "penultimate line\nfinal line\n", encoding="utf-8")

    res = tail(log_file, n=2)
    assert "penultimate line | final line" == res

    assert _rotate_log_if_large(log_file, max_bytes=1024) is True
    assert not log_file.exists()
    assert (tmp_path / "supervisor_pipeline.log.1").exists()
    # Second call with no file returns False
    assert _rotate_log_if_large(log_file, max_bytes=1024) is False


def test_setup_logging_silences_httpx(monkeypatch):
    import logging
    import src.utils.logger as lmod

    monkeypatch.setattr(lmod, "_CONFIGURED", False)
    lmod.setup_logging()
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


@pytest.mark.asyncio
async def test_enrich_wallets_retries_batch_on_db_lock(monkeypatch):
    from src.enrich.tx_fetcher import TradeEvent

    monkeypatch.setattr("src.pipeline.asyncio.sleep", AsyncMock())
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    pipe = Pipeline.__new__(Pipeline)
    fetch_calls = {"n": 0}

    async def fake_fetch(addr, _interest, _cps, _dec, sort="asc", from_block=None):
        fetch_calls["n"] += 1
        return [TradeEvent(
            wallet=addr,
            token="0xtok",
            side="BUY",
            token_amount=10.0,
            block_num=100,
            ts=T0,
            tx_hash="0xtx1",
        )]

    class FakeRpc:
        async def block_timestamps(self, _blocks):
            return {}

    pipe._fetch_one = fake_fetch
    pipe.rpc = FakeRpc()

    try:
        from config.settings import settings

        monkeypatch.setattr(settings, "enrich_concurrency", 1)
        async with factory() as s:
            w1 = Wallet(address="0xw1", status="pending")
            w2 = Wallet(address="0xw2", status="enriched")
            s.add_all([w1, w2])
            await s.commit()

            orig_commit = s.commit
            commit_calls = {"n": 0}

            async def flaky_commit():
                commit_calls["n"] += 1
                if commit_calls["n"] == 1:
                    raise OperationalError("COMMIT", {}, Exception("database is locked"))
                return await orig_commit()

            monkeypatch.setattr(s, "commit", flaky_commit)
            res = await pipe.enrich_wallets(s, [w1, w2])
            assert res == {"wallets_enriched": 2, "wallets_failed": 0}
            assert fetch_calls["n"] == 2  # did NOT re-fetch batch 1 on lock retry
            assert commit_calls["n"] == 3  # batch1 fail + batch1 retry + batch2 ok
            r1 = await s.get(Wallet, "0xw1")
            r2 = await s.get(Wallet, "0xw2")
            assert r1 is not None and r1.status == "enriched"
            assert r2 is not None and r2.status == "enriched"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_price_service_timestamps_no_flush_and_idempotent_persist():
    from src.db.models import BlockTimestamp
    from src.enrich.price_fetcher import PriceService

    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    rpc_calls = {"n": 0}

    class FakeRpc:
        async def block_timestamps(self, anchors):
            rpc_calls["n"] += 1
            return {a: T0.timestamp() + a for a in anchors}

    try:
        async with factory() as s:
            s.sync_session.autoflush = False
            # Pre-seed block 100 in DB to test on_conflict_do_nothing safety
            s.add(BlockTimestamp(block_num=100, ts=T0))
            await s.commit()

            flush_calls = {"n": 0}
            orig_flush = s.flush

            async def spy_flush(*args, **kwargs):
                flush_calls["n"] += 1
                return await orig_flush(*args, **kwargs)

            s.flush = spy_flush  # type: ignore[method-assign]

            svc = PriceService(FakeRpc(), s)
            ts1 = await svc._timestamps([100, 150, 200])
            assert flush_calls["n"] == 0  # NO out-of-lock flush!
            assert rpc_calls["n"] == 1
            assert set(ts1.keys()) == {100, 150, 200}

            # Second call hits in-memory _ts_cache -> zero RPC calls, zero flush
            ts2 = await svc._timestamps([100, 150, 200])
            assert flush_calls["n"] == 0
            assert rpc_calls["n"] == 1
            assert ts2 == ts1

            # Inject conflicting block 100 into _pending_ts and persist twice cleanly (idempotent retry)
            svc._pending_ts[100] = T0
            written = await svc.persist_pending_timestamps()
            assert written == 3  # 100, 150, 200
            assert await svc.persist_pending_timestamps() == 3  # safe on rollback+retry
            await s.commit()
            svc.clear_pending_timestamps()
            assert await svc.persist_pending_timestamps() == 0

            rows = (await s.execute(BlockTimestamp.__table__.select())).all()
            assert {r.block_num for r in rows} == {100, 150, 200}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_classify_all_wallets_streams_and_bulk_inserts(tmp_path):
    from src.analyze.wallet_classifier import classify_all_wallets
    from src.db.models import Pool, PricePoint, SwapEvent, Token

    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with factory() as s:
            s.add(Token(address="0xt1", symbol="T1", name="Token 1", decimals=18))
            s.add(Pool(
                address="0xp1", token_address="0xt1", dex="v4", version="v4",
                quote_token="0x0", quote_symbol="ETH",
            ))
            s.add(PricePoint(pool_address="0xp1", block_num=100, ts=T0, price_usd=1.0))
            s.add(Wallet(address="0xsniper", status="enriched"))
            s.add(SwapEvent(
                wallet_address="0xsniper", token_address="0xt1", ts=T0,
                block_num=102, side="BUY", token_amount=10.0, price_usd=1.0,
                usd_value=10.0, tx_hash="0xtxa",
            ))
            await s.commit()

            summary = await classify_all_wallets(s, ranked=[], results_dir=tmp_path)
            assert summary["wallets_classified"] == 1
            assert summary["labels_assigned"] >= 1
            rows = (await s.execute(WalletLabel.__table__.select())).all()
            assert len(rows) == summary["labels_assigned"]
            assert any(r.wallet_address == "0xsniper" and r.label == "SNIPER" for r in rows)
            out_doc = json.loads((tmp_path / "wallet_labels.json").read_text(encoding="utf-8"))
            assert "0xsniper" in out_doc["wallets"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_alchemy_circuit_breaker_and_from_block(monkeypatch):
    from src.utils.alchemy_transfers import AlchemyTransfersClient

    monkeypatch.setenv("ALCHEMY_API_KEYS", "k1,k2")
    monkeypatch.setattr("src.utils.alchemy_transfers.asyncio.sleep", AsyncMock())
    cli = AlchemyTransfersClient(rps=100.0)

    seen_params = []
    responses = [
        SimpleNamespace(status_code=429, text='{"error":{"code":429,"message":"Monthly capacity limit exceeded"}}', json=lambda: {}),
        SimpleNamespace(status_code=403, text='{"error":{"code":-32600,"message":"ROBINHOOD_MAINNET is not enabled"}}', json=lambda: {}),
    ]

    class FakeHttp:
        is_closed = False

        async def post(self, url, json):
            seen_params.append((url, json["params"][0]))
            return responses.pop(0) if responses else SimpleNamespace(status_code=200, text="{}", json=lambda: {"result": {"transfers": []}})

    cli._client = FakeHttp()
    res = await cli._rpc("alchemy_getAssetTransfers", [{"category": ["erc20"]}])
    assert res is None
    assert len(seen_params) == 2  # both keys tried once, then parked 24h
    # Subsequent call makes ZERO HTTP requests
    res2 = await cli._rpc("alchemy_getAssetTransfers", [{"category": ["erc20"]}])
    assert res2 is None
    assert len(seen_params) == 2

    # Unpark key 0 and verify from_block is encoded as hex
    cli._parked_until.clear()
    await cli.address_token_transfers("0xabc", max_pages=1, sort="desc", from_block=12345)
    assert seen_params[-1][1]["fromBlock"] == hex(12345)
    assert seen_params[-1][1]["order"] == "desc"


@pytest.mark.asyncio
async def test_pipeline_fetch_one_all_tokens_single_call():
    pipe = Pipeline.__new__(Pipeline)
    calls = []

    class FakeAlchemy:
        supports_all_tokens_fetch = True

        async def address_token_transfers(self, wallet, max_pages, token_filter=None, sort="asc", from_block=None):
            calls.append((wallet, max_pages, token_filter, sort, from_block))
            return [
                {
                    "from": {"hash": "0xpool1"}, "to": {"hash": wallet},
                    "token": {"address": "0xt1"}, "total": {"value": str(5 * 10 ** 18)},
                    "block_number": 200, "timestamp": str(int(T0.timestamp())), "transaction_hash": "0xtx1",
                },
                {
                    "from": {"hash": "0xpool2"}, "to": {"hash": wallet},
                    "token": {"address": "0xt2"}, "total": {"value": str(3 * 10 ** 18)},
                    "block_number": 205, "timestamp": str(int(T0.timestamp())), "transaction_hash": "0xtx2",
                },
            ]

    pipe.blockscout = FakeAlchemy()
    evs = await pipe._fetch_one(
        "0xw", ["0xt1", "0xt2"],
        {"0xt1": {"0xpool1"}, "0xt2": {"0xpool2"}},
        {"0xt1": 18, "0xt2": 18},
        sort="desc",
        from_block=150,
    )
    assert len(calls) == 1  # ONE call instead of 2 per-token calls
    assert calls[0][2] is None and calls[0][4] == 150
    assert {e.token for e in evs} == {"0xt1", "0xt2"}


@pytest.mark.asyncio
async def test_stage_discover_reuses_decimals_and_skips_dup_holders(monkeypatch):
    from src.db.models import Token
    from src.discover.dex_scraper import PoolData, TokenData

    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    pipe = Pipeline.__new__(Pipeline)
    counts = {"token_info": 0, "token_holders": 0, "token_transfers": 0}

    class FakeExplorer:
        holders_derived_from_transfers = True

        async def token_info(self, addr):
            counts["token_info"] += 1
            return {"decimals": "18"}

        async def token_holders(self, addr, n):
            counts["token_holders"] += 1
            return []

        async def token_transfers(self, addr, pages):
            counts["token_transfers"] += 1
            return [{"from": {"hash": "0xtrader1"}, "to": {"hash": "0xtrader2"}}]

    class FakeDiscovery:
        async def discover(self):
            return [TokenData(
                address="0xtok", symbol="TOK", name="Tok", price_usd=1.0, liquidity_usd=10000.0, volume_24h_usd=5000.0,
                pool=PoolData(address="0xpool", dex="v4", version=4,
                              quote_token="0x0", quote_symbol="ETH", liquidity_usd=10000.0, price_usd=1.0),
            )]

    pipe.blockscout = FakeExplorer()
    monkeypatch.setattr("src.pipeline.TokenDiscovery", FakeDiscovery)
    monkeypatch.setattr("src.pipeline.fetch_leaderboard_wallets", AsyncMock(return_value=[]))

    try:
        async with factory() as s:
            s.add(Token(address="0xtok", symbol="TOK", name="Tok", decimals=6))
            await s.commit()
            res = await pipe.stage_discover(s)
            assert res["tokens"] == 1
            assert res["wallet_candidates"] == 2
            assert counts["token_info"] == 0     # reused DB decimals!
            assert counts["token_holders"] == 0  # skipped duplicate holders call!
            assert counts["token_transfers"] == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_classify_contracts_eoa_cache_and_cap(tmp_path, monkeypatch):
    from scripts.classify_contracts_noise import pool_contracts

    db_file = tmp_path / "t.db"
    cache_file = tmp_path / "eoa_cache.json"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE pools (address TEXT)")
    conn.execute("CREATE TABLE tokens (address TEXT)")
    conn.execute("CREATE TABLE swap_events (wallet_address TEXT)")
    conn.execute("CREATE TABLE wallet_labels (wallet_address TEXT, label TEXT, confidence REAL, evidence TEXT, assigned_at TEXT, PRIMARY KEY (wallet_address, label))")
    conn.executemany(
        "INSERT INTO swap_events VALUES (?)",
        [("0xeoa1",), ("0xeoa1",), ("0xeoa1",), ("0xeip7702",), ("0xeip7702",), ("0xctr",)],
    )
    conn.commit()

    calls = []

    class FakeRpc:
        async def batch_call(self, reqs):
            addrs = [params[0] for _m, params in reqs]
            calls.append(addrs)
            out = []
            for a in addrs:
                if a == "0xeoa1":
                    out.append("0x")
                elif a == "0xeip7702":
                    out.append("0xef0100" + "1" * 40)
                else:
                    out.append("0x6080604052")
            return out

        async def close(self):
            pass

    monkeypatch.setattr("src.utils.rpc_client.EvmRpcClient", FakeRpc)
    try:
        # First pass capped at 2 wallets: 0xeoa1 + 0xeip7702 cached; 0xctr deferred
        n1 = await pool_contracts(conn, top_n=10, max_rpc=2, eoa_cache_path=cache_file)
        assert n1 == 0
        assert calls == [["0xeoa1", "0xeip7702"]]
        # Second pass skips cached EOAs and checks only 0xctr
        n2 = await pool_contracts(conn, top_n=10, max_rpc=2, eoa_cache_path=cache_file)
        assert n2 == 1
        assert calls == [["0xeoa1", "0xeip7702"], ["0xctr"]]
        # Third pass has nothing left to check (0 RPC calls!)
        n3 = await pool_contracts(conn, top_n=10, max_rpc=2, eoa_cache_path=cache_file)
        assert n3 == 0
        assert len(calls) == 2
        lbls = conn.execute("SELECT wallet_address, label FROM wallet_labels").fetchall()
        assert lbls == [("0xctr", "POOL_CONTRACT")]
    finally:
        conn.close()


def test_dedupe_generalist_uses_indexed_delete(tmp_path, monkeypatch):
    from pathlib import Path
    import scripts.dedupe_generalist as dg

    db_file = tmp_path / "t.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE wallet_labels (wallet_address TEXT, label TEXT, confidence REAL, evidence TEXT, assigned_at TEXT, PRIMARY KEY (wallet_address, label))")
    conn.execute("CREATE TABLE swap_events (wallet_address TEXT, ts TEXT)")
    conn.executemany(
        "INSERT INTO wallet_labels VALUES (?, ?, 0.9, '{}', '2026-12-01')",
        [
            ("0xStale", "ACTIVE_MIN"),
            ("0xFresh", "ACTIVE_MIN"),
            ("0xGenOld", "GENERALIST"),
            ("0xGenNew", "GENERALIST"),
        ],
    )
    conn.executemany(
        "INSERT INTO swap_events VALUES (?, ?)",
        [
            ("0xstale", "2026-11-01 00:00:00"),
            ("0xfresh", "2026-12-28 00:00:00"),
            ("0xgenold", "2026-11-01 00:00:00"),
            ("0xgennew", "2026-12-28 00:00:00"),
            ("0xgennew", "2026-12-28 01:00:00"),
            ("0xgennew", "2026-12-28 02:00:00"),
        ],
    )
    conn.commit()
    conn.close()

    src = Path("scripts/dedupe_generalist.py").read_text(encoding="utf-8")
    assert "where lower(wallet_address)=?" not in src.lower()

    monkeypatch.setattr(dg, "DB", db_file)
    assert dg.main() == 0

    conn = sqlite3.connect(db_file)
    lbls = set(conn.execute("SELECT wallet_address, label FROM wallet_labels").fetchall())
    conn.close()
    assert ("0xStale", "ACTIVE_MIN") not in lbls
    assert ("0xFresh", "ACTIVE_MIN") in lbls
    assert ("0xgenold", "DORMANT") in lbls
    assert ("0xgennew", "ACTIVE_MIN") in lbls
