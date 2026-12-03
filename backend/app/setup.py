"""Supports and loads on faces: from face groups to constrained dofs and nodal forces on the voxel grid.

A *face* is a group of triangles from `geometry.segment_faces` (a flat face, a hole, a fillet). A support
holds some or all directions of every node on its faces; a load is a force, a pressure or a moment
spread over the nodes of its faces. Everything is computed once on the full, undesigned model: the
optimizer then only keeps the parts of it that lie on each candidate design's surface.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import trimesh

from .voxel_fea import VoxelModel, boundary_nodes, node_coordinates, node_solid_counts

KINDS = ("force", "pressure", "moment")
# a surface node lies within this many voxels of the true surface (the staircase is at most ~0.87 h away)
SURFACE_TOLERANCE = 0.9


@dataclass
class Support:
    faces: list[int]
    fixed: tuple[bool, bool, bool] = (True, True, True)  # which of x, y, z the face holds


@dataclass
class Load:
    faces: list[int]
    kind: str = "force"  # "force" (N), "pressure" (MPa) or "moment" (N*mm)
    vector: tuple[float, float, float] = (0.0, 0.0, 0.0)  # force vector, or moment vector (direction = axis)
    pressure: float = 0.0  # MPa; positive pushes into the surface


@dataclass
class Setup:
    supports: list[Support]
    loads: list[Load]


@dataclass
class BoundaryConditions:
    fixed: np.ndarray  # (nx+1, ny+1, nz+1, 3) bool: held directions
    forces: np.ndarray  # (nx+1, ny+1, nz+1, 3) float: N on each node
    support_nodes: np.ndarray  # (nx+1, ny+1, nz+1) bool: nodes of any support
    load_nodes: list[np.ndarray]  # one bool node grid per load
    support_center: np.ndarray  # mean position of the support nodes, mm
    load_center: np.ndarray  # mean position of all loaded nodes, mm


def assign_surface_nodes(
    mesh: trimesh.Trimesh, face_of_triangle: np.ndarray, model: VoxelModel
) -> tuple[np.ndarray, np.ndarray]:
    """For every surface node of the voxel model: the id of the face it lies on (-1 if none) and the
    index of its nearest triangle (-1 if none)."""
    surface = boundary_nodes(model.solid)
    coords = node_coordinates(model)[surface]
    _, distance, triangle = trimesh.proximity.closest_point(mesh, coords)
    on_surface = distance <= SURFACE_TOLERANCE * model.h
    face = np.full(surface.shape, -1, dtype=int)
    tri = np.full(surface.shape, -1, dtype=int)
    face[surface] = np.where(on_surface, face_of_triangle[triangle], -1)
    tri[surface] = np.where(on_surface, triangle, -1)
    return face, tri


def _nodes_of(face_ids: list[int], grid_face: np.ndarray, label: str) -> np.ndarray:
    mask = np.isin(grid_face, np.asarray(face_ids, dtype=int)) & (grid_face >= 0)
    if not mask.any():
        raise ValueError(
            f"{label}: none of the selected faces reaches the voxel model. "
            "The faces are too small for this resolution: raise it or pick a larger face."
        )
    return mask


def build_boundary_conditions(
    mesh: trimesh.Trimesh, face_of_triangle: np.ndarray, model: VoxelModel, setup: Setup
) -> BoundaryConditions:
    if not setup.supports:
        raise ValueError("add at least one support")
    if not setup.loads:
        raise ValueError("add at least one load")
    n_faces = int(face_of_triangle.max()) + 1
    for label, items in (("support", setup.supports), ("load", setup.loads)):
        for k, item in enumerate(items, 1):
            if not item.faces:
                raise ValueError(f"{label} {k} has no faces")
            if min(item.faces) < 0 or max(item.faces) >= n_faces:
                raise ValueError(f"{label} {k} uses a face that does not exist")

    grid_face, grid_tri = assign_surface_nodes(mesh, face_of_triangle, model)
    coords = node_coordinates(model)
    touching = node_solid_counts(model.solid)  # elements around a node ~ the surface it represents: 4 flat, 2 edge, 1 corner
    shape = grid_face.shape
    fixed = np.zeros(shape + (3,), dtype=bool)
    forces = np.zeros(shape + (3,), dtype=float)
    support_nodes = np.zeros(shape, dtype=bool)

    for k, sup in enumerate(setup.supports, 1):
        nodes = _nodes_of(sup.faces, grid_face, f"support {k}")
        if not any(sup.fixed):
            raise ValueError(f"support {k} holds no direction")
        support_nodes |= nodes
        for axis in range(3):
            if sup.fixed[axis]:
                fixed[..., axis] |= nodes

    load_grids: list[np.ndarray] = []
    for k, load in enumerate(setup.loads, 1):
        if load.kind not in KINDS:
            raise ValueError(f"load {k}: unknown kind '{load.kind}', use one of {KINDS}")
        nodes = _nodes_of(load.faces, grid_face, f"load {k}")
        load_grids.append(nodes)
        pts = coords[nodes]
        weight = touching[nodes].astype(float)
        weight /= weight.sum()  # each node's share of the load: consistent with the surface it carries
        in_load = np.isin(face_of_triangle, load.faces)
        if load.kind == "force":
            vec = np.asarray(load.vector, dtype=float)
            if not np.any(vec):
                raise ValueError(f"load {k}: the force is zero")
            forces[nodes] += vec * weight[:, None]
        elif load.kind == "pressure":
            if load.pressure == 0:
                raise ValueError(f"load {k}: the pressure is zero")
            area = float(mesh.area_faces[in_load].sum())
            # each node carries an equal share of the area and pushes along the inward normal of its triangle
            inward = -mesh.face_normals[grid_tri[nodes]]
            forces[nodes] += load.pressure * area * weight[:, None] * inward
        else:  # moment about an axis through the centroid of the loaded nodes
            moment = np.asarray(load.vector, dtype=float)
            magnitude = float(np.linalg.norm(moment))
            if magnitude == 0:
                raise ValueError(f"load {k}: the moment is zero")
            axis = moment / magnitude
            # about the load-weighted centroid of the nodes the forces cancel exactly, so this is a pure couple
            origin = (pts * weight[:, None]).sum(axis=0)
            tangent = np.cross(axis, pts - origin)  # lever arm turned 90 degrees about the axis
            denominator = float((weight * (tangent**2).sum(axis=1)).sum())
            if denominator < 1e-12:
                raise ValueError(f"load {k}: a moment needs a face that extends away from its axis")
            forces[nodes] += (magnitude / denominator) * weight[:, None] * tangent

    all_load = np.zeros(shape, dtype=bool)
    for g in load_grids:
        all_load |= g
    return BoundaryConditions(
        fixed=fixed,
        forces=forces,
        support_nodes=support_nodes,
        load_nodes=load_grids,
        support_center=coords[support_nodes].mean(axis=0),
        load_center=coords[all_load].mean(axis=0),
    )
