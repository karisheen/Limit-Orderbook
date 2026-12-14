import type { PriceCandle } from '../candle-model';

export type StudyLevel = readonly [price: string, size: string, n: number];
export type StudyBook = readonly [timeMs: number, blockNumberText: string, bids: readonly StudyLevel[], asks: readonly StudyLevel[]];
export type StudyTrade = readonly [timeMs: number, side: 'buy' | 'sell', price: string, size: string];
export type StudyBar = readonly [timeMs: number, open: string, high: string, low: string, close: string, volume: string];
export interface StudyMarket {
  readonly symbol: string;
  readonly quote: string;
  readonly candles: readonly StudyBar[];
  readonly books: readonly StudyBook[];
  readonly trades: readonly StudyTrade[];
}
export interface Study {
  readonly revision: string;
  readonly startMs: number;
  readonly endMs: number;
  readonly markets: readonly StudyMarket[];
}
export interface StudyFlowPoint {
  readonly timeMs: number;
  readonly delta: string;
  readonly cumulative: string;
  readonly buy: string;
  readonly sell: string;
}
export interface StudyView {
  readonly market: StudyMarket;
  readonly atMs: number;
  readonly candles: readonly PriceCandle[];
  readonly book: StudyBook | null;
  readonly trades: readonly StudyTrade[];
  readonly flow: readonly StudyFlowPoint[];
  readonly mid: string | null;
  readonly spread: string | null;
  readonly bidTotal: string | null;
  readonly askTotal: string | null;
}

export const STUDY_REVISION = '6b40203b4363771c26d4b1ecfda7dca92263e3d4';
export const STUDY_START_MS = Date.UTC(2026, 10, 17, 4, 6);
export const STUDY_END_MS = Date.UTC(2026, 10, 17, 4, 10, 30);
const CANDLE_START_MS = Date.UTC(2026, 10, 17, 0, 40);
const CANDLE_END_MS = Date.UTC(2026, 10, 17, 4, 10);
const MINUTE_MS = 60_000;
const SECOND_MS = 1_000;
const PLACES = 40;
const SCALE = 10n ** BigInt(PLACES);
const MARKET_PAIRS = [
  ['BTC', 'USDT'], ['ETH', 'USDT'], ['SOL', 'USDT'],
  ['HYPE', 'USDC'], ['AAVE', 'USDT'], ['PENDLE', 'USDT'],
] as const;
const EMPTY_BARS: readonly PriceCandle[] = Object.freeze([]);
const EMPTY_TRADES: readonly StudyTrade[] = Object.freeze([]);
const EMPTY_FLOW: readonly StudyFlowPoint[] = Object.freeze([]);

function record(value: unknown, keys: readonly string[]): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new TypeError('Invalid study object.');
  const row = value as Record<string, unknown>;
  if (Object.keys(row).length !== keys.length || keys.some(key => !Object.hasOwn(row, key))) {
    throw new TypeError('Unexpected or missing study fields.');
  }
  return row;
}

function tuple(value: unknown, length: number): unknown[] {
  if (!Array.isArray(value) || value.length !== length) throw new TypeError('Invalid study tuple.');
  return value;
}

function array(value: unknown): unknown[] {
  if (!Array.isArray(value)) throw new TypeError('Expected study samples.');
  return value;
}

function timestamp(value: unknown, lower: number, upper: number): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < lower || value > upper) {
    throw new TypeError('Study timestamp outside source coverage.');
  }
  return value;
}

// The bound prevents untrusted JSON from creating unbounded BigInts or powers of ten.
// Decimal arithmetic below never passes economic values through binary floating point.
function decimal(value: unknown, positive: boolean): bigint {
  if (typeof value !== 'string') throw new TypeError('Expected an exact fixed-point decimal string.');
  const match = /^(0|[1-9]\d{0,63})(?:\.(\d{1,40}))?$/.exec(value);
  if (!match) throw new TypeError('Invalid or unbounded fixed-point decimal.');
  const scaled = BigInt(match[1]!) * SCALE + BigInt((match[2] ?? '').padEnd(PLACES, '0') || '0');
  if (positive ? scaled <= 0n : scaled < 0n) throw new TypeError('Invalid study price or quantity.');
  return scaled;
}

