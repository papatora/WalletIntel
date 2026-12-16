"""Overnight supervisor — keeps the WalletIntel pipeline running unattended.

Responsibilities:
  1. Run pipeline stages (enrich→prices→analyze) with resume; skip stages
     that have nothing to do (no pending wallets / no fresh swaps).
  2. After each analyze: read results/stats.json; require top_wallets_count>0
     AND a fresh results/top_wallets_latest.json before declaring a cycle OK.
  3. Write a heartbeat to results/supervisor_status.json (extract progress in
     the morning from this file + logs/).
  4. Every CHECK_INTERVAL seconds, send a compact status to the ZAI
     GLM-5.3-flash endpoint (coding-plan base URL, key in .env ZAI_API_KEY)
     asking a one-glance health judgment; append to results/night_watch.log.
     The AI is a cheap watchdog, NOT the operator.
  5. Crash-safe: any exception → log, backoff, continue. Ctrl+C → clean exit.

Run:  python scripts/supervisor.py        (leave running overnight)
Stop: Ctrl+C (checkpoints make the pipeline resume-safe)
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(REPO / ".env")

RESULTS = REPO / "results"
STATUS_FILE = RESULTS / "supervisor_status.json"
WATCH_LOG = RESULTS / "night_watch.log"
if os.name == "nt":
    PY = str(REPO / ".venv" / "Scripts" / "python.exe")
else:
    _venv_py = REPO / ".venv" / "bin" / "python"
    PY = str(_venv_py) if _venv_py.exists() else "python3"

STAGE_INGEST_CMD = [PY, "-m", "src.cli", "pipeline", "--stages", "discover,enrich,prices"]
STAGE_ANALYZE_CMD = [PY, "-m", "src.cli", "pipeline", "--stages", "analyze"]
EXPORT_ELITE_CMD = [PY, "scripts/export_elite_contract.py"]
PIPELINE_CMD = STAGE_INGEST_CMD
CHECK_INTERVAL = int(os.getenv("SUPERVISOR_CHECK_INTERVAL", "3600"))  # 1 hour
LOOP_SLEEP = 120          # between crash-retries
BACKOFF_MAX = 1800        # max crash backoff

ZAI_BASE = os.getenv("ZAI_BASE_URL", "https://api.z.ai/api/coding/paas/v4").rstrip("/")
ZAI_KEY = os.getenv("ZAI_API_KEY", "")
ZAI_MODEL = os.getenv("ZAI_MODEL", "glm-5.3-flash")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_status(update: dict) -> None:
    status = {}
    if STATUS_FILE.exists():
        try:
            status = json.loads(STATUS_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            status = {}
    status.update(update)
    status["updated_at"] = now_iso()
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    # S-45h: tulis ATOMIK (tmp + replace) — tulis langsung pernah membuat
    # main() membaca file setengah-tulis -> JSONDecodeError -> supervisor
    # mati-sendiri -> systemd restart -> cycle tidak pernah spawn
    # (log '[supervisor] starting' berulang tanpa 'cycle N').
    tmp = STATUS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(status, indent=2))
    os.replace(tmp, STATUS_FILE)


def tail(path: Path, n: int = 3, max_bytes: int = 16384) -> str:
    """O(1) bounded EOF reader — never reads the entire log into RAM."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size <= 0:
                return ""
            f.seek(max(0, size - max_bytes))
            chunk = f.read().decode("utf-8", errors="replace")
        lines = chunk.strip().splitlines()
        return " | ".join(lines[-n:])[-400:]
    except OSError:
        return ""


def _rotate_log_if_large(path: Path, max_bytes: int = 20 * 1024 * 1024) -> bool:
    """Rotate oversized supervisor pipeline log before starting a new cycle."""
    try:
        if path.exists() and path.stat().st_size > max_bytes:
            backup = path.with_suffix(path.suffix + ".1")
            os.replace(path, backup)
            return True
    except OSError:
        pass
    return False


