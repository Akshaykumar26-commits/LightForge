import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Viewer from "./Viewer.jsx";
import { GRADIENT_CSS } from "./colormap.js";
import {
  analyze,
  cancelJob,
  downloadUrl,
  fetchField,
  getEstimate,
  getFaces,
  getJob,
  getMaterials,
  fetchSample,
  getSamples,
  meshUrl,
  previewUrl,
  startOptimize,
  uploadFile,
} from "./api.js";

const DIRECTIONS = {
  into: "Into the face",
  "-X": "-X",
  "+X": "+X",
  "-Y": "-Y",
  "+Y": "+Y",
  "-Z": "-Z (down)",
  "+Z": "+Z (up)",
};
const TORQUE_DIRECTIONS = { ...DIRECTIONS, into: "About the face normal" };

// what a support holds: which of x, y, z may not move
const SUPPORT_TYPES = {
  fixed: ["Fixed (all directions)", [true, true, true]],
  x: ["Roller: blocks X only", [true, false, false]],
  y: ["Roller: blocks Y only", [false, true, false]],
  z: ["Roller: blocks Z only", [false, false, true]],
};
const LOAD_KINDS = { force: "Force", pressure: "Pressure", moment: "Torque" };

// speed presets: resolution (voxels along the longest side) and iterations
const PRESETS = [
  ["Fast", 20, 20],
  ["Normal", 28, 30],
  ["Precise", 36, 40],
];

const fmtTime = (s) => (s < 90 ? `${Math.max(1, Math.round(s))} s` : `${(s / 60).toFixed(1)} min`);

const fmt = (v, digits = 1) =>
  v == null || Number.isNaN(v) ? "n/a" : Math.abs(v) >= 1000 ? Math.round(v).toLocaleString() : Number(v).toFixed(digits);
const pct = (v) => (v == null ? "n/a" : `${v > 0 ? "+" : ""}${v.toFixed(1)}%`);

let nextKey = 1;
const newSupport = (faces = []) => ({ key: nextKey++, faces, type: "fixed" });
const newLoad = (faces = [], direction = "into") => ({
  key: nextKey++,
  faces,
  kind: "force",
  magnitude: 500, // N for a force, N*mm for a torque
  pressure: 1, // MPa
  direction,
});

/** Unit vector for a direction choice; "into" uses the face's own normal (inward for forces). */
function directionVector(direction, face, outward = false) {
  if (direction === "into") {
    const n = face?.normal ?? [0, 0, 1];
    return outward ? n : n.map((c) => -c);
  }
  const v = [0, 0, 0];
  v["XYZ".indexOf(direction[1])] = direction[0] === "-" ? -1 : 1;
  return v;
}

function loadPayload(load, faces) {
  const first = faces[load.faces[0]];
  if (load.kind === "pressure") return { faces: load.faces, kind: "pressure", pressure: Number(load.pressure) };
  if (load.kind === "moment") {
    const axis = directionVector(load.direction, first, true);
    return { faces: load.faces, kind: "moment", vector: axis.map((c) => c * load.magnitude) };
  }
  return { faces: load.faces, kind: "force", vector: directionVector(load.direction, first).map((c) => c * load.magnitude) };
}

const loadAmount = (l) => (l.kind === "pressure" ? Number(l.pressure) : Number(l.magnitude));

/**
 * Flat face whose normal best matches `normal`, ignoring `exclude`; null if nothing is close. Faces that tie
 * (several faces looking the same way) are told apart by distance: the one farthest from `awayFrom` wins,
 * which puts a load on the far end of a part rather than on a face next to the support. Without `awayFrom`
 * the largest face wins.
 */
function closestFace(faces, normal, exclude, awayFrom) {
  const len = Math.hypot(...normal) || 1;
  const scored = faces
    .filter((f) => f.kind === "planar" && f.id !== exclude)
    .map((f) => [f, f.normal.reduce((s, c, i) => s + (c * normal[i]) / len, 0)]);
  const best = Math.max(0.9, ...scored.map(([, score]) => score));
  const ties = scored.filter(([, score]) => score >= best - 0.02 && score > 0.9).map(([f]) => f);
  if (!ties.length) return null;
  if (!awayFrom) return ties[0]; // faces arrive largest first
  const far = (f) => Math.hypot(...f.center.map((c, i) => c - awayFrom.center[i]));
  return ties.reduce((a, b) => (far(b) > far(a) ? b : a));
}

