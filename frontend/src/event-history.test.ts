import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Frame, Instrument } from './api.ts';
import { defaultEventWindow, describeEvent, EVENT_MEMORY_BUDGET, EventHistoryQuery, eventHistoryPath, eventScope, eventUnits, parseEventWindow, sampleIsAdmitted } from './integration/event-history.ts';
import type { EventEnvelope, EventHistoryResponse, EventScope, EventSingleton, EventTransport, NativeAdmissionScope } from './integration/event-history.ts';

const scope: EventScope = { sessionId: 'terminal-session', generation: '4', sourceId: 'recording', sourceIdentity: 'native-source',
  clockId: 'source-clock', clockRevision: 2, highwater: '592', frontier: '592', instrumentId: 'venue:spot:BTC-USD', mode: 'replay' };
const admission: NativeAdmissionScope = { ...scope };
function frame(patch: Partial<Frame> = {}): Frame {
  return { session_id: scope.sessionId, generation: scope.generation, status: 'paused',
    selection: { instrument_id: scope.instrumentId, metadata_status: 'verified', metadata_version: 'm1' },
    source: { id: scope.sourceId, mode: scope.mode }, replay: { cursor: { delivery_index: scope.frontier } }, ...patch } as Frame;
}
function envelope(ordinal: string, index: string, payload: Record<string, unknown> = {
  trade_id: 'same-trade-id', dedup_key: `${ordinal}:${index}`, price: '100.000000000000000001', quantity: '0.000000000000000003',
  quantity_unit: 'base', taker_side: 'unknown', side_provenance: 'unknown', is_subscription_history: false,
}): EventEnvelope {
  return { session_id: 'source-session', segment_id: 'segment', stream_id: 'stream',
    key: { venue: 'venue', api_family: 'spot', instrument_id: scope.instrumentId, channel: 'trades', depth: null, aggregation: [] },
    instrument_metadata_version: 'm1', connection_id: 'connection', connection_epoch: '7', clock_id: 'source-clock',
    ingest_ordinal: ordinal, event_index: index, receive_wall_ns: '1700000000000000001', receive_mono_ns: '9007199254740993001',
    exchange_event_wall_ns: null, exchange_time_kind: null, source_mode: 'ws_live', payload, schema_version: '1',
    sequence: null, checksum: null, raw_ref: { file_id: 'opaque', frame_ordinal: ordinal, payload_sha256: 'abc' },
    process_start_mono_ns: null, process_end_mono_ns: null, publish_mono_ns: null };
}
function response(events: EventEnvelope[], patch: Partial<EventHistoryResponse> = {}): EventHistoryResponse {
  return { generation: scope.generation, cursor: scope.frontier, events, truncated: false, ...patch };
}
function deferred() {
  const calls: { input: EventSingleton; signal: AbortSignal; resolve: (response: EventHistoryResponse) => void; reject: (error: Error) => void }[] = [];
  const transport: EventTransport = (input, signal) => {
    const { promise, resolve, reject } = Promise.withResolvers<EventHistoryResponse>();
    calls.push({ input, signal, resolve, reject });
    return promise;
  };
  const owner = new EventHistoryQuery(transport);
  owner.update(scope, true);
  return { owner, calls };
}

test('default last twelve covers native cut, book and recovery deliveries without ordinal assumptions', () => {
  assert.deepEqual(defaultEventWindow(scope), { start: '581', end: '592', limit: 100 });
  assert.deepEqual(defaultEventWindow({ ...scope, frontier: '4' }), { start: '1', end: '4', limit: 100 });
  assert.deepEqual(defaultEventWindow({ ...scope, frontier: '0' }), { start: '1', end: '0', limit: 100 });
  assert.throws(() => parseEventWindow('1', '1', '100', { ...scope, frontier: '0' }), /admitted/);
});

