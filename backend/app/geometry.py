"""Mesh loading, repair and analysis."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
import trimesh

from .materials import Material


@dataclass
class FlatFace:
    index: int
    area_mm2: float
    normal: list[float]
    center: list[float]


@dataclass
class MeshReport:
    watertight: bool
    repaired: bool
    n_vertices: int
    n_faces: int
    bbox_min: list[float]
    bbox_max: list[float]
    size: list[float]
    volume_mm3: float | None  # None when the mesh is not watertight
    mass_g: float | None
    flat_faces: list[FlatFace]

    def to_dict(self) -> dict:
        return asdict(self)


def load_mesh(path: str | Path) -> trimesh.Trimesh:
    """Load a file as a single Trimesh (units assumed millimetres)."""
    loaded = trimesh.load(str(path), force="mesh")
    if isinstance(loaded, trimesh.Scene):
        loaded = trimesh.util.concatenate(list(loaded.geometry.values()))
    if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
        raise ValueError("file does not contain a triangle mesh")
    return loaded


def repair_mesh(mesh: trimesh.Trimesh) -> tuple[trimesh.Trimesh, bool]:
    """Try to make the mesh watertight. Returns (mesh, was_repaired)."""
    if mesh.is_watertight:
        return mesh, False
    m = mesh.copy()
    m.merge_vertices()
    m.update_faces(m.unique_faces())
    m.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(m)
    trimesh.repair.fill_holes(m)
    return m, True


def find_flat_faces(mesh: trimesh.Trimesh, min_area_frac: float = 0.01, limit: int = 12) -> list[FlatFace]:
    """Large planar regions: likely mounting or load faces."""
    if len(mesh.facets) == 0:
        return []
    total = mesh.area
    out: list[FlatFace] = []
    for i, (facet, area) in enumerate(zip(mesh.facets, mesh.facets_area)):
        if area < min_area_frac * total:
            continue
        out.append(
            FlatFace(
                index=i,
                area_mm2=float(area),
                normal=[float(x) for x in mesh.facets_normal[i]],
                center=[float(x) for x in mesh.triangles_center[facet].mean(axis=0)],
            )
        )
    out.sort(key=lambda f: f.area_mm2, reverse=True)
    return out[:limit]


def analyse(mesh: trimesh.Trimesh, material: Material, repaired: bool = False) -> MeshReport:
    mm3_to_m3 = 1e-9
    volume = float(abs(mesh.volume)) if mesh.is_watertight else None
    mass_g = volume * mm3_to_m3 * material.density * 1000.0 if volume is not None else None
    lo, hi = mesh.bounds
    return MeshReport(
        watertight=bool(mesh.is_watertight),
        repaired=repaired,
        n_vertices=int(len(mesh.vertices)),
        n_faces=int(len(mesh.faces)),
        bbox_min=[float(x) for x in lo],
        bbox_max=[float(x) for x in hi],
        size=[float(x) for x in (hi - lo)],
        volume_mm3=volume,
        mass_g=mass_g,
        flat_faces=find_flat_faces(mesh),
    )


def face_region_mask(mesh: trimesh.Trimesh, facet_index: int, points: np.ndarray, tol: float) -> np.ndarray:
    """Boolean mask of points within `tol` of the plane of a flat facet (and within its extents)."""
    facet = mesh.facets[facet_index]
    normal = mesh.facets_normal[facet_index]
    tri_pts = mesh.triangles[facet].reshape(-1, 3)
    origin = tri_pts.mean(axis=0)
    dist = (points - origin) @ normal
    on_plane = np.abs(dist) <= tol
    lo, hi = tri_pts.min(axis=0) - tol, tri_pts.max(axis=0) + tol
    inside = np.all((points >= lo) & (points <= hi), axis=1)
    return on_plane & inside


# ------------------------------------------------------------------ face groups
@dataclass
class FaceGroup:
    """A connected patch of triangles with no sharp edge inside it: a flat face, a hole, a fillet."""

    id: int
    kind: str  # "planar" or "curved"
    area_mm2: float
    normal: list[float]  # area-weighted outward normal (meaningful for planar faces)
    center: list[float]  # area-weighted centroid
    n_triangles: int


def segment_faces(mesh: trimesh.Trimesh, angle_deg: float = 30.0) -> tuple[list[FaceGroup], np.ndarray]:
    """Split a mesh into faces: neighbouring triangles whose normals differ by less than `angle_deg` join.

    Like a CAD face, a plane, a cylinder wall or a smooth blend comes out as one face, split at sharp
    edges. Returns the groups (largest area first, `id` = position in the list) and, per triangle in
    `mesh.faces` order, the id of its group. Lower the angle to separate faces joined through a fillet;
    raise it if a curve comes out in pieces.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n = len(mesh.faces)
    adjacency = mesh.face_adjacency
    smooth = mesh.face_adjacency_angles < np.radians(angle_deg)
    edges = adjacency[smooth]
    graph = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(n, n))
    count, label = connected_components(graph, directed=False)

    area = np.asarray(mesh.area_faces, dtype=float)
    normals = np.asarray(mesh.face_normals, dtype=float)
    centers = np.asarray(mesh.triangles_center, dtype=float)
    group_area = np.bincount(label, weights=area, minlength=count)
    order = np.argsort(-group_area, kind="stable")
    new_id = np.empty(count, dtype=int)
    new_id[order] = np.arange(count)
    triangle_face = new_id[label]

    safe = np.maximum(group_area, 1e-18)
    mean_n = np.stack([np.bincount(label, weights=area * normals[:, k], minlength=count) for k in range(3)], axis=1)
    mean_n /= np.maximum(np.linalg.norm(mean_n, axis=1, keepdims=True), 1e-18)
    mean_c = np.stack([np.bincount(label, weights=area * centers[:, k], minlength=count) for k in range(3)], axis=1)
    mean_c /= safe[:, None]
    # planar when every triangle normal is within 2 degrees of the group's mean normal
    worst = np.full(count, 1.0)
    np.minimum.at(worst, label, np.einsum("ij,ij->i", normals, mean_n[label]))
    tris = np.bincount(label, minlength=count)

    groups = [
        FaceGroup(
            id=int(new_id[g]),
            kind="planar" if worst[g] > np.cos(np.radians(2.0)) else "curved",
            area_mm2=float(group_area[g]),
            normal=[float(x) for x in mean_n[g]],
            center=[float(x) for x in mean_c[g]],
            n_triangles=int(tris[g]),
        )
        for g in order
    ]
    return groups, triangle_face
