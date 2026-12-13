import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { UTCTimestamp } from 'lightweight-charts';
import { anchorLogicalRange, chartTime, exactPlotScale, latestLogicalRange, pixelAnchoredRange, priceSeriesData, seriesUpdate } from './price-series.ts';
import type { ExactPlotScale, PriceSeriesData } from './price-series.ts';
import type { PriceCandle } from './candle-model.ts';

const minute = 60_000_000_000n;
const origin = 1_704_067_200_000_000_000n;
const colors = { up: '#00aa00', down: '#aa0000' };
function bar(index: number, overrides: Partial<PriceCandle> = {}): PriceCandle {
  return { start_ns: (origin + BigInt(index) * minute).toString(), end_ns: (origin + BigInt(index + 1) * minute).toString(),
    open: '100.01', high: '101.03', low: '99.99', close: '100.02', volume: '12.000000000000000001', closed: true, ...overrides };
}

function assertRendererQuantum(scale: ExactPlotScale): void {
  assert.ok(Number.isFinite(scale.minMove) && scale.minMove > 0);
  assert.ok(Number.isFinite(scale.base) && Number.isInteger(scale.base) && scale.base >= 1);
  // lightweight-charts' isBaseDecimal accepts bases above 1e18 directly.
  // Below that, PriceTickSpanCalculator requires only factors of 2 and 5.
  if (scale.base > 1e18) return;
  let remainder = scale.base;
  while (remainder % 2 === 0) remainder /= 2;
  while (remainder % 5 === 0) remainder /= 5;
  assert.equal(remainder, 1);
}

test('large adjacent exact prices remain distinct and inspect without floating-point rewriting', () => {
  const candle = bar(0, { open: '9007199254740993.00000001', high: '9007199254740993.00000004', low: '9007199254740993.00000000', close: '9007199254740993.00000002' });
  const data = priceSeriesData([candle], { ...colors, tick: '0.00000001' });
  const point = data.prices[0]!;
  assert.ok('open' in point);
  assert.ok(point.low < point.open && point.open < point.close && point.close < point.high);
  assert.equal(data.priceScale.format(point.close), candle.close);
  assert.equal(data.exact.get(point.time), candle);
  assert.equal(data.exact.get(point.time)?.volume, '12.000000000000000001');
  assert.ok(Math.abs(point.high) < 1e12);
  const empty = priceSeriesData([], { ...colors, tick: '0.00000001' });
  const loaded = priceSeriesData([candle], { ...colors, tick: '0.00000001', previous: empty });
  assert.deepEqual(loaded.prices, data.prices);
});

test('prepended decimal precision and float-adjacent prices keep renderer-compatible quanta through scale changes', () => {
  const recent = [bar(4, { volume: '123.456789' }), bar(5, { volume: '124.456789' })];
  const older = [
    bar(2, { open: '100.01000000000002', close: '100.01000000000004', volume: '123.4567890000001' }),
    bar(3, { volume: '125.4567890000001' }),
  ];
  const oldest = [bar(0, { volume: '123.4567890000002' }), bar(1, { volume: '125.4567890000002' })];
  const pages = [recent, [...older, ...recent], [...oldest, ...older, ...recent]];
  let previous: PriceSeriesData | undefined;
  for (const candles of pages) {
    const data = priceSeriesData(candles, { ...colors, tick: '0.01', previous });
    assert.equal(data.prices.length, candles.length);
    assert.equal(data.volumes.length, candles.length);
    assertRendererQuantum(data.priceScale);
    assertRendererQuantum(data.volumeScale);
    assert.equal(data.volumeScale.minMove, candles === recent ? 1e-3 : 1e-10);
    assert.equal(data.volumeScale.base, candles === recent ? 1e3 : 1e10);
    for (const candle of candles) {
      assert.equal(data.exact.get(chartTime(candle.start_ns)), candle);
      assert.equal(data.priceScale.format(data.priceScale.coordinate(candle.close)), candle.close);
      assert.equal(data.volumeScale.format(data.volumeScale.coordinate(candle.volume)), candle.volume);
    }
    if (previous && candles === pages[2]) {
      assert.equal(data.volumeScale.key, previous.volumeScale.key);
      assert.equal(data.priceScale.key, previous.priceScale.key);
    }
    previous = data;
  }
  const candles = pages[2]!;
  for (const log of [true, false, true, false]) {
    const data = priceSeriesData(candles, { ...colors, tick: '0.000000000000000001', log, previous });
    assertRendererQuantum(data.priceScale);
    assertRendererQuantum(data.volumeScale);
    assert.equal(data.priceScale.minMove, log ? 1e-18 : 1e-13);
    assert.equal(data.priceScale.base, log ? 1e18 : 1e13);
    assert.ok(data.priceScale.coordinate('100.01') < data.priceScale.coordinate('100.01000000000002'));
    assert.ok(data.priceScale.coordinate('100.01000000000002') < data.priceScale.coordinate('100.01000000000004'));
    assert.equal(data.exact.size, candles.length);
    assert.equal(data.volumeScale.coordinate('0'), 0);
    for (const candle of candles) {
      assert.equal(data.priceScale.format(data.priceScale.coordinate(candle.close)), candle.close);
      assert.equal(data.volumeScale.format(data.volumeScale.coordinate(candle.volume)), candle.volume);
    }
    previous = data;
  }
});

