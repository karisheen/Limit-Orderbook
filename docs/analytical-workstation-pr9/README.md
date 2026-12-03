# Analytical workstation — controlled operator guide

**Start with the [interactive walkthrough and private Player](walkthrough.html).** It explains the production journey; it is not a live workstation or evidence of qualification. Optional local images and film remain privately supplied, unverified and unadmitted for publication.

PR9 adds read-only analytical projections and exact-row inspection to the existing workstation. This packet is an operating method, not a dataset, review outcome, gate result or release approval. All populations below are **TEST ONLY · CONTROLLED · SYNTHETIC**, including exchange-shaped native recordings. They are not observations of historical markets.

Read the [architecture decisions](architecture.md), [qualification method](qualification.md) and [safe rollback](rollback.md). Existing [PR8 rights and acquisition boundaries](../market-intelligence-pr8/acquisition.md) and [private retention rules](../market-intelligence-pr8/retention.md) still apply.

## Prepare isolated inputs

Use the repository root and an already provisioned locked environment: Python 3.13.5 / uv 0.8.4 and Node 22.22.0 / npm 10.9.4 with installed dependencies. This procedure does not install anything. If required artifacts are absent, stop. Retain your own configured `UV_PROJECT_ENVIRONMENT`; do not copy another operator's environment or paths.

Choose an existing temporary parent outside **every Git worktree**. The new parent must be private and user-owned; catalog destinations must be absent. Do not reuse personal state, existing catalogs or real captures.

```sh
set -e
umask 077
unset LOB_INTELLIGENCE_ROOT
RUN=$(mktemp -d "${TMPDIR:-/tmp}/pr9-controlled.XXXXXX")
RUN=$(cd "$RUN" && pwd -P)
CATALOG="$RUN/population"
NATIVE="$RUN/native-population"
STATE="$RUN/native-state"

uv run --locked --offline --no-sync python -m tools.pr9_population \
  --root "$CATALOG" > "$RUN/population.log" 2>&1
uv run --locked --offline --no-sync python tools/pr3_native_population.py \
  "$NATIVE" > "$RUN/native-population-receipt.json" 2> "$RUN/native-population.log"
CAPTURE="$NATIVE/pr3-native-population-v1"
uv run --locked --offline --no-sync python -m src.workstation.cli inspect \
  "$CAPTURE" --limit 10 > "$RUN/inspect.json" 2> "$RUN/inspect.log"
```

Stop on any failure. **Do not add `--allow-incomplete`.** Strict `inspect` checks storage hashes, schema, counts and catalog; it does not establish source completeness, numerical correctness or renderer quality. The PR3 producer routes invented wire messages through native decoding/recording; it does not author chart geometry. PR9 supplies bounded controlled positions, scenarios and forced-message inputs through the publication path, without changing the default PR8 corpus. Fictional payload clocks are not historical local knowledge: publication clocks record actual local admission.

Keep all generated files private, including `controlled-receipt.json` inside the catalog and `population.json` inside the native population. Receipts contain local identities and clocks; never copy them into this packet, screenshots, issues or outgoing history.

## Build and serve the production application

```sh
npm --prefix frontend run build > "$RUN/build.log" 2>&1
LOB_INTELLIGENCE_ROOT="$CATALOG" \
  uv run --locked --offline --no-sync python -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$STATE" \
  --capture "$CAPTURE" > "$RUN/server.log" 2>&1
```

Python serves the production frontend and API together; do not substitute Vite or a static preview. Open `http://127.0.0.1:8000/` in a fresh, isolated browser profile/document without inherited source parameters. Choose an unused numeric-loopback port if needed; never stop someone else's process. The server command runs in the foreground; stop only this disposable instance at a safe boundary.

**Do not enable `--network`, select live sources, request provider/Ticker history, acquire data, record a capture or exercise Paper.** Omitting `--network` is not a network sandbox: explicit provider-history requests can still make external calls. Use an existing outbound restriction where strict offline operation is required. The surrounding terminal is not globally read-only.

## Bounded review route

