"""Run topology optimization on the built-in samples with their suggested setups and print a table.

Run from the repository root:  backend/.venv/Scripts/python samples/benchmark.py [resolution] [iterations]
Uses aluminium, 500 N, a 40% mass-reduction target. These are the numbers in the README.
"""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.geometry import repair_mesh  # noqa: E402
from app.materials import get_material  # noqa: E402
from app.optimizer import OptimizeParams, optimize  # noqa: E402
from app.samples import SAMPLES, build_sample  # noqa: E402


def closest_facet(mesh, normal, exclude=None):
    n = np.asarray(normal, float)
    n = n / np.linalg.norm(n)
    best, score = -1, -2.0
    for i in range(len(mesh.facets)):
        if i == exclude or mesh.facets_area[i] < 0.01 * mesh.area:
            continue  # only large flat faces are offered in the UI
        d = float(mesh.facets_normal[i] @ n)
        if d > score:
            best, score = i, d
    return best


def force_for(sample, mesh, load):
    if sample.direction == "into":
        return tuple(-500.0 * c for c in mesh.facets_normal[load])
    axis = {"X": 0, "Y": 1, "Z": 2}[sample.direction[1]]
    f = [0.0, 0.0, 0.0]
    f[axis] = -500.0 if sample.direction[0] == "-" else 500.0
    return tuple(f)


if __name__ == "__main__":
    resolution = int(sys.argv[1]) if len(sys.argv) > 1 else 28
    iterations = int(sys.argv[2]) if len(sys.argv) > 2 else 25
    params = OptimizeParams(method="simp", resolution=resolution, simp_iterations=iterations, target_mass_reduction=0.4)
    print(f"{'sample':10} {'time':>6} {'mass cut':>9} {'stiff kept':>11} {'str/g':>7} {'stiff/g':>8} {'SF':>7} passed")
    for sid, sample in SAMPLES.items():
        mesh, _ = repair_mesh(build_sample(sid))
        fixed = closest_facet(mesh, sample.fixed_normal)
        load = closest_facet(mesh, sample.load_normal, exclude=fixed)
        t = time.time()
        rep = optimize(mesh, get_material("al6061"), fixed, load, force_for(sample, mesh, load), params).report()
        print(
            f"{sid:10} {time.time() - t:5.0f}s {rep['mass_reduction_pct']:8.1f}% {rep['stiffness_retained_pct']:10.0f}% "
            f"{rep['specific_strength_gain_pct']:+6.0f}% {rep['specific_stiffness_gain_pct']:+7.0f}% "
            f"{rep['optimized']['safety_factor']:7.1f} {rep['passed']}"
        )
