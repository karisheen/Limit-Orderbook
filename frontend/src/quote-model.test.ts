import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { DisplayBudget, Frame, Instrument, QuoteLane, QuoteMonitor, QuoteRow } from './api.ts';
import { compareDecimal, quoteAge, quoteAt, quoteConnected } from './quote-model.ts';

const instrument: Instrument = {
  instrument_id: 'kraken:spot-v2:spot:BTC/USD', venue: 'kraken', api_family: 'spot-v2', native_symbol: 'BTC/USD',
  base: { asset_id: 'BTC', ticker: 'BTC', native_token_id: null }, quote: { asset_id: 'USD', ticker: 'USD', native_token_id: null },
  settlement: null, market_type: 'spot', tick_size: '0.1', lot_size: '0.00000001', quantity_unit: 'base', status: 'active',
  data_access: 'public', execution_access: 'none', metadata_version: 'v1', metadata_status: 'verified',
};

function lane(age_ns = '0', values: Partial<QuoteLane> = {}): QuoteLane {
  return { channel: 'ticker', exchange_ns: null, received_wall_ns: '1700000000000000000', age_ns,
    bid: '9007199254740993.00000001', ask: '9007199254740993.00000003', bid_size: '0.00000000000000000001',
    ask_size: '100000000000000000000.0000', mid: '9007199254740993.00000002', spread: '0.00000002', ...values };
}

function row(overrides: Partial<QuoteRow> = {}): QuoteRow {
  return { instrument_id: instrument.instrument_id, metadata_version: instrument.metadata_version, state: 'current', reason: null,
    epoch: 7, touch: lane(), context: null, ...overrides };
}

function monitor(rows: QuoteRow[], stale_ns = '5000000000'): QuoteMonitor {
  return { rows, stale_ns, limit: 48, connections: 1, subscriptions: rows.length, attempts: 1, messages: 10, payload_bytes: 1000 };
}

function frame(budget: Partial<DisplayBudget> = {}): Frame {
  return { version: '1', type: 'frame', frame_id: '1', session_id: 'display', generation: '1', status: 'live',
    selection: { instrument_id: instrument.instrument_id, metadata_status: 'verified', metadata_version: 'v1' },
    source: { id: 'display', mode: 'live', label: 'Authored display', status: 'ready', synthetic: true, recording: false,
      duration_ns: null, streams: 1, reasons: [], display_only: true },
    book: null, analytics: null, replay: null, health: { ready: true, reasons: [] }, error: null,
    budget: { state: 'open', remaining_seconds: 100, connections: 1, subscriptions: 1, attempts: 1, http_requests: 0,
      payload_bytes: 1000, blocked: {}, ...budget },
    telemetry: { published_mono_ns: '0', queue_depth: 0, queue_highwater: 0, coalesced: 0, overflows: 0, ack_expired: 0,
      ingestion: [], observer_duration_ms: null, queue_wait_ms: null, publish_to_ack_upper_bound_ms: null, browser_receive_to_paint_ms: null } };
}

const context = (age_ns: string): QuoteLane => ({ channel: 'context', exchange_ns: null, received_wall_ns: '1700000000000000000', age_ns,
  mark: '60000.000000000000001', oracle: '60001.000000000000001', index: '59999.000000000000001',
  funding: '-0.000000000000001', open_interest: '9007199254740993.123456789',
  day_notional_volume: '9007199254740993.123456789000' });

test('quote residency preserves all native financial strings and does not mutate the frame', () => {
  const native = row({ touch: lane('100000001', { last: '9007199254740993.00000000' }), context: context('2') });
  const snapshot = monitor([native]);
  assert.equal(quoteAt(native, instrument, snapshot, true, 100, 100), native);
  const shown = quoteAt(native, instrument, snapshot, true, 100, 100.25)!;
  assert.deepEqual(shown.touch, { ...native.touch, age_ns: '100250001' });
  assert.deepEqual(shown.context, { ...native.context, age_ns: '250002' });
  assert.equal(shown.epoch, 7);
  assert.equal(native.touch!.age_ns, '100000001');
  assert.equal(native.context!.age_ns, '2');
});

test('TTL is inclusive and submillisecond residency is converted before integer quantization', () => {
  const native = row({ touch: lane('4999750000') });
  const snapshot = monitor([native]);
  assert.equal(quoteAt(native, instrument, snapshot, true, 10, 10.125)!.touch!.age_ns, '4999875000');
  const expired = quoteAt(native, instrument, snapshot, true, 10, 10.25)!;
  assert.equal(expired.touch, null);
  assert.equal(expired.state, 'stale');
  assert.equal(expired.reason, 'stale');
  const fine = row({ touch: lane('0') });
  assert.equal(quoteAt(fine, instrument, monitor([fine]), true, 0, 0.0000015)!.touch!.age_ns, '1');
});

