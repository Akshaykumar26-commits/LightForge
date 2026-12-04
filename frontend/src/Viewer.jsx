import { Suspense, useEffect, useMemo, useState } from "react";
import { Canvas, useLoader, useThree } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import { BufferAttribute, Vector3 } from "three";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import { colormap } from "./colormap.js";

// per-triangle colours (0..1 RGB) for faces by what they are used for
const FACE_COLORS = {
  support: [0.23, 0.51, 0.96],
  load: [0.98, 0.45, 0.09],
  free: [0.8, 0.84, 0.88],
  hover: [0.99, 0.88, 0.28],
};

/** A static, non-pickable mesh (the optimized part, or a ghost of the original). */
function Part({ url, color, opacity = 1 }) {
  const geometry = useLoader(STLLoader, url);
  const geo = useMemo(() => {
    const g = geometry.clone();
    g.computeVertexNormals();
    return g;
  }, [geometry]);
  return (
    <mesh geometry={geo}>
      <meshStandardMaterial
        key={opacity < 1 ? "ghost" : "solid"}
        color={color}
        transparent={opacity < 1}
        opacity={opacity}
        roughness={0.55}
        metalness={0.1}
        depthWrite={opacity >= 1}
      />
    </mesh>
  );
}

/**
 * A part coloured by a result field (one value per STL corner), optionally pushed out of shape by the
 * displacement (`deform`: xyz per corner, mm) times `scale`.
 */
function FieldPart({ url, values, deform, range, scale }) {
  const geometry = useLoader(STLLoader, url);
  const geo = useMemo(() => {
    const g = geometry.clone();
    g.computeVertexNormals();
    g.setAttribute("color", new BufferAttribute(new Float32Array(g.attributes.position.count * 3).fill(0.8), 3));
    g.userData.base = g.attributes.position.array.slice();
    return g;
  }, [geometry]);

  useEffect(() => {
    const attr = geo.attributes.color;
    if (values.length !== attr.count) return; // a field of another mesh, still on its way out
    for (let i = 0; i < attr.count; i++) {
      const [r, g, b] = colormap(range > 0 ? values[i] / range : 0);
      attr.setXYZ(i, r, g, b);
    }
    attr.needsUpdate = true;
  }, [geo, values, range]);

  useEffect(() => {
    const pos = geo.attributes.position;
    const base = geo.userData.base;
    for (let i = 0; i < base.length; i++) pos.array[i] = base[i] + (deform && scale ? deform[i] * scale : 0);
    pos.needsUpdate = true;
    geo.computeBoundingSphere();
  }, [geo, deform, scale]);

  return (
    <mesh geometry={geo}>
      <meshStandardMaterial color="#ffffff" vertexColors roughness={0.6} metalness={0.05} />
    </mesh>
  );
}

/**
 * The design while it is still being optimized. Each new preview is fetched and parsed on the side, and only
 * swapped in when it is ready, so the part never flashes empty between updates.
 */
