import numpy as np
import pytest
import trimesh

from app.geometry import segment_faces
from app.materials import get_material
from app.optimizer import OptimizeParams, optimize_setup
from app.setup import Load, Setup, Support, build_boundary_conditions
from app.voxel_fea import VoxelModel, solve, voxelize


def bar(length=40.0, w=10.0, hgt=10.0) -> trimesh.Trimesh:
    m = trimesh.creation.box(extents=(length, w, hgt))
    m.apply_translation(-m.bounds[0])
    return m


def face_with_normal(groups, normal) -> int:
    n = np.asarray(normal, float)
    return max((g for g in groups if g.kind == "planar"), key=lambda g: float(np.dot(g.normal, n))).id


# ------------------------------------------------------------------ face segmentation
def test_box_has_six_flat_faces_and_triangles_map_to_them():
    box = trimesh.creation.box(extents=(60, 30, 30))
    groups, tri = segment_faces(box)
    assert len(groups) == 6 and all(g.kind == "planar" for g in groups)
    assert tri.shape == (len(box.faces),) and set(tri) == set(range(6))
    assert groups[0].area_mm2 >= groups[-1].area_mm2  # largest first
    assert sum(g.n_triangles for g in groups) == len(box.faces)
    assert sum(g.area_mm2 for g in groups) == pytest.approx(box.area)


def test_cylinder_is_a_wall_and_two_caps_until_the_angle_is_lowered():
    cyl = trimesh.creation.cylinder(radius=10, height=80, sections=48)
    groups, _ = segment_faces(cyl)
    assert sorted(g.kind for g in groups) == ["curved", "planar", "planar"]
    wall = groups[0]
    assert wall.kind == "curved" and wall.area_mm2 == pytest.approx(2 * np.pi * 10 * 80, rel=0.01)
    assert len(segment_faces(cyl, angle_deg=1.0)[0]) > 40  # each strip of the wall on its own


def test_a_hole_is_its_own_curved_face():
    plate = trimesh.creation.box(extents=(60, 40, 10))
    hole = trimesh.creation.cylinder(radius=6, height=30, sections=48)
    part = trimesh.boolean.difference([plate, hole], engine="manifold")
    groups, _ = segment_faces(part)
    curved = [g for g in groups if g.kind == "curved"]
    assert len(curved) == 1 and curved[0].area_mm2 == pytest.approx(2 * np.pi * 6 * 10, rel=0.02)


# ------------------------------------------------------------------ supports and loads on the grid
def setup_bar(h=1.0):
    mesh = bar()
    groups, tri = segment_faces(mesh)
    model = voxelize(mesh, h)
    return mesh, groups, tri, model


def test_support_nodes_cover_the_selected_face_only():
    mesh, groups, tri, model = setup_bar()
    left, right = face_with_normal(groups, [-1, 0, 0]), face_with_normal(groups, [1, 0, 0])
    bc = build_boundary_conditions(mesh, tri, model, Setup([Support([left])], [Load([right], "force", (0, 0, -100))]))
    assert int(bc.support_nodes.sum()) == 11 * 11  # the 10 x 10 mm end face at 1 mm voxels
    assert np.all(bc.fixed[bc.support_nodes])  # fixed in every direction
    assert not bc.fixed[~bc.support_nodes].any()
    assert bc.forces.sum(axis=(0, 1, 2)) == pytest.approx([0, 0, -100])
    assert bc.support_center[0] == pytest.approx(0, abs=1e-6) and bc.load_center[0] == pytest.approx(40, abs=1e-6)


def test_partial_support_holds_only_the_chosen_directions():
    mesh, groups, tri, model = setup_bar()
    left, right = face_with_normal(groups, [-1, 0, 0]), face_with_normal(groups, [1, 0, 0])
    setup = Setup([Support([left], (True, False, False)), Support([left], (False, True, True))], [Load([right], "force", (1, 0, 0))])
    both = build_boundary_conditions(mesh, tri, model, setup)
    assert both.fixed[..., 0].sum() == both.fixed[..., 1].sum() == both.fixed[..., 2].sum() == 121  # union = all three
    only_x = build_boundary_conditions(mesh, tri, model, Setup([Support([left], (True, False, False))], setup.loads))
    assert only_x.fixed[..., 0].sum() == 121 and only_x.fixed[..., 1:].sum() == 0


def test_pressure_load_equals_pressure_times_area_pushing_inward():
    mesh, groups, tri, model = setup_bar()
    left, right = face_with_normal(groups, [-1, 0, 0]), face_with_normal(groups, [1, 0, 0])
    bc = build_boundary_conditions(mesh, tri, model, Setup([Support([left])], [Load([right], "pressure", pressure=2.0)]))
    assert bc.forces.sum(axis=(0, 1, 2)) == pytest.approx([-2.0 * 100.0, 0, 0], abs=1e-6)  # 2 MPa on 100 mm^2


def test_moment_load_gives_the_requested_torque_and_no_net_force():
    mesh, groups, tri, model = setup_bar()
    left, right = face_with_normal(groups, [-1, 0, 0]), face_with_normal(groups, [1, 0, 0])
    bc = build_boundary_conditions(mesh, tri, model, Setup([Support([left])], [Load([right], "moment", vector=(1000.0, 0, 0))]))
    nodes = bc.load_nodes[0]
    from app.voxel_fea import node_coordinates

    pts = node_coordinates(model)[nodes]
    f = bc.forces[nodes]
    centre = np.array([40.0, 5.0, 5.0])
    torque = np.cross(pts - centre, f).sum(axis=0)
    assert torque == pytest.approx([1000.0, 0, 0], rel=1e-6, abs=1e-6)
    assert f.sum(axis=0) == pytest.approx([0, 0, 0], abs=1e-6)


