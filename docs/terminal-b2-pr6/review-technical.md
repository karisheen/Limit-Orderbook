# Independent technical review: telemetry and timing

## Decision and scope

**Final decision: ACCEPT / GO for bounded local owner review of the inspected telemetry, timing, controlled capture and recorded frozen-frontier behavior.** The successive re-reviews below close the original timing and evidence-completion blockers while retaining their historical negatives. This is not release/tag authorization, live-market qualification or general race/performance certification.

This is an independent, read-only review of native source, recorded HTTP/WS/DOM, PNGs and test assertions. No runtime, tests, gates, formatter, network requests or product edits were run by this reviewer. Evidence references below are artifact names within the owner-review collection, not public attachments. No venue-health, performance-distribution, release or recording-completeness acceptance is implied.

## First-bundle findings retained for provenance

### P2 — Observed: displayed upper bounds can understate the native bound

- `matrix-1/results/responsive.json` binds one DOM observation to its frame: native **46.649123 ms**, displayed **≤ 46.649 ms**. This understates the measured bound by **123 ns**. The second scale records **56.589070 ms → ≤ 56.589 ms**, an understatement of **70 ns**.
- `pane-1/results/pane-receipts.json` plus `paint-receipts.png` independently show heatmap **71.135109 ms → ≤ 71.135 ms**, understating by **109 ns**. Flow rounds upward (**70.417604 → 70.418 ms**); that instance is conservative, but does not validate nearest rounding generally.
- Initially inspected `frontend/src/integration/SystemTiming.tsx:6-10` used `toFixed(3)` for both ordinary durations and upper bounds. The subsequently observed source returns the exact native number for an upper bound. This corrects that source-level cause without changing ordinary-duration formatting.
- `frontend/src/ChartPane.tsx:222` also prefixes an upper-bound claim to `milliseconds`, which uses `toFixed(1)` in `frontend/src/format.ts:81-83`. **Source-observed risk:** the same receipt would display 71.1 ms there, below 71.135109 ms. No new runtime observation of that chart diagnostic was made.
- The inspected `frontend/e2e/system-diagnostics.spec.ts:305-320` accepted symmetric ±0.0005 ms error for a bound, thereby permitting this defect. Raw `data-ms` and expandable exact values do not repair an incorrect visible inequality.

**Required reinspection:** identify the rebuilt bundle; compare same-receipt native values against visible frame, passive-pane and chart-diagnostic bounds. Include an originally downward-rounded value, a positive sub-microsecond bound and zero/null handling. Exact native rendering or genuinely outward rounding is acceptable. Assertions must require a displayed bound not to be below its native value.

### P2 — Observed evidence limit: stopped captures are not successful lifecycle qualification

`channels-1/results/manifest.json` records ten scenes and a failed run. Its HTTP evidence contains a native 503 whose detail identifies analytical queue overflow and requires reselection for fresh history. `failures.jsonl` records the collector subsequently rejecting that boundary. This is useful native failure evidence, **not a passing collector run**. Recorded owner disposal is successful but does not change the run outcome.

`record-1/collector.log` records failure and zero captures. It supplies no frozen/ambiguous-confirmation evidence for this review. Corrected recording evidence, if later delivered, requires its own inspection; it cannot be inferred from the channels scenes.

## Native values and population arithmetic

Sources: `src/workstation/ingestion.py:135-180,499-543,645-676,769-874`; `src/workstation/runtime.py:1186-1230,1359-1382`; `frontend/src/integration/system-channels.ts:15-29,32-86`; the named channel JSONs and book/context detail PNGs.

**Observed and independently calculated:** all stage differences below use integers within one recorded observation, with matching producer and painted subscription records. Columns are successive stage durations, not percentiles or independent timers.

| Recorded scene / raw ordinal | Receive→queue exit ns | Queue exit→decode start ns | Decode ns | Validation ns | Validation→normalization ns | Normalization→publish ns | Total ns |
|---|---:|---:|---:|---:|---:|---:|---:|
| Book pipeline / 24 | 9,377,832 | 163,654 | 278,055 | 221,418 | 1,077,727 | 1,781 | **11,120,467** |
| Trades pipeline / 13 | 6,564,389 | 1,835 | 206,865 | 45,880 | 7,564 | 2,028 | **6,828,561** |
| Raw pipeline after owner loss / 300 | 67,552 | 65,285 | 185,901 | 119,145 | 3,407,961 | 3,085 | **3,848,929** |
| Independent owner after loss / 34 | 41,570,760 | 95,483 | 235,528 | 162,818 | 761,109 | 1,408 | **42,827,106** |

