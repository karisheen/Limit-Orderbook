import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import type { Lane, Row } from './intelligence-client.ts';
import { FlowSlice, projectFlowSlice } from './FlowSlice.tsx';
import { IntelligencePlot, projectIntelligenceLane, projectLiquidationMarks } from './IntelligencePlot.tsx';

// Authored samples only, never market evidence.
const columns = ['start_ns', 'end_ns', 'scope', 'basis', 'clock', 'unit', 'CVD_BTC', 'divergence', 'segment', 'anchor_ns'];
function row(key: string, overrides: Record<string, string | null> = {}): Row {
  const cells: Record<string, string | null> = { start_ns: '9007199254740993', end_ns: '9007199254740999', scope: key, basis: 'observed', clock: 'exchange-event', unit: 'BTC', CVD_BTC: '9007199254740993/7', divergence: '-1/3', segment: 'segment-a', anchor_ns: '9007199254740000', ...overrides };
  return { key, values: columns.map(column => cells[column] ?? null), source: 'Controlled public-print sample', status: 'full', reason: null, valid_ns: cells.end_ns!, known_ns: '9007199254741000' };
}
function lane(rows: Row[], overrides: Partial<Lane> = {}): Lane {
  return { id: 'flow', title: 'Controlled flow', status: 'ready', source: 'Controlled sample', unit: 'BTC; dimensionless', formula: 'Server values', coverage: 'Authored rows', note: 'No market claim', columns, rows, total: rows.length, omitted: 0, tiles: [], ...overrides };
}

test('exact interval comparison retains venue, leg and overlapping totals without economic recomputation', () => {
  const input = lane(['binance-spot', 'binance-perp', 'bybit-spot', 'bybit-perp', 'consolidated'].map(scope => row(scope)));
  const slice = projectFlowSlice(input, 'binance-spot');
  assert.deepEqual([...slice.keys], input.rows.map(item => item.key));
  assert.deepEqual(slice.comparisons.map(item => item.label), input.rows.map(item => item.key));
  for (const comparison of slice.comparisons) {
    assert.equal(comparison.entries[0]!.metrics[0]!.value, '9007199254740993/7');
    assert.equal(comparison.entries[0]!.metrics[1]!.value, '-1/3');
    assert.equal(comparison.entries[0]!.continuity[1]!.value, '9007199254740000');
  }
});

test('one-nanosecond, duration, basis, clock and unit mismatches never borrow nearest samples', () => {
  const input = lane([
    row('anchor'), row('perp'), row('start-mismatch', { start_ns: '9007199254740994' }),
    row('end-mismatch', { end_ns: '9007199254741000' }), row('archive', { basis: 'aggregate' }),
    row('receipt-clock', { clock: 'receipt' }), row('quote-unit', { unit: 'USDT' }),
    row('unknown-population', { scope: null }),
  ]);
  const slice = projectFlowSlice(input, 'anchor');
  assert.deepEqual([...slice.keys], ['anchor', 'perp']);
  assert.ok(slice.comparisons.slice(2).every(comparison => comparison.entries.length === 0));
});

test('missing synchronization metadata and off-page selection do not invent an anchor', () => {
  for (const field of ['start_ns', 'end_ns', 'clock', 'scope', 'basis']) {
    const slice = projectFlowSlice(lane([row('anchor', { [field]: null }), row('other')]), 'anchor');
    assert.equal(slice.synchronized, false, field);
    assert.deepEqual([...slice.keys], [], field);
  }
  const slice = projectFlowSlice(lane([row('visible')]), 'off-page', 'observed');
  assert.equal(slice.anchor, null);
  assert.equal(slice.synchronized, false);
});

test('archive rows without a basis column use only explicitly supplied applied basis', () => {
  const source = lane([row('spot'), row('perp')]);
  const input = { ...source, columns: source.columns.filter(column => column !== 'basis'), rows: source.rows.map(item => ({ ...item, values: item.values.filter((_, index) => index !== 3) })) };
  assert.equal(projectFlowSlice(input, 'spot').synchronized, false);
  const slice = projectFlowSlice(input, 'spot', 'kline');
  assert.equal(slice.anchor!.basis, 'kline');
  assert.deepEqual([...slice.keys], ['spot', 'perp']);
});

