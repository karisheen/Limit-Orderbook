# Private local evidence packets

These packets are private inputs to the Market intelligence domain engines, not a
wallet index, raw-data API, export format or permission to collect data. Reading
uses an existing pinned catalog; it never contacts a provider. Native workstation
recording and session state are unchanged. Public output must come from the
aggregate projectors, never from packet dictionaries, opaque actor keys, source
messages, liquidation prices, operator references or rights files.

## SOURCE and independent rights

The production source identifiers and admitted products are fixed:

| SOURCE | Products | Evidence class | Population |
| --- | --- | --- | --- |
| `hyperliquid_hlp` | roster, membership, account, mark | market | independently reviewed bounded public-protocol cohort; literal HLP parent by default |
| `binance_forced` | forced | market | BTCUSDT linear native forceOrder reports |
| `bybit_forced` | forced | market | BTCUSDT linear native allLiquidation batches |
| `hyperliquid_forced` | forced | market | explicitly bounded HLP parent fills, not marketwide |
| `binance_sensor` | print, flow_coverage | market | BTCUSDT spot/linear perpetual, explicit leg and representation |
| `bybit_sensor` | print, flow_coverage | market | BTCUSDT spot/linear perpetual publicTrade |
| `authorized-scenario` | scenario | hypothetical | one reviewed, named hypothetical population |

A source name, public endpoint, software license, successful request, packet
`public` flag, or pasted approval text is not source rights. Default is deny.
Before importing, the responsible operator must independently review and retain
an actual source-specific dossier covering provider/product, subject population,
dates, private retention, approved aggregate output, destination, purpose, review
expiry and retention expiry. Scenarios also need rights for their referenced
inputs; they remain hypothetical. This software validates the recorded decision
and its digest, not the legal truth of an arbitrary document.

An initialized catalog must be owned by the operator and have mode `0700` before
any evidence access. The separate configuration and dossier must be regular,
operator-owned files without group/world access; final symlinks are refused.
Keep all packets, catalogs, configurations and dossiers outside the repository.
Do not initialize an HTTP request path or place evidence in a native recording.

The dedicated offline administration entry points are:

```sh
python -m src.market_intelligence.evidence authorize --root PRIVATE_CATALOG --config PRIVATE_CONFIG.json
python -m src.market_intelligence.evidence import --root PRIVATE_CATALOG --packet PRIVATE_PACKET.json --grant GRANT_ID
```

Neither command acquires data. `authorize` installs a separate immutable
`evidence-rights:GRANT_ID` fact. `import` derives SOURCE, class and rights reference
from that fact, not the packet or command-line overrides. Import merges prior
facts rather than replacing other lanes. Both operations use the durable catalog
writer journal. Output contains only status, publication hash and publication ns;
errors do not print private input, paths or references.

The configuration fields are all required. This deliberately **non-authorizing**
shape illustrates the schema; changing its status does not establish rights:

```json
{
  "id": "review-identifier",
  "source": "binance_sensor",
  "evidence_class": "market",
  "rights_reference": "independent-review-reference",
  "population": "BTCUSDT",
  "kinds": ["print", "flow_coverage"],
  "start_ns": 0,
  "end_ns": 1,
  "expires_ns": 1,
  "review_expires_ns": 1,
  "destination_root": "/absolute/private/catalog",
  "purpose": "private_local_research",
  "exposure": "private-aggregate-only",
  "status": "unknown",
  "dossier": "separate-private-rights-document",
  "dossier_sha256": "replace-with-actual-reviewed-document-sha256",
  "max_rows": 100,
  "max_bytes": 1048576,
  "coverage_procedures": []
}
```

Only an independently justified `approved` decision with unexpired review and
retention clocks is admissible. Relative dossier paths resolve beside the
configuration. The dossier must be nonempty and match its reviewed SHA-256.
The configuration is capped at 64 KiB and dossier at 1 MiB. The dossier's path
and contents are not copied into output metadata. Grant IDs are immutable;
renewal requires a new grant ID and unique rights reference. A packet cannot
change its original authority, extend its expiry or revive expired evidence.
Revoke through the catalog's existing revocation controls; historical pins do
not override actual expiry or revoked bytes.

Every production write applies the existing disk admission formula on the real
destination filesystem: peak staging/copy bytes plus the larger of 20% capacity
and twice the partition size must fit. There is no force flag, small-packet
exception, reserve override or controlled-source switch. A reserve failure is a
stop, not permission to relocate unapproved data or reduce the reserve.

### Separately reviewed offline protocol cohorts

The fixed network route remains the HLP parent/default DEX only. A multi-vault
**offline** import requires purpose `private_public_protocol_cohort`, population
`public-protocol-cohort`, and an independently installed `protocol_roster`.
At most 24 opaque public-protocol aliases and **two DEXs total** are admitted.
Names never prove public status. The packet's `public:true` cannot approve an
alias, and neither role dossiers nor aliases can create an address lookup route.

