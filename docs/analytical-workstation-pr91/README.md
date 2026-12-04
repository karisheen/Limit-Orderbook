# PR9.1 — controlled operator packet

The owner accepted **PR9 and PR9.1 together as the Analytical Workstation milestone** after reviewing the production views. The chart-first charcoal desk pairs each measurement with its scale and exact evidence; perspective is optional. Read the [design alternatives and limits](design.md), [qualification procedure](qualification.md) and [walkthrough template](walkthrough.html).

Acceptance covers the reviewed software, not redistribution of its evidence. Perspective can obscure cells, narrow matrices need horizontal scrolling, and faint risk bins can be hard to compare. Controlled populations are not market coverage; bounded local measurements do not establish sustained latency, memory use or trading readiness. No private screenshots, film, receipts or review packets accompany this guide.

All generated populations are **TEST ONLY · CONTROLLED · SYNTHETIC**, including exchange-shaped native recordings. They use the real publication, native adapter/recording and production inspection paths; they are not historical market observations. No provider data or vendor media are imported.

## Protect the actual baseline first

The comparison baseline is the **uncommitted PR9 production worktree before PR9.1 edits**, not simply `git HEAD`. A private immutable snapshot and source manifest were retained before refinement; the comparison operator must identify those retained bytes and their manifest, not reconstruct them from a commit label. This document does not certify their contents.

Keep that snapshot untouched. Prepare a separate working copy/build from it, and a separate candidate copy/build. Record source manifests, dirty/untracked source inclusion and production-bundle hashes privately. Do not build in the immutable snapshot or overwrite one build with the other. Recovery means serving a separate baseline copy/build, or restoring only affected source files from privately retained pre-edit bytes after preserving later work. **No `git reset`, blanket checkout, recording deletion, registry clearing or preference reset.** Presentation rollback cannot undo a cursor, publication or financial action.

## 1 · Prepare rich controlled inputs

Use the repository root and the already provisioned locked environment: Python 3.13.5 / uv 0.8.4, Node 22.22.0 / npm 10.9.4, installed dependencies and Playwright Chromium. No installs. Stop if prerequisites are absent; retain your own configured environment.

The generator forms are `python -m tools.pr91_population --root privateAbsent` and `python tools/pr91_native_population.py privateAbsent`: **`privateAbsent` means an absolute, absent leaf beneath an existing user-owned private parent outside every worktree**, not a literal relative directory. Do not pre-create or reuse the leaves.

```sh
set -e
umask 077
unset LOB_INTELLIGENCE_ROOT
RUN=$(mktemp -d "${TMPDIR:-/tmp}/pr91-controlled.XXXXXX")
RUN=$(cd "$RUN" && pwd -P)
CATALOG="$RUN/population"
NATIVE="$RUN/native-population"
STATE="$RUN/candidate-state"

uv run --locked --offline --no-sync python -m tools.pr91_population \
  --root "$CATALOG" > "$RUN/population.log" 2>&1
uv run --locked --offline --no-sync python tools/pr91_native_population.py \
  "$NATIVE" > "$RUN/native-population.log" 2>&1
CAPTURE="$NATIVE/pr91-native-depth-v1"
uv run --locked --offline --no-sync python -m src.workstation.cli inspect \
  "$CAPTURE" --limit 10 > "$RUN/inspect.json" 2> "$RUN/inspect.log"
```

Stop on failure; **never add `--allow-incomplete`**. Strict inspection checks stored structure/hashes/counts, not source completeness or numerical/visual quality. Private catalog `controlled-receipt.json`, `authored-inputs/`, native `population.json`, logs and recordings stay outside Git. Fictional source clocks and actual local publication-knowledge clocks are different.

Generate once for a matched pair, then supply the same admitted inputs (or byte-preserving private copies) to separately isolated baseline and candidate owners. Keep independent server state and browser profiles. Do not regenerate between sides and assume the actual publication clocks or recording identity are equal. The PR9.1 scripts need not be added to the frozen PR9 source. Keep original PR8/PR9/PR3 populations as separate regression comparators; the rich corpus does not replace their contracts.

## 2 · Build and serve, separately per side

The lead performs builds and verification; these are operator instructions, not reported results. From the corresponding **working build copy**, using its prepared private paths:

```sh
npm --prefix frontend run build > "$RUN/build.log" 2>&1
LOB_INTELLIGENCE_ROOT="$CATALOG" \
  uv run --locked --offline --no-sync python -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$STATE" \
  --capture "$CAPTURE" > "$RUN/server.log" 2>&1
```

Use distinct unused numeric-loopback ports, state directories and log filenames for baseline and candidate. Python must serve the production frontend and API together; no Vite/static-preview substitution. Do not stop another owner's process. Open a fresh isolated browser profile without inherited source parameters; close only your own manual review documents before collection.

