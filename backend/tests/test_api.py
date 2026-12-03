from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient

from app import main
from app.geometry import analyse, load_mesh, repair_mesh
from app.materials import get_material


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "UPLOAD_DIR", tmp_path / "uploads")
    return TestClient(main.app)


@pytest.fixture()
def block_id(client, tmp_path) -> str:
    m = trimesh.creation.box(extents=(60, 30, 30))
    p = tmp_path / "block.stl"
    m.export(p)
    with open(p, "rb") as f:
        return client.post("/upload", files={"file": ("block.stl", f, "model/stl")}).json()["file_id"]


def _end_faces(client, file_id):
    faces = client.get(f"/analyze/{file_id}").json()["flat_faces"]
    by_x = {round(f["normal"][0]): f["index"] for f in faces if abs(f["normal"][0]) > 0.9}
    return by_x[-1], by_x[1]  # fixed at -X end, loaded at +X end


def _wait(client, job_id, timeout=180):
    import time

    t0 = time.time()
    while time.time() - t0 < timeout:
        body = client.get(f"/jobs/{job_id}").json()
        if body["status"] in ("done", "error"):
            return body
        time.sleep(0.5)
    raise AssertionError("job timed out")


def test_mesh_endpoint_returns_stl(client, block_id):
    r = client.get(f"/mesh/{block_id}")
    assert r.status_code == 200
    mesh = trimesh.load(trimesh.util.wrap_as_stream(r.content), file_type="stl")
    assert mesh.volume == pytest.approx(54000.0, rel=1e-6)


def test_optimize_job_end_to_end(client, block_id):
    fixed, load = _end_faces(client, block_id)
    r = client.post(
        "/optimize",
        json={
            "file_id": block_id,
            "material": "al6061",
            "fixed_facet": fixed,
            "load_facet": load,
            "force": [0, 0, -500],
            "method": "gyroid",
            "resolution": 24,
        },
    )
    assert r.status_code == 202
    job_id = r.json()["job_id"]
    body = _wait(client, job_id)
    assert body["status"] == "done", body["error"]
    assert body["report"]["passed"] is True
    assert body["report"]["mass_reduction_pct"] > 15
    dl = client.get(f"/download/{job_id}")
    assert dl.status_code == 200
    out = trimesh.load(trimesh.util.wrap_as_stream(dl.content), file_type="stl")
    assert out.is_watertight and out.volume < 54000.0


def test_optimize_job_passes_filter_radius_to_the_report(client, block_id):
    fixed, load = _end_faces(client, block_id)
    r = client.post(
        "/optimize",
        json={
            "file_id": block_id,
            "fixed_facet": fixed,
            "load_facet": load,
            "force": [0, 0, -500],
            "method": "simp",
            "resolution": 12,
            "simp_iterations": 10,
            "filter_radius_mm": 6.0,
        },
    )
    assert r.status_code == 202
    body = _wait(client, r.json()["job_id"])
    assert body["status"] == "done", body["error"]
    assert body["report"]["filter_radius_mm"] == pytest.approx(6.0)


def test_optimize_rejects_bad_requests(client, block_id):
    fixed, load = _end_faces(client, block_id)
    base = {"file_id": block_id, "fixed_facet": fixed, "load_facet": load, "force": [0, 0, -1]}
    assert client.post("/optimize", json={**base, "load_facet": fixed}).status_code == 400
    assert client.post("/optimize", json={**base, "force": [0, 0, 0]}).status_code == 400
    assert client.post("/optimize", json={**base, "material": "unobtainium"}).status_code == 400
    assert client.post("/optimize", json={**base, "resolution": 500}).status_code == 422
    assert client.post("/optimize", json={**base, "filter_radius_mm": 0}).status_code == 422
    assert client.post("/optimize", json={**base, "filter_radius_mm": -2.0}).status_code == 422
    assert client.post("/optimize", json={**base, "file_id": "deadbeef"}).status_code == 404


def test_job_errors_are_reported_not_raised(client, block_id):
    # facet index out of range passes request validation but fails inside the worker
    r = client.post(
        "/optimize",
        json={"file_id": block_id, "fixed_facet": 998, "load_facet": 999, "force": [0, 0, -1], "method": "gyroid"},
    )
    body = _wait(client, r.json()["job_id"])
    assert body["status"] == "error" and "out of range" in body["error"]
    assert client.get("/download/" + r.json()["job_id"]).status_code == 409
    assert client.get("/jobs/nope").status_code == 404


@pytest.fixture()
def beam_stl(tmp_path) -> Path:
    m = trimesh.creation.box(extents=(100, 10, 10))
    p = tmp_path / "beam.stl"
    m.export(p)
    return p


def test_analyse_box_volume_and_mass(beam_stl):
    mesh, repaired = repair_mesh(load_mesh(beam_stl))
    rep = analyse(mesh, get_material("pla"), repaired)
    assert rep.watertight and not rep.repaired
    assert rep.volume_mm3 == pytest.approx(10000.0, rel=1e-6)
    # 10 cm^3 of PLA at 1240 kg/m^3 is 12.4 g
    assert rep.mass_g == pytest.approx(12.4, rel=1e-6)
    assert len(rep.flat_faces) >= 6 - 1


def test_upload_then_analyze(client, beam_stl):
    with open(beam_stl, "rb") as f:
        r = client.post("/upload", files={"file": ("beam.stl", f, "model/stl")})
    assert r.status_code == 200
    fid = r.json()["file_id"]
    r = client.get(f"/analyze/{fid}", params={"material": "al6061"})
    assert r.status_code == 200
    body = r.json()
    assert body["watertight"] is True
    assert body["mass_g"] == pytest.approx(27.0, rel=1e-6)


def test_rejects_bad_extension_and_bad_id(client):
    r = client.post("/upload", files={"file": ("x.exe", b"abc", "application/octet-stream")})
    assert r.status_code == 400
    assert client.get("/analyze/..%2F..%2Fetc").status_code in (400, 404)
    assert client.get("/analyze/deadbeef").status_code == 404


def test_environment_settings_and_one_container_ui(tmp_path):
    """LIGHTFORGE_* variables are read at import, so check them in a fresh interpreter."""
    import os
    import subprocess
    import sys

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text('<div id="root"></div>')
    code = (
        "from fastapi.testclient import TestClient\n"
        "from app import main\n"
        "c = TestClient(main.app)\n"
        "assert c.get('/health').json() == {'status': 'ok'}\n"  # API routes win over the static mount
        "assert c.get('/samples').json()[0]['id']\n"
        "assert 'id=\"root\"' in c.get('/').text\n"
        "assert c.get('/jobs/nope').status_code == 404\n"
        "ok = c.get('/health', headers={'Origin': 'https://a.example'}).headers.get('access-control-allow-origin')\n"
        "bad = c.get('/health', headers={'Origin': 'https://evil.example'}).headers.get('access-control-allow-origin')\n"
        "assert ok == 'https://a.example' and bad is None\n"
        "assert main.MAX_BYTES == 5 * 1024 * 1024 and str(main.DATA_DIR) == r'" + str(tmp_path / "d") + "'\n"
    )
    env = {
        **os.environ,
        "LIGHTFORGE_STATIC_DIR": str(dist),
        "LIGHTFORGE_DATA_DIR": str(tmp_path / "d"),
        "LIGHTFORGE_CORS_ORIGINS": "https://a.example, https://b.example",
        "LIGHTFORGE_MAX_UPLOAD_MB": "5",
    }
    backend = Path(__file__).resolve().parent.parent
    out = subprocess.run([sys.executable, "-c", code], cwd=backend, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
