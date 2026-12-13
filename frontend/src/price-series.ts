import type { CandlestickData, HistogramData, UTCTimestamp, WhitespaceData } from 'lightweight-charts';
import type { PriceCandle } from './candle-model';

interface Decimal { units: bigint; places: number }
function decimal(text: string): Decimal {
  const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(text);
  if (!match) throw new Error('Unsupported precision: invalid decimal');
  const places = (match[3]?.length ?? 0) - Number(match[4] ?? 0);
  if (!Number.isSafeInteger(places) || Math.abs(places) > 1000 || text.length > 2048) throw new Error('Unsupported precision: decimal outside display bounds');
  return { units: BigInt(`${match[1] === '-' ? '-' : ''}${match[2]}${match[3] ?? ''}`), places };
}
function units(value: Decimal, places: number): bigint { return value.units * 10n ** BigInt(places - value.places); }
function text(value: bigint, places: number): string {
  const sign = value < 0n ? '-' : '';
  const digits = (value < 0n ? -value : value).toString();
  if (places <= 0) return sign + digits + '0'.repeat(-places);
  const padded = digits.padStart(places + 1, '0');
  return `${sign}${padded.slice(0, -places)}.${padded.slice(-places)}`.replace(/\.?0+$/, '');
}

export interface ExactPlotScale {
  key: string; places: number; origin: bigint; exponent: number; logarithmic: boolean;
  coordinate: (value: string) => number; format: (value: number) => string; minMove: number; base: number;
}

/** Only plotting coordinates are floating point. Distinct exact values must remain distinct. */
export function exactPlotScale(values: readonly string[], options: { previous?: ExactPlotScale; zero?: boolean; log?: boolean; tick?: string | null } = {}): ExactPlotScale {
  // Retain only the mode, never options: it can own a predecessor's entire cache.
  const logarithmic = !!options.log;
  // This cache belongs to one prepared scale and only contains its input strings.
  // Normalize each distinct spelling once; coordinate() is also used for every OHLC mark.
  const prepared = new Map<string, Decimal & { coordinate?: number }>();
  const tick = options.tick ? decimal(options.tick) : null;
  let places = Math.max(0, tick?.places ?? 0);
  for (const value of values) {
    if (prepared.has(value)) continue;
    const parsed = decimal(value);
    prepared.set(value, parsed);
    if (parsed.places > places) places = parsed.places;
  }
  let first = 0n; let minimum = 0n; let maximum = 0n; let initialized = false;
  for (const parsed of prepared.values()) {
    parsed.units = units(parsed, places);
    if (!initialized) { first = minimum = maximum = parsed.units; initialized = true; }
    else { if (parsed.units < minimum) minimum = parsed.units; if (parsed.units > maximum) maximum = parsed.units; }
  }
  const previous = options.previous;
  const reuse = previous && previous.places === places && previous.logarithmic === logarithmic;
  const origin = options.zero || logarithmic ? 0n : reuse ? previous.origin : first;
  const lowDistance = initialized ? (minimum > origin ? minimum - origin : origin - minimum) : 0n;
  const highDistance = initialized ? (maximum > origin ? maximum - origin : origin - maximum) : 0n;
  const largest = lowDistance > highDistance ? lowDistance : highDistance;
  const naturalExponent = Math.max(0, largest.toString().length - 6);
  const exponent = reuse && Number(`${largest}e-${previous.exponent}`) <= 1e12 ? previous.exponent : naturalExponent;
  const known = new Map<number, { exact: bigint; text: string }>();
  const coordinate = (value: string): number => {
    const cached = prepared.get(value);
    if (cached?.coordinate !== undefined) {
      known.get(cached.coordinate)!.text = value;
      return cached.coordinate;
    }
    const parsed = cached ?? decimal(value);
    if (parsed.places > places) throw new Error('Unsupported precision: decimal resolution changed');
    const exact = cached ? cached.units : units(parsed, places);
    const result = logarithmic ? Number(value) : Number(`${exact - origin}e-${exponent}`);
    if (!Number.isFinite(result) || Math.abs(result) > (logarithmic ? 1e100 : 1e12) || result === 0 && exact !== origin
      || logarithmic && (exact <= 0n || result < 1e-100)) {
      throw new Error(logarithmic ? 'Log scale requires positive, representable prices; select Linear' : 'Unsupported precision: plotting range is too wide');
    }
    const existing = known.get(result);
    if (existing && existing.exact !== exact) throw new Error('Unsupported precision: distinct exact values collide on this scale');
    if (existing) existing.text = value;
    else known.set(result, { exact, text: value });
    if (cached) cached.coordinate = result;
    return result;
  };
  for (const value of values) coordinate(value);
  // The exact decimal quantum scales with the plotting units, not with differences
  // between floating-point coordinates. Native tick precision is included in places.
  const quantumExponent = logarithmic ? places : exponent;
  const minMove = Number(`1e-${quantumExponent}`);
  // lightweight-charts factors the base into 2s/5s (or accepts decimal powers).
  // Supply it explicitly: reciprocating a tiny minMove can round off that lattice.
  const base = Number(`1e${quantumExponent}`);
  if (!(minMove > 0) || !Number.isFinite(base)) throw new Error('Unsupported precision: display tick is outside chart bounds');
  const format = (value: number): string => {
    const exact = known.get(value);
    if (exact) return exact.text;
    if (!Number.isFinite(value)) return '—';
    if (logarithmic) return Number(value.toPrecision(8)).toString();
    const parsed = decimal(value.toPrecision(12));
    const power = exponent - parsed.places;
    const offset = power >= 0 ? parsed.units * 10n ** BigInt(power) : parsed.units / 10n ** BigInt(-power);
    return text(origin + offset, places);
  };
  return { key: `${logarithmic}:${places}:${origin}:${exponent}`, places, origin, exponent, logarithmic, coordinate, format, minMove, base };
}

