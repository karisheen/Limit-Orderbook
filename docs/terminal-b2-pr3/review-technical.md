# PR3 independent technical and quantitative review

## Disposition

**Changes required; not approved for merge.** The corrected native DTO oracle is useful bounded evidence, but it does not validate the candidate renderer or display studies. The retained candidate dense collection failed in every requested run, and four focused analytical browser cases failed. Three source defects remain actionable below. One removed-capability finding was corrected after the initial review snapshot, but it remains recorded and requires a new qualifying receipt.

This review is independent of the visual review. It inspected the production source owners, the retained quantitative receipts and the retained candidate/browser receipts. It did not run a service, test, build, lint, formatter, network connection or operational action.

## Evidence boundary

- Baseline authority is `718afbc4` and the population is deterministic, test-only, synthetic, offline evidence. It is not exchange history, execution evidence, live readiness or a deployment validator.
- No opaque session/source/view identifiers or private locations are published here. Receipt names below identify retained evidence classes, not operator paths.
- A passing scalar fixture cannot overrule a source/lifecycle/rendering defect. Conversely, a failed collector assertion is not automatically a production defect; collector races are separated from candidate defects below.
- Original failures remain part of this review even where the working tree was subsequently corrected.

## Trace of actual owners and boundaries

| Surface | Producer and admission | Display/inspection owner | Review result |
|---|---|---|---|
| Price action | `/candles`; observed session trades on receive UTC or explicit venue history on exchange UTC | `PriceChart` / Lightweight Charts | The new `AppliedReadout` binds the compact exact readout to data actually applied to the current query identity. Original OHLCV strings remain in titles and lazy exact tables. Venue history remains visibly non-prefix evidence. No financial-authority substitution found. |
| Resting / Executed / native metrics | `/visualization`; selected primary, generation, source identity, clock/scope and admitted native history | `ChartPane` → `MarketCharts` → `MarketRenderer` | Requested response, synchronous draw and two-frame presented identity remain distinct. Identity/error/resize/draw failure clears presentation before another view is accepted. Native mode, crop and units come from the drawn tuple. |
| Same-grid observed-price overlay | Eligible `column.candle.close` values already in the drawn `VisualGrid` | `observedPriceAdmission`, `observedBucketClose`, `MarketRenderer` | No second query, interpolation or carry-forward. Exact selected metadata, generation, primary, quantity unit, receive-clock contract, admitted clock bounds and visible row bounds are checked independently. Forming/out-of-bounds/nonrepresentable closes are refused. Candidate on/off/refusal evidence is still incomplete because the dense run failed. |
| Display footprint | Native market-data drain → `NativeMarketBridge` → `DisplayStudies` | `FootprintChart` / shared canvas scheduler | Explicitly remains a Number-valued display projection with rounded rows and global candle interval. `drawnRef` snapshots visible geometry/values only after draw; canvas failure clears selection. Unknown volume remains separate and exact-native claims are deferred to Native footprint. |
| Native footprint/profile/CVD/OFI | Native grid footprint/profile/metric DTOs | Existing primary/secondary `ChartPane` and `MarketRenderer` | Floor bins, rolling CVD and event OFI remain distinct from display rounded rows, display running CVD and OBI. Exact inspector retains original strings, metric formula/window/reasons and historical sample reference. |
| Native DOM/tape | `/ladder` and `frame.analytics.tape` for the exact selected primary | One `DepthLadder` and one native `Tape`, moved by stable `PlacedSurface` containers | Ownership is not duplicated, but fixed-menu geometry currently blocks pointer access in the retained focused browser receipt; see T1. |
| Layout, persistence and commands | Existing workspace v2, UI envelope v3 and command catalog | `Terminal`, `GridWorkspace`, `NativeChartArea` | All `PresentationView` variants reach the chart request consumer. View requests are identity-consumed and acknowledged; no new backend command is emitted. Destination navigation itself does not select a source, seek replay or apply a layout. A chart-removed side-choice branch is inconsistent; see T2. |

### Cross-boundary dispatch check

