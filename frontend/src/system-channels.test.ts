import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Analytics, Book, Frame, ProcessingObservation, SubscriptionStatus } from './api.ts';
import { channelEvidenceScope, channelOperationalEvidence, frameCollectionState, nativeChannelKey, nativeChannelLabel, processingWaterfall } from './integration/system-channels.ts';

function subscription(): SubscriptionStatus {
  return {
    key: { venue: 'venue', api_family: 'spot', instrument_id: 'venue:BTC-USD', channel: 'book', depth: '20', aggregation: [['precision', 'exact']] },
    stream_id: 'book-stream', reference_count: '0', lifecycle: 'connecting', connection_epoch: '2',
    queue_depth: '0', queue_bytes: '0', reason: '', capture_complete: false, last_processing: null,
    processed_frames: '0', queue_highwater_count: '0', queue_highwater_bytes: '0',
  };
}

function observation(): ProcessingObservation {
  const base = 9007199254740993123456789n;
  return {
    clock_id: 'native-clock', ingest_ordinal: '9007199254740999', receive_mono_ns: base.toString(),
    queue_exit_mono_ns: (base + 1n).toString(), decode_start_mono_ns: (base + 3n).toString(),
    decode_end_mono_ns: (base + 6n).toString(), validation_end_mono_ns: (base + 10n).toString(),
    normalized_mono_ns: (base + 15n).toString(), publish_mono_ns: (base + 21n).toString(),
  };
}

test('native channel identity distinguishes every subscription dimension and stream', () => {
  const original = subscription();
  const variants: SubscriptionStatus[] = [
    { ...original, key: { ...original.key, venue: 'other-venue' } },
    { ...original, key: { ...original.key, api_family: 'perpetual' } },
    { ...original, key: { ...original.key, instrument_id: 'venue:ETH-USD' } },
    { ...original, key: { ...original.key, channel: 'trades' } },
    { ...original, key: { ...original.key, depth: null } },
    { ...original, key: { ...original.key, depth: 'null' } },
    { ...original, key: { ...original.key, aggregation: [] } },
    { ...original, key: { ...original.key, aggregation: [['precision', 'rounded']] } },
    { ...original, stream_id: 'replacement-stream' },
  ];
  const identities = [original, ...variants].map(nativeChannelKey);
  assert.equal(new Set(identities).size, identities.length);
  assert.equal(nativeChannelKey({ ...original, connection_epoch: '99', queue_depth: '100', lifecycle: 'live', reference_count: '4' }), nativeChannelKey(original));
});

test('delimiter-bearing native identities and nested aggregation cannot collide', () => {
  const left = subscription();
  left.key = { ...left.key, venue: 'a/b', api_family: 'c', aggregation: [['a,b', 'c']] };
  const right = { ...left, key: { ...left.key, venue: 'a', api_family: 'b/c', aggregation: [['a', 'b,c']] } };
  assert.notEqual(nativeChannelKey(left), nativeChannelKey(right));
  const label = nativeChannelLabel(left);
  for (const value of ['a/b', 'c', 'venue:BTC-USD', 'book', '20', '[["a,b","c"]]', 'book-stream']) assert.ok(label.includes(value));
});

test('waterfall subtracts exact integer nanoseconds before any display conversion', () => {
  const input = observation();
  const result = processingWaterfall(input);
  assert.equal(result.status, 'measured');
  if (result.status !== 'measured') assert.fail(result.reason);
  assert.equal(result.clockId, 'native-clock');
  assert.equal(result.ordinal, input.ingest_ordinal);
  assert.equal(result.totalNs, '21');
  assert.deepEqual(result.stages.map(stage => stage.durationNs), ['0', '1', '2', '3', '4', '5', '6']);
  assert.deepEqual(result.stages.map(stage => stage.elapsedNs), ['0', '1', '3', '6', '10', '15', '21']);
  assert.equal(result.stages[0]!.stampNs, '9007199254740993123456789');
  assert.equal(result.stages[6]!.stampNs, '9007199254740993123456810');
});

