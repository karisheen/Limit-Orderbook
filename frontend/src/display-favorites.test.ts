import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Instrument } from './api.ts';
import { createDisplayFavoritesStore, displayFavoriteLimit, displaySavedWatchesKey, parseSavedDisplayWatches, savedWatchRestoreReason } from './display-favorites.ts';

const btc = 'kraken:spot-v2:spot:BTC/USD';
const otherQuote = 'kraken:spot-v2:spot:BTC/USDT';
const hype = 'hyperliquid:info:perpetual:HYPE';
const spotHype = 'hyperliquid:info:spot:@107';
const missing = 'retired:native:spot:EXACT/USD';

function memoryStorage(initial?: string) {
  const values = new Map<string, string>([['limit-orderbook.workspace', 'ordinary settings']]);
  if (initial !== undefined) values.set(displaySavedWatchesKey, initial);
  const writes: string[] = [];
  let denied = false;
  return {
    values, writes,
    deny(value: boolean) { denied = value; },
    getItem(key: string) { if (denied) throw new Error('storage denied'); return values.get(key) ?? null; },
    setItem(key: string, value: string) {
      if (denied) throw new Error('quota');
      writes.push(key); values.set(key, value);
    },
    removeItem(key: string) {
      if (denied) throw new Error('storage denied');
      writes.push(key); values.delete(key);
    },
  };
}

function instrument(id: string, patch: Partial<Instrument> = {}): Instrument {
  return { instrument_id: id, venue: 'kraken', api_family: 'spot-v2', native_symbol: 'BTC/USD',
    base: { asset_id: 'bitcoin', ticker: 'BTC', native_token_id: null },
    quote: { asset_id: 'usd', ticker: 'USD', native_token_id: null }, settlement: null,
    market_type: 'spot', tick_size: '0.1', lot_size: '0.00001', quantity_unit: 'base',
    status: 'active', data_access: 'available', execution_access: 'unsupported',
    metadata_status: 'verified', metadata_version: 'native-v1', ...patch };
}

const record = (favorites: string[], monitored: string[]) => JSON.stringify({ version: 1, favorites, monitored });

test('saved lists preserve exact native identity and monitored ordering without source or observations', () => {
  const ids = [spotHype, btc, otherQuote, hype];
  assert.deepEqual(parseSavedDisplayWatches(record([missing, otherQuote], ids)),
    { version: 1, favorites: [missing, otherQuote], monitored: ids });
  assert.deepEqual(parseSavedDisplayWatches(record([], [])), { version: 1, favorites: [], monitored: [] });
});

test('corrupt records, extra fields, duplicate IDs, versions and bounds reject the entire saved list', () => {
  const invalid: unknown[] = [null, [], {}, { version: 2, favorites: [], monitored: [] },
    { version: 1, favorites: [], monitored: [], source: 'hidden-source' },
    { version: 1, favorites: [], monitored: [], price: '123' },
    { version: 1, favorites: [], monitored: [], saved_at: 1 },
    { version: 1, favorites: [btc, btc], monitored: [] },
    { version: 1, favorites: [], monitored: [btc, btc] },
    { version: 1, favorites: [null], monitored: [] },
    { version: 1, favorites: [], monitored: 'not-an-array' },
    { version: 1, favorites: [], monitored: Array.from({ length: 49 }, (_, index) => `venue:api:spot:${index}`) },
    { version: 1, favorites: Array.from({ length: displayFavoriteLimit + 1 }, (_, index) => `venue:api:spot:${index}`), monitored: [] },
  ];
  for (const id of ['', ' padded ', 'native\nID', 'native\u0000ID', 'x'.repeat(513)]) {
    invalid.push({ version: 1, favorites: [id], monitored: [] });
    invalid.push({ version: 1, favorites: [], monitored: [id] });
  }
  for (const value of invalid) assert.equal(parseSavedDisplayWatches(JSON.stringify(value)), null);
  assert.equal(parseSavedDisplayWatches('{broken'), null);
  assert.equal(parseSavedDisplayWatches(' '.repeat(200_001)), null);
});

test('loading and toggling remembered stars remain passive; only explicit Save captures monitored IDs', () => {
  const storage = memoryStorage(record([missing], [btc, hype]));
  const store = createDisplayFavoritesStore(() => storage);
  assert.deepEqual(store.getSnapshot().ids, [missing]);
  store.toggle(otherQuote);
  store.toggle(missing);
  assert.deepEqual(store.getSnapshot().ids, [otherQuote]);
  assert.deepEqual(storage.writes, []);
  assert.deepEqual(store.getSnapshot().saved?.monitored, [btc, hype]);
  const ordered = [spotHype, hype, btc];
  assert.equal(store.save(ordered), true);
  ordered.reverse();
  assert.deepEqual(JSON.parse(storage.values.get(displaySavedWatchesKey)!),
    { version: 1, favorites: [otherQuote], monitored: [spotHype, hype, btc] });
  assert.deepEqual(storage.writes, [displaySavedWatchesKey]);
  assert.equal(storage.values.get('limit-orderbook.workspace'), 'ordinary settings');
  store.toggle(btc);
  const reloaded = createDisplayFavoritesStore(() => storage);
  assert.deepEqual(reloaded.getSnapshot().ids, [otherQuote]);
  assert.deepEqual(reloaded.getSnapshot().saved?.monitored, [spotHype, hype, btc]);
  assert.deepEqual(storage.writes, [displaySavedWatchesKey]);
});

