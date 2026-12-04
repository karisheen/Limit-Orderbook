# Qualification method — bounded, private, reproducible

Start with the [walkthrough and private Player](walkthrough.html), then use the real production application for the checks below. The guide does not execute or certify them.

This is a procedure, not a result ledger. It contains no private numeric outcomes, reviewer decisions, screenshots or approval assertions. The lead owns checks and the responsible owner owns any release decision. Use only the [controlled operator setup](README.md); no acquisition, live feeds, provider history, Paper or personal state.

## Declare the comparison before measuring

Keep a private record of the exact candidate/base revisions, production-bundle identity, browser/tool versions, machine class, viewport, DPR, theme, source, native generation/admitted prefix, instrument/cohort, unit/clock, bundle, valid/known cut, basis, resolution, page and omitted-row state. Include only dimensions needed for the comparison; do not export paths or actor/source identifiers.

Compare PR9 with base `b71b42f4636829d7932c4aa3d67ebd9cccbfe264` using independently isolated owners and equivalent controlled inputs. The [native baseline method and limits](../terminal-b2-pr3/baseline.md) distinguish sparse, populated and numerical comparisons. Historical baseline timings and images are not matched PR9 measurements. Use the existing PR3 generator for native inputs and retain PR8's default population/query aggregates as a separate regression comparator; the richer PR9 population must not replace that comparator.

## Run the private collector

First complete the [operator setup](README.md), including strict native `inspect`, the PR9 catalog and a Python-served production bundle with the generated PR3 capture registered. Use already installed Playwright Chromium; no installs or provider access. Close only your own manual review documents so this isolated server has no sessions. A nonempty registry is a refusal, not permission to delete foreign owners. The operator must explicitly authorize the collector's controlled source binding, initial instrument selection and recorded seek; it creates and closes only its own browser/session owners.

In a second shell, privately set `RUN` to the existing canonical private parent from setup, outside every worktree, and `BASE` to that server's numeric-loopback HTTP origin with its explicit port. `--base` is a server URL, **not** a Git revision; baseline/candidate comparisons require separate prepared servers/owners. The output parent must already exist without symlink traversal; each output leaf must be absent. Do not pre-create it.

```sh
umask 077
BASE=http://127.0.0.1:8000
PR9_GPU=portable node tools/measure_pr9_workstation.mjs \
  --base "$BASE" --output "$RUN/measurement-portable" \
  > "$RUN/measurement-portable.log" 2>&1
```

Run once per declared measurement configuration; stop on failure and inspect the private report rather than overwriting it or hiding a failed attempt. The collector records real response/DOM comparisons, renderer/resource observations, bounded interactions, native Liquidity landscape selection and exact chart handoff, publication cuts and the two-way research handoff. It is not a full suite, a source-completeness certificate or proof of all qualification dimensions. Its `measurements.json`, screenshots and logs remain private.

**Optional physical-GPU comparison:** on a compatible physical Mac with a usable graphical session, request headed Chromium with Metal in a separate run/output:

```sh
PR9_GPU=metal node tools/measure_pr9_workstation.mjs \
  --base "$BASE" --output "$RUN/measurement-metal" \
  > "$RUN/measurement-metal.log" 2>&1
```

Portable/headless Chromium commonly uses SwiftShader; Metal requests an ANGLE backend, not guaranteed physical GPU execution. Read the captured renderer/vendor strings and classification from actual WebGL contexts. Retain `software`, `hardware-reported`, `unknown` or unavailable detection as observed; do not label a run hardware merely because an environment variable, browser flag or WebGL context exists. An absent unmasked-renderer extension is not proof either way. Record backend differences privately; do not merge software and hardware samples into one comparison or mistake CPU submission timing for GPU completion.

**Optional captured walkthrough:** after the no-film run and its owner cleanup, use a separate absent output directory:

```sh
PR9_FILM=1 PR9_GPU=portable node tools/measure_pr9_workstation.mjs \
  --base "$BASE" --output "$RUN/private-film" \
  > "$RUN/private-film.log" 2>&1
```

This run produces private `production-walk.webm` and `walk-chapters.json`. Explicitly choose both local files in the walkthrough's Player. Keep the film and register paired; chapter offsets describe recorded media, not native admission times. Recording overhead makes this a separate presentation artifact, not the unrecorded performance sample. A playable film does not prove every interaction completed or qualify an image for publication. Raw WebM, chapter clocks, receipts, reports and captured images stay outside all worktrees and never enter outgoing documentation/history; apply [PR8 retention and owner review](../market-intelligence-pr8/retention.md).

## Four independent review dimensions

| Dimension | Bounded procedure | Reject or disclose |
| --- | --- | --- |
| Evidence/economics | Compare selected keys and exact strings across plan, perspective, inspector and exact rows at the same admitted view. Independently check representative native/aggregate calculations from controlled inputs, not projected coordinates. | Currency mixing, category interpolation, geometry-derived values, duplicated summary/cell totals, lost eligibility/attrition, or a scenario/side/price-role mismatch. |
| Scope/rights/lifecycle | Observe one document owner through navigation, selection, hide/reopen, pin/handoff and camera changes. Exercise authorized controlled revocation while hidden and require a current-rights reread on visibility resume, including pinned views. | New native owners, implicit seek/source/cohort changes, retained responses presented as newly authorized, stale handoff payloads, actor diagnostics or an aggregate grant used as split authority. |
| Visual/accessibility | Inspect actual native-pixel paints at desktop, laptop and 390px portrait widths; cover all six themes and representative DPR1/DPR2. Check fitted parallel projection, readable keyed rails, equal-height neighboring borders, keyboard selection and touch-only pan/orbit/zoom/reset. | Tiny or clipped fields, overlapping labels, color-only meaning, inaccessible exact rows, document-wide horizontal overflow or occlusion with no usable plan/inspection route. |
| Performance/resources | Compare short, matched visible and hidden scenes; separate backend/read cost, geometry preparation, draw submission and presentation/ACK where an existing owner reports it. | Continuous idle/offscreen rendering, growing retained resources on bounded hide/reopen cycles, a context loss falsely presented as fresh evidence, or unbounded row/DOM growth. |