Evidence: `01-desktop-book-pipeline.json`, `02-desktop-trades-pipeline.json`, `07-desktop-raw-pipeline-after-owner-loss.json`, `08-desktop-independent-owner-after-loss.json`. The book detail PNG displays the first total and stage values correctly.

The first book subscription reports **8 processed raw frames**, ordinal **24**, high water **7 frames / 966 payload bytes**, current raw queue **0**, and **1 lease reference**. Those numbers are different populations, not contradictory counts. The trades subscription reports **3 processed frames**, ordinal **13**, and high water **3 / 426 bytes**. Session-global ordinals must not be treated as per-subscription counts. Primary tape happens to contain three bounded receipts here; equality with a raw-frame count does not establish equivalent populations.

The unavailable-context phone scene reports **null processing observation**, **0 processed frames**, **0 queued frames/bytes**, lifecycle **waiting_snapshot**, and **2 references**. Its PNG explicitly says no completed processing observation. This is no timing sample, not a measured zero-duration sample or healthy-feed verdict. `processingWaterfall` preserves integer strings, subtracts with `BigInt`, rejects missing/backward stamps and only converts bar geometry after subtraction. Inspected unit assertions cover oversized integers, all-zero stamps, null/missing evidence and internal backward stages; they were not run here.

After analytical loss, the affected owner reports unavailable book/analytics, queue high water **256**, overflow **1**, and current analytical depth **0**. The raw book subscription independently remains observed at ordinal **300**, processed count **266**, epoch **2**, and **2 references**. Its current reason remains a native stopped-owner reason despite live lifecycle. Preserving those raw values is more honest than rewriting them into a health verdict. The other owner's book observation remains ordinal **34**: continued availability does not prove a fresh processing sample.

The owner queue counts queued plus in-flight analytical deliveries. The raw queue measures waiting raw frames and payload bytes. They cannot be summed. Raw processing publish is stamped before downstream callbacks, not after all consumers finish. The observation has no epoch field, so the current subscription epoch cannot be assigned retroactively to the observation. Source/UI disclaimers correctly bound these claims.

## ACK versus publication and receipt

Sources: `runtime.py:988-1049,1554-1579`; `frontend/src/useTerminal.ts:211-230,275-288`; native-timing scene, responsive JSON and passive-pane receipts.

**Observed:** native-timing frames 250 and 251 carry the same latest ACK sample (**173.342891 ms**) and browser sample (**26.099999964237213 ms**), although their publication stamps advance by **21,595,439 ns**. The screenshot reflects that sample. Later `visibleText` in the same capture records **569.893 ms**, while the after-frame records **266.325026 ms**. These capture operations are not atomic; that mismatch is not evidence of arithmetic corruption. Use the explicitly bound frame/DOM observation, not arbitrary screenshot/text pairing.

**Source-observed:** frame ACK subtracts the pending acknowledged frame's backend publication stamp from backend ACK receipt time. The newly published frame only carries the latest completed result; it does not identify that result's ACK frame or generation. One cannot subtract the current frame publication stamp from that old duration to reconstruct a legitimate ACK lineage. Browser duration starts before WS JSON decode and uses browser `performance.now()` through two animation-frame opportunities. Neither path subtracts a browser clock from a backend clock.

**Observed:** passive heatmap and flow receipts have distinct view identities, matching each pane's recorded ACK request/response, and respective native bounds **71.135109 ms** and **70.417604 ms**. Browser samples are **56.19999998807907 ms** and **59.89999997615814 ms**; draw samples are **3 ms** and approximately **0.9 ms**. These are not additive stages of the raw waterfall.

**Calculated, not separately timestamped receipts:** adding each backend publication stamp to its recorded bound gives implied backend ACK receipt stamps **330275210774467 ns** and **330275214684744 ns**, respectively. This calculation remains entirely in the backend clock domain. HTTP client receipt time and GPU completion are not measured by it.

## Passive receipts, failures and stale scope