test('native decimal ticks and zero-baseline axes use explicit decimal bases even at tiny quanta', () => {
  const shifted = exactPlotScale(['9007199254740993.10', '9007199254740993.15'], { tick: '0.05' });
  assert.equal(shifted.minMove, 1);
  assert.equal(shifted.base, 1);
  assert.equal(shifted.coordinate('9007199254740993.15'), 5);
  const cases: [ExactPlotScale, number, number][] = [
    [exactPlotScale(['1.25', '2.5'], { log: true, tick: '0.05' }), 1e-2, 1e2],
    [exactPlotScale(['1e-18', '2e-18'], { log: true, tick: '1e-18' }), 1e-18, 1e18],
    [exactPlotScale(['12.0000000000000000000001'], { zero: true }), 1e-18, 1e18],
    [exactPlotScale(['-1250000000000000001e-23', '0', '2500000000000000001e-23'], { zero: true }), 1e-13, 1e13],
    [exactPlotScale(['1e-100'], { log: true, tick: '1e-100' }), 1e-100, 1e100],
  ];
  for (const [scale, minMove, base] of cases) {
    assertRendererQuantum(scale);
    assert.equal(scale.minMove, minMove);
    assert.equal(scale.base, base);
    if (!scale.logarithmic) assert.equal(scale.coordinate('0'), 0);
  }
  assert.throws(() => exactPlotScale(['1'], { log: true, tick: '1e-309' }), /display tick is outside chart bounds/);
});

test('unrepresentable precision is explicit rather than silently collapsing distinct prices', () => {
  assert.throws(() => exactPlotScale(['0', '100000000000000000000', '100000000000000000001']), /distinct exact values collide/);
  assert.throws(() => exactPlotScale(['9007199254740992', '9007199254740993'], { log: true }), /distinct exact values collide/);
  assert.throws(() => exactPlotScale(['1e1001']), /outside display bounds/);
});

test('linear accepts zero and negative prices; log rejects nonpositive values without offset substitution', () => {
  const linear = exactPlotScale(['-1.5', '0', '2.5']);
  assert.ok(linear.coordinate('-1.5') < linear.coordinate('0'));
  for (const value of ['0', '-0.01', '1e-200']) assert.throws(() => exactPlotScale([value], { log: true }), /Log scale requires positive/);
  const log = exactPlotScale(['10', '100', '1000'], { log: true });
  assert.equal(log.coordinate('100'), 100);
  assert.equal(log.format(10020000), '10020000');
});

