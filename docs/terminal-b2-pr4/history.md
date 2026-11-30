# PR4 — native history and exact extraction

## Scope and qualification

This is a source-audited public contract at qualified baseline **`3cc9977`**, not a runtime observation or production acceptance. It covers the existing `GET /api/v1/history`, including live retention and replay, and defines a safe consumer policy without changing the endpoint. The LOCAL-ONLY B.2 design reference is pinned at `ce9e5a91f2`; its authored frame indices, timestamps and populations are not native delivery mappings.

Sources: [`api.py`](../../src/workstation/api.py) (`history`, `LocalBoundary`), [`runtime.py`](../../src/workstation/runtime.py) (`ClientSession._history`, `_apply_live`, `_initialize_live`, `check`, `_frame`, `dto`), [`events.py`](../../src/workstation/events.py) (`EventEnvelope`, payloads), [`recording.py`](../../src/workstation/recording.py) (`RecordedBatch`, `RecordingReader.iter_batches`), [`replay.py`](../../src/workstation/replay.py) (`ReplayCursor`, `ReplayClock`), and [PR3 populations](../terminal-b2-pr3/populations.md). Existing tests were read, not executed. No service, network, user-data gathering, replay, gate, test, formatter, lint or commit was run.

## Request and response actually implemented

`GET /api/v1/history` has query parameters, not a JSON request body:

| Parameter | Actual validation/default |
|---|---|
| `session_id` | Required string, maximum 64 characters; this route adds no hex-pattern or minimum-length constraint. Runtime lookup must find the owned session. |
| `generation` | Required decimal-digit string, maximum 20 characters; compared as an exact string with the current generation. |
| `start_delivery` | Integer, inclusive, `0..10^18`, default `0`; effective lower bound is `max(1, start_delivery)`. |
| `end_delivery` | Integer, inclusive, `0..10^18`, default `10^18`. |
| `limit` | Integer count of matching **events**, `1..1000`, default `100`; not a delivery count. |

For admitted cursor `C`, requested start `S` and requested end `E`, implementation computes:

- `L = max(1, S)`;
- `requested_end = min(E, C)`;
- `U = min(requested_end, L + 9999)`.

It scans only `[L, U]`, at most 10,000 delivery positions. If `U < L`, there is no iteration. Inverted ranges and entirely future ranges are not separately rejected. Future clamping itself does **not** set `truncated`; callers must not interpret an empty future query as an observed empty interval.

The successful JSON object contains exactly these history-level fields:

```text
generation: decimal string
cursor: decimal string
events: array of flattened EventEnvelope DTOs
truncated: boolean
```

`cursor` is the owner's whole admitted delivery frontier at query time, not the last returned delivery, last matching event, requested end, total source size or continuation token. Replay uses `replay.cursor.delivery_index`; live uses the session-local `delivery`. `generation` and `cursor` are strings even though delivery query parameters are integers. Construct query values with exact integer/decimal-string handling, not a JavaScript `Number` round-trip for the full accepted range.

The endpoint checks generation before and after acquiring `session.lock`; the worker reads under that lock. Each response is one owner-consistent query. A sequence of requests is **not** an atomic multi-request snapshot.

### Error and HTTP boundaries

Runtime failures become `{"detail": ...}`: unknown/closed session is 404; obsolete generation or loading/seeking is 409; unavailable/error or failed replay is 503. Parameter validation is 422; the explicit `ValueError` handler also returns 422. Preserve errors rather than convert them into empty history. Local origin enforcement rejects disallowed `Origin` or `Sec-Fetch-Site: cross-site` with 403; the app also uses trusted-host enforcement.

The history handler returns a normal JSON object. It does **not** set history-specific ETag, Cache-Control, Content-Range, Link, next-page or source-identity headers. The catalog's private/no-cache and ETag behavior is not a history contract. HTTP Date, transport receipt time and content length do not establish a source clock, market cutoff or completeness.

## Population, order and retention

### Replay and in-memory demo

Replay calls the reader's `iter_batches(start_delivery=L, stop_delivery=U)`, in delivery order, then preserves each batch's event order. The source reader is queried directly, bounded by the already admitted cursor: this is not the independently retained trade/candle history. Reading history does not step, seek, admit future deliveries or reconstruct a selected historical book. Demo follows the replay branch but is not thereby a durable recording.

### Live

