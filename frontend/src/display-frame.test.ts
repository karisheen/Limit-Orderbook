import { test } from 'node:test';
import assert from 'node:assert/strict';
import { decodeDisplayFrame } from './display-frame.ts';

const instrumentId = 'kraken:spot-v2:spot:BTC/USD';

function sample() {
  const reference = {
    session_id: 'authored-ingestion', ingest_ordinal: '9007199254740993', event_index: '0', clock_id: 'clock-7',
    receive_wall_ns: '1797120000000000001', receive_mono_ns: '9007199254740993001', exchange_event_wall_ns: null,
  };
  const laterReference = {
    session_id: 'authored-ingestion', ingest_ordinal: '9007199254740994', event_index: '1', clock_id: 'clock-7',
    receive_wall_ns: '1797120000000000002', receive_mono_ns: '9007199254740993002',
    exchange_event_wall_ns: '1797119999999999999',
  };
  const quality = {
    lifecycle: 'live', integrity: 'valid', transport_alive: true, source_mode: 'ws_snapshot', recorded_source_mode: null,
    last_transport_mono_ns: '9007199254740993002', last_book_observation_mono_ns: '9007199254740993001',
    last_book_change_mono_ns: '9007199254740993000', last_healthy_observation_mono_ns: '9007199254740993001',
    clock_id: 'clock-7', continuous_since_ordinal: null, reason_codes: [], capture_complete: true,
    coverage: {
      subscribed_depth: '10', retained_bid_levels: '2', retained_ask_levels: '1', worst_bid: '9007199254740993.00000001',
      worst_ask: '9007199254740993.00000003', full_depth: false, source_aggregation: [['price', '0.00000001']],
      expected_cadence_ns: null,
    },
    capabilities: {
      snapshot: true, deltas: false, trades: true, sequence_scope: null, checksum_scope: 'top10',
      exact_event_flow: false, reference_prices: [], asset_context: [],
    },
  };
  const tradeEvidence = {
    instrument_id: instrumentId, metadata_version: 'metadata-7', stream_id: 'trade-stream-7', clock_id: 'clock-7',
    connection_epoch: '7', established_mono_ns: '9007199254740992999', last_validated_mono_ns: '9007199254740993002',
    healthy: true, reason_codes: [], continuity_scope: 'validated_public_channel_not_matching_engine',
    last_print_mono_ns: '9007199254740993002', last_print_dedup_key: 'authored-print-2',
  };
  const metric = {
    name: 'mid', value: '9007199254740993.00000002', unit: 'USD', instrument_id: instrumentId, venue: 'kraken',
    eligibility: { eligible: true, reasons: [], evaluated_mono_ns: '9007199254740993002', policy_version: '1' },
    formula_version: '1', config_hash: 'authored-config',
    window: { start_mono_ns: '9007199254740992999', end_mono_ns: '9007199254740993002', clock_id: 'clock-7', definition: 'receive_time_(start,end]' },
    trade_eligibility: { eligible: true, reasons: [] },
  };
  const evidence = {
    side: 'bid', price: '9007199254740993.00000001', kind: 'addition', quantity: '0.00000000000000000001',
    start_mono_ns: '9007199254740992999', end_mono_ns: '9007199254740993002',
  };
  const envelope = {
    version: '1', type: 'frame', session_id: 'display-owner-7', generation: '7', frame_id: '9007199254740993', status: 'live',
    selection: { instrument_id: instrumentId, metadata_status: 'verified', metadata_version: 'metadata-7' },
    source: { id: 'authored-display', mode: 'live', label: 'Authored display', status: 'ready', synthetic: true,
      recording: false, duration_ns: null, streams: 1, reasons: [], display_only: true },
    book: {
      instrument_id: instrumentId, revision: '9007199254740993', connection_epoch: '7', metadata_version: 'metadata-7',
      bids: [{ price: '9007199254740993.00000001', quantity: '0.00000000000000000001' }],
      asks: [{ price: '9007199254740993.00000003', quantity: '100000000000000000000.0000' }],
      asof: { ...reference }, quality: structuredClone(quality),
      presentation: { depth_limit: 10, bids_omitted: 0, asks_omitted: 0 },
    },
    monitor: { rows: [{ instrument_id: instrumentId, metadata_version: 'metadata-7', state: 'current', reason: null, epoch: 7,
      touch: { channel: 'ticker', exchange_ns: null, received_wall_ns: reference.receive_wall_ns, age_ns: '1',
        bid: '9007199254740993.00000001', ask: '9007199254740993.00000003' }, context: null }],
      stale_ns: '5000000000', limit: 48, connections: 1, subscriptions: 1, attempts: 1, messages: 2, payload_bytes: 1000 },
    budget: { state: 'open', remaining_seconds: 100, connections: 1, subscriptions: 1, attempts: 1, http_requests: 0,
      payload_bytes: 1000, blocked: {} },
    replay: null, health: { ready: true, reasons: [] }, error: null,
    telemetry: { published_mono_ns: '9007199254740993003', queue_depth: 0, queue_highwater: 1, coalesced: 0,
      overflows: 0, ack_expired: 0, ingestion: [], observer_duration_ms: null, queue_wait_ms: null,
      publish_to_ack_upper_bound_ms: null, browser_receive_to_paint_ms: null },
  };
  const analytics = {
    instrument_id: instrumentId,
    tape: [{ trade: { trade_id: 'authored-print-2', dedup_key: 'authored-print-2', price: '9007199254740993.00000002',
      quantity: '0.00000001', quantity_unit: 'base', taker_side: 'buy', side_provenance: 'venue', is_subscription_history: false },
      asof: { ...laterReference }, stream_id: 'trade-stream-7', base_quantity: '0.00000001', quote_notional: '90071992.5474099300000002' }],
    profile: [{ price: '9007199254740993.00000002', buy_base: '0.00000001', sell_base: '0', unknown_base: '0',
      quote_notional: '90071992.5474099300000002' }],
    reasons: ['snapshot_only'], presentation: { profile_limit: 100, profile_omitted: 2, evidence_limit: 100, evidence_omitted: 3 },
  };
  // Authored wire indices, not output from the server packer or a test implementation of it.
  const wire = {
    ...envelope, reference_table: [reference, quality, tradeEvidence, laterReference, { ...reference }],
    analytics: {
      ...analytics,
      metrics: [
        { ...metric, asof: 0, quality: 1, references: [0, 3, 0, 4], trade_evidence: 2, trade_references: [3, 3] },
        { ...metric, name: 'trade_price', asof: 3, quality: 2, references: [3], trade_evidence: 2, trade_references: [3] },
      ],
      display_evidence: [{ ...evidence, references: [0, 3, 0] }],
    },
  };
  const expected = structuredClone({
    ...envelope,
    analytics: {
      ...analytics,
      metrics: [
        { ...metric, asof: reference, quality, references: [reference, laterReference, reference, { ...reference }],
          trade_evidence: tradeEvidence, trade_references: [laterReference, laterReference] },
        { ...metric, name: 'trade_price', asof: laterReference, quality: tradeEvidence, references: [laterReference],
          trade_evidence: tradeEvidence, trade_references: [laterReference] },
      ],
      display_evidence: [{ ...evidence, references: [reference, laterReference, reference] }],
    },
  });
  return { wire, expected };
}