test('unknown units never synchronize merely because both rows lack a unit', () => {
  const source = lane([row('anchor', { unit: null }), row('other', { unit: null })]);
  const input = { ...source, columns: source.columns.map(column => column === 'CVD_BTC' ? 'unknown_metric' : column === 'divergence' ? 'unknown_ratio' : column) };
  const slice = projectFlowSlice(input, 'anchor');
  assert.equal(slice.anchor!.unit, null);
  assert.equal(slice.synchronized, false);
  assert.deepEqual([...slice.keys], []);
  const html = renderToStaticMarkup(createElement(FlowSlice, { lane: input, selected: 'anchor', slice, onSelect: () => assert.fail('Rendering cannot select') }));
  assert.match(html, /metric unit unavailable/);
  assert.doesNotMatch(html, /data-flow-key=/);
  input.rows[0]!.values[5] = 'BTC';
  const explicit = projectFlowSlice(input, 'anchor');
  assert.equal(explicit.synchronized, true);
  assert.deepEqual([...explicit.keys], ['anchor']);
  assert.equal(explicit.comparisons[1]!.entries.length, 0);
});

test('production archive and observed column schemas explicitly fence BTC, quote and dimensionless metrics', () => {
  const schemas = [
    { basis: 'aggregate', columns: ['start_ns', 'end_ns', 'scope', 'buy_BTC', 'sell_BTC', 'unknown_BTC', 'signed_BTC', 'signed_USDT', 'observed_CVD_BTC', 'eligible_signed_BTC', 'eligible_CVD_BTC', 'divergence', 'coverage', 'segment', 'clock', 'native_rows', 'start_utc', 'end_utc'], cvd: 'observed_CVD_BTC', quote: 'signed_USDT' },
    { basis: 'observed', columns: ['scope', 'start_ns', 'end_ns', 'observed_net_BTC', 'full_net_BTC', 'CVD_BTC', 'divergence', 'observed_net_USDT', 'expected_members', 'observed_members', 'segment', 'anchor_ns', 'clock', 'start_utc', 'end_utc'], cvd: 'CVD_BTC', quote: 'observed_net_USDT' },
  ];
  for (const schema of schemas) {
    const input = lane(['spot', 'perp', 'consolidated'].map(key => {
      const values: Record<string, string> = { scope: key, start_ns: '9007199254740993', end_ns: '9007199254740999', clock: 'exchange-event', [schema.cvd]: '9007199254740993/7', [schema.quote]: '23/11', divergence: '-1/3' };
      return { ...row(key), values: schema.columns.map(column => values[column] ?? null) };
    }), { columns: schema.columns });
    assert.equal(projectFlowSlice(input, 'spot').synchronized, false);
    const slice = projectFlowSlice(input, 'spot', schema.basis);
    assert.equal(slice.anchor!.unit, 'BTC; USDT; dimensionless');
    assert.deepEqual([...slice.keys], ['spot', 'perp', 'consolidated']);
    for (const comparison of slice.comparisons) {
      assert.equal(comparison.entries[0]!.metrics.find(metric => metric.label === schema.cvd)!.value, '9007199254740993/7');
      assert.equal(comparison.entries[0]!.metrics.find(metric => metric.label === schema.quote)!.value, '23/11');
      assert.equal(comparison.entries[0]!.metrics.find(metric => metric.label === 'divergence')!.value, '-1/3');
    }
  }
});

test('gaps and source partitions remain explicit, selectable native rows with omission warnings', () => {
  const gap = { ...row('perp', { CVD_BTC: null, divergence: null }), status: 'gap', reason: 'Missing eligible coverage' };
  const otherSource = { ...row('other-source', { scope: 'spot' }), source: 'Controlled second source' };
  const input = lane([row('spot'), gap, otherSource, row('later', { start_ns: '9007199254740994', scope: 'bybit-spot' })], { omitted: 7 });
  const slice = projectFlowSlice(input, 'spot');
  assert.deepEqual([...slice.keys], ['spot', 'perp', 'other-source']);
  assert.equal(slice.comparisons.filter(comparison => comparison.label === 'spot').length, 2);
  const html = renderToStaticMarkup(createElement(FlowSlice, { lane: input, selected: 'spot', slice, onSelect: () => assert.fail('Rendering cannot select') }));
  assert.match(html, /Unavailable — not zero/);
  assert.match(html, /Missing eligible coverage/);
  assert.match(html, /Inspect perp/);
  assert.match(html, /No exact match/);
  assert.match(html, /7 rows omitted/);
  assert.doesNotMatch(html, /data-flow-key="later"/);
});

test('linked cursors use each exact panel sample and exclude a neighboring interval', () => {
  const input = lane([row('spot'), row('perp'), row('bybit-spot', { start_ns: '9007199254740994' })]);
  input.tiles = input.rows.map((item, index) => ({ key: item.key, series: `${item.key}:observed_CVD_BTC:segment:0`, x: 100 + index * 100, y: 750, magnitude: 500, value: item.values[6]!, state: 'full' }));
  const html = renderToStaticMarkup(createElement(IntelligencePlot, { lane: input, selected: 'spot', onSelect: () => assert.fail('Rendering cannot select') }));
  const cursors = [...html.matchAll(/<path\b(?=[^>]*\bdata-flow-cursor="")[^>]*\bd="M([\d.]+) 20V280"/g)];
  assert.deepEqual(cursors.map(match => Number(match[1])).sort((a, b) => a - b), [160, 260]);
});

