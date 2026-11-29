# PR3 independent quantitative report

## Disposition and evidence boundary

**Native DTO comparison passed after bounded oracle corrections. The subsequent candidate display comparison also passed at the declared cut (addendum below).** This is deterministic, synthetic, offline test evidence—not exchange history, live readiness, execution validation, a deployment validator or a general-purpose economics oracle.

This report independently inspected the retained `quantitative-1.json`, `quantitative-2.json`, `dense-baseline-native.json`, `baseline-dense-display-stats.txt`, both `qualified-replay-{normalized,raw}.json` receipts and the original/reproduced `population.json`. It also inspected wire inputs, native tape values, storage-verification evidence and the relevant source contracts. Private receipts, runtime identifiers, paths and raw logs are intentionally not published here.

| Retained run | Actual outcome | Interpretation |
|---|---|---|
| Initial oracle | **9 disagreements / 154,090 comparisons**, 20 admissions | Preserved failure, not a pass; causes below. |
| Corrected oracle | **155,853 comparisons**, 20 admissions, **0 native discrepancies** | Two instruments, ten sequential admissions each, including repeated earlier prefixes and zero after full replay. These are correlated scalar/row/gate comparisons, **not 155,853 independent experiments**. |
| Storage inspection | Verified hashes, schema, counts and catalog | Does not certify source capabilities or economics. |
| Raw versus normalized replay | Both paused at D1672; identical cursor, book hash and state hash; complete capture, no incomplete reasons | Agreement at this cut, not proof that two implementations are independent or that every possible cut agrees. |
| Baseline visible display | POC `59,990.0`; VA `59,970.0 – 60,020.0`; volume `2.70`; VWAP `59,994.8`; delta `0`; `540` trades | Matches independent expected labels in the retained **baseline** text receipt. **Not yet candidate visual parity.** |

The oracle uses `RecordingReader` for verified storage decoding, then independent Decimal aggregations against ordinary native endpoints. It does not import generator arithmetic, native aggregation engines or browser stores as expected values. Shared storage decoding and shared written contracts remain dependencies. This report owner ran only read-only evidence inspection and small pure Decimal calculations: **no checker, server/session, network, test, build, lint or formatter was run here**.

## Population, clocks and admissions

The declared population has 1,744 deliveries, 2,896 normalized events, 1,730 raw frames and 110 checkpoints: 1,728 trades, 576 book updates, 289 reference prices, 289 asset contexts, ten controls and four explicit synthetic gaps. Each venue contributes 288 buy, 288 sell and 288 unknown-side trades over the entire capture. The six streams are Coinbase BTC-USD book/trades and Hyperliquid BTC perpetual book/trades/reference/context. Five-second cadence and 289 ticks span 24 minutes. A complete recording can faithfully record a source gap; capture completeness is not continuous market coverage.

The original and final-CLI reproduction receipts agree on ordered input hash, native counts, sides, cuts and metadata fixture hash. Their physical manifests differ; the reproduced capture is **not** silently substituted for the original source identity used by the native comparison. Representative arithmetic below used reproduced raw bytes with that matching ordered-input receipt and original native DTO/tape evidence, not a newly run decoder or checker.

**Clock negative not exercised:** none of the 1,728 trades crosses a one-minute bucket between receive and exchange clocks. Receive-time candle membership is checked, but these inputs cannot expose a receive/exchange substitution solely through changed 1m OHLCV. Exact references still differ: the D1668 first Coinbase print has receive wall `1793546659086001000`, exchange wall `1793546658836001000` (250 ms earlier) and receive monotonic `1381001001000`. Do not relabel the native `receive_utc` candles as exchange-time candles.

At cursor D1672, current book/ladder/analytics `asof` is D1667, receive monotonic `1381000001000`; last Coinbase trades are D1668, `1381001001000`; latest context/frontier is D1672, `1381005001000`. Thus book age is 5 ms and trade age 4 ms at this frontier. The latest context has no exchange timestamp. Cursor, evaluation time, book observation and trade time are not interchangeable.

| Coinbase prefix, in exercised order | Admitted prints / 1m bars | Book | Scope consequence |
|---|---:|---|---|
| D0 | 0 / 0 | Ineligible | Unavailable, not a zero-valued market. |
| D582 | 288 / 9 | Eligible | Pre-gap state. |
| **D583** | **288 / 9** | **Ineligible** | Book gap does not erase independent healthy trade evidence. |
| **D584** | **0 / 0** | **Ineligible** | Trade gap retires pre-gap trade/candle history. |
| **D590** | **0 / 0** | **Eligible** | Book recovery alone must not manufacture recovered trades. |
| **D592** | **3 / 1** | **Eligible** | First recovered prints: buy `0.008`, sell `0.001`, unknown `0.003` BTC; observed delta `+0.007` BTC. Rolling window still warming. |
| D1672 | 540 / 16 | Eligible | Comparison cut; 15 closed bars and one forming bar. |
| **Full D1744** | **576 / 17** | **Eligible** | 192 prints per side; rolling known-side delta `+0.012` BTC. |
| Rewind D582, then D0 | 288 / 9, then 0 / 0 | Eligible, then ineligible | Earlier/empty populations restored after full replay; no future retained prints/bars admitted. |

