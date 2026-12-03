# Market intelligence — software and controlled walkthrough

This packet describes four software workstreams: **historical archives, cross-market flow, positioning cohorts and liquidations**. It distributes software and ten controlled illustrations, **not a production market dataset, study results or a claim of production data coverage**. All illustrated values are authored test inputs, including exchange-shaped archive and observed-flow lanes. They are not measured market outcomes.

Start with the [illustrated walkthrough](walkthrough.html), [source/method coverage matrix](coverage.md) and [offline verification method](verification.md). The verification page is a reproducible procedure, not a published test-result ledger or certification.

## Boundaries before setup

- **Source authority:** format support, a public endpoint or a matching checksum does not grant acquisition, use, retention or redistribution rights. This walkthrough requires no provider connection, credentials, grant installation or re-acquisition.
- **Serving authority:** intelligence reads an explicitly configured local catalog and applies its publication, evidence-class and current-rights rules. Classification is not permission. GET navigation does not initialize missing data, import files or acquire a provider population.
- **Native authority:** intelligence controls do not control the native feed, capture, replay cursor or Paper. The surrounding workstation still has those ordinary capabilities: this is **not a globally read-only server or network sandbox**. Use a new isolated state directory and leave native controls alone.
- **Publication authority:** software acceptance, a controlled screenshot and permission to serve data are different decisions. Keep local receipts, logs, catalogs and browser traces private. Only the ten illustrations linked by the walkthrough are part of this packet.

## Set up a bounded test-only population

Run from the repository root with an **already provisioned locked environment**: Python `>=3.13,<3.14`, Node `>=22.22.0 <23`, npm `>=10 <11`, the Python lockfile environment and installed frontend dependencies. Browser verification also needs already installed Playwright Chromium. This offline recipe does not install dependencies or browsers. Stop if they are missing; do not substitute network installation. If your environment requires `UV_PROJECT_ENVIRONMENT`, set it locally to your existing environment rather than copying another operator's path.

Use an existing temporary parent outside every Git worktree. The producer requires an absent absolute destination under a private, user-owned directory. It refuses reuse of an existing catalog. The commands below create only controlled test data and isolated native state; they do not import a real archive.

```sh
set -e
umask 077
unset LOB_INTELLIGENCE_ROOT
RUN=$(mktemp -d "${TMPDIR:-/tmp}/pr8-controlled.XXXXXX")
RUN=$(cd "$RUN" && pwd -P)
CATALOG="$RUN/population"
STATE="$RUN/native-state"
uv run --locked --offline --no-sync python -m tools.pr8_population \
  --root "$CATALOG" > "$RUN/population-receipt.json"
```

The producer authors a fixed, bounded corpus: archive-shaped rows, sensor observations with an explicit gap, positions, forced-message examples and hypothetical scenarios across two publications. It has no external input or provider option. Authored economic inputs are deterministic; local publication clocks and identities are not reproducible constants. Historical-looking payload clocks are simulation clocks, not evidence of historical local availability. Quiet fixture bars are explicitly authored quietness, not verified venue silence.

Stop on any failure. The generated receipt and the catalog's `controlled-receipt.json` are private operator aids containing the local root, publication identifiers and exact clocks. Do not attach either to an issue, public screenshot or this packet.

Build the actual frontend from installed dependencies, then serve through the Python application, not a static-file server or Vite preview:

```sh
npm --prefix frontend run build
LOB_INTELLIGENCE_ROOT="$CATALOG" \
  uv run --locked --offline --no-sync python -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$STATE"
```

Open `http://127.0.0.1:8000/` in a fresh browser document without inherited live-source parameters. Keep the default synthetic source paused. **Do not add `--network`, request Ticker history, select live sources, start capture/replay or exercise Paper.** Omitting `--network` does not disable explicit ticker-history REST requests. For strict offline operation, use your existing outbound-network restriction as well as these controls. If the port is occupied, choose an unused loopback port; never stop another owner's process.

## Investigate the controlled evidence