test('window inputs and GET query retain exact delivery strings beyond Number precision', () => {
  const large = { ...scope, frontier: '1000000000000000000', highwater: '1000000000000000000' };
  const window = parseEventWindow('0999999999999999999', '1000000000000000000', '1000', large);
  assert.deepEqual(window, { start: '999999999999999999', end: '1000000000000000000', limit: 1000 });
  const path = eventHistoryPath({ session_id: 'terminal /?', generation: '4', start_delivery: window.end, end_delivery: window.end, limit: 1000 });
  const params = new URL(path, 'http://unit.invalid').searchParams;
  assert.equal(params.get('start_delivery'), large.frontier);
  assert.equal(params.get('end_delivery'), large.frontier);
  assert.equal(params.get('session_id'), 'terminal /?');
  for (const [start, end, limit] of [['0', '1', '100'], ['1', '17', '100'], ['2', '1', '100'], ['1', '2', '0'],
    ['1', '2', '1001'], ['1.0', '2', '100'], ['1', '1000000000000000001', '100'], ['1', '2', 'NaN']]) {
    assert.throws(() => parseEventWindow(start!, end!, limit!, large));
  }
});

test('scope requires matching admission owner, known clocks and reconciled replay frontier', () => {
  assert.equal(eventScope(frame(), admission, true).scope?.frontier, '592');
  for (const changed of [null, { ...admission, sessionId: 'other' }, { ...admission, generation: '5' },
    { ...admission, sourceId: 'other' }, { ...admission, clockId: null }, { ...admission, sourceIdentity: '' },
    { ...admission, highwater: '593' }, { ...admission, highwater: 'bad' }]) {
    assert.equal(eventScope(frame(), changed, true).scope, null);
  }
  assert.match(eventScope(frame(), { ...admission, clockId: null }, true).reason!, /clock/);
  assert.equal(eventScope(frame(), admission, false).scope, null);
  assert.equal(eventScope(frame({ replay: null }), admission, true).scope, null);
  const live = frame({ source: { ...frame().source, mode: 'live' }, replay: null });
  assert.equal(eventScope(live, { ...admission, highwater: '99' }, true).scope?.frontier, '99');
});

test('delivery zero retains the terminal generation but cannot admit a history window without a clock', () => {
  const current = frame({ replay: { cursor: { delivery_index: '0' } } as Frame['replay'] });
  const noClock = { ...admission, highwater: '0', clockId: null };
  assert.equal(current.generation, '4');
  assert.equal(eventScope(current, noClock, true).scope, null);
  assert.match(eventScope(current, noClock, true).reason!, /clock/);
  const clocked = eventScope(current, { ...noClock, clockId: 'source-clock' }, true).scope!;
  assert.throws(() => parseEventWindow('0', '0', '100', clocked), /between 1/);
  assert.throws(() => parseEventWindow('1', '1', '100', clocked), /exceeds admitted delivery 0/);
});

test('singleton requests are sequential, use the remaining aggregate budget and preserve all native boundary rows', async () => {
  const { owner, calls } = deferred();
  const run = owner.read({ start: '591', end: '592', limit: 4 });
  assert.equal(calls.length, 1);
  await owner.read({ start: '591', end: '592', limit: 4 });
  assert.equal(calls.length, 1, 'a second submit cannot create a competing owner');
  assert.equal(calls[0]!.input.start_delivery, '591');
  assert.equal(calls[0]!.input.end_delivery, '591');
  const first = [envelope('999', '7'), envelope('3', '2')];
  calls[0]!.resolve(response(first));
  await Promise.resolve();
  assert.equal(calls.length, 2);
  assert.equal(calls[1]!.input.start_delivery, '592');
  assert.equal(calls[1]!.input.end_delivery, '592');
  assert.equal(calls[1]!.input.limit, 2);
  calls[1]!.resolve(response([envelope('2', '19'), envelope('1', '0')]));
  await run;
  const sample = owner.getSnapshot().data!;
  assert.equal(sample.complete, true, 'exact aggregate count at final complete delivery is not truncation');
  assert.deepEqual(sample.rows.map(row => [row.delivery, row.envelope.ingest_ordinal, row.envelope.event_index]),
    [['591', '999', '7'], ['591', '3', '2'], ['592', '2', '19'], ['592', '1', '0']]);
  assert.equal(sample.rows[0]!.envelope, first[0], 'full original envelope retained without enrichment');
  assert.equal(sample.rows[0]!.envelope.payload.price, '100.000000000000000001');
  assert.equal(sample.rows[0]!.envelope.session_id, 'source-session');
  assert.equal(sample.rows[0]!.request.session_id, 'terminal-session');
  assert.equal(sample.rows[1]!.nativePosition, 1, 'array position is separate from native event_index');
});

