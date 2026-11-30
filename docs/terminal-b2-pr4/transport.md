# PR4 transport: deliberate delivery and observable ownership

This is the PR4 public contract against qualified baseline `3cc9977`. It records source behavior and the requirements for a presentation-only capture/replay workflow; it does not report a runtime run or production acceptance. The LOCAL-ONLY B.2 design pinned at `ce9e5a91f2` supplies interaction intent, not production data, replay coordinates, clocks or a controller to import.

## Decision: an exact delivery form, not a timestamp scrubber

Keep the native replay transport: Play, Pause, Step, Reset, Speed and a separately submitted **Seek delivery** field. Editing the field stages a target; only submitting Seek requests reconstruction. Preserve the decimal-string input (`[0-9]+`, required, at most 20 characters), including zero. Never route delivery indices through JavaScript `Number`, a percentage slider, candle index or formatted time. Backend range authority is `0 <= delivery_index <= total_deliveries`; an out-of-range target is rejected, not clamped.

A delivery is an atomic recorded batch, not a WebSocket frame, chart sample, ingest ordinal, event index or elapsed second. The reported cursor names the last admitted delivery; its `ordinal` and `event_index` identify that batch's last event. Zero is the empty prefix. A seek to delivery D reconstructs the prefix through D, not D+1. The source's full delivery count may be known while observations beyond the admitted prefix remain unavailable.

Historical inspection may open Capture & Replay and stage replay intent. It must not submit seek, reset, source replacement, Play or a capture mutation. A selected observation and the delivered cursor remain visibly separate. Do not invent a delivery mapping from a candle boundary, price, visual frame number or receive timestamp. Where an exact target cannot be established from native evidence, the user supplies an exact delivery; the design specimen's frame/delivery mapping is not a production mapping. Ordinary navigation and local chart inspection remain presentation actions, including while replay is playing.

The readout is authoritative delivery / total plus returned speed and native state. It is not an optimistic echo of the draft field. Retain the current public speed choices: `0.25`, `0.5`, `1`, `2`, `4`, `8` ×. The endpoint supports a wider `0.01..100` range, but PR4 does not expand the UI's choices.

Sources: [ReplayControls](../../frontend/src/integration/NativeWidgets.tsx), [API input model and replay endpoint](../../src/workstation/api.py), [ReplaySession and ReplayCursor](../../src/workstation/replay.py).

## Action authority and consequences

Every replay command is `POST /api/v1/replay` through the existing `useTerminal.replay`/mutation owner, with the current `session_id`, decimal-string `generation`, `action` and action payload. The server serializes session actions, checks generation and owns reconstruction. No second replay owner or endpoint is introduced.

| Deliberate action | Authority and payload | Result and limits |
|---|---|---|
| Play | Native replay command, `action: play` | Starts server pacing; returned/native stream status is authoritative. Same terminal session and generation. End of paced input becomes `ended`. No browser timer synthesizes advancement. |
| Pause | Native replay command, `action: pause` | Stops pacing and returns paused state at the actual admitted cursor; a previously observed cursor is not a promise about where the stop occurs. Same session/generation. |
| Step | Native replay command, `action: step`, `count: 1` | Stops playback and admits at most the next complete delivery, then returns paused. It is not one event or one chart bar. At exhaustion do not fabricate a cursor increment. |
| Speed | Native replay command, `action: speed`, exact speed string | Changes native pacing. Resumes playing only if it was playing; otherwise remains paused. It does not seek or change the terminal generation. |
| Seek | Native replay command, `action: seek`, exact `delivery_index` string | Validates target before stopping playback. For an accepted rebuild: stops pacing, advances generation, clears pending publication/view identities, reconstructs native observers, returns paused. Same terminal session/source/selection; no automatic resumption. |
| Reset | Native replay command, `action: reset` | Same rebuild/fence semantics as seek, always targeting delivery zero. It is not source replacement, a browser reset, deletion or reset-to-bootstrap. Native speed is retained by the replay clock reset. |
| Select instrument | Existing `POST /api/v1/subscriptions` mutation | Same terminal session/source, new generation. Replay pauses and rebuilds selected visual history at its current delivery. This is not a mere local chart selection. |
| Explicit source choice / load | Existing `useTerminal.source(mode, sourceId)` session lifecycle | Replaces the independent terminal owner. Discards foreign instrument identity and resolves selection from the chosen source's own catalog. Not a seek in the old owner. Only a ready exact source is admitted; no silent demo substitution. |
| Reconnect / reload / stream recovery | Existing session lifecycle | Creates a new independent owner, retaining source and applicable selected instrument, but not replay progress or playing state. Creation's bootstrap is source-dependent and can be nonzero; do not label it Reset-to-zero. |
| Inspect, navigate, change chart interval | Existing local/query owners | Does not authorize replay mutation or source replacement. A chart query/presentation is not a transport acknowledgment. |

