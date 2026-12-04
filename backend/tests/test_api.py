from pathlib import Path

import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient

from app import main
from app.geometry import analyse, load_mesh, repair_mesh
from app.limits import RateLimiter
from app.materials import get_material


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "UPLOAD_DIR", tmp_path / "uploads")
    # every test starts with no limits, no jobs and no recent sweep; limit tests set their own
    monkeypatch.setattr(main, "UPLOAD_LIMITER", RateLimiter(0, 1))
    monkeypatch.setattr(main, "JOB_LIMITER", RateLimiter(0, 1))
    monkeypatch.setattr(main, "JOBS", {})
    monkeypatch.setattr(main, "_last_sweep", 0.0)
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
        if body["status"] in ("done", "error", "cancelled"):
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
        "h = c.get('/health')\n"  # API routes win over the static mount
        "assert h.json()['status'] == 'ok' and h.headers['x-service'] == 'lightforge'\n"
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


class _NoRun:
    """Stands in for the worker pool so queued jobs stay queued."""

    def submit(self, *args, **kwargs):
        return None


def _job_body(file_id, fixed, load, **extra):
    return {"file_id": file_id, "fixed_facet": fixed, "load_facet": load, "force": [0, 0, -100], "method": "gyroid", **extra}


def test_estimate_reports_voxel_count_and_the_finest_resolution_that_fits(client, block_id, monkeypatch):
    monkeypatch.setattr(main, "MAX_ELEMENTS", 5000)
    e = client.get(f"/estimate/{block_id}", params={"resolution": 24}).json()
    assert e["elements"] == pytest.approx(24 * 12 * 12, rel=0.02)  # 60 x 30 x 30 mm at 2.5 mm voxels
    assert e["fits"] is True and e["voxel_size_mm"] == pytest.approx(2.5)
    big = client.get(f"/estimate/{block_id}", params={"resolution": 40}).json()
    assert big["fits"] is False and big["max_resolution"] == 27
    assert client.get(f"/estimate/{block_id}", params={"resolution": 5}).status_code == 422
    assert client.get("/estimate/deadbeef").status_code == 404


def test_oversized_job_is_refused_with_advice(client, block_id, monkeypatch):
    monkeypatch.setattr(main, "MAX_ELEMENTS", 5000)
    monkeypatch.setattr(main, "EXECUTOR", _NoRun())
    fixed, load = _end_faces(client, block_id)
    r = client.post("/optimize", json=_job_body(block_id, fixed, load, resolution=40))
    assert r.status_code == 400 and "27" in r.json()["detail"]
    assert client.post("/optimize", json=_job_body(block_id, fixed, load, resolution=24)).status_code == 202


def test_upload_is_rate_limited_with_retry_after(client, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "UPLOAD_LIMITER", RateLimiter(2, 3600))
    p = tmp_path / "b.stl"
    trimesh.creation.box(extents=(10, 10, 10)).export(p)

    def up():
        with open(p, "rb") as f:
            return client.post("/upload", files={"file": ("b.stl", f, "model/stl")})

    assert [up().status_code, up().status_code] == [200, 200]
    r = up()
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


def test_job_limits_rate_and_queue_cap(client, block_id, monkeypatch):
    monkeypatch.setattr(main, "EXECUTOR", _NoRun())
    fixed, load = _end_faces(client, block_id)
    body = _job_body(block_id, fixed, load, resolution=12)

    monkeypatch.setattr(main, "MAX_PENDING", 2)
    assert client.post("/optimize", json=body).status_code == 202
    assert client.post("/optimize", json=body).status_code == 202
    busy = client.post("/optimize", json=body)
    assert busy.status_code == 503 and busy.headers["retry-after"]

    monkeypatch.setattr(main, "JOBS", {})
    monkeypatch.setattr(main, "JOB_LIMITER", RateLimiter(1, 3600))
    assert client.post("/optimize", json=body).status_code == 202
    assert client.post("/optimize", json=body).status_code == 429


def test_sweep_deletes_old_files_and_forgets_old_jobs(client, tmp_path, monkeypatch):
    import os
    import time

    uploads, jobs = tmp_path / "uploads", tmp_path / "jobs"
    uploads.mkdir(exist_ok=True)
    jobs.mkdir(exist_ok=True)
    old_up, new_up, old_out = uploads / "old.stl", uploads / "new.stl", jobs / "old.stl"
    for f in (old_up, new_up, old_out):
        f.write_text("x")
    long_ago = time.time() - 10 * 3600
    os.utime(old_up, (long_ago, long_ago))
    os.utime(old_out, (long_ago, long_ago))
    monkeypatch.setattr(main, "RETENTION_S", 3600.0)
    main.JOBS["old"] = main.Job(id="old", status="done", created=long_ago)
    main.JOBS["running"] = main.Job(id="running", status="running", created=long_ago)
    main.JOBS["fresh"] = main.Job(id="fresh", status="done")
    main._sweep()
    assert not old_up.exists() and not old_out.exists() and new_up.exists()
    assert set(main.JOBS) == {"running", "fresh"}  # a running job is never dropped


