# Offline verification methodology

This page specifies **checks to perform**, not results from an unpublished run. It reports no private gate outcomes, reviewer dispositions, candidate identities or market measurements. Use authored fixtures and disposable local state only. A passing software check is neither source authorization nor a production-data, calibration or trading claim.

## Reproducible setup and focused checks

Use the [guide's existing locked offline environment](README.md#set-up-a-bounded-test-only-population), with dependencies already installed. Work from the repository root, unset `LOB_INTELLIGENCE_ROOT`, and keep generated receipts/logs/traces private outside version control. Do not install browsers, enable network-marked tests, invoke source probes or run acquisition/reconciliation against provider data. The `not network` selection is a test convention, not an operating-system network fence.

Choose the small group relevant to the behavior being reviewed. These commands name existing tests and exercise authored/local inputs; they are not substitutes for all original regressions:

```sh
unset LOB_INTELLIGENCE_ROOT
uv run --locked --offline --no-sync python -m pytest -q -m 'not network' \
  tests/test_intelligence_api.py::test_disabled_native_app_never_opens_catalog_or_changes_runtime \
  tests/test_intelligence_api.py::test_nonexistent_catalog_is_typed_unavailable_without_initialization \
  tests/test_intelligence_api.py::test_actual_archive_route_is_readonly_exact_and_revision_owned

uv run --locked --offline --no-sync python -m pytest -q -m 'not network' \
  tests/test_intelligence_catalog.py::test_old_pin_survives_new_publication_and_blocks_gc \
  tests/test_intelligence_catalog.py::test_rollback_is_new_knowledge_event_and_cannot_leak_future \
  tests/test_intelligence_catalog.py::test_revocation_is_global_and_cannot_resurrect_after_gc

uv run --locked --offline --no-sync python -m pytest -q -m 'not network' \
  tests/test_intelligence_population.py::test_sensor_gap_is_missing_not_zero_and_input_actor_scope_is_fixed \
  tests/test_intelligence_population.py::test_native_forced_roles_remain_distinct_after_public_projection \
  tests/test_workstation_ownership.py

(cd frontend && node --import tsx --test \
  src/intelligence-client.test.ts src/intelligence-plot.test.ts)
```

Require a zero exit status and inspect the selected cases, failures, warnings and skips. A skipped or unselected test is not a pass. Keep failures attached to their actual attempts; do not sum results across different revisions or turn partial execution into a completed gate. Stop before serving if population or build fails.

### Original regression methodology

Preserve the workstation's existing regression contracts alongside the intelligence additions:

| Surface | Existing regression families | Required reasoning |
| --- | --- | --- |
| Native ingestion and ownership | `tests/test_workstation_ingestion.py`, `tests/test_workstation_ownership.py`, `tests/test_workstation_api_runtime.py` | Intelligence reads must not acquire native source ownership, change selection or advance a source generation. Cancellation must join owned work before releasing resources. |
| Recording and replay | `tests/test_recording.py`, `tests/test_replay.py`, `tests/test_replay_binding.py`, `tests/test_replay_shutdown.py` | Preserve capture integrity, replay binding, cursor and shutdown semantics. Use authored captures, not a provider recording. |
| Accounting and native investigation | `tests/test_workstation_paper.py`, `tests/test_workstation_paper_perpetual.py`, `tests/test_workstation_journal.py`, `tests/test_workstation_research.py` | Sidecar reads/restoration must not mutate orders, accounting, journal or research ownership. Synthetic preservation does not certify funded operation. |
| Frontend lifecycle and shell | Existing `frontend/src/*.test.ts` and `frontend/e2e/` cases, plus `market-intelligence.spec.ts` | Keep source/task navigation, independent owners, replay/session behavior and stale-response rejection intact. Test the served production build, not only isolated rendering. |

Select focused existing nodes for the changed behavior and its direct callers; broaden only when the responsible verification owner calls for it. `tools/check.sh` is the repository's canonical offline driver: lint and formatting checks, offline Python tests, type checking, frontend checks and production build. Its `--fast` mode is a fixed smoke, not a replacement acceptance gate. Its default mode accepts pytest selections, but the other phases remain broad. Neither mode runs the separate browser gate. This page supplies no claim that any of those gates has run.

## Served browser checks

Build the frontend with `npm --prefix frontend run build`. For the no-catalog browser case, start a disposable server in one terminal, with a new state directory and no configured catalog:

```sh
set -e
umask 077
unset LOB_INTELLIGENCE_ROOT
CHECK=$(mktemp -d "${TMPDIR:-/tmp}/pr8-browser-check.XXXXXX")
CHECK=$(cd "$CHECK" && pwd -P)
uv run --locked --offline --no-sync python -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$CHECK/native-state"
```

In another terminal at the same repository root, using the same existing environment, run a single relevant case:

```sh
PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 \
  npm --prefix frontend run test:e2e -- market-intelligence.spec.ts \
  --grep 'default no-catalog' --workers=1 --retries=0
```

The populated intelligence cases own their own temporary synthetic catalog and loopback server. They do not use a personal catalog. For example, to check selector consistency independently:

```sh
npm --prefix frontend run test:e2e -- market-intelligence.spec.ts \
  --grep 'Separate view synchronizes' --workers=1 --retries=0
```

Other existing focused cases cover controlled production lanes and separate owners, narrow observed-flow scrolling, known-before withholding/publication refresh/pins, and late-generation rejection after replacement, hiding or navigation. Use their descriptive names with `--grep` to select the applicable journey. The fixture uses `PR8_PYTHON` if supplied, otherwise `UV_PROJECT_ENVIRONMENT/bin/python` or locked offline uv. Supply only your already installed environment. Keep Playwright traces and screenshots private; they can contain local identifiers. Stop only the disposable server you launched, and do not reset a shared server between cases to hide lifecycle defects.

## Four independent review dimensions

These are review questions and acceptance methods, **not past reviewer decisions**:

| Dimension | Offline method | Required boundary |
| --- | --- | --- |
| **Quantitative methods** | Reconcile authored execution members, aggregate/kline partitions and exact rational units under each declared clock. Check buy/sell/unknown conservation, eligible cohort support, threshold located/unknown mass, tier roots and per-side scenario conservation. Switch alternatives and compare mark, inspector and exact row without an extra click. | USDT remains USDT; raw/aggregate populations and scenario alternatives are not additive. Authored arithmetic cannot establish market coverage, calibration or prediction. |
| **Data engineering** | Exercise tiny checksum/schema/readback failures, selected-byte budgets before body work, file growth/replacement, grant withdrawal, crash-before/after-install attribution, canonical daily/monthly equivalence, cancelled attempts, pins and retention. Use local test transports and authored archives only. | Metadata listings are not body validation; content identity is not rights. No provider request or private grant is needed to test refusal and transaction boundaries. |
| **Technical architecture** | Verify typed disabled/missing behavior without initialization; immutable publication and per-content knowledge frontiers; one pin through projection/serialization; rights rechecks; child deadlines, cancellation and output caps; generation ownership and cache isolation. Check recognized data provenance separately from administrative rights metadata, including malformed/unknown facts. | A valid-time cut cannot backdate knowledge. Classification cannot replace serving authorization. A read-only sidecar is not global read-only native operation or hot-disable. |
| **Product and accessibility** | In Research and direct Microstructure entries, compare exact rows with actual rendered responses, selected marks and labels. Check clipped time × price extents, stable pre-pagination domains, distinct aligned source panels, unequal authored masses, keyboard focus and narrow chart-local wheel/keyboard scrolling. Inspect warnings and omitted rows. | A point/instantaneous extent must not become an invented interval. Viewport images do not prove hidden content, contrast certification, physical zoom behavior or screen-reader accessibility. |

Use `tests/test_intelligence_*` families for source/method edge cases and the existing frontend cases for exactness and interaction. A screenshot alone is insufficient proof of correct row selection or response ownership. If inspecting responses, bind the actual page-consumed bytes to URL, generation and completion; a separate API query is not that evidence. Conditional-cache validation needs the conditional request, matching representation/ETag and successfully consumed zero-byte response. An extraction error is not proof of an empty body. Compare served assets to the locally built assets without publishing local identities or logs.

## Controlled rollback and disable

After the guide's population step, while retaining its `RUN` and `CATALOG` variables, use a **different absent** state directory:

```sh
uv run --locked --offline --no-sync python -m tools.pr8_rollback \
  --population-root "$CATALOG" \
  --state-dir "$RUN/rollback-state" > "$RUN/rollback-result.json"
```

The tool copies the controlled seed into disposable state, uses the real routes over local ASGI transport and has fixed operation/resource bounds. Follow [rollback](rollback.md) for its full contract. Require a zero exit, `status: passed` and the tool's checks; the command's presence here is not evidence of success.

Review current restored facts at a compatible knowledge cut, a distinct new publication, stable old pins/history, current-rights revocation, unchanged source population and unchanged controlled native-owner/accounting/file state. Disable is checked using a separate app without `LOB_INTELLIGENCE_ROOT`; changing an existing process's parent shell does not disable it. Do not extrapolate paused synthetic-owner preservation to restart continuity, live sources or funded activity.

## Interpretation and handoff

A useful private verification record identifies the code and environment actually tested, selected commands, exit status, failures/skips, fixture class, limitations and cleanup ownership. Do not publish that record, local paths, receipt hashes or original browser artifacts as part of this packet. The maintained [walkthrough](walkthrough.html) contains only the ten controlled illustrations; [retention](retention.md) defines artifact handling.

No check here demonstrates a distributed production dataset, empirical cohort/liquidation calibration, full-market completeness, latency, returns or trading safety. Keep [coverage](coverage.md), [source authorization](acquisition.md), [evidence contracts](evidence-format.md), [protocol boundaries](protocol-capture.md) and [archive maintenance](archive.md) separate from software acceptance. No additional acquisition is a step in this methodology.