The new `resting`, `executed` and `native-footprint` presentation values cross `navigation/commands.ts` into `Terminal.onCommand`, `viewRequest`, and `NativeChartArea.selectView`. Each has an explicit mapping to the existing `orderflow` owner and initial mode; `native-footprint` is explicitly routed to the secondary flow pane. No new variant is silently discarded. Preset/layout requests still route to their existing controls rather than applying an operation from directory text.

## Findings

### T1 — P1 — Keep the fixed DOM settings panel pointer-reachable

**Status: unresolved.**

`DepthLadder.positionSettings` gives the fixed menu the full visual-viewport height and, when the menu fits neither above nor below its summary, clamps that full-height rectangle back into the viewport. The rectangle can therefore cover its own `Settings` summary and can extend beneath the fixed session band. In the retained focused browser receipt, three separate cases timed out because a native spread `<dd>` intercepted the pointer intended for the settings summary, or the session band intercepted the nested Scope & provenance summary. This blocks exact ladder evidence, precision verification and instrument-cutover verification through ordinary pointer controls.

**Reproduce:** open Native book, open **Settings**, expand **Scope & provenance**, then try to close the outer Settings disclosure by pointer at constrained plot height; repeat after the side surface is reparented and the session band is visible. The intended summary is visible but another element receives the click.

**Affected source:** `frontend/src/DepthLadder.tsx:61-68`.

**Required correction:** constrain the menu to an actually free region that excludes its trigger and fixed session band, or layer it as a true overlay above those obstructions. Preserve internal scrolling, nested Escape behavior and focus restoration. Do not solve this with forced test clicks or by bypassing public controls.

### T2 — P2 — Honor the displayed Native side choice when the chart cell is absent

**Status: unresolved.**

For a fresh/unchosen workspace, `nativeSides` is true, so the header combobox displays **Native book & tape**. If the chart cell is removed, `placedSides` nevertheless requires `sideChoice === "native"`; the default `null` does not qualify. Book/Tape grid cells then render the display projections while the control still says Native. Because the select already shows Native, selecting the same value may not produce the state transition needed to set the override. This is a source/scope mislabel, not merely layout styling.

**Reproduce:** start with absent `nativeView`, remove the Chart cell while retaining Book and Tape, and do not change the Side evidence control. The control reports Native while `OrderBookPanel`/`TimeAndSales` remain mounted instead of the exact primary `DepthLadder`/native `Tape`.

**Affected source:** `frontend/src/orderflow/components/Terminal.tsx:60,76`.

**Required correction:** derive placement from the same effective side choice shown by the combobox, or display the truthful fallback when no explicit no-chart choice exists. Keep chart-view commands unavailable when the chart cell is absent; do not silently recreate the chart.

### T3 — P2 — Commit pointer-down selection when a linked cursor already exists

**Status: unresolved.**

`MarketCharts` gives the parent `linkedCursor` precedence over its local click selection. Pointer-down records only local `selection`; it does not publish that exact hit through `onCrosshair`. With a non-null linked cursor—such as an explicit DOM pin—a touch/stylus pointer-down that has no preceding hover move leaves the old linked value authoritative, so the exact readout and inspector do not select the touched native row/time. Keyboard selects do publish both states, making pointer and keyboard behavior inconsistent.

**Reproduce:** pin an exact DOM price with cursor linking enabled, then touch a different native chart cell without a prior pointer-move event. The pointer-down selection is stored but masked by the existing linked cursor.

**Affected source:** `frontend/src/MarketCharts.tsx:101,291-295`.

**Required correction:** publish the pointer-down hit through the existing cursor callback, or give an explicit current-chart selection deterministic precedence while it is valid for the drawn identity. Preserve source/generation clearing and do not clamp an offscreen linked price into a row.

### T4 — P2 — Preserve footprint quote/print overlays without crossing figures

**Status: corrected after initial review; post-correction evidence pending.**

The initial candidate made `MarketRenderer.overlays` return immediately for `footprint`, silently disabling the established `showQuotes` and `showTrades` capabilities in Native footprint. That was a removed capability, not an acceptable way to satisfy the non-obscuring-figures requirement.

The current working tree restores quote/print rendering in footprint mode and clears only bounded overlay rectangles over exact labels/compact marks. It also exposes the protected-label count and explains that hidden stroke portions are not zero/absence. This is the right source-level direction. The original finding remains recorded because the retained dense receipt predates the correction; a successful dense/unknown/one-sided paint is still required before disposition can become accepted.

