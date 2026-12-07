import { test } from 'node:test';
import assert from 'node:assert/strict';
import { CHART_LIMITS, boundedSize, chartRowViewport, footprintCenterRow, intensity, liquidityRasterRows, liquidityTileKey, observedBucketClose, observedPriceAdmission, observedPriceUnavailable, plotNumber, plotTradeInWindow, priceCellIndex, priceRowProjector, profileQuantityMaximum, profileQuantityScale, profileQuantityTicks, rowAt, sampledColumnMark, shiftedRange, timeAt, timeFraction, tradeRadius, zoomedRange } from './market-charts-model.ts';
import type { Frame, Instrument, VisualGrid } from './api.ts';

test('large source clocks preserve visible nanosecond offsets without wall-clock conversion', () => {
  const start = '9007199254740993000000001';
  const end = '9007199254740993000001001';
  assert.equal(timeFraction('9007199254740993000000501', start, end), 0.5);
  assert.equal(timeAt(0.5, start, end), '9007199254740993000000501');
  assert.equal(timeAt(0, start, end), start);
  assert.equal(timeAt(1, start, end), end);
});

test('panning preserves exact window width and never requests a negative source clock', () => {
  const range = { start_ns: '9007199254740993000000001', end_ns: '9007199254740993000001001' };
  assert.deepEqual(shiftedRange(range, 0.25), { start_ns: '9007199254740993000000251', end_ns: '9007199254740993000001251' });
  assert.deepEqual(shiftedRange({ start_ns: '10', end_ns: '110' }, -1), { start_ns: '0', end_ns: '100' });
});

test('time zoom remains anchored and bounded to one through 600 actual sampling buckets', () => {
  assert.deepEqual(zoomedRange({ start_ns: '1000', end_ns: '2000' }, 0.25, 0.5, '100'), { start_ns: '1125', end_ns: '1625' });
  const minimum = zoomedRange({ start_ns: '1000', end_ns: '2000' }, 0.5, 0.001, '100');
  assert.equal(BigInt(minimum.end_ns) - BigInt(minimum.start_ns), 100n);
  const maximum = zoomedRange({ start_ns: '1000', end_ns: '2000' }, 0.5, 1000, '100');
  assert.equal(BigInt(maximum.end_ns) - BigInt(maximum.start_ns), 60_000n);
  const coarse = zoomedRange({ start_ns: '0', end_ns: '1600000000000' }, 0.5, 1.25, '10000000000');
  assert.equal(BigInt(coarse.end_ns) - BigInt(coarse.start_ns), 1_800_000_000_000n);
});

test('unknown coverage stays distinct from exact observed zero and fixed saturation never follows incoming extrema', () => {
  assert.equal(intensity(null, 10), null);
  assert.equal(intensity('0', 10), 0);
  assert.equal(intensity('5', 10), 0.5);
  assert.equal(intensity('500000', 10), 1);
  assert.equal(plotNumber('1e999'), null);
});

test('print radii have a fixed native-base cap independent of resting liquidity intensity', () => {
  assert.equal(tradeRadius('2', 8), 5.5);
  assert.equal(intensity('2', 100), 0.02);
  assert.equal(tradeRadius('2'), 9);
  assert.equal(tradeRadius('0', 8), 2);
  assert.equal(tradeRadius(null, 8), 2);
  assert.equal(tradeRadius('80000', 8), 9);
  assert.equal(tradeRadius('2', 2), 9);
});

test('compact liquidity retains every occupied native bid or ask row instead of nearest-neighbor row loss', () => {
  for (const side of [0, 1] as const) {
    for (let occupied = 0; occupied < 128; occupied++) {
      const cells: [string | null, string | null][] = Array.from({ length: 128 }, () => ['0', '0']);
      cells[occupied]![side] = '7';
      const raster = liquidityRasterRows(cells, 0, 128, 14, 2, 10);
      const pixel = occupied < 64 ? 1 : 0;
      assert.equal(raster.top, 14);
      assert.equal(raster.rows.length, 2);
      assert.equal(raster.rows[pixel]![side === 0 ? 'bid' : 'ask'], 0.7);
      assert.equal(raster.rows[pixel]![side === 0 ? 'ask' : 'bid'], 0);
    }
  }
});

