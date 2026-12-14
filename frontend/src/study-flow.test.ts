import { test } from 'node:test';
import assert from 'node:assert/strict';
import { groupFlow } from './history/flow-bins.ts';
import { STUDY_START_MS, studyAt } from './history/study-model.ts';
import type { StudyMarket } from './history/study-model.ts';

const origin = STUDY_START_MS;

test('5s crossed-flow bins preserve exact side totals and omit empty intervals', () => {
  const market: StudyMarket = { symbol: 'BTC', quote: 'USDT', candles: [], books: [], trades: [
    [origin + 100, 'buy', '100', '9007199254740993.000000000000000001'],
    [origin + 1200, 'sell', '100', '0.000000000000000002'],
    [origin + 4900, 'buy', '100', '1.3'],
    [origin + 5200, 'sell', '100', '2.4'],
    [origin + 21_000, 'buy', '100', '0.25'],
  ] };
  const view = studyAt(market, origin + 21_000);
  assert.equal(groupFlow(view.flow, 1), view.flow);
  const grouped = groupFlow(view.flow, 5);
  assert.deepEqual(grouped.map(point => point.timeMs), [origin, origin + 5000, origin + 20_000]);
  assert.deepEqual(grouped.map(point => [point.buy, point.sell, point.delta, point.cumulative]), [
    ['9007199254740994.300000000000000001', '0.000000000000000002', '9007199254740994.299999999999999999', '9007199254740994.299999999999999999'],
    ['0', '2.4', '-2.4', '9007199254740991.899999999999999999'],
    ['0.25', '0', '0.25', '9007199254740992.149999999999999999'],
  ]);
});

test('a partial cursor never borrows a later crossed fill from the same 5s bin', () => {
  const market: StudyMarket = { symbol: 'HYPE', quote: 'USDC', candles: [], books: [], trades: [
    [origin + 1200, 'buy', '70', '0.000000000000000001'],
    [origin + 1300, 'sell', '70', '8'],
    [origin + 4700, 'buy', '70', '9'],
  ] };
  const before = groupFlow(studyAt(market, origin + 1200).flow, 5);
  assert.deepEqual(before.map(point => [point.timeMs, point.buy, point.sell, point.cumulative]),
    [[origin, '0.000000000000000001', '0', '0.000000000000000001']]);
  const at = groupFlow(studyAt(market, origin + 1300).flow, 5);
  assert.deepEqual(at.map(point => [point.timeMs, point.buy, point.sell, point.cumulative]),
    [[origin, '0.000000000000000001', '8', '-7.999999999999999999']]);
  assert.equal(groupFlow(studyAt(market, origin + 4699).flow, 5)[0]!.cumulative, at[0]!.cumulative);
  assert.equal(groupFlow(studyAt(market, origin + 4700).flow, 5)[0]!.cumulative, '1.000000000000000001');
});