test('authored display wire restores every value without changing native book, tape, monitor or input', () => {
  const { wire, expected } = sample();
  const before = structuredClone(wire);
  const decoded = decodeDisplayFrame(wire);
  assert.deepEqual(decoded, expected);
  assert.deepEqual(wire, before);
  assert.equal(Object.hasOwn(decoded, 'reference_table'), false);
  assert.equal(decoded.book, wire.book);
  assert.equal(decoded.monitor, wire.monitor);
  assert.equal(decoded.telemetry, wire.telemetry);
  assert.equal(decoded.analytics!.tape, wire.analytics.tape);
  assert.equal(decoded.analytics!.profile, wire.analytics.profile);
  assert.equal(decoded.analytics!.reasons, wire.analytics.reasons);
});

test('repeated references share only their table entry, never equal-valued or differently sourced entries', () => {
  const { wire } = sample();
  const decoded = decodeDisplayFrame(wire);
  const [book, trades] = decoded.analytics!.metrics;
  assert.equal(book.asof, book.references[0]);
  assert.equal(book.asof, book.references[2]);
  assert.equal(book.asof, decoded.analytics!.display_evidence[0].references[2]);
  assert.equal(trades.asof, book.references[1]);
  assert.equal(trades.asof, book.trade_references![0]);
  assert.equal(book.trade_references![0], book.trade_references![1]);
  assert.equal(book.trade_evidence, trades.trade_evidence);
  assert.equal(trades.quality, trades.trade_evidence);
  assert.deepEqual(book.references[3], book.asof);
  assert.notEqual(book.references[3], book.asof);
  assert.notEqual(book.asof, trades.asof);
  assert.equal(book.value, trades.value);
  assert.equal(book.asof!.exchange_event_wall_ns, null);
  assert.equal(trades.asof!.exchange_event_wall_ns, '1797119999999999999');
});

