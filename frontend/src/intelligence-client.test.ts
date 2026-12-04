import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  IntelligenceReadClient, buildIntelligenceRequest, decodeIntelligenceView,
  fetchIntelligence, intelligenceRequestPath, normalizeIntelligenceQuery,
} from './intelligence-client.ts';
import type { IntelligenceQuery, IntelligenceRequest, IntelligenceView } from './intelligence-client.ts';
import { subscribeIntelligenceVisibility } from './useIntelligence.ts';

const query: IntelligenceQuery = { basis: 'aggregate', resolution: 'minute' };
const bundle = 'a'.repeat(64);
const nextBundle = 'b'.repeat(64);
const start = '1735689600000000000';
const valid = '1735689660000000000';
const known = '1767225600000000001';
const exact = '9007199254740993123456789.000000000000000001';
function response(request = buildIntelligenceRequest(query, '1')): IntelligenceView {
  return {
    schema: 'market-intelligence.v1', status: 'ready', reason: null,
    bundle: request.bundle ?? bundle, published_ns: '1767225600000000000',
    known_ns: request.known_ns ?? known, valid_ns: request.valid_ns ?? valid,
    start_ns: request.start_ns ?? start, generation: request.generation,
    basis: request.basis, resolution: request.resolution, evidence: 'controlled_engineering',
    lanes: ['datasets', 'flow', 'cohort', 'forced', 'thresholds', 'zones'].map(id => ({
      id: id as IntelligenceView['lanes'][number]['id'], title: id, status: 'ready', source: 'Controlled aggregate',
      unit: 'BTC', formula: 'Server projection', coverage: 'Controlled observations only', note: '',
      columns: ['value', 'other'], total: (request.offset ?? 0) + 1, omitted: request.offset ?? 0,
      rows: [{ key: 'row:1', values: [exact, null], status: 'partial', source: 'Controlled aggregate',
        reason: 'Other metric unavailable', valid_ns: start, known_ns: request.known_ns ?? known }],
      tiles: [{ key: 'row:1', series: 'spot:segment:1:archive-event', x: 0, y: 1000, magnitude: 500, value: exact, state: 'partial' }],
    })),
  };
}
function deferredClient() {
  const requests: { request: IntelligenceRequest; signal: AbortSignal;
    resolve: (value: unknown) => void; reject: (error: Error) => void }[] = [];
  const client = new IntelligenceReadClient((request, signal) => {
    const { promise, resolve, reject } = Promise.withResolvers<unknown>();
    requests.push({ request, signal, resolve, reject });
    return promise;
  });
  return { client, requests };
}

test('fixed read-only builder preserves exact cuts and excludes local reset/fence', () => {
  const request = buildIntelligenceRequest({ ...query, known_ns: known, valid_ns: valid, start_ns: start, bundle, reset: 'new cut' }, '42');
  const path = intelligenceRequestPath(request);
  assert.ok(path.startsWith('/api/v1/intelligence/view?'));
  const params = new URLSearchParams(path.split('?')[1]);
  assert.equal(params.get('known_ns'), known);
  assert.equal(params.get('valid_ns'), valid);
  assert.equal(params.get('generation'), '42');
  assert.equal(params.get('bundle'), bundle);
  assert.equal(params.has('reset'), false);
  assert.equal(params.has('fence'), false);
});

test('raw/network/SQL/private selectors and coercible invalid query values are refused', () => {
  for (const extra of [{ url: 'https://example.com' }, { path: '/tmp/private' }, { sql: 'select 1' },
    { account: 'private' }, { verify_all: false }, { generation: '1' }, { source: 'raw' },
    { limit: 241 }, { limit: '60' }, { offset: -1 }, { offset: 1_000_001 },
    { known_ns: Number(known) }, { known_ns: '1e18' }, { known_ns: '9223372036854775808' },
    { bundle: '../manifest' }, { basis: 'raw' }, { resolution: 'second' }, { known_ns: '01' },
    { valid_ns: start, start_ns: start }, { x0: 0 }, { x1: 1000 }, { y0: 0 }, { y1: 1000 }]) {
    assert.throws(() => normalizeIntelligenceQuery({ ...query, ...extra } as IntelligenceQuery));
  }
});