Each configuration roster entry has `member_id,dexes,role,role_evidence,
role_evidence_sha256,request_scope_sha256,mode,universe,instrument_version`.
Roles are exactly `public_protocol_parent` or `public_protocol_vault`; personal,
unknown and unclear roles fail closed. `role_evidence` is a private file path
(relative to the configuration when not absolute), not a URL. Its exact SHA-256
must match, and its JSON must contain the **same** `member_id,dexes,role,
request_scope_sha256,mode,universe,instrument_version` values as the configuration.
An optional bounded `evidence_reference` identifies the independent role review.
Keep the actual public-protocol role evidence with this reviewed dossier; writing
the word “public” into a file is not a substitute for that review.

`request_scope_sha256` binds the non-identifying approved request scope;
duplicate hashes under different aliases are refused. `mode` is independently
reviewed standard/unified/portfolio. The approved `universe` maps each native
coin to `[contract_id,base_unit,native_quote_unit]`, at most 256 entries; version
is an opaque instrument-version token. Inconsistent definitions for the same
coin/DEX, duplicate contract aliases and packet-invented mode/base/quote fail.
Account packets carry only the first two universe columns and must match the
approved table exactly. Marks must match its contract, base, native quote, DEX
and version; there is no implied USDC/USDT conversion.

Authorization validates role files before publishing a descriptor containing
their hashes and approved fields, not paths or raw documents. The reader verifies
the immutable grant again and checks each actor/DEX against it **before** native
account reduction. The scoped native parser reproduces the normalized state from
the original response bytes. Without this separately reviewed cohort purpose,
scope stays the literal `hlp-parent`/default DEX. Even that parent's successful
account and mark products require explicitly reviewed mode/instrument metadata;
the importer does not infer it from an empty response.

## Normalized packet schema

The input JSON document has exactly `packet_id`, `records`, and `expires_ns`.
`records` is an array. Each record has exactly:

```json
{
  "kind": "membership",
  "valid_ns": 100,
  "known_ns": 110,
  "key": "membership-revision-stream",
  "payload": {
    "member_id": "hlp-parent",
    "effective_from_ns": 100,
    "effective_to_ns": null,
    "known_ns": 110,
    "revision": "revision-1",
    "state": "active",
    "reason": "reviewed public protocol membership"
  }
}
```

This is a schema illustration, not market evidence or an authorization.
UTC ns and integer sequence fields are nonnegative signed-int64 JSON integers;
quantities are exact bounded decimal **strings**. No binary float, NaN, infinity,
duplicate JSON property, unknown column or executable/type-dispatch field is
accepted. `valid_ns <= known_ns < expires_ns`; real import knowledge cannot be
in the future. Catalog publication-known time is independently assigned now,
never copied or backdated from a packet.

The Parquet envelope is non-null `kind:string`, `valid_ns:int64`,
`known_ns:int64`, `key:string`, `payload:string`. The payload is exact canonical
JSON: decimal lexemes remain strings, never converted through floats. The fact
key is `evidence:packet_id`. Its immutable metadata includes fixed SOURCE and
class, private-aggregate-only exposure, rights fact identity, expiry, kind
inventory, row and decoded-byte counts, half-open valid extent, knowledge extent,
logical hash and exact Parquet hash. There is no requester-provided display name.

Admitted payloads follow these normalized shapes (all listed fields required
unless noted):

- **roster:** `member_id,dexes,public`. Actors and DEXs must exactly match the
  independent protocol roster, with `public:true`. The default narrow actor is
  `hlp-parent` with DEX `[""]`. No arbitrary addresses or individual accounts.
- **membership:** `member_id,effective_from_ns,effective_to_ns,known_ns,revision,
  state,reason`. End may be null; states are active/inactive/exited/tombstone.
  Envelope valid is the effective start. Real inner and outer known must agree.
- **account:** `member_id,dex,source_ns,sent_ns,received_ns,receipt_seq,status,
  positions,source,payload_sha256,mode,revision_of`. Source time and correction
  reference may be null. Envelope valid is request sent time, outer known is not
  earlier than receipt. Positions have `coin,contract_id,signed_size,base_unit,
  liquidation_px` and optional `margin_mode`. Missing liquidation price remains
  null; an exact zero sentinel remains zero, distinct from missing. Real successful
  accounts additionally require `native_body_utf8`, `request_scope_sha256` and
  `universe` mapping coin to `[contract_id,base_unit]`. `native_body_utf8` preserves
  the original complete UTF-8 clearinghouseState response, including whitespace;
  `payload_sha256` hashes those exact bytes, **not reserialized JSON**. Raw body
  is capped at 64 KiB and never exported. After independent scope admission, the
  scoped parser must reproduce status, source time, positions and original-byte
  hash. Claimed margin mode must match native position leverage type. Other
  statuses carry no positions. Supported statuses are ok/failed/malformed/unknown_symbol/
  unsupported_mode; account modes standard/unified/portfolio.
- **mark:** `dex,coin,contract_id,base_unit,quote_unit,price,source_ns,received_ns,
  source,version,clock_domain`. Envelope valid is source time; clock is venue or
  local_receipt. Receipt-clock marks use equal source/receipt times, never a
  fabricated exchange timestamp. Price is positive. Account/mark `source` equals
  their fixed packet SOURCE.