/** A starting point: a built-in sample knows how it is meant to be tested; otherwise two opposite flat faces. */
function placeDefaults(faces, hint) {
  const planar = faces.filter((f) => f.kind === "planar");
  let support = null;
  let load = null;
  let direction = "into";
  if (hint) {
    support = closestFace(faces, hint.fixed_normal);
    load = support && closestFace(faces, hint.load_normal, support.id, support);
    direction = hint.direction;
  } else {
    for (const p of planar) {
      const q = planar.find((o) => o.id !== p.id && o.normal.reduce((s, c, i) => s + c * p.normal[i], 0) < -0.95);
      if (q) [support, load] = [p, q];
      if (support) break;
    }
  }
  return {
    supports: support ? [newSupport([support.id])] : [],
    loads: load ? [newLoad([load.id], direction)] : [],
  };
}

const axisLabel = (n) => {
  const a = n.map(Math.abs);
  const i = a.indexOf(Math.max(...a));
  return (n[i] < 0 ? "-" : "+") + "XYZ"[i];
};

/** Compliance (lower is stiffer) and the share of the part that reads as solid, over the iterations of the latest attempt. */
function Convergence({ history }) {
  const attempt = history.length ? history[history.length - 1].attempt : 0;
  const run = history.filter((e) => e.attempt === attempt);
  if (run.length < 2) return null;
  const W = 300;
  const H = 70;
  const pad = 4;
  const compliance = run.map((e) => e.compliance);
  const lo = Math.min(...compliance);
  const hi = Math.max(...compliance);
  const x = (i) => pad + (i / (run.length - 1)) * (W - 2 * pad);
  const yC = (v) => H - pad - (hi === lo ? 0.5 : (v - lo) / (hi - lo)) * (H - 2 * pad);
  const yS = (v) => H - pad - v * (H - 2 * pad);
  const line = (values, y) => values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  return (
    <figure className="plot">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Optimization progress">
        <path d={line(run.map((e) => e.solid_fraction), yS)} className="plot-solid" />
        <path d={line(compliance, yC)} className="plot-compliance" />
      </svg>
      <figcaption>
        <span className="key compliance" /> compliance (lower is stiffer), <span className="key solid" /> share solid · iteration {run[run.length - 1].iteration}
      </figcaption>
    </figure>
  );
}

