import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import type { Lane, Row } from './intelligence-client.ts';
import { CohortTerrain, projectCohortTerrain } from './CohortTerrain.tsx';

// Authored numerical edge cases, not market evidence or account identities.
const columns = ['Quote', 'Long', 'Short', 'Gross', 'Net', 'Bias', 'Long share', 'Long/short', 'HHI', 'Largest share', 'Eligible accounts', 'Coverage and attrition', 'Row kind', 'Cohort', 'Market', 'Contract', 'DEX', 'Base'];
function cell(key: string, fields: Record<string, string | null> = {}, meta: Partial<Omit<Row, 'key' | 'values'>> = {}): Row {
  const values: Record<string, string | null> = { Quote: 'USD', Long: '6', Short: '4', Gross: '10', Net: '2', Bias: '1/5',
    'Eligible accounts': '20', 'Coverage and attrition': 'eligible=20; stale=2', 'Row kind': 'market cell', Cohort: 'Mixed',
    Market: 'TEST', Contract: 'test-perpetual', DEX: '', Base: 'TEST', ...fields };
  return { key, values: columns.map(column => values[column] ?? null), status: 'ready', source: 'Controlled synthetic source',
    reason: null, valid_ns: '100', known_ns: '200', ...meta };
}
function lane(rows: Row[], overrides: Partial<Lane> = {}): Lane {
  return { id: 'cohort', title: 'Synthetic cohort', status: 'ready', source: 'Controlled synthetic source', unit: 'native quote; no FX',
    formula: 'gross=long+short; net=long-short; bias=net/gross', coverage: 'Authored support only', note: 'Not market coverage',
    columns, rows, total: rows.length, omitted: 0, tiles: [], ...overrides };
}
function markup(input: Lane, selected: string | null = null, controlled = false) {
  return renderToStaticMarkup(createElement(CohortTerrain, { lane: input, selected, controlled, onSelect: () => assert.fail('Rendering must not select a replacement row') }));
}

test('summary inventory and legacy tiles never become invented market geometry', () => {
  const summary = cell('summary', { 'Row kind': 'quote summary', Gross: '1000000' }, { reason: 'Breakdown lacks an independently authorized grant' });
  const input = lane([summary], { tiles: [{ key: summary.key, series: 'legacy', x: 100, y: 200, magnitude: 1000, value: '1000000', state: 'ready' }] });
  assert.deepEqual(projectCohortTerrain(input).partitions, []);
  const html = markup(input, summary.key);
  assert.match(html, /No projectable market cells/);
  assert.match(html, /Breakdown lacks an independently authorized grant/);
  assert.match(html, /Original quote inventory and the exact table remain available/);
  assert.doesNotMatch(html, /data-testid="projection-surface"|<canvas|<table/);
  assert.deepEqual(input.rows, [summary]);
});

test('huge integers and rational denominators normalize exactly before a bounded float conversion', () => {
  const huge = `1${'0'.repeat(400)}`;
  const rows = [cell('whole', { Gross: huge }), cell('half', { Gross: `${huge}/2`, Cohort: 'Long-only' }),
    cell('third', { Gross: `${huge}/3`, Cohort: 'Short-only' })];
  const partition = projectCohortTerrain(lane(rows)).partitions[0]!;
  assert.deepEqual(partition.marks.map(mark => mark.height), [1, .5, .333333333]);
  assert.equal(partition.maximumLabel, huge);
  assert.match(partition.marks[1]!.label, new RegExp(`Gross ${huge}/2 USD`));
  assert.equal(rows[1]!.values[3], `${huge}/2`);
});

test('decimal fractions retain signed net and redundant directional bias on gross magnitude', () => {
  const input = lane([cell('negative', { Gross: '0.3', Net: '-0.1', Bias: '-1/3' }),
    cell('positive', { Gross: '0.6', Net: '0.2', Bias: '1/3', Cohort: 'Long-only' })]);
  const gross = projectCohortTerrain(input).partitions[0]!;
  assert.deepEqual(gross.marks.map(mark => [mark.height, mark.tone]), [[.5, 'negative'], [1, 'positive']]);
  assert.match(gross.marks[0]!.label, /− Short leaning; bias -1\/3/);
  assert.deepEqual(projectCohortTerrain(input, 'Net').partitions[0]!.marks.map(mark => mark.height), [-.5, 1]);
  assert.deepEqual(projectCohortTerrain(input, 'Bias').partitions[0]!.marks.map(mark => mark.height), [-.333333333, .333333333]);
  const normalizedDenominator = projectCohortTerrain(lane([cell('ratio', { Net: '3/-4' })]), 'Net').partitions[0]!;
  assert.equal(normalizedDenominator.marks[0]!.height, -1);
  assert.equal(normalizedDenominator.maximumLabel, '3/4');
});

