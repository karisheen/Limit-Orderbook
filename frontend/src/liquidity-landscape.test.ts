import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ChartInspector } from './ChartInspector.tsx';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import type { VisualColumn, VisualGrid } from './api.ts';
import { LiquidityLandscape, LiquidityInspectionReadout, liquidityAdmission, liquidityColumns, liquidityIdentity, liquidityInitialSlice, liquidityInspectorCursor, liquidityInspectionMatches, liquidityPriceBin, liquidityRasterFocus, liquiditySlice } from './LiquidityLandscape.tsx';
import { ProjectionSurface } from './ProjectionSurface.tsx';

// Authored engineering fixtures, not native recording receipts or market evidence.
const origin = 9007199254740993000000001n;
const ns = (offset: number) => (origin + BigInt(offset)).toString();
function column(index: number, cells: VisualColumn['cells'] = [['0', '2'], [null, '3'], ['9007199254740993.00000000000000001', '0']], overrides: Partial<VisualColumn> = {}): VisualColumn {
  return { id: `authored-column-${index}`, time_ns: ns(index * 10), end_ns: ns(index * 10 + 10), segment_id: 'authored-segment',
    asof: { session_id: 'authored-session', ingest_ordinal: String(index + 1), event_index: String(index), clock_id: 'authored-clock',
      receive_mono_ns: ns(index * 10), receive_wall_ns: '100', exchange_event_wall_ns: null },
    eligible: true, reasons: [], liquidity_hash: `authored-hash-${index}`, cells, best_bid: null, best_ask: null, cvd: null, ofi: null, candle: null, ...overrides };
}
function grid(overrides: Partial<VisualGrid> = {}): VisualGrid {
  return { version: '1', generation: 'authored-generation', grid_id: 'authored-grid', instrument_id: 'authored-native-market', clock_id: 'authored-clock',
    view_id: 'authored-view', published_mono_ns: '1', quantity_unit: 'authored-base', sampling: 'native sampled columns',
    time_axis: { version: '1', basis: 'receive_mono_highwater', projection: 'piecewise_receive_pair_v1', source_identity: 'authored-source', clock_id: 'authored-clock', scope_id: 'authored-scope',
      available_start_ns: ns(0), available_end_ns: ns(1000), offset_change_threshold_ns: '1000000', segments: [], last_unapplied_pair: null, reasons: [] },
    price_step: '0.00000001', price_min: '9007199254740993.00000001', prices: ['9007199254740993.00000001', '9007199254740993.00000002', '9007199254740993.00000003'], rows: 3,
    bucket_ns: '10', start_ns: ns(0), end_ns: ns(100), now_ns: ns(100), retained_start_ns: ns(0), step_options: [],
    columns: [column(0), column(2)], trades: [], profile: [], footprints: [], reasons: [], truncated: false, complete_window: false, replace: true, next_after: null, ...overrides };
}
function slice(view: VisualGrid, timePage = 0, pricePage = 0, side: 'bid' | 'ask' = 'bid') {
  return liquiditySlice(view, 'authored-pane-scope', liquidityColumns(view), { first: 0, count: view.rows }, timePage, pricePage, side, 10);
}

test('native exact quantities, prices and nanoseconds survive geometry without rounding or aggregation', () => {
  const view = grid();
  const projected = slice(view);
  assert.equal(liquidityAdmission(view), null);
  assert.equal(projected.cells[0]!.price, '9007199254740993.00000001');
  assert.equal(projected.cells[2]!.quantity, '9007199254740993.00000000000000001');
  assert.equal(projected.cells[0]!.column.time_ns, ns(0));
  assert.equal(projected.cells[3]!.column.time_ns, ns(20));
  assert.equal(projected.marks[0]!.height, 0);
  assert.equal(projected.marks[1]!.height, 1);
  assert.equal(projected.marks[0]!.y0, 0);
  assert.equal(projected.marks[1]!.y0, 2 / 3);
  assert.equal(projected.marks[0]!.x1, 0);
  assert.equal(projected.marks[2]!.x0, 2 / 3);
  assert.equal(projected.cells[2]!.column, view.columns[0]);
});