test('a split singleton keeps only its labeled prefix and never skips to another delivery', async () => {
  const calls: EventSingleton[] = [];
  const owner = new EventHistoryQuery(async input => { calls.push(input); return response([envelope('800', '0'), envelope('800', '1')], { truncated: true }); });
  owner.update(scope, true);
  await owner.read({ start: '591', end: '592', limit: 2 });
  const sample = owner.getSnapshot().data!;
  assert.equal(calls.length, 1);
  assert.equal(sample.complete, false);
  assert.equal(sample.completeThrough, null);
  assert.equal(sample.examined, '591');
  assert.equal(sample.rows.length, 2);
  assert.ok(sample.rows.every(row => !row.singletonComplete));
  assert.match(sample.reason!, /singleton truncated/);
});

test('aggregate count stopping does not query or pretend to examine an unsampled suffix', async () => {
  let count = 0;
  const owner = new EventHistoryQuery(async () => { count++; return response([envelope('42', '3')]); });
  owner.update(scope, true);
  await owner.read({ start: '591', end: '592', limit: 1 });
  const sample = owner.getSnapshot().data!;
  assert.equal(count, 1);
  assert.equal(sample.complete, false);
  assert.equal(sample.completeThrough, '591');
  assert.equal(sample.examined, '591');
  assert.match(sample.reason!, /Aggregate event limit/);
});

test('byte budget stops on a whole singleton, does not skip oversized rows and stays finite', async () => {
  let count = 0;
  const owner = new EventHistoryQuery(async () => { count++; return response([envelope('42', '0', { kind: 'heartbeat', reason_code: 'none', detail: 'x'.repeat(EVENT_MEMORY_BUDGET) })]); });
  owner.update(scope, true);
  await owner.read({ start: '591', end: '592', limit: 100 });
  const sample = owner.getSnapshot().data!;
  assert.equal(count, 1);
  assert.equal(sample.rows.length, 0);
  assert.equal(sample.bytes, 0);
  assert.equal(sample.examined, '591');
  assert.equal(sample.complete, false);
  assert.match(sample.reason!, /1 MiB/);
});

test('duplicate native identity stops rather than deduplicating and continuing', async () => {
  let count = 0;
  const duplicate = envelope('999', '4');
  const owner = new EventHistoryQuery(async () => { count++; return response([duplicate, duplicate]); });
  owner.update(scope, true);
  await owner.read({ start: '591', end: '592', limit: 100 });
  const sample = owner.getSnapshot().data!;
  assert.equal(count, 1);
  assert.equal(sample.rows.length, 1);
  assert.equal(sample.rows[0]!.singletonComplete, false);
  assert.equal(sample.completeThrough, null);
  assert.match(sample.reason!, /Repeated native envelope/);
});

test('no matching envelopes, lost-only truncation and an HTTP error remain distinct', async () => {
  for (const truncated of [false, true]) {
    const owner = new EventHistoryQuery(async () => response([], { truncated }));
    owner.update(scope, true);
    await owner.read({ start: '592', end: '592', limit: 100 });
    assert.equal(owner.getSnapshot().data!.rows.length, 0);
    assert.equal(owner.getSnapshot().data!.complete, !truncated);
    assert.equal(owner.getSnapshot().error, null);
  }
  const { owner, calls } = deferred();
  const run = owner.read({ start: '591', end: '592', limit: 100 });
  calls[0]!.resolve(response([envelope('1', '0')]));
  await Promise.resolve();
  calls[1]!.reject(new Error('HTTP 503: source unavailable'));
  await run;
  assert.equal(owner.getSnapshot().data!.rows.length, 1, 'only labeled earlier singleton evidence survives the failed window');
  assert.equal(owner.getSnapshot().data!.complete, false);
  assert.equal(owner.getSnapshot().data!.examined, '591');
  assert.match(owner.getSnapshot().error!, /HTTP 503/);
});

test('obsolete generation and unadmitted response cursors cannot install rows', async () => {
  for (const patch of [{ generation: '5' }, { cursor: '590' }, { cursor: '593' }, { cursor: 'bad' }]) {
    const owner = new EventHistoryQuery(async () => response([envelope('1', '0')], patch));
    owner.update(scope, true);
    await owner.read({ start: '591', end: '592', limit: 100 });
    assert.equal(owner.getSnapshot().data!.rows.length, 0);
    assert.equal(owner.getSnapshot().data!.complete, false);
    assert.match(owner.getSnapshot().error!, /Obsolete/);
  }
});

