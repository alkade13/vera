"""Tests for gpu_queue.py (python -m pytest tests). A stand-in nvidia-smi reports memory."""

from __future__ import annotations

import json
import os
import signal
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gpu_queue as gq  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="uses a POSIX shell stand-in for nvidia-smi")


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    (tmp_path / "jobs").mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    smi = bin_dir / "nvidia-smi"
    smi.write_text('#!/bin/sh\necho "0, 8192, ${FAKE_GPU_USED:-1024}"\n')
    smi.chmod(smi.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return tmp_path


def queue(ws: Path, job_id: str, cmd: str, **extra) -> Path:
    p = ws / "jobs" / f"{job_id}.json"
    p.write_text(json.dumps({"id": job_id, "cmd": cmd, "status": "queued", "agent": "gpt", **extra}))
    time.sleep(0.01)  # distinct mtimes keep the order stable
    return p


def wait_for(path: Path, statuses: set, timeout: float = 15) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        job = json.loads(path.read_text())
        if job.get("status") in statuses:
            return job
        time.sleep(0.1)
    raise AssertionError(f"{path.name} stayed {json.loads(path.read_text()).get('status')}")


def test_runs_a_job_and_records_the_result(ws):
    p = queue(ws, "j1", f'{sys.executable} -c "import os; print(\'hello\', os.environ.get(\'CUDA_VISIBLE_DEVICES\'))"',
              gpu_mem_gb=2)
    state = gq.schedule_once(ws)
    assert state["started_now"] == ["j1"] and state["gpus"][0]["free_gb"] == pytest.approx(7.0)
    job = wait_for(p, {"done", "failed"})
    assert job["status"] == "done" and job["exit_code"] == 0 and job["gpu"] == "0"
    log = (ws / "logs" / "j1.log").read_text()
    assert "hello 0" in log and "[queue" in log


def test_waits_for_memory_and_slots_and_respects_priority(ws, monkeypatch):
    big = queue(ws, "big", "true", gpu_mem_gb=7.5)
    queue(ws, "small", "true", gpu_mem_gb=1)
    state = gq.schedule_once(ws)  # 7 GB free - 0.5 reserve < 7.5: big waits, and blocks the line
    assert state["started_now"] == [] and "big needs 7.5 GB" in state["waiting_for"]
    state = gq.schedule_once(ws, backfill=True)
    assert state["started_now"] == ["small"]
    monkeypatch.setenv("FAKE_GPU_USED", "0")
    urgent = queue(ws, "urgent", "true", gpu_mem_gb=1, priority=5)
    wait_for(ws / "jobs" / "small.json", {"done"})
    state = gq.schedule_once(ws, max_parallel=1)
    assert state["started_now"] == ["urgent"]  # higher priority goes first
    wait_for(urgent, {"done"})
    state = gq.schedule_once(ws, max_parallel=1)
    assert state["started_now"] == ["big"]
    wait_for(big, {"done"})


def test_one_slot_means_one_job(ws):
    a = queue(ws, "a", "sleep 2", gpu_mem_gb=1)
    queue(ws, "b", "true", gpu_mem_gb=1)
    assert gq.schedule_once(ws, max_parallel=1)["started_now"] == ["a"]
    wait_for(a, {"running"})
    state = gq.schedule_once(ws, max_parallel=1)
    assert state["started_now"] == [] and state["running"] == ["a"]
    wait_for(a, {"done"})
    assert gq.schedule_once(ws, max_parallel=1)["started_now"] == ["b"]


def test_failure_and_cancel(ws):
    bad = queue(ws, "bad", "exit 3")
    gq.schedule_once(ws, max_parallel=2)
    job = wait_for(bad, {"failed", "done"})
    assert job["status"] == "failed" and job["exit_code"] == 3
    slow = queue(ws, "slow", "sleep 30")
    gq.schedule_once(ws, max_parallel=2)
    job = wait_for(slow, {"running"})
    os.kill(job["supervisor_pid"], signal.SIGTERM)
    job = wait_for(slow, {"cancelled", "failed", "done"})
    assert job["status"] == "cancelled"


def test_without_nvidia_smi_uses_slots_only(ws, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    p = queue(ws, "cpu", "true", gpu_mem_gb=100)
    state = gq.schedule_once(ws)
    assert state["started_now"] == ["cpu"] and state["gpus"] is None and "unavailable" in state["note"]
    wait_for(p, {"done"})