Sources: `frontend/src/useChartTelemetry.ts:20-60`, `ChartPane.tsx:85-94`, `MarketCharts.tsx:211-254`, `integration/NativeContext.tsx:37-38`, `SystemTiming.tsx`, and `pane-1/results/pane-receipts.json` / `paint-receipts.png`.

**Source-observed:** a pane logs a successful visible-paint opportunity before ACK completion. ACK rejection retains the successful paint and records an error; cancellation leaves no recorded completion rather than fabricating success. New paint aborts the older pending ACK. Owner/source/selection/generation/clock-scope identity changes fence late completion. The callback captured at paint preserves that paint's pane revision. A drawing exception clears current presentation and does not create a new successful receipt. The document retains at most one historical receipt per pane; System reads those receipts and initiates no chart query or paint loop.

The inspected render-failure test (`frontend/e2e/lifecycle.spec.ts:193-273`) asserts no ACK for a failed view, cleared freshness and later successful recovery. That is test intent, not an execution result or proof of passive-pane ACK-failure coverage. A successful old receipt remaining after a failed newer draw is consistent with the explicitly historical “LAST successful” contract, not current chart health.

**Observed:** the passive-pane PNG labels both receipts LAST, not current. The recorded System interval has zero visualization/ladder/ACK starts. Hidden-document evidence contains **11 incoming WS frames**, moving delivery **320→396**, followed by a native read at **396** before visibility restoration. This supports ongoing native delivery during that interval; it does not explain any older delivery plateau or prove all hidden-browser behavior. Saved receipts remain generation 1 while the hidden sample is generation 2. Do not promote their matching older identifiers to current-scope evidence. Full post-change DOM and injected ACK-error/abort receipts were not supplied in this artifact.

`receipts/source-cuts.json` is a separate replay population: loss cuts at deliveries **583/584** and **875/876**, followed by snapshots at **590/882** and trades at **592/884**, with epoch transitions from 1 to 2. Each channel's loss-to-post-gap receive span is **5,000,000,000 ns**. These are recorded receive-clock spans, not measured reconstruction durations, live raw processing observations or proof of recovered missing history. Matrix observations at **D169** precede these cuts; they cannot qualify their lifecycle handling. Baseline desktop/phone controls likewise establish presentation controls, not native timing equivalence across owners.

## Exact handoff

1. Reinspect a newly identified bundle's native/DOM upper bounds on all three timing surfaces, including error/null and small-value cases; inspect changed assertions for conservative semantics.
2. Keep the ten channel scenes as bounded evidence, or supply a corrected collector receipt explicitly accounting for the expected native 503 before claiming a completed run.
3. Require separate corrected recording evidence before any frozen/ambiguous-confirmation claim. For full passive lifecycle acceptance, inspect a genuine ACK failure/abort and a late old-scope completion without allowing them to overwrite a newer pane receipt.

**First-bundle disposition: HOLD.** The following re-review supersedes that timing disposition only within its explicitly observed scope.

## Final-bundle bounded re-review

Affiliation: the final asset pair is identified in `receipts/reviewed-assets.txt`. Independently inspected evidence: `matrix-2/results/responsive.json` and its desktop Timing PNG; the `pane-2` result set's `pane-receipts.json` and `paint-receipts.png`; the `ack-2` result set's `ackfault.json`; and `record-2/results/manifest.json`, desktop ambiguous JSON and System PNG. Collector source was inspected to establish WS matching and actual transport interception. No collector, runtime, test or gate was executed by this reviewer.

### Closed P2: bound understatement on the inspected surfaces

**Observed:** matrix scale 1 binds frame 30 to native/DOM **29.964138 ms**, and scale 2 binds frame 11 to **35.769574 ms**. Both visible inequalities preserve those exact numbers; `data-ms` equals the recorded frame telemetry. The collector's WS frame map is indexed by frame ID and checked against the DOM owner before saving that telemetry. This is evidence for the displayed frame's latest completed ACK pair, still not an identification of the earlier acknowledged publication. The separately captured desktop PNG shows another exact bound, **37.550521 ms**; it is not falsely joined to either later atomic sample.