test('decoder preserves exact numerical strings, clocks, evidence and separate request generation', () => {
  const request = buildIntelligenceRequest(query, '9007199254740993');
  const view = decodeIntelligenceView(response(request), request);
  assert.equal(view.generation, '9007199254740993');
  assert.equal(view.known_ns, known);
  assert.equal(view.valid_ns, valid);
  assert.equal(view.lanes[1]!.rows[0]!.values[0], exact);
  assert.equal(view.lanes[1]!.tiles[0]!.value, exact);
  assert.equal(view.evidence, 'controlled_engineering');
  assert.notEqual(view.known_ns, view.valid_ns);
});

test('decoder refuses mismatched generation, representation, resolution and immutable publication', () => {
  const expected = buildIntelligenceRequest({ ...query, bundle, known_ns: known, valid_ns: valid, start_ns: start }, '7');
  for (const override of [{ generation: '6' }, { basis: 'execution' }, { resolution: 'hour' },
    { bundle: nextBundle }, { known_ns: '1767225600000000002' },
    { valid_ns: '1735689720000000000' }, { start_ns: '1735689500000000000' }]) {
    assert.throws(() => decodeIntelligenceView({ ...response(expected), ...override }, expected), /fence/);
  }
});

test('past knowledge cut cannot admit a later publication or row; valid cut is independent', () => {
  const expected = buildIntelligenceRequest({ ...query, known_ns: '1767225599999999999' }, '1');
  assert.throws(() => decodeIntelligenceView(response(expected), expected), /publication/);
  const validPast = response(expected);
  validPast.published_ns = '1767225599999999998';
  assert.equal(decodeIntelligenceView(validPast, expected).known_ns, expected.known_ns);
  validPast.lanes[0]!.rows[0]!.known_ns = known;
  assert.throws(() => decodeIntelligenceView(validPast, expected), /row knowledge/);
  const future = response();
  future.lanes[0]!.rows[0]!.valid_ns = '1735689660000000001';
  assert.throws(() => decodeIntelligenceView(future, buildIntelligenceRequest(query, '1')), /row valid/);
});

test('decoder rejects incomplete row alignment, absent units/sources, duplicate identities and numeric cells', () => {
  const mutations: ((view: IntelligenceView) => void)[] = [
    view => { view.lanes[0]!.rows[0]!.values.pop(); },
    view => { view.lanes[0]!.rows[0]!.reason = null; },
    view => { view.lanes[0]!.unit = ''; },
    view => { view.lanes[0]!.source = ''; },
    view => { view.lanes[0]!.rows[0]!.source = ''; },
    view => { view.lanes[0]!.rows.push(view.lanes[0]!.rows[0]!); },
    view => { view.lanes[0]!.columns = ['value', 'value']; },
    view => { view.lanes[0]!.rows[0]!.values[0] = 9007199254740992 as unknown as string; },
    view => { view.lanes.pop(); },
    view => { view.lanes[1]!.id = 'datasets'; },
    view => { view.lanes[0]!.omitted = 4; },
    view => { view.lanes[0]!.total = 2; view.lanes[0]!.omitted = 1; },
  ];
  for (const mutate of mutations) {
    const view = response(); mutate(view);
    assert.throws(() => decodeIntelligenceView(view, buildIntelligenceRequest(query, '1')));
  }
});

