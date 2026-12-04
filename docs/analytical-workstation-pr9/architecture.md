# Architecture decision: exact evidence, optional spatial projection

The [walkthrough and private Player](walkthrough.html) explain these decisions in operator terms; the [qualification recipe](qualification.md#run-the-private-collector) measures the real production application separately.

## Decision and authority

Keep economic calculations, evidence admission, current rights and native session ownership in their existing backends. Add a shared presentation surface over bounded exact rows; do not create a second financial engine, data-ingress path, session or persistent publication store. Perspective is an optional investigative view, never a replacement for the existing 2D views, exact tables or accessible inspection.

This record defines constraints and trade-offs, not implementation acceptance or an execution log. PR8 publication/query behavior and the [native baseline](../terminal-b2-pr3/baseline.md) remain separate comparison contracts; their historical outcomes do not qualify PR9.

## Ownership and ingress

- **No acquisition:** navigation and projections read the configured local catalog. No ingestion, provider fetch, dataset acquisition, grant installation or credentials are implied. An unset catalog is unavailable, not invented market evidence. The server's other capabilities remain outside this read-only scope.
- **Native owner:** retain the document's existing native/session/read owners. Opening, hiding, selecting or rotating intelligence does not mutate native source, instrument/cohort, subscriptions, capture, replay or Paper. Native Canvas charts retain their established owners and exact inspectors.
- **Read boundary:** publication identity, source, unit, evidence class, valid time, known time and current rights remain independently enforced. A bundle pin is reproducibility within retained authorized evidence, not a way around revocation or expiry.
- **Handoff:** carry exact row/lane plus resolved bundle, basis, resolution, page and valid/known descriptors only. The destination performs a fresh read; a handoff is not an authoritative cached payload. Reject or disclose a no-longer-resolvable selection. Never reinterpret these descriptors as a native replay cursor.
- **Direct native landscape:** the pane's **Liquidity landscape** projects its presented eligible resting grid as zero-time-width sheets at true observed sample boundaries, not depth persisted through sampling buckets. Prices are inclusive lower edges of `[edge, edge + exact step)` bins. **Inspect selected cell in chart** returns that boundary and lower edge to the pane's inspector under the same snapshot fence, preserving quantity units, continuity and admitted horizon. It does not import catalog values, change freeze/range, seek replay or move unrelated cursors.
- **Hidden lifetime:** hidden/offscreen scenes have no animation loop; disposal releases their owned graphics resources. Intelligence reads disconnect on hide and reread under current rights on visibility resume, including pinned views; retained pixels are not a fresh authorized response. Eligible native evidence remains under its existing owner. Context restoration rebuilds geometry only from admitted rows, never GPU state.
- **Perspective failure:** unsupported WebGL2 or context loss exposes the plan instead of pretending a spatial paint succeeded. GPU ID/depth picking shares the last visible geometry and transform; pending row, camera or size changes invalidate the gesture before picking. Selection returns an exact key, never an amount.

## Exact rows and cohort disclosure

Extend the existing six-lane exact-row contract, retaining legacy first quote-summary rows, their indexes, metric columns and established PR8 aggregate values. Append columns in this order:

`Row kind`, `Cohort`, `Market`, `Contract`, `DEX`, `Base`.

Projected cohort rows use `Row kind = market cell`. Existing `Quote`, `Long`, `Short`, `Gross`, `Net`, `Bias`, `Eligible accounts`, `Coverage` and attrition fields remain the economic/support authority; geometry supplies none of them. Quote-summary and market-cell rows are alternative levels of the same evidence, not additive inventory.

Cohort classes at the snapshot are exactly **Long-only**, **Short-only**, **Mixed**, derived from all eligible inventory signs, not labels for people. Market is the native coin. Contract, DEX, base, quote and actual source distinguish markets; display symbols alone never join them. A source's default/native DEX display is not all-DEX scope or missing identity. Eligibility, staleness, skew, attrition and unknown coverage remain visible. No actor IDs, wallets or actor-derived diagnostics enter the public wire.

Across earlier, original and remembered snapshots, resolve the selected cohort grain by cohort, native market, contract, DEX, base, quote and source in the fresh response. A matching grain can have different row keys, clocks and economic strings; continuity does not mean unchanged inventory. An absent grain remains explicitly unavailable, never replaced by the first row, a quote summary or a similar symbol. Remembered context carries the comparison, not cached economic values or rights.

A grant for aggregate inventory does **not** independently authorize actual-source joint cohort-by-contract subpartitions. The controlled-only split is intentionally narrower: withhold unauthorized breakdowns, show the reason, and retain the existing authorized quote inventory. Do not infer permission from synthetic-looking identifiers, format support or public endpoint availability. Existing [PR8 acquisition/rights](../market-intelligence-pr8/acquisition.md) and [retention](../market-intelligence-pr8/retention.md) rules govern access and sharing.

## Geometry and economics

`ProjectionSurface` receives normalized floor bounds in `[0,1]`, signed height in `[-1,1]`, controlled tones, labels and stable exact keys. It returns a selection key, not an economic number. Exact decimal strings and nanosecond clocks stay outside floating-point geometry. Degenerate bounds represent instants, not filled mass rectangles.

**Plan view**, **Perspective view** and **Reset camera** change presentation only. The Perspective entry uses fitted, orbitable oblique 3D with parallel projection: no distance foreshortening. Fit the fixed normalized signed domain, not the current data extrema; independent axis scales are disclosed. Short collision-spaced tick labels link to the full calibration key, with touch pan/orbit/zoom/reset controls. A supplied plan preserves the existing 2D visualization; otherwise the built-in plan is an exact-key planar matrix. Exact rows and accessible selection remain available independently of WebGL.

Reject smooth category surfaces: interpolation between cohorts, contracts or sides invents intermediate categories and apparent mass. Draw discrete bins/cells with explicit boundaries and exact-key picking. A published pulse is an event/publication, not persistence across an interval; neither temporal extrusion nor a bright trail proves resting liquidity.

Keep these economic fences independent:

- CVD comparisons use matched increments and compatible populations/clocks, not returns, positions or arbitrary accumulated endpoints. Preserve gaps, unknown sides and bounded coverage.
- Historical resting liquidity, executed flow, reported forced orders/fills, reported thresholds and modeled zones are different evidence classes, not interchangeable heatmap labels.
- Scenario, side and price role remain explicit and separate. One stable scenario family can span several sample times; changing cut-specific assumptions does not create a new family. The selected exact cut supplies its own assumptions and values. Structural alternatives remain separate and nonadditive; do not blend trigger/mark/other price roles or scenario currencies.
- USD, USDT, USDC, base quantity and settlement units remain distinct. Native identities, source/generation, receive versus exchange clock, and admitted delivery prefix are independent fences. Matching labels or geometry cannot repair a mismatch.
- Missing, stale, partial, unavailable, resource-limited and omitted are not zero. A projection cannot supply unsupported values or expand the admitted time/population window.
- Native continuity identifiers and liquidity hashes identify recorded provenance; they do not certify market-wide depth, continuous persistence or current authorization.

## Renderer alternatives

| Option | Appropriate role | Trade-off and decision |
| --- | --- | --- |
| Three.js | Scene/camera abstractions, maintained GPU resource tooling | Upstream MIT licensing is not evidence/data permission. It is not imported here; avoid a new scene framework for this bounded projection. Its convenience would not remove exact-key, disposal, accessibility or context-loss obligations. |
| Direct WebGL2 (GL2) | Bounded discrete oblique 3D marks with a small shared renderer | Keep rendering state local and geometry normalized. Explicit resource/context handling is required; GPU output is never an economic oracle. No idle animation loop or native renderer replacement. |
| SVG / DOM plan | Small exact-key categorical matrices, inspectable labels and keyboard-operable selection | Prefer a legible planar fallback and exact table over dense DOM growth. Do not imply a large population by duplicating marks; disclose bounds/omissions. |
| Existing native Canvas | Established native historical depth, flow and chart ownership | Retain the native renderer and its successful-paint, clock/prefix, frozen and exact-inspection contracts. Rewriting it for perspective would expand scope and risk without supplying evidence. |

Parallel projection preserves comparative sizes without distance magnification, but orbiting still changes screen lengths and occlusion. Plan and exact inspection remain the comparison reference. Select finite bounded rows, avoid unnecessary geometry rebuilds/copies, and render on data, camera, size or theme changes rather than continuous idle frames. Qualify the actual implementation; no library choice guarantees speed or accuracy.

Renderer qualification uses the real collector's context/renderer detection, not an acceleration claim from a launch flag. Portable Chromium/SwiftShader and optional headed `PR9_GPU=metal` on a compatible physical Mac are separate configurations; software, unknown and unavailable renderer results stay explicit. `PR9_FILM=1` is a separate private recording run, not a comparable no-film timing sample. The walkthrough Player reads explicitly chosen local `production-walk.webm` and `walk-chapters.json`; it neither connects to the workstation nor grants admission. Raw film, clocks, receipts and measurement/reviewer outcomes never enter this outgoing packet.

## Inspiration and explicit non-goals

These are external design/research references, not imported data or permission to copy assets, code or financial claims:

- [CoinGlass aggregate liquidation heatmap API](https://docs.coinglass.com/reference/liquidation-aggregate-heatmap): take clear price/time/intensity framing and explicit model context. Do not take an implied complete liquidation map, provider values, predictive certainty or a license to fetch them.
- [Bookmap heatmap knowledge base](https://bookmap.com/knowledgebase/docs/KB-SettingUpAndOperating-HeatmapMainChart): take a readable historical-liquidity field and visible contrast controls. Do not confuse resting orders with executions, infer future liquidity or stretch the current book backward.
- [zadescoxp/order-flow-screener](https://github.com/zadescoxp/order-flow-screener): take the idea of concise comparative scanning with drill-down. Do not import code/assets without separate license review, copy signals, assume category comparability or create trading actions.
- [ParaView color mapping](https://docs.paraview.org/en/latest/ReferenceManual/colorMapping.html): take declared scalar ranges, separate missing values and legible color legends. Do not use scientific-looking color to hide rescaling, smooth discrete classes or imply calibrated uncertainty.
- [Cleveland and McGill, Graphical Perception](https://doi.org/10.1080/01621459.1984.10478080) and [Heer and Bostock, Crowdsourcing Graphical Perception](https://idl.cs.washington.edu/papers/crowdsourcing-graphical-perception/): use positional comparison and test real reading tasks. Do not extrapolate a study into a claim that perspective volume or color permits exact financial comparison, or that this interface has been user-validated.

The decision is measurement-first inspection, not a forecast, account-exposure census, execution system or replacement for source/rights review.
