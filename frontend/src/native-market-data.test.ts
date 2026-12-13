import assert from 'node:assert/strict';
import test from 'node:test';
import type { Instrument, NativeMarketBook, NativeMarketBoundary, NativeMarketData, NativeMarketTrade } from './api';
import { createTerminalStore } from './orderflow/lib/store/terminalStore';
import { compareCursor, drainNativeMarketData, NativeMarketBridge } from './orderflow/lib/session/NativeMarketBridge';
import { displayCohort, displayQuoteEligible } from './orderflow/lib/config/instruments';
import { createEmptyCandle, getCandleOpenTime } from './orderflow/lib/engine/orderFlowEngine';
import type { Timeframe } from './orderflow/lib/types/market';
import { resampleBars, rollingRealizedVolatility, rollingVolumeZScores, secondsPerYear } from './orderflow/lib/engine/analytics';

const primary: Instrument = {
  instrument_id: 'native:one:BTC-USD', venue: 'one', api_family: 'spot', native_symbol: 'BTC-USD',
  base: { asset_id: 'btc', ticker: 'BTC', native_token_id: null },
  quote: { asset_id: 'USD', ticker: 'USD', native_token_id: null }, settlement: null,
  market_type: 'spot', tick_size: '0.01', lot_size: '0.001', quantity_unit: 'base',
  status: 'active', data_access: 'public', execution_access: 'none', metadata_version: '1', metadata_status: 'verified',
};
function trade(event: number, patch: Partial<NativeMarketTrade> = {}): NativeMarketTrade {
  return {
    instrument_id: primary.instrument_id, cursor: { delivery: '9007199254740993', event },
    display_time_ns: String(1_700_000_000_000_000_000n + BigInt(event) * 1000n),
    source_identity: { session_id: 'capture', segment_id: 'segment', clock_id: 'clock', connection_epoch: '1' },
    trade: { trade_id: String(event), dedup_key: String(event), price: '100.00000000000000000001', quantity: '1',
      quantity_unit: 'base', taker_side: 'buy', side_provenance: 'venue', is_subscription_history: false },
    asof: { session_id: 's', ingest_ordinal: '1', event_index: String(event), clock_id: 'clock',
      receive_wall_ns: '1700000000000000000', receive_mono_ns: String(1_000_000 + event * 1000), exchange_event_wall_ns: null },
    stream_id: 'stream', base_quantity: '1', quote_notional: '100.00000000000000000001', ...patch,
  };
}
function page(trades: NativeMarketTrade[], patch: Partial<NativeMarketData> = {}): NativeMarketData {
  return { version: '1', session_id: 's', generation: '1', cursor: trades.at(-1)?.cursor ?? { delivery: '0', event: -1 },
    source_identity: 'recording:capture:manifest-hash',
    highwater: '9007199254740993', gap: false, has_more: false, books: [], instruments: [primary], trades, boundaries: [],
    display_frontier_ns: trades.at(-1)?.display_time_ns ?? null,
    retention: { floor: { delivery: '0', event: -1 }, stream_floors: {} },
    now: { clock_id: 'clock', mono_ns: '1000000', wall_ns: '1700000000000000000' }, ...patch };
}
function book(instrument: Instrument, base = '2'): NativeMarketBook {
  return { instrument_id: instrument.instrument_id, bids: [{ price: '99', quantity: '2000', base_quantity: base, quote_notional: '198' }],
    asks: [{ price: '101', quantity: '3000', base_quantity: '3', quote_notional: '303' }],
    quality: { lifecycle: 'live', integrity: 'valid', source_mode: 'replay', recorded_source_mode: 'live', reason_codes: [],
      capture_complete: true, coverage: { subscribed_depth: '10', retained_bid_levels: '1', retained_ask_levels: '1', full_depth: false } },
    asof: trade(0).asof, revision: '1', presentation: { depth_limit: 100, bids_omitted: 0, asks_omitted: 0 },
    eligibility: { eligible: true, reasons: [] } };
}
function setup(selected: Instrument = primary) {
  const store = createTerminalStore();
  const bridge = new NativeMarketBridge(store);
  bridge.reset({ sessionId: 's', generation: '1', sourceId: 'replay', sourceMode: 'replay', primary: selected });
  bridge.configure();
  return { store, bridge };
}

test('cursor drain preserves burst trades across partial delivery pages and deduplicates retries', async () => {
  const { store, bridge } = setup();
  const burst = Array.from({ length: 6001 }, (_, index) => trade(index));
  const pages = [page([], { cursor: { delivery: '9007199254740992', event: 8 }, has_more: true }),
    page(burst.slice(0, 2000), { has_more: true }), page(burst.slice(2000, 4000), { has_more: true }), page(burst.slice(4000))];
  const requested: string[] = [];
  const highwater = await drainNativeMarketData(bridge, async cursor => {
    requested.push(`${cursor.delivery}:${cursor.event}`);
    return pages.shift()!;
  }, new AbortController().signal);
  assert.equal(highwater, '9007199254740993');
  assert.deepEqual(requested, ['0:-1', '9007199254740992:8', '9007199254740993:1999', '9007199254740993:3999']);
  assert.equal(store.getState().session?.trades, 6001);
  assert.equal(store.getState().currentCandle?.volume, 6001);
  assert.equal(store.getState().recentTrades.length, 500);
  bridge.accept(page(burst.slice(4000)));
  assert.equal(store.getState().session?.trades, 6001);
  assert.equal(store.getState().recentTrades[0]?.native?.trade.price, '100.00000000000000000001');
  assert.ok(compareCursor({ delivery: '9007199254740993', event: 0 }, { delivery: '9007199254740992', event: 999 }) > 0);
});

test('unknown side is volume without sell delta; history retains native provenance only on tape', () => {
  const { store, bridge } = setup();
  const buy = trade(0, { base_quantity: '2' }); buy.trade = { ...buy.trade, quantity: '2' };
  const sell = trade(1, { base_quantity: '3' }); sell.trade = { ...sell.trade, quantity: '3', taker_side: 'sell' };
  const unknown = trade(2, { base_quantity: '5' });
  unknown.trade = { ...unknown.trade, quantity: '5', taker_side: 'unknown', side_provenance: 'unavailable' };
  const history = trade(3, { base_quantity: '13' });
  history.trade = { ...history.trade, quantity: '13', taker_side: 'sell', is_subscription_history: true };
  bridge.accept(page([buy, sell, unknown, history]));
  const state = store.getState();
  const candle = state.currentCandle!;
  const level = [...candle.levels.values()][0]!;
  assert.equal(candle.volume, 10);
  assert.equal(candle.unknownVolume, 5);
  assert.equal(candle.delta, -1);
  assert.equal(candle.cumulativeDelta, -1);
  assert.equal(candle.tradeCount, 3);
  assert.deepEqual([level.askVolume, level.bidVolume, level.unknownVolume, level.totalVolume], [2, 3, 5, 10]);
  assert.equal(level.delta, -1);
  assert.equal(level.imbalance, 'neutral');
  assert.equal(level.tradeCount - level.buyTrades - level.sellTrades, 1);
  assert.equal(state.liveBar?.cvd, -1);
  assert.deepEqual([state.liveBar?.buyVolume, state.liveBar?.sellVolume, state.liveBar?.unknownVolume,
    state.liveBar?.volume, state.liveBar?.trades], [2, 3, 5, 10, 3]);
  assert.deepEqual([state.session?.buyVolume, state.session?.sellVolume, state.session?.volume,
    state.session?.trades], [2, 3, 10, 3]);
  const profile = state.volumeProfile!;
  assert.deepEqual([profile.buyVolume, profile.sellVolume, profile.unknownVolume, profile.totalVolume], [2, 3, 5, 10]);
  assert.equal(profile.delta, -1);
  assert.deepEqual([profile.poc, profile.vah, profile.val], [level.price, level.price, level.price]);
  assert.deepEqual(profile.levels.map(row => [row.askVolume, row.bidVolume, row.unknownVolume,
    row.totalVolume, row.delta, row.tradeCount]), [[2, 3, 5, 10, -1, 3]]);
  assert.equal(state.recentTrades.length, 4);
  assert.equal(state.recentTrades[0]?.native, history);
  assert.equal(state.recentTrades[1]?.side, 'unknown');
  assert.equal(state.displayStatus.unknownSideTrades, 1);
  assert.equal(state.displayStatus.historyTrades, 1);
  assert.ok(state.displayStatus.reasons.some(reason => reason.includes('tape-only')));

  const later = trade(4, { base_quantity: '7', display_time_ns: '1700000001000000000',
    trade: { ...unknown.trade, trade_id: '4', dedup_key: '4', quantity: '7' } });
  bridge.accept(page([later]));
  const bars = [...store.getState().flowBars, store.getState().liveBar!];
  assert.deepEqual(bars.map(bar => [bar.volume, bar.unknownVolume, bar.cvd]), [[10, 5, -1], [7, 7, -1]]);
  const resampled = resampleBars(bars, 5);
  assert.equal(resampled.length, 1);
  assert.deepEqual(resampled.map(bar => [bar.buyVolume, bar.sellVolume, bar.unknownVolume, bar.volume,
    bar.trades, bar.cvd]), [[2, 3, 12, 17, 4, -1]]);
  assert.deepEqual(rollingVolumeZScores(resampled, 5).map(point =>
    [point.buyVolume, point.sellVolume, point.unknownVolume, point.volume]), [[2, 3, 12, 17]]);

  const late = trade(5, { base_quantity: '11', display_time_ns: '1700000000500000000',
    trade: { ...unknown.trade, trade_id: '5', dedup_key: '5', quantity: '11' } });
  bridge.accept(page([late], { display_frontier_ns: later.display_time_ns }));
  const amended = store.getState();
  assert.deepEqual([amended.currentCandle?.volume, amended.currentCandle?.unknownVolume,
    amended.currentCandle?.delta, amended.currentCandle?.cumulativeDelta], [28, 23, -1, -1]);
  assert.deepEqual([amended.volumeProfile?.totalVolume, amended.volumeProfile?.unknownVolume,
    amended.volumeProfile?.delta], [28, 23, -1]);
  assert.deepEqual(amended.flowBars.map(bar => [bar.volume, bar.unknownVolume, bar.cvd]), [[21, 16, -1]]);
  assert.equal(amended.liveBar?.cvd, -1);
});

test('display controls recompute retained inputs and selection fences clear every old cache', () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0), trade(1)], { books: [book(primary)] }));
  store.getState().setTimeframe('1m'); store.getState().setTickSize(1); bridge.configure();
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().recentTrades.length, 2);
  assert.equal(store.getState().volumeProfile?.totalVolume, 2);
  const next = { ...primary, instrument_id: 'native:one:ETH-USD', base: { ...primary.base, asset_id: 'eth', ticker: 'ETH' } };
  bridge.reset({ sessionId: 's', generation: '2', sourceId: 'replay', primary: next });
  assert.equal(store.getState().session, null);
  assert.equal(store.getState().recentTrades.length, 0);
  assert.equal(store.getState().orderBook, null);
  assert.equal(store.getState().flowBars.length, 0);
  assert.equal(store.getState().obiHistory.length, 0);
  assert.equal(bridge.accept(page([trade(2)])), false);
  bridge.accept(page([trade(3)], { generation: '2', instruments: [primary, next] }));
  assert.equal(store.getState().recentTrades.length, 0);
  assert.equal(store.getState().displayStatus.primaryInstrumentId, next.instrument_id);
  bridge.accept(page([trade(4, { instrument_id: next.instrument_id })], { generation: '2', instruments: [next] }));
  assert.equal(store.getState().session?.trades, 1);
  assert.equal(store.getState().recentTrades[0]?.native?.instrument_id, next.instrument_id);
});

