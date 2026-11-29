# PR2 independent visual review

## Scope and evidence

Source-reviewed actual candidate pixels from the offline synthetic session at the pinned delivery, using the fresh-browser-context captures and interaction manifest in `candidate-1`; compared against the matched `baseline` captures and the approved B2 market, microstructure, expanded-rail, and 390 px references. All six destinations, collapsed/expanded navigation, function directory, workflow inspector, source inspector, themes, price/footprint/liquidity views, order book, imbalance, tape, session band, and scrolled 390 px states were inspected.

**LOCAL-ONLY omitted diagnostic:** this worker surface did not expose a managed-browser control, so I could not open and close an additional independent tab. No source switch or seek was performed. The supplied candidate manifest does establish fresh contexts, no interaction-time session recreation, no operational mutation, a fixed source/cursor, successful palette dismissal, and zero document-level horizontal overflow. A repaired render needs a separate visual pass.

## Findings

### 1. P1 — Preserve the market identity and price readout at 1280 px

**Observed.** At 1280×800, the BTC/USD and Coinbase controls break onto two lines while their boxes remain narrow, and the right side of the market readout is silently clipped after the session H/L value. The manifest reports zero page-level horizontal overflow, so the omitted data is not recoverable by scrolling. At 390 px the same strip ends mid-value after `Session H/L`, while the approved 390 reference keeps its compact market identity and readout coherent.

**Impact.** A supported desktop size loses visible market context and the most important current-market evidence. The wrapping also adds accidental vertical emphasis to selector chrome while the actual price remains a small inline token.

**Action.** Add a deliberate compact state before 1280 px: keep symbol and venue on one line, prioritize last/bid/ask and integrity, and move lower-priority settlement/session statistics into a second wrapping row or an explicit disclosure rather than clipping them.

**LOCAL-ONLY evidence:** `after-dark-dull-1280x800-dpr1-price.jpg`, `after-dark-dull-390x844-dpr1-market-narrow-entry.jpg`, approved `market-390.jpg`.

### 2. P1 — Keep all six destinations discoverable when the narrow rail expands

**Observed.** The 390 px collapsed navigation fits six compact labels plus a partially clipped Expand affordance. Expanding it replaces that with full labels, but only Market, Microstructure, and Capture & Replay fit in the viewport; Simulation, Research, System, and the collapse affordance are offscreen with no visible continuation cue or scrollbar. Selection itself is good: the current destination has a border/background treatment and does not rely on color.

**Impact.** Expansion—the state intended to clarify labels—makes half of the primary destinations and the reversal control visually undiscoverable unless the user guesses that the rail can be horizontally swiped.

**Action.** At 390 px, make expanded navigation a two-row/sheet menu that visibly contains all six destinations and Collapse, or retain the compact six-item rail and expose labels through a separate menu. Do not leave primary destinations beyond an unmarked horizontal edge.

**LOCAL-ONLY evidence:** `after-dark-dull-390x844-dpr1-rail-narrow-expanded.jpg`, `after-dark-dull-390x844-dpr1-market-narrow-entry.jpg`, approved `rail-expanded.jpg`.

### 3. P1 — Stop clipping inspector evidence on the 390 px workflow table

**Observed.** In the open 390 px Core analytics inspector, the fixed table columns force `USD/BTC` to break as `USD /BT C`, cut the `Quality / provenance` heading, and crop row values such as `Available` at the right edge. The page again has no horizontal overflow, so the missing provenance cannot be reached. The desktop inspector does not have this failure.

**Impact.** The narrow workflow view hides the quality/provenance evidence that qualifies the displayed best bid/ask and makes units unnecessarily difficult to read.

**Action.** Replace the narrow table with stacked metric cards or a two-column definition list below the mobile breakpoint; keep value, complete unit, and complete provenance together without character-level wrapping.

**LOCAL-ONLY evidence:** `after-dark-dull-390x844-dpr1-inspector-narrow-open.jpg`, desktop `after-dark-dull-1920x1080-dpr1-inspector-open.jpg`.

### 4. P2 — Restore price hierarchy on market entry

**Observed.** On the candidate desktop entry, Last is a 12 px inline value among selectors and session statistics; bid and ask are absent from the command strip. The actual chart is dominated by empty plot area for this sparse two-bucket source. In both approved dense references, Bid, Ask, and Last are grouped prominently next to the instrument, and the selected price/readout has stronger hierarchy. The baseline had the same sparse data, but PR2 moved more command chrome above it without creating a stronger price focal point.

**Impact.** The first visual scan lands on Edit layout/preset/theme controls rather than the current market. Sparse or bounded data makes this worse because the plot cannot provide the missing hierarchy.

