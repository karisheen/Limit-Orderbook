# PR 2 independent technical challenge

## Disposition

**Nonrelease review: repair required before merge.** This is not a release verdict. The candidate was source-reviewed against the qualified baseline and the merged PR 1 behavior; I did not run builds, tests, linters, browsers, native operations, or live/network checks.

The shell keeps one document-local native owner and one display bridge, and the typed directory routes every new command to an explicit consumer. I found one patch-introduced hidden-read defect. No earlier adverse finding was removed or downgraded.

## Adverse finding

### T1 · Gate recording-list polling when Capture & Replay is hidden — P2

**Source-reviewed evidence:** `frontend/src/integration/NativeControls.tsx:221` now mounts the sole `NativeRecording` owner inside a section hidden whenever `destination !== 'capture'`. The component remains mounted through the portal, while `frontend/src/integration/NativeRecording.tsx:23-43` starts `GET /recordings` immediately and schedules another request every three seconds without any destination/visibility gate. Before this patch the same owner was persistent visible session chrome; the new task relocation creates the hidden-read path.

**Operator reproduction:** open the terminal and remain on Market, Microstructure, Simulation, Research, or System; inspect requests for `/api/v1/recordings`. The hidden Capture & Replay delegate continues issuing a GET at its three-second cadence even though no recording UI is reachable.

**Impact:** every open terminal continuously loads the recordings endpoint outside its owning task. This contradicts the candidate's visibility-owned read contract and scales unnecessary backend/browser work with every idle document. It also means the navigation coverage can pass while a hidden delegate remains active, because its ledger classifies mutations but does not count GET reads.

**Required repair:** pass task activity into the single `NativeRecording` owner and stop/abort ordinary list polling while Capture & Replay is hidden. Preserve the exceptional settlement path for an already-pending or ambiguous recording operation, then refresh once when the task becomes visible. Add request-count coverage that waits beyond one three-second cadence off-task and confirms no hidden list reads, while retaining the existing ambiguous-stop ownership test.

## Boundary and state trace

| Area | Source-reviewed result |
|---|---|
| Owner and bridge | `Terminal` changes only shell-local destination/request objects. `NativeProvider`, `useTerminal`, `MarketSessionProvider`, and `useMarketData` remain outside destination branches; no task route creates a second session or display store. |
| Command dispatch | `ShellCommand` has only destination, chart-view, and reveal/focus controls. `SessionTerminal.onCommand` routes views to `NativeChartArea`, presets/layouts to `GridWorkspace`, instrument to `NativeControls`, and display to `DisplayControls`. Each producer has an explicit consumer; no command variant falls through silently. |
| Navigation safety | Rail navigation clears transient control/view requests and changes destination/focus only. Source selection, instrument selection, reconnect, replay, recording, alerts, paper, and journal mutations remain on explicit owner controls. Simulation/Research entry can initiate their documented native reads, not writes. |
| Replay and incident ambiguity | Replay transport remains shared and explicit. Workflow owners abort on loss of activity and retain an ambiguity notice without retrying; recording mutation ownership remains mounted. Incident inspection routes to System without invoking recovery. |
| Analytical visibility | `NativeChartArea` disables DOM queries, chart queries, chart shortcuts, focus repair, and tape/ladder observers when inactive. `PriceChart` combines activity, document visibility, and intersection; footprint overlay requests detach through a null host. Canvas paint remains scheduler/intersection gated. |
| Workflow visibility and drafts | Alerts, Context, Paper, Journal, and Research stay in one subtree and gate reads by active destination/tab. Local tab and form state survives destination changes; financial scope changes still fence stale state. Costs/proposed risk remain explicit calculations. |
| Persistence | Destination, rail, directory, and Microstructure drawer state add no persistence key. Existing workspace validation/migrations remain authoritative. Named-layout scope is unchanged in code; the revised UI text accurately excludes source, instrument, cohort, cursor, current range/freeze, theme, and local filters. |
| Grid and seam | Coupled resize derives one validated seam, changes both sides atomically, reuses `updatePreferences`, and preserves the existing collision/minimum validator. Pointer capture is cancelled on Escape, loss, blur, width/media change, layout change, and native-inspection change. Native book/tape suppression remains the pre-existing exact-inspection rule. |
| Focus and keyboard | Directory modal composition/no-result handling, focus containment, and typed handoff are explicit. Destination handoff focuses the one main stage; control consumers then focus their real control. Workflow tabs and the new separator implement roving/directional keyboard behavior. |

## Test and evidence review

The local candidate contains focused source coverage for six-task ownership, unchanged source/selection/cursor, frozen DOM evidence, retained paper drafts, directory IME/no-result/focus behavior, control-only handoffs, narrow reachability, and keyboard/pointer/cancelled seam geometry. Existing lifecycle, recording, workflow, workspace, source, and metadata scenarios were updated to use relocated owners rather than duplicate controls.

