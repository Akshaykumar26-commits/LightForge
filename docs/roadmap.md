# Roadmap: what LightForge has and what is missing

The reference point is [implicit.build](https://implicit.build), a commercial browser app for
lattice design and simulation. The comparison below comes from its public pages and what its app
shows (no source code is available or used). LightForge is a separate implementation with a
different architecture: the heavy work runs on a Python server instead of in the browser.

## What exists

| Area | LightForge today |
|---|---|
| Import | STL, OBJ, PLY, 3MF, OFF; watertightness check and repair |
| Faces | Faces found by grouping triangles with no sharp edge (flat faces, holes, fillets), adjustable angle |
| Setup | Any number of supports (fixed, or rollers blocking one direction) and loads (force, pressure, torque), picked by clicking; material presets |
| Analysis | Voxel hex8 linear static FEA: von Mises stress, displacement, stiffness, safety factor |
| Lightening | SIMP topology optimization (filter radius in mm, volume target, safety-factor and stiffness gates with retries); stress-graded gyroid as a secondary method |
| Results | Live view while it runs with a convergence plot and Stop; stress and displacement views; optimized STL and a JSON report |
| App | Windows installer and portable app (works offline), speed presets with a run-time forecast, six sample parts, Docker image, CI |

## Gaps, in the order worth doing them

1. **Multiple load cases.** Optimizing for loads that act at different times, by summing compliance over cases.
   Costs one solve per case per iteration, so it builds on the speed work already done. (Several loads acting
   *at the same time* already work.)
2. **Solid zones.** Regions that must stay solid (bolt holes, bearing seats) during optimization and lattice
   generation, and more support types (pin, symmetry, spring).
3. **More lattices.** Other TPMS types (diamond, Schwarz P, ...), beam lattices (octet, BCC) and a skin with
   skinless faces for powder drainage, graded by stress or by distance.
4. **Printability checks on export.** Loose pieces, minimum wall thickness and overhang area for a chosen print
   direction and process.
5. **STEP import.** implicit.build writes its own importer; here an existing CAD kernel (for example OpenCascade
   through `cadquery`) would be the realistic route, at the cost of a much larger app.
6. **Save and reopen a project** (parameters plus a reference to the file).
7. **A stress-concentration benchmark** (for example the NAFEMS LE1 plate with a hole) before anyone relies on peak
   stresses near holes.
8. **LLM helper (optional, not built).** Turn a sentence such as "fixed at the bottom, 500 N down on the top face"
   into a setup the user confirms, and explain results in plain language. Geometry and physics stay deterministic.

## Deliberately different

- **Server, not browser.** implicit.build computes in WebAssembly so parts never leave the user's
  computer. LightForge runs Python (NumPy, SciPy, pyamg) on a server, which allows bigger models
  and any library, but means uploads reach the server. The deployment limits (rate limits, queue
  cap, deletion after a few hours) exist because of that.
- **No accounts or paid tiers.** The project is MIT-licensed and free.
- **Accuracy.** Both tools use voxel hex8 elements, which are approximate near holes and sharp
  corners (implicit.build documents about 14 to 17 percent low at the NAFEMS LE1 hole). LightForge
  has a cantilever check against beam theory in the tests and should add a stress-concentration
  benchmark before anyone relies on peak stresses.
