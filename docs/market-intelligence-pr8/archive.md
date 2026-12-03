# Offline archive maintenance

The archive CLI imports **existing local BTCUSDT ZIPs and their named SHA256
sidecars**. It does not download, schedule work, infer permissions from public
availability, or touch native workstation recording state. Listing, validated
archive rows, controlled fixtures and real-time delivery evidence are different
claims.

## Operator commands

Use an existing private destination filesystem and an independently approved
private grant. These commands describe the workflow; they do not authorize
acquisition or bypass disk admission. Before materializing anything, obtain the
destination filesystem's current capacity and free space and apply the reserve
formula below. A preexisting reserve deficit denies even a small write.

```sh
python -m src.market_intelligence init --root "$CATALOG"
python -m src.market_intelligence plan --mirror "$MIRROR" --window fixed2025
python -m src.market_intelligence plan --mirror "$MIRROR" --window rolling
python -m src.market_intelligence backfill --root "$CATALOG" --mirror "$MIRROR" \
  --window fixed2025 --grant "$PRIVATE_GRANT"
python -m src.market_intelligence coverage --root "$CATALOG"
python -m src.market_intelligence history --root "$CATALOG"
python -m src.market_intelligence coverage --root "$CATALOG" --bundle "$BUNDLE"
python -m src.market_intelligence coverage --root "$CATALOG" --known-ns "$KNOWN_NS"
python -m src.market_intelligence rollback --root "$CATALOG" --bundle "$BUNDLE" \
  --reason 'operator-reviewed restoration'
```

`fixed2025` is `[2025-01-01,2026-01-01)`. `rolling` is `[D−365 days,D)`,
where D is today's UTC date, not the same date last year. Neither includes an
open UTC day. Alternatively use both `--start YYYY-MM-DD --end YYYY-MM-DD`;
the end is exclusive. Repeat `--leg spot|um` and
`--product aggTrades|trades|1m` to choose streams. Defaults are both legs,
aggregate trades. Plans are read-only and never initialize a catalog.

An import records a durable attempt, including missing inputs, rejection,
cancellation and unchanged/no-op runs. A partial calendar can publish a
**gapped** snapshot; failure of any selected object or overlapping daily proof
input cannot publish part of that attempt. Missing mirror files do not retract
previously qualified facts. Retained facts inside the new window remain selected;
even an entirely missing new window publishes explicit gap coverage and advances
its requested bounds, rather than retaining yesterday's window.
Use `history` for attempts and publication events. Rollback publishes a new
knowledge event; it does not rewrite what was known before it.

## Exact local mirror

Supported inputs, always requiring the adjacent `.zip.CHECKSUM` file:

* `MIRROR/{spot|um}/{aggTrades|trades|1m}/BTCUSDT-PRODUCT-PERIOD.zip`;
* the official tree rooted at `MIRROR/data/` or `MIRROR/`:
  `spot/{daily|monthly}/PRODUCT/BTCUSDT/NAME.zip` or
  `futures/um/{daily|monthly}/PRODUCT/BTCUSDT/NAME.zip`;
  minute candles use `klines/BTCUSDT/1m/` and `BTCUSDT-1m-PERIOD.zip`;
* an installed acquisition module's committed selection in
  `MIRROR/.acquisition.sqlite`, whose immutable raw revision includes both ZIP
  and sidecar. A selected corrupt acquisition revision is an error, never a
  reason to fall back to another pathname.

PERIOD is `YYYY-MM-DD` or `YYYY-MM`. No recursive Parquet glob, arbitrary URL,
symlink input, or ambiguous legacy duplicate is admitted. An incomplete pair is
missing, not an empty archive. Plan inventories named pairs using selection-ledger
metadata and file stats only: it reads neither ZIP nor sidecar bodies, and its
`listed_only` status never certifies them, even for a previously acquired pair.
Import first checks the scoped inventory's operation count, stat byte totals and
per-file limits, then rehashes **actual ZIP bytes and the sidecar bytes on every
run**, including apparently unchanged files. Inspection pins a selected immutable
acquisition revision; subsequent reads cannot silently select a different revision.
A checksum must contain exactly the expected filename. ZIPs are converted by the audited
archive codec: SHA256, ZIP/CRC/member/schema, exact units/economics and full
Parquet readback all precede publication.

