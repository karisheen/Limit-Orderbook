# Run the local production terminal

Use CPython 3.13.5, uv 0.8.4, Node 22.22.0, npm 10.9.4. From this checkout with the locked packages/browser already cached:

```sh
# The existing implementation checkout has the pinned Node distribution here.
# Omit the PATH prefix if the pinned versions are already on PATH.
export PATH="$PWD/.tools/node/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv-b2"
uv sync --locked --offline --python 3.13.5 --group dev
npm --prefix frontend ci --offline --no-audit --no-fund
npm --prefix frontend run build
REVIEW_STATE="$(mktemp -d "${TMPDIR:-/tmp}/lob-review.XXXXXX")"
"$UV_PROJECT_ENVIRONMENT/bin/python" -m src.workstation.cli serve \
  --port 8043 --state-dir "$REVIEW_STATE"
```

Open `http://127.0.0.1:8043/?source=synthetic-demo-v3-180s` in a disposable browser profile. Python serves the production bundle, HTTP API and WebSocket. No Vite dev server, live venue, existing recording or personal ledger is required. Do not add `--network`; do not select Venue history, which is independent of replay admission. If the port is already occupied, choose a free port rather than reusing an unknown server.

## A five-minute owner review

1. **Market.** Start with the saved analytical view; a fresh profile retains Footprint. Use the native instrument/venue controls or the exact watchlist. For the matched scene, select Coinbase BTC-USD spot, 1m, Order flow preset, Price action → Session trades. Enter `3485` in Delivery and press **Seek** once. Wait for `3485 / 6970`, paused. This is an explicit demo operation; navigation itself never moves this cursor.
2. **Read the pixels.** The observed price is flat at 60,000 USD for both 1m buckets. Volume is 0.41 then 0.48 BTC. Check the bid, ask, latest print, UTC and partial-coverage notices; do not expect a dense production price history from this fixture.
3. **Find functions.** Open the visible function directory or use Cmd+K / Ctrl+K outside editable fields, charts and open overlays. Search for a task or a view; use arrows, Enter and Escape. Finding a preset, layout or instrument should take you to its explicit control, not apply an operation. Expand and collapse the rail; revisit the same market.
4. **Inspect.** Open Microstructure and compare its existing native measurements with the shared grid. Open an existing chart inspector, freeze a native pane, visit another task and return. Verify its evidence remains fenced to the same source/generation. The optional contextual workflow inspector can be closed to regain space.
5. **Other tasks.** Capture & Replay exposes recording eligibility and the shared transport; synthetic playback is not a live recording. Inspect Simulation's paper/accounting forms without submitting them, Research's read-only history, and System's scoped reasons. Inspecting an incident is not recovering it. Native values, not the directory, determine what an operator may explicitly do next.

Stop the disposable server with Ctrl+C. Keep state/logs if investigating a failure. Never delete a real state directory, clear browser storage, or reload an active capture owner as a presentation rollback.

## Reproduce the native image matrix

With that server ready, in a second terminal at the repository root (same pinned `node`):

```sh
CAPTURES="$(mktemp -d "${TMPDIR:-/tmp}/lob-pr2-captures.XXXXXX")"
PLAYWRIGHT_BASE_URL=http://127.0.0.1:8043 \
LOB_CAPTURE_VIDEO=1 LOB_CAPTURE_VIDEO_DIR="$CAPTURES/after/private-video" \
  node tools/capture_shell_frame.mjs after "$CAPTURES/after"
```

Use a **fresh private output root**. Omit both `LOB_CAPTURE_VIDEO` variables for images only. The collector checks native scope/cursor, exact balanced cells, rendered view/paint and real DOM geometry, then exercises the six tasks without operating the session. Raw manifests, videos and interaction images can contain session identifiers; `public/` suggestions still require manual content and metadata inspection. Do not point a collector at this packet or your operating state.

For the historical baseline, run the `before` phase against a disposable export of the qualified main tree served with its own empty state directory. The eight-viewport baseline collection used the expanded viewport/count contract isolated in `735d8a4110`; it did not require checking out or merging a design branch.
