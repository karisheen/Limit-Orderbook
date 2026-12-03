import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import type { Lane, Row, Tile } from './intelligence-client.ts';
import { IntelligencePlot, intelligenceCoordinates, intelligenceSign, projectIntelligenceLane, projectLiquidationMarks, projectLiquidationTicks } from './IntelligencePlot.tsx';

// Authored engineering samples, never market evidence.
const columns = ['start_ns', 'end_ns', 'scope', 'CVD_BTC', 'segment', 'clock', 'unit', 'start_utc', 'divergence'];
function sample(key: string, start: string, end: string, options: { value?: string | null; segment?: string | null; clock?: string | null; unit?: string; scope?: string; source?: string } = {}): Row {
  const value = options.value === undefined ? '9007199254740993/7' : options.value;
  return {
    key, values: [start, end, options.scope ?? 'spot', value, options.segment === undefined ? '0' : options.segment,
      options.clock === undefined ? 'exchange-event' : options.clock, options.unit ?? 'BTC', '2025-01-01T00:00:00Z', '1/3'],
    status: value === null ? 'gap' : 'partial', source: options.source ?? 'Controlled source',
    reason: value === null ? 'Missing bin' : null, valid_ns: start, known_ns: '9007199254740999',
  };
}
function tile(row: Row, x: number, overrides: Partial<Tile> = {}): Tile {
  return { key: row.key, series: 'spot:observed_CVD_BTC:segment:0', x, y: 750, magnitude: 500, value: row.values[3] ?? null, state: row.status, ...overrides };
}
function lane(rows: Row[], tiles: Tile[], overrides: Partial<Lane> = {}): Lane {
  return { id: 'flow', title: 'Controlled CVD', status: 'partial', source: 'Controlled source', unit: 'BTC; USDT; dimensionless',
    formula: 'Exact server projection', coverage: 'Authored samples only', note: 'No market coverage claim', columns, rows, tiles,
    total: rows.length, omitted: 0, ...overrides };
}
function markup(input: Lane, selected: string | null = null): string {
  return renderToStaticMarkup(createElement(IntelligencePlot, { lane: input, selected, onSelect: () => assert.fail('Rendering cannot select a row') }));
}

test('integer geometry projects independently of exact amounts and nanoseconds', () => {
  const row = sample('exact', '9007199254740993', '9007199254740994');
  const input = Object.freeze(tile(row, 125, { y: 1000 }));
  assert.deepEqual(intelligenceCoordinates(input), { x: 185, y: 20 });
  const projected = projectIntelligenceLane(lane([row], [input]));
  const mark = projected[0]!.series[0]!.marks[0]!;
  assert.equal(mark.tile, input);
  assert.equal(mark.row, row);
  assert.equal(mark.start, '9007199254740993');
  assert.equal(mark.tile.value, '9007199254740993/7');
  assert.match(markup(lane([row], [input])), /9007199254740993\/7/);
});

test('CVD joins only explicit contiguous intervals within one segment', () => {
  const rows = [sample('a', '0', '10'), sample('b', '10', '20'), sample('after-gap', '30', '40'), sample('reset', '40', '50', { segment: '1' })];
  const tiles = rows.map((row, index) => tile(row, index * 100, index === 3 ? { series: 'spot:observed_CVD_BTC:segment:1' } : {}));
  const panel = projectIntelligenceLane(lane(rows, tiles))[0]!;
  assert.deepEqual(panel.series.map(series => series.segments.map(segment => segment.map(mark => mark.tile.key))), [[['a', 'b'], ['after-gap']], [['reset']]]);
});

test('null bins, state changes and unknown continuity cannot fabricate connecting lines', () => {
  const rows = [sample('a', '0', '10'), sample('missing', '10', '20', { value: null }), sample('c', '20', '30'), sample('unknown-segment', '30', '40', { segment: null })];
  const panels = projectIntelligenceLane(lane(rows, rows.map((row, index) => tile(row, index * 100))));
  assert.deepEqual(panels.flatMap(panel => panel.series.flatMap(series => series.segments.map(segment => segment.length))), [1, 1, 1, 1]);
  const adjacent = [sample('a', '0', '10'), sample('b', '10', '20')];
  const changedState = projectIntelligenceLane(lane(adjacent, [tile(adjacent[0]!, 0), tile(adjacent[1]!, 100, { state: 'full' })]));
  assert.deepEqual(changedState[0]!.series[0]!.segments.map(segment => segment.length), [1, 1]);
});

test('clock, source, unit and independent series cannot leak into a CVD connection', () => {
  const rows = [sample('a', '0', '10'), sample('source-change', '10', '20', { source: 'Other controlled source' }),
    sample('clock-change', '20', '30', { clock: 'local-receipt' }), sample('quote-unit', '30', '40', { unit: 'USDT' })];
  const panels = projectIntelligenceLane(lane(rows, rows.map((row, index) => tile(row, index * 100))));
  assert.equal(panels.length, 4);
  assert.deepEqual(panels.map(panel => [panel.unit, panel.clock]), [['BTC', 'exchange-event'], ['BTC', 'exchange-event'], ['BTC', 'local-receipt'], ['USDT', 'exchange-event']]);
  assert.equal(panels[0]!.series.length, 1);
  assert.ok(panels.every(panel => panel.series.every(series => series.segments.every(segment => segment.length === 1))));
  const noClock = [sample('a', '0', '10', { clock: null }), sample('b', '10', '20', { clock: null })];
  assert.deepEqual(projectIntelligenceLane(lane(noClock, noClock.map((row, index) => tile(row, index * 100))))[0]!.series[0]!.segments.map(segment => segment.length), [1, 1]);
});

