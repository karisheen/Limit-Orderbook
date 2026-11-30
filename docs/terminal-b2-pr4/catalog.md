# PR 4 — Capture catalog and lifecycle contract

## Authority and boundary

This is a source-inspection contract for qualified baseline `3cc9977`, not an implementation change or production acceptance report. The local-only B.2 design reference is pinned at `ce9e5a91f2`; its PR 4 recommendation is to present immutable capture scope, completeness and actual load eligibility together while preserving owner-only lifecycle, recording schema 2 and explicit replay actions. No local design assets, private paths, recordings or runtime identities are published here.

PR 4 may reorganize existing evidence and controls. It must not add browser path entry, upload/import, deletion, adoption of another session's capture, recovery-by-styling, automatic mutation retry, new recording formats or new native endpoints. Opening Capture & Replay is navigation, not Start, Stop, source replacement or seek. Inspecting a historical event and loading a recording remain separate intents; loading does not itself authorize a subsequent historical seek.

The implementation facts below come from the linked source and existing test assertions. Tests, runtimes, network collectors, gates, lint and formatters were not run for this investigation.

## 1. Two discovery populations, not one recording list

| Population | Native discovery and publication | Browser surface and consequence |
|---|---|---|
| **Managed captures** | `CaptureService` creates and scans bounded managed storage. `GET /api/v1/recordings` returns its rows, including active, complete, incomplete and error entries. Only a complete, verified capture receives a replay source descriptor. | The Recordings panel is a managed-capture inventory. It is not a list of every replay source. Its row ownership, scope and reasons must remain visible independently of replay readiness. |
| **Registered recording sources** | Native startup accepts operator-configured captures. `_load_sources` publishes each source as `loading`, verifies it, then sets `ready` or `unavailable`. This does not create a managed row. Its source identity is assigned for that runtime startup. | Discover through the source directory, not by expecting a managed row. The current Source / workspace selector includes these sources; an empty managed list does not mean no replay sources exist. Do not offer Stop or invent a managed scope for a source-only entry. |
| **Managed capture promoted to replay source** | A completed managed capture is registered into the same native source directory as other replay sources. Its managed row links through `source_id`; the capture's stable identity supports rediscovery after restart. | Join the row to the exact source identity. Do not duplicate it as two independent recordings or infer the relationship from labels, instrument text or source order. |
| **Demo and live sources** | Both also inhabit the source directory. Demo is not a managed live capture. Source provenance and active recording ownership are distinct concepts. | Keep synthetic/demo evidence labeled. A selected source with `recording: true` is playback provenance, not proof that the current session is recording. |

`GET /api/v1/sources` supplies the source directory; `GET /api/v1/instruments` can include sources and can request source-specific instrument metadata. `useTerminal` refreshes directory and selected metadata independently, on a completion-paced three-second schedule. `NativeRecording` separately refreshes managed ownership. Pausing hidden **managed-recording** reads does not pause the native owner's source discovery or stream.

Source-only registration does not expose the managed row's `scope` or `channels`. Source `streams` is a stream count, not an instrument count, scope declaration, duration or proof of continuous coverage. Source-specific instrument discovery is not a replacement for unavailable channel metadata. Show “not reported” rather than reconstructing scope from current live selection.

Sources: [capture service](../../src/workstation/capture_service.py), [runtime startup and source loading](../../src/workstation/runtime.py), [catalog routes](../../src/workstation/api.py), [source refresh owner](../../frontend/src/useTerminal.ts), [native source selector](../../frontend/src/integration/NativeControls.tsx).

## 2. Exact available fields and their meaning

There is no separate capture `availability`, `loadable`, progress, expiry or timestamp field in these DTOs. Presentation must use the fields actually returned, without manufacturing values.

### Managed-recording response

`GET /api/v1/recordings` returns `{ version: '1', recordings: ManagedRecording[] }`. Start and Stop return the same envelope plus `recording_id` identifying the operation's capture. They do not return a replacement native session or a new selection.

