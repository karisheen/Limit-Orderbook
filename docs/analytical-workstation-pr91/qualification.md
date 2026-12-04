# PR9.1 qualification — method, not results

The [operator guide](README.md) records the owner's visual acceptance of the integrated milestone. This page describes how to qualify it; it contains no private run outcomes and makes no claim of benchmark improvement or production readiness. Independent review of the actual controlled application and approval to redistribute its evidence are separate decisions.

Start with [operator setup](README.md) and [design alternatives / limits](design.md). Preserve the original PR8/PR9 tests, benchmark contracts, documentation and qualified evidence unchanged.

## Baseline and matched scope

- **Baseline:** retained immutable private snapshot of the complete **uncommitted pre-refinement PR9** worktree and its source manifest. `git HEAD`, a clean checkout or historical PR9 screenshots alone are not this baseline.
- **Builds:** separate disposable build copies of that snapshot and the current candidate; retain their source manifests and production-bundle fingerprints. Never modify the immutable snapshot to make a baseline run succeed.
- **Inputs:** same rich PR9.1 synthetic catalog/publications and native recording, optionally byte-preserving private copies; independent state, browser profiles and native owners. No live inputs. Separately generated actual publication times and recording identities are not assumed equivalent.
- **Match privately:** actual source/build hashes, browser/tool versions, machine/backend, viewport/DPR/theme, plotted CSS/backing sizes, native identity/generation/admitted prefix, evidence class, query/bundle/valid/known cuts, basis/resolution/page, row count/omissions, scenario/method/side, units and calibration. Disclose every unmatched dimension.
- **Page-size comparability:** baseline PR9 is fixed at 60. Candidate **Rows per page** offers 60/120/240, applied explicitly with **Apply** while retaining pinned cuts, omitted rows and native selection. Match at **60 only**; collect any candidate-only 240-row dense inspection separately and do not mix it into comparison results.
- **Report binding:** each run's `buildFingerprint` supplies the descriptor's `build_sha256`; desktop/mobile must match within a version and differ between versions. Validate per-scene fences: `receipts[0]` is bootstrap, `receipts[1]` pins positioning/risk, and `receipts[2]` pins flow, both at limit 60. The published bundle/known cut matches; scene windows intentionally differ. Label exact windows from finalized real reports, ensuring the position cut preserves freshness. Both comparison viewports must be no-film runs. Optional candidate-only `dense-risk` uses its own window and limit 240: disclose both differences, never treat it as paired evidence. Raw screenshot routes remain external, unadmitted and owner-only.
- **Recovery:** switch to a separate baseline copy/build, or restore only affected files from privately retained pre-edit bytes after preserving subsequent work. No `git reset`, recording deletion, registry clearing or replay/persistence reset. Keep failed evidence, not just the favorable attempt.

## Matched browser collection

Complete strict native `inspect` and production `serve` from the [README](README.md). The server must have the controlled published catalog, the sole ready synthetic `pr91-native-depth-v1` recording, and an empty native session registry. Explicitly authorize the collector's controlled binding, `BTC-USD` instrument and recorded delivery `1672` seek. It owns and closes only its own sessions; never clear foreign sessions to bypass refusal.

Set `PR91_NATIVE_RECEIPT` for **both sides** to the actual final recording's absolute external `population.json`: an owned 0600 file under a 0700 parent. Check the exact `pr91-native-depth-v1` label before binding. After binding, verify the complete manifest, strict recording SHA and full source identity against the presented pre-seek VisualGrid before the authorized delivery 1672 seek. Optional film starts only after this proof and the pinned controlled publication, using delayed CDP capture and the already installed Playwright encoder; no new package/library. Keep the receipt prerequisite for optional GPU/film runs.

Independent servers have different source-registry UUIDs. Match `nativeReceipt` SHA, `sourceIdentity`, `manifestSha256`, session and cut; validate each run's own admission and grid binding. Retain original registry IDs and catalog hashes separately rather than equating server-local identities.

Preview binding requires `run.native.preSeekIdentity` proof against the native receipt, post-seek owner and presented grid; absent or mismatched proof is a refusal. Preserve the original pre-seek generation separately, not as equal to post-seek generation. The flow chapter uses two bound shots, charts and ledger, sharing the `flow-synchronized` identity/fence; no additional scene is implied. These remain receipt-bound, unadmitted private originals.

