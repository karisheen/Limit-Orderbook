import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DESTINATIONS, matchDirectory } from './navigation/commands.ts';
import { GRID_PRESETS } from './grid/layout.ts';

const ids = (query: string, chartAvailable = true) => matchDirectory(query, chartAvailable).map(entry => entry.id);

test('empty search offers the complete safe catalog in stable category order', () => {
  const all = matchDirectory('', true);
  assert.deepEqual(matchDirectory('   ', true), all);
  assert.equal(new Set(all.map(entry => entry.id)).size, all.length);
  assert.deepEqual(all.filter(entry => entry.category === 'Destination').map(entry => entry.action),
    DESTINATIONS.map(destination => ({ kind: 'destination', destination: destination.id })));
  assert.deepEqual(DESTINATIONS.map(destination => destination.label),
    ['Market', 'Microstructure', 'Capture & Replay', 'Simulation', 'Research', 'System']);
  assert.deepEqual([...new Set(all.map(entry => entry.category))], ['Destination', 'Chart view', 'Workflow', 'Control', 'Grid preset', 'Help']);
});

test('established views and native presentation requests are offered only when a chart exists', () => {
  assert.deepEqual(matchDirectory('', true).filter(entry => entry.action.kind === 'view').map(entry => entry.action), [
    { kind: 'view', view: 'footprint' }, { kind: 'view', view: 'price' },
    { kind: 'view', view: 'orderflow' }, { kind: 'view', view: 'book' },
    { kind: 'view', view: 'resting' }, { kind: 'view', view: 'executed' },
    { kind: 'view', view: 'native-footprint' },
  ]);
  assert.equal(matchDirectory('', false).some(entry => entry.action.kind === 'view'), false);
  assert.deepEqual(ids('footprint', false), []);
  assert.deepEqual(ids('candlestick', false), []);
  assert.deepEqual(matchDirectory('', false), matchDirectory('', true).filter(entry => entry.action.kind !== 'view' && entry.action.kind !== 'study'));
});

test('native presentation aliases remain safe one-shot view requests, not operational or overlay commands', () => {
  for (const [query, view] of [
    ['resting overlay', 'resting'], ['executed inspection', 'executed'], ['native aggregates', 'native-footprint'],
  ] as const) {
    assert.deepEqual(matchDirectory(query, true).map(entry => entry.action), [{ kind: 'view', view }]);
    assert.deepEqual(matchDirectory(query, false), []);
  }
  assert.deepEqual(ids('studies'), ['view-resting', 'view-executed', 'view-native-footprint']);
  assert.deepEqual(ids('inspection'), ['view-executed', 'view-native-footprint']);
  assert.deepEqual(ids('overlay'), ['view-resting']);
  assert.deepEqual(ids('flow'), ['view-orderflow', 'view-resting', 'view-executed', 'view-native-footprint', 'preset-balanced']);
  for (const query of ['enable overlay', 'toggle studies', 'retry flow', 'resting buy', 'executed sell']) {
    assert.deepEqual(matchDirectory(query, true), [], query);
  }
});

test('destination and control aliases match case-insensitive whole-word prefixes', () => {
  assert.deepEqual(ids('  DiAgNoStIcS  '), ['destination-system']);
  assert.deepEqual(ids('paper'), ['panel-paper']);
  assert.deepEqual(ids('recordings'), ['destination-capture']);
  assert.deepEqual(ids('core analytics'), ['panel-analytics']);
  assert.deepEqual(ids('watchlist'), ['control-instrument']);
  assert.deepEqual(ids('symbol'), ['control-instrument']);
  assert.deepEqual(ids('THEME'), ['control-display']);
  assert.deepEqual(ids('chart layers'), ['control-display']);
  assert.deepEqual(ids('named lay'), ['control-layouts']);
  assert.deepEqual(ids('candlestick'), ['view-price']);
  assert.deepEqual(ids('time sales'), ['view-book']);
  assert.deepEqual(ids('liquidity & flow'), ['view-orderflow']);
  assert.deepEqual(ids('help'), ['help']);
  assert.deepEqual(ids('shortcuts'), ['help']);
  assert.deepEqual(matchDirectory('help', true)[0].action, { kind: 'help' });
});