test('native TTL and long hidden residency cannot flash retained prices on return', () => {
  for (const age of ['5000000000', '5000000001', '9007199254740993000000001']) {
    const native = row({ touch: lane(age), context: context(age) });
    const shown = quoteAt(native, instrument, monitor([native]), true, 1, 1)!;
    assert.equal(shown.touch, null);
    assert.equal(shown.context, null);
  }
  const native = row({ context: context('0') });
  const snapshot = monitor([native]);
  assert.ok(quoteAt(native, instrument, snapshot, true, 100, 101)!.touch);
  const resumed = quoteAt(native, instrument, snapshot, true, 100, 60_100)!;
  assert.equal(resumed.touch, null);
  assert.equal(resumed.context, null);
  assert.equal(resumed.state, 'stale');
});

test('missing receipt time withholds evidence and browser clock regression cannot reduce native age', () => {
  const native = row({ touch: lane('200'), context: context('300') });
  const snapshot = monitor([native]);
  const unknown = quoteAt(native, instrument, snapshot, true, null, 100)!;
  assert.equal(unknown.touch, null);
  assert.equal(unknown.context, null);
  assert.equal(unknown.state, 'unavailable');
  assert.equal(quoteAt(native, instrument, snapshot, true, 100, 99), native);
});

test('missing identity, metadata and epoch mismatches never reuse another observation', () => {
  const native = row();
  const snapshot = monitor([native]);
  assert.equal(quoteAt(undefined, instrument, snapshot, true, 0, 0), null);
  assert.equal(quoteAt(native, { ...instrument, instrument_id: 'kraken:spot-v2:spot:ETH/USD' }, snapshot, true, 0, 0), null);
  assert.equal(quoteAt(native, { ...instrument, metadata_version: 'v2' }, snapshot, true, 0, 0), null);
  assert.equal(quoteAt(native, instrument, monitor([]), true, 0, 0), null);
  assert.equal(quoteAt(native, instrument, monitor([row({ metadata_version: 'v2' })]), true, 0, 0), null);
  assert.equal(quoteAt(native, instrument, monitor([row({ epoch: 8, state: 'waiting', touch: null })]), true, 0, 0), null);
  const fresh = row({ touch: lane('1', { mid: '60000.000' }) });
  assert.equal(quoteAt(native, instrument, monitor([fresh]), true, 0, 0)!.touch!.mid, '60000.000');
});

test('closed or absent budgets, disconnection and per-venue blocks withhold both lanes', () => {
  const native = row({ context: context('0') });
  const snapshot = monitor([native]);
  const absent = frame();
  delete absent.budget;
  const offline = frame();
  offline.source = { ...offline.source, mode: 'demo' };
  const cases: Array<[Frame | null, boolean]> = [[null, true], [absent, true], [offline, true], [frame(), false],
    [frame({ remaining_seconds: 0 }), true], [frame({ remaining_seconds: -1 }), true],
    [frame({ state: 'expired' }), true], [frame({ state: 'exhausted' }), true], [frame({ state: 'closed' }), true],
    [frame({ blocked: { kraken: 'policy' } }), true], [frame({ blocked: { kraken: '' } }), true]];
  for (const [current, connected] of cases) {
    const permitted = quoteConnected(current, instrument, connected);
    assert.equal(permitted, false);
    const shown = quoteAt(native, instrument, snapshot, permitted, 0, 0)!;
    assert.equal(shown.touch, null);
    assert.equal(shown.context, null);
    assert.equal(shown.state, 'unavailable');
  }
  assert.equal(quoteConnected(frame(), instrument, true), true);
  assert.equal(quoteConnected(frame({ blocked: { coinbase: 'policy' } }), instrument, true), true);
});

test('native blocked, unavailable and recovering states retain their reason without reviving values', () => {
  for (const state of ['blocked', 'unavailable', 'recovering', 'connecting'] as const) {
    const native = row({ state, reason: 'native_reason', context: context('0') });
    for (const connected of [true, false]) {
      const shown = quoteAt(native, instrument, monitor([native]), connected, 0, 0)!;
      assert.equal(shown.state, state);
      assert.equal(shown.reason, 'native_reason');
      assert.equal(shown.touch, null);
      assert.equal(shown.context, null);
    }
  }
});