test('observed zero duration is distinct from missing observations and missing stamps', () => {
  const input: ProcessingObservation = { clock_id: 'clock', ingest_ordinal: '0', receive_mono_ns: '0', queue_exit_mono_ns: '0',
    decode_start_mono_ns: '0', decode_end_mono_ns: '0', validation_end_mono_ns: '0', normalized_mono_ns: '0', publish_mono_ns: '0' };
  const measured = processingWaterfall(input);
  assert.equal(measured.status, 'measured');
  if (measured.status !== 'measured') assert.fail(measured.reason);
  assert.equal(measured.totalNs, '0');
  assert.ok(measured.stages.every(stage => stage.durationNs === '0' && stage.widthPercent === 0 && stage.startPercent === 0));
  assert.equal(processingWaterfall(null).status, 'unavailable');
  assert.equal(processingWaterfall({ ...input, decode_end_mono_ns: '' }).status, 'unavailable');
  assert.equal(processingWaterfall({ ...input, clock_id: '' }).status, 'unavailable');
  assert.equal(processingWaterfall({ ...input, clock_id: '   ' }).status, 'unavailable');
});

test('a positive overall span cannot conceal an internal backward stage or negative stamp', () => {
  const input = observation();
  const result = processingWaterfall({ ...input, validation_end_mono_ns: input.receive_mono_ns });
  assert.equal(result.status, 'invalid');
  if (result.status === 'invalid') assert.match(result.reason, /precedes/);
  assert.equal(processingWaterfall({ ...input, publish_mono_ns: '0' }).status, 'invalid');
  assert.equal(processingWaterfall({ ...input, receive_mono_ns: '-1' }).status, 'invalid');
  assert.equal(processingWaterfall({ ...input, receive_mono_ns: '1.5' }).status, 'invalid');
  assert.equal(processingWaterfall({ ...input, receive_mono_ns: 'NaN' }).status, 'invalid');
  assert.equal(processingWaterfall({ ...input, ingest_ordinal: '' }).status, 'invalid');
  assert.equal(processingWaterfall({ ...input, ingest_ordinal: '-1' }).status, 'invalid');
});

test('operational ages distinguish inbound traffic from accepted books with exact frame-relative subtraction', () => {
  const published = 9007199254740993123456789n;
  const input = { ...subscription(), last_receive_mono_ns: (published - 1n).toString(),
    last_book_observation_mono_ns: (published - 60000000000n).toString(), analytical_queue_depth: '9007199254740999' };
  const result = channelOperationalEvidence(input, published.toString());
  assert.deepEqual(result, {
    lastReceiveAge: { status: 'measured', ageNs: '1' },
    lastBookAge: { status: 'measured', ageNs: '60000000000' },
    analyticalQueueDepth: '9007199254740999',
  });
  assert.deepEqual(channelOperationalEvidence({ ...input, last_receive_mono_ns: published.toString() }, published.toString()).lastBookAge,
    { status: 'measured', ageNs: '60000000000' });
});

test('missing operational clocks never borrow processing stamps or turn unknown backlog into zero', () => {
  const input = { ...subscription(), last_processing: observation() };
  for (const missing of [undefined, null, '']) {
    const result = channelOperationalEvidence({ ...input, last_receive_mono_ns: missing,
      last_book_observation_mono_ns: missing, analytical_queue_depth: missing }, '100');
    assert.equal(result.lastReceiveAge.status, 'unavailable');
    assert.equal(result.lastBookAge.status, 'unavailable');
    assert.equal(result.analyticalQueueDepth, null);
  }
  const receiptOnly = channelOperationalEvidence({ ...input, last_receive_mono_ns: '99' }, '100');
  assert.deepEqual(receiptOnly.lastReceiveAge, { status: 'measured', ageNs: '1' });
  assert.equal(receiptOnly.lastBookAge.status, 'unavailable');
  const zero = channelOperationalEvidence({ ...input, last_receive_mono_ns: '0',
    last_book_observation_mono_ns: '0', analytical_queue_depth: '0' }, '0');
  assert.deepEqual(zero.lastReceiveAge, { status: 'measured', ageNs: '0' });
  assert.deepEqual(zero.lastBookAge, { status: 'measured', ageNs: '0' });
  assert.equal(zero.analyticalQueueDepth, '0');
});

