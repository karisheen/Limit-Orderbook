import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Frame } from './api.ts';
import { bookObservationDetails, channelObservation, channelPresentation, defaultMarketPin, displayedChannel, loadMarketPins, MarketObservationMemory, marketPinsKey, observationAge, observeMarketPins, parseMarketPins, retainedChannelObservation, saveMarketPins, updateMarketPin } from './market-watchlist.ts';

test('an absent catalog cannot replace a pinned exact identity and an empty saved list stays empty', () => {
  assert.deepEqual(parseMarketPins(null), [defaultMarketPin]);
  const ids = ['kraken:spot-v2:spot:BTC/USD', 'kraken:spot-v2:spot:BTC/USDT', 'unlisted:exact:market'];
  assert.deepEqual(parseMarketPins(JSON.stringify({ version: 1, ids })), ids);
  assert.deepEqual(parseMarketPins('{"version":1,"ids":[]}'), []);
  assert.deepEqual(parseMarketPins(JSON.stringify({ version: 1, ids: [...ids, ids[0], '', null, 12] })), ids);
});

test('pin persistence never writes named layout or workspace preferences', t => {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  const savedLayout = '{"version":2,"layouts":[{"name":"Morning","settings":{"instrument":"other"}}]}';
  const storage = new Map([['limit-orderbook.workspace', savedLayout]]);
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  } });
  t.after(() => {
    if (descriptor) Object.defineProperty(globalThis, 'localStorage', descriptor);
    else Reflect.deleteProperty(globalThis, 'localStorage');
  });
  saveMarketPins(['exact:quote:USD', 'exact:quote:USDT']);
  assert.deepEqual(loadMarketPins(), ['exact:quote:USD', 'exact:quote:USDT']);
  assert.equal(storage.get('limit-orderbook.workspace'), savedLayout);
  storage.set('limit-orderbook.workspace', '{corrupt upgrade');
  assert.deepEqual(loadMarketPins(), ['exact:quote:USD', 'exact:quote:USDT']);
  saveMarketPins([]);
  assert.deepEqual(loadMarketPins(), []);
  storage.set(marketPinsKey, '{corrupt');
  assert.deepEqual(loadMarketPins(), [defaultMarketPin]);
});

test('quiet trades retain their actual print age independently from a current book', () => {
  const book: NonNullable<Frame['market_readiness']>[number]['book'] = {
    state: 'current', eligible: true, age_ns: '1200000000', last_observed_mono_ns: '9007199254740993000', clock_id: 'local', reasons: [],
  };
  assert.equal(channelObservation(book, 'book'), 'Book current · last qualified book 1 s ago');
  assert.equal(channelObservation({ ...book, state: 'stale', eligible: false, age_ns: '63000000000' }, 'trades'), 'Trades stale · last actual print 1 min ago');
  assert.equal(channelObservation({ ...book, state: 'waiting', eligible: false, last_observed_mono_ns: null, age_ns: null }, 'trades'), 'Trades waiting · waiting for first actual print');
  assert.equal(channelObservation(undefined, 'trades'), 'Trades · not checked this session');
  assert.equal(channelObservation(book, 'book', false), 'Book stale · transport disconnected · last qualified book 1 s ago');
  assert.equal(channelObservation({ ...book, eligible: false }, 'book'), 'Book degraded · last degraded book observation 1 s ago');
});

test('unavailable or malformed ages never become a fabricated fresh observation', () => {
  assert.equal(observationAge(null), 'age unknown');
  assert.equal(observationAge('-1'), 'age unknown');
  assert.equal(observationAge('not-a-clock'), 'age unknown');
  assert.equal(observationAge('999999999'), '<1 s ago');
  assert.equal(observationAge('9007199254740993123'), '2501999 h ago');
});