test('generation, owner, source, selection, clock, revision, disconnect and rewind latch cancellation even if identity returns', async () => {
  const changes: (EventScope | null)[] = [null, { ...scope, generation: '5' }, { ...scope, sessionId: 'replacement' },
    { ...scope, sourceId: 'other' }, { ...scope, sourceIdentity: 'other-native' }, { ...scope, instrumentId: 'other-instrument' },
    { ...scope, clockId: 'other-clock' }, { ...scope, clockRevision: 3 },
    { ...scope, frontier: '591', highwater: '591' }, { ...scope, highwater: '591' }];
  for (const changed of changes) {
    const { owner, calls } = deferred();
    const run = owner.read({ start: '591', end: '592', limit: 100 });
    owner.update(changed, true);
    assert.equal(calls[0]!.signal.aborted, true);
    owner.update(scope, true);
    calls[0]!.resolve(response([envelope('1', '0')]));
    await run;
    assert.equal(calls.length, 1, 'obsolete first result cannot trigger the next singleton');
    assert.equal(owner.getSnapshot().data, null);
    assert.equal(owner.getSnapshot().busy, false);
  }
});

test('inactive, hidden and mutation suspension abort the flight and never auto-read on return', async () => {
  const { owner, calls } = deferred();
  const run = owner.read({ start: '591', end: '592', limit: 100 });
  owner.suspend();
  assert.equal(calls[0]!.signal.aborted, true);
  owner.update(scope, true);
  calls[0]!.resolve(response([envelope('1', '0')]));
  await run;
  assert.equal(owner.getSnapshot().data, null);
  assert.equal(calls.length, 1);
  const next = owner.read({ start: '592', end: '592', limit: 100 });
  calls[1]!.resolve(response([envelope('1', '0')]));
  await next;
  const retained = owner.getSnapshot().data;
  owner.update(scope, false);
  owner.update(scope, true);
  assert.equal(owner.getSnapshot().data, retained, 'valid selection can survive unrelated navigation');
  assert.equal(calls.length, 2);
});

test('normal forward movement retains bounded evidence but any cursor retreat clears it permanently', async () => {
  const owner = new EventHistoryQuery(async () => response([envelope('1', '0')]));
  owner.update(scope, true);
  await owner.read({ start: '592', end: '592', limit: 100 });
  const sample = owner.getSnapshot().data!;
  owner.update({ ...scope, frontier: '600', highwater: '600' }, true);
  assert.equal(owner.getSnapshot().data, sample);
  assert.equal(sampleIsAdmitted(sample, { ...scope, frontier: '600', highwater: '600' }), true);
  owner.update({ ...scope, frontier: '599', highwater: '599' }, true);
  assert.equal(owner.getSnapshot().data, null, 'even a retreat above the selected window is a boundary');
  owner.update({ ...scope, frontier: '600', highwater: '600' }, true);
  assert.equal(owner.getSnapshot().data, null, 'forward recovery cannot revive obsolete rows');
});

test('live forward motion is allowed during finite extraction but replay motion cancels comparison', async () => {
  const { owner, calls } = deferred();
  const liveScope = { ...scope, mode: 'live' as const };
  owner.update(liveScope, true);
  const run = owner.read({ start: '591', end: '592', limit: 100 });
  owner.update({ ...liveScope, highwater: '600', frontier: '600' }, true);
  calls[0]!.resolve(response([envelope('1', '0')], { cursor: '600' }));
  await Promise.resolve();
  assert.equal(calls.length, 2);
  calls[1]!.resolve(response([envelope('2', '0')], { cursor: '600' }));
  await run;
  assert.equal(owner.getSnapshot().data!.complete, true);
  assert.equal(owner.getSnapshot().data!.scope.frontier, '592', 'request scope remains fixed');
  const replay = deferred();
  const replayRun = replay.owner.read({ start: '591', end: '592', limit: 100 });
  replay.owner.update({ ...scope, frontier: '593' }, true);
  assert.equal(replay.calls[0]!.signal.aborted, true);
  replay.calls[0]!.resolve(response([envelope('1', '0')]));
  await replayRun;
  assert.equal(replay.owner.getSnapshot().data, null);
});

