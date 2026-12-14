import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Instrument } from './api.ts';
import { buildUniverse, searchUniverse } from './market-universe.ts';

function instrument(id: string, patch: Partial<Instrument> = {}): Instrument {
  return {
    instrument_id: id, venue: 'kraken', api_family: 'spot-v2', native_symbol: 'BTC/USD',
    base: { asset_id: 'bitcoin', ticker: 'BTC', native_token_id: null },
    quote: { asset_id: 'fiat:USD', ticker: 'USD', native_token_id: null }, settlement: null,
    market_type: 'spot', tick_size: '0.1', lot_size: '0.00001', quantity_unit: 'base',
    status: 'active', data_access: 'available', execution_access: 'unsupported',
    metadata_status: 'verified', metadata_version: 'native-1', ...patch,
  };
}
const filters = {
  venue: '', quote: '', market: '', settlement: '', availability: '' as const,
  members: null, blocked: new Set<string>(),
};
const sort = { field: 'market', descending: false, values: new Map<string, string>() };

test('exact native identity wins without replacing, case-folding or mutating its item', () => {
  const exact = Object.freeze(instrument('hyperliquid:spot:spot:@107', {
    venue: 'hyperliquid', native_symbol: '@107',
    base: { asset_id: 'hyperliquid:token:107', ticker: 'HYPE', native_token_id: '107' },
  }));
  const lookalike = instrument('hyperliquid:spot:spot:@10-7', { ...exact, instrument_id: 'hyperliquid:spot:spot:@10-7', native_symbol: '@10-7' });
  const rows = Object.freeze(buildUniverse(Object.freeze([lookalike, exact])));
  const found = searchUniverse(rows, exact.instrument_id, filters, sort);
  assert.equal(found[0]!.item, exact);
  assert.equal(found[0]!.id, exact.instrument_id);
  assert.equal(found[0]!.item.native_symbol, '@107');
  assert.equal(searchUniverse(rows, '@107', filters, sort).find(row => row.id === exact.instrument_id)!.item, exact);
  assert.deepEqual(rows.map(row => row.id), [lookalike.instrument_id, exact.instrument_id]);
});

test('asset and native-symbol exact matches precede prefixes and substrings across browse groups', () => {
  const exact = instrument('z:spot:BTC', { native_symbol: 'XBT/USD' });
  const native = instrument('z:spot:ETH', { native_symbol: 'BTC', base: { asset_id: 'wrapped:btc', ticker: 'WBTC', native_token_id: null } });
  const prefix = instrument('a:spot:BTCDOM', { native_symbol: 'BTCDOM/USDT', base: { asset_id: 'dominance', ticker: 'BTCDOM', native_token_id: null } });
  const substring = instrument('a:spot:ABTC', { native_symbol: 'ABTC/USD', base: { asset_id: 'abtc', ticker: 'ABTC', native_token_id: null } });
  const rows = buildUniverse([substring, prefix, native, exact]);
  assert.deepEqual(searchUniverse(rows, 'BTC', filters, sort).map(row => row.id), [exact.instrument_id, native.instrument_id, prefix.instrument_id, substring.instrument_id]);
  assert.equal(searchUniverse(rows, 'bitcoin', filters, sort)[0]!.item, exact);
  assert.equal(searchUniverse(rows, native.instrument_id, filters, sort)[0]!.item, native);
});

