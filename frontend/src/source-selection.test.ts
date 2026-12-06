import { test } from 'node:test';
import assert from 'node:assert/strict';
import { startupSource, validatePreferences } from './workspace.ts';
import type { Catalog, Instrument, Mode, Source } from './api.ts';
import { initialLiveInstrument, instrumentSelectionRefusal } from './instrument-metadata.ts';
import { displayCohort, exactDisplayCohort } from './orderflow/lib/config/instruments.ts';

const source = (id: string, mode: Mode): Source => ({ id, mode, label: id, status: 'ready', synthetic: mode === 'demo', recording: false, duration_ns: null, streams: 0, reasons: [] });
const catalog: Catalog = { version: '1', instruments: [], sources: [source('fixture', 'demo'), source('live', 'live'), source('capture', 'replay')], preferred_source_id: 'live' };
const saved = (mode: Mode, id: string, explicit?: boolean) => validatePreferences({ version: 1, source: { mode, id }, ...(explicit === undefined ? {} : { sourceExplicit: explicit }), instrument: 'exact/native', paused: true });

test('network server preference replaces legacy automatic demo without carrying a foreign instrument', () => {
  const preferences = saved('demo', 'fixture');
  assert.equal(preferences.sourceExplicit, false);
  const resolved = startupSource(catalog, preferences, '');
  assert.deepEqual(resolved.options, { mode: 'live', source_id: 'live' });
  assert.equal(preferences.paused, true);
});

test('explicit saved demo and legacy non-demo choices outrank server defaults', () => {
  for (const preferences of [saved('demo', 'fixture', true), saved('replay', 'capture'), saved('live', 'live')]) {
    assert.equal(preferences.sourceExplicit, true);
    const resolved = startupSource(catalog, preferences, '');
    assert.deepEqual(resolved.options, { mode: preferences.source!.mode, source_id: preferences.source!.id, instrument_id: 'exact/native' });
    assert.equal(resolved.notice, null);
    assert.equal(preferences.paused, true);
  }
});

test('URL source wins over saved explicit demo without carrying foreign instrument or session', () => {
  const resolved = startupSource(catalog, saved('demo', 'fixture', true), '?source=live');
  assert.deepEqual(resolved.options, { mode: 'live', source_id: 'live' });
});

test('offline default remains demo and explicit live or missing sources cannot fall back', () => {
  const offline: Catalog = { ...catalog, sources: [source('fixture', 'demo')], preferred_source_id: 'fixture' };
  assert.deepEqual(startupSource(offline, validatePreferences(null), '').options, { mode: 'demo', source_id: 'fixture' });
  for (const query of ['?source=live', '?source=missing', '?source=']) {
    assert.throws(() => startupSource(offline, saved('demo', 'fixture'), query), Error);
  }
  assert.throws(() => startupSource(offline, saved('live', 'live'), ''), Error);
});

test('unavailable live is retained for readiness error, never changed to ready demo', () => {
  const unavailable: Catalog = { ...catalog, sources: [source('fixture', 'demo'), { ...source('live', 'live'), status: 'unavailable', reasons: ['discovery failed'] }] };
  assert.deepEqual(startupSource(unavailable, saved('demo', 'fixture'), '').options, { mode: 'live', source_id: 'live' });
});

const primary: Instrument = {
  instrument_id: 'kraken:spot-v2:spot:BTC/USD', venue: 'kraken', api_family: 'spot-v2', native_symbol: 'BTC/USD',
  base: { asset_id: 'BTC', ticker: 'BTC', native_token_id: null },
  quote: { asset_id: 'USD', ticker: 'USD', native_token_id: null }, settlement: null,
  market_type: 'spot', tick_size: '0.1', lot_size: '0.00000001', quantity_unit: 'base',
  status: 'active', data_access: 'available', execution_access: 'unavailable',
  metadata_status: 'verified', metadata_version: '1',
};

test('restore retains the requested identity and explains each refusal without substituting the eligible seed', () => {
  const requestedId = 'kraken:spot-v2:spot:ETH/USD';
  const preferences = validatePreferences({ ...saved('live', 'live'), instrument: requestedId });
  const cases: [Partial<Instrument> | null, RegExp][] = [
    [null, /not listed/],
    [{ status: 'suspended' }, /listing status is suspended/],
    [{ status: 'delisted' }, /listing status is delisted/],
    [{ data_access: 'blocked' }, /blocked: the provider declined data access/],
    [{ data_access: 'unsupported' }, /unsupported:/],
    [{ data_access: 'unavailable' }, /data access is unavailable/],
  ];
  for (const [patch, expected] of cases) {
    const requested = patch ? { ...primary, instrument_id: requestedId, ...patch } : undefined;
    const instruments = requested ? [primary, requested] : [primary];
    const resolved = startupSource({ ...catalog, instruments }, preferences, '');
    assert.equal(resolved.options.instrument_id, requestedId);
    assert.equal(initialLiveInstrument(instruments), primary);
    const refusal = instrumentSelectionRefusal(requestedId, requested, resolved.options.mode);
    assert.ok(refusal?.includes(requestedId));
    assert.match(refusal!, expected);
    assert.match(refusal!, /Choose an eligible exact market explicitly/);
    assert.match(refusal!, /no other primary was selected/);
    // Recovery is an explicit eligible exact choice, not a change to the saved request.
    assert.equal(instrumentSelectionRefusal(primary.instrument_id, primary, 'live'), null);
    assert.equal(resolved.options.instrument_id, requestedId);
  }
});

test('streaming-only choices remain deliberate candidates and recorded suspended products remain replayable', () => {
  const streaming = { ...primary, status: 'unknown', data_access: 'unknown', metadata_status: 'streaming_only' as const };
  assert.equal(instrumentSelectionRefusal(streaming.instrument_id, streaming, 'live'), null);
  assert.equal(initialLiveInstrument([streaming]), undefined);
  const recorded = { ...primary, status: 'delisted', data_access: 'blocked' };
  assert.equal(instrumentSelectionRefusal(recorded.instrument_id, recorded, 'replay'), null);
  assert.equal(instrumentSelectionRefusal(recorded.instrument_id, recorded, 'demo'), null);
  assert.match(instrumentSelectionRefusal(recorded.instrument_id, undefined, 'replay')!, /not listed/);
});

test('live All membership follows current admitted exact products without replacing same-venue peers', () => {
  const usdt = { ...primary, instrument_id: 'coinbase:spot:spot:BTC-USDT', venue: 'coinbase',
    quote: { ...primary.quote, asset_id: 'USDT', ticker: 'USDT' } };
  const usd = { ...primary, instrument_id: 'coinbase:spot:spot:BTC-USD', venue: 'coinbase' };
  const unrelated = { ...primary, instrument_id: 'kraken:spot-v2:spot:ETH/USD',
    base: { ...primary.base, asset_id: 'ETH', ticker: 'ETH' } };
  const foreignQuote = { ...primary, instrument_id: 'kraken:spot-v2:spot:BTC/EUR',
    quote: { ...primary.quote, asset_id: 'EUR', ticker: 'EUR' } };
  assert.deepEqual(exactDisplayCohort([usdt], primary), [primary, usdt]);
  assert.deepEqual(exactDisplayCohort([usdt, usd, primary, usdt, unrelated, foreignQuote], primary), [primary, usdt, usd]);
  assert.deepEqual(exactDisplayCohort([usdt], primary), [primary, usdt]);
  assert.deepEqual(exactDisplayCohort([], primary), [primary]);
  // Existing recordings keep their historical one-per-venue display convention.
  assert.deepEqual(displayCohort([usdt, usd], primary), [primary, usd]);
});
