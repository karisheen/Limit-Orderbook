# PR10: one exact market, honest readiness

**Open the [controlled Kraken preview](#controlled-preview-authored-synthetic-never-deploy) for local owner review.** It uses the production desk with authored BTC/USD inputs, not an exchange connection. See [reliability measurements](qualification.md) and the separate [live-admission decision](live-admission.md).

## Controlled preview: authored synthetic, never deploy

Use the provisioned Python 3.13.5 and Node 22.22.0 / npm 10.9.4 environments.
The command assumes `.venv-b2`, `.tools/node/bin` and `frontend/node_modules`
match the lockfiles. No installs, credentials or provider access.

From the repository root, in a new terminal:

```sh
umask 077
ROOT="$(pwd -P)"
PRIVATE="$(mktemp -d "${TMPDIR:-/tmp}/lob-pr10.XXXXXX")"
PRIVATE="$(cd "$PRIVATE" && pwd -P)"
PYTHON="$ROOT/.venv-b2/bin/python"
NODE_BIN="$ROOT/.tools/node/bin"
test -x "$PYTHON" && test -x "$NODE_BIN/node" && test -x "$NODE_BIN/npm" || exit 1
mkdir "$PRIVATE/home" "$PRIVATE/tmp" "$PRIVATE/state"
printf 'Private state and logs: %s\n' "$PRIVATE"
env -i PATH="$NODE_BIN:/usr/bin:/bin" HOME="$PRIVATE/home" TMPDIR="$PRIVATE/tmp" \
  npm --prefix "$ROOT/frontend" run build >"$PRIVATE/build.log" 2>&1 || exit 1
env -i PATH="$NODE_BIN:/usr/bin:/bin" HOME="$PRIVATE/home" TMPDIR="$PRIVATE/tmp" \
  PYTHONDONTWRITEBYTECODE=1 "$PYTHON" -m tools.pr10_controlled \
  --port 8019 --state-dir "$PRIVATE/controlled" >"$PRIVATE/controlled.log" 2>&1
```

Open **http://127.0.0.1:8019/?source=live** in a fresh browser profile. Check
**SYNTHETIC LIVE**, **Kraken BTC/USD**, and the independent book and trade lanes.
The test-only backend rejects non-loopback networking and serves the built
`frontend/dist` application. State/logs are private and separate from existing
worktrees and captures. Ctrl-C stops your backend. Never deploy this fixture
or start ordinary `serve --network` under the bounded pilot authorization.

## Three actions to inspect the desk

1. **Watchlist → Pinned markets / Discover all**: search the exact native row;
   **Inspect market** is passive, **Pin / Unpin** only saves its identity, and
   selecting the row explicitly changes primary. Pins are separate from named
   layouts; previously observed rows say when they are no longer subscribed.
   Live opens on pins; demo/replay opens on its own catalog. For a fresh live
   session, the only automatic choice is verified,
   eligible `kraken:spot-v2:spot:BTC/USD`, when present. A saved unavailable ID
   stays refused; no venue, quote, perpetual or demo substitute is selected.
   Read book and trade lanes separately: metadata, socket connection and a
   successful selection are not current observations. Unchecked is not healthy.
2. **Price → Inspect 2D resting + prints → Inspector → Exact data / quality**:
   inspect native price × time with retained prints/BBO, then an exact execution
   reference. **Print-size scale ceiling** is independent of resting color.
   Depth samples exist only where observed; holes stay blank. Disappearing size
   does not identify a fill/cancellation/spoof, and clustered dots are not one print.
3. **Price → Inspect retained print**: **Retained actual print · independent
   receive clock** separates the inspected execution's receive/exchange clocks
   from the current book. Unknown side remains unknown. **15m focus / Retained
   hour / Retained day** changes loaded price context, not the flow/depth horizon;
   hour/day require sufficient retained span. Candle exchange time is not native
   receive time. Inspection neither seeks replay nor makes stale depth current.

Price may keep updating while tape/depth is stale or incomplete. Read each lane's
supplier, native unit, clock, age and horizon; no candle-derived footprint or
forward-filled wall repairs missing observations. Open **System** for raw
source/receive UTC, native key, mode/generation, gap range, retry/provider response
and full reason codes. Reconnect can restore current state, not a lost prefix.

## Explicit scope, not a watchlist collector

The fresh Kraken primary owns **two canonical keys only: book and trades**.
**Add comparison / Remove comparison** independently admits a named market;
**Add context / Remove context** admits capable exact-native context. Both use
`POST /api/v1/comparisons` with `session_id`, `generation`, `instrument_id`,
`enabled` and `scope: 'market' | 'context'`. Neither replaces primary nor resets
its generation/history. Other capable products must be explicitly chosen;
a related Hyperliquid perpetual is never automatically acquired. Browsing,
pinning, changing charts and enabling OI/funding presentation do not subscribe.

On an independently authorized live backend, **Discover all → Venue to discover
→ Discover this venue** explicitly checks one official venue catalog. Opening
Discover all reads local status, not a provider fanout. The startup Kraken
pair-specific metadata reference is not a whole-venue or live-channel result.
Discovery is provider traffic and is **not** authorized by this offline guide.

## Ordinary offline demo

To use the original paused synthetic demo instead, stop the controlled preview
and use the same build and private environment:

```sh
env -i PATH="$NODE_BIN:/usr/bin:/bin" HOME="$PRIVATE/home" TMPDIR="$PRIVATE/tmp" \
  PYTHONDONTWRITEBYTECODE=1 "$PYTHON" -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$PRIVATE/state" >"$PRIVATE/server.log" 2>&1
```

Open **http://127.0.0.1:8000/** and press **Play** to advance it. **Auto** or
**Observed flow** uses only delivered trades; demo and replay refuse external
ticker history before a provider call. This route does not exercise Kraken.

## Gaps first: next concrete steps

| Priority / gap | Next step / stopping boundary |
| --- | --- |
| **1 · Owner usability** | Try the five [desktop/narrow tasks](qualification.md#browser-and-trader-workflow--controlled) without a manual. A scripted pass is not personal signoff. Record which lane, clock or incident could not be explained. |
| **2 · Actual Kraken availability** | Resolve [data-use rights, private reserve and enforceable aggregate limits](live-admission.md) before any Plan A traffic. Without all three, stay offline. |
| **3 · Duration and quiet markets** | No four-hour/day or 23-hour rotation claim. After a successful bounded pilot, separately authorize 30 min, 4 h, then ≥24 h with busy and quiet repeats, space accounting and verified restores. The controlled fault minute was not flow-qualified. |
| **4 · Independent market coverage** | Only after the single-market gate and separate rights/authorization, qualify one named Coinbase BTC-USD spot comparison with its own book and genuine tape. Do not promote an entire venue or infer USD/USDT parity. |

Reference details: [API](../API.md), [terminal controls](../TERMINAL.md),
[full operating manual](../QUICKSTART.md). Demo/replay, paper/financial rules,
advanced analytics and immutable historical evidence retain their own contracts.