test('live readiness expires at five seconds from the retained receipt, including a stalled frame', () => {
  const channel: NonNullable<Frame['market_readiness']>[number]['book'] = {
    state: 'current', eligible: true, age_ns: '4900000000', last_observed_mono_ns: '100', clock_id: 'native', reasons: [],
  };
  const receipt = 1000;
  assert.equal(displayedChannel(channel, true, receipt, 1099)?.eligible, true);
  const deadline = displayedChannel(channel, true, receipt, 1100)!;
  assert.equal(deadline.eligible, false);
  assert.equal(deadline.state, 'stale');
  assert.equal(deadline.age_ns, '5000000000');
  assert.equal(channelObservation(deadline, 'trades'), 'Trades stale · last actual print 5 s ago');
  const stalled = displayedChannel(channel, true, receipt, 61_000)!;
  assert.equal(stalled.state, 'stale');
  assert.equal(stalled.eligible, false);
  assert.equal(stalled.age_ns, '64900000000');
  assert.equal(channel.age_ns, '4900000000');
  assert.equal(displayedChannel(channel, false, receipt, 61_000), channel);
  assert.equal(displayedChannel(channel, true, null, 61_000), channel);
  const degraded = { ...channel, state: 'degraded' as const, eligible: false };
  assert.equal(displayedChannel(degraded, true, receipt, 61_000)?.state, 'degraded');
  assert.equal(displayedChannel(degraded, true, receipt, 1001)?.eligible, false);
});

test('busy presentation keeps completed evidence distinct from first-print waiting and transport failure', () => {
  const unavailable: NonNullable<Frame['market_readiness']>[number]['trades'] = {
    state: 'unavailable', eligible: false, age_ns: null, last_observed_mono_ns: null, clock_id: null, reasons: [],
  };
  const healthReasons = ['owner_busy', 'last_completed_presentation'];
  for (const kind of ['book', 'trades'] as const) {
    const busy = channelPresentation(unavailable, kind, { healthReasons });
    assert.equal(busy.state, 'busy');
    assert.equal(busy.retained, true);
    assert.match(busy.summary, /busy.*retained/i);
    assert.match(busy.detail, /not freshly qualified/i);
    assert.doesNotMatch(busy.summary, /unobserved|unavailable|first/i);
    const disconnected = channelPresentation(unavailable, kind, { healthReasons, connected: false });
    assert.equal(disconnected.state, 'disconnected');
    assert.match(disconnected.summary, /transport/i);
    assert.match(disconnected.detail, /retained/i);
    assert.equal(disconnected.retained, true);
  }
  const waiting = channelPresentation({ ...unavailable, state: 'waiting' }, 'trades');
  assert.equal(waiting.state, 'waiting');
  assert.match(waiting.summary, /first trade/i);
  assert.doesNotMatch(waiting.summary, /busy|transport|printed history/i);
  const noView = channelPresentation(unavailable, 'trades', { healthReasons: ['owner_busy'] });
  assert.equal(noView.state, 'busy');
  assert.doesNotMatch(noView.summary, /retained|first trade/i);
  const missing = channelPresentation(unavailable, 'trades', { unavailable: true });
  assert.equal(missing.state, 'unavailable');
  assert.match(missing.summary, /unavailable/i);
  assert.doesNotMatch(missing.summary, /busy|retained/i);
  const retained = channelPresentation(unavailable, 'trades', { unavailable: true, healthReasons });
  assert.equal(retained.state, 'busy');
  assert.match(retained.summary, /presentation busy.*retained view/i);
  assert.doesNotMatch(retained.summary, /unavailable/i);
});