/** Native buckets must be exact seconds, not rounded nanoseconds or relabeled clocks. */
export function chartTime(ns: string): UTCTimestamp {
  if (!/^\d+$/.test(ns)) throw new Error('Unsupported precision: invalid timestamp');
  const value = BigInt(ns);
  if (value % 1_000_000_000n !== 0n) throw new Error('Unsupported precision: subsecond candle boundary');
  const seconds = Number(value / 1_000_000_000n);
  if (!Number.isSafeInteger(seconds) || seconds < 0 || seconds > 253402300799) throw new Error('Unsupported precision: timestamp outside chart bounds');
  return seconds as UTCTimestamp;
}

export type PricePoint = CandlestickData<UTCTimestamp> | WhitespaceData<UTCTimestamp>;
export type VolumePoint = HistogramData<UTCTimestamp> | WhitespaceData<UTCTimestamp>;
export interface PriceSeriesData {
  prices: PricePoint[]; volumes: VolumePoint[]; exact: Map<number, PriceCandle>;
  priceScale: ExactPlotScale; volumeScale: ExactPlotScale; times: number[];
}
export function priceSeriesData(candles: readonly PriceCandle[], options: { log?: boolean; tick?: string | null; previous?: PriceSeriesData; up: string; down: string }): PriceSeriesData {
  const priceValues = new Array<string>(candles.length * 4);
  const volumeValues = new Array<string>(candles.length);
  for (let index = 0; index < candles.length; index++) {
    const bar = candles[index]!; const offset = index * 4;
    priceValues[offset] = bar.open; priceValues[offset + 1] = bar.high;
    priceValues[offset + 2] = bar.low; priceValues[offset + 3] = bar.close;
    volumeValues[index] = bar.volume;
  }
  const priceScale = exactPlotScale(priceValues, { log: options.log, tick: options.tick, previous: options.previous?.prices.length ? options.previous.priceScale : undefined });
  const volumeScale = exactPlotScale(volumeValues, { zero: true, previous: options.previous?.volumes.length ? options.previous.volumeScale : undefined });
  const prices: PricePoint[] = []; const volumes: VolumePoint[] = []; const exact = new Map<number, PriceCandle>();
  let previous: PriceCandle | undefined;
  for (const bar of candles) {
    const time = chartTime(bar.start_ns);
    if (previous && BigInt(previous.start_ns) >= BigInt(bar.start_ns)) throw new Error('Unsupported display: duplicate or unordered candle buckets');
    if (previous && BigInt(previous.end_ns) < BigInt(bar.start_ns)) {
      const gap = chartTime(previous.end_ns);
      const oldPrice = options.previous?.prices[prices.length]; const oldVolume = options.previous?.volumes[volumes.length];
      prices.push(oldPrice?.time === gap && !('open' in oldPrice) ? oldPrice : { time: gap });
      volumes.push(oldVolume?.time === gap && !('value' in oldVolume) ? oldVolume : { time: gap });
    }
    const open = priceScale.coordinate(bar.open); const close = priceScale.coordinate(bar.close);
    const high = priceScale.coordinate(bar.high); const low = priceScale.coordinate(bar.low);
    const oldPrice = options.previous?.prices[prices.length];
    prices.push(oldPrice?.time === time && 'open' in oldPrice && oldPrice.open === open && oldPrice.high === high && oldPrice.low === low && oldPrice.close === close
      ? oldPrice : { time, open, high, low, close });
    const value = volumeScale.coordinate(bar.volume); const color = close >= open ? options.up : options.down;
    const oldVolume = options.previous?.volumes[volumes.length];
    volumes.push(oldVolume?.time === time && 'value' in oldVolume && oldVolume.value === value && oldVolume.color === color
      ? oldVolume : { time, value, color });
    exact.set(time, bar); previous = bar;
  }
  return { prices, volumes, exact, priceScale, volumeScale, times: prices.map(point => point.time) };
}