test('absent, ineligible and out-of-range projection quantities never become measured zero', () => {
  const view = grid({ columns: [column(0, [['0', null], [null, '0'], ['1e999', '7']]), column(1, [['999', '999']], { eligible: false, reasons: ['native gap'] })] });
  const bid = slice(view), ask = slice(view, 0, 0, 'ask');
  assert.deepEqual(bid.marks.map(mark => mark.height), [0]);
  assert.deepEqual(ask.marks.map(mark => mark.height), [0, 0.7]);
  assert.equal(bid.cells[0]!.quantity, '0');
  assert.equal(bid.cells[1]!.quantity, null);
  assert.match(bid.cells[1]!.reason!, /Absent/);
  assert.equal(bid.cells[2]!.quantity, '1e999');
  assert.match(bid.cells[2]!.reason!, /projection range/);
  assert.match(bid.cells[3]!.reason!, /native gap/);
  assert.equal(bid.cells[3]!.quantity, null);
  assert.equal(liquidityInspectorCursor(view, view, 'scope', 'scope', bid.cells[1]!), null);
  assert.equal(liquidityInspectorCursor(view, view, 'scope', 'scope', bid.cells[3]!), null);
});

test('explicit time and price slices enumerate every native cell without top-quantity ranking', () => {
  const prices = Array.from({ length: 18 }, (_, index) => String(index));
  const cells = prices.map((_, index): [string, string] => [String(index), '0']);
  const view = grid({ rows: 18, prices, price_min: '0', price_step: '1', end_ns: ns(180), now_ns: ns(180), columns: Array.from({ length: 18 }, (_, index) => column(index, cells)) });
  const first = slice(view);
  assert.equal(first.cells.length, 256);
  assert.equal(first.cells.some(cell => cell.column.id === 'authored-column-17' || cell.price === '17'), false);
  const all = [first, slice(view, 0, 1), slice(view, 1, 0), slice(view, 1, 1)].flatMap(part => part.cells);
  assert.equal(new Set(all.map(cell => cell.key)).size, 18 * 18);
  assert.equal(all.find(cell => cell.column.id === 'authored-column-17' && cell.price === '17')!.quantity, '17');
});

test('gaps, continuity resets and admitted source horizon remain disconnected and explicit', () => {
  const view = grid({ now_ns: ns(25), columns: [column(0), column(2, [['5', '6']], { segment_id: 'after-native-gap' }), column(3)] });
  const result = slice(view);
  const before = result.marks.find(mark => mark.key === result.cells[0]!.key)!;
  const after = result.marks.find(mark => mark.key === result.cells[3]!.key)!;
  assert.equal(before.x1, before.x0);
  assert.equal(after.x0, 0.5);
  assert.equal(after.x1, after.x0);
  assert.equal(result.cells[3]!.column.segment_id, 'after-native-gap');
  assert.equal(result.cells[3]!.end, ns(20));
  assert.equal(result.cells[3]!.column.end_ns, ns(30));
  assert.match(result.cells[6]!.reason!, /Outside admitted/);
  assert.equal(result.marks.some(mark => mark.key === result.cells[6]!.key), false);
});

test('an admitted instant has degenerate time geometry, never a fabricated mass rectangle', () => {
  const view = grid({ columns: [column(2)], now_ns: ns(20) });
  const result = slice(view);
  assert.equal(result.marks[0]!.x0, result.marks[0]!.x1);
  assert.equal(result.cells[0]!.start, ns(20));
  assert.equal(result.cells[0]!.end, ns(20));
});

test('native clocks, reference skew and unavailable source scope withhold scientific admission', () => {
  const valid = column(0);
  assert.match(liquidityAdmission(grid({ columns: [{ ...valid, asof: { ...valid.asof!, clock_id: 'different-clock' } }] }))!, /No eligible/);
  assert.match(liquidityAdmission(grid({ columns: [{ ...valid, asof: { ...valid.asof!, receive_mono_ns: ns(101) } }] }))!, /No eligible/);
  const view = grid();
  assert.match(liquidityAdmission({ ...view, time_axis: { ...view.time_axis, scope_id: null } })!, /scope unavailable/);
  assert.match(liquidityAdmission({ ...view, time_axis: { ...view.time_axis, clock_id: 'different-clock' } })!, /incompatible/);
  assert.match(liquidityAdmission(grid({ columns: [column(0, [[null, null]])] }))!, /No eligible/);
});