test('display budget authority overrides retained and busy readiness without relabeling ordinary or disconnected views', () => {
  const current: NonNullable<Frame['market_readiness']>[number]['book'] = {
    state: 'current', eligible: true, age_ns: '1000000000', last_observed_mono_ns: '100', clock_id: 'native', reasons: [],
  };
  const waiting = { ...current, state: 'waiting' as const, eligible: false, age_ns: null, last_observed_mono_ns: null };
  for (const kind of ['book', 'trades'] as const) {
    const name = kind === 'book' ? 'Book' : 'Trades';
    for (const channel of [current, waiting, undefined]) {
      for (const healthReasons of [[], ['owner_busy'], ['owner_busy', 'last_completed_presentation']]) {
        const presentation = channelPresentation(channel, kind, { budgetUnavailable: true, healthReasons });
        assert.equal(`${name} ${presentation.summary}`, `${name} unavailable · display budget`);
        assert.equal(presentation.state, 'unavailable');
        assert.equal(presentation.eligible, false);
        assert.equal(presentation.retained, true);
        assert.equal(presentation.detail, `${name} unavailable · display budget · current presentation not qualified${channel === current ? ` · last ${kind === 'trades' ? 'actual print' : 'book observation'} 1 s ago` : ''}`);
        assert.equal(channelPresentation(channel, kind, { healthReasons }).state,
          healthReasons.length ? 'busy' : channel?.state ?? 'not-checked');
      }
    }
    const busy = channelPresentation(current, kind, { healthReasons: ['owner_busy', 'last_completed_presentation'] });
    assert.equal(busy.eligible, false);
    const ordinary = channelPresentation(current, kind);
    assert.equal(ordinary.eligible, true);
    assert.equal(ordinary.detail, channelObservation(current, kind));
    assert.doesNotMatch(ordinary.summary, /display budget/);
    for (const healthReasons of [[], ['owner_busy', 'last_completed_presentation']]) {
      const disconnected = channelPresentation(current, kind, { connected: false, budgetUnavailable: true, healthReasons });
      assert.equal(disconnected.state, 'disconnected');
      assert.equal(disconnected.eligible, false);
      assert.equal(disconnected.summary, 'transport disconnected');
      assert.match(disconnected.detail, /transport disconnected/);
      assert.doesNotMatch(disconnected.detail, /display budget/);
    }
  }
  assert.equal(current.eligible, true);
});

test('presentation aging reports the last actual print without claiming displayed history or aging an independent book or replay', () => {
  const trades: NonNullable<Frame['market_readiness']>[number]['trades'] = {
    state: 'current', eligible: true, age_ns: '4900000000', last_observed_mono_ns: '100', clock_id: 'native', reasons: [],
  };
  const book = { ...trades, age_ns: '100000000' };
  assert.equal(channelPresentation(displayedChannel(trades, true, 1000, 1099), 'trades').retained, false);
  const aged = channelPresentation(displayedChannel(trades, true, 1000, 1100), 'trades');
  assert.equal(aged.state, 'stale');
  assert.equal(aged.retained, true);
  assert.match(aged.summary, /stale.*last actual print.*5 s ago/i);
  assert.doesNotMatch(aged.summary, /printed history|retained prints/i);
  assert.match(aged.detail, /last actual print/i);
  const unobserved = channelPresentation({ ...trades, state: 'stale', eligible: false, age_ns: null, last_observed_mono_ns: null }, 'trades');
  assert.equal(unobserved.state, 'stale');
  assert.doesNotMatch(unobserved.summary, /last actual print|printed history|retained prints/i);
  const independent = channelPresentation(displayedChannel(book, true, 1000, 1100), 'book');
  assert.equal(independent.state, 'current');
  assert.equal(independent.retained, false);
  assert.equal(channelPresentation(displayedChannel(trades, false, 1000, 61_000), 'trades').state, 'current');
  assert.equal(trades.eligible, true);
  assert.equal(trades.age_ns, '4900000000');
});

test('REST observations and peer-only depth remain truthful rather than inventing WS qualification or absence', () => {
  const channel: NonNullable<Frame['market_readiness']>[number]['book'] = {
    state: 'degraded', eligible: false, age_ns: '1200000000', last_observed_mono_ns: '100', clock_id: 'native', reasons: ['rest_snapshot_fallback'],
  };
  assert.equal(channelObservation(channel, 'book'), 'Book degraded · last degraded book observation 1 s ago');
  assert.equal(channelObservation({ ...channel, state: 'stale' }, 'book'), 'Book stale · last degraded book observation 1 s ago');
  assert.equal(channelObservation(channel, 'book', false), 'Book stale · transport disconnected · last degraded book observation 1 s ago');
  assert.equal(bookObservationDetails(null, { ...channel, state: 'current', eligible: true, reasons: [] }), 'Book mode / depth details unavailable in this view');
  assert.equal(bookObservationDetails(null, { ...channel, last_observed_mono_ns: null }), 'Book mode / depth not observed');
  assert.equal(bookObservationDetails(null, undefined), 'Book mode / depth details unavailable in this view');
});

