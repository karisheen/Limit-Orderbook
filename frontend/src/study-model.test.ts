import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseStudy, studyAt, STUDY_END_MS, STUDY_REVISION, STUDY_START_MS } from './history/study-model.ts';

type MutableLevel = [price: string, size: string, count: number];
type MutableBook = [timeMs: number, block: string, bids: MutableLevel[], asks: MutableLevel[]];
type MutableTrade = [timeMs: number, side: string, price: string, size: string];
type MutableBar = [timeMs: number, open: string, high: string, low: string, close: string, volume: string];
interface MutableMarket {
  symbol: string;
  quote: string;
  candles: MutableBar[];
  books: MutableBook[];
  trades: MutableTrade[];
}
interface MutableStudy {
  revision: string;
  startMs: number;
  endMs: number;
  markets: MutableMarket[];
}
const minute = 60_000;
const pairs = [
  ['BTC', 'USDT'], ['ETH', 'USDT'], ['SOL', 'USDT'],
  ['HYPE', 'USDC'], ['AAVE', 'USDT'], ['PENDLE', 'USDT'],
];
const candleStart = Date.UTC(2026, 10, 17, 0, 40);
const lastCandle = Date.UTC(2026, 10, 17, 4, 9);

function source(): MutableStudy {
  return { revision: STUDY_REVISION, startMs: STUDY_START_MS, endMs: STUDY_END_MS,
    markets: pairs.map(([symbol, quote]) => ({ symbol, quote, candles: [], books: [], trades: [] })) };
}

function fixture() {
  const study = source();
  const btc = study.markets[0]!;
  btc.candles.push(
    [candleStart, '100.000000000000000001', '101', '99', '100.5', '0'],
    [lastCandle, '101', '102', '100', '101.5', '1.000000000000000001'],
  );
  btc.books.push(
    [STUDY_START_MS, '900719925474099312345',
      [['100.000000000000000001', '0.100000000000000001', 2], ['99', '0.2', 1]],
      [['100.000000000000000004', '0.000000000000000002', 1], ['101', '0.3', 3]]],
    [STUDY_START_MS + 120_000, '900719925474099312346', [['100', '1', 1]], [['101', '2', 1]]],
  );
  btc.trades.push(
    [STUDY_START_MS + 1_100, 'buy', '100.000000000000000001', '0.100000000000000001'],
    [STUDY_START_MS + 1_100, 'sell', '100.000000000000000001', '0.000000000000000002'],
    [STUDY_START_MS + 1_900, 'buy', '100.01', '0.000000000000000003'],
    [STUDY_START_MS + 120_000, 'sell', '100.02', '0.2'],
  );
  return study;
}

function parse(value: MutableStudy) { return parseStudy(JSON.stringify(value)); }

test('as-of selection cannot borrow an unclosed candle, future book, or crossed fill', () => {
  const market = parse(fixture()).markets[0]!;
  const before = studyAt(market, STUDY_START_MS + 1_099);
  assert.equal(before.candles.length, 1);
  assert.equal(before.candles[0]!.start_ns, (BigInt(candleStart) * 1_000_000n).toString());
  assert.equal(before.candles[0]!.end_ns, (BigInt(candleStart + minute) * 1_000_000n).toString());
  assert.equal(before.candles[0]!.closed, true);
  assert.equal(before.trades.length, 0);
  assert.deepEqual(before.flow, []);
  assert.equal(before.book?.[1], '900719925474099312345');
  const during = studyAt(market, STUDY_START_MS + 119_999);
  assert.equal(during.book, before.book);
  assert.equal(during.candles.length, 1);
  assert.equal(during.trades.length, 3);
  const later = studyAt(market, STUDY_START_MS + 120_000);
  assert.equal(later.book?.[1], '900719925474099312346');
  assert.equal(later.trades.length, 4);
  assert.equal(studyAt(market, lastCandle + minute - 1).candles.length, 1);
  const closed = studyAt(market, lastCandle + minute);
  assert.equal(closed.candles.length, 2);
  assert.equal(closed.candles[1]!.start_ns, (BigInt(lastCandle) * 1_000_000n).toString());
  assert.equal(closed.candles[1]!.volume, '1.000000000000000001');
});

test('exact midpoint, spread, sizes and UTC one-second signed flow retain source precision', () => {
  const market = parse(fixture()).markets[0]!;
  const first = studyAt(market, STUDY_START_MS + 1_100);
  assert.equal(first.mid, '100.0000000000000000025');
  assert.equal(first.spread, '0.000000000000000003');
  assert.equal(first.bidTotal, '0.300000000000000001');
  assert.equal(first.askTotal, '0.300000000000000002');
  assert.equal(first.trades.length, 2);
  assert.deepEqual(first.trades.map(row => row[1]), ['buy', 'sell']);
  assert.deepEqual(first.flow, [{ timeMs: STUDY_START_MS + 1_000,
    buy: '0.100000000000000001', sell: '0.000000000000000002',
    delta: '0.099999999999999999', cumulative: '0.099999999999999999' }]);
  const endOfSecond = studyAt(market, STUDY_START_MS + 1_900);
  assert.equal(endOfSecond.flow[0]!.delta, '0.100000000000000002');
  const gap = studyAt(market, STUDY_START_MS + 119_999);
  assert.equal(gap.flow.length, 1);
  assert.equal(gap.flow[0]!.timeMs, STUDY_START_MS + 1_000);
  const next = studyAt(market, STUDY_START_MS + 120_000);
  assert.equal(next.flow.length, 2);
  assert.deepEqual(next.flow[1], { timeMs: STUDY_START_MS + 120_000, buy: '0', sell: '0.2',
    delta: '-0.2', cumulative: '-0.099999999999999998' });
  assert.equal(next.mid, '100.5');
});