test('tiles require an exact returned-row link, finite normalized integers and distinct series identities', () => {
  const mutations: ((view: IntelligenceView) => void)[] = [
    view => { view.lanes[0]!.tiles[0]!.key = 'not-returned'; },
    view => { view.lanes[0]!.tiles[0]!.value = 'rounded-or-recomputed'; },
    view => { view.lanes[0]!.tiles[0]!.x = NaN; },
    view => { view.lanes[0]!.tiles[0]!.y = 0.5; },
    view => { view.lanes[0]!.tiles[0]!.magnitude = 1001; },
    view => { view.lanes[0]!.tiles.push({ ...view.lanes[0]!.tiles[0]! }); },
  ];
  const request = buildIntelligenceRequest(query, '1');
  for (const mutate of mutations) {
    const view = response(); mutate(view);
    assert.throws(() => decodeIntelligenceView(view, request));
  }
  const view = response();
  view.lanes[0]!.tiles.push({ ...view.lanes[0]!.tiles[0]!, series: 'perp:segment:1:archive-event', value: null, state: 'gap' });
  assert.equal(decodeIntelligenceView(view, request).lanes[0]!.tiles[1]!.value, null);
});

test('histogram extents preserve exact volume, missing cells, cuts and instantaneous snapshot geometry', () => {
  const request = buildIntelligenceRequest({ ...query, basis: 'observed', bundle, known_ns: known,
    valid_ns: valid, start_ns: start }, '1');
  const view = response(request);
  const forced = view.lanes[3]!;
  forced.tiles[0] = { ...forced.tiles[0]!, x: 375, y: 500, x0: 125, x1: 625, y0: 200, y1: 800 };
  const thresholds = view.lanes[4]!;
  thresholds.columns = ['volume', 'price', 'start_ns', 'end_ns'];
  thresholds.rows[0]!.values = [exact, null, start, start];
  thresholds.tiles[0] = { ...thresholds.tiles[0]!, x: 0, y: 1000, x0: 0, x1: 0, y0: 900, y1: 1000 };
  const zones = view.lanes[5]!;
  zones.tiles[0] = { ...zones.tiles[0]!, x: 1000, y: 0, x0: 1000, x1: 1000, y0: 0, y1: 0 };
  zones.tiles.push({ ...zones.tiles[0]!, series: 'missing', value: null, state: 'gap' });
  assert.deepEqual(decodeIntelligenceView(view, request), view);
});

test('histogram extents require the complete flat quartet with bounded integer coordinates', () => {
  const request = buildIntelligenceRequest(query, '1');
  const fields = ['x0', 'x1', 'y0', 'y1'] as const;
  const extents = { x0: 0, x1: 1000, y0: 0, y1: 1000 };
  for (let mask = 1; mask < 15; mask++) {
    const view = response();
    for (const [index, field] of fields.entries()) {
      if (mask & (1 << index)) view.lanes[5]!.tiles[0]![field] = extents[field];
    }
    assert.throws(() => decodeIntelligenceView(view, request), /tile [xy][01]/, `partial quartet ${mask}`);
  }
  for (const field of fields) {
    for (const value of [-1, 1001, 0.5, NaN, Infinity, -Infinity, '0', null, undefined]) {
      const view = response();
      Object.assign(view.lanes[5]!.tiles[0]!, extents, { [field]: value });
      assert.throws(() => decodeIntelligenceView(view, request), /tile [xy][01]/, `${field}=${String(value)}`);
    }
  }
  const view = response();
  Object.assign(view.lanes[5]!.tiles[0]!, extents);
  assert.deepEqual(decodeIntelligenceView(view, request).lanes[5]!.tiles, view.lanes[5]!.tiles);
});

