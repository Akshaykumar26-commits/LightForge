"""Stress-graded gyroid lightweighting with an FEA verification pass."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import trimesh
from scipy import ndimage
from skimage import measure

from .geometry import face_region_mask
from .materials import Material
from .voxel_fea import (
    FEAResult,
    VoxelModel,
    boundary_nodes,
    node_coordinates,
    pitch_for_resolution,
    solve,
    voxelize,
)


@dataclass
class OptimizeParams:
    resolution: int = 64  # voxels along the longest axis
    target_mass_reduction: float = 0.4  # fraction of baseline mass to remove
    shell_voxels: float = 2.0  # solid skin thickness
    bc_keep_voxels: float = 3.0  # solid slab kept around fixed / loaded faces
    cell_fraction: float = 0.25  # gyroid cell size as a fraction of the longest side
    min_safety_factor: float = 1.5  # yield / p99 von Mises


@dataclass
class Attempt:
    target_mass_reduction: float
    solid: np.ndarray
    fea: FEAResult
    mass_g: float
    safety_factor: float
    passed: bool


@dataclass
class OptimizeResult:
    baseline: FEAResult
    baseline_mass_g: float
    baseline_safety_factor: float
    best: Attempt
    attempts: list[Attempt] = field(default_factory=list)
    mesh: trimesh.Trimesh | None = None
    h: float = 0.0
    warnings: list[str] = field(default_factory=list)

    def report(self) -> dict:
        b, o = self.baseline, self.best.fea
        spec_base = b.stiffness / self.baseline_mass_g
        spec_opt = o.stiffness / self.best.mass_g
        return {
            "voxel_size_mm": self.h,
            "baseline": {
                "mass_g": self.baseline_mass_g,
                "max_von_mises_mpa": b.max_von_mises,
                "p99_von_mises_mpa": _p99(b),
                "max_displacement_mm": b.max_displacement,
                "stiffness_n_per_mm": b.stiffness,
                "safety_factor": self.baseline_safety_factor,
            },
            "optimized": {
                "mass_g": self.best.mass_g,
                "max_von_mises_mpa": o.max_von_mises,
                "p99_von_mises_mpa": _p99(o),
                "max_displacement_mm": o.max_displacement,
                "stiffness_n_per_mm": o.stiffness,
                "safety_factor": self.best.safety_factor,
            },
            "mass_reduction_pct": 100.0 * (1 - self.best.mass_g / self.baseline_mass_g),
            "specific_stiffness_gain_pct": 100.0 * (spec_opt / spec_base - 1),
            "passed": self.best.passed,
            "attempts": [
                {
                    "target_mass_reduction": a.target_mass_reduction,
                    "mass_g": a.mass_g,
                    "safety_factor": a.safety_factor,
                    "passed": a.passed,
                }
                for a in self.attempts
            ],
            "warnings": self.warnings,
        }


def _p99(res: FEAResult) -> float:
    vals = res.von_mises[res.von_mises > 0]
    return float(np.percentile(vals, 99)) if len(vals) else 0.0


def _mass_g(volume_mm3: float, material: Material) -> float:
    return volume_mm3 * material.density * 1e-6


def gyroid(shape: tuple[int, int, int], h: float, origin: np.ndarray, cell_mm: float) -> np.ndarray:
    k = 2 * np.pi / cell_mm
    x = (origin[0] + (np.arange(shape[0]) + 0.5) * h)[:, None, None] * k
    y = (origin[1] + (np.arange(shape[1]) + 0.5) * h)[None, :, None] * k
    z = (origin[2] + (np.arange(shape[2]) + 0.5) * h)[None, None, :] * k
    return np.sin(x) * np.cos(y) + np.sin(y) * np.cos(z) + np.sin(z) * np.cos(x)


def _largest_component(mask: np.ndarray) -> np.ndarray:
    labels, n = ndimage.label(mask)
    if n <= 1:
        return mask
    sizes = ndimage.sum(mask, labels, index=np.arange(1, n + 1))
    return labels == (1 + int(np.argmax(sizes)))


def build_lightweight(
    model: VoxelModel,
    stress: np.ndarray,
    keep: np.ndarray,
    target_reduction: float,
    params: OptimizeParams,
    cell_mm: float,
) -> np.ndarray:
    """Solid skin + BC slabs + stress-graded gyroid sheet, bisected to the target volume."""
    solid = model.solid
    dist = ndimage.distance_transform_edt(solid)  # in voxels
    skin = solid & (dist <= params.shell_voxels)
    always = skin | (keep & solid)

    smooth = ndimage.gaussian_filter(stress, sigma=1.5)
    ref = np.percentile(smooth[solid], 95) if solid.any() else 1.0
    s = np.clip(smooth / max(ref, 1e-12), 0.0, 1.0)
    g = np.abs(gyroid(solid.shape, model.h, model.origin, cell_mm))
    graded = 0.35 + 0.65 * s

    target_volume = (1.0 - target_reduction) * solid.sum()

    def build(a: float) -> np.ndarray:
        return solid & (always | (g < a * graded))

    lo, hi = 0.0, 1.6
    for _ in range(24):
        mid = 0.5 * (lo + hi)
        if build(mid).sum() < target_volume:
            lo = mid
        else:
            hi = mid
    out = build(0.5 * (lo + hi))
    return _largest_component(out)


def solid_to_mesh(solid: np.ndarray, h: float, origin: np.ndarray) -> trimesh.Trimesh:
    field_ = np.pad(solid.astype(float), 1)
    field_ = ndimage.gaussian_filter(field_, 0.7)
    verts, faces, _, _ = measure.marching_cubes(field_, level=0.5, spacing=(h, h, h))
    verts = verts + origin + 0.5 * h - h  # undo padding, move to world coordinates
    mesh = trimesh.Trimesh(verts, faces, process=True)
    trimesh.repair.fix_normals(mesh)
    return mesh


def optimize(
    mesh: trimesh.Trimesh,
    material: Material,
    fixed_facet: int,
    load_facet: int,
    force: tuple[float, float, float],
    params: OptimizeParams | None = None,
    progress: Callable[[str, float], None] | None = None,
) -> OptimizeResult:
    params = params or OptimizeParams()
    say = progress or (lambda msg, frac: None)
    warnings: list[str] = []
    if not mesh.is_watertight:
        raise ValueError("mesh is not watertight; repair it first")
    n_facets = len(mesh.facets)
    if not (0 <= fixed_facet < n_facets and 0 <= load_facet < n_facets):
        raise ValueError("fixed/load facet index out of range")
    if fixed_facet == load_facet:
        raise ValueError("fixed and loaded faces must be different")

    h = pitch_for_resolution(mesh, params.resolution)
    say("voxelizing", 0.05)
    model = voxelize(mesh, h)
    pts = node_coordinates(model).reshape(-1, 3)
    shape_n = tuple(s + 1 for s in model.shape)

    def plane_mask(facet: int) -> np.ndarray:
        n = np.abs(mesh.facets_normal[facet])
        tol = 0.5 * h * n.sum() + 1e-6
        return face_region_mask(mesh, facet, pts, tol).reshape(shape_n)

    fixed_plane = plane_mask(fixed_facet)
    load_plane = plane_mask(load_facet)

    def bcs(solid: np.ndarray):
        b = boundary_nodes(solid)
        return fixed_plane & b, load_plane & b

    # elements near the BC faces stay solid
    centres = (
        np.stack(np.meshgrid(*[np.arange(s) for s in model.shape], indexing="ij"), axis=-1) + 0.5
    ) * h + model.origin
    flat = centres.reshape(-1, 3)
    keep_tol = params.bc_keep_voxels * h
    keep = (
        face_region_mask(mesh, fixed_facet, flat, keep_tol) | face_region_mask(mesh, load_facet, flat, keep_tol)
    ).reshape(model.shape)

    say("baseline FEA", 0.15)
    fx, ld = bcs(model.solid)
    base = solve(model, material, fx, ld, force)
    if not base.converged:
        warnings.append("baseline solver did not fully converge")
    base_mass = _mass_g(model.volume_mm3, material)
    base_sf = material.yield_strength / 1e6 / max(_p99(base), 1e-12)

    cell_mm = params.cell_fraction * float(max(mesh.extents))
    attempts: list[Attempt] = []
    targets = [params.target_mass_reduction * f for f in (1.0, 0.75, 0.5, 0.25)]
    best: Attempt | None = None
    for n_try, target in enumerate(targets):
        say(f"lightweight attempt {n_try + 1}/{len(targets)}", 0.3 + 0.15 * n_try)
        solid2 = build_lightweight(model, base.von_mises, keep, target, params, cell_mm)
        m2 = VoxelModel(solid=solid2, origin=model.origin, h=h)
        fx2, ld2 = bcs(solid2)
        try:
            fea2 = solve(m2, material, fx2, ld2, force)
        except ValueError as exc:
            warnings.append(f"attempt at {target:.0%} reduction failed: {exc}")
            continue
        mass2 = _mass_g(m2.volume_mm3, material)
        sf2 = material.yield_strength / 1e6 / max(_p99(fea2), 1e-12)
        att = Attempt(target, solid2, fea2, mass2, sf2, sf2 >= params.min_safety_factor and fea2.converged)
        attempts.append(att)
        if att.passed:
            best = att
            break
    if not attempts:
        raise RuntimeError("could not build a valid lightweight design; see warnings: " + "; ".join(warnings))
    if best is None:
        best = max(attempts, key=lambda a: a.safety_factor)
        warnings.append("no attempt met the minimum safety factor; returning the strongest attempt")

    say("meshing", 0.9)
    out_mesh = solid_to_mesh(best.solid, h, model.origin)
    return OptimizeResult(base, base_mass, base_sf, best, attempts, out_mesh, h, warnings)
