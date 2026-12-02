#!/usr/bin/env node
/** Private, fail-closed evidence collector for pr6_controlled_feed.py only.
 * node tools/capture_pr6_channels.mjs --state-dir "$PRIVATE_ROOT/new-state" --output "$PRIVATE_ROOT/new-evidence" --port 8019
 * No server/build/install, response substitution, browser-state injection or broad cleanup.
 */
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { appendFile, chmod, mkdir, readFile, realpath, rename, stat, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, expect, request: httpRequest } = require('@playwright/test');
const args = new Map();
for (let i = 2; i < process.argv.length; i += 2) {
  const key = process.argv[i];
  assert(['--state-dir', '--output', '--port'].includes(key) && process.argv[i + 1] && !args.has(key),
    'Usage: node tools/capture_pr6_channels.mjs --state-dir EXISTING_PRIVATE_STATE --output NEW_PRIVATE_OUTPUT --port NUMBER');
  args.set(key, process.argv[i + 1]);
}
assert.equal(args.size, 3, 'All three explicit flags are required');
assert(/^\d+$/.test(args.get('--port')), 'Port must be numeric');
const port = Number(args.get('--port'));
assert(port >= 1 && port <= 65535);
const base = `http://127.0.0.1:${port}`;
const state = resolve(args.get('--state-dir'));
const output = resolve(args.get('--output'));
function outside(path) {
  const difference = relative(root, path);
  return isAbsolute(difference) || difference === '..' || difference.startsWith('../');
}
assert(outside(state) && outside(output), 'State and evidence must be outside checkout');
assert.equal(await realpath(state), state, 'Canonical existing state required');
assert.equal(await realpath(dirname(output)), dirname(output), 'Canonical existing output parent required');
assert.equal((await stat(state)).mode & 0o077, 0, 'State must be private');
const qualification = JSON.parse(await readFile(join(state, 'qualification.json'), 'utf8'));
assert.equal(qualification.origin, base);
assert.equal(qualification.state_dir, state);
assert.equal(qualification.label, 'Synthetic controlled live-schema · qualification only · no venues');
const control = join(state, 'control');
assert.equal(qualification.control_dir, control);
assert.equal(await realpath(control), control);
await mkdir(output, { mode: 0o700 });
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const manifest = { schema: 1, status: 'running', startedAt: new Date().toISOString(), base,
  qualification, collectorSHA256: sha(await readFile(fileURLToPath(import.meta.url))),
  privacy: 'PRIVATE originals: source/owner/clock IDs, paths, DTOs, DOM and screenshots. Manual review/redaction required before publication.',
  limits: 'Controlled synthetic live-schema inputs; native producer/HTTP/WS/DOM evidence. No venue, performance percentile, OS sandbox, recovery or release-acceptance claim.',
  owners: [], captures: [], commands: [], disposal: [], expectedAdverse: [], failures: [] };
