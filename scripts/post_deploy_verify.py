#!/usr/bin/env python3
"""Read-only post-deploy verification (audit #7). Standard library only.

Sends HTTP GET requests only; it never logs in, writes, deploys or changes config.

Checks:
  * ``GET <api>/health``: 200, ``status`` ok, ``execution_mode`` paper,
    ``real_trading_enabled`` false, and ``git_sha`` starts with ``--expected-sha``
    when given;
  * ``GET <api>/health/deep``: 200 and ``status`` ok (database, worker heartbeat,
    BloFin demo and Telegram checks fresh);
  * ``GET <api>/health/paper-worker``: 200 and ``status`` fresh;
  * ``GET <frontend>/login``: 200 (when ``--frontend-url`` is given).

Usage:
  python3 scripts/post_deploy_verify.py \
    --api-url https://alphatrade-api-staging.onrender.com \
    --frontend-url https://alphatrade.sofienfejji.com \
    --expected-sha <commit>

Exit codes: 0 all checks passed, 1 a check failed, 2 bad arguments.
Note: ``/health/paper-worker`` is the existing external monitor route; when the
worker has been silent for OUTAGE_ALERT_MIN_SECONDS it may deliver the same
outage page the monitor would. The script itself performs no writes.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from urllib.parse import urlparse

Fetch = Callable[[str, str, float], tuple[int, bytes]]

DEFAULT_API = "https://alphatrade-api-staging.onrender.com"


def http_get(method: str, url: str, timeout: float) -> tuple[int, bytes]:
    if method != "GET":
        raise ValueError("post_deploy_verify only sends GET requests")
    request = urllib.request.Request(
        url, method="GET", headers={"User-Agent": "alphatrade-post-deploy-verify"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(1_000_000)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(1_000_000)


def _base(url: str) -> str:
    return url.rstrip("/")


def _url_problem(url: str) -> str | None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return f"{url!r} is not an http(s) URL"
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1"}:
        return f"{url!r} must use https"
    return None


def _json(body: bytes) -> dict[str, object] | None:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


class Verifier:
    def __init__(
        self,
        fetch: Fetch,
        timeout: float,
        retries: int,
        delay: float,
        sleep: Callable[[float], None],
    ):
        self.fetch = fetch
        self.timeout = timeout
        self.retries = max(1, retries)
        self.delay = delay
        self.sleep = sleep
        self.results: list[tuple[str, bool, str]] = []

    def get(self, url: str) -> tuple[int | None, bytes, str]:
        try:
            status, body = self.fetch("GET", url, self.timeout)
        except (OSError, ValueError) as exc:
            return None, b"", f"request failed: {exc}"
        return status, body, ""

    def check(
        self, name: str, url: str, evaluate: Callable[[int | None, bytes, str], tuple[bool, str]]
    ) -> None:
        ok, detail = False, ""
        for attempt in range(self.retries):
            ok, detail = evaluate(*self.get(url))
            if ok:
                break
            if attempt + 1 < self.retries:
                self.sleep(self.delay)
        self.results.append((name, ok, detail))


def main(
    argv: Sequence[str] | None = None,
    *,
    fetch: Fetch = http_get,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(description="Read-only post-deploy verification")
    parser.add_argument("--api-url", default=DEFAULT_API)
    parser.add_argument("--frontend-url", default=None)
    parser.add_argument("--expected-sha", default=None, help="commit the deploy should run")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--retries", type=int, default=3, help="attempts per check")
    parser.add_argument("--retry-delay", type=float, default=10.0)
    args = parser.parse_args(argv)

    for url in (args.api_url, args.frontend_url):
        if url is not None and (problem := _url_problem(url)):
            print(f"post-deploy verify: {problem}", file=sys.stderr)
            return 2
    expected = (args.expected_sha or "").strip().lower() or None
    if expected is not None and (
        len(expected) < 7 or any(c not in "0123456789abcdef" for c in expected)
    ):
        print(
            "post-deploy verify: --expected-sha must be at least 7 hex characters", file=sys.stderr
        )
        return 2

    api = _base(args.api_url)
    v = Verifier(fetch, args.timeout, args.retries, args.retry_delay, sleep)

    def health(status: int | None, body: bytes, err: str) -> tuple[bool, str]:
        if err:
            return False, err
        data = _json(body)
        if status != 200 or data is None:
            return False, f"HTTP {status}" + ("" if data is not None else ", invalid JSON")
        problems = []
        if data.get("status") != "ok":
            problems.append(f"status={data.get('status')!r}")
        if data.get("execution_mode") != "paper":
            problems.append(f"execution_mode={data.get('execution_mode')!r}")
        if data.get("real_trading_enabled") is not False:
            problems.append(f"real_trading_enabled={data.get('real_trading_enabled')!r}")
        sha = data.get("git_sha")
        if expected is not None and not (isinstance(sha, str) and sha.lower().startswith(expected)):
            problems.append(f"git_sha={sha!r} does not match expected {expected}")
        summary = f"HTTP 200 git_sha={sha}"
        return (not problems), ("; ".join(problems) if problems else summary)

    def deep(status: int | None, body: bytes, err: str) -> tuple[bool, str]:
        if err:
            return False, err
        data = _json(body)
        if data is None:
            return False, f"HTTP {status}, invalid JSON"
        if status != 200 or data.get("status") != "ok":
            return (
                False,
                f"HTTP {status} status={data.get('status')!r} failing={data.get('failing')!r}",
            )
        return True, f"HTTP 200 checks={data.get('checks')!r}"

    def worker(status: int | None, body: bytes, err: str) -> tuple[bool, str]:
        if err:
            return False, err
        data = _json(body)
        if data is None:
            return False, f"HTTP {status}, invalid JSON"
        if status != 200 or data.get("status") != "fresh":
            return False, f"HTTP {status} status={data.get('status')!r}"
        return True, "HTTP 200 status=fresh"

    def login(status: int | None, body: bytes, err: str) -> tuple[bool, str]:
        if err:
            return False, err
        return status == 200, f"HTTP {status}"

    v.check("/health", f"{api}/health", health)
    v.check("/health/deep", f"{api}/health/deep", deep)
    v.check("/health/paper-worker", f"{api}/health/paper-worker", worker)
    if args.frontend_url:
        v.check("frontend /login", f"{_base(args.frontend_url)}/login", login)

    for name, ok, detail in v.results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    failed = [name for name, ok, _ in v.results if not ok]
    if failed:
        print(f"post-deploy verify: FAIL ({', '.join(failed)})")
        print("rollback steps: docs/DEPLOY_AND_ROLLBACK_RUNBOOK.md")
        return 1
    print("post-deploy verify: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
