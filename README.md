# LightForge

Upload a 3D part (STL/OBJ), let the app analyse it, and get back a lighter version that is checked for strength. Free and open source (MIT).

> Status: early development. This is a design aid, not engineering certification. Linear-elastic, single static load case, voxel-resolution accuracy.

## How it works

1. **Analyse** the mesh (`trimesh`): watertightness, volume, mass, candidate mounting faces.
2. **Set up** fixed and loaded faces, plus a material. You can do this by hand, or describe it in plain text and let an LLM fill in the form (optional).
3. **Baseline FEA**: voxel hex8 linear-elastic solver (`numpy` / `scipy`) gives the stress field.
4. **Lightweight**: topology optimization (SIMP, minimum compliance under a volume limit) removes material where it carries little load. A stress-graded gyroid lattice is available as an alternative (`method="gyroid"`).
5. **Verify**: re-run FEA and report mass reduction, stiffness-to-weight, peak von Mises stress and safety factor.
6. **Export** the optimized STL and a JSON report.

The LLM is optional. It only turns text into a validated JSON setup, describes a rendered view of the part, and explains the results. It never produces geometry numbers. Any OpenAI-compatible provider works (OpenRouter, NVIDIA NIM, Google AI Studio); see `.env.example`.

## Results so far

One measured comparison: 60x30x30 mm aluminium block, cantilever, 500 N end load, 24 voxels on the longest side, 40% mass reduction target. Run once, outside the test suite; resolution is coarse and stress is voxel-level, so treat the numbers as indicative.

| | Baseline | Gyroid lattice | Topology optimization (SIMP) |
|---|---|---|---|
| Mass reduction | n/a | 42.8% | 40.0% |
| Stiffness (N/mm) | 56,268 | 14,209 | 33,696 |
| Safety factor vs yield (p99) | 52.5 | 16.6 | 38.2 |
| Stiffness per gram vs baseline | n/a | -55.8% | -0.2% |
| Strength per gram vs baseline | n/a | -44.8% | +21.3% |

Topology optimization keeps stiffness per gram about level and improves strength per gram by about 21%. The gyroid is lighter but clearly weaker per gram, so it is the secondary method. A shorter check at 16 voxels with thinner fixed slabs reached +2% stiffness per gram. Neither result shows a large stiffness-per-gram gain: for a stubby block under a single load, removing 40% of the mass costs roughly 40% of the stiffness.

Speed: SIMP at 24 voxels took about 4 minutes for 40 iterations. Higher resolutions are much slower until the solver is optimized.


What to expect: topology optimization helps most when the load path is not uniform (bending, a bracket). Under uniform compression there is little to remove, and the optimizer will say so by returning a smaller mass cut than requested. A design must keep at least 25% of the original stiffness and a safety factor of 1.5 to count as passed.

## API

| Endpoint | Purpose |
|---|---|
| `POST /upload` | Upload STL/OBJ/PLY/3MF/OFF (50 MB max, millimetres). Returns `file_id`. |
| `GET /analyze/{file_id}?material=` | Watertightness, volume, mass, and flat faces (candidates for fixed/load). |
| `GET /mesh/{file_id}` | The repaired mesh as STL, for the viewer. |
| `POST /optimize` | Start a job (fixed face, loaded face, force vector, method, resolution, target). Returns `job_id`. |
| `GET /jobs/{job_id}` | Status, progress message and, when done, the report. |
| `GET /download/{job_id}` | The optimized STL. |

Jobs run one at a time in memory, so restarting the backend drops them. Interactive docs are at `http://127.0.0.1:8000/docs`.

## Run the app

Backend (port 8000) and frontend (port 5173) in two terminals, see below. Open http://127.0.0.1:5173, click "Try sample block", pick the fixed and loaded faces by clicking the dots, and press "Make it lighter".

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

## Run the frontend

```powershell
cd frontend
npm install
npm run dev
```

Set `VITE_API_URL` if the backend is not on `http://127.0.0.1:8000`.

## License

MIT, see [LICENSE](LICENSE).
