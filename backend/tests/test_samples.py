import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient

from app import main
from app.geometry import analyse, repair_mesh
from app.materials import get_material
from app.optimizer import OptimizeParams, optimize
from app.samples import SAMPLES, build_sample

IDS = list(SAMPLES)


def _closest_facet(mesh: trimesh.Trimesh, normal, exclude=None) -> tuple[int, float]:
    n = np.asarray(normal, float)
    n /= np.linalg.norm(n)
    best, score = -1, -2.0
    for i in range(len(mesh.facets)):
        if i == exclude:
            continue
        d = float(mesh.facets_normal[i] @ n)
        # ignore facets that are tiny slivers: only large flat regions are offered in the UI
        if mesh.facets_area[i] < 0.01 * mesh.area:
            continue
        if d > score:
            best, score = i, d
    return best, score


def test_six_samples_exist():
    assert len(SAMPLES) == 6
    assert {"block", "triangle", "diamond"} <= set(SAMPLES)


@pytest.mark.parametrize("sid", IDS)
def test_sample_is_a_clean_solid(sid):
    mesh = build_sample(sid)
    assert mesh.is_watertight and mesh.is_winding_consistent
    assert mesh.volume > 0
    assert np.allclose(mesh.bounds[0], 0, atol=1e-9)  # moved to the origin


def test_prism_volumes_match_geometry():
    assert build_sample("triangle").volume == pytest.approx(0.5 * 60 * 40 * 30, rel=1e-9)
    assert build_sample("diamond").volume == pytest.approx(0.5 * 60 * 40 * 30, rel=1e-9)
    assert build_sample("block").volume == pytest.approx(60 * 30 * 30, rel=1e-9)
    # 48-sided polygon approximates the circle from inside
    assert build_sample("cylinder").volume == pytest.approx(np.pi * 10**2 * 80, rel=0.01)


@pytest.mark.parametrize("sid", IDS)
def test_suggested_faces_exist_and_are_distinct(sid):
    mesh, _ = repair_mesh(build_sample(sid))
    s = SAMPLES[sid]
    fixed, fscore = _closest_facet(mesh, s.fixed_normal)
    load, lscore = _closest_facet(mesh, s.load_normal, exclude=fixed)
    assert fixed != load
    assert fscore > 0.95 and lscore > 0.95, "no flat face close to the suggested normal"
    assert len(analyse(mesh, get_material("al6061")).flat_faces) >= 2


@pytest.mark.parametrize("sid", IDS)
def test_sample_runs_through_the_optimizer(sid):
    """Smoke test of the real pipeline on each shape with its suggested setup."""
    mesh, _ = repair_mesh(build_sample(sid))
    s = SAMPLES[sid]
    fixed, _ = _closest_facet(mesh, s.fixed_normal)
    load, _ = _closest_facet(mesh, s.load_normal, exclude=fixed)
    if s.direction == "into":
        force = tuple(-500.0 * c for c in mesh.facets_normal[load])
    else:
        axis = {"X": 0, "Y": 1, "Z": 2}[s.direction[1]]
        force = [0.0, 0.0, 0.0]
        force[axis] = -500.0 if s.direction[0] == "-" else 500.0
        force = tuple(force)
    params = OptimizeParams(method="simp", resolution=20, simp_iterations=8, target_mass_reduction=0.3)
    res = optimize(mesh, get_material("al6061"), fixed, load, force, params)
    rep = res.report()
    for v in (rep["optimized"]["mass_g"], rep["optimized"]["stiffness_n_per_mm"], rep["optimized"]["safety_factor"]):
        assert np.isfinite(v) and v > 0
    assert rep["optimized"]["mass_g"] <= rep["baseline"]["mass_g"] * 1.001
    assert res.mesh is not None and res.mesh.is_watertight


def test_samples_endpoints():
    client = TestClient(main.app)
    listing = client.get("/samples").json()
    assert [s["id"] for s in listing] == IDS
    for s in listing:
        assert len(s["fixed_normal"]) == 3 and s["direction"]
    r = client.get("/samples/diamond")
    assert r.status_code == 200
    mesh = trimesh.load(trimesh.util.wrap_as_stream(r.content), file_type="stl")
    assert mesh.volume == pytest.approx(36000.0, rel=1e-6)
    assert client.get("/samples/nope").status_code == 404