test('independent tab pin intents merge latest storage and mounted tabs consume storage changes', t => {
  const storageDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  const windowDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'window');
  const storage = new Map<string, string>();
  const events = new EventTarget();
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  } });
  Object.defineProperty(globalThis, 'window', { configurable: true, value: events });
  t.after(() => {
    if (storageDescriptor) Object.defineProperty(globalThis, 'localStorage', storageDescriptor);
    else Reflect.deleteProperty(globalThis, 'localStorage');
    if (windowDescriptor) Object.defineProperty(globalThis, 'window', windowDescriptor);
    else Reflect.deleteProperty(globalThis, 'window');
  });
  const initial = loadMarketPins();
  assert.equal(updateMarketPin('exact:ETH', true, initial).persisted, true);
  assert.deepEqual(updateMarketPin('exact:SOL', true, initial).ids, [defaultMarketPin, 'exact:ETH', 'exact:SOL']);
  assert.deepEqual(updateMarketPin(defaultMarketPin, false, initial).ids, ['exact:ETH', 'exact:SOL']);
  let mountedPins = initial;
  const stop = observeMarketPins(ids => { mountedPins = ids; });
  t.after(stop);
  const notify = (key: string | null) => events.dispatchEvent(Object.assign(new Event('storage'), { key, storageArea: localStorage }));
  notify(marketPinsKey);
  assert.deepEqual(mountedPins, ['exact:ETH', 'exact:SOL']);
  saveMarketPins(['exact:BTC']);
  notify('limit-orderbook.workspace');
  assert.deepEqual(mountedPins, ['exact:ETH', 'exact:SOL']);
  notify(marketPinsKey);
  assert.deepEqual(mountedPins, ['exact:BTC']);
  storage.clear();
  notify(null);
  assert.deepEqual(mountedPins, [defaultMarketPin]);
  stop();
  saveMarketPins([]);
  notify(marketPinsKey);
  assert.deepEqual(mountedPins, [defaultMarketPin]);
});

type ObservationFrame = Parameters<MarketObservationMemory['observe']>[0] & {};
const observedChannel: NonNullable<Frame['market_readiness']>[number]['book'] = {
  state: 'current', eligible: true, age_ns: '1000000000', last_observed_mono_ns: '9007199254740993000', clock_id: 'native-book', reasons: [],
};
const waitingChannel = { ...observedChannel, state: 'waiting' as const, eligible: false, age_ns: null, last_observed_mono_ns: null };
function observationFrame(ids: string[], overrides: Partial<ObservationFrame> = {}): ObservationFrame {
  return {
    session_id: 'document-owner', generation: '1',
    source: { id: 'live-source', mode: 'live', label: 'Live', status: 'ready', synthetic: false, recording: false, duration_ns: null, streams: 2, reasons: [] },
    book: null,
    market_readiness: ids.map((instrument_id, index) => ({
      instrument_id, role: index === 0 ? 'primary' : 'comparison',
      book: observedChannel, trades: { ...observedChannel, clock_id: 'native-trades', last_observed_mono_ns: '9007199254740000000', age_ns: '63000000000', state: 'stale', eligible: false },
    })),
    ...overrides,
  };
}

test('removed comparisons and switched primaries retain independent historical book and actual print evidence', () => {
  const memory = new MarketObservationMemory();
  const ids = ['venue:spot:BTC/USD', 'peer:spot:BTC/USD'];
  const subscribed = observationFrame(ids);
  memory.observe(subscribed, 1000);
  // A later book-only update cannot turn the last print into a fresh trade.
  const bookOnly = observationFrame(ids, { market_readiness: subscribed.market_readiness!.map(row => ({
    ...row, book: { ...observedChannel, last_observed_mono_ns: '9007199254740994000' }, trades: waitingChannel,
  })) });
  memory.observe(bookOnly, 2000);
  const removed = observationFrame([ids[0]], { generation: '2' });
  memory.observe(removed, 3000);
  const comparison = memory.get(removed, ids[1])!;
  assert.equal(comparison.book?.observedMonoNs, '9007199254740994000');
  assert.equal(comparison.book?.receivedAt, 2000);
  assert.equal(comparison.trades?.observedMonoNs, '9007199254740000000');
  assert.equal(comparison.trades?.receivedAt, 1000);
  assert.equal(comparison.trades?.clockId, 'native-trades');
  assert.equal(comparison.trades?.ageNs, '63000000000');
  assert.equal(comparison.trades?.generation, '1');
  assert.equal('eligible' in comparison.trades!, false);
  assert.equal(retainedChannelObservation(comparison.trades, 'trades', 7000),
    'Trades · last actual print · 1 min ago at native measurement · browser elapsed 6 s since receipt · receive-monotonic reference 9007199254740000000 ns · clock native-trades · session document-owner · source live-source · generation 1 · historical only, not actionable');
  const switched = observationFrame(['another:spot:ETH/USD'], { generation: '3' });
  memory.observe(switched, 4000);
  assert.equal(memory.get(switched, ids[0])?.book?.generation, '2');
  assert.equal(memory.get(switched, ids[1]), comparison);
  assert.equal(channelObservation(waitingChannel, 'trades'), 'Trades waiting · waiting for first actual print');
  assert.equal(channelObservation(undefined, 'book'), 'Book · not checked this session');
});