1. **Research → Market intelligence → Datasets & coverage:** read class, source, units, selection, coverage and limitations before interpreting any chart. The corpus is **CONTROLLED · SYNTHETIC**. Missing, partial, stale, empty-unverified, resource-limited and omitted are not zero or completeness.
2. **Cross-market CVD:** compare signed flow and synchronized increment divergence. Select a mark and compare **Selected exact evidence**, the exact table and method disclosure. Preserve native buy/sell/unknown and quote units; USDT is not silently USD. Missing spans reset segments. Executions and their enclosing aggregates are alternatives, not additive trades.
3. **Cohort positioning:** inspect eligible support, freshness, skew, attrition and long/short/gross/net values. This is a declared population, not all traders or complete account exposure.
4. Compare **Forced liquidations** (reported orders/fills), **Reported thresholds** (account-reported levels) and **Liquidation zones** (conditional model scenarios). These are distinct evidence classes. In zones, change **Separate view** and require the visible side/scenario, selected mark, inspector and exact row to agree immediately. Alternatives are nonadditive; unknown support remains unknown.
5. Use **Microstructure → Cross-market CVD** and **Microstructure → Liquidation zones** for chart-adjacent inspection of the same research workflow. Neither entry changes the native source or grants a fresh-data guarantee. Check publication identity, paging and omitted-row warnings.

### Choose evidence time and knowledge separately

**Time basis** offers **Aggregate event time**, **Individual execution time**, **Published kline time** and **Observed flow evidence**. Use **Apply view** to submit the choice. Aggregate transaction time can assign an execution population to different minutes than native execution time. Kline timestamps and archive event times do not establish local historical knowledge. Sensor event/arrival clocks retain their own precision and gap semantics.

In **Time & publication**:

- **Valid start** is inclusive; **Valid end** is exclusive. **Known cutoff** is inclusive and limits locally admitted knowledge. Enter exact UTC-nanosecond strings, never rounded JavaScript numbers or a native replay cursor.
- For a controlled comparison, use the locally generated receipt's `default_start_ns`, `default_valid_ns` and `earlier_valid_ns`. Its `first_known_ns` and `second_known_ns` identify actual local publication frontiers, not historical receive times.
- Leave **Bundle SHA-256** blank to select as-known evidence by cutoff. To reopen a retained publication, use your receipt's corresponding bundle and compatible valid/known cuts. Do not publish those identifiers.
- **Apply view** submits the controls together. **Refresh current publication** clears bundle/time cuts; retain any desired selection privately first. Changing valid time cannot backdate knowledge, and a pin cannot bypass expiration, revocation or removal.

A broader calendar or annual resolution cannot manufacture observations beyond the authored fixture span. See [coverage](coverage.md) for source- and method-specific interpretations.

## Disable, reopen and roll back

To inspect disabled behavior, stop **only your own disposable server** in its terminal, then construct a new app without the environment variable:

```sh
unset LOB_INTELLIGENCE_ROOT
uv run --locked --offline --no-sync python -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$STATE"
```

Expect typed `not_configured` unavailability, not zero markets or fabricated fallback data. Do not configure an empty or missing path as a substitute for disable. Changing the shell environment does not hot-disable a running app. This recipe does not establish active-owner continuity through a restart.

To reopen a controlled review, privately retain the **whole catalog** and separately isolated native state under your retention policy. Set `CATALOG` and `STATE` to their retained canonical directories and repeat only the serving command. Do not rerun the producer over retained data or copy a database alone while its owner is active. A new producer run creates new publications rather than reopening the old view.

For a bounded disposable rollback exercise, follow [rollback](rollback.md). Rollback is a **new publication of retained authorized facts**, not history erasure, rights restoration or native-session reset. Never edit catalog pointers, erase journals, reset native stores or stop unrelated owners. Follow [retention](retention.md) before sharing or deleting any locally generated artifact.

## Packet map

| Need | Maintained packet |
| --- | --- |
| Illustrated research journey | [Walkthrough](walkthrough.html) |
| Software scope and source/method caveats | [Coverage](coverage.md) |
| Reproducible offline checks and four review dimensions | [Verification](verification.md) |
| Local archive selection and maintenance contracts | [Archive](archive.md) |
| Acquisition authority and resource boundaries | [Acquisition](acquisition.md) |
| Evidence schemas, provenance and clocks | [Evidence format](evidence-format.md) · [Protocol capture](protocol-capture.md) |
| Private artifact handling and recovery | [Retention](retention.md) · [Rollback](rollback.md) |

The acquisition and protocol packets describe separately gated capabilities, not extra setup steps or permission to qualify a provider. No real-data service, empirical calibration, trading safety or market edge is claimed here.
