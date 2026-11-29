# PR3 native populations

## Qualification, not visual or financial approval

This work prepares **TEST-ONLY synthetic native evidence**. Generation completed; no RecordingReader verification, replay parity check, UI observation, financial reconciliation, build, test, lint, formatter or gate was run here. No service or network connection was started. No production backend, API, schema, store or existing fixture changed. This population does not replace the historical sparse comparison.

Inspected production inputs and contracts:

- [`demo.py`](../../src/workstation/demo.py): production venue metadata parsers, raw source-schema generation, explicit local source/gap controls, native projection and recorder pipeline.
- [`demo_memory.py`](../../src/workstation/demo_memory.py): the default demo is an in-memory replay source, explicitly `synthetic=True`, `recording=False`; bounds are 64 MiB of raw payload and 100,000 deliveries. It is not a durable capture or exchange history.
- [`demo-v3.json`](../../tests/fixtures/workstation/demo-v3.json): the only file in the inspected workstation fixture directory. CC0 invented market values; pinned native metadata is not current discovery or execution permission.
- [`recording.py`](../../src/workstation/recording.py), [`projection.py`](../../src/workstation/projection.py), [`ingestion.py`](../../src/workstation/ingestion.py), [`events.py`](../../src/workstation/events.py), [`wire.py`](../../src/workstation/wire.py): raw frames, local-control origin, source transactions, exact encoding, writer-owned projection and durable manifest contracts.
- [`test_recording.py`](../../tests/test_recording.py): its small storage fixture pairs an illustrative raw object with authored normalized events. It is a storage contract test, not suitable as a dense adapter-decoded market population.
- [`test_replay.py`](../../tests/test_replay.py): native Hyperliquid raw book/trade fixtures use `RecordingProjection`, but the basic capture is only five transactions, one price per side and repeated trades. Useful replay-contract coverage, not many-minute visual evidence.
- [`benchmark_recording.py`](../../tools/benchmark_recording.py): consumes existing captures and measures their writer/replay handling; it does not establish a new price population.
- [`cli.py`](../../src/workstation/cli.py): `demo` generates and verifies; `inspect` verifies storage; `replay` accepts a capture and an ingest-ordinal/event-index seek. Native replay steps require `1..100000`; `--steps 0` is rejected. For this fixture, `--seek 1671 --steps 1` admits D1672 and stops instead of running to the end. No CLI verification was executed by the population preparer; the lead's subsequent check is distinguished below.
- Native Coinbase and Hyperliquid adapters, native precision policy, runtime capture registration, admitted trade-history reset/retention and candle replay tests were inspected. Python language-server lookup was unavailable; no Python server executable was installed.

### Existing supported evidence versus D3485

