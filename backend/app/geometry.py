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
