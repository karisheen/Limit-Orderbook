# Tapephase Terminal — display-only desk: local owner guide

A separate, volatile profile of the existing price-first terminal: exact primary
selection, a bounded quote monitor, native book/tape and read-only studies.
**Display only** is a capability boundary, not a claim that data is live.
**SYNTHETIC / AUTHORED** means generated inputs, including realistic-looking venue
names, prices, candles and timestamps—not downloaded or observed market evidence.

The historical Phase IV.6 [admission review](admission.md) admitted **no provider**
for that automated acquisition scope; its evidence remains frozen. The current
[venue decision guide](venues.md), opt-in Gemini US spot scope and bounded
three-venue observation below are separate, not live qualification or a finding
that every public quote requires an account.
For operator-attested use see
[human public display](#human-public-use-only-with-independent-permission).
Software availability, public/no-key APIs and operator attestation do not grant
provider approval or data-use rights.
See [design research and source credits](research.md) and the
[qualification record](qualification.md) for measured costs, recovery and
tested limits. Neither is permission to connect.

## Exact offline launch

On macOS, the [installed launcher](../QUICKSTART.md#tapephase-and-lob-on-macos)
opens the bundled historical study with `tapephase replay` or `lob replay`.
For a manual authored display instead, follow the steps below.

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
`kraken:spot-v2:spot:BTC/USD`. The authored catalog contains **51 active verified
instruments**, plus unavailable suspended ADA metadata. “Verified” here describes
the authored metadata contract, not a verified current exchange listing. The two
additional authored listings are Hyperliquid HYPE perpetual and `@107` HYPE/USDC
spot; neither is evidence of a current provider listing. There are still **12
starter watches**: BTC, ETH and SOL on Kraken USD spot, Coinbase Advanced USD spot,
Binance.US USDT spot and Hyperliquid perpetuals. The primary owns its native
analytical book/trades separately; the other quote watches do not acquire full
depth, tape or analytical context.

The small starter view was not the full native universe. Authorized display
startup obtains metadata from the named native venue catalogs; Gemini instead
lists candidates and verifies only the bounded starter/primary set, with explicit
one-symbol verification for other candidates. The earlier directory opened on
**Monitored**, hiding other admitted listings behind the starter view.
**Discover all** exposes the existing local catalog, not a new provider scan or
a claim that every listed market has a current quote. Unverified candidates are
not eligible catalog entries.

## Select, monitor and inspect

- **Monitored markets** is the compact quote ribbon. Eligible market buttons select
  that exact venue/product/quote as primary; CDE price-only watches cannot become
  primary. **Open market monitor** opens
  **Markets → Monitored**; **Browse markets** and `/` outside text entry open
  **Discover all**. Opening, changing views, paging or searching never discovers
  a provider or subscribes to a market.
- **Monitored** shows current quote ownership; **Discover all** browses the
  admitted catalog; **Favorites** is a passive set of exact IDs. The primary and
  explicit comparisons remain distinguishable from both favorites and watches.
  Search exact IDs, asset/base, native symbols (including `@107` and `kPEPE`) or
  venue/product words. Combine **Filter venue**, **Filter quote**, **Filter market**,
  **Filter settlement** and **Filter availability**, or clear the filters.
  Quote and settlement filters use exact asset identities, not ticker aliases.
  Available metadata is not proof of a fresh quote, book or tape; blocked and
  unavailable entries retain their reasons.
- Pages contain at most **48 rows**. Same-base-ticker groups help browse across
  venues; they do not assert shared asset identity or economic equivalence.
  Price/quantity sorting stays within matching exact economic legs, including
  quote, settlement and contract units. Missing prices sort last, not as zero;
  order is held during updates until explicitly re-sorted.
- **Open** selects an analytically eligible exact row and closes the dialog;
  CDE price-only rows offer monitoring, not primary or analytical actions.
  **Monitor / Stop monitoring**
  explicitly changes bounded quote ownership; it is not a passive pin, a primary
  selection or an analytical subscription. **Add comparison / Remove comparison**
  and **Add context / Remove context** are separate explicit analytical actions
  where eligible. Enabling a study does not acquire its missing inputs.
- Use Tab to reach controls and Enter/Space to activate buttons. The ribbon
  supports Left/Right and Home/End; the directory supports Up/Down and Home/End
  across row actions. Down from search moves into results; Enter opens only an
  unambiguous exact or deliberately focused choice, not an arbitrary first match.
  Escape closes the dialog and restores focus. Sortable headings expose direction;
  keyboard navigation, filters and focus do not change subscriptions.
- Midnight is the price-first starting presentation; all six themes remain
  available. On narrow screens, prioritize price and native Book/Tape; scroll
  the monitor locally rather than treating clipped text as an exact readout.
  Display preferences are tab-local and do not overwrite ordinary saved settings.

Selection never silently substitutes another venue, USD/USDT/USDC, or spot/perpetual
product. For example, Hyperliquid BTC perpetual is **USDT-quoted / USDC-settled**, not
Kraken USD spot. These are separate indicative observations without FX conversion,
not a consolidated book, executable cross-venue spread or arbitrage signal.
Hyperliquid HYPE/PURR perpetuals are documented **USDC-denominated exceptions**;
quote denomination still does not establish collateral-token identity. In the
authored example, `hyperliquid:info:perpetual:HYPE` and
`hyperliquid:info:spot:@107` are distinct native products even when displayed
under HYPE. `@107` is the native spot subscription symbol, not a perpetual alias.
Mixed-case `kPEPE` remains its native identity; searching PEPE does not supply a
multiplier, conversion or permission to merge it with PEPE.

Coinbase Advanced's [documented WebSocket exceptions](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-endpoints.md)
are **USDT-USDC** and **EURC-USDC**, admitted only with matching verified,
distinct, non-alias native metadata and applicable venue authorization.
Other Coinbase `-USDC` aliases remain refused, not redirected to a USD product.
These exceptions do not make USD, USDT, USDC or EURC interchangeable.

### Favorites and explicitly saved lists

Stars only change passive favorites; they never monitor, select a primary, add
comparison/context or write storage automatically. Missing saved IDs remain
legible and removable rather than silently resolving to another listing.

- **Save list** explicitly writes the current favorite IDs and ordered monitored
  IDs to optional browser-local storage. Only a format version and exact IDs are
  stored: no prices, observations, timestamps, source metadata or credentials.
- **Restore list** explicitly replaces quote watches only after current eligible
  metadata validates the whole list. Missing/unavailable IDs or an incompatible
  source prevent restoration; no partial list or substitute is requested.
  Primary selection and analytical comparison/context scope remain independent.
- **Forget list** removes the saved local list; it is not a stop-monitoring command.

Remembered favorites may appear on mount, but saved watches never auto-subscribe.
Startup, browsing, stars, source changes and another tab's state do not save or
restore subscriptions. Storage failure is reported; ordinary terminal settings
are untouched.

### Explicit listing refresh

Select exactly one venue in **Filter venue**, then choose **Refresh listings**.
This first step exposes the warning; **Refresh and reconnect** confirms the
operation. It releases this document's live owner before requesting that named
venue's metadata. Every other live owner must be closed first; an active owner
or an in-progress live-session reservation prevents the update. It does not
close another tab or refresh all providers.

Only confirmed success reconnects the **same exact primary**, with starter quote
watches instead of the old monitored list and without restoring optional
comparison/context scopes. If that primary is no longer eligible, selection is
unavailable: there is no substitute. This is metadata refresh, not book/trade
qualification, a provider probe or generic discovery. Existing venue
authorization, refusals, traffic accounting and the original absolute acquisition
deadline continue unchanged. A refusal, timeout or other failure is shown without
automatic retry or automatic reconnection; inspect the reason before any explicit
recovery. Browsing, search, favorites and catalog polling never trigger this action.

### Prices, precision and clocks

**Bid / Ask** are reported touch prices; where units are established, their sizes
are size at touch, not full market depth. CDE price-only watches withhold sizes.
**Mid** is the exact midpoint of valid sides; **Spread** is ask minus
bid. **Last** in the monitor means a venue-reported ticker last, not the time or
price of an individually inspected execution. BBO-only channels have no invented
last. **Mark**, **Oracle**, **Index**, funding and open interest remain separate
reported context with native units; an absent index is not replaced by oracle.
The primary tape and analytical depth have their own readiness and provenance.

Hyperliquid primary context and exact inspection show native **24h notional**
(`dayNtlVlm` → `day_notional_volume`), mark/oracle, funding with its documented
**1h payment interval**, and OI in **base units** when supplied. The notional is
the venue's exact string in the instrument's native quote denomination, not
base volume, reconstructed turnover or an FX-converted USD/USDC value.
HYPE/PURR use USDC denomination; ordinary default perps use USDT, independently
of collateral. Context ages separately from touch/book/tape; missing fields
stay missing. There is no invented index, next-funding timestamp or countdown.
See the [native context contract and official sources](../ADAPTER_HYPERLIQUID.md#non-executable-references-and-context).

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
Binance.US spot-v3, Hyperliquid info native spot/default perpetual, and explicitly
authorized Gemini ws-v1 spot. The separate `--coinbase-us-perps` opt-in adds only
verified BIP/ETP/SLP/XPP CDE price-only watches, not every CDE future.
Gemini and CDE do not change ordinary discovery or the authored four-family,
51-active-instrument/twelve-watch default. Coinbase INTX, the Coinbase Exchange
API, Binance Global, Gemini derivatives and regional substitutes remain excluded.
Suspended, ambiguous, unsupported or denied products remain unavailable. A denial
is not permission to retry through another host, geography or credential.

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
consent for **every named venue**. Review the current [venue decisions](venues.md)
and the historical record in [admission](admission.md), including Coinbase's AI-use
restriction and unresolved provider terms. The historical proposed two-request snapshot scope is
**not** permission for this streaming/analytics service. Independent permission
does not necessarily mean separate written approval: a mandatory prior written
approval requirement for this exact Hyperliquid public-client scope has not been
established. No credential, no-key access or confirmation flag settles applicable
rights. Do not send real provider observations to an AI assistant.

Only a human independently allowed to run this actual scope may replace
`--authored` in the cleared-environment launch with the following explicit arguments:

```sh
--authorized-venue "${VENUE:?Set only an independently permitted venue}" \
--primary "${EXACT_ID:?Set its exact permitted native identity}" \
--confirm-personal-display
```

This is an argument template, not a standalone command or permission grant.
`VENUE` must be `kraken`, `coinbase`, `binance-us`, `hyperliquid` or `gemini`; repeat
`--authorized-venue` only for separately permitted venues. `EXACT_ID` is the full
native identity, never a base-symbol alias. The chosen venues constrain local service
scope including metadata discovery, eligible BTC/ETH/SOL starter quote watches,
the primary book/trades and requested candles—not just a single price snapshot.
Do not combine these public options with `--authored`. The UI and startup label
identify operator-attested personal display, **not provider approval**.

### Gemini US spot: personal display

**[INFERENCE]** The [official Texas availability](https://www.gemini.com/areas-of-availability/texas-us),
[royalty-free no-key API grant](https://www.gemini.com/legal/api-agreement) and
[express personal price/market-analysis permission](https://www.gemini.com/legal/market-data-agreement)
support this private US **spot** scope, subject to their conditions and applicable
[User Agreement](https://www.gemini.com/legal/gemini-trust-user-agreement).
The requested API Use Form is not stated as a public-data precondition.
No account, key, signed service, OEMS arrangement or paid plan is needed by this
implementation. The incorporated market-data fee link redirected to a generic
fees list in research: **no anonymous fee was identified, not a guaranteed zero-fee
schedule**. Do not accept a charge or changed entitlement silently.
See [the precise rights and fee caveats](venues.md#current-operational-choice-gemini-us-spot-only).

With the current frontend already built, a human using that permitted scope can
launch from the repository root:

```sh
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display \
  --authorized-venue gemini --primary gemini:ws-v1:spot:BTCUSD \
  --confirm-personal-display --duration-seconds 3600 --port 8029
```

Open **http://127.0.0.1:8029/** in one private local tab. The exact identity is
`gemini:ws-v1:spot:BTCUSD`, not a base-coin alias. Startup verifies only listed
BTCUSD/ETHUSD/SOLUSD candidates plus the exact primary; an absent, nonspot or
ineligible primary is not replaced. Gemini is opt-in display only: the ordinary
catalog and authored four-venue/twelve-watch launch are unchanged.

- In the Gemini product selector, choose an exact **uppercase native symbol**
  from the previously fetched candidate list and explicitly request verification.
  This fetches details for **one** listed symbol and appends verified spot metadata
  to the catalog; it does not scan all candidates, change existing entries, select
  a primary, monitor a quote or subscribe. The directory then reloads its local
  representation. Listing status is not current-market readiness; unavailable
  products remain unavailable.
- Use the ordinary **Open** and **Monitor / Stop monitoring** actions separately
  after eligibility is established. Quotes share one Gemini `@bookTicker` socket;
  the selected native book and tape use separate `@depth20` and `@trade` lanes.
  Lowercase subscription symbols do not change uppercase catalog identity.
- The socket is exactly `wss://ws.gemini.com`, without query parameters. Depth20
  is a **one-second top-20 replacement** view, not reconstructed full depth or
  event-complete flow. BBO is not a trade or an invented last; no derivative
  funding/mark/OI context is supplied.
- Ticker-history candles support **1m, 5m, 15m, 30m, 1h and 6h** only.
  Exchange-time candles, session-trade history, receive time and monotonic
  freshness remain separate. Do not interpret nanosecond timestamp precision as
  verified exchange-to-screen latency.
- Public REST is documented at **120 requests/minute**; this client spaces Gemini
  REST starts by at least **one second**, including metadata verification and
  candles, within the existing shared budget. It is not an additional allowance
  for tabs/processes. The absolute one-hour clock starts with first acquisition;
  verification, selection and reconnection do not renew it.
- Watch **System → Channels**, lane readiness and refusal/budget reasons. An ACK
  or recent raw receive does not refresh book, tape or quote evidence; the
  **five-second** freshness boundary is unchanged. A rejected subscription is
  terminal. Stop on refusal, fee/rights conflict, expiry or budget exhaustion;
  no automatic alternative host/product or restart-to-evade policy applies.

This scope is personal viewing and ordinary transient analysis, not Gemini
Artemis/derivatives, trading, benchmark/reference-rate construction, dissemination,
AI/model input or provider-data qualification. The Data Agreement's permitted
personal storage is broader than this profile: **recording/export remain disabled**,
and public screenshots/video/data-bearing sharing are not authorized. The
[observed quote scope](#observed-scope-and-limits) below does not establish
Gemini analytical readiness, current listings, liquidity, latency or reliability.

### Integrated opt-in launch: HYPE primary, CDE prices and funding reference

Only an operator independently eligible for **each named venue and this scope**
may use this command, from the repository root with the current frontend built:

```sh
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display \
  --authorized-venue hyperliquid --authorized-venue kraken \
  --authorized-venue coinbase --authorized-venue gemini \
  --coinbase-us-perps --perpfinder \
  --primary hyperliquid:info:perpetual:HYPE \
  --confirm-personal-display --duration-seconds 3600 --port 8028
```

Open **http://127.0.0.1:8028/** in one private local tab. This is a one-hour
allowance from first acquisition, including metadata, not a renewable session.
An unavailable exact HYPE primary is not replaced. This command is neither
provider permission nor a claim of successful connectivity or current coverage;
all [venue-specific rights and unresolved conditions](venues.md) still apply.

**CDE is quote-only.** `--coinbase-us-perps` requires
`--authorized-venue coinbase`. Discovery uses Advanced's existing public product
host with `product_type=FUTURE`; only verified **BIP, ETP, SLP and XPP** roots
qualify. Exact IDs are
`coinbase:advanced-cde:perpetual:<opaque-uppercase-native-product-id>`, with the
native `-CDE` suffix. `BIP-20DEC30-CDE` is an official documentation example,
not a current listing or an ID to synthesize. The first eligible BIP adds **one**
starter watch only when opted in; there is no additional watch by default.

The four roots are non-expiring under CDE Notices **26-28 / 26-34**; the
**30 December 2089** reference date is operational, not economic expiry.
Date-bearing symbols are preserved, not rewritten. This is not admission of all
CDE products or Coinbase **INTX**. Rule sizes (0.01 BTC, 0.10 ETH, 5 SOL, 500 XRP
per contract) do not resolve Advanced WS quantity encoding. Display only genuine
ticker bid/ask, exact mid/spread and ticker last when supplied: **no assumed
quantity, volume, trade tape, analytical depth, derivative context, candles or
primary selection**. Match-triggered ticker receipt is not continuously complete
BBO coverage. See [lifecycle, official specifications and limitations](venues.md#cde-lifecycle-correction-resolved-rules-unresolved-wire-mapping).

**PerpFinder is a separate supplier, not another exchange.** `--perpfinder`
enables a manual funding-reference request for the selected verified Hyperliquid
**default perpetual** only. It does not request data on launch, selection, tab
change or a timer. The **30-second cooldown** is a local minimum between
requests, not an automatic refresh/retry schedule or a freshness promise.
No direct offshore venue access or extra native market watch is granted.

The backend requests only the selected exact native base ticker; supplier symbol
coverage is not assumed. Aggregated rows retain supplied rate/interval, interval
source/age, update time and quality; unknowns stay unavailable rather than
assuming an eight-hour rate, inventing source times or equating a supplier ticker
with native contract identity. These values do not refresh native HL context,
book or tape and are not realized funding payments or execution advice.
The [free/keyless API offer](https://perpfinder.com/docs/api) and
[numerical-data license](https://perpfinder.com/terms) permit numerical display
with visible linked [Data: PerpFinder](https://perpfinder.com) credit.
Published rights are not a new grant to record, export or share this display;
see [supplier boundaries](venues.md#independent-delivery-and-supplementary-data).

Both options remain within the existing HTTP/connection/payload, refusal and
absolute-deadline limits. No browser-to-provider request, autonomous supplier
retry, credentials, capture, execution, legacy permission or demo/replay
acquisition is enabled.

### Exact three-venue operator launch: Hyperliquid BTC, one hour

For the Texas owner's personal, noncommercial read-only display and transient
analytics, the attended example below selects **Hyperliquid BTC default perpetual**
and nine starter quotes: BTC/ETH/SOL default perpetuals on Hyperliquid and USD spots
on Coinbase Advanced and Kraken. Apply the venue-specific rights assessment,
including the [Hyperliquid uncertainty below](#hyperliquid-scope-and-operator-note);
this command is not blanket clearance, permission to trade or an instruction for
an assistant to acquire data.

From the repository root with the current frontend already built, run:

```sh
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display \
  --authorized-venue hyperliquid --authorized-venue coinbase --authorized-venue kraken \
  --primary hyperliquid:info:perpetual:BTC \
  --confirm-personal-display --duration-seconds 3600 --port 8028
```

Open **http://127.0.0.1:8028/** in one private local tab. This starts a **one-hour**
acquisition allowance from first acquisition, including metadata, not an allowance
renewed by reconnection or selection. No credentials, account operations, orders,
capture, public sharing or additional analytical subscriptions are implied.
Close the last live tab to release feeds; Ctrl-C stops the service. Keep the
existing refusal, traffic and freshness limits; do not restart to evade them.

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

### Observed scope and limits

In a four-venue personal session on **14 December 2026**, the operator counters
showed **13 simultaneous current quotes**: BTC/ETH/SOL USD spots on Coinbase
Advanced, Kraken and Gemini plus BTC/ETH/SOL/HYPE Hyperliquid default perpetuals.
Four quote readers and HYPE's two native readers used **six sockets**. All four
perpetual contexts were present. The HYPE tape was current while depth was stale;
both book queues were empty at that observation, which does not explain the gap.
The CDE option yielded no admitted listings; PerpFinder was not exercised.
After expiry the terminal showed zero active sockets and no current watches.
These observations do not qualify Gemini depth or trades, other listed markets
or sustained availability. The public visuals use [separately licensed historical
data](reservoir.md), not this session.

The owner's earlier three-venue session showed **nine simultaneous current
quotes**: Hyperliquid BTC/ETH/SOL default perpetuals and Coinbase Advanced/Kraken
BTC/ETH/SOL USD spots. Hyperliquid BTC native book and individual prints, plus
all three Hyperliquid quote contexts, were observed across **five sockets**:
three venue quote sockets and two Hyperliquid primary book/trade sockets.
No refusals, capture or credentials were reported. This is a bounded personal
observation, not provider approval, proof of complete tape, a latency measurement
or continuing availability. It does not establish Coinbase or Kraken native
analytical readiness in that session.

The Hyperliquid book intermittently crossed the existing **five-second** freshness
boundary, then recovered on the **same connection**. The actual cause remains
unknown; neither provider silence, local dispatch delay nor owner/presentation
work has been established as the cause. Slow20 is block-triggered when at least
**0.5 seconds since the last push** has elapsed, not a promise of a push every
0.5 seconds. No freshness threshold is changed or excused by that cadence.

Read book, individual-trade, BBO and context clocks independently. Fresh trades,
touch or context cannot refresh the book or establish primary readiness;
an open socket cannot either. Owner processing/presentation status is a separate
dimension: `owner_busy; last_completed_presentation` describes held presentation,
not a new observation or diagnosis of upstream silence. Recovery of a current
book does not reconstruct missing history. Earlier authored QA and its frozen
qualification remain synthetic software evidence, not this observation or live
qualification. No new probes or unattended acquisition are authorized here.

### System → Channels: locating a delay

**System → Channels** separates raw receive age from accepted book age, measured
at the **backend frame**, and shows analytical queue depth **per stream**.
These are diagnostic snapshots, not continuously refreshed browser clocks.
Raw receipt, including control traffic, is not accepted market evidence; a fresh
raw receive age cannot qualify the book. Queue depth describes pending analytical
work, not missing exchange events or a complete history.

- Aging raw receive age means no recent receipt was observed locally; it does
  not distinguish provider silence from network or receiver-scheduling delay.
- Recent raw receipt with an older accepted book and queued work points to local
  backlog worth inspecting, not proof that a valid book is waiting. Controls or
  rejected messages can also arrive without advancing accepted book age.
- `owner_busy; last_completed_presentation` identifies held owner/presentation
  state independently of reception and stream queues. Do not diagnose a provider
  gap from held pixels, or infer current readiness from an old diagnostic frame.

Local timing and ACK readouts remain distinct from accepted observations and
completed presentation. They are not verified exchange-to-screen latency; an ACK
does not establish freshness, book readiness or rendering completion.

Only in the display profile, small (**≤4,096-byte**), exact, depth-capped
Hyperliquid book decode/reduce work uses a dedicated, lazily started **single-worker
lane shared within that profile**. This keeps bounded book work separate from
the default executor without blocking the event loop. Ordinary feeds, larger
snapshots and other reducers retain their existing off-loop handling. Validation,
in-flight work joining, recovery/shutdown fences, freshness thresholds and
independent trade/BBO/context clocks are unchanged. This scheduling choice does
**not** establish that either the executor or provider caused the earlier incident.

No ordinary `serve --network` workaround is suggested or authorized. PR10.1,
Phase V, capture/retention and live qualification remain separately gated. Existing
[ordinary offline/controlled PR10 paths](../live-market-reliability-pr10/README.md),
[auction owner guide](../trader-first-terminal/README.md) and
[full operating manual](../QUICKSTART.md) remain available; their recording, Paper,
journal and research execution workflows are not features of this display profile.

### Hyperliquid scope and operator note

**[INFERENCE] Personal independent public-client display is reasonable for the
stated Texas scope, with unresolved hosted-service attribution and contract
applicability—not blanket clearance.** The historical blanket no-US reading is
not the current judgment. The [current admission assessment](admission.md)
separates Interface/Foundation restrictions from independent market endpoints.
The [adapter guide](../ADAPTER_HYPERLIQUID.md) explains native instruments and protocol limits.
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

The six official sources support a narrower distinction, not a universal license:

- [Historical-data guide](https://hyperliquid.gitbook.io/hyperliquid-docs/historical-data.md)
  encourages API recording of additional datasets. That is relevant affirmative
  guidance, not permission for every persistence, research or redistribution use;
  recording remains outside this display profile.
- [Public API documentation](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api.md)
  and [WebSocket documentation](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket.md)
  describe independent public clients, not only use through the official app.
- **15 June 2026** [Interface Terms](https://app.hyperliquid.xyz/terms)
  §§1.1/1.6 exclude US users, including Texas, from the site/Interface, while
  distinguishing it from nonexclusive blockchain access. This is a legal citation,
  not an instruction to reopen the app or a ruling on hosted API applicability.
- **21 May 2025** [Hyperliquid Labs CFTC comment, id 35635](https://comments.cftc.gov/Handlers/PdfHandler.ashx?id=35635)
  discusses public verification of on-chain activity, not a hosted-data license.
- [Foundation Terms](https://hyperfoundation.org/termsOfService) §§1.1(e)/2.4(g)
  restrict US use and automated monitoring of Foundation services; §2.1 excludes
  the L1. No authoritative evidence reviewed establishes that independent public
  market endpoints are included in those Foundation services.

Neither on-chain openness nor a successful connection resolves who supplies a
hosted endpoint or which contract covers it. Conversely, these sources do not
prove a mandatory prior written approval for this exact independent personal
display. Research, persistence, public media and AI use need separate rights;
this judgment does not authorize any of them, trading or geographic workarounds.

The [official API FAQ](https://hyperliquid.gitbook.io/hyperliquid-docs/support/faq/building-on-hyperliquid/i-have-api-related-questions.md)
directs questions to **#api-traders**, not support tickets. Request applicable authoritative
terms for an independent client's US use of Hyperliquid-hosted public API metadata
(`spotMeta`/`meta`), the three perpetual quote watches, selected book/trades, chart/candle
history and optional reference/context analytics, solely for personal transient viewing,
with no credentials, capture, redistribution, AI use or orders. A question or technical
access is not permission. Authoritative clarification could resolve the remaining
attribution/applicability uncertainty; asking is not itself a proven universal
prior-approval requirement.
