# PR3 independent product and visual review

## Disposition

**Withhold visual approval for PR3.** The acquired production frames establish a
strong Price and Resting direction, but the default Executed presentation is not
usable at any reviewed size, Paper retains a dark narrow-side canvas, and the
Footprint overlays collide. In addition, four collector paint-identity races
prevented a complete, stable Exact measurement / inspector corpus. The design
references cannot close missing production evidence.

This is a product/visual review of the offline, test-only synthetic population at
D1672/1744. It is not a numerical reconciliation, native-feed test, physical
monitor assessment, assistive-technology audit, or approval of live/external
venue behavior.

## Evidence boundary

I decoded the actual candidate PNGs, rather than treating manifest or DOM text as
a pixel pass:

- 1920×1080/DPR1: acquired Price (001), Resting (002), Executed (003), and
  display Footprint (004). The subsequent 005 image is an actual frame, but it is
  the failure frame from a changing paint identity and is not acceptance evidence.
- 1280×800/DPR1: acquired Price (006) and Resting (007). Image 008 is the
  race-failure frame and does not qualify the later state.
- 390×844/DPR1: acquired Graphite Price, scrolled native book and tape, Resting,
  Executed, display Footprint, native Footprint, and Paper Price/book/tape
  (009–018). Image 019 is the race-failure frame.
- 1920×1080/DPR2: acquired Graphite Price, Resting, Executed, display Footprint,
  native Footprint, and Paper Price (020–025). Image 026 is the race-failure
  frame.

All four run failures report the same class of error: the native paint identity
changed during the bounded sample. Therefore the manifest's overall result is
failed even though the earlier named images are real and reviewable. No stable
candidate image was acquired for an open Exact measurement / Exact data and
quality inspector. The incomplete sequence also leaves 1280 Executed/Footprint,
1920/DPR1 Paper, and the later planned states unqualified.

For comparison I decoded `fresh-micro-drawer-before.webp`,
`baseline-dense-market.jpg`, and the approved B.2 footprint, Paper, narrow, 4K,
and workflow renders. I also inspected the approved keyboard selection,
keyboard resize, inspector, source-pixel, narrow reachability, unknown/zero, gap,
and interaction receipts. Those are interaction and visual targets only; they
are authored design evidence on a different population and are not candidate
outcomes.

No repaired corpus or later pixels were supplied for this review. They are
explicitly unreviewed. A final addendum belongs after a separate repaired corpus
is delivered and decoded; it must not silently replace the findings below.

## What works in the acquired candidate

- **The primary hierarchy is credible in Price and Resting.** At 1920 the chart
  starts near the top of the work area and remains the dominant object while the
  native book, imbalance, and tape stay simultaneously visible. At 1280 the
  command area wraps, but the chart still receives a useful 904 px-wide field
  and the side evidence remains adjacent. This avoids the old B.2 failure where
  a secondary study displaced the primary plot.
- **The candidate improves the populated baseline's evidence coherence.** The
  baseline image visibly said `Touch unavailable` while showing a populated
  separate display book. The candidate's native side reports bid 60031, ask
  60035, spread 4 USD / 400 ticks, and marks the touch rows. Price, quantity,
  quote, and side are textual rather than color-only.
- **Graphite uses color economically.** Jade and rose are attached to market
  evidence; neutral controls and panel rules do not compete with it. Resting
  clearly separates bid/ask bands and hatches unavailable history. The desktop
  and DPR2 images have the same composition rather than a DPR-specific reflow.
- **State and scope labels survive the dense scene.** Price says Latest and
  Active bar; Resting and native Footprint expose exact time/price readouts;
  partial/truncated state is amber and textual. Tape writes `buy`, `sell`, and
  `unknown`. Native Footprint keeps SELL, BUY, and `?` separate, while display
  Footprint states that exact zero is neutral and unknown is included in total.
  No reviewed frame visually turns unknown into zero.