Hyperliquid follows D0 → D874 → D875 book gap → D876 trade gap → D882 book recovery → D884 first three recovered prints → D1672 → D1744 → D874 → D0. Corresponding print counts are 0, 432, 432, 0, 0, 3, 396, 432, 432, 0; candle counts 0, 13, 13, 0, 0, 1, 12, 13, 13, 0. Snapshot book eligibility does not imply event-flow eligibility.

## Exact arithmetic and distinct financial populations

Unless noted, examples are Coinbase BTC-USD at D1672, one-minute receive-time candles. Prices are USD/BTC, size/volume BTC and notional USD. Decimal inputs were read as strings; the calculations below did not round prices or quantities before aggregation. `…` denotes an explicitly abbreviated nonterminating ratio, not an omitted financial input.

| Primitive / population | Exact example and reconciliation |
|---|---|
| First retained 1m OHLCV, `[1793545740000000000,1793545800000000000)` | O `59961`, H `59977`, L `59939`, C `59947`, V **`0.117` BTC** from 24 prints. Buy `0.038` + sell `0.036` + unknown `0.043` = `0.117`; signed known delta **`+0.002` BTC**; notional `7014.89300` USD. Closed by time, but initial history is partial. |
| Forming last 1m OHLCV, `[1793546640000000000,1793546700000000000)` | O `60019`, H `60034`, L `60019`, C `60034`, V **`0.072` BTC** from 12 prints. Buy `0.022`, sell `0.030`, unknown `0.020`; delta **`-0.008` BTC**; notional `4321.94200` USD. `closed=false`. |
| Entire retained display population | 540 prints: O `59961`, H `60054`, L `59939`, last `60034`; buy/sell/unknown **`0.900 / 0.900 / 0.900` BTC**, volume **`2.700` BTC**, known delta **`0.000` BTC**. Exact notional **`161986.05900` USD**; VWAP `161986.059 / 2.700 = 59994.836666…` USD/BTC. Display `162.0K` is a rounded notional label, not a replacement amount. |
| Raw-side interpretation / quote valuation | D1668 wire maker `SELL` at `60032 × 0.007` becomes native taker buy **`420.224` USD**; maker `BUY` at `60033 × 0.009` becomes sell **`540.297` USD**; `UNKNOWN` at `60034 × 0.002` remains unknown **`120.068` USD**. Unknown contributes volume/notional but is not assigned to either signed side. Hyperliquid wire `B/A` means buy/sell directly. |
| Native price bin / half-open boundary | Oracle grid requests step `10`: the three D1668 prices `60032/60033/60034` belong to **`[60030,60040)`**, contributing buy `0.007`, sell `0.009`, unknown `0.002`, total `0.018`, delta `-0.002` BTC for those prints. Exact `60040` belongs to the next row, not this one. Their monotonic five-second bucket is `[1381000000000,1386000000000)`, currently trailing-partial. Boundary assignment is a contract calculation; this example does not claim an observed print exactly on every edge. |
| Native 60-second rolling CVD vs display running CVD | Rolling window `1321005001000` to `1381005001000` contains 36 prints: buy `0.063`, sell `0.069`, unknown `0.057` BTC; **CVD `-0.006` BTC**, not display running `0.000` over 540 retained prints. Buy/sell/unknown notionals `3781.760 / 4141.893 / 3421.345` USD; quote CVD **`-360.133` USD**. Full-capture admission gives rolling `+0.012` BTC; neither value is a venue-session total. |
| Native event OFI | Coinbase eligible 60-second **`+0.506` BTC** in the baseline DTO. Representative final quote transition moves bid `60022 × 0.105` to `60031 × 0.112`, ask `60026 × 0.105` to `60035 × 0.112`: best-quote OFI contribution **`0.112 + 0.105 = +0.217` BTC**. This is quote-event flow, not signed executed trade volume. Coinbase snapshot-flow field is null with `event_flow_source_use_event_ofi`. |
| Hyperliquid snapshot flow | At D1672 and full D1744, `snapshot_best_quote_flow` is **ineligible/null**, reason `book_window_warming`; event OFI additionally lacks exact event flow and continuity. Each replacement snapshot renews the continuity anchor, so regular snapshots do not establish the requested rolling event history. No synthetic positive snapshot-flow result is substituted. |
| Display POC / value area | Nearest-positive-10 grouping (half ties upward), not native floor bins. POC **`59990`** has `0.371` BTC. Greedy adjacent 70% VA gives **VAL `59970`, VAH `60020`**, enclosing `1.917 / 2.700 = 71%`. POC ties select lower price; equal neighboring expansion selects upper. Baseline labels match; candidate visible check remains pending. Native 60-second exact-price profile has no POC/VA DTO. |
| OBI / depth | Twelve retained levels per side total **`1.670` BTC bid and `1.670` BTC ask**: signed imbalance `(1.670−1.670)/(1.670+1.670)=0`; bid share **`0.5`**. Actual eligible zero, not missing-data substitution. Bid/ask quote depth **`100233.054 / 100277.166` USD** differs despite equal base totals. The fixture puts all levels inside each reported 5/10/25/50-bps band; this does not stress unequal band populations. |
| Current touch / spread / grouping | Native bid **`60031`**, ask **`60035`**, midpoint **`60033`**, spread **`4` USD/BTC = `400` native ticks** of `0.01`; spread bps exactly `4 / 60033 × 10000 = 0.6663002015558109706328186164…`. Top bid `0.112` BTC × `60031` = **`6723.472` USD**. Grouped ladder step `10` floors bids and ceilings asks; it must not replace the ungrouped current spread. |
| Hyperliquid OI / funding / denomination | Last context mark **`60033`**, oracle **`60031` USDT/BTC**, OI **`1180` BTC**. Last 1m OI samples `1165,1170,1175,1180` give O/H/L/C `1165/1180/1165/1180` BTC. Funding **`-0.00001` fraction per `3600000000000` ns (one hour)** = `-0.001%` for that interval, not an annual rate or cash amount. Price quote is **USDT**, collateral is the native token identity whose ticker is **USDC**; no USDT/USD/USDC conversion. On Coinbase selection this is `related_underlying`, not spot OI or an interchangeable exact-identity overlay. |