test('source, quote and snapshot partitions never share scales or merge native identities', () => {
  const input = lane([
    cell('first'), cell('contract', { Contract: 'other-contract', Gross: '20' }), cell('dex', { DEX: 'other-dex' }),
    cell('base', { Base: 'OTHER' }), cell('quote', { Quote: 'EUR', Gross: '2000' }),
    cell('source', { Gross: '9000' }, { source: 'Independent synthetic source' }),
    cell('valid', { Gross: '5000' }, { valid_ns: '101' }), cell('known', { Gross: '3000' }, { known_ns: '201' }),
  ]);
  const partitions = projectCohortTerrain(input).partitions;
  assert.equal(partitions.length, 5);
  assert.equal(partitions[0]!.markets.length, 4);
  assert.deepEqual(partitions[0]!.marks.map(mark => mark.height), [.5, 1, .5, .5]);
  assert.deepEqual(partitions.slice(1).map(partition => partition.marks[0]!.height), [1, 1, 1, 1]);
  assert.equal(new Set(partitions[0]!.marks.map(mark => mark.x0)).size, 4);
  assert.deepEqual(partitions[0]!.marks.map(mark => mark.key), ['first', 'contract', 'dex', 'base']);
});

test('missing and withheld values leave holes while measured zero remains selectable', () => {
  const input = lane([cell('zero', { Gross: '0', Net: '0', Bias: '0', Cohort: 'Long-only' }),
    cell('missing', { Gross: null, Cohort: 'Mixed' }, { reason: 'Fresh support unavailable', status: 'unavailable' }),
    cell('withheld', { Gross: '100', Cohort: 'Short-only' }, { status: 'suppressed', reason: 'Small authorized cell' })]);
  const partition = projectCohortTerrain(input).partitions[0]!;
  assert.deepEqual(partition.marks.map(mark => [mark.key, mark.height]), [['zero', 0]]);
  assert.deepEqual(partition.missing.map(item => item.row.key), ['missing', 'withheld']);
  const html = markup(input, 'zero');
  assert.match(html, /= Exact zero/);
  assert.match(html, /× Not projected/);
  assert.match(html, /Fresh support unavailable/);
  assert.match(html, /Small authorized cell/);
  const sparse = markup(lane([cell('only')]));
  assert.match(sparse, /No published cell/);
  assert.match(sparse, /Not zero/);
});

test('invalid or excessive exact strings stay inspectable without fabricated zero heights', () => {
  const rows = [cell('denominator', { Gross: '1/0' }), cell('oversized', { Gross: '9'.repeat(4097) }),
    cell('nan', { Gross: 'NaN' }), cell('negative-gross', { Gross: '-1' }), cell('valid', { Gross: '2' })];
  const partition = projectCohortTerrain(lane(rows)).partitions[0]!;
  assert.deepEqual(partition.marks.map(mark => mark.key), ['valid']);
  assert.deepEqual(partition.missing.map(item => item.row.key), ['denominator', 'oversized', 'nan', 'negative-gross']);
  const bias = projectCohortTerrain(lane([cell('invalid-bias', { Bias: '2' }), cell('valid-bias', { Bias: '-1/2' })]), 'Bias').partitions[0]!;
  assert.deepEqual(bias.marks.map(mark => [mark.key, mark.height]), [['valid-bias', -.5]]);
});

test('unknown cohorts and incomplete native identities are explained, not recast as categories', () => {
  const input = lane([cell('uncontrolled', { Cohort: 'Other' }), cell('identity', { Contract: null }), cell('valid')]);
  const model = projectCohortTerrain(input);
  assert.deepEqual(model.excluded.map(item => item.key), ['uncontrolled', 'identity']);
  assert.deepEqual(model.partitions[0]!.marks.map(mark => mark.key), ['valid']);
  assert.match(markup(input), /Incomplete categorical identities/);
});

