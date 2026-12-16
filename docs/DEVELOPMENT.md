# Tapephase Terminal development

The canonical repository is `karisheen/crypto-microstructure-terminal`.
Existing clones can keep their directory and worktree paths. For an HTTPS
checkout previously pointing to `karisheen/Limit-Orderbook`, update its shared
remote with `git remote set-url origin https://github.com/karisheen/crypto-microstructure-terminal.git`.
Keep historical qualifications tied to their original revisions and builds.

## Runtime and dependency policy

The workstation requires **Python 3.13** (minimum 3.13.0; Python 3.14 and later
are not yet supported). The reproducible CI interpreter is **CPython 3.13.5**.
Use a modern OpenSSL-backed interpreter, not the macOS system Python. CI pins
**uv 0.8.4**; use that version for matching dependency-management behavior.
CI pins **Node.js 22.22.0**; `frontend/package.json` admits Node
**>=22.22.0 <23** and npm **>=10 <11** (the recorded local npm is 10.9.4).
No Docker, database service, exchange credentials, or wallet is needed for the
offline development checks.

`pyproject.toml` owns exact direct dependency pins and the development group.
`uv.lock` is the generated, committed resolution of transitive dependencies;
do not hand-author hashes or silently refresh it during checks. Direct versions
were selected from the existing Python 3.13 upgrade environment, not from an
unbounded latest-version install. `requirements.txt` retains a pip-compatible
list of the same direct runtime and development pins for the Streamlit path;
it is **not** a substitute for the full transitive lock.

From the repository root, install uv and CPython through your preferred native
package manager, then initialize the default environment:

```sh
uv python install 3.13.5
uv sync --locked --python 3.13.5 --group dev
npm --prefix frontend ci
./tools/check.sh
```

To use the existing upgrade environment instead:

```sh
UV_PROJECT_ENVIRONMENT=.venv-upgrade uv sync --locked --python 3.13.5 --group dev
npm --prefix frontend ci
./tools/check.sh
```

The check script honors an explicit `UV_PROJECT_ENVIRONMENT` first, then uses
`.venv-upgrade/bin/python` if present, otherwise uses uv's default `.venv` via
`uv run --locked --offline --no-sync`. To choose the default environment when
both directories exist, run `UV_PROJECT_ENVIRONMENT=.venv ./tools/check.sh`.
Synchronize the selected environment before checking: the script deliberately
does not install dependencies or rewrite the lock. Native setup may download
packages; the tests themselves do not require live exchange access.

When intentionally changing dependencies, update the direct pins in
`pyproject.toml` and `requirements.txt` together, then run:

```sh
uv lock --python 3.13.5
uv sync --locked --python 3.13.5 --group dev
./tools/check.sh
```

Review and commit the generated lock alongside the dependency changes. A
missing or out-of-date lock is an error for normal setup/CI, not permission to
resolve a different environment silently.

## Offline checks and quality scope

`./tools/check.sh` runs these gates in order:

1. Python 3.13 runtime guard.
2. Ruff's conservative `E4`, `E7`, `E9`, and `F` rules plus `ruff format --check`
   on `src/workstation`, `src/market_intelligence`, `src/ui`, `crypto_lob.py`,
   `tests/conftest.py`, `tests/test_legacy_api_client.py`, `tests/test_workstation*.py`,
   `tests/test_intelligence_*.py`, `tests/test_recording*.py`, `tests/test_replay*.py`,
   and Python tools other than the pre-existing `tools/connector_spike.py`. These fast checks run before
   pytest so formatting failures do not wait for the full suite.
3. The complete pytest suite, excluding the `network` marker. Additional script
   arguments are forwarded to pytest. CI passes `--durations=20`, so its log
   identifies the slowest setup, call and teardown phases without a second run.
4. mypy on `src/workstation` and the independent `src/market_intelligence`
   sidecar, including bodies of untyped functions. Untyped third-party dependencies
   may lack stubs (`ignore_missing_imports = true`); project errors are not globally suppressed.
5. Node syntax checks for browser tooling, frontend lint/unit tests, and the
   TypeScript/Vite production build.

The thin Streamlit client shares the native API/core; the duplicate legacy
collectors, reducers and analytics have been removed. Its protocol and exact
presentation regressions run with the native suite. Add any new test naming
family to `tools/check.sh`. Format changed in-scope files before the check.
Equivalent native commands for the current core are:

```sh
uv run --locked --offline --no-sync python -m pytest
uv run --locked --offline --no-sync python -m ruff check src/workstation src/market_intelligence tests/test_workstation_core.py tests/test_intelligence_*.py
uv run --locked --offline --no-sync python -m ruff format --check src/workstation src/market_intelligence tests/test_workstation_core.py tests/test_intelligence_*.py
uv run --locked --offline --no-sync python -m mypy src/workstation src/market_intelligence
```

For `.venv-upgrade`, replace `uv run --locked --offline --no-sync python` with
`.venv-upgrade/bin/python`. Pytest uses strict marker registration, strict
asyncio mode, and function-scoped async fixture loops. Async tests must use
`@pytest.mark.asyncio`; async fixtures must use `@pytest_asyncio.fixture`.

Live-service tests must be explicitly marked `network`. They are excluded by
default and from CI; running them is a deliberate separate action:

```sh
uv run --locked --offline --no-sync python -m pytest -m network
```

Use `python tools/probe_feeds.py --live` and
`python -m src.workstation.cli record --network` for real public-service checks;
see the README for venue/asset selection and capture replay. The old
`tests/smoke_live.py` and its separate collectors were retired.
Offline fixture success is not live-feed validation.

### Display-only development boundary

The display profile uses the existing production frontend and native API, not a
separate browser feed client. See the [operator guide](live-display/README.md),
[research](live-display/research.md), [admission](live-display/admission.md) and
[wire contract](API.md#display-only-profile). With locked dependencies and
production assets already prepared, the offline development launch is:

```sh
UV_PROJECT_ENVIRONMENT=.venv .venv/bin/python -B -m src.workstation.cli display --authored
```

Authored source metadata and protocols are synthetic, even though session mode
is `live`. Development must stay on numeric loopback with one document owner;
no provider requests, credentials, capture, orders, real-data screenshots or
telemetry. The distinct operator-attested path is not a development shortcut
or provider consent. Ordinary `serve --network` and live qualification remain
blocked by their earlier admission requirements. Personal public display and
authenticated account/trading permissions must not be conflated. The
[eligible four-hour operator example](live-display/README.md#human-public-use-only-with-independent-permission)
and limited personal observation are separate from earlier authored QA:
simultaneous Coinbase Advanced/Kraken BTC/ETH/SOL spot USD quotes and intermittent
Coinbase BTC-USD primary book/tape eligibility do not qualify Kraken native
analytics or guarantee continued availability. No new unattended access is authorized.

The shared transport authority caps 10 in-flight plus active WebSockets and,
per trailing 900 seconds, 120 dials, 960 subscription messages, 240 HTTP starts
and 256 MiB charged application payload. `DisplayTransport` accepts
`max_subscriptions=960`, lowerable for authored tests. Charge before send,
including heartbeat subscriptions and reconnects, separately from active logical
subscriptions; retain protocol pacing. The 960 ceiling is 120 × eight mean
messages for multi-topic subscribers, not a per-dial grant. Keep
`budget.subscriptions` cumulative and never reset stale credit wholesale.
Preserve 8 MiB transport/1 MiB quote message limits, four owners, 48 watches per
owner and 64 distinct aggregate watches. Public/authored defaults are 3600/900
seconds with an explicit maximum of 28800; aged-out traffic cannot reopen an
expired, exhausted or denied authority.

Coinbase/Kraken heartbeat controls attest transport, not fresh checked depth or
genuine trades. Quote recovery does not establish native book/tape eligibility;
`owner_busy` cached presentation is diagnostic, not recovery evidence.
Keep the frozen authored baseline and earlier qualification unchanged.

Display HTTP routes enforce the restricted capability set and no-store policy
independently of frontend navigation. Restrictions also apply after switching
to demo/replay. Keep ordinary workflows unchanged; ephemeral display preferences
must neither load market observations from persistent browser storage nor
overwrite the user's ordinary preferences. Quote watches, primary selection and
analytical comparison/context actions have separate owners and explicit intent.

The display-only live browser explicitly negotiates
`presentation=references-v1` on its WebSocket. HTTP and unnegotiated sockets
remain plain v1, including display demo/replay. This packs repeated immutable
analytics provenance by identity within one completed snapshot, not across
Frames or owners; it does not reduce analytical event coverage or precision.
Hydration validates the table and indices before handing the ordinary Frame
to existing consumers, refuses malformed references without previous-frame
fallback, and keeps receipt timing before parse/decode and ACK after committed
presentation's two visible animation-frame opportunities. See the
[serialization contract](API.md#opt-in-display-websocket-serialization).
This transport refinement is not evidence of improved market coverage or a
change to upstream native subscription ownership.

Display browser cases import `test` from `./display-fixture`; the `{display}`
fixture supplies `{page,origin,api}` already opened and connected. Use its
existing owner instead of creating another session or server, and preserve
forbidden-call aborts. Authored protocol correctness, screenshots and local
timings are software evidence only, not provider availability, rights or
performance qualification. Keep frozen earlier receipts intact and report
only actually observed candidate checks; no new gate result is asserted here.

#### Reproducing authored display measurements

Retain `tools/measure_display.mjs --output DIR` as the offline production-browser
characterization path, separate from correctness gates. Provision the checkout's
locked Python/Node dependencies, production frontend build and Chromium first;
the measurement does not install or build them. Run from the checkout containing
the script and those assets, with an absolute Python environment path. Each
output leaf must be new, private and outside the checkout (including through
symlinks); its parent must already exist. For example:

```sh
umask 077
private_root="$(mktemp -d)"
UV_PROJECT_ENVIRONMENT="$PWD/.venv" node tools/measure_display.mjs \
  --output "$private_root/candidate"
```

For the PR10 baseline, use a **separate provisioned checkout/build at
`b1c4b9c91095ebb7aaab8334ea0cba9388bfe4a0` (`b1c4b9c9`)**. Place the same
measurement script at `tools/measure_display.mjs` there, and run from that
checkout with its own environment/assets:

```sh
UV_PROJECT_ENVIRONMENT="$PWD/.venv" node tools/measure_display.mjs \
  --output "$private_root/pr10-baseline" --baseline
```

`--baseline` selects that revision's authored `tools.pr10_controlled` backend
and status instrumentation, not a public feed or an emulation of the old app
using candidate assets. Do not mix PR10 assets with candidate code.

To isolate presentation cost instead, run **without `--baseline`** on two
private copies of the same display backend. For the plain arm, install only
the production `frontend/dist` built separately at the
[plain UI revision](live-display/qualification.md#what-was-compared); this
client requests plain v1. For the packed arm, use the matching candidate UI.
Run plain / packed / packed / plain serially with fresh output leaves, the
same toolchain, viewport and observation definitions. Record the exact two
builds; this tests a presentation change, not two entire releases. Never
overwrite another checkout's assets or frozen receipts.

The tool owns one fresh Chromium document and a private numeric-loopback
backend, with route guards, service workers blocked and no credentials
forwarded. Sources must positively identify as synthetic. No public provider
requests, capture, orders, persistent preference injection or app-state patches
belong in this procedure. `summary.json` is a private receipt of observations,
errors and cleanup, not raw market payloads; keep output outside git. The
temporary runtime is removed during cleanup. This authored procedure retains
the [earlier admission decision's](live-display/admission.md) zero-provider-request
scope; it is not a current personal-display traffic allowance.

Interpret the receipt narrowly:

- Launch timing starts at backend spawn after Chromium setup and includes
  health/source checks. The document-start visible-touch receipt and its two
  animation-frame opportunities are distinct from native readiness.
- Native receipts independently require a verified, valid two-sided current
  book and a current non-history trade from the owned stream. Join these to
  visible DOM readiness by exact instrument, session and generation; book-only
  success, quote warmth or matching tickers are insufficient.
- Each of four serial ETH/BTC selection timings starts immediately before the
  actual UI click, including actionability cost, and requires the new
  generation. Revisits reacquire native ownership; they are not shared-owner
  warm switches. The display run also selects a previously unmonitored native
  instrument and explicitly admits 48 quote watches without adding native
  depth/trade ownership.
- The idle dwell requests **3,500 ms**; the display-only 48-watch dwell requests
  **1,000 ms**, after admission. `raf.duration_ms` is the animation-frame
  observation window; `elapsed_ms` spans the before/after resource samples and
  includes sampling overhead. Neither is a sustained-load or long-session
  measurement.
- Pair control/candidate receipts by scenario and ordinal, retaining each run's
  own owner/generation joins. Never join unrelated owners across runs or
  reissue a selection/watch mutation to manufacture a missing timing. Inspect
  the completed owner evidence after interruption; incomplete joins remain
  unavailable, not zero. Preserve the original move and report its failure.
- HTTP bytes are CDP `encodedDataLength`; WebSocket bytes are decoded payload
  bytes, not network wire size. CPU is sampled process CPU (Chromium deltas
  cover surviving sampled processes), RSS and JS heap are point samples, and
  renderer task/script/layout durations can overlap. Sampling and observer
  delivery add overhead; two animation frames do not prove physical paint or
  exchange-to-screen latency.
- Read errors and cleanup before comparing results. Document retirement,
  empty session ownership and backend join are separate cleanup obligations;
  baseline physical readers must also drain. Emergency deletion cannot turn
  failed natural retirement into a passing run. Reconnect timing is not
  exercised, and short-run resource deltas do not establish leak freedom.

This is a reproduction procedure, not a new receipt or a performance-improvement
claim. Compare retained, actually observed paired results before reporting an
improvement; authored results never qualify provider performance or rights.

### Pre-push protection

After synchronizing the locked Python and frontend dependencies, enable the
versioned hook once per clone:

```sh
git config --local core.hooksPath .githooks
```

The hook runs `./tools/check.sh --fast` against the working tree. It keeps the
Python/Ruff and tool-JavaScript syntax checks, one real offline capture/inspect/
raw-and-normalized replay test, and the frontend numeric-formatting tests.
It blocks the push on failure; it does not install dependencies or modify files
to fix failures. To exercise the hook without uploading anything:

```sh
.githooks/pre-push
```

While editing, run the tests for the behavior you changed directly, e.g.
`.venv-upgrade/bin/python -m pytest -q tests/test_workstation_cli.py -k record`.
`--fast` is a fixed smoke check, not changed-file test selection. For the full
local offline gate (including mypy, frontend lint, unit tests and build), run
`./tools/check.sh` without `--fast`.

Commit the intended changes before pushing: this gate checks the current working
tree, not every historical commit or an independently selected ref. Hooks can be
bypassed and do not replace GitHub checks. CI additionally launches real
offline servers and runs the sharded Chromium workflows; wait for that run
before treating a push as verified.

The desktop redesign push `e3d1f36` failed after 1,302 passing Python tests because
one candle API test payload did not meet Ruff formatting. The payload formatting
was corrected, the shared gate was reordered to fail fast, and the hook's
rejection path was exercised with a temporary unformatted file (exit 1 before
pytest). The temporary probe was removed; the existing formatter gate remains
the regression protection rather than a test that inspects source formatting.

### GitHub CI and protected main

The **Offline checks** workflow runs for pull requests and pushes to `main`.
Feature-branch pushes do not start a duplicate run; open a pull request to get
the required remote check. A newer commit cancels obsolete work for the same
pull request or main branch, while different pull requests have separate
concurrency groups. All jobs run on Ubuntu 24.04 with read-only token
permissions; there is no automatic deployment.

- `checks` runs the unchanged `./tools/check.sh --durations=20` and records
  Playwright discovery (`--list --forbid-only`) as the compact
  `chromium-coverage-discovery` artifact.
- Three Chromium jobs run in parallel with it, one file-level Playwright shard
  each (`--shard=N/3`), one worker and zero retries, through
  `bash tools/chromium.sh "N/3" "$RUNNER_TEMP/chromium"`. Each uploads only its
  `report.json` receipt as `chromium-coverage-N` after the session registry
  empties and teardown succeeds. Failure evidence includes the backend log,
  `test-results/` and the Playwright receipt if one was produced, not backend state.
- The required `offline` aggregate always runs, fails if any dependency did not
  succeed, downloads every `chromium-coverage-*` artifact and verifies with
  `tools/chromium-report.mjs` that the shards partition the discovered tests.

Current browser discovery is **220 tests**, with a **220-test minimum floor**.
Preserve the original three live-only skips in `recording.spec.ts`,
`source-experience.spec.ts` and `streaming-metadata.spec.ts`, and exactly one
attempt per discovered case (zero retries). A reconciled successful offline
receipt therefore accounts for 217 passes and those three skips; discovery
alone is not a passing receipt. The earlier 208-test inventory (205 passes,
three skips) is historical, before Phase IV.6. Reconcile the candidate's actual
discovery against all shard receipts without weakening the floor, exclusions
or existing gates. CI never enables live sources.

Shards run on isolated runners rather than as extra Playwright workers against
one shared backend. `serve` is a single-worker process whose sessions, leases
and operator state are shared, so concurrent workers would interleave scenario
state. A separate backend, port and output folder per shard keeps every
scenario, deadline and gate unchanged. Browsers are installed per job rather
than restored from a cache, following Playwright's CI guidance. Use hosted job
durations for CI timing claims; local timings depend on the machine and are not
comparable.

The committed **Protect main** repository ruleset declares:

- A pull request rather than a direct push.
- The `offline` status check from the **GitHub Actions** integration, with the
  branch up to date before merging. Keep this job name stable; renaming it also
  requires updating the ruleset.
- Resolution of review conversations.
- No branch deletion or non-fast-forward updates (force pushes).

There are no configured bypass actors, including administrators. Required
approvals are zero so a solo maintainer can merge their own pull request after
checks pass; this is not a mandatory independent-review policy. Administrators
can still explicitly change repository rules through GitHub settings.

Normal contribution flow:

```sh
git switch -c descriptive-branch-name
# Make and commit the intended changes.
git push -u origin HEAD
gh pr create --base main
gh pr checks --required --watch
gh pr merge --squash
```

The policy source is [`.github/main-ruleset.json`](../.github/main-ruleset.json).
Committing that file does not apply GitHub settings automatically. An authorized
administrator can update the existing ruleset explicitly:

```sh
gh api --method PUT repos/karisheen/crypto-microstructure-terminal/rulesets/26781442 \
  --input .github/main-ruleset.json
gh api repos/karisheen/crypto-microstructure-terminal/rules/branches/main
```

Use the effective-rules response to verify enforcement. The local pre-push hook
is supplementary; bypassing it does not bypass the server-side merge rules.


## Market-intelligence sidecar

`src/market_intelligence/` owns the independent local catalog and exact research
projections. `GET /api/v1/intelligence/view` is an additive bounded read, not a
native session command or an acquisition endpoint. The operator must explicitly
set `LOB_INTELLIGENCE_ROOT` to an existing admitted local catalog; leaving it
unset returns typed unavailable evidence without creating directories or
downloading data. See the [operator guide](market-intelligence-pr8/README.md)
and [query contract](API.md#market-intelligence-research-view).

Keep catalog publication identity, local knowledge time and valid market time
separate from native source/session/generation/cursor. The browser's request
generation only rejects obsolete research completions; native lifecycle fencing
does not turn archive events or independent arrivals into replay deliveries.
The UI consumes server exact values and bounded tiles, with no browser economic
recomputation or calls to Paper. Source acquisition and grants are explicit
operator work, never startup, navigation or GET side effects.

Sidecar regressions use the `tests/test_intelligence_*.py` family included in
the shared Ruff and offline pytest scope; mypy includes the sidecar package.
Run focused tests for changed behavior before the shared gates. Controlled
fixtures exercise software contracts only: keep their provenance visible and
do not report fixture success as real-source coverage, acquisition permission
or a current gate result. Private catalogs and source packets stay outside git.

## Unified frontend and native session

Install the committed npm lock before running the shared checks:

```sh
npm --prefix frontend ci
npm --prefix frontend run build
```

The check script also recognizes the local Node installation at
`.tools/node/bin`. CI installs Node 22 and uses `npm ci --prefer-offline` with
the committed lock. Only dependency downloads are cached, not `node_modules`,
virtual environments, or a running server. Installation may access package registries;
no live-market probe belongs in the offline CI job.

The `/` entry is one crypto terminal backed by Python. The shell, studies,
native charts and workflow drawers share one native session per browser
document. There is no separate browser exchange client or alternate workspace
route. `?source=<catalog ID>` requests a source in that same terminal.

For development, start the API and Vite in separate terminals:

```sh
uv run --locked --offline --no-sync python -m src.workstation.cli serve
# In another terminal:
npm --prefix frontend run dev
```

Open `http://127.0.0.1:5173/`. Vite proxies `/api`, including WebSocket upgrades,
and `/health` to `127.0.0.1:8000`; port 5173 is strict. The ordinary
`serve --network` option enables public crypto discovery/collection technically, but
is not an authorized development launch; the
[live-admission block](live-market-reliability-pr10/live-admission.md) still
applies. Without it, the server offers
the explicitly synthetic offline demo and configured recordings. The Python
server serves `frontend/dist` at `http://127.0.0.1:8000/` after a production
build. Vite alone or `vite preview` does not provide the session API.

`serve` binds only to loopback, uses one Uvicorn worker, defaults to eight
sessions and persists operator state under `data/workstation-state`. Do not
launch multiple API workers or a second collector to scale browsers: session
and managed-recording leases share the runtime's feed registry. Recordings own
independent leases; browser display lifetime is not recording ownership.

For local browser workflows, build the assets the backend serves and install
the headless Chromium shell explicitly:

```sh
npm --prefix frontend run build
npm --prefix frontend exec -- playwright install --only-shell chromium
# With the API running on its default port:
UV_PROJECT_ENVIRONMENT="$PWD/.venv" npm --prefix frontend run test:e2e
```

To reproduce a CI shard, use a fresh private output folder and an absolute
`UV_PROJECT_ENVIRONMENT`. The runner starts its own offline backend on
`CHROMIUM_PORT` (default 8000) and creates the folder with `report.json`,
`terminal.log` and `test-results/`:

```sh
set -e
out="$(mktemp -d)"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
CHROMIUM_REPORT="$out/discovery.json" npm --prefix frontend run test:e2e -- \
  --list --forbid-only --reporter=../tools/chromium-report.mjs
for n in 1 2 3; do
  CHROMIUM_PORT=8010 bash tools/chromium.sh "$n/3" "$out/chromium-$n"
done
node tools/chromium-report.mjs "$out/discovery.json" "$out"/chromium-{1,2,3}/report.json
```

Shards from one checkout run one after another. Concurrent local shards need
separate checkouts and runtimes, distinct `CHROMIUM_PORT` values and private
output folders. `tools/chromium-report.mjs` is both the Playwright reporter and
the standalone verification CLI and uses only Node builtins.

CI installs `--with-deps --only-shell chromium` in each Chromium job. Browser
installation may access the network; offline scenario execution does not
thereby become a live-provider check, and no live tests run in CI.

`frontend/src/integration/` connects the shell to the native session and
reuses the chart/workflow components. `frontend/src/orderflow/` owns the shell
and display-only studies; `@/` resolves there. Its market-data bridge consumes
native session events, not exchange WebSockets. Plotting may use floating-point
coordinates; exact costs, analytics, paper accounting and replay remain Python
responsibilities. Never feed display aggregates back into financial inputs.
Session/generation/source/instrument boundaries invalidate obsolete evidence.
Changing display studies must not create a second native session.

The Price chart uses the native `/candles` series; perpetual session-trade
views can also query `/positioning` for admitted Hyperliquid context. Venue
candle history does not acquire fabricated funding/OI backfill. OI/funding
overlays share the chart's price/time geometry while retaining their own units,
quality and exact source identity; related-underlying context is never relabeled
as the selected instrument. The order-flow bridge's retained-trade plotting
candles/studies below are display-only, not a second authoritative candle or
financial engine.

The bridge polls `POST /api/v1/market-data` with the existing session/generation,
about every 150 ms when caught up, draining `has_more` sequentially without
overlapping reads. Carry both exclusive cursor components: `after_delivery`
(string) and `after_event` (number), initially `'0'` and `-1`. Advance from the
returned cursor even for empty trade pages. Merge additive `boundaries` and
`trades` by cursor (boundaries first on ties); compare each trade's
`source_identity:{session_id,segment_id,clock_id,connection_epoch}` per stream
across pages. A boundary or identity change removes that stream's obsolete
trade inputs and rebuilds trade studies, preserving unrelated streams and
independent depth/OBI. Ordinary heartbeats and book-only controls are not trade
continuity resets. Cursor `gap` clears obsolete retained trade history; native
ownership changes reset all caches. Mixed pagination counts trades and
boundaries, with one event's fan-out group kept atomic.
Replay is fenced at the native delivery cursor and source clock. Books are
current snapshots, not snapshots at the page cursor. Use native level/trade
`base_quantity` and `quote_notional`, preserving nulls, quality and eligibility
instead of inferring derivative units in JavaScript.

Display recomputation retains the latest 100,000 exact cohort trades and
discloses truncation. This browser bound is distinct from native live history
(4096 batches / 8 MiB) and per-request scan/trade bounds. Unknown-side prints
contribute total volume but zero delta; subscription-history prints retain tape
provenance but are excluded from ordered studies. See
[API](API.md#native-market-data-delivery) for cursor, valuation and size limits.

Timeframe, tick/indicator and venue changes recompute retained trade inputs
without creating sessions or erasing independent depth/OBI history. A changed
depth cohort resets depth history separately. Busy/unusable polling state pauses
requests without clearing same-owner caches or cursor; retained evidence is
not a claim of freshness. Scope changes still fence all old evidence.

### Measuring task navigation in Chromium

Use an isolated offline production server with the synthetic demo ready, the
locked frontend toolchain, and a fresh private result directory. The measurement
tool opens its own Chromium and runs real navigation without seeking, changing
assets or seeding preferences. This is not a substitute for the protected shards.

```sh
umask 077
out=$(mktemp -d)
for run in 1 2 3; do
  for width in 1440 1920 390; do
    node tools/measure_navigation.mjs http://127.0.0.1:8000 "$out/$run-$width" "$width" 2
  done
done
node tools/measure_navigation.mjs http://127.0.0.1:8000 "$out/long" 1440 30
node tools/measure_navigation.mjs http://127.0.0.1:8000 "$out/trace" 1440 1 --trace
```

Keep reports, traces, screenshots, HTTP bodies and session IDs private. The
separate diagnostic run counts React commit callbacks, not render CPU. Treat
CDP durations as overlapping renderer measurements, not end-to-end latency.
Read failures, cancellations, outliers, cleanup and missing request sizes before
aggregating `report.json`. A 304 conditional response can have a Chromium
request-aborted event after delivery of the status; both remain recorded.
`browser-raw.json` retains all frame gaps including evidence capture.

### Workload ownership and query isolation

The analytical sink keeps its **256-delivery / 128 MiB** admission limits.
Residency accounting deduplicates immutable books, side tuples and levels
across queued and in-flight deliveries, including tracking overhead; it does
not drop/coalesce admitted analytical events. Genuine overflow remains an
explicit failure. This is separate from live market-history retention and the
recorder's **4096-item / 128 MiB** queue.

Catalog responses are encoded on the catalog worker and retained in a bounded
**8-scope / 64 MiB** LRU keyed by metadata/readiness. React keeps URL-scoped
ETags within its current lifecycle; an unchanged validated request can return
304 without downloading/reparsing the union. Scope changes and refresh errors
must not reuse an unvalidated or unrelated catalog. Full responses remain
available to clients without conditional requests.

Historical Paper run listing uses a catalog-worker-owned **read-only** SQLite
connection, not the active analytical owner. Its **1000-entry / 8 MiB** summary
cache admits only fully validated durable payloads and checks their SHA-256
identity on subsequent reads; changed bytes revalidate even with the same
revision. Current database revisions are returned, and configuration/resume
loads remain strict and uncached. The read-only connection performs no
creation/migration/pragma writes and closes on its owning thread.

Live market-data requests freeze a completed prefix under the session owner,
then page, value and construct DTOs on the existing read worker, outside the
analytical lock. Immutable books/events are shared; admission, clock-origin
and retention maps are copied read-only. Lifecycle/generation checks fence
the result and bound each session to one captured query input. Replay retains
its thread-affine reader on the replay owner. Hot session-frame and market-data
JSON responses are also encoded off the event loop; this is not permission to
move a mutable replay reader or ledger between workers.

These changes isolate observation workload; they neither establish unlimited
capacity nor change exact native financial rules. Paper supports funded spot
and explicitly configured isolated one-way perpetual IOC simulation where
pinned contract metadata supports the economics. Browser controls never become
an order executor, funding-arbitrage strategy or automated market maker.
See [Architecture](ARCHITECTURE.md) and the scoped measurements in
[Core performance](CORE_PERFORMANCE.md#current-workload-isolation-and-retained-measurements).

### Market evidence and live access

The footer does not turn exchange-to-collector wall-clock differences into
latency or severity. **Coverage** uses a retained primary print from the same
native frame; it subtracts exact wall-clock nanoseconds before converting the
signed difference to display milliseconds. Missing timestamps remain missing.
Synthetic and recorded clocks are labeled, not calibrated. Same-clock pane
freshness and browser residency remain separate observations.

No frontend environment settings or exchange API keys are required. Public
crypto collection is enabled on the server, not through browser credentials.
USD, USDT and USDC remain separate assets; removing fiat currency products does
not remove the need for explicit quote-conversion evidence in exact comparisons.
Runtime attribution and licenses remain in
`frontend/public/THIRD_PARTY_NOTICES.txt` and `frontend/public/licenses`.
Node tests use `tsx` with the same aliases. Keep protocol fixtures offline;
actual provider availability, symbols and sustained collection require separate
live evidence, not a successful build or fixture run.
Public crypto discovery excludes Bybit linear TradFi stock/ETF/commodity/forex
classifications and Bitget RWA/non-perpetual futures rows without rewriting
crypto contract metadata. Provider/market coverage is listed in
[README](../README.md#public-crypto-coverage).

Binance spot/USDⓈ-M and Bybit spot/linear metadata requests have independent family
deadlines. Preserve complete successful families and their exact specifications;
do not turn a sibling's HTTP restriction, timeout or incomplete pagination into
empty successful metadata or whole-venue success. Catalog evidence must retain
`metadata:<api_family>` and distinguish aggregate `metadata="partial"` from
exact-product probe readiness. Bybit's configured `api.bytick.com` is an
[official equivalent mainnet endpoint](https://bybit-exchange.github.io/docs/v5/guide),
not a regional bypass. Do not add synthetic products or hidden exchange fallback.
OKX public WebSocket uses TLS port 443; provider `notice` envelopes are neutral
informational controls, not errors, subscription acknowledgments, heartbeats or
market observations. See [adapter availability](ADAPTERS_ASIAN.md#metadata-and-identity)
for publication and failure semantics.

Runtime-owned live catalogs call `seed_streaming()` before a separately owned
metadata task; injected registries are not silently seeded. Shutdown joins that
task. Keep streaming-only precision unknown, preserve protocol numeric validation,
and gate financial consumers with `instrument_metadata_unverified`. REST denial
must not disable a working WS channel. Bootstrap Binance spot uses top20 snapshots
without the verified 5,000-level REST bridge. Metadata enrichment must not relabel
existing stream/capture evidence; book/trade metadata versions can differ.
Metadata collision checks use a per-batch native-identity lookup, not repeated
full-catalog scans. The venue/instrument pickers likewise memoize indexed options;
large exchange catalogs must not add quadratic work to startup or frame updates.
`test_workstation_source_startup.py` covers pending discovery, shutdown and shared
lease enrichment; `streaming-metadata.spec.ts` exercises native live candidates and
financial capability gates when a live source exposes them.

Managed recording controls use `GET /api/v1/recordings` and session/generation-
fenced `POST /api/v1/recordings/start` and `/stop` (stop also takes `id`).
Mutations return the list plus `recording_id`; each row's nullable `session_id`
identifies its active terminal owner, not the recording manifest session.
Only that owner may stop it, including after a feed failure. A row's
incomplete/error status alone does not mean its recorder has stopped.

Start accepts exactly two scope values: `instrument` (default), all currently
owned primary-instrument keys including reference/context channels; and
`cohort`, all currently owned native session keys, not only visible chart venues.
The default does not force unrelated cohort channels. Scope and keys freeze at
start; `RecorderBinding` owns independent leases, so later selection or cohort
changes do not retarget capture. Rows persist `scope`, `instruments` (native IDs)
and `channels` (`{venue,instrument_id,stream}`, where `stream` is a channel name)
for restart discovery. Limits are 24 instruments, 48 channels/keys and 64 KiB
managed metadata, one active capture per session, two active per server,
64 retained entries and 128 MiB per capture. Capacity returns 429; no
deletion/eviction API is exposed. Session close and server shutdown finalize
captures. Cancellation-shielded mutations can commit despite a disconnected
caller; inspect before retrying. Metadata is not evidence of receipt: missing
channel evidence and incomplete captures do not become complete through either
scope, successful stop or restart.

The server chooses opaque paths under `--state-dir/recordings`; browsers supply
no paths. Only complete verified captures become catalog replay sources,
immediately after stop and again through restart discovery. Incomplete/error
reasons remain visible. Preserve the state directory for captures, paper,
journal and research; embedded temporary runtime state is not persistent.
See [managed recording API](API.md#managed-recordings).

An isolated native browser run may set
`PLAYWRIGHT_BASE_URL=http://127.0.0.1:8011` after starting
`serve --port 8011 --state-dir /tmp/orderbook-smoke`.

`frontend/e2e/recording.spec.ts` includes offline synthetic-source rejection and
an explicitly opted-in real-live capture/replay scenario. The live case is
skipped by default. To opt in, start a `serve --network` backend and set
`PLAYWRIGHT_RECORDING_SOURCE_ID` to its exact ready native live source ID:

```sh
PLAYWRIGHT_RECORDING_SOURCE_ID=live npm --prefix frontend run test:e2e -- recording.spec.ts
```

Use the actual catalog ID if it differs from `live`. Optionally set
`PLAYWRIGHT_RECORDING_INSTRUMENT_ID` to an exact streamable native instrument ID
to exercise a particular public market rather than automatic startup selection.
The source must expose at least two instruments and a working real collector;
the test does not mock market data or waive fresh-book/capture-integrity checks.
It exercises durable recording, so use a dedicated state directory.
This command is an opt-in procedure, not a claim that live verification passed.

The supported thin Streamlit client requires a separately running loopback API:

```sh
uv run --locked --offline --no-sync python -m src.workstation.cli serve
# In another terminal:
uv run --locked --offline --no-sync python -m streamlit run crypto_lob.py --server.address 127.0.0.1
```

The default backend is an offline synthetic demo. Streamlit does not contact
exchanges or start collectors; public live data requires an explicitly started
`serve --network` backend. See [LEGACY](LEGACY.md) for exact selection, source
labels, document ownership, request bounds and unavailable-state recovery.
