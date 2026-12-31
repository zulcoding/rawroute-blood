# Issue #3: Blood contract baseline

Scope: the standalone loopback spike (`rawroute-blood`, Blood **0.0.24**). The
Bun column describes the production RawRoute contract (`ther12k/rawroute`), not
another implementation run by this harness. Passing this slice does not imply
production parity or a performance ranking against Bun.

| Area | Bun contract / parity target | Blood 0.0.24 scope |
|---|---|---|
| Live and models | Health endpoint and gateway-authenticated model discovery | Checks live JSON, one static model, and invalid-key rejection. |
| Forwarding | OpenAI-style responses and chat, streaming passthrough | Checks both upstream paths, exact request and SSE bytes, and that the first event arrives before the mock releases the rest. Does not assert HTTP wire chunk boundaries or concurrency. |
| Request isolation | Consume gateway auth; forward the chosen upstream's credential and allowed headers | On both routes, checks replacement by a dummy credential, absence of the dev/low/bad fixture credentials in every upstream header value (case-insensitive), stripping of Cookie, Forwarded and X-Forwarded-For, and the Content-Type/Accept/OpenAI-Beta allowlist entries. |
| Routing and metadata | Request-specific routing context and distinct candidates; gateway-owned metadata | Static `CTX_JSON`; candidates share one loopback upstream URL (only the dummy credential and candidate header differ). Checks the expected upstream candidate and that a client cannot spoof it. No gateway `x-rawroute-*` injection on piped responses. |
| Response isolation | Gateway controls what upstream response headers reach clients | `PipeLane.Live` splices headers: it does not provide the required filtering of upstream Set-Cookie, WWW-Authenticate, CORS, or hop-by-hop headers. Do not treat the request allowlist as response isolation. |
| Auth, budget, retryability | Reject invalid keys and over-budget requests before forwarding; mark these errors non-retryable | Checks no upstream call on 401/429, `x-rawroute-retryable: 0` and `error.retryable: false`, and exactly five low-key admissions before 429. Hardcoded fixture keys and an in-memory budget that resets on restart; no durable parity. Does not cover 502. |
| Usage | Key identity represented by ID, not bearer material, with production accounting | Checks explicit flush, expected JSONL rows by key ID and route, and no raw gateway keys. Append errors are swallowed, so usage is lossy; writes at threshold or flush are synchronous. This run stays below the auto-flush threshold and does not prove durability. |

## Run and interpret

Start the Blood gateway on `127.0.0.1:18084` with a fresh process and an empty
working directory. From that same directory, run (replace the checkout path):

```sh
python3 /path/to/rawroute-blood/scripts/contract_harness.py --output contract-baseline.json
```

The harness owns `127.0.0.1:18099` and reads `usage.jsonl` in the shared working
directory. Leave both ports free before startup. If `--output` is omitted, it
uses `CONTRACT_BASELINE_PATH` or defaults to `contract-baseline.json`. CI runs
the harness **instead of** `smoke.py` because it covers the same acceptance
cases and adds stronger streaming, header, and usage assertions. The smoke
script remains available separately: restart the gateway in a fresh directory
before running either suite, since both consume the same five low-key units.

The artifact contains pass/fail, sanitized diagnostics, counts and platform
metadata. Latency is wall-clock time to full response body, over a serial local
mock with a new HTTP connection per call: ten ungated samples each for responses
and chat, plus five successful low-key admissions. The deliberately gated
stream checks are excluded. Percentiles are nearest-rank; for these sample sizes
p99 is simply the maximum, not a production tail estimate. Any case failure
(including missing usage) exits nonzero and still writes the failure artifact
if the output path is writable. CI uploads only the baseline, never usage,
request/response headers or bodies.

## Next slice: streaming feasibility hard stop

Before claiming header parity, prove the pinned Blood HTTP layer can filter
response headers and inject gateway metadata at the response head **without**
buffering or re-serializing the stream. Require both routes to pass the gated
first-event check and explicit response-header isolation tests. If the pipe
cannot do both, stop that slice, document the runtime blocker, and keep Blood
as a spike. Do not substitute a buffered proxy or promote it over Bun.
