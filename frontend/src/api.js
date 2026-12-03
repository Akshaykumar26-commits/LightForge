export const API = import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8000";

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

export const meshUrl = (fileId) => `${API}/mesh/${fileId}`;
export const downloadUrl = (jobId) => `${API}/download/${jobId}`;

/** A 60x30x30 mm block as ASCII STL, so people can try the app without a file. */
export function sampleBlockFile() {
  const [x, y, z] = [60, 30, 30];
  const v = [
    [0, 0, 0], [x, 0, 0], [x, y, 0], [0, y, 0],
    [0, 0, z], [x, 0, z], [x, y, z], [0, y, z],
  ];
  // quads as two triangles each, counter-clockwise seen from outside
  const quads = [
    [0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [2, 3, 7, 6], [1, 2, 6, 5], [3, 0, 4, 7],
  ];
  const sub = (a, b) => a.map((c, i) => c - b[i]);
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  let out = "solid block\n";
  for (const [a, b, c, d] of quads) {
    for (const tri of [[a, b, c], [a, c, d]]) {
      const [p, q, r] = tri.map((i) => v[i]);
      const n = cross(sub(q, p), sub(r, p));
      const len = Math.hypot(...n) || 1;
      out += ` facet normal ${n.map((c) => c / len).join(" ")}\n  outer loop\n`;
      for (const pt of [p, q, r]) out += `   vertex ${pt.join(" ")}\n`;
      out += "  endloop\n endfacet\n";
    }
  }
  out += "endsolid block\n";
  return new File([out], "sample_block.stl", { type: "model/stl" });
}