test('compact liquidity retains both sides and their normalized maxima without summing quantities', () => {
  const cells = [['2', '0'], ['8', '0'], ['0', '6'], ['0', '4']] as const;
  assert.deepEqual(liquidityRasterRows(cells, 0, 4, 0, 1, 10), {
    top: 0,
    rows: [{ bid: 0.8, ask: 0.6, bidUnknown: false, askUnknown: false }],
  });
  assert.deepEqual(liquidityRasterRows(cells, 0, 4, 0, 1, 4).rows, [
    { bid: 1, ask: 1, bidUnknown: false, askUnknown: false },
  ]);
});

test('compact liquidity preserves unknown contributor masks separately from known zero and known peaks', () => {
  const cells = [[null, '0'], ['0', '0'], ['5', null], [null, '3'], [null, '0'], ['1e999', '0']] as const;
  assert.deepEqual(liquidityRasterRows(cells, 0, 6, 0, 3, 10).rows, [
    { bid: null, ask: 0, bidUnknown: true, askUnknown: false },
    { bid: 0.5, ask: 0.3, bidUnknown: true, askUnknown: true },
    { bid: 0, ask: 0, bidUnknown: true, askUnknown: false },
  ]);
  assert.deepEqual(liquidityRasterRows([['0', null], ['0', null]], 0, 2, 0, 1, 10).rows, [
    { bid: 0, ask: null, bidUnknown: false, askUnknown: true },
  ]);
});

test('compact liquidity maps fractional DPR geometry by native row centers into top-to-bottom physical pixels', () => {
  const cells = [['1', '0'], ['2', '0'], ['3', '0'], ['4', '0'], ['5', '0'], ['6', '0'], ['7', '0'], ['8', '0']] as const;
  const dpr = 1.25;
  assert.deepEqual(liquidityRasterRows(cells, 0, 8, 2.8 * dpr, 2 * dpr, 10), {
    top: 3,
    rows: [
      { bid: 0.8, ask: 0, bidUnknown: false, askUnknown: false },
      { bid: 0.6, ask: 0, bidUnknown: false, askUnknown: false },
      { bid: 0.3, ask: 0, bidUnknown: false, askUnknown: false },
    ],
  });
});

test('compact liquidity crops only the requested native rows and clamps source and backing bounds', () => {
  const cells = [['999', '999'], ['1', '0'], ['2', '0'], ['3', '0'], ['4', '0'], ['999', '999']] as const;
  assert.deepEqual(liquidityRasterRows(cells, 1, 4, 0, 2, 10).rows, [
    { bid: 0.4, ask: 0, bidUnknown: false, askUnknown: false },
    { bid: 0.2, ask: 0, bidUnknown: false, askUnknown: false },
  ]);
  assert.deepEqual(liquidityRasterRows(cells, -10, 1, 0, 1, 10).rows, [
    { bid: 1, ask: 1, bidUnknown: false, askUnknown: false },
  ]);
  assert.deepEqual(liquidityRasterRows(cells, 4.9, 99, 0, 1, 1000).rows, [
    { bid: 0.999, ask: 0.999, bidUnknown: false, askUnknown: false },
  ]);
  const oversized: [string | null, string | null][] = Array.from({ length: CHART_LIMITS.rows + 1 }, () => ['0', '0']);
  oversized[CHART_LIMITS.rows] = ['999', '999'];
  assert.deepEqual(liquidityRasterRows(oversized, 0, oversized.length, 0, 1, 10).rows, [
    { bid: 0, ask: 0, bidUnknown: false, askUnknown: false },
  ]);
  const bounded = liquidityRasterRows(oversized, 0, oversized.length, 0.75, CHART_LIMITS.height * 10, 10);
  assert.equal(bounded.top, 0);
  assert.equal(bounded.rows.length, CHART_LIMITS.height);
});