const save = (name, value) => writeFile(join(output, name), `${JSON.stringify(value, null, 2)}\n`, { mode: 0o600 });
const persist = () => save('manifest.json', manifest);
let journalWrites = Promise.resolve();
let journalError;
const journal = (name, value) => {
  journalWrites = journalWrites.then(() => appendFile(join(output, name), `${JSON.stringify(value)}\n`, { mode: 0o600 }))
    .catch(error => { journalError ??= error; });
};
const pending = new Set();
const owned = new Set();
const documents = [];
const requestRecords = new WeakMap();
const overflowDetail = 'analytical_queue_overflow: reselect to establish fresh history';
let browser;
let api;
let commandIndex = 0;
let disposing = false;
const endpoint = url => new URL(url).pathname.replace(/^\/api\/v1\//, '');
const readOnly = new Set(['market-data', 'ladder', 'context', 'alerts/query', 'alerts/evidence',
  'candles', 'positioning', 'visualization', 'visualization/ack']);
const chartReads = new Set(['candles', 'positioning', 'visualization', 'visualization/ack']);
const fail = error => {
  const text = String(error?.stack || error);
  manifest.failures.push(text);
  journal('failures.jsonl', { at: new Date().toISOString(), text });
};
async function drain() {
  await Promise.all([...pending]);
  await journalWrites;
  if (journalError) throw journalError;
  assert.equal(manifest.failures.length, 0, 'Collector observed a failed boundary; inspect private receipts');
}
async function get(path) {
  assert(path.startsWith('/api/v1/'));
  const response = await api.get(`${base}${path}`, { maxRedirects: 0, maxRetries: 0, timeout: 10000 });
  const text = await response.text();
  journal('http.jsonl', { method: 'GET', path, status: response.status(), text, at: new Date().toISOString() });
  assert(response.ok(), `${path}: HTTP ${response.status()}`);
  return JSON.parse(text);
}
async function command(operation, fields = {}) {
  const id = `${String(++commandIndex).padStart(3, '0')}-${randomUUID()}`;
  const request = { operation, ...fields };
  const temporary = join(control, `${id}.partial`);
  await writeFile(temporary, `${JSON.stringify(request)}\n`, { mode: 0o600, flag: 'wx' });
  await rename(temporary, join(control, `${id}.request.json`));
  const deadline = Date.now() + 30000;
  let receipt;
  while (!receipt) {
    try { receipt = JSON.parse(await readFile(join(control, `${id}.response.json`), 'utf8')); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
    assert(Date.now() < deadline, `Private ${operation} coordination did not settle; never retry mutation`);
    if (!receipt) await delay(50);
  }
  await save(`${id}.json`, receipt);
  manifest.commands.push({ id, operation, receipt: `${id}.json` });
  assert.equal(receipt.ok, true, receipt.error);
  return receipt.result;
}
const registry = value => [...value].sort((a, b) => a.stream_id.localeCompare(b.stream_id));
const identity = frame => ({ session_id: frame.session_id, generation: frame.generation,
  source: frame.source, selection: frame.selection, status: frame.status });
async function native(doc, producer) {
  const frame = await get(`/api/v1/sessions/${doc.owner}`);
  assert.equal(frame.source.id, 'live');
  assert.equal(frame.source.synthetic, true);
  assert.equal(frame.source.label, qualification.label);
  assert.deepEqual(registry(frame.telemetry.ingestion), registry(producer), 'GET does not match native producer population');
  await expect.poll(() => JSON.stringify(registry(doc.latest?.telemetry.ingestion || [])), { timeout: 10000 })
    .toBe(JSON.stringify(registry(producer)));
  assert.equal(doc.latest.session_id, doc.owner);
  assert.equal(doc.latest.generation, frame.generation);
  return frame;
}
async function destination(doc, name) {
  doc.system = false;
  await doc.page.getByRole('navigation', { name: 'Task navigation', exact: true })
    .getByRole('button', { name, exact: true }).click();
  if (name === 'System') {
    await expect(doc.page.getByTestId('system-scope')).toBeVisible();
    doc.system = true;
  }
}
async function section(doc, name) {
  await doc.page.getByRole('navigation', { name: 'System sections', exact: true })
    .getByRole('button', { name, exact: true }).click();
}
async function action(doc, path, invoke) {
  assert(!doc.planned);
  doc.planned = path;
  const [response] = await Promise.all([
    doc.page.waitForResponse(reply => endpoint(reply.url()) === path && reply.request().method() === 'POST'),
    Promise.resolve().then(invoke),
  ]);
  const body = await response.json();
  assert(response.ok(), `${path}: HTTP ${response.status()} ${JSON.stringify(body)}`);
  assert.equal(doc.planned, null, 'One-shot authorization was not consumed');
  await drain();
  return body;
}
async function openDocument(name) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1,
    serviceWorkers: 'block', locale: 'en-US', timezoneId: 'UTC', reducedMotion: 'reduce' });
  const doc = { name, context, page: null, owner: null, latest: null, frames: new Map(), planned: 'sessions',
    system: false, marketRequests: new Set(), loss: null };
  documents.push(doc);
  await context.routeWebSocket('**/*', socket => {
    const url = new URL(socket.url());
    if (url.origin !== `ws://127.0.0.1:${port}` || url.pathname !== '/api/v1/stream') {
      fail(`Denied WebSocket ${socket.url()}`);
      socket.close();
    } else socket.connectToServer();
  });
  await context.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = endpoint(request.url());
    let allowed = url.origin === base;
    const method = request.method();
    if (url.pathname.startsWith('/api/v1/') && ['GET', 'HEAD'].includes(method)) {
      allowed &&= ['sources', 'instruments', 'sessions', 'recordings'].includes(path)
        || path.startsWith('sessions/') && owned.has(path.slice(9));
    }
    if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
      allowed &&= method === 'DELETE' && path.startsWith('sessions/') && owned.has(path.slice(9))
        || method === 'POST' && (readOnly.has(path) || doc.planned === path);
    }
    if (method === 'POST' && path === 'sessions') {
      const body = request.postDataJSON();
      allowed &&= body.mode === 'live' && body.source_id === 'live';
    }
    // Live paper/query can advance accounting. No financial/ledger request is
    // authorized even when a UI calls it a read; report any attempted crossing.
    if (/^(?:paper|journal|research)\//.test(path) || ['costs', 'proposal-risk'].includes(path)) allowed = false;
    if (method === 'POST' && path === 'candles') {
      // Never ask native ticker history to contact a venue, including startup.
      // A real denied request stays denied; do not replace its response.
      if (request.postDataJSON().source !== 'session_trades') {
        journal('http.jsonl', { kind: 'denied-external-ticker', document: name, body: request.postDataJSON() });
        await route.abort('blockedbyclient');
        return;
      }
    }
    if (doc.system && chartReads.has(path)) allowed = false;
    if (!allowed) { fail(`Denied ${method} ${request.url()} (System=${doc.system})`); await route.abort('blockedbyclient'); return; }
    if (method === 'POST' && !readOnly.has(path)) doc.planned = null;
    await route.continue();
  });
  context.on('request', request => {
    if (!new URL(request.url()).pathname.startsWith('/api/v1/')) return;
    const record = { document: name, at: new Date().toISOString(), monotonicMs: performance.now(),
      method: request.method(), url: request.url(), body: request.postData() };
    requestRecords.set(request, record);
    if (endpoint(request.url()) === 'market-data') doc.marketRequests.add(request);
    journal('http.jsonl', { kind: 'request-start', ...record });
  });
  context.on('response', response => {
    if (!new URL(response.url()).pathname.startsWith('/api/v1/')) return;
    const path = endpoint(response.url());
    const receivedMs = performance.now();
    const receivedAt = new Date().toISOString();
    const request = response.request();
    const requestRecord = requestRecords.get(request);
    doc.marketRequests.delete(request);
    journal('http.jsonl', { kind: 'headers', document: name, at: new Date().toISOString(), url: response.url(), status: response.status() });
    const task = (async () => {
      const text = [204, 304].includes(response.status()) ? '' : await response.text();
      const body = text ? JSON.parse(text) : null;
      if (path === 'sessions' && response.request().method() === 'POST' && response.ok()) {
        assert(body?.session_id && !doc.owner, 'Unexpected replacement owner');
        doc.owner = body.session_id;
        owned.add(doc.owner);
        manifest.owners.push({ document: name, id: doc.owner, decodedAt: new Date().toISOString() });
      }
      journal('http.jsonl', { kind: 'decoded-body', document: name, url: response.url(),
        status: response.status(), body, at: new Date().toISOString() });
      if (response.status() >= 400 && !(disposing && response.status() === 404)) {
        const loss = doc.loss;
        const input = request.method() === 'POST' ? request.postDataJSON() : null;
        // A refusal may arrive while the controlled command is still proving its
        // outcome. Only this exact candidate waits for that proof; other errors
        // fail immediately. No refusal is required, no response is substituted.
        const candidate = loss && owned.has(doc.owner) && doc.owner === loss.owner
          && path === 'market-data' && response.status() === 503
          && input?.session_id === loss.owner && input.generation === loss.generation
          && body && Object.keys(body).length === 1 && body.detail === overflowDetail
          && requestRecord && receivedMs >= loss.startedMs
          && (loss.closedMs === null || receivedMs <= loss.closedMs)
          && (requestRecord.monotonicMs >= loss.startedMs || loss.inflight.has(request));
        if (candidate && await loss.proof) {
          const adverse = { kind: 'expected-adverse', document: name, request: requestRecord,
            receivedAt, status: response.status(), body, session_id: loss.owner,
            generation: loss.generation, phaseStartedAt: loss.startedAt,
            provenAt: loss.provenAt, proofReceipt: loss.proofReceipt,
            requestAlreadyInFlightAtTrigger: loss.inflight.has(request) };
          manifest.expectedAdverse.push(adverse);
          journal('http.jsonl', adverse);
        } else fail(`HTTP ${response.status()} ${response.url()}`);
      }
    })().catch(error => {
      journal('http.jsonl', { kind: 'body-error', document: name, url: response.url(), error: String(error) });
      if (!disposing) fail(error);
    });
    pending.add(task);
    void task.then(() => pending.delete(task), error => { pending.delete(task); fail(error); });
  });
  context.on('requestfailed', request => doc.marketRequests.delete(request));
  doc.page = await context.newPage();
  doc.page.setDefaultTimeout(15000);
  doc.page.on('pageerror', fail);
  doc.page.on('websocket', socket => socket.on('framereceived', event => {
    try {
      const frame = JSON.parse(event.payload.toString());
      if (frame.type !== 'frame') return;
      if (doc.loss && (frame.session_id !== doc.loss.owner || frame.generation !== doc.loss.generation)) {
        doc.loss.closedMs ??= performance.now();
      }
      doc.latest = frame;
      doc.frames.set(frame.frame_id, frame);
      journal('frames.jsonl', { document: name, receivedAt: new Date().toISOString(), frame });
    } catch (error) { fail(error); }
  }));
  const [created] = await Promise.all([
    doc.page.waitForResponse(reply => endpoint(reply.url()) === 'sessions' && reply.request().method() === 'POST'),
    doc.page.goto(`${base}/?source=live`, { waitUntil: 'domcontentloaded' }),
  ]);
  const frame = await created.json();
  await drain();
  assert.equal(doc.owner, frame.session_id);
  assert.equal(frame.source.synthetic, true);
  await expect.poll(() => doc.latest?.session_id).toBe(doc.owner);
  return doc;
}
async function inspectChannel(doc, row) {
  await section(doc, 'Channels');
  const button = doc.page.getByTestId('system-registry').locator(`button[data-stream-id="${row.stream_id}"]`);
  await expect(button).toHaveCount(1);
  await button.click();
  const detail = doc.page.getByRole('region', { name: 'Channel evidence', exact: true });
  await expect(detail).toBeVisible();
  const facts = detail.getByTestId('channel-native-facts');
  for (const field of ['stream_id', 'reference_count', 'lifecycle', 'connection_epoch', 'queue_depth',
    'queue_bytes', 'capture_complete', 'processed_frames', 'queue_highwater_count', 'queue_highwater_bytes']) {
    await expect(facts.locator(`[data-field="${field}"]`)).toHaveText(String(row[field]));
  }
  assert.deepEqual(JSON.parse(await facts.locator('[data-field="key"]').innerText()), row.key);
  if (row.last_processing) {
    const stamps = detail.getByTestId('channel-processing-stamps');
    const exact = detail.locator('summary').filter({ hasText: /^Exact native processing stamps$/ });
    if (await exact.locator('..').getAttribute('open') === null) await exact.click();
    for (const [field, value] of Object.entries(row.last_processing)) {
      await expect(stamps.locator(`[data-field="${field}"]`)).toHaveText(String(value));
    }
    const table = detail.getByRole('table', { name: 'Latest processing observation', exact: true });
    await expect(table).toBeVisible();
    const fields = ['receive_mono_ns', 'queue_exit_mono_ns', 'decode_start_mono_ns', 'decode_end_mono_ns',
      'validation_end_mono_ns', 'normalized_mono_ns', 'publish_mono_ns'];
    const values = fields.map(field => BigInt(row.last_processing[field]));
    await expect(table.locator('tbody tr')).toHaveCount(values.length);
    for (let index = 0; index < values.length; index++) {
      const stage = table.locator(`tr[data-stage-field="${fields[index]}"]`);
      await expect(stage.locator('[data-column="duration"]'))
        .toHaveText((values[index] - (values[index - 1] ?? values[0])).toString());
      await expect(detail.locator(`details [data-stage-field="${fields[index]}"] [data-column="elapsed"]`))
        .toHaveText((values[index] - values[0]).toString());
    }
    await exact.click();
    assert.equal(await exact.locator('..').getAttribute('open'), null, 'Exact stamp disclosure must reclose');
    journal('channel-inspection.jsonl', { document: doc.name, viewport: doc.page.viewportSize(),
      stream_id: row.stream_id, processing: row.last_processing, exactDisclosureOpenedAndReclosed: true });
  } else {
    await expect(detail.getByRole('table', { name: 'Latest processing observation', exact: true })).toHaveCount(0);
    assert.equal(row.processed_frames, '0', 'Unavailable scenario must be actual unprocessed source');
  }
  return detail.getByRole('region', { name: 'Raw frame processing', exact: true });
}
async function captureAffiliation(doc, captureId, owner) {
  await section(doc, 'Overview');
  const [response] = await Promise.all([
    doc.page.waitForResponse(reply => endpoint(reply.url()) === 'recordings' && reply.request().method() === 'GET'),
    doc.page.getByRole('button', { name: 'Read workflow evidence', exact: true }).click(),
  ]);
  assert(response.ok());
  const directory = await response.json();
  const row = directory.recordings.find(item => item.id === captureId);
  assert(row, 'Exact capture must exist in the independent native directory read');
  assert.equal(row.session_id, owner);
  const rows = doc.page.getByTestId('system-capture').locator('.system-capture-evidence');
  if (owner === doc.owner) {
    await expect(rows).toHaveCount(1);
    await expect(rows).toHaveAttribute('data-recording-id', captureId);
    await expect(rows).toHaveAttribute('data-relation', 'owner');
    await expect(rows.locator(':scope > strong')).toHaveText(`${row.status} · owned at read`);
  } else {
    await expect(doc.page.getByTestId('system-capture')).toContainText('No capture matched this inspection scope.');
    await expect(rows).toHaveCount(0);
  }
  journal('capture-affiliation.jsonl', { document: doc.name, session_id: doc.owner,
    generation: doc.latest.generation, captureId, directory, expectedOwner: owner,
    attributedRows: owner === doc.owner ? 1 : 0 });
}

