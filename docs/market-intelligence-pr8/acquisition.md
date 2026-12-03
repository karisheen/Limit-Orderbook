# Bounded archive acquisition

`python -m src.market_intelligence.acquisition` plans offline by default. It does
not install permissions, contact a source, initialize a mirror, or imply that a
listed archive is complete market coverage. This is an explicit, private, local
research operation, not an annual grant, scheduler, REST bridge, or live feed.

```sh
python -m src.market_intelligence.acquisition \
  --mirror /private/operator-mirror \
  --start 2025-01-01 --end 2025-01-02 \
  --leg spot --product aggTrades
```

Dates are UTC and half-open. Repeat `--leg spot|um` and
`--product aggTrades|trades|1m` to select products. `--cadence monthly` requires
whole-month boundaries. Both the requested interval and the grant must cover at
most 31 days; at most 192 unique selections are admitted. The current incomplete
UTC day/month cannot be acquired. No default date range or product exists.

## Explicit authorization and resource gates

Execution adds **both** `--execute --grant /private/operator-grant.json`.
The mirror must already exist and equal the grant's destination root. A grant is
an operator-maintained local JSON object with these `policy.Grant` fields:

- `id`, `source: "binance_archive"`, `population: "BTCUSDT"`;
- `operations: ["archive", "checksum"]`, explicitly selected `archive_legs` and
  `archive_products` arrays;
- `start_date`, `end_date` as ISO dates;
- `destination_root` as an absolute private directory;
- `expires_at_ns` as an integer UTC epoch nanosecond expiry;
- positive integer `max_requests`, `max_bytes`, `max_request_bytes`,
  `max_seconds`, `max_partition_bytes`, `max_staging_bytes`;
- `purpose: "private_local_research"`, `status: "granted"`, and a nonempty
  `rights_reference` identifying independently retained approval/terms evidence.

Public accessibility is not permission. Unknown, denied, expired, out-of-scope,
annual/broad, or changed-in-place grants fail closed. No environment variable,
credential, URL argument, or built-in grant grants access. The existing disk
reserve remains mandatory: actual filesystem free space must cover incremental
peak plus the greater of 20% capacity and twice the partition budget. This
operation does not bypass the documented workstation disk hold.

Staging must cover **twice `max_partition_bytes` plus 1 MiB** for the raw archive,
validated Parquet, and metadata. Validation uses the existing archive codec,
including SHA, ZIP structure/CRC, schema, calendar/units, exact decimal checks,
and full Parquet readback. Conversion writes directly to a private disk stage in
an isolated process, with an OS-enforced `max_partition_bytes` file-size ceiling.
The process sets its own owner-only umask; the parent's umask is untouched.
Only bounded validation metadata crosses the process pipe: normalized month
contents never accumulate in memory. Decoder batches remain codec-bounded.
The parent rechecks the actual disk reserve, deadline and explicit grant file
every 25 ms throughout source hashing, conversion and readback. A changed or
revoked grant stops the child before publication. Disk exhaustion or a denied
oversized write removes only that attempt's partial and preserves the old pair.
Grant/rights files and destinations must be owner controlled beneath an
owner-only directory (or themselves owner-only). Daily shards are an explicit
alternative to monthly products under the same source rights and byte budgets,
not implicit authorization for an annual collection.

The mirror's SQLite ledger durably charges a request and its **maximum admissible
body bytes before I/O**: up to 4096 bytes for a checksum, and the smaller of the
request and partition caps for a ZIP. Charges are conservative, not a claim about
actual transferred bytes. Failed, missing, short, interrupted, and unchanged
requests receive **no refund**. This prevents a crash between receiving and
recording bytes from replenishing authorization. Mounted file reads have the
same conservative accounting. Grant identity and scope are fingerprinted;
reusing an ID with changed limits is denied.

`max_seconds` also bounds the entire acquisition grant's first-start-to-deadline
window in this adapter, not just individual HTTP requests. The durable deadline
survives restarts and is additionally enforced by a monotonic clock while a
process is alive. Wall-clock regression behind recorded accounting fails closed.
The earlier grant expiry still wins. Restarting does not renew
requests, bytes, or time. A new independently reviewed grant is required after
exhaustion. The ledger and retained mirror are operator state: do not delete,
edit, or replace them to reset accounting.

## Discovery and revision checks

Live execution does not crawl a bucket or call an unapproved listing endpoint.
It derives **only exact requested BTCUSDT day/month names** and asks the existing
Policy for fixed `https://data.binance.vision/` ZIP/CHECKSUM GET permits. Each run
rechecks the selected sidecars, including previously missing dates and already
published selections. A valid matching source digest skips ZIP transfer. A
changed source digest requires a new complete ZIP and successful validation.
Provider ETags, LastModified, filenames, and listing membership are not SHA256
proofs, publication times, or historical knowledge.

404 means a named gap, not zero trades; an incomplete pair never replaces a
selected pair. 403, 451, 429, all redirects, other non-200 responses, transfer
failure, malformed sidecars, invalid bytes, and resource exhaustion stop the
run. There are no redirects, retries, proxy/environment authentication, ambient
cookies, or automatic decompression. Earlier successful selections in that run
remain published; the failing selection retains its prior good generation.

When live access/listing is not permitted, pass `--inventory /private/inventory.json`.
This switches execution to **mounted inputs only**, with no network fallback.
The bounded JSON list contains at most 192 records and is at most 1 MiB:

```json
[
  {
    "leg": "spot",
    "product": "aggTrades",
    "period": "2025-01-01",
    "archive": "/mounted/provider/BTCUSDT-aggTrades-2025-01-01.zip",
    "checksum": "/mounted/provider/BTCUSDT-aggTrades-2025-01-01.zip.CHECKSUM"
  }
]
```

The operator supplies or refreshes that inventory; no recursive directory scan
or provider contact produces it. Only requested records are read. Paths must be
absolute local paths with exact expected basenames. Missing inventory entries
remain gaps; missing or invalid files fail. A supplied checksum is verified
against the actual copied bytes and is not an independent publisher signature.

## Immutable mirror and backfill handoff

Each validated raw generation has this layout (the leg prevents spot/UM basename
collisions):

```text
MIRROR/.acquisition.sqlite
MIRROR/.acquisition.lock
MIRROR/raw/LEG/PRODUCT/PERIOD/REVISION/
  BTCUSDT-PRODUCT-PERIOD.zip
  BTCUSDT-PRODUCT-PERIOD.zip.CHECKSUM
  validated.parquet
  metadata.json
```

`REVISION` hashes the archive digest and exact checksum-file digest. Files are
written to a unique private staging directory, fully validated, closed and
fsynced, then the entire directory is installed without overwriting a previous
generation. Only afterward does a FULL-synchronous SQLite transaction change the
selected revision. Readers never select two mutable adjacent filenames.
Publication records local monotonic knowledge time, not exchange event time.
Metadata retains source hashes, validation facts, grant reference, acquisition
mode and actual local acquisition time. No market-data completeness is inferred
from a successful file validation.

Backfill calls:

```python
from src.market_intelligence.acquisition import resolve_input

pair = resolve_input(mirror, spec)  # (immutable_zip_path, exact_checksum_bytes) or None
```

The resolver reads one committed selection and verifies both referenced raw
files before returning. A corrupt committed selection raises; it must never be
silently replaced by a legacy-directory fallback. `None` means no selected
acquisition generation, allowing the backfill operator's separately configured
legacy mounted input resolution. Retained immutable paths remain valid when a
new revision is selected. Backfill independently publishes its validated catalog
facts; raw-mirror publication is not itself a public query bundle.

Crashes during download or directory installation leave the old selected pair
intact. A crash after selection leaves the complete new pair. Restart marks
abandoned running attempts interrupted, preserves nonrefundable accounting, and
may reuse an already installed byte-identical generation. Old raw generations
are retained. Orphan staging/generation files are never reader inputs and are
not automatically deleted on restart; account for retained crash debris in disk
planning and have the operator inspect it before any separate retention action.

## Offline checks

`tests/test_intelligence_acquisition.py` uses authored ZIPs and an HTTP mock
transport, not venue contacts. It covers offline planning, sidecar-only no-op
reruns, changed revisions, rejected bytes/schema/names, incomplete pairs,
stop/gap HTTP distinctions, durable restart budgets/deadlines, mounted imports,
and actual subprocess termination during download and before/after immutable
directory installation. These controlled checks are engineering evidence, not
market acquisition evidence.

## Disk conversion reuse and operator recovery

Backfill can reuse `resolve_validated(mirror, spec, check=check)` instead of
normalizing the acquired ZIP again. This returns the selected Parquet path and
validation metadata only after both SHA256s and source/spec identities verify.
The reusable async `convert_bounded(spec, archive, checksum, destination,
max_output_bytes=..., max_archive_bytes=..., max_decoded_bytes=..., check=...)`
accepts disk paths and a caller's rights/deadline/reserve callback. The archive
codec itself is unchanged. Both resolvers accept a callback checked during
bounded-chunk hashing; acquisition journals its attempt before old-input hashing.

```sh
python -m src.market_intelligence.acquisition --mirror /private/operator-mirror --retention
python -m src.market_intelligence.acquisition --mirror /private/operator-mirror --recover-staging
```

The first command is a private, read-only retention review: each generation's
raw archive, sidecar, Parquet and metadata byte total is recorded separately,
including superseded generations. A recorded installation intent whose directory
is absent is not presented as retained bytes on disk (`present: false`).
Grant expiry, changed/withdrawn grant files, and missing external rights trigger
explicit review labels. Retention is not an extension of acquisition permission:
stop further use until independent retention/use rights are reviewed, and keep
these artifacts private. An external grant object without a tracked grant file
requires independent manual rights review.

The second command is an explicit deletion of **only acquisition-journal-owned
interrupted/failed staging directories**, under the acquisition writer lock.
An active conversion's file lease prevents removal; unrecognized files, symlinks,
unjournaled directories and all immutable raw generations are left untouched.
Deleted-byte counts and recovery outcomes are journaled. It never deletes an
active selected pair, superseded revision, catalog object, or pinned input.
Normal acquisition does not automatically perform this cleanup.

Catalog GC and historical knowledge cuts do **not** delete the raw mirror or
its validated outputs. Capacity planning must count every retained raw revision,
every validated output, catalog copies, and interrupted stages separately.
The actual-free-space admission observes that accumulated disk use; conservative
request-byte charging is not a disk-retention measurement. Removing immutable
generations needs a separately reviewed retention operation with catalog/input
references and rights considered; this command intentionally provides no such GC.
