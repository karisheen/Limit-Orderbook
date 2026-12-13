# Durable recording (storage schema 3; schema 2 readable)

`src/workstation/recording.py` is the storage implementation. It uses the existing
exact wire codec, shared `RecordingProjection`, pinned PyArrow/Parquet and DuckDB,
and Python's SQLite/gzip libraries. This document describes implementation and
consumer contracts, not a claim that tests, live capture, or soak checks ran.

New captures write storage schema 3 with wire schema 1. Intact schema-2 archives
remain readable without migration or session-file rewrites, including their
historical SQLite checkpoint table. Schema-1 captures remain unsupported.
Public recorder/reader transaction APIs and logical evidence are unchanged.

### Archive compatibility and operator rollback

Schema 3 adds session-local checkpoint references; it does not share evidence
between sessions. Preserve the entire session directory, including its manifest,
index, checkpoint origins and auxiliary files, when archiving it. Relabeling a
schema-3 manifest as schema 2 is not a downgrade: schema-2 readers accept only
full checkpoint rows.

**Rollback requires isolated roots, not merely reader rejection.** The qualified
v2 revision is `c635e64ca0654d689b2f3e10947735610ed7121e`. Fresh captures use
`.active-v3`, so that revision's normal startup traversal and retention skip
intact fresh sessions: those paths look for `.active`. This is a narrowly scoped
protection, not backward readability, an in-place downgrade, or permission to
share a root. Historical v3 sessions with `.active` remain susceptible to its
quarantine/retention behavior. Both historical v2 and v3 `.active` archives remain
readable by the current reader without rewriting their markers.

New code cannot universally police an already-running or arbitrary older binary.
The shared root catalog and actual-byte budget still couple writers; a durable
`deleting` catalog intent can be completed even when its marker is absent, and the
qualified older binary does not lock `.active-v3` when reconciling that intent.
A process with filesystem access can also bypass advisory locks. Never rely on a
marker name as an access-control boundary.

Rollback/preservation runbook:

1. Stop capture producers and request finalization with the current version.
   Stop the server and all other writers/recovery/retention owners of the root
   before preserving it. A timeout is not a successful stop: its worker retains
   ownership until it exits. If the process must be terminated, preserve the
   resulting pending capture as interrupted, even if a complete-looking manifest
   exists; do not try to promote it.
2. Preserve the **whole managed root**, including `catalog.sqlite3`, any SQLite
   sidecars, every session/quarantine directory, `.partial` files and all dotfiles
   (especially `.active`/`.active-v3`). Preserve the terminal state directory too
   when rolling back `serve`; managed recordings live below it. Do not copy only
   declared manifest files or omit hidden files. Preserve an untouched copy before
   invoking recovery, which can quarantine directories and finish deletion intents.
3. Give older `record` and `demo` invocations an explicit, distinct, empty `--root`
   (their default is `data/workstation`). Give older `serve` an explicit, distinct,
   empty `--state-dir` (default `data/workstation-state`), so its managed recordings
   cannot reach the preserved tree. These are independent settings; changing one
   does not redirect the other. Do not attach newer captures via `serve --capture`
   or point older inspect/replay/recovery operations at them.
4. Open preserved v3 evidence only with a compatible current reader. If older
   software needs history, supply separate compatible v2 archives, not the mixed
   preserved root. For enforceable isolation, run it under a separate OS identity
   with filesystem permissions/ACLs denying access to the preserved root and
   parent directories; path configuration alone is operational discipline.