Monthlies win calendar selection over their overlapping dailies, per leg and
product. Before that supersession, every overlapping local daily alternative
and every previously published daily selection must have identical per-day
codec logical digests, row counts and ID/time endpoints. This includes partial
daily alternatives; a mismatch stops publication rather than erasing evidence.
A changed source for the **same period** is an explicit new source revision;
prior source identity is retained in metadata and old manifests remain pinned.
A differing ZIP wrapper is not itself an economic conflict.

A corrected daily and a matching new monthly are **not** allowed to erase an
older disagreeing daily in one default import. Use an explicitly reviewed
two-step selection: first run the same bounded command with `--cadence daily`
to publish corrected validated dailies (and explicit gaps where unavailable),
then rerun with default `--cadence canonical` to prove the monthly against that
new daily selection. Both publication events and the old pin remain available.
`daily` changes calendar selection only; it disables no validation.

## Private authorization and disk admission

The import accepts an operator-owned regular JSON grant file with mode `0600`
(no group/other access), not a browser-supplied grant. It uses the existing
`policy.Grant` fields:

* `id`, `source="binance_archive"`, `population="BTCUSDT"`,
  `purpose="private_local_research"`, `status="granted"`;
* `operations=["archive","checksum"]`, explicit `archive_legs` and
  `archive_products`;
* ISO `start_date` and exclusive `end_date`, an existing private
  `destination_root`, integer `expires_at_ns`, and an independent
  `rights_reference`;
* positive integer `max_requests`, `max_bytes`, `max_request_bytes`,
  `max_seconds`, `max_partition_bytes`, `max_staging_bytes`.

The document is an operator-installed authority record, **not an automatic
approval template**. Local import generates no HTTP requests: `max_requests`
caps two source-file operations per input pair, including overlap proof inputs.
`max_bytes` caps the actual raw ZIP and checksum bytes read for source identity
once per pair; `max_request_bytes` caps each such file. Repeated pairs count again,
not as free proof inputs. Inventory admission happens before resolving or hashing
any selected pair. Every source read reserves its bytes first and is bounded by
the inventoried size; replacement, growth or truncation aborts rather than
extending that reservation. Network acquisition has separate cumulative accounting.

These source-byte limits are **not a total filesystem-I/O allowance**. Normalized
proof, codec and publication work have separate bounds: selected and checkpoint
Parquet cannot exceed `max_partition_bytes`, acquisition metadata is capped at
1 MiB, checkpoint receipts at 4 MiB, and rollups at the smaller of 8 MiB and the
partition limit. Proof reads pin stat identities and cannot read past their
admitted lengths. Codec work is limited to the admitted ZIP length, the decoded
CSV ceiling below and the output partition cap, with deadline/cancellation checks
throughout. Retained catalog facts are revalidated at their recorded lengths;
transfer and catalog revalidation stop at the admitted length even if a file grows.
All phases share the grant's `max_seconds` and expiry fences.
The programmatic API accepts a trusted `Grant` instance or a private grant-file
`Path`; requesters must never obtain that capability.
Catalog and mirror directories must be operator-controlled and protected by
mode `0700` themselves or a verified private ancestor. Unsafe existing paths
are rejected, never chmodded. CLI `init` creates a new catalog root as `0700`.
Private staging directories and receipts use `0700`/`0600`; the isolated
conversion child uses umask `077`, without changing the application's umask.
An on-disk grant's owner/mode/inode/size/change identity is fenced throughout
import; replacement, editing or removal withdraws the running operation.

