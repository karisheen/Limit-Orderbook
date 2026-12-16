# Tapephase Terminal — local API (version 1)

For the ordinary offline launch and current live-admission limits, use the
[PR10 operator entry](live-market-reliability-pr10/README.md). The separately
launched [display-only profile](live-display/README.md) adds the restricted
contract below; it does not enable ordinary `serve --network` or grant provider
rights. See its [research](live-display/research.md) and
[admission decision](live-display/admission.md).

## Start

Install the repository's locked Python environment and build `frontend/` using its documented npm command. From the repository root:

```sh
python -m src.workstation.cli serve
```

Default startup performs no live discovery, collector locking, exchange socket
connection, recording or durable demo generation. It generates a complete
**180-second multi-venue synthetic scenario** in a bounded immutable memory
source, then feeds the same `ReplaySession`, projection, analytics observer and
cost engine used by recorded replay. This sparse fixture is not a historical
market recording or full exchange book. The source descriptor says
`synthetic: true`, `recording: false`; native identity is not rewritten.
Initial presentation consumes bootstrap/early deliveries and pauses; remaining
data is available through replay controls, not leaked into current windows.
`source="venue_ohlcv"` requires an exact live selection. Demo and replay
refuse it before provider I/O; their observed candles use only admitted trades.

`/health/live` is available while memory preparation runs. Source catalog status is `loading` until generation finishes. Creating a demo session waits for that preparation, not durable capture generation or verification. This removes the durable path from first-data startup; it is not a measured startup-time guarantee.

```sh
# Operator-authorized local paths become opaque managed HTTP source IDs.
python -m src.workstation.cli serve --capture data/workstation/CAPTURE_ID
```

`serve --network` declares `preferred_source_id: 'live'`; offline startup declares
the managed demo ID. This preference does not create a live session, override
source readiness, or enable live collection on a server without `--network`. The browser
uses URL `?source=<catalog ID>`, then an explicit saved source, then this server
preference. `http://127.0.0.1:8000/?source=live` explicitly requests public live
data; unavailable requests retain their error instead of substituting demo.
Live session creation still requires an exact native instrument ID. With no
explicit saved selection, the browser selects only verified eligible Kraken
BTC/USD spot, `kraken:spot-v2:spot:BTC/USD`, when present. Otherwise it reports
selection unavailable and requires a deliberate exact choice. A saved missing,
blocked or unsupported identity is refused, never substituted. Metadata
verification does not establish book or trade readiness.

Runtime-owned live catalogs seed 116 subscription candidates for 29 crypto assets
across Binance spot/USDⓈ-M and Bybit spot/linear without automatic venue fanout. They carry
`metadata_status="streaming_only"`, `status="unknown"`, null tick/lot sizes and
explicit bundled provenance. Active products and these unknown-status candidates
are streamable; suspended/delisted/unavailable products are not. Candidate presence
does not establish current listing, access or valid market evidence.

