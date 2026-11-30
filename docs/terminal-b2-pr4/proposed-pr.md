# Proposed GitHub PR (not opened)

**Title:** `feat(terminal): investigate admitted market events from Capture & Replay`

**Base:** qualified `main` · **candidate branch:** `feat/terminal-b2-capture-replay`

## Why

A capture catalog, a replay cursor and a historical event answer different questions. This change lets an operator inspect a recording and follow a continuity boundary into the existing analytical workstation without silently loading a source, moving its cursor or presenting a current book as historical evidence.

## What changes

- Search and filter managed recordings and operator-registered replay sources; inspect status, frozen scope, source eligibility and exact identifiers before deliberately loading. Owner-only capture operations stay on their existing native service.
- Use a single shared Play/Pause/Step/Reset/Speed/Seek transport. Preview an exact delivery by keyboard, pointer or text; only an explicit submit rebuilds the native prefix. Requested position is not a mutation receipt.
- Read a finite primary-instrument event window. Existing `/history` drops per-row delivery: bounded singleton reads recover exact delivery attribution without guessing from ingest ordinal. Stops explicitly on truncation; filters apply only to returned envelopes.
- Inspect trades, book changes, controls, gaps, references and context in a collapsible docket. Open Resting/Executed on the current primary without seeking, or stage a proved delivery for a deliberate seek. Source/generation/clock changes fence old evidence. No additional poller, recorder, replay engine, event API, durable schema, dependency or preference version.

## How to review

[Offline launch and rollback](operate.md) · [matched production screenshots](gallery.md) · [exact event and continuity comparison](quantitative.md) · [independent product](review-visual.md) and [technical](review-technical.md) findings. The private test-only recording, unredacted film, logs, traces and complete matrices are not PR attachments. A fresh offline state has no managed rows; the registered population does not masquerade as one.

Check both Coinbase and Hyperliquid book/trade gaps. A complete recording can faithfully contain interrupted market continuity. Recovery restores eligible new observations, not missing prints. The docket is not a recording-wide event index or proof of historical chart paint. Existing 15 s ambiguous seek observations remain unresolved. Do not infer live capacity, physical-display readability, exchange latency or Ubuntu candidate qualification from these local results.

**Owner gate:** review the exact local SHA and [retention boundary](retention.md) before authorizing a push or protected PR check. No deployment, release, live operation or PR 5 approval is requested by this proposed text.

**Local verification:** `./tools/check.sh --fast` and `./tools/check.sh --durations=20` passed (2,222 Python, 361 frontend, lint/types/build). Complete actual-backend Chromium: 151 passed, zero failed, three existing live-only skips out of 154; one worker and no retries, native registry empty before and after. [Verification record](verification.md). No candidate Ubuntu job has run.