| Field | Exact type / values | Permitted interpretation |
|---|---|---|
| `id` | string | Managed-capture identity, not a path or label-based lookup. |
| `session_id` | string or `null` | Current active native owner. Non-null ownership persists through incomplete/error health and finalization. Null means no active capture owner, not necessarily a usable recording. |
| `label` | string | Display label, not identity, completeness or scope authority. |
| `status` | `recording`, `complete`, `incomplete`, `error` | Recording lifecycle/health. This is not the source availability state. |
| `source_id` | string or `null` | Exact link to a registered replay source. A non-null value alone does not establish its current readiness. |
| `reasons` | string array | Native capture-health or verification reasons. Preserve them; do not replace a failure with a generic success badge. |
| `scope` | `instrument` or `cohort` | Scope frozen at Start; not today's selected instrument. |
| `instruments` | string array | Frozen exact instrument identities. |
| `channels` | array of `{ venue: string, instrument_id: string, stream: string }` | Frozen declared channel keys. These are not per-channel health, received-event counts or completeness claims. |

### Source-directory descriptor

The existing `Source` contains `id`, `mode` (`demo`, `replay`, `live`), `label`, `status` (a string), `synthetic` (boolean), `recording` (boolean), `duration_ns` (string or null), `streams` (number) and `reasons` (string array). Recording-source loading uses `loading`, `ready` and `unavailable`. Capture registration currently sets `duration_ns` to null; do not display a guessed duration, zero duration or timeline range.

`recording` and `synthetic` are independent provenance fields. An operator-registered synthetic fixture can be both a recording and synthetic. Native fixture classification uses explicit manifest configuration, not prose containing the word “synthetic.” A real public capture must not be relabeled synthetic based on such prose, and a fixture must not be presented as public live evidence.

### Load eligibility is a conjunction, not a green completeness badge

For a managed row, current `NativeRecording` renders “Replay recording” only when `source_id` exists, and enables it only when the exact directory source is `ready` and `terminal.busy` is false. The source menu similarly disables every non-ready source. There is no current independent `status === 'complete'` client gate: native promotion enforces completeness before providing the source link.

The PR 4 row must make these separate states legible:

| Managed evidence | Source evidence | Display / action rule |
|---|---|---|
| Active owner, any capture-health status | Normally no source | Show active ownership, frozen scope and reasons. No load claim. Stop belongs only to that owner. |
| `complete` with `source_id` | Exact source `ready` | “Complete · replay available”; load is a separate explicit action, subject to native admission. |
| `complete` with `source_id` | Source not yet discovered | “Complete · source readiness awaiting confirmation”; no enabled load. Allow the existing directory refresh to catch up. |
| `complete` with `source_id` | `loading` or `unavailable` | Preserve completeness as historical capture evidence; display source availability/reasons separately and disable load. |
| `incomplete` / `error`, no active owner | No source | Show terminal failure and reasons; no load, adoption or repair action. |
| No confirmed managed listing | Any cached rows or source directory | Do not assert managed ownership, empty state or current managed-row actions from that cache. |

A successful catalog listing is not a promise that subsequent file access will succeed. Strict `RecordingReader` admission rejects active, incomplete, invalid or unverified evidence; schema/order/scope compatibility remains native. Replay creation opens its own reader and compares the verified manifest and capture identity. Removed or replaced evidence must fail rather than substitute another recording or demo. Existing tests assert source invalidation and unavailable session evidence on such changes. Display native admission failure without claiming the requested source was loaded.

Sources: [wire types](../../frontend/src/workflow-api.ts), [source types](../../frontend/src/api.ts), [current row/action predicates](../../frontend/src/integration/NativeRecording.tsx), [reader admission](../../src/workstation/recording.py), [runtime identity checks](../../src/workstation/runtime.py).

## 3. Start freezes scope and obtains independent leases

Start accepts only the current native `session_id`, current `generation` and `scope` (`instrument` by default, or `cohort`). The backend requires a live session and registry, a nonempty live-key selection, valid scope and capacity. Demo/replay sessions cannot start managed live recording. Strict request schemas reject extra fields, including paths.

- **Selected instrument:** freeze all current `session.live_keys` whose instrument matches the selected native instrument. This includes its existing reference/context channels, not only book and trades.
- **Session cohort:** freeze all current session keys across its instruments and venues. It means the native session's current cohort, not all instruments known to discovery, a watchlist, all exchange markets or channels added later.
- Scope metadata stores sorted exact instruments and channel keys at attachment. Browser selection and later catalog enrichment cannot rewrite these rows.
- `RecorderBinding` owns a dedicated headless client and independent leases. Changing the browser's selected instrument or analytical subscriptions must not release or retarget the recorder's keys.
- Attach/detach joins collector runs to establish serial boundaries. Recording does not silently inherit an unrecorded bootstrap; stopping does not discard pending raw input. These transitions can affect the shared collectors' live presentation while independent recording ownership remains intact.
- Channel declaration is not successful delivery. Missing required raw/context evidence can make the result incomplete and prevent replay registration. An analytical display overflow does not itself prove the independently leased recorder lost data; existing native tests cover complete capture through analytical overflow, including reselection.
- One active capture is allowed per session; the service allows at most two active captures and 64 managed rows. Frozen scope is bounded to 24 instruments and 48 channels; the managed recorder budget is 128 MiB. These are native limits, not new UI quotas. Start can return capacity/scope rejection; do not silently narrow the requested cohort or remove old rows to make room.

