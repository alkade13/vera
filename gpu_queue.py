#!/usr/bin/env python3
"""
gpu_queue.py: start queued jobs when the GPU has room for them.

    python gpu_queue.py <workspace>              # keep scheduling until Ctrl+C
    python gpu_queue.py <workspace> --once       # a single pass

Options: --interval 15 (seconds between checks), --max-parallel 1, --reserve-gb 0.5
(memory always left free), --default-gb 4 (for jobs that don't say), --backfill
(let a smaller job jump ahead when the first one in line doesn't fit).

An agent queues work by writing jobs/<id>.json with "status": "queued":

    {"id": "j-r031", "cmd": "python train.py --seed 1", "status": "queued", "agent": "gemini",
     "gpu_mem_gb": 3.5, "priority": 0, "run_id": "r031", "idea": "cosine-vs-step-lr"}

Jobs start in order of priority (higher first), then age. Each one runs with the
workspace as its working folder, output appended to its log (default
logs/<id>.log), CUDA_VISIBLE_DEVICES set to the GPU with the most free memory, and
its job file kept up to date: running → done / failed / cancelled, with pid, started,
finished and exit_code. A small supervisor process (this file with --run-job)
watches each job, so jobs keep running and still get recorded if the queue stops.

Security: the queue runs whatever `cmd` a queued job file contains, on this computer.
Only run it for workspaces where you trust everything that can write to jobs/.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

QUEUED = {"queued", "pending", "waiting", "scheduled"}
STATE_FILE = ".vera/queue.json"
START_GRACE_S = 90      # a job's memory may not show in nvidia-smi until this long after start


# ── small helpers ────────────────────────────────────────────────────────
def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":  # os.kill(pid, 0) would *terminate* the process on Windows
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def detach_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)}
    return {"start_new_session": True}


def gpus(nvidia_smi: str = "nvidia-smi") -> list[dict] | None:
    """[{index, free_gb, total_gb}] or None when there's no usable nvidia-smi."""
    exe = shutil.which(nvidia_smi)
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=index,memory.total,memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    found = []
    for line in out.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        try:
            total, used = float(parts[1]), float(parts[2])
        except (IndexError, ValueError):
            continue
        found.append({"index": parts[0], "free_gb": (total - used) / 1024, "total_gb": total / 1024})
    return found or None


# ── jobs ─────────────────────────────────────────────────────────────────
def load_jobs(ws: Path) -> list[tuple[Path, dict]]:
    out = []
    for p in sorted((ws / "jobs").glob("*.json")):
        j = read_json(p)
        if j:
            j.setdefault("id", p.stem)
            out.append((p, j))
    return out


def estimate_gb(job: dict, default_gb: float) -> float:
    try:
        return float(job.get("gpu_mem_gb", default_gb))
    except (TypeError, ValueError):
        return default_gb


def queued_jobs(jobs: list[tuple[Path, dict]]) -> list[tuple[Path, dict]]:
    q = [(p, j) for p, j in jobs if str(j.get("status", "")).lower() in QUEUED and j.get("cmd")]

    def prio(j: dict) -> float:
        try:
            return float(j.get("priority", 0))
        except (TypeError, ValueError):
            return 0.0

    return sorted(q, key=lambda pj: (-prio(pj[1]), pj[0].stat().st_mtime if pj[0].exists() else 0))


def queue_owned_running(jobs: list[tuple[Path, dict]]) -> list[tuple[Path, dict]]:
    """Jobs the queue started that are still alive."""
    out = []
    for p, j in jobs:
        if not j.get("queue"):
            continue
        st = str(j.get("status", "")).lower()
        if st == "starting" and time.time() - p.stat().st_mtime < START_GRACE_S:
            out.append((p, j))
        elif st in ("running", "starting") and pid_alive(j.get("supervisor_pid") or j.get("pid")):
            out.append((p, j))
    return out


def started_recently(job: dict) -> bool:
    try:
        return time.time() - datetime.fromisoformat(str(job.get("queue_started"))).timestamp() < START_GRACE_S
    except ValueError:
        return False


def start_job(ws: Path, path: Path, job: dict, gpu: str | None) -> None:
    job.setdefault("log", f"logs/{job['id']}.log")
    job.update(status="starting", queue=True, queue_started=now_iso(), gpu=gpu)
    write_json(path, job)
    cmd = [sys.executable, str(Path(__file__).resolve()), str(ws), "--run-job", str(path)]
    if gpu is not None:
        cmd += ["--gpu", str(gpu)]
    _CHILDREN.append(subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      stdin=subprocess.DEVNULL, cwd=str(ws), **detach_kwargs()))