test('never-seen pins and identical tickers cannot borrow observations or degraded book qualification', () => {
  const memory = new MarketObservationMemory();
  const frame = observationFrame(['venue:spot:BTC/USD']);
  memory.observe(frame, 1000);
  assert.equal(memory.get(frame, 'peer:spot:BTC/USD'), undefined);
  assert.equal(memory.get(frame, defaultMarketPin), undefined);
  assert.equal(retainedChannelObservation(undefined, 'book', 1000), 'Book · no retained qualified book observation');
  const degraded = observationFrame([], { market_readiness: [{
    instrument_id: 'peer:spot:BTC/USD', role: 'comparison',
    book: { ...observedChannel, state: 'degraded', eligible: false, reasons: ['rest_snapshot_fallback'] },
    trades: waitingChannel,
  }] });
  memory.observe(degraded, 2000);
  assert.equal(memory.get(degraded, 'peer:spot:BTC/USD'), undefined);
  // Losing qualification must not overwrite the last genuinely qualified book.
  memory.observe({ ...degraded, market_readiness: [{ ...degraded.market_readiness![0], instrument_id: 'venue:spot:BTC/USD' }] }, 3000);
  assert.equal(memory.get(frame, 'venue:spot:BTC/USD')?.book?.receivedAt, 1000);
});

test('passive evidence is document-, session- and source-local and never survives a non-live source', () => {
  const frame = observationFrame(['venue:spot:BTC/USD']);
  const id = frame.market_readiness![0].instrument_id;
  const memory = new MarketObservationMemory();
  memory.observe(frame, 1000);
  assert.equal(new MarketObservationMemory().get(frame, id), undefined);
  const source = { ...frame, source: { ...frame.source, id: 'other-source' }, market_readiness: [] };
  assert.equal(memory.get(source, id), undefined);
  memory.observe(source, 2000);
  memory.observe({ ...frame, market_readiness: [] }, 3000);
  assert.equal(memory.get(frame, id), undefined);
  memory.observe(frame, 4000);
  const owner = { ...frame, session_id: 'other-owner', market_readiness: [] };
  assert.equal(memory.get(owner, id), undefined);
  memory.observe(owner, 5000);
  assert.equal(memory.get(owner, id), undefined);
  memory.observe(frame, 6000);
  memory.observe({ ...frame, source: { ...frame.source, mode: 'replay' } }, 7000);
  assert.equal(memory.get(frame, id), undefined);
  memory.observe(frame, 8000);
  memory.observe(null, null);
  assert.equal(memory.get(frame, id), undefined);
});

test('passive history is bounded and missing measurement clocks remain explicitly unknown', () => {
  const memory = new MarketObservationMemory();
  const first = observationFrame(['exact:0']);
  memory.observe(first, null);
  for (let index = 1; index <= 100; index++) memory.observe(observationFrame([`exact:${index}`]), 1000);
  assert.equal(memory.get(first, 'exact:0'), undefined);
  const last = memory.get(first, 'exact:100')!;
  assert.ok(last.book);
  assert.equal(retainedChannelObservation({ ...last.book, ageNs: null, clockId: null, receivedAt: null }, 'book', 9000),
    'Book · last qualified book · age unknown at native measurement · browser elapsed unavailable · receive-monotonic reference 9007199254740993000 ns · clock unknown · session document-owner · source live-source · generation 1 · historical only, not actionable');
});