test('separator-tolerant venue and product terms preserve @ indexes and mixed native symbols', () => {
  const pepe = instrument('hyperliquid:perp:perpetual:kPEPE', {
    venue: 'hyperliquid', api_family: 'perp', native_symbol: 'kPEPE', market_type: 'perpetual',
    base: { asset_id: 'hyperliquid:kPEPE', ticker: 'kPEPE', native_token_id: null },
    quote: { asset_id: 'circle:USDC', ticker: 'USDC', native_token_id: null },
  });
  const btc = instrument('binance-global:spot:spot:BTCUSDT', {
    venue: 'binance-global', native_symbol: 'BTCUSDT',
    quote: { asset_id: 'tether:USDT', ticker: 'USDT', native_token_id: null },
  });
  const rows = buildUniverse([pepe, btc]);
  for (const query of ['kpepe', 'Hyperliquid kPEPE perp', 'perpetual hyperliquid KPEPE']) {
    assert.deepEqual(searchUniverse(rows, query, filters, sort).map(row => row.item), [pepe]);
  }
  for (const query of ['BTC/USDT', 'btc-usdt', 'BTC_USDT', ' btc / usdt ', 'binance global btc/usdt spot']) {
    assert.deepEqual(searchUniverse(rows, query, filters, sort).map(row => row.item), [btc]);
  }
  assert.deepEqual(searchUniverse(rows, 'hyperliquid btc spot', filters, sort), []);
  assert.equal(pepe.native_symbol, 'kPEPE');
});

test('ticker fragments cannot match venue prefixes or partial native IDs', () => {
  const old = instrument('hyperliquid:spot:HYPE-shadow', {
    venue: 'hyperliquid', native_symbol: '@107',
    base: { asset_id: 'hl:107', ticker: 'OLD', native_token_id: '107' },
  });
  const hype = instrument('hyperliquid:spot:@17', {
    venue: 'hyperliquid', native_symbol: '@17',
    base: { asset_id: 'hl:17', ticker: 'HYPE', native_token_id: '17' },
  });
  const rows = buildUniverse([old, hype]);
  assert.deepEqual(searchUniverse(rows, 'HYPE', filters, sort).map(row => row.id), [hype.instrument_id]);
  assert.deepEqual(searchUniverse(rows, 'HYP', filters, sort).map(row => row.id), [hype.instrument_id]);
  assert.deepEqual(searchUniverse(rows, 'hyperliquid HYPE spot', filters, sort).map(row => row.id), [hype.instrument_id]);
  assert.deepEqual(searchUniverse(rows, 'hyperliquid:spot @107', filters, sort).map(row => row.id), [old.instrument_id]);
  assert.deepEqual(new Set(searchUniverse(rows, 'Hyperliquid', filters, sort).map(row => row.id)),
    new Set([old.instrument_id, hype.instrument_id]));
  assert.equal(searchUniverse(rows, old.instrument_id, filters, sort)[0]!.item, old);
});

test('namespaced asset identities match in full, never as ticker fragments', () => {
  const collateral = { asset_id: 'hyperliquid:hypercore:token:authored-usdc-collateral', ticker: 'USDC', native_token_id: null };
  const quote = { asset_id: 'circle:USDC', ticker: 'USDC', native_token_id: null };
  const hype = instrument('hyperliquid:perp:perpetual:HYPE', {
    venue: 'hyperliquid', api_family: 'perp', native_symbol: 'HYPE', market_type: 'perpetual',
    base: { asset_id: 'hyperliquid:hypercore:token:authored-hype', ticker: 'HYPE', native_token_id: null },
    quote, settlement: collateral,
  });
  const btc = instrument('hyperliquid:perp:perpetual:BTC', {
    ...hype, instrument_id: 'hyperliquid:perp:perpetual:BTC', native_symbol: 'BTC',
    base: { asset_id: 'hyperliquid:hypercore:token:authored-btc', ticker: 'BTC', native_token_id: null },
  });
  const unknown = instrument('other:spot:spot:@1', {
    venue: 'other', native_symbol: '@1',
    base: { asset_id: 'other:token:authored-HYPE-shadow', ticker: 'UNKNOWN', native_token_id: null },
    quote: { asset_id: 'other:token:authored-HYPE-quote', ticker: 'USDC', native_token_id: null },
  });
  const rows = buildUniverse([btc, unknown, hype]);
  for (const query of ['HYPE', 'HYP', 'hyperliquid HYPE perpetual']) {
    assert.deepEqual(searchUniverse(rows, query, filters, sort).map(row => row.id), [hype.instrument_id]);
  }
  assert.deepEqual(searchUniverse(rows, 'hyperliquid BTC perpetual', filters, sort).map(row => row.id), [btc.instrument_id]);
  for (const [assetId, item] of [
    [hype.base.asset_id, hype], [btc.base.asset_id, btc],
    [unknown.base.asset_id, unknown], [unknown.quote.asset_id, unknown],
  ] as const) {
    assert.deepEqual(searchUniverse(rows, assetId, filters, sort).map(row => row.id), [item.instrument_id]);
  }
  assert.deepEqual(new Set(searchUniverse(rows, collateral.asset_id, filters, sort).map(row => row.id)),
    new Set([hype.instrument_id, btc.instrument_id]));
  assert.deepEqual(new Set(searchUniverse(rows, quote.asset_id, filters, sort).map(row => row.id)),
    new Set([hype.instrument_id, btc.instrument_id]));
  assert.deepEqual(searchUniverse(rows, hype.instrument_id, filters, sort).map(row => row.id), [hype.instrument_id]);
  assert.deepEqual(searchUniverse(rows, 'authored', filters, sort), []);
});

