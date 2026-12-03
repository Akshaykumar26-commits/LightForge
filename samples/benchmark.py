"""Run topology optimization on the built-in samples with their suggested setups and print a table.

Run from the repository root:  backend/.venv/Scripts/python samples/benchmark.py [resolution] [iterations]
Uses aluminium, 500 N, a 40% mass-reduction target. These are the numbers in the README. Supports and loads are
placed the way the web UI places them: faces are found with `segment_faces`, and when several faces look the
same way the load goes on the one farthest from the support.
"""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.geometry import repair_mesh, segment_faces  # noqa: E402
from app.materials import get_material  # noqa: E402
from app.optimizer import OptimizeParams, optimize_setup  # noqa: E402
from app.samples import SAMPLES, build_sample  # noqa: E402
from app.setup import Load, Setup, Support  # noqa: E402


def closest_face(groups, normal, exclude=None, away_from=None):
    n = np.asarray(normal, float)
    n = n / np.linalg.norm(n)
    scored = [(g, float(np.dot(g.normal, n))) for g in groups if g.kind == "planar" and g.id != exclude]
    best = max([0.9] + [s for _, s in scored])
    ties = [g for g, s in scored if s >= best - 0.02 and s > 0.9]
    if not ties:
        raise SystemExit("no flat face near the suggested normal")
    if away_from is None:
        return ties[0]  # groups arrive largest first
    return max(ties, key=lambda g: np.linalg.norm(np.subtract(g.center, away_from.center)))


def force_for(sample, load_face):
    if sample.direction == "into":
        return tuple(-500.0 * c for c in load_face.normal)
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
        groups, triangle_face = segment_faces(mesh)
        support = closest_face(groups, sample.fixed_normal)
        load = closest_face(groups, sample.load_normal, support.id, support)
        setup = Setup([Support([support.id])], [Load([load.id], "force", force_for(sample, load))])
        t = time.time()
        rep = optimize_setup(mesh, get_material("al6061"), setup, triangle_face, params).report()
        print(
            f"{sid:10} {time.time() - t:5.0f}s {rep['mass_reduction_pct']:8.1f}% {rep['stiffness_retained_pct']:10.0f}% "
            f"{rep['specific_strength_gain_pct']:+6.0f}% {rep['specific_stiffness_gain_pct']:+7.0f}% "
            f"{rep['optimized']['safety_factor']:7.1f} {rep['passed']}"
        )
