# LightForge

Upload a 3D part (STL/OBJ), let the app analyse it, and get back a lighter version that is checked for strength. Free and open source (MIT).

> Status: first release candidate (v0.1.0). This is a design aid, not engineering certification. Linear-elastic, single static load case, voxel-resolution accuracy. Presenting it? See [docs/DEMO.md](docs/DEMO.md).

## Install on Windows (no setup needed)

Download **LightForge-Setup.exe** (or the portable zip) from [Releases](https://github.com/Akshaykumar26-commits/LightForge/releases), run it, and start LightForge: it opens in your browser and works without an internet connection. Details, the SmartScreen warning and uninstall steps are in [docs/INSTALL.md](docs/INSTALL.md). Developers can run it from source (below) or rebuild the installer with `packaging/build.ps1`.

## What you can do in the app

- Load a part (STL, OBJ, PLY, 3MF, OFF) or one of six samples, and pick the material.
- Mark **supports** (fixed, or a roller blocking one direction) and **loads** (force, pressure or torque; several at once) by clicking faces on the part, including curved faces and holes.
- Choose a **speed preset** (Fast, Normal, Precise) and see the expected run time before pressing the button.
- Watch the design form **live** with a convergence plot, and stop it at any time.
- Inspect the result as **stress** and **displacement** (exaggerated) for the optimized part or the original, and download the optimized STL.

## How it works

1. **Analyse** the mesh (`trimesh`): watertightness, volume, mass, candidate mounting faces.
2. **Set up** supports and loads on any number of faces (flat faces, holes and curves are all picked by clicking), plus a material. Loads can be forces, pressures or torques; a support can hold every direction or act as a roller.
3. **Baseline FEA**: voxel hex8 linear-elastic solver (`numpy` / `scipy`) gives the stress field.
4. **Lightweight**: topology optimization (SIMP, minimum compliance under a volume limit) removes material where it carries little load. A stress-graded gyroid lattice is available as an alternative (`method="gyroid"`).
5. **Verify**: re-run FEA and report mass reduction, stiffness-to-weight, peak von Mises stress and safety factor.
6. **Export** the optimized STL and a JSON report.

Planned, not built yet: an optional LLM helper that would turn a sentence such as "fixed at the bottom, 500 N down on the top" into the setup form for you to confirm, and explain results in plain language. It would never produce geometry or physics numbers. Today everything is set up by hand in the UI.

## Results so far

One measured comparison: 60x30x30 mm aluminium block, cantilever, 500 N end load, 24 voxels on the longest side, 40% mass reduction target. Run once, outside the test suite; resolution is coarse and stress is voxel-level, so treat the numbers as indicative.

| | Baseline | Gyroid lattice | Topology optimization (SIMP) |
|---|---|---|---|
| Mass reduction | n/a | 42.8% | 40.0% |
| Stiffness (N/mm) | 56,337 | 14,340 | 34,326 |
| Safety factor vs yield (p99) | 52.5 | 16.6 | 38.7 |
| Stiffness per gram vs baseline | n/a | -55.5% | +1.5% |
| Strength per gram vs baseline | n/a | -44.9% | +22.9% |

Topology optimization keeps stiffness per gram about level and improves strength per gram by about 23%. The gyroid is lighter but clearly weaker per gram, so it is the secondary method. A shorter check at 16 voxels with thinner fixed slabs reached +2% stiffness per gram. Neither result shows a large stiffness-per-gram gain: for a stubby block under a single load, removing 40% of the mass costs roughly 40% of the stiffness.

The six built-in samples, each with its suggested setup, aluminium, 500 N, topology optimization, 40% mass target, 28 voxels, 25 iterations. Reproduce with `backend/.venv/Scripts/python samples/benchmark.py`; run times are the best of two runs on a 12-thread Windows laptop:

| Sample | Mass cut | Stiffness kept | Strength per gram | Stiffness per gram | Run time |
|---|---|---|---|---|---|
| Block (cantilever) | 40% | 61% | +21% | +1% | 14 s |
| Triangle (oblique load) | 40% | 47% | -20% | -21% | 9 s |
| Diamond (diagonal squeeze) | 40% | 68% | +29% | +13% | 9 s |
| Round bar (cantilever) | 40% | 82% | +50% | +37% | 3 s |
| L-bracket (sideways pull) | 30% | 60% | -10% | -14% | 21 s |
| I-beam (cantilever) | 40% | 55% | +0% | -8% | 5 s |

The round bar and the diamond gain most. The triangle loses per gram: its load path runs through most of the material, so removing 40% costs more than it saves. The I-beam is already an efficient shape, so there is little to gain. The L-bracket could not take the full 40%: that design kept only 4.5% of the original stiffness and was rejected by the 25% stiffness floor, so the 30% attempt is the one reported. An earlier version of this table showed the bracket at 40% with 100% stiffness kept; that result does not reproduce, so it was removed.

Speed: the same 40% block at 28 voxels took 194 s before the solver was fixed and takes about 15 s now. The slow part was a dense SVD inside the multigrid coarse solve that ran on every iteration. The solver now also reuses its numbering, matrix pattern and multigrid hierarchy between optimization iterations, starts each solve from the previous displacement, and solves to a looser tolerance (1e-4) inside the optimization loop only; the baseline and verification solves still use 1e-8. At 40 voxels a 16,000-element solve takes about 1 s, against 24 s for the sparse direct solver it replaced for models above 600 elements.

Minimum feature size: set `filter_radius_mm` (the "Smallest feature" box in the UI) to keep the thinnest member about the same when you change the resolution. Without it the filter is 1.6 voxels, so a finer grid allows thinner members. The radius cannot be finer than one voxel; the report says what was used (`filter_radius_mm`) and warns when it had to be raised.


What to expect: topology optimization helps most when the load path is not uniform (bending, a bracket). Under uniform compression there is little to remove, and the optimizer will say so by returning a smaller mass cut than requested. A design must keep at least 25% of the original stiffness and a safety factor of 1.5 to count as passed.

## API

| Endpoint | Purpose |
|---|---|
| `POST /upload` | Upload STL/OBJ/PLY/3MF/OFF (50 MB max, millimetres). Returns `file_id`. |
| `GET /analyze/{file_id}?material=` | Watertightness, volume, mass, and flat faces (candidates for fixed/load). |
| `GET /estimate/{file_id}?resolution=` | Voxel elements a job at that resolution needs, the server limit, and the finest resolution that fits. |
| `GET /faces/{file_id}?angle=30` | The part's faces (flat faces, holes, fillets) with id, kind, area and normal, and the face id of every triangle of `/mesh` (same order), for picking supports and loads. A lower angle splits faces joined through a fillet. |
| `GET /mesh/{file_id}` | The repaired mesh as STL, for the viewer. |
| `GET /samples`, `GET /samples/{id}` | The built-in sample shapes with suggested test setups, and their STL. |
| `POST /optimize` | Start a job. The setup is `supports` (`faces`, optional `fixed: [x, y, z]`) and `loads` (`faces`, `kind` = `force` / `pressure` / `moment`, `vector` or `pressure`) using face ids from `/faces`, or the older single-face form (`fixed_facet`, `load_facet`, `force`). Plus method, resolution, target and optional `filter_radius_mm`. Returns `job_id`. |
| `GET /jobs/{job_id}` | Status, progress message and, when done, the report. |
| `GET /download/{job_id}` | The optimized STL. |

Jobs run one at a time in memory, so restarting the backend drops them. Interactive docs are at `http://127.0.0.1:8000/docs`.

## Run the app

Backend (port 8000) and frontend (port 5173) in two terminals, see below. Open http://127.0.0.1:5173, upload a part or choose one of the six sample shapes (block, triangle, diamond, round bar, L-bracket, I-beam), check or change the fixed and loaded faces, and press "Make it lighter". Each sample pre-selects a sensible fixed face, load face and force direction. The same shapes are available as STL files in `samples/` (regenerate with `samples/make_samples.py`) and from the API at `GET /samples`.

## Layout

```
backend/    FastAPI app (geometry, faces, voxel FEA, optimizer, lattice), desktop launcher, tests
frontend/   Vite + React + three.js viewer
samples/    small test STLs
```

## Run the backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
pytest
```

`requirements.txt` has only what the server needs; `requirements-dev.txt` adds the test tools.

## Run the frontend

```powershell
cd frontend
npm install
npm run dev
```

Set `VITE_API_URL` if the backend is not on `http://127.0.0.1:8000`.

## Run it in one container

```powershell
docker build -t lightforge .
docker run --rm -p 7860:7860 lightforge
```

Open http://localhost:7860: the image builds the web UI and serves it together with the API, so there is no CORS setup. Settings are environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `LIGHTFORGE_DATA_DIR` | `backend/data` (`/tmp/lightforge` in the image) | Where uploads and job outputs are stored |
| `LIGHTFORGE_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Origins allowed to call the API from a browser; only needed when the UI is hosted elsewhere |
| `LIGHTFORGE_MAX_UPLOAD_MB` | `50` | Largest accepted upload |
| `LIGHTFORGE_STATIC_DIR` | unset | A built `frontend/dist` to serve at `/` (set in the image) |
| `PORT` | `7860` | Port inside the container |
| `LIGHTFORGE_MAX_ELEMENTS` | `60000` | Largest voxel model a job may need; bigger jobs are refused with the resolution that fits |
| `LIGHTFORGE_MAX_PENDING` | `6` | Queued plus running jobs before new ones get `503` |
| `LIGHTFORGE_UPLOADS_PER_HOUR`, `LIGHTFORGE_JOBS_PER_HOUR` | `60`, `20` | Per-client limits (`429` with `Retry-After`); `0` turns one off |
| `LIGHTFORGE_TRUSTED_PROXIES` | `0` (`1` in the image) | Number of reverse proxies in front, so the client address is read from `X-Forwarded-For`; leave at `0` if the server is exposed directly |
| `LIGHTFORGE_RETENTION_HOURS` | `6` | Uploads and results older than this are deleted |

GitHub Actions (`.github/workflows/ci.yml`) runs the backend tests, builds the frontend and builds and smoke-tests this image on every pull request.

## More documentation

- [docs/DEPLOY.md](docs/DEPLOY.md): putting it online (free Hugging Face Space, other hosts).
- [docs/roadmap.md](docs/roadmap.md): what exists, what is missing compared with commercial tools, and what comes next.

## License

MIT, see [LICENSE](LICENSE).