**Observed:** heatmap and flow chart diagnostics visibly show **≤ 267.613632 ms** and **≤ 264.546694 ms**, respectively. Each diagnostic's view identity matches its pane receipt and actual ACK request/response. The passive-pane PNG displays the same exact bounds. Browser samples remain **208.30000001192093 ms** and **76.69999998807907 ms**; CPU draw samples remain **60.80000001192093 ms** and **1.0999999642372131 ms**. Compact draw/browser presentation is not reused to tighten an ACK bound. Milliseconds, backend publication nanoseconds, and replay/source clock identity remain distinct.

**Source-observed:** System Timing and ChartPane now render a non-null bound directly, without nearest rounding. Null stays unavailable; zero is not converted to missing. This also removes the previous rounding path for positive sub-microsecond bounds, although no new runtime sample that small was supplied. The updated `system-diagnostics.spec.ts:415-432` demands exact visible ACK text and a value no smaller than the native bound; ordinary paint-duration tolerance is separate. This reviewer did not run those assertions.

**Disposition:** the original understatement defect is closed for the inspected final source and three observed timing surfaces. Earlier bad screenshots remain valid evidence of the first bundle, not evidence against the corrected bundle.

### Bounded acceptance: real failure and obsolete completion stay unacknowledged

**Observed:** the ACK transport-abort case retains a real successful heatmap paint (**46.30000001192093 ms** receive-to-paint, **3.600000023841858 ms** draw), records a fetch failure, and leaves `upper_bound_ms` null before and after System inspection. The inspected collector aborts the actual ACK request; no fabricated successful response is supplied.

**Observed:** the obsolete-generation case obtains a genuine native success of **200.037485 ms** for the retained heatmap view, but holds delivery until after a real seek changes generation. Its historical receipt remains unchanged with **72 ms** receive-to-paint and a null bound. The collector requires a changed generation and historical-owner text before examining the unchanged receipt. Two ACK attempts are recorded across the panes; the artifact does not establish a retry of one publication.

The passive result set retains generation-1 pane receipts while its hidden interval belongs to generation 2; its native read reaches D396, and System starts no visualization/ladder/ACK requests. These are bounded observations of historical receipts, not renewed chart freshness. The held-success scenario does not paint a newer same-pane receipt before releasing the old response; it therefore closes the obsolete-generation attachment concern, not every possible same-pane concurrent-paint race.

### Recording evidence corrected in part, not completed

**Observed:** the second recording journey now supplies a genuine ambiguous-confirmation scene. Its desktop DOM and PNG retain the timeout warning even though native commit and independent readback agree on generation **2→3**, delivery **1→2**, for the same owner. That correctly avoids equating an advancing current frame with acknowledgement of the held seek response. The native source in this scene is **demo**, not recorded financial evidence.

The scene also explicitly separates current DOM publication **178**, latest browser-sent ACK **181**, and latest received publication **182**. Its ACK is paired with its own prior publication rather than the DOM frame. The native duration still lacks its own ACK identity, so this does not authorize attributing the current frame's latest bound to ACK 181. Collection itself can create unacknowledged GET publications and affect eviction/coalescence counts, as the manifest records; these are not idle-system benchmarks.

**Still open, P2 qualification completeness:** the second recording manifest remains failed at the later eligible-setup-book assertion, with no completed comparisons. This closes the earlier “no ambiguous scene supplied” limitation only. It does not establish a frozen recorded financial frontier or a completed recorded journey. The stopped first channels collector also remains a failed run, not retroactively successful.

### Remaining closure criteria

1. Closed by the controlled-completion re-review below: expected native 503 accounting, exact writer release, raw payload integrity and owner disposal. The earlier failed run remains preserved.
2. Closed by the recorded-frontier re-review below: recorded-source financial/frozen-frontier receipts, exact native comparisons and logical durable-table conservation. The earlier demo ambiguity scene remains a separate population.
3. If acceptance is to cover newer same-pane paint racing an older ACK, supply that distinct receipt sequence; the present generation-change case must not be relabeled as that scenario.

**Technical timing re-review: ACCEPT, bounded to the final observations above. Overall qualification: HOLD for the stated remaining evidence. Local owner review: GO for bounded use and reinspection. Release/tag go/no-go: NO-GO on this review alone.**

## Controlled-completion re-review

