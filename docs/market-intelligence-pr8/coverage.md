# Coverage: software contracts, not a market dataset

The four workstreams are **historical archives, cross-market flow, positioning cohorts and liquidations**. They are not four interchangeable feeds. The UI separates datasets, flow, cohort, forced, thresholds and zones; the liquidation outputs retain different meanings.

This distribution contains software and controlled illustrations. It distributes **no production market dataset** and claims no daily, annual, live or forward market coverage. Source names identify supported formats and methods, not collected observations, provider endorsements or permission to use a source.

## Source- and method-specific matrix

| Workstream / source or method | Software contract to verify offline | Controlled exercise | Population and authority boundary |
| --- | --- | --- | --- |
| **Historical archives** / Binance BTCUSDT spot and USD-M `aggTrades`, `trades`, `1m` ZIP formats | Named checksum and ZIP/CRC/schema validation; exact time-unit eras and Parquet readback; daily/monthly canonical selection without overlap; immutable publication/known cuts; rights, retention and bounded selected-object scans. | Authored archive-shaped rows, revisions, missing inputs, seam gaps, corruption, daily/monthly equivalence and mismatch, crash/recovery and rollback cases. | Format support is not validated provider content. Calendar selection, listed files, validated rows and market completeness are separate. No distributed real archive or production serving population; a checksum does not grant acquisition or redistribution rights. |
| **Cross-market flow** / archive raw executions, enclosing aggregates and klines; source-native observed-flow packets, including Binance/Bybit-shaped lanes | Preserve buy/sell/unknown, base and quote units, representation and clock. Use one representation per economic population. Separate observed from eligible subtotals, synchronize increment comparisons and reset CVD across gaps. | Authored cross-clock members, unknown sides, missing legs, source panels, non-USD quote units, metadata/FX gaps, sensor gaps and paged exact rows. | An observed-flow schema does not make a synthetic lane an observation. No venue-total, full-year, capture-completeness or live-latency claim. Archive timestamps do not recreate historical receipt clocks. |
| **Positioning cohorts** / fixed authorized membership and Hyperliquid-shaped public-protocol position/metadata inputs | As-known membership/revisions; long, short, gross, net and bias over declared eligible support; freshness, skew, attrition and empty/error distinctions; private-cell suppression. | Authored positions, stale/exited members, metadata mismatches, concentration, revisions, unknown inputs and privacy suppression. | A literal account or vault scope is not all traders, all child exposure or an atomic multi-account snapshot. No populated production cohort is distributed or claimed. Public visibility does not authorize wallet discovery or personal-account collection. |
| **Liquidations** / native reported forced-order/fill fields; account-reported thresholds; isolated-linear/tier scenarios | Preserve order, mark, bankruptcy and execution price roles; distinguish order/last/cumulative quantities, identities, selectors and contract/tier vintages. Keep reported facts, reported conditional levels and hypothetical zones separate; scenario alternatives are nonadditive. | Authored native-field distinctions, missing IDs, threshold null/suppressed mass, tier-boundary roots, reserve assumptions, unequal time/price bins and side/scenario selection. | No complete forced-order population, unique-order count, hidden inventory reconstruction or calibrated threshold distribution is claimed. Modeled zones are conditional scenarios, not observed liquidation mass or future fills. |

## Interpret values without broadening their scope

### Archives and flow

Retain source and object identity, representation, time-unit era, physical row count, active half-open selection and publication-known frontier. States such as `validated_rows`, `missing`, `empty_unverified`, `partial_minutes` and `seam_gap` have different meanings. Even calendar-complete selected files are not certification of exchange completeness.

Daily/monthly alternatives must not overlap economically. Raw executions and enclosing aggregates are alternative representations: do not sum them as additional trades. Aggregate transaction time, individual execution time, published kline time and sensor event/arrival time answer different questions. Precision projection is not exact timestamp equality; differing minute assignments are not automatically missing events. A historical valid-time filter cannot backdate local knowledge.

Keep native unknown-side quantities. Do not fill missing observations with zero or extend CVD through a missing segment. An observed subtotal describes its validated selected population; missing days withhold a complete-period total. Resource limits must produce explicit partial/unavailable states, not silent extrapolation. Plot pagination must disclose omitted rows and preserve a stable domain; a visible page is not the whole population.

### Cohorts and liquidations

Report expected, attempted, fresh and eligible support with exclusions and observation skew. Empty, stale, unavailable and suppressed do not mean the same thing. A cohort metric applies only to its declared membership and eligibility policy. Small or dominant private cells must not become identifiable through thresholds or chart inspection.

A forced-message field name alone does not establish a fill, unique order or complete liquidation feed. Preserve source field roles and selector/era qualifications. A source/account-reported threshold is conditional on that source's state, not a promised fill. A scenario zone depends on inventory, margin, mark, tier and reserve assumptions. Missing support stays null/unknown, and alternatives must never be added together. OI change and turnover alone do not uniquely identify hidden positions or a liquidation distribution.

The controlled corpus and [walkthrough](walkthrough.html) exercise these distinctions, not strategy returns, executable signals, predictive accuracy or empirical model calibration.

## Keep the authorities separate

| Authority | Decision it controls | What cannot substitute for it |
| --- | --- | --- |
| Source/data-rights owner | Source, population, products, purpose, operations, time window, destination, expiry/revocation and retention/publication terms. | Public accessibility, source-format support, tests or screenshots. |
| Storage/resource owner | Destination admission, reserve/peak budgets, backup, bounded conversion, quarantine and pinned-reader retention. | A small fixture, a proposed volume or an arithmetic capacity projection. |
| Catalog/serving owner | Validation and publication of already authorized facts; current rights checks; pins, bounded queries, restore and disable policy. | Evidence classification alone or an old publication pin after revocation. |
| Native workstation owner | Source, ingestion, capture, replay, Paper, accounting and safe process lifecycle. | Intelligence navigation, a sidecar rollback or a synthetic preservation test. |
| Software/publication owner | Review of code, reproducible checks and explicitly selected public materials. | Any implied provider license, operational deployment or trading approval. |

These are independent responsibilities, not instructions to acquire more data. The [offline verification method](verification.md) uses authored fixtures only. [Acquisition](acquisition.md), [archive](archive.md), [evidence format](evidence-format.md) and [protocol capture](protocol-capture.md) document contracts; they do not expand this walkthrough into provider qualification. [Rollback](rollback.md) cannot override current rights, and [retention](retention.md) governs private local artifacts.