test('parent selection reveals its exact partition without choosing a replacement summary cell', () => {
  const summary = cell('summary', { 'Row kind': 'quote summary' });
  const input = lane([summary, cell('usd'), cell('eur', { Quote: 'EUR' })], { total: 30, omitted: 27 });
  const selectedHtml = markup(input, 'eur');
  assert.match(selectedHtml, /<option[^>]*selected=""[^>]*>Controlled synthetic source · EUR · Snapshot 2<\/option>/);
  assert.match(selectedHtml, /<dt>Source<\/dt><dd>Controlled synthetic source<\/dd>/);
  assert.match(selectedHtml, /<strong>Quote<\/strong> EUR · Snapshot 2/);
  assert.match(selectedHtml, /aria-pressed="true"/);
  assert.match(selectedHtml, /3 of 30 rows · 2 market cells · 27 omitted/);
  assert.match(selectedHtml, /eligible accounts 20/);
  assert.match(selectedHtml, /<dt>Coverage and attrition<\/dt><dd>eligible=20; stale=2/);
  const summaryHtml = markup(input, 'summary');
  assert.match(summaryHtml, /Selected inventory row · ready · outside this projection; selection retained/);
  assert.match(summaryHtml, /Inspect first market cell in this partition/);
  assert.doesNotMatch(summaryHtml, /data-selected="true"/);
});

test('keys and categorical coordinates survive metric changes without economic ranking', () => {
  const input = lane([cell('small', { Gross: '1', Net: '-1', Cohort: 'Short-only' }),
    cell('large', { Gross: '1000', Net: '1000', Contract: 'second', Cohort: 'Long-only' })]);
  const gross = projectCohortTerrain(input).partitions[0]!;
  const net = projectCohortTerrain(input, 'Net').partitions[0]!;
  assert.deepEqual(gross.marks.map(({ key, x0, x1, y0, y1 }) => ({ key, x0, x1, y0, y1 })),
    net.marks.map(({ key, x0, x1, y0, y1 }) => ({ key, x0, x1, y0, y1 })));
  assert.ok(gross.marks[0]!.x0 < gross.marks[1]!.x0);
  assert.ok(net.marks[0]!.height < 0);
});

test('an entirely unavailable partition does not advertise a measured zero maximum', () => {
  const projection = projectCohortTerrain(lane([cell('absent', { Gross: null })])).partitions[0]!;
  assert.deepEqual(projection.marks, []);
  assert.equal(projection.maximumLabel, 'Unavailable');
  const html = markup(lane([cell('absent', { Gross: null })]));
  assert.match(html, /no measured maximum/);
  assert.doesNotMatch(html, /0 USD scale/);
});

test('canonical decimal-over-decimal bias preserves signs, native names and original text', () => {
  const cases = [
    ['decimal-half', '1.25/2.50', .5],
    ['decimal-short', '-20.50/61.50', -.333333333],
    ['negative-denominator', '1.25/-2.50', -.5],
    ['two-negatives', '-1.25/-2.50', .5],
    ['unequal-scales', '+0.125/2.50', .05],
  ] as const;
  const rows = cases.map(([key, Bias]) => cell(key, { Bias, Market: 'BTC', Base: 'BTC', Contract: 'BTC-PERP', Quote: 'USDC' }));
  const partition = projectCohortTerrain(lane(rows), 'Bias').partitions[0]!;
  assert.deepEqual(partition.marks.map(mark => mark.height), cases.map(([, , height]) => height));
  assert.deepEqual(partition.missing, []);
  assert.deepEqual(partition.marks.map(mark => mark.tone), ['positive', 'negative', 'negative', 'positive', 'positive']);
  for (const [index, [, raw]] of cases.entries()) {
    assert.ok(partition.marks[index]!.label.includes(`Bias ${raw} dimensionless`));
    assert.ok(partition.marks[index]!.label.includes('BTC · contract BTC-PERP · DEX (native) · BTC/USDC'));
    assert.equal(rows[index]!.values[5], raw);
  }
  const html = markup(lane(rows), 'decimal-short');
  assert.match(html, /<dt>Bias<\/dt><dd>-20\.50\/61\.50<\/dd>/);
  assert.match(html, /− Short leaning/);
});