## Quantitative challenge

### Preserved initial failures and bounded correction

The first oracle is correctly retained as a failure: **9 disagreements across 154,090 comparisons**.

1. One denomination expectation compared the Hyperliquid collateral ticker with its token-qualified native asset identity. Quote, collateral identity, collateral ticker and BTC base are distinct fields; treating the ticker as the identity was an oracle defect.
2. Eight snapshot-flow expectations comprised four wrong eligibility gates and four invented transition sums (`0.482`, `0.506`, `0.072`, `0.482`). Hyperliquid replacement snapshots renew continuity; the native result is ineligible/null with `book_window_warming`. Accumulating transitions across replacement snapshots was an oracle defect.

The corrected receipt performs **155,853 comparisons across 20 sequential admissions with zero native DTO discrepancies**. It adds adapter/book/fixture pins, raw-kind/continuity checks, keeps Coinbase positive event-OFI cases, and separately checks collateral identity/ticker/token/network/contract. The changed comparison count is therefore expected; the initial failure was not overwritten or weakened into a pass.

### Concrete reconciliation against native producers

- Coinbase at the primary cut retains 540 admitted prints and 16 one-minute receive-time candles. The first retained bar is O/H/L/C `59961/59977/59939/59947`, volume `0.117 BTC`; the forming final bar is `60019/60034/60019/60034`, volume `0.072 BTC`.
- Retained display input totals are buy/sell/unknown `0.900/0.900/0.900 BTC`, total `2.700 BTC`, known-side delta `0.000 BTC`, exact notional `161986.05900 USD`, and exact VWAP `59994.836666… USD/BTC`.
- Native step-10 bins use half-open floors: prices `60032/60033/60034` are in `[60030,60040)`, contributing buy/sell/unknown `0.007/0.009/0.002 BTC`; an exact `60040` belongs to the next row. This is not the display study’s nearest-10 rounding.
- Native rolling 60-second CVD at the primary cut is `-0.006 BTC`; display retained-session running CVD is `0.000 BTC`. The values differ because their populations/windows differ, not because one should replace the other.
- Coinbase event OFI is eligible at `+0.506 BTC` in the retained baseline DTO; Hyperliquid snapshot flow remains unavailable. OBI remains a separate dimensionless depth calculation.
- The display oracle expects POC `59990`, value area `59970–60020`, volume `2.70`, VWAP `59994.8`, delta `0`, and 540 trades under the display engine’s nearest-positive-10 and 70% adjacent-expansion rules. The retained text receipt confirms these labels only for the baseline capture, not the candidate.

### Admission and missing-data strength

The corrected sequence exercises, for each of two instruments, empty → pre-gap → book gap → trade gap → recovered book without trades → first recovered prints → primary cut → full prefix → backward rewind → empty. It proves that book and trade eligibility are independent, gap retirement removes old trade history, recovery does not manufacture prints, and rewinds do not retain future bars.

It does **not** prove every possible prefix, every venue, live resilience, full depth, rapid delivery, lost-capture handling, or renderer correctness. A complete file may contain an explicit source gap; `complete=true` is not continuous market coverage.

### Clock and independence limits

- All 1,728 trades differ between receive and exchange timestamps, but **zero** cross a one-minute bucket boundary between those clocks. Exact timestamp references are checked, yet this population cannot detect a receive/exchange substitution solely from changed 1m OHLCV membership. A dedicated boundary-negative population remains required for that claim.
- The oracle independently aggregates Decimals and does not import production aggregation arithmetic, but it shares verified storage decoding through `RecordingReader`. The 155,853 values are correlated field/row/gate comparisons, not independent experiments.
- The native baseline grid uses step 1, 128 rows and 36 columns; the oracle’s separate step-10 request and the display nearest-10 profile are different populations. Agreement within one must not be advertised as cross-surface parity.

## Candidate receipt integrity

### Retained dense collection failure

The initial dense candidate collection is a failure and must stay visible:

- **4/4 requested viewport/DPR runs failed** the paint-identity assertion.
- The manifest retained **26 captures**, but they are partial failure artifacts, not a qualifying packet.
- The failure was a collector race: readiness matched one successful native view, then the normal polling owner presented a newer successful view while the collector separately stabilized pixels. Pairing the earlier ID with the later pixel sample was invalid. It does not, by itself, prove that the application painted a foreign DTO.
- The run also retained aborted requests, unreadable cached response bodies and startup/stale-generation HTTP conflicts. The collector’s own pass policy rejects HTTP errors, so none may be silently omitted from a corrected verdict. Expected cancellation must be explicitly classified and fenced; genuine current-generation conflicts remain failures.

The collector source has since been changed to sample public identity, controls and pixels in one synchronous DOM task and then match that exact view to its retained response. Screenshot boundary tokens are separately recorded and are not represented as an atomic screenshot/GPU claim. **No corrected completed dense receipt was available to this review**, so the correction is not yet evidence of a pass.

### Focused browser receipt

The retained focused analytical run reports **10 passed / 4 failed**. The failures are material:

- Three cases were blocked by the DOM settings/session-band pointer interception described in T1.
- One native-footprint paint assertion followed the most recent response rather than the response matching the currently painted ID; that assertion has the same moving-poll race class as the dense collector and is not evidence of future-prefix leakage by itself.

Tests that passed support reversible default recommendations, same-value explicit Price selection, legacy preference restoration, denied-storage in-memory behavior, and safe four-lens/directory handoff. They do not close the failed side, exact measurement, precision or identity-cutover cases.

## Acceptance matrix

| Area | Current disposition |
|---|---|
| Native Decimal DTO reconciliation | **Pass, bounded** — corrected oracle only; initial nine failures retained. |
| Raw/normalized replay parity at the qualified cut | **Pass, bounded** — same cursor/book/state at that cut; not all cuts. |
| Candidate Price OHLCV source | **Observed in failed packet** — exact first/last bars match the oracle, but the packet as a whole is not qualifying. |
| Candidate display POC/VA/VWAP/delta parity | **Pending** — only baseline labels are retained; no accepted candidate comparison. |
| Resting/Executed/Footprint successful-paint identity | **Pending** — initial collector race fixed in source, no corrected receipt. |
| Same-grid overlay compatible and refusal states | **Pending** — source admission is bounded correctly; accepted candidate journey absent. |
| Exact pointer/keyboard selection | **Blocked** — T1 and T3. |
| Frozen/hidden owner retention and failed draw/ACK clearing | **Source path credible; receipt incomplete** — native clear/failure fences and display canvas failure reset are present, but focused acceptance failed. |
| DOM/tape stable placement and accessibility | **Blocked** — T1 and T2. |
| Navigation performs no operational action | **Pass, bounded source/browser evidence** — presentation variants route to existing owners; no source/seek/layout operation from destination navigation. |
| Removed capabilities | **Correction pending evidence** — footprint quote/print overlays restored after initial review; verify all toggles/modes after correction. |

## Required corrections and lead-run gates

1. Fix T1, T2 and T3 in production source.
2. Retain the initial dense and focused failure receipts unchanged.
3. Run the corrected dense collector once against the corrected candidate and require all requested runs to finish with one native owner per document, no unclassified current-generation HTTP errors, exact response-to-painted-ID matching, and complete captures for Price, Resting, Executed, display Footprint and Native footprint.
4. Compare candidate visible display labels against the independent POC/VA/VWAP/delta expectations at the same admitted primary/cut/interval/grouping. Do not reuse the baseline text as candidate evidence.
5. Exercise compatible overlay On/Off and at least one independent refusal reason, with the exact drawn identity and point count. Do not accept a checked control as proof of compatibility.
6. Re-run the four failed focused cases after the menu/selection fixes, including pointer and keyboard routes, reparenting, hidden/frozen return, failed draw clearing, instrument cutover and backward prefix.
7. Add a receive-versus-exchange bucket-boundary negative before claiming the UI cannot confuse the two 1m clocks.

## Final acceptance addendum

**Not issued.** A final addendum may be appended only after the corrections above and retained lead-run receipts are available. Until then, PR3 remains technically unapproved even though the corrected native DTO oracle passes its bounded synthetic population.

