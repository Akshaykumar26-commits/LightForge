"""Smoke test of a built LightForge: start it, run a real optimization over HTTP, check the answer.

    python packaging/smoke_test.py C:\\LightForge-build\\dist\\LightForge\\LightForge.exe

Uses only the standard library. The app is started with its data folder in a temporary directory, so
the test leaves nothing behind and does not touch your own LightForge data. Exit code 0 = pass.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid


def call(url: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, dict(r.headers), r.read()


def get_json(url: str):
    return json.loads(call(url)[2])


def multipart(filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def check(ok: bool, message: str) -> None:
    print(("PASS  " if ok else "FAIL  ") + message, flush=True)
    if not ok:
        raise SystemExit(1)


def main(exe: str) -> None:
    home = tempfile.mkdtemp(prefix="lightforge-smoke-")
    env = {**os.environ, "LOCALAPPDATA": home}
    proc = subprocess.Popen(
        [exe, "--no-browser", "--port", "0"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env
    )
    lines: list[str] = []
    url_found = threading.Event()
    base = {"url": ""}

    def read_output() -> None:
        for line in proc.stdout:  # type: ignore[union-attr]
            lines.append(line.rstrip())
            m = re.search(r"running at (http://\S+)", line)
            if m:
                base["url"] = m.group(1)
                url_found.set()

    threading.Thread(target=read_output, daemon=True).start()
    try:
        check(url_found.wait(90), "the app printed its address within 90 s")
        url = base["url"]
        for _ in range(60):
            try:
                status, headers, body = call(url + "/health")
                break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.5)
        else:
            check(False, "the server answers /health")
        check(json.loads(body)["status"] == "ok" and headers.get("x-service") == "lightforge", "/health identifies LightForge")

        page = call(url + "/")[2].decode()
        check('id="root"' in page, "the web UI is served at /")
        asset = re.search(r'src="(/assets/[^"]+\.js)"', page)
        script = call(url + asset.group(1))[2] if asset else b""
        check(len(script) > 100_000, "the UI script is bundled and loads")
        # the UI must call the server it came from, not the developer's port 8000
        check(b"127.0.0.1:8000" not in script, "the UI does not point at the development server")

        samples = get_json(url + "/samples")
        check(len(samples) == 6, f"six sample parts are available ({len(samples)})")
        stl = call(url + "/samples/block")[2]
        check(len(stl) > 500, "a sample STL downloads")

        body, ctype = multipart("block.stl", stl)
        file_id = json.loads(call(url + "/upload", body, {"Content-Type": ctype})[2])["file_id"]
        analysis = get_json(f"{url}/analyze/{file_id}?material=al6061")
        check(analysis["watertight"], "the uploaded part is analysed as watertight")
        by_x = {round(f["normal"][0]): f["index"] for f in analysis["flat_faces"] if abs(f["normal"][0]) > 0.9}
        check({-1, 1} <= set(by_x), "the two end faces are found")

        job = json.loads(
            call(
                url + "/optimize",
                json.dumps(
                    {
                        "file_id": file_id,
                        "material": "al6061",
                        "fixed_facet": by_x[-1],
                        "load_facet": by_x[1],
                        "force": [0, 0, -500],
                        "method": "simp",
                        "resolution": 16,
                        "simp_iterations": 10,
                        "target_mass_reduction": 0.4,
                    }
                ).encode(),
                {"Content-Type": "application/json"},
            )[2]
        )["job_id"]
        t0 = time.time()
        while time.time() - t0 < 180:
            state = get_json(f"{url}/jobs/{job}")
            if state["status"] in ("done", "error"):
                break
            time.sleep(1)
        check(state["status"] == "done", f"topology optimization finished ({state.get('error') or 'no error'})")
        report = state["report"]
        check(25 < report["mass_reduction_pct"] < 60, f"mass reduced by {report['mass_reduction_pct']:.0f}%")
        check(report["optimized"]["safety_factor"] > 1.0, f"safety factor {report['optimized']['safety_factor']:.1f}")
        result = call(f"{url}/download/{job}")[2]
        check(len(result) > 1000, f"optimized STL downloaded ({len(result):,} bytes)")
        print("\nALL CHECKS PASSED", flush=True)
    except BaseException:
        print("\n--- app output ---\n" + "\n".join(lines[-40:]), flush=True)
        raise
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
