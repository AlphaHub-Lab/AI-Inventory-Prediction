#!/usr/bin/env python3
"""Deployment smoke check CLI for Stockwise frontend and backend URLs.

Checks liveness, database health, proxied API routing, unified JSON error envelopes,
CSP/HSTS headers, and response latencies without handling credentials or secrets.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def _fetch(url: str, timeout: float) -> tuple[int, dict[str, str], bytes, float]:
    req = Request(url, headers={"Accept": "application/json, text/html;q=0.9", "User-Agent": "stockwise-smoke/1.0"})
    started = time.perf_counter()
    try:
        with urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            headers = {k.lower(): v for k, v in resp.headers.items()}
            status = int(resp.status)
    except HTTPError as exc:
        body = exc.read()
        headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else ())}
        status = int(exc.code)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return status, headers, body, elapsed_ms


def _check_error_envelope(body: bytes, expected_status: int) -> tuple[bool, str]:
    try:
        payload: Any = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f"invalid JSON error body ({exc})"
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return False, "missing top-level 'error' object"
    if error.get("status") != expected_status:
        return False, f"error.status={error.get('status')!r}, expected {expected_status}"
    if not error.get("message"):
        return False, "missing error.message"
    return True, "ok"


def _run_check(
    label: str,
    url: str,
    *,
    expected_status: int,
    timeout: float,
    require_envelope: bool = False,
    required_headers: tuple[str, ...] = (),
) -> bool:
    try:
        status, headers, body, elapsed_ms = _fetch(url, timeout)
    except (URLError, TimeoutError, OSError) as exc:
        print(f"[FAIL] {label:<40} {url} -> network error: {exc}")
        return False

    issues: list[str] = []
    if status != expected_status:
        issues.append(f"HTTP {status} != {expected_status}")
    if require_envelope:
        env_ok, env_msg = _check_error_envelope(body, expected_status)
        if not env_ok:
            issues.append(env_msg)
    for header_name in required_headers:
        if not headers.get(header_name.lower()):
            issues.append(f"missing header {header_name}")

    timing_meta: list[str] = [f"{elapsed_ms:.1f}ms"]
    if headers.get("x-process-time-ms"):
        timing_meta.append(f"app={headers['x-process-time-ms']}ms")
    if headers.get("server-timing"):
        timing_meta.append(f"server-timing={headers['server-timing']}")

    meta_str = " | ".join(timing_meta)
    if issues:
        print(f"[FAIL] {label:<40} ({meta_str}) -> {'; '.join(issues)}")
        return False
    print(f"[PASS] {label:<40} HTTP {status} ({meta_str})")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test deployed Stockwise frontend and backend endpoints.")
    parser.add_argument("--frontend", help="Base URL of the deployed frontend (e.g. https://app.example.com)")
    parser.add_argument("--backend", help="Base URL of the deployed backend API (e.g. https://api.example.com)")
    parser.add_argument("--timeout", type=float, default=15.0, help="Per-request timeout in seconds (default: 15)")
    args = parser.parse_args(argv)

    if not args.frontend and not args.backend:
        parser.error("Provide at least one of --frontend or --backend.")

    results: list[bool] = []
    if args.backend:
        backend = args.backend.rstrip("/")
        results.append(_run_check("backend /ping", f"{backend}/ping", expected_status=200, timeout=args.timeout))
        results.append(_run_check("backend /health", f"{backend}/health", expected_status=200, timeout=args.timeout))
        results.append(
            _run_check(
                "backend 404 envelope",
                f"{backend}/api/smoke-check-does-not-exist",
                expected_status=404,
                timeout=args.timeout,
                require_envelope=True,
            )
        )

    if args.frontend:
        frontend = args.frontend.rstrip("/")
        results.append(
            _run_check(
                "frontend / (CSP + HSTS)",
                f"{frontend}/",
                expected_status=200,
                timeout=args.timeout,
                required_headers=("Content-Security-Policy", "Strict-Transport-Security"),
            )
        )
        results.append(_run_check("frontend proxied /health", f"{frontend}/health", expected_status=200, timeout=args.timeout))
        results.append(
            _run_check(
                "frontend proxied engine-status 401",
                f"{frontend}/api/forecasts/engine-status",
                expected_status=401,
                timeout=args.timeout,
                require_envelope=True,
            )
        )
        results.append(
            _run_check(
                "frontend proxied 404 envelope",
                f"{frontend}/api/smoke-check-does-not-exist",
                expected_status=404,
                timeout=args.timeout,
                require_envelope=True,
            )
        )

    passed = sum(results)
    total = len(results)
    print(f"\nSummary: {passed}/{total} checks passed.")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