test('star capacity refuses additions but always permits removing an absent catalog identity', () => {
  const ids = Array.from({ length: displayFavoriteLimit }, (_, index) => `retired:api:spot:${index}`);
  const storage = memoryStorage(record(ids, []));
  const store = createDisplayFavoritesStore(() => storage);
  store.toggle(btc);
  assert.deepEqual(store.getSnapshot().ids, ids);
  assert.match(store.getSnapshot().error ?? '', /at most 256/);
  store.toggle(ids[0]!);
  store.toggle(btc);
  assert.deepEqual(store.getSnapshot().ids, [...ids.slice(1), btc]);
  assert.deepEqual(storage.writes, []);
});

test('invalid and sparse explicit saves leave the previously saved list untouched', () => {
  const original = record([otherQuote], [btc]);
  const storage = memoryStorage(original);
  const store = createDisplayFavoritesStore(() => storage);
  assert.equal(store.save([btc, btc]), false);
  assert.equal(store.save(new Array<string>(1)), false);
  assert.equal(store.save(Array.from({ length: 49 }, (_, index) => `venue:api:spot:${index}`)), false);
  assert.equal(storage.values.get(displaySavedWatchesKey), original);
  assert.deepEqual(store.getSnapshot().saved?.monitored, [btc]);
  assert.deepEqual(storage.writes, []);
});

test('quota and denied storage failures are visible without replacing a previous save or passive stars', () => {
  const original = record([missing], [btc]);
  const storage = memoryStorage(original);
  const store = createDisplayFavoritesStore(() => storage);
  store.toggle(otherQuote);
  storage.deny(true);
  assert.equal(store.save([hype]), false);
  assert.match(store.getSnapshot().error ?? '', /Could not save/);
  assert.deepEqual(store.getSnapshot().ids, [missing, otherQuote]);
  assert.deepEqual(store.getSnapshot().saved?.monitored, [btc]);
  assert.equal(store.forget(), false);
  assert.match(store.getSnapshot().error ?? '', /Could not forget/);
  assert.equal(storage.values.get(displaySavedWatchesKey), original);
  const deniedStore = createDisplayFavoritesStore(() => storage);
  assert.match(deniedStore.getSnapshot().error ?? '', /storage is unavailable/);
  deniedStore.toggle(hype);
  assert.deepEqual(deniedStore.getSnapshot().ids, [hype]);
  assert.deepEqual(storage.writes, []);
});

test('corrupted storage is not automatically rewritten or deleted and explicit Forget preserves current stars', () => {
  const storage = memoryStorage('{broken');
  const store = createDisplayFavoritesStore(() => storage);
  assert.equal(store.getSnapshot().saved, null);
  assert.match(store.getSnapshot().error ?? '', /invalid/);
  store.toggle(missing);
  assert.equal(storage.values.get(displaySavedWatchesKey), '{broken');
  assert.deepEqual(storage.writes, []);
  assert.equal(store.forget(), true);
  assert.deepEqual(store.getSnapshot().ids, [missing]);
  assert.equal(store.getSnapshot().saved, null);
  assert.equal(storage.values.has(displaySavedWatchesKey), false);
  assert.equal(storage.values.get('limit-orderbook.workspace'), 'ordinary settings');
  assert.deepEqual(storage.writes, [displaySavedWatchesKey]);
});

test('mounted consumers share star intents without stale snapshots and unsubscribe cleanly', () => {
  const storage = memoryStorage();
  const store = createDisplayFavoritesStore(() => storage);
  const seen: string[][] = [];
  const unsubscribe = store.subscribe(() => seen.push([...store.getSnapshot().ids]));
  store.toggle(btc);
  store.toggle(hype);
  store.toggle(btc);
  unsubscribe();
  store.toggle(otherQuote);
  assert.deepEqual(seen, [[btc], [btc, hype], [hype]]);
  assert.deepEqual(store.getSnapshot().ids, [hype, otherQuote]);
  assert.deepEqual(storage.writes, []);
});

test('restore validation refuses the whole list for missing, foreign, suspended or unverified exact IDs', () => {
  const good = instrument(btc);
  assert.equal(savedWatchRestoreReason([btc], [good]), null);
  assert.equal(savedWatchRestoreReason([], []), null);
  assert.match(savedWatchRestoreReason([btc, otherQuote], [good]) ?? '', /BTC\/USDT.*No markets were requested/);
  assert.match(savedWatchRestoreReason([btc], [instrument(otherQuote)]) ?? '', /another source/);
  for (const patch of [
    { status: 'suspended' }, { metadata_status: 'streaming_only' as const }, { metadata_version: '' },
    { data_access: 'blocked' }, { data_access: 'unsupported' }, { data_access: 'unavailable' },
  ]) assert.match(savedWatchRestoreReason([btc, hype], [good, instrument(hype, patch)]) ?? '', /HYPE.*No markets were requested/);
  assert.match(savedWatchRestoreReason([btc, btc], [good]) ?? '', /invalid/);
});
