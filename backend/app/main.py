"""LightForge API."""
from __future__ import annotations

import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, model_validator

from . import __version__
from .calibrate import calibrate, forecast_seconds, is_calibrated
from .fields import per_corner, vertex_values
from .geometry import analyse, load_mesh, repair_mesh, segment_faces
from .materials import MATERIALS, get_material
from .limits import RateLimiter, client_ip, remove_older_than
from .optimizer import Cancelled, Monitor, OptimizeParams, estimate_size, optimize, optimize_setup
from .setup import Load, Setup, Support
from .samples import SAMPLES, build_sample

# Deployment settings come from the environment; the defaults are right for local development.
#   LIGHTFORGE_DATA_DIR        where uploads and job outputs are stored
#   LIGHTFORGE_CORS_ORIGINS    comma-separated origins allowed to call the API from a browser
#   LIGHTFORGE_MAX_UPLOAD_MB   largest accepted upload
#   LIGHTFORGE_STATIC_DIR      a built frontend (frontend/dist) to serve at "/", for one-container deployments
#   LIGHTFORGE_MAX_ELEMENTS    largest voxel model a job may need (about 60000 solves in seconds per iteration)
#   LIGHTFORGE_MAX_PENDING     queued plus running jobs before new ones get 503
#   LIGHTFORGE_UPLOADS_PER_HOUR / LIGHTFORGE_JOBS_PER_HOUR   per-client limits, 0 turns a limit off
#   LIGHTFORGE_TRUSTED_PROXIES how many reverse proxies sit in front (reads X-Forwarded-For); 0 = none
#   LIGHTFORGE_RETENTION_HOURS uploads and results older than this are deleted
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
MAX_ELEMENTS = int(os.environ.get("LIGHTFORGE_MAX_ELEMENTS", "60000"))
MAX_PENDING = int(os.environ.get("LIGHTFORGE_MAX_PENDING", "6"))
TRUSTED_PROXIES = int(os.environ.get("LIGHTFORGE_TRUSTED_PROXIES", "0"))
RETENTION_S = float(os.environ.get("LIGHTFORGE_RETENTION_HOURS", "6")) * 3600
UPLOAD_LIMITER = RateLimiter(int(os.environ.get("LIGHTFORGE_UPLOADS_PER_HOUR", "60")), 3600)
JOB_LIMITER = RateLimiter(int(os.environ.get("LIGHTFORGE_JOBS_PER_HOUR", "20")), 3600)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # time a few solves in the background (about a second) so run-time forecasts fit this computer
    threading.Thread(target=calibrate, daemon=True, name="calibrate").start()
    yield


app = FastAPI(title="LightForge", version=__version__, lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)  # face tables of big meshes are large
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Min", "X-P99", "X-Max"],  # the colour range of /jobs/{id}/field
)


def _limit(limiter: RateLimiter, request: Request) -> None:
    ip = client_ip(
        request.client.host if request.client else None, request.headers.get("x-forwarded-for"), TRUSTED_PROXIES
    )
    wait = limiter.check(ip)
    if wait > 0:
        raise HTTPException(429, f"Too many requests; try again in {int(wait) + 1} s.", headers={"Retry-After": str(int(wait) + 1)})


_last_sweep = 0.0


def _sweep() -> None:
    """Delete uploads and results past the retention time, and forget finished jobs. At most every 5 minutes."""
    global _last_sweep
    now = time.time()
    if now - _last_sweep < 300:
        return
    _last_sweep = now
    remove_older_than([UPLOAD_DIR, DATA_DIR / "jobs"], RETENTION_S, now)
    for job_id, job in list(JOBS.items()):
        if job.status in ("done", "error") and now - job.created > RETENTION_S:
            JOBS.pop(job_id, None)


@app.get("/health")
def health() -> JSONResponse:
    # the header lets the desktop launcher tell a running LightForge from some other program on the port
    return JSONResponse({"status": "ok", "version": __version__}, headers={"X-Service": "lightforge"})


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
async def upload(request: Request, file: UploadFile = File(...)) -> dict:
    _limit(UPLOAD_LIMITER, request)
    _sweep()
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


