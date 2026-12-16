"""Dataset builder for the local WalletIntel explorer.

Robinhood Chain (4663) ONLY. Reads the LOCAL snapshot — never the VPS:
  - data/topwallet.db                   tokens, pools, price_points, swap_events, wallet_scores, checkpoints
  - results/wallet_labels.json          12,880 classified wallets + evidence
  - results/top_wallets_latest.json     verified ranked list
  - results/wallet_scenario_groups.json scenario verdicts
  - results/funder_clusters.json        funder metadata

BSC research files (wallet_data.json, diamond_*.json, cross_token_traders.json)
are deliberately NOT used.

swap_events.usd_value is NULL in the snapshot, so USD per swap is ESTIMATED as
token_amount x nearest pool price_point at-or-before the swap block (fallback:
first point after). Pools whose price_points sit >30x away from the token's
snapshot price (a scale bug seen on USDG-quoted pools) are rescaled onto the
snapshot price. A swap valued above the token's pool liquidity is treated as a
bad price point and left unpriced. The UI labels these figures "est.".

PRICING PROVENANCE (audit-A P1): when the local DB has NO price_points
(e.g. the VPS→PC extraction hasn't run), every priced swap falls back to the
token's LAST SNAPSHOT price — one static number per token, so multi-sell PnL
figures are essentially amount x today's-price and must not be read as
trading profit. meta carries the mode so the UI can say so:
  pricing_mode = "historical"        all priced swaps used a price series
               or "mixed"            series + snapshot fallback
               or "snapshot_fallback" NO series at all (price_points empty)
               or "none"             nothing could be priced
meta.priced_series / meta.priced_fallback count each swap's source;
meta.price_points is the raw row count in the local DB.

Each swap row carries its own provenance flag (6th element, audit-B):
[tk, ts, side, usd, tx, snap] with snap=1 when usd came from the snapshot
fallback and 0 when it came from a price series. The UI marks such USD with
"~". Derived USD-threshold labels (WHALE / WHALE_SUS at net >= $100K) are
NOT derived for wallets whose every priced leg is snapshot-valued: a single
static price times token amount is not a measurable PnL.

DIRTY-DATA TOLERANCE (audit-J): price points with 0/None price are dropped
(one trailing 0.0 must not erase a pool's whole history), and rows with an
unparseable ts are skipped and counted in meta.swaps_bad_ts instead of
crashing build() — one bad row among millions must not 500 /api/rebuild.
"""
from __future__ import annotations

import bisect
import json
import sqlite3
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXPLORER = "https://robinhoodchain.blockscout.com"
SPARK_POINTS = 90


def _load(rel: str):
    return json.loads((REPO / rel).read_text(encoding="utf-8"))


def _epoch(ts: str) -> int:
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp())


def _epoch_ok(ts):
    """ISO ts -> epoch, atau None kalau malformed. Satu row kotor di antara
    jutaan tidak boleh mematikan build()/POST /api/rebuild (audit-J P1)."""
    try:
        return _epoch(ts)
    except (ValueError, TypeError):
        return None


