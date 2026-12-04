# Presenting LightForge live

A 10-minute demonstration, what to say about its limits, and what to do if something goes wrong. The numbers
below were measured on a 12-thread Windows laptop; yours will differ (the app shows its own time forecast).

## Before you present

- Install LightForge on the computer you will present from (see [INSTALL.md](INSTALL.md)) and **run it once
  beforehand**. The first start takes 10 to 20 seconds while Windows checks the new program.
- Test it on the projector or screen you will use. The interface is dark; zoom the browser (Ctrl and +) if the
  room is large.
- Close other heavy programs (many browser tabs, video calls). Run times roughly double on a busy computer.
- Keep one or two STL files on a USB stick in case the professor wants to try a part (millimetres, a closed solid;
  `samples/` in the repository has examples).
- The console window that opens with LightForge must stay open; closing it quits the app.

## The script

1. **Start (1 min).** Double-click LightForge; the browser opens by itself. Say what it does: take a part, remove
   material where it does little work, and check the result is still strong enough.
2. **The block (3 min).** Choose *Block*, press *Load*. Blue is where the part is held, orange where it is loaded;
   click a face on the part to show that it can be changed. Point at the *Expected time* line, choose *Normal*,
   and press *Make it lighter*. Watch the **Live** view carve the shape and the plot flatten. The result card
   reports the mass removed (40 %), the stiffness kept (about 61 %) and the safety factor.
3. **Where the material works (1 min).** Open **Stress**, then **Displacement** and drag the exaggeration slider.
   Switch *Original* and *Optimized* to compare. Say that the colours are capped at the 99th percentile because
   stress next to supports and loads spikes in a voxel model.
4. **Curved faces (2 min).** Choose *L-bracket*. Click the mounting hole (a curved face), add a *Load*, make it a
   *Pressure*, and run. The same tools work on any face.
5. **Their part (3 min).** Upload the professor's STL. Add a support and a load, pick *Fast* first for a quick
   look, then *Normal*. If the part is mostly under pure compression there is little to remove, and the app will
   say so by cutting less than asked.

## Say it straight: what it does and does not do

- It is a **linear-elastic, static** analysis on a **voxel** grid: small deformations, one material, loads that
  do not change over time. There is no fatigue, buckling, contact or 3D-printing anisotropy.
- Topology optimization minimizes **compliance (maximizes stiffness)** for the material allowed. Strength is
  checked afterwards: a design must keep a safety factor of at least 1.5 (yield stress over the 99th-percentile
  von Mises stress) and at least 25 % of the original stiffness, otherwise the app tries a smaller cut and says so.
- Voxel stress is approximate, especially at holes and sharp corners (a curved edge becomes a staircase). The
  solver is checked against beam theory (a cantilever tip deflection within 10 % and a bar under tension within
  5 %) but has not been benchmarked on stress concentrations, so do not quote peak stress at a hole as exact.
- The optimized shape is a smoothed surface of the voxel result, so its volume differs slightly from the voxel count.
- It is a design aid, not engineering certification.

## Numbers you can quote

| Sample (aluminium, 500 N, 40 % target, Normal-sized run) | Mass cut | Stiffness kept | Strength per gram |
|---|---|---|---|
| Block (cantilever) | 40 % | 61 % | +21 % |
| Round bar | 40 % | 82 % | +50 % |
| I-beam | 40 % | 55 % | +0 % |
| L-bracket | 30 % (40 % was too weak) | 60 % | -10 % |

Forecast against measured: the block at *Normal* was forecast at 8 s and took 8.1 s. The sample shapes take
3 to 25 seconds at 28 voxels.

## Questions you may get

- **Why did it remove less than I asked?** The first design fell below the safety or stiffness limit, so the app
  retried with a gentler cut (75 %, 50 %, 25 % of the target) and reports it in the warnings.
- **Why not just make it thinner?** Topology optimization finds where material carries load and removes it
  elsewhere, which can keep more stiffness than thinning the whole part by the same mass.
- **Is the result printable?** Not checked yet: overhangs, minimum wall thickness and loose pieces are on the
  roadmap ([roadmap.md](roadmap.md)).
- **Does it need the internet?** No. It runs entirely on the computer; nothing is uploaded.

## If something goes wrong

| What you see | What to do |
|---|---|
| Windows says "Windows protected your PC" | *More info*, then *Run anyway* (the app is not code-signed). |
| The browser did not open | Go to `http://127.0.0.1:8765` (shown in the console window). |
| The page says it cannot reach the server | The console window was closed; start LightForge again. |
| "Too many voxel elements" | Pick *Fast* or a lower resolution; the message says which. |
| "This mesh has holes" | The STL is not a closed solid; repair it in your CAD or slicer tool. |
| A run is slow | Close other programs; press *Stop* and use *Fast*. |
| A support or load face is missing | Lower the *face detection angle* to split faces joined by a fillet. |