Live startup performs a single pair-specific Kraken BTC/USD metadata lookup,
not broad catalog discovery. Its reference-only result does not certify other
Kraken products or live channels. Other official venue catalogs require an
explicit named `POST /discovery`; browsing and local catalog polling do not
contact providers or start subscriptions. Only complete successful metadata
families retire absent products; failures retain prior candidates and reasons.
Metadata HTTP refusal is not proof of a WebSocket failure, but an explicitly
blocked product cannot be silently attempted or replaced. Existing session
metadata remains pinned. See [adapter access](ADAPTERS_ASIAN.md#metadata-and-identity).

`--capture` may be repeated. The catalog verifies each capture using the released `RecordingReader`; incomplete/corrupt/unfinalized captures become unavailable with reasons, never healthy. Each client opens its own verified reader on its dedicated owner thread. Readers, SQLite connections, caches and iterators are never shared between threads or clients. There is no `verify=False` terminal path. Catalog IDs are opaque; operator-configured IDs are valid for this server lifetime, while managed recording IDs are rediscovered from the state directory. HTTP never accepts paths or SQL.

Each managed ID pins the verified immutable manifest plus directory/manifest filesystem identity. Client open compares both to its catalog pin, and each subsequent owner operation checks the filesystem identity before accessing reader caches/history. Removed/replaced/rewritten captures become explicitly unavailable rather than silently substituting a new capture under old metadata. ReplaySource declares `total_deliveries`; callers do not depend on a concrete memory batch-array implementation.

`--host` permits only `127.0.0.1` (default), `localhost`, or `::1`; `--port` defaults to 8000. `--max-sessions` defaults to 8 (maximum 32). Exactly one backend worker is required, including offline mode; conflicting `WEB_CONCURRENCY`/`UVICORN_WORKERS` fail explicitly. Live registry acquisition retains its independent OS singleton fence. Do not run a second live collector beside an active recorder process.

`--state-dir` defaults to `data/workstation-state`. The server opens worker-owned
`paper.sqlite3` (runs, commands and accounting archives), `journal.sqlite3`
(manual entries) and `research.sqlite3` (CLI attempts, evidence and reports).
Managed captures live under its `recordings/` directory.
Keep this directory to retain local state across restarts. The Python
`TerminalRuntime` constructor without `state_dir` instead uses temporary state;
that embedding default is not the `serve` CLI persistence policy. HTTP accepts
neither database paths nor research execution requests. Point the research CLI
at the same state directory; see [DEMO](DEMO.md).

The supported Streamlit entrypoint is a thin loopback client of these same APIs; see [LEGACY](LEGACY.md). It owns no independent collector or analytics engine. The FastAPI root serves `frontend/dist/index.html` and a traversal-safe `/assets` mount when built; otherwise root returns an explicit 503 directing the operator to build or use Vite. No arbitrary filesystem/static catch-all is exposed. Vite development origins on local port 5173 are allowed; production origins match the configured loopback port. Host validation rejects DNS rebinding names. Cross-site/unknown-origin requests are rejected, including WebSocket handshakes. This is a local trusted-user service, not an authenticated public deployment.

## Exact JSON boundary

All routes below are prefixed `/api/v1`, except health. Native immutable domain models become plain JSON field objects (no persisted-wire tags), tuples become arrays, Decimal and **all domain integer/timestamp/ordinal fields become strings**. Presentation counters, quote-monitor `epoch`, display-budget counts/duration, the `/market-data` cursor's bounded `event` offset, and measured `*_ms` durations remain JSON numbers. The opt-in display WebSocket representation below also uses bounded integer reference-table indices; these are transport references, not domain values. Null means absent/unavailable, never a financial zero. Instrument `base`, `quote`, and optional `settlement` remain full `AssetIdentity` objects, preserving `asset_id` and `ticker`; no ticker-only identity simplification.

Native recording identities are unchanged. Paper's additive durable records have explicit legacy-shape migrations; unknown or otherwise missing fields remain invalid (see [CONTRACTS](CONTRACTS.md#durable-state-archive-resume-and-manual-provenance)). Derived financial output uses the bounded `DERIVED_DECIMAL_POLICY`; market input validation remains stricter. Browser plotting/measurement numbers must never be submitted as economic inputs.

Direct runtime dependencies pin FastAPI 0.162.0, Pydantic 2.14.2, Starlette 1.10.0 and AnyIO 4.15.1 in the lock. Pydantic and AnyIO use MIT licenses; Starlette uses BSD-3-Clause. Their installed license notices were inspected; no framework implementation source was copied. AnyIO's shielded cancellation scope protects owned-worker cleanup, not request success. Starlette's test client currently warns that the pinned httpx 0.28.1 transport is deprecated in favor of httpx 2; this warning is retained, not suppressed.

Requests reject unknown fields, numeric JSON economics, nonfinite decimals, excessive lengths and invalid bounds. Bodies are bounded to 64 KiB including chunked requests. Session/generation mismatches return 409; unavailable sources/state return 503; unknown IDs return 404; invalid values return 422. Errors have `detail`. Framework validation errors additionally retain structured field locations.

## Routes

| Method | Route | Contract |
|---|---|---|
| GET | `/health/live` | Process liveness only, `{live}`. |
| GET | `/health/ready` | `{ready,reasons,sources}`; 503 until a ready source and synchronized active session exist, and whenever a required active session is ineligible. Reads completed immutable health evidence without publishing Frames, creating ACKs, changing access times, or treating a busy history/cost worker as a market-data fault. |
| GET | `/instruments` | `{version:'1',instruments: Instrument[],sources: Source[],preferred_source_id:string}`. Optional `source_id` query selects that source's exact metadata versions; use it for active presentation. The unfiltered union is discovery only and must not override replay/live session metadata. Server preference is a startup hint, not a readiness claim. |
| GET | `/discovery` | Local-only named venue metadata status `{enabled,reason,venues}`; no provider request. In the display profile, PerpFinder availability is exposed on `Frame.source.perpfinder`, not as a native venue. |
| POST | `/discovery` | Strict `{venue}` names one admitted official venue catalog; returns settled status, not live qualification. No subscription or automatic retry. Offline/injected directory or prior denial: 403; busy: 409; cooldown: 429 with `Retry-After`; invalid/unadmitted name: 422. |
| GET | `/sessions` | Bounded active summaries `{sessions:[{id,generation,mode,source_id,status}]}`. |
| POST | `/sessions` | `{mode:'demo'|'replay'|'live',source_id?,instrument_id?}` → complete Frame, 201. Demo defaults to Coinbase BTC if present, otherwise first unambiguous book. Live requires exact instrument. Explicit unavailable selection is rejected, not silently replaced. |
| GET | `/sessions/{id}` | Complete current Frame. |
| DELETE | `/sessions/{id}` | Idempotent `{closed:true}`; joins workers and releases only this client's live leases. |
| POST | `/subscriptions` | `{session_id,generation,instrument_id}` → Frame; exact-key selection and generation increment. |
| POST | `/comparisons` | `{session_id,generation,instrument_id,enabled:boolean,scope:'market'|'context'}` → Frame. Explicit independent market book/trades or supported exact-native context admission/removal; preserves primary, generation and primary history. |
| POST | `/display/watch` | Display profile only: `{session_id,generation,instrument_ids:string[]}` → Frame. Replaces this live session's complete quote watch list, independently of analytical subscriptions; see below. |
| POST | `/display/listings` | Display profile only: strict `{venue:string}` → `{venue:string,active:number,total:number}`. Explicit bounded refresh of one already authorized named native venue's metadata, only with no live owners or pending live-session reservations; see below. |
| POST | `/display/funding` | Opt-in display only: strict `{session_id,generation}` → independent PerpFinder funding reference for the selected verified HL default perpetual; manual only, 30-second cooldown, no native subscription. See below. |
| POST | `/replay` | `{session_id,generation,action,count?,speed?,delivery_index?}` → Frame. Actions `play`, `pause`, `step`, `speed`, `seek`, `reset`. Step 1–1000; speed exact string 0.01–100. Seek targets delivery index string. |
| GET | `/history` | Query `session_id,generation,start_delivery?,end_delivery?,limit?` → `{generation,cursor,events,truncated}`. Selected primary only, in native batch/event order. End is clamped to the admitted cursor. Limit 1–1000 events, at most 10,000 inspected deliveries and 4 MiB estimated result. Live retention: 4096 batches / 8 MiB; missing prefixes mark truncation. Rows have no delivery number or continuation token. See [exact delivery association and limits](terminal-b2-pr4/history.md). |
| POST | `/market-data` | `{session_id,generation,after_delivery?,after_event?,limit?}` → exact cohort books and cursor-paged native trades/continuity boundaries; see below. |
| GET | `/recordings` | `{version:'1',recordings:[...]}`; managed capture status, active owner and replay source IDs. |
| POST | `/recordings/start` | `{session_id,generation,scope?:'instrument'|'cohort'}` → recording list plus `recording_id`; freezes owned live keys in the requested scope (default `instrument`). |
| POST | `/recordings/stop` | `{session_id,generation,id}` → recording list plus `recording_id`; owner-only finalization and verification. |
| POST | `/costs` | Shared-core depth walk and directed comparison matrix; see below. |
| POST | `/visualization` | Exact bounded historical liquidity, trades, candles, footprints, profile and shared flow metrics; session/generation and explicit price/time grid. Half-open visible window, quality/retention reasons, incremental column token and chart publication ID. See [VISUALIZATION](VISUALIZATION.md). |
| POST | `/visualization/ack` | Chart-specific finite browser receive-to-paint timing for an issued view ID; returns server publication-to-ACK upper bound. Not an exchange latency or GPU-completion claim. |
| POST | `/ladder` | Current eligible native book grouped with explicit price quantum; exact side/cumulative base quantities and original-price quote notionals, ungrouped midpoint/spread summary, native step options and depth scope. Presentation freezing does not alter collection. See [VISUALIZATION](VISUALIZATION.md#ladder-and-proposal-risk). |
| POST | `/proposal-risk` | Hypothetical entry/stop, side and quantity or risk budget; explicit fee assumptions, native constraints and unavailable reasons. Neither an order nor guaranteed maximum loss. |
| GET | `/intelligence/view` | Independent bounded local research read; requires request `generation`, `basis`, `resolution`, with optional publication/time cuts and paging. No native session mutation or data acquisition; see below. |
| WS | `/stream?session_id=...` | One socket per session. Full Frames at up to 5 Hz; an idle paused/ended replay sends a full heartbeat about once a second. Plain v1 by default; optional `presentation=references-v1` is restricted to display-only live sessions as described below. Replay, selection and Paper resume wake the publisher. Disconnect destroys the session; reconnection creates an independent session, never steals another tab's state. |

`GET /instruments` returns a strong `ETag` and `Cache-Control: private, no-cache`.
`If-None-Match` revalidates that exact URL's previously received representation;
a match returns **304 with no body**, not an empty catalog. Instrument metadata,
source status/reasons and the preferred source all participate in the validator.
Unknown source IDs still return 404 before conditional handling. The catalog
worker owns a bounded **8-scope / 64MiB encoded-response cache**; root and
source-scoped queries do not evict each other on every poll. JSON encoding and
hashing remain off the event loop. The UI retains validators only within its
current lifecycle and exact request URL, reuses data only after a successful
304, and keeps refresh failures visible. Its polling cadence is unchanged.

### Display-only profile

`display` is a launch profile, **not a fourth session mode**. Modes remain
`live`, `demo` and `replay`. `Source.display_only:true` applies to every source
offered by that service; its live source supplies `display_primary`, an exact
native ID. Authored live transport still has `mode:"live"` **and**
`synthetic:true`: it is not observed provider data. Omitted live primary uses
the configured display primary, not a venue/quote substitute. Demo is prepared
on explicit selection; registered immutable replay remains read-only.

The service serves the same production app on numeric loopback, with one worker
and at most four sessions. Its document declares display-only before hydration;
that UI signal is not authorization. The server independently denies recording,
raw history/export, Paper, journal, alerts, research/intelligence routes and
`POST /discovery`, including when the selected source is demo or replay. Session/source
selection, replay controls and admitted read-only analytical routes remain
available. Unknown/disallowed routes return 403 before dispatch; errors expose
bounded reasons rather than provider payloads. No credentials, writable operator
database or managed capture is part of this profile. Browser market observations
are not persisted. The sole optional saved-list exception is an explicit
**Save list** storing a format version, exact favorite IDs and ordered monitored
IDs, never prices, observations, timestamps or source metadata. **Restore list**
explicitly validates and replaces quote watches; **Forget list** removes that
saved list without releasing current watches. Passive favorites may load on mount
but never subscribe. No startup, browsing, favorite toggle, source change or tab
state automatically saves/restores subscriptions. Existing ordinary browser
preferences are not overwritten.

All display HTTP responses, including assets and errors, use
`Cache-Control: private, no-store`, overriding the ordinary catalog caching
policy above. Host/origin checks and bounded request bodies still apply.
No-store and volatile application state are not a forensic guarantee against
OS swap, browser internals or crash dumps.

#### Native catalog and explicit listing refresh

Display startup already fetches broad metadata from the explicitly authorized
named native catalogs. BTC/ETH/SOL are starter watches, not the complete catalog.
The earlier starter-focused **Monitored** view hid that distinction; **Discover
all** exposes local catalog entries without new provider traffic. `/` and
**Browse markets** open Discover all; **Open market monitor** opens Monitored.
Search, filters, Favorites, view changes and 48-row pagination do not acquire
data. Same-base-ticker grouping is navigation only; economic sorting and quote/
settlement filtering retain exact identities, not ticker equivalence.

`POST /api/v1/display/listings` accepts exactly `{venue:string}` and returns
`{venue:string,active:number,total:number}`. Counts are JSON presentation numbers
for the resulting metadata listings, not current quotes or qualified live channels.
Unknown fields are refused. This is not ordinary `POST /discovery`: that route
remains denied in this profile. The new route refreshes only one already
authorized named venue using its bounded native metadata path; no generic
discovery, probes, new venue permission or analytical subscription is implied.

No live owner or pending live-session reservation may exist during the update.
The UI requires one **Filter venue**, then **Refresh listings**, then the explicit
**Refresh and reconnect** confirmation. The controller contract is
`TerminalController.refreshListings(venue:string):Promise<void>`. It retires its
own owner and awaits its exact deletion before posting the refresh; another tab's
live owner prevents the update rather than being closed implicitly. Only confirmed
success refreshes the catalog and reconnects the same exact requested primary
with starter watches. Optional analytical scopes and prior watches are not
automatically restored. A no-longer-eligible primary is unavailable, never replaced.

The original service-wide absolute deadline, traffic accounting, authorization,
refusal/cooldown and metadata fences remain in force. Failure or an ambiguous
timeout is surfaced without automatic retry or automatic reconnection; a resolved
controller promise alone is not a success indication. Metadata counts do not
qualify a quote, book, tape or financial operation.

The authored catalog contains 51 active entries and suspended ADA, still only
12 initial watches. HYPE perpetual (`hyperliquid:info:perpetual:HYPE`) and
HYPE/USDC spot (`hyperliquid:info:spot:@107`) are two distinct authored additions,
not current provider evidence. The native `@107` symbol and mixed-case `kPEPE`
are preserved; neither a common display ticker nor a search match supplies an
economic conversion. Hyperliquid HYPE/PURR perpetuals have documented USDC
denomination, distinct from native collateral identity. Coinbase Advanced admits
the documented **USDT-USDC** and **EURC-USDC** exceptions only with matching
verified, distinct, non-alias metadata; other `-USDC` aliases remain refused.
USD, USDT, USDC and EURC remain distinct assets. See
[native identity guidance and source](live-display/README.md#select-monitor-and-inspect).

#### Optional CDE price-only products

`DisplayProfile(..., coinbase_us_perps:bool=False)` corresponds to
`--coinbase-us-perps`, valid only with `--authorized-venue coinbase`.
`CoinbaseAdapter(include_us_perps=True)` discovery uses the existing Advanced
product host/HTTP authority with `product_type=FUTURE`; it does not add INTX or
a direct CDE feed. Only verified **BIP, ETP, SLP and XPP** roots with compatible
US-futures metadata qualify, not every CDE or `FUTURE` record.

Identity is exactly
`coinbase:advanced-cde:perpetual:<opaque-uppercase-native-product-id>`,
retaining the native `-CDE` tail. `BIP-20DEC30-CDE` is a documentation example,
not an ID generator or observed listing. The four-root non-expiring lifecycle
comes from Notices 26-28/26-34, not a date suffix; **30 December 2089** is an
operational reference date. No synthetic IDs, date rewrites or rollovers.
See [official lifecycle and product sources](live-display/venues.md#cde-lifecycle-correction-resolved-rules-unresolved-wire-mapping).

This explicit **quote-only** class supplies genuine Advanced ticker bid/ask,
exact mid/spread and ticker last when present. Unresolved futures WS sizes are
not normalized, multiplied or relabeled using contract specifications.
No size/volume, individual tape, analytical depth, derivative context, candles,
primary selection or analytical comparison is admitted. The first eligible
BIP adds one starter watch only when opted in; no CDE watches or fixture changes
are added by default.

#### Optional independent funding reference

`DisplayProfile(..., perpfinder:bool=False)` / `--perpfinder` sets
`display.perpfinder` and is passed to `DisplayTransport(..., perpfinder=True)`
only when enabled. Display Frames expose availability as
`source.perpfinder:boolean`, not as a native venue or a `GET /discovery` flag.
The option grants no request on startup, selection or source change and no
background polling or automatic retry.

`POST /api/v1/display/funding` accepts only `{session_id,generation}`.
The browser invokes `terminal.workflow('/display/funding', {}, signal)`, which
supplies the current owner/generation; it never supplies a provider URL, ticker
or venue. The backend resolves the selected verified exact Hyperliquid
**default perpetual** base ticker, not a spot/builder/alias or supplier-inferred
native instrument. A **30-second cooldown** bounds explicit requests; it is
neither an automatic refresh nor a claim that the data is 30 seconds old.
Disabled, ineligible, demo/replay, stale-generation and denied/expired scopes
must not acquire supplier data.

The response is an independent object, not a Frame or native `AssetContext`:

```text
{
  session_id, generation, asset,
  updated_at:string, quality:string,
  rows:[{
    venue,
    rate_1h:string|null, raw_rate:string|null,
    interval_hours:string|null, interval_source:string|null,
    interval_age_ms:string|null
  }]
}
```

Economic values and interval ages remain exact strings; null is unknown, not
zero. Supplied one-hour-normalized rates, raw rates and actual interval provenance
remain distinct; no assumed eight-hour conversion, annualization, source timestamp
or realized payment is synthesized. `updated_at` and `quality` describe supplier
reference evidence, not exchange event time, verified latency or native freshness.
Supplier rows do not establish native instrument equivalence or coverage.

Only the backend's controlled `http_scope` can request the fixed route shape
`https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1`, substituting
only the verified selected base ticker. `DisplayTransport.check('perpfinder')`
uses the existing network/health, refusal, shared limits and absolute deadline
policy. No browser-to-provider access, direct offshore feed, additional exchange
authorization/watch, credentials, storage, capture or execution is enabled.

The [API offer](https://perpfinder.com/docs/api) is free/keyless; the
[published numerical-data license](https://perpfinder.com/terms) permits display
with visible linked **[Data: PerpFinder](https://perpfinder.com)** credit.
That grant is supplier-specific, not native-venue permission or a widening of
this profile's no-capture/no-export boundary. See
[supplier rights and limitations](live-display/venues.md#independent-delivery-and-supplementary-data).

#### Opt-in display WebSocket serialization

HTTP Frames always retain plain v1 objects, including session creation, reads
and mutation replies. `/api/v1/stream?session_id=...` also remains plain v1 by
default. Only an explicit `&presentation=references-v1` negotiates the
reference-table representation. The server validates the optional value and
refuses this presentation for non-display or non-live sessions with WebSocket
code **1008**. The production browser requests it only when the initial HTTP
Frame has `source.display_only:true` and `source.mode:"live"`; display demo/replay
and ordinary clients keep their existing representation. No new endpoint,
recording format or domain protocol is introduced.

Each negotiated message is a complete, already-completed v1 presentation
snapshot with one additional top-level `reference_table: object[]`. Only these
object positions become zero-based JSON integer indices into that table:

- `analytics.metrics[*].asof`, `.quality` and non-null `.trade_evidence`;
- each element of `analytics.metrics[*].references` and `.trade_references`;
- each element of `analytics.display_evidence[*].references`.

The table is present even when empty, including when analytics is null or
absent. Nulls, empty arrays, missing optional fields and exact lexical strings
are preserved. Shared immutable DTO objects are interned by identity within
this one snapshot, not by equal values; equal prices with different provenance
are not merged. Packing does not mutate producer objects or earlier Frames.
Indices have no meaning in another message, epoch, generation, session or
owner; there is no cross-frame dictionary, delta dependency or retained lookup.

Before exposing a Frame to existing consumers, the browser validates the
negotiated envelope, frame type/version/session, table bounds, integer indices
and referenced object shapes, then hydrates those exact fields with
within-frame shared objects. Missing tables, invalid or out-of-range indices
and mismatched reference shapes are refused, never repaired from prior Frames
or silently treated as plain v1. The exposed Frame contains no transport table;
compact metadata is not persisted. The existing incoming text limit of
2,000,000 characters remains enforced.

Receipt is stamped before JSON parsing and hydration, so both remain charged
to browser receive-to-paint timing. Validation and hydration precede committed
presentation; the existing ACK follows two visible animation-frame
opportunities, not decoding alone. One in-flight output Frame, bounded pending
ACKs and publication cadence are unchanged. This is lossless serialization of
repeated presentation provenance, not coalescing of required analytical events.
Tape, marks, quote monitor, telemetry, quality/reasons, native event order and
financial precision are unchanged. It does not improve market coverage,
continuity, freshness, provider availability or admission, and is independent
of upstream subscription ownership.

Live display Frames add **two sibling fields**, not `monitor.budget`:

```text
monitor:{
  rows:[{instrument_id,metadata_version,state,reason,epoch,touch,context}],
  limit,stale_ns,connections,subscriptions,attempts,messages,payload_bytes
}
budget:{
  state,remaining_seconds,connections,opening,subscriptions,attempts,
  http_requests,payload_bytes,blocked:{[venue]:reason}
}
```

`monitor.rows` retains this owner's requested order. `limit` is 48;
`stale_ns` is a decimal nanosecond string (currently `"5000000000"`).
`epoch` and counters are numbers. Monitor counters describe the shared quote
owner, not just this row or session; budget counters cover the shared display
transport, including analytical, metadata and candle traffic, not just quotes.
`budget.subscriptions` is cumulative admitted subscription-message accounting,
including heartbeat subscriptions and reconnect resubscriptions, not an active
logical-subscription count or the remaining rolling allowance.
Budget `state` is `open`, `expired`, `exhausted` or `closed`;
`remaining_seconds` is a rounded-up sampled duration, not an extension on read.
`blocked` is a venue-to-reason map. A non-open/missing budget or blocked venue
withholds its affected values even if a previous row said `current`.
These fields are absent from demo/replay Frames, not fabricated empty live
observations.

Quote row states are `connecting`, `waiting`, `current`, `stale`, `recovering`,
`blocked` and `unavailable`; `reason` is a string or null. `current` means a
fresh touch observation, not complete depth, tape, provider approval or financial
eligibility. ACKs and connection success are not observations.
`touch` and `context` are independently nullable lanes, each carrying
`channel`, nullable `exchange_ns`, `received_wall_ns` and `age_ns`.
Times/ages and optional native `bid`, `ask`, `bid_size`, `ask_size`, `mid`,
`spread`, `last`, `mark`, `oracle`, `index`, `funding`, `open_interest`,
`day_notional_volume` values
are exact strings. Optional values are absent when not supplied; no zero,
index proxy, invented Last or executable price is inferred. Ticker Last is
not an individually admitted tape print. Native quote, settlement and quantity
units come from the exact matching instrument/metadata version.
Hyperliquid `dayNtlVlm` maps unchanged to `context.day_notional_volume` and ages
with context, not touch. The primary summary and exact inspection retain native
24-hour quote notional, funding's documented **1h payment interval**, and
**base-unit OI**. No FX conversion is applied: ordinary default perps are
USDT-denominated, HYPE/PURR USDC-denominated, independently of settlement
identity. There is no inferred funding countdown or index proxy.
CDE price-only touches omit quantities and context; contract multipliers do
not establish Advanced ticker quantity units.

Age uses the monitor's receive-monotonic clock, not exchange or browser wall
time. Each lane becomes null at `age_ns >= stale_ns`; context can expire
independently of touch. The browser adds its own monotonic residence since Frame
receipt and withholds obsolete, disconnected or expired observations. Exchange
time may be absent; receive-wall time is provenance, not proof of network
latency. Monitor epoch is a quote connection/scope fence, not the native
book/tape connection identity or terminal generation.

`POST /display/watch` requires a live display session and its current generation,
with 0–48 unique, eligible exact IDs (at most 256 characters per resolved ID).
An empty list releases this owner's quote leases. Validation is all-or-none;
unknown, suspended, duplicate or unsupported products are refused, not replaced.
The complete returned list confirms ownership, not freshness. Watch replacement
preserves primary selection, generation, replay/analytical history and explicit
comparison/context scopes. It does not lease L2/trades. Primary selection still
uses `/subscriptions`; `/comparisons` independently admits at most one optional
market comparison and one context instrument per display session.

Native analytical subscriptions retain the existing canonical keys and pinned
metadata; base symbols, quote aliases and spot/perpetual labels cannot merge
owners. Quote owners share exact compatible venue scopes, with at most four
owners and 64 distinct aggregate watches. Changed scopes invalidate departing
observations before socket teardown. Browser reconnect creates a new session;
source changes release the previous owner's leases. Neither restores missing
history nor resets the service-wide budget. Interrupted watch mutations must
be inspected through the current Frame, never automatically retried.

The CLI defaults to 3600 seconds for operator-authorized public display and
900 seconds for authored feeds. Set `--duration-seconds` from 1–28800. The
deadline starts at first transport admission. At most 10 in-flight plus active
WebSocket connections can coexist. Across all owners, the trailing 900 seconds
admit at most 120 WebSocket dial attempts, 960 subscription messages, 240 HTTP
request starts and 256 MiB charged application payload. The shared authority
charges subscription messages before send, including heartbeat subscriptions
and reconnect resubscriptions. This is separate from active logical subscriptions:
960 = 120 dials × eight mean subscription messages for multi-topic subscribers,
not a per-dial allowance or exemption from protocol pacing.
Charges age out only after the whole second in which they occurred is outside
that window; the full allowance never resets at a window boundary. Reported
traffic counters remain cumulative, not remaining allowances. Individual
transport messages are bounded to 8 MiB and quote messages to 1 MiB. These are local
ceilings, not provider quotas, RSS bounds or sustainable-rate claims. Expiry or
exhaustion closes transport; venue denial is retained for that service lifetime.
Once the shared budget ends, new live sessions, live subscription changes and
analytical reads (including previously cached candles) return **403**. Status
and teardown remain available; a live Frame no longer qualifies the book,
tape, studies or monitored values. A separate demo or registered replay does
not use a live grant.
Four consecutive unsuccessful quote connections park their venue group with
`retry_exhausted:<reason>`. Each retry starts a new epoch. A full minute of
touch delivery without a stale interval ends a failure streak; acknowledgements
and heartbeats do not. This never resets transport limits or a venue refusal.
Coinbase/Kraken heartbeats attest transport, not fresh checked depth or genuine
trades. Native book and trade readiness remain independent of quote recovery;
`owner_busy; last_completed_presentation` is a held diagnostic snapshot, not
fresh evidence or proof of a transport interruption.
An in-sequence Coinbase ticker batch with unusable values withdraws **all**
touches named in the batch without publishing any of them. Only a fresh,
valid absolute ticker can restore a withdrawn touch. Sequence gaps, structural
errors and unknown products still invalidate the group. This does not change
book or trade sequence handling.
Changing watches, reconnecting a tab or choosing another host must not bypass
a denial. Latest admitted venue candles share this budget; older venue-history
paging is refused. Demo/replay cannot request provider candles.

The earlier [authored admission decision](live-display/admission.md) authorized
zero provider requests for that qualification; it is not a statement of the
current independently permitted personal-display scope. Operator attestation
does not supply provider approval. Public personal display and authenticated
account/trading permissions are distinct; applicable data-use restrictions still
apply. See the [operator guide](live-display/README.md#human-public-use-only-with-independent-permission)
for the eligible one-hour integrated command, rights prerequisites and limited personal
observation. Neither that observation nor authored QA authorizes new unattended
access or qualifies provider availability.

### Market-intelligence research view

`GET /api/v1/intelligence/view` reads an existing local catalog selected by the
operator's `LOB_INTELLIGENCE_ROOT` environment setting at server startup.
Unset configuration returns HTTP 200 with schema `market-intelligence.v1`,
`status:"unavailable"` and `reason:"not_configured"`, including six unavailable
lanes. It does not create a catalog, download sources or substitute demo data.
Setup and evidence boundaries are in the
[market-intelligence operator guide](market-intelligence-pr8/README.md).

Example descriptor (a read, not acquisition):
`/api/v1/intelligence/view?generation=1&basis=aggregate&resolution=minute&limit=60&offset=0`.

| Query field | Contract |
| --- | --- |
| `generation` | Required unsigned decimal request-generation token, at most `2^63-1`; echoed as a string. **Not** the terminal session generation. |
| `basis` | Required: `aggregate`, `execution`, `kline` or `observed`; products and clocks remain distinct. |
| `resolution` | Required: `minute`, `hour`, `day`, `week` or `year`; a requested resolution does not establish that much source coverage. |
| `bundle` | Optional lowercase 64-character SHA-256 publication identity; otherwise resolve the eligible publication at the knowledge cut. |
| `known_ns` | Optional unsigned UTC nanoseconds through `2^63-1`, inclusive. Defaults to current local knowledge time. |
| `start_ns`, `valid_ns` | Optional unsigned UTC nanoseconds through `2^63-1`; valid window is `[start_ns, valid_ns)`. Omitted bounds resolve from the pinned publication and bounded query window, not the native replay cursor. |
| `limit`, `offset` | Exact-row page size 1–240 (default 60) and offset 0–1,000,000 (default 0), applied per lane. |

Unknown/repeated fields, invalid bounds and query strings over 2,048 bytes
return 422. HTTP accepts no paths, SQL, provider URLs, wallet selectors or
verification switches. Reads use one publication pin, validate selected fact
bytes and retain source/method/rights constraints. Admission allows at most two
readers without a queue; the request deadline is 10 seconds and the response
budget is 2 MiB. Busy, missing/revoked evidence, integrity, resource and deadline
failures produce typed unavailable envelopes, not partial totals marked ready.
Responses use `Cache-Control: private, no-store`.

The envelope carries `bundle`, first local `published_ns`, resolved cuts,
request generation, basis/resolution, evidence class and six lanes:
`datasets`, `flow`, `cohort`, `forced`, `thresholds`, `zones`. Each lane retains
source, units, method, coverage, limitations, exact rows, total/omitted counts
and bounded display tiles linked by row key. Economics and timestamps remain
strings; null values retain reasons. Tile coordinates/intensity are display
projections, not authoritative values. A ready envelope does not certify every
lane or complete market coverage.

This route neither consumes a native session ID nor changes subscriptions,
selection, recording, replay cursor or Paper. Browser reads separately fence
the native session/source/generation/selection and discard obsolete work; those
identities are not relabeled as research publication identities. Local
publication/knowledge time is not historical exchange receipt. Controlled
engineering evidence, observed market evidence and hypothetical scenarios stay
distinct; the route does not grant acquisition or redistribution rights.


### Native market-data delivery

Live requests capture one bounded immutable, owner-completed prefix, then
perform paging, valuation and DTO construction on the read worker without
blocking analytical ingestion. The captured clock, source identity, admission
and retention floors remain attached to that prefix; final lifecycle checks
reject obsolete or unavailable sessions. Replay readers remain thread-affine.
The HTTP market-data and session-frame routes encode completed JSON-safe DTOs
off the event loop without a second framework traversal.

`POST /market-data` requires the current `session_id` and decimal-string
`generation`. Optional `after_delivery` defaults to `'0'` (at most 24 decimal
digits), `after_event` to `-1` (integer −1–1,000,000,000), and `limit` to 1000
(integer 1–2000 returned trades plus boundaries, subject to atomic fan-out below).
Delivery zero requires event −1.

The response is:

```text
{version:'1',session_id,generation,
 cursor:{delivery:string,event:number},highwater:string,gap:boolean,has_more:boolean,
 retention:{floor:{delivery:string,event:number},
   stream_floors:{[stream_id]:{delivery:string,event:number}}},
 books:[...],instruments:[...],trades:[...],boundaries:[...],
 now:{clock_id:string,mono_ns:string,wall_ns:string|null}|null,
 display_frontier_ns:string|null,source_identity:string,
 time_basis:'receive_utc',display_time_reasons:string[]}
```

The cursor is an **exclusive (delivery, event offset) pair**, not a trade ID,
timestamp or ingest ordinal. Start with `('0',-1)`; pass the returned
`cursor.delivery` and `cursor.event` as the next request's `after_delivery` and
`after_event`. Paging can stop inside a multi-event delivery without replaying
earlier prints. Nontrade and out-of-cohort events also advance the cursor;
an empty delivery ends at event −1. Therefore a response with no trades can
still advance. An event offset beyond an inspected delivery's event array is
invalid, not silently clamped.

Only owner-completed canonical deliveries are inspected, in recorded total
order. `highwater` is the current replay delivery cursor or completed live
delivery index, never a future recording endpoint. `has_more` means a request
bound interrupted scanning; continue from the returned pair, including after
empty trade pages. Each request inspects at most 10,000 events and 10,000
batches, applies the combined trade/boundary limit, and bounds their estimated
representation to 2 MiB. One canonical event's fan-out boundary group is atomic:
it is deferred to the next page if needed, or admitted whole as the first group
even when it exceeds the requested limit or size estimate. This estimate is
not a total HTTP response-byte cap. Live history separately retains at most
4096 batches / 8 MiB of accounted events; replay reads verified source history
only through its current cursor.

`gap:true` means the supplied pair precedes the retained live boundary or its
delivery is ahead of `highwater`; scanning restarts at the available boundary.
It does not fabricate lost events or prove exchange continuity. Clear obsolete
trade history on a cursor gap; session/generation/source/instrument changes
invalidate all display caches. Do not join histories across these fences.
Trade-history resets preserve independent depth/OBI. Books are current snapshots
at the query frontier, not reconstructed snapshots at each trade-page cursor.

`retention.floor` is the effective raw/admitted-history inclusive floor;
`stream_floors` independently retire affected streams. Drop cached rows at or
before these exact cursor pairs **on every page**, even when `gap:false` and
already caught up. Do not erase unaffected streams or depth/OBI on a trade-only
retirement. The session-owned admitted history has independent 10,000-trade /
8 MiB bounds and is also pruned when live raw history retires its prefix.

`instruments` contains the selected native instrument and streamable same-base,
same-market peers from the session's streams, bounded to 16 products with
venue-fair selection. Quote and settlement identities remain separate.
`books` retains native quality, coverage, capabilities and provenance, with at
most 100 levels per side and
`presentation:{depth_limit,bids_omitted,asks_omitted}`. Each book also has
`eligibility`, evaluated for display at `now`, or null before clock evidence.
Ineligible last-known books may be present; receiving a book is not permission
to trade or a claim of full depth.

Live subscriptions default to only the exact primary's book and trades:
two canonical keys for Kraken BTC/USD. No peer or related Hyperliquid context is
implicitly leased. `POST /comparisons` independently adds/removes named market
or capable exact-native context scope. The frontend calls
`terminal.compare(id, enabled, scope = 'market')`; pinning, catalog browsing,
panel visibility and display-cohort changes do not invoke it. Optional-peer
failure does not substitute the primary. Display compatibility/quote filters
still apply to already admitted evidence; they do not grant additional leases
or financial conversion authority. Recording retains its own frozen ownership.

Each displayed level preserves exact native `price` and `quantity` and adds
`base_quantity` and `quote_notional`. Each trade is
`{trade,asof,stream_id,base_quantity,quote_notional,instrument_id,cursor,source_identity,display_time_ns}`,
where `trade` retains quantity units, taker side/provenance and
`is_subscription_history`, and `asof` is the original event reference.
`source_identity` is
`{session_id:string,segment_id:string,clock_id:string,connection_epoch:string}`:
the native event's continuity identity, not the terminal session/generation.
These financial fields are decimal strings or null, never plotting numbers.
Native base units and documented linear base-valued contracts use
`base_quantity = quantity * contract_multiplier`; documented inverse
quote-valued contracts use `quantity * contract_multiplier / price`.
For inverse contracts, `quote_notional = quantity * contract_multiplier`
directly, preserving the exact quote product rather than multiplying a rounded
base quotient back by price. Other supported valuations use
`quote_notional = base_quantity * price`, under the native Decimal context,
in the instrument's own quote asset. Unsupported contract valuation, or a
trade quantity-unit mismatch, yields null for both derived fields.
`reference_multiplier` is not a valuation conversion. No quote conversion or
settlement/P&L model is implied.

The additive `boundaries` array contains
`{instrument_id,stream_id,cursor,asof,kind,reason}`. `kind` is `gap`, `reset`,
`disconnect`, `source_change` or `rejection`; `reason` preserves the native
reason code. Only affected trade streams in the display cohort are emitted.
A native gap can fan out to its own stream and declared `affected_streams`,
sharing one canonical cursor; book-only controls do not reset trade studies.
Merge trades and boundaries in cursor order. Compare `source_identity` per
trade stream across pages, including transitions without an explicit boundary.
Restart affected trade continuity on either signal, without discarding
unrelated stream evidence or valid depth. Ordinary acknowledgments/heartbeats
are not trade boundaries. The top-level `gap` flag instead describes cursor
retention/frontier loss and requires a broader display-history reset.

Trades are delivered evidence, not individually quality-certified executions:
unknown aggressors stay unknown and subscription-history flags stay visible.
Use book quality/eligibility and coverage limitations alongside display studies.
`now` is the native source clock; replay uses its recorded monotonic highwater
and cannot expose events beyond its current delivery. Original exchange/receive
timestamps remain in `asof`. Never substitute browser wall time for replay
freshness or send display aggregates back as economic inputs.

`display_time_ns` is the exact admitted trade timestamp: the source's first
receive-wall anchor plus its same-clock receive-monotonic delta. It is not an
exchange timestamp or browser time. `display_frontier_ns` projects the source
monotonic highwater using that same origin; it may advance without trades and
is independent of the returned page cursor. Use it to close existing buckets
without inventing empty bars. Later admitted prints can revise a closed bucket:
closed denotes elapsed source time, not completeness. Discontinuities are
disclosed in `display_time_reasons`. For plotting milliseconds, divide exact
nanoseconds first (`Number(BigInt(ns) / 1_000_000n)`), then check the safe plotting
range; never round `Number(ns) / 1e6` across a bucket boundary.

The display bridge recomputes timeframe, tick/indicator and venue changes from
retained trades without restarting the native session; only a changed depth
cohort resets depth history. Busy mutations pause polling without clearing
same-owner caches or cursor. Retention does not certify freshness.

Status lag uses exact `receive_wall_ns - exchange_event_wall_ns` before
conversion to display milliseconds. Missing exchange timestamps,
subscription-history prints, negative differences or nonfinite projections
are unavailable (`—`), not zero. Positive differences still include clock skew.
**Recorded lag** describes original capture-time receipt, not replay delivery
latency; demo uses **Synthetic lag**. Neither measures browser paint latency.

### Managed recordings

`GET /recordings` returns:

```text
{version:'1',recordings:[{
 id:string,label:string,status:'recording'|'complete'|'incomplete'|'error',
 source_id:string|null,reasons:string[],session_id:string|null,
 scope:'instrument'|'cohort',instruments:string[],
 channels:[{venue:string,instrument_id:string,stream:string}]
}]}
```

`session_id` is the active owning terminal session, not the native recording
manifest identity; it becomes null after finalization and after restart.
An active recorder can already report `incomplete` or `error`, so status alone
does not determine ownership. Start/stop return this same list **plus**
`recording_id`, the ID affected by that mutation.

`POST /recordings/start` requires `{session_id,generation,scope?}` and a live
session. There are exactly two scopes:

- `instrument` (default): all currently owned keys for the selected primary
  instrument, including its book/trades and any owned reference/context channels.
- `cohort`: all currently owned native session keys, including reference/context
  channels. This is the native session cohort, not merely visible chart venues.

The scope and key set are fixed at start. `RecorderBinding` holds its own
leases; later display, instrument, cohort or scope-selector changes do not
retarget an active capture. Default instrument capture does not acquire or
require unrelated cohort channels. Attaching starts a fresh bootstrap/epoch on
the shared owners, preserving other leases rather than pretending a mid-book
join is complete. Pre-attachment loss remains recorded by existing captures;
it does not poison the new capture's completeness. Loss after attachment still
makes that capture incomplete.
Capture lifecycle operations remain serialized against selection and closure,
but recorder disk work and owner reconnects do not block analytical draining.

Rows persist `scope`, sorted native `instruments` IDs and `channels` summaries
(`stream` is the channel name, not a stream ID) in managed capture metadata for
restart discovery. Bounds are 24 instruments, 48 channel/key entries and 64 KiB
metadata; the native manifest retains the full subscription keys and evidence.
Scope metadata declares intended capture membership, not successful receipt:
missing channel evidence, gaps and incomplete captures are not made complete
by selecting either scope, stopping successfully or restarting the server.

Bounds are **one active capture per session, two active captures per server,
64 retained managed catalog entries, and a 128 MiB managed budget per capture**.
These are admission/storage bounds, not sustained-capacity or RSS guarantees.
Capacity rejects with 429; an already-recording owner gets 409. Non-live
sessions, scopes with no live streams or scopes exceeding native bounds get
422. Failed/incomplete rows count toward the catalog bound; this API has no
delete or automatic oldest-row eviction route.

`POST /recordings/stop` requires `{session_id,generation,id}`, with `id` exactly
32 lowercase hexadecimal characters. Only its active owner may stop it;
missing, already-stopped or foreign active IDs return 404. Stale generation
returns 409. A failed live feed remains stoppable. Finalization status and
reasons must be inspected even after HTTP success: stop can return an error
row. Only a complete, verified capture gets a non-null replay `source_id` and
is registered immediately in `/instruments`, without restart.

Closing the owning session (including its stream disconnect) finalizes its
captures; server shutdown finalizes all active captures before registry close.
Other sessions cannot adopt or stop them. Mutation cancellation is shielded
through completion: refresh the list before retrying an interrupted request.
The browser gives these durable mutations their own owner-fenced cancellation
scope rather than the ten-second analytical-query deadline. Reconnect/attachment
and replay validation can take longer; an interrupted client must inspect the
recording list instead of assuming the operation failed.
The server chooses opaque paths under `--state-dir/recordings`; browsers never
submit filesystem paths. Startup recovers and verifies managed entries from
that directory, rediscovers usable replay sources, and retains incomplete/error
reasons such as `capture_interrupted` or `capture_verification_failed` rather
than advertising interrupted history as healthy. Preserve the state directory
for restart discovery; embedded temporary runtime state is not durable storage.

### Explicit visualization viewport origin

`VisualizationRequest` accepts optional `price_min`: an exact, finite,
nonnegative decimal **string**, 1–128 characters, subject to the shared native
decimal precision and magnitude bounds. Numeric JSON values are not accepted.
An explicit origin requires an explicit supported `price_step`, must
be aligned to that step, and cannot be combined with `recenter: true`. The
native visible lower bound is
`max(0, price_min + price_offset_rows * price_step)`, computed with exact Decimal
arithmetic. Unsupported or misaligned values are rejected, not rounded. A pan
whose derived origin exceeds the same bounded input domain is rejected before
publication; returned origins remain valid inputs for subsequent pinned queries.

This additive field controls a query viewport, not native price bins or retained
history. A caller resends its own origin and step to keep its viewport stable
when a sibling chart recenters; it does not create a stateful backend pane.
Omitting `price_min` retains the existing fitted-anchor/recenter semantics.
Session, generation, source-clock and selection fences, history/depth bounds,
and quality eligibility remain unchanged. Multiple panes within one browser
session share the selected instrument and source; independent viewports are not
independent feeds. See [VISUALIZATION](VISUALIZATION.md).

### Visualization receive-clock axis

Every `VisualGrid` (`version: '1'`) includes a required `time_axis` object. It is
complete even when `replace: false` and `columns` is empty; replace the previous
axis rather than merging it as a column delta. No request fields are added.

```ts
type ReceiveClockSegment = {
  id: string;
  start_ns: string;
  reference: Reference;
  cause: 'initial_pair' | 'wall_offset_change';
  offset_change_ns: string | null;
};
type ReceiveTimeAxis = {
  version: '1';
  basis: 'receive_mono_highwater';
  projection: 'piecewise_receive_pair_v1';
  source_identity: string;
  clock_id: string;
  scope_id: string | null;
  available_start_ns: string | null;
  available_end_ns: string | null;
  offset_change_threshold_ns: '1000000';
  segments: ReceiveClockSegment[];
  last_unapplied_pair: {
    admission_ns: string;
    reference: Reference;
    offset_change_ns: string;
    reason: 'nonadvancing_receive_pair';
  } | null;
  reasons: string[];
};
```

`Reference` is the unchanged exact native event reference: `session_id`,
`ingest_ordinal`, `event_index`, `exchange_event_wall_ns` (nullable),
`receive_wall_ns`, `receive_mono_ns`, and `clock_id`. Timestamps, ordinals, offsets
and counters remain decimal strings; offset changes may be negative. Segment
starts are strictly increasing admission boundaries, not replacement receive
timestamps. Compute `reference.receive_wall_ns + (t - reference.receive_mono_ns)`
using exact integer arithmetic. Coverage endpoints are inclusive and clipped to
the requested range and captured frontier; segment validity ends exclusively at
the next segment boundary. Never extrapolate outside coverage.

The axis clock agrees with `VisualGrid.clock_id`. Source identity is native
recording/demo/live provenance, not a browser identifier; `scope_id` is opaque
contiguous-epoch identity, **not** the reference's session ID. It distinguishes
A → B → A clock transitions and is null before receive evidence. No-book views
can still have clock coverage. Runtime source/generation/selection fences remain
required; the axis is not a freshness or financial eligibility substitute.

At an advancing original receive frontier, an offset difference of at least
1 ms creates a new segment. Smaller pair variation does not move established
labels. Late/equal-frontier conflicts are diagnostic only. Historical responses
omit future segments and unapplied-pair diagnostics, preserving original
predecessor anchors when clipping. Axis reasons are `receive_clock_unavailable`,
`receive_clock_history_truncated`, `requested_receive_clock_history_unavailable`,
`wall_offset_change`, `nonadvancing_receive_pair`, and `source_clock_changed`.
These do not change financial `reasons` or `complete_window`.
See [receive-clock projection](VISUALIZATION.md#receive-clock-display-projection)
for bounds, checkpoints, and replay reconstruction semantics.

### M5 consumer routes

All routes in this section are **POST** and require `session_id` (1–64 lowercase
hex characters) and decimal-string `generation` (at most 20 digits). Unknown
fields are rejected. These are local analysis/simulation mutations, not exchange
orders. Runtime checks generation both before and under ownership fences.

Unless stated otherwise, responses carry
`{version:'1',session_id,generation,source_identity,delivery_index,...}`.
`source_identity` is the native source fence, not the server-lifetime catalog ID;
domain delivery indices, clocks, rates, quantities and counters remain strings.
Consumer results are explicit queries, not extra full evidence on every Frame.

| Route | Additional request fields | Response |
|---|---|---|
| `/alerts/query` | `event_limit=20` (integer 1–100) | `snapshot`, `kinds:[{kind,unit}]`, `evaluation_scope:'last_delivered_batch'`, `presentation` |
| `/alerts/rules/put` | Alert fields below; also `event_limit` | Same as query |
| `/alerts/rules/remove` | Required `rule_id`; also `event_limit` | Same as query |
| `/alerts/evidence` | Exactly one `rule_id` or digit-string `event_id` (up to 20 digits) | Full bounded `evaluation`; 404 if absent from retained prefix |
| `/context` | `fx_rates=[]`, at most 16 | `snapshot:{instrument_id,now,watchlist,contexts,basis,reasons}` |
| `/positioning` | Required `interval` (any of the 15 candle intervals); `limit=300` (integer 1–500) | Observed open-interest/funding `series` on the session-candle axis; see below |
| `/paper/query` | `orders_limit=20`, `fills_limit=20`, `funding_payments_limit=20`, `liquidations_limit=20` (each integer 1–100) | `capability`, `snapshot` |
| `/paper/configure` | Required `balances`, `fees`; optional `risk_models=[]`, `funding_models=[]` (each list at most 64); three latency fields below; query limits | `capability`, new run's `snapshot` |
| `/paper/orders` | Required `side:'buy'|'sell'`, `quantity`; optional `instrument_id`, `order_type:'market'|'limit'` (default `market`), `limit_price`, `reduce_only=false`; query limits | `capability`, `snapshot` |
| `/paper/cancel` | Required `order_id`; query limits | `capability`, `snapshot` |
| `/paper/runs` | `limit=20` (integer 1–100) | `runs` summaries across stored sources |
| `/paper/archive` | Required `run_id`; query limits | `archived:true`, `archive_scope:'historical_accounting_not_current_replay_state'`, `snapshot` |
| `/paper/resume` | Required `run_id`; query limits accepted | A new-generation **Frame**, not a consumer snapshot |
| `/journal/query` | `limit=50` (integer 1–100), `all_sources=false`, optional `run_id` | `entries`, `scope`, `limit` |
| `/journal/put` | Required `rationale`; optional `entry_id`, `entry`, `stop`, `context=''`, `run_id`, `order_id` | Saved `entry` |
| `/research/query` | `limit=20` (integer 1–100), optional `attempt_id`, `trial_offset=0` (integer 0–50000), `trial_limit=50` (integer 1–200) | `{version,session_id,generation,attempts,attempt,config,source,report}` |

#### Alert rules and evidence

Required fields: `kind`, `direction:'above'|'below'`, exact-string `threshold`
and `rearm_threshold`. Kinds are `spread_shock`, `depth_shock`,
`large_executed_print`, `event_ofi`, `best_quote_imbalance`,
`persistent_displayed_liquidity` and `net_cost`. Optional `rule_id` (1–128
characters) updates a rule; omission creates an ID. Optional `instrument_id`
(1–512) defaults to selection; it must identify a unique currently observed book.

`window_ns='0'` and `cooldown_ns='0'` are nonnegative digit strings (up to 20
digits). Only `event_ofi` and `persistent_displayed_liquidity` require a positive
window; other kinds require zero. `depth_side='bid'|'ask'` defaults to `bid`;
`depth_bps='10'` must be positive and below 10000. Above rules rearm strictly
below their threshold; below rules rearm strictly above it. Thresholds are
absolute metric levels, not percent changes. Returned `kinds` supplies units.

`net_cost` additionally requires `sell_instrument_id` and positive
`base_quantity`; these two fields are forbidden for other kinds. `buy_fees`
and `sell_fees` default to unknown fee objects. `latency_bps='0'` and
`rebalance_quote='0'` are explicit nonnegative stress assumptions.

Fee objects contain optional `fee_bps`, `fee_provenance`, `fee_date` and
`fee_asset_id`. A known fee requires the first three together, finite
`0 <= fee_bps < 10000`, nonempty provenance (up to 256 characters) and a valid
ISO date. Omitted rates are unknown, never zero. Economics strings are bounded
to 128 characters; asset IDs to 256. These fee objects are also used by paper.

The engine bounds rules to 64, retained fires to 256, commands to 4096 and
supporting evidence collections to 200; oversized evidence is unavailable, not
silently treated as complete. Query returns the newest requested fires, all
current rules/evaluation summaries, `dropped_events` and
`presentation:{event_limit,events_omitted}`. Summaries omit references, metric,
prints, displayed liquidity, pair, trade and book evidence and expose
`evidence_available`; fetch `/alerts/evidence` explicitly for those records.
Evidence is a retained-prefix snapshot, not a continuously refreshed claim.

#### Context and FX

Each FX input has required `base_asset_id`, `quote_asset_id`, positive exact
`bid`, `ask`, `asof:{clock_id,mono_ns,wall_ns?}`, and `source`; optional
`conversion_fee_rate` and `assumed=true`. Clock IDs/sources are at most 256
characters, clock integers at most 24 digits. Quotes must be ordered and
conversion fees nonnegative and below one. Missing conversion fees do not imply
free conversion. Context uses the same native conversion/quality checks as costs.

Reference watchlist and context channels are independently qualified, each
bounded to 64 streams; the engine accepts at most 256 streams/64 instruments.
Related spot/perpetual candidates expose three basis rows (`mark`, `oracle`,
`mid`), bounded by 192 rows. Fields preserve source instruments, quote/settlement
identities, as-of, eligibility and per-field reasons. Missing fields/channels,
incompatible underlying identity/units, stale or skewed clocks and missing FX
leave basis unavailable. USDT, USDC and USD are not interchangeable.
`funding_cost_in_spot_quote` is the FX cost to acquire the reference amount,
**not funding-rate P&L**. Basis cost scope includes FX spread/conversion fees,
not trading fees, funding P&L, executable arbitrage or a realizable hedge.

#### Observed open interest and funding

`POST /api/v1/positioning` returns the history of the same admitted
`AssetContext` observations that `/context` shows only as a latest value. It is
session-observed, venue-reported context: not an executable price, an exchange
guarantee, account state or a paper funding input.

```text
{version:'1',session_id,generation,source_identity,delivery_index,
 instrument_id,interval,status:'ready'|'empty'|'unavailable',
 source:'session_context',time_basis:'receive_utc',fetched_at_ns,
 supported_intervals,bucket_alignment,partial:true,highwater,reasons,
 label:'venue_reported_positioning_not_executable',
 series:[{stream_id,instrument_id,venue,api_family,native_symbol,
   base_asset_id,quote_asset_id,relation:'selected'|'related_underlying',
   open_interest_unit:string|null,open_interest_unit_provenance,
   funding_rate_unit:'fraction_per_funding_interval',
   coverage_start_ns,coverage_end_ns,
   retention:{base_interval:'1m',max_minutes:10080,retained_minutes},
   bars:[{start_ns,end_ns,first_ns,last_ns,samples,closed,
     open_interest:{open,high,low,close,change}|null,
     funding_rate:string|null,funding_interval_ns:string|null,
     mark:string|null,oracle:string|null}]}]}
```

`series` holds every perpetual context stream of the session whose canonical
base asset equals the selected instrument's, selected first. A perpetual on
another venue (or the perpetual behind a selected spot product) is
`related_underlying`; it is never relabeled as the selection. Other assets are
excluded. No such stream yields `series:[]`, status `empty` and
`context_channel_not_subscribed`.

Bars use exactly the `session_trades` candle buckets, clock projection and
`fetched_at_ns` frontier, so a bar and a candle with equal `start_ns` describe
the same interval. Observations are stored as UTC-minute bars (at most 10,080
per stream) and aggregated to the requested interval: open-interest
`open/high/low/close` over the observations, `change = close - open` inside the
bucket, and the **last** observed `funding_rate`, `funding_interval_ns`, `mark`
and `oracle`. A field absent from later observations keeps the bucket's earlier
value; nothing is carried into an unobserved bucket and no bar is synthesized.
`closed` is a time boundary, not completeness.

Continuity controls add `context_discontinuities` and keep earlier bars. A
changed open-interest unit or an incomparable source clock clears that history
(`open_interest_unit_changed`, `source_clock_changed`). Replay seek/reset rebuilds
only the delivered prefix; rewinding to delivery 0 is `unavailable`. Obsolete
generations fail with 409 like other consumer routes.

#### Paper and journal semantics

Balance objects are `{venue,asset_id,available,provenance?,asof?}`; venue/asset IDs
and provenance are at most 256 characters. Default provenance is
`user supplied prefunded balance`; available amounts are exact nonnegative
strings. Fee objects add required `instrument_id`. Duplicate venue/asset balances
or instrument fee schedules are invalid. `feed_latency_ns`,
`decision_latency_ns`, `order_latency_ns` default to `'0'`, each nonnegative,
at most 20 digits and at most one day. Feed latency delays usable books;
decision plus order latency determines arrival. Funds are competed for at
arrival, not reserved at submission.

`PaperConfig` retains balances, fees, feed/decision/order latency, core eligibility
`policy`, `risk_models` and `funding_models`; HTTP does not accept a policy override.
Risk inputs are `{instrument_id,leverage,maintenance_margin_rate,
liquidation_fee_rate,provenance,asof_wall_ns}`. Leverage is 1–1000; maintenance
is nonnegative and below `1/leverage`; liquidation fee rate is nonnegative and
below one. Funding inputs are `{instrument_id,mode,provenance,asof_wall_ns,
rate?,interval_ns?,first_wall_ns?,events?}`:

- `none` explicitly models no funding; no periodic fields or events are allowed.
- `periodic` requires signed `rate`, positive `interval_ns` and `first_wall_ns`,
  with no events.
- `events` uses at most 10,000 `{wall_ns,rate}` entries in strictly increasing
  order, with no periodic fields.

Rates have magnitude below one. Boundaries/events cannot predate the model's
as-of. Provenance is required, not `"unknown"` (HTTP maximum 4096 characters);
as-of/boundary/interval timestamps are digit strings of at most 20 digits.
All economics remain exact strings. Duplicate instrument models are invalid.
Missing funding is unavailable, not an implicit zero; risk and funding are
explicit assumptions, not fetched venue maintenance tiers or guaranteed rates.

Orders use positive exact **native-unit** `quantity`; limit orders require
positive `limit_price`, market orders forbid it. Supported spot/base-unit IOC
behavior is unchanged. Supported perpetuals use isolated, one-way signed native
exposure: buy opens long/reduces short; sell opens short/reduces long.
`reduce_only` cannot increase or flip exposure. Opposite orders close first,
then open only an eligible, collateral-funded remainder. Native lot/order bounds,
funds, fresh eligible books, dated known fees and available unconsumed depth gate
fills. Spot fees use native base or quote; perpetual fees use native settlement.
Future-dated fees or unavailable arrival wall clocks exclude fills. Market and
marketable-limit orders are IOC; partial/unfilled remainders cancel. Cancellation
targets pending orders; no passive queue or market-impact model is implied.
`order_id`, `run_id` and journal IDs are 1–128 characters.

Active paper queries, configuration, orders, cancellation and run lists include
`capability:{instrument_id,metadata_version,market_type,quantity_unit,
settlement_asset_id,supported,reasons,native_order_constraints}` for the exact
session-pinned primary, not latest discovery metadata. With no pinned primary,
identity/constraints are null, `supported:false`, reason `no_pinned_primary`.
`native_order_constraints` is the derived `native_order_constraints(instrument)`
result, not a rewritten captured descriptor. Fence by ID **and** metadata version.
Intrinsic support is not current fill eligibility, sufficient collateral or
verified venue access. Streaming-only metadata cannot authorize financial use.

Paper snapshots expose `run,delivery_index,at,balances,orders,fills,positions,
perpetual_positions,funding_payments,liquidations,reasons,assumptions,presentation`.
Run metadata presentation uses `instrument_metadata:[{instrument_id,
metadata_version}]`; durable runs retain full captured descriptors. Run lists omit
configuration. `balances[].available` is free collateral/inventory, not isolated
margin. Spot `positions` retain average-cost accounting; initial inventory basis
and affected P&L can be null, and marks are gross best bid.

Perpetual records preserve these defining fields:

```text
PaperPerpetualPosition:
 venue,instrument_id,settlement_asset_id,instrument,quantity,entry_price,
 initial_margin,isolated_collateral,realized_pnl,fees_paid,funding_paid,
 liquidation_fees_paid,debt,unrealized_pnl,mark_price,maintenance_margin,
 equity,shortfall,liquidating,reasons,mark_source
PaperFundingPayment:
 instrument_id,settlement_asset_id,at,rate,quantity,mark_price,amount,
 provenance,reasons
PaperLiquidation:
 instrument_id,settlement_asset_id,at,requested_quantity,filled_quantity,
 remaining_quantity,fee_amount,debt,reasons,fill_id
```

Money is in `settlement_asset_id`; quantity is signed native exposure. Null
valuation/payment fields mean unresolved, never zero. Positive funding `amount`
debits isolated collateral. Liquidation `fee_amount` is the protective penalty;
the linked `PaperFill` retains ordinary trading fees. `mark_source` is
`eligible_executable_side_book_proxy_not_exchange_mark`: long bid/short ask,
not an exchange mark or guaranteed exit. Supported settlement, P&L, liquidation
and debt rules are detailed in [CONTRACTS](CONTRACTS.md#paper-funds-fees-time-and-consumed-liquidity).

Orders, fills, funding payments and liquidations are sliced **before**
serialization to the newest requested rows. `presentation` supplies
`orders_limit/orders_total/orders_omitted`, `fills_limit/fills_total/fills_omitted`,
`funding_payments_limit/funding_payments_total/funding_payments_omitted`,
`liquidations_limit/liquidations_total/liquidations_omitted`, and
`fill_levels_limit:20` (JSON number counters). Each fill exposes at most 20
`consumed_levels` plus `consumed_levels_omitted`. These are presentation windows,
not a claim that omitted accounting vanished; archive storage retains full
bounded accounting. Exact fees, book key/revision/as-of and source clocks remain.

Funding catch-up is bounded before monetary mutation. `funding_catchup_limit`
freezes paper at its last valid accounting prefix; snapshot `reasons` contains
`paper_frozen` and the cause, and `delivery_index` remains that accounting
frontier even while charts continue. Frozen queries do not advance accounting;
time/order observation is rejected rather than skipping payments. Explicit
configuration creates a fresh child run using **current** streams, pinned
metadata, source time/delivery and books, not stale frozen books or an abandoned
cohort. It starts independent accounting from the supplied funds, not archived
balances, exposure or projections, and does not repair or mutate the old run.
Runtime Paper commands still require a delivered source clock; configuration
does not supply one.

Archives are separately queried durable historical accounting transitions,
including live audit history; 404 means no archived transition. Archive queries
are bounded presentations, not current replay state or a source of future fills.
Opening a client does not auto-adopt an old run. Resume is replay/demo-only,
requires the same native source identity and exact accepted creation data
(active streams and accepted books, including an empty book set), and rebuilds
an independent candidate from that baseline and commands at the current cursor.
Older runs without this data remain queryable where archived transitions exist,
but cannot resume; archived projections cannot substitute for the baseline.
Missing or invalid creation data returns HTTP 422 with
`paper_run_baseline_unavailable` or `paper_run_baseline_invalid`, respectively,
without disturbing current ownership or accounting.
A valid historical prefix **may resume**
even when future commands exist: `future_commands_fork_required` keeps further
order/cancel mutations fenced until the timeline catches up or configuration
creates a child run. Genuine frozen/inactive/incomplete candidates are rejected
atomically with `paper_resume_incomplete_accounting_prefix`; current projection
and durable historical accounting are not replaced by failed staging. Successful
publication pauses playback, replaces paper ownership, increments generation and
clears old presentation/ACK state. Live histories cannot resume across ownership.

Before a writer migrates `paper.sqlite3` to version 3, preserve the complete
`--state-dir`. Older software must use a distinct state directory, not the
migrated one. This Paper accounting migration does not change market recording
formats; a recording alone does not supply missing Paper creation data.

Journal rationale is 1–8192 characters, context up to 16384; optional `entry`
and `stop` are positive exact strings (up to 128 characters).
New entries capture native source/session, delivery/clock and instrument/venue.
A linked run must be active at this prefix; linked orders must also be visible
and match the selected instrument. Edits preserve original provenance and cannot
reassign run/order links. Query scope is `current_source` by default or
`all_manually_authored_sources` when requested. Manual notes are not causal
replay observations and can remain visible after rewind.

#### Persisted research reports and lifecycle

Research HTTP is read-only: run experiments with the CLI and inspect them here.
Without `attempt_id`, detail/config/source/report are null. Unknown attempts
return 404; running/failed attempts may have no report. A report retains all
trial outcomes in storage; `report.presentation` carries `trial_offset`,
`trial_limit`, `trial_total` for the returned page. Reports retain source/config/
observation/label/report hashes, exclusions and limitations. They are historical
artifacts, not current-prefix trading decisions. Catalog-worker report reads
hold the lifecycle action fence but do not block source delivery under the replay
owner lock. See [CONTRACTS](CONTRACTS.md) and [DEMO](DEMO.md).

Consumer calls serialize lifecycle actions and owner work; request cancellation
joins already dispatched work before releasing ownership. An aborted/failed
mutation may have committed and must not be blindly retried. Frontend
visualization queries and chart ACKs have independent ownership per caller:
superseding one caller's request does not cancel a sibling merely because both
use the same endpoint. Callers abort
inactive, hidden, disconnected or superseded work, fence session/generation/
selection and discard obsolete responses. Hidden panes, including siblings
hidden by a maximized pane, suspend queries; hidden browser documents also
suspend polling. These presentation controls do not pause shared collection.
Polling queries and socket reconnects are distinct from mutations: **workflow
mutations are never automatically retried**. Refresh and inspect persisted
native state before deciding to repeat an interrupted action.

### Source and Frame

`Source` contains `id`, `mode`, `label`, `status`, `synthetic`, `recording`, `duration_ns` (string or null), `streams` (presentation count), and `reasons`.
The display profile adds `display_only`, live `display_primary` and the demo's
`on_demand` marker; see [display-only profile](#display-only-profile).

For managed captures, `recording: true` means **recorded source**, not a currently active recorder. Synthetic classification uses the demo producer's explicit fixture-version/hash configuration, never a substring in human-readable provenance (a public capture can say “no synthetic overlays”). Replay without demo markers is labeled recorded replay, not fabricated live data; its full manifest provenance remains authoritative.

Every Frame has:

- `version:'1'`, `type:'frame'`, `frame_id`, `session_id`, `generation`: frame ID and generation are decimal strings. Frame ID strictly increases per session; generation changes on selection, seek/reset and explicit paper resume. Clients discard reordered old generations/frames.
- `status`: `loading`, `paused`, `playing`, `seeking`, `ended`, `live`, `unavailable`, or `error`.
- `selection:{instrument_id,metadata_status,metadata_version,comparison_ids,context_ids}`, `source`, exact selected `book` or null, `analytics` (`AnalyticsSnapshot`) or null. The two ID arrays declare explicit independent scopes; neither changes primary identity. Metadata fields describe the session-pinned book descriptor, not the latest discovery catalog; both are null when no descriptor is selected.
- `replay`: null for live; otherwise `{cursor:{delivery_index,ordinal,event_index},speed,status,total_deliveries}` with exact string counters.
- `health:{ready,reasons}` using centralized book eligibility, not transport activity.
- `telemetry` described below; `error` string or null.
- Live display only: separate `monitor` and `budget` objects described above; neither replaces native `market_readiness`, `book` or `health`.
- `market_readiness`: rows `{instrument_id,role:'primary'|'comparison',book,trades}`. Each channel is `{state,eligible,age_ns,last_observed_mono_ns,clock_id,reasons}`; states are `current`, `waiting`, `stale`, `rebuilding`, `degraded`, `unavailable`, `unsupported`, `blocked`, `incomplete`. Ages/monotonic times are decimal strings or null, clock ID string or null, reasons string arrays. Book and trades qualify independently: socket activity and metadata are not observations. Current backend populates these fields; TypeScript permits their absence only for legacy fixtures.

Streaming-only data can support display/flow and durable recording/replay, but
financial comparison, exact costs, proposed risk and paper/order validation reject
`instrument_metadata_unverified`. Metadata refresh never relabels old evidence.
Book and trade leases may pin different versions; book presentation resolves its
own key/version, while trades retain their own StreamSpec metadata. Shared streams
adopt newer metadata only after their existing session/recording leases release.
Close other owners and reconnect/reselect before expecting the verified version.

Read-worker contention may retain one last completed book/analytics/replay presentation from the same session generation and instrument. It is explicitly diagnostic (`health.ready=false`, reasons `owner_busy` and `last_completed_presentation`), not newly validated market evidence. This keeps a slow historical query from erasing the tape/cursor or relabeling replay as live. Loading, seek, unavailable/error and generation changes never reuse that cache. Action ownership and fresh execution/analytics eligibility remain authoritative; the cache is not an execution input.

Frame `book` includes exact key, segment/epoch/revision, as-of and native Quality/Coverage, but carries only the first **100 levels per side**. Its `presentation:{depth_limit,bids_omitted,asks_omitted}` discloses transport truncation; native coverage counts still describe reconstruction, not displayed rows. Grouped ladder, costs, recording and analytics continue to use the full native book. Frame analytics retains every metric and its bounded supporting references, and carries the first **200 profile rows / 100 display-evidence records**, matching the observation surface's bounds. `analytics.presentation:{profile_limit,profile_omitted,evidence_limit,evidence_omitted}` makes omitted detail explicit; the full eligible native window still drives metric values. Tape remains core-bounded and subscription history labeled. Neither presentation prefix changes financial inputs or creates a second browser financial model.

Seek/reset first stop and join pacing, mark seeking, increment generation, and run complete observer reconstruction on the client's dedicated worker. While seeking, book/analytics/actions are unavailable rather than exposing partially rebuilt windows. Backward seek clears future observer/dedup state using `ReplaySession.seek`; no future history is returned. Speed changes preserve playing state; pause/step stop playback. Every API mutation is serialized by a client action fence and every reader/observer operation by its owner fence. Cancellation joins outstanding worker work before releasing ownership.

Rewind/reset clears the book-derived price anchor and reconstructs it from the available prefix. User-selected aggregation/time quantum remains a display setting; a later book's midpoint cannot leak into an empty or earlier replay viewport.

### Costs and explicit assumptions

Required input: `session_id`, `generation`, `side:'buy'|'sell'`, and **exactly one** string `base_quantity` or `quote_budget`. Optional `fee_bps`, `fee_provenance`, and ISO `fee_date` must be supplied together for a known assumed fee. No fee means unknown, not zero. A supplied rate applies explicitly to both legs, not a fabricated exchange schedule. `latency_bps` and `rebalance_quote` are exact nonnegative strings, defaulting to an explicitly user-scenario zero.

Additional optional inputs expose the same cost engine without implicit stablecoin conversion:

- `numeraire`: exact asset ID.
- `fx_rates` (maximum 16): `{base_asset_id,quote_asset_id,bid,ask,asof:{clock_id,mono_ns,wall_ns?},source,conversion_fee_rate?,assumed?}`. Values are exact strings, absent fee means unknown (explicit `"0"` is a zero-cost assumption), default assumed true. Freshness/clock/skew, orientation and costs are validated by core `FXRate`/comparison; old or wrong-clock assumptions are not refreshed automatically.
- `inventory` (maximum 64): `{venue,asset_id,available,provenance?,asof?}`. Exact string balance; optional same clock DTO. These are supplied prefunded assumptions, not fetched account balances or permission to transfer.

Response: `{version:'1',generation,estimate:ExecutionEstimate|null,matrix:PairEstimate[],reasons}`. The matrix is directed, including unavailable diagonal pairs, and compares the selected base's known books. It retains incompatible quote/market exclusions and never turns spot/perpetual or USD/USDT/USDC into one executable cohort without the engine's explicit valid rules/conversion. Budget comparisons use the actual selected-side filled base quantity, not rounded VWAP reconstruction. Requested/filled/unfilled quantities, accumulated cash, fees, consumed depth, eligibility, FX, inventory and stress are the core immutable result fields described in [COSTS](COSTS.md). No future execution/market-impact claim is made.

## Ownership, backpressure and instrumentation

A runtime has one shared live registry, one bounded catalog worker, one bounded
visual-query worker, and at most one ingestion/observer worker per active client.
Each client owns its selection/generation, independent ReplaySession/cursor,
analytics, visualization, context, alerts and paper observers plus history.
Paper/journal SQLite connections are owner-thread-local; research queries use
the catalog worker. Historical chart queries pin at most one immutable evidence
prefix per session and run outside the ingestion lock; cancellation joins before
releasing lifecycle ownership. See [Visualization](VISUALIZATION.md#ownership-bounds-and-incremental-delivery)
for snapshot accounting and source-clock fences. Memory source data is shared
immutably. Browser close never releases a recorder's independent lease.

Instrument catalog conversion and JSON encoding also run on the catalog worker,
not on the ingestion event loop. One encoded response is retained per runtime
and reused only for identical metadata and copied source-readiness/reason
snapshots. Changed versions, source scope or health produce a fresh response;
unknown source IDs still fail explicitly. Returning the encoded response avoids
a second recursive framework conversion of thousands of instruments.

Exact DTO conversion reuses shared immutable provenance within one conversion
only, with a bounded cache of dataclass field names. HTTP fields, exact scalar
encodings and reference bounds are unchanged; no mutable DTO cache is shared
between conversions. Native depth-band summation stops after crossing the
requested boundary on the already sorted side, without reducing book depth.

Creation reserves capacity privately and exposes a session ID only after initialization succeeds. Shutdown cancels and joins private initializers before disposing executors. Reaping checks active requests, action/owner fences and worker activity, then rechecks idleness under the lifecycle fence; completed requests refresh their idle deadline.

Live attachment installs a bounded temporary processed sink **before** acquiring leases. Registration and a baseline snapshot of already-completed registry state occur together without an await. Baseline books are reconciled against actual lease owner IDs; buffered real deliveries are then replayed in order before presentation becomes live. `AnalyticsEngine.initialize_books` seeds only exact existing book evidence for static metrics, not fictitious historical events, tape, OFI samples or complete window anchors. Thus a quiet existing healthy owner appears immediately, while its missing trade/window history remains honestly unavailable. Failed initialization removes temporary sinks and releases only the failed client's leases.

The live consumer receives `subscribe_processed(events, books)` at the **completed atomic source-message boundary**. It never samples `registry.books()` in a pre-publication callback or deferred callback. Offers retain only affected-key books (including explicitly scoped gap targets); a reset with an absent current book removes the previous epoch from the client map. The full current client-scoped map is then reconstructed in queue order for AnalyticsEngine. Events are loss-intolerant analytical input: each client's admission is capped at 256 batches and a 128 MiB accounting budget covering queued and in-flight event representation plus conservatively charged immutable book levels (not a measured process-RSS claim). Overflow marks that client unavailable, suppresses all analytical/cost action, and requires explicit reselection to establish a fresh history anchor. This is a client analytical loss, not a fabricated market event or a claim that the independent recorder lost data. Other clients/recording continue. Snapshot presentation may coalesce only after validated processing.

WebSocket output holds only one in-flight Frame and no unbounded output FIFO. A send stalled for five seconds evicts the client. Each session retains at most 64 pending ACK IDs. Unattached HTTP sessions expire after 60 idle seconds. Repeated disconnect/switch/close joins playback and client work; no lifetime session-ID quota accumulates. The server limits concurrent connections/requests to 128 and WebSocket messages to 4096 bytes with a bounded protocol queue.

An aborted WebSocket acceptance also releases the session, processed subscription and live leases; ownership cleanup begins at the handshake, not only after publisher tasks start. The regression reproduces a peer disconnect during actual ASGI acceptance with native live-source workers and verifies no session or collector owner remains.

WebSocket ownership cleanup is shielded from ASGI/AnyIO level-triggered cancellation while publisher tasks, in-flight owner work and live leases are joined. The connection cancellation itself is still propagated after cleanup; it is not swallowed or converted into success. A deterministic regression cancels a real ASGI stream during an owned history operation and verifies both complete client cleanup and survival of an independent headless live lease.

Telemetry separates:

- `queue_depth`, `queue_highwater`, `overflows`: per-client analytical admission measurements, including detached in-flight deliveries until the worker completes or cancellation joins it.
- `queue_wait_ms`, `observer_duration_ms`: oldest-delivery queue wait and wall duration of the current ordered owner batch (at most32 original atomic deliveries). These are current-runtime scheduling/processing measurements, not exchange age or per-event latency.
- `coalesced`: skipped validated selected-book revisions between emitted Frames, segmented by generation/epoch; `ack_expired` is separately bounded ACK eviction, not data loss.
- `ingestion`: live registry `SubscriptionStatus` snapshots including parent's actual processing observation, source queue high-water and capture state. Historical replay processing timestamps are preserved native evidence, never subtracted from the present monotonic clock.
- `published_mono_ns`: server presentation publication timestamp, not a replacement source timestamp.

After committed presentation has had two visible animation-frame opportunities,
the browser sends `{type:'ack',frame_id,browser_receive_to_paint_ms}`. This observes
a paint opportunity, not GPU completion. The server reports
`publish_to_ack_upper_bound_ms`: server-publication-to-returned-ACK round trip,
a **conservative upper bound**, not exact one-way publish-to-paint latency.
Browser receive-to-paint is a separate browser-clock duration. No cross-origin
monotonic clock subtraction is performed. ACKs for unknown/expired IDs do not
invent timing. Counts/durations are instrumentation, not a benchmark
certification or exchange-to-screen latency.

`ChartFreshness` separately describes the actually painted visualization view,
not the newest HTTP response or a WebSocket Frame ACK. Its same-clock source
lag and evidence/response browser residency are distinct from response
receipt and render/paint-ACK timing. A cleared canvas has no presented identity;
retained frozen pixels can accumulate source lag as observed same-clock
highwater advances. Recording timestamps are never subtracted from today's
wall clock or a different monotonic clock. See
[chart-specific paint acknowledgement](VISUALIZATION.md#chart-specific-paint-acknowledgement)
for the measurement boundaries.

## Verification entrypoints

This slice adds `tests/test_workstation_api.py` and `tests/test_workstation_api_runtime.py` covering full-source provenance/precision/readiness, independent clients, cursor-bounded history/reset, actual costs/fees/prefunding, all-or-none fee input groups, controls and invalid/stale selection, host/origin/payload/capacity bounds, WebSocket ACK/disconnect, raw/normalized memory parity, generic ReplaySource consumers, durable-reader thread ownership and capture identity changes, analytical overload invalidation, immediate source deliveries/quiet joins, private capacity reservations, initializer shutdown and active-owner reaping. Run with the project's locked Python and full existing replay/CLI suite; frontend principal browser workflows and real live singleton-safe smoke are integration-owner gates. No benchmark or test pass is claimed merely by this document.

## Unified native candles and explicit venue history

`POST /api/v1/candles` takes strict `CandleRequest` fields:
`{session_id,generation,interval,limit?,source?,instrument_ids?,before_ns?}`.
The protocol default remains `source:"session_trades"` in every mode; the other
value is `venue_ohlcv`. The terminal's **Auto** preference explicitly selects
Ticker history (`venue_ohlcv`) in LIVE and Observed flow (`session_trades`) in
demo/replay. This presentation default does not change the protocol default.
`interval` is case-sensitive, 1–8 characters, matching
`^[1-9][0-9]*[mhdwM]$`; `limit` is an integer 1–500, default 300.
`instrument_ids` defaults to `[]`, at most 16 unique nonempty strings of at most
256 characters. Empty/omitted means primary only. An explicit cohort must include
the exact selected primary and belong to the active pinned same-base,
same-market session cohort. Foreign, duplicate or incompatible IDs are rejected,
not silently discarded. Canonical response order is primary first, then sorted
peer IDs. `venue_ohlcv` requires exactly the primary, never aggregate substitution.
The terminal normalizes a Ticker history request to the exact primary before
identity checks and request gating, independently of the selected observed-flow
cohort. Observed flow still requests the actual selected cohort.

`before_ns` is omitted/null for the newest page, or a positive decimal-string
nanosecond timestamp matching `^[1-9][0-9]*$`, at most `9223372036854775807`.
It is valid only with `venue_ohlcv` and is an **exclusive candle-start boundary**:
every returned `start_ns` must be less than it. It is not an end-of-candle or
receive-time boundary. Numeric values, zero, signed values and use with
`session_trades` are rejected.
Unknown fields/URLs, numeric economics and malformed intervals are rejected;
syntactically valid unsupported intervals return `status:"unavailable"` and
actual `supported_intervals`, not a replacement timeframe.

Native session trades support all fifteen intervals:
`1m,3m,5m,15m,30m,1h,2h,4h,6h,8h,12h,1d,3d,1w,1M`.
Fixed intervals floor UTC nanoseconds against Unix epoch; `1w` therefore has a
Thursday 1970-01-01 origin, not Monday alignment. `1M` spans the UTC first day
of a calendar month to the next first, never a fixed 30-day approximation.

All responses contain:

```text
version,session_id,generation,source_identity,instrument_id,instrument_ids,
scope,venue_label,quote_asset_ids,interval,status,source,venue,time_basis,
fetched_at_ns,supported_intervals,candles,reasons,volume_unit,partial,
coverage_start_ns,coverage_end_ns
```

`scope` is `primary` or `aggregate`; native aggregate `venue` is `"aggregate"`
and `venue_label` lists contributing cohort venues, not just the primary.
`quote_asset_ids` preserves native quote identities. Cross-quote aggregate
prices are indicative with `indicative_quote_family_no_conversion`; no FX or
financially executable merged book is implied. `status` is `ready`, `empty`
or `unavailable`. `source_identity` is the native session source fence.
Venue responses also carry `series_key` and `history`. The opaque `series_key`
identifies exact native instrument metadata/family, interval, native alignment
and exchange-time basis, independently of session lifetime. It does not replace
the `source_identity`, session and generation publication fences.

```text
history: {
  requested_before_ns: string | null,
  next_before_ns: string | null,
  state: "more" | "exhausted" | "limited" | "unavailable" | "unsupported",
  pagination: "time" | "recent_only",
  max_bars: number,
  update_mode: "poll",
  poll_interval_ms: 5000
}
```

`max_bars` is the provider/page response cap, not total retained browser history.
A non-null `next_before_ns` strictly decreases from a supplied request boundary.
`more` permits another older request; `limited` discloses a provider retention
or paging limit rather than claiming all historical trading is exhausted.
`recent_only` does not support arbitrary older backfill. `unavailable` and
`unsupported` retain the failure/capability distinction. Neither an empty nor
a short page alone certifies `exhausted`. `status` still describes the current
response's bars; `history.state` describes acquisition capability/progress.
Session-trade responses need not have `history`.

Each candle contains `start_ns`, exclusive `end_ns`, exact-string
`open,high,low,close,volume`, and boolean `closed`. `volume_unit` is `"base"`,
never quote turnover. `closed` means only that source time reached `end_ns`.
It does not certify completeness or prohibit later retained prints revising a
bucket. No empty buckets are synthesized.

### Retained session-trade candles

`session_trades` uses `time_basis:"receive_utc"` and the same admitted-trade
history and exact `display_time_ns` projection as `/market-data`, not selected-only
visualization history or a browser venue socket. Open/close follow native
delivery order; unrelated clocks, future, unadmitted, subscription-history and
unknown-base-size prints cannot fabricate bars/volume. Wall-clock corrections
do not rewrite the origin; the source-monotonic frontier determines closure.
`fetched_at_ns` is that projected frontier (string `"0"` when unavailable), not
request wall time. Source/generation/selection/cohort/interval changes fence old
responses; seeks rebuild only the admitted prefix.

Each returned native candle may additionally carry:

```text
flow: {buy_base:string,sell_base:string,unknown_base:string,delta_base:string|null}
```

These are exact base quantities from the **same admitted prints and filters**
as that candle's volume; buy + sell + unknown equals volume. Side attribution
uses canonical `Trade.taker_side`, whose `side_provenance` records adapter
semantics, including documented maker-side inversion. No tick rule, price
movement or guessed interpretation upgrades an unknown side. `delta_base` is
exactly buy minus sell **only when unknown mass is zero**; otherwise it is null,
even when the known-side subtotal happens to balance. A known zero delta is
distinct from null. None of these values claims a complete-market tape.

An absent `flow` field means no attributed evidence, not zero, and remains
valid for older responses. Native decimal bounds and existing OHLCV values
are unchanged: if admitted base quantities cannot be summed and attributed
exactly within those bounds (for example, inverse-contract quotients), that
bucket omits `flow` and reports
`flow_exact_precision_unavailable:<start_ns>` in response `reasons`.
This is a bucket-specific precision limitation, not a missing candle or an
unknown-side zero. `venue_ohlcv` candles never carry `flow`; exchange-time
history cannot substitute for admitted receive-time attribution.

Additional native fields are `highwater` (delivery string),
`bucket_alignment:"utc_epoch_floor"|"utc_calendar_month"`,
`missing_instrument_ids`, and
`retention:{max_trades:10000,max_bytes:8388608,retained_trades,retained_bytes,truncated}`.
Retention counters describe the session-wide admitted history, not only returned
bars/cohort. Live raw-history rollover also prunes this history. Native results
always disclose `partial:true`, `session_history_partial` and
`retained_session_trades_only`; truncation, discontinuity, missing receive UTC
and cohort members without contributing admitted trades have explicit reasons.
Partial coverage is not silently upgraded because a bar closed. Coverage bounds
are nullable first/last contributing retained trade timestamps of the returned
bars, not bucket edges. Native chart operation needs no REST backfill.

### Explicit venue OHLCV

`venue_ohlcv` is a separate data product, never a replay-prefix reconstruction.
LIVE Auto selects it explicitly; demo/replay Auto does not fetch venue history.
An explicit venue request from a demo or replay session is refused **before
provider I/O**: current external history is not evidence available at a replay
cursor. It is never merged into observed session trades.

The pinned primary ticker remains queryable when the session's analytical
collector is `unavailable` or `error` (for example, after an analytical queue
overflow). Venue history does not read the analytical worker or replay reader,
repair collector state, or make observed data fresh. `session_trades`, paper,
and other analytical APIs retain their normal unavailable/error rejection.
Closed sessions, obsolete generations, loading/seeking transitions, missing
source/instrument pins, and source or exact instrument changes during HTTP
still reject the candle request. The session's activity ownership is retained
through the request, including older pages, without holding lifecycle locks
over external HTTP.

It uses `time_basis:"exchange_utc"` and native exchange bucket starts;
multiday/week alignment must not be assumed identical to session epoch
flooring. Its coverage defaults to first returned bucket start through the lesser
of the last bucket end and fetch time. It discloses `native_history_may_have_gaps`
and `closed_is_time_boundary_not_completeness`. Exchange UTC is not the observed
receive-UTC projection; equal-looking timestamps do not authorize linked
liquidity cursors or observed positioning overlays.

Exact provider families, intervals and paging limits are listed in
[provider details](VISUALIZATION.md#explicit-primary-only-venue-ohlcv).
Support is not inferred from venue name or catalog presence. Unsupported
history stays unavailable; it is never substituted from another venue,
instrument or API family. Implementation does not prove provider reachability.
Native access restrictions and transport Retry-After/circuit policy remain
authoritative.

Each distinct native fetch makes one transport attempt. Up to **four native
flights** run concurrently; identical requests coalesce with at most **64
waiters per flight**, rather than duplicate HTTP. Excess admission returns
`candle_capacity`; there is no unbounded queue. Cancellation detaches only that
waiter; the last waiter cancels and drains the native fetch. No detached
background fetch survives all callers.

The server's exact instrument/metadata/interval/limit/boundary LRU cache is
bounded by **32 pages, 8 MiB accounted bytes and 10,000 bars globally**, with
a **five-second TTL** and immutable encoded wire entries. Page output is at
most 500 bars, further reduced to Coinbase 350, OKX 300 and Bitget older pages
200 (newest Bitget pages allow 500). JSON parsing is bounded to **2 MiB**;
transport retains its **32 MiB** response cap. These are limits, not guaranteed
history depth. Failures keep explicit network/access/rate/invalid-data reasons.
No observer/lifecycle lock is held during HTTP; source and generation are
checked before publication. Book health is not a prerequisite for venue history.

The client polls the newest page every **5 seconds**, rather than claiming a
native candle stream. Older-page requests are coalesced separately. Exact
start-keyed merges sort/deduplicate overlap, replace provider corrections and
protect newer results against late older-page responses. Reconnect reconciliation
requests overlap before treating retained history as current; unknown gaps are
not filled. Same-series HTTP failures preserve visible bars with stale/error
state, while source/instrument/interval identity changes invalidate them.
The mounted query retains at most **10,000 bars**. At its bound, growth pauses
with an explicit limit state instead of evicting visible history. This client
bound is distinct from session-trade retention and the server response cache.
No historical viewport may silently jump to Latest when polling or prepending.