Seek/reset cannot carry future observer state backward. The production owner has observers and recomputes their history from the beginning for the target prefix. A failed operation is fenced, not rolled back. Backend seek/reset can explicitly rebuild a failed replay; ordinary continuation cannot. The baseline wrapper renders replay controls only when `frame.replay` exists, and error/seeking/loading frames can omit it. Therefore the current UI must not be described as already offering in-place recovery controls in every error state; reconnect remains a different, owner-replacing operation.

Sources: [useTerminal mutation/source lifecycle](../../frontend/src/useTerminal.ts), [ClientSession.control, TerminalRuntime.select and initialization](../../src/workstation/runtime.py), [ReplaySession reconstruction](../../src/workstation/replay.py).

## Playing, pending, seeking and ambiguous are different states

- **Playing:** native `Frame.status === 'playing'`. Play is disabled, Pause enabled. When otherwise available, Step, Reset, Speed and Seek remain usable; Step/Seek/Reset stop playback as above. The local seek draft does not follow the moving cursor and does not submit on change.
- **Browser pending:** `terminal.busy` belongs to one mutation in one session scope. All replay controls are unavailable during that request. `mutate` also rejects admission without a current frame, active connected scope, or while another mutation owns the fence. The wrapper includes disconnection in its disabled input.
- **Native seeking:** reconstruction may already be underway while HTTP remains pending. Runtime advances generation and sets `seeking`; it publishes no partially recomputed book, analytics or replay cursor. Do not show a draft target as completed state. The browser may retain the previous presentation while deferring the newer generation; that retained cursor is not evidence the operation did not commit.
- **Owner busy, not necessarily seeking:** the frame path uses a bounded lock wait. It can publish `loading` with `owner_busy`, or retain one completed same-identity DTO with `health.ready: false` and `owner_busy` / `last_completed_presentation`. Retained evidence is diagnostic, not a new ready snapshot. A connected socket and a healthy selected book are separate claims.
- **Ambiguous outcome:** the browser's replay mutation deadline is 15 seconds, including the body. Expiration releases its busy fence but does not cancel/undo a committed server action. Show the existing message that the server may have committed, that current native state must be inspected before a deliberate retry, and that no automatic retry or session replacement occurred. Ambiguity is not a new native replay status, nor proof of rejection or success.
- **Rejected/error:** retain the actual API/terminal error and native `frame.error`; do not substitute a success toast because the handler resolved. `terminal.replay` returns `Promise<void>` and `mutate` catches failures and can return null, so awaiting it alone proves neither acceptance nor commit. A stale generation, unavailable source or invalid target must remain explicit.
- **Unavailable replay:** live sources have no replay cursor. Loading, seeking and failed frames may also have `replay: null`. Distinguish “Live mode · replay unavailable” from “Replay state unavailable”; absence is not delivery zero.

Queries are separately owned and generation-fenced. Short analytical queries have a 10-second bound; durable workflow/capture queries use the existing 30-second response deadline. The generic HTTP error describes non-GET/HEAD timeout as ambiguous and never automatically retries a write. Do not borrow these clocks to extend the 15-second replay busy fence. No new retry mechanism is authorized.

Sources: [NativeControls wrapper and error presentation](../../frontend/src/integration/NativeControls.tsx), [ReplayControls](../../frontend/src/integration/NativeWidgets.tsx), [useTerminal](../../frontend/src/useTerminal.ts), [request deadlines/body handling](../../frontend/src/api.ts), [runtime frame publication](../../src/workstation/runtime.py).

## Evidence stages: do not collapse them into “done”