def run_job(job_path: Path, ws: Path, gpu: str | None) -> int:
    """Supervisor: run one job's cmd and record how it ended."""
    job = read_json(job_path)
    log_path = ws / job.get("log", f"logs/{job_path.stem}.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if gpu is not None:
        env["CUDA_VISIBLE_DEVICES"] = str(gpu)
    cancelled = {"flag": False}
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"[queue {now_iso()}] starting on GPU {gpu if gpu is not None else '?'}: {job.get('cmd')}\n")
        log.flush()
        proc = subprocess.Popen(str(job.get("cmd")), shell=True, cwd=str(ws), stdout=log, stderr=subprocess.STDOUT,
                                env=env, **({"start_new_session": True} if os.name != "nt" else {}))
        job.update(status="running", started=now_iso(), pid=proc.pid, supervisor_pid=os.getpid())
        write_json(job_path, job)

        def stop(*_):
            cancelled["flag"] = True
            try:
                if os.name == "nt":
                    proc.terminate()
                else:
                    os.killpg(proc.pid, signal.SIGTERM)
            except (OSError, ProcessLookupError):
                pass

        signal.signal(signal.SIGTERM, stop)
        if hasattr(signal, "SIGINT"):
            signal.signal(signal.SIGINT, stop)
        rc = proc.wait()
        log.write(f"[queue {now_iso()}] finished with exit code {rc}\n")
    final = read_json(job_path) or job  # keep anything the job itself wrote meanwhile
    final.update(status="cancelled" if cancelled["flag"] else ("done" if rc == 0 else "failed"),
                 finished=now_iso(), exit_code=rc)
    write_json(job_path, final)
    return rc


# ── scheduler ────────────────────────────────────────────────────────────
_CHILDREN: list[subprocess.Popen] = []   # supervisors this process started


def reap_children() -> None:
    """Collect finished supervisors so they don't linger as zombies."""
    _CHILDREN[:] = [p for p in _CHILDREN if p.poll() is None]


def schedule_once(ws: Path, max_parallel: int = 1, reserve_gb: float = 0.5, default_gb: float = 4.0,
                  backfill: bool = False, nvidia_smi: str = "nvidia-smi") -> dict:
    reap_children()
    jobs = load_jobs(ws)
    running = queue_owned_running(jobs)
    queued = queued_jobs(jobs)
    devices = gpus(nvidia_smi)
    pending = sum(estimate_gb(j, default_gb) for _p, j in running if started_recently(j))
    started, waiting_for = [], ""
    for p, j in queued:
        if len(running) + len(started) >= max_parallel:
            waiting_for = f"{len(running) + len(started)} of {max_parallel} slot(s) in use"
            break
        need = estimate_gb(j, default_gb)
        if devices is None:
            start_job(ws, p, j, None)
            started.append(j["id"])
            continue
        best = max(devices, key=lambda d: d["free_gb"])
        free = best["free_gb"] - pending - reserve_gb
        if need <= free:
            start_job(ws, p, j, best["index"])
            started.append(j["id"])
            pending += need
        else:
            waiting_for = f"{j['id']} needs {need:g} GB, {max(free, 0):.1f} GB free"
            if not backfill:
                break
    state = {"pid": os.getpid(), "time": now_iso(), "time_epoch": time.time(), "max_parallel": max_parallel,
             "reserve_gb": reserve_gb, "default_gb": default_gb, "gpus": devices,
             "queued": [j["id"] for _p, j in queued if j["id"] not in started],
             "running": [j["id"] for _p, j in running] + started, "started_now": started,
             "waiting_for": waiting_for,
             "note": "" if devices is not None else "nvidia-smi unavailable: limiting by --max-parallel only"}
    return state


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workspace", type=Path, nargs="?")
    ap.add_argument("--interval", type=float, default=15)
    ap.add_argument("--max-parallel", type=int, default=1)
    ap.add_argument("--reserve-gb", type=float, default=0.5)
    ap.add_argument("--default-gb", type=float, default=4.0)
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--nvidia-smi", default="nvidia-smi")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--run-job", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--gpu", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.run_job:
        return run_job(args.run_job, Path(args.workspace or args.run_job.parent.parent), args.gpu)
    if not args.workspace:
        ap.error("give the workspace folder")
    ws = args.workspace.expanduser().resolve()
    if not ws.is_dir():
        print(f"Workspace not found: {ws}", file=sys.stderr)
        return 1
    state_path = ws / STATE_FILE
    other = read_json(state_path).get("pid")
    if not args.once and other and other != os.getpid() and pid_alive(other) and not read_json(state_path).get("stopped"):
        print(f"Another queue is already running for this workspace (pid {other}).", file=sys.stderr)
        return 1
    print(f"GPU queue for {ws}: every {args.interval:g}s, up to {args.max_parallel} job(s) at once. Ctrl+C to stop.",
          flush=True)
    running = {"on": True}

    def stop(*_):
        running["on"] = False

    signal.signal(signal.SIGTERM, stop)
    try:
        while running["on"]:
            state = schedule_once(ws, args.max_parallel, args.reserve_gb, args.default_gb, args.backfill,
                                  args.nvidia_smi)
            state["interval"] = args.interval
            write_json(state_path, state)
            for job_id in state["started_now"]:
                print(f"[{state['time']}] started {job_id}", flush=True)
            if args.once:
                break
            for _ in range(int(args.interval * 10)):
                if not running["on"]:
                    break
                time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    if not args.once:
        write_json(state_path, {**read_json(state_path), "stopped": now_iso()})
        print("Queue stopped. Jobs it started keep running.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