- **Narrow reachability is demonstrated, with limits.** The document has no
  page-level horizontal overflow. Separate actual 390 px captures reach Price,
  book, and tape by vertical scrolling in both Graphite and Paper. The tape keeps
  UTC, price USD, size BTC, side, and Synthetic provenance visible. This proves
  reachability in the captured scroll states, not touch ergonomics or sticky-
  control behavior under arbitrary interaction.
- **Paper's main Price field is coherent.** The 390/DPR1 and 1920/DPR2 Price
  canvases use the light surface, retain bid/ask distinction, and preserve the
  same exact/partial hierarchy as Graphite.

## Findings

### P1 — Make the default Executed profile occupy a useful analytical field

In acquired images 003, 013, and 022, the initial Executed lens selects Profile
but paints nearly all volume into a thin cluster at the far left of a mostly
empty plot. At 1920 the useful marks consume only a small fraction of the 1384 px
canvas; at 390 they collapse to a few pixels and the five BTC-axis labels run
into one another. The problem reproduces at DPR1, DPR2, desktop, and narrow, so
it is not image downscaling. The exact strip proves that data exists, but the
primary lens cannot support shape comparison, selection, or touch targeting.
This is materially below the approved Executed reference, where the executed
field is the dominant readable object.

**Repair / acceptance:** entering Executed at D1672 must produce a legible
profile without a preparatory precision gesture. Fit the visible returned
profile range (or select an equivalent useful existing scale) while preserving
native values and the declared partial/truncated state. At 1920, 1280, and 390,
nonzero bars must occupy enough width to compare, distinct price rows must be
selectable, and axis labels must not collide. Recheck Graphite at DPR1/DPR2 and
keyboard/touch selection at 390.

### P1 — Recollect a race-stable Exact measurement and inspector corpus

Each of the four viewport runs stopped after a paint identity changed during the
bounded sample. Consequently there is no qualified candidate frame for the open
Exact measurement drawer or Exact data / quality inspector. This blocks review
of the core PR3 promise: original strings, selected versus current admission,
row crop, partial/gap provenance, pointer and keyboard width resize, close/focus
return, and non-obscuring chart selection. The approved B.2 inspector and
keyboard receipts demonstrate the intended behavior only; they cannot certify
production pixels. The failure frames remain on record and must not be renamed
as successful captures.

**Repair / acceptance:** collect in fresh isolated documents only after one
successful drawn identity remains stable through the bounded sample and the
presentation acknowledgement. Supply open, keyboard-resized, pointer-resized,
and closed inspector frames at 1920/DPR1, 1280/DPR1, 390/DPR1, and
1920/DPR2, in Graphite and Paper where planned. Each receipt must bind the
visible marks to the same paint identity, show full original strings and units,
keep current admission separate from the selected historical sample, show a
visible keyboard focus state, and return focus on close. Any repeat race remains
a failure, not a retry-hidden pass.

### P2 — Repaint the narrow Paper imbalance canvas with Paper tokens

The actual Paper narrow book capture 017 initially leaves the Book Imbalance
plot as a large Graphite-black rectangle while its panel, controls, labels, and
tables have switched to Paper. Capture 018, taken 92 ms later after further
scroll/repaint, shows the same canvas repainted to the Paper background. This
qualifies the defect as a real stale transition rather than a persistent Paper
state: users can briefly see a field that looks disabled or missing until a later
paint repairs it.

**Repair / acceptance:** after Graphite → Paper at 390 px, the imbalance canvas
background, grid, and labels must use Paper chart tokens on its next visible
paint, without stale Graphite pixels. Verify the reverse theme change and a DPR
change as well; hidden/paused side evidence must invalidate and repaint when it
becomes visible.

### P2 — Prevent Footprint axis and overlay labels from colliding

In display Footprint images 004, 014, and 023, the retained-profile POC/value-area
labels around 59,994.8 and 59,990.0 occupy the same right-axis region. On narrow
the purple badge and neighboring value visibly overwrite one another; the
collision remains at desktop and DPR2. This is exactly where the user needs to
distinguish the selected/current price from VWAP and retained-profile levels,
so color alone is not a sufficient recovery path.