test('the same indices resolve new epoch, owner and clock evidence without rewriting earlier frames', () => {
  const first = sample();
  const firstDecoded = decodeDisplayFrame(first.wire);
  const second = sample();
  second.wire.session_id = 'display-owner-8';
  second.wire.generation = '8';
  second.wire.frame_id = '9007199254740994';
  const reference = { session_id: 'replacement-ingestion', ingest_ordinal: '0', event_index: '0', clock_id: 'clock-8',
    receive_wall_ns: '1797120000000000003', receive_mono_ns: '1', exchange_event_wall_ns: null };
  const evidence = { ...second.expected.analytics.metrics[0].trade_evidence, stream_id: 'trade-stream-8',
    metadata_version: 'metadata-8', clock_id: 'clock-8', connection_epoch: '8', established_mono_ns: '0',
    last_validated_mono_ns: '1', last_print_mono_ns: null, last_print_dedup_key: null };
  const wire = { ...second.wire, reference_table: [reference, second.wire.reference_table[1], evidence,
    second.wire.reference_table[3], second.wire.reference_table[4]] };
  const expected = { ...second.expected, session_id: 'display-owner-8', generation: '8', frame_id: '9007199254740994',
    analytics: { ...second.expected.analytics,
      metrics: [
        { ...second.expected.analytics.metrics[0], asof: reference,
          references: [reference, second.expected.analytics.metrics[0].references[1], reference, second.expected.analytics.metrics[0].references[3]],
          trade_evidence: evidence },
        { ...second.expected.analytics.metrics[1], quality: evidence, trade_evidence: evidence },
      ],
      display_evidence: [{ ...second.expected.analytics.display_evidence[0],
        references: [reference, second.expected.analytics.display_evidence[0].references[1], reference] }],
    } };
  const decoded = decodeDisplayFrame(wire);
  assert.deepEqual(decoded, expected);
  assert.deepEqual(firstDecoded, first.expected);
  assert.notEqual(decoded.analytics!.metrics[0].asof, firstDecoded.analytics!.metrics[0].asof);
  assert.notEqual(decoded.analytics!.metrics[0].trade_evidence, firstDecoded.analytics!.metrics[0].trade_evidence);
  assert.deepEqual(decoded.analytics!.metrics[0].quality, firstDecoded.analytics!.metrics[0].quality);
  assert.notEqual(decoded.analytics!.metrics[0].quality, firstDecoded.analytics!.metrics[0].quality);
  assert.deepEqual(decoded.analytics!.metrics[1].asof, firstDecoded.analytics!.metrics[1].asof);
  assert.notEqual(decoded.analytics!.metrics[1].asof, firstDecoded.analytics!.metrics[1].asof);
});

test('null, absent and empty analytics never carry evidence from an earlier frame', () => {
  decodeDisplayFrame(sample().wire);
  const { wire, expected } = sample();
  for (const state of ['null', 'absent', 'empty'] as const) {
    const input: Record<string, unknown> = { ...wire, reference_table: [] };
    const output: Record<string, unknown> = { ...expected };
    if (state === 'absent') {
      delete input.analytics;
      delete output.analytics;
    } else {
      const analytics = state === 'null' ? null : { ...wire.analytics, metrics: [], display_evidence: [] };
      input.analytics = analytics;
      output.analytics = analytics;
    }
    assert.deepEqual(decodeDisplayFrame(input), output);
  }
  assert.throws(() => decodeDisplayFrame({ ...wire, reference_table: [] }));
  const missing: Record<string, unknown> = { ...wire };
  delete missing.reference_table;
  assert.throws(() => decodeDisplayFrame(missing));
  assert.deepEqual(decodeDisplayFrame(sample().wire), sample().expected);
});

