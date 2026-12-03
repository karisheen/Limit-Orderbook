# Fixed public-protocol capture and offline normalization

No source grant is installed or implied by this software or its tests. Qualify
the implementation offline with independently authored responses, not additional
source requests. Payload content cannot establish role, mode, instrument,
retention or acquisition approval; those require separate operator authority.

## Offline default

```sh
python -m src.market_intelligence.hlp_capture
```

This prints an offline plan. It does not initialize a catalog, authorize a grant,
read credentials, contact a source, or start a scheduler. The only possible live
operations are the existing Policy's two literal Info POSTs:

- `clearinghouseState` for the fixed public HLP parent on the default DEX;
- `metaAndAssetCtxs` for that default DEX.

There is no wallet, user, account, URL, namespace, child-vault discovery, or
personal opt-in flag. An offline decoder for another independently approved
public protocol does not expand this network allowlist.

Execution, only after separate operator approval, would require:

```sh
python -m src.market_intelligence.hlp_capture \
  --catalog "$CATALOG" \
  --grant "$PRIVATE_CAPTURE_GRANT" --execute
```

The catalog must already be initialized and contain independently installed
`evidence.authorize` rights. The explicit local capture file uses the existing
`policy.Grant` fields: source `hyperliquid_hlp`, fixed `HLP_POPULATION`, both
`hlp_state` and `hlp_context` operations, current UTC date interval, exact private
catalog destination, expiry, source rights reference, and positive request,
byte, time, partition and staging caps. Its `rights_reference` must resolve to
the separately installed evidence grant. No packet creates its own authority.
Grant/rights files and destination paths must be owner controlled and private;
evidence publication additionally requires its existing mode-0700 catalog gate.
Actual filesystem reserve policy is unchanged and cannot be bypassed.

## Independently qualified population and instruments

Real account rights require an installed `protocol_roster` descriptor for the
opaque alias `hlp-parent`, role `public_protocol_parent`, and default DEX only.
The descriptor includes verified `role_evidence_sha256`, the canonical literal
request's `request_scope_sha256`, explicit `mode`, `instrument_version`, and a
bounded native table `{coin: [contract_id, base_unit, native_quote_unit]}`.
The independent role/instrument dossier is verified before installation; its
private pathname is not published.

An empty parent response never supplies missing mode/units, proves child-vault
coverage, or discovers a roster. Mode is independently qualified as standard,
unified, or portfolio; the decoder only accepts the supported complete
clearinghouse position schema, not unspecified collateral/cash semantics.
Unsupported schemas and symbols produce a scoped gap, not a fabricated flat
account. Native quote units remain separate; there is no inferred FX conversion.

The capture requires reviewed private raw-body retention through the account
kind of the evidence grant. Successful real account records retain bounded
`native_body_utf8` so the exact source bytes can be independently decoded again.
If that retention is not independently permitted, account capture cannot be
published. Raw bodies and individual positions are private evidence, not public
HTTP/UI fields or a personal account export.

## Bounded, nonrefundable invocation

A durable `.hlp-capture.sqlite` ledger and exclusive writer lock serialize the
source. A capture grant ID can start **one invocation only**, including a failed,
interrupted, or zero-result invocation. Restarting or changing that grant's
limits cannot resume/refill it. New collection needs independently reviewed
new authorization, not a retry loop.

At most two requests are admitted. The transport enforces at most 1 MiB per
response or tighter grant bounds; this adapter is tighter still: at most 64 KiB
for account state and 256 KiB for context. The maximum admissible response bytes
are charged durably **before** each request and never refunded, including short
or failed responses. Bodies are held only within these small fixed bounds.
The source's planned request weights are 2 and 20. Their charges persist across
restart, including a conservative shared 360-weight UTC-minute ceiling across
new grants. `--max-weight` may lower the invocation ceiling within 1–22; it
cannot broaden the source budget. The grant's absolute first-start deadline,
expiry and current UTC day are checked during transfer and before publication.