test('native cohort aggregates base projections, not contract counts, and never changes primary', () => {
  const { store, bridge } = setup();
  const alternate: Instrument = { ...primary, instrument_id: 'native:two:BTC-USDT', venue: 'two',
    quote: { asset_id: 'USDT', ticker: 'USDT', native_token_id: null } };
  const otherMarket = { ...primary, instrument_id: 'native:one:BTC-PERP', market_type: 'perpetual' };
  const otherBase = { ...primary, instrument_id: 'native:one:ETH-USD', base: { ...primary.base, asset_id: 'eth' } };
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  bridge.accept(page([trade(0), trade(1, { instrument_id: alternate.instrument_id }), trade(2, { instrument_id: otherMarket.instrument_id }),
    trade(3, { instrument_id: otherBase.instrument_id })], {
    instruments: [primary, alternate, otherMarket, otherBase], books: [book(primary), book(alternate, '4'), book(otherMarket), book(otherBase)],
  }));
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 6);
  assert.equal(store.getState().orderBook?.bids[0]?.size, 2);
  assert.deepEqual(store.getState().aggregatedBook?.venues, ['one', 'two']);
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().displayStatus.primaryInstrumentId, primary.instrument_id);
  assert.ok(store.getState().displayStatus.reasons.some(reason => reason.includes('cross-quote')));
  assert.ok(store.getState().displayStatus.reasons.some(reason => reason.includes('Partial native depth')));
  store.getState().setSelectedVenues(['two']); bridge.configure();
  assert.equal(store.getState().session?.trades, 1);
  assert.equal(store.getState().orderBook, null);
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 4);
  assert.equal(store.getState().displayStatus.primaryInstrumentId, primary.instrument_id);
});

test('ineligible and unvalued books are unavailable and disappeared cohort books are removed', () => {
  const { store, bridge } = setup();
  const initial = page([], { books: [book(primary)] });
  bridge.accept(initial);
  assert.equal(store.getState().orderBook?.bids[0]?.size, 2);
  const unavailable = book(primary); unavailable.bids[0]!.base_quantity = null;
  bridge.accept(page([], { books: [unavailable] }));
  assert.equal(store.getState().orderBook, null);
  assert.ok(store.getState().displayStatus.reasons.some(reason => reason.includes('quantity unavailable')));
  const stale = book(primary); stale.eligibility = { eligible: false, reasons: ['stale'] };
  bridge.accept(page([], { books: [stale] }));
  assert.equal(store.getState().aggregatedBook, null);
  assert.ok(store.getState().displayStatus.reasons.includes('stale'));
  bridge.accept(initial);
  bridge.accept(page([]));
  assert.equal(store.getState().orderBook, null);
  assert.equal(store.getState().aggregatedBook, null);
});

test('cursor gaps reset study continuity, surface loss, and do not duplicate a retried gap page', () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0)], { books: [book(primary, '2')] }));
  bridge.accept(page([trade(1)], { books: [book(primary, '4')] }));
  const depth = store.getState().obiHistory;
  const gap = page([trade(10), trade(11)], { gap: true, books: [book(primary, '4')],
    retention: { floor: trade(9).cursor, stream_floors: {} } });
  bridge.accept(gap);
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().displayStatus.gap, true);
  assert.deepEqual(store.getState().obiHistory, depth);
  bridge.accept(gap);
  assert.equal(store.getState().session?.trades, 2);
  bridge.accept(page([trade(20)], { gap: true, retention: { floor: trade(19).cursor, stream_floors: {} } }));
  assert.equal(store.getState().session?.trades, 1);
  assert.ok(store.getState().displayStatus.reasons.some(reason => reason.includes('cursor gap')));
});

test('aborted page drains cannot repopulate reset stores; stalled pages fail visibly', async () => {
  const { store, bridge } = setup();
  const controller = new AbortController();
  const cancelled = await drainNativeMarketData(bridge, async () => {
    controller.abort(); bridge.reset(null); return page([trade(0)]);
  }, controller.signal);
  assert.equal(cancelled, null);
  assert.equal(store.getState().recentTrades.length, 0);
  assert.equal(store.getState().nativeAdmission, null);
  bridge.reset({ sessionId: 's', generation: '1', sourceId: 'replay', primary });
  await assert.rejects(drainNativeMarketData(bridge, async () => page([], { has_more: true }), new AbortController().signal), /did not advance/);
  const signal = new AbortController().signal;
  assert.equal(await drainNativeMarketData(bridge, async () => page([], { highwater: '1' }), signal), null);
  assert.equal(await drainNativeMarketData(bridge, async () => page([trade(1)], { generation: '2' }), signal), null);
  assert.equal(await drainNativeMarketData(bridge, async () => page([], { highwater: '0' }), signal), '0');
});

function boundary(event: number, patch: Partial<NativeMarketBoundary> = {}): NativeMarketBoundary {
  return { instrument_id: primary.instrument_id, stream_id: 'stream', cursor: trade(event).cursor,
    asof: trade(event).asof, display_time_ns: trade(event).display_time_ns,
    kind: 'gap', reason: 'missing trade sequence', ...patch };
}

test('timeframe, tick and indicator rebuilds retain independent depth history', () => {
  const { store, bridge } = setup();
  for (let event = 0; event < 3; event++) {
    bridge.accept(page([trade(event)], { books: [book(primary, String(event + 2))] }));
  }
  const depth = store.getState().obiHistory;
  assert.equal(depth.length, 3);
  for (const change of [
    () => store.getState().setTimeframe('1m'),
    () => store.getState().setTickSize(2),
    () => store.getState().setImbalanceThreshold(4),
    () => store.getState().setValueAreaPct(0.8),
  ]) {
    change(); bridge.configure();
    assert.deepEqual(store.getState().obiHistory, depth);
    assert.equal(store.getState().session?.trades, 3);
    assert.equal(store.getState().currentCandle?.delta, 3);
  }
});

test('retained trade window rebuilds never collapse OBI history', () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0)], { books: [book(primary, '2')] }));
  bridge.accept(page([trade(1)], { books: [book(primary, '4')] }));
  const depth = store.getState().obiHistory;
  bridge.accept(page(Array.from({ length: 100_000 }, (_, index) => trade(index + 2)), { books: [book(primary, '4')] }));
  assert.equal(store.getState().session?.trades, 100_000);
  assert.deepEqual(store.getState().obiHistory, depth);
  bridge.accept(page([trade(100_002)], { books: [book(primary, '4')] }));
  assert.equal(store.getState().session?.trades, 100_000);
  assert.deepEqual(store.getState().obiHistory, depth);
});

test('ordered trade boundaries restart footprints and CVD within a page without resetting books', () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0)], { books: [book(primary, '2')] }));
  bridge.accept(page([trade(1)], { books: [book(primary, '4')] }));
  const depth = store.getState().obiHistory;
  const interrupted = page([trade(2), trade(4)], {
    boundaries: [boundary(3)], books: [book(primary, '4')],
  });
  bridge.accept(interrupted);
  assert.equal(store.getState().session?.trades, 1);
  assert.equal(store.getState().currentCandle?.volume, 1);
  assert.equal(store.getState().currentCandle?.cumulativeDelta, 1);
  assert.equal(store.getState().liveBar?.cvd, 1);
  assert.equal(store.getState().displayStatus.gap, true);
  assert.deepEqual(store.getState().obiHistory, depth);
  bridge.accept(interrupted);
  store.getState().setTimeframe('1m'); bridge.configure();
  assert.equal(store.getState().session?.trades, 1);
  assert.deepEqual(store.getState().obiHistory, depth);
});

test('boundary-only pages clear affected studies, never unrelated cohort streams', () => {
  const { store, bridge } = setup();
  const alternate = { ...primary, instrument_id: 'native:two:BTC-USD', venue: 'two' };
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  const books = [book(primary), book(alternate)];
  const instruments = [primary, alternate];
  bridge.accept(page([trade(0), trade(1, { instrument_id: alternate.instrument_id, stream_id: 'other' })], { books, instruments }));
  const depth = store.getState().obiHistory;
  bridge.accept(page([], { books, instruments, boundaries: [boundary(2)], cursor: trade(2).cursor }));
  assert.equal(store.getState().session?.trades, 1);
  assert.equal(store.getState().recentTrades[0]?.native?.stream_id, 'other');
  assert.deepEqual(store.getState().obiHistory, depth);
  bridge.accept(page([], { books, instruments, boundaries: [boundary(3, { instrument_id: alternate.instrument_id, stream_id: 'other', kind: 'disconnect' })],
    cursor: trade(3).cursor }));
  assert.equal(store.getState().session, null);
  assert.equal(store.getState().currentCandle, null);
  assert.equal(store.getState().liveBar, null);
  assert.deepEqual(store.getState().obiHistory, depth);
});

test('native source identity changes across pages restart only that trade stream', () => {
  for (const field of ['session_id', 'segment_id', 'clock_id', 'connection_epoch'] as const) {
    const { store, bridge } = setup();
    bridge.accept(page([trade(0)], { books: [book(primary, '2')] }));
    bridge.accept(page([trade(1)], { books: [book(primary, '4')] }));
    const depth = store.getState().obiHistory;
    const changed = trade(2);
    changed.source_identity = { ...changed.source_identity, [field]: 'next' };
    bridge.accept(page([changed], { books: [book(primary, '4')] }));
    assert.equal(store.getState().session?.trades, 1, field);
    assert.equal(store.getState().liveBar?.cvd, 1, field);
    assert.ok(store.getState().displayStatus.reasons.some(reason => reason.includes('source identity changed')));
    assert.deepEqual(store.getState().obiHistory, depth);
  }
});

test('producer clock retirement removes old-clock peers without a browser anchor', () => {
  const { store, bridge } = setup();
  const alternate = { ...primary, instrument_id: 'native:two:BTC-USD', venue: 'two' };
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  const books = [book(primary), book(alternate)], instruments = [primary, alternate];
  const oldA = trade(0), oldB = trade(1, { instrument_id: alternate.instrument_id, stream_id: 'other' });
  bridge.accept(page([oldA, oldB], { books, instruments }));
  const depth = store.getState().obiHistory;
  const newA = trade(3, {
    source_identity: { ...oldA.source_identity, clock_id: 'next-clock' },
    asof: { ...trade(3).asof, clock_id: 'next-clock', receive_mono_ns: '10', receive_wall_ns: '1800000000000000000' },
    display_time_ns: '1700000060000000000',
    trade: { ...trade(3).trade, taker_side: 'sell', quantity: '2' }, base_quantity: '2', quote_notional: '200',
  });
  const newB = trade(5, {
    instrument_id: alternate.instrument_id, stream_id: 'other',
    source_identity: { ...oldB.source_identity, clock_id: 'next-clock' },
    asof: { ...trade(5).asof, clock_id: 'next-clock', receive_mono_ns: '1000010', receive_wall_ns: '1900000000000000000' },
    display_time_ns: '1700000060001000000',
    trade: { ...trade(5).trade, quantity: '3' }, base_quantity: '3', quote_notional: '300',
  });
  const retention = { floor: trade(2).cursor, stream_floors: { stream: trade(2).cursor, other: trade(4).cursor } };
  bridge.accept(page([newA], { books, instruments, retention }));
  assert.equal(store.getState().session?.trades, 1);
  assert.equal(store.getState().liveBar?.cvd, -2);
  assert.deepEqual(store.getState().recentTrades.map(value => value.native), [newA]);
  bridge.accept(page([newB], { books, instruments, retention }));
  const assertRecovered = () => {
    const state = store.getState();
    assert.equal(state.session?.trades, 2);
    assert.equal(state.currentCandle?.volume, 5);
    assert.equal(state.currentCandle?.delta, 1);
    assert.equal(state.liveBar?.cvd, 1);
    assert.deepEqual(state.recentTrades.map(value => value.native), [newB, newA]);
    assert.deepEqual(state.recentTrades.map(value => value.timestamp), [1700000060001, 1700000060000]);
    assert.deepEqual(state.obiHistory, depth);
  };
  assertRecovered();
  bridge.accept(page([newB], { books, instruments, retention }));
  store.getState().setTimeframe('1m'); bridge.configure();
  assertRecovered();
});