The matched native scene uses the latest complete sequential 16-column block, not a trailing partial block. Its latest eligible bid is closest to that same historical sample's own touch. The **Latest full slice** shortcut does not replace the initial qualified nearest-touch behavior. Disclose shared versus zoomed active price-side scope while preserving intensity scale. The unpaired dense-risk appendix shows ten consecutive native cuts at limit 240; take its exact window from the final report, not a hardcoded public recipe.

Run the same candidate collector against each prepared server, **sequentially**, with separate output leaves:

```sh
umask 077
PR91_NATIVE_RECEIPT="${NATIVE}/population.json" \
PR91_GPU=portable node tools/compare_pr91_workstation.mjs \
  --base http://127.0.0.1:8001 --output "$RUN/baseline-measurement" \
  > "$RUN/baseline-measurement.log" 2>&1
PR91_NATIVE_RECEIPT="${NATIVE}/population.json" \
PR91_GPU=portable node tools/compare_pr91_workstation.mjs \
  --base http://127.0.0.1:8000 --output "$RUN/candidate-measurement" \
  > "$RUN/candidate-measurement.log" 2>&1
```

These ports are examples: choose unused ports when preparing servers. `RUN` is the existing canonical user-owned private parent outside every worktree. Each output leaf must be absent and absolute, with no symlink traversal. `--base` means numeric-loopback HTTP origin with explicit port, not a Git revision. Stop on failure; inspect the retained private report instead of overwriting or suppressing it.

Collector contract: `measurements.json` (`pr91-matched-production.v1`) plus `desktop-<scene>.png` and `mobile-<scene>.png` for `cohort-3d`, `cohort-matrix`, `risk-plan`, `flow-synchronized`, `native-landscape`, `native-plan`. These filenames are an executable contract, not evidence that a run completed. Reports and images remain private; no screenshots, report numbers or raw identities go into Git.

**Optional physical GPU:** use a separate output with `PR91_GPU=metal` on a compatible physical Mac/graphical session. This requests headed Metal; it does not prove acceleration. Keep observed software/hardware-reported/unknown/unavailable classification. Portable Chromium commonly uses SwiftShader. Do not combine backend classes or call CPU WebGL submission GPU completion.

**Optional film:** after owner cleanup, run separately with `PR91_FILM=1`, a new absent output and the chosen GPU mode. `production-walk.webm` and `walk-chapters.json` are paired private presentation artifacts. Filming overhead excludes that run from the matched performance comparison; the owner packet does not consume filmed comparison runs. Video playhead movement is not an application replay seek; video FPS is not application FPS.

## Owner packet binding

Use `python tools/pr91_review_packet.py --help` for the current executable descriptor contract. The private `comparison.json` binds schema `pr91.private-comparison-input.v1`, `private_review_only: true`, and two entries:

| Entry | Label | Required binding |
|---|---|---|
| `baseline` | `PR9` | Absolute private `measurements` report path; its actual lowercase 64-hex `build_sha256`. |
| `refinement` | `PR9.1` | Absolute private `measurements` report path; its actual lowercase 64-hex `build_sha256`. |