test('histogram extents contain their point and never apply to flow points', () => {
  const request = buildIntelligenceRequest(query, '1');
  for (const override of [{ x0: 501 }, { x1: 499 }, { y0: 501 }, { y1: 499 },
    { x0: 750, x1: 250 }, { y0: 750, y1: 250 }]) {
    const view = response();
    Object.assign(view.lanes[5]!.tiles[0]!, { x: 500, y: 500, x0: 0, x1: 1000, y0: 0, y1: 1000 }, override);
    assert.throws(() => decodeIntelligenceView(view, request), /tile extent containment/);
  }
  const points = response();
  assert.deepEqual(decodeIntelligenceView(points, request).lanes[1]!.tiles, points.lanes[1]!.tiles);
  for (const extents of [{ x0: 0 }, { x0: 0, x1: 1000, y0: 0, y1: 1000 }]) {
    const view = response();
    Object.assign(view.lanes[1]!.tiles[0]!, extents);
    assert.throws(() => decodeIntelligenceView(view, request), /flow tile extents/);
  }
});

test('extent-bearing tiles cannot bypass exact row links, missing reasons or temporal cuts', () => {
  const request = buildIntelligenceRequest(query, '1');
  const mutations: ((view: IntelligenceView) => void)[] = [
    view => { view.lanes[5]!.tiles[0]!.key = 'not-returned'; },
    view => { view.lanes[5]!.tiles[0]!.value = '9007199254740993123456789'; },
    view => { view.lanes[5]!.rows[0]!.reason = null; },
    view => { view.lanes[5]!.rows[0]!.known_ns = '1767225600000000002'; },
    view => { view.lanes[5]!.rows[0]!.valid_ns = '1735689660000000001'; },
    view => { view.lanes[5]!.tiles.push({ ...view.lanes[5]!.tiles[0]! }); },
  ];
  for (const mutate of mutations) {
    const view = response();
    Object.assign(view.lanes[5]!.tiles[0]!, { x0: 0, x1: 1000, y0: 0, y1: 1000 });
    mutate(view);
    assert.throws(() => decodeIntelligenceView(view, request));
  }
});

test('histogram extents retain per-lane and total tile budgets', () => {
  const request = buildIntelligenceRequest(query, '1');
  const view = response();
  for (const lane of view.lanes) lane.tiles = [];
  const tile = { key: 'row:1', series: 'bin', x: 0, y: 1000, magnitude: 500, value: exact,
    state: 'partial', x0: 0, x1: 1000, y0: 0, y1: 1000 };
  view.lanes[5]!.tiles = Array.from({ length: 4096 }, (_, index) => ({ ...tile, series: `bin:${index}` }));
  assert.deepEqual(decodeIntelligenceView(view, request).lanes[5]!.tiles, view.lanes[5]!.tiles);
  view.lanes[3]!.tiles.push(tile);
  assert.throws(() => decodeIntelligenceView(view, request), /tile budget/);
  view.lanes[3]!.tiles = [];
  view.lanes[5]!.tiles.push(tile);
  assert.throws(() => decodeIntelligenceView(view, request), /tiles/);
});

test('unavailable has an explicit reason and cannot carry stale economic data', () => {
  const view = response(); view.status = 'unavailable'; view.reason = 'Publication unavailable';
  const request = buildIntelligenceRequest(query, '1');
  assert.throws(() => decodeIntelligenceView(view, request), /unavailable data/);
  view.bundle = null; view.published_ns = null;
  for (const lane of view.lanes) { lane.rows = []; lane.tiles = []; lane.total = 0; lane.omitted = 0; }
  assert.equal(decodeIntelligenceView(view, request).reason, 'Publication unavailable');
  view.reason = null;
  assert.throws(() => decodeIntelligenceView(view, request), /reason/);
});

test('new key invalidates immediately and stale post-abort success cannot overwrite another source', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  const first = client.configure(true, 'native:A', query);
  const second = client.configure(true, 'native:B', query);
  assert.equal(requests[0]!.signal.aborted, true);
  assert.equal(client.getSnapshot().view, null);
  requests[1]!.resolve(response(requests[1]!.request)); await second;
  const selected = client.getSnapshot().view;
  requests[0]!.resolve(response(requests[0]!.request)); await first;
  assert.equal(client.getSnapshot().view, selected);
  assert.notEqual(requests[0]!.request.generation, requests[1]!.request.generation);
});