test('interval ledger distinguishes measured zero, missing CVD and an unreported eligible CVD', () => {
  const schema = ['scope', 'start_ns', 'end_ns', 'observed_net_BTC', 'full_net_BTC', 'CVD_BTC', 'divergence', 'expected_members', 'observed_members', 'segment', 'anchor_ns', 'clock'];
  const values: Record<string, string | null> = { scope: 'spot', start_ns: '9007199254740993', end_ns: '9007199254740999', observed_net_BTC: '0', full_net_BTC: '47/13', CVD_BTC: null, divergence: '0', expected_members: '4', observed_members: '0', segment: 'segment-a', anchor_ns: '9007199254740000', clock: 'exchange-event' };
  const input = lane([{ ...row('spot'), values: schema.map(column => values[column] ?? null) }], { columns: schema });
  const slice = projectFlowSlice(input, 'spot', 'observed');
  const html = renderToStaticMarkup(createElement(FlowSlice, { lane: input, selected: 'spot', slice, onSelect: () => assert.fail('Rendering cannot select') }));
  assert.match(html, /data-flow-metric="observed_net_BTC"><span data-flow-value=""[^>]*>0<\/span>/);
  assert.match(html, /data-flow-metric="CVD_BTC" data-flow-missing="true"><span data-flow-value=""[^>]*><span[^>]*>Unavailable — not zero/);
  assert.match(html, /data-flow-metric="divergence"><span data-flow-value=""[^>]*>0<\/span>/);
  assert.match(html, /Eligible CVD<\/span><strong>Not reported/);
  assert.match(html, /observed_members<\/span> <strong>0<\/strong>/);
  assert.equal(slice.anchor!.metrics.find(metric => metric.label === 'full_net_BTC')!.value, '47/13');
});

test('archive ledger shows eligible CVD without substituting its eligible interval increment', () => {
  const schema = ['scope', 'start_ns', 'end_ns', 'signed_BTC', 'observed_CVD_BTC', 'eligible_signed_BTC', 'eligible_CVD_BTC', 'divergence', 'coverage', 'segment', 'clock'];
  const values: Record<string, string> = { scope: 'spot', start_ns: '9007199254740993', end_ns: '9007199254740999', signed_BTC: '-3/7', observed_CVD_BTC: '9007199254740993/7', eligible_signed_BTC: '11/13', eligible_CVD_BTC: '17/19', divergence: '-1/3', coverage: 'partial', segment: 'segment-a', clock: 'exchange-event' };
  const input = lane([{ ...row('spot'), values: schema.map(column => values[column] ?? null) }], { columns: schema });
  const slice = projectFlowSlice(input, 'spot', 'aggregate');
  const html = renderToStaticMarkup(createElement(FlowSlice, { lane: input, selected: 'spot', slice, onSelect: () => assert.fail('Rendering cannot select') }));
  assert.match(html, /data-flow-metric="signed_BTC"><span data-flow-value=""[^>]*>-3\/7<\/span>/);
  assert.match(html, /data-flow-metric="observed_CVD_BTC"><span data-flow-value=""[^>]*>9007199254740993\/7<\/span>/);
  assert.match(html, /data-flow-metric="eligible_CVD_BTC"><span data-flow-value=""[^>]*>17\/19<\/span>/);
  assert.match(html, /data-flow-accumulation="unknown"><strong>Accumulation anchor unknown/);
  assert.doesNotMatch(html, /data-flow-accumulation="same-anchor"/);
  assert.match(html, /coverage<\/span> <strong>partial<\/strong>/);
  assert.equal(slice.anchor!.metrics.find(metric => metric.label === 'eligible_signed_BTC')!.value, '11/13');
});