test('error and closed-owner frames do not retain an earlier book, analytical result or quote', () => {
  decodeDisplayFrame(sample().wire);
  const { wire, expected } = sample();
  for (const state of [
    { status: 'error', error: 'authored-source-failure', reasons: ['source_failure'] },
    { status: 'unavailable', error: null, reasons: ['owner_closed'] },
  ]) {
    const cleared = {
      status: state.status, error: state.error, book: null, analytics: null,
      source: { ...wire.source, status: 'unavailable', reasons: state.reasons },
      health: { ready: false, reasons: state.reasons },
      monitor: { ...wire.monitor, rows: [] },
      budget: { ...wire.budget, state: 'closed', remaining_seconds: 0 },
    };
    assert.deepEqual(decodeDisplayFrame({ ...wire, ...cleared, reference_table: [] }), { ...expected, ...cleared });
  }
});

test('null and absent optional targets remain distinct and empty reference arrays stay empty', () => {
  const { wire, expected } = sample();
  const absent = { name: 'unavailable', value: null, unit: 'USD', instrument_id: instrumentId, venue: 'kraken',
    asof: null, quality: null, references: [],
    eligibility: { eligible: false, reasons: ['waiting_snapshot'] }, formula_version: '1', config_hash: 'authored-config', window: {} };
  const emptyReferences: never[] = [];
  const emptyTradeReferences: never[] = [];
  const nullable = { ...absent, trade_evidence: null, trade_eligibility: null,
    references: emptyReferences, trade_references: emptyTradeReferences };
  const displayEvidence = [{ ...wire.analytics.display_evidence[0], references: [] }];
  const analytics = { ...wire.analytics, metrics: [absent, nullable], display_evidence: displayEvidence };
  const decoded = decodeDisplayFrame({ ...wire, reference_table: [], analytics });
  assert.deepEqual(decoded, { ...expected, analytics });
  assert.equal(decoded.analytics!.metrics[0].asof, null);
  assert.equal(Object.hasOwn(decoded.analytics!.metrics[0], 'trade_evidence'), false);
  assert.equal(Object.hasOwn(decoded.analytics!.metrics[0], 'trade_references'), false);
  assert.equal(decoded.analytics!.metrics[1].references, emptyReferences);
  assert.equal(decoded.analytics!.metrics[1].trade_references, emptyTradeReferences);
});

test('optional trade print fields may be absent without inventing print evidence', () => {
  const { wire, expected } = sample();
  const evidence: Record<string, unknown> = { ...expected.analytics.metrics[0].trade_evidence };
  delete evidence.last_print_mono_ns;
  delete evidence.last_print_dedup_key;
  const decoded = decodeDisplayFrame({ ...wire,
    reference_table: [wire.reference_table[0], wire.reference_table[1], evidence, wire.reference_table[3], wire.reference_table[4]] });
  assert.deepEqual(decoded.analytics!.metrics[0].trade_evidence, evidence);
  assert.deepEqual(decoded.analytics!.metrics[1].quality, evidence);
  assert.equal(Object.hasOwn(decoded.analytics!.metrics[0].trade_evidence!, 'last_print_mono_ns'), false);
});

test('every reference location rejects noninteger, negative, out-of-range and inline values', () => {
  const invalid = [-1, 0.5, 5, Number.MAX_SAFE_INTEGER + 1, NaN, Infinity, '0', true, {}, [], sample().wire.reference_table[0]];
  for (const target of ['asof', 'quality', 'trade_evidence', 'references', 'trade_references', 'display_evidence']) {
    for (const index of invalid) {
      const { wire } = sample();
      const metric: Record<string, unknown> = wire.analytics.metrics[0];
      if (target === 'display_evidence') {
        const evidence: Record<string, unknown> = wire.analytics.display_evidence[0];
        evidence.references = [index];
      } else {
        metric[target] = target === 'references' || target === 'trade_references' ? [index] : index;
      }
      assert.throws(() => decodeDisplayFrame(wire), `${target}: ${String(index)}`);
    }
  }
});