There are no retries, redirects, environment proxies, ambient authentication,
cookies, or automatic decompression. Any bad status stops the poll; 403/429/451
are not treated as missing archives or as zero positions. Scope drift,
withdrawal, expiry, and exhausted disk/time gates prevent publication and retain
the previous good bundle. When source failure occurs while rights remain valid,
one failed account observation records a **scoped gap** with no positions and no
new marks. It never closes membership. If no request was dispatched, the ledger
records failure but no source receipt is invented.

## Clocks, hashes and publication

`sent_ns` is the local dispatch boundary and `received_ns` the local completion
receipt, both actual UTC epoch nanoseconds. The account's native millisecond
`time` remains a separate venue source timestamp. Exact source SHA256 hashes the
original response bytes, **not** a parsed/reserialized JSON value. Duplicate
native JSON keys and nonfinite JSON values are rejected.

The context operation has no venue snapshot timestamp. Its marks explicitly use
`clock_domain: local_receipt` and the context receipt time. The publication
retains each operation's separate dispatch/completion times, observed byte hash,
size and HTTP status. Account and context are labeled separate, non-atomic
requests; no shared exchange clock or atomic portfolio valuation is invented.
Receipt counters are durable local ordering, never historical backfilled receipt
times or native matching-engine delivery evidence.

`evidence.store_packet` validates all records against installed authority and
merges the new packet into the current catalog facts. Previous publications,
rights and unrelated lanes are preserved. Membership comes from the qualified
protocol scope, not from whether this poll returned positions. A failed poll is
not an account exit; a complete empty response is empty only for the exact
parent/default-DEX scope.

## Pure offline multi-protocol decoder

```python
from src.market_intelligence.cohort_source import decode_scoped_clearinghouse

observation = decode_scoped_clearinghouse(
    raw_bytes,
    member_id="approved-opaque-protocol-alias",
    dex="",
    approved_scope=independently_resolved_descriptor,
    universe=approved_account_pairs,
    sent_ns=recorded_dispatch_ns,
    received_ns=recorded_completion_ns,
    receipt_seq=recorded_local_sequence,
    mode=independently_approved_mode,
)
```

This function is pure and offline. `approved_scope` is a single descriptor
resolved from installed authority, never the data packet itself. Its native
instrument triples are compared against the account packet's exact
`{coin: [contract_id, base_unit]}` pairs. Opaque alias, approved DEX, public
protocol role, mode, version and proof digests are required. Address-like aliases,
unapproved DEXes, unqualified modes and packet-defined units are denied.
The original fixed-parent `import_clearinghouse` remains the narrowly scoped
legacy offline adapter; neither decoder performs lookup or network acquisition.

Offline cohort rights use source `hyperliquid_hlp`, purpose
`private_public_protocol_cohort`, population `public-protocol-cohort`, and an
explicit independently reviewed roster (at most 24 aliases and two DEXes overall).
They do not authorize personal-wallet listing/export or expand live capture.
No missing historical receipts or scope evidence is synthesized by normalization.

## Controlled checks

`tests/test_intelligence_hlp_capture.py` uses authored native-shaped responses,
private fixture rights documents and an HTTP mock transport. It exercises real
source decode and evidence publication, exact byte hashes, empty versus failed
scopes, non-atomic clocks, denied scope/grants, expiry/withdrawal during transfer,
no restart quota refill, and offline named-protocol unit/mode validation. These
are controlled engineering checks, not real protocol observations or permission
to collect them.

To reproduce these checks without source access, run
`python -m pytest tests/test_intelligence_hlp_capture.py` in an offline development
environment. Use the suite's authored response bytes and temporary authority
documents; do not substitute retained source responses or operator receipts.
Compute expected hashes directly from those authored bytes, vary dispatch and
completion times independently, and distinguish complete empty scopes from
failed observations. Confirm denied scope, exhausted budgets and withdrawn
authority preserve the prior publication rather than fabricate positions or
marks. Fixture authorization is isolated to the test catalog and is not approval
for any live capture.