**Repair / acceptance:** use collision-aware placement for selected price, VWAP,
POC/value-area, and axis ticks. Preserve each exact value and semantic marker;
o badge or leader may cover another value or a selected cell. Demonstrate the
close-level D1672 case at 1920, 1280, 390, and DPR2, including keyboard-selected
rows.

### P2 — Expose narrow horizontal controls and exact readout scrolling

The 390 px Price captures have no document-wide horizontal overflow, but several
internal rows are already scrolled or clipped: `Venue history` enters as a tail
at the left edge, `OI & funding` is cut at the right, the secondary route ends at
`Native bo…`, and the Latest OHLCV readout shows only its leading values. The DOM
labels the readout “scroll horizontally for all values,” but the pixels provide
no edge cue, scrollbar, step control, or wrap indication. A keyboard-focused
control can be brought into view, yet a touch user cannot tell that more controls
or exact values exist.

**Repair / acceptance:** keep the active lens and current exact value visible and
add an unambiguous, theme-consistent affordance for every horizontally scrollable
control/readout row (or wrap without changing reading order). At initial load and
after focusing Fit/Latest, both hidden directions must be discoverable. Verify
swipe, keyboard traversal, focus visibility, and the ability to reach the final
OHLCV value at 390 px without page-level horizontal overflow.

## Geometry, workflow, and accessibility boundary

The desktop and laptop composition is denser than the approved B.2 specimen
because production retains its lower studies, source controls, layout controls,
and native side owners. That additional ink is justified by retained capability;
it does not recreate the specimen's decorative dashboard. Price and Resting
remain dominant. Display Footprint is dense but still exposes its instrument,
projection, units, partial/gapped state, legend, and measurement entry. Native
Footprint is reviewable at 390 and DPR2 only; its 1920/DPR1 failure frame is not a
qualified desktop disposition.

The fresh pre-change Micro drawer confirms the old workflow panel could consume
most of the lower viewport. The acquired PR3 analytical frames keep Workflow
inspector closed and the plot dominant, which is a positive default. They do not
prove open-drawer geometry, resize, close, focus return, or non-obscuring marks;
those remain inside the missing inspector acceptance above. The approved
workflow render is not evidence that PR3 Paper/Research/Simulation pixels passed.

Semantic labels and textual redundancy are present in the inspected receipts,
and narrow book/tape are reachable. No assistive-technology session, reduced-
motion check, forced-colors check, physical touch session, or current production
keyboard-selection journey was supplied. The approved B.2 keyboard interactions
remain references, not inherited passes.

## Final decision boundary

Approval requires all P1 items closed and fresh pixels for the P2 repairs. The
repaired packet must retain the original four race outcomes and the original
images, identify which later images are new, and keep populations/viewports/DPRs
matched. Until that separate corpus is reviewed, later Paper, inspector,
workflow, and interaction pixels are explicitly withheld rather than inferred.

## Final repaired-corpus addendum

### Addendum evidence boundary

The original veto and findings above remain the record of the first corpus. This
addendum does not rewrite those observations. It independently reviews the later
repaired dense corpus: **225 actual candidate PNG/DOM pairs in four isolated
documents** (1920×1080/DPR1, 1280×800/DPR1, 390×844/DPR1, and
1920×1080/DPR2), Graphite and Paper, on the same D1672/1744 synthetic recording.
All four runs are recorded as collected, and the manifest has zero
collector/run failures and zero HTTP-status errors. Screenshot-boundary tokens
were unchanged for **207 of 225** frames. The other 18 retained changed tokens
during normal polling; those frames are not atomic screenshot/view-identity
proof. The strict frozen inspector captures separately require the same held
published/drawn view across their boundaries, and none of those checks failed.

That is narrower than “no network failures”: the manifest also retains 174
`net::ERR_ABORTED` request entries, and a separate final-bundle measurement
retains one unreadable `/market-data` response body that was not used for
matching. This visual review does not infer their cause or convert them into
successful responses. The complete corpus nevertheless has no repeat of the
first collector's paint-identity assertion failures. Reported gate counts are
not used as pixel evidence here.

