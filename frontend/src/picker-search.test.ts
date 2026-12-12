import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createPickerModel, nextPickerIndex, pickerResultWindow, PICKER_WINDOW_SIZE, searchPickerGroups } from './picker-search.ts';

const catalog = [
  { value: 'coinbase:BTC-USD', label: 'BTC/USD', sub: 'Bitcoin · Coinbase', keywords: 'BTC-USD coinbase', group: 'USD · Spot' },
  { value: 'kraken:ETH/USD', label: 'ETH/USD', sub: 'Ethereum · Kraken', keywords: 'XETHZUSD kraken', group: 'USD · Spot' },
  { value: 'binance:BTCUSDT', label: 'BTC/USDT', sub: 'Bitcoin · Binance', keywords: 'BTCUSDT binance', group: 'USDT · Spot' },
  { value: 'bybit:ETHUSDT', label: 'ETH/USDT', sub: 'Ethereum · Bybit', keywords: 'ETHUSDT bybit', group: 'USDT · Spot', disabled: true },
];

test('separator and case variants find the same native symbol without rewriting identity', () => {
  for (const query of ['BTCUSDT', 'btc/usdt', 'btc-usdt', 'BTC_USDT', ' btc / usdt ']) {
    const groups = searchPickerGroups(catalog, query);
    assert.equal(groups.length, 1);
    assert.equal(groups[0].label, 'USDT · Spot');
    assert.deepEqual(groups[0].options, [catalog[2]]);
    assert.equal(groups[0].options[0], catalog[2]);
  }
});

test('venue and native symbol metadata combine with symbol terms', () => {
  assert.deepEqual(searchPickerGroups(catalog, 'coinbase btc').flatMap(group => group.options), [catalog[0]]);
  assert.deepEqual(searchPickerGroups(catalog, 'XETHZUSD').flatMap(group => group.options), [catalog[1]]);
  assert.deepEqual(searchPickerGroups(catalog, 'BTC bybit'), []);
  assert.deepEqual(searchPickerGroups(catalog, 'AAPL'), []);
});

test('exact symbol precedes prefix matches while quote groups retain contiguous keyboard indexes', () => {
  const groups = searchPickerGroups([catalog[2], catalog[0], catalog[1]], 'btcusd');
  assert.deepEqual(groups.map(group => [group.label, group.start]), [['USD · Spot', 0], ['USDT · Spot', 1]]);
  assert.deepEqual(groups.flatMap(group => group.options.map(option => option.value)), [catalog[0].value, catalog[2].value]);
});

test('empty search groups the native catalog stably and preserves disabled availability', () => {
  const groups = searchPickerGroups([catalog[0], catalog[2], catalog[1], catalog[3]], '  ');
  assert.deepEqual(groups.map(group => [group.label, group.start]), [['USD · Spot', 0], ['USDT · Spot', 2]]);
  assert.deepEqual(groups.flatMap(group => group.options), catalog);
  assert.equal(groups[1].options[1].disabled, true);
  assert.deepEqual(searchPickerGroups(catalog, 'ethusdt')[0].options, [catalog[3]]);
  assert.deepEqual(searchPickerGroups([], 'btc'), []);
});

test('ungrouped pickers retain their option order and original objects', () => {
  const options = [{ label: 'Indicative aggregate', value: 'all-spot' }, { label: 'Coinbase', value: 'coinbase' }];
  assert.deepEqual(searchPickerGroups(options, ''), [{ label: '', start: 0, options }]);
  assert.equal(searchPickerGroups(options, 'coinbase')[0].options[0], options[1]);
});

type NativeOption = { value: string; label: string; sub: string; keywords: string; group: string; disabled: boolean };
const generated = Array.from({ length: 257 }, (_, index): NativeOption => ({
  value: `venue${index % 4}:native-${index}`,
  label: index % 11 === 0 ? 'ASSET/USD' : `ASSET${index % 23}/USD`,
  sub: `Venue ${index % 4}`,
  keywords: `native-${index} sector${index % 5}`,
  group: `Quote ${index % 7}`,
  disabled: index % 17 < 6 || (index >= 56 && index <= 123),
}));

// Independent legacy ordering oracle: ranking first, then stable group coalescing.
function referenceSearch(options: NativeOption[], query: string) {
  const normalize = (value: string) => value.toLowerCase().replace(/[\s/_:.-]+/g, '');
  const compact = normalize(query);
  const terms = query.toLowerCase().split(/\s+/).map(normalize).filter(Boolean);
  const ranked = options.filter(option => {
    const fields = [option.label, option.sub, option.keywords, option.group].map(normalize);
    return !compact || fields.some(field => field.includes(compact)) || terms.every(term => fields.some(field => field.includes(term)));
  }).sort((a, b) => {
    const rank = (option: NativeOption) => compact && normalize(option.label) === compact ? 0 : compact && normalize(option.label).startsWith(compact) ? 1 : 2;
    return rank(a) - rank(b);
  });
  const labels = [...new Set(ranked.map(option => option.group))];
  return labels.flatMap(label => ranked.filter(option => option.group === label));
}