**Bounded ACCEPT:** `channels-4/results/manifest.json` records **collected**, **21 captures**, no collection failures, and both owners absent at disposal. `expectedAdverse` records one post-trigger, same-owner/generation market-data 503 for analytical overflow. Independent inspection of `http.jsonl` finds exactly one decoded HTTP error with that same native detail. This is a specifically justified adverse outcome, not blanket suppression of server errors.

**Observed and calculated:** producer and painted subscription records agree in the book/trades/after-loss scenes; the focused DOM agrees with integer subtraction. Initial book ordinal **22** has successive stage durations **19,424,061; 598,416; 1,021,831; 208,925; 1,179,206; 1,820 ns**, totaling **22,434,259 ns**. Trades ordinal **15** totals **2,224,308 ns**. After owner loss, book ordinal **300** has **106,342; 86,664; 293,682; 208,549; 3,844,661; 2,122 ns**, totaling **4,542,020 ns**, also visible in its detail PNG. No zero-duration or missing-sample substitution was needed.

The raw book high water remains **7 frames / 966 payload bytes** and processed count becomes **266**. The analytical owner independently has high water **256 deliveries**, overflow **1**, and current depth **0**. The completed capture does not repair that owner's unavailable book/analytics: the final scene still explicitly reports lost analytical history. The after-loss Timing receipt binds frame 150 to **55.40151 ms** latest ACK and **42.5 ms** browser timing, not to the raw waterfall. No market/analytical/raw queue sum is asserted.

**Recorded bytes independently inspected:** the readback command receipt reports **258 raw frames**, **266 normalized batches**, and **257 controlled supervisor inputs** at ordinals **44–300**. This reviewer decompressed the actual raw artifact and calculated its file digest and payload digests: the raw file matches its manifest commitment; all **257/257** controlled stream/ordinal payload hashes match the supervisor digest list, and all **258/258** recorded raw payloads match their internal hashes. These were read-only calculations over the small saved artifact, not a product runtime or test execution.

Normalized chronology/coverage is supported by the completed readback result and inspected `tools/pr6_controlled_feed.py:241-301`: its native reader verifies the capture, requires every expected stream/ordinal in normalized events, and checks receive ≤ process start ≤ process end ≤ publish. The reviewer did not independently decode Parquet rows. Manifest normalized row counts sum to **266**; that number is not a claim that each raw input yields exactly one normalized event.

The exact capture writer is reported released while its owner is still present; subsequent disposal independently removes both owners. Capture manifest `complete` is true with no incomplete reasons, but four owner-stopped boundaries explicitly record **continuity lost / capture not lost**. The completion PNG shows the native terminal capture state. Thus recorded controlled inputs survived this analytical-owner failure; neither complete capture nor retained raw processing establishes uninterrupted market continuity, financial recovery or exchange health.

**Updated disposition:** controlled-completion limitation closed for this synthetic native journey. Recorded financial/frozen-frontier evidence remains uninspected and therefore HOLD; the demo ambiguous scene is not a substitute. No general same-pane race acceptance is claimed. Local owner review: GO within these bounds. Release/tag decision: NO-GO on this review alone.

## Recorded-frontier completion and final disposition

**Bounded ACCEPT:** `record-4/results/manifest.json` records **collected**, **32 scenes**, two completed comparison profiles, no failures and an empty final owner registry. Its desktop and large-DPR comparison artifacts, `durable.jsonl`, frozen/later DOM, desktop/phone PNGs, timing receipt and `creates.jsonl` were independently inspected. Earlier incomplete journeys remain historical negatives; they were not rewritten as passes.

**Observed conservation:** both recorded-source profiles remain in generation 3 through the inspected D582 setup, D882 recovered-book and D884 later-trade cuts. At D882, the native book is epoch 2 with receipt ordinal 882; the paper envelope is D882 while its accounting snapshot remains **D874**, carrying `paper_frozen` and `observation_gap`. The desktop and phone PNGs visibly preserve those two frontiers and identify the comparison as ordinal, not elapsed time. At D884 the frozen financial prefix remains D874 while retained non-history trade evidence appears separately at ordinal 884. Book recovery at D882 is not relabeled as trade recovery.