test('workflow names reveal the requested surface; study names never change source or enable an overlay', () => {
  for (const [query, destination, tab] of [
    ['journal', 'simulation', 'journal'], ['fees', 'simulation', 'costs'], ['basis', 'market', 'context'],
    ['alerts', 'research', 'alerts'], ['market intelligence', 'research', 'intelligence'],
  ] as const) {
    assert.deepEqual(matchDirectory(query, false).map(item => item.action), [{ kind: 'panel', destination, tab }]);
  }
  for (const [query, study] of [['trade delta', 'delta'], ['open interest', 'positioning']] as const) {
    assert.deepEqual(matchDirectory(query, true).map(item => item.action), [{ kind: 'study', study }]);
    assert.deepEqual(matchDirectory(query, false), []);
  }
});

test('all five actual presets are discoverable but only navigate to the selector', () => {
  const presets = matchDirectory('', true).filter(entry => entry.category === 'Grid preset');
  assert.equal(presets.length, 5);
  assert.deepEqual(presets.map(entry => entry.label), Object.values(GRID_PRESETS).map(preset => `${preset.label} preset`));
  for (const [id, preset] of Object.entries(GRID_PRESETS)) {
    const entry = matchDirectory(`${preset.label} preset`, false).find(result => result.id === `preset-${id}`);
    assert.ok(entry, preset.label);
    assert.deepEqual(entry.action, { kind: 'control', control: 'presets' });
  }
  assert.deepEqual(ids('price'), ['view-price', 'preset-price']);
  assert.deepEqual(ids('order flow'), ['view-orderflow', 'preset-balanced']);
  assert.deepEqual(ids('liquidity'), ['view-orderflow', 'preset-liquidity']);
  assert.deepEqual(matchDirectory('price', false).map(entry => entry.action), [{ kind: 'control', control: 'presets' }]);
});

test('saved layouts, instrument and display results only open their real controls', () => {
  for (const query of ['saved layouts', 'save layout', 'load layout', 'rename layout', 'delete layout']) {
    assert.deepEqual(matchDirectory(query, true).map(entry => entry.action), [{ kind: 'control', control: 'layouts' }]);
  }
  assert.deepEqual(matchDirectory('watchlist', false)[0].action, { kind: 'control', control: 'instrument' });
  assert.deepEqual(matchDirectory('appearance', false)[0].action, { kind: 'control', control: 'display' });
  assert.deepEqual(matchDirectory('layout presets', true)[0].action, { kind: 'control', control: 'presets' });
});

test('capture discovery only reveals controls and remains available without a chart', () => {
  for (const [query, control] of [
    ['Recording library', 'recordings'], ['recording catalog', 'recordings'],
    ['Delivery transport', 'transport'], ['seek controls', 'transport'],
    ['Event docket', 'docket'], ['event window', 'docket'],
    ['Source selection', 'source'], ['data source', 'source'],
  ] as const) {
    for (const chartAvailable of [true, false]) {
      assert.deepEqual(matchDirectory(query, chartAvailable).map(entry => entry.action), [{ kind: 'control', control }]);
    }
  }
  assert.deepEqual(ids('replay'), ['destination-capture']);
  for (const query of ['load recording', 'seek delivery 583', 'read event window', 'stage delivery', 'start capture', 'stop capture']) {
    assert.deepEqual(matchDirectory(query, true), [], query);
  }
});

test('unknown identities, operational commands and unsafe input never become actions', () => {
  for (const query of [
    'BTC-USD', 'unknown-function', 'play', 'pause', 'step', 'reset', 'seek 100', 'reconnect',
    'start recording', 'stop recording', 'submit order', 'cancel order', 'buy', 'sell',
    'javascript:alert(1)', '<script>alert(1)</script>', 'system;reconnect', '{"kind":"view"}',
    '__proto__', 'constructor', 'replay.play()', '\u0000market', 'market\n', '&&', '?',
  ]) assert.deepEqual(matchDirectory(query, true), [], query);
  assert.deepEqual(ids('replay'), ['destination-capture']);
  assert.deepEqual(ids('execution'), ['preset-execution']);
});