test('compact liquidity rejects nonfinite or empty geometry without allocating raster rows', () => {
  const cells = [['1', '2']] as const;
  for (const invalid of [NaN, Infinity, -Infinity]) {
    assert.deepEqual(liquidityRasterRows(cells, invalid, 1, 0, 1, 10).rows, []);
    assert.deepEqual(liquidityRasterRows(cells, 0, invalid, 0, 1, 10).rows, []);
    assert.deepEqual(liquidityRasterRows(cells, 0, 1, invalid, 1, 10), { top: 0, rows: [] });
    assert.deepEqual(liquidityRasterRows(cells, 0, 1, 0, invalid, 10).rows, []);
  }
  for (const empty of [0, -1, 0.5]) {
    assert.deepEqual(liquidityRasterRows(cells, 0, empty, 0, 1, 10).rows, []);
  }
  for (const height of [0, -1]) {
    assert.deepEqual(liquidityRasterRows(cells, 0, 1, 0, height, 10).rows, []);
  }
  assert.deepEqual(liquidityRasterRows(cells, 1, 1, 0, 1, 10).rows, []);
  assert.deepEqual(liquidityRasterRows([], 0, 1, 0, 1, 10).rows, []);
  assert.deepEqual(liquidityRasterRows(cells, 0, 1, Number.MAX_VALUE, 1, 10).rows, []);
});

test('compact liquidity rejects backing coordinates beyond exact integer pixel geometry', () => {
  assert.deepEqual(liquidityRasterRows([['1', '2']], 0, 1, Number.MAX_SAFE_INTEGER, CHART_LIMITS.height, 10).rows, []);
});

test('fractional compact bounds retain the extra physical edge pixel beyond the source row count', () => {
  const cells: [string | null, string | null][] = Array.from({ length: CHART_LIMITS.rows }, () => ['0', '0']);
  cells[0] = ['7', '0'];
  cells[CHART_LIMITS.rows - 1] = ['0', '9'];
  const raster = liquidityRasterRows(cells, 0, cells.length, 0.9, cells.length - 0.1, 10);
  assert.equal(raster.top, 0);
  assert.equal(raster.rows.length, CHART_LIMITS.rows + 1);
  assert.equal(raster.rows[CHART_LIMITS.rows]!.bid, 0.7);
  assert.equal(raster.rows[1]!.ask, 0.9);
  assert.deepEqual(raster.rows[0], { bid: null, ask: null, bidUnknown: false, askUnknown: false });
});

test('cursor selects existing exact price rows at both viewport boundaries', () => {
  const prices = ['9007199254740993.00000001', '9007199254740993.00000002'];
  assert.equal(prices[rowAt(0, prices.length)], prices[1]);
  assert.equal(prices[rowAt(1, prices.length)], prices[0]);
  assert.equal(rowAt(-10, 256), 255);
  assert.equal(rowAt(10, 256), 0);
});

test('linked native prices select their containing chart bucket without rounding across viewport boundaries', () => {
  const view = { price_min: '9007199254740993.00000001', price_step: '0.00000002', rows: 2 };
  assert.equal(priceCellIndex(view, '9007199254740993.00000001'), 0);
  assert.equal(priceCellIndex(view, '9007199254740993.00000002'), 0);
  assert.equal(priceCellIndex(view, '9007199254740993.00000003'), 1);
  assert.equal(priceCellIndex(view, '9007199254740993.000000049999999999'), 1);
  assert.equal(priceCellIndex(view, '9007199254740993.000000009999999999'), -1);
  assert.equal(priceCellIndex(view, '9007199254740993.00000005'), -1);
});

test('canvas backing allocation stays bounded at high DPR and oversized panes', () => {
  for (const [width, height, dpr] of [[1440, 900, 3], [8000, 8000, 8], [320, 200, 1], [0, 0, 2]]) {
    const size = boundedSize(width!, height!, dpr!);
    assert.ok(size.pixelWidth > 0 && size.pixelWidth <= CHART_LIMITS.width);
    assert.ok(size.pixelHeight > 0 && size.pixelHeight <= CHART_LIMITS.height);
    assert.ok(size.ratio <= CHART_LIMITS.dpr);
  }
});

