"""
JobManager — Phase 5.1
======================
Manages animation jobs: creation, queuing, execution, cancellation.
Emits events via EventBus → WebSocket clients.

Components:
    EventBus    — broadcasts JSON events to all connected WebSocket clients
    RunningJob  — wraps Orchestrator + emits events at each pipeline step
    JobManager  — queue, max_parallel, job lifecycle
"""

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import WebSocket

logger = logging.getLogger("job_manager")

DATA_DIR = Path("data")
JOBS_DIR = DATA_DIR / "jobs"
SETTINGS_FILE = DATA_DIR / "settings.json"


# ═══════════════════════════════════════════════════════════════
# EventBus
# ═══════════════════════════════════════════════════════════════

class EventBus:
    """Broadcasts events to all connected WebSocket clients."""

    def __init__(self):
        self._clients: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._clients.append(ws)
        logger.info(f"WS client connected (total: {len(self._clients)})")

    def disconnect(self, ws: WebSocket):
        if ws in self._clients:
            self._clients.remove(ws)
        logger.info(f"WS client disconnected (total: {len(self._clients)})")

    async def emit(self, event_type: str, job_id: str, **data):
        event = {
            "type": event_type,
            "job_id": job_id,
            "ts": time.time(),
            "data": data,
        }
        dead = []
        for client in self._clients:
            try:
                await client.send_json(event)
            except Exception:
                dead.append(client)
        for c in dead:
            self.disconnect(c)

    def emit_sync(self, event_type: str, job_id: str, **data):
        """Sync wrapper — schedules emit on the running event loop."""
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.run_coroutine_threadsafe(
                    self.emit(event_type, job_id, **data), loop
                )
        except Exception as exc:
            logger.warning(f"emit_sync failed: {exc}")


# ═══════════════════════════════════════════════════════════════
# Job status
# ═══════════════════════════════════════════════════════════════

class JobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    ESCALATED = "escalated"
    CANCELLED = "cancelled"


# ═══════════════════════════════════════════════════════════════
# RunningJob
# ═══════════════════════════════════════════════════════════════

