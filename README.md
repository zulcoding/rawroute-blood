# rawroute-blood

Experimental Blood-language passthrough kernel for RawRoute. Spike only —
Blood is pre-alpha (pinned at 0.0.24), TLS/crypto unaudited, adoption WATCH.
Tracks zulcoding/rawroute-blood issue #2. See the [contract baseline and Bun
parity limits](docs/contract-parity.md) for issue #3 and how to run the harness.
Production gateway stays Bun 1.5 AOT (ther12k/rawroute); Rust kernel in
zulcoding/rawroute-rs.

## What it does
Tuned on anomalyco/blood `examples/llm-gateway` primitives (adopted
2026-12-27): one reactor thread owns sockets (`BoundServer`/`Exchange`/
`BodyPlan.Worker`), `WorkerPool` (<=4 workers) only describes the upstream
call and returns `Outcome.Pipe`, `PipeLane.Live` splices upstream->client
streaming (no buffering), `ClientTimeout.streaming()` idle-only 60s,
`HostLookup.Cached` (5m) + prewarm.
- `GET /api/live` answered on reactor
- `POST /v1/responses`, `POST /v1/chat/completions` — body forwarded to
  `http://127.0.0.1:18099`, response streamed chunk-by-chunk. Gateway
  Authorization is consumed for key authentication and replaced upstream by a
  dummy credential. The request-header allowlist forwards Content-Type,
  Accept, OpenAI-Beta, and adds x-rawroute-candidate. PipeLane splices response
  headers, so response-header isolation is incomplete.

## Build (verified Oracle arm64, Ubuntu 24.04 container, clang 18)
Blood 0.0.24 (#65b46083) via official installer, SHA-verified; CI pins
installer ref and version to 0.0.24.
`blood check` PASS, `blood build --release --opt 3` ~48s, binary 2.1MB stripped.

## Bench 2026-12-27 (Oracle arm64 containers, mock upstream, Python loadgen same box, n=1000)
| | c1 p50/p99 | c10 p50 | c50 p50/p99 | mem |
|---|---|---|---|---|
| Direct | 0.919/1.593 | 6.32 | 30.9/- | - |
| Blood | 1.207-1.255/1.56-1.71 | 8.27 | 45.0/64.0 | 1.02MB |
| Rust slice2 | 1.292-1.307/1.78-1.79 | 7.60 | 40.7/76.3 | 4.7-4.9MB |
| Bun AOT | 1.296-1.328/4.45-5.36 | 7.99 | 37.9/46.6 | 3.7MB |
| Bun JIT | 1.289/2.71 | 7.39 | 38.0/79.0 | 4.0MB |

Blood c1 overhead ~+0.29-0.34ms, smallest memory/binary; c10/c50 behind
(single reactor, untuned). All within harness noise vs multi-second LLM
upstream. Neon High verdict: Keep Bun 86 / Rust now 68 / Blood prod 22.

## Parity deltas and known limits
Compared with ther12k/rawroute: PipeLane cannot strip response Set-Cookie,
WWW-Authenticate, CORS, or hop-by-hop headers, nor inject x-rawroute-* on
piped responses. CTX_JSON is static (not per-request routing context);
candidates do not select distinct upstream URLs (same UPSTREAM, only dummy
credential and candidate header differ). Gateway keys are hardcoded spike
fixtures. A fresh BloodJS host is created per request. Budget is in-memory,
not durable, and resets on restart. Usage append errors are swallowed, so
usage logging is lossy. Inbound Authorization is consumed for gateway auth;
upstream receives a dummy credential. Only Content-Type, Accept, OpenAI-Beta,
and x-rawroute-candidate are forwarded/added.

## Next slices
Env-configured upstream/port, streaming/header isolation improvements,
WorkerPool tuning, and per-request routing context / distinct candidates.

## Tuning re-bench 2026-12-27 (contaminated box, honest caveat)
Tuned binary 2.23MB, `blood check` PASS first try, smoke live+SSE stream ok,
workers=4. First tuned run: c1 p50 1.386/1.421, c10 13.34, c50 57.0/77.3,
mem 4.1MB; old buffered same session c1 1.180, c10 9.45, c50 52.6/87.1,
mem 1.16MB. Later interleaved A/B under load 3.0 on 2 cores (other benches
running) reversed: tuned c1 2.60/2.86 c10 14.7 vs old c1 4.87 c10 23.3.
Conclusion: this fixture/box cannot rank buffered vs pipe; pipe architecture
is kept for slow-SSE semantics (llm-gateway 1024-stream design), quiet-box
re-bench still owed. Workers=2 was worse/noisy, kept 4.

## BloodJS rule bench 2026-12-27
BloodJS v0.5.1 native embed, routing fixture: host call avg 11.7-13.6us p50 ~11us,
in-JS loop 4.2-5.4us/decision, VM 1.76MB, binary 2.75MB — same band as Rust
QuickJS (CI 5.5us, varza lane 14us, different hosts). Full report in
rawroute-rust/bloodjs-bench.md (Muse workspace).

## Full-layer slice 2026-12-27 (provisional, pending Neon design)
Auth (dummy gateway keys), in-memory budget reserve (integer micro-units,
Mutex-atomic; low key: 5 admitted then 429), BloodJS routing rule choosing
candidate (fresh SandboxHost per request — host is not Shareable/Portable,
pooling blocked), batched JSONL usage (flush every 32 / GET /api/flush);
append runs synchronously in the calling worker at threshold or explicit
flush, so batching reduces frequency but does not eliminate blocking,
retryable contract on local failures (401/429 = 0, 502 = 1), static
/v1/models, request header allowlist (Cookie/forwarded dropped, gateway
key replaced with dummy upstream credential). Pipe response headers are
spliced upstream: Set-Cookie cannot be stripped / x-rawroute-* cannot be
injected on piped responses yet. Reactor Buffer-plan variant hit a
pkg/http uring lowering bug; Worker plan is the working shape.
Binary 4.79MB, `blood check` PASS, smoke all routes + invalid auth/budget.
Bench Oracle arm64 n=1000, load ~1.9, direct c1 p50 0.86 same session:
full c1 p50 1.539/1.546 (repeat), c10 8.895, c50 44.534 p99 70.29,
rps c50 1059, mem 3.03MB. Vs kernel Blood 1.21-1.26 and RawRoute full
AOT 4.18-4.24 c1: full layer adds ~+0.3ms, stays near kernel.