test('spot and perp retain a common scale while divergence has a separate unit fence', () => {
  const rows = [sample('spot', '0', '10'), sample('perp', '0', '10', { scope: 'perp', value: '-2' })];
  const input = lane(rows, [tile(rows[0]!, 500, { series: 'combined:divergence', value: '1/3' }), tile(rows[0]!, 500), tile(rows[1]!, 500, { series: 'perp:observed_CVD_BTC:segment:0', y: 200 })]);
  const panels = projectIntelligenceLane(input);
  assert.deepEqual(panels.map(panel => [panel.kind, panel.unit]), [['flow', 'BTC'], ['divergence', 'dimensionless']]);
  assert.equal(panels[0]!.series.length, 2);
  assert.equal(panels[0]!.series[1]!.marks[0]!.tile.y, 200);
  assert.equal(panels[1]!.series[0]!.marks[0]!.tile.value, '1/3');
  const html = markup(input);
  assert.ok(html.indexOf('Observed CVD') < html.indexOf('Increment divergence'));
  assert.match(html, /<details class="intelligence-plot-secondary"><summary>Increment divergence/);
  assert.match(html, /Spot \/ Perpetual/);
  assert.match(html, /UTC sample times/);
});

test('scenario price/time bins remain unsummed selectable alternatives with exact price units', () => {
  const rows: Row[] = ['scenario-a', 'scenario-b'].map(key => ({ key, values: [key, 'long', '9007199254740993', '9007199254740994', '18000/199', '91', '5', 'BTC', 'USDT/BTC', '2025-01-01T00:00:00Z'], status: 'modeled', source: 'Controlled scenario', reason: null, valid_ns: '9007199254740993', known_ns: '9007199254740999' }));
  const input = lane(rows, rows.map(row => ({ key: row.key, series: row.key, x: 500, y: 250, x0: 400, x1: 600, y0: 200, y1: 300, magnitude: 600, value: '5', state: 'modeled' })), {
    id: 'zones', columns: ['Series', 'Side', 'Time start ns', 'Time end ns', 'Price low', 'Price high', 'Base size', 'Unit', 'Price unit', 'Time start UTC'],
  });
  const panels = projectIntelligenceLane(input);
  assert.deepEqual(panels.map(panel => panel.series[0]!.marks[0]!.tile.value), ['5', '5']);
  assert.equal(panels[0]!.series[0]!.marks[0]!.price, '[18000/199, 91) USDT/BTC');
  assert.equal(panels[0]!.series[0]!.marks[0]!.time, '2025-01-01T00:00:00Z');
  const html = markup(input);
  assert.match(html, /Modeled alternatives/);
  assert.match(html, /never additive/);
  assert.match(html, /Separate view<select/);
  assert.match(html, /Price · USDT\/BTC/);
  assert.match(html, /Intensity: BTC/);
  assert.match(html, /fill-opacity="0.6"/);
  assert.match(html, /data-intelligence-key="scenario-a"/);
  assert.doesNotMatch(html, /data-intelligence-key="scenario-b"/);
  const selectedAlternative = markup(input, 'scenario-b');
  assert.match(selectedAlternative, /data-intelligence-key="scenario-b"[^>]*aria-pressed="true"/);
  assert.doesNotMatch(selectedAlternative, /data-intelligence-key="scenario-a"/);
  assert.doesNotMatch(html, /<polyline/);
  assert.match(html, /class="intelligence-plot-glyph" x="-100" y="-13" width="200" height="26" data-x0="400" data-x1="600" data-y0="200" data-y1="300"/);
});

test('single-point, zero and missing projections remain inspectable and distinct', () => {
  assert.equal(intelligenceSign(null), 'missing');
  assert.equal(intelligenceSign('0/7'), 'zero');
  assert.equal(intelligenceSign('-0.000'), 'zero');
  assert.equal(intelligenceSign('-1/7'), 'negative −');
  assert.equal(intelligenceSign('9007199254740993/7'), 'positive +');
  assert.equal(intelligenceSign('0.0000000000000000001'), 'positive +');
  assert.equal(intelligenceSign('-0.0000000000000000001'), 'negative −');
  const row = sample('single', '0', '10', { value: '0' });
  const html = markup(lane([row], [tile(row, 1000)]), row.key);
  assert.match(html, /data-intelligence-key="single"[^>]*tabindex="0"[^>]*aria-pressed="true"/);
  assert.match(html, /zero; partial/);
  assert.doesNotMatch(html, /<polyline/);
  const missing = sample('missing', '0', '10', { value: null });
  assert.match(markup(lane([missing], [tile(missing, 1000)])), /missing; gap/);
});

