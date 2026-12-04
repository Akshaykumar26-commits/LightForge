"""Forecast how long a job will take on this computer.

The cost model was fitted to real topology-optimization runs of a 60 x 30 x 30 mm block on a 12-thread laptop
(seconds, by elements and iterations):

    1,024 elements: 1.2 s at 20 iterations, 1.9 s at 40
    3,456 elements: 2.7 s at 10, 4.2 s at 20, 6.7 s at 40
    8,192 elements: 6.1 s at 10, 9.6 s at 20, 14.2 s at 40
    16,000 elements: 25.5 s at 20

Time grows linearly with both: a per-element setup cost (voxelizing, placing the supports, the baseline solve and
the final check to a tight tolerance) plus a per-element cost for each iteration. It is good to about 25 %, and
timings on one computer vary by a factor of two or three with what else it is doing. At startup a small real
optimization is timed on this machine and the forecast is scaled by how it compares with the model, so a slower
or faster computer gets its own numbers.
"""
from __future__ import annotations

import threading
import time

import numpy as np
import trimesh

from .materials import get_material
from .optimizer import OptimizeParams, optimize

SETUP_COST = 5.0e-4  # seconds per element, once per attempt
ITERATION_COST = 3.2e-5  # seconds per element and optimization iteration
GYROID_COST = 6.0e-4  # seconds per element for the gyroid: baseline, build and check, no iterations
SIZE_EXPONENT = 0.1  # per-element cost grows a little with size (multigrid needs more iterations)
REFERENCE_ELEMENTS = 5000
CALIBRATION_ELEMENTS = 1024  # the 60 x 30 x 30 block at 16 voxels along its length is 16 x 8 x 8
CALIBRATION_ITERATIONS = 12

_lock = threading.Lock()
_factor: float | None = None


def model_seconds(elements: int, iterations: int, method: str = "simp") -> float:
    """Run time of one attempt on the machine the model was fitted on."""
    per_element = SETUP_COST + ITERATION_COST * iterations if method == "simp" else GYROID_COST
    return elements * per_element * (elements / REFERENCE_ELEMENTS) ** SIZE_EXPONENT


def speed_factor() -> float:
    """How much slower (above 1) or faster (below 1) this computer is than the model; 1 until measured."""
    return _factor if _factor is not None else 1.0


def is_calibrated() -> bool:
    return _factor is not None


def calibrate() -> float:
    """Time a small real optimization (about a second) and remember how it compares with the model."""
    global _factor
    with _lock:
        box = trimesh.creation.box(extents=(60, 30, 30))
        box.apply_translation(-box.bounds[0])
        by_normal = {tuple(int(round(c)) for c in n): i for i, n in enumerate(box.facets_normal)}
        params = OptimizeParams(
            method="simp", resolution=16, simp_iterations=CALIBRATION_ITERATIONS, target_mass_reduction=0.4
        )
        material = get_material("al6061")
        times = []
        for _ in range(3):  # the first run pays for imports and warm-up; use the best of the rest
            t0 = time.perf_counter()
            optimize(box, material, by_normal[(-1, 0, 0)], by_normal[(1, 0, 0)], (0.0, 0.0, -500.0), params)
            times.append(time.perf_counter() - t0)
        measured = float(np.min(times[1:]))
        reference = model_seconds(CALIBRATION_ELEMENTS, CALIBRATION_ITERATIONS)
        _factor = float(np.clip(measured / reference, 0.25, 8.0))
        return _factor


def forecast_seconds(elements: int, iterations: int, method: str = "simp") -> float:
    return speed_factor() * model_seconds(elements, iterations, method)