test('aggregate venues refresh on native primary/base/market scope changes', () => {
  const { store, bridge } = setup();
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues(['one']); bridge.configure();
  const next: Instrument = { ...primary, instrument_id: 'native:three:ETH-PERP', venue: 'three', market_type: 'perpetual',
    base: { ...primary.base, asset_id: 'eth', ticker: 'ETH' } };
  const other = { ...next, instrument_id: 'native:four:ETH-PERP', venue: 'four' };
  bridge.reset({ sessionId: 's', generation: '2', sourceId: 'replay', primary: next });
  bridge.accept(page([trade(0, { instrument_id: next.instrument_id }), trade(1, { instrument_id: other.instrument_id, stream_id: 'other' })],
    { generation: '2', instruments: [next, other, primary], books: [book(next), book(other)] }));
  assert.equal(store.getState().venue, 'all-perps');
  assert.deepEqual(store.getState().selectedVenues, ['three', 'four']);
  assert.equal(store.getState().session?.trades, 2);
  assert.deepEqual(store.getState().aggregatedBook?.venues, ['three', 'four']);
  store.getState().setSelectedVenues(['four']); bridge.configure();
  assert.equal(store.getState().obiHistory.length, 1);
  assert.deepEqual(store.getState().aggregatedBook?.venues, ['four']);
});

test('busy polling cancellation and same-scope metadata refresh preserve caches and cursor', async () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0)], { books: [book(primary)] }));
  bridge.configure(); // Settle the first-print automatic tick-size change.
  const state = store.getState();
  const cursor = bridge.cursor;
  const controller = new AbortController();
  await drainNativeMarketData(bridge, async () => {
    controller.abort(); // The hook aborts its request when a mutation becomes busy.
    return page([trade(1)]);
  }, controller.signal);
  bridge.reset({ sessionId: 's', generation: '1', sourceId: 'replay', primary: { ...primary } });
  bridge.configure();
  assert.equal(bridge.cursor, cursor);
  assert.equal(store.getState().session, state.session);
  assert.equal(store.getState().currentCandle, state.currentCandle);
  assert.equal(store.getState().recentTrades, state.recentTrades);
  assert.equal(store.getState().obiHistory, state.obiHistory);
  await drainNativeMarketData(bridge, async after => {
    assert.deepEqual(after, cursor);
    return page([trade(1)], { books: [book(primary)] });
  }, new AbortController().signal);
  assert.equal(store.getState().session?.trades, 2);
});

test('native lag subtracts exact timestamps; missing and negative evidence are unavailable', () => {
  const { store, bridge } = setup();
  const observed = trade(0);
  observed.asof = { ...observed.asof, receive_wall_ns: '1700000000000000001', exchange_event_wall_ns: '1699999999876543211' };
  bridge.accept(page([observed]));
  assert.equal(store.getState().session?.lastTradeLagMs, 123.45679);
  assert.equal(store.getState().displayStatus.lagObservation, 'recorded');
  bridge.accept(page([trade(1)]));
  assert.equal(store.getState().session?.lastTradeLagMs, null);
  const skewed = trade(2);
  skewed.asof = { ...skewed.asof, exchange_event_wall_ns: '1700000000000000001' };
  bridge.accept(page([skewed]));
  assert.equal(store.getState().session?.lastTradeLagMs, null);
  const zero = trade(3);
  zero.asof = { ...zero.asof, exchange_event_wall_ns: zero.asof.receive_wall_ns };
  bridge.accept(page([zero]));
  assert.equal(store.getState().session?.lastTradeLagMs, 0);
});

test('same-cursor boundaries precede trades and each native invalidation resets signed studies', () => {
  for (const kind of ['gap', 'reset', 'disconnect', 'source_change', 'rejection'] as const) {
    const { store, bridge } = setup();
    bridge.accept(page([trade(0)]));
    const next = page([trade(2)], { boundaries: [boundary(2, { kind })] });
    bridge.accept(next);
    assert.equal(store.getState().session?.trades, 1, kind);
    assert.equal(store.getState().liveBar?.cvd, 1, kind);
    bridge.accept(next);
    assert.equal(store.getState().session?.trades, 1, kind);
  }
});

function quotedInstrument(venue: string, quote: string, suffix = quote): Instrument {
  return { ...primary, instrument_id: `native:${venue}:BTC-${suffix}`, venue, native_symbol: `BTC-${suffix}`,
    quote: { asset_id: quote, ticker: quote, native_token_id: null } };
}

test('display quote eligibility uses exact native identity, never ticker spelling or case folding', () => {
  for (const quote of ['USD', 'USDT', 'USDC']) {
    assert.equal(displayQuoteEligible(primary, quotedInstrument('peer', quote)), true, quote);
  }
  for (const quote of ['usd', 'usdt', 'USD1', 'venue:USD', 'BRL', 'EUR', 'BTC']) {
    const peer = quotedInstrument('peer', quote);
    peer.quote.ticker = 'USD';
    assert.equal(displayQuoteEligible(primary, peer), false, quote);
    assert.equal(displayQuoteEligible(peer, { ...peer, venue: 'other' }), true, quote);
  }
});

test('old multi-currency recordings keep USD 100 and exclude BRL 500 from every display study', () => {
  const excluded = quotedInstrument('foreign', 'venue:BRL');
  const control = setup(), mixed = setup();
  for (const { store, bridge } of [control, mixed]) {
    store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  }
  const valid = trade(1, { trade: { ...trade(1).trade, price: '100' }, quote_notional: '100' });
  const foreign = trade(0, {
    instrument_id: excluded.instrument_id,
    trade: { ...trade(0).trade, price: '500', taker_side: 'unknown', is_subscription_history: true },
    asof: { ...trade(0).asof, clock_id: 'foreign-clock', receive_wall_ns: '1800000000000000000' },
    source_identity: { ...trade(0).source_identity, clock_id: 'foreign-clock' },
  });
  const changedForeign = { ...foreign, cursor: trade(3).cursor,
    trade: { ...foreign.trade, is_subscription_history: false },
    source_identity: { ...foreign.source_identity, connection_epoch: '2' } };
  const foreignBook = book(excluded, '500');
  foreignBook.quality.reason_codes = ['foreign-book-only'];
  control.bridge.accept(page([valid], { books: [book(primary)] }));
  mixed.bridge.accept(page([foreign, valid, changedForeign], {
    instruments: [excluded, primary], books: [foreignBook, book(primary)],
    boundaries: [boundary(2, { instrument_id: excluded.instrument_id })],
  }));
  const state = mixed.store.getState(), expected = control.store.getState();
  assert.deepEqual(state.displayStatus.instrumentIds, [primary.instrument_id]);
  assert.equal(state.ticker?.high, 100);
  assert.equal(state.session?.trades, 1);
  assert.equal(state.recentTrades[0]?.timestamp, 1700000000000);
  for (const field of ['session', 'ticker', 'currentCandle', 'candles', 'volumeProfile', 'liveBar', 'flowBars',
    'recentTrades', 'orderBook', 'aggregatedBook', 'obiHistory', 'connections', 'displayStatus'] as const) {
    assert.deepEqual(state[field], expected[field], field);
  }
  mixed.store.getState().setTimeframe('1m'); mixed.bridge.configure();
  assert.equal(mixed.store.getState().session?.trades, 1);
  assert.equal(mixed.store.getState().ticker?.high, 100);
  assert.equal(mixed.store.getState().displayStatus.gap, false);
});

test('USD-family aggregates retain legitimate USDT and USDC native prices as indicative only', () => {
  const { store, bridge } = setup();
  const usdt = quotedInstrument('tether', 'USDT'), usdc = quotedInstrument('circle', 'USDC');
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  bridge.accept(page([trade(0), trade(1, { instrument_id: usdt.instrument_id, stream_id: 'tether',
    trade: { ...trade(1).trade, price: '101' } }), trade(2, { instrument_id: usdc.instrument_id, stream_id: 'circle',
    trade: { ...trade(2).trade, price: '99' } })], {
    instruments: [primary, usdt, usdc], books: [book(primary), book(usdt), book(usdc)],
  }));
  const state = store.getState();
  assert.deepEqual(state.displayStatus.instrumentIds, [primary.instrument_id, usdt.instrument_id, usdc.instrument_id]);
  assert.equal(state.session?.trades, 3);
  assert.equal(state.ticker?.high, 101);
  assert.equal(state.ticker?.low, 99);
  assert.equal(state.liveBar?.cvd, 3);
  assert.equal(state.volumeProfile?.totalVolume, 3);
  assert.equal(state.aggregatedBook?.bids[0]?.size, 6);
  assert.ok(state.displayStatus.reasons.includes('Indicative cross-quote aggregation; native quotes are not converted'));
});

test('non-USD aggregates require exact scoped quote identity and preserve explicit native primary', () => {
  const euro = quotedInstrument('one', 'venue:EUR');
  euro.quote.ticker = 'EUR';
  const exact = quotedInstrument('two', 'venue:EUR'), differentScope = quotedInstrument('three', 'other:EUR');
  differentScope.quote.ticker = 'EUR';
  const dollar = quotedInstrument('four', 'USD');
  const { store, bridge } = setup(euro);
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  const instruments = [euro, exact, differentScope, dollar];
  bridge.accept(page(instruments.map((instrument, event) => trade(event, {
    instrument_id: instrument.instrument_id, stream_id: instrument.instrument_id,
  })), { instruments, books: instruments.map(instrument => book(instrument)) }));
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [euro.instrument_id, exact.instrument_id]);
  assert.equal(store.getState().session?.trades, 2);
  assert.deepEqual(Object.keys(store.getState().connections), ['one', 'two']);
  assert.ok(!store.getState().displayStatus.reasons.some(reason => reason.includes('cross-quote')));
  store.getState().setVenue('one'); bridge.configure();
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [euro.instrument_id]);
  assert.equal(store.getState().session?.trades, 1);
  assert.equal(store.getState().orderBook?.native?.instrument_id, euro.instrument_id);
});