**Action.** Promote a stable bid/ask/last cluster beside instrument identity at every desktop width, with tabular numerals and semantic bid/ask treatment; demote layout/theme controls to secondary visual weight. Preserve the cluster even when the source contains only bounded depth or sparse candles.

**LOCAL-ONLY evidence:** `after-dark-dull-1920x1080-dpr1-market-entry.jpg`, approved `market-dense-1920.jpg` and `micro-dense-1920.jpg`.

### 5. P2 — Reduce first-screen chrome on 390 px Market

**Observed.** The candidate 390 px entry spends roughly the first half of the viewport on three rows of global commands, task navigation, two selector rows, market metadata/readout, and two tab rows before the useful plot. The approved 390 composition is denser and gives the market visualization more immediate dominance. The candidate also shows a persistent layout-applied toast over the lower chart/footer area on initial entry.

**Impact.** The primary market task requires substantial scrolling before book and tape and presents less decision-relevant data above the fold than the approved mobile direction.

**Action.** Collapse layout/preset/inspector controls behind one mobile command affordance, combine market selectors/readout into a compact band, and avoid showing a non-actionable preset toast on fresh entry unless a user action in that document caused it.

**LOCAL-ONLY evidence:** `after-dark-dull-390x844-dpr1-market-narrow-entry.jpg`, `after-dark-dull-390x844-dpr1-market-narrow-after-scroll.jpg`, approved `market-390.jpg`.

### 6. P2 — Give sparse full-page tasks an intentional desktop measure

**Observed.** Capture & Replay, Research, and System render their content as thin rows across almost the full 1920 px width and then leave most of the canvas empty. Long explanatory lines span very wide measures; the available width does not create clearer grouping or stronger hierarchy. Simulation uses the width but becomes a dense wall of 11–12 px text and form fields.

**Impact.** These destinations read as exposed implementation panels rather than deliberate task workspaces, and their long line lengths reduce scanning legibility despite abundant space.

**Action.** Use a bounded readable content column plus task-specific cards/summary rail for sparse destinations; for Simulation, group the first action and run setup into clear sections with a larger base text size rather than stretching every field across the viewport.

**LOCAL-ONLY evidence:** `after-dark-dull-1920x1080-dpr1-capture-eligibility.jpg`, `after-dark-dull-1920x1080-dpr1-research-first-read.jpg`, `after-dark-dull-1920x1080-dpr1-system-scopes.jpg`, `after-dark-dull-1920x1080-dpr1-simulation-first-read.jpg`.

## What held up

- Desktop collapsed and expanded rail widths are close to the approved geometry, and selected state has a clear non-color border/background cue.
- Function directory is polished on desktop and 390 px: modal containment, dimming, result hierarchy, keyboard hints, and dismissal are clear.
- All six task entries show task-specific first content without changing source or cursor; Capture & Replay correctly explains ineligibility, Research states its offline boundary, and System exposes diagnostics.
- The source inspector is readable and explicit about synthetic provenance. When the body is scrolled, the session band/footer continue to expose synthetic source, observed-book state, paused state, and coverage gap.
- Order book semantics are symmetric and explicit: asks above, bids below, spread centered, imbalance adjacent, tape side coloring consistent, and bounded-depth status visible.
- All six themes render coherently. Measured sampled text contrast passes; Graphite/Paper remain closest to the approved neutral direction. The one sampled low-contrast telemetry border was not rendered in the sampled state and is not treated as a finding.
- Market surfaces use desktop width well at 1440–3840 px, and the 2× capture remains sharp. Footprint and liquidity views retain their controls and evidence.

## Coverage bounds

Matched matrix inspected: 1280×800, 1440×900, 1536×900, 1920×1080, 2560×1440, 3840×2160, 390×844, and 1440×900 at DPR 2; Graphite and Paper matched across the matrix, with Midnight, Daylight, Forest, and Neon at 1440×900. The six task/rail/palette/source/inspector interaction sequence was available only at 1920×1080 and 390×844; task-specific interaction renders are therefore **bounded** at intermediate widths, and no claim is made for task-page behavior there.

## Independent repaired-production addendum — candidate 3

The original adverse findings above are preserved verbatim as the rejected-candidate record. This addendum supersedes their current disposition, not their historical observations. It reviews **candidate 3 only**. The subsequently proposed wide-screen scope-row refinement is **not approved by this review**; it requires fresh pixels.

### Evidence and independent actions

I opened the actual JPEG images, not just their manifest: repaired Graphite 1280 desktop; 1920 Market, Capture & Replay, Research, Simulation and System; 390 Market entry, expanded rail, Microstructure/Core inspector and searched palette. I compared the baseline 1920 market and rejected compact-desktop/mobile entry/Core images, plus the approved sparse and dense 1920 market, 390 market and expanded-rail references. These are representative native image decodes, not a repeat of the original full matrix.