| Stage | What it proves | What it does not prove |
|---|---|---|
| User submit / request dispatched | A deliberate intent entered the existing owner | Server acceptance, commit, receipt or displayed evidence |
| HTTP headers / successful status observed | Response transport reached its headers | Complete JSON body or usable authoritative result |
| Complete response body decoded and accepted | `request` read `response.text()`, decoded JSON, checked HTTP status and cancellation; the owning mutation then checked scope and ordering | That a stream frame arrived, React committed, a chart drew, or an ACK was sent |
| Native state committed | The server has applied the operation; a matching result or newer generation can expose it | That the caller received its response; timeout can still occur after commit |
| Valid stream frame received | Same-session, supported frame with valid decimal generation/frame IDs arrived; this establishes Connected and refreshes the watchdog | That every native delivery was streamed, that the queued frame was presented, or that market evidence is financially eligible |
| Accepted React presentation | A non-obsolete frame was admitted to the presentation state | Canvas success or GPU completion |
| Stream frame ACK | A visible-document presentation had two animation-frame callbacks after React commit, and the open matching-session socket sent its `frame_id` and elapsed browser receive-to-paint value | Replay command acknowledgment, independent chart success, exact physical paint timing or GPU completion |
| Visualization ACK | The separately owned successful chart presentation acknowledges its native `view_id` | A substitute for the stream ACK, a replay commit, or permission to acknowledge a failed/hidden view |
| Disposal confirmed | Native owner removal completed or the owned session is absent | Merely that a browser abort, socket close or keepalive DELETE was requested |

HTTP-created and mutation-returned frames are presented with `acknowledge: false`; stream frames use `acknowledge: true`. Receipt time for stream ACK measurement is captured **before** JSON decode. Two frame callbacks provide a paint opportunity, not GPU completion. Runtime calculates publish-to-ACK upper-bound elapsed time on its own monotonic clock, retaining at most 64 pending frame ACKs. A visualization has a separate publication ID, generation and bounded expiration; reset/seek invalidates those pending identities.

During a mutation, the stream can expose a committed higher generation before the HTTP body. `useTerminal` retains one latest deferred presentation instead of releasing the caller's lock or treating the stream as the mutation response. On settlement, it admits that deferred frame only if scope/session still match and generation/frame ordering is not older. Normal stream scheduling also coalesces to one pending animation-frame presentation. Thus neither streamed nor presented frame counts equal delivered market batches. A late response from an obsolete operation must not overwrite newer evidence or re-lock a replacement session.

The ordering tuple is current session scope, then decimal-string generation, then decimal-string frame ID compared with `BigInt`; frame IDs are publication sequence numbers, not delivery coordinates. Successful query response ownership additionally requires the original generation and any response generation to match.

Sources: [request body completion](../../frontend/src/api.ts), [useTerminal accept/mutate/ACK](../../frontend/src/useTerminal.ts), [runtime frame ACK and visualization ACK](../../src/workstation/runtime.py).

## Available clocks and honest labels

Keep original integer nanosecond strings for exact inspection. A formatted UTC label is a presentation of a named field, not a replay coordinate. Missing time remains unavailable, never zero or browser “now.”

| Available evidence | Exact fields and permitted meaning |
|---|---|
| Replay position | `Frame.replay.cursor.delivery_index`, `ordinal`, `event_index`; `total_deliveries`, `speed`, `status`. **No replay elapsed time, duration, cursor wall timestamp or public virtual clock is present in this DTO.** Do not invent an elapsed/remaining timer or infer one from delivery ratios. |
| Selected book / metric / tape observation | `Reference`: `session_id`, `ingest_ordinal`, `event_index`, `clock_id`, `receive_wall_ns`, `receive_mono_ns`, nullable `exchange_event_wall_ns`. Label receive UTC and exchange time distinctly. A selected book's as-of is that book's observation, not necessarily the latest delivered batch or an inspected historical observation. Reference provenance is not interchangeable with the terminal owner ID. |
| Frame publication | `Frame.telemetry.published_mono_ns`: server publication monotonic timestamp. It carries no source clock identity and must not be subtracted from replay/source receive time or browser time. |
| Native drain | `NativeMarketData.now`: nullable `{ clock_id, mono_ns, wall_ns }`, where `wall_ns` is nullable; `display_frontier_ns`: nullable admitted source receive-clock projection. Pagination `cursor`/`highwater` are not a substitute for these clock fields or a replay seek target derived from time. |
| Visualization | `VisualGrid.clock_id`, `start_ns`, `end_ns`, `now_ns`, nullable `retained_start_ns`, plus `time_axis`. The axis declares `receive_mono_highwater` / `piecewise_receive_pair_v1`, source/clock/scope identity, available bounds, receive-pair segments and discontinuity reasons. `published_mono_ns` is separately server publication time. |
| Live processing | `telemetry.ingestion[].last_processing` is nullable and has `clock_id`, `ingest_ordinal`, `receive_mono_ns`, `queue_exit_mono_ns`, `decode_start_mono_ns`, `decode_end_mono_ns`, `validation_end_mono_ns`, `normalized_mono_ns`, `publish_mono_ns`. It is live processing provenance, not replay wall time. |
| Browser elapsed measurement | Local `performance.now()` receipt/residence/paint-opportunity intervals. No subtraction from backend or exchange timestamps. HTTP receive callbacks occur after body receipt and before JSON decode; stream receipt is before JSON decode. |
| Reported timings | Nullable `observer_duration_ms`, `queue_wait_ms`, `publish_to_ack_upper_bound_ms`, `browser_receive_to_paint_ms`. Preserve units and “upper bound”; none is an exchange-latency or throughput guarantee. |