test('constructed scales keep their mode without consulting mutable options or predecessors', () => {
  for (const logarithmic of [false, true]) {
    const predecessor = Proxy.revocable(exactPlotScale(['99.00', '101.00'], { log: logarithmic }), {});
    const options = { log: logarithmic, previous: predecessor.proxy, tick: '0.01', zero: false };
    const construction = Proxy.revocable(options, {});
    const scale = exactPlotScale(Object.freeze(['100.00', '101.00']), construction.proxy);
    assert.equal(scale.origin, logarithmic ? 0n : 9900n);
    options.log = !logarithmic;
    options.zero = true;
    options.tick = '1';
    predecessor.revoke();
    assert.equal(scale.format(102), logarithmic ? '102' : '100.02');
    assert.equal(scale.coordinate('100.02'), logarithmic ? 100.02 : 102);
    construction.revoke();
    assert.equal(scale.format(103), logarithmic ? '103' : '100.03');
    assert.equal(scale.coordinate('100.03'), logarithmic ? 100.03 : 103);
    assert.equal(scale.format(scale.coordinate('100.00')), '100.00');
    assert.equal(scale.logarithmic, logarithmic);
    assert.equal(scale.minMove, logarithmic ? 0.01 : 1);
    if (logarithmic) assert.throws(() => scale.coordinate('0'), /Log scale requires positive/);
    else assert.equal(scale.coordinate('-1.00'), -10000);
  }
});

test('zero-baseline volume and signed funding retain exact inspection and sign', () => {
  const funding = exactPlotScale(['-0.0000125', '0', '0.000025'], { zero: true });
  assert.equal(funding.coordinate('0'), 0);
  assert.ok(funding.coordinate('-0.0000125') < 0);
  assert.ok(funding.coordinate('0.000025') > 0);
  assert.equal(funding.format(funding.coordinate('-0.0000125')), '-0.0000125');
  const data = priceSeriesData([bar(0)], colors);
  assert.equal(data.volumeScale.coordinate('0'), 0);
  assert.equal(data.volumeScale.format(data.volumeScale.coordinate(bar(0).volume)), bar(0).volume);
});

test('timestamps stay native UTC seconds; unrepresentable boundaries and duplicate buckets fail', () => {
  assert.equal(chartTime(origin.toString()), 1704067200);
  assert.throws(() => chartTime((origin + 1n).toString()), /subsecond candle boundary/);
  assert.throws(() => chartTime('999999999999999999999000000000'), /timestamp outside/);
  assert.throws(() => priceSeriesData([bar(0), bar(0)], colors), /duplicate or unordered/);
  assert.throws(() => priceSeriesData([bar(1), bar(0)], colors), /duplicate or unordered/);
});

test('gaps create whitespace, never fabricated candles or volume', () => {
  const data = priceSeriesData([bar(0), bar(4)], colors);
  assert.equal(data.prices.length, 3);
  assert.deepEqual(data.prices[1], { time: chartTime(bar(0).end_ns) });
  assert.deepEqual(data.volumes[1], data.prices[1]);
  assert.equal(data.exact.has(chartTime(bar(0).end_ns)), false);
  assert.equal(data.exact.size, 2);
});

test('forming revisions update in place, historical corrections target old bar, rollover appends once', () => {
  const initial = priceSeriesData([bar(0), bar(1, { closed: false })], colors);
  const revised = priceSeriesData([bar(0), bar(1, { close: '100.03', volume: '13.000000000000000001', closed: false })], { ...colors, previous: initial });
  assert.equal(revised.priceScale.key, initial.priceScale.key);
  const update = seriesUpdate(initial.prices, revised.prices);
  assert.equal(update.reset, false);
  assert.equal(update.updates.length, 1);
  assert.equal(update.updates[0]!.historical, false);
  assert.equal(update.updates[0]!.point.time, chartTime(bar(1).start_ns));
  const corrected = priceSeriesData([bar(0, { high: '101.04' }), bar(1, { close: '100.03', volume: '13.000000000000000001' }), bar(2)], { ...colors, previous: revised });
  const correction = seriesUpdate(revised.prices, corrected.prices);
  assert.equal(correction.reset, false);
  assert.deepEqual(correction.updates.map(item => [item.point.time, item.historical]), [[chartTime(bar(0).start_ns), true], [chartTime(bar(2).start_ns), false]]);
  assert.deepEqual(seriesUpdate(corrected.prices, corrected.prices), { reset: false, updates: [] });
});