test('same-interval CVD exposes unequal or unknown accumulation anchors without excluding increments', () => {
  const input = lane([
    row('spot'),
    row('postgap-perp', { anchor_ns: '9007199254740500', segment: 'segment-b' }),
    row('unknown-anchor', { anchor_ns: null }),
    row('different-segment', { segment: 'segment-c' }),
  ].map(item => ({ ...item, values: [...item.values, '-5/11'] })), { columns: [...columns, 'signed_BTC'] });
  const slice = projectFlowSlice(input, 'spot');
  assert.deepEqual([...slice.keys], input.rows.map(item => item.key));
  const html = renderToStaticMarkup(createElement(FlowSlice, { lane: input, selected: 'spot', slice, onSelect: () => assert.fail('Rendering cannot select') }));
  const rows = html.match(/<tr[^>]*data-flow-key="[^"]+"[\s\S]*?<\/tr>/g)!;
  assert.match(rows[0]!, /data-flow-accumulation="same-anchor"/);
  assert.match(rows[1]!, /data-flow-metric="CVD_BTC"><span data-flow-value=""[^>]*>9007199254740993\/7<\/span><small[^>]*data-flow-accumulation="unmatched"><strong>Unmatched accumulation anchor/);
  assert.match(rows[1]!, /data-flow-metric="signed_BTC"><span data-flow-value=""[^>]*>-5\/11<\/span><\/td>/);
  assert.match(rows[1]!, /anchor_ns: 9007199254740500 · segment: segment-b/);
  assert.match(rows[2]!, /data-flow-accumulation="unknown"><strong>Accumulation anchor unknown/);
  assert.match(rows[3]!, /data-flow-accumulation="segment-mismatch"><strong>Native segment differs/);
  assert.ok(rows.every(item => !/<details[\s\S]*data-flow-accumulation=/.test(item)));
  const reselected = renderToStaticMarkup(createElement(FlowSlice, { lane: input, selected: 'postgap-perp', slice: projectFlowSlice(input, 'postgap-perp'), onSelect: () => assert.fail('Rendering cannot select') }));
  assert.match(reselected, /data-flow-key="spot"[\s\S]*?data-flow-accumulation="unmatched"/);
});

test('risk perspective preserves point and pulse extents, native exact values and signed server intensity', () => {
  const rows = [row('pulse'), row('point'), row('zero')];
  const input = lane(rows, {
    id: 'thresholds', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'],
    rows: rows.map(item => ({ ...item, values: ['long', '9007199254740993', '9007199254740993', '90/7', '14', 'BTC', 'USDT/BTC'] })),
    tiles: [
      { key: 'pulse', series: 'threshold:long', x: 250, y: 500, x0: 250, x1: 250, y0: 400, y1: 600, magnitude: 800, value: '-9007199254740993/7', state: 'reported' },
      { key: 'point', series: 'threshold:long', x: 500, y: 500, magnitude: 0, value: null, state: 'gap' },
      { key: 'zero', series: 'threshold:long', x: 750, y: 500, magnitude: 0, value: '0', state: 'reported' },
    ],
  });
  const [panel] = projectIntelligenceLane(input);
  const marks = projectLiquidationMarks(panel!);
  assert.equal(marks[0]!.x0, marks[0]!.x1);
  assert.equal(marks[0]!.height, -0.8);
  assert.equal(marks[0]!.tone, 'negative');
  assert.match(marks[0]!.label, /-9007199254740993\/7 BTC/);
  assert.match(marks[0]!.label, /Instantaneous snapshot; no duration/);
  assert.deepEqual(marks.map(mark => mark.key), ['pulse', 'zero']);
  assert.equal(marks[1]!.x0, marks[1]!.x1);
  assert.equal(marks[1]!.y0, marks[1]!.y1);
  assert.equal(marks[1]!.height, 0);
  assert.match(marks[1]!.label, /Point projection; bin extents unavailable/);
  const html = renderToStaticMarkup(createElement(IntelligencePlot, { lane: input, selected: 'pulse', onSelect: () => assert.fail('Rendering cannot select') }));
  assert.match(html, /Native time \/ price cross section/);
  assert.match(html, /Inspect pulse/);
  assert.match(html, /800\/1000/);
});

test('same series cannot merge risk source, side or price roles', () => {
  const input = lane([row('long'), row('short'), row('mark-price'), row('other-source')], {
    id: 'thresholds', columns: ['side', 'role', 'unit', 'price_unit'],
    rows: [
      { ...row('long'), values: ['long', 'liquidation', 'BTC', 'USDT/BTC'] },
      { ...row('short'), values: ['short', 'liquidation', 'BTC', 'USDT/BTC'] },
      { ...row('mark-price'), values: ['long', 'mark', 'BTC', 'USDT/BTC'] },
      { ...row('other-source'), source: 'Controlled independent source', values: ['long', 'liquidation', 'BTC', 'USDT/BTC'] },
    ],
    tiles: ['long', 'short', 'mark-price', 'other-source'].map(key => ({ key, series: 'reported', x: 500, y: 500, magnitude: 500, value: '1/7', state: 'reported' })),
  });
  const panels = projectIntelligenceLane(input);
  assert.deepEqual(panels.map(panel => panel.series[0]!.marks[0]!.row.key), ['long', 'short', 'mark-price', 'other-source']);
});