test('stale rejection after abort cannot replace a new successful page with an error', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  const first = client.configure(true, 'native:A', query);
  const second = client.configure(true, 'native:A', { ...query, basis: 'execution' });
  requests[1]!.resolve(response(requests[1]!.request)); await second;
  requests[0]!.reject(new Error('old failure')); await first;
  assert.equal(client.getSnapshot().error, null);
  assert.equal(client.getSnapshot().view?.basis, 'execution');
});

test('pages and resolutions preserve the original bundle and resolved cuts until explicit cut/reset', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  let pending = client.configure(true, 'native:A', query);
  requests[0]!.resolve(response(requests[0]!.request)); await pending;
  pending = client.configure(true, 'native:A', { ...query, offset: 60, resolution: 'hour' });
  assert.equal(client.getSnapshot().view, null);
  assert.equal(requests[1]!.request.bundle, bundle);
  assert.equal(requests[1]!.request.known_ns, known);
  assert.equal(requests[1]!.request.valid_ns, valid);
  assert.equal(requests[1]!.request.start_ns, start);
  requests[1]!.resolve(response(requests[1]!.request)); await pending;
  pending = client.configure(true, 'native:A', { ...query, reset: 'explicit-reset' });
  assert.equal(requests[2]!.request.bundle, undefined);
  assert.equal(requests[2]!.request.known_ns, undefined);
  requests[2]!.resolve({ ...response(requests[2]!.request), bundle: nextBundle }); await pending;
  pending = client.configure(true, 'native:A', { ...query, reset: 'explicit-reset', known_ns: '1767225600000000002' });
  assert.equal(requests[3]!.request.bundle, undefined);
  assert.equal(requests[3]!.request.known_ns, '1767225600000000002');
  requests[3]!.resolve(response(requests[3]!.request)); await pending;
});

test('same active query objects do not fetch on lane tab changes before or after completion', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  const pending = client.configure(true, 'native:A', query);
  await client.configure(true, 'native:A', { ...query });
  assert.equal(requests.length, 1);
  requests[0]!.resolve(response(requests[0]!.request)); await pending;
  const view = client.getSnapshot().view;
  await client.configure(true, 'native:A', query);
  await client.configure(true, 'native:A', { ...query });
  assert.equal(requests.length, 1);
  assert.equal(client.getSnapshot().view, view);
});

test('inactive and native disconnection resume with a fresh abortable read at the resolved pin', async t => {
  for (const [active, fence] of [[false, 'native:A'], [true, '']] as const) {
    const { client, requests } = deferredClient(); t.after(client.disconnect);
    const first = client.configure(true, 'native:A', query);
    requests[0]!.resolve(response(requests[0]!.request)); await first;
    await client.configure(active, fence, query);
    assert.equal(client.getSnapshot().view, null);
    const resumed = client.configure(true, 'native:A', { ...query });
    assert.equal(requests.length, 2);
    assert.equal(client.getSnapshot().view, null);
    assert.equal(client.getSnapshot().loading, true);
    assert.equal(requests[1]!.request.bundle, bundle);
    assert.equal(requests[1]!.request.known_ns, known);
    assert.equal(requests[1]!.request.valid_ns, valid);
    assert.equal(requests[1]!.request.start_ns, start);
    assert.notEqual(requests[1]!.request.generation, requests[0]!.request.generation);
    client.disconnect();
    assert.equal(requests[1]!.signal.aborted, true);
    requests[1]!.resolve(response(requests[1]!.request)); await resumed;
    assert.equal(client.getSnapshot().view, null);
  }
});