Requested streams/dates must be within scope. Importing a straddling monthly
object requires permission for its entire source month; otherwise only daily
candidates within the grant can be used. Destination identity, scope, wall-clock
expiry and a monotonic deadline are checked again during hashing, between
objects, and at the catalog's publication fences. Grant expiry on facts is
also checked by the serving path; old knowledge cuts do not revive rights.
The manifest exposes only a safe rights label and expiry, never a grant dossier
or private input path.

Absolute reserve is checked on the actual destination filesystem before staging
and before publication:

`free >= incremental peak + max(ceil(capacity/5), 2*largest partition)`.

There is no disk-bypass flag. Independent limits govern compressed input bytes,
decoded CSV (codec ceiling 32 GiB), and actual Parquet output. Conversion uses
the acquisition module's isolated, OS-file-size-limited child; the parent
rechecks deadline, cancellation, rights and real disk reserve while it runs.
The grant's output partition cap and the simultaneously retained stage/copy
are reserved, not an invented fixed ratio between CSV and Parquet sizes.
Selected acquisition Parquet is reused only after its metadata and actual
bytes are verified against the raw source/sidecar identities; it is not
normalized a second time.

`plan --root "$CATALOG" ...` reports actual filesystem used/free bytes,
which already include retained raw revisions, checkpoints, superseded objects
and unrelated allocations. Listed source bytes are reported separately, not
mistaken for additional free capacity. On separate mirror/catalog filesystems,
their available space is not pooled. Each added checkpoint consumes real space;
admission is repeated through staging and publication.

## Resume, selection and coverage

Successful conversions become immutable, fsynced per-object checkpoints under
`CATALOG/archive-checkpoints/`, keyed by source SHA, sidecar SHA, logical key and
codec/library version. Receipts and Parquet are independently checksummed on
reuse. Failure or cancellation preserves completed checkpoints, not a partial
current manifest. Restart the same `backfill` command to reuse them. Temporary
partial conversions are never selected. Checkpoints deliberately remain outside
catalog object GC so an interrupted import can resume; retain this private tree
while restart is required. No command here automatically deletes retained data.

Retention is explicit: catalog GC does not own raw acquisition revisions or
these auxiliary checkpoints. For bounded cleanup, stop acquisition/import jobs,
hold `Catalog(root).writer("archive-checkpoint-maintenance")`, and review one
**exact** child of `root/archive-checkpoints` at a time. An abandoned
`.staging-*` child is never selected. A completed 64-hex checkpoint may be
removed only after deciding that its restart optimization is no longer needed;
published catalog objects are separate copies. Verify containment, nonsymlink
directory and the receipt's exact identity first; never recursively delete the
mirror, `objects`, manifests, or a caller-selected arbitrary path. Keep jobs
stopped until the reviewed removal is complete. If later needed, a removed
checkpoint requires revalidation from retained authorized inputs. Rights
withdrawal requires an approved purge of raw/auxiliary copies and backups as
well as catalog revocation; GC alone is not a withdrawal procedure.

Each selected archive also publishes `rollup:LEG:PRODUCT:PERIOD`: a private,
bounded minute/day summary linked to the exact parent Parquet SHA, source SHA
and checksum SHA. Its rights expiry and half-open selection are inherited from
the parent. Parent and companion publish in the same atomic snapshot;
daily-to-monthly cutover removes old daily companions from that selection.
Weekly/yearly serving scans these small summaries, not annual tick populations.
Absent bins remain missing, not zero. Each companion is capped at 8 MiB, with
16 MiB plus receipt overhead reserved before building. Unchanged parent and
companion bytes are reused without copying them back into the object store.

Publication merges unrelated archive streams and evidence facts. Archive keys
are `archive:LEG:PRODUCT:PERIOD`. Each selected fact has integer nanosecond
`selection_start_ns` and `selection_end_ns`; these **half-open** bounds may clip
a monthly file. A rolling update removes expired days even when the same
immutable monthly bytes still intersect the window. Readers must intersect
these bounds with the request, not infer selection from the filename.

