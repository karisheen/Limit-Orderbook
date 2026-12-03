# PR9.1 — instrument desk, not a scientific demo

The accepted design puts the measurement, its scale and its exact evidence together. The original PR9 presentation gave perspective too much space; PR9.1 keeps it where height or depth helps answer a question and gives plan views and exact tables equal standing.

## Three genuinely different candidates

These are design alternatives, not three skins or claims that all proposed interactions shipped.

| | A · Categorical inventory atlas | B · Price-aligned auction desk | C · Synchronized multi-market strips / ledger |
|---|---|---|---|
| Main field | Native-market columns × Long-only / Short-only / Mixed rows. Dense, discrete cells; pinned cohort labels. | Time × native-price field, price rail at right, side/scale tape above. Sampled resting depth and conditional risk remain separate instruments. | Vertically aligned population strips, each with its own zero/units; shared eligible interval column and a compact exact ledger below. |
| Selection | Cell → exact inventory row; metric and source/quote/snapshot selectors stay beside the matrix. | Observed boundary + price bin → exact cell; side, sequential slice and calibration controls stay on the plot edge. | Interval → synchronized spot/perpetual evidence rows; incompatible basis, clock or unit remains visibly unavailable. |
| Best question | “Where is this observed inventory concentrated?” | “At which observed time/price is this evidence located?” | “How do compatible populations differ over this exact interval?” |
| Cost | Contract labels require horizontal room; categories have no meaningful distance or interpolated surface. No time/price story. | Depth layers can occlude; a narrow screen cannot show full history, price ladder, book, tape and inspector at once. Samples do not prove persistence. | More vertical room and scanning; less immediate crossover reading than overlay. Tiny strips cannot carry exact precision; a ledger is mandatory. |
| Why not universal | Cannot honestly turn risk/depth into cohort categories. | Cannot assign an invented price axis to positioning or join incompatible clocks. | Cannot replace price-bin inspection or expose a crowded inventory matrix efficiently. |

```text
A   scope / metric       B   identity / side / scale      C   interval / clock / unit
    market market           observed time →                 spot strip       │
L   cell   cell          price │ sampled field               perpetual strip  │
S   cell   cell                │                             exact interval ledger
M   cell   cell          exact selected cell                 selected native row
    exact selected row
```

## Selected composition

**Chart-first charcoal instrument desk:** B's central measurement-field hierarchy, A's categorical discipline for positioning, C's interval/ledger discipline for flow. This is a task-specific composition, not an attempt to make every lane a heatmap.

- **Field first:** slim identity/evidence tape → large chart → compact selected-value rail → expandable exact evidence. No decorative cards or empty 3D stage. Existing navigation and native book/tape remain.
- **3D earns space only** when comparing discrete cohort heights, conditional scenario cuts or sampled depth slices helps. Keep **Plan view**, **Perspective view**, camera reset, exact picker and keyboard routes; occluded values remain reachable in plan and exact rows. Camera motion never changes the evidence.
- **Zero placement:** positioning Gross/Long/Short and depth use positive height domains; Net/Bias use signed domains. Risk uses signed height only for its signed method. Height remains normalized display geometry, never a financial calculation.
- **Reading hierarchy:** charcoal Graphite default only without a saved choice; sharp numeric typography; restrained jade/rose direction, amber/violet models, blue reported thresholds, silver focus. Text/shape also identify meaning. Retain all six themes and responsive layouts.
- **Limited screens:** prioritize one usable field and its readout; stack/collapse secondary detail, keep exact tables locally scrollable. Do not squeeze every panel into miniature charts or silently drop low-ranked rows.

**Costs retained:** perspective occlusion and camera-learning overhead; fewer simultaneous details on laptops; categorical label pressure; extra navigation for bounded slices; normalized magnitude cannot be read as an exact amount. Plan, adjacent scales and exact inspection mitigate these costs, not eliminate them.

## Sources studied and transfer limits

Study covered the following official hosted documentation, repository B.2 decision and private PR9 baseline research. It did **not** independently verify provider coverage, live feeds, current product interactions, latency, financial accuracy or physical-display readability. No vendor media or provider datasets were imported into the application or this packet; documentation examples are not acquired market evidence.

| Primary source | What informed this direction | What is not transferred |
|---|---|---|
| [HyperTracker hosted Position Heatmap documentation](https://docs.hypertracker.io/endpoints/position-heatmap.md) | Coin × trader-cohort inventory, long/short exposure, counts, bias and documented age filter: categorical density, not a landscape. | Its cohort definitions, “open interest” authority, age filter or coverage. Our observed inventory is not exchange-wide OI. No hosted app/API session tested. |
| [CoinGlass conditional/model heatmap guidance](https://docs.coinglass.com/reference/liquidation-aggregate-heatmap) | Time × price coordinates; model intensity is explicitly not dollars or actual liquidation amount. Models are not additive/comparable across versions. | Forecast certainty, actual forced volume, new model calculations or provider price candles. |
| [Bookmap main heatmap](https://bookmap.com/knowledgebase/docs/KB-SettingUpAndOperating-HeatmapMainChart) and [calibration settings](https://bookmap.com/knowledgebase/docs/KB-SettingUpAndOperating-HeatmapSettings) | Distinguish resting liquidity, executed-volume marks, BBO and last price; expose scale and absolute-vs-percentile cutoff meaning. | Automatic percentile scaling, smoothing, accumulated depth or carried-forward out-of-range estimates. Our sampled instants do not acquire continuous persistence. |
| [TradingLite official legacy site](https://tradinglite.com/) | Former browser-based GPU liquidity heatmap plus separate footprint/profile instruments: a useful chart-first reference. | The site says the service stopped and will not resume. No current service, feed or interactive testing is claimed. |
| Quantower [Time Statistics](https://help.quantower.com/quantower/analytics-panels/chart/volume-analysis-tools/time-statistics) / [Cluster](https://help.quantower.com/quantower/analytics-panels/chart/volume-analysis-tools/cluster-chart) | Per-bar statistics grid; paired data types; explicit warning that too many price levels become unreadable. | New aggregation/filtering, converting filtered/missing evidence to zero, or native bin changes. |
| Velo [chart](https://docs.velo.xyz/features/chart/overview/) / [table](https://docs.velo.xyz/features/chart/table/) | Coordinated panes and compact instrument table as a reading workflow. | Its venue defaults, cross-venue aggregates, saved-state semantics or update-rate claims. |
| [Original B.2 owner decision](../terminal-b2-pr1/decision.md#approved-visual-and-interaction-direction) | Measurement first, compact chart density, Graphite/Paper, contextual exact inspector, simultaneous native book/tape. | Historical design/PR1 acceptance is not PR9.1 acceptance or authority for new financial behavior. |

## Non-negotiable evidence grammar

Keep original keys, decimal strings, clocks, native market/contract/DEX/base/quote/source and current rights through inspection and handoffs. Separate reported events, reported thresholds, conditional models, resting depth and executed flow. Missing/withheld/stale/omitted is not measured zero. Do not bridge categories, gaps, reset segments or sample instants; never invent a price trace, heatmap value or client financial inference. Presentation adds no owner, request, provider access or trading action.

See [operator setup](README.md) and [qualification / baseline protection](qualification.md).