test('availability uses selectable metadata and exact venue blocks without hiding discovery', () => {
  const items = [
    instrument('active'),
    instrument('candidate', { status: 'unknown', metadata_status: 'streaming_only', data_access: 'unknown' }),
    instrument('unknown-verified', { status: 'unknown' }),
    instrument('unsupported', { data_access: 'unsupported' }),
    instrument('unavailable', { data_access: 'unavailable' }),
    instrument('blocked', { data_access: 'blocked' }),
    instrument('suspended', { status: 'suspended' }),
    instrument('delisted', { status: 'delisted' }),
    instrument('other-venue', { venue: 'bybit' }),
  ];
  const rows = buildUniverse(items);
  const available = searchUniverse(rows, '', { ...filters, availability: 'available' }, sort);
  assert.deepEqual(available.map(row => row.id), ['active', 'candidate', 'other-venue']);
  assert.deepEqual(searchUniverse(rows, '', { ...filters, availability: 'available', blocked: new Set(['kraken']) }, sort).map(row => row.id), ['other-venue']);
  assert.deepEqual(searchUniverse(rows, '', { ...filters, availability: 'available', blocked: new Set(['active']) }, sort), available);
  assert.deepEqual(searchUniverse(rows, '', { ...filters, availability: 'unavailable', blocked: new Set(['kraken']) }, sort).map(row => row.id),
    ['active', 'blocked', 'candidate', 'delisted', 'suspended', 'unavailable', 'unknown-verified', 'unsupported']);
  assert.deepEqual(searchUniverse(rows, '', { ...filters, blocked: new Set(['kraken', 'bybit']) }, sort), rows);
});

test('quote, settlement, market, venue and membership filters use exact native identities', () => {
  const first = instrument('hl:hype', {
    venue: 'hyperliquid', market_type: 'perpetual',
    quote: { asset_id: 'circle:USDC', ticker: 'USDC', native_token_id: '0' },
    settlement: { asset_id: 'circle:USDC', ticker: 'USDC', native_token_id: '0' },
  });
  const second = instrument('other:hype', { ...first, instrument_id: 'other:hype',
    quote: { asset_id: 'bridged:USDC', ticker: 'USDC', native_token_id: '1' },
    settlement: { asset_id: 'bridged:USDC', ticker: 'USDC', native_token_id: '1' },
  });
  const rows = buildUniverse([second, first, instrument('spot')]);
  const chosen = { ...filters, venue: 'hyperliquid', market: 'perpetual', quote: 'circle:USDC', settlement: 'circle:USDC', members: new Set(['hl:hype', 'missing:native:id']) };
  assert.deepEqual(searchUniverse(rows, '', chosen, sort).map(row => row.item), [first]);
  assert.deepEqual(searchUniverse(rows, '', { ...chosen, quote: 'USDC' }, sort), []);
  assert.deepEqual(searchUniverse(rows, '', { ...chosen, settlement: 'USDC' }, sort), []);
  assert.deepEqual(searchUniverse(rows, '', { ...chosen, venue: 'Hyperliquid' }, sort), []);
  assert.deepEqual(searchUniverse(rows, '', { ...filters, members: new Set() }, sort), []);
});