function text(value: bigint, places = PLACES): string {
  if (value === 0n) return '0';
  const negative = value < 0n;
  const digits = (negative ? -value : value).toString().padStart(places + 1, '0');
  const whole = digits.slice(0, -places);
  const fraction = digits.slice(-places).replace(/0+$/, '');
  return `${negative ? '-' : ''}${whole}${fraction ? `.${fraction}` : ''}`;
}

function levels(value: unknown, side: 'bid' | 'ask'): readonly StudyLevel[] {
  const rows = array(value);
  if (rows.length < 1 || rows.length > 20) throw new TypeError('Study book must contain 1–20 levels per side.');
  let previous: bigint | null = null;
  return Object.freeze(rows.map(raw => {
    const row = tuple(raw, 3);
    if (typeof row[0] !== 'string' || typeof row[1] !== 'string' || typeof row[2] !== 'number'
      || !Number.isSafeInteger(row[2]) || row[2] < 1) throw new TypeError('Invalid book level count or decimal.');
    const price = decimal(row[0], true);
    decimal(row[1], true);
    if (previous !== null && (side === 'bid' ? price >= previous : price <= previous)) {
      throw new TypeError('Book levels must be strictly ordered by price.');
    }
    previous = price;
    return Object.freeze([row[0], row[1], row[2]] as const);
  }));
}

/** Validate the pinned, public historical extract; never import or transform its JSON here. */
export function parseStudy(raw: string): Study {
  const source = record(JSON.parse(raw) as unknown, ['revision', 'startMs', 'endMs', 'markets']);
  if (source.revision !== STUDY_REVISION || source.startMs !== STUDY_START_MS || source.endMs !== STUDY_END_MS) {
    throw new TypeError('Study source pin or playhead range mismatch.');
  }
  const markets = array(source.markets);
  if (markets.length !== MARKET_PAIRS.length) throw new TypeError('Study market scope mismatch.');
  const result: StudyMarket[] = markets.map((item, index) => {
    const market = record(item, ['symbol', 'quote', 'candles', 'books', 'trades']);
    const [symbol, quote] = MARKET_PAIRS[index]!;
    if (market.symbol !== symbol || market.quote !== quote) throw new TypeError('Study market identity mismatch.');
    let lastCandle = -Infinity;
    const candles = Object.freeze(array(market.candles).map(rawBar => {
      const row = tuple(rawBar, 6);
      const time = timestamp(row[0], CANDLE_START_MS, CANDLE_END_MS - MINUTE_MS);
      if (time % MINUTE_MS !== 0 || time <= lastCandle) throw new TypeError('Unaligned or repeated study candle.');
      lastCandle = time;
      const [, openText, highText, lowText, closeText, volumeText] = row;
      if (typeof openText !== 'string' || typeof highText !== 'string' || typeof lowText !== 'string'
        || typeof closeText !== 'string' || typeof volumeText !== 'string') {
        throw new TypeError('Expected exact study OHLCV decimal strings.');
      }
      const open = decimal(openText, true), high = decimal(highText, true);
      const low = decimal(lowText, true), close = decimal(closeText, true);
      decimal(volumeText, false);
      if (low > open || low > close || high < open || high < close || high < low) {
        throw new TypeError('Invalid study OHLCV range.');
      }
      return Object.freeze([time, openText, highText, lowText, closeText, volumeText] as const);
    }));
    let lastBook = -Infinity;
    const books = Object.freeze(array(market.books).map(rawBook => {
      const row = tuple(rawBook, 4);
      const time = timestamp(row[0], STUDY_START_MS, STUDY_END_MS);
      if (time <= lastBook) throw new TypeError('Repeated or regressing book sample.');
      lastBook = time;
      if (typeof row[1] !== 'string' || !/^\d+$/.test(row[1])) throw new TypeError('Invalid block number text.');
      const bids = levels(row[2], 'bid'), asks = levels(row[3], 'ask');
      if (decimal(bids[0]![0], true) >= decimal(asks[0]![0], true)) throw new TypeError('Crossed source book.');
      return Object.freeze([time, row[1], bids, asks] as const);
    }));
    let lastTrade = -Infinity;
    const trades = Object.freeze(array(market.trades).map(rawTrade => {
      const row = tuple(rawTrade, 4);
      const time = timestamp(row[0], STUDY_START_MS, STUDY_END_MS);
      if (time < lastTrade) throw new TypeError('Regressing study trade timestamp.');
      lastTrade = time;
      const [, side, price, size] = row;
      if (side !== 'buy' && side !== 'sell') throw new TypeError('Unknown crossed side.');
      if (typeof price !== 'string' || typeof size !== 'string') {
        throw new TypeError('Expected exact study trade decimal strings.');
      }
      decimal(price, true);
      decimal(size, true);
      return Object.freeze([time, side, price, size] as const);
    }));
    return Object.freeze({ symbol, quote, candles, books, trades });
  });
  return Object.freeze({ revision: STUDY_REVISION, startMs: STUDY_START_MS, endMs: STUDY_END_MS, markets: Object.freeze(result) });
}

