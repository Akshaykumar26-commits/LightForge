import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Viewer from "./Viewer.jsx";
import {
  analyze,
  downloadUrl,
  getJob,
  getEstimate,
  getMaterials,
  fetchSample,
  getSamples,
  meshUrl,
  startOptimize,
  uploadFile,
} from "./api.js";

const DIRECTIONS = {
  into: "Into the loaded face",
  "-X": "-X",
  "+X": "+X",
  "-Y": "-Y",
  "+Y": "+Y",
  "-Z": "-Z (down)",
  "+Z": "+Z (up)",
};

const fmt = (v, digits = 1) =>
  v == null || Number.isNaN(v) ? "n/a" : Math.abs(v) >= 1000 ? Math.round(v).toLocaleString() : Number(v).toFixed(digits);
const pct = (v) => (v == null ? "n/a" : `${v > 0 ? "+" : ""}${v.toFixed(1)}%`);

function forceVector(direction, magnitude, loadFace) {
  if (direction === "into") {
    const n = loadFace?.normal ?? [0, 0, 1];
    return n.map((c) => -c * magnitude);
  }
  const axis = { X: 0, Y: 1, Z: 2 }[direction[1]];
  const v = [0, 0, 0];
  v[axis] = direction[0] === "-" ? -magnitude : magnitude;
  return v;
}