async function timingShot(doc, name, producer) {
  await section(doc, 'Timing');
  await expect(doc.page.getByTestId('system-delivery')).toHaveCount(0);
  await expect(doc.page.getByRole('region', { name: 'Timing evidence scope', exact: true }))
    .toContainText('Replay cursor unavailable for this source.');
  await shot(doc, name, producer,
    doc.page.getByRole('region', { name: 'Frame presentation timing', exact: true }));
}
async function shot(doc, name, producer, focus) {
  const stem = `${String(manifest.captures.length + 1).padStart(2, '0')}-${name}`;
  const attempt = { name, document: doc.name, viewport: doc.page.viewportSize(), startedAt: new Date().toISOString() };
  const entry = { name, evidence: `${stem}-attempt.json`, status: 'attempting' };
  manifest.attempts ??= [];
  manifest.attempts.push(entry);
  try {
    await captureShot(doc, name, producer, focus, attempt);
    entry.status = 'captured';
    await save(entry.evidence, attempt);
    await persist();
  } catch (error) {
    entry.status = 'failed';
    attempt.error = String(error?.stack || error);
    // Preserve the actual adverse viewport, without scrolling again, masking,
    // changing CSS/state, retrying the scene, or blessing failed geometry.
    try {
      attempt.adverseGeometry = await doc.page.evaluate(() => ({
        width: innerWidth, height: innerHeight, scrollX, scrollY, devicePixelRatio,
        scrollingElement: document.scrollingElement?.tagName,
        visualViewport: visualViewport ? { offsetLeft: visualViewport.offsetLeft, offsetTop: visualViewport.offsetTop,
          width: visualViewport.width, height: visualViewport.height, scale: visualViewport.scale } : null,
        horizontalOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
      }));
      attempt.adverseFocus = await focus.evaluate(node => node.getBoundingClientRect().toJSON());
    } catch (geometryError) { attempt.geometryError = String(geometryError); }
    try {
      const image = await doc.page.screenshot({ path: join(output, `${stem}-adverse.png`), fullPage: false });
      await chmod(join(output, `${stem}-adverse.png`), 0o600);
      attempt.adverseImage = { path: `${stem}-adverse.png`, sha256: sha(image) };
    } catch (screenshotError) { attempt.screenshotError = String(screenshotError); }
    await save(entry.evidence, attempt);
    await persist();
    throw error;
  }
}