@app.get("/estimate/{file_id}")
def estimate(
    file_id: str,
    resolution: int = 24,
    iterations: int = 30,
    method: Literal["simp", "gyroid"] = "simp",
) -> dict:
    """How many voxel elements a job at this resolution needs, whether the server will accept it, and how
    long it should take on this computer (`seconds`; `seconds_if_retried` when the first design is rejected
    and a gentler one is tried)."""
    if not 12 <= resolution <= 48:
        raise HTTPException(422, "resolution must be between 12 and 48")
    if not 10 <= iterations <= 80:
        raise HTTPException(422, "iterations must be between 10 and 80")
    mesh, _ = repair_mesh(load_mesh(_upload_path(file_id)))
    out = estimate_size(mesh, resolution, MAX_ELEMENTS)
    out["seconds"] = forecast_seconds(out["elements"], iterations, method)
    out["seconds_if_retried"] = out["seconds"] * 2 if method == "simp" else out["seconds"]
    out["calibrated"] = is_calibrated()
    return out


@app.get("/faces/{file_id}")
def faces(file_id: str, angle: float = 30.0) -> dict:
    """The part's faces (flat faces, holes, fillets) for picking supports and loads.

    `triangle_face` gives the face id of every triangle of `/mesh/{file_id}`, in the same order.
    A lower `angle` (degrees) splits faces joined through a fillet; a higher one merges curves.
    """
    if not 1.0 <= angle <= 80.0:
        raise HTTPException(422, "angle must be between 1 and 80 degrees")
    mesh, _ = repair_mesh(load_mesh(_upload_path(file_id)))
    groups, triangle_face = segment_faces(mesh, angle)
    return {"angle": angle, "faces": [asdict(g) for g in groups], "triangle_face": triangle_face.tolist()}


# ------------------------------------------------------------------ optimize jobs
class SupportIn(BaseModel):
    faces: list[int] = Field(min_length=1)  # face ids from /faces
    fixed: tuple[bool, bool, bool] = (True, True, True)  # which of x, y, z the supports hold


class LoadIn(BaseModel):
    faces: list[int] = Field(min_length=1)
    kind: Literal["force", "pressure", "moment"] = "force"
    vector: tuple[float, float, float] = (0.0, 0.0, 0.0)  # force in N, or moment in N*mm (direction = axis)
    pressure: float = 0.0  # MPa, positive pushes into the surface


class OptimizeRequest(BaseModel):
    file_id: str
    material: str = "al6061"
    # the setup: supports and loads on faces from /faces ...
    supports: list[SupportIn] | None = None
    loads: list[LoadIn] | None = None
    face_angle: float = Field(default=30.0, ge=1.0, le=80.0)  # the angle the face ids were made with
    # ... or the simple form: one flat fixed facet, one flat loaded facet, one force
    fixed_facet: int | None = Field(default=None, ge=0)
    load_facet: int | None = Field(default=None, ge=0)
    force: tuple[float, float, float] | None = None
    method: Literal["simp", "gyroid"] = "simp"
    resolution: int = Field(default=24, ge=12, le=48)
    target_mass_reduction: float = Field(default=0.4, ge=0.1, le=0.7)
    simp_iterations: int = Field(default=30, ge=10, le=80)
    # SIMP filter radius in mm (about the thinnest member); unset keeps the default of 1.6 voxels
    filter_radius_mm: float | None = Field(default=None, ge=0.1, le=200.0)
    min_safety_factor: float = Field(default=1.5, ge=1.0, le=10.0)

    @model_validator(mode="after")
    def _exactly_one_setup(self) -> "OptimizeRequest":
        simple = [self.fixed_facet, self.load_facet, self.force]
        uses_simple = any(v is not None for v in simple)
        uses_faces = self.supports is not None or self.loads is not None
        if uses_simple and uses_faces:
            raise ValueError("give either supports and loads, or fixed_facet, load_facet and force, not both")
        if uses_faces and not (self.supports and self.loads):
            raise ValueError("give at least one support and at least one load")
        if uses_simple and any(v is None for v in simple):
            raise ValueError("fixed_facet, load_facet and force must all be given")
        if not uses_simple and not uses_faces:
            raise ValueError("no supports and loads given")
        return self