test('all six native payloads are schema-aware, exact and do not borrow mismatched metadata', () => {
  const instrument = { instrument_id: scope.instrumentId, metadata_version: 'm1', quote: { asset_id: 'asset:USD' },
    quantity_unit: 'base', base: { asset_id: 'asset:BTC', ticker: 'BTC' }, settlement: null } as Instrument;
  const trade = envelope('1', '0');
  assert.equal(describeEvent(trade, instrument).kind, 'Trade');
  assert.match(describeEvent(trade, instrument).summary, /unknown.*0\.000000000000000003 BTC.*asset:USD.*subscription history: false/);
  assert.match(describeEvent(trade, { ...instrument, metadata_version: 'm2' }).summary, /base \(asset unavailable for this metadata version\).*price unit unavailable/);
  assert.equal(eventUnits(trade, instrument).settlement, 'None declared');
  assert.equal(eventUnits(trade).settlement, 'unavailable');
  assert.equal(eventUnits(trade, { ...instrument, metadata_version: 'm2' }).settlement, 'unavailable');
  assert.equal(eventUnits(trade, { ...instrument, instrument_id: 'other-instrument' }).settlement, 'unavailable');
  assert.match(describeEvent({ ...trade, payload: { ...trade.payload, quantity_unit: 'contracts' } }, instrument).summary, /0\.000000000000000003 contracts/);
  assert.match(describeEvent({ ...trade, payload: { ...trade.payload, quantity_unit: null } }, instrument).summary, /0\.000000000000000003 unavailable/);
  assert.equal(describeEvent(envelope('2', '0', { kind: 'snapshot', changes: [], subscribed_depth: '50', reset_reason: null }), instrument).boundary, false);
  assert.equal(describeEvent(envelope('3', '0', { kind: 'reset', reason_code: 'source_reset', detail: 'native reset' }), instrument).boundary, true);
  const cases: [string, Record<string, unknown>][] = [
    ['Book', { kind: 'delta', changes: [{ side: 'bid', price: '1', quantity: '2', quantity_semantics: 'absolute' }], subscribed_depth: '50', reset_reason: null }],
    ['Reference', { kind: 'mark', price: '10.0000000000000001', currency: 'asset:USDT', interval_ns: null }],
    ['Context', { mark: null, oracle: '9', funding_rate: '0.0001', funding_interval_ns: '28800000000000', open_interest: '4', open_interest_unit: 'BTC' }],
    ['Control', { kind: 'disconnect', reason_code: 'transport_lost', detail: 'native detail' }],
    ['Gap', { reason_code: 'sequence_gap', continuity_lost: true, capture_lost: false, affected_streams: ['stream'], first_missing_ordinal: '77', last_missing_ordinal: null }],
  ];
  for (const [kind, payload] of cases) {
    const event = envelope('77', '0', payload);
    assert.equal(describeEvent(event, instrument).kind, kind);
    assert.deepEqual(JSON.parse(JSON.stringify(event)).payload, payload);
  }
  const gap = describeEvent(envelope('77', '0', cases[4]![1]));
  assert.match(gap.summary, /continuity lost: true · capture lost: false/);
  assert.equal(gap.boundary, true);
  assert.equal(describeEvent(envelope('77', '0', { future_schema: 'unknown' })).kind, 'Unknown payload');
  assert.equal(trade.exchange_event_wall_ns, null, 'missing exchange clock never becomes receive time');
});