export default function App() {
  const [materials, setMaterials] = useState({});
  const [material, setMaterial] = useState("al6061");
  const [file, setFile] = useState(null); // {id, name}
  const [analysis, setAnalysis] = useState(null);
  const [roles, setRoles] = useState({ fixed: null, load: null });
  const [assign, setAssign] = useState("fixed");
  const [magnitude, setMagnitude] = useState(500);
  const [direction, setDirection] = useState("into");
  const [method, setMethod] = useState("simp");
  const [resolution, setResolution] = useState(24);
  const [reduction, setReduction] = useState(40);
  const [iterations, setIterations] = useState(30);
  const [filterMm, setFilterMm] = useState(""); // "" = automatic (1.6 voxels)
  const [job, setJob] = useState(null); // {id, status, message, fraction, report, error}
  const [view, setView] = useState("overlay");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [samples, setSamples] = useState([]);
  const [sampleId, setSampleId] = useState("");
  const fileInput = useRef(null);

  useEffect(() => {
    getMaterials().then(setMaterials).catch(() => setError("Cannot reach the LightForge backend. Is it running on port 8000?"));
    getSamples().then(setSamples).catch(() => {});
  }, []);

  const sample = samples.find((s) => s.id === sampleId);

  /** Face whose normal best matches `normal`, ignoring `exclude`; null if nothing is close. */
  const closestFace = (faces, normal, exclude) => {
    const len = Math.hypot(...normal) || 1;
    let best = null;
    let bestScore = 0.9;
    for (const f of faces) {
      if (f.index === exclude) continue;
      const score = f.normal.reduce((s, c, i) => s + (c * normal[i]) / len, 0);
      if (score > bestScore) [best, bestScore] = [f, score];
    }
    return best;
  };

  const loadFile = useCallback(
    async (f, hint = null) => {
      setError("");
      setBusy(true);
      setJob(null);
      setView("original");
      setRoles({ fixed: null, load: null });
      try {
        const up = await uploadFile(f);
        const a = await analyze(up.file_id, material);
        setFile({ id: up.file_id, name: up.filename });
        setAnalysis(a);
        // sensible default: the two largest faces with opposite normals
        const faces = a.flat_faces;
        let pair = null;
        for (const p of faces) {
          const q = faces.find((o) => o.index !== p.index && o.normal.reduce((s, c, i) => s + c * p.normal[i], 0) < -0.95);
          if (q) {
            pair = [p, q];
            break;
          }
        }
        if (hint) {
          // a built-in sample knows how it is meant to be tested
          const fixedFace = closestFace(faces, hint.fixed_normal);
          const loadFace = fixedFace && closestFace(faces, hint.load_normal, fixedFace.index);
          if (fixedFace && loadFace) setRoles({ fixed: fixedFace.index, load: loadFace.index });
          setDirection(hint.direction);
        } else {
          if (pair) setRoles({ fixed: pair[0].index, load: pair[1].index });
          setDirection("into");
        }
        setAssign("load");
      } catch (e) {
        setError(e.message);
      } finally {
        setBusy(false);
      }
    },
    [material],
  );

  // re-analyse when the material changes so the mass estimate follows it
  useEffect(() => {
    if (!file) return;
    analyze(file.id, material).then(setAnalysis).catch((e) => setError(e.message));
  }, [material]); // eslint-disable-line react-hooks/exhaustive-deps

  const assignTo = (role, index) => {
    setRoles((r) => {
      const other = role === "fixed" ? "load" : "fixed";
      return { ...r, [role]: index, [other]: r[other] === index ? null : r[other] };
    });
  };
  const pick = (index) => assignTo(assign, index);
  const axisLabel = (n) => {
    const a = n.map(Math.abs);
    const i = a.indexOf(Math.max(...a));
    return (n[i] < 0 ? "-" : "+") + "XYZ"[i];
  };

  // how many voxel elements this resolution needs, and whether the server will take it
  const [estimate, setEstimate] = useState(null);
  useEffect(() => {
    setEstimate(null);
    if (!file || !analysis?.watertight || resolution < 12 || resolution > 48) return;
    let stale = false;
    const t = setTimeout(() => {
      getEstimate(file.id, resolution).then((e) => !stale && setEstimate(e)).catch(() => {});
    }, 300);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [file, analysis, resolution]);

  const loadFace = analysis?.flat_faces.find((f) => f.index === roles.load);
  const tooBig = estimate?.fits === false;
  const ready = analysis?.watertight && roles.fixed != null && roles.load != null && magnitude > 0 && !tooBig;
  const running = job && (job.status === "queued" || job.status === "running");

  async function run() {
    setError("");
    setView("overlay");
    try {
      const { job_id } = await startOptimize({
        file_id: file.id,
        material,
        fixed_facet: roles.fixed,
        load_facet: roles.load,
        force: forceVector(direction, magnitude, loadFace),
        method,
        resolution,
        target_mass_reduction: reduction / 100,
        simp_iterations: iterations,
        ...(method === "simp" && Number(filterMm) > 0 ? { filter_radius_mm: Number(filterMm) } : {}),
      });
      setJob({ id: job_id, status: "queued", message: "waiting", fraction: 0 });
    } catch (e) {
      setError(e.message);
    }
  }

  useEffect(() => {
    if (!job || job.status === "done" || job.status === "error") return;
    const t = setInterval(async () => {
      try {
        const s = await getJob(job.id);
        setJob((j) => (j && j.id === job.id ? { ...j, ...s } : j));
      } catch (e) {
        setError(e.message);
      }
    }, 1000);
    return () => clearInterval(t);
  }, [job?.id, job?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const done = job?.status === "done" ? job : null;
  const report = done?.report;
  const mat = materials[material];

  const faceLabel = (i) => {
    const f = analysis?.flat_faces.find((x) => x.index === i);
    return f ? `face ${i} (${fmt(f.area_mm2, 0)} mm², normal ${f.normal.map((c) => c.toFixed(1)).join(", ")})` : "not set";
  };

  return (
    <div className="app">
      <aside className="panel">
        <header>
          <h1>LightForge</h1>
          <p className="muted">Upload a part, mark where it is held and loaded, get a lighter version that is checked for strength.</p>
        </header>

        {error && <div className="banner error" role="alert">{error}</div>}

        <section>
          <h2>1. Part</h2>
          <div className="row">
            <button onClick={() => fileInput.current?.click()} disabled={busy || running}>Upload STL / OBJ</button>
            <input ref={fileInput} type="file" accept=".stl,.obj,.ply,.3mf,.off" hidden onChange={(e) => e.target.files[0] && loadFile(e.target.files[0])} />
          </div>
          {samples.length > 0 && (
            <div className="row sample-row">
              <label>
                Or try a sample shape
                <select value={sampleId} onChange={(e) => setSampleId(e.target.value)} disabled={busy || running}>
                  <option value="">Choose a sample…</option>
                  {samples.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
                </select>
              </label>
              <button
                className="secondary"
                disabled={!sample || busy || running}
                onClick={async () => {
                  try {
                    await loadFile(await fetchSample(sample.id), sample);
                  } catch (e) {
                    setError(e.message);
                  }
                }}
              >
                Load
              </button>
            </div>
          )}
          {sample && <p className="muted">{sample.description}</p>}
          <label>
            Material
            <select value={material} onChange={(e) => setMaterial(e.target.value)} disabled={running}>
              {Object.entries(materials).map(([k, m]) => (
                <option key={k} value={k}>{m.name}</option>
              ))}
            </select>
          </label>
          {analysis && (
            <dl className="stats">
              <dt>File</dt><dd>{file.name}</dd>
              <dt>Size (mm)</dt><dd>{analysis.size.map((s) => s.toFixed(1)).join(" × ")}</dd>
              <dt>Mass</dt><dd>{fmt(analysis.mass_g)} g {mat ? `(${mat.name})` : ""}</dd>
              <dt>Mesh</dt><dd>{analysis.watertight ? (analysis.repaired ? "repaired, watertight" : "watertight") : "NOT watertight"}</dd>
            </dl>
          )}
          {analysis && !analysis.watertight && (
            <div className="banner error">This mesh has holes that could not be repaired automatically, so it cannot be optimized. Repair it in your CAD or slicer tool and upload again.</div>
          )}
        </section>

        {analysis && (
          <section>
            <h2>2. Fixed and loaded faces</h2>
            <p className="muted">Pick what you are setting, then click a dot on the part. Dots mark large flat faces.</p>
            <div className="segmented" role="radiogroup" aria-label="Assign face role">
              <button className={assign === "fixed" ? "on fixed" : ""} onClick={() => setAssign("fixed")} role="radio" aria-checked={assign === "fixed"}>Fixed (held)</button>
              <button className={assign === "load" ? "on load" : ""} onClick={() => setAssign("load")} role="radio" aria-checked={assign === "load"}>Loaded</button>
            </div>
            <dl className="stats">
              <dt><span className="dot fixed" /> Fixed</dt><dd>{faceLabel(roles.fixed)}</dd>
              <dt><span className="dot load" /> Loaded</dt><dd>{faceLabel(roles.load)}</dd>
            </dl>
            <ul className="faces" aria-label="Flat faces">
              {analysis.flat_faces.map((f) => (
                <li key={f.index}>
                  <span>Face {f.index}: {axisLabel(f.normal)} side, {fmt(f.area_mm2, 0)} mm²</span>
                  <button className={roles.fixed === f.index ? "on fixed" : ""} onClick={() => assignTo("fixed", f.index)} aria-pressed={roles.fixed === f.index}>Fixed</button>
                  <button className={roles.load === f.index ? "on load" : ""} onClick={() => assignTo("load", f.index)} aria-pressed={roles.load === f.index}>Load</button>
                </li>
              ))}
            </ul>
            <div className="row">
              <label>
                Force (N)
                <input type="number" min="1" step="10" value={magnitude} onChange={(e) => setMagnitude(Number(e.target.value))} />
              </label>
              <label>
                Direction
                <select value={direction} onChange={(e) => setDirection(e.target.value)}>
                  {Object.entries(DIRECTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </label>
            </div>
          </section>
        )}

        {analysis && (
          <section>
            <h2>3. Optimize</h2>
            <label>
              Method
              <select value={method} onChange={(e) => setMethod(e.target.value)} disabled={running}>
                <option value="simp">Topology optimization (recommended)</option>
                <option value="gyroid">Gyroid lattice (fast, weaker)</option>
              </select>
            </label>
            <label>
              Mass to remove: <b>{reduction}%</b>
              <input type="range" min="10" max="70" step="5" value={reduction} onChange={(e) => setReduction(Number(e.target.value))} disabled={running} />
            </label>
            <div className="row">
              <label>
                Resolution (voxels)
                <input type="number" min="12" max="48" value={resolution} onChange={(e) => setResolution(Number(e.target.value))} disabled={running} />
              </label>
              {method === "simp" && (
                <label>
                  Iterations
                  <input type="number" min="10" max="80" value={iterations} onChange={(e) => setIterations(Number(e.target.value))} disabled={running} />
                </label>
              )}
            </div>
            {method === "simp" && (
              <label>
                Smallest feature (mm), optional
                <input type="number" min="0.1" step="0.5" placeholder="auto" value={filterMm} onChange={(e) => setFilterMm(e.target.value)} disabled={running} />
              </label>
            )}
            <p className="muted">
              Higher resolution is more accurate but slower. {method === "simp" && "Setting the smallest feature in mm keeps the thinnest member the same when you change the resolution; it cannot be finer than one voxel."}
            </p>
            {estimate && (
              <p className={tooBig ? "banner warn" : "muted"}>
                About {estimate.elements.toLocaleString()} voxel elements ({estimate.voxel_size_mm.toFixed(2)} mm voxels).
                {tooBig && ` Too many for this server (limit ${estimate.max_elements.toLocaleString()}): use a resolution of ${estimate.max_resolution} or lower.`}
              </p>
            )}
            <button className="primary" onClick={run} disabled={!ready || running}>{running ? "Working…" : "Make it lighter"}</button>
            {running && (
              <div className="progress" role="progressbar" aria-valuenow={Math.round(job.fraction * 100)}>
                <div style={{ width: `${Math.max(4, job.fraction * 100)}%` }} />
                <span>{job.message}</span>
              </div>
            )}
            {job?.status === "error" && <div className="banner error">Optimization failed: {job.error}</div>}
          </section>
        )}

        {report && (
          <section>
            <h2>Result</h2>
            <div className={`banner ${report.passed ? "ok" : "warn"}`}>
              {report.passed
                ? `Passed: safety factor ${fmt(report.optimized.safety_factor)} (limit 1.5), ${fmt(report.stiffness_retained_pct, 0)}% of the stiffness kept, at ${fmt(report.mass_reduction_pct, 0)}% less mass.`
                : "Did not meet the safety-factor and stiffness limits. This is the closest attempt; try removing less mass or raising the resolution."}
            </div>
            <table>
              <thead><tr><th></th><th>Original</th><th>Optimized</th></tr></thead>
              <tbody>
                <tr><td>Mass (g)</td><td>{fmt(report.baseline.mass_g)}</td><td>{fmt(report.optimized.mass_g)}</td></tr>
                <tr><td>Stiffness (N/mm)</td><td>{fmt(report.baseline.stiffness_n_per_mm)}</td><td>{fmt(report.optimized.stiffness_n_per_mm)}</td></tr>
                <tr><td>Peak stress, p99 (MPa)</td><td>{fmt(report.baseline.p99_von_mises_mpa)}</td><td>{fmt(report.optimized.p99_von_mises_mpa)}</td></tr>
                <tr><td>Safety factor</td><td>{fmt(report.baseline.safety_factor)}</td><td>{fmt(report.optimized.safety_factor)}</td></tr>
              </tbody>
            </table>
            <dl className="stats">
              <dt>Mass change</dt><dd>{pct(-report.mass_reduction_pct)}</dd>
              <dt>Stiffness kept</dt><dd>{fmt(report.stiffness_retained_pct, 0)}%</dd>
              <dt>Strength per gram</dt><dd className={report.specific_strength_gain_pct >= 0 ? "good" : "bad"}>{pct(report.specific_strength_gain_pct)}</dd>
              <dt>Stiffness per gram</dt><dd className={report.specific_stiffness_gain_pct >= -1 ? "good" : "bad"}>{pct(report.specific_stiffness_gain_pct)}</dd>
              {report.filter_radius_mm != null && <><dt>Filter radius</dt><dd>{fmt(report.filter_radius_mm, 1)} mm</dd></>}
            </dl>
            {report.warnings.map((w) => <div className="banner warn" key={w}>{w}</div>)}
            <a className="button primary" href={downloadUrl(done.id)} download>Download optimized STL</a>
            <p className="muted">Design aid, not engineering certification: linear-elastic, one static load, stair-stepped voxel geometry. Verify critical parts with a full FEA before use.</p>
          </section>
        )}
      </aside>

      <main className="stage">
        {analysis ? (
          <>
            <div className="toolbar" role="radiogroup" aria-label="View">
              {[["original", "Original"], ["overlay", "Overlay"], ["optimized", "Optimized"]].map(([k, label]) => (
                <button key={k} className={view === k ? "on" : ""} onClick={() => setView(k)} disabled={k !== "original" && !done} role="radio" aria-checked={view === k}>{label}</button>
              ))}
            </div>
            <Viewer
              key={file.id}
              analysis={analysis}
              originalUrl={meshUrl(file.id)}
              optimizedUrl={done ? downloadUrl(done.id) : null}
              view={view}
              roles={roles}
              onPick={pick}
            />
          </>
        ) : (
          <div className="empty">
            <h2>No part yet</h2>
            <p>Upload an STL or OBJ (millimetres), or try the sample block, to see it here.</p>
          </div>
        )}
      </main>
    </div>
  );
}
