# Proposed GitHub pull request — not opened

**Title:** Make task navigation and function discovery the frame of the order-flow workstation

**Base:** `main` · **Topic:** `feat/terminal-b2-navigation`

## Why

On merged PR 1 the actual 1080p candle field began 385 CSS px below the top of the viewport. Operators had to scan source controls, replay transport, statistics, layout controls and workflow tabs before reaching market evidence. Move those entry points into a task rail, command header, compact market context, shared transport/status band and optional inspector. Make the existing grid—not a second desktop—the place to analyze the market.

## What changes

- Six destinations: Market, Microstructure, Capture & Replay, Simulation, Research and System. Market and Microstructure share one configurable grid; Microstructure initially exposes native Core analytics. The other destinations open existing workflows. There is no destination-specific session or duplicated order-entry surface.
- A keyboard-accessible function directory searches an explicit registry. Choose a chart view to change presentation, or find a control to use it. Searching for an instrument, preset or saved layout never selects/loads it. No directory path can execute a recording, seek, reconnect, paper order, journal or alert write.
- The existing chart/side-panel grid has a coupled, validated resize handle for compatible arrangements. All five presets, eight panel IDs, keyboard/touch editing, named layouts and legacy preference migrations remain. Source/clock/capture/ledger semantics, six theme IDs and both preference schema versions are unchanged.
- Real primary bid/ask evidence is labeled separately from the display Last. Long and secondary observations have explicit access. The contextual analytical inspector and native workflow pages retain drafts and pane ownership without permanently taking chart space.

## Evidence and boundaries

[Matched renders, geometry and review index](README.md) · [verification, including failed attempts](verification.md) · [product](review-visual.md) / [technical](review-technical.md) reviews · [control map](controls.md) · [local operating instructions](operate.md).

**Local checks:** `./tools/check.sh --fast` and `./tools/check.sh --durations=20` passed (2,221 Python, 287 frontend, lint/types/build). Complete actual-backend Chromium: **125 collected, 122 passed, 0 failed, 3 existing live-only skips**, one worker, zero retries. The matched 1080p candle field starts at y=144 (previously 384.58) and is 366px high (previously 236).

Evidence is the built frontend plus the native offline synthetic source at a matched admitted prefix. Two flat 1m candles are two observations, not a dense exchange history or a performance claim. PR 2 does not implement new chart lenses/footprint rendering, a capture catalog redesign, new accounting or expanded telemetry. Candidate Ubuntu CI, any push and the PR itself require separate authorization. No live connection or release is requested.
