"""LightForge API."""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .geometry import analyse, load_mesh, repair_mesh
from .materials import MATERIALS, get_material

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
ALLOWED = {".stl", ".obj", ".ply", ".3mf", ".off"}
MAX_BYTES = 50 * 1024 * 1024

app = FastAPI(title="LightForge", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/materials")
def materials() -> dict:
    return {k: vars(v) for k, v in MATERIALS.items()}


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
        raise HTTPException(413, "file too large (50 MB max)")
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
def mesh_file(file_id: str) -> FileResponse:
    return FileResponse(_upload_path(file_id))