`context.archive` persists the latest requested `start_ns`/`end_ns` and scope.
Its merged `coverage["LEG:PRODUCT"]` entries each retain their own integer
`start_ns`/`end_ns`, so updating one stream never clips another stream to its
window. Coverage intervals distinguish `validated_rows`,
`missing`, `empty_unverified`, `partial_minutes` and `seam_gap`; none is a
fabricated zero-volume observation. Adjacent day/month boundaries check time
and ID ordering; overlaps/regressions reject, holes are visible. Sparse UM raw
trade ID domains stay explicitly diagnostic rather than becoming fabricated
missing executions. Aggregate constituent ID gaps are separate seam diagnostics.

Day counts, Monday-anchored seven-day weeks and exact calendar-year counts are
reported independently. A single valid day can never give a complete week or
annual badge. `calendar_complete` and `annual_complete` mean populated,
seam-qualified selected archive calendar days, **not independent certification
that all market activity was captured**. The metadata states that distinction.
Minute-candle days require 1,440 validated minutes. Old bundles and as-of pins
retain their original selection and coverage.

### Reproducible offline calendar and reserve controls

Construct `ArchiveSpec` values from calendar rules alone: all months of a closed
year for each leg, then a separate year-long window crossing a leap February.
For that second case, omit the UM February monthly and supply each of its daily
dates instead. `plan_inventory` needs no ZIPs, checksums, source responses or
network access. For each leg, require exact half-open window endpoints, contiguous
positive intervals, no missing days and only `listed_only` statuses. Check the
selected periods and per-leg object counts against the authored calendar.
Calendar completeness here is not validated archive coverage or a byte estimate.

Independently exercise reserve denial by substituting authored disk capacity
and free-space values into `admit_space`: choose free space below the computed
reserve before adding a positive materialization peak. Expect `ResourceLimit`;
do not copy a workstation measurement into the fixture. These controls are
`test_authored_listing_calendar_never_certifies_source_bytes` in
`tests/test_intelligence_backfill.py` and
`test_preexisting_reserve_deficit_denies_materialization` in
`tests/test_intelligence_policy.py`. Run those named tests with pytest in an
offline development environment; they grant no source access.

## Public Python API and other ingestion

```python
from datetime import date
from pathlib import Path
from src.market_intelligence.catalog import Catalog
from src.market_intelligence.backfill import backfill, coverage, plan

# Explicit operator initialization is separate: Catalog(root).initialize().
bundle = backfill(
    Catalog(root), Path(mirror),
    start=date(2025, 1, 1), end=date(2026, 1, 1),
    grant=Path(private_grant), legs=("spot", "um"), products=("aggTrades",),
    timeout=3600, cancel=None,
)
```

`plan(mirror, *, start, end, legs, products)` returns a local listing control;
`plan_inventory(specs, *, start, end, legs, products)` performs only calendar
selection on supplied `ArchiveSpec` records; `coverage(catalog, *, bundle_id,
known_ns)` reads versioned metadata. No verification-disable switch is exposed.

When installed, `python -m src.market_intelligence acquire ...` delegates to
`acquisition.main`; its default is an offline plan, and explicit `--execute`
requires its own bounded source authorization. Prefer
`python -m src.market_intelligence.acquisition --help` for that separate scope.

Evidence packets use the separate vetted authority/import boundary:

```sh
python -m src.market_intelligence.evidence authorize --root "$CATALOG" --config "$PRIVATE_CONFIG"
python -m src.market_intelligence.evidence import --root "$CATALOG" --packet "$PACKET" --grant "$GRANT_ID"
```

The equivalent installed dispatcher is `python -m src.market_intelligence
packet ...`. See [evidence format](evidence-format.md) and
[verification](verification.md). Packets cannot grant their own rights or
label arbitrary imported records as controlled fixtures.
