#!/usr/bin/env node
/**
 * PRIVATE / TEST ONLY. No server startup, network enablement, DB editing or retries.
 * Preparation (outside this collector, in NEW private directories):
 *   umask 077
 *   # CAPTURE is an existing verified TEST ONLY pr3-native-population-v1 directory.
 *   python tools/pr5_research_population.py --capture "$CAPTURE" "$NEW_RESEARCH_RUN"
 *   python -m src.workstation.cli serve --host 127.0.0.1 --port 8017 \
 *     --state-dir "$NEW_RESEARCH_RUN/state" --capture "$CAPTURE"
 * Then, with that process's actual PID:
 *   node tools/capture_pr7_journey.mjs --base http://127.0.0.1:8017 \
 *     --output "$NEW_PRIVATE_EVIDENCE" --state-dir "$NEW_RESEARCH_RUN/state" \
 *     --server-pid "$PID" --python "$PYTHON"
 *
 * The PR5 sibling private-attempt-lookup.json is required; IDs are discovered from
 * it and checked against actual native research/query results, never hardcoded.
 * Native preparation explicitly configures ONE disposable synthetic spot run,
 * with 1000 USD, a declared 10 bps fee and zero latencies. NO orders are allowed.
 * This is named native preparation, NOT purported UI financial confirmation.
 * All subsequent financial handoffs/navigation are checked against that ledger.
 * Failed artifacts/state remain private and intact; use NEW state for another run.
 * --python is the explicit native environment interpreter used for read-only
 * SQLite logical fingerprints. No sqlite3 CLI, immutable mode or failure fallback.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { appendFile, chmod, lstat, mkdir, readFile, readdir, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

process.umask(0o077);
const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, expect, request: httpRequest } = require('@playwright/test');
const exec = promisify(execFile);
const args = process.argv.slice(2);
const options = {};
const keys = ['base', 'output', 'state-dir', 'server-pid', 'python'];
for (let i = 0; i < args.length; i += 2) {
  const key = args[i].replace(/^--/, '');
  assert(args[i].startsWith('--') && keys.includes(key) && !Object.hasOwn(options, key)
    && args[i + 1] && !args[i + 1].startsWith('--'), 'Expected unique --name value arguments');
  options[key] = args[i + 1];
}
for (const key of keys) assert(options[key], `Explicit --${key} required`);
const base = new URL(options.base);
assert(base.protocol === 'http:' && ['127.0.0.1', '[::1]'].includes(base.hostname) && base.port
  && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash,
'--base must be an explicit numeric-loopback HTTP origin with port');
const output = resolve(options.output);
const state = resolve(options['state-dir']);
const inside = (parent, child) => { const r = relative(parent, child); return r === '' || (!isAbsolute(r) && r !== '..' && !r.startsWith('../')); };
assert(!inside(root, output) && !inside(root, state), 'Private evidence and state must be outside checkout');
assert(!inside(state, output) && !inside(output, state), 'State and evidence must be separate');
assert.equal(await realpath(dirname(output)), dirname(output), 'Canonical existing evidence parent required');
// Exclusive creation also preserves preflight failures once output is safely located.
await mkdir(output, { mode: 0o700 });
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const manifest = {
  schema: 1, status: 'running', startedAt: new Date().toISOString(), base: base.origin, state,
  collectorSha256: hash(await readFile(fileURLToPath(import.meta.url))),
  playwrightVersion: require('@playwright/test/package.json').version,
  privacy: 'PRIVATE raw PNG, WebM, DOM, native IDs, process paths and receipts. No publication or automatic crop approval.',
  scope: 'TEST ONLY native pr3-native-population-v1 recording; one journey owner and one independent document owner. Not exchange health, performance, financial reconciliation or PR6 D874 freeze qualification.',
  preparation: 'Exactly one explicit native paper/configure on the journey owner, 1000 USD synthetic starting funds; zero orders. Not UI confirmation. No funding machinery, journal writes or research execution.',
  limits: { documents: 2, viewport: { width: 1440, height: 1000 }, nativeTimeoutMs: 30000, observationTimeoutMs: 20000, requests: 2500 },
  owners: [], assets: [], stages: [], actions: [], cleanup: [], videos: [], failures: [],
  limitations: ['Independent readbacks, DOM and screenshots are separately timed, not atomic.',
    'Current means current admitted paused replay prefix, NOT live or present-day market.',
    'Native readbacks may publish frames and affect ACK telemetry; no latency claim.',
    'Browser network is loopback-fenced; offline server flags/catalog are checked, not an OS network-isolation attestation.',
    'The second document has its own native owner; no shared-account or multi-client synchronization claim.'],
};
const persist = () => writeFile(join(output, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, { mode: 0o600 });
const save = (name, value) => writeFile(join(output, name), `${JSON.stringify(value, null, 2)}\n`, { flag: 'wx', mode: 0o600 });
let writes = Promise.resolve();
let ioError;
const log = (name, value) => {
  writes = writes.then(() => appendFile(join(output, name), `${JSON.stringify(value)}\n`, { mode: 0o600 }))
    .catch(error => { ioError ??= error; });
};
const failure = (kind, error) => {
  const record = { kind, at: new Date().toISOString(), error: String(error?.stack ?? error) };
  manifest.failures.push(record); log('adverse.jsonl', record);
};
const healthy = () => { assert(!ioError, String(ioError)); assert.equal(manifest.failures.length, 0, 'Adverse evidence recorded; stopping without retry'); };
const reads = new Set(['market-data', 'visualization', 'visualization/ack', 'ladder', 'candles', 'positioning',
  'context', 'alerts/query', 'alerts/evidence', 'paper/query', 'paper/runs', 'journal/query', 'research/query', 'costs', 'proposal-risk']);
const gets = new Set(['instruments', 'sources', 'sessions', 'recordings', 'history']);
const limits = { orders_limit: 100, fills_limit: 100, funding_payments_limit: 100, liquidations_limit: 100 };
const systemLimits = { orders_limit: 1, fills_limit: 1, funding_payments_limit: 1, liquidations_limit: 1 };
const SPOT = 'coinbase:advanced-trade:spot:BTC-USD';
const SOURCE = 'pr3-native-population-v1';
const owned = new Set();
const documents = [];
const pending = new Set();
const receipts = [];
const requestRecords = new WeakMap();
const assets = new Map();
const assetWrites = new Map();
const releaseReceipts = [];
const cleanupRefusals = [];
const lifecycle = (doc, operation, details = {}) => {
  const entry = { document: doc.label, owner: doc.owner, operation, at: new Date().toISOString(),
    monoMs: performance.now(), lastRequestOrdinal: serial, ...details };
  log('cleanup-timeline.jsonl', entry);
  return entry;
};
let api;
let browser;
let main;
let independent;
let source;
let serial = 0;
let setupUsed = false;
let financialBaseline;
let independentBaseline;
let lookup;
let researchBefore;
let disposing = false;
const endpoint = url => new URL(url).pathname.replace(/^\/api\/v1\//, '');
const identity = frame => ({ session_id: frame.session_id, generation: frame.generation,
  source: frame.source, selection: frame.selection, cursor: frame.replay?.cursor, status: frame.status });
const assetKey = () => hash(JSON.stringify([...assets.values()].map(({ url, sha256 }) => ({ url, sha256 })).sort((a, b) => a.url.localeCompare(b.url))));
function track(task, doc) {
  pending.add(task); doc?.pending.add(task);
  void task.finally(() => { pending.delete(task); doc?.pending.delete(task); }).catch(() => {});
  return task;
}
async function drain(doc) {
  const tasks = doc?.pending ?? pending;
  let timer;
  try {
    await Promise.race([(async () => { while (tasks.size) await Promise.all([...tasks]); })(),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Pending native forwarding did not drain in 35s')), 35000); })]);
  } finally { clearTimeout(timer); }
}
async function native(method, path, body, label = path) {
  const name = endpoint(base.origin + path);
  const ownerPath = /^sessions\/[a-f0-9]+$/.test(name) && owned.has(name.slice(9));
  const setup = method === 'POST' && name === 'paper/configure' && !setupUsed && body?.session_id === main?.owner;
  assert(method === 'GET' && (gets.has(name) || ownerPath)
    || method === 'DELETE' && ownerPath
    || method === 'POST' && reads.has(name) && owned.has(body?.session_id) || setup, `Unplanned native ${method} ${path}`);
  if (setup) setupUsed = true; // Consume BEFORE sending; never resubmit an ambiguous write.
  const record = { id: ++serial, transport: 'collector', method, endpoint: name, path, input: body,
    at: new Date().toISOString(), startedMonoMs: performance.now() };
  log('native.jsonl', { phase: 'request', label, ...record });
  const response = await api.fetch(base.origin + path, { method, data: body, maxRedirects: 0, maxRetries: 0, timeout: 30000 });
  let responseFailed = false;
  try {
    const text = await response.text();
    const receipt = { request: record, label, at: new Date().toISOString(), completedMonoMs: performance.now(), status: response.status(), text };
    log('native.jsonl', receipt);
    assert(response.ok() || method === 'DELETE' && response.status() === 404, `${label}: HTTP ${response.status()} ${text}`);
    const result = text ? JSON.parse(text) : null;
    if (method === 'DELETE' && response.status() === 200 && result?.closed === true) releaseReceipts.push({ ...receipt, body: result });
    return result;
  } catch (error) {
    responseFailed = true;
    throw error;
  } finally {
    try { await response.dispose(); }
    catch (error) {
      failure('native-response-dispose', `Request ${record.id} ${label}: ${error}`);
      if (!responseFailed) throw error; // Preserve any original read/validation error as well.
    }
  }
}
async function frame(doc = main) {
  assert(doc?.owner && owned.has(doc.owner), 'Only decoded CREATE owners may be inspected');
  const value = await native('GET', `/api/v1/sessions/${doc.owner}`);
  assert.equal(value.session_id, doc.owner);
  assert.equal(value.source.id, source.id);
  assert.equal(value.source.synthetic, true);
  assert.equal(value.source.recording, true);
  assert.equal(value.source.mode, 'replay');
  assert.equal(value.replay.total_deliveries, '1744');
  assert.equal(value.status, 'paused');
  return value;
}
async function query(name, input = {}, doc = main) {
  const anchor = await frame(doc);
  const value = await native('POST', `/api/v1/${name}`, { session_id: anchor.session_id, generation: anchor.generation, ...input });
  assert.equal(value.session_id, anchor.session_id);
  assert.equal(value.generation, anchor.generation);
  return value;
}
async function paper() { return (await query('paper/query', limits)).snapshot; }
async function marketCut() {
  const anchor = await frame();
  const pages = [];
  let cursor = { delivery: '0', event: -1 };
  for (let index = 0; index < 16; index++) {
    const input = { session_id: anchor.session_id, generation: anchor.generation,
      after_delivery: cursor.delivery, after_event: cursor.event, limit: 2000 };
    const body = await native('POST', '/api/v1/market-data', input, `bounded market page ${index + 1}`);
    assert.equal(body.session_id, anchor.session_id);
    assert.equal(body.generation, anchor.generation);
    assert.equal(body.highwater, anchor.replay.cursor.delivery_index);
    if (pages.length) {
      assert.equal(body.source_identity, pages[0].body.source_identity);
      assert.deepEqual(body.now, pages[0].body.now, 'Source-clock now is independent of the paginated trade cursor');
      assert.deepEqual(body.books, pages[0].body.books, 'Current books must remain at the same admitted cut across pages');
    }
    pages.push({ input, body });
    if (!body.has_more) {
      assert.deepEqual(identity(await frame()), identity(anchor));
      return { anchor, pages, note: 'Original native pages, not a synthesized DTO. highwater/now/books describe the admitted cut; cursor only describes bounded event pagination.' };
    }
    assert(BigInt(body.cursor.delivery) > BigInt(cursor.delivery)
      || body.cursor.delivery === cursor.delivery && body.cursor.event > cursor.event, 'Native market continuation must advance');
    cursor = body.cursor;
  }
  throw new Error('Native market evidence exceeded 16 deliberate continuation pages; no truncation accepted');
}
function fencedResponse(response, doc, after, name, matches = () => true) {
  const record = requestRecords.get(response.request());
  return record && record.id > after && record.document === doc.label && record.endpoint === name
    && record.method === (name === 'recordings' || name === 'history' ? 'GET' : 'POST') && matches(record);
}
async function systemRead() {
  const page = main.page;
  const system = page.getByRole('region', { name: 'System', exact: true });
  await openDetails(system, 'Diagnostics');
  const overview = system.getByRole('navigation', { name: 'System sections', exact: true }).getByRole('button', { name: 'Overview', exact: true });
  await expect(overview).toBeVisible(); await overview.click();
  const read = system.getByRole('button', { name: 'Read workflow evidence', exact: true });
  await expect(read).toBeEnabled();
  const owner = await frame();
  const since = serial;
  const waits = ['paper/query', 'market-data', 'recordings'].map(name => page.waitForResponse(response =>
    fencedResponse(response, main, since, name, record => name === 'recordings'
      || record.input?.session_id === owner.session_id && record.input.generation === owner.generation
        && (name === 'paper/query' ? Object.entries(systemLimits).every(([key, value]) => record.input[key] === value)
          : record.input.after_delivery === '0' && record.input.after_event === -1 && record.input.limit === 1))));
  await read.click();
  const results = [];
  for (const response of await Promise.all(waits)) {
    assert(response.ok());
    const record = requestRecords.get(response.request());
    const body = await response.json();
    if (record.endpoint !== 'recordings') {
      assert.equal(body.session_id, owner.session_id);
      assert.equal(body.generation, owner.generation);
    }
    results.push({ request: record, endpoint: record.endpoint, body });
  }
  await expect(read).toBeEnabled();
  const scope = page.getByTestId('system-scope');
  for (const [key, value] of Object.entries({ 'data-session-id': main.owner, 'data-generation': owner.generation,
    'data-source-id': source.id, 'data-primary-id': SPOT })) await expect(scope).toHaveAttribute(key, value);
  const accounting = results.find(item => item.endpoint === 'paper/query').body;
  // System deliberately asks for one-item presentation windows, not the
  // Simulation/collector's 100-item windows. Every economic field, total,
  // omission count and fill-level bound must still compare exactly.
  for (const name of ['orders', 'fills', 'funding_payments', 'liquidations']) {
    assert.deepEqual(financialBaseline[name], []);
    assert.equal(financialBaseline.presentation[`${name}_total`], 0);
    assert.equal(financialBaseline.presentation[`${name}_omitted`], 0);
  }
  assert.deepEqual(accounting.snapshot, { ...financialBaseline,
    presentation: { ...financialBaseline.presentation, ...systemLimits } });
  const market = results.find(item => item.endpoint === 'market-data').body;
  assert.equal(market.highwater, owner.replay.cursor.delivery_index);
  const display = page.getByTestId('system-accounting');
  await expect(display).toHaveAttribute('data-accounting-delivery', financialBaseline.delivery_index);
  await expect(display).toHaveAttribute('data-envelope-delivery', owner.replay.cursor.delivery_index);
  assert.deepEqual(identity(await frame()), identity(owner));
  return { results, owner, financialBaseline };
}
async function disclose(locator) {
  for (const ancestor of await locator.locator('xpath=ancestor::details').all()) {
    if (await ancestor.getAttribute('open') === null) await ancestor.locator(':scope > summary').click();
  }
}
async function openDetails(scope, label) {
  // Resolve the public summary first: opt-in evidence bodies may not exist yet.
  const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const summary = scope.locator('summary').filter({ hasText: new RegExp(`^${escaped}$`) });
  await expect(summary).toHaveCount(1);
  await disclose(summary);
  await expect(summary).toBeVisible();
  const details = summary.locator('..');
  if (await details.getAttribute('open') === null) await summary.click();
  await expect(details).toHaveAttribute('open', '');
  return details;
}
async function publicAction(doc, name, invoke, matches) {
  healthy(); assert(!doc.planned, 'One mutation at a time');
  doc.planned = { name, matches };
  const [response] = await Promise.all([
    doc.page.waitForResponse(r => endpoint(r.url()) === name && r.request().method() === 'POST' && matches(r.request().postDataJSON())),
    invoke(),
  ]);
  const body = await response.json();
  assert(response.ok(), `Public ${name}: HTTP ${response.status()}`);
  assert(!doc.planned, 'Public mutation authorization was not consumed');
  manifest.actions.push({ document: doc.label, name, body, at: new Date().toISOString() });
  healthy(); return body;
}
async function seek(delivery) {
  const field = main.page.getByLabel('Seek delivery', { exact: true });
  await disclose(field); await field.fill(delivery);
  const before = await frame();
  const result = await publicAction(main, 'replay', () => main.page.getByRole('button', { name: 'Seek', exact: true }).click(),
    input => input.session_id === main.owner && input.generation === before.generation && input.action === 'seek' && input.delivery_index === delivery);
  assert.equal(result.session_id, before.session_id);
  assert(BigInt(result.generation) > BigInt(before.generation), 'Explicit seek must rebuild in a newer generation');
  assert.equal(result.replay.cursor.delivery_index, delivery);
  await expect(main.page.getByTestId('replay-step')).toBeEnabled();
  const after = await frame();
  assert.deepEqual(identity(after), identity(result));
  return { before, after };
}
async function navigate(name) {
  const button = main.page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true });
  await button.click(); await expect(button).toHaveAttribute('aria-current', 'page');
}
async function unchanged(label, action) {
  const before = identity(await frame());
  const writesBefore = manifest.actions.length;
  const ledger = await paper();
  const value = await action();
  assert.deepEqual(identity(await frame()), before, `${label}: owner/replay/selection changed`);
  assert.deepEqual(await paper(), ledger, `${label}: native ledger changed`);
  assert.equal(manifest.actions.length, writesBefore, `${label}: mutation was submitted`);
  assert.deepEqual(identity(await frame(independent)), independentBaseline, `${label}: independent document changed`);
  healthy(); return value;
}
async function geometry(locator, name) {
  if (!await locator.count()) return { name, unavailable: 'not present' };
  assert.equal(await locator.count(), 1, `Ambiguous crop candidate ${name}`);
  return locator.evaluate((node, name) => {
    const box = node.getBoundingClientRect();
    let clip = { left: 0, top: 0, right: innerWidth, bottom: innerHeight };
    const ancestors = [];
    for (let p = node.parentElement; p; p = p.parentElement) {
      const style = getComputedStyle(p); const rect = p.getBoundingClientRect();
      const x = /auto|scroll|hidden|clip/.test(style.overflowX); const y = /auto|scroll|hidden|clip/.test(style.overflowY);
      if (x || y) {
        clip = { left: x ? Math.max(clip.left, rect.left) : clip.left, right: x ? Math.min(clip.right, rect.right) : clip.right,
          top: y ? Math.max(clip.top, rect.top) : clip.top, bottom: y ? Math.min(clip.bottom, rect.bottom) : clip.bottom };
        ancestors.push({ className: p.className, box: rect.toJSON(), scrollLeft: p.scrollLeft, scrollTop: p.scrollTop });
      }
    }
    const visible = { x: Math.max(box.left, clip.left), y: Math.max(box.top, clip.top),
      width: Math.max(0, Math.min(box.right, clip.right) - Math.max(box.left, clip.left)),
      height: Math.max(0, Math.min(box.bottom, clip.bottom) - Math.max(box.top, clip.top)) };
    const hit = document.elementFromPoint(visible.x + visible.width / 2, visible.y + visible.height / 2);
    return { name, box: box.toJSON(), visible, ancestors, centerUnobscured: !!hit && (node.contains(hit) || hit.contains(node)),
      attributes: Object.fromEntries([...node.attributes].map(a => [a.name, a.value])),
      locator: { testId: node.getAttribute('data-testid'), role: node.getAttribute('role'),
        accessibleLabel: node.getAttribute('aria-label'), pane: node.getAttribute('data-pane') },
      coordinates: 'CSS viewport origin; multiply by DPR. Candidate only, not crop/publication admission.' };
  }, name);
}
async function shot(label, target, evidence = {}) {
  healthy();
  if (target) { await expect(target).toBeVisible(); await target.scrollIntoViewIfNeeded(); }
  await main.page.evaluate(() => document.fonts.ready);
  const before = await frame();
  if (target && await target.getAttribute('data-testid') === 'price-chart') {
    await expect(target).toHaveAttribute('data-presented-generation', before.generation);
    const currentCandles = () => receipts.findLast(item => item.request.document === main.label && item.request.endpoint === 'candles'
      && item.request.method === 'POST' && item.request.input?.session_id === before.session_id
      && item.request.input.generation === before.generation && item.request.input.source === 'session_trades'
      && JSON.stringify(item.request.input.instrument_ids) === JSON.stringify([SPOT])
      && item.body?.session_id === before.session_id && item.body.generation === before.generation && item.body.instrument_id === SPOT
      && JSON.stringify(item.body.instrument_ids) === JSON.stringify([SPOT])
      && item.body.source === 'session_trades' && item.body.scope === 'primary'
      && item.body.interval === '1m' && item.body.status === 'ready' && item.body.candles?.length > 0);
    // Observe the original UI request; never resubmit a read or mutation to make it pass.
    await expect.poll(() => Boolean(currentCandles()), { timeout: 20000 }).toBe(true);
    const candleRead = currentCandles();
    assert(candleRead, 'Populated current native candle response required, not a loading placeholder');
    evidence = { ...evidence, candleRead };
    await target.getByRole('button', { name: 'Fit', exact: true }).click();
  }
  const stem = `${String(manifest.stages.length + 1).padStart(2, '0')}-${label}`;
  const candidates = [
    ['task-navigation', main.page.getByRole('navigation', { name: 'Task navigation', exact: true })],
    ['native-heatmap', main.page.getByTestId('chart-pane-heatmap')],
    ['current-book', main.page.locator('[data-pane="dom"]')],
    ['current-tape', main.page.locator('[data-pane="tape"]')],
    ['system-scope', main.page.getByTestId('system-scope')],
    ['system-accounting', main.page.getByTestId('system-accounting')],
    ['immutable-report', main.page.getByRole('region', { name: 'Selected immutable research report', exact: true })],
    ['event-docket', main.page.getByRole('region', { name: 'Event docket', exact: true })],
    ...(target ? [['scene-target', target]] : []),
  ];
  const regions = [];
  for (const [name, locator] of candidates) regions.push(await geometry(locator, name));
  if (target) {
    const candidate = regions.at(-1);
    assert(candidate.visible.width > 30 && candidate.visible.height > 20 && candidate.centerUnobscured, 'Scene target is clipped/covered; preserve failure rather than claim useful framing');
  }
  const png = await main.page.screenshot({ path: join(output, `${stem}.png`), fullPage: false, animations: 'disabled' });
  const dom = await main.page.locator('body').innerText();
  await writeFile(join(output, `${stem}.html`), await main.page.content(), { flag: 'wx', mode: 0o600 });
  const after = await frame();
  assert.deepEqual(identity(after), identity(before), 'Screenshot interval changed owner/frontier');
  assert.deepEqual(identity(await frame(independent)), independentBaseline, 'Independent document moved');
  let assetCount;
  do {
    assetCount = assets.size;
    await Promise.all(assetWrites.values());
  } while (assetCount !== assets.size);
  const record = { label, at: new Date().toISOString(), document: main.label, before, after, evidence,
    videoStartedAt: main.videoStartedAt, videoElapsedMs: Date.now() - Date.parse(main.videoStartedAt),
    servedAssetSetSha256: assetKey(), assets: [...assets.values()], image: `${stem}.png`, imageSha256: hash(png),
    viewport: main.page.viewportSize(), dpr: await main.page.evaluate(() => devicePixelRatio), regions, visibleText: dom,
    focus: await main.page.evaluate(() => ({ tag: document.activeElement?.tagName, text: document.activeElement?.textContent,
      label: document.activeElement?.getAttribute('aria-label') })),
    note: 'Raw production screenshot; read-only DOM geometry/text, no injected state, masks, fake DTOs or altered pixels.' };
  await save(`${stem}.json`, record);
  manifest.stages.push({ label, image: record.image, receipt: `${stem}.json`, servedAssetSetSha256: record.servedAssetSetSha256 });
  console.log(`${stem}: ${before.session_id} generation ${before.generation} D${before.replay.cursor.delivery_index}`);
  await persist();
}
async function openDocument(label) {
  const context = await browser.newContext({ viewport: manifest.limits.viewport, deviceScaleFactor: 1,
    locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', reducedMotion: 'reduce',
    recordVideo: { dir: join(output, 'video'), size: manifest.limits.viewport } });
  const doc = { label, context, owner: null, planned: null, latest: null, catalogRepresentations: new Map(),
    pending: new Set(), lifecycle: 'active', closing: null };
  documents.push(doc);
  assert(typeof context.routeWebSocket === 'function', 'Playwright with routeWebSocket is required');
  await context.routeWebSocket('**/*', socket => {
    const url = new URL(socket.url());
    if (url.protocol !== 'ws:' || url.host !== base.host || url.pathname !== '/api/v1/stream'
      || url.searchParams.get('session_id') !== doc.owner || !owned.has(doc.owner)) {
      failure('blocked-websocket', socket.url()); socket.close(); return;
    }
    const server = socket.connectToServer();
    server.onMessage(message => {
      try {
        const body = JSON.parse(message.toString());
        log('frames.jsonl', { document: label, at: new Date().toISOString(), direction: 'native', body });
        if (body.type === 'frame') { assert.equal(body.session_id, doc.owner); doc.latest = body; }
        socket.send(message);
      } catch (error) { failure('websocket-native', error); socket.close(); }
    });
    socket.onMessage(message => {
      try {
        const body = JSON.parse(message.toString());
        assert(body.type === 'ack' && typeof body.frame_id === 'string', 'Only frame ACKs are admitted');
        log('frames.jsonl', { document: label, at: new Date().toISOString(), direction: 'browser', body });
        server.send(message);
      } catch (error) { failure('websocket-browser', error); socket.close(); }
    });
  });
  await context.route('**/*', route => track((async () => {
    const request = route.request(); const url = new URL(request.url());
    const name = endpoint(url.href); const method = request.method();
    let input = null;
    try { input = request.postDataJSON(); } catch { /* Non-JSON is not a permitted POST. */ }
    const record = { id: ++serial, document: label, at: new Date().toISOString(), startedMonoMs: performance.now(),
      lifecycleAtStart: doc.lifecycle, method, url: url.href, endpoint: name, input };
    requestRecords.set(request, record);
    log('network.jsonl', { kind: 'request', ...record });
    let response;
    try {
      assert(serial <= manifest.limits.requests, 'Bounded request budget exceeded');
      assert(url.origin === base.origin, `External request refused: ${url.origin}`);
      const isApi = url.pathname.startsWith('/api/v1/');
      if (isApi) {
        const ownerPath = name === `sessions/${doc.owner}` && owned.has(doc.owner);
        const read = method === 'POST' && reads.has(name) && input?.session_id === doc.owner && owned.has(doc.owner);
        const planned = method === 'POST' && doc.planned?.name === name && doc.planned.matches(input);
        assert(method === 'GET' && (gets.has(name) || ownerPath) || read || planned || method === 'DELETE' && ownerPath,
          `Unplanned ${method} ${name}`);
        if (name === 'history') assert.equal(url.searchParams.get('session_id'), doc.owner);
        if (name === 'candles') assert.equal(input?.source, 'session_trades', 'Venue network history is forbidden');
        if (planned) { doc.planned = null; log('mutations.jsonl', record); }
      } else {
        assert(['GET', 'HEAD'].includes(method) && (url.pathname === '/' || url.pathname.startsWith('/assets/')
          || /^\/(coins|venues)\/[A-Za-z0-9_.-]+\.svg$/.test(url.pathname) || ['/favicon.ico', '/favicon.svg', '/vite.svg'].includes(url.pathname)), 'Unplanned static request');
      }
      response = await route.fetch({ maxRedirects: 0, maxRetries: 0, timeout: 30000 });
      const responseObserved = { at: new Date().toISOString(), monoMs: performance.now(),
        boundary: 'route.fetch completed; buffered native response, not native header-arrival timing' };
      const bytes = await response.body();
      assert(bytes.length <= 16 * 1024 * 1024, 'Response exceeds private receipt bound');
      const status = response.status();
      const catalogRead = method === 'GET' && ['sources', 'instruments'].includes(name);
      const cached = doc.catalogRepresentations.get(url.href);
      const notModified = catalogRead && status === 304 && cached
        && request.headers()['if-none-match'] === cached.etag && response.headers().etag === cached.etag && bytes.length === 0;
      if (status === 304) assert(notModified, '304 requires this document’s exact prior URL/ETag representation');
      // Decode CREATE before browser fulfillment: cleanup authority survives a closed page.
      let body = null;
      if (isApi && bytes.length) body = JSON.parse(bytes.toString('utf8'));
      if (method === 'POST' && name === 'sessions' && body?.type === 'frame' && /^[a-f0-9]+$/.test(body.session_id)) {
        assert(!doc.owner, 'Document must create exactly one owner');
        doc.owner = body.session_id; owned.add(doc.owner);
        manifest.owners.push({ document: label, id: doc.owner, createRequest: record, decodedFrame: body });
      }
      const receipt = { request: record, status, body, sha256: hash(bytes), at: new Date().toISOString(),
        responseObserved, completedMonoMs: performance.now(), ...(notModified ? { retainedRepresentation: cached } : {}) };
      if (isApi) { receipts.push(receipt); log('http.jsonl', receipt); }
      if (method === 'DELETE' && name === `sessions/${doc.owner}` && status === 200 && body?.closed === true) releaseReceipts.push(receipt);
      const closingReadRefusal = method === 'POST' && name === 'market-data' && status === 404
        && body?.detail === 'unknown session' && Object.keys(body).length === 1
        && doc.lifecycle === 'closing' && doc.closing?.anchor?.session_id === doc.owner
        && input?.session_id === doc.owner && input.generation === doc.closing.anchor.generation
        && responseObserved.monoMs >= doc.closing.monoMs;
      if (closingReadRefusal) {
        const adverse = { document: label, owner: doc.owner, generation: input.generation, receipt,
          rawBody: bytes.toString('utf8'), closing: doc.closing, outcome: 'unqualified-adverse-read-refusal' };
        cleanupRefusals.push(adverse);
        log('adverse.jsonl', { ...adverse }); // Retain the original unqualified negative independently of later proof.
      }
      assert(response.ok() || notModified || closingReadRefusal || method === 'DELETE' && status === 404,
        `HTTP ${status}: ${method} ${name}; no redirects/retries`);
      if (catalogRead && response.ok() && response.headers().etag) {
        doc.catalogRepresentations.set(url.href, { requestId: record.id, etag: response.headers().etag, sha256: receipt.sha256 });
      }
      if (!isApi && method === 'GET' && (url.pathname === '/' || /\.(js|css)$/.test(url.pathname))) {
        const previous = assets.get(url.href);
        assert(!previous || previous.sha256 === receipt.sha256, 'Served asset changed during this journey');
        if (!previous) {
          const file = `assets/${String(record.id).padStart(4, '0')}.bin`;
          // Reserve before yielding: distinct responses cannot share a filename,
          // and same-URL responses must await the original exclusive write.
          assets.set(url.href, { url: url.href, sha256: receipt.sha256, bytes: bytes.length, file });
          assetWrites.set(url.href, writeFile(join(output, file), bytes, { flag: 'wx', mode: 0o600 }));
        }
        await assetWrites.get(url.href);
      }
      await route.fulfill({ response }); // Original native response, never synthesized application data.
    } catch (error) {
      failure(disposing ? 'disposal-transport' : 'request-failed', `${method} ${url.href}: ${error}`);
      await route.abort('failed').catch(() => {});
    } finally {
      if (response) {
        try { await response.dispose(); }
        catch (error) { failure('forwarded-response-dispose', `Request ${record.id} ${method} ${url.href}: ${error}`); }
      }
    }
  })(), doc));
  doc.videoStartedAt = new Date().toISOString();
  doc.page = await context.newPage();
  doc.page.setDefaultTimeout(20000); doc.page.setDefaultNavigationTimeout(30000);
  doc.page.on('pageerror', error => failure('page', error));
  const created = await publicAction(doc, 'sessions', () => doc.page.goto(`${base.origin}/?source=${encodeURIComponent(source.id)}`, { waitUntil: 'domcontentloaded' }),
    input => input?.mode === 'replay' && input.source_id === source.id);
  assert.equal(created.session_id, doc.owner);
  await expect(doc.page.getByTestId('replay-step')).toBeEnabled();
  await frame(doc);
  return doc;
}
async function durableFingerprint(database, tables, role) {
  const path = join(state, database);
  const info = await lstat(path);
  assert(info.isFile() && !info.isSymbolicLink(), 'Durable database must be a regular file');
  assert.equal(await realpath(path), path, 'Canonical durable database required');
  const script = `
import hashlib, json, sqlite3, sys
from pathlib import Path
uri = Path(sys.argv[1]).as_uri() + "?mode=ro"
connection = sqlite3.connect(uri, uri=True)
try:
    connection.execute("PRAGMA query_only=ON")
    connection.execute("BEGIN")
    result = {}
    for table, ordering in json.loads(sys.argv[2]):
        digest = hashlib.sha256()
        count = 0
        for row in connection.execute("SELECT * FROM " + table + " ORDER BY " + ordering):
            encoded = json.dumps([{"blob_hex": value.hex()} if isinstance(value, bytes) else value for value in row],
                                 ensure_ascii=True, separators=(",", ":")).encode()
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
            count += 1
        result[table] = {"rows": count, "logical_sha256": digest.hexdigest()}
    print(json.dumps({"tables": result, "user_version": connection.execute("PRAGMA user_version").fetchone()[0],
                      "python": sys.version, "sqlite": sqlite3.sqlite_version}, sort_keys=True))
finally:
    connection.close()
`;
  const result = await exec(options.python, ['-c', script, path, JSON.stringify(tables)],
    { timeout: 10000, maxBuffer: 1024 * 1024 });
  const fingerprint = { database, ...JSON.parse(result.stdout),
    mode: 'Python sqlite3 URI mode=ro; PRAGMA query_only=ON; ordered length-prefixed rows in one read transaction' };
  log('durable.jsonl', { role, at: new Date().toISOString(), interpreter: options.python, fingerprint });
  return fingerprint;
}
const researchFingerprint = role => durableFingerprint('research.sqlite3',
  [['attempts', 'id'], ['observations', 'attempt,ordinal'], ['labels', 'attempt,ordinal'], ['sources', 'attempt']], role);