test('duplicate venue quotes choose exact primary, then exact quote, stablecoin rank and native ID', () => {
  const primaryDuplicate = quotedInstrument('one', 'USD', 'AAA');
  const exact = quotedInstrument('two', 'USD'), exactDuplicate = quotedInstrument('two', 'USD', 'ZZZ');
  const secondUsdt = quotedInstrument('two', 'USDT');
  const thirdUsdt = quotedInstrument('three', 'USDT'), thirdUsdc = quotedInstrument('three', 'USDC');
  const thirdDuplicate = quotedInstrument('three', 'USDT', 'ZZZ');
  const instruments = [primary, primaryDuplicate, secondUsdt, exactDuplicate, exact, thirdUsdc, thirdDuplicate, thirdUsdt];
  const expectedIds = [primary.instrument_id, exact.instrument_id, thirdUsdt.instrument_id];
  assert.deepEqual(displayCohort(instruments, primary).map(item => item.instrument_id), expectedIds);
  assert.deepEqual(displayCohort([...instruments].reverse(), primary).map(item => item.instrument_id).sort(), [...expectedIds].sort());
  const { store, bridge } = setup();
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  bridge.accept(page(instruments.map((instrument, event) => trade(event, {
    instrument_id: instrument.instrument_id, stream_id: instrument.instrument_id,
    trade: { ...trade(event).trade, price: expectedIds.includes(instrument.instrument_id) ? '100' : '500' },
  })), { instruments, books: instruments.map(instrument => book(instrument)) }));
  assert.deepEqual(store.getState().displayStatus.instrumentIds, expectedIds);
  assert.equal(store.getState().ticker?.high, 100);
  assert.equal(store.getState().session?.trades, 3);
  assert.equal(store.getState().liveBar?.cvd, 3);
  assert.equal(store.getState().volumeProfile?.totalVolume, 3);
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 6);
  store.getState().setVenue('one'); bridge.configure();
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id]);
  assert.equal(store.getState().session?.trades, 1);
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  assert.equal(store.getState().session?.trades, 3);
});

test('a changed winning native instrument rebuilds every aggregate study from the chosen IDs', () => {
  const fallback = quotedInstrument('two', 'USDT'), exact = quotedInstrument('two', 'USD');
  const { store, bridge } = setup();
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  bridge.accept(page([trade(0), trade(1, { instrument_id: fallback.instrument_id, stream_id: 'fallback',
    trade: { ...trade(1).trade, price: '110' } })], {
    instruments: [primary, fallback], books: [book(primary), book(fallback)],
  }));
  assert.equal(store.getState().ticker?.high, 110);
  bridge.accept(page([trade(2, { instrument_id: exact.instrument_id, stream_id: 'exact',
    trade: { ...trade(2).trade, price: '101' } })], {
    instruments: [primary, fallback, exact], books: [book(primary), book(fallback), book(exact)],
  }));
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id, exact.instrument_id]);
  assert.equal(store.getState().ticker?.high, 101);
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().liveBar?.cvd, 2);
  assert.equal(store.getState().volumeProfile?.totalVolume, 2);
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 4);
  assert.equal(store.getState().obiHistory.length, 1);
});

test('single-native view ignores peer continuity and clocks while preserving its own source resets', () => {
  const alternate = quotedInstrument('two', 'USDT');
  const { store, bridge } = setup();
  const instruments = [primary, alternate], books = [book(primary), book(alternate)];
  bridge.accept(page([trade(0), trade(1, { instrument_id: alternate.instrument_id, stream_id: 'other' })], { instruments, books }));
  const depth = store.getState().obiHistory;
  bridge.accept(page([], { instruments, books, cursor: trade(2).cursor,
    boundaries: [boundary(2, { instrument_id: alternate.instrument_id, stream_id: 'other' })] }));
  assert.equal(store.getState().displayStatus.gap, false);
  assert.equal(store.getState().session?.trades, 1);
  bridge.accept(page([trade(3, { instrument_id: alternate.instrument_id, stream_id: 'other' })], { instruments, books }));
  const next = trade(4, {
    source_identity: { ...trade(4).source_identity, clock_id: 'next-clock' },
    asof: { ...trade(4).asof, clock_id: 'next-clock', receive_mono_ns: '10', receive_wall_ns: '1700000060000000000' },
    display_time_ns: '1700000060000000000',
  });
  bridge.accept(page([next], { instruments, books }));
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id]);
  assert.equal(store.getState().session?.trades, 1);
  assert.deepEqual(store.getState().recentTrades.map(value => value.native), [next]);
  assert.equal(store.getState().recentTrades[0]?.timestamp, 1700000060000);
  assert.equal(store.getState().displayStatus.gap, true);
  assert.deepEqual(store.getState().obiHistory, depth);
});

test('aggregate scope refresh advertises only quote-eligible venues from old catalogs', () => {
  const { store, bridge } = setup();
  const foreign = quotedInstrument('foreign', 'BRL'), stable = quotedInstrument('stable', 'USDC');
  store.getState().setVenue('all-spot');
  bridge.reset({ sessionId: 's', generation: '2', sourceId: 'replay', sourceMode: 'replay', primary });
  bridge.accept(page([], { generation: '2', instruments: [foreign, stable, primary],
    books: [book(foreign), book(stable), book(primary)] }));
  assert.deepEqual(store.getState().selectedVenues, ['one', 'stable']);
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id, stable.instrument_id]);
  assert.deepEqual(Object.keys(store.getState().connections).sort(), ['one', 'stable']);
});

test('all native intervals use epoch floors, including Thursday weeks and calendar UTC months', () => {
  const durations: [Timeframe, number][] = [
    ['1m', 60_000], ['3m', 180_000], ['5m', 300_000], ['15m', 900_000], ['30m', 1_800_000],
    ['1h', 3_600_000], ['2h', 7_200_000], ['4h', 14_400_000], ['6h', 21_600_000],
    ['8h', 28_800_000], ['12h', 43_200_000], ['1d', 86_400_000], ['3d', 259_200_000], ['1w', 604_800_000],
  ];
  const stamp = Date.parse('2024-03-04T12:34:56.999Z');
  for (const [interval, duration] of durations) {
    const open = Math.floor(stamp / duration) * duration;
    assert.equal(getCandleOpenTime(stamp, interval), open, interval);
    assert.equal(getCandleOpenTime(open + duration - 1, interval), open, interval);
    assert.equal(getCandleOpenTime(open + duration, interval), open + duration, interval);
    assert.equal(createEmptyCandle(open, interval).closeTime, open + duration - 1, interval);
    const { store, bridge } = setup();
    store.getState().setTimeframe(interval); bridge.configure();
    bridge.accept(page([trade(0, { display_time_ns: String(BigInt(stamp) * 1_000_000n) })]));
    assert.equal(store.getState().currentCandle?.openTime, open, interval);
  }
  assert.equal(new Date(getCandleOpenTime(stamp, '1w')).toISOString(), '2024-02-29T00:00:00.000Z');
  for (const [date, start, end] of [
    ['2024-02-29T23:59:59.999Z', '2024-02-01T00:00:00.000Z', '2024-03-01T00:00:00.000Z'],
    ['2023-02-28T23:59:59.999Z', '2023-02-01T00:00:00.000Z', '2023-03-01T00:00:00.000Z'],
    ['2024-12-31T23:59:59.999Z', '2024-12-01T00:00:00.000Z', '2025-01-01T00:00:00.000Z'],
  ]) {
    const open = getCandleOpenTime(Date.parse(date!), '1M');
    assert.equal(open, Date.parse(start!));
    assert.equal(createEmptyCandle(open, '1M').closeTime, Date.parse(end!) - 1);
  }
});

test('producer nanoseconds floor before conversion and never anchor to the first page or wall clock', () => {
  const { store, bridge } = setup();
  store.getState().setTimeframe('1m'); bridge.configure();
  const edge = BigInt(Date.parse('2024-03-01T00:00:00.000Z')) * 1_000_000n;
  const before = trade(0, { display_time_ns: String(edge - 1n) });
  const after = trade(1, { display_time_ns: String(edge) });
  bridge.accept(page([before]));
  assert.equal(store.getState().recentTrades[0]?.timestamp, Number(edge / 1_000_000n) - 1);
  assert.equal(store.getState().currentCandle?.openTime, Date.parse('2024-02-29T23:59:00.000Z'));
  bridge.accept(page([after]));
  assert.equal(store.getState().currentCandle?.openTime, Date.parse('2024-03-01T00:00:00.000Z'));
  assert.equal(store.getState().candles[0]?.volume, 1);
  assert.equal(store.getState().currentCandle?.volume, 1);
  const fresh = setup();
  fresh.bridge.accept(page([after]));
  assert.equal(fresh.store.getState().recentTrades[0]?.timestamp, store.getState().recentTrades[0]?.timestamp);
  store.getState().setTimeframe('1M'); bridge.configure();
  assert.equal(store.getState().candles[0]?.openTime, Date.parse('2024-02-01T00:00:00.000Z'));
  assert.equal(store.getState().currentCandle?.openTime, Date.parse('2024-03-01T00:00:00.000Z'));
});

test('receive minute boundary ignores exchange time and frontier or highwater cannot invent future prints', () => {
  // Separate test-only boundary negative; the dense PR3 capture has no such crossing.
  const { store, bridge } = setup();
  store.getState().setTimeframe('1m'); bridge.configure();
  const edge = BigInt(Date.parse('2024-03-01T00:00:00.000Z')) * 1_000_000n;
  const minute = 60_000_000_000n;
  const row = (event: number, receive: bigint, exchange: bigint, price: string, quantity: string) =>
    trade(event, {
      cursor: { delivery: String(event + 1), event: 0 },
      display_time_ns: String(receive),
      base_quantity: quantity,
      quote_notional: String(BigInt(price) * BigInt(quantity)),
      trade: { ...trade(event).trade, price, quantity },
      asof: { ...trade(event).asof, ingest_ordinal: String(event + 1), event_index: '0',
        receive_wall_ns: String(receive), receive_mono_ns: String(receive - edge + minute),
        exchange_event_wall_ns: String(exchange) },
    });
  const before = row(0, edge - 1n, edge - 2n, '99', '2');
  const onEdge = row(1, edge, edge - 1n, '101', '3');
  const after = row(2, edge + 1n, edge - 1n, '103', '5');
  const future = row(3, edge + minute, edge - 1n, '999', '7');
  const open = Number(edge / 1_000_000n);
  // A later advertised source highwater is not delivery of its trade payload.
  bridge.accept(page([before], { highwater: '4' }));
  assert.equal(store.getState().currentCandle?.openTime, open - 60_000);
  assert.equal(store.getState().currentCandle?.volume, 2);
  assert.equal(store.getState().candles.length, 0);
  assert.equal(store.getState().recentTrades.length, 1);
  bridge.accept(page([onEdge, after], { highwater: '4' }));
  const assertPrefix = () => {
    const state = store.getState();
    const candles = [...state.candles, ...(state.currentCandle ? [state.currentCandle] : [])];
    assert.deepEqual(candles.map(candle => [candle.openTime, candle.open, candle.high, candle.low,
      candle.close, candle.volume, candle.delta]), [
      [open - 60_000, 99, 99, 99, 99, 2, 2],
      [open, 101, 103, 101, 103, 8, 8],
    ]);
    assert.deepEqual(candles.map(candle => [...candle.levels.values()].map(level =>
      [level.price, level.totalVolume, level.askVolume, level.bidVolume, level.unknownVolume])),
    [[[99, 2, 2, 0, 0]], [[101, 3, 3, 0, 0], [103, 5, 5, 0, 0]]]);
    assert.equal(state.volumeProfile?.totalVolume, 10);
    assert.equal(state.session?.trades, 3);
    assert.equal(state.session?.volume, 10);
    assert.equal(state.liveBar?.cvd, 10);
    assert.deepEqual(state.recentTrades.map(item => item.native), [after, onEdge, before]);
  };
  assertPrefix();
  for (const native of [before, onEdge, after, future]) {
    const exchange = BigInt(native.asof.exchange_event_wall_ns!);
    assert.equal(exchange / minute, (edge - 1n) / minute);
  }
  assert.equal(store.getState().recentTrades[1]?.timestamp, open);
  assert.equal(store.getState().candles[0]?.complete, true);

  // Source-time closure cannot synthesize future OHLC/levels from an old exchange
  // timestamp or from the advertised highwater; only delivered rows contribute.
  bridge.accept(page([], { cursor: after.cursor, highwater: '4',
    display_frontier_ns: String(edge + 2n * minute) }));
  assertPrefix();
  assert.equal(store.getState().currentCandle, null);
  assert.ok(store.getState().candles.every(candle => candle.complete));
  bridge.accept(page([future], { highwater: '4', display_frontier_ns: String(edge + 2n * minute) }));
  assert.deepEqual(store.getState().candles.map(candle => [candle.openTime, candle.volume]),
    [[open - 60_000, 2], [open, 8], [open + 60_000, 7]]);
  assert.equal(store.getState().volumeProfile?.totalVolume, 17);

  bridge.accept(page([before, onEdge, after], { gap: true, highwater: '4' }));
  assertPrefix();
});