test('touch and derivative context expire independently and never substitute for each other', () => {
  const touchOlder = row({ touch: lane('4999750000'), context: context('100') });
  const shown = quoteAt(touchOlder, instrument, monitor([touchOlder]), true, 0, 0.25)!;
  assert.equal(shown.touch, null);
  assert.equal(shown.state, 'stale');
  assert.deepEqual(shown.context, { ...touchOlder.context, age_ns: '250100' });
  assert.equal(shown.context!.day_notional_volume, '9007199254740993.123456789000');
  const contextOlder = row({ touch: lane('100'), context: context('4999750000') });
  const reversed = quoteAt(contextOlder, instrument, monitor([contextOlder]), true, 0, 0.25)!;
  assert.equal(reversed.touch!.age_ns, '250100');
  assert.equal(reversed.state, 'current');
  assert.equal(reversed.context, null);
  for (const state of ['waiting', 'stale'] as const) {
    const contextOnly = row({ state, reason: state === 'stale' ? 'stale' : null, touch: null, context: context('100') });
    const independent = quoteAt(contextOnly, instrument, monitor([contextOnly]), true, 0, 1)!;
    assert.equal(independent.touch, null);
    assert.equal(independent.state, state);
    assert.equal(independent.context!.mark, contextOnly.context!.mark);
    assert.equal(independent.context!.oracle, contextOnly.context!.oracle);
    assert.equal(independent.context!.index, contextOnly.context!.index);
    assert.equal(independent.context!.funding, contextOnly.context!.funding);
    assert.equal(independent.context!.open_interest, contextOnly.context!.open_interest);
    assert.equal(independent.context!.day_notional_volume, contextOnly.context!.day_notional_volume);
    assert.equal(independent.context!.age_ns, '1000100');
  }
  const empty = row({ state: 'waiting', touch: null });
  assert.equal(quoteAt(empty, instrument, monitor([empty]), true, 0, 100), empty);
  const bbo = row({ touch: lane('0', { channel: 'bbo' }) });
  assert.equal(quoteAt(bbo, instrument, monitor([bbo]), true, 0, 0)!.touch!.last, undefined);
});

test('a fresh touch cannot revive expired context or carry fields across a partial context update', () => {
  const older = row({ touch: lane('4000000000'), context: context('4999000000') });
  const partial: QuoteLane = { channel: 'context', exchange_ns: null,
    received_wall_ns: '1700000000001000000', age_ns: '200',
    mark: '60002.000000000000001', day_notional_volume: '0.000000000000000000' };
  const latest = row({ touch: lane('0'), context: partial });
  const shown = quoteAt(older, instrument, monitor([latest]), true, 0, 1)!;
  assert.deepEqual(shown.context, { ...partial, age_ns: '1000200' });
  for (const field of ['oracle', 'index', 'funding', 'open_interest'] as const) {
    assert.equal(shown.context![field], undefined);
  }
  assert.equal(shown.context!.day_notional_volume, '0.000000000000000000');

  const expired = row({ touch: lane('0'), context: context('5000000000') });
  const currentTouch = quoteAt(expired, instrument, monitor([expired]), true, 0, 0)!;
  assert.equal(currentTouch.state, 'current');
  assert.equal(currentTouch.touch, expired.touch);
  assert.equal(currentTouch.context, null);

  const missingVolume = { ...partial };
  delete missingVolume.day_notional_volume;
  const replacement = row({ context: missingVolume });
  assert.equal(quoteAt(latest, instrument, monitor([replacement]), true, 0, 0)!.context!.day_notional_volume, undefined);
  const missingContext = row({ touch: lane('0'), context: null });
  assert.equal(quoteAt(latest, instrument, monitor([missingContext]), true, 0, 0)!.context, null);
});

test('fixed decimal ordering is exact for large integers, tiny fractions, signs and signed zero', () => {
  const cases: Array<[string, string, number]> = [
    ['9007199254740993.00000001', '9007199254740993.00000002', -1],
    ['9007199254740993', '9007199254740992', 1],
    ['100000000000000000000000000000', '99999999999999999999999999999.999', 1],
    ['0.00000000000000000000000000001', '0.00000000000000000000000000002', -1],
    ['-9007199254740993.00000002', '-9007199254740993.00000001', -1],
    ['-10', '-2', -1], ['-0.00000000000000001', '0', -1], ['1', '-1', 1],
    ['-0', '+0.00000', 0], ['-000.000', '0', 0], ['00012.3400', '+12.34', 0], ['12.', '12.000', 0],
    ['0.1', '0.10', 0], ['0.10001', '0.1', 1],
    [`0.${'0'.repeat(4096)}1`, '0', 1],
  ];
  for (const [a, b, expected] of cases) {
    assert.equal(compareDecimal(a, b), expected, `${a} vs ${b}`);
    assert.equal(compareDecimal(b, a), expected === 0 ? 0 : -expected, `${b} vs ${a}`);
  }
});

test('quote age labels use native nanoseconds without unsafe numeric conversion', () => {
  assert.equal(quoteAge(null), '—');
  for (const [ns, label] of [['0', '0 ms'], ['1', '<1 ms'], ['999999', '<1 ms'], ['1000000', '1 ms'],
    ['999999999', '999 ms'], ['1000000000', '1.0 s'], ['1250000000', '1.2 s'],
    ['9007199254740993123456789', '9007199254740993.1 s']]) {
    assert.equal(quoteAge(lane(ns)), label);
  }
});