Those are **coverage artifacts reviewed, not pass receipts**. The task-navigation mutation ledger deliberately ignores GET requests, and the recording scenarios assert visible Capture & Replay behavior; neither detects T1's off-task polling. No assertion was weakened merely to remove a delegate: hidden workflow content is now asserted hidden because the one owner intentionally remains mounted.

## Scope boundary

No PR 3 analytical remapping, exact-price redesign, execution surface, event-investigation workflow, live evidence, or release authorization is included in this review. LOCAL-ONLY diagnostics and workstation-specific paths are omitted.

## Final-candidate independent addendum

The original challenge above is preserved verbatim. This addendum reviews the repaired source, the native offline candidate corpus and existing receipts; it does not convert the earlier adverse finding into a historical pass. I ran no tests, builds, linters, formatters, browsers, gates or live-venue operations.

### T1 disposition · repaired in source; final browser acceptance still outstanding

- **Hidden ownership:** `NativeControls` passes Capture activity to its one persistent recording owner. `NativeRecording` gates ordinary reads on that activity and document visibility. Its layout-effect cleanup aborts the listing, clears the completion-paced timer and invalidates ownership confirmation on departure, backgrounding, fence change or refresh. Returning to Capture starts a fresh listing; cached rows cannot authorize a mutation. This repairs the reported off-task polling path. It is a task/document-visibility gate, not a claim that scrolling a still-active Capture page pauses its reads.
- **Pending operations:** the mutation controller remains owned by the native fence, not by task visibility. Leaving Capture neither aborts an otherwise-owned Start/Stop nor repeats it. While pending, listing is suppressed and mutation controls remain disabled. A native fence change aborts obsolete work.
- **Ambiguous Stop:** a timeout retains the specific uncertain recording and permits read-only settlement even off-task. Settlement requires that same recording to have released its session and reached a non-recording status; a missing row, another recording or an error/incomplete row still owned by the session is not settlement. No timer retries the mutation. A fresh authoritative listing that still identifies this session's active owner permits another **explicit** Stop; ambiguity must not permanently strand that control.
- **No false empty claim:** before fresh confirmation, the UI says ownership is awaiting confirmation, withholds recording rows and the empty-catalog message, and disables Start/Stop. During unresolved Stop it does not infer an empty catalog from an empty response. Listing failures invalidate confirmation rather than laundering cached state into current authority.
- **Coverage reviewed:** the offline recording scenario counts actual listing GETs, leaves Capture across a completion-paced Research interval longer than the old three-second cadence, and asserts unchanged count. Reentry holds a real response, not a fabricated catalog, while checking unknown ownership, absent rows/empty claim and disabled controls. Ownership and ambiguous-settlement unit cases remain intact. The separate live-only generation-fence scenario remains opt-in; neither the offline screenshot nor these source assertions establishes that live capture ran.

### Boundary and real-surface re-review

The directory still has no operational command variant. Its independent unit expectation enumerates exactly the four existing chart views rather than deriving the expected set from the registry; no-chart searches remove them. Preset results reveal the selector and never apply a preset. The browser mutation ledger independently exempts named read-only POSTs and paint acknowledgements while treating other write methods as mutations; the recording GET ledger covers the hole identified in T1.

The shell now clears a handled chart request by object identity, and the chart consumer acknowledges after applying it. A newer request survives an older acknowledgement; a removed/re-added chart cannot replay the already-cleared command over a subsequent explicit view choice. The recorded managed-browser remount observation is consistent with that source trace, but is separate from final-suite acceptance.

`MarketStatsBar` distinguishes **Primary Bid/Ask** from **Display Last** and indicative cohort Last. The primary touch uses the current admitted native frame, selected/pinned instrument and eligible metric strings; it checks primary/display membership, instrument, venue and the book's source-session, clock, ingest ordinal and event index. Frame admission rejects older generations/frame identities, and unavailable/seeking/loading state or an in-flight terminal mutation suppresses the touch. The source-session check correctly does not compare a native evidence session to the browser session. Values are not recalculated or converted through binary floating point, and the unit comes from the native instrument's quote asset. The reviewed laptop and narrow Capture pixels show the separately labelled native bid/ask and USD price unit, not an aggregate substitute.

The production pointer repair removes normal layout feedback from document flow: a persistent polite status is visually clipped and pointer-inert, and full text resides in the existing Saved layouts disclosure. Editing retains visible rejection feedback. The retained adverse pointer trace showed the former disclosure moving Price action between pointer-down and pointer-up; the current production structure removes that geometry-changing dismissal. However, its regression was not migrated completely, as recorded below.

### T2 · Final pointer regression still asserts the removed feedback disclosure — P2

**Source-reviewed evidence:** the chart-divider/navigation browser scenario still selects `.grid-feedback`, expects an `open` attribute and a nested status after preset selection, then expects the disclosure to close after the real pointer click. The final `GridWorkspace` instead renders `.grid-feedback` as the persistent status span itself; Saved layouts is the disclosure. Those assertions cannot match the final user surface.

**Impact:** this is a final-integration acceptance gap, not evidence that the production pointer defect persists. The regression stops before proving that a preset acknowledgement leaves header/tab geometry stable and that the same real pointer click reaches Price action.

