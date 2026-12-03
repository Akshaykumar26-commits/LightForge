# LightForge

Upload a 3D part (STL/OBJ), let the app analyse it, and get back a lighter version that is checked for strength. Free and open source (MIT).

> Status: early development. This is a design aid, not engineering certification. Linear-elastic, single static load case, voxel-resolution accuracy.

## How it works

1. **Analyse** the mesh (`trimesh`): watertightness, volume, mass, candidate mounting faces.
2. **Set up** fixed and loaded faces, plus a material. You can do this by hand, or describe it in plain text and let an LLM fill in the form (optional).
3. **Baseline FEA**: voxel hex8 linear-elastic solver (`numpy` / `scipy`) gives the stress field.
4. **Lightweight**: hollow the part and fill it with a gyroid lattice graded by stress (thicker where stress is high).
5. **Verify**: re-run FEA and report mass reduction, stiffness-to-weight, peak von Mises stress and safety factor.
6. **Export** the optimized STL and a JSON report.

The LLM is optional. It only turns text into a validated JSON setup, describes a rendered view of the part, and explains the results. It never produces geometry numbers. Any OpenAI-compatible provider works (OpenRouter, NVIDIA NIM, Google AI Studio); see `.env.example`.

## Results so far

One logged check: 60x30x30 mm aluminium block, cantilever, 500 N end load, 32 voxels on the longest side (`backend/tests/test_optimizer.py`).

| | Baseline | Lightweighted |
|---|---|---|
| Mass | 145.8 g | 87.5 g (-40%) |
| Stiffness | 56,077 N/mm | 20,663 N/mm |
| p99 von Mises | 5.4 MPa | 11.6 MPa |
| Safety factor vs yield (p99) | 51 | 24 |

The part is lighter and still far below yield, but it is **not** stronger per gram: stiffness fell faster than mass (stiffness per gram is about 39% lower). At this coarse resolution the 2-voxel skin is about half the part, so the lattice has little material to redistribute. Next steps are finer resolution and a true topology-optimization mode (SIMP), which concentrates material at the outer fibres in bending.

## Layout

```
backend/    FastAPI app (geometry, voxel FEA, lattice, LLM client) and tests
frontend/   Vite + React + three.js viewer
samples/    small test STLs
```

## Run the backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
pytest
```

## License

MIT, see [LICENSE](LICENSE).
