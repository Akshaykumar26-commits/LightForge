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


def test_missing_boundary_conditions_raise():
    mat = get_material("pla")
    model = _beam_model(L=10, w=4, hgt=4, h=2.0)
    nodes = (model.shape[0] + 1, model.shape[1] + 1, model.shape[2] + 1)
    empty = np.zeros(nodes, dtype=bool)
    with pytest.raises(ValueError):
        solve(model, mat, empty, empty, (0, 0, -1))
