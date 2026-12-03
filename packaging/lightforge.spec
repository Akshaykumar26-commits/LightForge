# PyInstaller recipe for LightForge.exe (one folder, not one file: starts faster and trips antivirus less).
# Run through packaging/build.ps1; the web UI must be built first (LIGHTFORGE_WEB_DIST points at it).
import os

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
WEB = os.environ.get("LIGHTFORGE_WEB_DIST") or os.path.join(ROOT, "frontend", "dist")
if not os.path.isfile(os.path.join(WEB, "index.html")):
    raise SystemExit(f"Build the web UI first: {WEB}/index.html not found")

datas = [(WEB, "static")]
binaries = []
hiddenimports = []

# packages with compiled parts or data files that static analysis misses
for package in ("pyamg", "manifold3d", "rtree"):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h
datas += collect_data_files("trimesh")
hiddenimports += collect_submodules("uvicorn") + collect_submodules("skimage.measure") + ["networkx"]

a = Analysis(
    [os.path.join(ROOT, "backend", "launcher.py")],
    pathex=[os.path.join(ROOT, "backend")],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PIL.ImageTk", "pandas", "sphinx"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="LightForge", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="LightForge")