test('rebuilding refreshed metadata updates search and eligibility without changing historical rows', () => {
  const old = Object.freeze(instrument('hyperliquid:spot:spot:@107', {
    venue: 'hyperliquid', native_symbol: '@107', status: 'suspended', metadata_version: 'old',
    base: { asset_id: 'hl:107', ticker: 'OLD', native_token_id: '107' },
  }));
  const before = buildUniverse([old]);
  const updated = Object.freeze({ ...old, status: 'active', metadata_version: 'new', base: { ...old.base, ticker: 'HYPE' } });
  const after = buildUniverse([updated]);
  assert.deepEqual(searchUniverse(before, 'HYPE', filters, sort), []);
  assert.deepEqual(searchUniverse(after, 'OLD', filters, sort), []);
  assert.equal(searchUniverse(after, 'HYPE', { ...filters, availability: 'available' }, sort)[0]!.item, updated);
  assert.deepEqual(searchUniverse(before, '', { ...filters, availability: 'available' }, sort), []);
  assert.equal(before[0]!.item, old);
  assert.equal(before[0]!.group, 'OLD');
  assert.equal(after[0]!.id, before[0]!.id);
});

test('browse ticker groups span venues but never collapse distinct economic cohorts', () => {
  const base = instrument('same:one');
  const patches: Partial<Instrument>[] = [
    { base: { asset_id: 'wrapped:bitcoin', ticker: 'BTC', native_token_id: null } },
    { quote: { asset_id: 'synthetic:USD', ticker: 'USD', native_token_id: null } },
    { market_type: 'perpetual' },
    { settlement: { asset_id: 'fiat:USD', ticker: 'USD', native_token_id: null } },
    { inverse: true }, { contract_multiplier: '1000' }, { contract_value_currency: 'fiat:USD' }, { quantity_unit: 'contracts' },
  ];
  const rows = buildUniverse([base, instrument('same:two', { venue: 'coinbase' }), ...patches.map((patch, index) => instrument(`distinct:${index}`, patch)),
    instrument('eth', { base: { asset_id: 'ethereum', ticker: 'ETH', native_token_id: null }, native_symbol: 'ETH/USD' })]);
  const one = rows.find(row => row.id === 'same:one')!;
  assert.equal(rows.find(row => row.id === 'same:two')!.cohort, one.cohort);
  assert.equal(new Set(rows.filter(row => row.id.startsWith('distinct:')).map(row => row.cohort)).size, patches.length);
  for (const row of rows.filter(row => row.id.startsWith('distinct:'))) assert.notEqual(row.cohort, one.cohort);
  const measured = { field: 'mid', descending: true, values: new Map(rows.map((row, index) => [row.id, String(index + 1)])) };
  const ordered = searchUniverse(rows, '', filters, measured);
  assert.deepEqual(ordered.map(row => row.group), [...Array<string>(10).fill('BTC'), 'ETH']);
  const cohorts = ordered.map(row => row.cohort);
  const reversed = searchUniverse(rows, '', filters, { ...measured, descending: false });
  const replaced = searchUniverse(rows, '', filters, { ...measured, values: new Map(rows.map((row, index) => [row.id, String(100 - index)])) });
  assert.deepEqual(reversed.map(row => row.cohort), cohorts);
  assert.deepEqual(replaced.map(row => row.cohort), cohorts);
  assert.deepEqual(ordered.filter(row => row.cohort === one.cohort).map(row => row.id), ['same:two', 'same:one']);
  assert.deepEqual(reversed.filter(row => row.cohort === one.cohort).map(row => row.id), ['same:one', 'same:two']);
  for (const cohort of new Set(cohorts)) {
    const indexes = cohorts.flatMap((value, index) => value === cohort ? [index] : []);
    assert.equal(indexes.at(-1)! - indexes[0]! + 1, indexes.length);
  }
});