**Required closure:** migrate the assertions to the persistent status and actual Saved layouts control while retaining the before/down/up geometry comparisons, one real pointer click, visible Price toolbar and unchanged native ownership/mutation ledger. Obtain the lead's targeted actual-backend receipt on that final regression; do not remove the interaction assertions or cite the earlier focused run as its pass.

### Evidence limits and final disposition

The reviewed full-check receipt reports 2,221 Python tests and 287 frontend unit tests passed, with lint/typecheck and production build completed; the third fast receipt is green. These are existing receipts, not checks I executed. The earlier focused Chromium receipt reports nine passes on an earlier candidate and does not qualify the final pointer assertions or the added recording scenario.

The third offline native corpus reports 21 matched/theme/view captures and 23 interaction captures, eight isolated document owners and one successful native create per owner. Its manifest records no page errors, HTTP errors or unexpected network attempts; request-failure records and one response-body read error remain recorded and are not erased by that summary. I inspected the laptop Market and narrow Capture images as real user-surface evidence, not as proof of hidden polling behavior. The full Chromium log was still partial when reviewed; **no full-browser pass is claimed**.

**Disposition: T1's production repair is accepted by source review; T2 remains open pending corrected coverage and an actual targeted receipt. Overall nonrelease acceptance remains held.** No new production regression was established in the reviewed ownership, native-value or command boundary. This is not release authorization, live evidence or a waiver of the lead's final acceptance.

### Targeted closure addendum · T1 and T2

The adverse findings and their earlier dispositions above remain unchanged as the review history. I independently inspected the repaired pointer scenario and the subsequently completed targeted browser receipt; I executed no checks.

**T2 closed within the targeted scope.** The regression now addresses the toolbar's persistent polite status directly and asserts that preset acknowledgement leaves Saved layouts closed. It preserves exact header/tab/target geometry comparisons before acknowledgement and across a real pointer-down/up, checks that Price action becomes selected and its actual toolbar is visible, then explicitly opens Saved layouts to verify the full feedback text. Escape closes that disclosure and restores its summary focus. The remaining scenario still exercises keyboard resizing, captured pointer preview versus commit, persisted coupled cells, Escape cancellation without a late mouse-up commit, and the unchanged native owner/mutation ledger. The repair migrates the stale contract rather than deleting the failed interaction.

**T1 closed for the reported ordinary off-task polling defect.** The targeted receipt includes the previously reviewed offline recording scenario: visible listing, no hidden reads across the old polling cadence, and held authoritative reentry with no false empty/ownership claim. Combined with the source trace above, this supplies the missing targeted browser acceptance for that repair. It does not establish live capture, live ambiguous-Stop execution or a separate browser-background visibility exercise; those limits do not change the source-reviewed ownership contract.

The targeted actual-backend receipt reports **six passed**, including the repaired pointer/seam scenario, offline recording scenario and four lifecycle/source/terminal checks. It is a bounded receipt, not the earlier nine-case run and not a full-suite result.

**Updated disposition: T1 and T2 are closed within this independent technical review's stated scope. No concrete technical gap remains from these findings. Full-suite acceptance, any later integration changes and the overall nonrelease owner decision remain with the lead; no full-browser-suite pass or release authorization is claimed here.**

### T3 · Compact paired native charts clipped secondary quality — bounded closure

The subsequent full-browser attempt exposed a separate production regression after the T1/T2 review. The retained 1280×800 failure image visibly loses the secondary footprint quality/navigation row below its plot. The lead's failure measurement records 365px available for two tracks whose fixed floors require 192px + 8px + 192px, with zero intersection for the secondary quality row. This is an adverse user-surface finding, not merely a failing selector, and the prior T1/T2 closure did not cover it.

I independently reviewed the retained failure image, corrected image, current sizing cascade, unchanged compact-chart regression and its targeted receipt. The correction in `analytical.css` is limited to desktop, unmaximized paired native Liquidity & flow charts. It replaces the two fixed track floors with intrinsic minimum-content sizing while preserving the configured fractional split and 8px separator. Matching intrinsic minima propagate through the slots, panes and chart containers; the existing 64px chart-body minimum and quality rows remain, and the chart tile retains overflow-scroll ownership. The selectors do not alter Price, standalone Footprint, native Book/Tape, narrow layouts or maximized charts. No native metric, query or ownership logic is changed.

The corrected pixels visibly restore both quality rows, including the secondary partial/truncated warning and row-navigation controls, without concealing the bounded data. The unchanged targeted scenario still requires plots taller than 60px, quality in the viewport, no internal chart overflow and invariant plot height while settings/inspection overlays open; it also exercises maximized footprint detail against native response values. Its receipt reports **one passed**. I ran no check and did not reproduce the known failure.

**T3 disposition: closed for the demonstrated compact paired-chart defect by the scoped source repair, corrected real surface and unchanged targeted regression receipt.** This adds no full-suite pass claim and does not establish every possible saved-grid geometry. T1/T2 remain closed within their stated scope; the lead retains final integration and nonrelease acceptance.
