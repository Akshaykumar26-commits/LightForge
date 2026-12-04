import numpy as np
import pytest
import trimesh

from app.fields import element_field_at, per_corner, vertex_values
from app.materials import get_material
from app.voxel_fea import VoxelModel, solve


def cantilever():
    """A 40 x 10 x 10 mm aluminium bar held at x = 0 with 100 N pulling its free end down."""
    mesh = trimesh.creation.box(extents=(40, 10, 10))
    mesh.apply_translation(-mesh.bounds[0])
    model = VoxelModel(solid=np.ones((40, 10, 10), bool), origin=np.zeros(3), h=1.0)
    fixed = np.zeros((41, 11, 11), bool)
    fixed[0] = True
    load = np.zeros((41, 11, 11), bool)
    load[40] = True
    mat = get_material("al6061")
    return mesh, model, solve(model, mat, fixed, load, (0, 0, -100.0)), mat


def test_stress_is_highest_at_the_root_and_displacement_at_the_tip():
    mesh, model, fea, mat = cantilever()
    vm = vertex_values(mesh, fea, model.solid, model.origin, model.h, "von_mises")
    x = mesh.vertices[:, 0]
    assert vm.shape == (len(mesh.vertices),) and np.all(np.isfinite(vm))
    assert vm[x < 2].mean() > 3 * vm[x > 38].mean()  # bending moment grows towards the support
    disp = vertex_values(mesh, fea, model.solid, model.origin, model.h, "displacement")
    assert disp[x > 39].mean() > 20 * disp[x < 1].mean()
    expected = 100 * 40**3 / (3 * (mat.youngs_modulus / 1e6) * (10 * 10**3 / 12))  # beam theory
    assert disp[x > 39].mean() == pytest.approx(expected, rel=0.15)
    deform = vertex_values(mesh, fea, model.solid, model.origin, model.h, "deform")
    assert deform.shape == (len(mesh.vertices), 3)
    assert deform[x > 39, 2].mean() < 0  # pulled down
    assert np.linalg.norm(deform, axis=1) == pytest.approx(disp)


def test_void_cells_do_not_pull_the_surface_values_towards_zero():
    solid = np.zeros((6, 4, 4), bool)
    solid[:3] = True  # left half solid
    field = np.where(solid, 5.0, 0.0)
    just_outside = np.array([[3.2, 2.0, 2.0], [3.5, 1.0, 3.0]])
    assert element_field_at(just_outside, field, solid, np.zeros(3), 1.0) == pytest.approx([5.0, 5.0])


def test_per_corner_follows_stl_triangle_order():
    mesh = trimesh.creation.box(extents=(2, 2, 2))
    per_vertex = np.arange(len(mesh.vertices), dtype=float)
    corners = per_corner(mesh, per_vertex)
    assert corners.dtype == np.float32 and corners.shape == (len(mesh.faces), 3)
    assert corners.reshape(-1)[:3].tolist() == per_vertex[mesh.faces[0]].tolist()
    vec = per_corner(mesh, np.zeros((len(mesh.vertices), 3)))
    assert vec.shape == (len(mesh.faces), 3, 3)
