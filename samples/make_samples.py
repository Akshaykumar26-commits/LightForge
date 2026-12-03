"""Write the built-in sample parts (millimetres) as STL files next to this script.

Run from the repository root:  backend/.venv/Scripts/python samples/make_samples.py
The same shapes are served by the API at /samples, so this is only for people who want the files.
"""
import sys
from pathlib import Path

import trimesh

here = Path(__file__).parent
sys.path.insert(0, str(here.parent / "backend"))

from app.samples import SAMPLES, build_sample  # noqa: E402

if __name__ == "__main__":
    for sample_id in SAMPLES:
        build_sample(sample_id).export(here / f"{sample_id}.stl")
        print("wrote", f"{sample_id}.stl")
    # a slender 100 x 10 x 10 mm beam, handy for testing thin-part warnings
    beam = trimesh.creation.box(extents=(100, 10, 10))
    beam.apply_translation(-beam.bounds[0])
    beam.export(here / "beam.stl")
    print("wrote beam.stl")