function LivePart({ url }) {
  const [geo, setGeo] = useState(null);
  useEffect(() => {
    let stale = false;
    fetch(url)
      .then((r) => (r.ok ? r.arrayBuffer() : Promise.reject(new Error("no preview"))))
      .then((buffer) => {
        if (stale) return;
        const g = new STLLoader().parse(buffer);
        g.computeVertexNormals();
        setGeo((old) => {
          old?.dispose();
          return g;
        });
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [url]);
  if (!geo) return null;
  return (
    <mesh geometry={geo}>
      <meshStandardMaterial color="#22c55e" roughness={0.55} metalness={0.1} />
    </mesh>
  );
}

/**
 * The original part, coloured per face: supports blue, loads orange, the face under the pointer yellow.
 * The STL is not indexed, so three.js's `faceIndex` is the triangle number, which `triangle_face` (from
 * /faces, same order as /mesh) maps to a face id.
 */
function PickablePart({ url, faceData, faceRoles, hover, onHover, onPick, pickable, opacity = 1 }) {
  const geometry = useLoader(STLLoader, url);
  const triangleFace = faceData.triangle_face;
  const geo = useMemo(() => {
    const g = geometry.clone();
    g.computeVertexNormals();
    g.setAttribute("color", new BufferAttribute(new Float32Array(g.attributes.position.count * 3).fill(0.8), 3));
    return g;
  }, [geometry]);

  useEffect(() => {
    const attr = geo.attributes.color;
    const triangles = geo.attributes.position.count / 3;
    for (let t = 0; t < triangles; t++) {
      const face = triangleFace[t];
      const c = face === hover ? FACE_COLORS.hover : FACE_COLORS[faceRoles[face] ?? "free"];
      for (let v = 0; v < 3; v++) attr.setXYZ(3 * t + v, c[0], c[1], c[2]);
    }
    attr.needsUpdate = true;
  }, [geo, triangleFace, faceRoles, hover]);

  useEffect(() => {
    document.body.style.cursor = pickable && hover != null ? "pointer" : "";
    return () => {
      document.body.style.cursor = "";
    };
  }, [pickable, hover]);

  return (
    <mesh
      geometry={geo}
      onPointerMove={pickable ? (e) => (e.stopPropagation(), onHover(triangleFace[e.faceIndex] ?? null)) : undefined}
      onPointerOut={pickable ? () => onHover(null) : undefined}
      onClick={
        pickable
          ? (e) => {
              if (e.delta > 5) return; // that was an orbit drag, not a click
              e.stopPropagation();
              onPick(triangleFace[e.faceIndex]);
            }
          : undefined
      }
    >
      <meshStandardMaterial
        key={opacity < 1 ? "ghost" : "solid"} // three.js does not recompile a material when `transparent` flips
        color="#ffffff"
        vertexColors
        transparent={opacity < 1}
        opacity={opacity}
        roughness={0.55}
        metalness={0.1}
        depthWrite={opacity >= 1}
      />
    </mesh>
  );
}

/** Frame the part: pick a distance so the bounding sphere fits both the vertical and horizontal field of view. */
function CameraRig({ center, radius }) {
  const camera = useThree((s) => s.camera);
  const { width, height } = useThree((s) => s.size);
  useEffect(() => {
    const vFov = (camera.fov * Math.PI) / 180;
    const hFov = 2 * Math.atan(Math.tan(vFov / 2) * (width / height));
    const dist = (radius / Math.sin(Math.min(vFov, hFov) / 2)) * 1.1;
    const dir = new Vector3(0.55, -0.75, 0.45).normalize();
    camera.position.copy(new Vector3(...center).add(dir.multiplyScalar(dist)));
    camera.lookAt(...center);
    camera.updateProjectionMatrix();
    // re-frame only when the part changes, not on every resize, so user orbiting is kept
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [center[0], center[1], center[2], radius]);
  return null;
}

/**
 * view: "original" | "optimized" | "overlay"
 * Z is up (CAD convention), so the camera's up vector is set accordingly.
 */
export default function Viewer({
  analysis,
  faceData,
  faceRoles,
  hover,
  onHover,
  onPick,
  picking,
  originalUrl,
  optimizedUrl,
  liveUrl,
  field,
  view,
}) {
  const { center, size, radius } = useMemo(() => {
    const lo = analysis.bbox_min;
    const hi = analysis.bbox_max;
    return {
      center: lo.map((v, i) => (v + hi[i]) / 2),
      size: Math.max(...analysis.size),
      radius: 0.5 * Math.hypot(...analysis.size),
    };
    // bbox_min/bbox_max are stable per file; the analysis object is replaced when the material changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [analysis.bbox_min.join(), analysis.bbox_max.join()]);

  const showField = (view === "stress" || view === "displacement") && !!field;
  const live = !showField && view === "live" && !!liveUrl;
  const showOriginal = !showField && (live || view !== "optimized" || !optimizedUrl);
  const showOptimized = !showField && !live && optimizedUrl && view !== "original";
  const ghost = live || (showOptimized && view === "overlay");

  return (
    <Canvas camera={{ up: [0, 0, 1], fov: 40, near: size / 100, far: size * 50 }} dpr={[1, 2]}>
      <CameraRig center={center} radius={radius} />
      <ambientLight intensity={0.7} />
      <directionalLight position={[size, -size, size * 2]} intensity={1.6} />
      <directionalLight position={[-size, size, -size]} intensity={0.5} />
      <Suspense fallback={null}>
        {showOriginal && (
          <PickablePart
            url={originalUrl}
            faceData={faceData}
            faceRoles={faceRoles}
            hover={hover}
            onHover={onHover}
            onPick={onPick}
            pickable={picking && !ghost}
            opacity={ghost ? 0.18 : 1}
          />
        )}
        {showOptimized && <Part url={optimizedUrl} color="#22c55e" />}
        {live && <LivePart url={liveUrl} />}
        {showField && <FieldPart url={field.stlUrl} values={field.values} deform={field.deform} range={field.range} scale={field.scale} />}
      </Suspense>
      <gridHelper args={[size * 3, 12, "#64748b", "#334155"]} position={[center[0], center[1], analysis.bbox_min[2] - size * 0.01]} rotation={[Math.PI / 2, 0, 0]} />
      <OrbitControls makeDefault target={center} enableDamping />
    </Canvas>
  );
}
