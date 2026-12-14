import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Frame, GroupedLadder, GroupedLevel, Reference } from './api';
import { compareDepth, decimalPadding, depthChanges, depthFraction, depthMaximum, liveDepthStatus } from './depth-ladder-model.ts';

const row = (side: 'bid' | 'ask', price: string, quantity: string, quote = quantity): GroupedLevel => ({ side, price, base_quantity: quantity, cumulative_base: quantity, quote_notional: quote, cumulative_quote: quote });

test('depth coordinates retain exact tiny decimals and large integer distinctions', () => {
  assert.equal(compareDepth('9007199254740993.00000002', '9007199254740993.00000001'), 1);
  assert.equal(compareDepth('1E-30', '0.000000000000000000000000000001'), 0);
  assert.equal(depthMaximum(['9007199254740993.00000001', '9007199254740993.00000002']), '9007199254740993.00000002');
  assert.equal(depthFraction('1E-300', '4E-300'), 0.25);
  assert.equal(depthFraction('900719925474099300000000000', '1801439850948198600000000000'), 0.5);
  assert.equal(depthFraction('1E999', '1E-999'), 1);
  assert.equal(depthFraction('0', '4'), 0);
  assert.equal(depthFraction('4', '0'), null);
  assert.equal(depthFraction('1E1001', '4'), null);
});

test('shared cap uses both sides without changing or rounding the native denominator', () => {
  const cap = depthMaximum(['1.00000000000000000001', '4.00000000000000000002']);
  assert.equal(cap, '4.00000000000000000002');
  assert.equal(depthFraction('8', cap!), 1);
  assert.equal(cap, '4.00000000000000000002');
  assert.equal(depthMaximum([]), null);
});

test('size changes compare only the same side and exact price, never scope entry or exit', () => {
  const previous = [row('bid', '100', '9007199254740993.00000001'), row('bid', '99', '8'), row('ask', '101', '6')];
  const next = [row('bid', '100', '9007199254740993.00000002'), row('ask', '101', '5'), row('ask', '99', '9'), row('bid', '98', '20')];
  assert.deepEqual([...depthChanges(previous, next, 'base')], [['bid:100', 'addition'], ['ask:101', 'removal']]);
  assert.equal(depthChanges([], next, 'base').size, 0);
  assert.equal(depthChanges(previous, [], 'base').size, 0);
  assert.equal(depthChanges([row('bid', '100', '1.0')], [row('bid', '100', '1.00')], 'base').size, 0);
});

test('quote comparison uses native notional rather than browser price multiplication', () => {
  assert.deepEqual([...depthChanges([row('bid', '100', '2', '201')], [row('bid', '100', '2', '202')], 'quote')], [['bid:100', 'addition']]);
  assert.equal(depthChanges([row('bid', '100', '2', '201')], [row('bid', '100', '2', '202')], 'base').size, 0);
});

test('decimal alignment pads glyphs without changing or rounding native text', () => {
  assert.equal(decimalPadding('9007199254740993.01', 4), '00');
  assert.equal(decimalPadding('12', 3), '.000');
  assert.equal(decimalPadding('12.123', 3), '');
  assert.equal(decimalPadding('1E-30', 3), '');
});

function liveDepthFixture() {
  const asof: Reference = {
    session_id: 'native-common-source', ingest_ordinal: '1', event_index: '0', clock_id: 'native',
    receive_wall_ns: '1700000000000000000', receive_mono_ns: '9007199254740993000', exchange_event_wall_ns: null,
  };
  const channel = { state: 'current' as const, eligible: true, age_ns: '100000000', last_observed_mono_ns: asof.receive_mono_ns, clock_id: asof.clock_id, reasons: [] };
  const frame: Parameters<typeof liveDepthStatus>[1] = {
    session_id: 'document-owner', generation: '1', selection: { instrument_id: 'market', metadata_status: 'verified', metadata_version: 'v1' },
    status: 'live', health: { ready: true, reasons: [] },
    market_readiness: [{ instrument_id: 'market', role: 'primary', book: { ...channel }, trades: { ...channel } }],
    book: {
      instrument_id: 'market', asof, revision: '1', bids: [], asks: [], presentation: { depth_limit: 10, bids_omitted: 0, asks_omitted: 0 },
      quality: { lifecycle: 'live', integrity: 'valid', source_mode: 'websocket', recorded_source_mode: null, reason_codes: [], capture_complete: true,
        coverage: { full_depth: true, subscribed_depth: null, retained_bid_levels: '1', retained_ask_levels: '1' } },
    },
  };
  const ladder: GroupedLadder = {
    version: '1', generation: '1', instrument_id: 'market', asof, step: '1', unit: 'BTC', quote_unit: 'USD',
    eligible: true, reasons: [], rows: [row('bid', '100', '2'), row('ask', '101', '3')],
    tick_size: '1', step_options: ['1'], coverage: frame.book!.quality.coverage, source_mode: 'websocket',
    summary: { best_bid: '100', best_ask: '101', midpoint: '100.5', spread: '1', spread_ticks: '1', spread_bps: '99.5' },
  };
  return { frame, ladder, channel: frame.market_readiness![0]!.book };
}

test('live ladder qualifies a matching native source across distinct document owners', () => {
  const { frame, ladder } = liveDepthFixture();
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), null);
  assert.equal(liveDepthStatus(ladder, { ...frame, session_id: 'another-document-owner' }, true, 1000, 1000), null);
  assert.equal(liveDepthStatus(ladder, { ...frame, generation: '2' }, true, 1000, 1000), 'Different selection');
});