@dataclass
class Job:
    id: str
    status: str = "queued"  # queued | running | done | error
    message: str = "waiting"
    fraction: float = 0.0
    report: dict | None = None
    error: str | None = None
    output: Path | None = None
    created: float = field(default_factory=time.time)
    history: list = field(default_factory=list)  # one entry per optimization iteration
    preview: bytes | None = None  # the design so far, as binary STL
    preview_version: int = 0
    cancel_requested: bool = False
    result: object | None = None  # the OptimizeResult, kept for the stress and displacement views


JOBS: dict[str, Job] = {}
# the solver is CPU heavy and already multi-threaded in numpy/scipy, so run one job at a time
EXECUTOR = ThreadPoolExecutor(max_workers=1)


def _run_job(job: Job, req: OptimizeRequest) -> None:
    if job.cancel_requested:  # stopped while it was still waiting in the queue
        job.status, job.message = "cancelled", "stopped"
        return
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
            max_elements=MAX_ELEMENTS,
        )

        def progress(msg: str, frac: float) -> None:
            job.message, job.fraction = msg, frac

        last_preview = [0.0]

        def wants_snapshot() -> bool:
            # the first one right away so the viewer has something, then about once a second
            return time.monotonic() - last_preview[0] >= 1.0

        def keep_snapshot(preview) -> None:
            job.preview = preview.export(file_type="stl")
            job.preview_version += 1
            last_preview[0] = time.monotonic()

        monitor = Monitor(
            on_iteration=job.history.append,
            wants_snapshot=wants_snapshot,
            on_snapshot=keep_snapshot,
            is_cancelled=lambda: job.cancel_requested,
        )

        if req.supports is not None:
            _, triangle_face = segment_faces(mesh, req.face_angle)
            setup = Setup(
                [Support(list(sp.faces), sp.fixed) for sp in req.supports],
                [Load(list(ld.faces), ld.kind, ld.vector, ld.pressure) for ld in req.loads],
            )
            result = optimize_setup(mesh, get_material(req.material), setup, triangle_face, params, progress, monitor)
        else:
            result = optimize(
                mesh, get_material(req.material), req.fixed_facet, req.load_facet, req.force, params, progress, monitor
            )
        out_dir = DATA_DIR / "jobs"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{job.id}.stl"
        result.mesh.export(out)
        job.output, job.report, job.result = out, result.report(), result
        job.status, job.message, job.fraction = "done", "finished", 1.0
    except Cancelled:
        job.status, job.message = "cancelled", "stopped"
    except Exception as exc:  # surfaced to the client; the worker thread must not die silently
        job.status, job.error, job.message = "error", str(exc), "failed"


