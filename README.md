# rawroute-blood

Experimental Blood-language passthrough kernel for RawRoute. Spike only —
Blood is pre-alpha (0.0.24 tested), TLS/crypto unaudited, adoption WATCH.
Production gateway stays Bun 1.5 AOT (ther12k/rawroute); Rust kernel in
zulcoding/rawroute-rs.

## What it does
- `GET /api/live`
- `POST /v1/responses` — forwards body bytes to upstream
  `http://127.0.0.1:18099/v1/responses` via `http.Client.Reactor`
  (keep-alive pooling), returns response bytes + `x-rawroute-path: passthrough`.
  Buffered execute, not chunk streaming yet.

## Build (verified Oracle arm64, Ubuntu 24.04 container, clang 18)
Blood 0.0.24 (#65b46083) via official installer, SHA-verified.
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

## Next slices
Streaming chunk passthrough (http.HttpStream/Client.open), header isolation
(cookie/set-cookie), retryable contract, env-configured upstream/port,
WorkerPool tuning, chat/models routes.