test('regressing or malformed operational clocks stay unavailable independently of healthy inbound traffic', () => {
  const input = { ...subscription(), last_receive_mono_ns: '100', last_book_observation_mono_ns: '101' };
  const regressed = channelOperationalEvidence(input, '100');
  assert.deepEqual(regressed.lastReceiveAge, { status: 'measured', ageNs: '0' });
  assert.equal(regressed.lastBookAge.status, 'invalid');
  for (const invalid of ['-1', '1.5', 'NaN', ' ', '1e3', '1\n', '1\t']) {
    const result = channelOperationalEvidence({ ...input, last_receive_mono_ns: invalid,
      last_book_observation_mono_ns: invalid, analytical_queue_depth: invalid }, '100');
    assert.equal(result.lastReceiveAge.status, 'invalid');
    assert.equal(result.lastBookAge.status, 'invalid');
    assert.equal(result.analyticalQueueDepth, null);
  }
  for (const unknownPublication of ['', '-1', 'NaN']) {
    const result = channelOperationalEvidence(input, unknownPublication);
    assert.equal(result.lastReceiveAge.status, 'unavailable');
    assert.equal(result.lastBookAge.status, 'unavailable');
  }
});

const reference = { session_id: 'source', clock_id: 'clock', ingest_ordinal: '0', event_index: '0', receive_mono_ns: '0', receive_wall_ns: '0', exchange_event_wall_ns: null };
function book(): Book {
  return { instrument_id: 'BTC', bids: [], asks: [], asof: reference, revision: '0',
    presentation: { depth_limit: 20, bids_omitted: 0, asks_omitted: 0 },
    quality: { lifecycle: 'connecting', integrity: 'unknown', source_mode: 'replay', recorded_source_mode: 'live', capture_complete: false,
      reason_codes: [], coverage: { subscribed_depth: '20', retained_bid_levels: '0', retained_ask_levels: '0', full_depth: false } } };
}
function analytics(): Analytics {
  return { instrument_id: 'BTC', metrics: [], tape: [], profile: [], display_evidence: [], reasons: [],
    presentation: { profile_limit: 0, profile_omitted: 0, evidence_limit: 0, evidence_omitted: 0 } };
}
function frame(): Frame {
  return { version: '1', type: 'frame', frame_id: '1', session_id: 'document', generation: '1', status: 'paused',
    selection: { instrument_id: 'BTC', metadata_status: 'verified', metadata_version: '1' },
    source: { id: 'replay', mode: 'replay', label: 'Replay', status: 'ready', synthetic: false, recording: true, duration_ns: null, streams: 2, reasons: [] },
    book: null, analytics: null, replay: null, health: { ready: false, reasons: [] }, error: null,
    telemetry: { published_mono_ns: '0', queue_depth: 0, queue_highwater: 0, coalesced: 0, overflows: 0, ack_expired: 0, ingestion: [],
      observer_duration_ms: null, queue_wait_ms: null, publish_to_ack_upper_bound_ms: null, browser_receive_to_paint_ms: null } };
}

