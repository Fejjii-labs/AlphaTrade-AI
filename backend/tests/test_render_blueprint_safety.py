"""render.yaml deploy-safety validation (audit #7, O8-13).

``scripts/check_render_blueprint.py`` checks the Render Blueprint before a deploy:

* every web service has a ``healthCheckPath`` (Render otherwise routes traffic to
  a process that is not ready);
* no committed env default enables live trading (``ENABLE_REAL_TRADING`` true,
  ``EXECUTION_MODE`` other than paper), and every service pins both explicitly;
* the web service's ``preDeployCommand`` is ``alembic upgrade head`` and nothing
  else migrates (worker command, start/build command), so migrations run once,
  before the new API takes traffic;
* no committed secret-looking value.
"""

from __future__ import annotations

import copy
import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_render_blueprint.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("check_render_blueprint", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _blueprint() -> dict[str, Any]:
    return yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))


def _service(doc: dict[str, Any], kind: str) -> dict[str, Any]:
    return next(s for s in doc["services"] if s["type"] == kind)


def _set_env(service: dict[str, Any], key: str, value: Any) -> None:
    for item in service["envVars"]:
        if item["key"] == key:
            item.clear()
            item.update({"key": key, "value": value})
            return
    service["envVars"].append({"key": key, "value": value})


def test_repository_render_yaml_passes() -> None:
    assert SCRIPT.is_file()
    result = subprocess.run(
        [sys.executable, str(SCRIPT)], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "render blueprint safety: OK" in result.stdout


def test_production_draft_blueprint_passes() -> None:
    mod = _load()
    draft = ROOT / "deploy" / "render.production.draft.yaml"
    assert mod.validate_blueprint(yaml.safe_load(draft.read_text(encoding="utf-8"))) == []


def test_missing_health_check_path_fails() -> None:
    mod = _load()
    doc = _blueprint()
    del _service(doc, "web")["healthCheckPath"]
    assert any("healthCheckPath" in p for p in mod.validate_blueprint(doc))


def test_non_health_check_path_fails() -> None:
    mod = _load()
    doc = _blueprint()
    _service(doc, "web")["healthCheckPath"] = "/"
    assert any("healthCheckPath" in p for p in mod.validate_blueprint(doc))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("ENABLE_REAL_TRADING", "true"),
        ("ENABLE_REAL_TRADING", True),
        ("ENABLE_REAL_TRADING", "1"),
        ("EXECUTION_MODE", "live"),
        ("EXECUTION_MODE", "trade"),
    ],
)
def test_live_trading_defaults_fail(key: str, value: Any) -> None:
    mod = _load()
    for kind in ("web", "worker"):
        doc = _blueprint()
        _set_env(_service(doc, kind), key, value)
        problems = mod.validate_blueprint(doc)
        assert any(key in p and "live" in p for p in problems), (kind, problems)


def test_missing_paper_pins_fail() -> None:
    mod = _load()
    doc = _blueprint()
    worker = _service(doc, "worker")
    worker["envVars"] = [e for e in worker["envVars"] if e["key"] != "ENABLE_REAL_TRADING"]
    assert any("ENABLE_REAL_TRADING" in p for p in mod.validate_blueprint(doc))


def test_missing_or_changed_pre_deploy_command_fails() -> None:
    mod = _load()
    doc = _blueprint()
    del _service(doc, "web")["preDeployCommand"]
    assert any("preDeployCommand" in p for p in mod.validate_blueprint(doc))
    doc = _blueprint()
    _service(doc, "web")["preDeployCommand"] = "alembic upgrade head && python seed.py"
    assert any("preDeployCommand" in p for p in mod.validate_blueprint(doc))


def test_worker_must_not_run_migrations_or_the_api() -> None:
    mod = _load()
    doc = _blueprint()
    _service(doc, "worker")["dockerCommand"] = (
        "sh -c 'alembic upgrade head && python -m app.workers.paper_worker'"
    )
    assert any("alembic" in p for p in mod.validate_blueprint(doc))
    doc = _blueprint()
    _service(doc, "worker")["preDeployCommand"] = "alembic upgrade head"
    assert any("preDeployCommand" in p for p in mod.validate_blueprint(doc))
    doc = _blueprint()
    _service(doc, "web")["dockerCommand"] = "python -m app.workers.paper_worker"
    assert any("dockerCommand" in p for p in mod.validate_blueprint(doc))


def test_committed_secret_value_fails() -> None:
    mod = _load()
    doc = _blueprint()
    _set_env(_service(doc, "web"), "JWT_SECRET", "not-a-real-secret-but-committed")
    assert any("JWT_SECRET" in p for p in mod.validate_blueprint(doc))


def test_blueprint_without_services_fails() -> None:
    mod = _load()
    assert mod.validate_blueprint({})
    assert mod.validate_blueprint(copy.deepcopy({"services": []}))


def test_cli_exit_code_on_bad_file(tmp_path: Path) -> None:
    mod = _load()
    bad = tmp_path / "render.yaml"
    bad.write_text("services: []\n", encoding="utf-8")
    assert mod.main([str(bad)]) == 1
    assert mod.main([str(tmp_path / "missing.yaml")]) == 2
