"""Voxel linear-elastic FEA with trilinear hex8 elements.

Units: millimetres, newtons, MPa (N/mm^2). Materials are stored in SI, converted here.
Limits: linear elastic, one static load case, stair-stepped geometry (stress at
voxel corners is overestimated; treat peak stress as conservative, not exact).
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import trimesh

from .materials import Material

# hex8 local node order, as (i, j, k) offsets inside the element
_OFFSETS = np.array(
    [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], dtype=int
)
_SIGNS = 2.0 * _OFFSETS - 1.0

DIRECT_SOLVE_MAX_ELEMENTS = 2500  # sparse LU below this (fill-in makes it slow above)
AMG_MAX_ELEMENTS = 60000  # AMG-preconditioned CG below this (assembled matrix); matrix-free CG above


def _pyamg():
    try:
        import pyamg

        return pyamg
    except ImportError:
        return None


@dataclass
class VoxelModel:
    solid: np.ndarray  # bool (nx, ny, nz)
    origin: np.ndarray  # min corner of element (0,0,0) in mm
    h: float  # element edge length in mm

    @property
    def shape(self) -> tuple[int, int, int]:
        return self.solid.shape

    @property
    def volume_mm3(self) -> float:
        return float(self.solid.sum()) * self.h**3


@dataclass
class FEAResult:
    max_von_mises: float  # MPa
    max_displacement: float  # mm
    compliance: float  # N*mm
    stiffness: float  # N/mm (|F|^2 / compliance)
    von_mises: np.ndarray  # (nx, ny, nz), MPa, zero in void
    volume_mm3: float
    converged: bool
    energy: np.ndarray | None = None  # (nx, ny, nz) element strain energy x2


# ---------------------------------------------------------------- voxelization
def voxelize(mesh: trimesh.Trimesh, h: float) -> VoxelModel:
    """Occupancy grid: an element is solid if its centre lies inside the mesh."""
    lo, hi = mesh.bounds
    n = np.maximum(np.ceil((hi - lo) / h - 1e-9).astype(int), 1)
    # tiny irrational offset keeps rays off triangle edges and grid planes
    jitter = 1.2345e-4 * h
    xs = lo[0] + (np.arange(n[0]) + 0.5) * h + jitter
    ys = lo[1] + (np.arange(n[1]) + 0.5) * h + 0.7 * jitter
    zc = lo[2] + (np.arange(n[2]) + 0.5) * h
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    origins = np.column_stack([gx.ravel(), gy.ravel(), np.full(gx.size, lo[2] - 1.0)])
    directions = np.tile([0.0, 0.0, 1.0], (len(origins), 1))
    locs, ray_idx, _ = mesh.ray.intersects_location(origins, directions, multiple_hits=True)

    solid = np.zeros(tuple(n), dtype=bool)
    if len(locs):
        order = np.lexsort((locs[:, 2], ray_idx))
        ray_sorted = ray_idx[order]
        z_sorted = locs[order, 2]
        starts = np.searchsorted(ray_sorted, np.arange(len(origins)), side="left")
        ends = np.searchsorted(ray_sorted, np.arange(len(origins)), side="right")
        for r in np.nonzero(ends > starts)[0]:
            hits = z_sorted[starts[r] : ends[r]]
            # element is inside when an odd number of surface crossings lie below its centre
            inside = (np.searchsorted(hits, zc, side="left") % 2) == 1
            solid[r // n[1], r % n[1], :] = inside
    return VoxelModel(solid=solid, origin=lo.copy(), h=h)


def pitch_for_resolution(mesh: trimesh.Trimesh, resolution: int) -> float:
    return float(max(mesh.extents) / resolution)


# ------------------------------------------------------------------- elements
def _constitutive(E: float, nu: float) -> np.ndarray:
    lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    mu = E / (2 * (1 + nu))
    D = np.zeros((6, 6))
    D[:3, :3] = lam
    D[0, 0] = D[1, 1] = D[2, 2] = lam + 2 * mu
    D[3, 3] = D[4, 4] = D[5, 5] = mu
    return D


def _b_matrix(xi: float, eta: float, zeta: float, h: float) -> np.ndarray:
    sx, sy, sz = _SIGNS[:, 0], _SIGNS[:, 1], _SIGNS[:, 2]
    dn_dxi = 0.125 * sx * (1 + sy * eta) * (1 + sz * zeta)
    dn_deta = 0.125 * sy * (1 + sx * xi) * (1 + sz * zeta)
    dn_dzeta = 0.125 * sz * (1 + sx * xi) * (1 + sy * eta)
    scale = 2.0 / h
    dx, dy, dz = dn_dxi * scale, dn_deta * scale, dn_dzeta * scale
    B = np.zeros((6, 24))
    for a in range(8):
        c = 3 * a
        B[0, c] = dx[a]
        B[1, c + 1] = dy[a]
        B[2, c + 2] = dz[a]
        B[3, c + 1], B[3, c + 2] = dz[a], dy[a]  # yz
        B[4, c], B[4, c + 2] = dz[a], dx[a]  # xz
        B[5, c], B[5, c + 1] = dy[a], dx[a]  # xy
    return B


def hex8_stiffness(E: float, nu: float, h: float) -> np.ndarray:
    D = _constitutive(E, nu)
    g = 1.0 / np.sqrt(3.0)
    Ke = np.zeros((24, 24))
    det_j = (h / 2.0) ** 3
    for xi, eta, zeta in product((-g, g), repeat=3):
        B = _b_matrix(xi, eta, zeta, h)
        Ke += B.T @ D @ B * det_j
    return Ke


# ------------------------------------------------------------------- helpers
def _node_ids(shape: tuple[int, int, int]) -> np.ndarray:
    nx, ny, nz = shape
    return np.arange((nx + 1) * (ny + 1) * (nz + 1)).reshape(nx + 1, ny + 1, nz + 1)


def boundary_nodes(solid: np.ndarray) -> np.ndarray:
    """Bool (nx+1, ny+1, nz+1): nodes touching at least one solid element and one void/outside."""
    nx, ny, nz = solid.shape
    padded = np.pad(solid, 1, constant_values=False)
    count = np.zeros((nx + 1, ny + 1, nz + 1), dtype=int)
    for di, dj, dk in product((0, 1), repeat=3):
        # element (i,j,k) touches node (i+di, j+dj, k+dk); padded index offset by 1
        count += padded[1 - di + 0 : 1 - di + nx + 1, 1 - dj : 1 - dj + ny + 1, 1 - dk : 1 - dk + nz + 1]
    return (count > 0) & (count < 8)


def node_coordinates(model: VoxelModel) -> np.ndarray:
    nx, ny, nz = model.shape
    i, j, k = np.meshgrid(np.arange(nx + 1), np.arange(ny + 1), np.arange(nz + 1), indexing="ij")
    pts = np.stack([i, j, k], axis=-1) * model.h + model.origin
    return pts  # (nx+1, ny+1, nz+1, 3)


# --------------------------------------------------------------------- solve
def solve(
    model: VoxelModel,
    material: Material,
    fixed_nodes: np.ndarray,
    load_nodes: np.ndarray,
    force: tuple[float, float, float],
    rel_tol: float = 1e-8,
    max_iter: int = 20000,
    modulus_scale: np.ndarray | None = None,
) -> FEAResult:
    """Solve K u = f. `fixed_nodes`/`load_nodes` are bool arrays of shape (nx+1, ny+1, nz+1).

    The total `force` (N) is spread equally over `load_nodes`. `modulus_scale` (nx, ny, nz)
    optionally multiplies each element's stiffness (used by topology optimization).
    """
    solid = model.solid
    nx, ny, nz = solid.shape
    E = material.youngs_modulus / 1e6  # Pa -> MPa
    nu = material.poissons_ratio
    Ke = hex8_stiffness(E, nu, model.h)

    ids = _node_ids(solid.shape)
    el = np.argwhere(solid)
    if len(el) == 0:
        raise ValueError("model has no solid elements")
    corner_ids = ids[
        el[:, 0, None] + _OFFSETS[None, :, 0],
        el[:, 1, None] + _OFFSETS[None, :, 1],
        el[:, 2, None] + _OFFSETS[None, :, 2],
    ]  # (n_el, 8)
    edof = (3 * corner_ids[:, :, None] + np.arange(3)[None, None, :]).reshape(len(el), 24)
    scale = np.ones(len(el)) if modulus_scale is None else modulus_scale[el[:, 0], el[:, 1], el[:, 2]]

    n_nodes = ids.size
    ndof = 3 * n_nodes
    active_nodes = np.zeros(n_nodes, dtype=bool)
    active_nodes[corner_ids.ravel()] = True
    active = np.repeat(active_nodes, 3)

    fixed = np.repeat((fixed_nodes.ravel() & active_nodes), 3)
    if not fixed.any():
        raise ValueError("no fixed nodes on the model: pick a face that touches the part")
    load_mask = load_nodes.ravel() & active_nodes & ~fixed_nodes.ravel()
    if not load_mask.any():
        raise ValueError("no loaded nodes on the model: pick a different face")

    f = np.zeros(ndof)
    n_load = load_mask.sum()
    for axis in range(3):
        f[3 * np.nonzero(load_mask)[0] + axis] = force[axis] / n_load

    free = np.nonzero(active & ~fixed)[0]
    u = np.zeros(ndof)
    converged = True

    n_el = len(el)
    use_amg = DIRECT_SOLVE_MAX_ELEMENTS < n_el <= AMG_MAX_ELEMENTS and _pyamg() is not None
    if n_el <= DIRECT_SOLVE_MAX_ELEMENTS or use_amg:
        rows = np.repeat(edof, 24, axis=1).ravel()
        cols = np.tile(edof, (1, 24)).ravel()
        data = (scale[:, None] * Ke.ravel()[None, :]).ravel()
        K = sp.coo_matrix((data, (rows, cols)), shape=(ndof, ndof)).tocsr()
        Kff = K[free][:, free].tocsr()
        if not use_amg:
            # small model: sparse LU (symmetric ordering, no pivoting) is exact and quick
            lu = spla.splu(
                Kff.tocsc(),
                permc_spec="MMD_AT_PLUS_A",
                diag_pivot_thresh=0.0,
                options={"SymmetricMode": True},
            )
            u[free] = lu.solve(f[free])
        else:
            # medium model: CG preconditioned by smoothed-aggregation AMG, with rigid-body near-nullspace
            pyamg = _pyamg()
            xyz = node_coordinates(model).reshape(-1, 3)
            xyz = xyz - xyz.mean(axis=0)
            x, y, z = xyz.T
            rbm = np.zeros((ndof, 6))
            rbm[0::3, 0] = rbm[1::3, 1] = rbm[2::3, 2] = 1.0
            rbm[0::3, 3], rbm[1::3, 3] = -y, x
            rbm[1::3, 4], rbm[2::3, 4] = -z, y
            rbm[0::3, 5], rbm[2::3, 5] = z, -x
            ml = pyamg.smoothed_aggregation_solver(Kff, B=rbm[free], max_coarse=500)
            sol, info = spla.cg(Kff, f[free], rtol=rel_tol, maxiter=max_iter, M=ml.aspreconditioner(cycle="V"))
            converged = info == 0
            u[free] = sol
    else:
        diag = np.zeros(ndof)
        np.add.at(diag, edof.ravel(), (scale[:, None] * np.diag(Ke)[None, :]).ravel())
        d_free = diag[free]
        n_free = len(free)

        def matvec(x: np.ndarray) -> np.ndarray:
            full = np.zeros(ndof)
            full[free] = x
            fe = (full[edof] @ Ke) * scale[:, None]  # Ke symmetric
            y = np.bincount(edof.ravel(), weights=fe.ravel(), minlength=ndof)
            return y[free]

        A = spla.LinearOperator((n_free, n_free), matvec=matvec, dtype=float)
        M = spla.LinearOperator((n_free, n_free), matvec=lambda x: x / d_free, dtype=float)
        sol, info = spla.cg(A, f[free], rtol=rel_tol, maxiter=max_iter, M=M)
        converged = info == 0
        u[free] = sol

    # post-process
    D = _constitutive(E, nu)
    B0 = _b_matrix(0.0, 0.0, 0.0, model.h)
    ue = u[edof]  # (n_el, 24)
    sig = (ue @ (D @ B0).T) * scale[:, None]  # (n_el, 6)
    sx, sy, sz, tyz, txz, txy = sig.T
    vm = np.sqrt(0.5 * ((sx - sy) ** 2 + (sy - sz) ** 2 + (sz - sx) ** 2) + 3 * (txy**2 + tyz**2 + txz**2))
    vm_grid = np.zeros(solid.shape)
    vm_grid[el[:, 0], el[:, 1], el[:, 2]] = vm
    energy = np.zeros(solid.shape)  # u_e^T Ke u_e at unit modulus scale, for sensitivities
    energy[el[:, 0], el[:, 1], el[:, 2]] = ((ue @ Ke) * ue).sum(axis=1)

    compliance = float(f @ u)
    f_total = float(np.linalg.norm(force))
    umag = np.linalg.norm(u.reshape(-1, 3), axis=1)
    return FEAResult(
        max_von_mises=float(vm.max()),
        max_displacement=float(umag.max()),
        compliance=compliance,
        stiffness=(f_total**2 / compliance) if compliance > 0 else float("inf"),
        von_mises=vm_grid,
        volume_mm3=model.volume_mm3,
        converged=bool(converged),
        energy=energy,
    )