The baseline visualization uses price step **1**, 128 rows and 36 columns; the oracle's separately requested grid uses step **10** and its own retained window. Neither is the display-study nearest-10 profile. In the oracle D1672 grid, profile and footprint signed totals both equal `-0.012` BTC for that grid population; that is not a discrepancy with the different 60-second `-0.006` BTC or retained-display `0.000` BTC.

## Missing, unavailable and truncated evidence

- At D0, no admitted book/candles/trades or positioning history exists. An internal empty aggregation total of zero is not permission to show a valid economic zero. At D592 observed CVD can be available while full-window CVD remains gated by `trade_window_warming`.
- Coinbase candle coverage begins at `1793545764086001000` and ends at `1793546659086001000`; it is explicitly partial, retained-session-only, receive-time and discontinuous across source epochs. `closed_is_time_boundary_not_completeness` is material. No missing cohort members are reported for this single-instrument request; missing-cohort behavior is not demonstrated by that empty list.
- Native candle-store retention at D1672 is not truncated: 936 retained trades across the two markets, not 936 Coinbase prints. The baseline grid nevertheless reports `initial_partial_bucket`, `history_retention_truncated`, `trailing_partial_history`, `truncated=true`, `complete_window=false`. Candle retention and bounded visualization retention are distinct.
- The corrected oracle grid likewise reports truncated/partial history; at empty prefixes it records requested history unavailable and quiet-trade interval unproven. No blank interval is filled as zero, unknown taker flow is never silently signed, and current depth is not back-projected into missing history.
- Current book presentation omits zero levels on either side in this fixture. This does not prove full exchange depth in another source mode. Perpetual context is available here, not spot-native positioning, liquidation, queue priority or executable liquidity evidence.

## Preserved failures and bounded repair

1. **Initial ad-hoc DTO collection returned HTTP 422.** Its candle request used unsupported singular `instrument_id`; the established request accepts `instrument_ids`. The collector request was corrected; no API relaxation or backend change was made.
2. **Initial replay CLI failed:** `--seek 1672 --steps 0` is rejected because step count must be `1..100000`. For this recording, the corrected command is **`--seek 1671 --steps 1`**, which produced the retained D1672 raw/normalized parity receipts. The failed attempt is not represented as a replay success; the native CLI was not modified.
3. **Initial oracle: one denomination disagreement.** It compared collateral `asset_id` to ticker `USDC`. The native value is a token-qualified identity, while its ticker is USDC. Repair pins the fixture's native collateral identity and separately checks ticker, token index, network and contract; quote remains USDT and base BTC. This is not an alias or a currency conversion.
4. **Initial oracle: eight snapshot-flow disagreements.** Four eligibility expectations incorrectly said true and four expected sums were `0.482`, `0.506`, `0.072`, `0.482` instead of native null. The oracle had accumulated across replacement snapshots. Native book continuity renews on snapshots and analytics clears/reanchors on continuity changes. Repair checks raw-to-normalized update kind and independently resets the snapshot anchor/transitions; it retains exact sum/null assertions and adds warming-reason equality. Coinbase positive event-OFI cases were retained, not weakened.
5. **Initial evidence-tool lint had seven E402 import-order errors** across generator/oracle. The bounded repair follows the repository's existing path-bootstrap/import ordering; this is tooling hygiene, not a financial change. The later native comparison has its own retained report rather than overwriting the failed one.

