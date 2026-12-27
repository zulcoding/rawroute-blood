# AGENTS.md
- Spike/experimental only. No production, secrets, deploy, or publish beyond this repo without Rizky approval.
- Blood pre-alpha: pin toolchain version in README when changed; `blood check` + smoke /api/live before commit.
- Never buffer/re-serialize streams once streaming lands; header isolation + retryable contract must match ther12k/rawroute.