@app.post("/optimize", status_code=202)
def start_optimize(req: OptimizeRequest, request: Request) -> dict:
    _limit(JOB_LIMITER, request)
    _sweep()
    path = _upload_path(req.file_id)  # 404 early on unknown ids
    try:
        get_material(req.material)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if req.supports is None:
        if all(abs(c) < 1e-9 for c in req.force):
            raise HTTPException(400, "force must be non-zero")
        if req.fixed_facet == req.load_facet:
            raise HTTPException(400, "fixed and loaded faces must be different")
    else:
        for k, sp in enumerate(req.supports, 1):
            if not any(sp.fixed):
                raise HTTPException(400, f"support {k} holds no direction")
        for k, ld in enumerate(req.loads, 1):
            amount = {"force": ld.vector, "moment": ld.vector, "pressure": (ld.pressure,)}[ld.kind]
            if all(abs(c) < 1e-12 for c in amount):
                raise HTTPException(400, f"load {k} is zero")
    if sum(j.status in ("queued", "running") for j in JOBS.values()) >= MAX_PENDING:
        raise HTTPException(503, "The server is busy with other jobs; try again in a few minutes.", headers={"Retry-After": "60"})
    # refuse jobs the solver could not finish in reasonable time, with advice, before they queue
    mesh = repair_mesh(load_mesh(path))[0]
    if req.supports is not None:
        n_faces = len(segment_faces(mesh, req.face_angle)[0])
        used = [f for item in (*req.supports, *req.loads) for f in item.faces]
        if max(used) >= n_faces:
            raise HTTPException(400, f"face {max(used)} does not exist: the part has {n_faces} faces at {req.face_angle:g} degrees")
    est = estimate_size(mesh, req.resolution, MAX_ELEMENTS)
    if est["elements"] > 1.05 * MAX_ELEMENTS:
        raise HTTPException(
            400,
            f"At resolution {req.resolution} this part needs about {est['elements']:,} voxel elements; "
            f"the limit is {MAX_ELEMENTS:,}. Use a resolution of {est['max_resolution']} or lower.",
        )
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
        "history": j.history[-300:],
        "preview_version": j.preview_version,
    }


@app.get("/jobs/{job_id}/preview")
def job_preview(job_id: str, v: int = 0) -> Response:
    """The design so far as STL (`v` only busts the browser cache: use `preview_version` from the status)."""
    j = _job(job_id)
    if j.preview is None:
        raise HTTPException(404, "no preview yet")
    return Response(j.preview, media_type="model/stl", headers={"Cache-Control": "no-store"})


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    """Ask a queued or running job to stop; it ends with status "cancelled" within an iteration."""
    j = _job(job_id)
    if j.status in ("queued", "running"):
        j.cancel_requested = True
        if j.status == "queued":
            j.status, j.message = "cancelled", "stopped"
    return {"status": j.status}


@app.get("/jobs/{job_id}/field")
def job_field(
    job_id: str,
    target: Literal["original", "optimized"] = "optimized",
    name: Literal["von_mises", "displacement", "deform"] = "von_mises",
) -> Response:
    """Stress (MPa), displacement magnitude (mm) or displacement vectors (mm) on the surface of a finished job.

    Little-endian float32, one value (or three for `deform`) per triangle corner in the order of the STL of
    `/mesh/{file_id}` (target=original) or `/download/{job_id}` (target=optimized). The colour range comes in
    the headers X-Min, X-P99 and X-Max: stress next to a support or load spikes, so colour to the 99th
    percentile.
    """
    j = _job(job_id)
    if j.status != "done" or j.result is None:
        raise HTTPException(409, "job is not finished")
    r = j.result
    if target == "original":
        mesh, fea, solid = r.source_mesh, r.baseline, r.base_solid
    else:
        mesh, fea, solid = r.mesh, r.best.fea, r.best.solid
    values = vertex_values(mesh, fea, solid, r.origin, r.h, name)
    scalar = np.linalg.norm(values, axis=1) if values.ndim == 2 else values
    headers = {
        "X-Min": f"{float(scalar.min()):.6g}",
        "X-P99": f"{float(np.percentile(scalar, 99)):.6g}",
        "X-Max": f"{float(scalar.max()):.6g}",
        "Cache-Control": "no-store",
    }
    return Response(per_corner(mesh, values).astype("<f4").tobytes(), media_type="application/octet-stream", headers=headers)


@app.get("/download/{job_id}")
def download(job_id: str) -> FileResponse:
    j = _job(job_id)
    if j.status != "done" or j.output is None:
        raise HTTPException(409, "job is not finished")
    if not j.output.exists():
        raise HTTPException(410, "this result has expired and was deleted; run the optimization again")
    return FileResponse(j.output, media_type="model/stl", filename="lightforge_optimized.stl")


# One-container deployments: serve the built frontend last, so it never shadows an API route.
if STATIC_DIR is not None and STATIC_DIR.is_dir():
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")