test('decimal denominator zero and absent ratios are unavailable, not a measured zero', () => {
  const rows = [cell('zero', { Bias: '-0.00/-2.50' }), cell('zero-denominator', { Bias: '1.25/0.00' }),
    cell('negative-zero-denominator', { Bias: '1.25/-0.00' }), cell('absent', { Bias: null }),
    cell('both-zero', { Bias: '0.00/0.00' })];
  const partition = projectCohortTerrain(lane(rows), 'Bias').partitions[0]!;
  assert.deepEqual(partition.marks.map(mark => [mark.key, mark.height]), [['zero', 0]]);
  assert.match(partition.marks[0]!.label, /Exact zero/);
  assert.deepEqual(partition.missing.map(item => item.row.key), ['zero-denominator', 'negative-zero-denominator', 'absent', 'both-zero']);
  assert.equal(partition.belowResolution.size, 0);
  const unavailable = projectCohortTerrain(lane(rows.slice(1)), 'Bias').partitions[0]!;
  assert.equal(unavailable.maximumLabel, 'Unavailable');
  assert.deepEqual(unavailable.marks, []);
});

test('sub-resolution decimal ratios remain explicitly nonzero and separate from zero and holes', () => {
  const tiny = `0.${'0'.repeat(399)}1/2.50`;
  const rows = [cell('scale', { Gross: '1.25/2.50' }), cell('tiny', { Gross: tiny }),
    cell('zero', { Gross: '0.00/2.50' }), cell('missing', { Gross: null })];
  const partition = projectCohortTerrain(lane(rows)).partitions[0]!;
  assert.deepEqual(partition.marks.map(mark => [mark.key, mark.height]), [['scale', 1], ['tiny', 0], ['zero', 0]]);
  assert.deepEqual([...partition.belowResolution], ['tiny']);
  assert.match(partition.marks[1]!.label, /Nonzero below projection resolution; not zero/);
  assert.doesNotMatch(partition.marks[1]!.label, /Exact zero/);
  assert.match(partition.marks[2]!.label, /Exact zero/);
  assert.deepEqual(partition.missing.map(item => item.row.key), ['missing']);
  assert.equal(partition.maximumLabel, '1.25/2.50');
  assert.match(markup(lane(rows), 'tiny'), /Nonzero below projection resolution; not zero/);
  const pageLocal = projectCohortTerrain(lane([rows[1]!])).partitions[0]!;
  assert.equal(pageLocal.marks[0]!.height, 1);
  assert.equal(pageLocal.belowResolution.size, 0);
  const signed = projectCohortTerrain(lane([cell('negative-tiny', { Bias: `-${tiny}` })]), 'Bias').partitions[0]!;
  assert.equal(signed.marks[0]!.tone, 'negative');
  assert.match(signed.marks[0]!.label, /Nonzero below projection resolution; not zero/);
});

test('a history change with parent-gated selection never promotes a replacement exact row', () => {
  const historical = lane([cell('prior-cell', { Bias: '1.25/2.50' }, { valid_ns: '50', known_ns: '75' })]);
  const gated = markup(historical, null);
  assert.match(gated, /No exact row selected/);
  assert.doesNotMatch(gated, /data-selected="true"/);
  const outsidePage = markup(historical, 'current-cell');
  assert.match(outsidePage, /Selected row is outside this page; no substitute selected/);
  assert.doesNotMatch(outsidePage, /data-selected="true"/);
});

test('shareable figures disclose clocks on demand without removing exact selected evidence', () => {
  const input = lane([cell('native-row', { Market: 'BTC', Contract: 'BTC-PERP', Quote: 'USDC', Base: 'BTC', Bias: '-20.50/61.50' },
    { valid_ns: '1234567890123456789', known_ns: '1234567890123456799' }),
    cell('other-snapshot', { Quote: 'USDC' }, { valid_ns: '1234567890123456800', known_ns: '1234567890123456810' })]);
  const html = markup(input, 'native-row', true);
  const visible = html.replace(/<details\b[^>]*>[\s\S]*?<\/details>/g, '');
  assert.match(visible, /CONTROLLED · SYNTHETIC/);
  assert.match(visible, /Snapshot 1/);
  assert.match(visible, /Snapshot 2/);
  const optionLabels = [...html.matchAll(/<option\b[^>]*>(.*?)<\/option>/g)].map(match => match[1]).join(' ');
  assert.doesNotMatch(optionLabels, /123456789012345/);
  assert.doesNotMatch(visible.replace(/<[^>]*>/g, ''), /123456789012345/);
  assert.match(visible, /Selected: Mixed · BTC · Gross 10 USDC/);
  assert.match(html, /<dt>Native identity &amp; support<\/dt><dd>Mixed · BTC · contract BTC-PERP · DEX \(native\) · BTC\/USDC; Gross 10 USDC/);
  assert.match(html, /bias -20\.50\/61\.50; eligible accounts 20/);
  assert.match(html, /<summary>Snapshot clocks<\/summary>/);
  assert.match(html, /<summary>Selected exact evidence<\/summary>/);
  assert.doesNotMatch(html, /<details\b[^>]*\bopen(?:=|>|\s)/);
  assert.match(html, /<dt>Known cutoff · UTC ns<\/dt><dd>1234567890123456799/);
  assert.match(html, /Inspect selected row in original table/);
  assert.doesNotMatch(markup(input, 'native-row'), /CONTROLLED · SYNTHETIC/);
  const mark = projectCohortTerrain(input).partitions[0]!.marks[0]!;
  assert.doesNotMatch(mark.label, /123456789012345|known UTC|valid UTC/);
  assert.match(mark.label, /eligible accounts 20/);
});