---

## Bounded correction addendum

This addendum records later source corrections and lead-run receipts without deleting or weakening any adverse result above. It is **not final acceptance**: the replacement full Chromium receipt was not yet available, while the retained full-browser gate still reports 122 passed, 17 failed and 3 skipped.

### Finding dispositions after correction

| Finding | Bounded disposition | Evidence and remaining limit |
|---|---|---|
| T1 — fixed DOM settings panel obstructs its controls | **Source-corrected; full-browser confirmation pending** | Placement now measures the actual task-stage/visual-viewport intersection, chooses the side with more free space, caps the menu to that side, scrolls there, and schedules a post-placement frame. The completed dense journey reached native book/tape, exact provenance and inspector controls without the original self-overlap failure. The old full-browser receipt is not superseded until its replacement completes. |
| T2 — Native side label disagrees when Chart is absent | **Corrected in source and focused browser case** | The effective control value now derives from confirmed single-primary scope and actual available side cells; native inspection/closed side settings expose a truthful disabled/fallback state. The focused case for fresh recommended native sides after Chart removal passed and confirmed directory commands do not recreate the Chart. |
| T3 — linked cursor masks direct touch selection | **Corrected in source and focused browser case** | Pointer-down now cancels queued hover, publishes the exact drawn hit through the existing cursor owner, and retains touch/pen selection across pointer leave while cancellation still clears it. The no-hover linked-DOM-pin case passed. |
| T4 — footprint quote/print capabilities removed | **Source-corrected, but still awaiting replacement full-browser proof** | Footprint rendering again executes native quote/print overlays and masks only bounded label/compact-mark rectangles. The retained full-browser gate still contains a failed footprint overlay-pixel assertion, while the completed dense journey did not explicitly enable those secondary Footprint toggles. Do not lift this finding from source inspection or screenshots alone. |

### Corrected dense candidate receipt

The corrected dense collection completed all four requested viewport/DPR documents with one native owner in each, **225 retained captures**, no collector/product failure, no page error, no HTTP error and no network-policy violation. It retains request cancellations rather than hiding them; one DPR run also retained one response-body read failure. The artifact therefore supports bounded presentation conclusions but is described as **collected**, not as an exhaustive traffic or full-suite pass.

Material observations:

- The candidate display at the qualified cut now reports the independent expected values: H/L `60,054.0 / 59,939.0`, VWAP `59,994.8`, POC `59,990.0`, VA `59,970.0–60,020.0`, volume `2.70`, notional `162.0K USD`, delta `0`, and 540 trades. The footer independently identifies rounded row 10, global 1m, recorded/gapped partial coverage and 70% VA. This closes the earlier **candidate display comparison pending** item for this one population/cut/configuration only.
- The same-grid observed-price overlay was captured Off and then **Compatible with 35 disconnected eligible closes** at the qualified cut. This proves the compatible route, not every refusal reason.
- Price, Resting, Executed, display Footprint and Native footprint were captured under both Graphite and Paper at 1920×1080, 1280×800, 390×844 and DPR2. Exact native inspector journeys include open/close focus return, keyboard time movement, pointer width changes and narrow horizontal keyboard reachability.
- Executed Profile records the unadjusted entry before operator changes and an explicit **Fit quantity** action. The fitted ceiling is owned by the admitted profile population and retained intentionally across later same-document presentation; Paper is not misrepresented as a new default sample.
- Frozen native views retain the same painted identity while hidden; the visible sibling continues its own query/presentation. Inspector open/resize earns current backing/draw geometry for the held view without inventing a second ACK. The receipt explicitly treats the existing ACK as belonging to the held view, not as GPU completion or a new resize acknowledgement.
- When Price or a native pane is hidden, its own candle/visualization work pauses; document-level display `market-data` and catalog polling continue by design. In System, both native charts and Price are hidden and no chart/candle request is observed, while the display producer continues draining. This is query-versus-render ownership evidence, not a claim that all document work stops.
- Gap/recovery captures at D583, D584, D590, D592 and D0 preserve actual unavailable/partial/recovered states; the collector recorded no read-only query starts inside the observed mutation request-to-response-header intervals. Earlier in-flight requests remain explicitly uncertain rather than being declared absent.
- Native side evidence is labelled selected-primary-only and is gated by a confirmed single-primary display scope. It is not represented as the display cohort or an aggregate substitute.

