#!/usr/bin/env python3
"""Acceptance smoke test for a gateway on loopback with a local mock upstream."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18084"
MOCK_BODY = b"data: {\"event\":\"smoke-first\"}\n\ndata: {\"event\":\"smoke-second\"}\n\ndata: [DONE]\n\n"
mock_requests = []


class MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        mock_requests.append((self.path, dict(self.headers)))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(MOCK_BODY)))
        self.end_headers()
        # Multiple writes exercise the streaming response pipe path.
        for chunk in MOCK_BODY.split(b"\n\n")[:-1]:
            self.wfile.write(chunk + b"\n\n")
            self.wfile.flush()

    def log_message(self, format, *args):
        pass


def call(path, key=None, payload=None, headers=None):
    request_headers = {"Content-Type": "application/json"}
    if key is not None:
        request_headers["Authorization"] = "Bearer " + key
    if headers:
        request_headers.update(headers)
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(BASE + path, data=data, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def expect(label, actual, wanted):
    if actual != wanted:
        raise AssertionError(f"{label}: expected {wanted}, got {actual}")


def verify_forward(path):
    status, response_body = call(
        path,
        "sk-blood-dev",
        {"model": "gpt-6.2-sol", "input": "smoke"},
        {"Cookie": "session=smoke-cookie"},
    )
    expect(path + " forwarding status", status, 200)
    if "smoke-first" not in response_body or "smoke-second" not in response_body or "[DONE]" not in response_body:
        raise AssertionError(path + ": streamed response body missing expected chunks")
    if not mock_requests:
        raise AssertionError(path + ": mock upstream did not receive request")
    upstream_path, headers = mock_requests[-1]
    expect(path + " upstream path", upstream_path, path)
    authorization = headers.get("Authorization", "")
    if not authorization.startswith("Bearer upstream-dummy-") or "sk-blood" in authorization:
        raise AssertionError(path + ": incorrect upstream Authorization contract")
    if "Cookie" in headers:
        raise AssertionError(path + ": Cookie was forwarded upstream")
    if not headers.get("x-rawroute-candidate"):
        raise AssertionError(path + ": candidate header missing upstream")


server = ThreadingHTTPServer(("127.0.0.1", 18099), MockHandler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
try:
    expect("live", call("/api/live")[0], 200)
    expect("models valid key", call("/v1/models", "sk-blood-dev")[0], 200)
    expect("models bad key", call("/v1/models", "bad-key")[0], 401)
    body = {"model": "gpt-6.2-sol", "input": "smoke"}
    expect("responses bad key", call("/v1/responses", "bad-key", body)[0], 401)
    verify_forward("/v1/responses")
    verify_forward("/v1/chat/completions")
    for attempt in range(5):
        status, _ = call("/v1/responses", "sk-blood-low", body)
        if status != 200:
            raise AssertionError(f"low-key request {attempt + 1}: expected 200, got {status}")
    expect("low-key request 6", call("/v1/responses", "sk-blood-low", body)[0], 429)
    expect("flush", call("/api/flush")[0], 200)
    usage_path = Path("usage.jsonl")
    if not usage_path.exists():
        raise AssertionError("usage.jsonl missing after flush")
    rows = [json.loads(line) for line in usage_path.read_text(encoding="utf-8").splitlines() if line]
    if not rows:
        raise AssertionError("usage.jsonl contains no parsed rows")
    for row in rows:
        if row.get("key_id") not in {"key-0", "key-1"}:
            raise AssertionError("usage row has unexpected key_id")
    if "sk-blood" in usage_path.read_text(encoding="utf-8"):
        raise AssertionError("gateway key material found in usage.jsonl")
    print("PASS smoke: forwarding, streaming, auth, budget, flush, and usage redaction")
finally:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)