test('partial pages never turn an absent cohort cell into a publication claim', () => {
  const rows = [cell('visible', { Cohort: 'Long-only' })];
  const partial = markup(lane(rows, { total: 4, omitted: 3 }));
  assert.match(partial, /Not on this page/);
  assert.match(partial, /Publication unknown · not zero/);
  assert.doesNotMatch(partial, /No published cell|Empty cells are unpublished/);
  const complete = markup(lane(rows));
  assert.match(complete, /No published cell/);
  assert.doesNotMatch(complete, /Publication unknown/);
  const unresolvedIdentity = markup(lane([...rows, cell('unknown-market', { Contract: null })]));
  assert.match(unresolvedIdentity, /Publication unknown · not zero/);
  assert.doesNotMatch(unresolvedIdentity, /No published cell/);
});

test('default desk opens the most published compatible snapshot without selecting an exact row', () => {
  const input = lane([
    cell('sparse', { Quote: 'EUR' }),
    cell('dense-1', { Market: 'AAA', Contract: 'AAA-PERP' }),
    cell('dense-2', { Market: 'BBB', Contract: 'BBB-PERP', Cohort: 'Long-only' }),
    cell('dense-3', { Market: 'CCC', Contract: 'CCC-PERP', Cohort: 'Short-only' }),
  ]);
  const html = markup(input);
  assert.match(html, /data-mode="perspective"/);
  assert.match(html, /<option[^>]*selected=""[^>]*>Controlled synthetic source · USD · Snapshot 2<\/option>/);
  assert.match(html, /<dt>Source<\/dt><dd>Controlled synthetic source<\/dd>/);
  assert.match(html, /<strong>Quote<\/strong> USD · Snapshot 2/);
  assert.match(html, /aria-label="Exact categorical positioning matrix"/);
  assert.match(html, /No exact row selected/);
  assert.doesNotMatch(html, /data-selected="true"/);
  assert.match(markup(input, 'sparse'), /<option[^>]*selected=""[^>]*>Controlled synthetic source · EUR · Snapshot 1<\/option>/);
});

test('bias hue is independent of gross height and categorical cells retain gutters', () => {
  const input = lane([
    cell('short', { Gross: '10', Bias: '-1' }),
    cell('balanced', { Gross: '10', Bias: '0', Contract: 'balanced-perp' }),
    cell('unknown', { Gross: '10', Bias: null, Contract: 'unknown-perp' }),
    cell('tiny', { Gross: '10', Bias: `0.${'0'.repeat(399)}1`, Contract: 'tiny-perp' }),
  ]);
  const partition = projectCohortTerrain(input).partitions[0]!;
  assert.deepEqual(partition.marks.map(mark => mark.height), [1, 1, 1, 1]);
  assert.deepEqual(partition.marks.map(mark => mark.bias), [-1, 0, undefined, 0]);
  for (const mark of partition.marks) {
    assert.ok(mark.x0 > 0 && mark.x1 < 1 && mark.y0 > 0 && mark.y1 < 1);
  }
  assert.ok(partition.marks[0]!.x1 < partition.marks[1]!.x0);
  const html = markup(input, 'unknown');
  assert.match(html, /data-bias="unknown"/);
  assert.match(html, /data-bias="zero"/);
  assert.match(html, /data-bias="negative"/);
  assert.match(html, /Unpublished ≠ 0/);
  assert.match(html, /Selected: Mixed · TEST · Gross 10 USD/);
  assert.match(html, /data-bias="positive"/);
});
