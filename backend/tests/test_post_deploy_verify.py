"""Read-only post-deploy verification (audit #7).

``scripts/post_deploy_verify.py`` issues GET requests only and checks:

* ``/health`` is 200, ``status`` ok, paper execution, real trading disabled, and
  ``git_sha`` matches ``--expected-sha`` when given;
* ``/health/deep`` is 200 with ``status`` ok;
* ``/health/paper-worker`` reports ``fresh``;
* the frontend ``/login`` returns 200.

Exit 0 when every check passes, 1 otherwise.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "post_deploy_verify.py"
API = "https://api.example.test"
FRONT = "https://app.example.test"
SHA = "58b07900abcdef1234567890abcdef1234567890"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("post_deploy_verify", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _healthy() -> dict[str, tuple[int, bytes]]:
    return {
        f"{API}/health": (
            200,
            json.dumps(
                {
                    "status": "ok",
                    "execution_mode": "paper",
                    "real_trading_enabled": False,
                    "git_sha": SHA,
                }
            ).encode(),
        ),
        f"{API}/health/deep": (200, json.dumps({"status": "ok", "failing": []}).encode()),
        f"{API}/health/paper-worker": (200, json.dumps({"status": "fresh"}).encode()),
        f"{FRONT}/login": (200, b"<html>login</html>"),
    }


class FakeHttp:
    def __init__(self, responses: dict[str, tuple[int, bytes]]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str]] = []

    def __call__(self, method: str, url: str, timeout: float) -> tuple[int, bytes]:
        self.calls.append((method, url))
        if url not in self.responses:
            raise OSError(f"connection refused: {url}")
        return self.responses[url]


def _run(mod: Any, http: FakeHttp, *extra: str) -> int:
    return mod.main(
        ["--api-url", API, "--frontend-url", FRONT, *extra], fetch=http, sleep=lambda _s: None
    )


def test_all_healthy_passes_with_get_only(capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load()
    http = FakeHttp(_healthy())
    assert _run(mod, http, "--expected-sha", "58b07900") == 0
    assert {m for m, _ in http.calls} == {"GET"}
    assert [u for _, u in http.calls] == [
        f"{API}/health",
        f"{API}/health/deep",
        f"{API}/health/paper-worker",
        f"{FRONT}/login",
    ]
    assert "PASS" in capsys.readouterr().out


def test_git_sha_mismatch_fails(capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load()
    assert _run(mod, FakeHttp(_healthy()), "--expected-sha", "deadbeef") == 1
    assert "git_sha" in capsys.readouterr().out


def test_unknown_git_sha_fails_when_expected() -> None:
    mod = _load()
    responses = _healthy()
    body = json.loads(responses[f"{API}/health"][1])
    body["git_sha"] = None
    responses[f"{API}/health"] = (200, json.dumps(body).encode())
    assert _run(mod, FakeHttp(responses), "--expected-sha", SHA) == 1


def test_real_trading_enabled_fails() -> None:
    mod = _load()
    responses = _healthy()
    body = json.loads(responses[f"{API}/health"][1])
    body["real_trading_enabled"] = True
    responses[f"{API}/health"] = (200, json.dumps(body).encode())
    assert _run(mod, FakeHttp(responses)) == 1


def test_deep_health_503_fails() -> None:
    mod = _load()
    responses = _healthy()
    responses[f"{API}/health/deep"] = (
        503,
        json.dumps({"status": "failing", "failing": ["worker_heartbeat"]}).encode(),
    )
    assert _run(mod, FakeHttp(responses)) == 1


def test_stale_worker_fails_after_retries() -> None:
    mod = _load()
    responses = _healthy()
    responses[f"{API}/health/paper-worker"] = (200, json.dumps({"status": "stale"}).encode())
    http = FakeHttp(responses)
    assert _run(mod, http, "--retries", "3") == 1
    assert sum(1 for _, u in http.calls if u.endswith("/health/paper-worker")) == 3


def test_frontend_login_not_200_fails() -> None:
    mod = _load()
    responses = _healthy()
    responses[f"{FRONT}/login"] = (500, b"error")
    assert _run(mod, FakeHttp(responses)) == 1


def test_network_error_fails_not_crashes() -> None:
    mod = _load()
    responses = _healthy()
    del responses[f"{API}/health"]
    assert _run(mod, FakeHttp(responses)) == 1


def test_invalid_json_fails() -> None:
    mod = _load()
    responses = _healthy()
    responses[f"{API}/health"] = (200, b"not json")
    assert _run(mod, FakeHttp(responses)) == 1


def test_frontend_check_can_be_skipped() -> None:
    mod = _load()
    http = FakeHttp(_healthy())
    assert mod.main(["--api-url", API], fetch=http, sleep=lambda _s: None) == 0
    assert all("/login" not in u for _, u in http.calls)


def test_non_https_remote_url_is_refused() -> None:
    mod = _load()
    http = FakeHttp({})
    assert mod.main(["--api-url", "http://api.example.test"], fetch=http) == 2
    assert http.calls == []