test('immutable liquidity tiles survive unrelated market updates but not grid, quality or contrast changes', () => {
  const view = { generation: '7', grid_id: 'grid-a', price_min: '100', price_step: '0.5', rows: 32 };
  const column = { segment_id: 'segment-a', liquidity_hash: 'book-evidence-a', eligible: true };
  const original = liquidityTileKey(view, column, 10);
  assert.notEqual(liquidityTileKey(view, { ...column, liquidity_hash: 'book-evidence-b' }, 10), original);
  assert.notEqual(liquidityTileKey(view, { ...column, eligible: false }, 10), original);
  assert.notEqual(liquidityTileKey(view, { ...column, segment_id: 'segment-b' }, 10), original);
  assert.notEqual(liquidityTileKey({ ...view, price_min: '101' }, column, 10), original);
  assert.notEqual(liquidityTileKey({ ...view, generation: '8' }, column, 10), original);
  assert.notEqual(liquidityTileKey(view, column, 20), original);
});

test('stable price projection does not collapse adjacent tiny decimals at a large world origin', () => {
  const row = priceRowProjector('9007199254740993.00000001', '0.00000001');
  assert.equal(row('9007199254740993.00000001'), 0);
  assert.equal(row('9007199254740993.00000002'), 1);
  assert.equal(row('9007199254740993'), -1);
  assert.equal(priceRowProjector('1E-30', '1E-32')('1.01E-30'), 1);
});

function footprintGrid(footprints: VisualGrid['footprints'] = [], overrides: Partial<VisualGrid> = {}): VisualGrid {
  return {
    version: '1', generation: '1', grid_id: 'grid', instrument_id: 'exact', clock_id: 'clock', view_id: 'view', published_mono_ns: '1',
    quantity_unit: 'base', sampling: 'fixed', price_step: '1', price_min: '100', prices: Array.from({ length: 32 }, (_, row) => String(100 + row)), rows: 32,
    bucket_ns: '1000000000', start_ns: '0', end_ns: '6000000000', now_ns: '6000000000', retained_start_ns: '0',
    step_options: ['1'], columns: [], trades: [], profile: [], footprints,
    time_axis: { version: '1', basis: 'receive_mono_highwater', projection: 'piecewise_receive_pair_v1', source_identity: 'source',
      clock_id: 'clock', scope_id: null, available_start_ns: null, available_end_ns: null, offset_change_threshold_ns: '1000000',
      segments: [], last_unapplied_pair: null, reasons: ['clock_time_unavailable'] },
    reasons: [], truncated: false, complete_window: true, replace: true, next_after: null, ...overrides,
  };
}

test('profile initial quantity fit uses the maximum rendered individual buy, sell or unknown lane', () => {
  const profile = [
    { price: '100', buy_base: '0.001200', sell_base: '0.002', unknown_base: '0.00340' },
    { price: '101', buy_base: '0.00450', sell_base: '0', unknown_base: '0' },
    { price: '999', buy_base: '999', sell_base: '999', unknown_base: '999' },
  ];
  const view = footprintGrid([], { profile });
  const original = JSON.stringify(view);
  assert.equal(profileQuantityMaximum(view), 0.0045);
  const fit = profileQuantityScale(null, view, 'session');
  assert.equal(fit.ceiling, 0.0045);
  assert.equal(fit.kind, 'fit');
  assert.equal(fit.fittedViewId, view.view_id);
  assert.equal(JSON.stringify(view), original, 'exact native strings and query fields stay untouched');
  assert.equal(profileQuantityMaximum(footprintGrid([], { profile: [{ price: '100', buy_base: '0', sell_base: '2', unknown_base: '7' }] })), 7);
  assert.equal(profileQuantityMaximum(footprintGrid([], { profile: Array.from({ length: CHART_LIMITS.rows + 1 }, (_, index) => ({ price: '100', buy_base: index === CHART_LIMITS.rows ? '999' : '1', sell_base: '0', unknown_base: '0' })) })), 1);
});