The video reader could not decode the supplied film because its media-probe dependency was absent. I instead opened that same film directly in a separate disposable browser tab. Native playback decoded successfully; I inspected the desktop Core inspector at approximately 13 seconds and the returned Market at approximately 48 seconds. This is sampled playback evidence, not a claim to have inspected every frame.

I also opened a **new disposable tab against the repaired production server**, using the requested synthetic-source launch. The independent document settled at a paused early delivery, with Footprint and a one-hour interval; it was not the corpus's pinned mid-session Price-action state. I did not seek to manufacture a match. I used the actual task buttons to visit all six destinations, expanded and collapsed the 390 rail, opened and closed Session stats and Scope / units, used the Core table's own horizontal and vertical scrolling, opened its quality and nested evidence disclosures, searched the function directory for `price`, and dismissed it with Escape. At 1920 I read the full-task surfaces, opened all-provider diagnostics and the source/instrument disclosure. Both tabs I opened were closed. No source/instrument selection, replay operation, native mutation, state injection, implementation edit, test, gate or publication was performed.

### Six-finding reassessment

1. **Market identity/readout — original P1 resolved in the inspected repair.** At 1280, BTC/USD and Coinbase are each on one line. Primary Bid/Ask are explicit, with USD price beside them; Display Last is separately labeled. Session H/L and secondary statistics are no longer a clipped continuation of the command strip. In the independent UI, Session stats opened a readable two-column panel at 390, including complete H/L, VWAP, POC, volume, delta and rate fields; unavailable statistics were shown as unavailable rather than cut off. Scope / units opened a readable local disclosure with native primary, price unit, settlement and quantity unit.

2. **Expanded narrow rail — original P1 resolved.** The repaired 390 image and my own expansion both showed all six full destination labels in a two-column arrangement and a visible Collapse control. I collapsed it successfully back to the compact rail. The selected destination retained its border/background cue. No horizontal navigation hunt was required.

3. **Core units/provenance — original P1 information-loss claim resolved, with a remaining discoverability limitation.** The repaired initial 390 capture still cuts the Unit column at the viewport edge and leaves Quality / provenance offscreen. That image alone is not proof of lost data. In the actual UI I found a 374-pixel-wide local scrolling region containing an approximately 887-pixel-wide table. A horizontal wheel gesture moved that region, while the document stayed 390 pixels wide. At an intermediate offset I visually read the complete unbroken `USD/BTC`; at the right edge I read the full Quality / provenance heading and Available controls. Opening the first row exposed receive time, formula and exact-instrument provenance. Local vertical scrolling reached “Window, quality and reproducible references”; opening it exposed the actual structured observation/window/quality/reference evidence, not merely an availability badge.

   This corrects the original inference that zero document overflow makes the missing columns unreachable. The repair is a locally scrollable table, **not** the originally suggested stacked-card design. Its visible initial viewport still lacks an obvious horizontal continuation instruction; the accessible region name does explain scrolling. Metric/value and rightmost provenance cannot all remain in view together at 390. I treat that as a non-blocking usability limitation, not continuing P1 data loss.

4. **Price hierarchy — original P2 materially resolved.** The 1280 and 1920 market images now have a stable colored, heavier Bid/Ask pair beside instrument identity, with bold Display Last underneath. This supplies a price focal point even when the plot is nearly empty. The labels also avoid falsely equating display Last with the native primary quotes: the Scope disclosure explicitly says they are distinct observations. This is not dense-prototype equivalence. The corpus genuinely has sparse two-bucket price data and bounded retained depth; neither more candles nor a richer book should be fabricated to resemble the design. The approved sparse reference also makes the identity/quote cluster carry hierarchy when data is limited.

5. **390 first-screen chrome — original P2 materially resolved, not literal implementation of the proposed remedy.** The rejected entry had three global command rows and a persistent layout-applied toast. The repaired entry has two command rows, a coherent compact quote band, and no such toast; the independent fresh document likewise showed none. In the matched Price-action images, the plot begins around 350 pixels rather than around 420. The approved 390 plot begins at roughly the same vertical neighborhood as the repair, although its denser candles make the visualization feel much stronger. Layout/preset controls remain visible rather than being folded behind one mobile command. Book/tape still require task-local navigation or scrolling; I do not call their below-fold position alone a regression or equate sparse chart ink with excess chrome.

6. **Sparse task measure — original P2 materially resolved at 1920.** Research and Simulation now occupy a bounded column rather than stretching across the whole desktop. Capture and System retain broad background panels, but their explanatory text has a readable bounded measure and clear section breaks. Simulation separates the simulated-entry section from the explicit new-run/fork section and starting-balance setup. My task visits showed the same grouping and the explicit offline/simulation/ineligible-capture boundaries. The pages remain utilitarian and text-dense, with considerable unused desktop space; they do not attain the prototype's richer composition. The specific excessive line-length/undifferentiated full-width failure is no longer present in these inspected states.

