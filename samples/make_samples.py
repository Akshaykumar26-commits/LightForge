"""Generate small sample STLs (millimetres). Run: python samples/make_samples.py"""
from pathlib import Path

import trimesh

out = Path(__file__).parent


def beam() -> trimesh.Trimesh:
    # 100 x 10 x 10 mm cantilever beam
    m = trimesh.creation.box(extents=(100, 10, 10))
    m.apply_translation((50, 5, 5))
    return m


def bracket() -> trimesh.Trimesh:
    # L-bracket with a mounting hole in the vertical plate
    base = trimesh.creation.box(extents=(60, 40, 8))
    base.apply_translation((30, 20, 4))
    wall = trimesh.creation.box(extents=(8, 40, 50))
    wall.apply_translation((4, 20, 25))
    m = base.union(wall)
    hole = trimesh.creation.cylinder(radius=6, height=20, transform=trimesh.transformations.rotation_matrix(1.5708, [0, 1, 0]))
    hole.apply_translation((4, 20, 38))
    return m.difference(hole)


if __name__ == "__main__":
    beam().export(out / "beam.stl")
    try:
        bracket().export(out / "bracket.stl")
    except Exception as exc:  # boolean ops need an engine (manifold3d); fall back to a plain block
        print("bracket boolean failed, writing plain block:", exc)
        trimesh.creation.box(extents=(60, 40, 30)).export(out / "bracket.stl")
    print("samples written to", out)
