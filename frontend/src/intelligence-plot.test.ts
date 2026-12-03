import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import type { Lane, Row, Tile } from './intelligence-client.ts';
import { IntelligencePlot, intelligenceCoordinates, intelligenceSign, projectIntelligenceLane } from './IntelligencePlot.tsx';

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
