#!/usr/bin/env python3
"""Contract and latency baseline for a fresh loopback Blood gateway."""

import argparse
from collections import Counter
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import platform
import sys
import threading
import time

HOST = "127.0.0.1"
GATEWAY_PORT = 18084
UPSTREAM_PORT = 18099
TIMEOUT = 5
GATE_TIMEOUT = 3
SAMPLES = 10
USAGE = Path("usage.jsonl")
DEV_KEY = "sk-blood-dev"
LOW_KEY = "sk-blood-low"
BAD_KEY = "invalid-key-fixture"
GATEWAY_CREDENTIALS = tuple(key.lower() for key in (DEV_KEY, LOW_KEY, BAD_KEY))
RESPONSES = "/v1/responses"
CHAT = "/v1/chat/completions"
CANDIDATE = "codex-a"
CHUNKS = (b'data: {"event":"first"}\n\n', b'data: {"event":"second"}\n\n', b"data: [DONE]\n\n")


def payload(path, text):
    data = {"model": "gpt-6.2-sol", "stream": True}
    if path == CHAT:
        data["messages"] = [{"role": "user", "content": text}]
    else:
        data["input"] = text
    return json.dumps(data).encode("ascii")


class ContractFailure(Exception):
    """Message must be a harness-owned constant, never request/response data."""


def require(condition, reason):
    if not condition:
        raise ContractFailure(reason)


class StreamGate:
    def __init__(self):
        self.first_seen = threading.Event()
        self.released_by_client = threading.Event()


class MockUpstream(ThreadingHTTPServer):
    def __init__(self):
        self.requests = []
        self.lock = threading.Lock()
        self.gates = {payload(path, "stream probe"): StreamGate() for path in (RESPONSES, CHAT)}
        super().__init__((HOST, UPSTREAM_PORT), MockHandler)

    def snapshot(self, start=0):
        with self.lock:
            return self.requests[start:]

    def count(self):
        with self.lock:
            return len(self.requests)

    def handle_error(self, request, client_address):
        # Do not dump request-dependent exceptions. Incomplete exchanges fail the checks.
        pass


class MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def record_request(self, body):
        with self.server.lock:
            self.server.requests.append((self.path, self.headers, body))

    def do_GET(self):
        self.record_request(b"")
        self.send_error(405)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.record_request(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(sum(map(len, CHUNKS))))
        self.end_headers()
        self.wfile.write(CHUNKS[0])
        self.wfile.flush()
        gate = self.server.gates.get(body)
        if gate is not None and gate.first_seen.wait(GATE_TIMEOUT):
            gate.released_by_client.set()
        for chunk in CHUNKS[1:]:
            self.wfile.write(chunk)
            self.wfile.flush()

    def log_message(self, format, *args):
        pass


def call(path, key=None, body=None, gate=None):
    headers = {"Connection": "close"}
    if key is not None:
        headers["Authorization"] = "Bearer " + key
    if body is not None:
        headers.update({
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "OpenAI-Beta": "contract-fixture=v1",
            "Cookie": "session=contract-fixture",
            "Forwarded": "for=192.0.2.1;proto=https",
            "X-Forwarded-For": "192.0.2.1",
            "X-RawRoute-Candidate": "client-spoof",
        })
    conn = HTTPConnection(HOST, GATEWAY_PORT, timeout=TIMEOUT)
    try:
        start = time.perf_counter_ns()
        conn.request("GET" if body is None else "POST", path, body, headers)
        with conn.getresponse() as response:
            first = b""
            if gate is not None and response.status == 200:
                first = response.read(len(CHUNKS[0]))
                if first == CHUNKS[0]:
                    gate.first_seen.set()
            data = first + response.read()
            elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
            return response.status, response.headers, data, elapsed_ms
    finally:
        conn.close()


def local_reply(mock, path, expected_status, key=None, body=None):
    before = mock.count()
    if path == "/api/live":
        # Allow CI's fresh gateway to bind. Do not retry any application response.
        deadline = time.monotonic() + TIMEOUT
        while True:
            try:
                reply = call(path)
                break
            except ConnectionRefusedError:
                require(time.monotonic() < deadline, "gateway did not bind")
                time.sleep(0.1)
    else:
        reply = call(path, key, body)
    require(reply[0] == expected_status, "unexpected local HTTP status")
    require(mock.count() == before, "local or rejected request reached upstream")
    return reply


