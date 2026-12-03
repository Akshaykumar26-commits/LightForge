"""Desktop launcher: starts LightForge on this computer and opens it in the browser.

This is the entry point of the packaged Windows app (LightForge.exe). It also works from source:

    backend/.venv/Scripts/python backend/launcher.py

Everything runs locally; nothing is sent over the internet. Close the console window to quit.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import socket
import sys
import threading
import traceback
import urllib.request
import webbrowser
from pathlib import Path

PREFERRED_PORT = 8765


def bundle_dir() -> Path | None:
    """Folder holding the built web UI: inside the PyInstaller bundle, or frontend/dist when run from source."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "static"
    dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    return dist if dist.is_dir() else None


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "LightForge" / "data" if base else Path.home() / ".lightforge" / "data"


def is_lightforge(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as r:
            return json.load(r).get("status") == "ok" and r.headers.get("x-service") == "lightforge"
    except Exception:
        return False


def free_port(preferred: int) -> int:
    """`preferred` if it is free, else any free port (0 asks the operating system)."""
    for candidate in ([preferred] if preferred else []) + [0]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", candidate))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free network port on this computer")


def configure_environment() -> None:
    """Local settings, applied before the app module is imported. A user's own variables win."""
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    defaults = {
        "LIGHTFORGE_DATA_DIR": str(d),
        # one person on their own computer: none of the public-server protections are wanted
        "LIGHTFORGE_UPLOADS_PER_HOUR": "0",
        "LIGHTFORGE_JOBS_PER_HOUR": "0",
        "LIGHTFORGE_MAX_PENDING": "50",
        "LIGHTFORGE_TRUSTED_PROXIES": "0",
        "LIGHTFORGE_MAX_UPLOAD_MB": "200",
        "LIGHTFORGE_RETENTION_HOURS": "48",
    }
    web = bundle_dir()
    if web is not None:
        defaults["LIGHTFORGE_STATIC_DIR"] = str(web)
    for key, value in defaults.items():
        os.environ.setdefault(key, value)


def open_browser_when_ready(port: int) -> None:
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):  # up to ~20 s for the first start
        if is_lightforge(port):
            print(f"Opening {url} in your browser ...", flush=True)
            webbrowser.open(url)
            return
        threading.Event().wait(0.2)
    print("The server did not answer in time; open the address above by hand.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run LightForge on this computer.")
    parser.add_argument("--port", type=int, default=PREFERRED_PORT, help="port to listen on (0 = any free port)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    args = parser.parse_args()

    if args.port and is_lightforge(args.port):
        print(f"LightForge is already running at http://127.0.0.1:{args.port}", flush=True)
        if not args.no_browser:
            webbrowser.open(f"http://127.0.0.1:{args.port}")
        return 0

    port = free_port(args.port)
    configure_environment()
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleTitleW("LightForge (close this window to quit)")
        except Exception:
            pass

    import uvicorn

    from app import __version__
    from app.main import app

    print(f"LightForge {__version__} is running at http://127.0.0.1:{port}", flush=True)
    print("Everything runs on this computer. Close this window to quit.", flush=True)
    if not args.no_browser:
        threading.Thread(target=open_browser_when_ready, args=(port,), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        code = main()
    except KeyboardInterrupt:
        code = 0
    except Exception:
        traceback.print_exc()
        if getattr(sys, "frozen", False) and sys.stdin and sys.stdin.isatty():
            input("\nLightForge could not start. Press Enter to close this window.")
        code = 1
    sys.exit(code)