test('exact inspector handoff fences replacement snapshots even when IDs and quantities are unchanged', () => {
  const view = grid(), cell = slice(view).cells[0]!;
  assert.deepEqual(liquidityInspectorCursor(view, view, 'scope', 'scope', cell), { time_ns: ns(0), price: view.prices[0] });
  assert.equal(liquidityInspectorCursor({ ...view }, view, 'scope', 'scope', cell), null);
  assert.equal(liquidityInspectorCursor(view, view, 'new-clock-scope', 'scope', cell), null);
  const replaced = { ...view, columns: view.columns.map(value => ({ ...value, liquidity_hash: 'replacement' })) };
  assert.equal(liquidityInspectorCursor(replaced, replaced, 'scope', 'scope', cell), null);
  const identity = liquidityIdentity(view, 'scope');
  for (const update of [{ generation: 'next' }, { view_id: 'next' }, { clock_id: 'next' }, { grid_id: 'next' }, { published_mono_ns: 'next' }]) {
    assert.notEqual(liquidityIdentity({ ...view, ...update }, 'scope'), identity);
  }
  assert.notEqual(liquidityIdentity({ ...view, time_axis: { ...view.time_axis, source_identity: 'next' } }, 'scope'), identity);
});

test('a bucket overlapping the left boundary never invents a later resting-depth observation', () => {
  const view = grid({ start_ns: ns(5), retained_start_ns: ns(5) });
  const result = slice(view), cell = result.cells[0]!;
  assert.equal(cell.column.time_ns, ns(0));
  assert.equal(cell.start, ns(0));
  assert.match(cell.admissionReason!, /Outside admitted native sample boundary/);
  assert.equal(result.marks.some(mark => mark.key === cell.key), false);
  assert.equal(liquidityInspectorCursor(view, view, 'scope', 'scope', cell), null);
  assert.deepEqual(liquidityInspectorCursor(view, view, 'scope', 'scope', result.cells[3]!), { time_ns: ns(20), price: view.prices[0] });
});

test('paged native table exposes exact strings and asof while synthetic labeling follows trusted provenance', () => {
  const view = grid();
  const props = { view, scope: 'authored-pane-scope', viewport: { first: 0, count: 3 }, contrast: 10, frozen: true, sourceLabel: 'Authored source', synthetic: true,
    onClose: () => assert.fail('Static rendering cannot close'), onInspect: () => assert.fail('Static rendering cannot inspect') };
  const html = renderToStaticMarkup(createElement(LiquidityLandscape, props));
  assert.match(html, /SYNTHETIC/);
  assert.match(html, /Frozen presented pane/);
  assert.match(html, /9007199254740993\.00000000000000001/);
  assert.match(html, /Absent \/ unknown/);
  assert.match(html, /authored-column-0/);
  assert.match(html, /receive_mono_ns/);
  assert.match(html, /No quantity-ranked or silent top-N cut/);
  assert.match(html, /Inspect selected cell in chart/);
  assert.doesNotMatch(renderToStaticMarkup(createElement(LiquidityLandscape, { ...props, synthetic: false })), /SYNTHETIC/);
});

test('receive-clock label coverage cannot silently trim admitted native market history', () => {
  const original = grid();
  const view = { ...original, time_axis: { ...original.time_axis, available_start_ns: ns(15), available_end_ns: ns(22) } };
  const result = slice(view);
  assert.equal(liquidityAdmission(view), null);
  assert.equal(result.cells[0]!.start, ns(0));
  assert.equal(result.cells[3]!.end, ns(20));
  assert.equal(result.cells[0]!.reason, null);
  assert.equal(result.cells[3]!.reason, null);
});

test('invalidated native clock scope cannot supply projected cells', () => {
  const original = grid();
  const view = { ...original, time_axis: { ...original.time_axis, scope_id: null } };
  const result = slice(view);
  assert.equal(result.marks.length, 0);
  assert.ok(result.cells.every(cell => cell.admissionReason?.includes('scope unavailable')));
});

