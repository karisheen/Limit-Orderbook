# Display-only desk: local owner guide

A separate, volatile profile of the existing price-first terminal: exact primary
selection, a bounded quote monitor, native book/tape and read-only studies.
**Display only** is a capability boundary, not a claim that data is live.
**SYNTHETIC / AUTHORED** means generated inputs, including realistic-looking venue
names, prices, candles and timestamps—not downloaded or observed market evidence.

Start offline below. The [admission review](admission.md) admits **no provider**;
its market-request budget remains zero. Software availability, public/no-key APIs
and operator attestation do not grant provider approval or data-use rights.
See [design research and source credits](research.md) and the
[qualification record](qualification.md) for measured costs, recovery and
tested limits. Neither is permission to connect.

## Exact offline launch

From the repository root, use the already provisioned, lockfile-matching Python
**3.13.5** environment at `.venv` and existing `frontend/node_modules`.
As in the [ordinary desk's tooling setup](../trader-first-terminal/README.md#start-controlled-inputs-not-providers),
this publication checkout defaults to Node **22.22.0** / npm **10.9.4** read-only
from the neighboring B.2 checkout. Set `NODE_BIN` to another absolute provisioned
toolchain path if needed; a local `.tools/node/bin` is optional, not assumed.
No uv invocation, dependency installation, update or fetch is needed. If tooling
is missing, stop and resolve provisioning separately.

In a new terminal, build this checkout's frontend and start the service:

```sh
umask 077
ROOT="$(pwd -P)"
PYTHON="$ROOT/.venv/bin/python"
NODE_BIN="${NODE_BIN:-$ROOT/../limit-orderbook-b2-pr1/.tools/node/bin}"
test -x "$PYTHON" && test -x "$NODE_BIN/node" && test -x "$NODE_BIN/npm" || exit 1
test -d "$ROOT/frontend/node_modules" || exit 1
env -i PATH="$NODE_BIN:/usr/bin:/bin" HOME="$HOME" \
  npm_config_offline=true npm_config_update_notifier=false \
  npm_config_audit=false npm_config_fund=false \
  npm --prefix "$ROOT/frontend" run build || exit 1
env -i PATH="/usr/bin:/bin" HOME="$HOME" \
  UV_PROJECT_ENVIRONMENT="$ROOT/.venv" \
  "$PYTHON" -B -m src.workstation.cli display --authored --port 8026
```

If `frontend/dist` is already built for the current checkout, skip the build.
From the repository root, this short launch needs neither Node nor npm:

```sh
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display --authored --port 8026
```

Open **http://127.0.0.1:8026/** in one fresh browser tab. This serves the real built
frontend from the Python service; no Vite or production Node server is needed.
Use the numeric-loopback URL, not a tunnel, shared host or public bind. The
explicit `--authored` mode denies non-loopback networking. Ctrl-C stops the service.
No capture directory, credentials or ordinary network flag belongs in this command.

Startup selects exactly **Kraken BTC/USD spot**,
`kraken:spot-v2:spot:BTC/USD`. The authored catalog contains **49 active verified
instruments**, plus unavailable suspended ADA metadata. “Verified” here describes
the authored metadata contract, not a verified current exchange listing. There
are **12 starter watches**: BTC, ETH and SOL on Kraken USD spot, Coinbase Advanced
USD spot, Binance.US USDT spot and Hyperliquid perpetuals. The primary owns its
native analytical book/trades separately; the other quote watches do not acquire
full depth, tape or analytical context.

## Select, monitor and inspect

- **Monitored markets** is the compact quote ribbon. Each market button selects
  that exact venue/product/quote as primary; **Open market monitor**, **Watchlist**
  or **Browse markets** opens the **Markets** dialog. `/` opens market search when
  not typing into an input. Opening or searching the dialog does not discover a
  provider or subscribe to a market.
- **Monitored** shows the current quote scope; **Discover all** browses the admitted
  catalog, not an all-provider scan. Search by exact ID, asset/base, symbol or
  venue; combine **Filter venue**, **Filter quote** and **Filter market**. A catalog
  row, even with verified metadata, is not proof of a current quote, book or tape.
- **Open** selects the exact row and closes the dialog. **Monitor / Stop monitoring**
  explicitly changes bounded quote ownership; it is not a passive pin, a primary
  selection or an analytical subscription. **Add comparison / Remove comparison**
  and **Add context / Remove context** are separate explicit analytical actions
  where eligible. Enabling a study does not acquire its missing inputs.
- Use Tab to reach controls and Enter/Space to activate buttons. The ribbon
  supports Left/Right and Home/End; the directory supports arrow-key row navigation.
  Escape closes the dialog and restores focus. Sortable column headings expose
  their direction; exact decimal sorting does not make different native products
  economically comparable. Missing values remain missing, not zero.
- Midnight is the price-first starting presentation; all six themes remain
  available. On narrow screens, prioritize price and native Book/Tape; scroll
  the monitor locally rather than treating clipped text as an exact readout.
  Display preferences are tab-local and do not overwrite ordinary saved settings.

Selection never silently substitutes another venue, USD/USDT/USDC, or spot/perpetual
product. For example, Hyperliquid BTC perpetual is **USDT-quoted / USDC-settled**, not
Kraken USD spot. These are separate indicative observations without FX conversion,
not a consolidated book, executable cross-venue spread or arbitrage signal.

### Prices, precision and clocks

**Bid / Ask** are reported touch prices; their sizes are size at touch, not full
market depth. **Mid** is the exact midpoint of valid sides; **Spread** is ask minus
bid. **Last** in the monitor means a venue-reported ticker last, not the time or
price of an individually inspected execution. BBO-only channels have no invented
last. **Mark**, **Oracle**, **Index**, funding and open interest remain separate
reported context with native units; an absent index is not replaced by oracle.
The primary tape and analytical depth have their own readiness and provenance.

Native decimal strings are authoritative. Use exact labeled values/inspection,
not shortened ribbon text, chart pixels or visually aligned prices, for precision.
Freshness is lane-specific: touch and derivative context age independently and
expire after **five seconds** without qualifying observations. Browser residence
also ages displayed quotes. Connecting, waiting, stale, recovering, blocked and
unavailable states withhold unusable prices; an ACK or open socket is not freshness.
Read the reason and epoch, not just color. Reconnection cannot repair missing tape
or depth history.

The display starts with a **1m** price interval. **Auto / Ticker history** is
exact-primary exchange-time OHLCV for the live source (authored candles in this
preview); **Session trades / Observed flow** uses the admitted trade prefix on
projected receive time. These clocks and histories are never stitched together.
A moving candle does not qualify book/tape. Quote age is receiver-monotonic age;
receive UTC and exchange timestamps remain distinct. Their difference, or a
browser update/ACK duration, is **not verified exchange-to-screen latency**.
Demo/replay never fetch today's venue candles to fill gaps.

## Bounds, expiry and unavailable markets

The service allows at most **four document/session owners**, **48 watches per
owner** and **64 distinct watched identities across owners**. Start with one tab:
a second tab is another owner, not a second allowance. A rejected watch replacement
does not silently trim or replace the accepted scope.

The transport budget is shared by metadata, quotes, primary analytics and candle
requests within this service: **10 concurrent connections, 120 connection attempts,
240 HTTP requests and 256 MiB charged payload**, with an **8 MiB transport-message
ceiling** (quote payloads have a stricter 1 MiB ceiling). These are local ceilings,
not provider-granted quotas, a capacity target or an allowance for other processes.
Provider rules may be stricter. More analytical comparisons consume the same budget.

Default acquisition lifetime is **900 seconds**; `--duration-seconds` accepts
**1–3600**. Expiry/exhaustion closes acquisition and withdraws live quotes,
charts and studies; the page may remain open. Use **Data source** to continue
in offline demo or a registered replay. Switching tabs, reconnecting, selecting a
market or returning from demo does not renew that service budget. Do not repeatedly
restart to evade a limit or refusal. Read the budget/venue reason in the session
status and **System**; stop or use offline sources rather than interpreting held
pixels as current evidence.

Supported quote families are Kraken spot-v2, Coinbase Advanced Trade spot,
Binance.US spot-v3 and Hyperliquid info native spot/default perpetual. This is not
support for every product, the Coinbase Exchange API, Binance Global or a regional
substitute. Suspended, ambiguous, unsupported or denied products remain unavailable.
A denial is not permission to retry through another host, geography or credential.

## Demo and registered replay

Use **Data source** to switch explicitly to the paused offline demo, then
**Play** to advance synthetic fixtures. Select the display live source to return;
with `--authored`, that source is still **synthetic**, not public data. A requested
unavailable source never becomes demo automatically. Source changes replace this
document's session and clear the prior quote scope; they do not turn watches into
replay inputs.

To make an existing eligible immutable recording available, stop the service and
repeat the same launch with `--replay "$REPLAY_DIR"`, where `REPLAY_DIR` names an
existing recording directory you are independently permitted to use. Repeat
`--replay` for additional recordings. Select its registered catalog entry through
**Data source**; **Replay** provides play, pause, step, speed, seek and reset.
Registration opens the recording read-only; it neither records this display nor
creates a new capture. Recorded evidence retains its recorded provenance, not a
synthetic label solely because the service also offers an authored source.

The **display-only boundary remains in force in demo and replay**. The UI exposes
read-only analytics and context, with no **Paper** workflow. The API also permits
stateless costs/proposal-risk calculations; these hypothetical analytical outputs
do not create an account, submit orders or enable financial execution.
Recording, raw event export/docket, paper orders, journal and research execution
remain unavailable. No wallet, private account or exchange order exists in this
profile. Studies and hypothetical calculations are not execution advice or
validated forecasts. Provider observations must not be repurposed into logs,
screenshots, model inputs, telemetry, exports or new captures. Volatile application
state is not a forensic guarantee against OS/browser artifacts.

## Human public use: only with independent permission

**Do not run a public launch under this guide's authority.** First resolve current
personal API/display rights, location/account eligibility, derivative and transient
analytics rights, and any prior written consent for **every named venue**. Review
[admission](admission.md), including its Coinbase AI-use restriction and unresolved
provider terms. Its proposed two-request snapshot scope is **not** permission for
this streaming/analytics service. No credential, no-key access or confirmation flag
settles those questions. Do not send real provider observations to an AI assistant.

Only a human independently allowed to run this actual scope may replace
`--authored` in the cleared-environment launch with the following explicit arguments:

```sh
--authorized-venue "${VENUE:?Set only an independently permitted venue}" \
--primary "${EXACT_ID:?Set its exact permitted native identity}" \
--confirm-personal-display
```

This is an argument template, not a standalone command or permission grant.
`VENUE` must be `kraken`, `coinbase`, `binance-us` or `hyperliquid`; repeat
`--authorized-venue` only for separately permitted venues. `EXACT_ID` is the full
native identity, never a base-symbol alias. The chosen venues authorize service
scope including metadata discovery, eligible BTC/ETH/SOL starter quote watches,
the primary book/trades and requested candles—not just a single price snapshot.
Do not combine these public options with `--authored`. The UI and startup label
identify operator-attested personal display, **not provider approval**.

No ordinary `serve --network` workaround is suggested or authorized. PR10.1,
Phase V, capture/retention and live qualification remain separately gated. Existing
[ordinary offline/controlled PR10 paths](../live-market-reliability-pr10/README.md),
[auction owner guide](../trader-first-terminal/README.md) and
[full operating manual](../QUICKSTART.md) remain available; their recording, Paper,
journal and research execution workflows are not features of this display profile.