test('profile fit and exact manual cap hold across data, grid and window changes until explicit refit', () => {
  const view = footprintGrid([], { profile: [{ price: '100', buy_base: '2', sell_base: '3', unknown_base: '1' }] });
  const fit = profileQuantityScale(null, view, 'session');
  const incoming = { ...view, view_id: 'next', grid_id: 'next-grid', end_ns: '9000000000', price_step: '2', profile: [{ price: '100', buy_base: '50', sell_base: '40', unknown_base: '0' }] };
  assert.strictEqual(profileQuantityScale(fit, incoming, 'session'), fit);
  const manual = profileQuantityScale(fit, view, 'session', 0.0123456789);
  assert.equal(manual.ceiling, 0.0123456789);
  assert.equal(manual.kind, 'manual');
  assert.strictEqual(profileQuantityScale(manual, incoming, 'session'), manual);
  const refit = profileQuantityScale(manual, incoming, 'session', 'fit');
  assert.equal(refit.ceiling, 50);
  assert.equal(refit.fittedViewId, 'next');
  assert.equal(profileQuantityScale(fit, view, 'session', 1e15).ceiling, 1e15, 'manual cap is not resting contrast clamping');
});

test('profile fit resets only at a new session, generation, instrument, source or clock scope', () => {
  const view = footprintGrid([], { profile: [{ price: '100', buy_base: '5', sell_base: '0', unknown_base: '0' }] });
  const held = profileQuantityScale(null, view, 'session', 17);
  for (const changed of [
    { ...view, generation: '2' }, { ...view, instrument_id: 'other' }, { ...view, clock_id: 'other' },
    { ...view, time_axis: { ...view.time_axis, source_identity: 'other' } },
    { ...view, time_axis: { ...view.time_axis, scope_id: 'other' } },
  ]) assert.equal(profileQuantityScale(held, changed, 'session').ceiling, 5);
  assert.equal(profileQuantityScale(held, view, 'other-session').ceiling, 5);
  const empty = profileQuantityScale(null, footprintGrid(), 'session');
  assert.equal(empty.ceiling, 1);
  assert.equal(empty.kind, 'awaiting');
  assert.equal(empty.fittedViewId, null);
  assert.strictEqual(profileQuantityScale(empty, footprintGrid(), 'session'), empty);
  const first = profileQuantityScale(empty, view, 'session');
  assert.equal(first.ceiling, 5);
  assert.equal(first.kind, 'fit');
  const manualBeforeData = profileQuantityScale(empty, footprintGrid(), 'session', 17);
  assert.strictEqual(profileQuantityScale(manualBeforeData, view, 'session'), manualBeforeData);
  assert.equal(profileQuantityScale(held, { ...view, quantity_unit: 'other-unit' }, 'session').ceiling, 5);
});

test('profile quantity ticks use measured extents without duplicates or collisions at narrow and desktop widths', () => {
  const measure = (label: string) => [...label].reduce((width, char) => width + (char === '1' ? 4 : 8), 0);
  for (const ceiling of [0.0045, 123456789, 1e-15, 1e15]) {
    for (const width of [390 - 112, 1168, 1808]) {
      const ticks = profileQuantityTicks(ceiling, 'BTC', width, measure);
      assert.ok(ticks.length > 1);
      assert.equal(new Set(ticks.map(tick => tick.label)).size, ticks.length);
      for (let index = 0; index < ticks.length; index++) {
        const tick = ticks[index]!;
        assert.ok(tick.left >= 0 && tick.left + measure(tick.label) <= width);
        if (index) {
          const previous = ticks[index - 1]!;
          assert.ok(tick.left >= previous.left + measure(previous.label) + 10);
        }
      }
    }
  }
  assert.ok(profileQuantityTicks(0.0045, 'BTC', 278, measure).length < 5);
  assert.deepEqual(profileQuantityTicks(1, 'BTC', 1, measure), []);
});

function footprint(price: string, quantities: Partial<VisualGrid['footprints'][number]> = {}): VisualGrid['footprints'][number] {
  return { time_ns: '1000000000', price, buy_base: '1', sell_base: '0', unknown_base: '0', ...quantities };
}