## Required edge cases

- Preserve every existing lane and first quote-summary row/index/metric column. Verify append-only cohort columns, market-cell exact strings and unchanged default PR8 aggregate values.
- Exercise Long-only, Short-only and Mixed across all eligible signs at the snapshot, with same display symbol but different native contracts/DEX/quote/source. Preserve the actual default/native DEX distinction; it does not mean all DEXes. Withhold nonauthorized source subpartitions while preserving quote inventory and the reason.
- Compare positive, negative, zero and unknown/missing values; instants versus intervals; partial, empty-unverified, stale, truncated, omitted and resource-limited views. Zero gets no invented positive mass; missing is not zero.
- Check matched CVD increments, explicit gaps and differing clocks/units. Do not compare unrelated cumulative endpoints or relabel CVD as positions/returns.
- Follow multiple sample times within one stable scenario family; require the selected exact cut's assumptions and values, not another cut's prose. Check structural alternatives, sides, price roles and currencies independently. Reported events/thresholds are not modeled zones; published pulses do not become persistent depth.
- Change page, basis, resolution, bundle and time cuts. For earlier/original and remembered-snapshot comparisons, retain the selected full cohort grain: cohort, native market, contract, DEX, base, quote and source. Resolve its row afresh; keys, clocks and values may differ. An absent grain must remain explicit, not fall back to a quote summary, first row or similar symbol. Handoffs retain their exact-key contract.
- Hide a scene and the document; confirm no hidden/offscreen animation loop. Restore visibility without mutating owners and require a new intelligence read under current rights, not a retained response. Exercise controlled revocation/expiry while hidden, including a bundle pin. If context restoration is supported, require admitted geometry and selectable exact evidence; GPU reconstruction is not an authorization check.
- Preserve existing native 2D, Price, book/tape, source/session/generation, clock/prefix and independent freeze semantics. Only explicitly authorized recorded seek on the controlled PR3 source may advance/rewind a native prefix in this procedure.
- Open **Liquidity landscape** from the actual native pane. Compare zero-time-width sheets at observed sample boundaries, not bucket-wide persistence. Read exact price bins as `[lower edge, lower edge + step)`; inspect the lower edge and step alongside quantity, segment, historical asof and admitted horizon. Distinguish sheet spacing from explicit recording gaps/resets. Native hashes are provenance, not market-wide depth certification. **Inspect selected cell in chart** must preserve the eligible snapshot, boundary and lower edge without changing replay, freeze/range or unrelated cursors. Snapshot replacement invalidates incompatible selection rather than substituting a nearby cell.
- Check that the fixed normalized signed domain fits both desktop and portrait at reset, with linear height and no distance magnification. Replace rows or change camera/backing size between visible paint, pointerdown and pointerup; stale gestures must not select newer geometry against older pixels.

## Small measurement protocol

Use bounded scenes and seconds-long intervals on affected paths, not a full slow workload or soak. Declare the sample count and duration before each comparison. Include first mount, one camera gesture, row selection, plan/perspective switch, theme/resize, hide/reopen and a short bounded resource cycle. Keep row count, input cut and backing dimensions matched when attributing differences; report unmatched dimensions as limitations privately.

Measure actual plot CSS and backing sizes separately from enclosing cards and document DPR. Observe requests and animation work separately: zero scene frames does not imply zero terminal traffic. Distinguish synchronous CPU draw submission, browser receipt-to-presentation and any native publish-to-ACK upper bound. Do not subtract unrelated clocks, equate ACK with GPU completion, reuse a retained repaint as a fresh read, or call video frame rate application FPS. Use distributions for the finite sample rather than a single favorable frame; retain failed/stale attempts privately instead of silently replacing them.

Performance is acceptable only alongside exactness and usability: fewer rows, hidden warnings, weakened tests, rounded values or a disabled inspector cannot manufacture improvement. A finite local comparison cannot establish sustained capacity, leak freedom, all-provider correctness, physical-display readability or trading readiness.

## Checks and review handoff

The lead selects targeted existing backend tests for cohort/scenario/rights/query stability, frontend tests for exact selection/handoff/visibility and projection lifecycle, and bounded browser checks on the real Python-served production bundle. Existing assertions must not be weakened to accommodate a new chart. Build/type/lint checks belong to the lead's verification process, not to document authors; success is recorded privately against the actual revision, not inferred here.

Review order: implementation owner prepares the controlled comparison; analytical reviewer checks exactness, rights and scope; visual/accessibility reviewer checks real paints and interactions; responsible owner resolves findings and controls any release. Each is independent: a mechanical test, attractive image or review of source code does not substitute for another dimension.

Keep raw logs, receipts, numeric/performance reports, browser exports and images in an owner-only private/ignored packet outside the outgoing tree. Apply [PR8 retention and complete publication review](../market-intelligence-pr8/retention.md), including newly reachable history, before any separate owner-authorized sharing. These outgoing documents publish methodology only, not technical/reviewer outcomes or approval.