test('initial slice finds latest eligible native touch instead of oldest empty corner or largest quantity', () => {
  const prices = Array.from({ length: 40 }, (_, index) => String(index));
  const empty = prices.map((): [null, null] => [null, null]);
  const occupied = empty.map(cell => [...cell] as [string | null, string | null]);
  occupied[1] = ['999999', null];
  occupied[31] = ['2', null];
  occupied[32] = [null, '3'];
  const columns = Array.from({ length: 20 }, (_, index) => column(index, index === 18 ? occupied : empty, { best_bid: '31', best_ask: '32' }));
  const view = grid({ prices, rows: 40, price_min: '0', price_step: '1', columns, end_ns: ns(200), now_ns: ns(200) });
  const initial = liquidityInitialSlice(view, liquidityColumns(view), { first: 0, count: 40 });
  assert.equal(initial.side, 'bid');
  assert.equal(initial.timePage, 1);
  assert.equal(initial.pricePage, 1);
  assert.match(initial.label, /authored-column-18/);
  assert.match(initial.label, /nearest native bid touch 31/);
  const selectedSlice = slice(view, initial.timePage, initial.pricePage, initial.side);
  assert.ok(selectedSlice.cells.some(cell => cell.price === '31' && cell.quantity === '2'));
  assert.ok(slice(view).cells.some(cell => cell.price === '1'));
});

test('initial slice prefers newer eligible ask depth to older bids and excludes future or ineligible columns', () => {
  const empty = Array.from({ length: 40 }, (): [null, null] => [null, null]);
  const ask = empty.map(cell => [...cell] as [string | null, string | null]);
  ask[35] = [null, '4'];
  const view = grid({ prices: Array.from({ length: 40 }, (_, index) => String(index)), rows: 40, price_min: '0', price_step: '1',
    columns: [column(0, [['8', null]]), column(1, ask, { best_ask: '35' }), column(2, [['999', null]], { eligible: false }), column(3, [['999', null]])], now_ns: ns(25) });
  const initial = liquidityInitialSlice(view, liquidityColumns(view), { first: 0, count: 40 });
  assert.equal(initial.side, 'ask');
  assert.equal(initial.pricePage, 2);
  assert.match(initial.label, /authored-column-1/);
  assert.match(initial.label, /nearest native ask touch 35/);
});

test('opening uses native time rather than array position and keeps off-grid touch proximity bounded', () => {
  const prices = Array.from({ length: 40 }, (_, index) => String(index));
  const cells = prices.map((): [string | null, string | null] => [null, null]);
  cells[0] = ['999999', null];
  cells[35] = ['0.000000000001', null];
  const latest = column(3, cells, { best_bid: '1000' });
  const view = grid({ prices, rows: prices.length, price_min: '0', price_step: '1',
    columns: [latest, column(0, [['8', null]])] });
  const initial = liquidityInitialSlice(view, liquidityColumns(view), { first: 0, count: 40 });
  assert.equal(initial.pricePage, 2);
  assert.match(initial.label, /authored-column-3/);
  assert.match(initial.label, /nearest native bid touch 1000/);
  assert.equal(slice(view, initial.timePage, initial.pricePage, initial.side).marks[0]!.height, 1e-13);
});

test('opening respects returned rows, viewport and chart cap without substituting an absent side', () => {
  const prices = Array.from({ length: 270 }, (_, index) => String(index));
  const cells = prices.map((): [string | null, string | null] => [null, null]);
  cells[0] = ['999999', null];
  cells[255] = [null, '0.000000000001'];
  cells[256] = ['999999', null];
  const view = grid({ prices, rows: prices.length, price_min: '0', price_step: '1',
    columns: [column(0, cells, { best_bid: '256', best_ask: '255' })] });
  const viewport = { first: 240, count: 30 };
  const initial = liquidityInitialSlice(view, liquidityColumns(view), viewport);
  assert.equal(initial.side, 'ask');
  assert.equal(initial.pricePage, 0);
  const result = liquiditySlice(view, 'authored-pane-scope', liquidityColumns(view), viewport, initial.timePage, initial.pricePage, initial.side, 10);
  assert.equal(result.rowCount, 16);
  assert.equal(result.marks.length, 1);
  assert.equal(result.cells.find(cell => cell.row === 255)!.quantity, '0.000000000001');
  const absent = liquidityInitialSlice(view, liquidityColumns(view), { first: 240, count: 10 });
  assert.match(absent.label, /no projectable quantity/);
  assert.equal(liquiditySlice(view, 'authored-pane-scope', liquidityColumns(view), { first: 240, count: 10 }, absent.timePage, absent.pricePage, absent.side, 10).marks.length, 0);
});

