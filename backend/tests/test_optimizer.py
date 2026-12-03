import numpy as np
import pytest
import trimesh

from app.materials import get_material
from app.optimizer import (
    Cancelled,
    Monitor,
    OptimizeParams,
    effective_filter_radius,
    estimate_size,
    gyroid,
    optimize,
)


def _facet_with_normal(mesh: trimesh.Trimesh, normal) -> int:
    for i, n in enumerate(mesh.facets_normal):
        if np.allclose(n, normal, atol=1e-6):
            return i
    raise AssertionError("facet not found")


@pytest.fixture(scope="module")
def block():
    m = trimesh.creation.box(extents=(60, 30, 30))
    m.apply_translation(-m.bounds[0])
    return m


def test_gyroid_is_periodic():
    g = gyroid((20, 20, 20), 1.0, np.zeros(3), cell_mm=10.0)
    assert g.shape == (20, 20, 20)
    assert np.allclose(g[:10], g[10:], atol=1e-9)  # period of 10 voxels along x


def _run(block, method, resolution, **kw):
    fixed = _facet_with_normal(block, [-1, 0, 0])
    load = _facet_with_normal(block, [1, 0, 0])
    params = OptimizeParams(method=method, resolution=resolution, target_mass_reduction=0.4, **kw)
    return optimize(block, get_material("al6061"), fixed, load, (0, 0, -500.0), params)


def test_effective_filter_radius_converts_mm_to_voxels():
    assert effective_filter_radius(OptimizeParams(), 1.5) == (1.6, None)  # default: voxels
    p = OptimizeParams(filter_radius_mm=3.0)
    assert effective_filter_radius(p, 1.5) == (pytest.approx(2.0), None)
    assert effective_filter_radius(p, 0.75) == (pytest.approx(4.0), None)  # finer voxel, same size in mm
    radius, note = effective_filter_radius(p, 5.0)  # under one voxel: clamped, and the user is told
    assert radius == 1.0 and "smaller than one voxel" in note


def test_filter_radius_mm_is_independent_of_resolution(block):
    for resolution in (12, 16):
        rep = _run(block, "simp", resolution, simp_iterations=6, bc_keep_voxels=1.0, filter_radius_mm=6.0).report()
        assert rep["filter_radius_mm"] == pytest.approx(6.0)
        assert not any("filter radius" in w for w in rep["warnings"])


def test_filter_radius_below_one_voxel_warns_and_reports_clamped_size(block):
    rep = _run(block, "simp", 12, simp_iterations=6, bc_keep_voxels=1.0, filter_radius_mm=1.0).report()
    assert rep["filter_radius_mm"] == pytest.approx(rep["voxel_size_mm"])  # 60 mm / 12 = 5 mm
    assert any("filter radius" in w for w in rep["warnings"])


def test_gyroid_has_no_filter_radius(block):
    assert _run(block, "gyroid", 24).report()["filter_radius_mm"] is None


def test_simp_beats_gyroid_on_stiffness_per_mass(block):
    # each method at a resolution where it is meaningful: gyroid needs more voxels for its skin and cells
    simp = _run(block, "simp", 16, simp_iterations=25, bc_keep_voxels=1.0).report()
    gyro = _run(block, "gyroid", 24).report()
    for rep in (simp, gyro):
        assert rep["mass_reduction_pct"] == pytest.approx(40.0, abs=10.0)
        assert rep["passed"] is True
    assert simp["specific_stiffness_gain_pct"] > gyro["specific_stiffness_gain_pct"] + 15.0
    assert simp["specific_strength_gain_pct"] > gyro["specific_strength_gain_pct"]


def test_optimize_cantilever_block_reduces_mass_and_is_checked(block):
    fixed = _facet_with_normal(block, [-1, 0, 0])
    load = _facet_with_normal(block, [1, 0, 0])
    params = OptimizeParams(method="gyroid", resolution=32, target_mass_reduction=0.4)
    res = optimize(block, get_material("al6061"), fixed, load, (0, 0, -500.0), params)
    rep = res.report()
    assert rep["mass_reduction_pct"] == pytest.approx(40.0, abs=10.0)
    assert rep["optimized"]["mass_g"] < rep["baseline"]["mass_g"]
    assert rep["passed"] is True
    assert rep["optimized"]["safety_factor"] >= params.min_safety_factor
    assert res.mesh is not None and res.mesh.is_watertight and res.mesh.volume > 0
    # lightening a stressed part must not make it stiffer in absolute terms
    assert rep["optimized"]["stiffness_n_per_mm"] <= rep["baseline"]["stiffness_n_per_mm"] * 1.02