test('initial footprint crop centers the actual occupied span without weighting, aggregation or invented cells', () => {
  const view = footprintGrid([footprint('104', { buy_base: '0.00000000000000000001' }), footprint('110', { buy_base: '999999999999999999999' })]);
  const before = structuredClone(view);
  assert.equal(footprintCenterRow(view), 7);
  assert.deepEqual(chartRowViewport(view, 'footprint', 240, null, false), { first: 2, count: 12 });
  assert.deepEqual(view, before);
  const empty = footprintGrid();
  assert.equal(footprintCenterRow(empty), null);
  assert.deepEqual(chartRowViewport(empty, 'footprint', 240, null, false), { first: 10, count: 12 });
});

test('an omitted older outlier cannot center the initial footprint crop away from paintable cells', () => {
  const paintable = Array.from({ length: CHART_LIMITS.footprints }, () => footprint('100'));
  const view = footprintGrid([footprint('131'), ...paintable]);
  const crop = chartRowViewport(view, 'footprint', 240, null, false);
  assert.equal(footprintCenterRow(view), 0);
  assert.deepEqual(crop, { first: 0, count: 12 });
  assert.deepEqual(crop, chartRowViewport(footprintGrid(paintable), 'footprint', 240, null, false));
  const visibleCells = view.footprints.slice(-CHART_LIMITS.footprints).filter((cell) => {
    const row = priceCellIndex(view, cell.price);
    return row >= crop.first && row < crop.first + crop.count;
  });
  assert.equal(visibleCells.length, CHART_LIMITS.footprints);
  assert.deepEqual(visibleCells, paintable);
});

test('footprint occupancy ignores malformed, empty and off-grid cells using exact native price membership', () => {
  const view = footprintGrid([
    footprint('invalid'), footprint('99.99999999999999999999'), footprint('132'),
    footprint('100', { buy_base: '0', sell_base: '0', unknown_base: '0' }),
    footprint('101', { buy_base: 'NaN' }),
    footprint('109.99999999999999999999', { buy_base: '0', unknown_base: '1e-30' }),
  ]);
  assert.equal(footprintCenterRow(view), 9);
  assert.equal(footprintCenterRow(footprintGrid(view.footprints.slice(0, -1))), null);
  const large = footprintGrid([footprint('9007199254740993.00000002'), footprint('9007199254740993.00000004')], {
    price_min: '9007199254740993.00000001', price_step: '0.00000001',
  });
  assert.equal(footprintCenterRow(large), 2);
});

test('footprint resize changes row count around a held native center rather than refitting incoming flow', () => {
  const view = footprintGrid([footprint('127')]);
  assert.deepEqual(chartRowViewport(view, 'footprint', 240, 15.5, false), { first: 10, count: 12 });
  assert.deepEqual(chartRowViewport(view, 'footprint', 280, 15.5, false), { first: 9, count: 14 });
  assert.deepEqual(chartRowViewport(view, 'footprint', 360, 15.5, false), { first: 7, count: 18 });
  assert.deepEqual(chartRowViewport(view, 'footprint', 240, null, false), { first: 20, count: 12 });
  assert.deepEqual(chartRowViewport(view, 'footprint', 640, 15.5, false), { first: 0, count: 32 });
});

test('footprint crop clamps at both edges while navigation and hit geometry can reach every native row', () => {
  const view = footprintGrid();
  const low = chartRowViewport(view, 'footprint', 240, -10, false);
  const high = chartRowViewport(view, 'footprint', 240, 100, false);
  assert.deepEqual(low, { first: 0, count: 12 });
  assert.deepEqual(high, { first: 20, count: 12 });
  assert.equal(low.first + rowAt(1, low.count), 0);
  assert.equal(high.first + rowAt(0, high.count), 31);
  for (const height of [0, -20, 19, NaN, Infinity]) {
    assert.deepEqual(chartRowViewport(view, 'footprint', height, 31, false), { first: 31, count: 1 });
  }
  assert.deepEqual(chartRowViewport(view, 'footprint', 259, NaN, false), { first: 10, count: 12 });
  for (let center = 0; center < view.rows; center++) {
    const crop = chartRowViewport(view, 'footprint', 240, center, false);
    assert.ok(crop.first <= center && center < crop.first + crop.count);
  }
});