The internal `ReplayClock` keeps `virtual_mono_ns`, same-clock monotonic frontiers, nullable `reading`, and original `source_reading`. It does not export those as a replay timer in `Frame.replay`. Source receive evidence is preserved even when evaluation frontiers advance or receive clocks regress; wall time on an evaluation reading may be unavailable. Native pacing is server-owned and separate from those deterministic clocks.

Reuse the existing freshness semantics: same-clock source/evaluation highwater versus the displayed observation; browser evidence residence is a separate interval and unchanged observations must not be rejuvenated by newer transport frames. Existing highwater selection uses book/tape/metric references, selected-instrument metric window clocks, and live selected-instrument processing clocks, not frame publication time. This is not wall-clock age or exchange latency; a silent source can stop its frontier. The replay header must not rename source-clock lag as “replay time.” A selected historical candle keeps its own exact bucket bounds/readout while the native delivery cursor can continue advancing.

Sources: [frontend DTOs](../../frontend/src/api.ts), [ReplayClock](../../src/workstation/replay.py), [native visual evidence clock](../../src/workstation/runtime.py), [source-clock freshness calculations](../../frontend/src/data-freshness.ts), [freshness labels](../../frontend/src/Freshness.tsx).

## Recovery and disposal contract

A newly opened WebSocket is only “Awaiting stream evidence.” A valid same-session frame establishes Connected. Five seconds without a frame invalidates current authority and triggers existing independent-session recovery; the exponential retry delay caps at ten seconds. Visibility return checks expired evidence. The old source/selection are retained for recovery, but replay progress is reset by new-owner initialization. This recovery is driven by lost transport, not by an ambiguous mutation timeout.

Invalidation aborts owned queries and mutations, clears pending render/deferred ownership as applicable, cancels scheduled frame work and releases the browser mutation lock. Effect teardown/pagehide closes the socket and requests keepalive session deletion; a creation body deliberately remains observable so a late-created obsolete owner can also be deleted. A late body must not install its frame into the newer document scope. Browser abort or unmount alone is not proof that native work or capture ownership has closed.

Backend deletion awaits native session removal. Native close ends capture ownership, detaches live ownership, stops playback, joins owned tasks/work, clears pending publication state and releases readers/observer/store resources. A source change or reconnect must not be advertised as undoing a previous commit or repairing an incomplete financial/capture prefix.

Catalog refresh is distinct from session replacement: failed directory/selected-metadata refresh preserves the last confirmed representation with explicit stale notices. Equivalent metadata or status-only changes must not restart held native drains; actual generation replacement must fence them. No automatic substitution, reload or replay reset is justified by catalog status alone.

Sources: [useTerminal lifecycle](../../frontend/src/useTerminal.ts), [session DELETE endpoint](../../src/workstation/api.py), [native session close](../../src/workstation/runtime.py).

## Browser assertions that must survive PR4

These are existing source assertions to preserve, not results from this investigation. Keep real backend results and transport/body fault injection; do not replace native market frames with fixture data. Keep stable accessible labels/test hooks or migrate every affected assertion without weakening identity, timing or ownership checks.

### Lifecycle coverage

From [lifecycle.spec.ts](../../frontend/e2e/lifecycle.spec.ts):