test('settlement renders its exact native identity alongside a distinct ticker without changing quote or base units', () => {
  const instrument = { instrument_id: scope.instrumentId, metadata_version: 'm1',
    quote: { asset_id: 'native:quote:USD', ticker: 'USD', native_token_id: null },
    quantity_unit: 'base', base: { asset_id: 'native:base:BTC', ticker: 'BTC', native_token_id: null },
    settlement: { asset_id: 'native:token:42', ticker: 'USDC', native_token_id: '42' } } as Instrument;
  const trade = envelope('1', '0');
  assert.deepEqual(eventUnits(trade, instrument), {
    price: 'native:quote:USD', quantity: 'base; base asset native:base:BTC', settlement: 'native:token:42 (USDC)',
  });
  assert.equal(eventUnits(trade, { ...instrument,
    settlement: { ...instrument.settlement!, asset_id: 'native:token:99', native_token_id: '99' },
  }).settlement, 'native:token:99 (USDC)');
  assert.equal(eventUnits(trade, { ...instrument,
    settlement: { asset_id: 'USDC', ticker: 'USDC', native_token_id: null },
  }).settlement, 'USDC');
  assert.equal(eventUnits(trade, { ...instrument,
    settlement: { ...instrument.settlement!, ticker: '' },
  }).settlement, 'native:token:42');
  assert.equal(eventUnits(trade, { ...instrument, settlement: null }).settlement, 'None declared');
});

test('unknown or mismatched metadata cannot supply a native settlement identity or ticker', () => {
  const instrument = { instrument_id: scope.instrumentId, metadata_version: 'm1',
    quote: { asset_id: 'native:quote:USD', ticker: 'USD', native_token_id: null },
    quantity_unit: 'base', base: { asset_id: 'native:base:BTC', ticker: 'BTC', native_token_id: null },
    settlement: { asset_id: 'native:token:42', ticker: 'USDC', native_token_id: '42' } } as Instrument;
  const trade = envelope('1', '0');
  for (const metadata of [undefined, { ...instrument, metadata_version: 'm2' },
    { ...instrument, instrument_id: 'other-instrument' },
    { ...instrument, metadata_version: 'm2', settlement: null }]) {
    assert.deepEqual(eventUnits(trade, metadata), {
      price: 'price unit unavailable for this metadata version',
      quantity: 'quantity unit unavailable for this metadata version', settlement: 'unavailable',
    });
  }
});

test('lagging replay bridge cannot start reads but does not invalidate an already admitted sample', async () => {
  let count = 0;
  const owner = new EventHistoryQuery(async () => { count++; return response([envelope('1', '0')]); });
  owner.update({ ...scope, highwater: '591' }, true);
  await owner.read({ start: '591', end: '592', limit: 100 });
  assert.equal(count, 0);
  owner.update(scope, true);
  await owner.read({ start: '592', end: '592', limit: 100 });
  const sample = owner.getSnapshot().data!;
  assert.equal(count, 1);
  owner.update({ ...scope, frontier: '600' }, true);
  assert.equal(owner.getSnapshot().data, sample);
  await owner.read({ start: '592', end: '600', limit: 100 });
  assert.equal(count, 1, 'cannot borrow a lagging native clock for a new fixed replay read');
});

test('an older native event clock remains exact evidence rather than borrowing the current clock', async () => {
  const historical = { ...envelope('71', '9'), clock_id: 'historical-clock', connection_epoch: '2' };
  const owner = new EventHistoryQuery(async () => response([historical]));
  owner.update(scope, true);
  await owner.read({ start: '592', end: '592', limit: 100 });
  const sample = owner.getSnapshot().data!;
  assert.equal(sample.scope.clockId, 'source-clock');
  assert.equal(sample.rows[0]!.envelope.clock_id, 'historical-clock');
  assert.equal(sample.rows[0]!.envelope.connection_epoch, '2');
  assert.equal(sample.rows[0]!.delivery, '592', 'only the exact singleton coordinate supports staging');
});

test('a late cancelled result cannot overwrite or release a replacement read', async () => {
  const { owner, calls } = deferred();
  const oldRead = owner.read({ start: '591', end: '592', limit: 100 });
  owner.suspend();
  owner.update(scope, true);
  const replacement = owner.read({ start: '592', end: '592', limit: 100 });
  assert.equal(calls.length, 2);
  calls[0]!.resolve(response([envelope('old', '0')]));
  await oldRead;
  assert.equal(owner.getSnapshot().busy, true);
  assert.equal(owner.getSnapshot().data, null);
  calls[1]!.resolve(response([envelope('92', '0')]));
  await replacement;
  assert.equal(owner.getSnapshot().data!.rows[0]!.envelope.ingest_ordinal, '92');
  assert.equal(owner.getSnapshot().data!.rows[0]!.responseTruncated, false);
  assert.equal(owner.getSnapshot().busy, false);
});