test('generated searches preserve legacy rank/group order and every native result is reachable by paging', () => {
  for (const query of ['', '  ', ' / ', 'ASSET/USD', 'asset1', 'asset venue 2', 'sector3', 'native-256', 'no-match']) {
    const model = createPickerModel(generated, query, generated[240].value);
    const expected = referenceSearch(generated, query);
    assert.deepEqual(model.options, expected, query);
    const first = pickerResultWindow(model.groups, 0);
    const visited: NativeOption[] = [];
    for (let page = 0; page < first.pages; page++) {
      const window = pickerResultWindow(model.groups, page);
      assert.equal(window.total, expected.length);
      assert.equal(window.start, page * PICKER_WINDOW_SIZE);
      const mounted = window.groups.flatMap(group => group.options);
      assert.ok(mounted.length <= PICKER_WINDOW_SIZE);
      assert.equal(mounted.length, window.end - window.start);
      let index = window.start;
      for (const group of window.groups) {
        assert.equal(group.start, index);
        for (const option of group.options) {
          assert.equal(option, expected[index++]);
          visited.push(option);
        }
      }
    }
    assert.deepEqual(visited, expected);
    assert.equal(pickerResultWindow(model.groups, -1).page, 0);
    assert.equal(pickerResultWindow(model.groups, first.pages + 10).page, Math.max(0, first.pages - 1));
  }
});

test('generated keyboard navigation skips disabled spans and always reveals a mounted native result', () => {
  for (const query of ['', 'asset1', 'sector3', 'asset venue 2', 'no-match']) {
    const model = createPickerModel(generated, query, 'missing');
    const enabled = model.options.flatMap((option, index) => option.disabled ? [] : [index]);
    for (let active = -1; active < model.options.length; active++) {
      for (const key of ['Home', 'End', 'ArrowDown', 'ArrowUp'] as const) {
        const expected = key === 'Home' ? enabled[0] : key === 'End' ? enabled.at(-1)
          : key === 'ArrowDown' ? enabled.find(index => index > active) ?? enabled[0]
          : active < 0 ? enabled.at(-1) : enabled.filter(index => index < active).at(-1) ?? enabled.at(-1);
        const next = nextPickerIndex(model.options, active, key);
        assert.equal(next, expected ?? -1, `${query}: ${active} ${key}`);
        if (next < 0) continue;
        const window = pickerResultWindow(model.groups, Math.floor(next / PICKER_WINDOW_SIZE));
        assert.ok(next >= window.start && next < window.end);
        const group = window.groups.find(group => next >= group.start && next < group.start + group.options.length)!;
        assert.equal(group.options[next - group.start], model.options[next]);
        assert.equal(model.options[next].disabled, false);
      }
    }
  }
});

test('query changes, unavailable selections and empty or disabled pages have reachable active state', () => {
  const options = Array.from({ length: 185 }, (_, index) => ({
    value: `native:${index}`, label: `Asset ${index}`, keywords: index % 2 ? 'odd' : 'even',
    disabled: index === 0 || (index >= 60 && index < 120),
  }));
  const selected = createPickerModel(options, '', 'native:184');
  assert.equal(selected.active, 184);
  assert.equal(pickerResultWindow(selected.groups, Math.floor(selected.active / PICKER_WINDOW_SIZE)).start, 180);
  assert.equal(createPickerModel(options, 'even', 'native:184').active, 1);
  assert.equal(createPickerModel(options, '', 'native:0').active, 1);
  assert.equal(createPickerModel(options, 'absent', 'native:184').active, -1);
  assert.equal(nextPickerIndex(options, 59, 'ArrowDown'), 120);
  assert.equal(nextPickerIndex(options, 120, 'ArrowUp'), 59);
  assert.equal(nextPickerIndex(options, 184, 'ArrowDown'), 1);
  assert.equal(nextPickerIndex(options, 1, 'ArrowUp'), 184);
  for (let page = 0; page < 4; page++) {
    const window = pickerResultWindow(selected.groups, page);
    const expected = options.findIndex((option, index) => index >= window.start && index < window.end && !option.disabled);
    assert.equal(nextPickerIndex(options, -1, 'Home', window.start, window.end), expected);
  }
  const unavailable = options.map(option => ({ ...option, disabled: true }));
  assert.equal(createPickerModel(unavailable, '', 'native:184').active, -1);
  for (const key of ['Home', 'End', 'ArrowDown', 'ArrowUp'] as const) {
    assert.equal(nextPickerIndex(unavailable, -1, key), -1);
    assert.equal(nextPickerIndex([], -1, key), -1);
  }
});

test('small pickers retain selection, ordering, wrapping and their complete result list', () => {
  const model = createPickerModel(catalog, '', catalog[2].value);
  const window = pickerResultWindow(model.groups, 0);
  assert.equal(model.active, 2);
  assert.equal(window.pages, 1);
  assert.deepEqual(window.groups.flatMap(group => group.options), catalog);
  assert.equal(nextPickerIndex(model.options, 2, 'ArrowDown'), 0);
  assert.equal(nextPickerIndex(model.options, 0, 'ArrowUp'), 2);
  assert.equal(nextPickerIndex(model.options, 1, 'Home'), 0);
  assert.equal(nextPickerIndex(model.options, 1, 'End'), 2);
  assert.equal(createPickerModel(catalog, 'ethusdt', catalog[0].value).active, -1);
});