The [existing sparse pin](../terminal-b2-pr1/verification.md#exact-workload-and-ownership) is `synthetic-demo-v3-180s`, 38 streams, Coinbase `coinbase:advanced-trade:spot:BTC-USD`, D3485/6970, 1m Session trades. The retained observation has two flat `60000` OHLC buckets, with `0.41` and `0.48` BTC volume. This is honest native sparse evidence, not dense range/overlap or unknown-side evidence.

Increasing the existing demo duration does not solve the content deficit: generated trade price stays at each instrument's fixed mid; quantities change at a small fixed price set. Coinbase/Kraken bootstrap one level per side; Binance/Hyperliquid bootstrap two. The demo already includes explicit bootstrap gaps, dedup inputs, multiple venues and independently supported Hyperliquid open-interest/signed-funding context. Those remain useful native contracts. They do not supply many nonflat minute candles, moving multi-price depth, or a dense known/unknown execution mix.

The new source therefore uses **demo metadata only**, not demo market messages, and does not reuse prototype code, population, economics or renderer output.

## Reproducible source construction

Run from the checkout root with its existing Python 3.13 dependency environment, setting `POPULATION_DIRECTORY` explicitly to a private output directory outside the checkout:

```sh
.venv-b2/bin/python tools/pr3_native_population.py "$POPULATION_DIRECTORY"
```

The [generator](../../tools/pr3_native_population.py) requires an explicit `DIRECTORY` argument; no output path is embedded in the public program and there is no network option. It rejects output inside the checkout, refuses to replace a capture or receipt, and rejects symlinked output directories/direct parents. Captured bytes, manifest, catalogs, checkpoints and `population.json` stay outside the repository; no personal recordings are read. A new reproduction needs an unused output destination, not an overwritten receipt. The generated source payload/order is deterministic; recorder creation/finalization wall clocks, SQLite/Parquet physical bytes and therefore manifest/source identity are not promised byte-identical across runs.

The retained preparation capture was produced before the explicit-directory CLI change, with `.venv-b2/bin/python tools/pr3_native_population.py` and that earlier generator's private sibling output default. Its original bytes and receipt were preserved; generation was **not rerun** after the CLI-only change. The generator hash below identifies the earlier bytes actually executed, not the current CLI revision.

The pipeline is native: `RawFrame` → `RecordingProjection.process_raw` → production `decode_frame`/venue adapter/reducer/normalizer → `Recorder.append_events`; raw frames also go to `Recorder.append_raw`. Local source-change and Gap envelopes use `local_control_ref` and native `apply_events`. The generator never constructs BookUpdate, Trade, candle, profile, footprint, heatmap or finished HTTP DTO payloads. Native `wire.dumps` encodes the ordered input identity digest; Recorder owns its existing persisted encoder/checkpoints.

### Exact inputs and units

| Input | Value |
|---|---|
| Recording session ID | `pr3-native-population-v1` |
| Named clock | `pr3-native-population-clock-v1` |
| Wall origin | `1793545279085000000` ns |
| Monotonic origin | `1000000000` ns |
| Tick cadence | `5000000000` ns; ticks `0..288` inclusive, 24 virtual minutes |
| Stream order | Coinbase book, Coinbase trades, Hyperliquid book, Hyperliquid trades, Hyperliquid reference, Hyperliquid context |
| Receive offset | `tick * 5000000000 + stream_index * 1000000 + 1000` ns for frames/gaps; source-change controls omit the final `1000` |
| Exchange event time | Frame receive wall minus `250000000` ns; each trade row adds `row_index * 1000000` ns |
| Exchange encoding | Coinbase exact RFC3339 nanoseconds; Hyperliquid integer milliseconds (the sub-ms remainder is absent); reference/context have **no exchange timestamp** |
| Market identity A | `coinbase:advanced-trade:spot:BTC-USD`: price USD/BTC; quantity BTC; no perpetual positioning |
| Market identity B | `hyperliquid:info:perpetual:BTC`: native quote USDT/BTC, quantity and OI BTC, settlement USDC; do not relabel the price as USD/USDC or merge with Coinbase |
| Stream IDs | `pr3-coinbase-btc-book`, `pr3-coinbase-btc-trades`, `pr3-hyperliquid-btc-book`, `pr3-hyperliquid-btc-trades`, `pr3-hyperliquid-btc-reference`, `pr3-hyperliquid-btc-context` |

Prices and quantities are source decimal **strings**, never binary floats. Coinbase's integer sequence starts at zero independently per stream connection and resets on recovery. Trade IDs are `9007199254741000 + tick * 3 + row_index`, intentionally above JavaScript's exact integer range; native normalized IDs/clocks must remain strings. All three prints in a frame share one receive pair but have independent exchange timestamps and event indices `0,1,2`.

The exact invented center is `60000 + ((tick // 12) % 8 - 4) * 11 + wave[tick % 12] * 2`, with `wave = (0,3,7,10,6,2,-4,-8,-5,-1,4,1)`. Every source book has 12 bid and 12 ask levels, at center ± `(2 + level * 2)`, `level=0..11`. Quantity is `(100 + (tick * 7 + level * 11) % 80) / 1000` BTC. Coinbase emits a snapshot on each connection start, then deletes removed prices with exact zero quantities and sets the new levels; Hyperliquid emits native bounded snapshots. Neither is external complete market depth; Hyperliquid's subscribed depth remains 20 with 12 populated levels per side, not full-depth coverage.

Each trade frame emits three prices, center minus one / center / center plus one, with quantities `(1 + (tick + row_index * 2) % 9) / 1000` BTC. Coinbase raw maker sides `SELL/BUY/UNKNOWN` normalize to taker `buy/sell/unknown`; Hyperliquid raw `B/A/UNKNOWN` follows its supported decoder mapping. `UNKNOWN` is a deliberate decoder-supported synthetic token, not a claim that the venue normally sends that literal. Unknown volume must not be assigned to buy or sell. Absent bid/ask execution in a price row is not an observation that a missing book/history span had zero activity.

Hyperliquid context is emitted on every tick: mark equals center; oracle equals center minus two; OI is `1000 + 5 * abs(tick % 96 - 48)` BTC; signed funding is `((tick // 12) % 7 - 3) / 100000`, a fraction per native `3600000000000` ns (one hour). These are independent context observations on receive time, not executed trades, funding payments, paper schedules or FX conversion evidence.

### Actually emitted gaps, not invented display labels

At Coinbase tick 96 and Hyperliquid tick 144, each instrument's book and trade input is replaced by its own native `Gap("pr3_synthetic_network_gap")`. These are recorded **synthetic supervisor-origin** events with `continuity_lost=True`, `capture_lost=False`, the affected stream identified and no fabricated missing ordinal range. They are not claims of a real network incident, malformed wire decoding, lost recorder bytes or a partial file. Those four frames never existed in the declared input population.

The following tick emits source-change controls in connection epoch 2, a Coinbase snapshot where required, and new trade frames. The recorded gaps/recovery cuts are real native envelopes. A partial/open/gapped UI state must still be read from the production response at its admitted prefix, never preassigned from this receipt.

`AdmittedTradeHistory` clears affected stream trades on Gap/source-epoch boundaries; it is count/byte bounded independently of the capture. Thus a 24-minute source does **not** promise 24 retained native candle buckets, uninterrupted history, or recovery of missing prints. Its many changing input prices allow nonflat OHLC/volume reconciliation in each retained epoch; the actual candle count, continuity and partial flags remain independent validation work.

## Generation receipt and independent-validation cuts

Generation returned a finalized manifest with `complete=true`, **1730 raw frames, 1744 batches, 2896 normalized events and 110 checkpoints**. Emitted payload counts: 576 BookUpdate, 1728 Trade, 289 ReferencePrice, 289 AssetContext, 10 Control and 4 Gap. Each instrument has 288 buy, 288 sell and 288 unknown prints over its full recording. These are generator/recorder results, **not independent storage or admission verification**.

| Identity | SHA-256 |
|---|---|
| Metadata fixture | `097e8104612d450ee491e470d235a9cef1e7456be13449384efd80f730d6d8f2` |
| Earlier generator bytes actually executed (before explicit-directory CLI) | `85bd3ee8e84bb9446e10ba09742ab8168ce2f1cc14384fe70bd47a5178e02dc4` |
| Ordered source inputs | `8e227dfc0160f559302c4506530e147ccddd54ba4f22c0b7047f551ece3e65e4` |
| This generated manifest | `daf20332613f44d7323e213dbbb7c4ec7ff239bb31e962c78bddf77a5a6c9398` |

The source-code identity recorded at generation is `workstation-source-sha256:e4dc57eaa9180cf75100fe1d60e654b581cc75ec0c6184656f2a88d5a1aaf23f`. This capture's native source identity is `recording:pr3-native-population-v1:daf20332613f44d7323e213dbbb7c4ec7ff239bb31e962c78bddf77a5a6c9398`. The runtime's opaque managed-source UUID is allocated when loaded and cannot be fixed in advance; select the catalog recording label/ID actually returned, not the session ID as an assumed UUID.

**Synthetic classification:** inspected runtime capture registration sets `recording=True` and recognizes synthetic captures only when `config.fixture_version` is `2` or `3` and `fixture_sha256` is present. This recording uses those established markers truthfully for its unchanged version-3 metadata seed, with `fixture_use=metadata_only`, `population=pr3-native-population-v1` and a separate generator hash. Its provenance explicitly identifies invented wire events. The markers do **not** claim that its events are the standard demo population, that recorded market activity occurred, or that the manifest hash is the metadata hash. No registration/backend change is needed. The population preparer did not load the catalog; the lead subsequently reported actual registration as ready, synthetic replay, recording true, with six streams.

In **this source only**, each input emits exactly one nonempty batch, so delivery equals ingest ordinal. This is not a general native contract. Trade batches have event indices 0–2; source controls, gaps, book, reference and context batches have index 0. Seek admits the entire source transaction, not an individual trade row.

| Cut | Delivery / ordinal | Purpose and exact last receive wall ns |
|---|---:|---|
| Initial six streams | 12 | tick 0, `1793545279090001000` |
| Dense pre-gap sample | 552 | tick 90, `1793545729090001000` |
| Immediately before Coinbase gap | 582 | tick 95, `1793545754090001000` |
| Coinbase book / trade Gap | 583 / 584 | `1793545759085001000` / `1793545759086001000` |
| Coinbase new epoch / recovered book | 589 / 590 | recovered book receive `1793545764085001000`, exchange `1793545763835001000` |
| Coinbase trade epoch / recovered three prints | 591 / 592 | receive `1793545764086001000`; final print exchange `1793545763838001000` |
| Immediately before Hyperliquid gap | 872 | tick 143, `1793545994090001000` |
| Hyperliquid book / trade Gap | 875 / 876 | `1793545999087001000` / `1793545999088001000` |
| Hyperliquid new epoch / recovered book | 881 / 882 | recovered book receive `1793546004087001000`, exchange `1793546003837000000` |
| Hyperliquid trade epoch / recovered three prints | 883 / 884 | receive `1793546004088001000`; final print exchange `1793546003840000000` |
| **Primary prepared comparison prefix** | **1672 / 1744 total** | tick 276, `1793546659090001000`; future 72-delivery tail remains unadmitted |
| Terminal source prefix | 1744 | tick 288, `1793546719090001000` |

For D1672, use exact selected Coinbase spot BTC-USD, **Session trades**, **1m**, paused replay; the separate Hyperliquid perpetual selection is available for supported positioning and bounded snapshots. Do not combine different primary instruments or prefixes into a matched result. D1672 is a prepared validation target, not an observed UI state or a seek-latency certification. Keep the native 15-second mutation deadline unchanged.

### Checks reserved for the independent owner

With `CAPTURE` set locally to the generated recording directory, the commands below are the corrected independent-check interface. The population preparer did not run them. The lead subsequently reported the native CLI's rejection of the earlier `--steps 0` commands and an actual qualified source check using `--seek 1671 --steps 1`; the original comparison evidence is retained, and the native CLI was not changed.

```sh
.venv-b2/bin/python -m src.workstation.cli inspect "$CAPTURE" --limit 6
.venv-b2/bin/python -m src.workstation.cli replay "$CAPTURE" --mode normalized --seek 1671 --steps 1
.venv-b2/bin/python -m src.workstation.cli replay "$CAPTURE" --mode raw --seek 1671 --steps 1
```

Reconcile raw source frames and local boundaries through the native reader/replay against the same admitted prefix, independently of this generator's receipt. Compare exact selected-instrument prices, quantities, side attribution, OHLC/volume, unknown flow, depth and context units; inspect before/gap/recovered cuts separately. Preserve independent receive-clock, exchange-clock and delivery/event-index fences. Use full native monetary strings in evidence; do not substitute abbreviated labels or floating-point summaries for the exact values.

Runtime replay must remain one native owner per document. Do not inject controls/state, author finished DTOs, prefill candles, merge missing history, change retention/deadlines or assert that retained samples prove absence. The preparation does not test extreme monetary widths, rapid delivery, zero-volume candles, lost captures, every venue, live resilience, native admission completeness or financial correctness. Any native financial discrepancy found by the independent reconciliation must be recorded as a pre-existing/native blocker, not repaired or cosmetically hidden by this population task.
