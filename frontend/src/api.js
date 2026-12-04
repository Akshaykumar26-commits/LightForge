// `npm run dev` talks to the backend on port 8000. Any production build calls the server it was loaded from
// (the desktop app, the Docker image), unless VITE_API_URL names another one. This has to hold even where an
// empty environment variable cannot be set (PowerShell deletes it), so it is decided here, not in the build script.
export const API = import.meta.env.VITE_API_URL ?? (import.meta.env.DEV ? "http://127.0.0.1:8000" : "");

async function json(res) {
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep statusText */
    }
    throw new Error(detail);
  }
  return res.json();
}

export async function uploadFile(file) {
  const form = new FormData();
  form.append("file", file);
  return json(await fetch(`${API}/upload`, { method: "POST", body: form }));
}

export const analyze = (id, material) =>
  fetch(`${API}/analyze/${id}?material=${encodeURIComponent(material)}`).then(json);

export const getMaterials = () => fetch(`${API}/materials`).then(json);

export const startOptimize = (body) =>
  fetch(`${API}/optimize`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then(json);

export const getJob = (id) => fetch(`${API}/jobs/${id}`).then(json);

export const previewUrl = (id, version) => `${API}/jobs/${id}/preview?v=${version}`;

/** Stress (MPa), displacement (mm) or displacement vectors on a result's surface: one float per STL corner. */
export async function fetchField(jobId, target, name) {
  const res = await fetch(`${API}/jobs/${jobId}/field?target=${target}&name=${name}`);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* keep statusText */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  const header = (k) => Number(res.headers.get(k));
  return {
    values: new Float32Array(await res.arrayBuffer()),
    stats: { min: header("X-Min"), p99: header("X-P99"), max: header("X-Max") },
  };
}

export const cancelJob = (id) => fetch(`${API}/jobs/${id}/cancel`, { method: "POST" }).then(json);

export const meshUrl = (fileId) => `${API}/mesh/${fileId}`;
export const downloadUrl = (jobId) => `${API}/download/${jobId}`;

/** Built-in sample parts, each with a suggested fixed face, load face and force direction. */
export const getSamples = () => fetch(`${API}/samples`).then(json);

export const getFaces = (fileId, angle) => fetch(`${API}/faces/${fileId}?angle=${angle}`).then(json);

export const getEstimate = (fileId, resolution, iterations, method) =>
  fetch(`${API}/estimate/${fileId}?resolution=${resolution}&iterations=${iterations}&method=${method}`).then(json);

/** Download a sample as a File so it goes through the same upload path as a user's own part. */
export async function fetchSample(id) {
  const res = await fetch(`${API}/samples/${encodeURIComponent(id)}`);
  if (!res.ok) throw new Error("could not load the sample");
  return new File([await res.blob()], `${id}.stl`, { type: "model/stl" });
}