const paperFingerprint = role => durableFingerprint('paper.sqlite3',
  [['runs', 'run_id'], ['commands', 'run_id,sequence'], ['archives', 'run_id']], role);

await persist();
try {
  assert.equal(await realpath(state), state, 'Canonical state directory required');
  const info = await lstat(state);
  assert(info.isDirectory() && info.uid === process.getuid() && (info.mode & 0o777) === 0o700, 'Fresh private state must be owned by this user and mode 0700');
  const entries = await readdir(state, { withFileTypes: true });
  assert(entries.some(entry => entry.name === 'research.sqlite3'), 'PR5 CLI-seeded research database required');
  for (const entry of entries) {
    const path = join(state, entry.name); const file = await lstat(path);
    assert(!file.isSymbolicLink() && file.uid === process.getuid() && (file.mode & 0o077) === 0, `Non-private state refused: ${entry.name}`);
    assert(entry.name === 'recordings' && entry.isDirectory() && (await readdir(path)).length === 0
      || ['research.sqlite3', 'research.sqlite3-wal', 'research.sqlite3-shm'].includes(entry.name) && entry.isFile(),
    `Preexisting paper/journal/personal state refused: ${entry.name}`);
  }
  const lookupPath = join(dirname(state), 'private-attempt-lookup.json');
  assert.equal(await realpath(lookupPath), lookupPath, 'Canonical PR5 lookup required');
  const lookupBytes = await readFile(lookupPath);
  lookup = JSON.parse(lookupBytes);
  assert.equal(await realpath(lookup.state), state, 'PR5 seed lookup must identify this exact state');
  assert(['known_fee', 'unknown_fee', 'stress', 'rejected_scan'].every(role => lookup.roles?.[role]?.attempt_id), 'Complete PR5 CLI population required');
  assert.equal(lookup.roles.known_fee.initial.report.synthetic, true);
  assert.equal(await realpath(lookup.capture), lookup.capture);
  assert.equal(lookup.capture.split('/').at(-1), SOURCE);
  manifest.seed = { lookup: lookupPath, sha256: hash(lookupBytes), capture: lookup.capture };
  researchBefore = await researchFingerprint('research-before-any-owner');
  manifest.researchBefore = researchBefore;
  assert(/^[1-9][0-9]*$/.test(options['server-pid']), 'Explicit native server PID required');
  const command = (await exec('ps', ['-p', options['server-pid'], '-o', 'command='], { timeout: 5000 })).stdout.trim();
  const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const hasArgument = (name, value) => new RegExp(`--${name}(?:=|\\s+)["']?${escape(value)}["']?(?:\\s|$)`).test(command);
  assert(command.includes('src.workstation.cli serve') && !/(?:^|\s)--network(?:\s|=|$)/.test(command)
    && hasArgument('state-dir', state) && hasArgument('capture', lookup.capture), 'PID must be the named offline native serve process with exact fresh state/capture');
  const listeners = (await exec('lsof', ['-nP', '-a', '-p', options['server-pid'], `-iTCP:${base.port}`, '-sTCP:LISTEN'], { timeout: 5000 })).stdout;
  assert(listeners.includes('LISTEN'), 'PID must own the requested native server port');
  manifest.server = { pid: options['server-pid'], command, listeners };
  await mkdir(join(output, 'assets'), { mode: 0o700 }); await mkdir(join(output, 'video'), { mode: 0o700 });
  api = await httpRequest.newContext();
  assert.equal((await native('GET', '/api/v1/sessions')).sessions.length, 0, 'Exclusive server must have no existing owners');
  const catalog = await native('GET', '/api/v1/instruments');
  assert(!catalog.sources.some(item => item.mode === 'live'), 'Live-enabled catalog refused');
  const matches = catalog.sources.filter(item => item.label === SOURCE && item.mode === 'replay' && item.status === 'ready' && item.synthetic && item.recording);
  assert.equal(matches.length, 1, 'Exactly one ready TEST ONLY native PR3 recording required');
  source = matches[0]; manifest.source = source;
  assert(catalog.sources.every(item => item.id === source.id || item.mode === 'demo' && item.synthetic && !item.recording), 'Unexpected additional source refused');
  browser = await chromium.launch({ headless: true, args: ['--disable-background-networking', '--disable-component-update', '--no-default-browser-check'] });
  manifest.chromium = browser.version();
  console.log('01 Open two independent production documents on the discovered TEST ONLY recording; no existing sessions are borrowed.');
  main = await openDocument('journey'); independent = await openDocument('independent-control');
  assert.notEqual(main.owner, independent.owner);
  independentBaseline = identity(await frame(independent));
  await save('independent-document.json', { identity: independentBaseline, source, context: 'Separate new browser context, no injected/shared storage' });
  if ((await frame()).selection.instrument_id !== SPOT) {
    const search = main.page.getByLabel('Search instruments', { exact: true });
    await disclose(search); await search.fill('BTC');
    await publicAction(main, 'subscriptions', () => main.page.getByTitle(SPOT, { exact: true }).click(),
      input => input.session_id === main.owner && input.instrument_id === SPOT);
  }
  await seek('1672');
  assert.equal((await frame()).selection.instrument_id, SPOT);
  const page = main.page;
  const theme = page.getByRole('combobox', { name: 'Theme', exact: true });
  await disclose(theme); await theme.selectOption('dark-dull');
  await page.getByRole('tab', { name: 'Price action', exact: true }).click();
  await page.getByRole('combobox', { name: 'Side evidence', exact: true }).selectOption('native');
  await page.getByRole('button', { name: 'Session trades', exact: true }).click();
  await page.getByRole('combobox', { name: 'All candle intervals', exact: true }).selectOption('1m');
  const marketEvidence = await marketCut();
  const market = marketEvidence.pages[0].body;
  assert.equal(market.highwater, '1672');
  assert(market.books.some(book => book.instrument_id === SPOT && book.eligibility.eligible && book.quality.integrity === 'valid'), 'Native current selected book required');
  assert(marketEvidence.pages.some(page => page.body.trades.some(trade => trade.instrument_id === SPOT)), 'Populated native retained tape required');
  await shot('graphite-market-current-D1672', page.getByTestId('price-chart'), { marketEvidence });
  console.log('02 Microstructure: freeze only the native pane; navigate away and back without moving replay, owner, ledger or the other document.');
  await unchanged('Microstructure freeze and return', async () => {
    await navigate('Microstructure');
    await page.getByRole('tab', { name: 'Resting', exact: true }).click();
    const pane = page.getByTestId('chart-pane-heatmap');
    const chart = pane.getByTestId('market-charts');
    await expect(chart).toHaveAttribute('data-painted-view-id', /.+/);
    const freeze = pane.getByTestId('view-freeze');
    await expect(freeze).toHaveAttribute('aria-pressed', 'false'); await freeze.click();
    await expect(freeze).toHaveAttribute('aria-pressed', 'true');
    const view = await chart.getAttribute('data-painted-view-id');
    const anchor = await frame();
    const receipt = receipts.findLast(item => item.request.document === main.label && item.request.endpoint === 'visualization'
      && item.request.method === 'POST' && item.request.input?.session_id === anchor.session_id
      && item.request.input.generation === anchor.generation && item.body?.view_id === view);
    assert(receipt && receipt.body.generation === anchor.generation && receipt.body.instrument_id === SPOT,
      'Frozen paint requires actual owned visualization request and matching projected native DTO');
    await expect(chart).toHaveAttribute('data-drawn-view-id', view);
    const nativeBodies = receipts.filter(item => item.request.document === main.label && item.request.endpoint === 'visualization'
      && item.request.input?.session_id === anchor.session_id && item.request.input.generation === anchor.generation
      && item.request.id <= receipt.request.id && item.body?.grid_id === receipt.body.grid_id
      && item.body.time_axis?.scope_id === receipt.body.time_axis.scope_id);
    await shot('graphite-microstructure-frozen-pane-current-sides', pane,
      { frozenView: view, visualization: receipt, nativeBodies, marketEvidence,
        scope: 'Request session/generation fences the projected DTO. Native source/clock scope is not the opaque directory source ID. Raw replace/delta bodies retained, not a synthesized merged response.' });
    await navigate('Market'); await navigate('Microstructure');
    await expect(freeze).toHaveAttribute('aria-pressed', 'true');
    await expect(chart).toHaveAttribute('data-painted-view-id', view);
    await freeze.click(); await expect(freeze).toHaveAttribute('aria-pressed', 'false');
  });
  console.log('03 Capture: select the genuine D584 event while current book/tape remain at D1672; stage separately, then explicitly apply Seek.');
  await unchanged('Capture navigation and historical selection', async () => {
    await navigate('Capture & Replay');
    await shot('graphite-capture-admitted-D1672', page.getByRole('region', { name: 'Recordings', exact: true }));
    await page.getByRole('button', { name: 'Event docket', exact: true }).click();
    const docket = page.getByRole('region', { name: 'Event docket', exact: true });
    const read = docket.getByRole('button', { name: 'Read event window', exact: true });
    await expect(read).toBeEnabled();
    for (const [label, value] of [['Start delivery', '584'], ['End delivery', '584'], ['Event limit', '100']]) await docket.getByLabel(label, { exact: true }).fill(value);
    const historyOwner = await frame();
    const historyStart = serial;
    const [response] = await Promise.all([page.waitForResponse(r => fencedResponse(r, main, historyStart, 'history', record => {
      const query = new URL(record.url).searchParams;
      return query.get('session_id') === historyOwner.session_id && query.get('generation') === historyOwner.generation
        && query.get('start_delivery') === '584' && query.get('end_delivery') === '584' && query.get('limit') === '100';
    })), read.click()]);
    assert(response.ok()); const history = await response.json();
    const historyRequest = requestRecords.get(response.request());
    await expect(docket.getByTestId('event-query-status')).toHaveAttribute('data-state', 'complete');
    assert.equal(history.cursor, '1672'); assert.equal(history.generation, (await frame()).generation);
    assert.equal(history.truncated, false); assert(history.events.length > 0, 'Require genuine historical native event');
    const event = history.events[0];
    const row = docket.locator(`button[data-delivery="584"][data-event-index="${event.event_index}"]`);
    await row.focus(); await row.press('Enter');
    await expect(row).toHaveAttribute('aria-pressed', 'true');
    const envelopeDisclosure = await openDetails(docket, 'Exact event envelope');
    const envelope = docket.getByTestId('exact-event-envelope');
    await expect(envelope).toBeVisible();
    assert.deepEqual(JSON.parse(await envelope.innerText()), event);
    await shot('historical-D584-current-D1672', docket, { historyRequest, history, selectedEvent: event, currentMarket: marketEvidence });
    if (await envelopeDisclosure.getAttribute('open') !== null) await envelopeDisclosure.locator(':scope > summary').click();
    await docket.getByRole('button', { name: 'Inspect Resting', exact: true }).click();
    await expect(page.getByRole('tab', { name: 'Resting', exact: true })).toHaveAttribute('aria-selected', 'true');
    const currentMarket = await marketCut();
    assert.equal(currentMarket.anchor.replay.cursor.delivery_index, '1672');
    await shot('historical-D584-current-native-book-tape-D1672', page.getByTestId('chart-pane-heatmap'),
      { selectedEvent: event, historyRequest, history, currentMarket, meaning: 'Current native chart/book/tape are NOT reconstructed D584 historical evidence' });
    await docket.getByRole('button', { name: 'Stage delivery for seek', exact: true }).click();
    await expect(page.getByLabel('Seek delivery', { exact: true })).toHaveValue('584');
    await expect(page.getByLabel('Seek delivery', { exact: true })).toBeFocused();
    await shot('staged-D584-still-admitted-D1672', page.getByLabel('Seek delivery', { exact: true }), { staged: '584', admitted: '1672', noReplayMutation: true });
  });
  const applied = await seek('584');
  await shot('applied-seek-D584-new-generation', page.getByLabel('Seek delivery', { exact: true }), applied);
  await seek('1672');
  const closeDocket = page.getByRole('button', { name: 'Close event docket', exact: true });
  if (await closeDocket.isVisible()) await closeDocket.click();
  console.log('04 PREPARATION (native, not UI confirmation): configure one disposable 1000 USD spot run, 10 bps explicit synthetic fee, zero latency; NO ORDERS.');
  assert.equal((await paper()).run, null, 'No preexisting paper run permitted');
  const anchor = await frame();
  const setup = { session_id: main.owner, generation: anchor.generation,
    balances: [{ venue: 'coinbase', asset_id: 'USD', available: '1000',
      provenance: 'PR7 TEST ONLY synthetic allocation; not a real account or deposit' }],
    fees: [{ instrument_id: SPOT, fee_bps: '10', fee_provenance: 'PR7 TEST ONLY synthetic assumption; not observed exchange tier', fee_date: '2026-11-01', fee_asset_id: 'USD' }],
    feed_latency_ns: '0', decision_latency_ns: '0', order_latency_ns: '0', ...limits };
  const configured = await native('POST', '/api/v1/paper/configure', setup, 'EXPLICIT NATIVE PREPARATION — NOT UI confirmation; zero orders');
  assert(configured.snapshot.run?.run_id); financialBaseline = await paper();
  assert.deepEqual(financialBaseline.balances, [{ venue: 'coinbase', asset_id: 'USD', available: '1000' }]);
  assert.equal(financialBaseline.run.config.balances[0].provenance, setup.balances[0].provenance);
  assert.deepEqual(financialBaseline.orders, []); assert.deepEqual(financialBaseline.fills, []);
  await save('native-preparation.json', { setup, configured, financialBaseline, authority: manifest.preparation });
  manifest.paperBeforeInspection = await paperFingerprint('paper-before-financial-inspection');
  console.log('05 Financial handoff: inspect context and close (focus returns), then continue to Simulation; compare exact native ledger and owner.');
  await unchanged('Financial handoff with zero orders', async () => {
    await navigate('Market');
    const trigger = page.getByRole('button', { name: 'Analytical handoff from Market', exact: true });
    await trigger.click();
    const dialog = page.getByRole('dialog', { name: 'Analytical handoff', exact: true });
    await shot('financial-handoff-context-no-orders', dialog, { financialBaseline });
    await dialog.getByRole('button', { name: 'Close analytical handoff', exact: true }).click(); await expect(trigger).toBeFocused();
    await trigger.click(); await dialog.getByRole('button', { name: 'Continue to Simulation', exact: true }).click();
    await expect(page.getByRole('region', { name: 'Analytical handoff context', exact: true })).toBeVisible();
    // Paper's visible snapshot is committed only after both paper/query and
    // paper/runs finish. Do not cancel that initial load with Refresh.
    await expect(page.getByRole('region', { name: 'Active paper accounting', exact: true })
      .locator('.paper-accounting')).toBeVisible();
    const refresh = page.getByRole('button', { name: 'Refresh native state', exact: true });
    await expect(refresh).toBeEnabled();
    const refreshOwner = await frame();
    const refreshStart = serial;
    const [response] = await Promise.all([page.waitForResponse(r => fencedResponse(r, main, refreshStart, 'paper/query',
      record => record.input?.session_id === refreshOwner.session_id && record.input.generation === refreshOwner.generation
        && Object.entries(limits).every(([key, value]) => record.input[key] === value))), refresh.click()]);
    const visibleRead = await response.json(); assert(response.ok());
    assert.equal(visibleRead.session_id, refreshOwner.session_id); assert.equal(visibleRead.generation, refreshOwner.generation);
    assert.deepEqual(visibleRead.snapshot, financialBaseline);
    await shot('graphite-simulation-funded-no-orders', page.locator('.paper-accounting').first(), { visibleRead, financialBaseline });
  });
  console.log('06 Research: explicitly select the actual PR5 CLI-seeded immutable known-fee report; no report is selected by navigation.');
  await unchanged('Research report inspection', async () => {
    await navigate('Research');
    const index = page.getByRole('region', { name: 'Research attempt index', exact: true });
    await expect(index).toBeVisible();
    const id = lookup.roles.known_fee.attempt_id;
    const row = index.locator('li').filter({ hasText: id });
    const inspect = row.getByRole('button', { name: 'Inspect attempt', exact: true });
    await disclose(inspect); await expect(inspect).toBeEnabled();
    const researchOwner = await frame();
    const researchStart = serial;
    const [response] = await Promise.all([page.waitForResponse(r => fencedResponse(r, main, researchStart, 'research/query',
      record => record.input?.session_id === researchOwner.session_id && record.input.generation === researchOwner.generation
        && record.input.attempt_id === id && record.input.trial_offset === 0 && record.input.trial_limit === 12)), inspect.click()]);
    const read = await response.json(); assert(response.ok());
    assert.equal(read.session_id, main.owner); assert.equal(read.generation, (await frame()).generation);
    assert.equal(read.report.attempt_id, id);
    assert.equal(read.report.presentation.trial_offset, 0); assert.equal(read.report.presentation.trial_limit, 12);
    const expected = lookup.roles.known_fee.initial.report;
    for (const key of ['report_hash', 'source_hash', 'config_hash', 'observation_hash', 'label_hash', 'synthetic']) assert.deepEqual(read.report[key], expected[key], `Immutable report ${key}`);
    assert.deepEqual(read.report.trials, expected.trials.slice(0, 12), 'Visible native report page must match offline CLI trial rows');
    await expect(page.getByRole('button', { name: 'Refresh research', exact: true })).toBeEnabled();
    await expect(page.getByRole('region', { name: 'Selected research attempt', exact: true })).toContainText(id);
    const report = page.getByRole('region', { name: 'Selected immutable research report', exact: true });
    await expect(report).toContainText(expected.report_hash);
    await shot('graphite-research-selected-immutable-report', report, { read, cliReportHash: expected.report_hash });
  });
  console.log('07 System: explicitly Read workflow evidence, compare scope/frontiers/ledger, then return through Market without changing the owner.');
  await unchanged('System explicit read and return', async () => {
    await navigate('System');
    const system = page.getByRole('region', { name: 'System', exact: true });
    const evidence = await systemRead();
    await shot('graphite-system-explicit-workflow-read', system, evidence);
    await navigate('Market');
    await page.getByRole('tab', { name: 'Price action', exact: true }).click();
    await shot('graphite-return-market-same-owner', page.getByTestId('price-chart'), { financialBaseline });
  });
  console.log('08 Paper identity: revisit all six workspaces on the SAME owner; retain report, exact units, ledger and independent document.');
  await unchanged('Paper six-workspace return tour', async () => {
    await disclose(theme); await theme.selectOption('light-dull');
    for (const [name, slug] of [['Market', 'market'], ['Microstructure', 'microstructure'], ['Capture & Replay', 'capture'], ['Simulation', 'simulation'], ['Research', 'research'], ['System', 'system']]) {
      await navigate(name);
      const target = name === 'Market' ? page.getByTestId('price-chart')
        : name === 'Microstructure' ? page.getByTestId('chart-pane-heatmap')
        : name === 'Simulation' ? page.locator('.paper-accounting').first()
        : name === 'Research' ? page.getByRole('region', { name: 'Selected immutable research report', exact: true })
        : name === 'System' ? page.getByRole('region', { name: 'System', exact: true })
        : page.getByRole('region', { name: 'Recordings', exact: true });
      if (name === 'Market') await page.getByRole('tab', { name: 'Price action', exact: true }).click();
      if (name === 'Microstructure') await page.getByRole('tab', { name: 'Resting', exact: true }).click();
      const evidence = name === 'System' ? await systemRead() : { financialBaseline };
      await shot(`paper-${slug}-same-owner`, target, evidence);
    }
    await navigate('Market');
  });
  assert.deepEqual(await paper(), financialBaseline);
  manifest.paperAfterInspection = await paperFingerprint('paper-after-all-workspace-inspection');
  assert.deepEqual(manifest.paperAfterInspection, manifest.paperBeforeInspection, 'Navigation/read inspection changed durable paper runs, commands or archives');
  manifest.researchAfter = await researchFingerprint('research-after-all-workspace-inspection');
  assert.deepEqual(manifest.researchAfter, researchBefore, 'Read-only inspection changed logical CLI research rows');
  assert(assets.size && [...assets.values()].some(item => /\.js$/.test(new URL(item.url).pathname)), 'Actual served production JS bytes required');
  assert(![...assets.values()].some(item => /@vite|\/src\//.test(item.url)), 'Production assets required, not dev server');
  manifest.completedAt = new Date().toISOString();
} catch (error) {
  failure('journey', error);
  if (main?.page && !main.page.isClosed()) {
    try { await main.page.screenshot({ path: join(output, 'FAILURE.png'), fullPage: false }); await writeFile(join(output, 'FAILURE.html'), await main.page.content(), { flag: 'wx', mode: 0o600 }); }
    catch (captureError) { failure('failure-capture', captureError); }
  }
} finally {
  // Drain already-sent CREATEs BEFORE closing. Only their decoded IDs authorize cleanup.
  try { await drain(); } catch (error) { failure('pre-close-drain', error); }
  disposing = true;
  // Retire one document completely before initiating the next one's pagehide.
  for (const doc of documents) {
    const video = doc.page?.video();
    const survivors = [];
    try {
      for (const other of documents.filter(other => other !== doc && other.lifecycle === 'active' && owned.has(other.owner))) {
        const before = identity(await frame(other));
        if (other === independent && independentBaseline) assert.deepEqual(before, independentBaseline);
        survivors.push({ document: other, before });
      }
      const anchor = owned.has(doc.owner) ? identity(await frame(doc)) : null;
      doc.closing = lifecycle(doc, 'begin-owned-pagehide', { anchor });
      doc.lifecycle = 'closing';
      if (doc.page && !doc.page.isClosed()) await doc.page.goto('about:blank', { waitUntil: 'load' });
      lifecycle(doc, 'pagehide-navigation-complete');
      await drain(doc);
      const beforeRelease = await native('GET', '/api/v1/sessions', undefined, `Registry after ${doc.label} pagehide`);
      lifecycle(doc, 'registry-after-pagehide', { registry: beforeRelease });
      if (owned.has(doc.owner) && beforeRelease.sessions.some(row => row.id === doc.owner)) {
        await native('DELETE', `/api/v1/sessions/${doc.owner}`, undefined, 'Explicit cleanup of this decoded owner only');
      }
    } catch (error) { failure('owned-document-retirement', error); }
    try { await doc.context.close(); } catch (error) { failure('context-close', error); }
    try {
      await drain(doc);
      const registry = await native('GET', '/api/v1/sessions', undefined, `Confirm ${doc.label} release before next document`);
      assert(!registry.sessions.some(row => row.id === doc.owner), 'Closing document owner remains');
      for (const survivor of survivors) {
        const after = identity(await frame(survivor.document));
        assert.deepEqual(after, survivor.before, 'Closing one document changed a surviving owner/paused cursor');
        lifecycle(doc, 'surviving-owner-unchanged', { survivingDocument: survivor.document.label, before: survivor.before, after });
      }
      const released = lifecycle(doc, 'owned-release-confirmed', { registry });
      for (const adverse of cleanupRefusals.filter(item => item.document === doc.label)) {
        const proof = releaseReceipts.find(item => item.request.endpoint === `sessions/${doc.owner}`
          && item.request.method === 'DELETE' && item.status === 200 && item.body?.closed === true
          && item.request.startedMonoMs >= adverse.closing.monoMs
          && item.request.startedMonoMs <= adverse.receipt.responseObserved.monoMs
          && item.completedMonoMs >= adverse.receipt.request.startedMonoMs
          && (item.request.document === doc.label || item.request.transport === 'collector'));
        assert(proof, 'Adverse read refusal lacks a successfully decoded exact owner DELETE overlapping this close');
        adverse.outcome = 'qualified-adverse-read-refusal-during-proved-owned-release';
        adverse.releaseProof = proof; adverse.releaseObservation = released;
        log('adverse.jsonl', adverse);
      }
      doc.lifecycle = 'closed';
      manifest.cleanup.push({ document: doc.label, owner: doc.owner, closing: doc.closing, released });
    } catch (error) { failure('owned-release-proof', error); }
    if (video) {
      try {
        const path = await video.path(); await chmod(path, 0o600);
        manifest.videos.push({ document: doc.label, startedAt: doc.videoStartedAt, path: relative(output, path),
          sha256: hash(await readFile(path)), provenance: 'Raw Playwright recordVideo, no synthesized frames; timestamps approximate page creation, not frame-exact video indexing' });
      } catch (error) { failure('video-finalization', error); }
    }
  }
  try { await drain(); } catch (error) { failure('post-close-drain', error); }
  if (api) {
    try {
      const before = await native('GET', '/api/v1/sessions');
      for (const id of owned) {
        const observed = before.sessions.some(row => row.id === id);
        if (observed) await native('DELETE', `/api/v1/sessions/${id}`, undefined, 'Cleanup decoded owned session only');
        manifest.cleanup.push({ id, observedBeforeDelete: observed });
      }
      const after = await native('GET', '/api/v1/sessions');
      manifest.cleanupRegistry = { before, after, retainedUnknown: after.sessions.filter(row => !owned.has(row.id)) };
      assert(!after.sessions.some(row => owned.has(row.id)), 'Owned session remains');
      assert.equal(after.sessions.length, 0, 'Unknown owners retained, never blanket-deleted');
    } catch (error) { failure('owned-cleanup', error); }
    await api.dispose().catch(error => failure('api-dispose', error));
  }
  await browser?.close().catch(error => failure('browser-close', error));
  await writes;
  manifest.cleanupAdverseReads = cleanupRefusals;
  if (cleanupRefusals.some(item => item.outcome === 'unqualified-adverse-read-refusal')) {
    manifest.failures.push({ kind: 'unqualified-cleanup-refusal', error: 'Missing exact release proof; refusal remains adverse and unqualified' });
  }
  if (ioError) manifest.failures.push({ kind: 'receipt-write', error: String(ioError) });
  manifest.assets = [...assets.values()]; manifest.servedAssetSetSha256 = assetKey();
  manifest.cleanupPolicy = 'Only decoded CREATE owners deleted; only collector contexts/browser closed. Native server, research DB, paper run, private receipts and all negative artifacts retained. No files deleted; no rerun into existing output/state.';
  manifest.finishedAt = new Date().toISOString();
  manifest.status = manifest.failures.length ? 'failed' : cleanupRefusals.length ? 'complete-with-adverse-cleanup' : 'complete';
  await persist();
  console.log(`${manifest.status.toUpperCase()}: ${join(output, 'manifest.json')} (PRIVATE; native server and state retained)`);
  if (manifest.failures.length) process.exitCode = 1;
}
