"""Stage 3a — Position construction from classified swap events.

Exact FIFO lot-by-lot accounting per (wallet, token) using collections.deque:
buys push individual lots ``[qty, price_usd, ts, block_num]``; sells consume
the oldest lots first to compute true realized cost basis, PnL, holding times,
and same-block round-trip flags. Remaining lots stay as an open position.

Callers group a wallet's events by token and call ``build_positions()`` (or
``build_positions_detailed()`` when unmatched sell / buy-volume telemetry is
needed) once per token.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

EPS_QTY = 1e-9


@dataclass
class CalcPosition:
    wallet: str
    token: str
    status: str                      # open | closed
    entry_ts: datetime
    exit_ts: datetime | None
    entry_block: int
    exit_block: int | None
    entry_price_usd: float | None
    exit_price_usd: float | None
    size_usd: float | None           # cost basis realized (closed) or held (open)
    pnl_usd: float | None
    return_multiple: float | None
    hold_hours: float | None
    entry_pctile: float | None = None
    exit_pctile: float | None = None
    same_block_rt: bool = False
    entry_blocks: list[int] = field(default_factory=list)


@dataclass
class FifoDetail:
    positions: list[CalcPosition]
    unmatched_sell_qty: float = 0.0
    unmatched_sell_usd: float = 0.0
    buy_vol_usd: float = 0.0
    same_block_rts: int = 0


@dataclass
class PricedEvent:
    """A classified swap of ONE token with USD price already attached."""
    token: str
    side: str
    token_amount: float
    price_usd: float
    ts: datetime
    block_num: int


class PriceWindowLookup:
    """Adapter interface implemented by PriceService (kept tiny for tests)."""

    def window_prices(self, token: str, block: int, window_blocks: int) -> list[float]: ...
    def percentile(self, value: float, window: list[float]) -> float | None: ...


def build_positions_detailed(
    wallet: str,
    token: str,
    events: list[PricedEvent],
    current_price_usd: float | None = None,
    price_lookup: PriceWindowLookup | None = None,
    dip_window_blocks: int = 5_000_000,
) -> FifoDetail:
    """Build exact FIFO lot-by-lot positions plus unmatched-sell/volume stats."""
    sorted_evs = sorted(
        [e for e in events if e.price_usd and e.price_usd > 0 and e.token_amount > 0],
        key=lambda e: (e.block_num, e.side == "SELL"),
    )
    positions: list[CalcPosition] = []
    # Each FIFO lot: [remaining_qty, unit_price_usd, entry_ts, entry_block]
    lots: deque[list] = deque()
    unmatched_sell_qty = 0.0
    unmatched_sell_usd = 0.0
    buy_vol_usd = 0.0
    same_block_rts = 0

    for ev in sorted_evs:
        if ev.side == "BUY":
            buy_vol_usd += ev.token_amount * ev.price_usd
            lots.append([ev.token_amount, ev.price_usd, ev.ts, ev.block_num])
            continue

        # SELL: consume oldest BUY lots in strict FIFO order
        rem = ev.token_amount
        matched_qty = 0.0
        cost_sold = 0.0
        weighted_hold_usd_hrs = 0.0
        first_ts: datetime | None = None
        first_block: int | None = None
        consumed_blocks: list[int] = []
        same_blk = False

        while rem > EPS_QTY and lots:
            lot = lots[0]
            lqty, lpx, lts, lblk = lot
            take = min(rem, lqty)
            take_cost = take * lpx
            if first_ts is None:
                first_ts = lts
                first_block = lblk
            if lblk not in consumed_blocks:
                consumed_blocks.append(lblk)
            if lblk == ev.block_num:
                same_blk = True
            matched_qty += take
            cost_sold += take_cost
            weighted_hold_usd_hrs += take_cost * _hours_between(lts, ev.ts)
            lot[0] -= take
            rem -= take
            if lot[0] <= EPS_QTY:
                lots.popleft()

        if matched_qty > EPS_QTY and first_ts is not None and cost_sold > 0:
            proceeds = matched_qty * ev.price_usd
            if same_blk:
                same_block_rts += 1
            positions.append(CalcPosition(
                wallet=wallet,
                token=token,
                status="closed",
                entry_ts=first_ts,
                exit_ts=ev.ts,
                entry_block=first_block if first_block is not None else ev.block_num,
                exit_block=ev.block_num,
                entry_price_usd=cost_sold / matched_qty,
                exit_price_usd=ev.price_usd,
                size_usd=cost_sold,
                pnl_usd=proceeds - cost_sold,
                return_multiple=proceeds / cost_sold,
                hold_hours=weighted_hold_usd_hrs / cost_sold,
                same_block_rt=same_blk,
                entry_blocks=consumed_blocks,
            ))

        if rem > EPS_QTY:
            unmatched_sell_qty += rem
            unmatched_sell_usd += rem * ev.price_usd

    rem_qty = sum(lot[0] for lot in lots)
    rem_cost = sum(lot[0] * lot[1] for lot in lots)
    if rem_qty > EPS_QTY and lots and rem_cost > 0:
        last_ts = max(e.ts for e in sorted_evs)
        opened_ts = lots[0][2]
        opened_block = lots[0][3]
        weighted_open_hrs = sum(
            (lot[0] * lot[1]) * _hours_between(lot[2], last_ts) for lot in lots
        ) / rem_cost
        positions.append(CalcPosition(
            wallet=wallet,
            token=token,
            status="open",
            entry_ts=opened_ts,
            exit_ts=None,
            entry_block=opened_block,
            exit_block=None,
            entry_price_usd=rem_cost / rem_qty,
            exit_price_usd=current_price_usd,
            size_usd=rem_cost,
            pnl_usd=None,
            return_multiple=(rem_qty * current_price_usd / rem_cost) if current_price_usd else None,
            hold_hours=weighted_open_hrs,
            entry_blocks=sorted({lot[3] for lot in lots}),
        ))

    if price_lookup is not None:
        attach_timing(positions, price_lookup, dip_window_blocks)
    return FifoDetail(
        positions=positions,
        unmatched_sell_qty=unmatched_sell_qty,
        unmatched_sell_usd=unmatched_sell_usd,
        buy_vol_usd=buy_vol_usd,
        same_block_rts=same_block_rts,
    )


def build_positions(
    wallet: str,
    token: str,
    events: list[PricedEvent],
    current_price_usd: float | None = None,
    price_lookup: PriceWindowLookup | None = None,
    dip_window_blocks: int = 5_000_000,
) -> list[CalcPosition]:
    """Build all positions for a single (wallet, token) pair."""
    return build_positions_detailed(
        wallet, token, events,
        current_price_usd=current_price_usd,
        price_lookup=price_lookup,
        dip_window_blocks=dip_window_blocks,
    ).positions


def attach_timing(positions: list[CalcPosition], lookup: PriceWindowLookup, window_blocks: int) -> None:
    for pos in positions:
        if pos.entry_price_usd:
            window = lookup.window_prices(pos.token, pos.entry_block, window_blocks)
            pos.entry_pctile = lookup.percentile(pos.entry_price_usd, window)
        if pos.status == "closed" and pos.exit_price_usd:
            window = lookup.window_prices(pos.token, pos.exit_block or 0, window_blocks)
            pos.exit_pctile = lookup.percentile(pos.exit_price_usd, window)


def _hours_between(a: datetime, b: datetime) -> float:
    a = a if a.tzinfo else a.replace(tzinfo=timezone.utc)
    b = b if b.tzinfo else b.replace(tzinfo=timezone.utc)
    return max((b - a).total_seconds() / 3600.0, 0.0)