**UI rules:** show scope, instrument count, channel count and completeness together; retain exact instrument/channel disclosure. While an owned capture exists, show its stored scope and disable scope changes. A different selected live instrument does not rename the capture's scope. Changing tasks does not stop recording. Closing the native session finalizes its captures; do not promise that refreshing/reloading a document resumes the old owner.

Sources: [`CaptureService.start` and scope validation](../../src/workstation/capture_service.py), [`RecorderBinding`](../../src/workstation/subscriptions.py), [scope/restart tests](../../tests/test_workstation_unified_session.py), [analytical-overflow capture test](../../tests/test_workstation_capture_lifecycle.py).

## 4. Stop is session-bound, not selection-bound

Stop posts `{ session_id, generation, id }` to `/api/v1/recordings/stop`. The capture identity must belong to an active capture owned by that native session. A foreign owner or already-released capture receives 404; an obsolete generation is rejected with 409. Repeated HTTP Stop is not an idempotency promise, even though the native finalization transaction internally coalesces its work.

Ownership is determined by `row.session_id === frame.session_id`, **not** by `status === 'recording'`, selected instrument, source label or `frame.source.recording`. The current-generation request may stop a capture started under an earlier selection/generation in the same session. A failed live feed remains stoppable: native Stop deliberately bypasses the normal healthy-session check while retaining closed/generation checks.

Current button gates are:

- **Start:** freshly confirmed visible listing, connected transport, no terminal mutation busy state, no capture request pending, live source mode, no owned capture, and no unresolved ambiguous Stop.
- **Stop:** freshly confirmed visible listing, connected transport, no terminal mutation busy state, no capture request pending, and a capture owned by this session. Capture `incomplete`/`error` does not remove this action.
- **Refresh recordings:** disabled while the capture mutation is pending. It schedules a read; it never retries Start/Stop.
- **Scope selector:** disabled during a mutation or while an owned capture is confirmed. It displays the owned row's frozen scope in preference to the next-Start choice.

Stop drains the binding, finalizes the recorder, waits for any still-running writer and verifies/publishes complete evidence before releasing active ownership. Cancellation joins this entire native transaction. A writer timeout can report active `error` with the owner retained, then terminal `incomplete` with owner released after the writer actually exits. The UI must not change “stopping” to “stopped” merely because a request timed out or the health badge turned red. There is no wire `stopping` state or progress percentage; pending presentation is local and must be labeled accordingly.

The native service serializes capture lifecycle work. Finalization can legitimately take longer than the browser's request deadline; do not add a second capture, reset the session or imply cleanup was abandoned just to make the interface appear responsive.

Sources: [ownership helpers](../../frontend/src/integration/nativeWorkspace.ts), [recording action fencing](../../src/workstation/runtime.py), [Stop transaction](../../src/workstation/capture_service.py), [cancellation/writer-timeout tests](../../tests/test_workstation_capture_lifecycle.py).

## 5. Pending, hidden, reentry and ambiguous outcomes

