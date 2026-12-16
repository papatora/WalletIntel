"""Stage 3b — Wallet-level metrics and the composite smart-money score.

The thesis: consistency beats one-off luck. A wallet that hits 10x–1000x on
MULTIPLE tokens over months, buying local dips and selling local tops, is the
signal. The composite score (0–100) is a weighted blend — weights live in
config/scoring_weights.json and can be tuned without touching code.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone

from src.analyze.position_calculator import CalcPosition


@dataclass
class WalletMetrics:
    total_positions: int
    closed_positions: int
    open_positions: int
    winning_positions: int
    win_rate: float
    median_return_multiple: float
    max_return_multiple: float
    total_realized_pnl_usd: float
    total_unrealized_pnl_usd: float
    avg_hold_duration_hours: float
    consistency_score: float
    dip_buying_accuracy: float
    top_selling_accuracy: float
    distinct_tokens: int
    big_wins: int                      # closed positions with multiple >= big_win_multiple
    recent_win_rate: float             # recency-weighted win rate
    active_months: int
    last_active: datetime | None
    median_position_size_usd: float
    unrealized_pnl_usd: float = 0.0
    unrealized_ratio: float = 0.0
    bags_count: int = 0
    wilson_lcb: float = 0.0
    profit_factor: float = 0.0
    no_top1_pnl_usd: float = 0.0
    lat30_pnl_usd: float = 0.0
    lat30_no_top1_pnl_usd: float = 0.0
    buy_vol_usd: float = 0.0
    unmatched_sell_usd: float = 0.0
    same_block_rts: int = 0
    median_hold_hours: float = 0.0
    horizon_style: str = "SWING_TRADER"
    capital_tier: str = "MICRO"
    elite_edge: bool = False


ELITE_PENALTY_TAGS: frozenset[str] = frozenset({
    "DEV_CREATOR",
    "BUNDLE_SCAM",
    "BUNDLER",
    "PHISHING_SUSPECT",
    "AIRDROP_SPAM",
    "POOL_CONTRACT",
    "CONTRACT_WALLET",
    "MEV_BOT",
    "WASH_TRADER",
    "WASH_SUSPECT",
    "INSIDER_SUSPECT",
    "CLUSTER_MEMBER",
    "SYBIL_FARMER",
    "NOISE",
    "DUST_SPAM",
    "MICRO_SCALPER_BOT",
    "UNMATCHED_SELL_TRAP",
    "SINGLE_TOKEN_SAMPLE",
    "LOW_LIQ_TRAP",
})


def wilson_lcb(wins: int, total: int, z: float = 1.645) -> float:
    """Lower bound of Wilson score confidence interval (one-sided 95% at z=1.645)."""
    if total <= 0:
        return 0.0
    p = max(0.0, min(1.0, wins / total))
    z2 = z * z
    denom = 1.0 + z2 / total
    centre = p + z2 / (2.0 * total)
    rad = z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    return round(max((centre - rad) / denom, 0.0), 4)


def classify_horizon_style(median_hold_hours: float, same_block_rts: int = 0) -> str:
    """Segment human-copyable holding horizons vs same-block / <5m bot horizons."""
    if same_block_rts >= 1 or median_hold_hours < (5.0 / 60.0):
        return "MICRO_SCALPER_BOT"
    if median_hold_hours < 2.0:
        return "HUMAN_SCALPER"
    if median_hold_hours < 24.0:
        return "SWING_TRADER"
    return "MOONBAG_DIAMOND"


def classify_capital_tier(buy_vol_usd: float, total_realized_pnl_usd: float) -> str:
    """Segment wallets by deployed buy capital / realized profit scale."""
    if buy_vol_usd >= 10_000.0 or total_realized_pnl_usd >= 2_500.0:
        return "WHALE_ASLI"
    if buy_vol_usd >= 1_000.0:
        return "MID"
    return "MICRO"


def compute_metrics(
    positions: list[CalcPosition],
    weights_cfg: dict,
    now: datetime | None = None,
    unrealized_by_token: dict[str, float] | None = None,
    lat30_pnl_by_pos: dict[int, float] | None = None,
    buy_vol_usd: float = 0.0,
    unmatched_sell_usd: float = 0.0,
) -> WalletMetrics | None:
    """unrealized_by_token: {token: current_unrealized_pnl_usd} for open
    positions (negative = underwater bag). Feeds the S-28 risk framework."""
    unrealized_by_token = unrealized_by_token or {}
    lat30_pnl_by_pos = lat30_pnl_by_pos or {}
    cfg = weights_cfg.get("thresholds", {})
    elite_cfg = weights_cfg.get("elite_edge", {})
    norm = weights_cfg.get("normalization", {})
    styles = weights_cfg.get("styles", {})
    min_positions = cfg.get("min_positions", 5)
    min_tokens = cfg.get("min_distinct_tokens", 3)
    min_size_usd = cfg.get("min_position_size_usd", 1.0)
    rt_friction = float(elite_cfg.get("rt_friction_pct", 0.02))
    wilson_z = float(elite_cfg.get("wilson_z", 1.645))

    meaningful = [p for p in positions if (p.size_usd or 0) >= min_size_usd]
    if len(meaningful) < min_positions:
        return None
    distinct = {p.token for p in meaningful}
    if len(distinct) < min_tokens:
        return None

    now = now or datetime.now(timezone.utc)
    closed = [p for p in meaningful if p.status == "closed" and p.return_multiple]
    open_pos = [p for p in meaningful if p.status == "open"]
    with_mult = closed
    # subagent-audit hard rule: a trip under the fee threshold (~2%) is NOT a
    # win — counting 1.001x as "wins" hallucinated profitability
    win_threshold = float(cfg.get("win_threshold_multiple", 1.02))
    wins = [p for p in with_mult if (p.return_multiple or 0) >= win_threshold]
    win_rate = len(wins) / len(with_mult) if with_mult else 0.0

    mults = sorted((p.return_multiple or 1.0) for p in with_mult)
    median_mult = statistics.median(mults) if mults else 0.0
    max_mult = max(mults) if mults else 0.0
    big_win_threshold = styles.get("big_win_multiple", 10.0)
    big_wins = sum(1 for m in mults if m >= big_win_threshold)

    realized = sum(p.pnl_usd or 0.0 for p in closed)
    unrealized = sum(
        (p.size_usd or 0) * (p.return_multiple or 1.0) - (p.size_usd or 0)
        for p in open_pos if p.return_multiple
    )

    holds = sorted(p.hold_hours for p in closed if p.hold_hours is not None)
    avg_hold = statistics.mean(holds) if holds else 0.0
    median_hold = statistics.median(holds) if holds else 0.0
    same_block_rts = sum(1 for p in closed if getattr(p, "same_block_rt", False))

    gross_win = sum((p.pnl_usd or 0.0) for p in closed if (p.pnl_usd or 0.0) > 0)
    gross_loss = abs(sum((p.pnl_usd or 0.0) for p in closed if (p.pnl_usd or 0.0) < 0))
    if gross_loss > 0:
        pf = gross_win / gross_loss
    elif gross_win > 0:
        pf = 999.0
    else:
        pf = 0.0

    closed_pnls = [(p.pnl_usd or 0.0) for p in closed]
    top1_pnl = max([x for x in closed_pnls if x > 0], default=0.0)
    no_top1_pnl = realized - top1_pnl

    lat30_vals: list[float] = []
    for p in closed:
        if id(p) in lat30_pnl_by_pos:
            lat30_vals.append(lat30_pnl_by_pos[id(p)])
        else:
            cost_p = p.size_usd or 0.0
            proc_p = cost_p + (p.pnl_usd or 0.0)
            lat30_vals.append((p.pnl_usd or 0.0) - rt_friction * (cost_p + max(proc_p, 0.0)))
    lat30_total = sum(lat30_vals)
    top1_lat30 = max([x for x in lat30_vals if x > 0], default=0.0)
    lat30_no_top1 = lat30_total - top1_lat30

    eff_buy_vol = buy_vol_usd if buy_vol_usd > 0 else sum((p.size_usd or 0.0) for p in meaningful)
    w_lcb = wilson_lcb(len(wins), len(with_mult), z=wilson_z)
    h_style = classify_horizon_style(median_hold, same_block_rts)
    c_tier = classify_capital_tier(eff_buy_vol, realized)

    # timing accuracy over positions where a window percentile exists
    dip_thr = weights_cfg.get("styles", {}).get("dip_accuracy_threshold", 0.6)
    top_thr = weights_cfg.get("styles", {}).get("top_accuracy_threshold", 0.6)
    dip_pctile_target = cfg.get("dip_percentile", 0.2)
    top_pctile_target = cfg.get("top_percentile", 0.8)
    entry_pctiles = [p.entry_pctile for p in meaningful if p.entry_pctile is not None]
    exit_pctiles = [p.exit_pctile for p in closed if p.exit_pctile is not None]
    dip_accuracy = (
        sum(1 for q in entry_pctiles if q <= dip_pctile_target) / len(entry_pctiles)
        if entry_pctiles else 0.0
    )
    top_accuracy = (
        sum(1 for q in exit_pctiles if q >= top_pctile_target) / len(exit_pctiles)
        if exit_pctiles else 0.0
    )

    # consistency: reliability (win rate) scaled by token breadth
    token_cap = norm.get("distinct_tokens_cap", 15)
    breadth = min(len(distinct) / max(token_cap, 1), 1.0)
    consistency = win_rate * (0.4 + 0.6 * breadth)

    # recency-weighted win rate (exponential decay by position age)
    half_life = float(norm.get("recency_half_life_days", 45))
    wsum = wwin = 0.0
    for p in with_mult:
        ended = p.exit_ts or p.entry_ts
        age_days = max((now - _aware(ended)).total_seconds() / 86400.0, 0.0)
        w = 0.5 ** (age_days / half_life)
        wsum += w
        if (p.return_multiple or 0) >= win_threshold:
            wwin += w
    recent_win_rate = (wwin / wsum) if wsum > 0 else 0.0

    months = {(p.entry_ts or now).strftime("%Y-%m") for p in meaningful}
    last_active = max((_aware(p.exit_ts or p.entry_ts) for p in meaningful), default=None)
    sizes = sorted(p.size_usd or 0.0 for p in meaningful)

    return WalletMetrics(
        total_positions=len(meaningful),
        closed_positions=len(closed),
        open_positions=len(open_pos),
        winning_positions=len(wins),
        win_rate=round(win_rate, 4),
        median_return_multiple=round(median_mult, 4),
        max_return_multiple=round(max_mult, 4),
        total_realized_pnl_usd=round(realized, 2),
        total_unrealized_pnl_usd=round(unrealized, 2),
        avg_hold_duration_hours=round(avg_hold, 2),
        consistency_score=round(consistency, 4),
        dip_buying_accuracy=round(dip_accuracy, 4),
        top_selling_accuracy=round(top_accuracy, 4),
        distinct_tokens=len(distinct),
        big_wins=big_wins,
        recent_win_rate=round(recent_win_rate, 4),
        active_months=len(months),
        last_active=last_active,
        median_position_size_usd=round(statistics.median(sizes), 2) if sizes else 0.0,
        unrealized_pnl_usd=round(sum(unrealized_by_token.get(p.token, 0.0) for p in open_pos), 2),
        unrealized_ratio=0.0,
        bags_count=sum(1 for p in open_pos if unrealized_by_token.get(p.token, 0.0) < 0),
        wilson_lcb=w_lcb,
        profit_factor=round(pf, 4),
        no_top1_pnl_usd=round(no_top1_pnl, 2),
        lat30_pnl_usd=round(lat30_total, 2),
        lat30_no_top1_pnl_usd=round(lat30_no_top1, 2),
        buy_vol_usd=round(eff_buy_vol, 2),
        unmatched_sell_usd=round(unmatched_sell_usd, 2),
        same_block_rts=same_block_rts,
        median_hold_hours=round(median_hold, 4),
        horizon_style=h_style,
        capital_tier=c_tier,
    )


def evaluate_elite_edge(
    metrics: WalletMetrics,
    risk_flags: list[str] | None,
    wallet_tags: set[str] | list[str] | None,
    weights_cfg: dict,
    now: datetime | None = None,
) -> tuple[bool, list[str]]:
    """Verify whether a wallet passes all ELITE_EDGE copy-trading criteria."""
    cfg = weights_cfg.get("elite_edge", {})
    reasons: list[str] = []
    min_closed = int(cfg.get("min_closed_positions", 5))
    min_tokens = int(cfg.get("min_distinct_tokens", 3))
    min_lcb = float(cfg.get("min_wilson_lcb", 0.45))
    min_pf = float(cfg.get("min_profit_factor", 1.5))
    min_no1 = float(cfg.get("min_no_top1_pnl_usd", 0.01))
    min_lat30 = float(cfg.get("min_lat30_pnl_usd", 0.01))
    min_lat30_no1 = float(cfg.get("min_lat30_no_top1_pnl_usd", 0.01))
    max_days = float(cfg.get("max_inactive_days", 30))

    if metrics.closed_positions < min_closed:
        reasons.append(f"closed_positions {metrics.closed_positions} < {min_closed}")
    if metrics.distinct_tokens < min_tokens:
        reasons.append(f"distinct_tokens {metrics.distinct_tokens} < {min_tokens}")
    if metrics.wilson_lcb < min_lcb:
        reasons.append(f"wilson_lcb {metrics.wilson_lcb:.3f} < {min_lcb}")
    if metrics.profit_factor < min_pf:
        reasons.append(f"profit_factor {metrics.profit_factor:.2f} < {min_pf}")
    if metrics.no_top1_pnl_usd <= min_no1:
        reasons.append(f"no_top1_pnl {metrics.no_top1_pnl_usd:.2f} <= {min_no1}")
    if metrics.lat30_pnl_usd <= min_lat30:
        reasons.append(f"lat30_pnl {metrics.lat30_pnl_usd:.2f} <= {min_lat30}")
    if metrics.lat30_no_top1_pnl_usd <= min_lat30_no1:
        reasons.append(f"lat30_no_top1_pnl {metrics.lat30_no_top1_pnl_usd:.2f} <= {min_lat30_no1}")
    if metrics.horizon_style == "MICRO_SCALPER_BOT":
        reasons.append(f"horizon_style={metrics.horizon_style}")

    now_dt = now or datetime.now(timezone.utc)
    if metrics.last_active is None:
        reasons.append("missing last_active")
    else:
        age_days = (now_dt - _aware(metrics.last_active)).total_seconds() / 86400.0
        if age_days > max_days:
            reasons.append(f"inactive {age_days:.1f}d > {max_days}d")

    combined_bad = sorted(
        (set(risk_flags or []) | set(wallet_tags or [])) & ELITE_PENALTY_TAGS
    )
    if combined_bad:
        reasons.append(f"penalty_tags={','.join(combined_bad)}")

    passed = len(reasons) == 0
    metrics.elite_edge = passed
    return passed, reasons


def composite_score(metrics: WalletMetrics, weights_cfg: dict) -> float:
    w = weights_cfg.get("weights", {})
    norm = weights_cfg.get("normalization", {})

    def lognorm(value: float, cap: float) -> float:
        if value <= 1:
            return 0.0
        return min(math.log10(value) / math.log10(cap), 1.0) if cap > 1 else 0.0

    components = {
        "win_rate": metrics.win_rate,
        "median_return": lognorm(metrics.median_return_multiple, norm.get("median_return_log_cap", 20)),
        "moonshots": lognorm(metrics.max_return_multiple, norm.get("max_return_log_cap", 500)),
        "dip_buying": metrics.dip_buying_accuracy,
        "top_selling": metrics.top_selling_accuracy,
        "consistency": metrics.consistency_score,
        "recency": metrics.recent_win_rate,
    }
    total_w = sum(float(w.get(k, 0)) for k in components)
    if total_w <= 0:
        return 0.0
    score = sum(float(w.get(k, 0)) * v for k, v in components.items()) / total_w
    return round(score * 100.0, 2)


def trading_style(metrics: WalletMetrics, weights_cfg: dict) -> str:
    styles = weights_cfg.get("styles", {})
    tags: list[str] = []
    if metrics.dip_buying_accuracy >= styles.get("dip_accuracy_threshold", 0.6):
        tags.append("dip_buyer")
    if metrics.top_selling_accuracy >= styles.get("top_accuracy_threshold", 0.6):
        tags.append("top_seller")
    if metrics.open_positions > 0:
        big_open = metrics.total_unrealized_pnl_usd > 0 and metrics.big_wins >= 1
        if big_open or metrics.avg_hold_duration_hours >= styles.get("diamond_min_hold_hours", 168):
            tags.append("diamond_hands")
    if metrics.avg_hold_duration_hours > 0 and metrics.avg_hold_duration_hours <= styles.get(
        "scalper_max_hold_hours", 6
    ):
        tags.append("scalper")
    if metrics.big_wins >= weights_cfg.get("thresholds", {}).get("big_wins_for_moonshot_style", 3):
        tags.append("multi_moonshot")
    if metrics.median_position_size_usd >= 5000:
        tags.append("whale_size")
    return "_".join(tags[:3]) if tags else "generalist"


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
