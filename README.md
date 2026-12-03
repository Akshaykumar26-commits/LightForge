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