Live delivery increments once for each applied selected live callback batch. Selection of admitted stream IDs precedes this counter; the native envelope retains its own ingest ordinal. Thus live session delivery is not a global ingestion ordinal, exchange sequence, timestamp or trade ID.

History retains at most **4096 batches** and **8 MiB of accounted event representations**. Accounting uses `len(repr(events))`, not HTTP bytes or total process memory. Old whole batches are evicted before append. A single batch above the byte bound is not retained, and the floor moves beyond it. Reselecting live clears the history and sets its floor to `delivery + 1`; a new book baseline is not backfilled as historical events.

The history floor is internal and is **not returned by `/history`**. When `L < history_floor`, the response is marked truncated even if it contains some later retained events. A lost-only interval may return `events: []` with `truncated: true`. There is no fixed minutes-of-history guarantee, and a captured source does not recover an evicted live owner's prefix through this endpoint.

### Filtering and continuity scope

Both branches include an event only when `event.key.instrument_id` exactly equals the session's current primary instrument. There is no instrument parameter, channel filter, stream filter, wall-time filter or trade-only mode. Matching book, trade, reference, context, control and gap envelopes can all be returned.

The filter does not expand `Gap.affected_streams`: a gap keyed to another instrument is not included merely because its affected list mentions a selected stream. Consequently `/history` alone is not an exhaustive cross-stream continuity or health certificate. Preserve returned controls/gaps and combine only with the same owner's native continuity/quality evidence; never declare continuity merely because the returned trades have no gap row.

## Event DTO, identity and provenance

Each array member is `dto(EventEnvelope)`, not `dto(RecordedBatch)`. The batch's `delivery_index` is discarded. There is **no per-event delivery field**, response batch grouping, event cursor or next cursor.

The envelope retains these fields:

| Group | Exact fields |
|---|---|
| Native identity | `session_id`, `segment_id`, `stream_id`, `key`, `instrument_metadata_version`, `connection_id`, `connection_epoch`, `schema_version` |
| Receive order | `ingest_ordinal`, `event_index` |
| Clocks | `clock_id`, `receive_wall_ns`, `receive_mono_ns`, nullable `exchange_event_wall_ns`, `exchange_time_kind`, `process_start_mono_ns`, `process_end_mono_ns`, `publish_mono_ns` |
| Evidence | `source_mode`, nullable `sequence`, `checksum`, `raw_ref`, plus `payload` |

`key` contains `venue`, `api_family`, `instrument_id`, `channel`, nullable `depth` and `aggregation` pairs. It must remain exact; equal base tickers do not identify the same product. `sequence` preserves its scope and nullable first/last/previous strings. `checksum` preserves algorithm, supplied/calculated values, scope and result. `raw_ref` preserves `file_id`, `frame_ordinal`, `payload_sha256`; it is provenance, not an authorized browser file path or raw-download capability. A local-control reference is not proof of an exchange frame.

`dto` converts all integer values, including indices, epochs and nanoseconds, to decimal strings; `Decimal` values become canonical decimal strings. Null remains null and booleans remain booleans. No dataclass type tag is added. In particular there is no generic payload discriminator named `type`: payload-specific `kind` exists for some payload classes, but not for `Trade`. Extraction must use the native supported payload schema, not invent a new wire tag or classify events by array position. A Trade carries `trade_id`, `dedup_key`, `price`, `quantity`, `quantity_unit`, `taker_side`, `side_provenance`, `is_subscription_history`. Preserve unknown side and subscription-history status; neither book changes nor reference/context rows are executions.

The envelope's `session_id` is the native source session, **not** the terminal session ID passed in the query. Neither trade ID nor ingest ordinal alone is a global identity. Preserve the complete native envelope identity and the terminal request fence; do not remove repeated rows by price, time or trade ID. Native `order_key` is `(ingest_ordinal, event_index)`, but history traversal is batch delivery order. Do not resort flattened results by exchange time, wall time or ordinal to manufacture another delivery order.

### Clocks and source epochs

- `receive_wall_ns` is the source receive-wall observation, not the browser receipt time. `receive_mono_ns` is comparable only with its named `clock_id`; no subtraction across unrelated clocks.
- Exchange time is independent and nullable. Preserve `exchange_time_kind`; do not substitute a receive timestamp while labeling it exchange time.
- Processing/publish monotonic fields are optional evidence from the same event, not an inferred end-to-end latency.
- Replay's virtual pacing/eligibility clock can advance without replacing original event clocks. Replay speed does not rescale stored nanoseconds. `/history` does not return the virtual clock.
- `connection_epoch`, `connection_id`, `stream_id`, source session/segment, metadata version and `source_mode` remain event-local. There is no history-level `source_epoch` token. A selected current book's epoch must not be stamped onto older trades or other streams.
- Keep explicit source-change/reset/disconnect/Gap evidence and epoch changes as boundaries. Never join a current analytical window across them solely because prices or clocks appear continuous. A timestamp gap alone does not establish the kind or quantity of missing activity.