def test_several_loads_add_up_and_bad_setups_are_explained():
    mesh, groups, tri, model = setup_bar()
    left, right = face_with_normal(groups, [-1, 0, 0]), face_with_normal(groups, [1, 0, 0])
    top = face_with_normal(groups, [0, 0, 1])
    two = build_boundary_conditions(
        mesh, tri, model, Setup([Support([left])], [Load([right], "force", (0, 0, -60)), Load([top], "force", (0, 0, -40))])
    )
    assert two.forces.sum(axis=(0, 1, 2)) == pytest.approx([0, 0, -100])
    assert len(two.load_nodes) == 2
    with pytest.raises(ValueError, match="at least one support"):
        build_boundary_conditions(mesh, tri, model, Setup([], [Load([right], "force", (1, 0, 0))]))
    with pytest.raises(ValueError, match="does not exist"):
        build_boundary_conditions(mesh, tri, model, Setup([Support([99])], [Load([right], "force", (1, 0, 0))]))
    with pytest.raises(ValueError, match="force is zero"):
        build_boundary_conditions(mesh, tri, model, Setup([Support([left])], [Load([right], "force", (0, 0, 0))]))
    with pytest.raises(ValueError, match="holds no direction"):
        build_boundary_conditions(mesh, tri, model, Setup([Support([left], (False, False, False))], [Load([right], "force", (1, 0, 0))]))


# ------------------------------------------------------------------ the solver with partial constraints
@pytest.mark.parametrize("tier", ["lu", "amg"])
def test_axial_bar_with_a_roller_end_matches_stress_over_modulus(monkeypatch, tier):
    """Left face blocked in x only, plus just enough pins to stop rigid motion: u = F L / (A E)."""
    from app import voxel_fea

    monkeypatch.setattr(voxel_fea, "DIRECT_SOLVE_MAX_ELEMENTS", 10**6 if tier == "lu" else 0)
    monkeypatch.setattr(voxel_fea, "AMG_MAX_ELEMENTS", 10**6)
    mat = get_material("al6061")
    model = VoxelModel(solid=np.ones((40, 10, 10), bool), origin=np.zeros(3), h=1.0)
    shape = (41, 11, 11)
    fixed = np.zeros(shape + (3,), dtype=bool)
    fixed[0, :, :, 0] = True  # the whole end face may not move along x
    fixed[0, 0, 0, 1:] = True  # one corner also held in y and z
    fixed[0, 10, 0, 2] = True  # another corner held in z: no rotation left
    forces = np.zeros(shape + (3,))
    edge = np.array([0.5] + [1.0] * 9 + [0.5])  # consistent nodal loads: half on edges, a quarter on corners
    share = np.outer(edge, edge)
    forces[40, :, :, 0] = 100.0 * share / share.sum()
    res = solve(model, mat, None, None, None, fixed_mask=fixed, nodal_forces=forces)
    expected = 100.0 * 40.0 / (100.0 * mat.youngs_modulus / 1e6)
    assert res.converged
    assert res.max_displacement == pytest.approx(expected, rel=0.05)
    assert res.stiffness == pytest.approx(100.0 / expected, rel=0.05)


def test_forces_on_held_or_absent_nodes_are_ignored_and_no_load_is_an_error():
    mat = get_material("al6061")
    model = VoxelModel(solid=np.ones((4, 4, 4), bool), origin=np.zeros(3), h=1.0)
    fixed = np.zeros((5, 5, 5, 3), dtype=bool)
    fixed[0] = True
    only_on_the_fixed_face = np.zeros((5, 5, 5, 3))
    only_on_the_fixed_face[0, :, :, 0] = 10.0
    with pytest.raises(ValueError, match="no loaded nodes"):
        solve(model, mat, None, None, None, fixed_mask=fixed, nodal_forces=only_on_the_fixed_face)


# ------------------------------------------------------------------ whole optimizations on several faces
def test_two_supports_and_two_loads_run_end_to_end():
    mesh, groups, tri, _ = setup_bar()
    left, bottom = face_with_normal(groups, [-1, 0, 0]), face_with_normal(groups, [0, 0, -1])
    right, top = face_with_normal(groups, [1, 0, 0]), face_with_normal(groups, [0, 0, 1])
    setup = Setup(
        [Support([left]), Support([bottom], (False, False, True))],
        [Load([right], "force", (0, 0, -150)), Load([top], "pressure", pressure=0.5)],
    )
    params = OptimizeParams(method="simp", resolution=20, simp_iterations=10, target_mass_reduction=0.3)
    rep = optimize_setup(mesh, get_material("al6061"), setup, tri, params).report()
    for v in (rep["optimized"]["mass_g"], rep["optimized"]["stiffness_n_per_mm"], rep["optimized"]["safety_factor"]):
        assert np.isfinite(v) and v > 0
    assert rep["mass_reduction_pct"] > 15


def test_a_torque_on_a_round_bar_end_runs_and_keeps_the_bar_connected():
    mesh = trimesh.creation.cylinder(radius=10, height=60, sections=48)
    mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]))  # axis along x
    mesh.apply_translation(-mesh.bounds[0])
    groups, tri = segment_faces(mesh)
    left, right = face_with_normal(groups, [-1, 0, 0]), face_with_normal(groups, [1, 0, 0])
    setup = Setup([Support([left])], [Load([right], "moment", vector=(2000.0, 0, 0))])
    params = OptimizeParams(method="simp", resolution=24, simp_iterations=10, target_mass_reduction=0.3)
    result = optimize_setup(mesh, get_material("al6061"), setup, tri, params)
    assert result.mesh is not None and result.mesh.is_watertight
    assert result.report()["optimized"]["stiffness_n_per_mm"] > 0