test('renderer originalTime metadata preserves unchanged identities without hiding real corrections', () => {
  const candles = [bar(0), bar(2)];
  const initial = priceSeriesData(candles, colors);
  // Model LWC annotating points it received; the scale itself never adds metadata.
  for (const point of [...initial.prices, ...initial.volumes]) Object.assign(point, { originalTime: point.time });
  const renewed = priceSeriesData(candles.map(candle => ({ ...candle })), { ...colors, previous: initial });
  renewed.prices.forEach((point, index) => assert.equal(point, initial.prices[index]));
  renewed.volumes.forEach((point, index) => assert.equal(point, initial.volumes[index]));
  assert.deepEqual(seriesUpdate(initial.prices, renewed.prices), { reset: false, updates: [] });
  assert.deepEqual(seriesUpdate(initial.volumes, renewed.volumes), { reset: false, updates: [] });
  const corrected = priceSeriesData([bar(0, { high: '101.04', volume: '13.000000000000000001' }), bar(2), bar(3)],
    { ...colors, previous: renewed });
  for (const kind of ['prices', 'volumes'] as const) {
    const changes = seriesUpdate(renewed[kind], corrected[kind]);
    assert.equal(changes.reset, false);
    assert.deepEqual(changes.updates.map(({ point, historical }) => [point.time, historical]),
      [[chartTime(bar(0).start_ns), true], [chartTime(bar(3).start_ns), false]]);
    assert.notEqual(corrected[kind][0], renewed[kind][0]);
    assert.equal(corrected[kind][1], renewed[kind][1]); // Gap stays whitespace.
    assert.equal(corrected[kind][2], renewed[kind][2]);
  }
});

test('prepend anchors the same candle and fractional viewport while detached append does not move it', () => {
  const initial = priceSeriesData([bar(4), bar(5), bar(6)], colors);
  const older = priceSeriesData([bar(2), bar(3), bar(4), bar(5), bar(6)], { ...colors, previous: initial });
  assert.equal(older.priceScale.key, initial.priceScale.key);
  assert.equal(seriesUpdate(initial.prices, older.prices).reset, true);
  const range = { from: 0.25, to: 1.75 };
  assert.deepEqual(anchorLogicalRange(initial.times, older.times, range), { from: 2.25, to: 3.75 });
  const appended = priceSeriesData([bar(4), bar(5), bar(6), bar(7)], { ...colors, previous: initial });
  assert.deepEqual(anchorLogicalRange(initial.times, appended.times, range), range);
  assert.deepEqual(anchorLogicalRange(initial.times, older.times, { from: -2.5, to: 0.5 }), { from: -0.5, to: 2.5 });
});

test('deferred axis width changes retain candle pixels and spacing after precision-changing prepends', () => {
  const initial = priceSeriesData([bar(4), bar(5), bar(6)], colors);
  const older = priceSeriesData([bar(2, { close: '100.01000000000002', volume: '12.01234567890123456789' }), bar(3), bar(4), bar(5), bar(6)], { ...colors, previous: initial });
  assert.notEqual(older.priceScale.key, initial.priceScale.key);
  assert.notEqual(older.volumeScale.key, initial.volumeScale.key);
  const spacing = 8;
  const before = pixelAnchoredRange(-2.25, spacing, 974);
  const anchored = anchorLogicalRange(initial.times, older.times, before);
  // LWC's index-to-coordinate formula includes half a bar and a one-pixel inset.
  const pixel = (index: number, range: { from: number; to: number }, width: number) =>
    width - (range.to - index + 0.5) * (width / (range.to - range.from + 1)) - 1;
  for (const width of [942, 918, 974]) {
    const after = pixelAnchoredRange(anchored.from, spacing, width);
    assert.equal(width / (after.to - after.from + 1), spacing);
    for (let index = 0; index < initial.times.length; index++) {
      assert.equal(pixel(index + 2, after, width), pixel(index, before, 974));
    }
  }
});

test('replay truncation and gap replacement reset only the structural series', () => {
  const initial = priceSeriesData([bar(0), bar(2)], colors);
  const filled = priceSeriesData([bar(0), bar(1), bar(2)], { ...colors, previous: initial });
  const fill = seriesUpdate(initial.prices, filled.prices);
  assert.equal(fill.reset, false);
  assert.equal(fill.updates.length, 1);
  assert.equal(fill.updates[0]!.historical, true);
  assert.equal(seriesUpdate(filled.prices, filled.prices.slice(0, 1)).reset, true);
});