Independent comparison of the supplied native snapshots finds **frozen = before inspection = after inspection = later**, for both profiles. The workflow receipt's owner and generation match the observed market frame, and its accounting clock, prefix, balances, positions, run and reasons match the frozen native snapshot. The bounded System snapshot differs from the independent wider snapshot only in `presentation` limits (**1 versus 100**); each actually contains one order and one fill, with zero omitted rows. This is not a sum over a truncated accounting population or proof of arbitrary future ledger conservation.

The three recorded logical durable-table fingerprints (archives, commands and runs) are unchanged within each before/after inspection pair. Each table has one row in the first profile and two in the later profile; the difference between profiles reflects separate setup, not a failed within-profile comparison. These are saved read-only transaction fingerprints, not a claim that file bytes or every possible database table stayed unchanged.

**Clock integrity:** the accounting source stamp is **721001001000 ns** and the recovered book receipt is **726002001000 ns**, with the same source clock. Their calculated difference is **5,001,000,000 ns**; it is a source-evidence separation, not measured reconstruction, HTTP or accounting-settlement duration. D882−D874 alone is eight delivery positions, not eight units of time. The recording Timing scene separately shows an exact **69.598361 ms** latest backend ACK bound and **43.80000001192093 ms** browser observation. Its DOM frame 107, latest sent ACK 112 and latest received frame 113 remain separate; replay observer duration is null, not a zero-cost seek.

**CREATE lifecycle/timing provenance:** inspected `tools/capture_pr6_system.mjs:163-240` starts ownership tracking at browser request admission, permits one native forwarding request, observes physical native headers/body with `node:http`, decodes ownership before browser forwarding, and separately records browser decoding. Recorded-source desktop creation reaches native headers at **2994.838 ms**, native body completion at **2995.404 ms**, native owner decoding at **2996.176 ms**, and browser body decoding at **3028.574 ms**, all relative to its collector request origin. The corresponding later profile records **3425.744 / 3426.246 / 3427.255 / 3463.093 ms**. These are instrumented single observations, not percentiles; they neither diagnose earlier failures nor convert buffered browser response timing into physical native headers. All four decoded owners are accounted for in cleanup.

The inspected `contracts.md` and `decision.md` preserve the same source, queue, ACK, book/trade and financial boundaries: no live Paper read, no automatic repair, no reconstructed elapsed time from delivery deltas, and no claim that a completed capture heals analytical loss. No discrepancy requiring a product change was found within this reinspection.

**Final technical decision: ACCEPT. Local owner-review go/no-go: GO, limited to the inspected final bundle and recorded scenarios.** No remaining blocker in this assigned technical scope. Preserve the original negative evidence, non-atomic capture caveat, instrumented-GET counter effects, synthetic-source limits and lack of a general same-pane race claim. **Release/tag go/no-go: not authorized by this review; NO-GO without the separate owner/release decision.** No gates, tests, formatters, network requests or product runtime were run by this reviewer.

## Bounded test-oracle re-review

**Disposition: ACCEPT the inspected fixture/oracle corrections; not a retrospective pass of the first full gate.** The first Chromium log records **167 passed, 2 failed, 3 skipped**. This reviewer inspected its failure-scope receipt, the original archived test source/network trace, current test source, and the focused three-test log and Flow/Liquidity traces. No test or command was executed.

### Proven attribution defect versus unresolved stream replacement

The original Flow 320px trace contains a generation-2, 32-row recenter request for **84000010000–90000010000 ns**. Its exact request ends with `net::ERR_ABORTED`. After owner replacement, a different owner's generation-1, 32-row automatic recenter returns **0–3000000000 ns**. The original archived predicate selected only visualization endpoint, POST, row count and `recenter: true`; it did not bind owner, generation, request start or frozen time bounds. Its final assertion compared that later owner's start **0** with the original frozen start **84000010000**.

**Observed conclusion:** the cross-owner response attribution is a test-oracle defect. **Unresolved:** why the original native stream/owner was replaced. That lifecycle interruption was real; the corrected oracle does not establish its cause, repair it, waive it or make the original aborted request successful. The old failed trace remains adverse evidence. No timeout extension, retry or product recovery change is justified by this attribution correction.

### Corrected oracle and focused receipt

Current `frontend/e2e/pane-accessibility.spec.ts:25-53,120-150` first binds seek to the original owner/generation, then binds explicit recenter to a newly observed request, the intended pane's row count and frozen bounds. Owner/generation mismatch fails explicitly rather than being silently skipped. The response is obtained from that exact request, and abortion/incomplete response fails. Native instrument/clock/generation and the actual painted view must match. Request timing is checked against the action boundary. Frozen time, focus, keyboard reachability and later zoom/paint assertions remain required.