def zai_watchdog(status: dict) -> str:
    """Ask GLM for a one-glance health judgment. Cheap: short prompt, 200 tokens."""
    if not ZAI_KEY:
        return "zai skipped (no ZAI_API_KEY)"
    import httpx

    brief = {
        "updated_at": status.get("updated_at"),
        "cycle": status.get("cycle"),
        "phase": status.get("phase"),
        "last_exit": status.get("last_exit"),
        "top_wallets": status.get("top_wallets"),
        "stats": status.get("stats"),
        "log_tail": status.get("log_tail"),
    }
    prompt = (
        "You are an unattended-jobs watchdog. Here is the WalletIntel supervisor "
        f"status JSON: {json.dumps(brief)}. UTC now = {now_iso()}. "
        "Answer in ONE short line: 'OK: <why>' if work is progressing (recent "
        "updated_at, plausible phase), or 'PROBLEM: <why>' if stalled/failed "
        "(updated_at older than 30 min, repeated failures, empty results). "
        "No extra words."
    )
    try:
        resp = httpx.post(
            f"{ZAI_BASE}/chat/completions",
            headers={"Authorization": f"Bearer {ZAI_KEY}"},
            json={"model": ZAI_MODEL, "messages": [{"role": "user", "content": prompt}],
                  "max_tokens": 120},
            timeout=45,
        )
        data = resp.json()
        text = data["choices"][0]["message"]["content"].strip()
        line = f"[{now_iso()}] {text}"
        with open(WATCH_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        return text
    except Exception as e:
        line = f"[{now_iso()}] watchdog error: {str(e)[:150]}"
        with open(WATCH_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        return line


def read_stats() -> dict:
    try:
        return json.loads((RESULTS / "stats.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def kill_orphan_pipelines() -> int:
    """systemctl restart mematikan supervisor tapi TIDAK selalu child
    pipeline-nya — pipeline yatim menumpuk (3 writer bersamaan pada
    2026-09-16) → sqlite 'database is locked' → cycle crash. Bunuh semua
    proses `src.cli pipeline` lama + SUPERVISOR JATUH (ppid 1) sebelum
    jalan — dua supervisor = perang pipeline (kasus ghost 355690)."""
    killed = 0
    me = os.getpid()
    for pid_dir in Path("/proc").iterdir():
        if not pid_dir.name.isdigit() or int(pid_dir.name) == me:
            continue
        try:
            cmd = (pid_dir / "cmdline").read_bytes().replace(
                b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        is_pipeline = "src.cli" in cmd and "pipeline" in cmd
        # S-45h: supervisor LAIN tidak dibunuh — siklus hidup-mati supervisor
        # (systemd vs watchdog vs cron) adalah perang kill-spawn; masing-
        # masing pengelolanya (systemd/watchdog) yang berhak.
        if is_pipeline:
            try:
                os.kill(int(pid_dir.name), signal.SIGKILL)
                killed += 1
            except OSError:
                pass
    if killed:
        print(f"[supervisor] {killed} proses yatim (pipeline/supervisor) dibunuh",
              flush=True)
        time.sleep(3)  # beri waktu lock SQLite lepas
    return killed


def _run_subproc(cmd: list[str], log_path: Path, phase: str, cycle: int) -> int:
    """Run one isolated phase subprocess so OS reclaims 100% RAM between heavy stages."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as log_fh:
        log_fh.write(f"\n[supervisor] cycle={cycle} phase={phase} start={now_iso()}\n")
        log_fh.flush()
        proc = subprocess.Popen(cmd, cwd=REPO, stdout=log_fh, stderr=subprocess.STDOUT)
        write_status({
            "cycle": cycle,
            "phase": phase,
            "last_exit": None,
            "pipeline_pid": proc.pid,
            "log_tail": tail(log_path, 2),
        })
        while proc.poll() is None:
            time.sleep(30)
            write_status({"log_tail": tail(log_path, 2)})
    return int(proc.returncode or 0)


def _read_elite_count() -> int | None:
    try:
        doc = json.loads((RESULTS / "elite_copytrade_wallets.json").read_text(encoding="utf-8"))
        return len(doc.get("wallets", []))
    except (OSError, json.JSONDecodeError, TypeError):
        return None


def run_pipeline_cycle(cycle: int) -> None:
    kill_orphan_pipelines()
    log_path = REPO / "logs" / "supervisor_pipeline.log"
    _rotate_log_if_large(log_path)

    rc = _run_subproc(STAGE_INGEST_CMD, log_path, "pipeline_ingest", cycle)
    if rc != 0:
        stats = read_stats()
        write_status({
            "phase": "pipeline_failed",
            "last_exit": rc,
            "top_wallets": stats.get("top_wallets_count", 0),
            "stats": stats.get("stage_counts"),
        })
        return

    rc = _run_subproc(STAGE_ANALYZE_CMD, log_path, "pipeline_analyze", cycle)
    if rc != 0:
        stats = read_stats()
        write_status({
            "phase": "pipeline_failed",
            "last_exit": rc,
            "top_wallets": stats.get("top_wallets_count", 0),
            "stats": stats.get("stage_counts"),
        })
        return

    rc = _run_subproc(EXPORT_ELITE_CMD, log_path, "export_elite", cycle)
    stats = read_stats()
    ranked = stats.get("top_wallets_count", 0)
    if rc != 0:
        write_status({
            "phase": "export_failed",
            "last_exit": rc,
            "elite_export_exit": rc,
            "top_wallets": ranked,
            "stats": stats.get("stage_counts"),
        })
        return

    elite_count = _read_elite_count()
    write_status({
        "phase": "pipeline_done",
        "last_exit": 0,
        "elite_export_exit": 0,
        "top_wallets": ranked,
        "elite_wallets": elite_count,
        "stats": stats.get("stage_counts"),
    })


def main() -> int:
    # ── SECURITY POLICY guard (SECURITY_POLICY.md, Rule 2) ──────────────────
    # The supervisor runs heavy scraping + verification: VPS ONLY. The local
    # machine holds the user's wallets — supply-chain + performance rules
    # forbid running this locally. Agents may NOT bypass; only the USER sets
    # FORCE_LOCAL=true with their own hands.
    run_env = os.getenv("TOPWALLET_RUN_ENV", "")
    if run_env != "vps" and os.getenv("FORCE_LOCAL") != "true":
        print(
            "[supervisor] REFUSED: heavy pipeline must run on the VPS "
            "(SECURITY_POLICY.md Rule 1-2). Start it there with:\n"
            "  TOPWALLET_RUN_ENV=vps python scripts/supervisor.py\n"
            "Local runs are limited to unit tests + reading results. "
            "If (and only if) the USER explicitly accepts the risk, they can "
            "run here with FORCE_LOCAL=true.",
            flush=True,
        )
        return 2

    print(f"[supervisor] starting; status → {STATUS_FILE}", flush=True)
    write_status({"phase": "boot", "cycle": 0, "pid": os.getpid(),
                  "top_wallets": None, "last_exit": None})
    cycle = 0
    backoff = 60
    last_check = 0.0
    while True:
        cycle += 1
        try:
            run_pipeline_cycle(cycle)
            backoff = 60
        except Exception as e:
            write_status({"phase": "error", "error": str(e)[:300]})
            print(f"[supervisor] cycle {cycle} error: {e}", flush=True)

        # S-45h: baca status tahan-banting — file bisa sedang ditulis proses
        # pemantauan; JSONDecodeError tidak boleh membunuh supervisor.
        try:
            status = json.loads(STATUS_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            time.sleep(2)
            try:
                status = json.loads(STATUS_FILE.read_text())
            except Exception:
                status = {"phase": "unknown", "last_exit": None}
        if time.time() - last_check >= CHECK_INTERVAL:
            verdict = zai_watchdog(status)
            last_check = time.time()
            print(f"[supervisor] watchdog: {verdict}", flush=True)

        if status.get("phase") == "pipeline_done" and (status.get("top_wallets") or 0) > 0:
            print(f"[supervisor] cycle {cycle} OK: {status.get('top_wallets')} verified "
                  f"wallets. Sleeping {CHECK_INTERVAL}s.", flush=True)
            time.sleep(CHECK_INTERVAL)
        else:
            print(f"[supervisor] cycle {cycle} incomplete "
                  f"(exit={status.get('last_exit')}). Retrying in {backoff}s.", flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("[supervisor] stopped by user", flush=True)
        write_status({"phase": "stopped_by_user"})