The corrected receipt adds raw-kind/continuity and metadata checks, so comparison counts are not identical between runs. Shared native aggregation source hashes agree across both receipts; adapters/book/fixture are additionally pinned in the corrected receipt. Repairs were confined to evidence tooling, requests and reproduction documentation—**no production backend arithmetic, API, schema or unit changes**. This report does not promote tool success to candidate renderer success.

## Reproduce with explicit private operator paths

From the checkout root, using the already installed locked environment. Choose unused private destinations outside the checkout; do not reuse personal recordings, publish the outputs, or enable network/live sources. These commands document the actual offline route; this report owner did not execute them.

```sh
: "${PYTHON:?path to the existing project Python environment}"
: "${POPULATION_DIRECTORY:?new private output directory outside checkout}"
: "${RECEIPT_DIRECTORY:?private directory for new receipts}"
: "${STATE_DIRECTORY:?isolated disposable server state directory}"
: "${PORT:?unused loopback port}"
umask 077
"$PYTHON" tools/pr3_native_population.py "$POPULATION_DIRECTORY"
CAPTURE="$POPULATION_DIRECTORY/pr3-native-population-v1"
"$PYTHON" -m src.workstation.cli inspect "$CAPTURE" --limit 6 \
  > "$RECEIPT_DIRECTORY/storage-verification.json"
for MODE in normalized raw; do
  "$PYTHON" -m src.workstation.cli replay "$CAPTURE" \
    --mode "$MODE" --seek 1671 --steps 1 \
    > "$RECEIPT_DIRECTORY/qualified-replay-$MODE.json"
done
"$PYTHON" -m src.workstation.cli serve --port "$PORT" \
  --state-dir "$STATE_DIRECTORY" --capture "$CAPTURE"
```

While that **offline loopback** server is running, in a second shell with the same operator variables:

```sh
CAPTURE="$POPULATION_DIRECTORY/pr3-native-population-v1"
"$PYTHON" tools/pr3_validate_population.py \
  --capture "$CAPTURE" --base-url "http://127.0.0.1:$PORT" \
  --offline-server --display-prefix 1672 \
  --report "$RECEIPT_DIRECTORY/quantitative.json"
```

The oracle selects the unique ready synthetic recording by catalog label (or an explicit catalog-provided `--source-id` if needed), checks its verified identity and owns only its disposable sessions. A new capture has its own manifest identity. Generation alone is not verification; native comparison alone is not visible POC/VA parity. Remaining acceptance: compare the **candidate** production display at the same cut/identity/interval/grouping and preserve any differences, then obtain the separate visual/technical dispositions described in the [checklist](checklist.md).

## Integration addendum: candidate visible values

The earlier baseline-only disposition above is preserved as the original independent report. On the repaired, populated production application, the lead compared the same Coinbase D1672/1744 cut, single-primary display cohort, 1m interval, 10 USD display grouping and 70% value-area setting. The operator-opened Session stats showed **POC `59,990.0`, VAL `59,970.0`, VAH `60,020.0`, VWAP `59,994.8`, volume `2.70 BTC`, notional `162.0K USD`, delta `0` and 540 trades**. These match the independent expectations at display precision, not an assertion that floating display accumulators are exact native decimals.

The separate 30s native footprint at 5s buckets/5 USD price step returned **SELL `0.004`, BUY `0.002`, UNKNOWN `0.006` BTC** in the row with lower bound `60005` at source monotonic `1355000000000 ns`. A separate final-bundle document widened the inspector to 640 CSS pixels with the keyboard, selected that same native time and row and exposed all four table cells simultaneously. Its source and generation were matched to the actual successfully painted native response; one unavailable response body was retained, not used as a match. The [occupied table and selected/current comparison](gallery.md#native-occupied-exact-table-and-historicalcurrent-separation) are unscaled application pixels. Neither the selected row boundary nor its display-formatted label is an observed order price.

The unchanged dense input did not cross a receive/exchange one-minute boundary. Separate new synthetic unit cases in `tests/test_workstation_candles.py` and `frontend/src/native-market-data.test.ts` put the exchange time on the opposite side of the minute from receive admission, with differing price/size and a rewind. Both passed through their respective native candle/display bridge owners. This strengthens the clock negative without advertising it as a historical observation or a property exercised by the dense screenshot.
