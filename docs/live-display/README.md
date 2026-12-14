# Display-only desk: local owner guide

A separate, volatile profile of the existing price-first terminal: exact primary
selection, a bounded quote monitor, native book/tape and read-only studies.
**Display only** is a capability boundary, not a claim that data is live.
**SYNTHETIC / AUTHORED** means generated inputs, including realistic-looking venue
names, prices, candles and timestamps—not downloaded or observed market evidence.

The [offline qualification's admission review](admission.md) admitted **no provider**
for automated acquisition. It is not a finding that personal viewing requires
an exchange account. For separately authorized use see
[human public display](#human-public-use-only-with-independent-permission).
Software availability, public/no-key APIs and operator attestation do not grant
provider approval or data-use rights.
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
Coinbase and Kraken heartbeats attest transport, not a fresh quote, checked depth
or genuine trade. `owner_busy; last_completed_presentation` means a held diagnostic
snapshot, not fresh evidence or proof of a feed gap. Terminal recovery requires
fresh native book/trade readiness independently of quote recovery.
Read the reason and epoch, not just color. The quote monitor stops after four
consecutive failures; a minute of uninterrupted fresh quotes clears that streak,
not a venue refusal. An unusable Coinbase ticker batch withdraws its affected
quotes until valid replacements arrive; it does not qualify or invalidate the
independent native book. Reconnection cannot repair missing tape or depth history.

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
requests within this service: **10 in-flight plus active WebSocket connections**
and, over the trailing **900 seconds**, **120 WebSocket dial attempts, 960
subscription messages, 240 HTTP request starts and 256 MiB charged application
payload**. Subscription messages include heartbeat subscriptions and reconnect
resubscriptions, charged before send—not active logical subscriptions. The 960
ceiling is 120 dials × an eight-message mean allowance for multi-topic subscribers,
not eight messages guaranteed per dial; provider pacing still applies.
Individual transport messages are limited to **8 MiB**, quote payloads to **1 MiB**.
These are local ceilings, not provider-granted quotas, a capacity target or an
allowance for other processes. More analytical comparisons consume the same budget.

Personal display defaults to **one hour**; authored feeds default to **15 minutes**.
Choose `--duration-seconds 14400` for a four-hour watch or another value from
**1–28800** (eight hours maximum). The clock starts with the first acquisition,
including public metadata. Close the last live tab to release its feeds; Ctrl-C
stops the service early. Traffic counters, including `budget.subscriptions`, are
cumulative, but only the last 15 minutes count toward the traffic caps, rounded
conservatively to whole seconds; there is no periodic reset of the full allowance.
No traffic credit restores a denial, renews the clock or reopens an
exhausted session. Expiry/exhaustion closes acquisition and withdraws live quotes,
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
personal API/display rights, location and any applicable account requirements,
product-specific and transient analytics rights, and any required prior written
consent for **every named venue**. Review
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
native identity, never a base-symbol alias. The chosen venues constrain local service
scope including metadata discovery, eligible BTC/ETH/SOL starter quote watches,
the primary book/trades and requested candles—not just a single price snapshot.
Do not combine these public options with `--authored`. The UI and startup label
identify operator-attested personal display, **not provider approval**.

For an eligible private operator with independent permission for **both Coinbase
Advanced and Kraken spot USD** and this scope, the four-hour example below starts
on Coinbase BTC-USD from a prebuilt checkout. Open **http://127.0.0.1:8027/** in a
private window. The starter quote scope is BTC, ETH and SOL on those two venues;
primary book/tape readiness remains separate. No keys, account operations or
derivatives subscriptions are involved. This is an attended operator example,
not authorization for an assistant, unattended acquisition or a new qualification.

```sh
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display \
  --authorized-venue coinbase --authorized-venue kraken \
  --primary coinbase:advanced-trade:spot:BTC-USD \
  --confirm-personal-display --duration-seconds 14400 --port 8027
```

Coinbase documents [public ticker, level2 and individual trade channels](https://docs.cdp.coinbase.com/coinbase-business/advanced-trade-apis/websocket/websocket-channels).
Its [Market Data Terms](https://www.coinbase.com/legal/market_data) §2 describe
conditional personal use, not a blanket grant. Keep the display and all derived charts
private. Do not use the data for AI or automated-system development or validation,
benchmarks, generic or fair-value prices, or financial valuations. A native
bid/ask midpoint is a description of that book, not a valuation. Account-based
services have separate conditions; other agreements and local restrictions
can still apply. This example grants no permission to redistribute data,
capture a dataset, or provide a service for other users.

Kraken's [own-code examples](https://docs.kraken.com/exchange/guides/general/examples)
document writing API clients; they must be read alongside
[Global Terms §§8–9](https://www.kraken.com/legal/global-terms), not as approval
of this application or a resolution of applicable consent requirements.
Authenticated/account and trading restrictions are distinct from personal public
display: neither assume account eligibility is required for every public quote
nor infer that no-key access removes data-use, location or application restrictions.

The separate personal observation was limited to simultaneous **Coinbase Advanced
and Kraken BTC/ETH/SOL spot USD quotes**. Coinbase BTC-USD primary book/tape was
observed eligible intermittently; this is neither a continuing guarantee nor
evidence of Kraken native analytical readiness. Earlier authored QA and its frozen
qualification remain synthetic software evidence, not this personal observation
or provider qualification. No new unattended access, probes or acquisition are
authorized by documenting either.

No ordinary `serve --network` workaround is suggested or authorized. PR10.1,
Phase V, capture/retention and live qualification remain separately gated. Existing
[ordinary offline/controlled PR10 paths](../live-market-reliability-pr10/README.md),
[auction owner guide](../trader-first-terminal/README.md) and
[full operating manual](../QUICKSTART.md) remain available; their recording, Paper,
journal and research execution workflows are not features of this display profile.

### Hyperliquid scope and operator note

**Not enabled for US personal display in this review.** The
[adapter guide](../ADAPTER_HYPERLIQUID.md) explains native instruments and protocol limits.
Named catalog/display discovery uses only `spotMeta` and `meta`; missing
`collateralToken` fails closed (the official metadata example does not guarantee it).
Ordinary discovery retains a historical fallback, not allowed for named/display use.

If independently permitted, three default BTC/ETH/SOL perpetual watches add
**one quote socket, six topics** (`bbo` plus `activeAssetCtx` per instrument).
A Hyperliquid primary adds **two sockets/topics**, book and trades.
**Add context** adds analytical context and deprecated WebSocket `allMids`;
it is not a lightweight watch. The quote monitor budgets one ping every 30 seconds.
Neither pongs nor acknowledgements refresh a quote, book, trade or reference price.
The [per-IP limits](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits)
cover other clients too: two-second dial spacing reaches **30 attempts/minute**,
not spare capacity or IP-wide authority. Keep shared budgets and refusal handling;
no rapid restarts to reset accounting or retry a denied provider.

The **15 June 2026** [Terms](https://app.hyperliquid.xyz/terms) preface and
§§1.1, 1.6, 1.9 and 3.1.5 are legal references, not instructions to open the app.
The US restriction includes Texas and covers access to the **Interface**, even
without trading. The terms distinguish that website from the blockchain. The
[public API](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api.md)
requires no key for these feeds, and the [historical-data guide](https://hyperliquid.gitbook.io/hyperliquid-docs/historical-data.md)
even suggests using the API to collect additional datasets. Neither resolves whether
the Interface restriction extends to independent US clients of the hosted API.
Recording remains outside display mode.

The [official API FAQ](https://hyperliquid.gitbook.io/hyperliquid-docs/support/faq/building-on-hyperliquid/i-have-api-related-questions.md)
directs questions to **#api-traders**, not support tickets. Request applicable authoritative
terms for an independent client's US use of Hyperliquid-hosted public API metadata
(`spotMeta`/`meta`), the three perpetual quote watches, selected book/trades, chart/candle
history and optional reference/context analytics, solely for personal transient viewing,
with no credentials, capture, redistribution, AI use or orders. A question or technical
access is not permission; the operator must independently resolve this exact scope.