export default function App() {
  const [materials, setMaterials] = useState({});
  const [material, setMaterial] = useState("al6061");
  const [file, setFile] = useState(null); // {id, name}
  const [analysis, setAnalysis] = useState(null);
  const [faceData, setFaceData] = useState(null); // {faces, triangle_face}
  const [angle, setAngle] = useState(30);
  const [supports, setSupports] = useState([]);
  const [loads, setLoads] = useState([]);
  const [active, setActive] = useState(null); // {kind: "support" | "load", key}: clicking a face adds it here
  const [hover, setHover] = useState(null);
  const [fieldTarget, setFieldTarget] = useState("optimized"); // which part the stress / displacement view shows
  const [field, setField] = useState(null); // {key, values, deform, stats}
  const [exaggeration, setExaggeration] = useState(1); // times the automatic deformation scale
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
  const hintRef = useRef(null); // the sample being tested, if any

  useEffect(() => {
    getMaterials().then(setMaterials).catch(() => setError("Cannot reach the LightForge server. If you started it yourself, check that it is running."));
    getSamples().then(setSamples).catch(() => {});
  }, []);

  const sample = samples.find((s) => s.id === sampleId);
  const faces = faceData?.faces ?? [];

  const loadFile = useCallback(
    async (f, hint = null) => {
      setError("");
      setBusy(true);
      setJob(null);
      setView("original");
      setActive(null);
      hintRef.current = hint;
      try {
        const up = await uploadFile(f);
        const a = await analyze(up.file_id, material);
        const fd = await getFaces(up.file_id, angle);
        setFile({ id: up.file_id, name: up.filename });
        setAnalysis(a);
        setFaceData(fd);
        const d = placeDefaults(fd.faces, hint);
        setSupports(d.supports);
        setLoads(d.loads);
      } catch (e) {
        setError(e.message);
      } finally {
        setBusy(false);
      }
    },
    [material, angle],
  );

  // re-analyse when the material changes so the mass estimate follows it
  useEffect(() => {
    if (!file) return;
    analyze(file.id, material).then(setAnalysis).catch((e) => setError(e.message));
  }, [material]); // eslint-disable-line react-hooks/exhaustive-deps

  // a different face angle changes what the face ids mean, so the setup starts again from the defaults
  useEffect(() => {
    if (!file) return;
    const t = setTimeout(() => {
      getFaces(file.id, angle)
        .then((fd) => {
          setFaceData(fd);
          const d = placeDefaults(fd.faces, hintRef.current);
          setSupports(d.supports);
          setLoads(d.loads);
          setActive(null);
        })
        .catch((e) => setError(e.message));
    }, 250);
    return () => clearTimeout(t);
  }, [angle]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- supports and loads
  const withoutFace = (items, id) => items.map((it) => ({ ...it, faces: it.faces.filter((f) => f !== id) }));
  const pick = (faceId) => {
    if (!active || faceId == null) return;
    const toggle = (it) => (it.faces.includes(faceId) ? it.faces.filter((f) => f !== faceId) : [...it.faces, faceId]);
    // a face does one job: picking it for one item takes it away from the others
    setSupports((prev) => (active.kind === "support" ? prev.map((s) => (s.key === active.key ? { ...s, faces: toggle(s) } : { ...s, faces: s.faces.filter((f) => f !== faceId) })) : withoutFace(prev, faceId)));
    setLoads((prev) => (active.kind === "load" ? prev.map((l) => (l.key === active.key ? { ...l, faces: toggle(l) } : { ...l, faces: l.faces.filter((f) => f !== faceId) })) : withoutFace(prev, faceId)));
  };
  const addSupport = () => {
    const s = newSupport();
    setSupports((p) => [...p, s]);
    setActive({ kind: "support", key: s.key });
  };
  const addLoad = () => {
    const l = newLoad([], hintRef.current?.direction ?? "into");
    setLoads((p) => [...p, l]);
    setActive({ kind: "load", key: l.key });
  };
  const updateSupport = (key, patch) => setSupports((p) => p.map((s) => (s.key === key ? { ...s, ...patch } : s)));
  const updateLoad = (key, patch) => setLoads((p) => p.map((l) => (l.key === key ? { ...l, ...patch } : l)));
  const remove = (kind, key) => {
    (kind === "support" ? setSupports : setLoads)((p) => p.filter((x) => x.key !== key));
    if (active?.key === key) setActive(null);
  };

  const faceRoles = useMemo(() => {
    const roles = {};
    supports.forEach((s) => s.faces.forEach((f) => (roles[f] = "support")));
    loads.forEach((l) => l.faces.forEach((f) => (roles[f] = "load")));
    return roles;
  }, [supports, loads]);

  // how many voxel elements this resolution needs, and whether the server will take it
  const [estimate, setEstimate] = useState(null);
  useEffect(() => {
    setEstimate(null);
    if (!file || !analysis?.watertight || resolution < 12 || resolution > 48 || iterations < 10 || iterations > 80) return;
    let stale = false;
    const t = setTimeout(() => {
      getEstimate(file.id, resolution, iterations, method).then((e) => !stale && setEstimate(e)).catch(() => {});
    }, 300);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [file, analysis, resolution, iterations, method]);

  // a preset, but never finer than this server will solve for this part
  const presetResolution = (res) => Math.min(res, estimate?.max_resolution ?? res);

  const usedSupports = supports.filter((s) => s.faces.length);
  const usedLoads = loads.filter((l) => l.faces.length && loadAmount(l) !== 0 && !Number.isNaN(loadAmount(l)));
  const tooBig = estimate?.fits === false;
  const ready = analysis?.watertight && usedSupports.length > 0 && usedLoads.length > 0 && !tooBig;
  const running = job && (job.status === "queued" || job.status === "running");

  async function run() {
    setError("");
    setView("live");
    try {
      const { job_id } = await startOptimize({
        file_id: file.id,
        material,
        supports: usedSupports.map((s) => ({ faces: s.faces, fixed: SUPPORT_TYPES[s.type][1] })),
        loads: usedLoads.map((l) => loadPayload(l, faces)),
        face_angle: angle,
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
    if (!job || job.status === "done" || job.status === "error" || job.status === "cancelled") return;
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
  const stopped = job?.status === "cancelled";
  // the design as it is right now (also kept after a stop); once there is a result the live view is over
  const liveUrl = job && job.preview_version > 0 && (running || stopped) ? previewUrl(job.id, job.preview_version) : null;
  useEffect(() => {
    if (done) setView("overlay");
  }, [done?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // stress and displacement of a finished job, fetched when one of those views is opened
  const fieldName = view === "stress" ? "von_mises" : view === "displacement" ? "displacement" : null;
  const fieldKey = done && fieldName ? `${done.id}|${fieldTarget}|${fieldName}` : null;
  useEffect(() => {
    if (!fieldKey || field?.key === fieldKey) return;
    let stale = false;
    Promise.all([
      fetchField(done.id, fieldTarget, fieldName),
      fieldName === "displacement" ? fetchField(done.id, fieldTarget, "deform") : Promise.resolve(null),
    ])
      .then(([a, b]) => !stale && setField({ key: fieldKey, values: a.values, stats: a.stats, deform: b ? b.values : null }))
      .catch((e) => setError(e.message));
    return () => {
      stale = true;
    };
  }, [fieldKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const fieldReady = field && field.key === fieldKey ? field : null;
  const partSize = analysis ? Math.max(...analysis.size) : 1;
  // the deformation is tiny in real units: scale it so the largest movement is a few percent of the part, times the slider
  const autoScale = fieldReady?.deform && fieldReady.stats.max > 0 ? (0.06 * partSize) / fieldReady.stats.max : 0;
  const fieldProp = fieldReady
    ? {
        stlUrl: fieldTarget === "original" ? meshUrl(file.id) : downloadUrl(done.id),
        values: fieldReady.values,
        deform: fieldReady.deform,
        range: fieldReady.stats.p99,
        scale: view === "displacement" ? exaggeration * autoScale : 0,
      }
    : null;
  const stop = async () => {
    try {
      await cancelJob(job.id);
    } catch (e) {
      setError(e.message);
    }
  };
  const mat = materials[material];
  const hovered = hover != null ? faces[hover] : null;
  const faceName = (f) => `Face ${f.id}: ${f.kind === "planar" ? `flat, ${axisLabel(f.normal)} side` : "curved"}, ${fmt(f.area_mm2, 0)} mm²`;

  const faceChips = (item, kind) => (
    <p className="muted chips">
      {item.faces.length ? `Faces ${item.faces.join(", ")}` : active?.key === item.key ? "Click faces on the part, or use the list below" : "No faces yet"}
      {item.faces.length > 0 && active?.key !== item.key && (
        <button className="link" onClick={() => setActive({ kind, key: item.key })}>add or remove</button>
      )}
    </p>
  );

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

        {analysis && faceData && (
          <section>
            <h2>2. Supports and loads</h2>
            <p className="muted">A support holds the part. A load pushes or twists it. Add one, then click faces on the part (flat faces, holes and curves all work), or choose them from the list.</p>
            <div className="row">
              <button onClick={addSupport} disabled={running}><span className="dot fixed" /> + Support</button>
              <button onClick={addLoad} disabled={running}><span className="dot load" /> + Load</button>
            </div>

            {supports.map((s, i) => (
              <div key={s.key} className={`item${active?.key === s.key ? " active" : ""}`}>
                <div className="item-head">
                  <b><span className="dot fixed" /> Support {i + 1}</b>
                  <button className="link" onClick={() => remove("support", s.key)} aria-label={`Remove support ${i + 1}`}>remove</button>
                </div>
                {faceChips(s, "support")}
                <label>
                  Holds
                  <select value={s.type} onChange={(e) => updateSupport(s.key, { type: e.target.value })} disabled={running}>
                    {Object.entries(SUPPORT_TYPES).map(([k, [label]]) => <option key={k} value={k}>{label}</option>)}
                  </select>
                </label>
                {s.type !== "fixed" && <p className="muted">A roller still lets the part turn or slide sideways: keep another support that holds the rest.</p>}
              </div>
            ))}

            {loads.map((l, i) => (
              <div key={l.key} className={`item${active?.key === l.key ? " active" : ""}`}>
                <div className="item-head">
                  <b><span className="dot load" /> Load {i + 1}</b>
                  <button className="link" onClick={() => remove("load", l.key)} aria-label={`Remove load ${i + 1}`}>remove</button>
                </div>
                {faceChips(l, "load")}
                <div className="row">
                  <label>
                    Type
                    <select value={l.kind} onChange={(e) => updateLoad(l.key, { kind: e.target.value, magnitude: e.target.value === "moment" ? 5000 : 500 })} disabled={running}>
                      {Object.entries(LOAD_KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>
                  </label>
                  {l.kind === "pressure" ? (
                    <label>
                      Pressure (MPa)
                      <input type="number" step="0.1" value={l.pressure} onChange={(e) => updateLoad(l.key, { pressure: e.target.value })} disabled={running} />
                    </label>
                  ) : (
                    <label>
                      {l.kind === "moment" ? "Torque (N·mm)" : "Force (N)"}
                      <input type="number" min="1" step={l.kind === "moment" ? 500 : 10} value={l.magnitude} onChange={(e) => updateLoad(l.key, { magnitude: Number(e.target.value) })} disabled={running} />
                    </label>
                  )}
                </div>
                {l.kind !== "pressure" && (
                  <label>
                    {l.kind === "moment" ? "Axis" : "Direction"}
                    <select value={l.direction} onChange={(e) => updateLoad(l.key, { direction: e.target.value })} disabled={running}>
                      {Object.entries(l.kind === "moment" ? TORQUE_DIRECTIONS : DIRECTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>
                  </label>
                )}
                {l.kind === "pressure" && <p className="muted">Positive pressure pushes into the surface.</p>}
              </div>
            ))}

            <label>
              Face detection angle: <b>{angle}°</b>
              <input type="range" min="10" max="60" step="5" value={angle} onChange={(e) => setAngle(Number(e.target.value))} disabled={running} />
            </label>
            <p className="muted">Neighbouring triangles join into one face when their normals differ by less than this. Lower it if faces joined by a fillet should be separate; raise it if a curve comes out in pieces. Changing it restarts the setup.</p>

            <ul className="faces" aria-label="Faces of the part">
              {faces.slice(0, 40).map((f) => (
                <li key={f.id} className={faceRoles[f.id] ? `role-${faceRoles[f.id]}` : ""} onMouseEnter={() => setHover(f.id)} onMouseLeave={() => setHover(null)}>
                  <span>{faceName(f)}</span>
                  <button onClick={() => pick(f.id)} disabled={!active || running} aria-pressed={!!faceRoles[f.id]}>
                    {faceRoles[f.id] ? (faceRoles[f.id] === "support" ? "Support" : "Load") : "Use"}
                  </button>
                </li>
              ))}
            </ul>
            {faces.length > 40 && <p className="muted">Showing the 40 largest of {faces.length} faces; the rest can still be clicked on the part.</p>}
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
            {method === "simp" && (
              <div className="segmented" role="group" aria-label="Speed preset">
                {PRESETS.map(([name, res, its]) => (
                  <button
                    key={name}
                    className={resolution === presetResolution(res) && iterations === its ? "on fixed" : ""}
                    onClick={() => {
                      setResolution(presetResolution(res));
                      setIterations(its);
                    }}
                    disabled={running}
                    title={`${res} voxels, ${its} iterations`}
                  >
                    {name}
                  </button>
                ))}
              </div>
            )}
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
                {!tooBig && estimate.seconds != null && ` Expected time: about ${fmtTime(estimate.seconds)}${method === "simp" ? ` (up to ${fmtTime(estimate.seconds_if_retried)} if the first design is rejected and a gentler one is tried)` : ""}.`}
                {tooBig && ` Too many for this server (limit ${estimate.max_elements.toLocaleString()}): use a resolution of ${estimate.max_resolution} or lower.`}
              </p>
            )}
            {!ready && analysis.watertight && !tooBig && (
              <p className="muted">{usedSupports.length === 0 ? "Add a support with at least one face." : "Add a load with at least one face and a non-zero value."}</p>
            )}
            <button className="primary" onClick={run} disabled={!ready || running}>{running ? "Working…" : "Make it lighter"}</button>
            {running && (
              <>
                <div className="progress" role="progressbar" aria-valuenow={Math.round(job.fraction * 100)}>
                  <div style={{ width: `${Math.max(4, job.fraction * 100)}%` }} />
                  <span>{job.message}</span>
                </div>
                <Convergence history={job.history ?? []} />
                <button className="secondary" onClick={stop}>Stop</button>
              </>
            )}
            {stopped && <div className="banner warn">Stopped. The view shows the design as it was; no result was produced.</div>}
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
            <p className="muted">Design aid, not engineering certification: linear-elastic, one static load case, stair-stepped voxel geometry. Verify critical parts with a full FEA before use.</p>
          </section>
        )}
      </aside>

      <main className="stage">
        {analysis && faceData ? (
          <>
            <div className="toolbar" role="radiogroup" aria-label="View">
              {[["original", "Original"], ["live", "Live"], ["overlay", "Overlay"], ["optimized", "Optimized"], ["stress", "Stress"], ["displacement", "Displacement"]].map(([k, label]) => (
                <button
                  key={k}
                  className={view === k ? "on" : ""}
                  onClick={() => setView(k)}
                  disabled={k === "live" ? !liveUrl : k !== "original" && !done}
                  role="radio"
                  aria-checked={view === k}
                >
                  {label}
                </button>
              ))}
            </div>
            {(view === "stress" || view === "displacement") && done && (
              <div className="field-panel">
                <div className="segmented" role="radiogroup" aria-label="Part shown">
                  {[["optimized", "Optimized"], ["original", "Original"]].map(([k, label]) => (
                    <button key={k} className={fieldTarget === k ? "on fixed" : ""} onClick={() => setFieldTarget(k)} role="radio" aria-checked={fieldTarget === k}>{label}</button>
                  ))}
                </div>
                <div className="legend" style={{ background: GRADIENT_CSS }} aria-hidden="true" />
                <div className="legend-labels">
                  <span>0</span>
                  <span>{fieldReady ? `${fmt(fieldReady.stats.p99, view === "stress" ? 0 : 4)} ${view === "stress" ? "MPa" : "mm"} or more` : "…"}</span>
                </div>
                <p className="muted">
                  {view === "stress"
                    ? `Von Mises stress, coloured up to its 99th percentile${fieldReady ? ` (peak ${fmt(fieldReady.stats.max, 0)} MPa, yield ${fmt(mat?.yield_strength / 1e6, 0)} MPa)` : ""}. Voxel-level, so peaks next to supports and loads are rough.`
                    : `Displacement, drawn exaggerated ×${fmt(exaggeration * (autoScale || 0), 0)} so it can be seen.`}
                </p>
                {view === "displacement" && (
                  <label>
                    Exaggeration
                    <input type="range" min="0" max="3" step="0.1" value={exaggeration} onChange={(e) => setExaggeration(Number(e.target.value))} />
                  </label>
                )}
              </div>
            )}
            {hovered && <div className="hover-info">{faceName(hovered)}{active ? " · click to add or remove" : ""}</div>}
            <Viewer
              key={file.id}
              analysis={analysis}
              faceData={faceData}
              faceRoles={faceRoles}
              hover={hover}
              onHover={setHover}
              onPick={pick}
              picking={!!active && !running}
              originalUrl={meshUrl(file.id)}
              optimizedUrl={done ? downloadUrl(done.id) : null}
              liveUrl={liveUrl}
              field={fieldProp}
              view={view}
            />
          </>
        ) : (
          <div className="empty">
            <h2>No part yet</h2>
            <p>Upload an STL or OBJ (millimetres), or try a sample shape, to see it here.</p>
          </div>
        )}
      </main>
    </div>
  );
}