test('live ladder rejects wrong or missing native identity even when the document owner matches', () => {
  const { frame, ladder } = liveDepthFixture();
  for (const session_id of ['different-native-source', frame.session_id, '']) {
    assert.equal(liveDepthStatus({ ...ladder, asof: { ...ladder.asof!, session_id } }, frame, true, 1000, 1000), 'Different selection');
  }
  frame.book = { ...frame.book!, asof: { ...frame.book!.asof, session_id: '' } };
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), 'Book unqualified');
  assert.equal(liveDepthStatus({ ...ladder, asof: { ...ladder.asof!, session_id: '' } }, frame, true, 1000, 1000), 'Book unqualified');
});

test('live ladder rejects unavailable or negative native cut timestamps', () => {
  const { frame, ladder } = liveDepthFixture();
  for (const receive_mono_ns of ['', '-1']) {
    assert.equal(liveDepthStatus({ ...ladder, asof: { ...ladder.asof!, receive_mono_ns } }, frame, true, 1000, 1000), 'Ladder time unavailable');
  }
});

test('live ladder ages native book evidence by browser residence at the five-second edge', () => {
  const { frame, ladder, channel } = liveDepthFixture();
  channel.age_ns = '4900000000';
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1099), null);
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1100), 'Book stale');
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 61_000), 'Book stale');
  assert.equal(channel.age_ns, '4900000000');
  assert.equal(ladder.eligible, true);
  assert.equal(ladder.summary?.best_bid, '100');
});

test('live ladder adds same-clock cut lag without rounding native nanoseconds or borrowing a newer cut', () => {
  const { frame, ladder, channel } = liveDepthFixture();
  ladder.asof = { ...ladder.asof!, receive_mono_ns: (BigInt(channel.last_observed_mono_ns!) - 4_800_000_000n).toString() };
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1099), null);
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1100), 'Ladder stale');
  ladder.asof = { ...ladder.asof, receive_mono_ns: (BigInt(channel.last_observed_mono_ns!) + 10_000_000_000n).toString() };
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 5900), 'Book stale');
});

test('different receive clocks cannot qualify retained ladder prices', () => {
  const { frame, ladder } = liveDepthFixture();
  ladder.asof = { ...ladder.asof!, clock_id: 'previous-clock' };
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), 'Different clock');
  ladder.asof = frame.book!.asof;
  frame.book = { ...frame.book!, asof: { ...frame.book!.asof, clock_id: 'another-clock' } };
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), 'Different clock');
});

test('quiet trades neither disqualify a fresh native book nor qualify an unqualified one', () => {
  const { frame, ladder, channel } = liveDepthFixture();
  frame.market_readiness![0]!.trades = { state: 'stale', eligible: false, age_ns: '60000000000', last_observed_mono_ns: '1', clock_id: 'native', reasons: [] };
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), null);
  frame.market_readiness![0]!.trades = { ...channel };
  channel.eligible = false;
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), 'Book unqualified');
  channel.eligible = true;
  channel.reasons = ['rest_snapshot_fallback'];
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), 'Book unqualified');
});

test('busy and disconnected presentations retain diagnostics until fresh native evidence recovers', () => {
  const { frame, ladder } = liveDepthFixture();
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000, true), 'Presentation busy');
  for (const reasons of [['owner_busy'], ['last_completed_presentation'], ['owner_busy', 'last_completed_presentation']]) {
    frame.health = { ready: false, reasons };
    assert.equal(liveDepthStatus(ladder, frame, true, 1000, 3200), 'Presentation busy');
  }
  assert.equal(liveDepthStatus(ladder, frame, false, 1000, 3200), 'Disconnected');
  frame.health = { ready: true, reasons: [] };
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 6000), 'Book stale');
  assert.equal(liveDepthStatus(ladder, frame, true, 6000, 6000), null);
  assert.deepEqual(ladder.rows, [row('bid', '100', '2'), row('ask', '101', '3')]);
});

test('first live frame and missing book evidence cannot promote a previously eligible query', () => {
  const { frame, ladder, channel } = liveDepthFixture();
  assert.equal(liveDepthStatus(ladder, null, true, null, 1000), 'Waiting for live frame');
  assert.equal(liveDepthStatus(ladder, frame, true, null, 1000), 'Waiting for live frame');
  assert.equal(liveDepthStatus(null, frame, true, 1000, 1000), 'Waiting for grouped depth');
  frame.book = null;
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), 'Book unqualified');
  channel.last_observed_mono_ns = null;
  assert.equal(liveDepthStatus(ladder, frame, true, 1000, 1000), 'Waiting for book');
});

test('independent ticker context never supplies missing native book readiness', () => {
  const { frame, ladder } = liveDepthFixture();
  const tickerOnly: typeof frame & Pick<Frame, 'monitor'> = {
    ...frame, market_readiness: [],
    monitor: { rows: [{ instrument_id: 'market', metadata_version: 'v1', state: 'current', reason: null, epoch: 1,
      touch: { channel: 'ticker', exchange_ns: null, received_wall_ns: '1700000000000000000', age_ns: '0', bid: '100', ask: '101' }, context: null }],
      limit: 1, stale_ns: '5000000000', connections: 1, subscriptions: 1, attempts: 1, messages: 1, payload_bytes: 1 },
  };
  assert.equal(liveDepthStatus(ladder, tickerOnly, true, 1000, 1000), 'Waiting for book');
});