**Focused trace observations:** Flow 320px's explicit 32-row recenter preserves **84000010000–90000010000 ns** within generation 2; Liquidity 1280px's explicit 128-row recenter preserves **1000000000–90000010000 ns** within generation 2. Each returns HTTP 200 for the same owner and is followed by a successful exact `data-painted-view-id` assertion for that response. The Flow trace separately retains an aborted earlier 128-row automatic query; it is not the explicit 32-row request and is not promoted to success. These are two distinct request populations, not a general abort waiver.

The other original failure waited for `.telemetry` while the corresponding System scope was not mounted on the active page. `frontend/e2e/lifecycle.spec.ts:427-492` now navigates to System and checks its visible owner/generation/source attributes, plus native registry absence of the obsolete owner and presence of the replacement. It retains the no-replacement-delete check and adds an exact mutation list. The original receipt already records the obsolete DELETE; the missing off-page locator is not evidence that deletion failed.

The focused log records **3 passed**, including late-session disposal, Flow 320px and Liquidity 1280px; its cleanup receipt contains no remaining sessions. This supports the corrected oracles and the observed focused paths only. The replacement complete gate was still running when this re-review was requested; no complete-gate success is asserted here.

**Owner-review decision remains bounded GO / ACCEPT.** The original stream-replacement cause remains unknown and retained, not retrospectively dismissed. Release/tag acceptance still requires the separate owner's decision and completed gate disposition; this focused re-review supplies neither a waiver nor release authorization.

## Final toolbar-oracle disposition

**Bounded ACCEPT of the final fixture; no complete final-gate pass asserted.** Independently read `full-2-failure-scope.json`, the second full-run log and saved 1920px Flow trace, the current accessibility test, and the final `focused-toolbar` log/trace. The second complete run records **168 passed, 1 failed, 3 skipped**; both previously failing scenarios passed in that run. Its remaining failure is the unchanged **45,000 ms overall test deadline** at the zoom-request wait.

The failed 1920px trace retains one owner and generation 2 after seek. Its explicit 32-row recenter returns HTTP 200 with the correct **84000010000–90000010000 ns** bounds; this is not a recurrence of the earlier cross-owner attribution defect. The recorded zoom wait/click begins only about **0.55 seconds** before context closure at the overall deadline. No successfully completed zoom request is established by that failed run. The deadline failure remains adverse evidence; neither its underlying scheduling cost nor a product zoom defect is proven solely by that boundary.

Comparing the archived failed fixture with the current source shows only toolbar-hit-check batching and keyboard traversal accounting changes. The batched helper still checks each selected control's pane/viewport bounds and actual `elementFromPoint` center hit, requires all three named selects exactly once, rejects an empty control set, and separately scrolls/checks controls that are vertically outside the shared observation. Offscreen controls are not accepted as usable. Keyboard traversal still sends real keys and must reach the requested focus; its candidate count now comes from visible enabled local controls rather than repeated page-wide work. Owner/request/clock bounds, response-abortion failure, exact paint matching, zoom and Inspector assertions remain. No deadline increase, request retry, assertion waiver or product mutation appears in this inspected fixture delta.

**Final focused evidence:** all **14 pane-accessibility scenarios passed**, including 1920px Flow, with no remaining sessions in cleanup. The saved 1920px trace's archived source exactly matches the inspected final fixture. Its same-owner generation-2 recenter preserves **84000010000–90000010000 ns**; the actual zoom request and HTTP 200 response use **84600010000–89400010000 ns**, reducing the source-time span from **6,000,000,000 ns** to **4,800,000,000 ns**. Both native responses are followed by successful exact painted-view assertions. These are source-axis spans, not browser latency measurements.

**Local owner-review disposition remains GO / ACCEPT within the recorded scope.** Preserve both full-run failures and the earlier unexplained stream replacement. A focused 14-case pass does not replace a complete final-fixture gate or establish general accessibility/performance reliability. Release/tag disposition remains separate and is not authorized here. No gate, test, command, formatter or product runtime was executed by this reviewer.