test('row identity, not tile index, controls selection after paging or reordering', () => {
  const rows = [sample('a', '0', '10'), sample('b', '10', '20')];
  const tiles = [tile(rows[0]!, 0), tile(rows[1]!, 100)];
  const html = markup(lane([...rows].reverse(), [...tiles].reverse()), 'b');
  assert.match(html, /data-intelligence-key="b"[^>]*aria-pressed="true"/);
  assert.match(html, /data-intelligence-key="a"[^>]*aria-pressed="false"/);
  const paged = markup(lane([rows[0]!], [tiles[0]!], { omitted: 1 }), 'b');
  assert.match(paged, /Selected row is outside this page/);
  assert.doesNotMatch(paged, /aria-pressed="true"/);
  assert.match(paged, /1 rows omitted/);
});

test('unavailable lanes explain absence without fabricating a zero or an exact table', () => {
  const html = markup(lane([], [], { status: 'unavailable', note: 'No admitted source' }));
  assert.match(html, /data-testid="intelligence-plot"/);
  assert.match(html, /No server projection available/);
  assert.match(html, /No admitted source/);
  assert.match(html, /absence is not zero/);
  assert.doesNotMatch(html, /<svg|<table/);
});

test('forced reports and reported thresholds keep their different evidence labels', () => {
  const row = sample('report', '0', '10', { value: '1', unit: 'reports' });
  const forced = markup(lane([row], [tile(row, 500, { series: 'bybit:bankruptcy:report_count' })], { id: 'forced', unit: 'reports' }));
  assert.match(forced, /Forced reports/);
  assert.match(forced, /report counts, not executed quantities/);
  assert.match(forced, /1 reports; positive/);
  const threshold = sample('threshold', '0', '10', { value: '1' });
  const reported = markup(lane([threshold], [tile(threshold, 500, { series: 'reported:isolated:long' })], { id: 'thresholds' }));
  assert.match(reported, /Source-reported thresholds/);
  assert.match(reported, /not executed liquidations/);
  assert.doesNotMatch(reported, /Modeled alternatives/);
});

test('paged UTC samples label their normalized positions, not the full domain endpoints', () => {
  const rows = [sample('first-page', '0', '10'), sample('last-on-page', '10', '20')];
  rows[1]!.values[7] = '2025-01-01T00:16:00Z';
  const input = lane(rows, [tile(rows[0]!, 0), tile(rows[1]!, 300)], { omitted: 120 });
  const html = markup(input);
  assert.match(html, /title="2025-01-01T00:16:00Z" data-normalized-x="300" data-intelligence-tick-key="last-on-page" data-time-ns="10" style="left:30\.76923076923077%"/);
  assert.match(html, /role="region" aria-label="Observed CVD · Spot \/ Perpetual chart horizontal scroll" tabindex="0"/);
  assert.match(html, /120 rows omitted/);
});

test('observed venues and overlapping combined totals occupy distinct aligned panels', () => {
  const scopes = ['binance-spot', 'binance-perp', 'bybit-spot', 'bybit-perp', 'binance', 'bybit', 'consolidated-spot', 'consolidated-perp', 'consolidated'];
  const rows = scopes.map(scope => sample(scope, '0', '10', { scope }));
  const input = lane(rows, rows.map(row => tile(row, 300, { series: `${row.key}:observed_CVD_BTC:segment:0` })));
  const panels = projectIntelligenceLane(input);
  assert.deepEqual(panels.map(panel => panel.series.flatMap(series => series.marks.map(mark => mark.row.key))),
    [['binance-spot', 'binance-perp'], ['bybit-spot', 'bybit-perp'], ['binance'], ['bybit'], ['consolidated-spot', 'consolidated-perp'], ['consolidated']]);
  assert.equal(new Set(panels.map(panel => panel.label)).size, panels.length);
  assert.ok(panels.every(panel => panel.series.every(series => series.marks.every(mark => mark.tile.x === 300 && mark.tile.y === 750))));
  assert.match(markup(input), /binance · Combined legs/);
});