def error_reply(reply, code):
    _, headers, body, _ = reply
    require(headers.get_all("x-rawroute-retryable") == ["0"], "incorrect retryable header")
    error = json.loads(body).get("error")
    require(isinstance(error, dict) and error.get("code") == code, "incorrect error code")
    require(error.get("retryable") is False, "incorrect retryable JSON field")


def live(mock):
    body = json.loads(local_reply(mock, "/api/live", 200)[2])
    require(body.get("status") == "ok" and body.get("service") == "blood-gateway", "incorrect live JSON")


def models_ok(mock):
    body = json.loads(local_reply(mock, "/v1/models", 200, DEV_KEY)[2])
    data = body.get("data")
    require(body.get("object") == "list" and isinstance(data, list) and any(
        isinstance(row, dict) and row.get("id") == "gpt-6.2-sol" and row.get("object") == "model"
        for row in data
    ), "expected model missing from list")


def models_bad(mock):
    error_reply(local_reply(mock, "/v1/models", 401, BAD_KEY), "invalid_api_key")


def responses_bad(mock):
    body = payload(RESPONSES, "reject probe")
    error_reply(local_reply(mock, RESPONSES, 401, BAD_KEY, body), "invalid_api_key")


def forward(mock, path, key, body, gate=None):
    before = mock.count()
    status, headers, data, elapsed_ms = call(path, key, body, gate)
    require(status == 200, "unexpected forwarding HTTP status")
    require(headers.get("Content-Type") == "text/event-stream", "incorrect SSE content type")
    require(data == b"".join(CHUNKS), "SSE bytes missing, reordered, or changed")
    if gate is not None:
        require(gate.released_by_client.is_set(), "first SSE event not delivered before upstream released the rest")
    requests = mock.snapshot(before)
    require(len(requests) == 1, "expected one upstream request")
    upstream_path, upstream_headers, upstream_body = requests[0]
    require(upstream_path == path, "incorrect upstream path")
    require(upstream_body == body, "upstream request body changed")
    # items() includes duplicate fields; scan values regardless of the header name.
    require(not any(key in value.lower() for _, value in upstream_headers.items()
                    for key in GATEWAY_CREDENTIALS), "gateway credential leaked upstream")
    require(upstream_headers.get_all("Authorization") == ["Bearer upstream-dummy-" + CANDIDATE],
            "incorrect upstream Authorization")
    # HTTPMessage membership is case-insensitive.
    require(all(name not in upstream_headers for name in ("Cookie", "Forwarded", "X-Forwarded-For")),
            "client Cookie or forwarded header reached upstream")
    require(upstream_headers.get_all("X-RawRoute-Candidate") == [CANDIDATE], "incorrect candidate header")
    for name, value in (("Content-Type", "application/json"), ("Accept", "text/event-stream"),
                        ("OpenAI-Beta", "contract-fixture=v1")):
        require(upstream_headers.get_all(name) == [value], "allowlisted header missing or changed")
    return elapsed_ms


def forwarding(mock, path, samples):
    probe = payload(path, "stream probe")
    forward(mock, path, DEV_KEY, probe, mock.gates[probe])
    for _ in range(SAMPLES):
        samples.append(forward(mock, path, DEV_KEY, payload(path, "latency sample")))


def budget(mock, samples):
    body = payload(RESPONSES, "budget probe")
    for _ in range(5):
        samples.append(forward(mock, RESPONSES, LOW_KEY, body))
    error_reply(local_reply(mock, RESPONSES, 429, LOW_KEY, body), "budget_exceeded")


def usage_empty():
    return not USAGE.exists() or (USAGE.is_file() and USAGE.stat().st_size == 0)


def flush_usage(mock):
    empty_before_flush = usage_empty()
    body = json.loads(local_reply(mock, "/api/flush", 200)[2])
    require(body.get("flushed") is True, "incorrect flush JSON")
    require(empty_before_flush, "usage written before explicit flush below the batch threshold")
    require(USAGE.is_file(), "usage file missing after flush")
    text = USAGE.read_text(encoding="utf-8")
    require("sk-blood" not in text.lower() and BAD_KEY not in text.lower(), "raw credential found in usage")
    rows = [json.loads(line) for line in text.splitlines()]
    expected = Counter({("key-0", 1): SAMPLES + 1, ("key-0", 2): SAMPLES + 1, ("key-1", 1): 5})
    require(len(rows) == sum(expected.values()), "wrong usage row count")
    counts = Counter()
    for seq, row in enumerate(rows, 1):
        require(isinstance(row, dict) and row.keys() == {"seq", "key_id", "candidate", "route", "cost_micro"},
                "unexpected usage fields (key identity must use key_id only)")
        require(type(row["seq"]) is int and row["seq"] == seq, "incorrect usage sequence")
        require(row["candidate"] == CANDIDATE and type(row["cost_micro"]) is int and row["cost_micro"] == 1000,
                "incorrect usage candidate or cost")
        require(row["key_id"] in ("key-0", "key-1") and type(row["route"]) is int, "incorrect usage key_id or route")
        counts[row["key_id"], row["route"]] += 1
    require(counts == expected, "incorrect usage counts by key_id and route")
    return len(rows)