test('explicit footprint overview and other modes retain the complete native grid at any pane height', () => {
  const view = footprintGrid([footprint('104')]);
  assert.deepEqual(chartRowViewport(view, 'footprint', 1, 4, true), { first: 0, count: 32 });
  for (const mode of ['heatmap', 'candles', 'profile', 'cvd', 'ofi'] as const) {
    assert.deepEqual(chartRowViewport(view, mode, 1, 4, false), { first: 0, count: 32 });
  }
});

function observedGrid(): { view: VisualGrid; column: VisualGrid['columns'][number] } {
  const view = footprintGrid();
  view.time_axis = { ...view.time_axis, scope_id: 'admitted-scope', available_start_ns: '0', available_end_ns: view.now_ns, reasons: [] };
  const column: VisualGrid['columns'][number] = {
    id: 'observed', time_ns: '1000000000', end_ns: '2000000000', segment_id: 'segment',
    asof: { session_id: 'recorded', ingest_ordinal: '4', event_index: '0', clock_id: 'clock', receive_mono_ns: '1000000000', receive_wall_ns: '1000000000', exchange_event_wall_ns: null },
    eligible: false, reasons: ['depth_unavailable'], liquidity_hash: 'depth', cells: [], best_bid: null, best_ask: null, cvd: null, ofi: null,
    candle: { open: '103', high: '105', low: '102', close: '104', volume: '2', eligible: true, reasons: [] },
  };
  view.columns = [column];
  return { view, column };
}

test('resting and BBO sample marks never stretch to bucket ends or across unobserved silence', () => {
  const { view, column } = observedGrid();
  column.eligible = true;
  column.asof!.receive_mono_ns = '500000000';
  const area = { x: 12, y: 14, width: 600, height: 300 };
  assert.deepEqual(sampledColumnMark(view, column, area), { left: 112, width: 2 });
  assert.deepEqual(sampledColumnMark(view, { ...column, end_ns: '6000000000' }, area), { left: 112, width: 2 });
  assert.deepEqual(sampledColumnMark(view, { ...column, time_ns: '5000000000', end_ns: '6000000000' }, area), { left: 512, width: 2 });
  assert.deepEqual(sampledColumnMark({ ...view, end_ns: '12000000000' }, column, area), { left: 62, width: 2 });
  assert.equal(sampledColumnMark(view, { ...column, eligible: false }, area), null);
  assert.equal(sampledColumnMark(view, { ...column, asof: null }, area), null);
  assert.equal(sampledColumnMark(view, { ...column, time_ns: view.end_ns }, area), null);
  assert.equal(sampledColumnMark({ ...view, now_ns: '999999999' }, column, area), null);
  assert.equal(sampledColumnMark(view, { ...column, asof: { ...column.asof!, clock_id: 'other' } }, area), null);
  assert.equal(sampledColumnMark(view, { ...column, asof: { ...column.asof!, receive_mono_ns: '1000000001' } }, area), null);
});

test('print admission keeps unknown mass, history and overlapping prints independent of book availability', () => {
  const { view, column } = observedGrid();
  const trade: VisualGrid['trades'][number] = {
    id: 'print', time_ns: column.time_ns, price: '104', base_quantity: null,
    taker_side: 'unknown', asof: column.asof!, segment_id: column.segment_id, is_subscription_history: true,
  };
  assert.equal(column.eligible, false);
  assert.equal(plotTradeInWindow(view, trade), true);
  assert.equal(plotTradeInWindow(view, { ...trade, id: 'overlapping-print', base_quantity: '0', is_subscription_history: false }), true);
  // A nonadvancing receive reference can precede the window; its admitted highwater
  // time is still inside. Never reinterpret the original reference as a plotted time.
  assert.equal(plotTradeInWindow({ ...view, start_ns: trade.time_ns }, { ...trade, asof: { ...trade.asof, receive_mono_ns: '500000000' } }), true);
  assert.equal(plotTradeInWindow(view, { ...trade, time_ns: view.end_ns }), false);
  assert.equal(plotTradeInWindow({ ...view, start_ns: '1000000001' }, trade), false);
  assert.equal(plotTradeInWindow({ ...view, now_ns: '999999999' }, trade), false);
  assert.equal(plotTradeInWindow(view, { ...trade, asof: { ...trade.asof, clock_id: 'other' } }), false);
  assert.equal(plotTradeInWindow(view, { ...trade, asof: { ...trade.asof, receive_mono_ns: '6000000001' } }), false);
});