| Transition | Existing behavior that PR 4 must preserve |
|---|---|
| Open visible Capture & Replay | Immediately request managed listing. Until a successful current read, show ownership awaiting confirmation, suppress rows and the empty-state claim, and disable Start/Stop. |
| Ordinary visible listing | Reads are completion-paced, three seconds after completion, not an overlapping interval. Failed reads clear confirmation and show listing error; cached rows are not current ownership evidence. |
| Leave task or hide document | Synchronously abort ordinary listing and clear its timer/confirmation. Local task departure does not destroy the native session, stop capture, reset next-Start scope or cancel a capture mutation. |
| Reenter/show document | Obtain a fresh listing before reviving ownership/actions/empty state. A retained cohort choice survives ordinary task departure. |
| Start/Stop submitted | Abort an outstanding listing, set local pending/`aria-busy`, disable Start/Stop and suspend ordinary listing while the mutation owns the request. Native frame/source mutations retain their existing owners. |
| Mutation returns | Accept its result only while its controller is current. Update rows, then refresh/reconfirm managed ownership; do not treat the response as a new native session or silently select a source. |
| Owner fence changes | Fence comprises native session, generation, source and selected instrument. Abort obsolete capture response, clear pending/error/ambiguous Stop and reset next-Start scope to instrument. Requery ownership when eligible. Aborting an obsolete response does not undo a native capture already attached. |
| Stop returns `ApiError` 408 | Record the exact capture as ambiguous; show the error and continue read-only settlement, even while the task/document is hidden. Never automatically repeat Stop or replace the session because of this timeout. |
| Ambiguous Stop still has active owner | Fresh visible confirmation can permit another **explicit** Stop, even if capture health is incomplete/error. Start remains blocked. |
| Ambiguous Stop finds exact released terminal row | Settle only when the same capture has `session_id: null` and `status !== 'recording'`. Complete, incomplete and error are all terminal outcomes; preserve their reasons. Clear only the matching Stop error, not a newer unrelated error. |
| Missing row, another row, or null-owner `recording` | None proves that ambiguous Stop settled. Continue settlement reads under the existing owner rather than asserting success. Hidden settlement success does not enable hidden UI actions. |
| Non-408 mutation failure | Show error and request a fresh listing when visible; no automatic mutation retry. Do not claim every failure enters the special hidden-Stop settlement path. |
| Browser/native restart or reconnect | This is not task reentry. New native session ownership cannot adopt an old capture. Normal session close finalizes; interrupted storage is verified on native startup. A new session must establish fresh ownership and source readiness. |

**Deadline precision:** despite the capture component's comment distinguishing durable capture from a ten-second analytical query, its `request` call uses the generic default **30-second** deadline, including response-body receipt. It is not unbounded. The native joined cleanup may outlast that browser observation. `ApiError` 408 is the component's implemented ambiguous-Stop trigger; arbitrary transport errors are not treated identically.

**Start ambiguity is distinct:** a Start timeout also carries the generic mutation-ambiguity error, but `NativeRecording` does not create an `ambiguousStop`-like Start latch or a hidden read exception for it. Visible refresh discovers an attached capture, and native per-session exclusion prevents a duplicate active owner. PR 4 must not claim Start cancellation rolled back attachment, label an unconfirmed empty cache as “not recording,” automatically retry Start, or claim the hidden Stop exception applies to every pending mutation.

**Read failures are not empty catalogs:** after a failed ownership refresh, show unavailable/awaiting confirmation and the error, not “No managed recordings.” By contrast, a successful confirmed empty managed list is authoritative for that population alone.

Sources: [recording effects and gates](../../frontend/src/integration/NativeRecording.tsx), [owner fence](../../frontend/src/integration/NativeContext.tsx), [generic request timeout](../../frontend/src/api.ts), [ownership/settlement assertions](../../frontend/src/native-workspace.test.ts), [body-timeout assertions](../../frontend/src/catalog-api.test.ts), [real-response reentry browser test](../../frontend/e2e/recording.spec.ts).

## 6. Restart and errors remain evidence, not repair controls

Managed startup scans only eligible managed directories, rejects unsafe boundaries and bounded/invalid metadata, and invokes native recovery before inspection. It does not read arbitrary browser-supplied paths. The public listing does not expose the internal persisted collector session identity as active browser ownership; active ownership comes from the current in-memory active capture only.

- Missing finalized manifest after interruption produces `incomplete` with `capture_interrupted` and no replay source.
- Invalid/unverifiable metadata or evidence produces `error` with `capture_verification_failed`, without promoting it to a source.
- An older managed capture without stored channel metadata derives channels from verified recorded stream evidence, never today's selection. Older scope defaults to instrument.
- A verified complete capture is re-registered; a verified incomplete capture keeps its native reasons and has no replay source. Missing raw context evidence does not become complete after restart.
- Attachment failure produces `capture_start_failed`; finalization failure produces `capture_finalization_failed`. Show actual returned reasons and ownership rather than infer release from one reason string.
- During active listing, recorder health replaces stored reasons; terminal failure takes `error` precedence over ordinary incomplete health. Lifecycle status can therefore change without owner release.
- A complete managed row may later link to an unavailable source after removal/replacement of evidence. Keep capture completeness and current source availability separate.
- The row/catalog limits can reject discovery or Start. No browser deletion, eviction or automatic partial-list fallback is authorized to hide this failure.