class RunningJob:
    """
    Wraps Orchestrator execution for a single animation job.
    Persists meta.json + events.jsonl to data/jobs/{job_id}/.
    """

    def __init__(self, job_id: str, exercise: str, variant: str,
                 config: dict, event_bus: EventBus):
        self.job_id = job_id
        self.exercise = exercise
        self.variant = variant
        self.config = config
        self.event_bus = event_bus

        self.state: JobState = JobState.QUEUED
        self.created_at: float = time.time()
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.error: Optional[str] = None

        # Current pipeline status reported by Orchestrator's on_event
        self.pipeline_status: str = "INIT"
        self.current_phase: str = ""
        self.iteration: int = 0
        self.tokens_used: int = 0
        self.cost_usd: float = 0.0

        # Collected data
        self.renders: list[dict] = []       # {phase, iter, urls[]}
        self.agent_responses: list[dict] = []
        self.measurements: list[dict] = []
        self.log_events: list[dict] = []
        self.export_urls: dict = {}

        self._task: Optional[asyncio.Task] = None
        self._cancelled = False

        # Ensure directory
        self.job_dir = JOBS_DIR / job_id
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self._save_meta()

    # ── Persistence ─────────────────────────────────────────────

    def _save_meta(self):
        meta = {
            "job_id": self.job_id,
            "exercise": self.exercise,
            "variant": self.variant,
            "state": self.state.value,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "pipeline_status": self.pipeline_status,
            "current_phase": self.current_phase,
            "iteration": self.iteration,
            "tokens_used": self.tokens_used,
            "cost_usd": self.cost_usd,
            "error": self.error,
            "export_urls": self.export_urls,
            "config": {
                k: v for k, v in self.config.items()
                if k not in ("api_key",)  # never persist API key
            },
        }
        (self.job_dir / "meta.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )

    def _append_event(self, event: dict):
        self.log_events.append(event)
        with open(self.job_dir / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")

    # ── on_event callback (called by Orchestrator thread) ────────

    def _on_event(self, event_type: str, job_id: str, **data):
        event = {
            "type": event_type,
            "job_id": job_id,
            "ts": time.time(),
            "data": data,
        }
        self._append_event(event)

        # Update local state
        if event_type == "status_change":
            self.pipeline_status = data.get("to", self.pipeline_status)
            self.current_phase = data.get("phase", self.current_phase)
            self.iteration = data.get("iteration", self.iteration)
            self._save_meta()
        elif event_type == "render_ready":
            self.renders.append(data)
        elif event_type == "agent_response":
            self.agent_responses.append(data)
            self.tokens_used += data.get("tokens", 0)
        elif event_type == "measurements":
            self.measurements.append(data)
        elif event_type == "heartbeat":
            self.tokens_used = data.get("tokens_used", self.tokens_used)
            self.cost_usd = data.get("cost", self.cost_usd)
            self._save_meta()

        # Broadcast to WS clients
        self.event_bus.emit_sync(event_type, job_id, **data)

    # ── Execution ────────────────────────────────────────────────

    async def start(self):
        """Launch Orchestrator in thread pool."""
        self.state = JobState.RUNNING
        self.started_at = time.time()
        self._save_meta()
        self.event_bus.emit_sync("job_created", self.job_id,
                                 exercise=self.exercise,
                                 variant=self.variant,
                                 config={k: v for k, v in self.config.items()
                                         if k != "api_key"})

        self._task = asyncio.create_task(self._run_in_thread())

    async def _run_in_thread(self):
        try:
            result = await asyncio.to_thread(self._run_sync)
            if self._cancelled:
                self._finish(JobState.CANCELLED)
            else:
                self.export_urls = result.get("export_paths", {})
                self._finish(JobState.DONE)
                self.event_bus.emit_sync("done", self.job_id,
                                         export_urls=self.export_urls,
                                         final_score=result.get("final_score"),
                                         total_cost=self.cost_usd)
        except Exception as exc:
            logger.exception(f"Job {self.job_id} failed: {exc}")
            self.error = str(exc)
            self._finish(JobState.ESCALATED)
            self.event_bus.emit_sync("escalated", self.job_id,
                                     reason="exception", detail=str(exc))

    def _run_sync(self) -> dict:
        """Runs in thread pool. Imports heavy deps here to keep import fast."""
        from blender_bridge import BlenderBridge
        from orchestrator import Orchestrator

        blend_file = self.config.get("blend_file", "")
        if not blend_file:
            raise ValueError("blend_file not configured in settings")

        bridge = BlenderBridge(blend_file)
        orch = Orchestrator(
            bridge=bridge,
            output_dir=str(JOBS_DIR / self.job_id / "output"),
            spec_cache_dir=str(DATA_DIR / "specs"),
            on_event=self._on_event,
        )
        anim_job = orch.create_job(
            exercise=self.exercise,
            variant=self.variant,
            budget_tokens=self.config.get("budget_tokens", 500_000),
            budget_time=self.config.get("budget_time", 1800),
            use_cached_spec=self.config.get("use_cached_spec", True),
        )
        result = orch.run(anim_job)

        # Map Orchestrator result to our schema
        return {
            "export_paths": getattr(anim_job, "export_paths", {}),
            "final_score": None,
        }

    def cancel(self):
        self._cancelled = True
        if self._task and not self._task.done():
            self._task.cancel()

    def _finish(self, state: JobState):
        self.state = state
        self.finished_at = time.time()
        self._save_meta()

    # ── Serialisation ────────────────────────────────────────────

    def to_dict(self, full: bool = False) -> dict:
        d = {
            "job_id": self.job_id,
            "exercise": self.exercise,
            "variant": self.variant,
            "state": self.state.value,
            "pipeline_status": self.pipeline_status,
            "current_phase": self.current_phase,
            "iteration": self.iteration,
            "tokens_used": self.tokens_used,
            "cost_usd": self.cost_usd,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
            "export_urls": self.export_urls,
        }
        if full:
            d["renders"] = self.renders
            d["agent_responses"] = self.agent_responses
            d["measurements"] = self.measurements
            d["log"] = self.log_events
        return d


# ═══════════════════════════════════════════════════════════════
# JobManager
# ═══════════════════════════════════════════════════════════════

class JobManager:
    """
    Central manager for all animation jobs.

    - Holds active + completed jobs in memory
    - Reloads persisted jobs on startup
    - Runs up to max_parallel jobs simultaneously; others → QUEUED
    - Broadcasts lifecycle events via EventBus
    """

    def __init__(self, event_bus: EventBus, max_parallel: int = 2):
        self.event_bus = event_bus
        self.max_parallel = max_parallel

        # All jobs ever seen (active + history)
        self._jobs: dict[str, RunningJob] = {}

        # FIFO queue of job_ids waiting to start
        self._queue: list[str] = []

        self._load_persisted_jobs()

    # ── Startup: reload persisted jobs ──────────────────────────

    def _load_persisted_jobs(self):
        """Reload job metadata from disk on server start."""
        if not JOBS_DIR.exists():
            return
        for meta_file in sorted(JOBS_DIR.glob("*/meta.json")):
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                job_id = meta["job_id"]
                job = RunningJob(
                    job_id=job_id,
                    exercise=meta["exercise"],
                    variant=meta["variant"],
                    config=meta.get("config", {}),
                    event_bus=self.event_bus,
                )
                # Restore state (don't restart — just show history)
                raw_state = meta.get("state", "escalated")
                if raw_state in ("queued", "running"):
                    # Process was killed mid-run — mark as escalated
                    job.state = JobState.ESCALATED
                    job.error = "Server restarted during execution"
                else:
                    job.state = JobState(raw_state)
                job.created_at = meta.get("created_at", job.created_at)
                job.started_at = meta.get("started_at")
                job.finished_at = meta.get("finished_at")
                job.pipeline_status = meta.get("pipeline_status", "INIT")
                job.current_phase = meta.get("current_phase", "")
                job.iteration = meta.get("iteration", 0)
                job.tokens_used = meta.get("tokens_used", 0)
                job.cost_usd = meta.get("cost_usd", 0.0)
                job.error = job.error or meta.get("error")
                job.export_urls = meta.get("export_urls", {})

                # Reload events log
                events_file = JOBS_DIR / job_id / "events.jsonl"
                if events_file.exists():
                    for line in events_file.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if line:
                            job.log_events.append(json.loads(line))

                self._jobs[job_id] = job
            except Exception as exc:
                logger.warning(f"Failed to reload job from {meta_file}: {exc}")

    # ── Public API ───────────────────────────────────────────────

    async def create_job(self, exercise: str, variant: str,
                         config: dict) -> RunningJob:
        """Create a new job. Starts immediately or queues it."""
        job_id = uuid.uuid4().hex[:12]
        job = RunningJob(job_id, exercise, variant, config, self.event_bus)
        self._jobs[job_id] = job

        active_count = self._active_count()
        if active_count < self.max_parallel:
            await job.start()
        else:
            position = len(self._queue) + 1
            self._queue.append(job_id)
            self.event_bus.emit_sync("queued", job_id, position=position)
            logger.info(f"Job {job_id} queued at position {position}")

        return job

    async def cancel_job(self, job_id: str):
        job = self._get_or_raise(job_id)
        if job.state in (JobState.DONE, JobState.ESCALATED, JobState.CANCELLED):
            return
        if job_id in self._queue:
            self._queue.remove(job_id)
        job.cancel()
        job.state = JobState.CANCELLED
        job.finished_at = time.time()
        job._save_meta()
        self.event_bus.emit_sync("status_change", job_id,
                                  from_=job.pipeline_status, to="CANCELLED")

    async def delete_job(self, job_id: str):
        job = self._get_or_raise(job_id)
        if job.state == JobState.RUNNING:
            await self.cancel_job(job_id)
        import shutil
        shutil.rmtree(job.job_dir, ignore_errors=True)
        del self._jobs[job_id]

    def get_job(self, job_id: str) -> Optional[RunningJob]:
        return self._jobs.get(job_id)

    def list_jobs(self, status: Optional[list[str]] = None,
                  limit: int = 100) -> list[dict]:
        jobs = list(self._jobs.values())
        jobs.sort(key=lambda j: j.created_at, reverse=True)
        if status:
            jobs = [j for j in jobs if j.state.value in status]
        return [j.to_dict() for j in jobs[:limit]]

    def get_job_full(self, job_id: str) -> Optional[dict]:
        job = self._jobs.get(job_id)
        if job is None:
            return None
        return job.to_dict(full=True)

    # ── Queue management ─────────────────────────────────────────

    def on_job_finished(self, job_id: str):
        """Called when a job finishes — starts next queued job."""
        if self._queue:
            next_id = self._queue.pop(0)
            next_job = self._jobs.get(next_id)
            if next_job:
                asyncio.create_task(next_job.start())
                logger.info(f"Started queued job {next_id}")

    def _active_count(self) -> int:
        return sum(1 for j in self._jobs.values() if j.state == JobState.RUNNING)

    def _get_or_raise(self, job_id: str) -> RunningJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(f"Job {job_id} not found")
        return job