def test_download_of_a_deleted_result_says_it_expired(client, tmp_path):
    main.JOBS["gone"] = main.Job(id="gone", status="done", output=tmp_path / "missing.stl")
    r = client.get("/download/gone")
    assert r.status_code == 410 and "expired" in r.json()["detail"]


def _face_ids(client, file_id, angle=30):
    body = client.get(f"/faces/{file_id}", params={"angle": angle}).json()
    by_normal = {tuple(round(c) for c in f["normal"]): f["id"] for f in body["faces"] if f["kind"] == "planar"}
    return body, by_normal


def test_faces_endpoint_matches_the_mesh_triangle_order(client, block_id):
    body, by_normal = _face_ids(client, block_id)
    assert len(body["faces"]) == 6 and body["angle"] == 30
    mesh = trimesh.load(trimesh.util.wrap_as_stream(client.get(f"/mesh/{block_id}").content), file_type="stl")
    tri_face = body["triangle_face"]
    assert len(tri_face) == len(mesh.faces)
    # every triangle of /mesh must lie on the face the table says: its normal equals that face's normal
    for tri, face_id in enumerate(tri_face):
        face = body["faces"][face_id]
        assert mesh.face_normals[tri] @ face["normal"] > 0.99
    assert client.get(f"/faces/{block_id}", params={"angle": 0}).status_code == 422
    assert client.get("/faces/deadbeef").status_code == 404


def test_optimize_with_supports_and_loads_on_faces(client, block_id):
    _, by = _face_ids(client, block_id)
    body = {
        "file_id": block_id,
        "supports": [{"faces": [by[(-1, 0, 0)]]}, {"faces": [by[(0, 0, -1)]], "fixed": [False, False, True]}],
        "loads": [
            {"faces": [by[(1, 0, 0)]], "kind": "force", "vector": [0, 0, -200]},
            {"faces": [by[(0, 0, 1)]], "kind": "pressure", "pressure": 0.3},
        ],
        "method": "simp",
        "resolution": 16,
        "simp_iterations": 10,
    }
    r = client.post("/optimize", json=body)
    assert r.status_code == 202, r.text
    done = _wait(client, r.json()["job_id"])
    assert done["status"] == "done", done["error"]
    assert done["report"]["mass_reduction_pct"] > 15 and done["report"]["optimized"]["safety_factor"] > 0


def test_optimize_setup_validation(client, block_id):
    _, by = _face_ids(client, block_id)
    left, right = by[(-1, 0, 0)], by[(1, 0, 0)]
    sup = {"faces": [left]}
    ld = {"faces": [right], "kind": "force", "vector": [0, 0, -1]}
    base = {"file_id": block_id}
    both = {**base, "supports": [sup], "loads": [ld], "fixed_facet": 0, "load_facet": 1, "force": [0, 0, -1]}
    assert client.post("/optimize", json=both).status_code == 422  # two ways to give the setup
    assert client.post("/optimize", json=base).status_code == 422  # none at all
    assert client.post("/optimize", json={**base, "supports": [sup]}).status_code == 422  # no loads
    assert client.post("/optimize", json={**base, "fixed_facet": 0, "load_facet": 1}).status_code == 422  # no force
    assert client.post("/optimize", json={**base, "supports": [sup], "loads": [{**ld, "kind": "weight"}]}).status_code == 422
    assert client.post("/optimize", json={**base, "supports": [{"faces": []}], "loads": [ld]}).status_code == 422
    # understood but wrong: a zero load, a support that holds nothing, a face that does not exist
    assert client.post("/optimize", json={**base, "supports": [sup], "loads": [{**ld, "vector": [0, 0, 0]}]}).status_code == 400
    assert client.post("/optimize", json={**base, "supports": [{**sup, "fixed": [False] * 3}], "loads": [ld]}).status_code == 400
    missing = client.post("/optimize", json={**base, "supports": [{"faces": [99]}], "loads": [ld]})
    assert missing.status_code == 400 and "does not exist" in missing.json()["detail"]


def _simp_body(client, file_id, **extra):
    fixed, load = _end_faces(client, file_id)
    return {
        "file_id": file_id,
        "fixed_facet": fixed,
        "load_facet": load,
        "force": [0, 0, -500],
        "method": "simp",
        "resolution": 12,
        "simp_iterations": 10,
        **extra,
    }


def test_job_reports_history_and_a_preview_of_the_design(client, block_id):
    r = client.post("/optimize", json=_simp_body(client, block_id))
    job = r.json()["job_id"]
    body = _wait(client, job)
    assert body["status"] == "done", body["error"]
    history = body["history"]
    assert len(history) >= 10 and set(history[0]) == {"attempt", "iteration", "compliance", "volume_fraction", "solid_fraction", "change"}
    assert all(e["compliance"] > 0 and 0 < e["volume_fraction"] <= 1.0 for e in history)
    assert body["preview_version"] >= 1
    stl = client.get(f"/jobs/{job}/preview", params={"v": body["preview_version"]})
    assert stl.status_code == 200 and stl.headers["cache-control"] == "no-store"
    preview = trimesh.load(trimesh.util.wrap_as_stream(stl.content), file_type="stl")
    assert len(preview.faces) > 50