test('disconnect clears visible data and fences outstanding responses, without discarding publication selection', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  const first = client.configure(true, 'native:A', query);
  requests[0]!.resolve(response(requests[0]!.request)); await first;
  const page = client.configure(true, 'native:A', { ...query, offset: 60 });
  client.disconnect();
  assert.equal(requests[1]!.signal.aborted, true);
  requests[1]!.resolve(response(requests[1]!.request)); await page;
  assert.equal(client.getSnapshot().view, null);
  assert.equal(client.getSnapshot().loading, false);
  const next = client.configure(true, 'native:B', query);
  assert.equal(requests[2]!.request.bundle, bundle);
  requests[2]!.resolve(response(requests[2]!.request)); await next;
});

test('document hiding aborts synchronously; removed visibility subscription does not fire', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  class Visibility extends EventTarget { visibilityState: DocumentVisibilityState = 'visible'; }
  const target = new Visibility();
  let notifications = 0;
  const unsubscribe = subscribeIntelligenceVisibility(client, target, () => { notifications++; });
  const pending = client.configure(true, 'native:A', query);
  target.visibilityState = 'hidden'; target.dispatchEvent(new Event('visibilitychange'));
  assert.equal(requests[0]!.signal.aborted, true);
  assert.equal(client.getSnapshot().view, null);
  requests[0]!.resolve(response(requests[0]!.request)); await pending;
  assert.equal(client.getSnapshot().view, null);
  target.visibilityState = 'visible'; target.dispatchEvent(new Event('visibilitychange'));
  assert.equal(notifications, 2);
  assert.equal(requests.length, 1);
  unsubscribe(); target.dispatchEvent(new Event('visibilitychange'));
  assert.equal(notifications, 2);
});

test('completed document hide and return rechecks rights without redisplaying cached economic data', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  class Visibility extends EventTarget { visibilityState: DocumentVisibilityState = 'visible'; }
  const target = new Visibility();
  t.after(subscribeIntelligenceVisibility(client, target, () => {}));
  const first = client.configure(true, 'native:A', query);
  requests[0]!.resolve(response(requests[0]!.request)); await first;
  assert.equal(client.getSnapshot().view?.status, 'ready');
  target.visibilityState = 'hidden'; target.dispatchEvent(new Event('visibilitychange'));
  assert.equal(client.getSnapshot().view, null);
  await client.configure(false, 'native:A', query);
  target.visibilityState = 'visible'; target.dispatchEvent(new Event('visibilitychange'));
  const resumed = client.configure(true, 'native:A', { ...query });
  assert.equal(requests.length, 2);
  assert.equal(client.getSnapshot().view, null);
  assert.equal(client.getSnapshot().loading, true);
  assert.equal(requests[1]!.request.bundle, bundle);
  assert.equal(requests[1]!.request.known_ns, known);
  assert.equal(requests[1]!.request.valid_ns, valid);
  assert.equal(requests[1]!.request.start_ns, start);
  const revoked = response(requests[1]!.request);
  revoked.status = 'unavailable'; revoked.reason = 'Publication rights revoked';
  revoked.bundle = null; revoked.published_ns = null;
  for (const lane of revoked.lanes) {
    lane.status = 'unavailable'; lane.rows = []; lane.tiles = []; lane.total = 0; lane.omitted = 0;
  }
  requests[1]!.resolve(revoked); await resumed;
  const state = client.getSnapshot();
  assert.equal(state.loading, false);
  assert.equal(state.error, null);
  assert.equal(state.view?.status, 'unavailable');
  assert.equal(state.view?.reason, 'Publication rights revoked');
  assert.ok(state.view?.lanes.every(lane => lane.rows.length === 0 && lane.tiles.length === 0));
});