test('late boundary prints amend their original footprint and flow bucket in native delivery order', () => {
  for (const split of [false, true]) {
    const { store, bridge } = setup();
    store.getState().setTimeframe('1m'); bridge.configure();
    const edge = BigInt(Date.parse('2024-03-01T00:00:00.000Z')) * 1_000_000n;
    const first = trade(0, { display_time_ns: String(edge - 1n), trade: { ...trade(0).trade, price: '100' } });
    const current = trade(1, { display_time_ns: String(edge), trade: { ...trade(1).trade, price: '110' } });
    const late = trade(2, { display_time_ns: String(edge - 1n),
      trade: { ...trade(2).trade, price: '90', taker_side: 'sell' } });
    if (split) {
      bridge.accept(page([first, current]));
      bridge.accept(page([late]));
    } else bridge.accept(page([first, current, late]));
    const check = () => {
      const state = store.getState();
      assert.equal(state.candles.length, 1);
      assert.equal(state.candles[0]?.volume, 2);
      assert.equal(state.candles[0]?.open, 100);
      assert.equal(state.candles[0]?.close, 90);
      assert.equal(state.candles[0]?.delta, 0);
      assert.equal(state.candles[0]?.cumulativeDelta, 0);
      assert.equal(state.currentCandle?.volume, 1);
      assert.equal(state.currentCandle?.close, 110);
      assert.equal(state.currentCandle?.cumulativeDelta, 1);
      assert.equal(state.flowBars.length, 1);
      assert.equal(state.flowBars[0]?.volume, 2);
      assert.equal(state.flowBars[0]?.close, 90);
      assert.equal(state.flowBars[0]?.cvd, 0);
      assert.equal(state.liveBar?.volume, 1);
      assert.equal(state.liveBar?.cvd, 1);
      assert.equal(state.session?.trades, 3);
      assert.equal(state.volumeProfile?.totalVolume, 3);
      assert.deepEqual(state.recentTrades.map(item => item.native), [late, current, first]);
    };
    check();
    store.getState().setTickSize(2); bridge.configure();
    check();
  }
});

test('late first observation creates its missing past bucket, not an empty or clamped candle', () => {
  const { store, bridge } = setup();
  store.getState().setTimeframe('1m'); bridge.configure();
  const edge = BigInt(Date.parse('2024-03-01T00:00:00.000Z')) * 1_000_000n;
  bridge.accept(page([trade(0, { display_time_ns: String(edge) }),
    trade(1, { display_time_ns: String(edge - 60_000_000_001n) })]));
  assert.equal(store.getState().candles.length, 1);
  assert.equal(store.getState().candles[0]?.openTime, Date.parse('2024-02-29T23:58:00.000Z'));
  assert.equal(store.getState().candles[0]?.cumulativeDelta, 1);
  assert.equal(store.getState().currentCandle?.volume, 1);
  assert.equal(store.getState().currentCandle?.cumulativeDelta, 2);
  assert.equal(store.getState().flowBars[0]?.cvd, 1);
  assert.equal(store.getState().liveBar?.cvd, 2);
});

test('unsafe or negative producer timestamps are explicitly unavailable plotting evidence', () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0, { display_time_ns: '9007199254740993000000' }),
    trade(1, { display_time_ns: '-1' })]));
  assert.equal(store.getState().session, null);
  assert.equal(store.getState().recentTrades.length, 0);
  assert.ok(store.getState().displayStatus.reasons.includes('Native trade outside plotting range'));
});

test('caught-up retention rollover removes exact same-delivery offsets without losing later rows', () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0), trade(1), trade(2)], { books: [book(primary)] }));
  const depth = store.getState().obiHistory;
  const retention = { floor: trade(0).cursor, stream_floors: {} };
  const caughtUp = page([], { cursor: trade(2).cursor, retention, books: [book(primary)] });
  bridge.accept(caughtUp);
  assert.equal(store.getState().session?.trades, 2);
  assert.deepEqual(store.getState().recentTrades.map(item => item.native?.cursor.event), [2, 1]);
  assert.equal(store.getState().liveBar?.cvd, 2);
  assert.equal(store.getState().volumeProfile?.totalVolume, 2);
  assert.deepEqual(store.getState().obiHistory, depth);
  bridge.accept(caughtUp);
  assert.equal(store.getState().session?.trades, 2);
  bridge.accept(page([trade(3)], { retention: { floor: trade(1).cursor, stream_floors: {} } }));
  assert.deepEqual(store.getState().recentTrades.map(item => item.native?.cursor.event), [3, 2]);
  bridge.accept(page([], { cursor: trade(3).cursor, retention: { floor: trade(3).cursor, stream_floors: {} } }));
  assert.equal(store.getState().session, null);
  assert.equal(store.getState().currentCandle, null);
  assert.equal(store.getState().recentTrades.length, 0);
});

test('paginated retention pruning preserves already-delivered survivors and rejects retired page rows', async () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0), trade(1)]));
  const pages = [
    page([trade(2), trade(3)], { has_more: true, retention: { floor: trade(0).cursor, stream_floors: {} } }),
    page([trade(4), trade(5)], { retention: { floor: trade(2).cursor, stream_floors: {} } }),
  ];
  await drainNativeMarketData(bridge, async () => pages.shift()!, new AbortController().signal);
  assert.deepEqual(store.getState().recentTrades.map(item => item.native?.cursor.event), [5, 4, 3]);
  assert.equal(store.getState().liveBar?.cvd, 3);
  bridge.accept(page([trade(6), trade(7)], { retention: { floor: trade(6).cursor, stream_floors: {} } }));
  assert.deepEqual(store.getState().recentTrades.map(item => item.native?.cursor.event), [7]);
});

test('authoritative stream floors retire only affected trades, including absent and independent book streams', () => {
  const { store, bridge } = setup();
  const alternate = quotedInstrument('two', 'USD');
  const instruments = [primary, alternate];
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  const a = trade(0), b = trade(1, { instrument_id: alternate.instrument_id, stream_id: 'peer' });
  bridge.accept(page([a, b], { instruments }));
  bridge.accept(page([], { instruments, cursor: trade(2).cursor,
    retention: { floor: { delivery: '0', event: -1 }, stream_floors: { 'independent-book': trade(2).cursor } } }));
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().displayStatus.gap, false);
  const retention = { floor: { delivery: '0', event: -1 }, stream_floors: { stream: trade(3).cursor } };
  bridge.accept(page([], { instruments, cursor: trade(3).cursor, retention }));
  assert.deepEqual(store.getState().recentTrades.map(item => item.native), [b]);
  const replacement = trade(4, { source_identity: { ...a.source_identity, connection_epoch: '2' } });
  bridge.accept(page([replacement], { instruments, retention }));
  assert.deepEqual(store.getState().recentTrades.map(item => item.native), [replacement, b]);
  assert.equal(store.getState().liveBar?.cvd, 2);
});

test('rewind gaps reconstruct the prefix and source reset rejects obsolete generations', () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0), trade(1), trade(2)]));
  assert.equal(bridge.accept(page([trade(1)])), false);
  const rewind = page([trade(0)], { gap: true });
  bridge.accept(rewind);
  assert.equal(store.getState().session?.trades, 1);
  assert.deepEqual(bridge.cursor, trade(0).cursor);
  bridge.accept(rewind);
  assert.equal(store.getState().session?.trades, 1);
  bridge.accept(page([trade(1)]));
  assert.equal(store.getState().session?.trades, 2);
  bridge.reset({ sessionId: 's', generation: '2', sourceId: 'new-source', sourceMode: 'replay', primary });
  assert.equal(store.getState().session, null);
  assert.equal(bridge.accept(page([trade(2)])), false);
  bridge.accept(page([trade(0)], { generation: '2' }));
  assert.equal(store.getState().session?.trades, 1);
  assert.deepEqual(store.getState().recentTrades.map(item => item.native?.cursor.event), [0]);
});

test('retention rebuild preserves CVD, volume Z, realized volatility and footprint from the retained native prefix', () => {
  const live = setup(), reference = setup();
  const rows = Array.from({ length: 20 }, (_, event) => trade(event, {
    display_time_ns: String(1_700_000_000_000_000_000n + BigInt(event) * 1_000_000_000n),
    base_quantity: String(event % 4 + 1),
    trade: { ...trade(event).trade, price: String(100 + event % 3),
      taker_side: event % 3 === 0 ? 'unknown' : event % 3 === 1 ? 'buy' : 'sell' },
  }));
  live.bridge.accept(page(rows));
  live.bridge.accept(page([], { cursor: rows.at(-1)!.cursor,
    retention: { floor: rows[4]!.cursor, stream_floors: {} } }));
  reference.bridge.accept(page(rows.slice(5)));
  for (const { store, bridge } of [live, reference]) {
    store.getState().setTickSize(1); bridge.configure();
  }
  const actual = live.store.getState(), expected = reference.store.getState();
  for (const field of ['flowBars', 'liveBar', 'candles', 'currentCandle', 'volumeProfile', 'session'] as const) {
    assert.deepEqual(actual[field], expected[field], field);
  }
  const bars = [...actual.flowBars, actual.liveBar!], expectedBars = [...expected.flowBars, expected.liveBar!];
  for (const seconds of [1, 5, 10]) assert.deepEqual(resampleBars(bars, seconds), resampleBars(expectedBars, seconds));
  const z = rollingVolumeZScores(bars, 5, 2), rv = rollingRealizedVolatility(bars, 5, 1, secondsPerYear(), 2);
  assert.deepEqual(z, rollingVolumeZScores(expectedBars, 5, 2));
  assert.deepEqual(rv, rollingRealizedVolatility(expectedBars, 5, 1, secondsPerYear(), 2));
  assert.ok(z.some(item => item.z !== null));
  assert.ok(rv.some(item => item.value !== null && item.value > 0));
  assert.equal(actual.liveBar?.cvd, rows.slice(5).reduce((sum, row) =>
    sum + Number(row.base_quantity) * (row.trade.taker_side === 'buy' ? 1 : row.trade.taker_side === 'sell' ? -1 : 0), 0));
});