CASES = (
    ("live", live, None),
    ("models_ok", models_ok, None),
    ("models_bad", models_bad, None),
    ("responses_bad", responses_bad, None),
    ("responses_forward", forwarding, RESPONSES),
    ("chat_forward", forwarding, CHAT),
    ("low_key_budget", budget, None),
    ("flush_usage", flush_usage, None),
)


def latency(samples):
    ordered = sorted(samples)

    def percentile(q):
        return round(ordered[math.ceil(q * len(ordered)) - 1], 3) if ordered else None

    return {"n": len(ordered), "p50_ms": percentile(0.50), "p99_ms": percentile(0.99)}


def run_cases():
    cases = {name: {"pass": False, "error": "case not run", "upstream_requests": 0}
             for name, _, _ in CASES}
    for name in ("responses_forward", "chat_forward", "low_key_budget"):
        cases[name]["latency"] = latency([])
    usage_rows = None
    try:
        require(usage_empty(), "usage file is not empty before run; use a fresh gateway directory")
        with MockUpstream() as mock:
            thread = threading.Thread(target=mock.serve_forever, daemon=True)
            thread.start()
            try:
                for name, check, path in CASES:
                    result = cases[name]
                    before = mock.count()
                    samples = []
                    try:
                        if path is not None:
                            check(mock, path, samples)
                        elif name == "low_key_budget":
                            check(mock, samples)
                        elif name == "flush_usage":
                            usage_rows = check(mock)
                        else:
                            check(mock)
                        result["pass"] = True
                        del result["error"]
                    except ContractFailure as exc:
                        result["error"] = str(exc)
                    except Exception:
                        # Do not expose raw headers, bodies, usage lines, or exception strings.
                        result["error"] = "request, decoding, or file operation failed"
                    result["upstream_requests"] = mock.count() - before
                    if "latency" in result:
                        result["latency"] = latency(samples)
            finally:
                mock.shutdown()
                thread.join()
    except ContractFailure as exc:
        for result in cases.values():
            result["error"] = str(exc)
    except OSError:
        for result in cases.values():
            result["error"] = "could not start mock on loopback port 18099 or inspect usage file"
    passed = sum(result["pass"] for result in cases.values())
    return {
        "blood_version": "0.0.24",
        "blood_version_source": "target label; toolchain version checked by CI, not the harness",
        "platform": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "method": {
            "latency": "perf_counter_ns, request start through full body read, successful validated calls only",
            "load": "serial loopback, fresh HTTP connection per call, mock SSE with unpaced writes",
            "percentiles": "nearest rank; small-sample p99 is the maximum",
            "forwarding_samples_per_route": SAMPLES,
            "budget_admission_samples": 5,
            "excluded": "gated streaming probes and local/rejection requests",
        },
        "counts": {"total": len(cases), "passed": passed, "failed": len(cases) - passed,
                   "usage_rows": usage_rows},
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=os.environ.get("CONTRACT_BASELINE_PATH", "contract-baseline.json"),
                        help="baseline JSON path (default: CONTRACT_BASELINE_PATH or contract-baseline.json)")
    output = parser.parse_args().output
    try:
        require(output.resolve() != USAGE.resolve() and not (
            output.exists() and USAGE.exists() and output.samefile(USAGE)
        ), "baseline path must differ from usage file")
    except (ContractFailure, OSError, RuntimeError):
        print("FAIL contract baseline: invalid output path", file=sys.stderr)
        return 1
    report = run_cases()
    try:
        output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except OSError:
        print("FAIL contract baseline: could not write artifact", file=sys.stderr)
        return 1
    passed, total = report["counts"]["passed"], report["counts"]["total"]
    print(f"Contract baseline: {passed}/{total} cases passed")
    return int(passed != total)


if __name__ == "__main__":
    sys.exit(main())