test('latest uses viewport density and persisted right margin, including sparse observed history', () => {
  assert.deepEqual(latestLogicalRange(300, 800, 5), { from: 204, to: 304 });
  assert.deepEqual(latestLogicalRange(300, 400, 12), { from: 261, to: 311 });
  const sparse = latestLogicalRange(2, 800, 5);
  assert.ok(800 / (sparse.to - sparse.from) <= 26);
  assert.equal(sparse.to, 6);
  const short = latestLogicalRange(22, 950, 5);
  assert.ok(short.from < 0 && 22 / (short.to - short.from) > 0.5);
  assert.equal(short.to, 26);
  const narrow = latestLogicalRange(22, 290, 5);
  assert.ok(narrow.from < 0 && narrow.to === short.to);
});

// A rational oracle deliberately does not share the renderer's decimal parser,
// normalized-integer cache, or coordinate conversion.
function rational(value: string): { numerator: bigint; denominator: bigint; places: number } {
  const [mantissa, power = '0'] = value.toLowerCase().split('e');
  const [whole, fraction = ''] = mantissa!.split('.');
  const places = fraction.length - Number(power);
  const signed = BigInt(`${whole}${fraction}`);
  return places >= 0
    ? { numerator: signed, denominator: 10n ** BigInt(places), places }
    : { numerator: signed * 10n ** BigInt(-places), denominator: 1n, places };
}

function seeded(seed: number): () => number {
  return () => {
    seed ^= seed << 13; seed ^= seed >>> 17; seed ^= seed << 5;
    return seed >>> 0;
  };
}

function spelling(value: bigint, places: number, style: number): string {
  if (style % 3 === 0) return `${value}e-${places}`;
  const sign = value < 0n ? '-' : '+';
  const digits = (value < 0n ? -value : value).toString().padStart(places + 1, '0');
  const plain = places ? `${digits.slice(0, -places)}.${digits.slice(-places)}` : digits;
  return `${sign}${plain}${style % 3 === 1 ? '' : places ? '00' : '.00'}`;
}

function oracleUnits(value: string, places: number): bigint {
  const exact = rational(value);
  const scaled = exact.numerator * 10n ** BigInt(places);
  assert.equal(scaled % exact.denominator, 0n);
  return scaled / exact.denominator;
}

function assertExactOracle(values: string[], scale: ExactPlotScale): void {
  const coordinates = new Map<number, bigint>();
  for (const value of values) {
    const exact = oracleUnits(value, scale.places);
    const coordinate = scale.coordinate(value);
    const distance = exact - scale.origin;
    // Generated linear distances are safe integers; division is independent of
    // the production scientific-string conversion.
    const expected = scale.logarithmic
      ? Number(rational(value).numerator) / Number(rational(value).denominator)
      : Number(distance) / 10 ** scale.exponent;
    assert.ok(Math.abs(coordinate - expected) <= Math.abs(expected) * Number.EPSILON);
    if (coordinates.has(coordinate)) assert.equal(coordinates.get(coordinate), exact);
    coordinates.set(coordinate, exact);
    assert.equal(scale.format(coordinate), value);
  }
  const ordered = [...coordinates].sort((a, b) => a[0] - b[0]);
  for (let index = 1; index < ordered.length; index++) assert.ok(ordered[index - 1]![1] < ordered[index]![1]);
  assertRendererQuantum(scale);
}