function samePoint<T extends { time: number }>(before: T, point: T): boolean {
  if (before === point) return true;
  let count = 0;
  for (const key in point) {
    if (!Object.prototype.hasOwnProperty.call(point, key)) continue;
    if (point[key] !== before[key]) return false;
    count++;
  }
  for (const key in before) if (Object.prototype.hasOwnProperty.call(before, key)) count--;
  return count === 0;
}

export interface SeriesUpdate<T> { reset: boolean; updates: { point: T; historical: boolean }[] }
/** Corrections use historical update; rollover appends once. Only structural changes replace data. */
export function seriesUpdate<T extends { time: number }>(previous: readonly T[], next: readonly T[]): SeriesUpdate<T> {
  if (!previous.length || next.length < previous.length || previous.some((point, index) => point.time !== next[index]?.time)) return { reset: true, updates: [] };
  const updates: SeriesUpdate<T>['updates'] = [];
  for (let index = 0; index < next.length; index++) {
    const point = next[index]!; const before = previous[index];
    if (!before || !samePoint(before, point)) {
      updates.push({ point, historical: index < previous.length - 1 });
    }
  }
  return { reset: false, updates };
}

/** Preserve the same timestamp plus fractional bar under the left viewport edge after prepend. */
export function anchorLogicalRange(previous: readonly number[], next: readonly number[], range: { from: number; to: number }): { from: number; to: number } {
  if (!previous.length || !next.length) return range;
  const index = Math.max(0, Math.min(previous.length - 1, Math.floor(range.from)));
  const anchor = previous[index]!;
  const nextIndex = next.indexOf(anchor);
  if (nextIndex < 0) return range;
  const shift = nextIndex - index;
  return { from: range.from + shift, to: range.to + shift };
}

/** LWC ranges include both endpoint bars: keep the left fractional bar and pixel spacing,
 * not the old bar count, when a deferred price-axis layout changes the plot width. */
export function pixelAnchoredRange(from: number, barSpacing: number, width: number): { from: number; to: number } {
  return { from, to: from + Math.max(1, width / barSpacing) - 1 };
}

export function latestLogicalRange(length: number, width: number, rightOffset: number): { from: number; to: number } {
  const density = Math.max(20, Math.min(160, Math.floor(width / 8)));
  // Give short histories room to read, not an apparent full session. Keep
  // leading space and cap magnification even when only one bar was admitted.
  const count = Math.min(density, Math.max(20, Math.ceil(width / 26), length + rightOffset + 5));
  const to = Math.max(0, length - 1) + rightOffset;
  return { from: to - count, to };
}