## Truncation, including a split delivery

`truncated` is the OR of several conditions, without a reason code:

1. Requested admitted range exceeds the 10,000-delivery scan cap.
2. Live effective start precedes the retention floor.
3. Another matching event is encountered after `limit` events have been appended.
4. Adding the next encoded event would make the accumulated `len(repr(encoded_event))` exceed **4 MiB**; that event is not appended.

The final size check counts Python representations, not exact serialized HTTP bytes. Exactly `limit` rows can still be untruncated if there is no further matching event in the bounded scan. An oversized first matching row can produce an empty truncated response. A false flag means the effective scanned selected-instrument interval was not cut by these checks; it does not prove venue completeness, absence of source gaps, retained analytical eligibility or coverage through an unclamped requested future end.

**Same-delivery hazard:** a batch can contain multiple matching events. A count or size cut can stop inside that one delivery. The response has neither its delivery number nor a resumable event offset. Advancing to an assumed next delivery loses the suffix; repeating the same query returns the prefix again. Advancing by the last `ingest_ordinal`, `event_index`, response `cursor`, number of rows, timestamp or exchange sequence is unsupported. Raising `limit` is bounded at 1000 and cannot bypass the representation-size bound.

## Safe window and exact extraction policy

This is a consumer policy over the existing route, not a newly claimed backend feature.

1. **Pin the owner.** Retain terminal session, exact generation, actual selected instrument and source descriptor from the owned session frame; retain any native `source_identity` only from a response that actually supplies it. History itself supplies none. Recheck the active owner/selection before using a completed extraction and discard obsolete responses. Frame `frame_id` is transport/presentation identity, not delivery.
2. **Choose an explicit admitted delivery window `[L,U]`.** Require `1 <= L <= U <= C` at the captured frontier and `U-L+1 <= 10000`. Keep `U` fixed for the operation; do not use the open-ended defaults or silently follow an advancing cursor. Zero admission has no nonempty safe window. A multi-request replay extraction intended for one comparison must use the existing paused owner and verify an unchanged cursor; no automatic seek, step or second session. Live has no pause or transactional snapshot guarantee: disclose that extraction is retained, bounded evidence, not an atomic market snapshot.
3. **Bulk event-only use.** A bounded query with `limit=1000` and `truncated=false` supplies exact flattened events for its effective selected-instrument range. It does **not** attach exact delivery to each event. Use it only if individual delivery attribution is unnecessary. A truncated response is explicitly incomplete, never a completed page.
4. **Exact delivery attribution uses singleton queries.** For each already declared delivery `d` in the finite window, request `start_delivery=d&end_delivery=d&limit=1000`, with the same owner and generation. On a successful untruncated response with returned `cursor >= d`, every returned event can be attributed to delivery `d` by the query interval. Store that attribution separately with request bounds and the returned header; do not pretend the server emitted a new event field. Preserve response array order and original native `event_index`.
5. **Accept only complete singleton results.** A false flag and an empty event array establish only that this retained/admitted delivery has no matching selected-instrument envelope. A true flag means the delivery's extraction is not complete (retention, event count or size); do not skip, deduplicate a repeated prefix, estimate the missing count or fabricate an event-offset continuation. Further delivery splitting cannot resolve a singleton cut. Mark the requested window incomplete and withhold claims requiring complete extraction.
6. **Bound the operation, not a crawler.** Singleton enumeration is exact extraction of a predeclared finite delivery window, not arbitrary pagination or permission to crawl an entire recording. Do not extend the window to compensate for missing rows. Cancel/discard on generation/source/selection change, owner failure or a failed singleton. In live mode earlier successful results may remain a separately labeled retained sample, but cannot certify completion of a failed requested window.
7. **Keep numerical and market meaning.** Retain full decimal strings, native units, unknown side, exact metadata and nullable clocks in evidence. No float coercion, inferred FX, filling missing intervals, synthetic zero volume, interpolated snapshots or future suffix. Source-normalized events are not automatically the admitted/deduplicated trades underlying a native candle or profile; reconcile against that product's actual native retention, boundary and admission contract.