**No live sources, `--network`, provider/Ticker history, acquisition, personal captures, wallet state, Paper or trading.** Omitting `--network` is not a network sandbox; use an existing outbound restriction if strict offline operation is required. The surrounding application is not globally read-only.

## 3 · Read the desk

| Surface | Review action | Evidence boundary |
|---|---|---|
| Positioning | Select partition/metric and a cell; compare **Plan view** / **Perspective view** and exact inspector. | Cohorts classify eligible inventory, not people; native contract/DEX/quote/source identity stays intact. Gross is not exchange-wide OI. |
| Risk | Read scenario, side, price role and selected cut before comparing plan/perspective. | Conditional models, reported thresholds and forced reports stay distinct; no cross-scenario/currency totals. |
| Flow | Compare synchronized eligible intervals and their ledger. | Match basis, clock, unit and segment anchors; gaps are not zero or interpolated CVD. |
| Native depth | Explicitly select the generated recording and owner-authorized recorded cut, paused; open **Liquidity landscape**. | Sample boundaries are instants, not persistent ribbons. Read fixed calibration, quantity, price-bin lower edge/step and continuity. |
| Exact handoff | Use **Inspect selected cell in chart**, or **Inspect alongside native charts** / **Open in Research**. | Preserve exact keys and clocks; chart inspection must not seek, alter freeze/range or move unrelated cursors. |

Recorded source binding, instrument selection and seek require explicit operator authorization. Registration alone is not seek permission. For the collector's controlled native scene, the declared source is `pr91-native-depth-v1`, instrument `BTC-USD`, delivery `1672`; read back actual admission rather than assuming a successful request. Never retry an ambiguous mutation. Keep current-rights rereads on destination/resume; retained pixels are not renewed authorization.

### Rows per page and dense review

The workbench's **Rows per page** selector offers **60 / 120 / 240** and takes effect only through **Apply**. Keep pinned cuts, omitted-row disclosures and native selection intact. Use **60 on both sides** for the matched PR9/PR9.1 comparison: the baseline is fixed at 60. A **240-row candidate-only** review is a separate dense-case inspection, not matched performance or visual improvement evidence. Keep its output and conclusions separate.

## 4 · Collect and open the owner packet

Use the [matched browser procedure](qualification.md#matched-browser-collection):

```sh
PR91_NATIVE_RECEIPT="${NATIVE}/population.json" \
PR91_GPU=portable node tools/compare_pr91_workstation.mjs \
  --base http://127.0.0.1:8000 --output "$RUN/candidate-measurement" \
  > "$RUN/candidate-measurement.log" 2>&1
```

`--base` is a running server origin, **not a revision or source directory**. Run each side separately with its own absent absolute private output. A nonempty session registry is a refusal, not permission to delete owners.

Both sides require `PR91_NATIVE_RECEIPT` pointing to the actual final recording's external absolute private `population.json` (owner-only 0600 file under a 0700 parent). Preserve this setting for optional GPU/film runs too. Check the exact recording label before binding; after binding, verify the complete receipt and strict recording SHA/full source identity against the presented VisualGrid **before seek or film**. A matching display name alone is insufficient.

After both runs, prepare the private comparison descriptor described in the [walkthrough](walkthrough.html), binding the actual baseline/candidate reports and source/build evidence. Then:

```sh
python tools/pr91_review_packet.py \
  --comparison "$RUN/comparison.json" --output "$RUN/owner-local" \
  --private-review
```

The absent output must be named `owner-local`, outside all worktrees. Open its generated `index.html` locally; it emits `manifest.json` and references unadmitted private originals rather than publishing copies. This is an owner-only **PREVIEW**, not owner media/packet/publication signoff. The local walkthrough template contains no run evidence.

The packet may include candidate desktop `dense-risk` as an explicitly **UNPAIRED** appendix, never a matched chapter: its separate window and limit 240 differ from the paired scenes. Paired positioning/risk and flow use distinct per-scene windows, each at limit 60 with the same published bundle/known cut. Label exact windows from the finalized real reports rather than assuming one shared window; the position cut must preserve freshness. Its embedded JSON/CSS permits direct offline opening; original assets remain absolute `file://` references. Reports, receipts, PNGs and their parent directories must be owner-only.

Raw screenshots and their file routes remain **external, unadmitted and owner-only**, even when referenced by the local packet. Do not expose them through public documentation, Git or a shared server.

Do not copy selected or admitted images into the checkout. Only if an outgoing packet is separately requested, follow the existing PR8 owner-selection and per-image OCR/review procedure; this private preview grants no such approval.

## Responsibility and retention

The implementation owner prepares the pair; independent reviewers assess production pixels and quantitative integrity. Only the responsible owner decides visual acceptance. Keep failed attempts private, retain the qualified PR9 evidence, and follow [PR8 retention and publication review](../market-intelligence-pr8/retention.md). This procedure never grants permission to commit, push, merge or release.