Never rename, replace, delete, truncate or edit an ownership marker to make a
capture readable, including changing `P` to `C` or `.active-v3` to `.active`.
See [publication and recovery](#finalization-verification-and-recovery) for pending
owner loss and power-loss limits, and the
[managed recording workflow](TERMINAL.md#managed-recording) for terminal scope.

## Public API

```python
StreamSpec(stream_id, instrument, key, adapter_revision, config_hash,
           adapter_config=())
Recorder(root, *, session_id, clock_id, streams=(), config=(),
         code_revision="unknown", provenance="public market data",
         license="unspecified", limits=RecorderLimits())

recorder.register_stream(spec)
recorder.append_raw(frame)
recorder.append_events(tuple_of_whole_source_message_events)
recorder.append_checkpoint(book_checkpoint, *, delivery_index=None,
                           observer_state=b"")
recorder.mark_incomplete(reason)
manifest = await recorder.finalize()

with RecordingReader(session_directory, verify=True,
                     allow_incomplete=False) as reader:
    reader.manifest
    reader.iter_batches(start_delivery=1, stop_delivery=None)
    reader.iter_raw()
    reader.raw_frame(stream_id, ordinal)
    reader.iter_checkpoints(before_delivery=None)
    reader.resolve_delivery(ordinal, event_index=0)
    reader.query_history(stream_id=None, start_ordinal=None,
                         end_ordinal=None, limit=1000)
    reader.verify()

recover_recordings(root)
```

Range endpoints are inclusive. `iter_batches` returns immutable
`RecordedBatch(delivery_index, events)`. `iter_checkpoints` returns immutable
`RecordedCheckpoint(delivery_index, checkpoint, observer_state)` in descending
delivery position. `raw_frame` is an indexed point lookup and returns `None` for
absent evidence. `resolve_delivery` requires a captured event position and
resolves to its entire atomic source message; it never selects a partial message.
`query_history` returns a bounded tuple of exact envelopes in delivery order.
`Recorder.path`, `session_id`, `clock_id`, `last_delivery_index`, and immutable
`health` are public. `SessionManifest.to_dict()` is JSON-ready and string-safe.

The session ID is a single safe path component (1–128 characters, ASCII letters,
digits, dots, underscores, hyphens, starting with a letter/digit). Existing session
directories are never overwritten. Construction validates storage and dependencies
before feed leases start. A `StreamSpec` contains the complete immutable
`Instrument`, actual canonical `SubscriptionKey`, adapter revision/configuration
identity, and public adapter options. The storage allowlist is `dex`,
`poll_interval`, `dedup_capacity`, `max_levels`; adapter construction independently
rejects unsupported options. Current venue constructors consume only Hyperliquid
`dex`. Supervisor configuration belongs in `Recorder.config` (immutable text pairs),
including `poll_interval` and `dedup_capacity` when not using defaults.

Arrow's first Python-to-table conversion is also prepared with an empty table
using the real normalized schema, and `pyarrow.parquet` is imported, before the
worker starts or a source can attach. This moves lazy conversion/dependency
initialization out of the first required flush; preparation failure releases the
active lock and remains recoverably incomplete, never admitting a capture that
cannot encode its normalized rows.

`code_revision`, `provenance`, `license`, and `clock_id` must be nonempty strings of
at most 4,096 characters. Initialization bounds the complete encoded metadata to
16 MiB before creating session files, then reserves its bytes plus 128 KiB for
initial SQLite/catalog pages and journaling against the disk policy before writing.

Stream registration precedes its raw and normalized data. A new dynamic
registration is accepted only when its required queue offer is admitted; refusal
does not register the stream or add its descriptor to the final manifest.
Re-registering identical **accepted** metadata is an idempotent no-op, without
another queue item. This includes metadata supplied at construction; it is not
a probe that the recorder remains writable or that the worker has persisted the
registration. Replacing accepted metadata is an error. A refused registration
cannot become an idempotent success on retry. All frames and envelopes must
match the recorder's session/clock and registered metadata.

Normalized admission assigns one delivery position to the whole source-message
tuple. An admitted `Gap(capture_lost=True)` makes completeness sticky false at
that same admission boundary, before concurrent finalization can close offers
and seal the result. If finalization closes offers first, the batch is refused:
it receives no delivery position and contributes no admitted gap evidence.
Other explicit `mark_incomplete` calls remain the owner's responsibility before
finalization; they are not a way to amend an already sealed manifest.

## Physical schema and ordering

A managed root contains `catalog.sqlite3` and one directory per session. The root
catalog has `sessions(session_id,path,state,created_ns,bytes)` and
`settings(key,value)` tables. Session files are:

- `.active-v3`: stable regular ownership/publication file for fresh captures. The
  writer exclusively locks the same inode from creation through cleanup; its
  preallocated one-byte status is `P` until publication changes it to `C`.
  Readers retain a shared lock for their lifetime, protecting open history from
  retention. Historical `.active` remains supported; exactly one marker is
  permitted, with no symlink or inode replacement.
- `session.json`: immutable initialization/provenance journal. It is not the
  completion authority; dynamic stream metadata is sealed in the final manifest.
- `raw/00000001.jsonl.gz`, etc.: rotated gzip JSONL, one independent gzip member
  per original `RawFrame`. The wire payload includes base64 original bytes, full
  receive/connection/endpoint provenance and payload SHA256. Exchange JSON is
  never parsed and reserialized by raw storage. Member offsets and compressed
  lengths permit bounded random access without decompressing earlier frames.
- `normalized/<stream-id-sha256-prefix>/00000001.parquet`, etc.: stream-partitioned
  Zstd Parquet. One row represents an entire delivered callback transaction;
  bounded row groups combine up to `parquet_batch_count` rows from the same stream.
  Near-full stream groups may seal together as separate partition files sharing
  one synchronous SQLite commit; first-group targets can be staggered. See
  [writer bounds](#writer-bounds-and-checkpoint-ownership) for exact grouping rules.
  Typed columns are `delivery_index`/`event_count` (int64), `payload`
  (binary), and text `stream_id`, `instrument_id`, `venue`, `ingest_ordinal`,
  `receive_wall_ns`, `receive_mono_ns`, `source_mode`, `segment_id`, `payload_kind`.
  The binary payload is the complete exact tuple of envelopes, including rejected,
  staged and local evidence; `payload_kind` lists the contained payload classes.
- `checkpoints/00000001.jsonl.gz`, etc.: bounded gzip JSONL blocks containing exact
  wire tuples of delivery position and complete `BookCheckpoint`, or schema-3
  one-hop references to earlier full rows. Every logical checkpoint remains a
  separate indexed row; grouping and sharing do not remove source boundaries.
- `checkpoints/aux-<sha256>.json.gz`: content-addressed exact projection auxiliary
  bytes, wire-encoded and gzip-compressed once per distinct state within a session.
  The filename digest identifies the decoded auxiliary bytes; the manifest
  descriptor separately hashes the compressed file. Each logical checkpoint
  retains its own auxiliary-file reference, even when its book body is shared.
  No pickle or executable configuration is loaded.
- `index.sqlite3`: immutable per-session metadata/index. `raw` indexes
  `(stream,ordinal)` to path/member offset/member length/payload hash; `batches`
  indexes delivery position to stream/ordinal/event-index range/file/row group/row
  offset, count and receive clocks; `checkpoints` indexes delivery/stream to file,
  row offset and auxiliary-state file. Schema 3 stores that five-column checkpoint
  table `WITHOUT ROWID`, with primary key `(delivery, stream DESC)`; schema 2's
  historical rowid table remains supported unchanged. `files` stores descriptor
  bytes; `metadata` stores session/clock IDs and, for current v3 writes,
  delivery-level explicit-checkpoint provenance. Inserts are batched on the writer,
  not performed synchronously per producer callback.
- `manifest.json`: sealed capture description, admitted only after publication,
  with storage/wire schema, full stream
  metadata, config, adapter/code revisions, provenance/license, creation/finalization
  wall clocks, explicit selected-stream capture scope, merge-order declaration,
  immutable gap evidence, sticky incomplete reasons, total counts, limits, and
  every sealed file's SHA256, byte length, row count, ordinal/delivery ranges and
  stream partition. The catalog's own hash is in the manifest, not recursively
  inside itself. `manifest.complete` describes capture completeness, not whether
  publication committed; neither is inferred from file existence.

Raw ordinals represent session-global receive order. `delivery_index` starts at
one and increases for each accepted normalized callback, not refused offers.
It preserves actual cross-stream decoding/completion order, which can differ
from receive order.
Exchange time is never used as a global sort key. Missing ordinal integers can
belong to unselected streams and do not imply loss. Explicit `Gap` envelopes carry
known stream-scoped missing ranges; `capture_lost=True` makes capture completeness
sticky false. A continuity gap without local capture loss does not claim dropped
capture bytes.

Every public-frame-derived envelope must carry the exact `RawFrame.ref()`:
`file_id="raw:"+sha256(UTF8(stream_id))`, receive ordinal, and original payload
SHA256. This is a logical per-stream raw dataset identifier, not a rotated filename.
Observed protocol pongs retain raw evidence too. Only `events.is_local_control` permits
missing indexed raw: an allowed supervisor control/gap with the exact reserved
`"local:"+sha256(UTF8(stream_id))` origin marker, matching ordinal and fixed SHA256
of empty bytes. Hashing supports full-length valid stream IDs without truncation.
That marker is not a claim of a captured exchange payload or existing raw file.
It cannot coexist with indexed raw at the same stream/ordinal. Missing public raw
or conflicting local origin makes the writer's manifest incomplete, and readers
reject the inconsistent evidence even with `allow_incomplete=True`.

All persisted envelopes, checkpoints and metadata use `canonical=False`.
`Decimal("99.00")` stays `"99.00"`; integer timestamps/ordinals and Decimal values
remain strings on JSON surfaces. Parquet ordinal/time text avoids int64 narrowing.
The wire allowlist, stable record type hints and immutable field descriptors are
cached. Each wire conversion also keeps a bounded 65,536-entry Decimal-text memo,
retaining an entry only when its lexical spelling and encoded text together total
at most 512 characters. It validates each retained lexical spelling once without
equating `"1.00"` with `"1.000"`, and releases the memo after the call. Mutable
encoded records are not cached. These optimizations
change neither allowed schemas nor lexical payloads.

An advancing source change checkpoints the complete preceding projection at
`delivery_index - 1` before resetting it. The source-change transaction itself is
always retained. A completely pristine post-reset reducer has no native event
identity and therefore no invented position-bearing checkpoint; seeking applies
the recorded reset after the preceding checkpoint and exposes no old-epoch book.
Post-boundary checkpoints are also retained when native states remain indexable,
including other streams. Gap/reset/disconnect checkpoints retain their existing
post-transaction position. These logical checkpoint and reducer-hash semantics
are unchanged across supported storage versions.

### Exact one-hop checkpoint references

A full row is `wire.dumps((delivery_index, checkpoint), canonical=False)` followed
by LF. A reference row is the same wire encoding of
`(delivery_index, origin_delivery, origin_sha256)`, typed as
`tuple[int, int, bytes]`, followed by LF. The digest is exactly 32 bytes:
SHA256 of the original full wire row **excluding its trailing LF**, not a
canonicalized checkpoint or compressed-file digest.

The origin is indexed at an earlier delivery in the same stream and session.
Both row positions must match their index entries; the origin must exist, be a
full row, and match the reference digest and checkpoint metadata. Same-position,
forward, missing, cross-stream, chained and cyclic references are rejected.
Schema-3 indexed deliveries must be integers within the capture's delivery range.
A reference cannot cross any normalized batch for its own stream in
`(origin_delivery, delivery_index]`, even if the book appears unchanged; other
streams' deliveries may intervene. Full verification rejects duplicate logical
`(delivery, stream)` or physical `(path, row_offset)` checkpoint identities,
independently of declared SQLite uniqueness constraints. Sharing a book body never
permits reusing one physical row for multiple logical entries.
Schema 2 never accepts reference rows.

Only recorder-owned projection checkpoints are eligible for sharing, and only
while the exact immutable checkpoint object remains unchanged. Explicit
`append_checkpoint` offers write full rows. An existing `(delivery, stream)` row
wins a collision, preserving its first checkpoint and auxiliary state. Equal
numeric prices alone are not sufficient: Decimal spellings, quality, epoch,
native state and provenance remain part of the exact checkpoint evidence.
Current v3 writers record explicit-offer provenance in existing index metadata;
historical v2/v3 archives lack that authorship evidence. See
[replay](REPLAY.md) for strict explicit-checkpoint seek policy; a full physical
row alone does not establish who supplied it.

Both physical rows and their reconstructed logical full rows must fit
`max_row_bytes`, including LF. For a reference, logical size is the origin row's
byte length excluding LF, plus one LF byte and the change in delivery-number
digit count. A short reference cannot bypass that bound. Multi-row schema-3
blocks also obey the lesser of `checkpoint_group_bytes` and `max_row_bytes`,
and the checkpoint row-count bound; a single full row may exceed the grouping
target but not the row bound.

Readers return the current logical delivery, the exact origin checkpoint body
and the **current row's** auxiliary bytes, not the origin's auxiliary snapshot.
Auxiliary filename identity is checked against SHA256 of the decoded bytes.
Logical counts, ordering, checkpoint cadence, source boundaries, raw/normalized
evidence and consumer replay/restore semantics do not change. Storage checks
positions, metadata and reference integrity; reducer restore still owns native
state/hash, strategy and adapter/config compatibility checks.

## Writer bounds and checkpoint ownership

Offers are synchronous count/byte-bounded enqueue operations. They perform no
serialization, compression, filesystem writes or database work. Immutable event
resident size is conservatively counted by walking fields; raw accounting includes
the original bytes and all provenance fields. A bounded 128-type cache retains
immutable field names, not event instances, encoded values, or computed sizes.
Each occurrence of a shared field is still counted, preserving the queue's exact
accounting and rejection boundary. Both queued and currently in-flight items count
against the queue limits. Overflow refuses the entire new offer, raises
`RecordingError`, records `queue_overflow` out of band, and prevents further
required offers. It does not evict an older accepted item to admit the new one.
A refused normalized batch does not consume a delivery position; a refused new
registration does not consume a stream slot. No loss-intolerant stream is
coalesced. `health` exposes state, queue counts/bytes, count/byte high-water marks,
written sealed-file bytes and incomplete reasons.

Admission is not a persistence acknowledgement. On ordinary finalization the
worker drains accepted work before sealing. Queue overflow alone does not cancel
that drain, so a structurally valid retained prefix can publish as incomplete.
A hard writer failure or deadline abandonment can instead leave accepted work
unwritten; cleanup releases queued/in-flight items and pending buffers. Zero
queue counters after cleanup therefore do not prove every accepted item was
stored. Health diagnoses failure and bounds resident work; it is not a per-item
durability or dropped-work ledger.

The read-only `health.terminal_failure` distinguishes a dead required sink
(`queue_overflow`, `writer_failed:*`, `finalize_timeout`, or `finalization_failed:*`)
from truthful but nonterminal source gaps. Supervisors must stop a terminal capture rather than
reconnect sources against the failed sink. A source capture-loss gap alone keeps
`terminal_failure=False`: subsequent raw and normalized evidence remains writable,
but cannot make the manifest complete again. If the bounded 64-reason diagnostic
list is already full, its last entry is replaced by the first terminal reason so
a dead sink cannot be concealed by earlier source diagnostics.
Manifest/catalog/final sealing failures are also terminal and do not establish a
readable finalized capture. This classification is retained even when earlier
source diagnostics already occupy all 64 reason slots. Terminal health alone
does not determine publication or structural validity: inspect the publication
fence and reader verification separately.

One daemon worker owns compression, SQLite, file writes and the shared deterministic
projection. It applies delivered normalized transactions rather than reading the
live supervisor's mutable reducer. Periodic and source-change/reset/disconnect/gap
boundaries serialize all available complete reducer checkpoints at the same
position with the same projection auxiliary state. Untouched reducers have no
position-bearing checkpoint. Finalization captures the last projected position.
Reducer restore checks strategy, adapter/config, metadata and state hashes;
storage checks envelope/checkpoint provenance and schema. This independent
projection costs an additional reducer pass, but avoids asynchronous checkpoint
races and does not clone venue algorithms.

Full-depth writer profiling must include the owned worker: profiling only
`append_events` misses checkpoint materialization and encoding. The preserved
incomplete 12-stream capture
`9ec8ec8a-5cd8-4fe3-807c-33b5549f746a` contains 440 raw frames, 445 atomic
normalized batches (533 events), and 60 complete logical checkpoints. Its
5000-level Binance books exposed repeated exact-wire conversion and reducer
checkpoint/restore work, rather than gzip checkpoint I/O, as the dominant writer
cost. That earlier codec/native-state correction did not change queue capacities,
full book depth, checkpoint cadence or source boundaries. Its offline profiling remains
explicitly incomplete and preserves its source loss reasons; it cannot establish
live capture throughput or repair the missing source evidence.

The resulting source correction is in the shared codec and Binance bootstrap
handoff, not a new storage format: the latter transfers validated native state
without an internal wire encode/decode round trip. Persisted checkpoints still
carry complete state, hashes and the same public schema. On this exact preserved
workload, owned-worker cProfile elapsed time changed from 31.688 to 19.714 seconds;
all raw, normalized and checkpoint/auxiliary aggregate hashes matched the original
capture, with the same 440/533/445/60 counts and limits. These instrumented offline
measurements include offer accounting and imports and are not a live latency
guarantee. Local profile artifacts are under
`data/m2-profile-writer/{before-isolated,after-union}/`. Committed source/config/file
hashes, comparisons and the executed scratch workload text are preserved in
`docs/evidence/m2-full-depth-profile.json`; the scratch files were removed after
verification. To reproduce, extract a `workloads` entry to its recorded relative
path and run the recorded command with a new output label on a chosen revision.
This requires the retained local capture, which is not redistributed. A label
does not restore historical code; new runs report the current source. Writer
profiling output remains explicitly incomplete, like the original source prefix.

The later failed full-scope soak retained only a prefix:
`51d3dc95-be2e-4210-ad4a-b1b29e84476c`, manifest SHA256
`f970da57bf56929251420243cb46be2d901445d31622d194cfe31dffcbfadc64`.
Its 609 raw frames span 6.083854537 seconds of receive time; 432 normalized
batches span 6.773025957 seconds including initial local controls. Peak rolling
one-second counts are 243 raw frames and 145 batches. Its 522 events comprise
24 controls, 157 book updates and 341 trades; full 5,000-level-per-side Binance
bootstrap books remain present. The command's roughly 30-minute lifetime is not
30 minutes of healthy capture, and the retained prefix has no `Gap` envelope
that could retrospectively account for the missing history.

For this same prefix, owned-worker cProfile observed 22.848 seconds before and
15.991 seconds after the resident-accounting change, with identical raw,
normalized and checkpoint/auxiliary hashes and 609/522/432/60 counts. This total
change is **not** attributed solely to sizing: unchanged codec/checkpoint stages
also varied with runtime contention. A separate paired experiment alternated old
and new sizing six times over all 1,041 offered objects, excluding source reads:
median thread CPU was 0.199886 versus 0.129981 seconds, a 34.97% reduction, with
exactly the same 15,869,406 summed resident bytes and per-item sizing hash.
It establishes cheaper producer accounting, not sustained capture capacity.
Exact profiles, source/output hashes and executed scratch workloads are retained
under `data/m3-profile-writer/`; raw public input is not redistributed.

`tools/benchmark_recording.py` is the reusable finite actual-path workload; see
`docs/CORE_PERFORMANCE.md` for invocation and stage definitions. It separates
reader/load-generation work, offers, queue dispatch, worker projection/checkpoint/
flush work and native raw/normalized replay. Incomplete-source benchmarking
requires explicit opt-in and never turns an available prefix into complete
history. Synthetic receive-highwater schedules do not recreate absent original
processing or publication clocks, and a late file-backed generator cannot prove
that the requested burst rate reached the queue.

An explicit 100-versus-1,000-batch cadence experiment used the same 1,041
predecoded raw/batch objects (15,910,622 conservatively accounted bytes), admitted
under a 128 MiB retained-byte cap and 100,000-item cap. The separate source
admission cap was 2,000 records/128 MiB of declared files. No source was truncated,
no book depth was reduced, and the queue stayed at 512 items/128 MiB.
Predecoding happened before load timing: these measurements isolate the actual
writer and producer offer/size checks, not upstream adapter decode or networking.
The file-backed mode was also measured, but missed its requested burst timing
because load generation competed with the worker.

| Bounded predecoded workload | Cadence 100 | Cadence 1,000 |
| --- | ---: | ---: |
| Baseline worker thread CPU / queue high-water items | 4.750 s / 311 | 2.780 s / 246 |
| 2x producer duration (requested 3.386513 s) | 3.409 s | 3.398 s |
| 2x worker thread wall / CPU | 5.646 s / 4.173 s | 4.102 s / 2.270 s |
| 2x queue high-water items | 512, overflow | 274, no rejected offers |
| 2x retained raw / normalized batches | 609 / 430 | 609 / 432 |
| 2x synthetic schedule lateness p99 | 42.856 ms | 55.668 ms |
| Full-prefix logical checkpoints | 60 | 12 |
| Full-prefix sealed data bytes | 4,673,512 | 1,768,232 |

With cadence 1,000, both paced schedules retained all 609 raw frames, 432 atomic
batches and 522 events. Raw bytes, normalized evidence, native raw-versus-normalized
final book/state, and strict checkpoint-seek-versus-linear state matched. Overall
checkpoint hashes intentionally differ: cadence 100 has twelve checkpoints at
deliveries 100, 200, 300, 400 and 432, while cadence 1,000 has twelve at final
delivery 432. Recovery boundaries and finalization still force checkpoints
regardless of the periodic interval. The default is now explicitly 1,000 batches
as a measured storage/seek tradeoff. For compatible observer-free checkpoint
seeks, this permits up to 999 rather than 99 transactions after the nearest
periodic checkpoint, with intervening recovery checkpoints reducing that work.
Observers requiring unpersisted history still recompute from the beginning.
Existing schema-2 captures retain their declared cadence and remain readable.
Both unpaced workloads still reached the queue limit and explicitly rejected an
offer; no unlimited/sustained capacity is claimed.
Worker wall includes scheduled idle/drain time; CPU is measured on the worker
thread. The 2x lateness values are synthetic scheduling observations, not network
latency. Reports and exact hashes are retained in
`data/m3-profile-writer/{cadence100,cadence1000,predecoded100,predecoded1000}/report.json`.
All outputs remain incomplete because the original source is incomplete. This
finite experiment is not a corrected live-soak claim.
The combined `data/m3-profile-writer/evidence.json` retains both streaming and
predecoded observations, failed loads, exact commands, tool/source hashes and
the source text of removed scratch profiling workloads.

M5 retained-capture analysis distinguishes finite arrival bursts from sustained
writer overload. The failed merged-M4 capture
`8932ce7d-d783-4139-be9e-ea7aef6552f5` had an empty queue in 41 of 54 sampled
health observations, including shortly before failure. Its retained receive-time
trace contains 1,114 raw-plus-normalized items in 0.5 seconds. Receive times are
not callback times, so this establishes burst size, not exact live queue timing.
Full-depth checkpoint and first Parquet flush work can pause dispatch for roughly
0.6–0.8 seconds on the measured workstation.

An offline, predecoded first-45-second prefix retained all 4,123 raw frames and
4,135 batches at original receive-frontier pacing with the old 512-item bound:
writer thread CPU was 11.426 seconds and final drain/sealing took 0.714 seconds.
At a finite 2x schedule, that bound rejected an offer at 512 items. With only the
count bound raised to 2,048, the same 2x prefix retained every offered item,
peaked at 591 items / 9,226,391 accounted bytes and drained/sealed in 0.711 seconds.
Writer CPU was 10.574 seconds over 22.504 seconds of offers. Raw and normalized
values and reconstructed native/checkpoint wire state matched exactly.
These are single-run capacity observations, not throughput or latency guarantees.

That earlier finite result led to a 2,048-item default, retaining the 128 MiB resident
accounting cap, in-flight admission accounting, sticky terminal overflow, native
depth, checkpoint cadence and all raw/normalized evidence. This finite count also
covered the then-observed 1,566 receive-time items in two seconds without assuming any
dispatch during that interval; longer bursts can still fail explicitly. Queue
container/slot overhead remains count-bounded; the byte cap is not a total process
RSS promise. Writer buffers and reader limits are unchanged. Evidence, exact source
pins, paired measurements, scheduling limitations and reproduction workload are
in `docs/evidence/m5-recorder-capacity.json`. All profile captures intentionally
remain incomplete. The actual corrected public30-minute soak remains required.

The subsequent actual 1,800-second request invalidated the sufficiency of that
finite-prefix capacity result: capture
`f512d31e-6649-47de-a5b5-3a6f3c1f887c` stopped at 484.082 seconds with
`queue_overflow`, 2,048 admitted items at its count high-water mark, and only
12,195,402 accounted bytes at its independent byte high-water mark. Of 95 sampled
health observations, 56 showed an empty queue; the last empty sample was at
477.411 seconds. The retained terminal second contains 936 normalized callbacks,
each with a separate raw offer where present. Delivery 27,000, which requires
the unchanged periodic full-projection checkpoint, has receive-frontier time
481.970 seconds. These observations support transient service-pause/count pressure,
not a demonstrated sustained average overload; original callback timestamps and
writer-stage overlap were not recorded, so exact original causality is not claimed.
The failed capture and incomplete status remain intact. The recorder-service
diagnosis and finite retained-workload evidence are recorded separately in
`docs/evidence/m5-recorder-service.json`; they do not establish a sustained live
capture pass.

The correction first removes avoidable cold Arrow conversion work from the writer:
a fresh-process empty-table preparation took 0.646 seconds, while the following
payload conversion took 0.000099 seconds. The unprofiled retained workload's first
flush took 0.698 seconds. This is an initialization correction, not a claimed
terminal-checkpoint speedup. Required full native checkpoint materialization and
exact wire encoding remain the major service pause (up to 1.341 seconds in the
unprofiled run); grouped checkpoint gzip/filesystem work took at most 0.083 seconds.
No codec, native depth, compression, or checkpoint cadence is weakened.

The count bound is now 4,096, with the byte cap still 128 MiB. The retained trace
contains 2,432 raw-plus-normalized items in two seconds and 3,542 in five seconds;
4,096 covers that finite five-second envelope plus the 273 items sampled shortly
before failure, without assuming dispatch during the envelope. This is a bounded
burst allowance, not protection against arbitrary stalls or sustained overload.
The original unprofiled 60-second terminal receive schedule drained with a peak
of 671 items when upstream live decoding/contention was absent, so it does **not**
reproduce or disprove the live failure. With the corrected initialization and bound,
the final 60 receive-seconds offered at 2x peaked at 2,314 items (above the old
2,048 limit), repeatedly drained, and finalized in 2.814 seconds after offers ended.
It retained all 28,163 raw frames, 28,173 batches / 29,183 events, and 348 logical
checkpoints. Every raw, normalized, checkpoint, and auxiliary file matched the
original descriptor/hash exactly; final native state and lexical checkpoint parity
also matched. Queue byte high-water was 13,891,279 bytes, including warmup; this is
accounted queue content, not RSS. Corrected native checkpoint pauses still reached
1.522 seconds, so no general checkpoint speedup is claimed.

The finite schedule warms and drains the original prefix first, then schedules
only the terminal 60 seconds at 2x. It does not reconstruct live producer CPU,
network dispatch, or exact callback times. Exact parity results, source hashes,
failed diagnostics, and scheduling caveats are retained in the service evidence.
The parent must still run the real sustained capture; neither diagnostic output
nor its manifest is relabeled complete.

| Limit | Default |
| --- | --- |
| Queue items / resident bytes (including in-flight) | 4,096 / 128 MiB |
| Raw rotation target | 16 MiB compressed |
| Parquet rows per stream group / global pending rows / serialized bytes | 128 / 4,096 / 16 MiB |
| Checkpoint rows per block / block target | 64 / 16 MiB |
| Each of five reader evidence LRUs: entries / accounted resident bytes | 8,192 / 32 MiB |
| Separate reader path-construction cache: entries / accounted resident bytes | 128 / 256 KiB (or lower declared reader limits) |
| Maximum serialized/decompressed row | 256 MiB |
| Maximum files / registered streams | 100,000 / 1,024 |
| Free disk floor | 64 MiB |
| Managed root budget | 10 GiB |
| Retained finalized sessions | 100 |
| Finalization deadline | 30 seconds |
| Periodic checkpoint cadence | 1,000 batches |
| History query result ceiling | 10,000 envelopes |
| Manifest / retained gap evidence | 16 MiB / 1,024 gaps |

For Parquet row cap `C >= 16`, first-group planning uses `d = C // 16`.
When an unplanned stream reaches `C - d` pending rows, all unplanned streams
already at least `C - d - 1` rows form cohorts of up to four in pending-stream
order. This includes both startup and dynamically registered streams, not idle
registered streams. With `K` cohorts, zero-based cohort `j` receives target
`C - (j * d) // max(1, K - 1)`: one cohort stays at `C`; multiple cohorts span
exactly `C` through `C - d`. Any flush consumes that stream's first-group plan,
including global-pressure or final flushes; subsequent targets are `C`.

A stream-triggered flush also selects up to three pending peers exactly one row
short of their own target (or `C` if unplanned), in pending order. Up to four
separately sealed partition files therefore share one synchronous SQLite commit,
without adding a timer, sleep or wait for more rows. The earliest planned target
is `C - C // 16`, with a peer eligible one row earlier (120/119 at the default
128-row cap); later groups can likewise flush at `C - 1`. Caps below 16 retain
full-cap stream-triggered groups without peer selection. Global pending count/
byte pressure and finalization still flush **all** pending streams, including
smaller groups. Smaller groups can increase file count and disk/metadata overhead;
the existing file and disk limits still apply. Physical grouping/file hashes may
change, but logical rows, delivery order, schema and publication semantics do not.

Raw member offsets and rotation use an append-byte counter advanced only after a
full compressed-member write, rather than seeking the file position per member.
The raw file has a 64 KiB output buffer, separate from the unchanged 4,096-item/
128 MiB queued-plus-in-flight admission limits; it is not extra queue capacity.
A short raw write is a terminal writer failure, not a partial accepted frame.
Rotation/final sealing still flushes, fsyncs and renames the raw file; buffering
does not change the publication fence or power-loss limits below.

Reader caches separately bound raw frames, Parquet row groups, decoded source
batches, checkpoint evidence and auxiliary state (five caches, at most 160 MiB
accounted total with defaults). Checkpoint row blocks and decoded reference
origins compete within the same checkpoint budget, not separate allowances;
a retained decoded origin is keyed per stream and matched to its file/row offset.
Oversized individual values remain readable within the decompression bound but
are not cached. Key/map overhead is included in cache accounting.

A separate path-construction cache is capped at the lesser of the declared reader
limits and 128 entries / 256 KiB. It retains only relative paths of at most 256
characters and three components, accounting for parsed/rendered path storage.
Other safe paths remain readable without caching. This cache retains construction,
never permission to skip safety checks: every access rechecks path components for
symlinks, including decoded-cache hits and referenced origin files. Explicit
`verify()` clears all six caches before rescanning hashes and semantics. `close()`
releases them and the retention lock idempotently.

Gzip reads begin with at most 64 KiB and continue in chunks of at most 256 KiB,
probing one byte beyond the decompressed bound rather than requesting the whole
maximum up front. Successful reads reach EOF, including concatenated members and
their trailers; corrupt CRCs, truncation, invalid trailing members and malformed
deflate streams (`zlib.error`) become `RecordingError`, including for checkpoint
and auxiliary reads. Corruption is never treated as missing optional state.
Indexed raw reads also require exactly the declared compressed length, bounded
by `max_row_bytes + 1 MiB`. Checkpoint block and raw-row LF bytes count toward
the decompressed limit. Manifest ingestion uses the same bounded chunking with
its separate 16 MiB cap. These bounds do not promise constant-space decoding:
admitted payloads and decoded objects still require memory.

A single atomic source row may exceed the rotation or Parquet batching target; it
is not split, and is still bounded by the maximum row and input queue limits.
Parquet's aggregate decompression bound is separate from the per-source-row bound:
multi-row groups allow twice `parquet_batch_bytes`, and single-row groups allow
twice `max_row_bytes`, each plus 1 MiB for encoding/page overhead. The second
payload-sized allowance covers the duplicate typed query columns. Writers enforce
the corresponding Arrow-table bound before sealing; readers check group metadata
before materializing it. `parquet_batch_bytes` cannot exceed 256 MiB. Thus two
individually valid rows need not fit into one row's byte limit to remain readable.
Pending serialized batches and projection state are separately bounded from the
producer queue. Decoder/reducer limits bound retained books/protocol buffers.
Oversized metadata, events, checkpoints or manifests fail explicitly. These are
safety capacities, not claims that worst-case buffers fit inside the queue byte
budget or that slow disks sustain any particular ingest rate.

Disk checks occur on the worker, except initialization preflight. Before writes it
reserves a conservative estimate against managed-byte and free-space ledgers,
ordinarily refreshed from filesystem usage at most once per second. Initialization
and finalization explicitly reconcile actual usage after their files are settled,
so unused SQLite/compression reservations cannot falsely exhaust the manifest's
budget. Reservations reduce the remaining free-space ledger immediately, avoiding
a `statvfs` call per tiny raw row. Buffered raw output is flushed before each
actual disk-ledger refresh, so measured file sizes replace reservations without
omitting buffered bytes. External writers can change disk space between
refreshes; OS write failures remain capture failures.
Retention runs before starting a new capture, comparing actual managed filesystem
bytes (including manifests, initialization metadata and root catalog overhead),
plus the new session's initialization reservation, rather than trusting catalog
estimates. It removes oldest eligible finalized managed sessions until count/budget
policy permits. Catalog session byte counts include ancillary session files.
Retention commits a `deleting` catalog state before removing an eligible directory,
fsyncs the root after removal, then deletes and commits the catalog row before
rescanning. Recovery finishes these durable intents (including partial removals),
honors any surviving reader/writer lock, and prunes finalized catalog rows whose
directories are missing. It neither resurrects a deletion intent as a completed
capture nor counts a vanished directory toward the session cap. Committing before
rescanning also prevents transient SQLite rollback journals from causing an
unnecessary second eviction. Normal retention admits only unlocked published
sessions: exact `C` for `.active-v3`, or the historical `.active` convention.
A pending marker is not a finalized candidate, even if the catalog says complete.
Durable `deleting` intents are different: reconciliation completes them while
honoring any surviving ownership lock, even after the marker was removed.
Both initial removal and reconciliation take a nonblocking exclusive lock on
the session directory inode, in addition to checking any surviving marker.
The directory lock spans recursive removal and catalog commit: a second owner
cannot enter removal just because the first has unlinked the marker. Catalog
claims and pruning match the observed session, path, state and creation time.
An old deletion snapshot is not authority over a replacement capture.

New-session creation rejects an ID still present in the catalog, including an
unfinished deletion. A short SQLite transaction covers directory creation and
marker ownership acquisition, then commits a transient `initializing` entry.
The session directory remains exclusively owned until startup publishes its
`active` entry; the catalog transaction does not span the remaining initialization.
Ordinary startup failure removes only its own temporary catalog entry and an
empty directory whose ownership is still unchanged. Partial capture files remain
for diagnosis and recovery. Abrupt interruption can leave an initialization entry
or a markerless directory; neither establishes publication. Pending captures with
an ownership marker are quarantined after owner loss, not promoted to history.
These startup protections add no power-loss durability guarantee.

Retention never removes an active writer, open reader, quarantine directory or
arbitrary unregistered path. During an active capture, exhausting budget fails
capture rather than deleting its data.

### Terminal-managed capture scope

The terminal's `CaptureService` wraps this storage API under
`--state-dir/recordings`; it is not the headless CLI's default
`data/workstation` root. It admits only live owners, one active capture per
session/two per server, and 64 managed entries. Each capture has a separate
128 MiB managed-root budget; the browser cannot choose paths or delete entries.
Capacity rejects a new capture instead of evicting an older managed row.

`instrument` scope freezes all session-owned channels for the selected primary;
`cohort` freezes all session-owned keys, including reference/context channels.
Later selection changes do not retarget either scope. Only the owner can stop
the capture; closing that session or the server also finalizes it. Complete,
verified captures are registered as replay sources; incomplete/error rows and
their reasons persist without becoming complete history. Startup recovers and
verifies saved entries. Scope membership is not proof each channel delivered
usable evidence. See [managed recording workflow](TERMINAL.md#managed-recording).

## Finalization, verification and recovery

Sealed data files and the manifest are written through `.partial`, flushed,
fsynced and renamed. The worker finishes the per-session catalog before hashing it,
then seals the manifest and commits root catalog status. These steps alone do not
publish a fresh capture. Its `.active-v3` was preallocated, written as `P` and
fsynced at initialization; the exclusive lock remains on that same inode.

After manifest/catalog work, publication and deadline abandonment choose one
outcome under the same arbitration lock. Publication writes `C` through the
preallocated shared mapping, without filesystem work inside that decision.
The marker is not renamed or replaced. Readers require its contents to be
**exactly the single byte `C`** after acquiring and rechecking the stable lock;
`P`, empty, malformed or extra bytes are not committed. `C` permits admission,
not a completeness claim: a published manifest can truthfully be incomplete.

`finalize()` closes offers and asynchronously waits within its configured
deadline. It is idempotent, and concurrent callers share one immutable result.
It does not put an unbounded `thread.join` into the default asyncio executor.
If publication wins, later cleanup cannot relabel it a timeout. If abandonment
wins, `finalize()` returns an incomplete manifest with `finalize_timeout`, the
marker stays pending, and the writer lock remains held until the worker exits.
After a blocked operation returns, the abandoned worker removes any completion
manifest before releasing ownership. The daemon cannot be force-killed safely
inside a filesystem/compression call.

Owners must distinguish this bounded finalization result from settlement of all
owned work. Source/registry teardown must join admitted decode/reducer work
before handing its state to another run. `RecorderBinding.stop()` joins the
selected source runs with capture callbacks still attached, then detaches and
awaits recorder finalization; cancelling its waiter does not abandon that stop
transaction. A direct recorder owner must likewise stop and settle producers
before finalizing if their remaining offers are to be captured.

Terminal-managed `CaptureService` stop, session close and server close also
retain ownership through writer exit, including after a finalization timeout,
and through any subsequent verification/registration work. Their writer join
can outlast the recorder deadline; waiter cancellation does not make that
ownership disappear. In contrast, the headless command's bounded finalization
result is not a promise that a timeout-abandoned daemon has exited. Any owner
that needs settled files before preserving or reusing the root must await actual
writer exit, or treat process termination as an interruption under the
[preservation runbook](#archive-compatibility-and-operator-rollback).

Owner loss before `C`, whether timeout followed by exit or a crash, leaves an
unpublished capture. Current readers reject it and current startup recovery
quarantines it even if `manifest.complete` is true and the root catalog already
says complete. `allow_incomplete=True` and `verify=False` do not bypass this
publication fence. Worker exceptions become `writer_failed:<category>`, fail
subsequent offers, and prevent a complete manifest; they do not promise to retain
all previously accepted work. An incomplete result or terminal health report is
not itself proof of a readable archive. A published incomplete capture still
must pass structural verification; a pending capture remains unpublished, and
recovery quarantines it after ownership is released. Finalization/storage
failures are explicit; unreadable partials are not replayable histories.

The `C` status is deliberately **not explicitly synced** after the shared-map
write. Power loss can conservatively leave `P` or invalid status even after a
successful in-process publication; recovery then quarantines rather than promotes
the capture. This is not an unconditional power-loss durability guarantee.
Never repair publication by editing its marker; follow the
[preservation runbook](#archive-compatibility-and-operator-rollback).

The headless `record` command checks `RecorderHealth.terminal_failure` approximately
every 250 ms and stops/finalizes a failed required sink instead of spending the
remaining capture duration reconnecting against it. This is an event-loop polling
interval, not a hard real-time deadline: scheduling and atomic work can delay it.
It emits periodic `recording_health` JSON on stderr approximately every five
seconds, an explicit `recording_failed` diagnostic on terminal failure, and a
`terminal_recorder_failure` field in the final result. Source-only capture gaps do
not trigger this early stop. Source shutdown/drain and recorder finalization still
use their configured bounds; an unreadable timeout-abandoned directory is not
reported as a healthy capture.

`RecordingReader` verifies by default before trusting a session: catalog integrity
and provenance; declared paths and absence of symlink escapes; SHA256/size of every
file; catalog/manifest descriptors and counts; Parquet schema/row groups; indexed
raw coverage without hidden trailing members or offset gaps/overlap; batch delivery
continuity, event-index transactions and metadata; raw-reference payload hashes;
mandatory raw-origin references and indexed raw/normalized connection/receive-clock
provenance, with only explicitly marked local controls/gaps exempt from raw capture;
checkpoint provenance/positions, unique logical/physical checkpoint identities,
one-hop origin digests, no crossed same-stream batch, and current-row auxiliary
content identity; per-file ordinal/delivery ranges; manifest totals and gap evidence.
Duplicate metadata keys, file paths and session-global raw ordinals are also
rejected even if a rewritten index dropped its uniqueness constraints.
Both gzip/deflate integrity and exact payload hashes are checked. Local file hashes
prove consistency, not third-party authenticity. Full storage verification is
not a replay of every checkpoint through its reducer: native restore validation
remains the consumer's responsibility.

`verify=False` is an explicit trusted-local fast path, not full validation.
Construction still decodes and bounds manifest metadata, checks supported
storage/wire versions, duplicate streams and incomplete policy, and acquires the
reader lock. Individual reads enforce row, schema, path, metadata and reference
identity bounds, but do not replace the full catalog/file-hash, coverage and
cross-evidence scan. Metadata admission alone must not be reported as a verified
capture.

`allow_incomplete=True` permits inspection/replay only of structurally valid
incomplete captures; it does not bypass corruption checks. Reader iterators and
point lookup do not load the full capture. DuckDB queries accept only bounded
structured filters (no caller SQL), use a single thread and 128 MiB memory limit,
prune partitions/ranges, select delivery positions, and load bounded exact rows.
Ordinal comparisons use text length plus lexical order, not a lossy numeric cast.

`recover_recordings(root)` first reconciles durable deletion intents, then
examines unlocked managed directories. It verifies manifests only for committed
`.active-v3` or historical `.active` sessions; pending owner loss is quarantined,
not salvaged from a sealed manifest. Untrustworthy sessions are atomically renamed
to `quarantine-<session>-<wall-ns>`, and their matching catalog entry becomes
`quarantined`. If that entry changed or the session name was reused, recovery
leaves the replacement untouched and retains the old quarantine directory for
diagnosis. Active locks are skipped.
Missing/ambiguous or unsafe markers are not publication proof; no success is
inferred from `.partial` files and no evidence is silently repaired.

For admitted, verified sessions, recovery upserts complete/incomplete status,
path, creation time and actual session byte count into the root catalog.
Verification holds a reader lock, not permission to write after closing it.
Before repair or quarantine, recovery requires exclusive ownership of the same
marker inode and checks the current deletion intent. It commits before releasing
ownership. Contention skips that session; it is not evidence of corruption.
These protections require cooperative owners on a filesystem supporting the
advisory file and directory locks; no root-wide lock spans initialization or
verification; only short catalog transactions serialize catalog changes. Historical
`.active` sessions can therefore recover a crash between manifest rename and
catalog update; fresh `.active-v3` sessions require `C` regardless of catalog state.
Recovery runs at recorder startup **before retention and new-session creation**,
and is also public for explicit operator use.
The current reader verifies intact schema-2 sessions, including the historical
checkpoint table, without rewriting their session files; recovery may repair the
root catalog but does not migrate the archive. Malformed references or unsupported
formats remain untrustworthy, not candidates for silent conversion. The rollback
isolation requirement above also applies to recovery and recorder startup.

## Measured storage amplification

A historical isolated macOS x64/Python 3.13.5 profiling workload used the
then-default 180-second synthetic source: 4,410 transactions, 24 streams and
1,452 logical checkpoints. These are preserved benchmark inputs, not the
current v3 generator's stream/count contract or current-head validation.
Schema-1 versus final schema-2 sealed output was:

| Evidence | Schema 1 | Schema 2 |
| --- | ---: | ---: |
| Normalized files / bytes | 840 / 41,979,989 | 48 / 774,577 |
| Checkpoint files / bytes | 1,452 / 14,519,617 | 84 / 1,794,128 |
| Shared auxiliary files / bytes | embedded above | 84 / 447,603 |
| Raw bytes | 2,204,109 | 2,204,109 |
| Index bytes | 2,744,320 | 1,994,752 |
| Total sealed bytes | 61,448,035 | 7,215,169 |

The 88.26% byte reduction retains every source transaction/checkpoint. Profiling
identified repeated realpath walks, repeated raw/normalized decoding, one-row
Parquet groups and repeated cross-stream checkpoint auxiliary state. In isolated
`cProfile` reader runs, mandatory verification took 33.887 seconds before and
16.797 seconds after; these include substantial profiler overhead.

A separate **unprofiled** final workload measured 7.248 seconds generation,
7.358 seconds mandatory verification, and 0.576 seconds subsequent cached batch
iteration. These are observations, not latency guarantees. Generation was timed
before the separate DemoCapture reader-ownership change, so it excludes the
separately reported verification phase. Do not compare profiler wall times with
normal startup latency, or claim test/live-smoke success from these measurements.


## Consumer coverage and integration checks

`tests/test_recording.py` supplies lossless raw/normalized/checkpoint round trips,
DuckDB range/limit consumers, reversed cross-stream delivery, scoped ordinal holes,
dynamic immutable metadata, complete-message positions, capture-loss evidence,
raw/Parquet/checkpoint/catalog corruption and truncation, traversal/symlink rejection,
rotation/index lookup, count/byte overflow, blocked-writer finalization, worker
exceptions, low disk/budget, active/open-reader retention, interrupted recovery,
grouped-row atomicity, shared checkpoint auxiliary state, warm-cache symlink faults,
cache limits, schema cutover, rollback-journal retention, idempotent finalization,
exact shared-field queue-byte boundaries, and fatal diagnostics after the bounded
reason list fills. `tests/test_recording_sharing.py` covers exact schema-3 sharing,
lexical/quality/epoch and current auxiliary-state preservation, explicit full rows,
collision ownership, resealed malformed references, logical-size bounds, warm
origin-cache symlink rejection, chunked/concatenated gzip integrity, and unchanged
historical schema-2 archive reads/recovery. These are synthetic-only contracts,
not assertions that checks ran. CLI regressions distinguish terminal writer
failure from a nonfatal source capture gap.
The integration owner should run these with replay and CLI tests, then real
fixture/live-capture/corruption smoke. No test-gate result is asserted here.