I decoded representative source-resolution images from every viewport/DPR, both
themes, all four lenses, default and operated profile scales, display/native
Footprint, open/resized/closed inspectors, narrow keyboard scrolling, narrow
book/tape and theme re-entry, current versus historical Price, native touch/latest
print, and the explicit 30-second native detail window. I also checked the
corresponding actual readouts rather than inferring behavior from image names.
The canonical B.2 and sparse references remain comparison targets, not inherited
candidate passes.

### Original finding dispositions

#### P1 Executed profile — closed

The repaired corpus separates three states that the original corpus did not:

- On first Executed entry, before operator adjustment, **Fit quantity** is already
  active and visibly labelled with a held 0.013 BTC ceiling. The nonzero profile
  occupies most of the useful horizontal range at 1920/DPR1, 1280, 390, and
  1920/DPR2 in Graphite and Paper.
- The later operated state explicitly says **Manual · held · cap 0.01 BTC · ≥ cap
  saturates**; it is not presented as automatic scaling and does not change the
  separate fixed Resting contrast.
- **Fit quantity** restores the 0.013 BTC fitted ceiling. At 390 the 0, 0.0065,
  and 0.013 BTC ticks remain separated and the bars remain selectable rather than
  collapsing into the former few-pixel strip.

Thus the original blank-field veto was a real property of those old pixels, but
it is not present in the repaired on-entry or explicit-refit production pixels.
The repair meets the requested default, manual-cap, and reversible-fit boundary.

#### P1 Exact measurement / inspector corpus — closed

The repaired corpus supplies open, historical-selection, keyboard-right,
keyboard-left, pointer-resized, and closed-focus-return states for Resting and
native Footprint, Graphite and Paper, at all four viewport/DPR documents.

The decoded desktop/laptop images keep marks visible beside—not underneath—the
inspector. The width separator has a visible focus state and reports a bounded
current value; keyboard and pointer operations produce distinct widths. The
inspector identifies the drawn mode, exact selected bucket/row/price and crop,
original receive/exchange times, instrument and units, while explicitly stating
that current D1672 admission is not the historical sample reference. Native
Footprint's occupied sample keeps sell 0.004, buy 0.002, and unknown 0.006 BTC
separate; absent rows say **No observation** rather than zero. Close removes the
panel and returns focus to the visible chart-control route that opened it.

At 390 the inspector becomes a narrow adjacent pane instead of covering the
marks. Its exact table exposes a keyboard-focusable horizontal region labelled
for full values; the source pixels show the focused table edge and the closed
state restores the complete plot. A supplementary final-bundle photograph uses
a genuine keyboard End action to expand the inspector to 640 CSS px; the decoded
lossless crop exposes all headers and the complete occupied row: 60005 USD,
sell 0.004, buy 0.002, unknown 0.006 BTC. This is compact and austere, but it is
an honest narrow presentation rather than clipped desktop content. The strict
frozen inspector captures retain their held published/drawn identity through
open, resize, selection, and close.

#### P2 Paper imbalance theme transition — closed

The initial 017 stale Graphite canvas remains valid historical evidence; 018
showed the later Paper repaint. The repaired corpus now exercises the transition
explicitly. Graphite visible paint is dark, Paper visible paint is light, and
offscreen → re-enter sequences repaint correctly after Graphite reversal and
Paper return. The decoded re-entry frames show matching canvas, grid, labels,
panel, and table surfaces rather than a later accidental scroll repair. No stale
Paper/Graphite canvas remains in the reviewed current states.

#### P2 Footprint label collision — closed

Display Footprint now reserves a right-side **Axis key** for protected labels.
Desktop, laptop, narrow, DPR2, Graphite, and Paper images keep LAST, SELECTED,
VWAP, POC, VAL, and VAH in separate stacked boxes; the corresponding rounded
axis ticks no longer compete for those pixels. Keyboard selection adds SELECTED
without covering LAST or the retained-profile values. The legend reports how
many labels are in the key, and the display measurement preserves sell, buy,
delta, total, and unknown values textually. Delta and Volume remain separately
keyboard-reachable at 390. No reviewed close-level case has the old 59,994.8 /
59,990.0 overwrite.