test('observed close uses eligible native candles independently of depth eligibility and keeps exact text', () => {
  const { view, column } = observedGrid();
  assert.equal(observedPriceUnavailable(view), null);
  assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), '104');
  column.eligible = true;
  column.candle!.eligible = false;
  column.candle!.reasons = ['trailing_partial_history'];
  assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), null);
  column.candle = null;
  assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), null);
});

test('observed close rejects incompatible native clock and missing source scope', () => {
  for (const field of ['clock_id', 'source_identity', 'scope_id'] as const) {
    const { view, column } = observedGrid();
    view.time_axis[field] = field === 'clock_id' ? 'foreign-clock' : '';
    assert.notEqual(observedPriceUnavailable(view), null);
    assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), null);
  }
  const { view, column } = observedGrid();
  column.asof!.clock_id = 'foreign-clock';
  assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), null);
});

test('observed close rejects future, unadmitted and out-of-window bucket boundaries', () => {
  for (const bound of ['now_ns', 'end_ns', 'available_end_ns'] as const) {
    const { view, column } = observedGrid();
    if (bound === 'available_end_ns') view.time_axis.available_end_ns = '1999999999';
    else view[bound] = '1999999999';
    assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), null, bound);
  }
  const { view, column } = observedGrid();
  column.asof!.receive_mono_ns = '2000000001';
  assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), null);
  column.asof!.receive_mono_ns = '1000000000';
  view.start_ns = '1000000001';
  assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), null);
});

test('observed close excludes offscreen exact price rows without rounding large origins', () => {
  const { view, column } = observedGrid();
  view.price_min = '10000000000000000';
  view.price_step = '0.00000001';
  column.candle!.close = '10000000000000000.00000004';
  assert.equal(observedBucketClose(view, column, { first: 4, count: 1 }), column.candle!.close);
  assert.equal(observedBucketClose(view, column, { first: 5, count: 1 }), null);
  column.candle!.close = '9999999999999999.99999999';
  assert.equal(observedBucketClose(view, column, { first: 0, count: view.rows }), null);
});

test('observed overlay admission requires exact pinned metadata and native base units, not a matching ticker', () => {
  const { view } = observedGrid();
  const instrument: Instrument = {
    instrument_id: view.instrument_id, venue: 'coinbase', api_family: 'spot', native_symbol: 'BTC-USD',
    base: { asset_id: 'base', ticker: 'BTC', native_token_id: null }, quote: { asset_id: 'USD', ticker: 'USD', native_token_id: null },
    settlement: null, market_type: 'spot', tick_size: '1', lot_size: '0.001', quantity_unit: 'base',
    status: 'active', data_access: 'available', execution_access: 'unavailable', metadata_status: 'verified', metadata_version: 'pinned',
  };
  const frame: Pick<Frame, 'generation' | 'selection'> = { generation: view.generation, selection: { instrument_id: view.instrument_id, metadata_status: 'verified', metadata_version: 'pinned' } };
  assert.equal(observedPriceAdmission(view, frame, instrument), null);
  assert.notEqual(observedPriceAdmission(view, frame, undefined), null);
  assert.notEqual(observedPriceAdmission(view, frame, { ...instrument, metadata_version: 'refreshed' }), null);
  assert.notEqual(observedPriceAdmission(view, frame, { ...instrument, instrument_id: 'same-ticker-other-market' }), null);
  assert.notEqual(observedPriceAdmission(view, frame, { ...instrument, base: { ...instrument.base, asset_id: 'different-base' } }), null);
  assert.notEqual(observedPriceAdmission(view, frame, { ...instrument, quote: { ...instrument.quote, asset_id: '' } }), null);
  assert.notEqual(observedPriceAdmission(view, { ...frame, generation: 'new-generation' }, instrument), null);
  assert.notEqual(observedPriceAdmission({ ...view, quantity_unit: 'contracts' }, frame, instrument), null);
});
