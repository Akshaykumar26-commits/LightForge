import socket
import threading
import time

import pytest
import uvicorn

import launcher


def test_free_port_prefers_the_requested_port_and_falls_back_when_busy():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free = probe.getsockname()[1]
    probe.close()
    assert launcher.free_port(free) == free

    busy = socket.socket()
    busy.bind(("127.0.0.1", 0))
    busy.listen()
    taken = busy.getsockname()[1]
    try:
        other = launcher.free_port(taken)
        assert other != taken and other > 0
    finally:
        busy.close()
    assert launcher.free_port(0) > 0


def test_configure_environment_sets_local_defaults_and_respects_the_users_own(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("LIGHTFORGE_MAX_PENDING", "7")  # a user's own value must win
    for key in ("LIGHTFORGE_DATA_DIR", "LIGHTFORGE_UPLOADS_PER_HOUR", "LIGHTFORGE_JOBS_PER_HOUR", "LIGHTFORGE_STATIC_DIR"):
        monkeypatch.delenv(key, raising=False)
    launcher.configure_environment()
    import os

    assert os.environ["LIGHTFORGE_DATA_DIR"] == str(tmp_path / "LightForge" / "data")
    assert (tmp_path / "LightForge" / "data").is_dir()
    assert os.environ["LIGHTFORGE_UPLOADS_PER_HOUR"] == "0"  # no public-server limits on a personal computer
    assert os.environ["LIGHTFORGE_JOBS_PER_HOUR"] == "0"
    assert os.environ["LIGHTFORGE_MAX_PENDING"] == "7"


def test_is_lightforge_recognises_only_a_real_server():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    assert launcher.is_lightforge(port, timeout=0.3) is False  # nothing listening

    from app.main import app

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(50):
            if launcher.is_lightforge(port, timeout=0.3):
                break
            time.sleep(0.1)
        else:
            pytest.fail("the server never identified itself as LightForge")
    finally:
        server.should_exit = True
        thread.join(timeout=10)
