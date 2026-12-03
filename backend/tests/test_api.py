from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient

from app import main
from app.geometry import analyse, load_mesh, repair_mesh
from app.materials import get_material


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "UPLOAD_DIR", tmp_path / "uploads")
    return TestClient(main.app)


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
