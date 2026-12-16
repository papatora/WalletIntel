"""Stage 5 — Real-time monitoring of Top Wallets.

Polls the newest token transfers of each top wallet (Blockscout, cheap 1-page
queries) every MONITOR_INTERVAL_SECONDS. When a top wallet BUYS a token that
is not yet tracked in the DB, an alert goes out (Telegram/Discord/logging).

Run:  python -m src.cli monitor     (ENABLE_MONITOR gates the compose service)
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from config.settings import settings
from src.db.database import get_session_factory, init_db
from src.db.models import Pool, Token
from src.discover.holder_scraper import BlockscoutClient
from src.enrich.tx_fetcher import _parse_amount
from src.track.alert_sender import send_alert
from src.utils.logger import jlog, setup_logging
from src.utils.rpc_client import EvmRpcClient, V3_SWAP_TOPIC0, v4_swap_topic0

log = logging.getLogger(__name__)
STATE_FILE = Path("data/monitor_state.json")
SPAM_SYMBOL_MARKERS = ("http", "t.me", ".com", ".xyz", ".org", "claim", "airdrop", "visit")


def _is_spam_token(symbol: str, raw_value: float | None) -> bool:
    if not raw_value or raw_value <= 0:
        return True
    s = (symbol or "").lower()
    return any(m in s for m in SPAM_SYMBOL_MARKERS)


async def _tx_has_swap_log(rpc: EvmRpcClient, tx_hash: str, v4_topic: str) -> bool:
    if not tx_hash:
        return False
    try:
        receipt = await rpc.call("eth_getTransactionReceipt", [tx_hash])
        for lg in (receipt or {}).get("logs", []):
            topics = lg.get("topics") or []
            if topics and topics[0].lower() in (V3_SWAP_TOPIC0.lower(), v4_topic.lower()):
                return True
    except Exception:
        return False
    return False


def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state))


async def _top_wallets(session) -> list[str]:
    results_file = settings.results_dir / "top_wallets_latest.json"
    if results_file.exists():
        try:
            data = json.loads(results_file.read_text())
            return [w["wallet_address"].lower() for w in data.get("wallets", [])]
        except (json.JSONDecodeError, KeyError):
            pass
    # fallback: best scores from the DB
    from src.db.models import WalletScore

    rows = (await session.execute(
        select(WalletScore.wallet_address)
        .order_by(WalletScore.composite_score.desc())
        .limit(settings.top_wallets_for_monitor)
    )).all()
    return [r[0] for r in rows]


async def run_monitor() -> None:
    setup_logging()
    await init_db()
    from src.utils.etherscan_client import make_explorer_client

    blockscout = make_explorer_client()
    rpc = EvmRpcClient()
    v4_topic = v4_swap_topic0()
    session_factory = get_session_factory()
    state = _load_state()
    jlog(log, logging.INFO, "monitor started", interval=settings.monitor_interval_seconds,
         state_wallets=len(state))

    while True:
        try:
            async with session_factory() as session:
                known_tokens = {
                    r[0] for r in (await session.execute(select(Token.address))).all()
                }
                known_pools = {
                    r[0].lower() for r in (await session.execute(select(Pool.address))).all() if r[0]
                }
                known_pools.add(settings.pool_manager.lower())
                wallets = await _top_wallets(session)

            new_buys: list[tuple[str, str, str]] = []
            for wallet in wallets:
                items = await blockscout.address_token_transfers(wallet, 1)
                seen_block = state.get(wallet, {}).get("block", 0)
                max_block = seen_block
                for item in items:
                    block = int(item.get("block_number") or 0)
                    max_block = max(max_block, block)
                    if block <= seen_block:
                        continue
                    token = ((item.get("token") or {}).get("address") or "").lower()
                    symbol = ((item.get("token") or {}).get("symbol") or token[:8])
                    raw_amt = _parse_amount((item.get("total") or {}).get("value") or item.get("value"))
                    if not token or token in known_tokens or _is_spam_token(symbol, raw_amt):
                        continue
                    dst = ((item.get("to") or {}).get("hash") or "").lower()
                    src = ((item.get("from") or {}).get("hash") or "").lower()
                    if dst != wallet:
                        continue
                    tx_hash = (item.get("transaction_hash") or "").lower()
                    is_dex_hop = (src in known_pools) or await _tx_has_swap_log(rpc, tx_hash, v4_topic)
                    if is_dex_hop:
                        new_buys.append((wallet, symbol, token))
                state[wallet] = {"block": max_block, "checked": datetime.now(timezone.utc).isoformat()}
            _save_state(state)

            for wallet, symbol, token in new_buys:
                text = (f"🎯 <b>Top Wallet entry</b>\n"
                        f"wallet: <code>{wallet}</code>\n"
                        f"bought: {symbol} (<code>{token}</code>) on {settings.chain}")
                await send_alert(text)
                jlog(log, logging.INFO, "new top-wallet entry", wallet=wallet, token=token)
        except Exception as e:
            jlog(log, logging.ERROR, "monitor iteration failed", error=str(e)[:200])

        await asyncio.sleep(settings.monitor_interval_seconds)


if __name__ == "__main__":
    asyncio.run(run_monitor())