test('opening preserves actual zero and rejects missing or inadmissible evidence', () => {
  const view = grid({ columns: [column(0, [[null, '0']]), column(1, [['1e999', null]]),
    column(2, [['99', '99']], { segment_id: null }), column(3, [['99', '99']], { asof: null })] });
  const initial = liquidityInitialSlice(view, liquidityColumns(view), { first: 0, count: 3 });
  assert.equal(initial.side, 'ask');
  assert.match(initial.label, /latest eligible observed zero/);
  assert.match(initial.label, /authored-column-0/);
  const zero = slice(view, initial.timePage, initial.pricePage, initial.side);
  assert.deepEqual(zero.marks.map(mark => mark.height), [0]);
  const invalid = { ...view, time_axis: { ...view.time_axis, scope_id: null } };
  assert.match(liquidityInitialSlice(invalid, liquidityColumns(invalid), { first: 0, count: 3 }).label, /no projectable quantity/);
  assert.equal(slice(invalid).marks.length, 0);
});

test('replacement opening derives its own block but never transfers source identity or selection', () => {
  const prices = Array.from({ length: 40 }, (_, index) => String(index));
  const oldCells = prices.map((): [string | null, string | null] => [null, null]);
  oldCells[2] = ['8', null];
  const nextCells = prices.map((): [string | null, string | null] => [null, null]);
  nextCells[34] = [null, '2'];
  const view = grid({ prices, rows: prices.length, price_min: '0', price_step: '1', columns: [column(0, oldCells)] });
  const replacement = { ...view, columns: [column(0, nextCells, { best_ask: '34' })] };
  const viewport = { first: 0, count: 40 };
  const first = liquidityInitialSlice(view, liquidityColumns(view), viewport);
  const next = liquidityInitialSlice(replacement, liquidityColumns(replacement), viewport);
  assert.equal(first.pricePage, 0);
  assert.equal(next.pricePage, 2);
  assert.equal(next.side, 'ask');
  const oldCell = slice(view).cells.find(cell => cell.row === 2)!;
  assert.equal(liquidityInspectorCursor(replacement, view, 'scope', 'scope', oldCell), null);
  const html = renderToStaticMarkup(createElement(LiquidityLandscape, {
    view: replacement, scope: 'authored-pane-scope', viewport, contrast: 10, frozen: true, sourceLabel: 'Authored source', synthetic: true,
    onClose: () => assert.fail('Opening cannot close'), onInspect: () => assert.fail('Opening cannot inspect'),
  }));
  assert.match(html, /Rows 1–16 of 40/);
  assert.match(html, /Rows 17–32 of 40/);
  assert.match(html, /Rows 33–40 of 40/);
  assert.match(html, /Select a surface cell or exact table row/);
  assert.match(html, /data-source-identity="authored-source"/);
});