def test_simp_on_slender_beam_keeps_load_path_connected_and_warns():
    # regression: at coarse resolution the 10 mm section is ~2 voxels, SIMP used to split the beam
    # in two, dropping the loaded end and failing verification on every retry
    beam = trimesh.creation.box(extents=(100, 10, 10))
    beam.apply_translation(-beam.bounds[0])
    fixed = _facet_with_normal(beam, [-1, 0, 0])
    load = _facet_with_normal(beam, [1, 0, 0])
    params = OptimizeParams(method="simp", resolution=24, simp_iterations=12, target_mass_reduction=0.4)
    res = optimize(beam, get_material("al6061"), fixed, load, (0, 0, -200.0), params)
    rep = res.report()
    assert res.best.fea.converged and res.best.fea.stiffness > 0
    assert np.isfinite(res.best.fea.stiffness) and res.best.fea.compliance > 0
    assert rep["optimized"]["mass_g"] <= rep["baseline"]["mass_g"]
    assert any("voxels across" in w for w in rep["warnings"])
    # the design must carry the load: fixed and loaded ends in one connected piece
    from scipy import ndimage

    _, n_parts = ndimage.label(res.best.solid)
    assert n_parts == 1
    # and be physically sensible: not wildly stronger-per-gram than the solid beam
    assert rep["specific_strength_gain_pct"] < 200


def test_stiffness_floor_rejects_degenerate_designs(block):
    # Uniform compression gives topology optimization little to exploit: a 40 % cut keeps only ~39 % of the
    # stiffness. (With loads spread unevenly over edge nodes it used to collapse to a hair-thin load path
    # of ~5 % that still "passed" on stress alone.) A design below the stiffness floor must be rejected.
    top = _facet_with_normal(block, [0, 0, 1])
    bottom = _facet_with_normal(block, [0, 0, -1])
    floor = 0.5
    params = OptimizeParams(
        method="simp", resolution=16, simp_iterations=10, target_mass_reduction=0.4, min_stiffness_ratio=floor
    )
    res = optimize(block, get_material("al6061"), bottom, top, (0, 0, -500.0), params)
    rep = res.report()
    assert rep["passed"] is False or rep["stiffness_retained_pct"] >= 100 * floor
    assert rep["stiffness_retained_pct"] >= 100 * floor or any("closest" in w for w in rep["warnings"])
    assert any("stiffness" in w for w in rep["warnings"])  # the rejected 40 % attempt is reported
    assert rep["mass_reduction_pct"] < 40.0  # and a gentler cut was used instead


def test_rejects_same_face_and_non_watertight(block):
    fixed = _facet_with_normal(block, [-1, 0, 0])
    with pytest.raises(ValueError):
        optimize(block, get_material("pla"), fixed, fixed, (0, 0, -1))
    open_mesh = block.copy()
    open_mesh.update_faces(np.arange(len(open_mesh.faces)) != 0)
    with pytest.raises(ValueError):
        optimize(open_mesh, get_material("pla"), 0, 1, (0, 0, -1))


def test_estimate_size_is_close_to_the_real_voxel_count(block):
    from app.voxel_fea import pitch_for_resolution, voxelize

    for resolution in (16, 24):
        est = estimate_size(block, resolution, max_elements=10_000)
        real = int(voxelize(block, pitch_for_resolution(block, resolution)).solid.sum())
        assert est["elements"] == pytest.approx(real, rel=0.05)
        assert est["fits"] == (est["elements"] <= 10_000)
    # the advertised finest resolution really fits
    best = estimate_size(block, 24, max_elements=3000)["max_resolution"]
    assert estimate_size(block, best, max_elements=3000)["elements"] <= 3000 * 1.05


def test_max_elements_refuses_oversized_models_before_solving(block):
    fixed = _facet_with_normal(block, [-1, 0, 0])
    load = _facet_with_normal(block, [1, 0, 0])
    params = OptimizeParams(method="gyroid", resolution=24, max_elements=500)
    with pytest.raises(ValueError, match="voxel elements"):
        optimize(block, get_material("al6061"), fixed, load, (0, 0, -500.0), params)


def test_monitor_sees_every_iteration_and_can_stop_the_run(block):
    fixed = _facet_with_normal(block, [-1, 0, 0])
    load = _facet_with_normal(block, [1, 0, 0])
    params = OptimizeParams(method="simp", resolution=12, simp_iterations=20, target_mass_reduction=0.4)
    seen: list[dict] = []
    previews: list = []
    monitor = Monitor(
        on_iteration=seen.append,
        wants_snapshot=lambda: True,
        on_snapshot=previews.append,
        is_cancelled=lambda: len(seen) >= 3,
    )
    with pytest.raises(Cancelled):
        optimize(block, get_material("al6061"), fixed, load, (0, 0, -500.0), params, monitor=monitor)
    assert [e["iteration"] for e in seen] == [1, 2, 3] and all(e["attempt"] == 1 for e in seen)
    assert all(e["compliance"] > 0 and 0 < e["volume_fraction"] <= 1.0 for e in seen)
    assert len(previews) == 3 and all(len(m.faces) > 20 for m in previews)  # the design so far, as a surface
    # the volume constraint holds at every iteration; what changes is how much of it reads as solid
    assert all(abs(e["volume_fraction"] - 0.6) < 0.01 for e in seen)
    assert all(0 < e["solid_fraction"] <= 1.0 for e in seen)