1. Silent open socket: current queries disable, current ladder empties, painted-view identity clears, and a transport incident remains actionable. Recovery creates a different session with the same source/selection, restores a new matching painted view and freshness identity, and clears the transport incident. Hidden canvases do not become substitute evidence.
2. Three setup HTTP failures recover through the existing loop without manual reconnect. Catalog readiness/status refresh and catalog refresh errors do not replace the active session; stale metadata retains selected evidence and exposes exact reasons.
3. A held old mutation cannot lend its busy lock to a replacement session. The replacement can Step, and releasing the old body cannot change its telemetry identity or disable its controls.
4. Stream receive-to-paint ACK includes an injected 80 ms JSON decode delay. A failed real Canvas2D draw clears painted/freshness/evidence/response-residence identity, clears the surface, and never ACKs the failed view even after paint opportunities. Recovery ACKs the new successful view; the original successful view is not ACKed twice.
5. Held committed Reset: first pin the pre-reset cursor to the actual Step response (bootstrap can already be nonzero). While Reset's body is held, Step is disabled and that prior cursor remains displayed. At the 15-second ambiguity deadline, Step becomes enabled and deferred committed generation/cursor appear, while still Connected. Counts remain two mutations and one session. A later deliberate Step raises the mutation count to three, not the session count; releasing the obsolete Reset body cannot replace the newer cursor/generation.
6. Equivalent selected metadata and status-only source refreshes leave a held native drain at one request and zero aborts. Reset's new generation causes one abort and a replacement drain; final freshness matches the returned generation.
7. A late session-creation body causes deletion of the obsolete created owner, never deletion/replacement of the newer owner. The newer replay controls remain usable.
8. A held committed journal write times out after the 30-second body deadline with ambiguity, restores editable controls without clearing the draft, and is not repeated. Read refresh can show the one committed entry; releasing the old body cannot overwrite a newer draft. This is the parallel workflow contract, not permission to apply its deadline to replay.

### Strengthened price fixture and admitted-prefix coverage

From [price-action.spec.ts](../../frontend/e2e/price-action.spec.ts):

- Register every POST session-creation request **before headers** and await its full body, including requests observed while waiting/closing. Track failures without losing known owners. Close the page, delete only those owned sessions (success or already absent), check none of those owners remains, and report aggregated cleanup/body failures. Do not sweep unrelated sessions or treat a close request as confirmed disposal.
- Resolve a real ready synthetic source from the native catalog; perform exact seek to delivery 5000. Require the HTTP result, matching stream generation, and the chart's presented generation/interval. A visible restored control alone is not evidence of native readiness.
- While playing, candle-interval changes preserve owner/generation/source identity and native book revision continues advancing. Keep all existing intervals, exact UTC-aligned bucket bounds, partial source coverage, instrument/cohort scope and source labels.
- Reload while an interval request may still be in flight: arm both creation and restored-candle observations before reload. Require exactly the replacement creation/body, a different owner, retained source/selection, paused native status, matching stream owner/generation, and a restored response/query/presentation tied to that replacement. The exact bucket title and close value must match the replacement response; the old owned session is absent.
- A delayed obsolete interval body cannot replace the newly selected/presented interval, including after keyboard inspection. An unavailable candle refresh retains known readouts as explicitly stale; deliberate Retry recovers without rewriting those values.
- On stream loss, observe the **first stale DOM commit** as one snapshot: visible “Stale snapshot,” all retained legend values, and the original presented generation together. Do not pass by independently waiting for a later correct status and later correct values. Recovery removes the warning and presents replacement evidence.
- Keyboard inspection exposes exact original OHLC/volume and nanosecond bucket bounds without seeking. A separate deliberate seek to delivery 1000 yields same-session/new-generation candle evidence, highwater no greater than the returned delivery cursor, earlier coverage end, no future bars or obsolete exact-table row, and a displayed close matching the admitted prefix.

PR4 must preserve these distinctions when moving transport into the capture/replay workflow. No runtime, browser, lint, formatter, gate or production acceptance check was run to author this contract.

## As built

One `ReplayControls` instance renders the compact band outside Capture and places its controls into **Delivery transport** inside Capture. The [position functions](../../frontend/src/integration/replay-position.ts) use `BigInt` for domain arithmetic: a pointer maps at most 10,000 small browser ticks to exact delivery strings; arrows can stage adjacent deliveries even above JavaScript's safe integer limit. The untouched target follows admission. A deliberately edited target does not submit on release or arrow keys. Invalid syntax or a target beyond the native total disables **Seek** and the submit handler also refuses it. **LOCAL INTENT** retains the last requested seek/reset and originating generation for the same source/session/instrument; it is not an HTTP or paint receipt. A replacement fence drops the actionable draft. Observation clocks in this transport belong to the identified native book, not the last delivered transaction by assumption.