test('native plan ink distinguishes zero, holes and tiny quantities with bounded monotone magnitude and exact labels', () => {
  const view = grid({ prices: ['0', '1', '2', '3', '4', '5'], price_min: '0', price_step: '1', rows: 6,
    columns: [column(0, [['0', null], [null, null], ['0.000000000001', null], ['2.5', null], ['5', null], ['999', null]])] });
  const projected = slice(view);
  const html = renderToStaticMarkup(createElement(ProjectionSurface, {
    title: 'Native plan', marks: projected.marks, selected: null, onSelect: () => assert.fail('Rendering cannot select'),
    xAxis: 'Native time', yAxis: 'Native price', heightAxis: 'Native quantity',
  }));
  const inks = [...html.matchAll(/class="projection-plan-mark[^"]*" fill-opacity="([^"]+)"/g)].map(match => Number(match[1]));
  assert.equal(inks.length, 5);
  assert.equal(inks[0], 0);
  assert.ok(inks[1]! >= 0.18);
  for (let index = 1; index < inks.length; index++) {
    assert.ok(inks[index]! > inks[index - 1]!);
    assert.ok(inks[index]! <= 1);
  }
  assert.match(html, /projection-plan-mark is-zero/);
  assert.match(html, /Hole · no supplied cell/);
  assert.match(html, /Tiny nonzero · minimum visible ink/);
  assert.match(html, /Normalized height ink scale/);
  assert.match(html, /price bin \[2, 3\).*bid 0\.000000000001 authored-base/);
  assert.doesNotMatch(html, /price bin \[1, 2\).*bid/);
  assert.equal((html.match(/data-projection-key=/g) ?? []).length, projected.marks.length);
  assert.match(html, /Select a mark or exact row to inspect its native values/);
});

test('plan signed and instantaneous marks share magnitude ink without fabricating a floor rectangle', () => {
  const marks = [
    { key: 'authored-positive', x0: 0, x1: 0, y0: 0, y1: 1, height: 0.5, tone: 'positive' as const, label: 'Exact positive sample' },
    { key: 'authored-negative', x0: 1, x1: 1, y0: 0, y1: 1, height: -0.5, tone: 'negative' as const, label: 'Exact negative sample' },
  ];
  const html = renderToStaticMarkup(createElement(ProjectionSurface, {
    title: 'Instant plan', marks, selected: 'authored-negative', onSelect: () => assert.fail('Rendering cannot select'),
    xAxis: 'Native time', yAxis: 'Native price', heightAxis: 'Signed native value',
  }));
  const inks = [...html.matchAll(/class="projection-plan-mark[^"]*" fill-opacity="([^"]+)"/g)].map(match => Number(match[1]));
  assert.equal(inks.length, 2);
  assert.equal(inks[0], inks[1]);
  assert.ok(inks[0]! > 0);
  assert.doesNotMatch(html, /<rect/);
  assert.match(html, /Exact negative sample; Negative height; instant or collapsed floor extent, no area added/);
  assert.match(html, /value="authored-negative" selected=""/);
});

test('consumer readout withholds a replacement draw before the parent acknowledges it', () => {
  const expected = grid();
  const replacement = { ...expected, columns: [column(0, [['777', '888']])] };
  const render = (drawn: VisualGrid | null, selected: VisualGrid | null) => renderToStaticMarkup(createElement(LiquidityInspectionReadout, {
    drawn, expected: selected, children: createElement('button', null, 'Select exact resting quantity 777'),
  }));
  assert.equal(liquidityInspectionMatches(replacement, expected), false);
  const withheld = render(replacement, expected);
  assert.match(withheld, /Landscape selection withheld/);
  assert.doesNotMatch(withheld, /777|<button/);
  assert.doesNotMatch(render(null, expected), /777|<button/);
  assert.match(render(expected, expected), /<button/);
  assert.match(render(replacement, replacement), /<button/);
  assert.match(render(replacement, null), /<button/);
});

test('consumer inspector stays open through null → same repaint and withholds same-ID replacements without a native fallback', () => {
  const expected = grid();
  const cursor = { time_ns: expected.columns[0]!.time_ns, price: expected.prices[2]! };
  const replacement = { ...expected, columns: [column(0, [['777', '888']])] };
  const sameIdReplacement = { ...expected };
  const quantity = expected.columns[0]!.cells[2]![0]!;
  const render = (drawn: VisualGrid | null, selected: VisualGrid | null = expected, selectedCursor: typeof cursor | null = cursor, open = true) => renderToStaticMarkup(createElement(ChartInspector, {
    open, width: 240, drawn, expected: selected, cursor: selectedCursor, onClose: () => assert.fail('Rendering must not close the inspector'),
    children: createElement('output', null, drawn === expected ? quantity : 'Unrelated native cursor quantity 777'),
  }));
  for (const drawn of [expected, null, expected, sameIdReplacement, replacement, null, replacement, expected]) {
    const html = render(drawn);
    assert.match(html, /aria-label="Chart Inspector"/);
    assert.match(html, /aria-label="Close Chart Inspector"/);
    assert.doesNotMatch(html, /hidden=""/);
    if (drawn === expected) {
      assert.match(html, /<output>/);
      assert.ok(html.includes(quantity));
      assert.doesNotMatch(html, /Landscape selection withheld/);
    } else {
      assert.match(html, /Landscape selection withheld/);
      assert.doesNotMatch(html, /<output>|777/);
      assert.ok(!html.includes(quantity));
    }
  }
  assert.match(render(null), /awaiting a matching native repaint/);
  assert.match(render(replacement), /drawn native snapshot changed/);
  assert.doesNotMatch(render(expected, expected, null), /<output>/);
  assert.match(render(replacement, null, null), /Unrelated native cursor quantity 777/);
  assert.match(render(expected, null, null, false), /hidden=""/);
});

test('a reset within the nominal bucket cannot widen either sample or imply persistence', () => {
  const before = column(0, [['3', '4']]);
  const after = column(1, [['5', '6']], {
    time_ns: ns(5), end_ns: ns(15), segment_id: 'recorded-reset',
    asof: { ...before.asof!, receive_mono_ns: ns(5) },
  });
  const view = grid({ columns: [before, after, column(3)], now_ns: ns(35) });
  const result = slice(view);
  assert.ok(result.marks.every(mark => mark.x0 === mark.x1));
  assert.ok(result.marks.find(mark => mark.label.includes('recorded-reset'))!.x0 > result.marks[0]!.x1);
  const html = renderToStaticMarkup(createElement(LiquidityLandscape, {
    view, scope: 'authored-pane-scope', viewport: { first: 0, count: 3 }, contrast: 10, frozen: true, sourceLabel: 'Authored recording', synthetic: false,
    onClose: () => assert.fail('Static rendering cannot close'), onInspect: () => assert.fail('Static rendering cannot inspect'),
  }));
  assert.match(html, /Recorded continuity reset; never joined/);
  assert.match(html, new RegExp(`Missing sampling interval \\[${ns(15)}, ${ns(30)}\\)`));
  assert.match(html, /Sampling bucket end ns \(not persistence\)/);
  assert.match(html, /Partial native window/);
  assert.match(html, /No current book is substituted/);
});

test('provider-grouped depth exposes exact half-open bins and retains the inclusive lower-edge cursor', () => {
  const view = grid({ prices: ['9007199254740993.00000001'], rows: 1, price_step: '0.00000003', columns: [column(0, [['1.00000000000000001', '2']])] });
  const result = slice(view), cell = result.cells[0]!;
  assert.equal(cell.priceBin, '[9007199254740993.00000001, 9007199254740993.00000004)');
  assert.equal(liquidityPriceBin('1e-8', '2e-8'), '[1e-8, 0.00000003)');
  assert.equal(liquidityPriceBin('-0.03', '0.01'), '[-0.03, -0.02)');
  assert.deepEqual(liquidityInspectorCursor(view, view, 'scope', 'scope', cell), { time_ns: ns(0), price: '9007199254740993.00000001' });
  const html = renderToStaticMarkup(createElement(LiquidityLandscape, {
    view, scope: 'authored-pane-scope', viewport: { first: 0, count: 1 }, contrast: 10, frozen: true, sourceLabel: 'Authored grouped provider', synthetic: false,
    onClose: () => assert.fail('Static rendering cannot close'), onInspect: () => assert.fail('Static rendering cannot inspect'),
  }));
  assert.match(html, /\[9007199254740993\.00000001, 9007199254740993\.00000004\)/);
  assert.match(html, /step 0\.00000003/);
  assert.match(html, /cursor 9007199254740993\.00000001/);
  assert.match(html, /1\.00000000000000001/);
});

test('ordinal depth raster keeps unknown, measured zero and ineligible samples distinct without implied duration', () => {
  const view = grid({ columns: [column(0), column(2, [['7', '8']], { eligible: false, reasons: ['Native reset'] })] });
  const html = renderToStaticMarkup(createElement(LiquidityLandscape, {
    view, scope: 'authored-pane-scope', viewport: { first: 0, count: 3 }, contrast: 10, frozen: true, sourceLabel: 'Authored source', synthetic: true,
    onClose: () => assert.fail('Static rendering cannot close'), onInspect: () => assert.fail('Static rendering cannot inspect'),
  }));
  assert.match(html, /ordinal samples, not elapsed time/);
  assert.match(html, /ordinal sample slot, zero time duration/);
  for (const state of ['unknown', 'zero', 'ineligible', 'measured']) assert.match(html, new RegExp(`data-state="${state}"`));
  assert.match(html, new RegExp(`relative 20 ns`));
  assert.match(html, /Native reset/);
  assert.match(html, /Inspect selected cell in chart/);
  assert.match(html, /<button disabled="">Inspect selected cell in chart/);
});

test('paired profile previews one eligible native sample and keeps bid and ask quantities separate', () => {
  const view = grid({ prices: ['1'], price_min: '1', price_step: '1', rows: 1,
    columns: [column(0, [['3', '7']]), column(2, [['5.00000000000000001', null]]), column(3, [['99', '99']], { eligible: false })] });
  const html = renderToStaticMarkup(createElement(LiquidityLandscape, {
    view, scope: 'authored-pane-scope', viewport: { first: 0, count: 1 }, contrast: 10, frozen: true, sourceLabel: 'Authored source', synthetic: true,
    onClose: () => assert.fail('Static rendering cannot close'), onInspect: () => assert.fail('Static rendering cannot inspect'),
  }));
  const profile = html.slice(html.indexOf('class="liquidity-profile"'), html.indexOf('data-testid="liquidity-landscape-selection"'));
  assert.match(profile, /data-column-id="authored-column-2"/);
  assert.match(profile, /data-side="bid" data-state="measured" title="bid 5\.00000000000000001 authored-base"/);
  assert.match(profile, /data-side="ask" data-state="unknown" title="ask Absent \/ unknown authored-base"/);
  assert.doesNotMatch(profile, />99</);
  assert.match(profile, /One native sample, not a time sum/);
  assert.match(profile, /0–10 authored-base ruler/);
  assert.match(profile, /receive_mono_ns/);
});

test('raster keyboard focus clamps sample and price axes independently at every edge', () => {
  for (let column = 0; column < 16; column++) {
    assert.equal(liquidityRasterFocus(column, 16, 16, 'ArrowUp'), column);
    assert.equal(liquidityRasterFocus(240 + column, 16, 16, 'ArrowDown'), 240 + column);
    assert.equal(liquidityRasterFocus(16 + column, 16, 16, 'ArrowUp'), column);
    assert.equal(liquidityRasterFocus(224 + column, 16, 16, 'ArrowDown'), 240 + column);
  }
  for (let row = 0; row < 16; row++) {
    assert.equal(liquidityRasterFocus(row * 16, 16, 16, 'ArrowLeft'), row * 16);
    assert.equal(liquidityRasterFocus(row * 16 + 15, 16, 16, 'ArrowRight'), row * 16 + 15);
    assert.equal(liquidityRasterFocus(row * 16 + 1, 16, 16, 'ArrowLeft'), row * 16);
    assert.equal(liquidityRasterFocus(row * 16 + 14, 16, 16, 'ArrowRight'), row * 16 + 15);
  }
  assert.equal(liquidityRasterFocus(7, 16, 1, 'ArrowDown'), 7);
  assert.equal(liquidityRasterFocus(7, 1, 16, 'ArrowRight'), 7);
  assert.equal(liquidityRasterFocus(119, 16, 16, 'Home'), 0);
  assert.equal(liquidityRasterFocus(119, 16, 16, 'End'), 255);
  // Activation stays with the native button; moving focus never selects a cell.
  assert.equal(liquidityRasterFocus(119, 16, 16, 'Enter'), null);
  assert.equal(liquidityRasterFocus(119, 16, 16, ' '), null);
});