This policy requires no guessed mapping between native ordinals and delivery, and it exposes the hard unsupported case: **a retained singleton delivery truncated at the maximum limit/size cannot be completely extracted through `/history` today**. Exact arbitrary event pagination or a batched per-event-delivery API would require a separately authorized backend contract change. PR4 does not add one. `/market-data` has its own delivery/event cursor input, but that separate presentation endpoint must not be assumed to replace the full envelope population or provenance of `/history`.

### Header and provenance display

Label the bounded evidence with the actual source/selection fence, generation, requested inclusive window, admitted frontier observed, live/replay/demo distinction and truncation/completeness status. The four-field history response omits `version`, terminal `session_id`, `source`, `source_identity`, selection, total source size, range echo, retention floor and clock summary. These must be held in explicit request/owner context or shown as unavailable, not reverse-engineered from the first event. Native source identity and terminal managed-source identifier are distinct; do not publish transient runtime IDs or private paths in public evidence.

## PR3 prepared population: useful witness, not a general mapping

[PR3](../terminal-b2-pr3/populations.md) explicitly states that **only that generated source** emits one nonempty batch per input, making delivery equal ingest ordinal there. Its trade batches contain three events, indices `0,1,2`, sharing one receive pair but carrying independent exchange timestamps. A `limit=1` query for such a three-trade singleton is an example of the same-delivery truncation hazard, not a usable first page.

For the prepared comparison, the declared prefix is D1672 of 1744, Coinbase `coinbase:advanced-trade:spot:BTC-USD`, paused replay, Session trades, 1m. The future 72 deliveries must remain unadmitted. Its 24-minute capture does not promise 24 retained candle buckets: native trade history clears at affected gaps/source epochs and has separate retention. Coinbase recovery trade D592 and Hyperliquid recovery trade D884, each with their native control/Gap boundaries, are population-specific extraction targets; they are not reusable mappings for another recording or live owner. Hyperliquid price remains USDT, settlement USDC and quantity/OI BTC; Coinbase price remains USD and quantity BTC.

Neither the B.2 authored frame series nor the PR3 generator receipt is a substitute for an actual response's generation, frontier, original clocks or truncation status. No runtime extraction, UI comparison, financial reconciliation or production acceptance is asserted by this document.

## Read-only coverage and remaining verification

Read assertions in [`test_workstation_api.py`](../../tests/test_workstation_api.py) cover reset withholding future history, stale generation rejection and event-limit truncation. Read assertions in [`test_workstation_api_runtime.py`](../../tests/test_workstation_api_runtime.py) cover live count/byte eviction, lost-only intervals, bounded retained singletons and future exclusion. Their authored ordinal-equals-delivery fixtures are not proof of a general identity mapping. Python language-server lookup was unavailable; no server was installed.

No checks were executed. A separately authorized verification owner should target the history API and live-retention tests, and specifically check multi-event singleton count/size truncation, delivery different from ordinal, multi-stream epoch boundaries and generation/selection invalidation. These are verification obligations, not claims that this investigation ran or passed them.

## As built

The [investigator](../../frontend/src/integration/event-history.ts) uses **only the singleton strategy**: up to 16 consecutive admitted deliveries, a shared 1–1000 event allowance and a 1 MiB retained-response accounting budget. Defaults are the latest 12 admitted deliveries and 100 events. The byte policy charges twice the JSON string length after decoding; it does not bound peak browser heap or the size of the native response in flight. A truncated singleton, exhausted aggregate allowance, unexpected identity/schema, error or byte cut never licenses scanning past missing evidence. Returned partial rows remain identified as such.

The [event docket](../../frontend/src/integration/EventDocket.tsx) obtains source identity, highwater and clock revision from the existing native market-data bridge. Fixed replay reads require a paused/ended owner and matching bridge/frame admission. No clock and D0 permit no history read; the terminal generation and D0 are still known from the frame. Live reads cover a finite previously admitted interval, not an atomic snapshot. Source/clock changes and rewind fence rows, drafts and late HTTP bodies; navigation/hidden state cancels obsolete reads without retry. Reading, filtering, selecting, resizing, opening exact details or a lens does not move replay. Only **Stage delivery for seek** transfers a proved coordinate into the single transport and only **Seek** commits it.
