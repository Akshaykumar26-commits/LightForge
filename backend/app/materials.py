"""Material presets. Units: density kg/m^3, E and yield in Pa, geometry in metres."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Material:
    name: str
    density: float
    youngs_modulus: float
    poissons_ratio: float
    yield_strength: float


MATERIALS: dict[str, Material] = {
    "pla": Material("PLA (FDM)", 1240.0, 3.5e9, 0.36, 50e6),
    "petg": Material("PETG (FDM)", 1270.0, 2.1e9, 0.38, 45e6),
    "al6061": Material("Aluminium 6061-T6", 2700.0, 68.9e9, 0.33, 276e6),
    "steel": Material("Structural steel", 7850.0, 200e9, 0.30, 250e6),
    "ti64": Material("Titanium Ti-6Al-4V", 4430.0, 113.8e9, 0.342, 880e6),
}


def get_material(key: str) -> Material:
    try:
        return MATERIALS[key.lower()]
    except KeyError as exc:
        raise ValueError(f"unknown material '{key}', choose from {sorted(MATERIALS)}") from exc