test('table entry kinds cannot be substituted across reference and evidence fields', () => {
  for (const [field, index] of [['asof', 1], ['asof', 2], ['quality', 0], ['trade_evidence', 0], ['trade_evidence', 1],
    ['references', 1], ['trade_references', 2], ['display_evidence', 1]] as const) {
    const { wire } = sample();
    if (field === 'display_evidence') wire.analytics.display_evidence[0].references = [index];
    else {
      const metric: Record<string, unknown> = wire.analytics.metrics[0];
      metric[field] = field === 'references' || field === 'trade_references' ? [index] : index;
    }
    assert.throws(() => decodeDisplayFrame(wire), `${field}: ${index}`);
  }
});

test('missing, invalid and malformed reference tables are rejected rather than interpreted as full DTOs', () => {
  const { wire } = sample();
  const missing: Record<string, unknown> = { ...wire };
  delete missing.reference_table;
  assert.throws(() => decodeDisplayFrame(missing));
  for (const table of [null, {}, '[]', 0, false]) {
    assert.throws(() => decodeDisplayFrame({ ...wire, reference_table: table }));
  }
  for (const entry of [null, [], {}, 0, '0', false,
    { ...wire.reference_table[0], receive_mono_ns: 9007199254740992 },
    { ...wire.reference_table[0], exchange_event_wall_ns: false },
    { ...wire.reference_table[1], capture_complete: 'true' },
    { ...wire.reference_table[1], reason_codes: [1] },
    { ...wire.reference_table[1], coverage: { subscribed_depth: 10, retained_bid_levels: '2', retained_ask_levels: '1', full_depth: false } },
    { ...wire.reference_table[2], connection_epoch: 7 },
    { ...wire.reference_table[2], healthy: 'true' },
    { ...wire.reference_table[2], last_print_mono_ns: 1 }]) {
    assert.throws(() => decodeDisplayFrame({ ...wire, reference_table: [...wire.reference_table, entry] }));
  }
  const incomplete: Record<string, unknown> = { ...wire.reference_table[0] };
  delete incomplete.exchange_event_wall_ns;
  assert.throws(() => decodeDisplayFrame({ ...wire, reference_table: [incomplete, ...wire.reference_table.slice(1)] }));
});

test('malformed analytics containers and reference arrays are rejected', () => {
  const { wire } = sample();
  for (const analytics of [false, 1, 'analytics', [], { ...wire.analytics, metrics: {} },
    { ...wire.analytics, metrics: [null] }, { ...wire.analytics, metrics: [0] },
    { ...wire.analytics, display_evidence: {} }, { ...wire.analytics, display_evidence: [null] }]) {
    assert.throws(() => decodeDisplayFrame({ ...wire, analytics }));
  }
  for (const field of ['references', 'trade_references']) {
    for (const value of [null, 0, '0', false, {}]) {
      const { wire: invalid } = sample();
      const metric: Record<string, unknown> = invalid.analytics.metrics[0];
      metric[field] = value;
      assert.throws(() => decodeDisplayFrame(invalid));
    }
  }
  for (const value of [null, 0, '0', false, {}]) {
    assert.throws(() => decodeDisplayFrame({ ...wire, analytics: { ...wire.analytics,
      display_evidence: [{ ...wire.analytics.display_evidence[0], references: value }] } }));
  }
});

test('missing required reference fields are rejected rather than filled from a previous frame', () => {
  decodeDisplayFrame(sample().wire);
  for (const field of ['asof', 'quality', 'references']) {
    const { wire } = sample();
    const metric: Record<string, unknown> = wire.analytics.metrics[0];
    delete metric[field];
    assert.throws(() => decodeDisplayFrame(wire), field);
  }
  const { wire } = sample();
  const evidence: Record<string, unknown> = wire.analytics.display_evidence[0];
  delete evidence.references;
  assert.throws(() => decodeDisplayFrame(wire));
});

test('invalid frame ownership and nonnegotiated source shapes cannot expose a hydrated frame', () => {
  const { wire } = sample();
  for (const value of [null, false, [], 'frame', { ...wire, version: '2' }, { ...wire, type: 'event' },
    { ...wire, session_id: null }, { ...wire, generation: 7 }, { ...wire, generation: '-1' },
    { ...wire, frame_id: '1.5' }, { ...wire, frame_id: null }, { ...wire, source: null },
    { ...wire, source: { ...wire.source, display_only: false } }, { ...wire, source: { ...wire.source, mode: 'replay' } }]) {
    assert.throws(() => decodeDisplayFrame(value));
  }
});