test('late flow fills replace empty carry prices and advance later CVD without inventing volume', () => {
  const { store, bridge } = setup();
  const start = 1_700_000_000_000_000_000n;
  bridge.accept(page([trade(0, { display_time_ns: String(start) }),
    trade(1, { display_time_ns: String(start + 4_000_000_000n), trade: { ...trade(1).trade, price: '110' } })]));
  bridge.accept(page([trade(2, { display_time_ns: String(start + 1_000_000_000n),
    trade: { ...trade(2).trade, price: '90', taker_side: 'sell' } })]));
  const bars = store.getState().flowBars;
  assert.deepEqual(bars.map(item => item.close), [100, 90, 90, 90]);
  assert.deepEqual(bars.map(item => item.volume), [1, 1, 0, 0]);
  assert.deepEqual(bars.map(item => item.cvd), [1, 0, 0, 0]);
  assert.equal(bars[1]?.open, 90);
  assert.equal(bars[1]?.high, 90);
  assert.equal(store.getState().liveBar?.cvd, 1);
  assert.equal(store.getState().liveBar?.close, 110);
});

test('book and control frontiers close observed footprint buckets without empty candles', () => {
  for (const timeframe of ['1m', '1M'] as const) {
    const { store, bridge } = setup();
    store.getState().setTimeframe(timeframe); bridge.configure();
    const edge = BigInt(Date.parse('2024-03-01T00:00:00Z')) * 1_000_000n;
    const first = trade(0, { display_time_ns: String(edge - 1n) });
    bridge.accept(page([first], { books: [book(primary)] }));
    const open = store.getState().currentCandle!.openTime;
    bridge.accept(page([], { cursor: trade(1).cursor, books: [book(primary)],
      display_frontier_ns: String(edge - 1n) }));
    assert.equal(store.getState().currentCandle?.complete, false);
    assert.equal(store.getState().displayStatus.displayTimeMs, Number(edge / 1_000_000n) - 1);
    bridge.accept(page([], { cursor: trade(2).cursor, books: [book(primary)],
      display_frontier_ns: String(edge) }));
    assert.equal(store.getState().currentCandle, null);
    assert.deepEqual(store.getState().candles.map(candle => [candle.openTime, candle.complete, candle.volume]), [[open, true, 1]]);
    assert.equal(store.getState().volumeProfile?.totalVolume, 1);
    assert.equal(store.getState().liveBar?.cvd, 1);
    // A control-only page crosses several further intervals, with no observed print.
    bridge.accept(page([], { cursor: trade(3).cursor, display_frontier_ns: String(edge + 100_000_000_000_000n) }));
    assert.equal(store.getState().candles.length, 1);
    assert.equal(store.getState().currentCandle, null);
    assert.equal(store.getState().session?.trades, 1);
    store.getState().setTickSize(2); bridge.configure();
    assert.equal(store.getState().candles.length, 1);
    assert.equal(store.getState().currentCandle, null);
    assert.equal(store.getState().volumeProfile?.totalVolume, 1);
  }
});

test('late prints amend source-finalized buckets across pagination, reaggregation and rewind', async () => {
  const edge = BigInt(Date.parse('2024-03-01T00:00:00Z')) * 1_000_000n;
  const first = trade(0, { display_time_ns: String(edge - 1n), trade: { ...trade(0).trade, price: '100' } });
  const late = trade(1, { display_time_ns: String(edge - 1n),
    trade: { ...trade(1).trade, price: '90', taker_side: 'sell' } });
  const next = trade(2, { display_time_ns: String(edge), trade: { ...trade(2).trade, price: '110' } });
  const frontier = String(edge + 60_000_000_000n);
  for (const paginated of [false, true]) {
    const { store, bridge } = setup();
    store.getState().setTimeframe('1m'); bridge.configure();
    const pages = paginated
      ? [page([first], { display_frontier_ns: frontier, has_more: true }),
        page([late], { display_frontier_ns: frontier, has_more: true }),
        page([next], { display_frontier_ns: frontier })]
      : [page([first, late, next], { display_frontier_ns: frontier })];
    await drainNativeMarketData(bridge, async () => pages.shift()!, new AbortController().signal);
    const check = () => {
      const state = store.getState();
      assert.equal(state.currentCandle, null);
      assert.deepEqual(state.candles.map(candle => [candle.open, candle.close, candle.volume, candle.delta, candle.cumulativeDelta, candle.complete]),
        [[100, 90, 2, 0, 0, true], [110, 110, 1, 1, 1, true]]);
      assert.equal(state.volumeProfile?.totalVolume, 3);
      assert.equal(state.session?.trades, 3);
      assert.equal(state.flowBars[0]?.cvd, 0);
      assert.equal(state.liveBar?.cvd, 1);
    };
    check();
    bridge.accept(page([next], { display_frontier_ns: frontier }));
    check();
    store.getState().setTickSize(2); bridge.configure();
    check();
    store.getState().setTimeframe('3m'); bridge.configure();
    assert.equal(store.getState().candles.length, 1);
    assert.equal(store.getState().candles[0]?.volume, 2);
    assert.equal(store.getState().currentCandle?.volume, 1);
    assert.equal(store.getState().currentCandle?.cumulativeDelta, 1);
    bridge.accept(page([first], { gap: true, display_frontier_ns: String(edge - 1n) }));
    assert.equal(store.getState().candles.length, 0);
    assert.equal(store.getState().currentCandle?.volume, 1);
    assert.equal(store.getState().liveBar?.cvd, 1);
    assert.equal(store.getState().displayStatus.displayTimeMs, Number(edge / 1_000_000n) - 1);
  }
});

test('late first print after source closure inserts its past bucket without duplicating cumulative delta', () => {
  const { store, bridge } = setup();
  store.getState().setTimeframe('1m'); bridge.configure();
  const edge = BigInt(Date.parse('2024-03-01T00:00:00Z')) * 1_000_000n;
  const frontier = String(edge + 60_000_000_000n);
  bridge.accept(page([trade(0, { display_time_ns: String(edge) })], { display_frontier_ns: frontier }));
  bridge.accept(page([trade(1, { display_time_ns: String(edge - 1n),
    trade: { ...trade(1).trade, taker_side: 'sell' } })], { display_frontier_ns: frontier }));
  assert.equal(store.getState().currentCandle, null);
  assert.deepEqual(store.getState().candles.map(candle => [candle.volume, candle.delta, candle.cumulativeDelta]), [[1, -1, -1], [1, 1, 0]]);
  assert.equal(store.getState().liveBar?.cvd, 0);
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().volumeProfile?.totalVolume, 2);
});

test('retained print readiness survives a peer filling the tape and clears with authoritative retirement', () => {
  const { store, bridge } = setup();
  const alternate = quotedInstrument('two', 'USD');
  const instruments = [primary, alternate], books = instruments.map(instrument => book(instrument));
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  const rows = [trade(0), ...Array.from({ length: 501 }, (_, index) =>
    trade(index + 1, { instrument_id: alternate.instrument_id, stream_id: 'peer' }))];
  bridge.accept(page(rows, { instruments, books }));
  assert.equal(store.getState().session?.trades, 502);
  assert.equal(store.getState().recentTrades.length, 500);
  assert.ok(store.getState().recentTrades.every(item => item.native?.instrument_id === alternate.instrument_id));
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, [primary.instrument_id, alternate.instrument_id]);
  store.getState().setSelectedVenues(['one']); bridge.configure();
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, [primary.instrument_id]);
  store.getState().setSelectedVenues([]); bridge.configure();
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, [primary.instrument_id, alternate.instrument_id]);
  bridge.accept(page([], { cursor: trade(502).cursor, instruments, books,
    retention: { floor: { delivery: '0', event: -1 }, stream_floors: { stream: trade(0).cursor } } }));
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, [alternate.instrument_id]);
  bridge.accept(page([], { cursor: trade(503).cursor, instruments, books,
    retention: { floor: trade(501).cursor, stream_floors: {} } }));
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, []);
  assert.equal(store.getState().connections.one?.status, 'live');
  assert.equal(store.getState().connections.two?.status, 'live');
  const history = trade(504, { trade: { ...trade(504).trade, is_subscription_history: true } });
  bridge.accept(page([history], { instruments, books }));
  assert.equal(store.getState().recentTrades.length, 1);
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, []);
  // Raw retained native evidence does not depend on successful numeric plotting.
  bridge.accept(page([trade(505, { base_quantity: null })], { instruments, books }));
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, [primary.instrument_id]);
  bridge.reset({ sessionId: 's', generation: '2', sourceId: 'replay', primary });
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, []);
  assert.equal(store.getState().displayStatus.displayTimeMs, null);
});

test('session display time follows paused and rewound source time, never request wall time', () => {
  const { store, bridge } = setup();
  const start = 1_700_000_000_000_000_000n;
  bridge.accept(page([trade(0)], { display_frontier_ns: String(start + 5_000_000_000n) }));
  assert.equal(store.getState().displayStatus.displayTimeMs! - store.getState().session!.startTime, 5000);
  bridge.accept(page([], { cursor: trade(0).cursor, display_frontier_ns: String(start + 5_000_000_000n),
    now: { clock_id: 'clock', mono_ns: '999999999999', wall_ns: '1900000000000000000' } }));
  assert.equal(store.getState().displayStatus.displayTimeMs! - store.getState().session!.startTime, 5000);
  bridge.accept(page([], { cursor: trade(1).cursor, display_frontier_ns: String(start + 10_000_000_000n) }));
  assert.equal(store.getState().displayStatus.displayTimeMs! - store.getState().session!.startTime, 10000);
  bridge.accept(page([trade(0)], { gap: true, display_frontier_ns: String(start + 1_000_000_000n) }));
  assert.equal(store.getState().displayStatus.displayTimeMs! - store.getState().session!.startTime, 1000);
  for (const frontier of [null, '-1', '9007199254740993000000']) {
    bridge.accept(page([], { cursor: trade(0).cursor, display_frontier_ns: frontier }));
    assert.equal(store.getState().displayStatus.displayTimeMs, null);
  }
});

test('unchanged native pages preserve every display identity and publish nothing', () => {
  const { store, bridge } = setup();
  const initial = page([trade(0), trade(1)], { books: [book(primary)] });
  bridge.accept(initial);
  bridge.configure();
  const before = store.getState();
  let publications = 0;
  const unsubscribe = store.subscribe(() => publications++);
  for (let index = 0; index < 5; index++) {
    bridge.accept(structuredClone({ ...initial, trades: [] }));
  }
  unsubscribe();
  assert.equal(publications, 0);
  assert.equal(store.getState(), before);
});