test('book and tape absence are independent of observed empty bounded collections', () => {
  const input = frame();
  assert.equal(frameCollectionState(input, 'book'), 'missing');
  assert.equal(frameCollectionState(input, 'trades'), 'missing');
  input.book = book();
  assert.equal(frameCollectionState(input, 'book'), 'empty');
  assert.equal(frameCollectionState(input, 'trades'), 'missing');
  input.book.bids.push({ price: '1', quantity: '2' });
  assert.equal(frameCollectionState(input, 'book'), 'observed');
  input.analytics = analytics();
  assert.equal(frameCollectionState(input, 'trades'), 'empty');
  input.analytics.tape.push({ asof: reference, stream_id: 'trades', base_quantity: '2', quote_notional: '2',
    trade: { trade_id: null, dedup_key: 'trade', price: '1', quantity: '2', quantity_unit: 'BTC', taker_side: 'unknown', side_provenance: 'unknown', is_subscription_history: true } });
  assert.equal(frameCollectionState(input, 'trades'), 'observed');
  input.book = null;
  assert.equal(frameCollectionState(input, 'book'), 'missing');
  assert.equal(frameCollectionState(input, 'trades'), 'observed');
});

test('other-instrument receipts never masquerade as selected-primary evidence', () => {
  const input = frame();
  input.book = book();
  input.analytics = analytics();
  input.selection.instrument_id = 'ETH';
  assert.equal(frameCollectionState(input, 'book'), 'missing');
  assert.equal(frameCollectionState(input, 'trades'), 'missing');
  input.selection.instrument_id = null;
  assert.equal(frameCollectionState(input, 'book'), 'missing');
  assert.equal(frameCollectionState(input, 'trades'), 'missing');
});

test('unavailable client analytics do not suppress independently observed live registry evidence', () => {
  const input = frame();
  input.source.mode = 'live';
  input.status = 'unavailable';
  input.health.reasons = ['analytical_queue_overflow'];
  input.telemetry.overflows = 1;
  const raw = subscription();
  raw.lifecycle = 'live';
  raw.last_processing = observation();
  input.telemetry.ingestion = [raw];
  raw.provider_http_status = '429';
  raw.retry_after_mono_ns = '9007199254740993123456789';
  raw.retry_remaining_ns = '120000000000';
  raw.last_receive_mono_ns = input.telemetry.published_mono_ns;
  raw.last_book_observation_mono_ns = input.telemetry.published_mono_ns;
  raw.analytical_queue_depth = '0';
  // Even zero-age operational clocks and an empty local backlog cannot qualify a retained book.
  input.book = book();
  const scope = channelEvidenceScope(input, true, false);
  assert.equal(scope.registryFrame?.telemetry.ingestion[0], raw);
  assert.equal(scope.primaryFrame, null);
  assert.deepEqual(channelOperationalEvidence(raw, input.telemetry.published_mono_ns), {
    lastReceiveAge: { status: 'measured', ageNs: '0' },
    lastBookAge: { status: 'measured', ageNs: '0' },
    analyticalQueueDepth: '0',
  });
  assert.equal(processingWaterfall(scope.registryFrame!.telemetry.ingestion[0]!.last_processing).status, 'measured');
  assert.equal(scope.frame?.telemetry.overflows, 1);
  assert.equal(scope.registryFrame?.telemetry.ingestion[0]?.provider_http_status, '429');
  assert.equal(scope.registryFrame?.telemetry.ingestion[0]?.retry_after_mono_ns, '9007199254740993123456789');
  assert.equal(scope.registryFrame?.telemetry.ingestion[0]?.retry_remaining_ns, '120000000000');
});

test('disconnection removes retained registry evidence and replay never supplies a live sampler', () => {
  const input = frame();
  input.source.mode = 'live';
  input.telemetry.ingestion = [subscription()];
  assert.deepEqual(channelEvidenceScope(input, false, true), { frame: null, primaryFrame: null, registryFrame: null });
  input.source.mode = 'replay';
  const replay = channelEvidenceScope(input, true, true);
  assert.equal(replay.primaryFrame, input);
  assert.equal(replay.registryFrame, null);
  assert.deepEqual(channelEvidenceScope(null, true, true), { frame: null, primaryFrame: null, registryFrame: null });
});