The PR 4 catalog should expose a concise reason near every unavailable load affordance, with exact native reasons in a keyboard-reachable disclosure. It must not promise recoverability, continuity, full-market coverage, complete elapsed time or current feed health merely because a file was complete for its declared streams. Readiness is not strategy validity, production acceptance or permission to gather new user data.

## 7. Concrete review cases and existing evidence

These are source-backed assertions and review obligations, **not newly executed results**.

| Case | Evidence and boundary |
|---|---|
| Demo cannot masquerade as live recording | `synthetic replay cannot claim a live recording` in [recording browser tests](../../frontend/e2e/recording.spec.ts): disabled Start/Stop, zero Starts, task departure pauses ordinary listing; held real reentry response suppresses stale rows and empty-state claims without creating another native session. |
| Obsolete Start response does not lose ownership | Opt-in live browser case in the same file: generation changes while the actual Start response is held; GET restores Stop for the original owner; Stop uses the new generation and original capture; another document cannot stop it. This test requires real public-live configuration and is not offline live acceptance. |
| Frozen scope, independent leases and restart | `test_recording_lifecycle_scope_restart_and_real_replay` in [unified-session tests](../../tests/test_workstation_unified_session.py): instrument/cohort, complete/incomplete, selection change, exact stored keys, persistence and replay parity. |
| Declared context is not proof of captured context | `test_cohort_missing_context_raw_evidence_is_not_registered` in the same file: missing required raw evidence stays non-loadable, including restart. |
| Bad scope/path/origin and interrupted storage | Scope-bound, HTTP strict-input/origin and interrupted-capture/symlink cases in the same file. Native checks remain authoritative; no browser path or repair workflow is introduced. |
| Session close and foreign owner | `test_session_close_finalizes_recording_and_foreign_owner_cannot_stop` and cancelled-Start attachment case in the same file. Closing joins capture cleanup; cancellation does not permit orphan attachment. |
| Stop cancellation at drain, seal and catalog publication | Parametrized asyncio/AnyIO cases in [capture lifecycle tests](../../tests/test_workstation_capture_lifecycle.py), including service close across multiple captures and repeated internal cleanup. Ownership stays until the whole transaction completes. |
| Timed-out writer still owns storage | `test_timed_out_writer_keeps_capture_owned_until_actual_exit` in that file: active error remains owned; terminal incomplete is not promoted. |
| Analytical failure differs from capture failure | `test_capture_keeps_native_deliveries_through_analytical_overflow` in that file: independently leased capture survives a failed analytical consumer and optional reselection. |
| Incomplete/error does not erase ownership; missing row does not settle Stop | [Native workspace helper tests](../../frontend/src/native-workspace.test.ts) explicitly cover these predicates and foreign-session exclusion. They do not by themselves prove rendered hidden-tab behavior. |
| Body receipt matters to mutation ambiguity | [Catalog API tests](../../frontend/src/catalog-api.test.ts) hold a Stop response body and assert an ambiguous timeout, rather than premature receipt or automatic retry. |
| Registered source can be synthetic and have independent cursors | [Native API tests](../../tests/test_workstation_api.py), including `test_managed_recording_readers_have_independent_thread_owners` (despite its name, setup uses operator registration), and explicit fixture-vs-public provenance classification. |
| Removed/replaced source is never silently substituted | `test_catalog_capture_identity_never_substitutes_removed_or_replaced_capture` in [runtime tests](../../tests/test_workstation_api_runtime.py): both unopened and active replay readers fail closed with unavailable source/session evidence. |

The current evidence does not establish a newly rendered PR 4 design, full browser coverage of hidden ambiguous Stop/failure/restart combinations, or production readiness. A future implementation review must exercise those targeted transitions and confirm that reorganizing the catalog did not broaden hidden reads, mutate native ownership, invent unavailable fields, or conflate discovery with actual load success.

## As built

[Recording catalog](../../frontend/src/integration/recordingCatalog.ts) joins only exact source IDs. The [library](../../frontend/src/integration/NativeRecording.tsx) searches native labels, identities, declared keys and reasons; filters managed, registered, available, active and failed entries; sorts by label, actual native status or verified source stream count. An owned capture remains visible through filtering. Loading is disabled while ownership is unconfirmed, a capture is owned, a Stop is unsettled, or the relevant directory/entry is not eligible. A verified descriptor with `synthetic: false` is **not marked synthetic**; it is not proof of real market activity. A failed restart row with no surviving scope metadata does not describe a zero-instrument recording. Inspection is separate from **Replay recording**, which replaces the current owner via the existing source-selection path.