test('dirty display domains propagate frontier quality metadata and value area independently', () => {
  const { store, bridge } = setup();
  const first = page([trade(0)], { books: [book(primary)] });
  bridge.accept(first); bridge.configure();
  const before = store.getState();
  store.getState().setValueAreaPct(0.9); bridge.configure();
  const profileChanged = store.getState();
  assert.equal(profileChanged.session, before.session);
  assert.equal(profileChanged.currentCandle, before.currentCandle);
  assert.equal(profileChanged.recentTrades, before.recentTrades);
  assert.equal(profileChanged.orderBook, before.orderBook);
  assert.equal(profileChanged.connections, before.connections);
  assert.notEqual(profileChanged.volumeProfile, before.volumeProfile);
  const closedFrontier = String(BigInt(before.currentCandle!.closeTime + 1) * 1_000_000n);
  bridge.accept({ ...first, trades: [], display_frontier_ns: closedFrontier });
  const closed = store.getState();
  assert.equal(closed.currentCandle, null);
  assert.equal(closed.candles.length, 1);
  assert.equal(closed.session, before.session);
  assert.equal(closed.aggregatedBook, before.aggregatedBook);
  const unavailable = book(primary);
  unavailable.eligibility = { eligible: false, reasons: ['quality changed without book revision'] };
  bridge.accept({ ...first, trades: [], books: [unavailable], display_frontier_ns: closedFrontier });
  assert.equal(store.getState().orderBook, null);
  assert.equal(store.getState().connections.one?.status, 'stale');
  assert.ok(store.getState().displayStatus.reasons.includes('quality changed without book revision'));
  const revised = { ...primary, metadata_version: '2', native_symbol: 'BTCUSD' };
  bridge.reset({ sessionId: 's', generation: '1', sourceId: 'replay', sourceMode: 'replay', primary: revised });
  bridge.accept({ ...first, trades: [], instruments: [revised], display_frontier_ns: closedFrontier });
  assert.equal(store.getState().recentTrades[0]?.native?.instrument_id, primary.instrument_id);
  assert.equal(store.getState().orderBook?.native?.revision, '1');
  assert.equal(store.getState().displayStatus.displayTimeMs, Number(BigInt(closedFrontier) / 1_000_000n));
});

test('retirement and display settings match fresh reconstruction with bounded publications', () => {
  const live = setup();
  const origin = 1_700_000_040_000_000_000n;
  const rows = Array.from({ length: 1200 }, (_, event) => trade(event, {
    display_time_ns: String(origin + BigInt(event) * 1_000_000_000n),
    base_quantity: String(event % 7 + 1),
    trade: { ...trade(event).trade, price: String(100 + event % 13 / 2), taker_side: event % 3 ? 'buy' : 'sell' },
  }));
  live.bridge.accept(page(rows));
  const frontier = rows.at(-1)!.display_time_ns;
  for (const retired of [29, 90, 181]) {
    let publications = 0;
    const unsubscribe = live.store.subscribe(() => publications++);
    live.bridge.accept(page([], { cursor: rows.at(-1)!.cursor, display_frontier_ns: frontier,
      retention: { floor: rows[retired]!.cursor, stream_floors: {} } }));
    unsubscribe();
    assert.ok(publications <= 4, `retirement published ${publications} times`);
    for (const settings of [
      { timeframe: '1m' as const, tick: 0.5, imbalance: 3, area: 0.7 },
      { timeframe: '5m' as const, tick: 1, imbalance: 4, area: 0.9 },
      { timeframe: '1m' as const, tick: 0.5, imbalance: 3, area: 0.7 },
    ]) {
      const reference = setup();
      reference.bridge.accept(page(rows.slice(retired + 1), { display_frontier_ns: frontier }));
      for (const { store, bridge } of [live, reference]) {
        store.getState().setTimeframe(settings.timeframe);
        store.getState().setTickSize(settings.tick);
        store.getState().setImbalanceThreshold(settings.imbalance);
        store.getState().setValueAreaPct(settings.area);
        bridge.configure();
      }
      for (const field of ['candles', 'currentCandle', 'volumeProfile', 'flowBars', 'liveBar', 'session', 'ticker'] as const) {
        assert.deepEqual(live.store.getState()[field], reference.store.getState()[field], `${retired}:${field}`);
      }
    }
  }
});

test('late baseline volume invalidates cached Z scores including zero variance transitions', () => {
  const { store, bridge } = setup();
  store.getState().setTimeframe('1m'); bridge.configure();
  const origin = 1_700_000_040_000_000_000n;
  const row = (event: number, second: number, price: number, volume: number) => trade(event, {
    display_time_ns: String(origin + BigInt(second) * 1_000_000_000n),
    base_quantity: String(volume), trade: { ...trade(event).trade, price: String(price) },
  });
  bridge.accept(page([row(0, 0, 100, 1), row(1, 1, 101, 3), row(2, 60, 100, 4), row(3, 61, 101, 2)]));
  store.getState().setTickSize(1); bridge.configure();
  assert.equal(store.getState().currentCandle?.levels.get(100)?.zScore, 2);
  assert.equal(store.getState().currentCandle?.levels.get(101)?.zScore, 0);
  const frontier = String(origin + 61_000_000_000n);
  bridge.accept(page([row(4, 0, 100, 2), row(5, 61, 100, 1)], { display_frontier_ns: frontier }));
  assert.equal(store.getState().currentCandle?.levels.get(100)?.zScore, 2);
  bridge.accept(page([row(6, 1, 101, 2), row(7, 61, 100, 1)], { display_frontier_ns: frontier }));
  assert.equal(store.getState().currentCandle?.levels.get(100)?.zScore, 2);
  assert.equal(store.getState().currentCandle?.levels.get(101)?.zScore, -2);
});

test('explicit source mode changes fence cached display studies even with a reused generation', () => {
  const { store, bridge } = setup();
  bridge.accept(page([trade(0)], { books: [book(primary)] }));
  bridge.reset({ sessionId: 's', generation: '1', sourceId: 'replay', sourceMode: 'live', primary });
  assert.deepEqual(bridge.cursor, { delivery: '0', event: -1 });
  assert.equal(store.getState().session, null);
  assert.equal(store.getState().orderBook, null);
  assert.equal(store.getState().displayStatus.lagObservation, 'live');
});

test('native admission retains exact observed source and highwater without display or polling churn', () => {
  const { store, bridge } = setup();
  assert.equal(store.getState().nativeAdmission, null);
  const observed = page([], { source_identity: 'recording:Exact/Case:%2F:9007199254740993',
    highwater: '18446744073709551615' });
  assert.equal(bridge.accept(observed), true);
  const before = store.getState();
  assert.deepEqual(before.nativeAdmission, {
    sessionId: 's', generation: '1', sourceId: 'replay',
    sourceIdentity: observed.source_identity, clockId: 'clock', clockRevision: 1,
    highwater: '18446744073709551615',
  });
  let publications = 0;
  const unsubscribe = store.subscribe(() => publications++);
  bridge.accept({ ...observed, now: { clock_id: 'clock', mono_ns: '999999999', wall_ns: null } });
  assert.equal(store.getState(), before);
  assert.equal(publications, 0);
  bridge.accept({ ...observed, highwater: '18446744073709551616' });
  unsubscribe();
  const after = store.getState();
  assert.equal(publications, 1);
  assert.equal(after.nativeAdmission?.highwater, '18446744073709551616');
  assert.equal(after.nativeAdmission?.clockRevision, 1);
  const { nativeAdmission: previousAdmission, ...previousDisplay } = before;
  const { nativeAdmission: nextAdmission, ...nextDisplay } = after;
  assert.notEqual(nextAdmission, previousAdmission);
  for (const key of Object.keys(previousDisplay) as (keyof typeof previousDisplay)[]) {
    assert.equal(nextDisplay[key], previousDisplay[key], key);
  }
});

test('native admission revisions fence clock and source A to B to A, including unknown clocks', () => {
  const { store, bridge } = setup();
  const observed = page([]);
  for (const [index, clockId] of ['clock', 'other-clock', 'clock', null, 'clock'].entries()) {
    bridge.accept({ ...observed, now: clockId === null ? null : { ...observed.now!, clock_id: clockId } });
    assert.equal(store.getState().nativeAdmission?.clockId, clockId);
    assert.equal(store.getState().nativeAdmission?.clockRevision, index + 1);
  }
  for (const [index, sourceIdentity] of ['recording:other:hash', observed.source_identity].entries()) {
    bridge.accept({ ...observed, source_identity: sourceIdentity });
    assert.equal(store.getState().nativeAdmission?.sourceIdentity, sourceIdentity);
    assert.equal(store.getState().nativeAdmission?.clockRevision, index + 6);
  }
  const admission = store.getState().nativeAdmission;
  bridge.accept(observed);
  assert.equal(store.getState().nativeAdmission, admission);
});

test('native admission rejects obsolete pages and owner mismatches but follows an admitted rewind', () => {
  const { store, bridge } = setup();
  const observed = page([], { cursor: { delivery: '9007199254740993', event: 2 } });
  bridge.accept(observed);
  const before = store.getState();
  for (const patch of [
    { session_id: 'other-owner' },
    { generation: '2' },
    { source_identity: '' },
    { cursor: { delivery: '9007199254740992', event: 2 } },
    { cursor: { delivery: '9007199254740993', event: 1 } },
  ]) {
    assert.equal(bridge.accept({ ...observed, ...patch, highwater: '9007199254740994',
      now: { ...observed.now!, clock_id: 'obsolete-clock' } }), false);
    assert.equal(store.getState(), before);
  }
  bridge.accept({ ...observed, gap: true, cursor: { delivery: '1', event: 0 }, highwater: '1' });
  assert.equal(store.getState().nativeAdmission?.highwater, '1');
  assert.equal(store.getState().nativeAdmission?.clockRevision, 1);
});

test('native admission survives display-only rebuilds and clears on every owner fence and store reset', () => {
  const { store, bridge } = setup();
  const observed = page([]);
  bridge.accept(observed);
  const first = store.getState().nativeAdmission;
  const scopeRevision = bridge.scopeRevision;
  store.getState().setTimeframe('1m'); bridge.configure();
  store.getState().resetTradeStudies();
  store.getState().resetDepthHistory();
  bridge.reset({ sessionId: 's', generation: '1', sourceId: 'replay',
    primary: { ...primary, metadata_version: '2' } });
  assert.equal(store.getState().nativeAdmission, first);
  assert.equal(bridge.scopeRevision, scopeRevision);
  let previousRevision = first!.clockRevision;
  for (const scope of [
    { sessionId: 's', generation: '2', sourceId: 'replay', sourceMode: 'replay' as const, primary },
    { sessionId: 'replacement-owner', generation: '2', sourceId: 'replay', sourceMode: 'replay' as const, primary },
    { sessionId: 'replacement-owner', generation: '2', sourceId: 'other-source', sourceMode: 'replay' as const, primary },
    { sessionId: 'replacement-owner', generation: '2', sourceId: 'other-source', sourceMode: 'live' as const, primary },
    { sessionId: 'replacement-owner', generation: '2', sourceId: 'other-source', sourceMode: 'live' as const,
      primary: { ...primary, instrument_id: 'native:one:other' } },
  ]) {
    bridge.reset(scope);
    assert.equal(store.getState().nativeAdmission, null);
    assert.equal(bridge.accept({ ...observed, session_id: 'obsolete-owner' }), false);
    assert.equal(store.getState().nativeAdmission, null);
    bridge.accept({ ...observed, session_id: scope.sessionId, generation: scope.generation });
    const admission = store.getState().nativeAdmission!;
    assert.equal(admission.sessionId, scope.sessionId);
    assert.equal(admission.generation, scope.generation);
    assert.equal(admission.sourceId, scope.sourceId);
    assert.equal(admission.clockRevision, ++previousRevision);
  }
  store.getState().resetMarketData();
  assert.equal(store.getState().nativeAdmission, null);
  bridge.reset(null);
  assert.equal(store.getState().nativeAdmission, null);
  assert.equal(bridge.accept(observed), false);
  bridge.reset({ sessionId: 's', generation: '1', sourceId: 'replay', sourceMode: 'replay', primary });
  assert.equal(store.getState().nativeAdmission, null);
  bridge.accept(observed);
  assert.equal(store.getState().nativeAdmission?.clockRevision, previousRevision + 1);
});

