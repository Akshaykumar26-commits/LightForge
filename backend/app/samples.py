"""Built-in sample parts (millimetres) for trying the app, each with a suggested test setup.

`fixed_normal` / `load_normal` are approximate outward normals of the faces to hold and to load;
the UI picks the flat face closest to each. `direction` is the force direction preset ("into" pushes
against the loaded face, otherwise an axis such as "-Z").
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import trimesh


def _prism(points: list[tuple[float, float]], height: float) -> trimesh.Trimesh:
    """Extrude a convex counter-clockwise polygon (in XY) along +Z."""
    n = len(points)
    bottom = [(x, y, 0.0) for x, y in points]
    top = [(x, y, height) for x, y in points]
    faces = []
    for i in range(1, n - 1):
        faces.append([0, i + 1, i])  # bottom, normal -Z
        faces.append([n, n + i, n + i + 1])  # top, normal +Z
    for i in range(n):
        j = (i + 1) % n
        faces.append([i, j, n + j])
        faces.append([i, n + j, n + i])
    mesh = trimesh.Trimesh(np.array(bottom + top), np.array(faces), process=True)
    mesh.fix_normals()
    return mesh


def _to_origin(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    mesh = mesh.copy()
    mesh.apply_translation(-mesh.bounds[0])
    return mesh


def block() -> trimesh.Trimesh:
    return trimesh.creation.box(extents=(60, 30, 30))


def triangle() -> trimesh.Trimesh:
    return _prism([(0, 0), (60, 0), (30, 40)], 30)


def diamond() -> trimesh.Trimesh:
    return _prism([(30, 0), (60, 20), (30, 40), (0, 20)], 30)


def cylinder() -> trimesh.Trimesh:
    cyl = trimesh.creation.cylinder(radius=10, height=80, sections=48)
    cyl.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]))  # axis along X
    return cyl


def bracket() -> trimesh.Trimesh:
    base = trimesh.creation.box(extents=(60, 40, 8))
    base.apply_translation((30, 20, 4))
    wall = trimesh.creation.box(extents=(8, 40, 50))
    wall.apply_translation((4, 20, 25))
    body = base.union(wall)
    hole = trimesh.creation.cylinder(
        radius=6, height=20, transform=trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0])
    )
    hole.apply_translation((4, 20, 38))
    return body.difference(hole)


def ibeam() -> trimesh.Trimesh:
    # 80 mm long along X; section 30 wide x 40 tall: two 6 mm flanges and a 6 mm web
    top = trimesh.creation.box(extents=(80, 30, 6))
    top.apply_translation((40, 15, 37))
    bottom = trimesh.creation.box(extents=(80, 30, 6))
    bottom.apply_translation((40, 15, 3))
    web = trimesh.creation.box(extents=(80, 6, 28))
    web.apply_translation((40, 15, 20))
    return top.union(bottom).union(web)


@dataclass(frozen=True)
class Sample:
    id: str
    title: str
    description: str
    build: Callable[[], trimesh.Trimesh]
    fixed_normal: tuple[float, float, float]
    load_normal: tuple[float, float, float]
    direction: str

    def meta(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "fixed_normal": list(self.fixed_normal),
            "load_normal": list(self.load_normal),
            "direction": self.direction,
        }


SAMPLES: dict[str, Sample] = {
    s.id: s
    for s in [
        Sample("block", "Block", "60 x 30 x 30 mm block held at one end and pushed down at the other (cantilever bending).",
               block, (-1, 0, 0), (1, 0, 0), "-Z"),
        Sample("triangle", "Triangle", "Triangular prism. Base held, the right slanted face pushed inward: an oblique load.",
               triangle, (0, -1, 0), (0.8, 0.6, 0), "into"),
        Sample("diamond", "Diamond", "Rhombus prism. Two opposite slanted faces squeezed together along a diagonal.",
               diamond, (-0.55, -0.83, 0), (0.55, 0.83, 0), "into"),
        Sample("cylinder", "Round bar", "20 mm round bar, 80 mm long, held at one end and pushed down at the other.",
               cylinder, (-1, 0, 0), (1, 0, 0), "-Z"),
        Sample("bracket", "L-bracket", "Base plate held down, the top of the upright wall pulled sideways. Has a mounting hole.",
               bracket, (0, 0, -1), (0, 0, 1), "+X"),
        Sample("ibeam", "I-beam", "80 mm I-section beam, held at one end and pushed down at the other.",
               ibeam, (-1, 0, 0), (1, 0, 0), "-Z"),
    ]
}


def build_sample(sample_id: str) -> trimesh.Trimesh:
    if sample_id not in SAMPLES:
        raise KeyError(sample_id)
    return _to_origin(SAMPLES[sample_id].build())