test('seeded rational oracle preserves adjacent magnitudes, decimal spellings, ticks and scale renewal', () => {
  const random = seeded(0x51ca1e);
  for (let trial = 0; trial < 48; trial++) {
    const places = random() % 21;
    const magnitude = [0, 15, 30, 80, 200][trial % 5]!;
    const center = 10n ** BigInt(magnitude) * (trial % 2 ? -1n : 1n);
    const values = Array.from({ length: 24 }, (_, index) => spelling(center + BigInt(index * 8191 + random() % 100), places, random()));
    values.push(spelling(center, places, 0), spelling(center + 1n, places, 1));
    const tick = `1e-${places + 3}`;
    const scale = exactPlotScale(values, { tick });
    assert.equal(scale.places, places + 3);
    assert.equal(scale.origin, oracleUnits(values[0]!, scale.places));
    let largest = 0n;
    for (const value of values) {
      const offset = oracleUnits(value, scale.places) - scale.origin;
      const distance = offset < 0n ? -offset : offset;
      if (distance > largest) largest = distance;
    }
    let expectedExponent = 0;
    while (largest >= 1_000_000n) { largest /= 10n; expectedExponent++; }
    assert.equal(scale.exponent, expectedExponent);
    assertExactOracle(values, scale);
    const renewed = exactPlotScale([...values].reverse(), { previous: scale, tick });
    assert.equal(renewed.key, scale.key);
    assertExactOracle(values, renewed);
    const deeper = exactPlotScale(values, { previous: renewed, tick: `1e-${places + 4}` });
    assert.notEqual(deeper.key, renewed.key);
    assertExactOracle(values, deeper);
    const small = Array.from({ length: 20 }, (_, index) => spelling(BigInt(100_000 + index * 71 + random() % 50), places, random()));
    for (const options of [{ zero: true }, { log: true }]) {
      const bounded = exactPlotScale(small, options);
      assert.equal(bounded.origin, 0n);
      assertExactOracle(small, bounded);
    }
  }
});

test('cached coordinates retain last original spelling, arbitrary queries and exact rejection boundaries', () => {
  const aliases = ['1', '1.00', '1e0', '1'];
  const scale = exactPlotScale(aliases);
  assert.equal(scale.format(0), '1');
  for (const value of [...aliases, '+1.0', ...aliases].reverse()) {
    assert.equal(scale.coordinate(value), 0);
    assert.equal(scale.format(0), value);
  }
  assert.equal(scale.coordinate('1.01'), 1);
  assert.equal(scale.format(1), '1.01');
  assert.equal(scale.format(2), '1.02');
  assert.throws(() => scale.coordinate('1.001'), /resolution changed/);
  const random = seeded(0xc0111de);
  for (let index = 0; index < 24; index++) {
    const integer = 10n ** BigInt(22 + random() % 50);
    const adjacent = [(integer + 1n).toString(), (integer + 2n).toString()];
    assert.throws(() => exactPlotScale(['0', ...adjacent]), /distinct exact values collide/);
    assert.throws(() => exactPlotScale(adjacent, { log: true }), /distinct exact values collide/);
  }
  const bounded = exactPlotScale(['0', '1']);
  assert.equal(bounded.coordinate('1000000000000'), 1e12);
  assert.throws(() => bounded.coordinate('1000000000001'), /plotting range is too wide/);
  assert.equal(exactPlotScale(['1e100'], { log: true }).coordinate('1e100'), 1e100);
  assert.throws(() => exactPlotScale(['1e101'], { log: true }), /positive, representable/);
  const changed = exactPlotScale(['0', '1000000000001'], { previous: bounded });
  assert.notEqual(changed.key, bounded.key);
});

function oracleUpdate<T extends { time: number }>(before: readonly T[], next: readonly T[]) {
  if (!before.length || next.length < before.length || before.some((point, index) => point.time !== next[index]?.time)) return { reset: true, updates: [] };
  return { reset: false, updates: next.flatMap((point, index) => {
    const old = before[index];
    const equal = old && Object.keys(old).length === Object.keys(point).length
      && Object.keys(point).every(key => old[key as keyof T] === point[key as keyof T]);
    return equal ? [] : [{ point, historical: index < before.length - 1 }];
  }) };
}