def test_preview_is_404_until_there_is_one(client, monkeypatch):
    main.JOBS["fresh"] = main.Job(id="fresh")
    assert client.get("/jobs/fresh/preview").status_code == 404
    assert client.get("/jobs/nope/preview").status_code == 404
    assert client.post("/jobs/nope/cancel").status_code == 404


def test_a_queued_job_can_be_cancelled_before_it_starts(client, block_id, monkeypatch):
    monkeypatch.setattr(main, "EXECUTOR", _NoRun())
    job = client.post("/optimize", json=_simp_body(client, block_id)).json()["job_id"]
    assert client.get(f"/jobs/{job}").json()["status"] == "queued"
    assert client.post(f"/jobs/{job}/cancel").json() == {"status": "cancelled"}
    assert client.get(f"/jobs/{job}").json()["status"] == "cancelled"
    # a cancelled job that a worker picks up later must not start
    main._run_job(main.JOBS[job], main.OptimizeRequest(**_simp_body(client, block_id)))
    assert main.JOBS[job].status == "cancelled" and main.JOBS[job].history == []


def test_a_running_job_stops_when_cancelled(client, block_id):
    import time

    job = client.post("/optimize", json=_simp_body(client, block_id, resolution=20, simp_iterations=80)).json()["job_id"]
    t0 = time.time()
    while time.time() - t0 < 60:  # wait until it is really iterating
        state = client.get(f"/jobs/{job}").json()
        if len(state["history"]) >= 2:
            break
        time.sleep(0.1)
    assert len(state["history"]) >= 2 and state["status"] == "running"
    assert client.post(f"/jobs/{job}/cancel").status_code == 200
    final = _wait(client, job, timeout=60)
    assert final["status"] == "cancelled" and final["report"] is None
    assert len(final["history"]) < 80  # it did not run to the end
    assert client.get(f"/download/{job}").status_code == 409


def test_result_fields_for_the_stress_and_displacement_views(client, block_id):
    job = client.post("/optimize", json=_simp_body(client, block_id)).json()["job_id"]
    done = _wait(client, job)
    assert done["status"] == "done", done["error"]

    def triangles(content):
        return len(trimesh.load(trimesh.util.wrap_as_stream(content), file_type="stl").faces)

    n_opt = triangles(client.get(f"/download/{job}").content)
    n_orig = triangles(client.get(f"/mesh/{block_id}").content)
    vm = client.get(f"/jobs/{job}/field", params={"target": "optimized", "name": "von_mises"})
    assert vm.status_code == 200 and len(vm.content) == 3 * n_opt * 4  # float32 per triangle corner
    values = np.frombuffer(vm.content, dtype="<f4")
    assert np.all(np.isfinite(values)) and values.max() > 0
    assert float(vm.headers["x-min"]) <= float(vm.headers["x-p99"]) <= float(vm.headers["x-max"])
    orig = client.get(f"/jobs/{job}/field", params={"target": "original", "name": "von_mises"})
    assert len(orig.content) == 3 * n_orig * 4
    deform = client.get(f"/jobs/{job}/field", params={"name": "deform"})
    assert len(deform.content) == 3 * 3 * n_opt * 4
    disp = client.get(f"/jobs/{job}/field", params={"name": "displacement"})
    reported = done["report"]["optimized"]["max_displacement_mm"]
    assert 0.3 * reported < float(disp.headers["x-max"]) < 1.05 * reported  # sampled on the surface, so a little below the nodal peak


def test_result_fields_need_a_finished_job_and_a_known_name(client):
    main.JOBS["busy"] = main.Job(id="busy", status="running")
    assert client.get("/jobs/busy/field").status_code == 409
    assert client.get("/jobs/nope/field").status_code == 404
    assert client.get("/jobs/busy/field", params={"name": "heat"}).status_code == 422
    assert client.get("/jobs/busy/field", params={"target": "both"}).status_code == 422


def test_estimate_forecasts_the_run_time(client, block_id, monkeypatch):
    from app import calibrate as cal

    monkeypatch.setattr(cal, "_factor", 1.5)
    e = client.get(f"/estimate/{block_id}", params={"resolution": 24, "iterations": 30}).json()
    assert e["seconds"] == pytest.approx(cal.forecast_seconds(e["elements"], 30)) and e["calibrated"] is True
    assert e["seconds_if_retried"] == pytest.approx(2 * e["seconds"])
    more = client.get(f"/estimate/{block_id}", params={"resolution": 24, "iterations": 60}).json()
    assert 1.4 * e["seconds"] < more["seconds"] < 2.0 * e["seconds"]
    gyroid = client.get(f"/estimate/{block_id}", params={"resolution": 24, "method": "gyroid"}).json()
    assert 0 < gyroid["seconds"] < e["seconds"] / 2 and gyroid["seconds_if_retried"] == gyroid["seconds"]
    assert client.get(f"/estimate/{block_id}", params={"iterations": 5}).status_code == 422
    assert client.get(f"/estimate/{block_id}", params={"method": "magic"}).status_code == 422