test('identity, pinned revision and native strings remain distinct and input-safe', () => {
  const study = parse(fixture());
  assert.deepEqual(study.markets.map(row => [row.symbol, row.quote]), pairs);
  const market = study.markets[0]!;
  const first = studyAt(market, STUDY_START_MS + 1_100);
  const again = studyAt(market, STUDY_START_MS + 1_150);
  assert.equal(first.trades, again.trades);
  assert.equal(first.flow, again.flow);
  assert.equal(first.candles, again.candles);
  assert.notEqual(first.trades[0], first.trades[1]);
  assert.equal(first.trades[0]![2], first.trades[1]![2]);
  assert.equal(first.book?.[1], '900719925474099312345');
  assert.equal(first.book, market.books[0]);
  assert.equal(Object.isFrozen(study.markets), true);
  assert.equal(Object.isFrozen(market.books[0]![2][0]), true);
  assert.equal(Object.isFrozen(first.trades), true);
  assert.equal(Object.isFrozen(first.flow), true);
  assert.equal(Object.isFrozen(first.candles[0]), true);
  assert.equal(market.candles[0]![1], '100.000000000000000001');
  const tampered = fixture();
  tampered.revision = '0'.repeat(40);
  assert.throws(() => parse(tampered), /pin/);
  const wrongScope = fixture();
  wrongScope.markets[3]!.quote = 'USDT';
  assert.throws(() => parse(wrongScope), /identity/);
});

test('sparse native samples are not interpolated, even when bars and books are absent', () => {
  const study = source();
  study.markets[0]!.trades.push([STUDY_START_MS + 240_000 - 1, 'sell', '1', '2']);
  const market = parse(study).markets[0]!;
  const before = studyAt(market, STUDY_START_MS + 239_998);
  assert.equal(before.book, null);
  assert.equal(before.mid, null);
  assert.equal(before.candles.length, 0);
  assert.deepEqual(before.flow, []);
  const last = studyAt(market, STUDY_START_MS + 239_999);
  assert.equal(last.flow.length, 1);
  assert.equal(last.flow[0]!.cumulative, '-2');
  assert.equal(last.flow[0]!.timeMs, STUDY_START_MS + 239_000);
});

test('invalid time bounds, decimals, ranges, ordering and non-book identities reject the whole extract', () => {
  const invalid: Array<[string, (study: MutableStudy) => void]> = [
    ['timestamp', study => { study.markets[0]!.trades[0]![0] = STUDY_END_MS + 1; }],
    ['timestamp', study => { study.markets[0]!.books[0]![0] = NaN; }],
    ['Unaligned', study => { study.markets[0]!.candles[0]![0] = candleStart + 1; }],
    ['timestamp', study => { study.markets[0]!.candles[1]![0] = lastCandle + minute; }],
    ['candle', study => { study.markets[0]!.candles[1]![0] = candleStart; }],
    ['OHLCV', study => { study.markets[0]!.candles[0]![2] = '99.5'; }],
    ['decimal', study => { study.markets[0]!.candles[0]![5] = '-0.1'; }],
    ['decimal', study => { study.markets[0]!.trades[0]![3] = '1e-3'; }],
    ['decimal', study => { study.markets[0]!.books[0]![2][0][0] = '0.00000000000000000000000000000000000000001'; }],
    ['quantity', study => { study.markets[0]!.books[0]![2][0][1] = '0'; }],
    ['ordered', study => { study.markets[0]!.books[0]![2][1][0] = '101'; }],
    ['book', study => { study.markets[0]!.books[0]![3][0][0] = '100.000000000000000001'; }],
    ['count', study => { study.markets[0]!.books[0]![2][0][2] = 0; }],
    ['levels', study => { study.markets[0]!.books[0]![3] = []; }],
    ['Regressing', study => { study.markets[0]!.trades[1]![0] = STUDY_START_MS; }],
    ['sample', study => { study.markets[0]!.books[1]![0] = STUDY_START_MS; }],
    ['side', study => { study.markets[0]!.trades[0]![1] = 'unknown'; }],
  ];
  for (const [message, corrupt] of invalid) {
    const study = fixture();
    corrupt(study);
    assert.throws(() => parse(study), new RegExp(message));
  }
  const extra = fixture() as MutableStudy & { privateAccount?: string };
  extra.privateAccount = 'should never be a study field';
  assert.throws(() => parse(extra), /fields/);
  assert.throws(() => studyAt(parse(fixture()).markets[0]!, STUDY_END_MS + 1), /timestamp/);
});