test('seeded corrections, renewed bars and gaps match independent exact points and structural updates', () => {
  const random = seeded(0x6a9c0de);
  for (let trial = 0; trial < 16; trial++) {
    const make = (index: number) => {
      const open = 9_007_199_254_740_993_000n + BigInt(random() % 10_000);
      return bar(index, { open: spelling(open, 3, 1), high: spelling(open + 50n, 3, 1),
        low: spelling(open - 50n, 3, 1), close: spelling(open + BigInt(random() % 49), 3, 1),
        volume: spelling(BigInt(10_000 + random() % 10_000), 6, 1) });
    };
    const initial = Array.from({ length: 20 }, (_, index) => make(index * 2 + 2));
    const renewed = initial.map(candle => ({ ...candle }));
    const corrected = renewed.map((candle, index) => index === 3 || index === renewed.length - 1
      ? { ...candle, close: candle.high, volume: '0.025000' } : candle);
    const appended = [...corrected, make(42)];
    const filled = [...appended.slice(0, 1), make(3), ...appended.slice(1)];
    const prepended = [make(0), ...filled];
    const truncated = prepended.slice(0, 11);
    const recolored = truncated.map(candle => ({ ...candle }));
    const pages = [initial, renewed, corrected, appended, filled, prepended, truncated, recolored];
    let previous: PriceSeriesData | undefined;
    for (const candles of pages) {
      const palette = candles === recolored ? { up: '#22ff22', down: '#ff2222' } : colors;
      const data = priceSeriesData(candles, { ...palette, previous });
      const expectedPrices: PriceSeriesData['prices'] = [];
      const expectedVolumes: PriceSeriesData['volumes'] = [];
      const coordinate = (value: string, scale: ExactPlotScale) => Number(oracleUnits(value, scale.places) - scale.origin) / 10 ** scale.exponent;
      for (let index = 0; index < candles.length; index++) {
        const candle = candles[index]!;
        const preceding = candles[index - 1];
        if (preceding && BigInt(preceding.end_ns) < BigInt(candle.start_ns)) {
          const time = Number(BigInt(preceding.end_ns) / 1_000_000_000n) as UTCTimestamp;
          expectedPrices.push({ time }); expectedVolumes.push({ time });
        }
        const time = Number(BigInt(candle.start_ns) / 1_000_000_000n) as UTCTimestamp;
        const open = coordinate(candle.open, data.priceScale); const close = coordinate(candle.close, data.priceScale);
        expectedPrices.push({ time, open, high: coordinate(candle.high, data.priceScale), low: coordinate(candle.low, data.priceScale), close });
        expectedVolumes.push({ time, value: coordinate(candle.volume, data.volumeScale), color: close >= open ? palette.up : palette.down });
        assert.equal(data.exact.get(time), candle);
        assert.equal(data.priceScale.format(data.priceScale.coordinate(candle.close)), candle.close);
      }
      assert.deepEqual(data.prices, expectedPrices);
      assert.deepEqual(data.volumes, expectedVolumes);
      assert.deepEqual(data.times, expectedPrices.map(point => point.time));
      assert.equal(data.exact.size, candles.length);
      if (previous) {
        assert.deepEqual(seriesUpdate(previous.prices, data.prices), oracleUpdate(previous.prices, expectedPrices));
        assert.deepEqual(seriesUpdate(previous.volumes, data.volumes), oracleUpdate(previous.volumes, expectedVolumes));
        if (candles === renewed) {
          data.prices.forEach((point, index) => assert.equal(point, previous!.prices[index]));
          data.volumes.forEach((point, index) => assert.equal(point, previous!.volumes[index]));
        }
      }
      previous = data;
    }
  }
});

test('series updates preserve whitespace, enumerable extensions and historical classification', () => {
  const before = [{ time: 1, value: 2, color: 'green' }, { time: 2 }];
  const next = [{ time: 1, value: 2, color: 'red' }, { time: 2, value: 3 }, { time: 3 }];
  assert.deepEqual(seriesUpdate(before, next), oracleUpdate(before, next));
  assert.deepEqual(seriesUpdate(next, [{ time: 1 }, ...next.slice(1)]), oracleUpdate(next, [{ time: 1 }, ...next.slice(1)]));
  const extended = [{ time: 1, custom: undefined }];
  assert.deepEqual(seriesUpdate([{ time: 1 }], extended), oracleUpdate([{ time: 1 }], extended));
  assert.equal(seriesUpdate(next, [next[1]!, next[0]!, next[2]!]).reset, true);
});