### Clock-negative repair

The original dense population still has zero receive/exchange one-minute bucket crossings; that limitation remains in the quantitative report. Separate test-only negatives now exist at both authorities:

- Native candle aggregation places three trades into two receive-time minutes even though all three exchange timestamps remain in the first minute, then proves highwater/frontier fencing excludes a later future-prefix print.
- The display bridge uses the same boundary shape and proves receive-time candle/profile/session/CVD membership, while an advertised highwater or advanced frontier cannot synthesize the future trade.

The retained focused native boundary check passed, and the frontend unit receipt containing the bridge case is part of the 315/315 unit pass. These tests close the specific code-path negative; they do not retroactively add such a crossing to the dense capture or make the two implementations statistically independent.

### Other bounded lead-run outcomes

- Frontend unit receipt: **315 passed, 0 failed**.
- Production build/typecheck receipt: completed; only the recorded chunk-size warning remains.
- Focused receive/exchange boundary receipt: **1 passed**.
- Sparse production collection: completed with **21 images** and one native owner per each of eight documents.
- Core-study receipts expose actual CVD, Volume Z and Volatility DOM/canvas fields at laptop geometry and actual narrow OBI theme/DPR pixels. They are bounded observations, not a substitute for the failed full-browser gate.

### Full-browser hold

The retained full Chromium run is still a failure: **122 passed, 17 failed, 3 skipped**. Its failures include analytical recommendations/side/precision cases, narrow OBI re-entry, lifecycle and source-refresh cases, pane accessibility, primary-book coverage, laptop study geometry, task navigation, shell integration, proposal-risk evidence, keyboard shortcuts, and footprint overlays. Some are known stale-race or pre-correction outcomes, but no independent review may reclassify all 17 without the replacement receipt.

Accordingly:

- Native Decimal reconciliation and the corrected dense/sparse presentation collections are **accepted only within their stated synthetic populations and controls**.
- T1–T3 are **bounded source/focused-evidence corrections**, not a full-regression approval.
- T4 and overall merge approval remain **held** pending the new full Chromium result and explicit disposition of every retained failure/skip.
- No conclusion is inferred from opening screenshots, the initial dense failure, or the 122/17/3 gate alone.

### Focused T4 and regression update

A later targeted Chromium receipt ran six previously affected cases: **5 passed, 1 failed**.

- **T4 is now source- and focused-browser-corrected.** The compact-chart case passed with an eligible regrouped native quote overlay, trade overlay Off/On ink checks, transparent protection rectangles over footprint numbers, retained exact strings, and unchanged chart-size assertions. This lifts T4 as an isolated defect while preserving its original adverse finding and the earlier failed full-suite observation.
- Both missing-primary cases passed: Single book did not substitute peer depth when the primary was missing or ineligible.
- Workspace shortcut isolation and the shared reference-study/native-chart owner case passed.
- The sole targeted residual is the balanced-laptop CVD **1m** radio: keyboard focus reaches it and focus-visible is present, but its right edge is not readable within the 1280×800 resting layout. That geometry issue is under correction.

Overall approval remains held. A 5/6 targeted receipt does not supersede the retained 122/17/3 full Chromium failure; the replacement full Chromium receipt and disposition of the CVD right-edge defect are still required.

## Final bounded technical/quantitative disposition

**Disposition: approved for merge within the reviewed offline synthetic PR3 scope.** This supersedes the earlier overall hold but does not erase any initial finding, failed receipt, collector race or evidence limitation recorded above.

### Final correction and regression evidence

The replacement full Chromium gate completed on the same sanctioned offline server with one worker and zero retries: **139 passed, 0 failed, 3 skipped** in 16.3 minutes. The three skips are the repository’s original live/network-only cases; they are not converted into passes and are outside this no-network review.

The immediately preceding full run is retained as **138 passed, 1 failed, 3 skipped**. Its sole failure came from a new test that inferred the native request row count from a displayed Profile expectation instead of matching the successful painted ID to the returned native grid’s actual row count and acknowledged crop. The corrected assertion now:

1. samples painted and drawn IDs in one DOM observation;
2. decodes only responses fenced to the current session/generation;
3. matches the exact returned view ID, generation and instrument;
4. compares request rows, response rows and the drawn crop independently; and
5. retains body-read failures rather than substituting another response.

That corrected case passed once in isolation and then in the complete third Chromium run. This is a test-integrity repair, not a relaxation of production scope or a retry-hidden product failure.

Final offline receipts report:

- **2,222 Python tests passed** with the recorded warning and no failure;
- **315 frontend unit tests passed**, 0 failed and 0 skipped;
- production typecheck/build completed, retaining the non-blocking bundle-size warning;
- the laptop CVD **1m** control now passes the exact keyboard-focus/right-edge hit-test;
- compact Footprint quote/trade overlays, missing-primary refusal, pane/query lifecycle, exact shortcuts, all six themes, narrow layouts, DPR changes, independent freezes, generation replacement and overlapping chart ACK ownership pass in the final full browser gate.

### Final exact-detail evidence

The final supplementary exact-detail capture uses the original qualified D1672 synthetic admission and expands the native inspector to its true 640 CSS-pixel maximum. Its independently selected native footprint row exposes all four columns at once:

- price `60005`;
- sell `0.004 BTC`;
- buy `0.002 BTC`;
- unknown `0.006 BTC`.

The proof records a 640-pixel inspector, a 621-pixel exact table row/header region, and all four values wholly inside their measured cells. The supplementary crop is additive gallery evidence; it does not replace or relabel the original dense capture, and the earlier partial crop remains explicitly superseded rather than deleted.

### Final finding table

| Finding | Final status |
|---|---|
| T1 fixed DOM settings obstruction | **Resolved.** Stage-bounded placement and scrolling pass the final accessibility/browser paths. |
| T2 chart-absent Native side mismatch | **Resolved.** Truthful selected-primary gating and chart-removal behavior pass. |
| T3 linked cursor masks direct touch | **Resolved.** No-hover touch selection publishes the exact drawn hit and passes. |
| T4 removed/obscuring footprint overlays | **Resolved.** Eligible quote/trade toggles paint, exact number rectangles remain transparent/protected, and original exact strings/geometry pass. |
| CVD 1m laptop right-edge control | **Resolved after targeted failure.** Exact keyboard-focus/readability case and full gate pass. |
| Candidate display POC/VA/VWAP/delta comparison | **Resolved for the single qualified D1672 configuration.** Values match the independent expected labels; no broader market claim. |
| Receive/exchange 1m confusion negative | **Resolved at native and bridge unit boundaries.** The dense capture itself still has zero cross-minute examples. |

### Preserved adverse history

The final approval does not rewrite these receipts:

- the first quantitative oracle failed 9 of 154,090 comparisons;
- the corrected oracle passed 155,853 correlated comparisons after bounded oracle repairs;
- the first dense candidate collection failed all four runs because its collector paired a prior paint ID with later stable pixels;
- the first focused browser receipt passed 10 and failed 4;
- the first full Chromium gate passed 122, failed 17 and skipped 3;
- the next full gate passed 138, failed 1 and skipped 3 before the row/crop assertion was corrected;
- targeted T4 passed 5 of 6 while the CVD right-edge defect remained, before that defect was fixed.

These are retained diagnostic history, not current failures and not grounds to claim that the final pass occurred on the first attempt.

### Approval boundary

This approval covers the reviewed PR3 source and the qualified deterministic offline populations: exact native/display ownership, source/clock/prefix fences, quantitative examples, renderer/inspector behavior, side placement, persistence/commands, frozen/hidden lifecycle and no-action navigation.

It does **not** claim:

- Ubuntu or other unobserved platform parity;
- live feeds, external venue history, streaming-only candidates or network launch behavior;
- exchange correctness, executable liquidity, order routing or financial performance;
- GPU completion, FPS, one-way latency or production capacity;
- deployment, release, operations or PR4 authorization;
- exhaustive venue/prefix/population coverage beyond the stated synthetic receipts.

Within those limits, no unresolved technical or quantitative blocker remains for PR3 merge.