#### P2 narrow horizontal discoverability — closed

The repaired 390 Price rows add persistent, labelled **← Scroll** and
**Scroll →** buttons at both ends of the viewport-controls row and the exact
candle readout. Keyboard focus on Latest is visible; advancing to the final
viewport control reveals OI & funding and Polling without page overflow; advancing
the exact readout reaches close 60034, volume 0.072 BTC, and Active bar. The
right-scroll button itself receives a visible focus ring. The same behavior and
contrast are present in Paper. Together with the unchanged zero document-level
horizontal overflow and the actual scrolled book/tape frames, this closes the
keyboard/touch discoverability veto.

### Additional product/visual observations

- **Native detail is correctly bounded.** The default latest native Footprint is
  sparse because it is a short window, not because data is painted as zero. The
  explicit, separately labelled 30-second / 5-second window shows six occupied
  time columns. Its exact inspector and in-viewport table distinguish observed
  sell/buy/unknown values from **No observation**, retain BTC/USD and partial /
  truncated labels, and keep current admission separate from the selected
  historical sample.
- **Touch and latest remain simultaneous.** The side book names bid 60031, ask
  60035 and spread 4 USD / 400 ticks; the tape states the latest retained print
  time, price 60034 USD, 0.002 BTC, and unknown side while older chart selection
  remains historical. Opening the pinned print shows source, synthetic
  provenance, units, and timestamps without changing the chart selection.
- **Laptop hierarchy is bounded but useful.** At 1280, Price/Resting/Footprint and
  their studies remain visible with current native side evidence. The open
  inspector reduces the plot but does not overlay it, and pointer resize changes
  that allocation. The sidecar necessarily exposes fewer depth rows and truncates
  some secondary prose, but current touch, exact units, latest print, partial
  state, and the inspector route remain readable. This is a nonblocking density
  tradeoff, not a missing primary action.
- **DPR2 and Paper are real states, not scaled Graphite claims.** Source-resolution
  Paper/DPR2 profile, Footprint, inspector, and focus-return images carry the
  same hierarchy and label separation as DPR1. This review does not promote DPR2
  screenshots to physical-monitor acuity testing.
- **The keyboard-only CVD header repair is consistent with the visual boundary.**
  I reviewed the final unchanged balanced-laptop case record: keyboard focus
  scrolls the overflowing local CVD header far enough to keep the `1m` control
  fully visible and hit-testable while preserving the original minimum plot and
  native-owner assertions. I agree that the earlier right-edge focus defect is
  closed. This is targeted keyboard-geometry evidence, not a recapture of every
  dense scene.

### Remaining nonblockers and limits

No P1/P2 product/visual veto remains in the repaired Graphite/Paper dense corpus.
The narrow inspector and 1280 sidecar are intentionally dense and rely on
explicit scrolling/disclosure; future usability testing may prefer more generous
space, but the reviewed exact values and controls are reachable and do not
collide. The recorded aborted requests remain an evidence caveat, not a visual
finding or an inferred application failure.

This addendum does not approve the four unreviewed production themes, a physical
4K desk, assistive technology, sustained touch use, live/external venue history,
numerical reconciliation, latency, or operational workflows. The 30-second
native detail is an explicit separate window and must not be cited as the default
latest view. Sparse baseline and dense recording are still different populations.

### Final visual disposition

**Approve the repaired PR3 product/visual direction for the reviewed Graphite and
Paper analytical surfaces at 1920×1080/DPR1, 1280×800/DPR1, 390×844/DPR1, and
1920×1080/DPR2.** Price, Resting, Executed, display Footprint, native Footprint,
exact inspection, current touch/latest print, narrow reachability, theme re-entry,
and protected labels now meet the bounded acceptance criteria above. This final
addendum supersedes the initial withholding decision only for this repaired
corpus; the original failures and findings remain retained, and the approval is
not a production-release, financial-correctness, live-market, or broad
accessibility authorization.
