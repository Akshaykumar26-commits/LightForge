import os

import pytest

from app.limits import RateLimiter, client_ip, remove_older_than


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_rate_limiter_allows_limit_then_blocks_then_recovers():
    clock = Clock()
    rl = RateLimiter(3, 60.0, clock)
    assert [rl.check("a") for _ in range(3)] == [0.0, 0.0, 0.0]
    wait = rl.check("a")
    assert 0 < wait <= 60.0
    assert rl.check("b") == 0.0  # other clients are independent
    clock.t += 61
    assert rl.check("a") == 0.0  # the window has passed


def test_rate_limiter_blocked_calls_do_not_extend_the_block():
    clock = Clock()
    rl = RateLimiter(1, 60.0, clock)
    assert rl.check("a") == 0.0
    for _ in range(5):
        clock.t += 10
        assert rl.check("a") > 0
    clock.t += 11  # 61 s after the one allowed call, however often it was retried
    assert rl.check("a") == 0.0


def test_rate_limiter_zero_disables_and_forgets_idle_keys():
    rl = RateLimiter(0, 60.0)
    assert all(rl.check("a") == 0.0 for _ in range(100))
    clock = Clock()
    rl = RateLimiter(1, 60.0, clock)
    for i in range(10_005):
        rl.check(f"ip{i}")
    clock.t += 120
    rl.check("fresh")
    assert len(rl._hits) < 100


def test_client_ip_uses_only_entries_added_by_trusted_proxies():
    assert client_ip("10.0.0.1", "1.2.3.4", 0) == "10.0.0.1"  # no proxy: headers are not believed
    assert client_ip("10.0.0.1", "1.2.3.4", 1) == "1.2.3.4"
    # a forged leftmost entry is ignored: the proxy appended 5.6.7.8
    assert client_ip("10.0.0.1", "9.9.9.9, 5.6.7.8", 1) == "5.6.7.8"
    assert client_ip("10.0.0.1", "9.9.9.9, 5.6.7.8, 10.1.1.1", 2) == "5.6.7.8"
    assert client_ip("10.0.0.1", None, 1) == "10.0.0.1"
    assert client_ip(None, None, 0) == "unknown"
    assert client_ip("10.0.0.1", "1.2.3.4", 3) == "10.0.0.1"  # fewer entries than proxies: do not trust


def test_remove_older_than_deletes_only_old_files(tmp_path):
    old, new = tmp_path / "old.stl", tmp_path / "new.stl"
    old.write_text("x")
    new.write_text("x")
    os_time = 10_000.0
    os.utime(old, (os_time - 7200, os_time - 7200))
    os.utime(new, (os_time - 60, os_time - 60))
    assert remove_older_than([tmp_path, tmp_path / "missing"], 3600, now=os_time) == 1
    assert not old.exists() and new.exists()
