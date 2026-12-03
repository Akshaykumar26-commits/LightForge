import numpy as np
import pytest
import trimesh

from app.materials import get_material
from app.voxel_fea import VoxelModel, boundary_nodes, solve, voxelize, hex8_stiffness


def _beam_model(L=100, w=10, hgt=10, h=1.0) -> VoxelModel:
    solid = np.ones((int(L / h), int(w / h), int(hgt / h)), dtype=bool)
    return VoxelModel(solid=solid, origin=np.zeros(3), h=h)


def test_element_stiffness_is_symmetric_with_rigid_body_modes():
    Ke = hex8_stiffness(1000.0, 0.3, 2.0)
    assert np.allclose(Ke, Ke.T)
    # six zero-energy rigid body modes
    eig = np.linalg.eigvalsh(Ke)
    assert (np.abs(eig) < 1e-6 * eig.max()).sum() == 6


def test_voxel_volume_matches_mesh():
    mesh = trimesh.creation.box(extents=(40, 20, 10))
    vm = voxelize(mesh, 2.0)
    assert vm.volume_mm3 == pytest.approx(mesh.volume, rel=0.03)


def test_boundary_nodes_of_single_element():
    solid = np.ones((1, 1, 1), dtype=bool)
    assert boundary_nodes(solid).all()
    big = np.ones((3, 3, 3), dtype=bool)
    b = boundary_nodes(big)
    assert not b[1, 1, 1] and not b[2, 2, 2]  # interior nodes
    assert b[0, 0, 0] and b[1, 1, 0]


def test_cantilever_tip_deflection_matches_beam_theory():
    mat = get_material("al6061")
    model = _beam_model()
    nodes = (model.shape[0] + 1, model.shape[1] + 1, model.shape[2] + 1)
    fixed = np.zeros(nodes, dtype=bool)
    fixed[0, :, :] = True
    load = np.zeros(nodes, dtype=bool)
    load[-1, :, :] = True
    F = 100.0
    res = solve(model, mat, fixed, load, (0.0, 0.0, -F))
    E = mat.youngs_modulus / 1e6
    inertia = 10 * 10**3 / 12
    expected = F * 100**3 / (3 * E * inertia)
    assert res.converged
    # trilinear hex8 is a little stiff in bending; accept 10 %
    assert res.max_displacement == pytest.approx(expected, rel=0.10)
    # bending stress at the root: M c / I = F L (h/2) / I
    sigma = F * 100 * 5 / inertia
    assert res.max_von_mises >= 0.8 * sigma


@pytest.mark.parametrize("tier", ["amg", "matrix_free"])
def test_iterative_solvers_agree_with_direct(monkeypatch, tier):
    from app import voxel_fea

    mat = get_material("steel")
    model = _beam_model(L=40, w=8, hgt=8, h=1.0)
    nodes = (model.shape[0] + 1, model.shape[1] + 1, model.shape[2] + 1)
    fixed = np.zeros(nodes, dtype=bool)
    fixed[0, :, :] = True
    load = np.zeros(nodes, dtype=bool)
    load[-1, :, :] = True
    monkeypatch.setattr(voxel_fea, "DIRECT_SOLVE_MAX_ELEMENTS", 10**6)
    direct = solve(model, mat, fixed, load, (0.0, 0.0, -50.0))
    monkeypatch.setattr(voxel_fea, "DIRECT_SOLVE_MAX_ELEMENTS", 0)
    monkeypatch.setattr(voxel_fea, "AMG_MAX_ELEMENTS", 10**6 if tier == "amg" else 0)
    it = solve(model, mat, fixed, load, (0.0, 0.0, -50.0))
    assert it.converged
    assert it.max_displacement == pytest.approx(direct.max_displacement, rel=1e-4)


def _beam_bcs(model: VoxelModel, fixed_planes=(0,)):
    nodes = (model.shape[0] + 1, model.shape[1] + 1, model.shape[2] + 1)
    fixed = np.zeros(nodes, dtype=bool)
    for i in fixed_planes:
        fixed[i, :, :] = True
    load = np.zeros(nodes, dtype=bool)
    load[-1, :, :] = True
    return fixed, load


