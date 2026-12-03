import { Suspense, useMemo } from "react";
import { useEffect } from "react";
import { Canvas, useLoader, useThree } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import { Vector3 } from "three";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";

const COLORS = { fixed: "#3b82f6", load: "#f97316", free: "#94a3b8" };

function Part({ url, color, opacity = 1, wireframe = false }) {
  const geometry = useLoader(STLLoader, url);
  const geo = useMemo(() => {
    const g = geometry.clone();
    g.computeVertexNormals();
    return g;
  }, [geometry]);
  return (
    <mesh geometry={geo}>
      <meshStandardMaterial
        color={color}
        transparent={opacity < 1}
        opacity={opacity}
        wireframe={wireframe}
        roughness={0.55}
        metalness={0.1}
        depthWrite={opacity >= 1}
      />
    </mesh>
  );
}

function FaceMarker({ face, role, size, onPick }) {
  const r = size * 0.035;
  const color = COLORS[role ?? "free"];
  const [nx, ny, nz] = face.normal;
  const tip = [face.center[0] + nx * size * 0.12, face.center[1] + ny * size * 0.12, face.center[2] + nz * size * 0.12];
  return (
    <group>
      <mesh
        position={face.center}
        onClick={(e) => {
          e.stopPropagation();
          onPick(face.index);
        }}
        onPointerOver={() => (document.body.style.cursor = "pointer")}
        onPointerOut={() => (document.body.style.cursor = "")}
      >
        <sphereGeometry args={[role ? r * 1.4 : r, 20, 20]} />
        <meshBasicMaterial color={color} depthTest={false} transparent opacity={role ? 1 : 0.8} />
      </mesh>
      <line>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" count={2} array={new Float32Array([...face.center, ...tip])} itemSize={3} />
        </bufferGeometry>
        <lineBasicMaterial color={color} depthTest={false} />
      </line>
    </group>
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
export default function Viewer({ analysis, originalUrl, optimizedUrl, view, roles, onPick }) {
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

  const showOriginal = view !== "optimized" || !optimizedUrl;
  const showOptimized = optimizedUrl && view !== "original";
  const showMarkers = view !== "optimized" || !optimizedUrl;

  return (
    <Canvas camera={{ up: [0, 0, 1], fov: 40, near: size / 100, far: size * 50 }} dpr={[1, 2]}>
      <CameraRig center={center} radius={radius} />
      <ambientLight intensity={0.7} />
      <directionalLight position={[size, -size, size * 2]} intensity={1.6} />
      <directionalLight position={[-size, size, -size]} intensity={0.5} />
      <Suspense fallback={null}>
        {showOriginal && (
          <Part
            url={originalUrl}
            color={showOptimized && view === "overlay" ? "#94a3b8" : "#cbd5e1"}
            opacity={showOptimized && view === "overlay" ? 0.18 : 1}
          />
        )}
        {showOptimized && <Part url={optimizedUrl} color="#22c55e" />}
      </Suspense>
      {showMarkers &&
        analysis.flat_faces.map((f) => (
          <FaceMarker
            key={f.index}
            face={f}
            size={size}
            role={roles.fixed === f.index ? "fixed" : roles.load === f.index ? "load" : null}
            onPick={onPick}
          />
        ))}
      <gridHelper args={[size * 3, 12, "#64748b", "#334155"]} position={[center[0], center[1], analysis.bbox_min[2] - size * 0.01]} rotation={[Math.PI / 2, 0, 0]} />
      <OrbitControls makeDefault target={center} enableDamping />
    </Canvas>
  );
}
