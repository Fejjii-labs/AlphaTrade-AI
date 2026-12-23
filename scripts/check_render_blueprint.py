#!/usr/bin/env python3
"""Render Blueprint deploy-safety check (audit #7, O8-13). Read-only.

Validates ``render.yaml`` (and any other Blueprint passed on the command line):

* every ``web`` service sets ``healthCheckPath: /health``;
* no service commits a live-trading default: ``ENABLE_REAL_TRADING`` must not be
  truthy and ``EXECUTION_MODE`` must be ``paper``; every web/worker service pins
  both keys explicitly to ``false`` / ``paper``;
* the web service runs ``preDeployCommand: alembic upgrade head`` and nothing
  else; workers have no ``preDeployCommand`` and no command runs Alembic, so the
  schema migrates exactly once, before the new API receives traffic;
* the web service does not override its container command to a worker module;
* secret-looking keys (``*_SECRET``, ``*_KEY``, ``*_TOKEN``, ``*_PASSPHRASE``,
  ``*_PASSWORD``, ``DATABASE_URL``, ``REDIS_URL``) carry no committed ``value``.

Usage (repo root): python3 scripts/check_render_blueprint.py [render.yaml ...]
Exit codes: 0 ok, 1 safety problem, 2 file missing or unparsable.
Needs PyYAML (``cd backend && uv run python ../scripts/check_render_blueprint.py``).
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILES = (ROOT / "render.yaml", ROOT / "deploy" / "render.production.draft.yaml")
EXPECTED_PRE_DEPLOY = "alembic upgrade head"
_TRUTHY = {"1", "true", "yes", "on"}
_SECRET_SUFFIXES = ("_SECRET", "_KEY", "_TOKEN", "_PASSPHRASE", "_PASSWORD")
_SECRET_NAMES = {"DATABASE_URL", "REDIS_URL", "ALEMBIC_DATABASE_URL"}


def _env(service: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for item in service.get("envVars") or []:
        if isinstance(item, dict) and isinstance(item.get("key"), str):
            out[item["key"]] = item
    return out


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip().lower()


def _commands(service: dict[str, Any]) -> dict[str, str]:
    return {
        key: str(service[key])
        for key in ("dockerCommand", "startCommand", "buildCommand")
        if service.get(key)
    }


def validate_blueprint(doc: Any) -> list[str]:
    problems: list[str] = []
    services = doc.get("services") if isinstance(doc, dict) else None
    if not isinstance(services, list) or not services:
        return ["blueprint has no services"]
    webs = 0
    for service in services:
        if not isinstance(service, dict):
            problems.append("service entry is not a mapping")
            continue
        kind = service.get("type")
        name = service.get("name", "<unnamed>")
        env = _env(service)

        real = env.get("ENABLE_REAL_TRADING")
        if real is not None and "value" in real and _text(real["value"]) in _TRUTHY:
            problems.append(f"{name}: ENABLE_REAL_TRADING default is live (true)")
        mode = env.get("EXECUTION_MODE")
        if mode is not None and "value" in mode and _text(mode["value"]) != "paper":
            problems.append(f"{name}: EXECUTION_MODE default {mode['value']!r} is live (not paper)")

        for key, item in env.items():
            looks_secret = key.endswith(_SECRET_SUFFIXES) or key in _SECRET_NAMES
            if looks_secret and item.get("value") not in (None, ""):
                problems.append(f"{name}: {key} has a committed value; use sync: false")

        for key, command in _commands(service).items():
            if "alembic" in command and key != "buildCommand":
                problems.append(
                    f"{name}: {key} runs alembic; migrations belong in preDeployCommand"
                )

        if kind in {"web", "worker", "pserv"}:
            if real is None or _text(real.get("value", "")) != "false":
                problems.append(f"{name}: ENABLE_REAL_TRADING must be pinned to false")
            if mode is None or _text(mode.get("value", "")) != "paper":
                problems.append(f"{name}: EXECUTION_MODE must be pinned to paper")

        if kind == "web":
            webs += 1
            if service.get("healthCheckPath") != "/health":
                problems.append(
                    f"{name}: healthCheckPath must be /health"
                    f" (got {service.get('healthCheckPath')!r})"
                )
            pre = service.get("preDeployCommand")
            if pre is None or " ".join(str(pre).split()) != EXPECTED_PRE_DEPLOY:
                problems.append(
                    f"{name}: preDeployCommand must be {EXPECTED_PRE_DEPLOY!r} (got {pre!r})"
                )
            docker_command = str(service.get("dockerCommand") or service.get("startCommand") or "")
            if "app.workers" in docker_command:
                problems.append(f"{name}: dockerCommand starts a worker instead of the API")
        elif kind == "worker" and service.get("preDeployCommand") is not None:
            problems.append(f"{name}: worker must not define preDeployCommand (API migrates once)")
    if webs == 0:
        problems.append("blueprint has no web service")
    return problems


def main(argv: Iterable[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    paths = [Path(a) for a in args] or list(DEFAULT_FILES)
    failed = False
    for path in paths:
        if not path.is_file():
            print(f"render blueprint safety: file not found: {path}", file=sys.stderr)
            return 2
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            print(f"render blueprint safety: cannot parse {path}: {exc}", file=sys.stderr)
            return 2
        problems = validate_blueprint(doc)
        label = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
        for problem in problems:
            print(f"  {label}: {problem}")
        print(f"{label}: {'FAILED' if problems else 'ok'}")
        failed = failed or bool(problems)
    print("render blueprint safety: " + ("FAILED" if failed else "OK"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