def test_assembled_pattern_matches_direct_assembly():
    """The cached sorted-pattern assembly must give exactly the matrix a plain COO build gives."""
    import scipy.sparse as sp

    from app.voxel_fea import _OFFSETS, _assemble, _build_structure, _node_ids

    rng = np.random.default_rng(1)
    solid = rng.random((6, 5, 4)) > 0.25
    solid[:, :, 0] = True  # make sure the fixed plane touches material
    model = VoxelModel(solid=solid, origin=np.zeros(3), h=1.5)
    fixed, load = _beam_bcs(model)
    load[:] = False
    load[-1, :, :] = True
    load |= boundary_nodes(solid) & (np.indices(load.shape)[2] == load.shape[2] - 1)  # something loaded
    st = _build_structure(model, np.repeat(fixed[..., None], 3, axis=-1), assembled=True)
    Ke = hex8_stiffness(70e3, 0.33, model.h)
    scale = 0.1 + rng.random(len(st.el))
    A = _assemble(st, Ke, scale)

    ids = _node_ids(solid.shape)
    corner = ids[
        st.el[:, 0, None] + _OFFSETS[None, :, 0],
        st.el[:, 1, None] + _OFFSETS[None, :, 1],
        st.el[:, 2, None] + _OFFSETS[None, :, 2],
    ]
    edof = (3 * corner[:, :, None] + np.arange(3)).reshape(len(st.el), 24)
    ref = sp.coo_matrix(
        ((scale[:, None] * Ke.ravel()[None, :]).ravel(), (np.repeat(edof, 24, axis=1).ravel(), np.tile(edof, (1, 24)).ravel())),
        shape=(st.ndof, st.ndof),
    ).tocsr()[st.free][:, st.free]
    assert A.shape == ref.shape
    assert abs(A - ref).max() < 1e-9 * abs(ref).max()


def test_solve_cache_matches_cold_solves(monkeypatch):
    """Reusing numbering, pattern, AMG hierarchy and a warm start must not change the answer."""
    from app import voxel_fea
    from app.voxel_fea import SolveCache

    monkeypatch.setattr(voxel_fea, "DIRECT_SOLVE_MAX_ELEMENTS", 0)
    monkeypatch.setattr(voxel_fea, "AMG_MAX_ELEMENTS", 10**6)
    mat = get_material("al6061")
    model = _beam_model(L=24, w=6, hgt=6, h=1.0)
    fixed, load = _beam_bcs(model)
    rng = np.random.default_rng(0)
    base = 0.05 + rng.random(model.shape)
    cache = SolveCache()
    ages = []
    # more solves than AMG_REUSE_SOLVES, so the hierarchy is both reused and rebuilt
    for k in range(voxel_fea.AMG_REUSE_SOLVES + 2):
        scale = base * (1.0 + 0.05 * k * rng.random(model.shape))
        warm = solve(model, mat, fixed, load, (0.0, 0.0, -80.0), rel_tol=1e-9, modulus_scale=scale, cache=cache)
        ages.append(cache.ml_age)
        cold = solve(model, mat, fixed, load, (0.0, 0.0, -80.0), rel_tol=1e-9, modulus_scale=scale)
        assert warm.converged and cold.converged
        assert warm.compliance == pytest.approx(cold.compliance, rel=1e-6)
        assert warm.max_displacement == pytest.approx(cold.max_displacement, rel=1e-6)
        assert warm.max_von_mises == pytest.approx(cold.max_von_mises, rel=1e-5)
    assert max(ages) >= 1, "the AMG hierarchy was never reused"

    # changing the supports on the same cache must rebuild everything, not reuse stale numbering
    fixed2, load2 = _beam_bcs(model, fixed_planes=(0, 1))
    warm = solve(model, mat, fixed2, load2, (0.0, 0.0, -80.0), rel_tol=1e-9, modulus_scale=base, cache=cache)
    cold = solve(model, mat, fixed2, load2, (0.0, 0.0, -80.0), rel_tol=1e-9, modulus_scale=base)
    assert warm.compliance == pytest.approx(cold.compliance, rel=1e-6)


def test_missing_boundary_conditions_raise():
    mat = get_material("pla")
    model = _beam_model(L=10, w=4, hgt=4, h=2.0)
    nodes = (model.shape[0] + 1, model.shape[1] + 1, model.shape[2] + 1)
    empty = np.zeros(nodes, dtype=bool)
    with pytest.raises(ValueError):
        solve(model, mat, empty, empty, (0, 0, -1))