### Scope clarity, disposition and limits

System visibly distinguishes selected-market evidence from **all-provider availability**. I opened the latter and read its explicit warning that provider unavailability does not establish failure of the selected book/trade stream. It also distinguishes transport/render timing from market-data freshness. The source disclosure explicitly identified synthetic, in-memory provenance separately from recording ownership and distinguished retained observations from freshness guarantees. These labels are useful qualifications; this visual review does not certify the underlying financial or feed semantics.

**Local disposition: candidate 3 is acceptable for the six original visual findings in the inspected states; no original P1 blocker remains.** Residual concerns are the Core table's visually weak horizontal-scroll cue, small/dense task typography and sparse-versus-design compositional distance. They remain visible limitations, not hidden claims of prototype parity. Palette containment, selected-result hierarchy and Escape dismissal held up at 390.

This is not final acceptance of a later build or the announced wide-screen scope-row delta. The independent session was intentionally not cursor-matched; only the supplied captures provide the matched sparse-data comparison. I did not repeat all themes, DPRs, intermediate task widths or every nested evidence field. No acceptance gate or automated check was run, and no raw local identifiers or private evidence locations are reproduced in this addendum.

## Final bounded visual disposition — candidate 4

I independently opened the final Graphite JPEGs at 1920×1080, 1280×800, 1440×900 and 390×844, plus the final 390 expanded rail and Core inspector images. This is a review of the final pixels, not an inference from capture/check success.

**The previously excluded wide-row refinement is accepted.** At 1920, instrument/venue, Primary Bid/Ask, Display Last, Session stats, market/interval controls and closed Scope / units now occupy one coherent band. The price plot begins near native-image y=144, rather than paying for the former second scope/readout row. The quotes remain prominent and complete. Display Last remains explicitly distinguished from Primary Bid/Ask, although there is still substantial horizontal separation between them; this is not the tightly grouped prototype arrangement.

The final 1280 and 1440 images retain the deliberate two-line compact layout without reintroducing split instrument/venue labels or clipped market statistics. The 390 image retains the compact quote band, readable disclosure affordances and absence of the initial preset toast. Its plot starts around y=362: slightly lower than candidate 3, but still materially above the rejected entry. The final expanded rail still visibly contains all six destinations and Collapse. The initial Core viewport still shows the previously documented local-table continuation limitation; this delta does not claim to replace that table with stacked cards.

I opened another new disposable tab against the final production server at 1920. Through the real controls I opened Session stats and Scope / units together, read their fully rendered statistics and source/unit qualifications, then closed both and confirmed the single-row state returned. At 390 I opened and closed Scope / units and read the complete distinction between display and native observations, native primary, price unit, settlement and quantity unit. I closed only my own tab. The session remained the fresh early paused synthetic state; I performed no replay/source/instrument operation or injected state.

**Final product disposition: locally acceptable within this review's scope, including the final wide-row delta.** No new visual blocker appeared in these final desktop/laptop/narrow states. The six original findings retain the candidate-3 dispositions above; remaining limitations remain explicit: weak visual discoverability of the Core horizontal scroll, dense task typography, and compositional differences from the richer prototype. The earlier independent local-scroll/provenance investigation was on candidate 3 and was not repeated in this delta pass. I did not rerun the full interaction/theme matrix, review every final video frame, certify financial semantics or run any acceptance gate. This bounded visual disposition does not substitute for the lead's final acceptance.

## Final paired-chart quality-strip delta

I opened the raw failed and corrected 1280×800 production PNGs at the same early paused delivery. In the failed Liquidity & flow view, the lower Footprint plot runs directly into the Cumulative Delta/Volume Z-Score row: its quality/footer strip is not visible. In the corrected image, that strip is visibly restored above those studies, including UTC date, row range/count, BTC units, up/down row controls, **Partial · truncated**, synthetic-source lag and residency. The upper Heatmap footer remains visible, and both plot/control areas, the book and tape remain present. The smaller Footprint plot honestly exposes its truncation rather than hiding the qualification.

**Disposition: accept this paired-chart quality-strip correction for the demonstrated laptop state.** The supplied minimum-height diagnosis is consistent with the pixel difference; I did not independently audit the CSS or derive its dimensions. This closes the observed missing-footer presentation failure without changing the earlier six-finding or wide-row verdicts. Final local acceptance remains bounded by the previously recorded limitations and coverage: this delta pass inspected the paired PNGs only, did not repeat interactions or other viewport sizes, and ran no gate.