1. Keep the initial demo paused. Open **Research → Market intelligence → Datasets & coverage** and read source class, publication, unit, time and omission disclosures before the six existing evidence lanes. Microstructure entries open the same read-only intelligence workflow, not a new native owner.
2. Use the controlled receipt privately to choose valid/known cuts or a retained publication. A publication pin identifies evidence; it cannot override current rights, expiration or removal. A fresh read at the destination must resolve the requested descriptors again.
3. In cohort positioning, retain the legacy quote summary and inspect appended market-cell rows. Long-only, Short-only and Mixed classify eligible inventory at the snapshot, not people. Read the split-withheld reason on nonauthorized populations; aggregate permission is not joint cohort-by-contract permission.
4. Compare **Plan view** and **Perspective view**, select an exact row, and use **Reset camera**. Check that selection and the exact inspector agree while changing view or camera. Inspect native coin, contract, DEX, base, quote and source together; a display symbol is not an identity. Exact strings, not height or color, supply amounts.
5. Compare CVD only over matched increments and compatible clocks/units. Keep reported forced events, reported thresholds and conditional scenarios distinct. Select scenario and side separately and read the price role; do not combine scenario alternatives or currencies. Missing or omitted evidence is never zero.
6. For the native comparison **only when explicitly authorized**, select the generated PR3 recording from the actual source catalog, keep **Observed flow** (or offline Auto resolving to it), and use the public recorded-seek control to an owner-selected cut from its private receipt. Keep playback paused; read back the admitted prefix and generation. This is the only replay mutation in this review route. Do not seek any personal/live source, infer completion from a request, retry an ambiguous seek, or interpret an intelligence timestamp as a native cursor.
7. Open the native pane's **Liquidity landscape** directly; it projects the presented native resting grid, not the intelligence catalog or executed volume. If you need a stable snapshot, explicitly **Freeze** the pane before opening. Read provenance, admitted horizon, coverage and slice bounds; select bid or ask and an exact cell. **Inspect selected cell in chart** hands that cell's exact time/price back to this pane's inspector. It does not seek replay, change the time range, toggle freeze or move other cursors. A replaced snapshot requires a new eligible selection.
8. For the research handoff, select an exact row and use **Inspect alongside native charts**, then **Open in Research** to return. Compare the resolved bundle, basis, resolution, page, valid/known cuts and row key after each fresh destination read. Separately confirm the native source/generation/cursor are unchanged. Hide/reopen the scene and use a narrow layout and keyboard controls. A published pulse is not persistence, retained liquidity or permission to trade.

Review can stop without the optional recorded seek. Registering a capture is not permission to advance it. Native and publication clocks remain separate even when their dates look similar.

## Private collection and captured-film Player

The [qualification recipe](qualification.md#run-the-private-collector) uses the actual `tools/measure_pr9_workstation.mjs --base ... --output ABSENT_PRIVATE_DIR` collector against the running production server. It needs installed Playwright Chromium and an empty native session registry; close only your own review documents first. Explicitly authorize its controlled PR3 source binding, instrument selection and recorded seek before running. It refuses another owner's sessions; do not clear a registry to bypass that refusal.

For optional film, run the collector **separately** with `PR9_FILM=1` and a different absent private output directory. It writes `production-walk.webm` and `walk-chapters.json`; keep both outside **all worktrees**, together with private logs and receipts. In the walkthrough's **Player**, explicitly choose the local film and local chapter register. Player seeking moves only the recorded video's playhead, never the application's replay cursor. Do not infer exact values or successful actions from film alone.

Film capture adds overhead and is not the no-film performance sample. Portable/headless Chromium commonly uses SwiftShader; optional `PR9_GPU=metal` requests the headed Metal path on a compatible physical Mac. Neither setting proves hardware acceleration: inspect actual renderer detection and retain software/unknown/unavailable classifications. See the qualification recipe for both runs.

Local loading and a successful collector exit are **not admission**. Raw film, chapter clocks, images, measurements and receipts must never enter this outgoing packet, repository or history. Keep the public guide's figures unregistered unless separately admitted under the existing owner/PR8 image-review procedure; the private film is not a public figure or release artifact.

## Owner review and sharing

The implementation owner checks the [qualification method](qualification.md); analytical and visual/accessibility reviewers inspect the same declared controlled scope independently. Route findings privately to the responsible owner. The owner may preview private numeric results in an owner-only ignored packet outside the outgoing tree; ignored status alone is not a privacy boundary. Do not copy raw receipts, images, browser exports, performance measurements or reviewer/technical outcomes into these outgoing documents or history. Use the [PR8 retention and publication review path](../market-intelligence-pr8/retention.md) for any separately requested artifact release. No tool, review route or successful command grants approval to publish, merge, deploy or trade.
