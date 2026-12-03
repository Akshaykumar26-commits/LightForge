"""LightForge API."""
from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .geometry import analyse, load_mesh, repair_mesh
from .materials import MATERIALS, get_material
from .optimizer import OptimizeParams, optimize
from .samples import SAMPLES, build_sample

# Deployment settings come from the environment; the defaults are right for local development.
#   LIGHTFORGE_DATA_DIR        where uploads and job outputs are stored
#   LIGHTFORGE_CORS_ORIGINS    comma-separated origins allowed to call the API from a browser
#   LIGHTFORGE_MAX_UPLOAD_MB   largest accepted upload
#   LIGHTFORGE_STATIC_DIR      a built frontend (frontend/dist) to serve at "/", for one-container deployments
DATA_DIR = Path(os.environ.get("LIGHTFORGE_DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
UPLOAD_DIR = DATA_DIR / "uploads"
ALLOWED = {".stl", ".obj", ".ply", ".3mf", ".off"}
MAX_MB = float(os.environ.get("LIGHTFORGE_MAX_UPLOAD_MB", "50"))
MAX_BYTES = int(MAX_MB * 1024 * 1024)
CORS_ORIGINS = [
    o.strip()
    for o in os.environ.get("LIGHTFORGE_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if o.strip()
]
STATIC_DIR = Path(os.environ["LIGHTFORGE_STATIC_DIR"]) if os.environ.get("LIGHTFORGE_STATIC_DIR") else None

app = FastAPI(title="LightForge", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/materials")
def materials() -> dict:
    return {k: vars(v) for k, v in MATERIALS.items()}


@app.get("/samples")
def list_samples() -> list[dict]:
    return [s.meta() for s in SAMPLES.values()]


@app.get("/samples/{sample_id}")
def get_sample(sample_id: str) -> Response:
    if sample_id not in SAMPLES:
        raise HTTPException(404, "unknown sample")
    return Response(build_sample(sample_id).export(file_type="stl"), media_type="model/stl")


def _upload_path(file_id: str) -> Path:
    # file_id is a server-generated hex string; reject anything else to avoid path tricks
    if not file_id.isalnum():
        raise HTTPException(400, "invalid file id")
    matches = list(UPLOAD_DIR.glob(f"{file_id}.*"))
    if not matches:
        raise HTTPException(404, "unknown file id")
    return matches[0]


@app.post("/upload")
async def upload(file: UploadFile = File(...)) -> dict:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(400, f"unsupported file type '{suffix}', use one of {sorted(ALLOWED)}")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"file too large ({MAX_MB:g} MB max)")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    file_id = uuid.uuid4().hex
    path = UPLOAD_DIR / f"{file_id}{suffix}"
    path.write_bytes(data)
    try:
        load_mesh(path)
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(400, f"could not read mesh: {exc}") from exc
    return {"file_id": file_id, "filename": file.filename}


@app.get("/analyze/{file_id}")
def analyze(file_id: str, material: str = "pla") -> dict:
    path = _upload_path(file_id)
    try:
        mat = get_material(material)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    mesh, repaired = repair_mesh(load_mesh(path))
    return analyse(mesh, mat, repaired).to_dict()


@app.get("/mesh/{file_id}")
def mesh_file(file_id: str) -> Response:
    """The repaired mesh as binary STL, so the viewer and the optimizer see the same geometry."""
    mesh, _ = repair_mesh(load_mesh(_upload_path(file_id)))
    return Response(mesh.export(file_type="stl"), media_type="model/stl")


# ------------------------------------------------------------------ optimize jobs
class OptimizeRequest(BaseModel):
    file_id: str
    material: str = "al6061"
    fixed_facet: int = Field(ge=0)
    load_facet: int = Field(ge=0)
    force: tuple[float, float, float]
    method: Literal["simp", "gyroid"] = "simp"
    resolution: int = Field(default=24, ge=12, le=48)
    target_mass_reduction: float = Field(default=0.4, ge=0.1, le=0.7)
    simp_iterations: int = Field(default=30, ge=10, le=80)
    # SIMP filter radius in mm (about the thinnest member); unset keeps the default of 1.6 voxels
    filter_radius_mm: float | None = Field(default=None, ge=0.1, le=200.0)
    min_safety_factor: float = Field(default=1.5, ge=1.0, le=10.0)


@dataclass
class Job:
    id: str
    status: str = "queued"  # queued | running | done | error
    message: str = "waiting"
    fraction: float = 0.0
    report: dict | None = None
    error: str | None = None
    output: Path | None = None


JOBS: dict[str, Job] = {}
# the solver is CPU heavy and already multi-threaded in numpy/scipy, so run one job at a time
EXECUTOR = ThreadPoolExecutor(max_workers=1)


def _run_job(job: Job, req: OptimizeRequest) -> None:
    try:
        job.status = "running"
        mesh, _ = repair_mesh(load_mesh(_upload_path(req.file_id)))
        params = OptimizeParams(
            method=req.method,
            resolution=req.resolution,
            target_mass_reduction=req.target_mass_reduction,
            simp_iterations=req.simp_iterations,
            filter_radius_mm=req.filter_radius_mm,
            min_safety_factor=req.min_safety_factor,
        )

        def progress(msg: str, frac: float) -> None:
            job.message, job.fraction = msg, frac

        result = optimize(
            mesh, get_material(req.material), req.fixed_facet, req.load_facet, req.force, params, progress
        )
        out_dir = DATA_DIR / "jobs"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{job.id}.stl"
        result.mesh.export(out)
        job.output, job.report = out, result.report()
        job.status, job.message, job.fraction = "done", "finished", 1.0
    except Exception as exc:  # surfaced to the client; the worker thread must not die silently
        job.status, job.error, job.message = "error", str(exc), "failed"


@app.post("/optimize", status_code=202)
def start_optimize(req: OptimizeRequest) -> dict:
    _upload_path(req.file_id)  # 404 early on unknown ids
    try:
        get_material(req.material)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if all(abs(c) < 1e-9 for c in req.force):
        raise HTTPException(400, "force must be non-zero")
    if req.fixed_facet == req.load_facet:
        raise HTTPException(400, "fixed and loaded faces must be different")
    job = Job(id=uuid.uuid4().hex)
    JOBS[job.id] = job
    EXECUTOR.submit(_run_job, job, req)
    return {"job_id": job.id}


def _job(job_id: str) -> Job:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job id")
    return job


@app.get("/jobs/{job_id}")
def job_status(job_id: str) -> dict:
    j = _job(job_id)
    return {
        "status": j.status,
        "message": j.message,
        "fraction": j.fraction,
        "report": j.report,
        "error": j.error,
    }


@app.get("/download/{job_id}")
def download(job_id: str) -> FileResponse:
    j = _job(job_id)
    if j.status != "done" or j.output is None:
        raise HTTPException(409, "job is not finished")
    return FileResponse(j.output, media_type="model/stl", filename="lightforge_optimized.stl")


# One-container deployments: serve the built frontend last, so it never shadows an API route.
if STATIC_DIR is not None and STATIC_DIR.is_dir():
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")
