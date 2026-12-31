#!/usr/bin/env python3
"""Small acceptance smoke test for a gateway listening on loopback."""
import json
from pathlib import Path
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18084"


def call(path, key=None, payload=None):
    headers = {"Content-Type": "application/json"}
    if key is not None:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(BASE + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def expect(label, actual, wanted):
    if actual != wanted:
        raise AssertionError(f"{label}: expected {wanted}, got {actual}")


expect("live", call("/api/live"), 200)
expect("models valid key", call("/v1/models", "sk-blood-dev"), 200)
expect("models bad key", call("/v1/models", "bad-key"), 401)
body = {"model": "gpt-6.2-sol", "input": "smoke"}
expect("responses bad key", call("/v1/responses", "bad-key", body), 401)
for attempt in range(5):
    status = call("/v1/responses", "sk-blood-low", body)
    if status not in (200, 502):
        raise AssertionError(f"low-key request {attempt + 1}: expected admission, got {status}")
expect("low-key request 6", call("/v1/responses", "sk-blood-low", body), 429)
expect("flush", call("/api/flush"), 200)
usage = Path("usage.jsonl").read_text(encoding="utf-8") if Path("usage.jsonl").exists() else ""
if "sk-blood" in usage:
    raise AssertionError("gateway key material found in usage.jsonl")
if "key-1" not in usage:
    raise AssertionError("expected key-1 usage record missing")
print("PASS smoke: auth, budget, flush, and usage key redaction")