test('native drain cannot lend an obsolete observation to a reused owner scope after A to B to A', async () => {
  const { store, bridge } = setup();
  const scope = { sessionId: 's', generation: '1', sourceId: 'replay', sourceMode: 'replay' as const, primary };
  await drainNativeMarketData(bridge, async () => {
    bridge.reset({ ...scope, sourceId: 'other-source' });
    bridge.reset(scope);
    return page([trade(0)]);
  }, new AbortController().signal);
  assert.equal(store.getState().nativeAdmission, null);
  assert.equal(store.getState().recentTrades.length, 0);
  assert.deepEqual(bridge.cursor, { delivery: '0', event: -1 });
  await drainNativeMarketData(bridge, async () => page([]), new AbortController().signal);
  assert.equal(store.getState().nativeAdmission?.sourceId, 'replay');
});

test('live display starts at the exact primary and ignores unowned catalog products even in aggregate mode', () => {
  const { store, bridge } = setup();
  const alternate: Instrument = { ...primary, instrument_id: 'native:two:BTC-USDT', venue: 'two',
    quote: { asset_id: 'USDT', ticker: 'USDT', native_token_id: null } };
  const unowned: Instrument = { ...primary, instrument_id: 'native:two:BTC-USD', venue: 'two' };
  store.getState().setVenue('all-spot');
  store.getState().setSelectedVenues([]);
  const scope = { sessionId: 's', generation: '1', sourceId: 'live', sourceMode: 'live' as const, primary };
  bridge.reset(scope);
  assert.equal(store.getState().venue, primary.venue);
  assert.deepEqual(store.getState().selectedVenues, [primary.venue]);
  bridge.accept(page([trade(0), trade(1, { instrument_id: alternate.instrument_id, stream_id: 'peer' }),
    trade(2, { instrument_id: unowned.instrument_id, stream_id: 'unowned' })], {
    instruments: [primary, alternate, unowned], books: [book(primary), book(alternate, '4'), book(unowned, '20')],
  }));
  store.getState().setVenue('all-spot');
  store.getState().setSelectedVenues([]);
  bridge.configure();
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id]);
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 2);
  assert.equal(store.getState().session?.trades, 1);
  const cursor = bridge.cursor;
  bridge.reset({ ...scope, comparisonIds: [alternate.instrument_id] });
  assert.equal(bridge.cursor, cursor);
  assert.equal(store.getState().session?.trades, 1, 'admission cannot borrow a previously unowned print');
  bridge.accept(page([trade(3, { instrument_id: alternate.instrument_id, stream_id: 'peer' })], {
    instruments: [primary, alternate, unowned], books: [book(primary), book(alternate, '4'), book(unowned, '20')],
  }));
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id, alternate.instrument_id]);
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 6, 'unowned same-venue exact-quote product cannot replace the admitted peer');
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().orderBook?.native?.instrument_id, primary.instrument_id);
});

test('removing a live comparison retires its pixels and in-flight page without resetting primary history', async () => {
  const { store, bridge } = setup();
  const peer: Instrument = { ...primary, instrument_id: 'native:two:BTC-USD', venue: 'two' };
  const scope = { sessionId: 's', generation: '1', sourceId: 'live', sourceMode: 'live' as const, primary };
  bridge.reset({ ...scope, comparisonIds: [peer.instrument_id] });
  store.getState().setVenue('all-spot');
  store.getState().setSelectedVenues([]);
  bridge.configure();
  bridge.accept(page([trade(0), trade(1, { instrument_id: peer.instrument_id, stream_id: 'peer' })], {
    instruments: [primary, peer], books: [book(primary), book(peer, '4')],
  }));
  const cursor = bridge.cursor;
  await drainNativeMarketData(bridge, async () => {
    bridge.reset({ ...scope, comparisonIds: [] });
    return page([trade(2, { instrument_id: peer.instrument_id, stream_id: 'peer' })], {
      instruments: [primary, peer], books: [book(primary), book(peer, '40')],
    });
  }, new AbortController().signal);
  assert.equal(bridge.cursor, cursor);
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id]);
  assert.equal(store.getState().session?.trades, 1);
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 2);
  assert.ok(store.getState().recentTrades.every(value => value.native?.instrument_id === primary.instrument_id));
  assert.equal(store.getState().nativeAdmission?.generation, '1');
  bridge.reset({ ...scope, comparisonIds: [peer.instrument_id] });
  assert.equal(store.getState().session?.trades, 1);
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 2, 're-admission cannot revive a retired peer book');
});

test('owner-fenced peer analytical loss is projected only to selected cohorts without a native Gap', () => {
  const { store, bridge } = setup();
  const peer = quotedInstrument('two', 'USDT');
  const scope = { sessionId: 's', generation: '1', sourceId: 'live', sourceMode: 'live' as const, primary };
  bridge.reset({ ...scope, comparisonIds: [peer.instrument_id] });
  const instruments = [primary, peer], books = [book(primary), book(peer)];
  bridge.accept(page([trade(0), trade(1, { instrument_id: peer.instrument_id, stream_id: 'peer' })], { instruments, books }));
  const primarySession = store.getState().session;
  const peerLoss = { instrument_id: peer.instrument_id, stream_id: 'peer', reason: 'analytical_overflow', through: trade(1).cursor };
  bridge.accept(page([trade(2)], { instruments, books, loss_frontiers: [peerLoss] }));
  assert.equal(store.getState().displayStatus.gap, false, 'primary-only study must not inherit a peer loss');
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().session?.trades, (primarySession?.trades ?? 0) + 1);
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id, peer.instrument_id]);
  assert.deepEqual(store.getState().displayStatus.retainedTradeInstrumentIds, [primary.instrument_id]);
  assert.equal(store.getState().session?.trades, 2, 'lost peer cannot enter complete footprint history');
  assert.equal(store.getState().displayStatus.gap, true);
  assert.ok(store.getState().displayStatus.reasons.some(reason => reason.includes('analytical_overflow') && reason.includes(peer.instrument_id)));
  bridge.reset({ ...scope, comparisonIds: [] });
  assert.equal(store.getState().displayStatus.gap, false);
  assert.equal(store.getState().session?.trades, 2);
  bridge.reset({ ...scope, comparisonIds: [peer.instrument_id] });
  assert.equal(store.getState().session?.trades, 2, 're-admission cannot resurrect the lost prefix');
});

test('peer continuity boundaries survive hidden scope and leave healthy primary unchanged on removal', () => {
  const { store, bridge } = setup();
  const peer = quotedInstrument('two', 'USD');
  const scope = { sessionId: 's', generation: '1', sourceId: 'live', sourceMode: 'live' as const, primary };
  bridge.reset({ ...scope, comparisonIds: [peer.instrument_id] });
  const instruments = [primary, peer], books = [book(primary), book(peer)];
  bridge.accept(page([trade(0), trade(1, { instrument_id: peer.instrument_id, stream_id: 'peer' })], { instruments, books }));
  bridge.accept(page([trade(3)], {
    instruments, books, boundaries: [boundary(2, { instrument_id: peer.instrument_id, stream_id: 'peer' })],
  }));
  assert.equal(store.getState().displayStatus.gap, false);
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  assert.equal(store.getState().displayStatus.gap, true);
  assert.equal(store.getState().session?.trades, 2);
  bridge.reset({ ...scope, comparisonIds: [] });
  assert.equal(store.getState().displayStatus.gap, false);
  assert.equal(store.getState().session?.trades, 2);
});

test('same-product trade stream replacement retires old continuity without erasing primary', () => {
  const { store, bridge } = setup();
  const peer = quotedInstrument('two', 'USD');
  const scope = { sessionId: 's', generation: '1', sourceId: 'live', sourceMode: 'live' as const, primary };
  bridge.reset({ ...scope, comparisonIds: [peer.instrument_id] });
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  const instruments = [primary, peer];
  const owned = [
    { instrument_id: primary.instrument_id, stream_id: 'stream' },
    { instrument_id: peer.instrument_id, stream_id: 'old-peer' },
  ];
  bridge.accept(page([trade(0), trade(1, { instrument_id: peer.instrument_id, stream_id: 'old-peer' })], {
    instruments, owned_trade_streams: owned,
  }));
  bridge.accept(page([], { instruments, cursor: trade(2).cursor,
    boundaries: [boundary(2, { instrument_id: peer.instrument_id, stream_id: 'old-peer' })],
    owned_trade_streams: owned,
  }));
  assert.equal(store.getState().displayStatus.gap, true);
  bridge.accept(page([], { instruments, cursor: trade(3).cursor, owned_trade_streams: [
    owned[0]!, { instrument_id: peer.instrument_id, stream_id: 'new-peer' },
  ] }));
  assert.equal(store.getState().displayStatus.gap, false);
  assert.equal(store.getState().session?.trades, 1);
});

test('two admitted same-venue products retain exact IDs but withhold ambiguous aggregate rather than substitute', () => {
  const { store, bridge } = setup();
  const first = quotedInstrument('two', 'USDT'), second = quotedInstrument('two', 'USD');
  const scope = { sessionId: 's', generation: '1', sourceId: 'live', sourceMode: 'live' as const, primary };
  bridge.reset({ ...scope, comparisonIds: [first.instrument_id] });
  store.getState().setVenue('all-spot'); store.getState().setSelectedVenues([]); bridge.configure();
  bridge.accept(page([trade(0), trade(1, { instrument_id: first.instrument_id, stream_id: 'first' })], {
    instruments: [primary, first], books: [book(primary), book(first)],
  }));
  assert.equal(store.getState().session?.trades, 2);
  bridge.reset({ ...scope, comparisonIds: [first.instrument_id, second.instrument_id] });
  bridge.accept(page([trade(2, { instrument_id: second.instrument_id, stream_id: 'second' })], {
    instruments: [primary, first, second], books: [book(primary), book(first), book(second)],
  }));
  assert.deepEqual(store.getState().displayStatus.instrumentIds, [primary.instrument_id, first.instrument_id, second.instrument_id]);
  assert.equal(store.getState().aggregatedBook, null);
  assert.equal(store.getState().session, null);
  assert.ok(store.getState().displayStatus.reasons.some(reason => reason.includes('Aggregate withheld')));
  bridge.reset({ ...scope, comparisonIds: [first.instrument_id] });
  assert.equal(store.getState().session?.trades, 2);
  assert.equal(store.getState().aggregatedBook?.bids[0]?.size, 4);
});

test('pending-selection null fence clears every departed price and study before refusing late pages', () => {
  const { store, bridge } = setup();
  const observed = page([trade(0)], { books: [book(primary)] });
  bridge.accept(observed);
  bridge.reset(null);
  const state = store.getState();
  assert.equal(state.ticker, null);
  assert.equal(state.orderBook, null);
  assert.equal(state.aggregatedBook, null);
  assert.equal(state.currentCandle, null);
  assert.equal(state.session, null);
  assert.deepEqual(state.recentTrades, []);
  assert.deepEqual(state.displayStatus.instrumentIds, []);
  assert.equal(state.nativeAdmission, null);
  assert.equal(bridge.accept(observed), false);
});
