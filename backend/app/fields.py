"""Stress and displacement on the surface of a part, for colouring and deforming it in the viewer.

The solver works on voxels: von Mises stress per element, displacement per node. A mesh vertex gets its
value by interpolating those grids at its position. Stress is only defined inside solid elements, so void
cells take the value of the nearest solid one first, which keeps a vertex on the surface from blending with
zeros outside.
"""
from __future__ import annotations

import numpy as np
import trimesh
from scipy import ndimage

from .voxel_fea import FEAResult

NAMES = ("von_mises", "displacement", "deform")


def element_field_at(points: np.ndarray, field: np.ndarray, solid: np.ndarray, origin: np.ndarray, h: float) -> np.ndarray:
    """Trilinear interpolation of a per-element field (nx, ny, nz) at `points`, void filled from solid."""
    nearest = ndimage.distance_transform_edt(~solid, return_distances=False, return_indices=True)
    filled = field[tuple(nearest)]
    coords = ((points - origin) / h - 0.5).T  # element (i, j, k) has its centre at (i + 0.5, ...) h
    return ndimage.map_coordinates(filled, coords, order=1, mode="nearest")


def node_field_at(points: np.ndarray, field: np.ndarray, origin: np.ndarray, h: float) -> np.ndarray:
    """Trilinear interpolation of a per-node vector field (nx+1, ny+1, nz+1, 3) at `points`."""
    coords = ((points - origin) / h).T
    return np.stack([ndimage.map_coordinates(field[..., k], coords, order=1, mode="nearest") for k in range(3)], axis=1)


def vertex_values(
    mesh: trimesh.Trimesh, fea: FEAResult, solid: np.ndarray, origin: np.ndarray, h: float, name: str
) -> np.ndarray:
    """Per-vertex von Mises stress (MPa, shape (n,)), displacement magnitude (mm, (n,)) or displacement vector (mm, (n, 3))."""
    if name == "von_mises":
        return element_field_at(mesh.vertices, fea.von_mises, solid, origin, h)
    if fea.displacement is None:
        raise ValueError("this result has no displacement field")
    u = node_field_at(mesh.vertices, fea.displacement, origin, h)
    if name == "displacement":
        return np.linalg.norm(u, axis=1)
    if name == "deform":
        return u
    raise ValueError(f"unknown field '{name}', use one of {NAMES}")


def per_corner(mesh: trimesh.Trimesh, values: np.ndarray) -> np.ndarray:
    """Re-order per-vertex values to one entry per triangle corner, in the order an STL file lists them
    (triangle by triangle, three corners each), which is how the viewer's STL loader numbers its vertices."""
    return values[mesh.faces].astype(np.float32)