Use actual collector fingerprints, not revision strings, invented hashes or copied baseline values. The two build identities must differ while controlled inputs/fences match. The producer validates the reports and scene evidence; it is not a substitute for analytical or visual review. Generate the absent external `owner-local` packet using the [README command](README.md#4--collect-and-open-the-owner-packet). Keep its `index.html`, `manifest.json` and referenced originals private. `--private-review` creates an owner-only **PREVIEW of unadmitted private originals**, never owner media/packet/publication signoff. No selected/admitted images enter the checkout. Apply separate PR8 owner selection and per-image OCR/review only if an outgoing packet is requested.

## Four independent review dimensions

| Dimension | Inspect on the actual production build | Reject / disclose |
|---|---|---|
| Visual usefulness | One central field with adjacent units/scale, compact tape, readable keyed rails and exact selection. Compare matched PR9/PR9.1 paints, not just screenshots of different populations. | Empty 3D stage, card-dashboard hierarchy, clipped values, dense unreadable marks, perspective occlusion without a usable plan route. Better styling alone is not success. |
| Exactness / economics | Compare selected keys and original strings across plan, perspective, inspector and handoff. Read method, price role, population, unit, source/contract/DEX/quote and clocks. | Geometry-derived amounts; mixed currencies/scenarios; lost unknown mass/attrition; gross inventory relabeled OI; native sampled depth sold as persistent liquidity. |
| Rights / lifecycle | One document owner through selection, camera, navigation, hide/reopen, pin and handoff; current-rights reread on resume/destination. | New owners/requests for presentation, implicit source/cursor changes, retained response treated as newly authorized, scope widened by an aggregate grant. |
| Performance / resources | Seconds-long matched interactions; record renderer work, input/paint opportunity and resources separately. | Idle/offscreen loops, resource growth in bounded cycles, stale gesture selection, rounded/omitted evidence or disabled inspection used to manufacture speed. |

### Required visual and evidence cases

- All six themes: Graphite, Paper, Midnight, Daylight, Forest, Neon; saved choice wins. Desktop, laptop and 390px portrait, representative DPR1/DPR2. No document-wide horizontal overflow; exact tables may scroll locally. Sharp readable type, silver focus, non-color-only direction/status.
- Preserve exact accessible **Plan view** / **Perspective view** names, navigation, roles, data-testids and existing picker/keyboard evidence. Pointer/touch camera pan/orbit/zoom/reset and keyboard selection must still work; stale pointer gestures must not select replacement geometry.
- Positioning: positive Gross/Long/Short, signed Net/Bias, explicit zero and missing intersections; same displayed symbol with distinct native contracts/DEX/quotes/sources. No category interpolation or quote-summary substitution for an absent grain.
- Risk: signed domain only for signed method, otherwise positive; separate alternatives/sides/price roles and selected-cut assumptions. Reported events and blue reported thresholds are not modeled zones; amber/violet intensity is not dollars or liquidation certainty.
- Flow: compare matched intervals and segment anchors, not unrelated CVD endpoints. Keep gaps, incompatible basis/clock/unit and unavailable comparisons visible; no interpolation or client-side inferred divergence.
- Depth: positive domain; fixed disclosed calibration and saturation, exact lower edge/step/quantity; observed boundaries have zero time width. Preserve sequential slice bounds, gaps/resets, zero vs unknown, native provenance and admitted horizon. **Inspect selected cell in chart** preserves snapshot/time/price without seek, range/freeze change or unrelated cursor movement.
- Query/page/cut/bundle changes and two-way handoffs resolve original keys afresh under current rights. Empty, stale, withheld, truncated, omitted and resource-limited views remain factual. Native source/generation/cursor and independent freeze semantics stay unchanged.

### Small measurement protocol

Declare the sample count before collection. Match evidence cuts, row budgets, host viewport and DPR. Record actual field and backing sizes separately: a different layout is a valid product-path comparison, not an equal-pixel GPU throughput benchmark. Keep the post-timing forced-GC native view cycles separate from gesture latency.

Keep **CPU renderer submission**, **trusted-input-to-second-RAF paint opportunity**, and **browser action-to-observed-outcome** distributions separate. Second RAF is not physical display scanout or GPU completion; a native ACK is not either. Observe requests separately from frame counts. Do not subtract unrelated clocks or treat retained repaint as fresh evidence.

Use the existing cohort/scenario/query/rights, selection/handoff, visibility and native continuity checks, including `frontend/e2e/analytical-workstation.spec.ts`. Keep the frozen PR9 contracts as the comparator; adapting an assertion to new presentation must not weaken identity, geometry, provenance or disclosure checks. A final pass requires an observed result on the candidate, not this procedure.

Analytical and visual/accessibility reviewers give independent findings to the responsible owner. Finite local evidence cannot establish all-provider correctness, sustained capacity, leak freedom, physical-monitor readability or trading readiness. Preserve raw attempts privately under [PR8 retention and publication review](../market-intelligence-pr8/retention.md); no public media admission, commit, push, merge or release follows automatically.
