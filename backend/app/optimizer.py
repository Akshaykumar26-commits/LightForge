"""Stress-graded gyroid lightweighting with an FEA verification pass."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import trimesh
from scipy import ndimage
from skimage import measure

from .materials import Material
from .setup import BoundaryConditions, Load, Setup, Support, build_boundary_conditions
from .voxel_fea import (
    FEAResult,
    SolveCache,
    VoxelModel,
    boundary_nodes,
    node_coordinates,
    pitch_for_resolution,
    solve,
    voxelize,
)


@dataclass
class OptimizeParams:
    method: str = "simp"  # "simp" (topology optimization) or "gyroid" (stress-graded lattice)
    resolution: int = 40  # voxels along the longest axis (larger is slower)
    simp_iterations: int = 60
    filter_radius_voxels: float = 1.6  # filter radius in voxels, used when filter_radius_mm is not set
    filter_radius_mm: float | None = None  # filter radius in mm: keeps the thinnest member the same at any resolution
    penal: float = 3.0  # SIMP penalization
    target_mass_reduction: float = 0.4  # fraction of baseline mass to remove
    shell_voxels: float = 2.0  # solid skin thickness
    bc_keep_voxels: float = 3.0  # solid slab kept around fixed / loaded faces
    cell_fraction: float = 0.25  # gyroid cell size as a fraction of the longest side
    min_safety_factor: float = 1.5  # yield / p99 von Mises
    min_stiffness_ratio: float = 0.25  # reject designs that keep less than this share of the original stiffness
    max_elements: int | None = None  # refuse models with more voxel elements than this (None: no limit)


MIN_FILTER_VOXELS = 1.0  # a smaller filter does nothing on this grid and lets checkerboards through
SIMP_SOLVE_TOL = 1e-4  # CG tolerance inside the optimization loop (sensitivities need few digits); verification solves use 1e-8


def effective_filter_radius(params: OptimizeParams, h: float) -> tuple[float, str | None]:
    """Filter radius in voxels, and a warning when the requested radius had to be changed.

    With `filter_radius_mm` set, the radius is `mm / h`, so changing the resolution changes how
    well the design is resolved but not how thick its thinnest member is.
    """
    if params.filter_radius_mm is None:
        return params.filter_radius_voxels, None
    radius = params.filter_radius_mm / h
    if radius < MIN_FILTER_VOXELS:
        return MIN_FILTER_VOXELS, (
            f"A filter radius of {params.filter_radius_mm:g} mm is smaller than one voxel ({h:.2f} mm); "
            f"using {h:.2f} mm. Increase the resolution to resolve finer members."
        )
    return radius, None


class Cancelled(Exception):
    """Raised inside the optimizer when the caller asked it to stop."""


@dataclass
class Monitor:
    """Hooks for watching (and stopping) an optimization while it runs. All are optional."""

    on_iteration: Callable[[dict], None] | None = None  # attempt, iteration, compliance, volume_fraction, change
    wants_snapshot: Callable[[], bool] | None = None  # asked each iteration: should a design preview be made now?
    on_snapshot: Callable[[trimesh.Trimesh], None] | None = None  # the current design as a mesh
    is_cancelled: Callable[[], bool] | None = None  # checked every iteration

    def iteration(self, info: dict) -> None:
        if self.on_iteration:
            self.on_iteration(info)

    def cancelled(self) -> bool:
        return bool(self.is_cancelled and self.is_cancelled())


def density_to_mesh(density: np.ndarray, h: float, origin: np.ndarray) -> trimesh.Trimesh | None:
    """Surface of a design at density 0.5, for the live preview (None while nothing is solid yet)."""
    field_ = np.pad(density, 1)
    if field_.max() < 0.5 or field_.min() > 0.5:
        return None
    verts, faces, _, _ = measure.marching_cubes(field_, level=0.5, spacing=(h, h, h))
    return trimesh.Trimesh(verts + origin + 0.5 * h - h, faces, process=False)


def estimate_size(mesh: trimesh.Trimesh, resolution: int, max_elements: int | None = None) -> dict:
    """Voxel count a job would need, and the finest resolution that stays under `max_elements`.

    Counts the part's volume in voxels, so it is within a few percent of the real voxelization.
    """
    h = pitch_for_resolution(mesh, resolution)
    volume = float(mesh.volume) if mesh.is_watertight and mesh.volume > 0 else float(np.prod(mesh.extents))
    elements = int(round(volume / h**3))
    out = {"resolution": resolution, "voxel_size_mm": h, "elements": elements, "max_elements": max_elements}
    if max_elements:
        out["max_resolution"] = max(int(max(mesh.extents) * (max_elements / volume) ** (1.0 / 3.0)), 1)
        out["fits"] = elements <= max_elements
    return out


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
    method: str = "simp"
    filter_radius_mm: float | None = None  # SIMP only: the radius actually used
    # what is needed to map the voxel results back onto the meshes (stress and displacement views)
    origin: np.ndarray | None = None
    base_solid: np.ndarray | None = None
    source_mesh: trimesh.Trimesh | None = None

    def report(self) -> dict:
        b, o = self.baseline, self.best.fea
        spec_base = b.stiffness / self.baseline_mass_g
        spec_opt = o.stiffness / self.best.mass_g
        return {
            "voxel_size_mm": self.h,
            "filter_radius_mm": self.filter_radius_mm,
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
            "stiffness_retained_pct": 100.0 * o.stiffness / b.stiffness,
            "specific_stiffness_gain_pct": 100.0 * (spec_opt / spec_base - 1),
            # load capacity before yield scales with the safety factor, so SF per gram is strength-to-weight
            "specific_strength_gain_pct": 100.0
            * ((self.best.safety_factor / self.best.mass_g) / (self.baseline_safety_factor / self.baseline_mass_g) - 1),
            "method": self.method,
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


def _facet_center(mesh: trimesh.Trimesh, facet: int) -> list[float]:
    return [float(x) for x in mesh.triangles_center[mesh.facets[facet]].mean(axis=0)]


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


def simp_design(
    model: VoxelModel,
    material: Material,
    bc: BoundaryConditions,
    keep_supports: np.ndarray,
    keep_loads: list[np.ndarray],
    target_reduction: float,
    params: OptimizeParams,
    progress: Callable[[str, float], None] | None = None,
    monitor: Monitor | None = None,
    attempt: int = 1,
) -> np.ndarray:
    """Minimum-compliance topology optimization (SIMP + density filter + OC update).

    Returns a binary occupancy grid. The slabs at supports and loads stay solid. The volume matches the
    target unless a load would be cut off from every support, in which case material is added back until
    each load is connected (so the result never has more mass than needed to carry the load paths).
    """
    domain = model.solid
    n_domain = int(domain.sum())
    vf = 1.0 - target_reduction
    passive = (keep_supports | np.any(keep_loads, axis=0)) & domain
    emin, p = 1e-4, params.penal
    sigma = effective_filter_radius(params, model.h)[0] / 2.0
    cache = SolveCache()  # same mesh every iteration: number dofs and build the matrix pattern once
    dom_f = domain.astype(float)
    norm = ndimage.gaussian_filter(dom_f, sigma, mode="constant")
    norm = np.where(norm > 1e-9, norm, 1.0)

    def filt(a: np.ndarray) -> np.ndarray:
        out = ndimage.gaussian_filter(a * dom_f, sigma, mode="constant") / norm
        return np.where(passive, 1.0, out) * dom_f

    def filt_adj(g: np.ndarray) -> np.ndarray:
        return dom_f * ndimage.gaussian_filter(g * dom_f / norm, sigma, mode="constant")

    dv = filt_adj(dom_f)
    x = np.where(domain, vf, 0.0)
    x[passive] = 1.0
    xphys = filt(x)
    move = 0.2
    for it in range(params.simp_iterations):
        if monitor and monitor.cancelled():
            raise Cancelled()
        if progress:
            progress(f"topology optimization {it + 1}/{params.simp_iterations}", 0.3 + 0.55 * it / params.simp_iterations)
        scale = np.where(domain, emin + (1 - emin) * xphys**p, 0.0)
        res = solve(
            model, material, None, None, None, rel_tol=SIMP_SOLVE_TOL, modulus_scale=scale, cache=cache,
            fixed_mask=bc.fixed, nodal_forces=bc.forces,
        )
        dc = filt_adj(-p * (1 - emin) * xphys ** (p - 1) * res.energy)
        dc[passive] = 0.0
        neg = np.maximum(-dc, 1e-30)
        l1, l2 = 1e-12, 1e12
        while (l2 - l1) / (l1 + l2) > 1e-4:
            lmid = 0.5 * (l1 + l2)
            xnew = np.clip(x * np.sqrt(neg / (dv * lmid + 1e-30)), np.maximum(x - move, 1e-3), np.minimum(x + move, 1.0))
            xnew = np.where(domain, xnew, 0.0)
            xnew[passive] = 1.0
            if filt(xnew)[domain].sum() > vf * n_domain:
                l1 = lmid
            else:
                l2 = lmid
        change = float(np.abs(xnew - x).max())
        x = xnew
        xphys = filt(x)
        if monitor:
            monitor.iteration(
                {
                    "attempt": attempt,
                    "iteration": it + 1,
                    "compliance": float(res.compliance),
                    "volume_fraction": float(xphys[domain].sum() / n_domain),
                    "solid_fraction": float((xphys[domain] > 0.5).mean()),  # what the preview shows as solid
                    "change": change,
                }
            )
            if monitor.on_snapshot and monitor.wants_snapshot and monitor.wants_snapshot():
                preview = density_to_mesh(xphys * dom_f, model.h, model.origin)
                if preview is not None:
                    monitor.on_snapshot(preview)
        if change < 0.01 and it > 10:
            break

    # binarize to exactly the target volume; passive slabs always solid
    free_idx = np.argwhere(domain & ~passive)
    values = xphys[free_idx[:, 0], free_idx[:, 1], free_idx[:, 2]]
    ranked = free_idx[np.argsort(-values)]
    k0 = max(int(round(vf * n_domain)) - int(passive.sum()), 0)
    step = max(1, n_domain // 100)

    def build(k: int) -> tuple[np.ndarray, bool]:
        out = passive.copy()
        chosen = ranked[:k]
        out[chosen[:, 0], chosen[:, 1], chosen[:, 2]] = True
        labels, _ = ndimage.label(out)
        support_labels = set(np.unique(labels[keep_supports & out])) - {0}
        carrying: set = set()
        for slab in keep_loads:
            reached = (set(np.unique(labels[slab & out])) - {0}) & support_labels
            if not reached:
                return out, False  # this load is not connected to any support yet
            carrying |= reached
        # drop floating fragments: keep only the components that carry a load to a support
        return np.isin(labels, list(carrying)), True

    k = k0
    while True:
        out, connected = build(k)
        if connected:
            return out
        if k >= len(ranked):
            return out  # everything is solid and still not connected: the BC faces are not linked
        k = min(k + step, len(ranked))


def solid_to_mesh(solid: np.ndarray, h: float, origin: np.ndarray) -> trimesh.Trimesh:
    field_ = np.pad(solid.astype(float), 1)
    field_ = ndimage.gaussian_filter(field_, 0.7)
    verts, faces, _, _ = measure.marching_cubes(field_, level=0.5, spacing=(h, h, h))
    verts = verts + origin + 0.5 * h - h  # undo padding, move to world coordinates
    mesh = trimesh.Trimesh(verts, faces, process=True)
    trimesh.repair.fix_normals(mesh)
    return mesh


def keep_from_nodes(node_mask: np.ndarray, solid: np.ndarray, voxels: float) -> np.ndarray:
    """Solid elements touching the marked nodes, grown to a slab about `voxels` elements thick."""
    nx, ny, nz = solid.shape
    touch = np.zeros(solid.shape, dtype=bool)
    for di in (0, 1):
        for dj in (0, 1):
            for dk in (0, 1):
                touch |= node_mask[di : di + nx, dj : dj + ny, dk : dk + nz]
    touch &= solid
    steps = max(int(round(voxels)) - 1, 0)
    if steps:
        touch = ndimage.binary_dilation(touch, iterations=steps, mask=solid)
    return touch


def optimize(
    mesh: trimesh.Trimesh,
    material: Material,
    fixed_facet: int,
    load_facet: int,
    force: tuple[float, float, float],
    params: OptimizeParams | None = None,
    progress: Callable[[str, float], None] | None = None,
    monitor: Monitor | None = None,
) -> OptimizeResult:
    """One fixed flat face, one loaded flat face and one force: the simple case of `optimize_setup`."""
    n_facets = len(mesh.facets)
    if not (0 <= fixed_facet < n_facets and 0 <= load_facet < n_facets):
        raise ValueError("fixed/load facet index out of range")
    if fixed_facet == load_facet:
        raise ValueError("fixed and loaded faces must be different")
    face_of_triangle = np.full(len(mesh.faces), 2, dtype=int)
    face_of_triangle[mesh.facets[fixed_facet]] = 0
    face_of_triangle[mesh.facets[load_facet]] = 1
    setup = Setup([Support([0])], [Load([1], "force", tuple(float(c) for c in force))])
    return optimize_setup(mesh, material, setup, face_of_triangle, params, progress, monitor)


def optimize_setup(
    mesh: trimesh.Trimesh,
    material: Material,
    setup: Setup,
    face_of_triangle: np.ndarray,
    params: OptimizeParams | None = None,
    progress: Callable[[str, float], None] | None = None,
    monitor: Monitor | None = None,
) -> OptimizeResult:
    """Lighten a part held and loaded on any number of faces.

    `face_of_triangle` gives, for each triangle of `mesh`, the id of the face it belongs to (from
    `geometry.segment_faces`); the supports and loads in `setup` refer to those ids.
    """
    params = params or OptimizeParams()
    say = progress or (lambda msg, frac: None)
    warnings: list[str] = []
    if not mesh.is_watertight:
        raise ValueError("mesh is not watertight; repair it first")
    h = pitch_for_resolution(mesh, params.resolution)
    say("voxelizing", 0.05)
    model = voxelize(mesh, h)
    n_elements = int(model.solid.sum())
    if params.max_elements and n_elements > params.max_elements:
        raise ValueError(
            f"At this resolution the part needs {n_elements:,} voxel elements, more than the {params.max_elements:,} "
            "this server solves. Lower the resolution."
        )
    say("placing supports and loads", 0.08)
    bc = build_boundary_conditions(mesh, face_of_triangle, model, setup)

    # slabs of material at the supports and loads stay solid; keep them thin relative to the distance
    # between supports and loads, or nothing is left to design
    gap = float(np.linalg.norm(bc.support_center - bc.load_center))
    keep_voxels = min(params.bc_keep_voxels, max(1.0, 0.12 * gap / h))
    keep_supports = keep_from_nodes(bc.support_nodes, model.solid, keep_voxels)
    keep_loads = [keep_from_nodes(nodes, model.solid, keep_voxels) for nodes in bc.load_nodes]
    keep = keep_supports | np.any(keep_loads, axis=0)
    filter_radius_vox, filter_note = effective_filter_radius(params, h)
    if params.method == "simp" and filter_note:
        warnings.append(filter_note)
    thinnest = float(min(mesh.extents)) / h
    if thinnest < 6:
        warnings.append(
            f"The part is only {thinnest:.1f} voxels across at its thinnest. "
            "Increase the resolution for a meaningful design."
        )

    say("baseline FEA", 0.15)
    base = solve(model, material, None, None, None, fixed_mask=bc.fixed, nodal_forces=bc.forces)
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
        if params.method == "gyroid":
            solid2 = build_lightweight(model, base.von_mises, keep, target, params, cell_mm)
        elif params.method == "simp":
            solid2 = simp_design(model, material, bc, keep_supports, keep_loads, target, params, progress, monitor, n_try + 1)
        else:
            raise ValueError(f"unknown method '{params.method}', use 'simp' or 'gyroid'")
        m2 = VoxelModel(solid=solid2, origin=model.origin, h=h)
        try:
            fea2 = solve(m2, material, None, None, None, fixed_mask=bc.fixed, nodal_forces=bc.forces)
        except ValueError as exc:
            warnings.append(f"attempt at {target:.0%} reduction failed: {exc}")
            continue
        # a disconnected or singular design gives negative compliance and absurd displacements:
        # reject it instead of letting tiny stresses make it look safe
        limit = 10.0 * float(max(mesh.extents))
        if (
            not np.isfinite(fea2.stiffness)
            or fea2.compliance <= 0
            or not np.isfinite(fea2.max_displacement)
            or fea2.max_displacement > limit
        ):
            warnings.append(f"attempt at {target:.0%} reduction gave a non-physical result (disconnected design); skipped")
            continue
        mass2 = _mass_g(m2.volume_mm3, material)
        sf2 = material.yield_strength / 1e6 / max(_p99(fea2), 1e-12)
        stiff_ok = fea2.stiffness >= params.min_stiffness_ratio * base.stiffness
        att = Attempt(
            target, solid2, fea2, mass2, sf2, sf2 >= params.min_safety_factor and stiff_ok and fea2.converged
        )
        attempts.append(att)
        if not stiff_ok:
            warnings.append(
                f"attempt at {target:.0%} reduction kept only {100 * fea2.stiffness / base.stiffness:.1f}% "
                f"of the original stiffness (limit {params.min_stiffness_ratio:.0%}); trying less"
            )
        if att.passed:
            best = att
            break
    if not attempts:
        raise RuntimeError("could not build a valid lightweight design; see warnings: " + "; ".join(warnings))
    if best is None:
        # return the attempt closest to meeting both limits
        def closeness(a: Attempt) -> float:
            return min(
                a.safety_factor / params.min_safety_factor,
                a.fea.stiffness / (params.min_stiffness_ratio * base.stiffness),
            )

        best = max(attempts, key=closeness)
        warnings.append("no attempt met the safety-factor and stiffness limits; showing the closest one")

    say("meshing", 0.9)
    out_mesh = solid_to_mesh(best.solid, h, model.origin)
    radius_mm = filter_radius_vox * h if params.method == "simp" else None
    return OptimizeResult(
        base, base_mass, base_sf, best, attempts, out_mesh, h, warnings, params.method, radius_mm,
        origin=model.origin, base_solid=model.solid, source_mesh=mesh,
    )