- **forced:** `venue,symbol,base,quote,delivery,message`; Binance additionally
  requires `selector`, Hyperliquid requires `scope`. Delivery fields are
  `session,sequence,received_ns,known_ns,schema_version,provenance`. Selector is
  `documented,document_version,effective` with optional `effective_evidence`.
  Documented selection does not prove backend selection. Scope fields are
  `label,accounts,start_ns,end_ns,max_records,aggregate_by_time:false`.
  Hyperliquid message is an array of `[owner_token,native_fill]` pairs; the real
  token is mapped internally to the one reviewed protocol address. Source-native
  adapters retain price/quantity roles and scope instead of inventing totals.
  Envelope valid is the minimum native trade time in the bounded batch.
- **scenario:** `scenario_id,population,instrument,input_vintage,cutoff_ns,known_ns,
  oi_base,lots,assumptions,mark,schedule,grid`. Instrument is
  `venue,symbol,base,quote`. Lots have `lot_id,side,created_ns,size_base,entry,
  collateral_quote,closing_reserve_rate,margin_mode`; unknown entry/collateral
  remain null. Mark is null or `price,event_ns,known_ns,source`. Schedule is
  `version,known_ns,valid_from_ns,valid_until_ns,tiers,provenance`; tiers contain
  `lower,upper,rate,deduction`. Grid is `price_origin,price_width,price_count,
  time_origin_ns,time_step_ns`. Existing scenario inventory/tier/grid domain
  constructors enforce one-sided OI conservation and exact arithmetic. No
  account population or leverage is inferred from prints, volume or OI.
- **print:** `venue,leg,representation,clock,received_ns,evidence,message`.
  Venues are Binance/Bybit, legs spot/perp, representation trades/aggTrades
  (Bybit trades only), evidence **arrival_only**. Source-native adapters validate
  BTCUSDT identity, exact economics and native schema. Envelope valid is minimum
  source event time in the batch. Independent receive clocks never become native
  transaction delivery evidence. Generic packets cannot contain
  `native_transaction`.
- **flow_coverage:** `venue,leg,start_ns,end_ns,status,procedure,clock,basis`.
  Status is full/partial/unknown/gap; basis event/receive. The completed interval
  must be known by outer known. Full requires the procedure in the independent
  grant allowlist; print count or a self-chosen label does not establish coverage.

Keys identify one source/kind/grain, not an arbitrary alias. Duplicate/conflicting
same-knowledge rows, aliases and backwards revisions fail. Source receipts are
immutable; account corrections use a new receipt sequence and explicit prior
hash. Replacing a packet retains its exact prior row prefix and adds only later
knowledge. Independent populations may use different packet IDs, but not copies
of the same source grain.

## Read boundaries and software QA

`store_packet(writer, packet_id, records, *, source, evidence_class,
rights_reference, expires_ns)` returns a Fact; the integrator publishes it under
the canonical key while preserving prior facts. It derives authority from a
verified independent rights fact, never bundle context or packet claims.

`read_records(catalog, bundle, request, check, *, kinds=(...))` returns **private**
validated dictionaries with source, evidence_class and fact_sha256. Callers retain
one catalog pin for the whole scan and may use `pin(..., verify_all=False)`;
selected bytes are verified through `catalog.path` before decoding. Metadata
pruning never skips selected-byte integrity. Actual expiry is checked even for
historical requests and again while yielding. Unknown/malformed bytes fail before
any first record is yielded. Unrelated kinds and archive-only bundles do not
inherit another source's private-root or expiry failure.

Knowledge is inclusive. State kinds retain the history before the display start,
including membership exits, failure predecessors and causally linked late account
corrections. Batched event kinds are selected before the exclusive valid end;
projectors filter individual native events into the requested half-open window.
They must not mistake the packet batch's first timestamp for every child event.

Hard budgets include 10,000 rows per packet, 32 selected packets, 40,000 scanned
rows, 16 MiB compressed bytes, 32 MiB decoded work, 128 KiB per serialized payload,
JSON depth 16, 8,192 nodes and 1,024 entries per nested list. Domain limits further
bound positions, actors, tiers and price bins. Scans check cancellation and an
8-second local work deadline inside the serving request's outer deadline. There
is no requester control to weaken verification or budgets.

`encode_packet(...) -> (pyarrow.Buffer, metadata)` is a pure bounded codec, not a
permission or filesystem API. The dedicated software fixture tool may call it
only on its own embedded authored rows, then use the ordinary catalog writer in
a **fresh segregated test catalog**. Controlled codec arguments are
`source='controlled', evidence_class='controlled',
rights_reference='authored-controlled-fixture'`; bundle context must include
`test_only:true,evidence_class:'controlled'`, and every fact must be controlled.
Controlled actors use the same bounded opaque alias grammar, not a fixture-name
allowlist. Controlled native bodies, when supplied, also preserve exact byte
hashes and must reproduce normalized positions; they confer no market authority.
Inner synthetic clocks
may precede actual envelope knowledge; publication time remains actual. The
production importer rejects controlled packets regardless of writer operation,
context, source labels or claimed rights. No external record/file override or
HTTP fallback can turn captured inputs into software QA.