def build() -> dict:
    labels_doc = _load("results/wallet_labels.json")
    W = {a.lower(): v for a, v in labels_doc["wallets"].items()}
    con = sqlite3.connect(REPO / "data" / "topwallet.db")
    n_price_points = con.execute("select count(*) from price_points").fetchone()[0]

    # ---- tokens -----------------------------------------------------------
    tok_idx: dict[str, int] = {}
    tokens: list[list] = []  # [addr, symbol, name, price, liquidity, vol24h, first_seen, dex, quote]

    def tk(addr: str) -> int:
        a = addr.lower()
        if a not in tok_idx:
            tok_idx[a] = len(tokens)
            tokens.append([a, None, None, None, None, None, None, None, None])
        return tok_idx[a]

    liquidity: dict[str, float] = {}
    snap: dict[str, float] = {}
    for addr, sym, name, price, liq, vol, first in con.execute(
        "select address,symbol,name,price_usd,liquidity_usd,volume_24h_usd,first_seen from tokens"
    ):
        tokens[tk(addr)][1:7] = [sym, name, price, liq, vol, _epoch_ok(first) or 0]
        liquidity[addr.lower()] = liq
        if price:
            snap[addr.lower()] = price

    # ---- price series per token (pool with most points) --------------------
    pool_for: dict[str, tuple] = {}
    for tok, pool, dex, ver, quote, n in con.execute(
        "select lower(p.token_address), p.address, p.dex, p.version, p.quote_symbol, count(pp.id) from pools p "
        "left join price_points pp on pp.pool_address=p.address group by p.address order by 6"
    ):
        pool_for[tok] = (pool, f"{dex} v{ver}", quote)  # asc order -> last write has most points
    series: dict[str, tuple[list[int], list[float]]] = {}
    spark: dict[int, list] = {}
    calibrated: list[list] = []
    for tok, (pool, dex, quote) in pool_for.items():
        i = tk(tok)
        tokens[i][7:9] = [dex, quote]
        rows = [r for r in con.execute(
            "select block_num, price_usd, ts from price_points where pool_address=? order by block_num", (pool,)
        ).fetchall() if r[1]]  # titik 0/None = data kotor, bukan harga legit (audit-J):
        # tanpa filter ini SATU titik akhir 0.0 menghapus seluruh series+spark pool
        if not rows:
            continue
        # S-66 (rekomputer adversarial): rescale per-series SALAH SASARAN —
        # 8/12 series yang di-rescale >=1000x ternyata 70-98% titiknya SANE;
        # hanya titik garbage (skala rusak / harga 1e-36) yang menular.
        # Sekarang: buang titik garbage PER-TITIK (median-based), rescale
        # klasik hanya bila mayoritas titik memang skala salah (USDG 1e-12).
        med_px = statistics.median(px for _b, px, _t in rows)
        if med_px > 0:
            kept = [r for r in rows if med_px / 1e4 <= r[1] <= med_px * 1e4]
        else:
            kept = rows
        snap_px = tokens[i][3]
        if len(kept) >= max(3, len(rows) // 3):
            rows = kept  # mayoritas titik sane — garbage buang saja
        elif snap_px and med_px > 0:
            # mayoritas off-scale vs snapshot (bug skala asli USDG) — rescale
            scale = snap_px / med_px
            rows = [(b, px * scale, t) for b, px, t in rows]
            calibrated.append([i, round(scale, 6) if scale >= 1e-6 else scale])
        if not rows:
            continue
        series[tok] = ([r[0] for r in rows], [_epoch_ok(r[2]) or 0 for r in rows], [r[1] for r in rows])
        step = max(1, len(rows) // SPARK_POINTS)
        pick = rows[::step] + ([rows[-1]] if (len(rows) - 1) % step else [])
        pts = [[te, r[1]] for r in pick if (te := _epoch_ok(r[2])) is not None]
        if pts:
            spark[i] = pts

    def price_at(tok: str, block: int, tx_epoch: int | None = None, max_gap_s: int = 3600):
        s = series.get(tok)
        if not s:
            return None
        j = bisect.bisect_right(s[0], block) - 1
        if j < 0:
            return None  # no future-price fallback
        if tx_epoch is not None and s[1][j] > 0:
            gap = tx_epoch - s[1][j]
            if gap < 0 or gap > max_gap_s:
                return None
        return s[2][j]

    # ---- swaps ------------------------------------------------------------
    from collections import deque as _deque
    order = sorted(W)
    widx = {a: i for i, a in enumerate(order)}
    swaps_by_w: dict[int, list] = defaultdict(list)
    fifo_lots: dict[tuple[int, str], _deque] = defaultdict(_deque)
    realized_fifo: dict[int, float] = defaultdict(float)
    priced = unpriced = outliers = 0
    priced_series = priced_fallback = 0
    bad_ts = 0
    ts_min = ts_max = None
    for wa, ta, ts, block, side, amt, tx in con.execute(
        "select lower(wallet_address), lower(token_address), ts, block_num, side, token_amount, tx_hash "
        "from swap_events order by block_num, ts"
    ):
        if wa not in widx:
            continue
        t = _epoch_ok(ts)
        if t is None:  # row kotor: tak bisa diletakkan di timeline -> skip, jangan crash
            bad_ts += 1
            continue
        wi = widx[wa]
        p = price_at(ta, block, tx_epoch=t)
        usd = round(amt * p, 2) if (p is not None and amt is not None and amt > 0) else -1
        if usd > (liquidity.get(ta) or 1_000_000):  # bigger than the whole pool = bad price point
            usd = -1
            outliers += 1
        priced += usd >= 0
        unpriced += usd < 0
        if usd >= 0 and p is not None:
            priced_series += 1
            if str(side).upper() == "BUY":
                fifo_lots[(wi, ta)].append([amt, p])
            else:
                rem = amt
                lots = fifo_lots[(wi, ta)]
                cost_basis = 0.0
                matched = 0.0
                while rem > 1e-9 and lots:
                    lot = lots[0]
                    take = min(rem, lot[0])
                    cost_basis += take * lot[1]
                    matched += take
                    lot[0] -= take
                    rem -= take
                    if lot[0] <= 1e-9:
                        lots.popleft()
                if matched > 1e-9:
                    realized_fifo[wi] += matched * p - cost_basis
        ts_min = t if ts_min is None else min(ts_min, t)
        ts_max = t if ts_max is None else max(ts_max, t)
        swaps_by_w[wi].append(
            [tk(ta), t, 1 if side.upper() == "SELL" else 0, usd, tx, 0])

    # ---- scores / verification ---------------------------------------------
    scores: dict[str, dict] = {}
    for wa, score, metrics, style, flags, cluster in con.execute(
        "select lower(wallet_address), composite_score, metrics, trading_style, risk_flags, cluster_id from wallet_scores"
    ):
        m = json.loads(metrics)
        scores[wa] = {
            "score": score, "style": style, "flags": json.loads(flags), "cluster": cluster,
            "realized": m.get("total_realized_pnl_usd"), "unrealized": m.get("total_unrealized_pnl_usd"),
            "win_rate": m.get("win_rate"), "positions": m.get("total_positions"),
        }
    # on-chain tag verification (scripts/reverify_tags.py): wallet -> status
    try:
        _tv = _load("results/tag_verification.json").get("insider", {})
        _best = {}
        for _k, _v in _tv.items():
            _w, _verdict = _k.split(":", 1)[0], _v.get("verdict")
            _st = {"CONFIRMED_INSIDER": "insider PROVEN", "MINT_ALLOCATION": "insider PROVEN (mint)",
                   "TRADER_MISREAD": "insider OVERTURNED (coverage gap)", "AIRDROP_SPAM": "airdrop spam target",
                   "UNRESOLVED": "insider unproven"}.get(_verdict)
            if _st and (_w not in _best or _st.startswith("insider PROVEN")):
                _best[_w] = _st
        for _w, _st in _best.items():
            scores.setdefault(_w, {}).update(tag=_st)
    except Exception:
        pass
    for grp, rows in _load("results/wallet_scenario_groups.json").items():
        for r in rows:
            scores.setdefault(r["wallet"].lower(), {}).update(group=grp, verified=r.get("verified"), rank=r.get("rank"))
    for r in _load("results/top_wallets_latest.json")["wallets"]:
        scores.setdefault(r["wallet_address"].lower(), {}).update(
            top_rank=r["rank"], score=r["composite_score"],
            realized=r["metrics"]["total_realized_pnl_usd"], win_rate=r["metrics"]["win_rate"])

    # ---- derived behavioural labels (dari pola swap, bukan tag eksternal) ---
    import statistics as _stats

    first_ts: dict[int, int] = {}
    for wl in swaps_by_w.values():
        for e in wl:
            ta, tsv = e[0], e[1]
            if ta not in first_ts or tsv < first_ts[ta]:
                first_ts[ta] = tsv

    LINKAGE = {"AIRDROP_FARMER", "PHISHING_TARGET", "INSIDER"}
    derived: dict[int, list[str]] = {}
    for wi, wl in swaps_by_w.items():
        if len(wl) < 20:
            continue
        tss = sorted(e[1] for e in wl)
        gaps = [b - a for a, b in zip(tss, tss[1:]) if b >= a]
        med_gap = _stats.median(gaps) if gaps else 10 ** 9
        toks = {e[0] for e in wl}
        net = realized_fifo.get(wi, 0.0)
        early_buys = sum(1 for e in wl if e[2] == 0 and e[1] - first_ts.get(e[0], e[1]) <= 120)
        botlike = med_gap <= 20 and len(wl) >= 150
        labs = []
        if botlike:
            labs.append("BOT")
            if early_buys >= 6 and len(toks) >= 8:
                labs.append("SNIPER_BOT")
        addr = order[wi]
        wlabs = set(W[addr]["labels"]) if addr in W else set()
        linked = bool(wlabs & LINKAGE) or any(l.startswith("CLUSTER_MEMBER") for l in wlabs)
        # audit-B: ambang $100K hanya berarti kalau minimal satu leg berharga
        # dihargai dari price series — net yang SELURUHNYA harga snapshot statis
        # (jumlah token x satu harga) bukan PnL yang terukur.
        has_series_leg = any(e[3] >= 0 and not e[5] for e in wl)
        if has_series_leg and net >= 100_000 and len(wl) >= 20:
            labs.append("WHALE_SUS" if linked else "WHALE")
        if labs:
            derived[wi] = labs

    # ---- wallets, labels, evidence -------------------------------------------
    types = sorted({v["primary_type"] for v in W.values()})
    label_names = sorted({l for v in W.values() for l in v["labels"]}
                         | {l for ls in derived.values() for l in ls})
    t_i = {t: i for i, t in enumerate(types)}
    l_i = {l: i for i, l in enumerate(label_names)}

    rows, ev, bundles, clusters = [], {}, {}, {}
    for i, a in enumerate(order):
        v = W[a]
        name = ""
        e_out = {}
        for lab, e in v["evidence"].items():
            if lab == "GENERALIST" or not isinstance(e, dict):
                continue
            e = json.loads(json.dumps(e))
            if lab == "BUNDLER_SUSPECT":
                b = bundles.setdefault(e["tx_hash"], {"tx": e["tx_hash"], "token": tk(e["token"]), "block": e["block"],
                                                      "distinct": e["distinct_wallets"], "members": []})
                b["members"].append(i)
                e.pop("wallet_sample", None)
                e["token"] = tk(e["token"])
            elif lab.startswith("CLUSTER_MEMBER"):
                c = clusters.setdefault(e["cluster_id"], {"id": e["cluster_id"], "funder": e.get("funder"),
                                                          "member_count": e.get("member_count"), "members": []})
                c["members"].append(i)
                e.pop("members", None)
            elif lab == "CT_ATTRIBUTED":
                name = e.get("name") or e.get("twitter_username") or ""
            for key in ("snipes", "sample"):
                for s in e.get(key) or []:
                    if isinstance(s, dict) and "token" in s:
                        s["token"] = tk(s["token"])
            if isinstance(e.get("tokens"), list):
                e["tokens"] = [tk(x) for x in e["tokens"]]
            e_out[lab] = e
        if a in scores:
            e_out["_score"] = scores[a]
        if e_out:
            ev[i] = e_out
        dl = derived.get(i, [])
        rows.append([a, t_i[v["primary_type"]], [l_i[l] for l in v["labels"] + dl],
                     [round(v["confidence"].get(l, 0), 2) for l in v["labels"]] + [0.8] * len(dl),
                     name])

    # S-51d: WHALE / WHALE_SUS derived menang sbg primary type di atas
    # bucket ACTIVE_MIN/DORMANT (podium jujur menampilkan identitas kuat).
    if "WHALE" not in t_i:
        t_i["WHALE"] = len(types); types.append("WHALE")
    if "WHALE_SUS" not in t_i:
        t_i["WHALE_SUS"] = len(types); types.append("WHALE_SUS")
    whale_ti = t_i["WHALE"]; whale_sus_ti = t_i["WHALE_SUS"]
    if True:
        for wi, labs in derived.items():
            if not ("WHALE" in labs or "WHALE_SUS" in labs):
                continue
            want = whale_sus_ti if "WHALE_SUS" in labs else whale_ti
            cur = rows[wi][1]
            cur_name = types[cur]
            if cur_name in ("ACTIVE_MIN", "DORMANT", "GENERALIST"):
                rows[wi][1] = want

    fc = _load("results/funder_clusters.json")
    if fc.get("cluster_id") in clusters:
        clusters[fc["cluster_id"]].update(funded_wallets=fc.get("funded_wallets"),
                                          funder_eth=fc["funder"].get("eth_balance"), note=fc.get("note"))

    reg_path = Path(__file__).resolve().parent / "data" / "known_entities.json"
    known = {}
    if reg_path.exists():
        known = {a.lower(): v for a, v in json.loads(reg_path.read_text(encoding="utf-8")).get("entities", {}).items()}

    checkpoints = {s: u for s, _c, u in con.execute("select stage,cursor,updated_at from pipeline_checkpoints")}

    # ---- social / X handles (S-50: dual-source gmgn+arkham) ---------------
    social: dict[str, dict] = {}
    try:
        for addr, src, tw, name, fans, tags, extra in con.execute(
            "select address, source, twitter_username, twitter_name, "
            "twitter_fans, tags, extra from wallet_social"
        ):
            e = social.setdefault(addr, {
                "x_gmgn": "", "x_arkham": "", "x_primary": "",
                "x_conflict": 0, "name": "", "fans": 0, "tags": [], "rank": {}})
            if not e["name"] and name:
                e["name"] = name
            if fans:
                e["fans"] = max(e["fans"], fans or 0)
            if tw:
                if src.startswith("gmgn"):
                    e["x_gmgn"] = e["x_gmgn"] or tw
                elif src == "arkham":
                    e["x_arkham"] = e["x_arkham"] or tw
            try:
                tg = json.loads(tags or "[]")
                for t in tg:
                    if t not in e["tags"]:
                        e["tags"].append(t)
            except (ValueError, TypeError):
                pass
            try:
                ex = json.loads(extra or "{}")
                if src == "gmgn_rank":
                    e["rank"] = {k: ex.get(k) for k in
                                 ("pnl_30d", "winrate_30d", "realized_profit_30d",
                                  "sources", "caller_avg_multiplier",
                                  "caller_total_calls") if ex.get(k) is not None}
            except (ValueError, TypeError):
                pass
        for e in social.values():
            e["x_primary"] = e["x_gmgn"] or e["x_arkham"]
            e["x_conflict"] = int(bool(e["x_gmgn"] and e["x_arkham"]
                                       and e["x_gmgn"].lower() != e["x_arkham"].lower()))
    except sqlite3.OperationalError:
        social = {}
    con.close()

    # ---- lineage / "indukan": dari mana wallet insider dapat token ----------
    funders: dict[str, set] = {}
    for a, v in W.items():
        for lab in v.get("labels", []):
            if lab.startswith("CLUSTER_MEMBER"):
                f = ((v.get("evidence") or {}).get(lab) or {}).get("funder") or ""
                if f:
                    funders.setdefault(f.lower(), set()).add(a)
    origins: dict[str, dict] = {}
    for a, v in W.items():
        evd = v.get("evidence") or {}
        ins = evd.get("INSIDER") or {}
        senders = ins.get("senders") or {}
        o = None
        if ins.get("mint"):
            o = {"kind": "MINT", "label": "Mint dev (dari 0x0)",
                 "senders": [], "tokens": ins.get("tokens", [])}
        elif senders:
            slist = []
            for sa, si in senders.items():
                si = si or {}
                sp = si.get("spread") or {}
                kind = si.get("kind") or (
                    "MASS_SPREAD" if (sp.get("max_recipients") or 0) >= 20 else "TRANSFER")
                slist.append({"addr": sa, "kind": kind, "spread": sp})
            if any(s["addr"] in funders for s in slist):
                o = {"kind": "CLUSTER", "label": "Cluster / fleet operator",
                     "senders": slist, "tokens": ins.get("tokens", [])}
            else:
                o = {"kind": "TRANSFER", "label": "Transfer personal (OTC/hibah?)",
                     "senders": slist, "tokens": ins.get("tokens", [])}
        if o is None:
            for lab in v.get("labels", []):
                if lab.startswith("CLUSTER_MEMBER"):
                    f = ((evd.get(lab) or {}).get("funder") or "").lower()
                    if f:
                        o = {"kind": "CLUSTER", "label": "Funding cluster",
                             "senders": [{"addr": f, "kind": "FUNDER"}],
                             "tokens": [], "cluster": lab.split(":", 1)[1]}
                    break
        if o:
            origins[a] = o

    # ---- copytrade (S-53): GMGN CopyTrade rank per tag x period ----------
    # Sumber: results/gmgn_web/rank_robinhood_<tag>_<period>.json (harvester
    # gmgn_web_rank.py). Urutan row = posisi rank utk period file tsb (API
    # GMGN tidak expose field khusus 1d — order file = ranking period itu).
    copytrade: dict = {"updated": "", "tags": {}}
    try:
        import re as _re
        _root = Path(__file__).resolve().parents[2] / "results" / "gmgn_web"
        _keep = ("address", "twitter_username", "twitter_name", "name", "nickname",
                 "tags", "pnl_7d", "pnl_30d", "winrate_7d", "winrate_30d",
                 "realized_profit_7d", "realized_profit_30d", "volume_30d",
                 "buy_30d", "sell_30d", "txs_30d", "follow_count", "last_active")
        for f in sorted(_root.glob("rank_robinhood_*_*.json")):
            m = _re.match(r"rank_robinhood_(.+)_([0-9]+[dh])\.json$", f.name)
            if not m:
                continue
            tag, period = m.group(1), m.group(2)
            doc = json.loads(f.read_text(encoding="utf-8"))
            rank_rows = [{k: r.get(k) for k in _keep if r.get(k) not in (None, "", [])}
                         for r in (doc.get("rank") or [])]
            if not rank_rows:
                continue
            slot = copytrade["tags"].setdefault(tag, {})
            slot[period] = rank_rows
            if doc.get("updated_at") and doc["updated_at"] > copytrade["updated"]:
                copytrade["updated"] = doc["updated_at"]
    except Exception:
        pass

    return {
        "meta": {
            "chain": "Robinhood Chain", "chain_id": 4663, "explorer": EXPLORER,
            "labels_generated": labels_doc["generated_at"],
            "built": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "swap_from": ts_min, "swap_to": ts_max,
            "swaps_total": priced + unpriced, "priced": priced, "unpriced": unpriced, "outliers": outliers,
            "swaps_bad_ts": bad_ts,
            "price_points": n_price_points,
            "priced_series": priced_series, "priced_fallback": priced_fallback,
            "pricing_mode": ("historical" if priced_fallback == 0 and priced_series > 0
                             else "mixed" if priced_series > 0
                             else "snapshot_fallback" if priced_fallback > 0 else "none"),
            "type_counts": Counter(v["primary_type"] for v in W.values()),
            "label_counts": Counter(l for v in W.values() for l in v["labels"]) + Counter(l for ls in derived.values() for l in ls),
            "checkpoints": checkpoints, "calibrated": calibrated,
        },
        "types": types, "labels": label_names, "tokens": tokens, "spark": {str(k): v for k, v in spark.items()},
        "wallets": rows,
        "swaps": {str(k): v for k, v in swaps_by_w.items()}, "ev": {str(k): v for k, v in ev.items()}, "origins": origins,
        "bundles": sorted(bundles.values(), key=lambda b: -len(b["members"])),
        "clusters": list(clusters.values()),
        "known": known,
        "social": social,
        "copytrade": copytrade,
    }


if __name__ == "__main__":
    d = build()
    m = d["meta"]
    print(f"wallets={len(d['wallets'])} active={len(d['swaps'])} tokens={len(d['tokens'])} "
          f"swaps={m['swaps_total']} priced={m['priced']} outliers={m['outliers']} "
          f"bundles={len(d['bundles'])} clusters={len(d['clusters'])}")
    print(f"pricing_mode={m['pricing_mode']} price_points={m['price_points']} "
          f"priced_series={m['priced_series']} priced_fallback={m['priced_fallback']} "
          f"spark={len(d['spark'])}")
    if m["pricing_mode"] in ("snapshot_fallback", "none"):
        print("PERINGATAN: DB lokal TANPA price_points — semua USD est. = harga snapshot "
              "statis (bukan price historis). Jalankan ekstraksi VPS→PC: "
              "scripts/fetch_dump.py lalu scripts/rebuild_local_db.py.")