test('frozen measured sorting is exact, directional, cohort-local and missing-last both ways', () => {
  const rows = Object.freeze(buildUniverse(['a', 'b', 'c', 'd', 'e'].map(id => instrument(id))));
  const values = new Map([['a', '9007199254740993.000000000000000002'], ['b', '9007199254740993.000000000000000001'], ['c', '0'], ['d', '-0.000000000000000001']]);
  const snapshot = [...values];
  assert.deepEqual(searchUniverse(rows, '', filters, { field: 'mid', descending: false, values }).map(row => row.id), ['d', 'c', 'b', 'a', 'e']);
  assert.deepEqual(searchUniverse(rows, '', filters, { field: 'mid', descending: true, values }).map(row => row.id), ['a', 'b', 'c', 'd', 'e']);
  assert.deepEqual(searchUniverse(rows, '', filters, { ...sort, descending: true }).map(row => row.id), ['e', 'd', 'c', 'b', 'a']);
  // A search request is still about identity, not the largest measured value.
  assert.equal(searchUniverse(rows, 'e', filters, { field: 'mid', descending: true, values })[0]!.id, 'e');
  assert.deepEqual(searchUniverse(rows, '', filters, { field: '', descending: false, values }).map(row => row.id), ['a', 'b', 'c', 'd', 'e']);
  assert.deepEqual(searchUniverse(rows, '', filters, { field: 'mid', descending: true, values: new Map() }).map(row => row.id), ['a', 'b', 'c', 'd', 'e']);
  assert.deepEqual([...values], snapshot);
  assert.deepEqual(rows.map(row => row.id), ['a', 'b', 'c', 'd', 'e']);
});

test('a ten-thousand-listing catalog remains fully discoverable and pageable by native identity', () => {
  const venues = ['kraken', 'coinbase', 'binance-global', 'hyperliquid', 'bybit'];
  const quotes = ['USD', 'USDT', 'USDC', 'EUR', 'BTC'];
  const assets = ['BTC', 'ETH', 'SOL', 'HYPE', 'kPEPE', ...Array.from({ length: 195 }, (_, index) => `TOKEN${index}`)];
  const items: Instrument[] = [];
  for (const [assetIndex, ticker] of assets.entries()) for (const venue of venues) for (const quote of quotes) for (const market of ['spot', 'perpetual']) {
    const native = venue === 'hyperliquid' && market === 'spot' ? `@${assetIndex * 5 + quotes.indexOf(quote)}` : `${ticker}/${quote}`;
    items.push(instrument(`${venue}:${market}:${native}`, {
      venue, native_symbol: native, api_family: market, market_type: market,
      base: { asset_id: `asset:${ticker}`, ticker, native_token_id: String(assetIndex) },
      quote: { asset_id: `asset:${quote}`, ticker: quote, native_token_id: null },
      settlement: market === 'perpetual' ? { asset_id: `asset:${quote}`, ticker: quote, native_token_id: null } : null,
      status: assetIndex % 17 === 0 ? 'suspended' : 'active', data_access: venue === 'bybit' ? 'unsupported' : 'available',
    }));
  }
  const rows = buildUniverse(items);
  const all = searchUniverse(rows, '', filters, sort);
  assert.equal(all.length, 10_000);
  const reached = new Set<string>();
  for (let offset = 0; offset < all.length; offset += 48) for (const row of all.slice(offset, offset + 48)) reached.add(row.id);
  assert.equal(reached.size, 10_000);
  assert.deepEqual(reached, new Set(items.map(item => item.instrument_id)));
  assert.equal(searchUniverse(rows, '', { ...filters, availability: 'available' }, sort).length, 7_520);
  assert.deepEqual(searchUniverse(rows, 'hyperliquid HYPE spot', { ...filters, quote: 'asset:USDC' }, sort).map(row => row.id), ['hyperliquid:spot:@17']);
  const selected = searchUniverse(rows, 'hyperliquid:spot:@17', filters, sort)[0]!;
  assert.equal(selected.item, items.find(item => item.instrument_id === 'hyperliquid:spot:@17'));
  assert.deepEqual(searchUniverse(rows, 'TOKEN194 bybit perpetual', { ...filters, quote: 'asset:EUR', availability: 'unavailable' }, sort).map(row => row.id), ['bybit:perpetual:TOKEN194/EUR']);
});