function countThrough<T>(rows: readonly T[], atMs: number, time: (row: T) => number): number {
  let left = 0, right = rows.length;
  while (left < right) {
    const middle = (left + right) >>> 1;
    if (time(rows[middle]!) <= atMs) left = middle + 1;
    else right = middle;
  }
  return left;
}

interface FlowBucket { readonly timeMs: number; readonly from: number; readonly to: number; readonly buy: bigint; readonly sell: bigint; readonly cumulative: bigint }
interface Projection {
  readonly bars: readonly PriceCandle[];
  readonly buys: readonly bigint[];
  readonly sells: readonly bigint[];
  readonly buckets: readonly FlowBucket[];
  readonly completeFlow: readonly StudyFlowPoint[];
  barCount: number;
  barPrefix: readonly PriceCandle[];
  tradeCount: number;
  tradePrefix: readonly StudyTrade[];
  flowCount: number;
  flowPrefix: readonly StudyFlowPoint[];
  bookIndex: number;
  metrics: Pick<StudyView, 'mid' | 'spread' | 'bidTotal' | 'askTotal'>;
}
const projections = new WeakMap<StudyMarket, Projection>();

function point(timeMs: number, buy: bigint, sell: bigint, cumulative: bigint): StudyFlowPoint {
  return Object.freeze({ timeMs, buy: text(buy), sell: text(sell), delta: text(buy - sell), cumulative: text(cumulative) });
}