async function captureShot(doc, name, producer, focus, attempt) {
  const before = await native(doc, producer);
  attempt.before = before;
  let frameId = doc.latest.frame_id;
  if (doc.system) {
    const scope = doc.page.getByTestId('system-scope');
    await expect(scope).toHaveAttribute('data-session-id', doc.owner);
    await expect(scope).toHaveAttribute('data-generation', before.generation);
    await expect(scope).toHaveAttribute('data-source-id', 'live');
    await expect(scope).toHaveAttribute('data-primary-id', before.selection.instrument_id);
    frameId = await scope.getAttribute('data-frame-id');
  }
  const painted = doc.frames.get(frameId);
  assert(painted, 'Evidence frame must have an actual WS receipt');
  assert.deepEqual(registry(painted.telemetry.ingestion), registry(producer));
  attempt.scopeFrameId = frameId;
  attempt.painted = painted;
  // Native scrolling only: align the compact processing/timing region's top,
  // never center a tall channel detail and accidentally show only its tail.
  await doc.page.evaluate(() => document.fonts.ready);
  await focus.evaluate(node => node.scrollIntoView({ block: 'start', inline: 'nearest', behavior: 'instant' }));
  const waterfall = focus.getByRole('table', { name: 'Latest processing observation', exact: true });
  let waterfallGeometry = null;
  if (await waterfall.count()) {
    waterfallGeometry = await waterfall.evaluate(table => {
      const box = element => {
        const rect = element.getBoundingClientRect();
        const viewport = window.visualViewport;
        const clip = { left: viewport?.offsetLeft ?? 0, top: viewport?.offsetTop ?? 0,
          right: (viewport?.offsetLeft ?? 0) + (viewport?.width ?? innerWidth),
          bottom: (viewport?.offsetTop ?? 0) + (viewport?.height ?? innerHeight) };
        for (let ancestor = element.parentElement; ancestor; ancestor = ancestor.parentElement) {
          // Root scrolling is already represented by the viewport clip. Its
          // bounding rect moves by -scrollY; adding clientHeight would clip twice.
          if (ancestor === document.scrollingElement || ancestor === document.documentElement) continue;
          const style = getComputedStyle(ancestor);
          const bounds = ancestor.getBoundingClientRect();
          if (/auto|scroll|hidden|clip/.test(style.overflowX)) {
            clip.left = Math.max(clip.left, bounds.left + ancestor.clientLeft);
            clip.right = Math.min(clip.right, bounds.left + ancestor.clientLeft + ancestor.clientWidth);
          }
          if (/auto|scroll|hidden|clip/.test(style.overflowY)) {
            clip.top = Math.max(clip.top, bounds.top + ancestor.clientTop);
            clip.bottom = Math.min(clip.bottom, bounds.top + ancestor.clientTop + ancestor.clientHeight);
          }
        }
        const insetX = Math.min(2, rect.width / 4);
        const insetY = Math.min(2, rect.height / 4);
        const points = [[rect.left + rect.width / 2, rect.top + rect.height / 2],
          [rect.left + insetX, rect.top + insetY], [rect.right - insetX, rect.top + insetY],
          [rect.left + insetX, rect.bottom - insetY], [rect.right - insetX, rect.bottom - insetY]];
        const hitTests = points.map(([x, y]) => {
          const hit = document.elementFromPoint(x, y);
          return { x, y, hitTag: hit?.tagName ?? null, withinTarget: hit !== null && element.contains(hit) };
        });
        return { x: rect.x, y: rect.y, width: rect.width, height: rect.height, hitTests,
          clip, visibleInViewport: rect.width > 0 && rect.height > 0
            && rect.left >= clip.left - 1 && rect.top >= clip.top - 1
            && rect.right <= clip.right + 1 && rect.bottom <= clip.bottom + 1 };
      };
      const ancestors = [];
      for (let node = table.parentElement; node; node = node.parentElement) {
        ancestors.push({ tag: node.tagName, className: node.className,
          scrollLeft: node.scrollLeft, scrollWidth: node.scrollWidth, clientWidth: node.clientWidth });
      }
      return { table: box(table), headers: [...table.querySelectorAll('thead th')].map(node => ({ text: node.textContent, ...box(node) })),
        stages: [...table.querySelectorAll('tbody tr')].map(row => ({
          stage: row.getAttribute('data-stage-field'),
          label: box(row.querySelector('th[scope="row"]')),
          duration: box(row.querySelector('[data-column="duration"]')),
          bar: box(row.querySelector('[data-column="bar"]')),
        })), ancestors };
    });
    attempt.waterfallGeometry = waterfallGeometry;
    assert(waterfallGeometry.table.visibleInViewport, 'Entire compact waterfall must fit the viewport');
    assert(waterfallGeometry.headers.every(header => header.visibleInViewport), 'All compact column headings must be visible together');
    assert(waterfallGeometry.stages.every(stage => stage.label.visibleInViewport
      && stage.duration.visibleInViewport && stage.bar.visibleInViewport), 'Every stage/duration/bar must be visible together');
    assert(waterfallGeometry.headers.every(header => header.hitTests.every(hit => hit.withinTarget))
      && waterfallGeometry.stages.every(stage => [stage.label, stage.duration, stage.bar]
        .every(cell => cell.hitTests.every(hit => hit.withinTarget))),
    'Waterfall headings and stage/duration/bar cells must not be covered by other elements');
    assert(waterfallGeometry.ancestors.every(node => node.scrollLeft === 0 && node.scrollWidth <= node.clientWidth + 1),
      'Waterfall must not require horizontal scrolling or page overflow');
  }
  let timingReceipt = null;
  if (await focus.getAttribute('aria-label') === 'Frame presentation timing') {
    timingReceipt = await doc.page.evaluate(() => ({
      frame_id: document.querySelector('[data-testid="system-scope"]').getAttribute('data-frame-id'),
      paintMs: document.querySelector('[data-testid="system-frame-paint"]').getAttribute('data-ms'),
      ackMs: document.querySelector('[data-testid="system-frame-ack"]').getAttribute('data-ms'),
    }));
    attempt.timingReceipt = timingReceipt;
    const timingFrame = doc.frames.get(timingReceipt.frame_id);
    assert(timingFrame, 'Timing DOM must bind to an actual WS frame');
    assert.notEqual(timingReceipt.paintMs, null, 'Timing scene requires an actual browser paint sample');
    assert.notEqual(timingReceipt.ackMs, null, 'Timing scene requires an actual native ACK sample');
    assert.equal(timingReceipt.paintMs, String(timingFrame.telemetry.browser_receive_to_paint_ms));
    assert.equal(timingReceipt.ackMs, String(timingFrame.telemetry.publish_to_ack_upper_bound_ms));
    timingReceipt.nativeFrame = timingFrame;
  }
  const path = `${String(manifest.captures.length + 1).padStart(2, '0')}-${name}`;
  const image = await doc.page.screenshot({ path: join(output, `${path}.png`), fullPage: false });
  await chmod(join(output, `${path}.png`), 0o600);
  const crop = await focus.screenshot({ path: join(output, `${path}-detail.png`) });
  await chmod(join(output, `${path}-detail.png`), 0o600);
  const after = await native(doc, producer);
  assert.deepEqual(identity(after), identity(before), 'Owner/source/selection/status changed during screenshot');
  const visibleText = await doc.page.locator('body').innerText();
  const geometry = await doc.page.evaluate(() => ({ width: innerWidth, height: innerHeight,
    horizontalOverflow: document.documentElement.scrollWidth > innerWidth,
    devicePixelRatio, scrollX, scrollY }));
  attempt.geometry = geometry;
  await writeFile(join(output, `${path}.html`), await doc.page.content(), { mode: 0o600, flag: 'wx' });
  await save(`${path}.json`, { name, document: doc.name, before, after, producer, painted,
    scopeFrameId: frameId, visibleText, focusedText: await focus.innerText(), geometry, waterfallGeometry, timingReceipt,
    screenshot: `${path}.png`, sha256: sha(image), detail: `${path}-detail.png`, detailSHA256: sha(crop),
    privacy: 'Private unredacted originals; no automatic publication. Separate observations, not atomic paint.' });
  manifest.captures.push({ name, evidence: `${path}.json`, image: `${path}.png`, detail: `${path}-detail.png` });
  await persist();
}

