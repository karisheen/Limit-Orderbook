import { createHash } from 'node:crypto';
import { performance } from 'node:perf_hooks';
import { resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

// Run from frontend so Node resolves the existing tsx installation:
//   node --import tsx ../tools/measure_price_series.mjs
//   node --import tsx ../tools/measure_price_series.mjs /absolute/baseline/price-series.ts
// Optional fixed workload controls: --samples=21 --batch=2 --warmup=6
// No browser, network, file writes, dependencies, timing assertions or adaptive loops.
// Compare separate runs with identical Node, machine, flags and fixture checksums.
const args = process.argv.slice(2);
const modulePaths = args.filter(value => !value.startsWith('--'));
if (modulePaths.length > 1) throw new Error('Expected at most one explicit price-series module path');
const settings = { samples: 21, batch: 2, warmup: 6 };
for (const argument of args.filter(value => value.startsWith('--'))) {
  const match = /^--(samples|batch|warmup)=(\d+)$/.exec(argument);
  if (!match) throw new Error(`Unknown argument: ${argument}`);
  const value = Number(match[2]);
  if (!Number.isSafeInteger(value) || value < 1 || value > 1000) throw new Error('Workload controls must be integers from 1 through 1000');
  settings[match[1]] = value;
}
const moduleURL = modulePaths.length ? pathToFileURL(resolve(modulePaths[0])) : new URL('../frontend/src/price-series.ts', import.meta.url);
const { priceSeriesData, seriesUpdate } = await import(moduleURL.href);
if (typeof priceSeriesData !== 'function' || typeof seriesUpdate !== 'function') throw new Error('Module must export priceSeriesData and seriesUpdate');
const seed = 0x51ca1e;
const colors = { up: '#32b78b', down: '#e56572' };
const minute = 60_000_000_000n;
const origin = 1_704_067_200_000_000_000n;

function decimal(units, places) {
  const sign = units < 0n ? '-' : '';
  const digits = (units < 0n ? -units : units).toString().padStart(places + 1, '0');
  return `${sign}${digits.slice(0, -places)}.${digits.slice(-places)}`;
}

function fixture(count) {
  let state = seed;
  const random = () => {
    state ^= state << 13; state ^= state >>> 17; state ^= state << 5;
    return state >>> 0;
  };
  return Array.from({ length: count }, (_, index) => {
    const bucket = BigInt(index + Math.floor(index / 61));
    // Varied eight-place prices, eighteen-place base volume, up/down bars and
    // deterministic missing native buckets. No rounded floating-point source data.
    const open = 6_420_000_000_000n + BigInt(random() % 100_000) * 10_000n + BigInt(index);
    const close = open + BigInt((random() % 10_001) - 5_000) * 100n;
    const high = (close > open ? close : open) + BigInt(1 + random() % 1000) * 100n;
    const low = (close < open ? close : open) - BigInt(1 + random() % 1000) * 100n;
    return { start_ns: (origin + bucket * minute).toString(), end_ns: (origin + (bucket + 1n) * minute).toString(),
      open: decimal(open, 8), high: decimal(high, 8), low: decimal(low, 8), close: decimal(close, 8),
      volume: decimal(BigInt(100_000_000 + random() % 900_000_000) * 1_000_000_000n, 18), closed: index < count - 1 };
  });
}

function checksum(result) {
  const hash = createHash('sha256');
  const { data, prices, volumes } = result;
  hash.update(JSON.stringify({ prices: data.prices, volumes: data.volumes, times: data.times,
    priceKey: data.priceScale.key, volumeKey: data.volumeScale.key,
    quanta: [data.priceScale.minMove, data.priceScale.base, data.volumeScale.minMove, data.volumeScale.base],
    priceUpdate: prices, volumeUpdate: volumes }));
  for (const [time, candle] of data.exact) hash.update(JSON.stringify([time, candle]));
  // Inspection labels participate too; all checksum work stays outside timings.
  for (const point of data.prices) if ('open' in point) {
    hash.update(JSON.stringify([data.priceScale.format(point.open), data.priceScale.format(point.high),
      data.priceScale.format(point.low), data.priceScale.format(point.close)]));
  }
  for (const point of data.volumes) if ('value' in point) hash.update(data.volumeScale.format(point.value));
  return hash.digest('hex');
}

const rows = [];
let consumed = 0;
for (const count of [300, 1500]) {
  const initial = fixture(count);
  const previous = priceSeriesData(initial, colors);
  const renewed = initial.map(candle => ({ ...candle }));
  const corrections = new Set([7, Math.floor(count / 2), count - 1]);
  const corrected = renewed.map((candle, index) => corrections.has(index)
    ? { ...candle, close: candle.high, volume: decimal(BigInt(1_100_000_000 + index) * 1_000_000_000n, 18) } : candle);
  const appended = [...corrected, fixture(count + 1)[count]];
  const cases = [
    { name: 'new', candles: initial },
    { name: 'renewed', candles: renewed, previous },
    { name: 'historical-and-forming-corrections', candles: corrected, previous },
    { name: 'corrected-and-appended', candles: appended, previous },
  ];
  for (const scenario of cases) {
    const options = { ...colors, previous: scenario.previous };
    const run = () => {
      const data = priceSeriesData(scenario.candles, options);
      return { data, prices: seriesUpdate(scenario.previous?.prices ?? [], data.prices),
        volumes: seriesUpdate(scenario.previous?.volumes ?? [], data.volumes) };
    };
    const expectedChecksum = checksum(run());
    for (let index = 0; index < settings.warmup; index++) {
      const result = run();
      consumed += result.data.prices.length + result.prices.updates.length + result.volumes.updates.length;
    }
    const durations = [];
    let result;
    for (let sample = 0; sample < settings.samples; sample++) {
      const start = performance.now();
      for (let iteration = 0; iteration < settings.batch; iteration++) result = run();
      durations.push((performance.now() - start) / settings.batch);
      consumed += result.data.prices.length + result.prices.updates.length + result.volumes.updates.length;
    }
    const actualChecksum = checksum(result);
    if (actualChecksum !== expectedChecksum) throw new Error(`Nondeterministic preparation: ${count}/${scenario.name}`);
    durations.sort((a, b) => a - b);
    rows.push({ bars: scenario.candles.length, scenario: scenario.name, points: result.data.prices.length,
      median_ms: durations[Math.floor(durations.length / 2)], p95_ms: durations[Math.ceil(durations.length * 0.95) - 1],
      checksum: actualChecksum });
  }
}
console.log(JSON.stringify({ module: fileURLToPath(moduleURL), node: process.version, seed, ...settings,
  method: 'Fixed synthetic fixtures; per-case warmup; batched priceSeriesData plus both seriesUpdate calls; fixture creation and SHA-256 outside timing; nearest-rank median/p95 milliseconds per preparation; no forced GC or timed assertions.',
  consumed, results: rows }, null, 2));