test('a pre-hide unresolved rejection cannot paint an error over the same-query resumed read', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  class Visibility extends EventTarget { visibilityState: DocumentVisibilityState = 'visible'; }
  const target = new Visibility();
  t.after(subscribeIntelligenceVisibility(client, target, () => {}));
  const first = client.configure(true, 'native:A', query);
  target.visibilityState = 'hidden'; target.dispatchEvent(new Event('visibilitychange'));
  assert.equal(requests[0]!.signal.aborted, true);
  target.visibilityState = 'visible'; target.dispatchEvent(new Event('visibilitychange'));
  const resumed = client.configure(true, 'native:A', query);
  assert.equal(requests.length, 2);
  requests[0]!.reject(new Error('Revoked old read')); await first;
  assert.equal(client.getSnapshot().view, null);
  assert.equal(client.getSnapshot().error, null);
  assert.equal(client.getSnapshot().loading, true);
  requests[1]!.resolve(response(requests[1]!.request)); await resumed;
  assert.equal(client.getSnapshot().view?.generation, requests[1]!.request.generation);
  assert.equal(client.getSnapshot().error, null);
});

test('invalid response clears data rather than retaining the preceding page', async t => {
  const { client, requests } = deferredClient(); t.after(client.disconnect);
  const first = client.configure(true, 'native:A', query);
  requests[0]!.resolve(response(requests[0]!.request)); await first;
  const next = client.configure(true, 'native:A', { ...query, offset: 60 });
  requests[1]!.resolve({ ...response(requests[1]!.request), bundle: nextBundle }); await next;
  assert.equal(client.getSnapshot().view, null);
  assert.match(client.getSnapshot().error!, /bundle fence/);
});

test('transport is fixed GET/no-store/no-redirect and checks content type and byte bounds before decoding', async t => {
  const request = buildIntelligenceRequest(query, '1');
  const controller = new AbortController();
  let body = new Response(JSON.stringify(response(request)), { headers: { 'content-type': 'application/json' } });
  const calls: { path: RequestInfo | URL; options: RequestInit | undefined }[] = [];
  t.mock.method(globalThis, 'fetch', async (path: RequestInfo | URL, options?: RequestInit) => {
    calls.push({ path, options }); return body;
  });
  const value = await fetchIntelligence(request, controller.signal);
  assert.equal(decodeIntelligenceView(value, request).bundle, bundle);
  assert.equal(calls[0]!.path, intelligenceRequestPath(request));
  assert.equal(calls[0]!.options?.method, 'GET');
  assert.equal(calls[0]!.options?.redirect, 'error');
  assert.equal(calls[0]!.options?.cache, 'no-store');
  assert.equal(calls[0]!.options?.body, undefined);
  body = new Response('{}', { headers: { 'content-type': 'text/html' } });
  await assert.rejects(fetchIntelligence(request, controller.signal), /content type/);
  body = new Response('{}', { headers: { 'content-type': 'application/json', 'content-length': '2097153' } });
  await assert.rejects(fetchIntelligence(request, controller.signal), /response size/);
  body = new Response(' '.repeat(2097153), { headers: { 'content-type': 'application/json' } });
  await assert.rejects(fetchIntelligence(request, controller.signal), /response size/);
});

test('completed streams release their reader without cancellation, including decoding failures at EOF', async t => {
  const request = buildIntelligenceRequest(query, '1');
  const encoder = new TextEncoder();
  const cases = [
    { name: 'success', bytes: encoder.encode(JSON.stringify(response(request))), error: null },
    { name: 'truncated JSON', bytes: encoder.encode('{"bundle":'), error: SyntaxError },
    { name: 'truncated UTF-8', bytes: new Uint8Array([0xe2]), error: TypeError },
  ];
  for (const { name, bytes, error } of cases) {
    await t.test(name, async st => {
      const body = new Response(bytes, { headers: { 'content-type': 'application/json' } });
      const reader = body.body!.getReader();
      st.mock.method(body.body!, 'getReader', () => reader);
      const cancel = st.mock.method(reader, 'cancel');
      const release = st.mock.method(reader, 'releaseLock');
      st.mock.method(globalThis, 'fetch', async () => body);
      const result = fetchIntelligence(request, new AbortController().signal);
      if (error) await assert.rejects(result, error);
      else assert.equal(decodeIntelligenceView(await result, request).bundle, bundle);
      assert.equal(cancel.mock.callCount(), 0);
      assert.equal(release.mock.callCount(), 1);
      assert.equal(body.body!.locked, false);
    });
  }
});