function projection(market: StudyMarket): Projection {
  let state = projections.get(market);
  if (state) return state;
  const bars = Object.freeze(market.candles.map(([timeMs, open, high, low, close, volume]) => Object.freeze({
    start_ns: (BigInt(timeMs) * 1_000_000n).toString(),
    end_ns: (BigInt(timeMs + MINUTE_MS) * 1_000_000n).toString(),
    open, high, low, close, volume, closed: true,
  } satisfies PriceCandle)));
  const buys: bigint[] = [0n], sells: bigint[] = [0n];
  const buckets: FlowBucket[] = [];
  let from = 0, currentSecond = -1;
  for (let i = 0; i < market.trades.length; i++) {
    const [timeMs, side, , size] = market.trades[i]!;
    const second = Math.floor(timeMs / SECOND_MS) * SECOND_MS;
    if (currentSecond !== second) {
      if (i > from) buckets.push({ timeMs: currentSecond, from, to: i,
        buy: buys[i]! - buys[from]!, sell: sells[i]! - sells[from]!,
        cumulative: buys[i]! - sells[i]! });
      from = i;
      currentSecond = second;
    }
    const amount = decimal(size, true);
    buys.push(buys[i]! + (side === 'buy' ? amount : 0n));
    sells.push(sells[i]! + (side === 'sell' ? amount : 0n));
  }
  if (market.trades.length > from) {
    const to = market.trades.length;
    buckets.push({ timeMs: currentSecond, from, to, buy: buys[to]! - buys[from]!,
      sell: sells[to]! - sells[from]!, cumulative: buys[to]! - sells[to]! });
  }
  state = {
    bars, buys, sells, buckets,
    completeFlow: Object.freeze(buckets.map(bucket => point(bucket.timeMs, bucket.buy, bucket.sell, bucket.cumulative))),
    barCount: 0, barPrefix: EMPTY_BARS, tradeCount: 0, tradePrefix: EMPTY_TRADES,
    flowCount: 0, flowPrefix: EMPTY_FLOW, bookIndex: -2,
    metrics: { mid: null, spread: null, bidTotal: null, askTotal: null },
  };
  projections.set(market, state);
  return state;
}

/** An as-of view: closed publisher bars, last actual book, all crossed prints through the cursor. */
export function studyAt(market: StudyMarket, atMs: number): StudyView {
  timestamp(atMs, STUDY_START_MS, STUDY_END_MS);
  const state = projection(market);
  const barCount = countThrough(market.candles, atMs, row => row[0] + MINUTE_MS);
  if (barCount !== state.barCount) {
    state.barPrefix = Object.freeze(state.bars.slice(0, barCount));
    state.barCount = barCount;
  }
  const bookIndex = countThrough(market.books, atMs, row => row[0]) - 1;
  const book = market.books[bookIndex] ?? null;
  if (bookIndex !== state.bookIndex) {
    if (book) {
      const bid = decimal(book[2][0]![0], true), ask = decimal(book[3][0]![0], true);
      let bidTotal = 0n, askTotal = 0n;
      for (const [, size] of book[2]) bidTotal += decimal(size, true);
      for (const [, size] of book[3]) askTotal += decimal(size, true);
      state.metrics = { mid: text((bid + ask) * 5n, PLACES + 1), spread: text(ask - bid),
        bidTotal: text(bidTotal), askTotal: text(askTotal) };
    } else state.metrics = { mid: null, spread: null, bidTotal: null, askTotal: null };
    state.bookIndex = bookIndex;
  }
  const tradeCount = countThrough(market.trades, atMs, row => row[0]);
  if (tradeCount !== state.tradeCount) {
    state.tradePrefix = Object.freeze(market.trades.slice(0, tradeCount));
    state.tradeCount = tradeCount;
  }
  if (tradeCount !== state.flowCount) {
    if (!tradeCount) state.flowPrefix = EMPTY_FLOW;
    else {
      const bucketIndex = countThrough(state.buckets, market.trades[tradeCount - 1]![0], row => row.timeMs) - 1;
      const bucket = state.buckets[bucketIndex]!;
      if (tradeCount === bucket.to) state.flowPrefix = Object.freeze(state.completeFlow.slice(0, bucketIndex + 1));
      else {
        const buy = state.buys[tradeCount]! - state.buys[bucket.from]!;
        const sell = state.sells[tradeCount]! - state.sells[bucket.from]!;
        const partial = point(bucket.timeMs, buy, sell, state.buys[tradeCount]! - state.sells[tradeCount]!);
        state.flowPrefix = Object.freeze([...state.completeFlow.slice(0, bucketIndex), partial]);
      }
    }
    state.flowCount = tradeCount;
  }
  return Object.freeze({ market, atMs, candles: state.barPrefix, book, trades: state.tradePrefix,
    flow: state.flowPrefix, ...state.metrics });
}