test('zero and unequal histogram extents retain exact size, mass and interval labels', () => {
  const rows: Row[] = [
    { key: 'snapshot', values: ['long', '9007199254740993', '9007199254740994', '90', '95', 'BTC', 'USDT/BTC'], status: 'reported', source: 'Controlled source', reason: null, valid_ns: '9007199254740994', known_ns: '9007199254740999' },
    { key: 'wide', values: ['long', '9007199254740993', '9007199254740999', '95', '105', 'BTC', 'USDT/BTC'], status: 'reported', source: 'Controlled source', reason: null, valid_ns: '9007199254740999', known_ns: '9007199254740999' },
  ];
  const input = lane(rows, [
    tile(rows[0]!, 250, { series: 'threshold:long', y: 200, x0: 250, x1: 250, y0: 100, y1: 300, magnitude: 200, value: '9007199254740993/7' }),
    tile(rows[1]!, 500, { series: 'threshold:long', y: 600, x0: 250, x1: 750, y0: 400, y1: 800, magnitude: 800, value: '4' }),
  ], { id: 'thresholds', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'] });
  const html = markup(input, 'snapshot');
  assert.match(html, /class="intelligence-plot-glyph" x="0" y="-26" width="0" height="52"[^>]*fill-opacity="0.2"/);
  assert.match(html, /class="intelligence-plot-glyph" x="-250" y="-52" width="500" height="104"[^>]*fill-opacity="0.8"/);
  assert.match(html, /Clipped\/subpixel time extent; no extent inflated/);
  assert.match(html, /exact interval \[9007199254740993, 9007199254740994\) ns/);
  assert.match(html, /9007199254740993\/7 BTC/);
  assert.match(html, /price \[90, 95\) USDT\/BTC/);
  assert.match(html, /class="intelligence-plot-instant"/);
  rows[0]!.values[2] = rows[0]!.values[1]!;
  assert.match(markup(input), /Instantaneous snapshot; no duration/);
});

test('selecting a different side and fee alternative renders only its exact mass and bounds', () => {
  const rows: Row[] = [
    { key: 'high-long', values: ['high reserve', 'long', 'tier-0', '0.003', '8', 'BTC', 'USDT/BTC'], status: 'modeled', source: 'Controlled scenario', reason: null, valid_ns: '10', known_ns: '20' },
    { key: 'low-short', values: ['low reserve', 'short', 'tier-1', '0.001', '3/7', 'BTC', 'USDT/BTC'], status: 'modeled', source: 'Controlled scenario', reason: null, valid_ns: '10', known_ns: '20' },
  ];
  const input = lane(rows, rows.map((row, index) => tile(row, 500, { series: row.key, value: row.values[4]!, y: 500,
    x0: 200, x1: 800, y0: 400 + index * 50, y1: 600 + index * 50 })), {
    id: 'zones', columns: ['series', 'side', 'tier', 'fee', 'mass', 'unit', 'price_unit'],
  });
  const html = markup(input, 'low-short');
  assert.match(html, /<option[^>]*selected="">low reserve · short · BTC/);
  assert.match(html, /data-intelligence-key="low-short"[^>]*aria-pressed="true"[^>]*aria-label="[^"]*short[^"]*3\/7 BTC/);
  assert.doesNotMatch(html, /data-intelligence-key="high-long"/);
  const selected = projectIntelligenceLane(input).find(panel => panel.series[0]!.marks[0]!.row.key === 'low-short')!;
  assert.deepEqual(selected.series[0]!.marks[0]!.row.values.slice(1, 5), ['short', 'tier-1', '0.001', '3/7']);
});

test('unavailable risk rows withhold geometry while exact reasons remain distinct from observed zero', () => {
  const rows = ['missing', 'stale', 'zero'].map(key => ({
    ...sample(key, '9007199254740993', '9007199254740999'),
    values: ['long', '9007199254740993', '9007199254740999', '90', '95', 'BTC', 'USDT/BTC'],
    status: key === 'zero' ? 'reported' : key === 'missing' ? 'gap' : 'stale',
    reason: key === 'zero' ? null : `${key} native evidence`,
  }));
  const input = lane(rows, rows.map((row, index) => tile(row, 200 + index * 200, {
    series: 'threshold:long', state: row.status, value: index === 0 ? null : index === 1 ? '7' : '0',
    x0: 100 + index * 200, x1: 300 + index * 200, y0: 200, y1: 400, magnitude: 700,
  })), { id: 'thresholds', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'] });
  const panel = projectIntelligenceLane(input)[0]!;
  assert.deepEqual(projectLiquidationMarks(panel).map(mark => [mark.key, mark.height, mark.tone]), [['zero', 0, 'neutral']]);
  const html = markup(input, 'missing');
  assert.match(html, /2 unavailable projection rows withheld; not observed zero/);
  assert.match(html, /Inspect missing/);
  assert.match(html, /missing native evidence/);
  assert.match(html, /stale native evidence/);
  const unavailableMark = html.match(/<g data-intelligence-key="missing"[\s\S]*?<\/g>/)![0];
  assert.doesNotMatch(unavailableMark, /data-x0=/);
  assert.match(unavailableMark, /class="intelligence-plot-symbol"/);
  assert.match(html, /Unavailable<\/td>|Unavailable BTC/);
  assert.match(html, /0 BTC; zero; reported/);
});

test('risk floor prices increase with the native 2D axis and ticks retain exact clipped time and price boundaries', () => {
  const rows = ['low', 'high'].map((key, index) => ({
    ...sample(key, '9007199254740993', '9007199254741999'),
    values: ['long', '9007199254740993', '9007199254741999', index ? '95' : '18000/199', index ? '105' : '95', 'BTC', 'USDT/BTC'],
  }));
  const input = lane(rows, rows.map((row, index) => tile(row, 500, {
    series: 'threshold:long', x0: 0, x1: 1000, y: index ? 700 : 300, y0: index ? 500 : 100, y1: index ? 900 : 500,
    value: '3/7', state: 'reported',
  })), { id: 'thresholds', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'] });
  const bounds = { startNs: '9007199254740994', endNs: '9007199254741998' };
  const panel = projectIntelligenceLane(input, bounds)[0]!;
  const marks = projectLiquidationMarks(panel);
  assert.deepEqual(marks.map(mark => [mark.y0, mark.y1]), [[0.1, 0.5], [0.5, 0.9]]);
  assert.ok(intelligenceCoordinates(input.tiles[0]!).y > intelligenceCoordinates(input.tiles[1]!).y);
  assert.match(marks[0]!.label, /Bounds-clipped to applied time window; native interval unchanged/);
  assert.match(marks[0]!.label, /exact interval \[9007199254740993, 9007199254741999\) ns/);
  assert.deepEqual(projectLiquidationTicks(panel), {
    xTicks: [{ at: 0, label: '9007199254740994 ns · clipped boundary' }, { at: 1, label: '9007199254741998 ns · clipped boundary' }],
    yTicks: [{ at: 0.1, label: '18000/199 USDT/BTC' }, { at: 0.9, label: '105 USDT/BTC' }],
  });
  const html = renderToStaticMarkup(createElement(IntelligencePlot, { lane: input, selected: 'low', onSelect: () => assert.fail('Rendering cannot select'), ...bounds }));
  assert.match(html, /data-axis="time" data-normalized-at="0"><dt>Time<\/dt><dd>9007199254740994 ns · clipped boundary/);
  assert.match(html, /data-axis="price" data-normalized-at="0.9"><dt>Price<\/dt><dd>105 USDT\/BTC/);
  assert.match(html, /not native units/);
});

test('paged and collapsed risk samples never invent query endpoints or normalize native price labels', () => {
  const row = { ...sample('paged', '9007199254740993', '9007199254740999'), values: ['long', '9007199254740993', '9007199254740999', '91/7', '95/7', 'BTC', 'USDT/BTC'] };
  const input = lane([row], [tile(row, 300, { series: 'threshold:long', x0: 200, x1: 400, y: 250, y0: 100, y1: 400 })],
    { id: 'thresholds', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'], omitted: 20 });
  let panel = projectIntelligenceLane(input)[0]!;
  assert.deepEqual(projectLiquidationTicks(panel).xTicks, [{ at: 0.2, label: '9007199254740993 ns' }, { at: 0.4, label: '9007199254740999 ns' }]);
  assert.match(projectLiquidationMarks(panel)[0]!.label, /Bounds-clipped status unknown/);
  input.tiles[0] = { ...input.tiles[0]!, x: 0, x0: 0, x1: 0 };
  panel = projectIntelligenceLane(input)[0]!;
  assert.deepEqual(projectLiquidationTicks(panel).xTicks, [{ at: 0, label: '[9007199254740993 ns, 9007199254740999 ns) · native interval sample; clipping unknown' }]);
  assert.match(projectLiquidationMarks(panel)[0]!.label, /Clipped\/subpixel time extent; no extent inflated/);
  const point = input.tiles[0]!;
  for (const extent of ['x0', 'x1', 'y0', 'y1'] as const) delete point[extent];
  panel = projectIntelligenceLane(input)[0]!;
  assert.match(projectLiquidationMarks(panel)[0]!.label, /Point projection; bin extents unavailable/);
  assert.deepEqual(projectLiquidationTicks(panel).yTicks, [{ at: 0.25, label: '[91/7, 95/7) USDT/BTC · native price sample' }]);
});

test('a reused tile series cannot combine source, scenario or side alternatives', () => {
  const rows = [
    ['a-long', 'scenario-a', 'long', 'Controlled source'],
    ['a-short', 'scenario-a', 'short', 'Controlled source'],
    ['b-long', 'scenario-b', 'long', 'Controlled source'],
    ['other-source', 'scenario-a', 'long', 'Other controlled source'],
  ].map(([key, scenario, side, source]) => ({ ...sample(key!, '10', '20'), source: source!, values: [scenario!, side!, '10', '20', '90', '95', 'BTC', 'USDT/BTC'] }));
  const input = lane(rows, rows.map(row => tile(row, 500, { series: 'shared', value: '3/7' })), {
    id: 'zones', columns: ['scenario', 'side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'],
  });
  assert.deepEqual(projectIntelligenceLane(input).map(panel => panel.series.flatMap(series => series.marks.map(mark => mark.row.key))), [['a-long'], ['a-short'], ['b-long'], ['other-source']]);
  const html = markup(input, 'b-long');
  assert.match(html, /never additive/);
  assert.match(html, /data-intelligence-key="b-long"/);
  assert.doesNotMatch(html, /data-intelligence-key="a-long"|data-intelligence-key="a-short"|data-intelligence-key="other-source"/);
});

test('snapshot assumptions do not split a stable scenario family and follow the selected cut', () => {
  const rows = ['cut-a', 'cut-b'].map((key, index) => ({
    ...sample(key, `${10 + index * 10}`, `${20 + index * 10}`),
    values: ['scenario-a', 'long', `${10 + index * 10}`, `${20 + index * 10}`, '90', '95', 'BTC', 'USDT/BTC', `inventory state=${10 + index * 10}; selected cut ${key}`],
  }));
  const input = lane(rows, rows.map((row, index) => tile(row, 200 + index * 300, {
    series: 'source:scenario-a:schedule:vintage:family-0123456789abcdef:long:isolated', state: 'isolated',
    value: index ? '9' : '6', magnitude: index ? 900 : 600, x0: 100 + index * 300, x1: 300 + index * 300, y0: 200, y1: 400,
  })), { id: 'zones', columns: ['scenario', 'side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit', 'assumptions'] });
  const panels = projectIntelligenceLane(input);
  assert.equal(panels.length, 1);
  assert.deepEqual(panels[0]!.series[0]!.marks.map(mark => [mark.start, mark.tile.value]), [['10', '6'], ['20', '9']]);
  const html = markup(input, 'cut-b');
  assert.match(html, /data-intelligence-key="cut-a"/);
  assert.match(html, /data-intelligence-key="cut-b"/);
  assert.match(html, /Selected alternative assumptions<\/summary><p>inventory state=20; selected cut cut-b/);
  assert.doesNotMatch(html, /inventory state=10; selected cut cut-a/);
  assert.match(html, /data-cross-section-key="cut-b"/);
  assert.doesNotMatch(html, /data-cross-section-key="cut-a"/);
  assert.deepEqual(projectLiquidationMarks(panels[0]!).map(mark => mark.tone), ['model', 'model']);
});

test('true structural alternatives stay separate even with reused series and mutable prose', () => {
  const structural = ['scenario', 'population', 'instrument', 'input_vintage', 'schedule', 'side', 'margin_mode', 'price_role', 'price_source', 'price_unit', 'unit'];
  const base = ['scenario-a', 'population-a', 'linear-btc', 'vintage-a', 'schedule-a', 'long', 'isolated', 'liquidation', 'mark-a', 'USDT/BTC', 'BTC'];
  const rows = [base, ...base.map((_, index) => base.map((value, column) => column === index ? `${value}-alternative` : value))]
    .map((values, index) => ({ ...sample(`alternative-${index}`, '10', '20'), values: [...values, `snapshot cut ${index}`] }));
  const input = lane(rows, rows.map(row => tile(row, 500, { series: 'shared', value: '3' })), { id: 'zones', columns: [...structural, 'assumptions'] });
  assert.equal(projectIntelligenceLane(input).length, rows.length);
  const stable = lane([rows[0]!, { ...rows[0]!, key: 'other-family' }], [
    tile(rows[0]!, 200, { series: 'source:scenario:family-aaaaaaaaaaaaaaaa' }),
    tile({ ...rows[0]!, key: 'other-family' }, 400, { series: 'source:scenario:family-bbbbbbbbbbbbbbbb' }),
  ], { id: 'zones', columns: [...structural, 'assumptions'] });
  assert.equal(projectIntelligenceLane(stable).length, 2);
});

test('intensity samples exclude null and unavailable extrema but retain observed zero', () => {
  const rows = ['missing', 'stale', 'zero', 'observed'].map(key => sample(key, '10', '20', { unit: 'BTC' }));
  const tiles = rows.map((row, index) => tile(row, 100 + index * 200, {
    series: 'reported:long', magnitude: [0, 1000, 0, 600][index]!, value: [null, '99', '0', '6'][index]!,
    state: ['missing', 'stale', 'reported', 'reported'][index]!,
  }));
  const input = lane(rows, tiles, { id: 'thresholds' });
  const html = markup(input);
  assert.match(html, /Faintest displayed · 0\/1000<\/dt><dd>0 BTC/);
  assert.match(html, /Strongest displayed · 600\/1000<\/dt><dd>6 BTC/);
  assert.doesNotMatch(html, /Strongest displayed · 1000/);
  const missing = markup({ ...input, rows: rows.slice(0, 2), tiles: tiles.slice(0, 2), total: 2 });
  assert.match(missing, /No available intensity samples/);
  assert.doesNotMatch(missing, /Faintest displayed|Strongest displayed/);
});

test('palette roles follow evidence lanes rather than isolated margin state', () => {
  for (const [id, side, palette, tone] of [
    ['zones', 'long', 'model-long', 'model'], ['zones', 'short', 'model-short', 'model'],
    ['thresholds', 'long', 'threshold', 'positive'], ['forced', 'long', 'report', 'positive'],
  ] as const) {
    const row = { ...sample('role', '10', '20'), values: [side, id === 'forced' ? 'reports' : 'BTC'] };
    const input = lane([row], [tile(row, 500, { series: 'shared', value: '6', state: 'isolated', x0: 200, x1: 800, y0: 200, y1: 600 })], { id, columns: ['side', 'unit'] });
    assert.equal(projectLiquidationMarks(projectIntelligenceLane(input)[0]!)[0]!.tone, tone);
    const html = markup(input);
    assert.match(html, new RegExp(`data-risk-palette="${palette}"`));
    assert.match(html, /fill-opacity="0.5"/);
    assert.match(html, /data-state="isolated"/);
    assert.match(html, new RegExp(`url\\(#[^"]*-${id === 'forced' ? 'report' : id === 'thresholds' ? 'threshold' : side}\\)`));
  }
});

test('flow cursor exposes exact UTC and scope with distinct native leg markers', () => {
  const rows = [
    sample('spot-cut', '1735689600000000001', '1735689900000000001', { scope: 'venue-spot' }),
    sample('perp-cut', '1735689600000000001', '1735689900000000001', { scope: 'venue-perp' }),
  ];
  const html = renderToStaticMarkup(createElement(IntelligencePlot, { lane: lane(rows, rows.map(row => tile(row, 500))), selected: 'spot-cut', basis: 'observed', onSelect: () => assert.fail('Rendering cannot select') }));
  assert.match(html, /2025-01-01 00:00:00.000000001 UTC · venue-spot/);
  assert.match(html, /2025-01-01 00:00:00.000000001 UTC · venue-perp/);
  assert.match(html, /data-flow-leg="spot"/);
  assert.match(html, /data-flow-leg="perp"/);
  assert.match(html, /never sum these comparisons/);
});

test('an unavailable native row cannot supply intensity even with a populated projection', () => {
  const row = { ...sample('withheld', '10', '20'), status: 'unavailable', reason: 'Native evidence withheld' };
  const input = lane([row], [tile(row, 500, { value: '99', magnitude: 1000, state: 'isolated' })], { id: 'zones' });
  assert.deepEqual(projectLiquidationMarks(projectIntelligenceLane(input)[0]!), []);
  assert.match(markup(input), /No available intensity samples/);
  assert.doesNotMatch(markup(input), /Strongest displayed/);
});

test('the selected interval profile excludes other cuts and keeps native price height and missingness', () => {
  const rows = [
    ['selected', '10', '20', '90', '95', 'reported'],
    ['same-cut', '10', '20', '95', '105', 'reported'],
    ['other-cut', '20', '30', '90', '95', 'reported'],
    ['missing-bin', '10', '20', '105', '110', 'unavailable'],
  ].map(([key, start, end, low, high, status]) => ({
    ...sample(key!, start!, end!), status: status!,
    values: ['long', start!, end!, low!, high!, 'BTC', 'USDT/BTC'],
  }));
  const input = lane(rows, rows.map((row, index) => tile(row, index === 2 ? 700 : 300, {
    series: 'threshold:long', x0: index === 2 ? 600 : 200, x1: index === 2 ? 800 : 400,
    y: index === 1 ? 600 : 300, y0: index === 1 ? 400 : 200, y1: index === 1 ? 800 : 400,
    value: index === 1 ? '0' : '3/7', magnitude: index === 1 ? 0 : 500, state: row.status,
  })), { id: 'thresholds', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'] });
  const html = markup(input, 'selected');
  const profile = html.match(/<div class="intelligence-native-profile"[\s\S]*?<\/svg>/)![0];
  assert.match(profile, /data-cross-section-key="selected"/);
  assert.match(profile, /data-cross-section-key="same-cut"/);
  assert.doesNotMatch(profile, /data-cross-section-key="other-cut"|data-cross-section-key="missing-bin"/);
  assert.match(profile, /x="8" y="72" width="0" height="104" fill-opacity="0" data-y0="400" data-y1="800"/);
  assert.match(html, /data-native-price="90"/);
  assert.match(html, /data-native-price="95"/);
  assert.match(html, /Native price bin<select/);
  assert.doesNotMatch(markup(input), /data-cross-section-key=/);
});

test('unknown clipped risk edges never label native interval bounds as exact viewport edges', () => {
  const row = { ...sample('unknown-edge', '10', '20'), values: ['long', '10', '20', '90', '95', 'BTC', 'USDT/BTC'] };
  const input = lane([row], [tile(row, 500, {
    series: 'threshold:long', x0: 0, x1: 1000, y0: 200, y1: 400, state: 'reported',
  })], { id: 'thresholds', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'] });
  const html = markup(input, row.key);
  const selectedTime = html.match(/<div class="intelligence-selected-time"[\s\S]*?<\/div>/)![0];
  assert.match(selectedTime, /data-normalized-x="500"/);
  assert.match(selectedTime, /native time sample; clipping unknown/);
  assert.doesNotMatch(selectedTime, /data-normalized-x="0"|data-normalized-x="1000"/);
});

test('fit and shared price viewports align actual bin rectangles, profile, ladder and cursor without changing native geometry', () => {
  const rows = [
    ['floor', '56', '58', 'long'],
    ['ceiling', '94', '96', 'long'],
    ['opposite', '140', '142', 'short'],
  ].map(([key, low, high, side]) => ({
    ...sample(key!, '1735691100000000000', '1735691160000000000'),
    values: [side!, '1735691100000000000', '1735691160000000000', low!, high!, 'BTC', 'USDT/BTC'],
  }));
  const input = lane(rows, rows.map((row, index) => tile(row, 300, {
    series: index === 2 ? 'scenario:short' : 'scenario:long', x0: 200, x1: 400,
    y: [110, 310, 810][index]!, y0: [100, 300, 800][index]!, y1: [120, 320, 820][index]!,
    value: '3/7', magnitude: 400, state: 'modeled',
  })), { id: 'zones', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'] });
  for (const initialPriceScale of ['fit', 'shared'] as const) {
    const html = renderToStaticMarkup(createElement(IntelligencePlot, {
      lane: input, selected: 'floor', initialPriceScale, onSelect: () => assert.fail('Rendering cannot select'),
    }));
    const field = html.match(/<svg class="intelligence-plot-svg"[\s\S]*?<\/svg>/)![0];
    const profile = html.match(/<div class="intelligence-native-profile"[\s\S]*?<\/svg>/)![0];
    const fieldBox = field.match(/viewBox="([^"]+)"/)![1]!.split(' ').map(Number);
    const profileBox = profile.match(/viewBox="([^"]+)"/)![1]!.split(' ').map(Number);
    assert.deepEqual([profileBox[1], profileBox[3]], [fieldBox[1], fieldBox[3]]);
    if (initialPriceScale === 'fit') assert.ok(fieldBox[3]! < 300);
    else assert.deepEqual(fieldBox, [40, 0, 1040, 300]);
    assert.doesNotMatch(field, /data-intelligence-key="opposite"/);
    for (const [index, key] of ['floor', 'ceiling'].entries()) {
      const mark = field.match(new RegExp(`<g data-intelligence-key="${key}"[\\s\\S]*?<\\/g>`))![0];
      const rect = mark.match(/<rect class="intelligence-plot-glyph"[^>]+>/)![0];
      const profileMark = profile.match(new RegExp(`<g[^>]*data-cross-section-key="${key}"[\\s\\S]*?<\\/g>`))![0];
      const profileRect = profileMark.match(/<rect[^>]+>/)![0];
      const translateY = Number(mark.match(/transform="translate\([^ ]+ ([^)]+)\)"/)![1]);
      const rectY = Number(rect.match(/ y="([^"]+)"/)![1]);
      const height = Number(rect.match(/ height="([^"]+)"/)![1]);
      const profileY = Number(profileRect.match(/ y="([^"]+)"/)![1]);
      const profileHeight = Number(profileRect.match(/ height="([^"]+)"/)![1]);
      const at = input.tiles[index]!.y1!;
      const top = (translateY + rectY - fieldBox[1]!) / fieldBox[3]! * 100;
      const bottom = top + height / fieldBox[3]! * 100;
      assert.ok(Math.abs(translateY + rectY - profileY) < 1e-10);
      assert.equal(height, profileHeight);
      assert.ok(top >= 0 && bottom <= 100, 'Every admitted bin stays entirely in view');
      const ladderAt = index === 0 ? input.tiles[index]!.y0! : at;
      const ladderTop = Number(html.match(new RegExp(`data-price-at="${ladderAt}" style="top:([^%]+)%`))![1]);
      assert.ok(Math.abs((index === 0 ? bottom : top) - ladderTop) < 1e-10);
      assert.match(rect, new RegExp(`data-x0="200" data-x1="400" data-y0="${input.tiles[index]!.y0}" data-y1="${at}"`));
      assert.match(rect, /fill-opacity="0.4"/);
      if (key === 'floor') {
        const selectedTop = Number(html.match(/data-native-price="58" style="top:([^%]+)%/)![1]);
        const cursorY = Number(field.match(/class="intelligence-plot-cursor" d="M60 ([^ ]+)H1060"/)![1]);
        assert.ok(Math.abs(top - selectedTop) < 1e-10);
        assert.ok(Math.abs((cursorY - fieldBox[1]!) / fieldBox[3]! * 100 - bottom) < 1e-10);
      }
    }
  }
});

test('a single native level stays on the shared price domain even across multiple intervals', () => {
  const rows = ['first', 'second'].map((key, index) => ({
    ...sample(key, String(index * 10), String(index * 10 + 10)),
    values: ['long', String(index * 10), String(index * 10 + 10), '56', '58', 'BTC', 'USDT/BTC'],
  }));
  const input = lane(rows, rows.map((row, index) => tile(row, 200 + index * 300, {
    series: 'scenario:long', y: 110, y0: 100, y1: 120, x0: 100 + index * 300, x1: 300 + index * 300,
  })), { id: 'zones', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit'] });
  assert.match(markup(input), /class="intelligence-plot-svg" viewBox="40 0 1040 300" data-price-scale="shared"/);
});

test('compact risk interval clocks retain exact UTC boundaries through a day rollover', () => {
  const row = { ...sample('midnight', '1735775999999999999', '1735776000000000001'),
    values: ['long', '1735775999999999999', '1735776000000000001', '56', '58', 'BTC', 'USDT/BTC', '2025-01-01T23:59:59.999999999Z', '2025-01-02T00:00:00.000000001Z'] };
  const input = lane([row], [tile(row, 500, { series: 'scenario:long', y0: 100, y1: 120, x0: 200, x1: 800 })], {
    id: 'zones', columns: ['side', 'time_start_ns', 'time_end_ns', 'price_low', 'price_high', 'unit', 'price_unit', 'time_start_utc', 'time_end_utc'],
  });
  const chooser = markup(input, row.key).match(/Snapshot \/ interval<select[\s\S]*?<\/select>/)![0];
  assert.match(chooser, /title="\[2025-01-01T23:59:59.999999999Z, 2025-01-02T00:00:00.000000001Z\)"/);
  assert.match(chooser, />23:59:59 UTC → 00:00:00 UTC<\/option>/);
  const withoutUtc = { ...input, columns: input.columns.slice(0, -2), rows: [{ ...row, values: row.values.slice(0, -2) }] };
  const nsChooser = markup(withoutUtc, row.key).match(/Snapshot \/ interval<select[\s\S]*?<\/select>/)![0];
  assert.match(nsChooser, />23:59:59 UTC → 00:00:00 UTC<\/option>/);
  assert.match(nsChooser, /1735775999999999999 ns, 1735776000000000001 ns/);
});
