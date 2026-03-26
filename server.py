"""
server.py — Phase 5.1
=====================
FastAPI server: REST API + WebSocket + static file serving.

Single process, single port (default 8000).
Serves both the API and the built React SPA.

Run:
    python server.py
    python server.py --host 0.0.0.0 --port 8000
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from job_manager import (
    DATA_DIR, JOBS_DIR, SETTINGS_FILE,
    EventBus, JobManager, JobState,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("server")

# ─── App setup ────────────────────────────────────────────────────────────────

app = FastAPI(title="Animation Pipeline Dashboard", version="5.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

event_bus = EventBus()
job_manager: Optional[JobManager] = None  # initialised in lifespan


# ─── Lifespan ─────────────────────────────────────────────────────────────────

@app.on_event("startup")
async def startup():
    global job_manager
    DATA_DIR.mkdir(exist_ok=True)
    JOBS_DIR.mkdir(exist_ok=True)
    (DATA_DIR / "specs").mkdir(exist_ok=True)

    settings = _load_settings()
    max_parallel = settings.get("max_parallel", 2)
    job_manager = JobManager(event_bus, max_parallel=max_parallel)
    logger.info(f"JobManager ready (max_parallel={max_parallel}, "
                f"loaded {len(job_manager._jobs)} persisted jobs)")


# ─── Settings helpers ─────────────────────────────────────────────────────────

DEFAULT_SETTINGS = {
    "api_key": "",
    "blend_file": "",
    "blender_executable": "",
    "max_parallel": 2,
    "budget_tokens": 500_000,
    "budget_time": 1800,
}


def _load_settings() -> dict:
    if SETTINGS_FILE.exists():
        try:
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return dict(DEFAULT_SETTINGS)


def _save_settings(data: dict):
    merged = {**DEFAULT_SETTINGS, **data}
    SETTINGS_FILE.write_text(json.dumps(merged, indent=2), encoding="utf-8")


def _mask_api_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return "••••••••"
    return key[:8] + "••••••"


# ═══════════════════════════════════════════════════════════════════════════════
# REST — Jobs
# ═══════════════════════════════════════════════════════════════════════════════

class CreateJobRequest(BaseModel):
    exercise: str
    variant: str
    use_cached_spec: bool = True
    budget_tokens: int = 500_000
    budget_time: int = 1800


@app.post("/api/jobs", status_code=201)
async def create_job(req: CreateJobRequest):
    settings = _load_settings()
    config = {
        "api_key": settings.get("api_key", ""),
        "blend_file": settings.get("blend_file", ""),
        "blender_executable": settings.get("blender_executable", ""),
        "use_cached_spec": req.use_cached_spec,
        "budget_tokens": req.budget_tokens,
        "budget_time": req.budget_time,
    }
    job = await job_manager.create_job(req.exercise, req.variant, config)
    return job.to_dict()


@app.get("/api/jobs")
def list_jobs(status: Optional[str] = None, limit: int = 100):
    status_list = status.split(",") if status else None
    return job_manager.list_jobs(status=status_list, limit=limit)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    data = job_manager.get_job_full(job_id)
    if data is None:
        raise HTTPException(404, f"Job {job_id} not found")
    return data


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    try:
        await job_manager.cancel_job(job_id)
    except KeyError:
        raise HTTPException(404, f"Job {job_id} not found")
    return {"ok": True}


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str):
    try:
        await job_manager.delete_job(job_id)
    except KeyError:
        raise HTTPException(404, f"Job {job_id} not found")
    return {"ok": True}


# Sub-resources

@app.get("/api/jobs/{job_id}/renders/{phase}/{iteration}")
def get_renders(job_id: str, phase: str, iteration: int):
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    renders = [r for r in job.renders
               if r.get("phase") == phase and r.get("iter") == iteration]
    return renders


@app.get("/api/jobs/{job_id}/agents")
def get_agents(job_id: str):
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job.agent_responses


@app.get("/api/jobs/{job_id}/measurements")
def get_measurements(job_id: str):
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job.measurements


@app.get("/api/jobs/{job_id}/log")
def get_log(job_id: str):
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job.log_events


@app.get("/api/jobs/{job_id}/spec")
def get_spec(job_id: str):
    spec_file = JOBS_DIR / job_id / "spec.json"
    if not spec_file.exists():
        raise HTTPException(404, "Spec not found")
    return json.loads(spec_file.read_text(encoding="utf-8"))


# ═══════════════════════════════════════════════════════════════════════════════
# REST — Settings
# ═══════════════════════════════════════════════════════════════════════════════

class SettingsUpdateRequest(BaseModel):
    api_key: Optional[str] = None
    blend_file: Optional[str] = None
    blender_executable: Optional[str] = None
    max_parallel: Optional[int] = None
    budget_tokens: Optional[int] = None
    budget_time: Optional[int] = None


@app.get("/api/settings")
def get_settings():
    s = _load_settings()
    s["api_key"] = _mask_api_key(s.get("api_key", ""))
    return s


@app.put("/api/settings")
def update_settings(req: SettingsUpdateRequest):
    current = _load_settings()
    update = req.model_dump(exclude_none=True)
    # Only update api_key if a real value was sent (not a mask)
    if "api_key" in update and "••" in update["api_key"]:
        del update["api_key"]
    current.update(update)
    _save_settings(current)
    current["api_key"] = _mask_api_key(current.get("api_key", ""))
    return current


class TestApiKeyRequest(BaseModel):
    api_key: Optional[str] = None  # if None, use stored key


@app.post("/api/settings/test-api-key")
def test_api_key(req: TestApiKeyRequest):
    settings = _load_settings()
    key = req.api_key or settings.get("api_key", "")
    if not key or "••" in key:
        key = settings.get("api_key", "")
    if not key:
        raise HTTPException(400, "No API key configured")
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=key)
        # Minimal call — count tokens to avoid any charge
        client.messages.count_tokens(
            model="claude-haiku-4-5-20251001",
            messages=[{"role": "user", "content": "ping"}],
        )
        return {"ok": True, "message": "API key is valid"}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}


@app.get("/api/settings/detect-blender")
def detect_blender():
    import shutil
    import subprocess

    candidates = ["blender", "blender.exe"]
    for name in candidates:
        path = shutil.which(name)
        if path:
            try:
                out = subprocess.check_output(
                    [path, "--version"], timeout=5,
                    stderr=subprocess.DEVNULL
                ).decode().strip().splitlines()[0]
                return {"found": True, "path": path, "version": out}
            except Exception:
                pass

    # Check common install locations on Windows
    common = [
        r"C:\Program Files\Blender Foundation",
        r"C:\Program Files (x86)\Blender Foundation",
    ]
    for base in common:
        base_path = Path(base)
        if base_path.exists():
            for exe in sorted(base_path.rglob("blender.exe"), reverse=True):
                return {"found": True, "path": str(exe), "version": "unknown"}

    return {"found": False, "path": "", "version": ""}


# ═══════════════════════════════════════════════════════════════════════════════
# REST — Specs cache
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/specs")
def list_specs():
    specs_dir = DATA_DIR / "specs"
    if not specs_dir.exists():
        return []
    specs = []
    for f in sorted(specs_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            specs.append({
                "name": f.stem,
                "exercise": data.get("exercise", ""),
                "variant": data.get("variant", ""),
                "last_score": data.get("production_meta", {}).get("trainer_score"),
                "production_runs": data.get("production_meta", {}).get("production_runs", 0),
                "created": data.get("production_meta", {}).get("created"),
            })
        except Exception:
            specs.append({"name": f.stem})
    return specs


@app.get("/api/specs/{spec_name}")
def get_spec_by_name(spec_name: str):
    spec_file = DATA_DIR / "specs" / f"{spec_name}.json"
    if not spec_file.exists():
        raise HTTPException(404, "Spec not found")
    return json.loads(spec_file.read_text(encoding="utf-8"))


# ═══════════════════════════════════════════════════════════════════════════════
# Static file serving (renders, FBX, video)
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/files/{file_path:path}")
def serve_file(file_path: str):
    """
    Serve files from data/ directory.
    Example: GET /api/files/jobs/abc123/renders/top_iter1/side.jpg
    """
    # file_path is relative to DATA_DIR
    full_path = DATA_DIR / file_path
    if not full_path.exists() or not full_path.is_file():
        raise HTTPException(404, "File not found")
    # Prevent path traversal
    try:
        full_path.resolve().relative_to(DATA_DIR.resolve())
    except ValueError:
        raise HTTPException(403, "Forbidden")
    return FileResponse(full_path)


# ═══════════════════════════════════════════════════════════════════════════════
# WebSocket
# ═══════════════════════════════════════════════════════════════════════════════

@app.websocket("/api/ws")
async def websocket_endpoint(ws: WebSocket):
    await event_bus.connect(ws)
    try:
        # Send current job list on connect so client can hydrate immediately
        jobs = job_manager.list_jobs()
        await ws.send_json({"type": "init", "jobs": jobs, "ts": time.time()})

        # Keep connection alive — receive pings / ignore messages
        while True:
            try:
                data = await ws.receive_text()
                if data == "ping":
                    await ws.send_text("pong")
            except WebSocketDisconnect:
                break
    finally:
        event_bus.disconnect(ws)


# ═══════════════════════════════════════════════════════════════════════════════
# React SPA static files
# ═══════════════════════════════════════════════════════════════════════════════

CLIENT_DIST = Path("client_dist")
CLIENT_SRC_DIST = Path("client") / "dist"


def _find_client_dist() -> Optional[Path]:
    for p in (CLIENT_DIST, CLIENT_SRC_DIST):
        if (p / "index.html").exists():
            return p
    return None


@app.get("/")
@app.get("/{path:path}")
def serve_spa(path: str = ""):
    """Catch-all: serve React SPA for any non-API route."""
    dist = _find_client_dist()
    if dist is None:
        return JSONResponse(
            {"error": "React SPA not built yet. Run: cd client && npm run build"},
            status_code=503,
        )
    index = dist / "index.html"
    return FileResponse(index)


def _mount_static():
    dist = _find_client_dist()
    if dist:
        app.mount("/assets", StaticFiles(directory=str(dist / "assets")), name="assets")
        logger.info(f"Serving React SPA from {dist}")
    else:
        logger.warning("React SPA not built — run: cd client && npm run build")


# ═══════════════════════════════════════════════════════════════════════════════
# Entry point
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Animation Pipeline Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    _mount_static()

    logger.info(f"Starting server at http://{args.host}:{args.port}")
    uvicorn.run(
        "server:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )
