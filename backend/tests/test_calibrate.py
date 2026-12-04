import time

import numpy as np
import pytest

from app import calibrate as cal


def test_model_matches_the_measured_runs_it_was_fitted_to():
    # block, simp: (elements, iterations, measured seconds)
    runs = [
        (1024, 20, 1.2), (1024, 40, 1.9), (3456, 10, 2.7), (3456, 20, 4.2), (3456, 40, 6.7),
        (8192, 10, 6.1), (8192, 20, 9.6), (8192, 40, 14.2), (5488, 25, 7.1), (16000, 20, 25.5),
    ]
    for elements, iterations, measured in runs:
        assert cal.model_seconds(elements, iterations) == pytest.approx(measured, rel=0.3), (elements, iterations)


def test_forecast_scales_with_size_and_iterations_and_gyroid_is_cheaper(monkeypatch):
    monkeypatch.setattr(cal, "_factor", 1.0)
    base = cal.forecast_seconds(5000, 30)
    assert cal.forecast_seconds(10000, 30) > 2 * base  # a little worse than linear
    assert 1.4 * base < cal.forecast_seconds(5000, 60) < 2.0 * base  # setup cost does not grow with iterations
    assert 0 < cal.forecast_seconds(5000, 30, "gyroid") < base / 2  # no iterations, but setup costs the same
    monkeypatch.setattr(cal, "_factor", 2.0)  # a computer twice as slow as the model
    assert cal.forecast_seconds(5000, 30) == pytest.approx(2 * base)


def test_calibration_times_a_real_run_and_agrees_with_a_second_measurement(monkeypatch):
    monkeypatch.setattr(cal, "_factor", None)
    assert cal.speed_factor() == 1.0 and not cal.is_calibrated()
    factor = cal.calibrate()
    assert cal.is_calibrated() and cal.speed_factor() == factor and 0.25 <= factor <= 8.0

    # the forecast for a bigger real job should be in the right region (generous: a busy test machine is noisy)
    import trimesh

    from app.materials import get_material
    from app.optimizer import OptimizeParams, optimize

    box = trimesh.creation.box(extents=(60, 30, 30))
    box.apply_translation(-box.bounds[0])
    by = {tuple(int(round(c)) for c in n): i for i, n in enumerate(box.facets_normal)}
    t0 = time.perf_counter()
    optimize(box, get_material("al6061"), by[(-1, 0, 0)], by[(1, 0, 0)], (0, 0, -500.0),
             OptimizeParams(method="simp", resolution=24, simp_iterations=20, target_mass_reduction=0.4))
    actual = time.perf_counter() - t0
    forecast = cal.forecast_seconds(3456, 20)
    assert 0.3 * actual < forecast < 3.0 * actual, f"forecast {forecast:.1f} s, actual {actual:.1f} s"