test('oversized, invalid, failed and aborted streams cancel before releasing the reader', async t => {
  for (const failure of ['oversized', 'invalid UTF-8', 'read failure', 'abort'] as const) {
    await t.test(failure, async st => {
      const controller = new AbortController();
      let cancelled = false;
      const stream = new ReadableStream<Uint8Array>({
        pull(source) {
          if (failure === 'read failure') {
            source.error(new Error('stream failed'));
            return;
          }
          source.enqueue(failure === 'oversized' ? new Uint8Array(2097153) : new Uint8Array([0xff]));
          if (failure === 'abort') controller.abort();
        },
        cancel() { cancelled = true; },
      });
      const body = new Response(stream, { headers: { 'content-type': 'application/json' } });
      const reader = body.body!.getReader();
      st.mock.method(body.body!, 'getReader', () => reader);
      const cancel = st.mock.method(reader, 'cancel');
      const release = st.mock.method(reader, 'releaseLock');
      st.mock.method(globalThis, 'fetch', async () => body);
      const error = failure === 'oversized' ? /response size/
        : failure === 'invalid UTF-8' ? TypeError
        : failure === 'read failure' ? /stream failed/ : /cancelled/;
      await assert.rejects(fetchIntelligence(buildIntelligenceRequest(query, '1'), controller.signal), error);
      assert.equal(cancel.mock.callCount(), 1);
      if (failure !== 'read failure') assert.equal(cancelled, true);
      assert.equal(release.mock.callCount(), 1);
      assert.equal(body.body!.locked, false);
    });
  }
});

test('bounded page decoder refuses excess rows, columns and silently missing page rows', () => {
  const request = buildIntelligenceRequest({ ...query, limit: 1 }, '1');
  const extra = response(request);
  extra.lanes[0]!.rows.push({ ...extra.lanes[0]!.rows[0]!, key: 'row:2' });
  extra.lanes[0]!.total = 2;
  assert.throws(() => decodeIntelligenceView(extra, request), /rows/);
  const wide = response(request);
  wide.lanes[0]!.columns = Array.from({ length: 65 }, (_, index) => `metric:${index}`);
  assert.throws(() => decodeIntelligenceView(wide, request), /columns/);
  const missing = response(request);
  missing.lanes[0]!.rows = [];
  missing.lanes[0]!.tiles = [];
  missing.lanes[0]!.omitted = 1;
  assert.throws(() => decodeIntelligenceView(missing, request), /page alignment/);
});

test('rejected headers cancel the unread body rather than leaving an unbounded download', async t => {
  let cancelled = false;
  const body = new ReadableStream<Uint8Array>({ cancel() { cancelled = true; } });
  t.mock.method(globalThis, 'fetch', async () => new Response(body, {
    headers: { 'content-type': 'application/json', 'content-length': '2097153' },
  }));
  await assert.rejects(fetchIntelligence(buildIntelligenceRequest(query, '1'), new AbortController().signal), /response size/);
  assert.equal(cancelled, true);
});

test('pinned pages and resumed reads cannot change publication time or controlled/market evidence', async t => {
  for (const override of [{ published_ns: '1767225599999999999' }, { evidence: 'historical_archive' }]) {
    for (const reconnect of [false, true]) {
      const { client, requests } = deferredClient(); t.after(client.disconnect);
      const first = client.configure(true, 'native:A', query);
      requests[0]!.resolve(response(requests[0]!.request)); await first;
      if (reconnect) client.disconnect();
      const second = client.configure(true, 'native:A', reconnect ? query : { ...query, offset: 60 });
      requests[1]!.resolve({ ...response(requests[1]!.request), ...override }); await second;
      assert.equal(client.getSnapshot().view, null);
      assert.match(client.getSnapshot().error!, /immutable publication metadata/);
    }
  }
});