try {
  api = await httpRequest.newContext({ baseURL: base });
  assert.deepEqual((await get('/api/v1/sessions')).sessions, [], 'Dedicated server must start owner-free');
  const sources = await get('/api/v1/sources');
  assert.equal(sources.preferred_source_id, 'live');
  const live = sources.sources.find(source => source.id === 'live');
  assert(live?.synthetic && live.status === 'ready' && live.label === qualification.label);
  browser = await chromium.launch({ headless: true, args: ['--disable-background-networking',
    '--disable-component-update', '--disable-sync', '--no-proxy-server',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'] });
  const a = await openDocument('desktop-A');
  const b = await openDocument('desktop-B');
  assert.notEqual(a.owner, b.owner);
  const eth = qualification.instruments.find(item => item.base.ticker === 'ETH');
  const watchlist = b.page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ });
  if (await watchlist.locator('..').getAttribute('open') === null) await watchlist.click();
  await b.page.getByLabel('Search instruments', { exact: true }).fill('ETH');
  await action(b, 'subscriptions', () => b.page.getByTitle(eth.instrument_id, { exact: true }).click());
  await destination(a, 'System');
  await destination(b, 'System');
  const populated = await command('populate');
  assert.equal(populated.frames.length, 2);
  const producer = populated.producer;
  const btc = qualification.instruments.find(item => item.base.ticker === 'BTC');
  const row = (instrument, channel) => {
    const matches = producer.filter(item => item.key.instrument_id === instrument.instrument_id && item.key.channel === channel);
    assert.equal(matches.length, 1, `Exact ${channel} population absent`);
    return matches[0];
  };
  assert.equal(producer.length, 8, 'Expected BTC/ETH book/trades/reference/context keys, no extra streams');
  assert.equal(row(btc, 'book').reference_count, '1');
  assert.equal(row(btc, 'trades').reference_count, '1');
  assert.equal(row(btc, 'reference').reference_count, '2');
  assert.equal(row(btc, 'book').processed_frames, '8');
  assert.equal(row(btc, 'trades').processed_frames, '3');
  assert.equal(row(btc, 'reference').processed_frames, '2');
  assert.equal(row(btc, 'context').last_processing, null);
  await native(a, producer);
  await native(b, producer);
  for (const channel of ['book', 'trades']) {
    await shot(a, `desktop-${channel}-pipeline`, producer, await inspectChannel(a, row(btc, channel)));
  }
  await shot(b, 'desktop-independent-owner-ETH', producer, await inspectChannel(b, row(eth, 'book')));
  await a.page.setViewportSize({ width: 390, height: 844 });
  for (const channel of ['book', 'trades', 'reference']) {
    await shot(a, `phone-${channel}-pipeline`, producer, await inspectChannel(a, row(btc, channel)));
  }
  await shot(a, 'phone-unavailable-context', producer, await inspectChannel(a, row(btc, 'context')));
  await a.page.setViewportSize({ width: 2560, height: 1440 });
  await shot(a, 'wide-book-pipeline', producer, await inspectChannel(a, row(btc, 'book')));
  await timingShot(a, 'wide-native-timing', producer);
  await a.page.setViewportSize({ width: 1440, height: 1000 });
  await timingShot(a, 'desktop-native-timing', producer);
  await destination(a, 'Capture & Replay');
  const started = await action(a, 'recordings/start', () => a.page.getByRole('button', { name: 'Record selected instrument', exact: true }).click());
  assert(started.recording_id);
  await captureAffiliation(b, started.recording_id, a.owner);
  const activePopulation = await command('sample');
  await shot(b, 'desktop-foreign-capture-not-attributed', activePopulation.producer, b.page.getByTestId('system-capture'));
  await destination(a, 'System');
  let resolveProof;
  const loss = a.loss = { owner: a.owner, generation: a.latest.generation,
    startedAt: new Date().toISOString(), startedMs: performance.now(), closedMs: null,
    inflight: new Set(a.marketRequests), provenAt: null, proofReceipt: null,
    proof: new Promise(resolve => { resolveProof = resolve; }) };
  let lost;
  let afterLoss;
  try {
    lost = await command('loss', { session_id: a.owner, recording_id: started.recording_id });
    afterLoss = lost.after.producer;
    const aFrame = lost.after.frames.find(frame => frame.session_id === a.owner);
    const bFrame = lost.after.frames.find(frame => frame.session_id === b.owner);
    const beforeLoss = lost.before.frames.find(frame => frame.session_id === a.owner);
    assert.equal(beforeLoss.generation, loss.generation);
    assert.equal(beforeLoss.status, 'live');
    assert.equal(BigInt(beforeLoss.telemetry.overflows), 0n);
    assert.equal(aFrame.generation, loss.generation);
    assert.equal(aFrame.status, 'unavailable');
    assert(aFrame.health.reasons.includes(overflowDetail));
    assert(BigInt(aFrame.telemetry.overflows) > 0n);
    assert.equal(BigInt(bFrame.telemetry.overflows), 0n);
    assert.equal(lost.after.recordings.recordings.find(item => item.id === started.recording_id)?.status, 'recording');
    loss.provenAt = new Date().toISOString();
    loss.proofReceipt = manifest.commands.at(-1).receipt;
    resolveProof(true);
  } finally {
    // Failed/missing proof never blesses a deferred refusal, and never leaves
    // response tasks parked during cleanup.
    resolveProof(false);
  }
  const lossBook = afterLoss.find(item => item.key.instrument_id === btc.instrument_id && item.key.channel === 'book');
  assert(lossBook?.capture_complete, 'Raw supervisor completeness must be independent of analytical loss');
  await shot(a, 'desktop-raw-pipeline-after-owner-loss', afterLoss, await inspectChannel(a, lossBook));
  const unaffectedBook = afterLoss.find(item => item.key.instrument_id === eth.instrument_id && item.key.channel === 'book');
  await shot(b, 'desktop-independent-owner-after-loss', afterLoss, await inspectChannel(b, unaffectedBook));
  await captureAffiliation(a, started.recording_id, a.owner);
  await expect(a.page.getByTestId('system-accounting')).toContainText('Live accounting unavailable');
  await shot(a, 'desktop-independent-analytical-loss', afterLoss, a.page.getByTestId('system-frontiers'));
  await a.page.setViewportSize({ width: 2560, height: 1440 });
  await shot(a, 'wide-independent-analytical-loss', afterLoss, a.page.getByTestId('system-frontiers'));
  await timingShot(a, 'wide-native-timing-after-loss', afterLoss);
  await a.page.setViewportSize({ width: 1440, height: 1000 });
  await timingShot(a, 'desktop-native-timing-after-loss', afterLoss);
  await section(a, 'Overview');
  await a.page.setViewportSize({ width: 390, height: 844 });
  await shot(a, 'phone-independent-analytical-loss', afterLoss, a.page.getByTestId('system-incidents'));
  await a.page.setViewportSize({ width: 1440, height: 1000 });
  await destination(a, 'Capture & Replay');
  const stopped = await action(a, 'recordings/stop', () => a.page.getByRole('button', { name: 'Stop recording', exact: true }).click());
  const recording = stopped.recordings.find(item => item.id === started.recording_id);
  assert.equal(recording?.status, 'complete', 'Native capture must complete independently of analytical loss');
  assert.equal(recording.session_id, null);
  const readback = await command('readback', { recording_id: started.recording_id });
  assert.equal(readback.writer_released, true);
  assert.equal(readback.owner_present, true, 'Writer release and owner absence are separate boundaries');
  assert.equal(readback.manifest.complete, true);
  assert.equal(readback.verified_controlled_raw_frames, lost.controlled_frames_while_capture_active);
  await captureAffiliation(b, started.recording_id, null);
  await shot(b, 'desktop-released-capture-not-attributed', readback.evidence.producer, b.page.getByTestId('system-capture'));
  const library = a.page.getByRole('region', { name: 'Recording library', exact: true });
  await expect(library.locator('.native-recording-row')).toHaveCount(1);
  await expect(library.locator('.native-recording-row')).toContainText(/complete/i);
  await shot(a, 'desktop-native-capture-complete', readback.evidence.producer, library);
  await destination(a, 'System');
  await section(a, 'Overview');
  // Overview may have unmounted during Capture navigation. Do not attribute an
  // unlinked released directory row to this owner or retrofit its UI population.
  await shot(a, 'desktop-analytical-loss-retained-after-capture', readback.evidence.producer, a.page.getByTestId('system-incidents'));
  await drain();
  manifest.status = 'collected';
} catch (error) {
  fail(error);
  manifest.status = 'failed';
  process.exitCode = 1;
} finally {
  disposing = true;
  for (const doc of documents) if (doc.loss) doc.loss.closedMs ??= performance.now();
  // Only decoded owners from this collector; never erase unknown sessions/state.
  await Promise.allSettled([...pending]);
  for (const doc of documents) {
    try { await doc.context.close(); } catch (error) { fail(error); }
  }
  if (api) {
    for (const owner of owned) {
      try {
        let listing = await get('/api/v1/sessions');
        if (listing.sessions.some(item => item.id === owner)) {
          const response = await api.delete(`${base}/api/v1/sessions/${owner}`, { maxRedirects: 0, maxRetries: 0, timeout: 10000 });
          const text = await response.text();
          journal('http.jsonl', { kind: 'owned-disposal', owner, status: response.status(), text });
          assert(response.ok() || response.status() === 404);
        }
        listing = await get('/api/v1/sessions');
        assert(!listing.sessions.some(item => item.id === owner), 'Exact decoded owner still present');
        manifest.disposal.push({ owner, absent: true, listing });
      } catch (error) { fail(error); }
    }
    await api.dispose();
  }
  await browser?.close();
  await Promise.allSettled([...pending]);
  await journalWrites;
  if (journalError) manifest.failures.push(String(journalError.stack || journalError));
  if (manifest.failures.length) { manifest.status = 'failed'; process.exitCode = 1; }
  manifest.finishedAt = new Date().toISOString();
  await persist();
}
