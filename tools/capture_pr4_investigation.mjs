#!/usr/bin/env node
/**
 * Private, offline PR4 evidence through public controls on an already-running
 * disposable `serve --capture` with pr3-native-population-v1 registered.
 * PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 node tools/capture_pr4_investigation.mjs NEW_PRIVATE_DIRECTORY
 * No server startup, downloads, live source, venue history, seeded preferences,
 * response substitution, hidden state access, force clicks or mutation retries.
 * Raw images, WebM, owner IDs, envelopes and errors are PRIVATE, not publication.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { appendFile, chmod, mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, expect, request: httpRequest } = require('@playwright/test');
const [argument, ...extra] = process.argv.slice(2);
assert(argument && !extra.length, 'Usage: PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 node tools/capture_pr4_investigation.mjs NEW_PRIVATE_DIRECTORY');
assert(process.env.PLAYWRIGHT_BASE_URL, 'Explicit PLAYWRIGHT_BASE_URL required');
const base = new URL(process.env.PLAYWRIGHT_BASE_URL);
assert(base.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname)
  && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash,
'Base must be a loopback HTTP origin without credentials/path/query/fragment');
const output = resolve(argument);
assert.equal(await realpath(dirname(output)), dirname(output), 'Use a canonical existing output parent, without symlinks');
const relativeOutput = relative(root, output);
assert(isAbsolute(relativeOutput) || relativeOutput === '..' || relativeOutput.startsWith('../'), 'Private output must be outside the worktree');
await mkdir(output, { mode: 0o700 }); // Nonrecursive, exclusive creation: never reuse evidence.
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const report = {
  schema: 1, status: 'running', startedAt: new Date().toISOString(), baseURL: base.origin,
  collectorSHA256: sha(await readFile(fileURLToPath(import.meta.url))),
  playwrightVersion: require('@playwright/test/package.json').version,
  privacy: 'Unredacted PRIVATE originals only, including source/terminal identities, DTOs, paths and exceptions.',
  population: 'pr3-native-population-v1', instrument: 'coinbase:advanced-trade:spot:BTC-USD',
  scope: 'Public-control investigation; no financial reconciliation, FPS, atomic screenshot or historical-book reconstruction claim.',
  journeys: [], captures: [], failures: [], owners: [], creates: [], disposal: [], video: { status: 'pending' },
};
const persist = () => writeFile(join(output, 'manifest.json'), `${JSON.stringify(report, null, 2)}\n`, { mode: 0o600 });
let writes = Promise.resolve();
let ioError;
const journal = (file, entry) => {
  writes = writes.then(() => appendFile(join(output, file), `${JSON.stringify(entry)}\n`, { mode: 0o600 }))
    .catch(error => { ioError ??= error; });
};
const failure = (kind, error) => {
  const entry = { at: new Date().toISOString(), kind, error: String(error?.stack || error) };
  report.failures.push(entry);
  journal('exceptions.jsonl', entry);
};
await persist();
const readOnlyPosts = new Set(['candles', 'positioning', 'market-data', 'visualization', 'visualization/ack',
  'ladder', 'context', 'alerts/query', 'alerts/evidence', 'paper/query', 'paper/runs', 'paper/archive',
  'journal/query', 'research/query', 'costs', 'proposal-risk']);
const requests = [];
const receipts = [];
const pending = new Set();
const creates = new Map();
const owned = new Set();
const closed = new Set();
const ids = new WeakMap();
let frame;
let activeOwner;
let browser;
let context;
let page;
let serial = 0;
let plannedWrite = 'startup';
let leavingPage = false;
const requiredReceipt = request => request && (request.endpoint === 'history'
  || request.method === 'POST' && !readOnlyPosts.has(request.endpoint));
const decodeOwner = (body, request) => {
  if (request?.endpoint !== 'sessions' || request.method !== 'POST'
    || typeof body?.session_id !== 'string' || !body.session_id) return;
  // Even a rejected create body may disclose an owner that needs accounting.
  owned.add(body.session_id);
  if (!report.owners.includes(body.session_id)) report.owners.push(body.session_id);
  creates.get(request.id).entry.owner = body.session_id;
};
async function drainKnownBodies() {
  let timer;
  try {
    await Promise.race([
      Promise.all([...pending, ...[...creates.values()].map(create => create.done)]),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Known response/create bodies did not settle while the page was alive')), 10000); }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}
const identity = value => ({ session_id: value.session_id, generation: value.generation,
  source: value.source, selection: value.selection, cursor: value.replay?.cursor?.delivery_index });
const mutations = () => requests.filter(item => item.method !== 'GET' && item.method !== 'HEAD'
  && !readOnlyPosts.has(item.endpoint) && item.method !== 'DELETE');
const historyRequests = () => requests.filter(item => item.endpoint === 'history');
const acceptFrame = (body, transport) => {
  if (body?.type !== 'frame') return;
  journal('frames.jsonl', { at: new Date().toISOString(), transport, body });
  // A delayed old-owner stream must never replace the current document owner.
  if (body.session_id !== activeOwner || !owned.has(body.session_id) || closed.has(body.session_id)) return;
  if (!frame || frame.session_id !== body.session_id
    || BigInt(body.generation) > BigInt(frame.generation)
    || body.generation === frame.generation && BigInt(body.frame_id) >= BigInt(frame.frame_id)) frame = body;
};
const deadline = setTimeout(() => {
  failure('deadline', 'Three-minute collection bound exceeded; no substituted evidence or retried mutation');
  void browser?.close();
}, 180_000);

async function readJSON(path, label) {
  const response = await context.request.get(`${base.origin}${path}`, { maxRedirects: 0, timeout: 10000 });
  const text = await response.text();
  journal('network.jsonl', { kind: 'collector-read', label, path, status: response.status(), text });
  assert(response.ok(), `${label}: HTTP ${response.status()}`);
  return JSON.parse(text);
}
async function readback(label) {
  assert(frame && frame.session_id === activeOwner && owned.has(frame.session_id) && !closed.has(frame.session_id),
    'Need the current verified application-created owner');
  const expected = identity(frame);
  const actual = await readJSON(`/api/v1/sessions/${encodeURIComponent(frame.session_id)}`, label);
  assert.deepEqual(identity(actual), expected, `${label}: owner/source/generation/admitted cursor changed`);
  const bridge = [...receipts].reverse().find(item => item.endpoint === 'market-data' && item.status === 200
    && item.body?.session_id === actual.session_id && item.body.generation === actual.generation
    && item.request?.payload?.session_id === actual.session_id && item.request.payload.generation === actual.generation);
  const result = { label, frame: actual, bridge: bridge ?? null,
    note: 'Bridge receipt is the actual observed response, not inferred event eligibility or an atomic UI snapshot.' };
  journal('owners.jsonl', result);
  return result;
}
async function reveal(locator) {
  const ancestors = locator.locator('xpath=ancestor::details');
  for (let index = 0; index < await ancestors.count(); index++) {
    const node = ancestors.nth(index);
    if (await node.getAttribute('open') === null) await node.locator(':scope > summary').click();
  }
}
async function disclose(scope, label) {
  const summary = scope.locator('summary').filter({ hasText: new RegExp(`^${label}$`) });
  await reveal(summary);
  if (await summary.locator('..').getAttribute('open') === null) await summary.click();
}
async function collapse(scope, label) {
  const summary = scope.locator('summary').filter({ hasText: new RegExp(`^${label}$`) });
  if (await summary.locator('..').getAttribute('open') !== null) await summary.click();
}
async function directory(label) {
  await page.getByRole('button', { name: 'Function directory', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Function directory', exact: true });
  await dialog.getByRole('combobox', { name: 'Search functions', exact: true }).fill(label);
  await dialog.getByRole('option', { name: label, exact: true }).click();
  await expect(dialog).not.toBeVisible();
}
async function shot(name, evidence = {}) {
  await page.evaluate(() => document.fonts.ready); // Published DOM only, no application globals.
  const before = await readback(`screenshot:${name}:before`);
  const paint = evidence.restingPaint ?? evidence.executedPaint;
  const assertPaint = async () => {
    if (!paint) return;
    const pane = page.getByTestId('chart-pane-heatmap');
    const chart = pane.getByTestId('market-charts');
    const freshness = pane.getByTestId('chart-freshness');
    assert.deepEqual(identity(before.frame), paint.owner, 'Analytical screenshot belongs to another owner/admission');
    assert.equal(await pane.getByTestId('view-freeze').getAttribute('aria-pressed'), 'true', 'Analytical screenshot must hold the public Freeze choice');
    assert.equal(await chart.getAttribute('data-painted-view-id'), paint.response.body.view_id, 'Paint changed across screenshot; do not retry');
    assert.equal(await chart.getAttribute('data-drawn-view-id'), paint.response.body.view_id, 'Drawn receipt changed across screenshot');
    assert.equal(await chart.getAttribute('data-drawn-mode'), paint.mode, 'Requested lens is no longer painted');
    assert.equal(await pane.getByRole('combobox', { name: 'Chart mode', exact: true }).inputValue(), paint.mode);
    for (const [attribute, value] of Object.entries({
      'data-view-id': paint.response.body.view_id, 'data-painted-mode': paint.mode, 'data-frozen': 'true',
      'data-session-id': paint.owner.session_id, 'data-generation': paint.owner.generation,
      'data-source-id': paint.owner.source.id, 'data-source-mode': paint.owner.source.mode,
    })) assert.equal(await freshness.getAttribute(attribute), value, `${attribute} changed across screenshot`);
  };
  await assertPaint();
  const stem = `${String(report.captures.length + 1).padStart(2, '0')}-${name}`;
  const bytes = await page.screenshot({ path: join(output, `${stem}.png`), fullPage: false });
  await assertPaint();
  await chmod(join(output, `${stem}.png`), 0o600);
  const dom = await page.locator('body').innerText();
  const layout = await page.evaluate(() => ({ width: innerWidth, height: innerHeight,
    horizontalOverflow: document.documentElement.scrollWidth > innerWidth,
    activeElement: document.activeElement?.outerHTML,
    surfaces: Array.from(document.querySelectorAll('[role="region"],.replay-controls')).map(node => ({
      name: node.getAttribute('aria-label'), rect: node.getBoundingClientRect().toJSON(),
    })),
  }));
  const after = await readback(`screenshot:${name}:after`);
  assert.deepEqual(identity(after.frame), identity(before.frame), 'Screenshot owner boundaries changed; do not retry');
  const capture = { name, image: `${stem}.png`, sha256: sha(bytes), bytes: bytes.length, layout, evidence,
    before, after, note: 'Separate screenshot/readback observations, not an atomic paint or source-time claim.' };
  await writeFile(join(output, `${stem}.json`), `${JSON.stringify({ ...capture, visibleText: dom }, null, 2)}\n`, { flag: 'wx', mode: 0o600 });
  report.captures.push(capture);
  await persist();
}
async function analyticalPaint(lens, expected) {
  assert(['Resting', 'Executed'].includes(lens), 'Only the two native analytical lenses are authorized');
  assert.equal(activeOwner, expected.session_id, 'Analytical proof must belong to the current owner');
  const mode = lens === 'Resting' ? 'heatmap' : 'profile';
  const pane = page.getByTestId('chart-pane-heatmap');
  const chart = pane.getByTestId('market-charts');
  await expect(pane).toBeVisible();
  await chart.scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  let evidence;
  // Observe the existing renderer's published presentation and real canvas;
  // a selected tab or a completed query alone is never paint evidence.
  await expect.poll(async () => {
    const paint = await chart.evaluate(node => {
      const attributes = element => element ? Object.fromEntries([...element.attributes]
        .filter(attribute => attribute.name.startsWith('data-')).map(attribute => [attribute.name, attribute.value])) : null;
      const pane = node.closest('.chart-pane');
      return {
        chart: attributes(node), freshness: attributes(pane.querySelector('[data-testid="chart-freshness"]')),
        mode: pane.querySelector('[aria-label="Chart mode"]').value,
        canvases: [...node.querySelectorAll('canvas')].map(canvas => {
          const rect = canvas.getBoundingClientRect();
          // Sample existing pixels off-DOM; never acquire or change the
          // application's drawing context or insert a substitute canvas.
          const sample = new OffscreenCanvas(24, 24);
          const context = sample.getContext('2d', { willReadFrequently: true });
          const colors = new Set();
          let opaque = 0;
          if (canvas.width && canvas.height) {
            context.drawImage(canvas, 0, 0, 24, 24);
            const pixels = context.getImageData(0, 0, 24, 24).data;
            for (let offset = 0; offset < pixels.length; offset += 4) {
              if (pixels[offset + 3]) {
                opaque++;
                colors.add(`${pixels[offset]},${pixels[offset + 1]},${pixels[offset + 2]},${pixels[offset + 3]}`);
              }
            }
          }
          return { width: canvas.width, height: canvas.height, rect: rect.toJSON(), opaque, colors: colors.size };
        }),
      };
    });
    const id = paint.chart['data-painted-view-id'];
    if (!id || paint.chart['data-drawn-view-id'] !== id || paint.chart['data-drawn-mode'] !== mode
      || paint.chart['data-mode'] !== mode || paint.mode !== mode || paint.freshness?.['data-view-id'] !== id
      || paint.freshness['data-painted-mode'] !== mode || paint.freshness['data-frozen'] !== 'true'
      || paint.freshness['data-session-id'] !== expected.session_id
      || paint.freshness['data-generation'] !== expected.generation
      || paint.freshness['data-source-id'] !== expected.source.id
      || paint.freshness['data-source-mode'] !== expected.source.mode
      || !paint.canvases.some(canvas => canvas.rect.width * canvas.rect.height > 10000 && canvas.opaque > 8 && canvas.colors > 2)) return false;
    const response = receipts.find(item => item.endpoint === 'visualization' && item.status === 200
      && item.body?.view_id === id && item.body.generation === expected.generation
      && item.body.instrument_id === expected.selection.instrument_id
      && item.request?.payload?.session_id === expected.session_id
      && item.request.payload.generation === expected.generation
      && item.body.time_axis?.clock_id === item.body.clock_id);
    if (!response) return false;
    const bridge = [...receipts].reverse().find(item => item.endpoint === 'market-data' && item.status === 200
      && item.request?.payload?.session_id === expected.session_id && item.request.payload.generation === expected.generation
      && item.body?.session_id === expected.session_id && item.body.generation === expected.generation
      && item.body.source_identity === response.body.time_axis.source_identity
      && item.body.now?.clock_id === response.body.clock_id);
    // PR3 ACK replies contain timing fields, not a repeated view/session ID.
    // Bind the real reply to its exact owner/generation/view request instead.
    const acknowledgement = receipts.find(item => item.endpoint === 'visualization/ack' && item.status === 200
      && item.request?.payload?.session_id === expected.session_id
      && item.request.payload.generation === expected.generation && item.request.payload.view_id === id
      && Number.isFinite(item.body?.publish_to_ack_upper_bound_ms) && item.body.publish_to_ack_upper_bound_ms >= 0
      && Number.isFinite(item.body?.browser_receive_to_paint_ms) && item.body.browser_receive_to_paint_ms >= 0
      && item.body.browser_receive_to_paint_ms === item.request.payload.browser_receive_to_paint_ms);
    if (!bridge || !acknowledgement) return false;
    evidence = { lens, mode, owner: identity(expected), paint, response, bridge, acknowledgement,
      note: 'Native query-clock evidence and renderer presentation/pixel observations are separate. Public Freeze holds this real painted view for capture, not the source clock. Two visible animation-frame opportunities and an HTTP ACK are not GPU completion or selected-event historical reconstruction.' };
    return true;
  }, { timeout: 10000, message: `${lens} must paint its real native lens for the current source/generation` }).toBe(true);
  journal('analytical-paints.jsonl', evidence);
  return evidence;
}
async function analyticalShot(lens, name, expected, evidence) {
  const pane = page.getByTestId('chart-pane-heatmap');
  const chart = pane.getByTestId('market-charts');
  const freeze = pane.getByTestId('view-freeze');
  const mode = lens === 'Resting' ? 'heatmap' : 'profile';
  const before = await readback(`${lens}:before public Freeze`);
  assert.deepEqual(identity(before.frame), identity(expected));
  const writeCount = mutations().length;
  const readCount = historyRequests().length;
  await expect(pane).toBeVisible();
  const original = await freeze.getAttribute('aria-pressed');
  assert(['true', 'false'].includes(original), 'Public chart Freeze state must be explicit');
  let changed = false;
  try {
    // Wait for a real current-owner paint before holding it. A poll may finish
    // before the click; the authoritative receipt/paint match is made AFTER
    // Freeze, so ordinary incoming query publications cannot race the PNG.
    await expect(chart).toHaveAttribute('data-painted-view-id', /.+/);
    await expect(chart).toHaveAttribute('data-drawn-mode', mode);
    const freshness = pane.getByTestId('chart-freshness');
    await expect(freshness).toHaveAttribute('data-session-id', expected.session_id);
    await expect(freshness).toHaveAttribute('data-generation', expected.generation);
    await expect(freshness).toHaveAttribute('data-source-id', expected.source.id);
    if (original === 'false') {
      await expect(freeze).toHaveText('Freeze');
      changed = true; // Even an ambiguous click must restore through the UI.
      await freeze.click();
    }
    await expect(freeze).toHaveAttribute('aria-pressed', 'true');
    await expect(freeze).toHaveText('Resume');
    const paint = await analyticalPaint(lens, expected);
    await shot(name, { ...evidence, [lens === 'Resting' ? 'restingPaint' : 'executedPaint']: paint,
      freeze: { originalFrozen: original === 'true', changedViaPublicControl: changed, heldForScreenshot: true } });
  } catch (error) {
    failure('analytical-capture', error);
    throw error;
  } finally {
    if (changed) {
      const current = await freeze.getAttribute('aria-pressed');
      assert(['true', 'false'].includes(current), 'Cannot restore an unknown public Freeze state');
      if (current === 'true') await freeze.click();
      await expect(freeze).toHaveAttribute('aria-pressed', original);
      await expect(freeze).toHaveText('Freeze');
    }
    journal('analytical-paints.jsonl', { kind: 'freeze-restored', lens, owner: identity(expected),
      originalFrozen: original === 'true', changedViaPublicControl: changed,
      actualFrozen: await freeze.getAttribute('aria-pressed') });
    assert.deepEqual(identity((await readback(`${lens}:after public Freeze restoration`)).frame), identity(expected));
    assert.equal(mutations().length, writeCount, 'Analytical capture and Freeze must not mutate replay');
    assert.equal(historyRequests().length, readCount, 'Analytical capture and Freeze must not read history');
  }
}
async function action(endpoint, label, invoke) {
  assert.equal(plannedWrite, null, 'Overlapping writes are forbidden');
  plannedWrite = endpoint;
  const before = frame && identity(frame);
  try {
    const [response] = await Promise.all([
      page.waitForResponse(reply => {
        if (new URL(reply.url()).pathname !== `/api/v1/${endpoint}` || reply.request().method() !== 'POST') return false;
        const payload = reply.request().postDataJSON();
        return endpoint === 'sessions' ? payload.source_id === report.source.id
          : payload.session_id === before.session_id && payload.generation === before.generation;
      }),
      invoke(),
    ]);
    assert(response.ok(), `${label}: HTTP ${response.status()}; ambiguous outcomes are retained, never retried`);
    const body = await response.json();
    if (endpoint === 'sessions') {
      assert(body.session_id && body.source, 'Missing created-owner frame');
      owned.add(body.session_id);
      activeOwner = body.session_id;
      if (!report.owners.includes(body.session_id)) report.owners.push(body.session_id);
    } else {
      assert.equal(body.session_id, before.session_id);
      assert(BigInt(body.generation) > BigInt(before.generation), 'Mutation must advance generation');
    }
    acceptFrame(body, `control:${label}`);
    await expect(page.getByTestId('replay-step')).toBeEnabled();
    const after = await readback(label);
    report.journeys.push({ label, before, after });
    return body;
  } finally {
    plannedWrite = null;
  }
}
async function seek(delivery) {
  const input = page.getByLabel('Seek delivery', { exact: true });
  await reveal(input);
  await input.fill(delivery);
  const result = await action('replay', `Explicit Seek D${delivery}`, () => page.getByRole('button', { name: 'Seek', exact: true }).click());
  assert.equal(result.replay.cursor.delivery_index, delivery);
  assert.equal(result.source.id, report.source.id);
  assert.equal(result.selection.instrument_id, report.instrument);
  assert.equal(result.replay.total_deliveries, '1744');
  await expect(page.locator('.replay-controls .cursor')).toContainText(delivery);
  return result;
}
const docket = () => page.getByRole('region', { name: 'Event docket', exact: true });
const rows = () => docket().locator('button[data-delivery][data-event-index]');
async function readWindow(start, end, limit = '100') {
  const button = docket().getByRole('button', { name: 'Read event window', exact: true });
  // Scope admission can lag the replay frame. Do not edit an ignored draft and
  // then overwrite it on a retry: wait for the real form before the one fill.
  await expect(button).toBeEnabled();
  const startField = docket().getByLabel('Start delivery', { exact: true });
  const endField = docket().getByLabel('End delivery', { exact: true });
  const limitField = docket().getByLabel('Event limit', { exact: true });
  const before = await readback(`window:${start}-${end}:before`);
  const writesBefore = mutations().length;
  const requestOffset = requests.length;
  await startField.fill(start);
  await endField.fill(end);
  await limitField.fill(limit);
  assert.equal(await startField.inputValue(), start, 'Start delivery fill was not retained; do not retry');
  assert.equal(await endField.inputValue(), end, 'End delivery fill was not retained; do not retry');
  assert.equal(await limitField.inputValue(), limit, 'Event limit fill was not retained; do not retry');
  await expect(button).toBeEnabled();
  const [first] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/history'), button.click(),
  ]);
  assert(first.ok(), `History window: HTTP ${first.status()}`);
  await first.finished();
  await expect(docket().getByTestId('event-query-status')).toHaveAttribute('data-state', /^(complete|incomplete)$/);
  await expect(button).toBeEnabled();
  await drainKnownBodies();
  const selected = requests.slice(requestOffset).filter(item => item.endpoint === 'history');
  assert(selected.length > 0 && selected.length <= Number(BigInt(end) - BigInt(start) + 1n));
  let expected = BigInt(start);
  for (const request of selected) {
    const query = new URL(request.url).searchParams;
    assert.equal(query.get('start_delivery'), expected.toString());
    assert.equal(query.get('end_delivery'), expected.toString(), 'Only exact singleton HTTP attribution is allowed');
    assert.equal(query.get('session_id'), before.frame.session_id);
    assert.equal(query.get('generation'), before.frame.generation);
    assert(expected <= BigInt(before.frame.replay.cursor.delivery_index), 'Future request escaped the admitted bound');
    expected++;
  }
  const responses = selected.map(request => {
    const receipt = receipts.find(item => item.id === request.id);
    assert(receipt?.body && receipt.status === 200, 'Every singleton needs a genuine successful HTTP receipt');
    assert.equal(receipt.body.generation, before.frame.generation);
    assert.equal(receipt.body.cursor, before.frame.replay.cursor.delivery_index);
    return receipt;
  });
  if (await docket().getByTestId('event-query-status').getAttribute('data-state') === 'complete') {
    assert.equal(selected.length, Number(BigInt(end) - BigInt(start) + 1n), 'Complete means the entire declared window was examined');
    assert(responses.every(receipt => !receipt.body.truncated));
  }
  const after = await readback(`window:${start}-${end}:after`);
  assert.deepEqual(identity(after.frame), identity(before.frame));
  assert.equal(mutations().length, writesBefore, 'Reading history must not mutate replay or selection');
  report.journeys.push({ label: `Read ${start}..${end}, limit ${limit}`, before, after, responses });
  return responses;
}
async function inspect(delivery, receipt, index = 0) {
  const expected = receipt.body.events[index];
  assert(expected, `No native event ${index} at D${delivery}; never fabricate one`);
  const row = docket().locator(`button[data-delivery="${delivery}"][data-event-index="${expected.event_index}"]`);
  await expect(row).toHaveCount(1);
  const count = mutations().length;
  const histories = historyRequests().length;
  const before = await readback(`select:D${delivery}:before`);
  const query = new URL(receipt.request.url).searchParams;
  assert.equal(query.get('session_id'), before.frame.session_id, 'Envelope receipt belongs to another terminal owner');
  assert.equal(query.get('generation'), before.frame.generation, 'Envelope receipt belongs to an obsolete generation');
  assert.equal(query.get('start_delivery'), delivery);
  assert.equal(query.get('end_delivery'), delivery);
  assert.equal(receipt.body.cursor, before.frame.replay.cursor.delivery_index);
  await row.focus();
  await row.press('Enter');
  await disclose(docket(), 'Exact event envelope');
  const envelope = docket().getByTestId('exact-event-envelope');
  await disclose(docket(), 'Exact query and terminal scope');
  const queryScope = JSON.parse(await docket().locator('.event-docket-scope pre').innerText());
  assert.equal(queryScope.scope.sessionId, before.frame.session_id);
  assert.equal(queryScope.scope.generation, before.frame.generation);
  assert.equal(queryScope.scope.frontier, before.frame.replay.cursor.delivery_index);
  const admission = receipts.find(item => item.endpoint === 'market-data' && item.status === 200
    && item.body?.session_id === queryScope.scope.sessionId && item.body.generation === queryScope.scope.generation
    && item.body.source_identity === queryScope.scope.sourceIdentity
    && item.body.now?.clock_id === queryScope.scope.clockId && item.body.highwater === queryScope.scope.highwater);
  assert(admission, 'Exact query admission clock/source must have a genuine native bridge receipt');
  await collapse(docket(), 'Exact query and terminal scope');
  await expect(envelope).toBeVisible();
  const visible = await envelope.innerText();
  assert.deepEqual(JSON.parse(visible), expected, 'Visible original envelope must exactly equal the genuine singleton response event');
  const after = await readback(`select:D${delivery}:after`);
  assert.deepEqual(identity(after.frame), identity(before.frame));
  assert.equal(mutations().length, count, 'Event selection issued a native mutation');
  assert.equal(historyRequests().length, histories, 'Event selection fetched history');
  const evidence = { delivery, nativeArrayPosition: index, nativeEventIndex: expected.event_index,
    query: receipt.request, response: receipt.body, queryScope, admission, visibleJSON: visible, visibleInspector: await docket().innerText(), before, after,
    note: 'Exact query/admission clock and original envelope comparison, not chart paint or per-event analytical eligibility.' };
  journal('envelope-comparisons.jsonl', evidence);
  await collapse(docket(), 'Exact event envelope');
  await docket().getByRole('heading', { name: 'Event docket', exact: true }).scrollIntoViewIfNeeded();
  return evidence;
}

try {
  // Uses only the locked Playwright installation/cache; never installs an encoder.
  const { registry } = require('playwright-core/lib/server/registry/index');
  const encoder = registry.findExecutable('ffmpeg').executablePathOrDie('javascript');
  report.video.encoder = encoder;
  report.video.encoderSHA256 = sha(await readFile(encoder));
  await mkdir(join(output, 'private-video'), { mode: 0o700 });
  browser = await chromium.launch({ headless: true, args: ['--disable-background-networking',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1, EXCLUDE [::1]'] });
  report.browserVersion = browser.version();
  context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1,
    locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', reducedMotion: 'reduce',
    recordVideo: { dir: join(output, 'private-video'), size: { width: 1440, height: 1000 } } });
  await context.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const endpoint = url.pathname.replace(/^\/api\/v1\//, '');
    let allowed = url.origin === base.origin;
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())) {
      const deletion = request.method() === 'DELETE' && endpoint.startsWith('sessions/')
        && owned.has(decodeURIComponent(endpoint.slice('sessions/'.length)));
      allowed &&= deletion || request.method() === 'POST' && (readOnlyPosts.has(endpoint)
        || endpoint === plannedWrite || endpoint === 'sessions' && plannedWrite === 'startup');
    }
    if (endpoint === 'sessions' && request.method() === 'POST') {
      const payload = request.postDataJSON();
      allowed &&= payload.mode === 'demo' && plannedWrite === 'startup'
        || payload.source_id === report.source?.id && plannedWrite === 'sessions' && payload.mode !== 'live';
    }
    // No explicit Venue/Ticker history or external-venue request is authorized.
    if (endpoint === 'candles' && request.method() === 'POST') {
      const payload = request.postDataJSON();
      allowed &&= payload.source === 'session_trades';
    }
    if (!allowed) {
      failure('blocked-request', `${request.method()} ${request.url()}`);
      await route.abort('blockedbyclient');
      return;
    }
    if (request.method() === 'POST' && !readOnlyPosts.has(endpoint)) {
      // Consume exactly one authorized write; application-level retries fail closed.
      plannedWrite = null;
    }
    await route.continue();
  });
  context.on('request', request => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith('/api/v1/')) return;
    let payload = null;
    try { payload = request.postDataJSON(); } catch { payload = request.postData(); }
    const entry = { id: ++serial, at: new Date().toISOString(), method: request.method(), url: request.url(),
      endpoint: url.pathname.slice('/api/v1/'.length), payload };
    ids.set(request, entry.id);
    requests.push(entry);
    if (entry.method === 'POST' && entry.endpoint === 'sessions') {
      const create = { entry: { requestId: entry.id, at: entry.at, payload, state: 'requested' } };
      create.done = new Promise(resolve => { create.finish = resolve; });
      creates.set(entry.id, create);
      report.creates.push(create.entry);
    }
    journal('network.jsonl', { kind: 'request', ...entry });
  });
  context.on('response', response => {
    const endpoint = new URL(response.url()).pathname.replace(/^\/api\/v1\//, '');
    if (!new URL(response.url()).pathname.startsWith('/api/v1/')) return;
    const id = ids.get(response.request());
    const request = requests.find(item => item.id === id);
    const create = creates.get(id);
    const status = response.status();
    journal('network.jsonl', { kind: 'response-headers', id, endpoint, status, at: new Date().toISOString() });
    if (status >= 400) failure('http', `${status} ${response.url()}; body capture follows separately`);
    let text;
    const task = (async () => {
      text = [204, 304].includes(status) ? '' : await response.text();
      // A disposed document can lose an incoming body without a transport
      // exception. Empty/malformed JSON is never promoted to a successful DTO.
      const body = [204, 304].includes(status) ? null : JSON.parse(text);
      const receipt = { id, endpoint, at: new Date().toISOString(), status, request, body, text };
      receipts.push(receipt);
      journal('network.jsonl', { kind: 'response', ...receipt });
      decodeOwner(body, request);
      if (create) {
        Object.assign(create.entry, { state: response.ok() ? 'decoded' : 'rejected', status, body });
        assert(!response.ok() || create.entry.owner, 'Successful create has no decoded owner');
      }
      if (request?.method === 'DELETE' && response.ok()) closed.add(decodeURIComponent(endpoint.slice('sessions/'.length)));
      acceptFrame(body, endpoint);
    })().catch(error => {
      const deletion = request?.method === 'DELETE' && endpoint.startsWith('sessions/')
        && owned.has(decodeURIComponent(endpoint.slice('sessions/'.length)));
      const discarded = !requiredReceipt(request) && (readOnlyPosts.has(endpoint) || request?.method === 'GET')
        && (leavingPage || response.request().failure()?.errorText?.includes('ERR_ABORTED'));
      journal('network.jsonl', { kind: 'response-body-error', id, endpoint, status, request, text,
        error: String(error), discarded, verified: false, leavingPage,
        note: discarded ? 'Non-essential read body lost during abort/disposal; diagnostic only, never a successful receipt.'
          : 'Missing/invalid body is not a receipt; required reads and writes remain failures.' });
      if (create) Object.assign(create.entry, { state: 'body-error', status, error: String(error) });
      if (!discarded && !deletion) failure('required-response-read', error);
    }).finally(() => create?.finish());
    pending.add(task);
    void task.finally(() => pending.delete(task));
  });
  page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on('pageerror', error => failure('page', error));
  page.on('console', message => {
    if (message.type() === 'error') journal('exceptions.jsonl', { kind: 'console', text: message.text() });
  });
  context.on('requestfailed', request => {
    const id = ids.get(request);
    const entry = requests.find(item => item.id === id);
    const error = request.failure();
    journal('exceptions.jsonl', { kind: 'request-failed', id, method: request.method(),
      url: request.url(), error, leavingPage, verified: false,
      note: 'An abort is not a receipt or evidence that an owner survived disposal.' });
    const create = creates.get(id);
    if (create) {
      Object.assign(create.entry, { state: 'request-failed', error });
      create.finish();
    }
    if (requiredReceipt(entry)) failure('required-request-failed', `${request.method()} ${request.url()}: ${JSON.stringify(error)}`);
  });
  page.on('websocket', socket => {
    const url = new URL(socket.url());
    if (url.protocol !== 'ws:' || url.host !== base.host) {
      failure('websocket-origin', socket.url());
      void context.close();
      return;
    }
    socket.on('framereceived', event => {
      try { acceptFrame(JSON.parse(String(event.payload)), 'websocket'); }
      catch (error) { failure('websocket-decode', error); }
    });
  });
  const catalog = await readJSON('/api/v1/instruments', 'Registered source catalog');
  const sources = catalog.sources.filter(source => source.status === 'ready' && source.synthetic && source.recording
    && source.mode === 'replay' && source.label === report.population);
  assert.equal(sources.length, 1, 'Require one exact native source label; never guess identity from an ID substring');
  report.source = sources[0];
  const [startup] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/sessions' && response.request().method() === 'POST'),
    page.goto(base.origin, { waitUntil: 'domcontentloaded' }),
  ]);
  assert(startup.ok(), `Startup: HTTP ${startup.status()}`);
  const initial = await startup.json();
  owned.add(initial.session_id);
  if (!report.owners.includes(initial.session_id)) report.owners.push(initial.session_id);
  activeOwner = initial.session_id;
  acceptFrame(initial, 'startup');
  plannedWrite = null;
  assert(initial.source.synthetic && !initial.source.recording && initial.source.mode === 'demo', 'Fresh unseeded document must start in default offline demo');
  await expect(page.getByTestId('replay-step')).toBeEnabled();
  await directory('Recording library');
  const library = page.getByRole('region', { name: 'Recordings', exact: true });
  const search = library.getByLabel('Search recordings', { exact: true });
  await expect(search).toBeVisible();
  await search.fill(report.source.label);
  const registered = library.locator('.native-recording-row[data-entry-kind="registered"]')
    .filter({ has: page.getByRole('button', { name: `Inspect ${report.source.label}`, exact: true }) });
  await expect(registered).toHaveCount(1);
  const countBeforeInspect = mutations().length;
  const inspectRecording = registered.getByRole('button', { name: `Inspect ${report.source.label}`, exact: true });
  await inspectRecording.focus();
  await inspectRecording.press('Enter');
  await expect(inspectRecording).toHaveAttribute('aria-pressed', 'true');
  const details = page.getByRole('region', { name: 'Recording details', exact: true });
  await disclose(details, 'Exact recording identity');
  await disclose(details, 'Native capture and source reasons');
  assert.equal(mutations().length, countBeforeInspect, 'Inspecting catalog must not load a source');
  await shot('demo-inspecting-registered-source');
  const loadRecording = registered.getByRole('button', { name: 'Load recording', exact: true });
  await expect(loadRecording).toHaveAccessibleDescription(/replaces this document's native session.*Inspect and preview do not load/);
  await action('sessions', 'Explicit registered Load recording from demo', () => loadRecording.click());
  assert.equal(frame.source.id, report.source.id);
  assert.notEqual(frame.session_id, initial.session_id);
  await search.fill('');
  await library.getByLabel('Filter recordings', { exact: true }).selectOption('managed');
  const managed = library.locator('.native-recording-row[data-entry-kind="managed"]');
  const [listing] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/recordings'
      && response.request().method() === 'GET'),
    library.getByRole('button', { name: 'Refresh recordings', exact: true }).click(),
  ]);
  assert(listing.ok(), `Managed listing: HTTP ${listing.status()}`);
  const listingBody = await listing.json();
  await expect(managed).toHaveCount(listingBody.recordings.length);
  const managedCount = await managed.count();
  const managedDetails = [];
  for (let index = 0; index < managedCount; index++) {
    const row = managed.nth(index);
    await row.getByRole('button', { name: /^Inspect / }).click();
    await disclose(details, 'Exact recording identity');
    await disclose(details, 'Captured instruments and channels');
    await disclose(details, 'Native capture and source reasons');
    const text = await details.innerText();
    managedDetails.push(text);
    await details.scrollIntoViewIfNeeded();
    await shot(`managed-details-${index + 1}`, { text, note: 'Actual managed catalog row; no capture started, stopped, loaded or fabricated.' });
  }
  report.journeys.push({ label: 'Managed details', available: managedCount, details: managedDetails,
    incomplete: managedDetails.filter(text => /incomplete/i.test(text)),
    note: managedCount ? 'Only existing real rows inspected; incomplete evidence only if supplied by native catalog.' : 'No real managed rows available; managed/incomplete journey unavailable, not simulated.' });
  await library.getByLabel('Filter recordings', { exact: true }).selectOption('all');
  if (frame.selection.instrument_id !== report.instrument) {
    const instruments = page.getByLabel('Search instruments', { exact: true });
    await reveal(instruments);
    await instruments.fill('BTC');
    await action('subscriptions', 'Select exact Coinbase instrument', () => page.getByTitle(report.instrument, { exact: true }).click());
  }
  await directory('Delivery transport');
  await seek('584');
  await directory('Event docket');
  const gapWindow = await readWindow('583', '584');
  const gap = gapWindow.find(item => new URL(item.request.url).searchParams.get('start_delivery') === '584');
  const gapEvidence = await inspect('584', gap);
  await shot('D584-native-gap', gapEvidence);
  await directory('Delivery transport');
  await seek('592');
  await directory('Event docket');
  const recovery = await readWindow('581', '592');
  await shot('D581-D592-gap-recovery-window', { responses: recovery, selected: null,
    note: 'Compact real singleton recovery window before selecting an envelope.' });
  const trades = recovery.find(item => new URL(item.request.url).searchParams.get('start_delivery') === '592');
  assert.equal(trades.body.truncated, false);
  assert.equal(trades.body.events.length, 3, 'PR3 D592 must retain its three genuine events');
  for (let index = 0; index < trades.body.events.length; index++) {
    const evidence = await inspect('592', trades, index);
    await shot(`D592-multi-event-${index + 1}`, evidence);
  }
  const filter = docket().getByLabel('Filter events', { exact: true });
  const filterWrites = mutations().length;
  const filterReads = historyRequests().length;
  await filter.selectOption('Trade');
  await shot('range-filter-trades', { filter: await filter.inputValue(), rows: await rows().count() });
  assert.equal(mutations().length, filterWrites);
  assert.equal(historyRequests().length, filterReads, 'Local filtering must not fetch');
  await filter.selectOption('all');
  const historicalGap = recovery.find(item => new URL(item.request.url).searchParams.get('start_delivery') === '584');
  const historicalEvidence = await inspect('584', historicalGap);
  await shot('historical-D584-current-D592-selection', historicalEvidence);
  const historicalOwner = await readback('Older selected D584 at admitted D592');
  const handoffWrites = mutations().length;
  const handoffReads = historyRequests().length;
  await docket().getByRole('button', { name: 'Inspect Resting', exact: true }).click();
  await expect(page.getByRole('tab', { name: 'Resting', exact: true })).toHaveAttribute('aria-selected', 'true');
  await analyticalShot('Resting', 'historical-D584-current-D592-resting', historicalOwner.frame,
    { selected: '584', admitted: '592', historicalEvidence,
      note: 'Current native resting chart is not reconstructed historical selected-event evidence.' });
  await docket().getByRole('button', { name: 'Inspect Executed', exact: true }).click();
  await expect(page.getByRole('tab', { name: 'Executed', exact: true })).toHaveAttribute('aria-selected', 'true');
  await analyticalShot('Executed', 'historical-D584-current-D592-executed', historicalOwner.frame,
    { selected: '584', admitted: '592', historicalEvidence });
  assert.deepEqual(identity((await readback('Analytical handoff complete')).frame), identity(historicalOwner.frame));
  assert.equal(mutations().length, handoffWrites);
  assert.equal(historyRequests().length, handoffReads);
  await docket().getByRole('button', { name: 'Stage delivery for seek', exact: true }).click();
  await expect(page.getByLabel('Seek delivery', { exact: true })).toHaveValue('584');
  await expect(page.getByLabel('Seek delivery', { exact: true })).toBeFocused();
  assert.equal(mutations().length, handoffWrites, 'Staging must not seek');
  assert.equal((await readback('Staged D584, still admitted D592')).frame.replay.cursor.delivery_index, '592');
  await shot('stage-D584-without-seek');
  const rewind = await action('replay', 'Commit staged D584 rewind', () => page.getByRole('button', { name: 'Seek', exact: true }).click());
  assert.equal(rewind.replay.cursor.delivery_index, '584');
  await directory('Event docket');
  await expect(docket().getByTestId('exact-event-envelope')).not.toBeVisible();
  const rewound = await readWindow('583', '584');
  assert(rewound.every(item => item.body.cursor === '584'));
  const visibleDeliveries = await rows().evaluateAll(nodes => nodes.map(node => node.getAttribute('data-delivery')));
  assert(visibleDeliveries.every(delivery => BigInt(delivery) <= 584n));
  const futureQuery = new URLSearchParams({ session_id: rewind.session_id, generation: rewind.generation,
    start_delivery: '592', end_delivery: '592', limit: '100' });
  const future = await readJSON(`/api/v1/history?${futureQuery}`, 'One explicit read-only future-exclusion witness after rewind');
  assert.equal(future.generation, rewind.generation);
  assert.equal(future.cursor, '584');
  assert.deepEqual(future.events, []);
  assert.equal(future.truncated, false);
  await shot('rewind-excludes-future', { visibleDeliveries, futureQuery: futureQuery.toString(), future,
    note: 'Future singleton is clamped by the native owner, not an observed empty admitted delivery. No UI row or envelope is fabricated.' });
  await directory('Delivery transport');
  await seek('592');
  await directory('Event docket');
  const truncated = await readWindow('592', '592', '1');
  assert.equal(truncated.length, 1);
  assert.equal(truncated[0].body.truncated, true);
  assert.equal(truncated[0].body.events.length, 1);
  await expect(docket()).toContainText(/truncat|incomplete/i);
  await inspect('592', truncated[0]);
  await shot('D592-truncated-singleton', { response: truncated[0], note: 'No next-delivery continuation or repeated-prefix retry.' });
  const finalRecovery = await readWindow('581', '592');
  const preview = page.getByRole('slider', { name: 'Preview delivery', exact: true });
  await directory('Delivery transport');
  const previewWrites = mutations().length;
  await preview.focus();
  const previewBox = await preview.boundingBox();
  assert(previewBox, 'Visible native preview slider required');
  await preview.click({ position: { x: previewBox.width * 0.6, y: previewBox.height / 2 } });
  await preview.press('ArrowLeft');
  await shot('preview-keyboard-no-commit', { preview: await preview.inputValue() });
  assert.equal(mutations().length, previewWrites);
  assert.equal((await readback('Preview is not a seek')).frame.replay.cursor.delivery_index, '592');
  await directory('Event docket');
  await inspect('584', finalRecovery.find(item => new URL(item.request.url).searchParams.get('start_delivery') === '584'));
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await docket().scrollIntoViewIfNeeded();
    await shot(`compact-${width}-graphite`);
    const theme = page.getByRole('combobox', { name: 'Theme', exact: true });
    await reveal(theme);
    await theme.selectOption('light-dull');
    const themeDisclosure = theme.locator('xpath=ancestor::details[1]');
    if (await themeDisclosure.count() && await themeDisclosure.getAttribute('open') !== null) await themeDisclosure.locator(':scope > summary').click();
    await docket().scrollIntoViewIfNeeded();
    await shot(`compact-${width}-paper`);
    await directory('Delivery transport');
    await page.getByLabel('Seek delivery', { exact: true }).scrollIntoViewIfNeeded();
    await shot(`compact-${width}-paper-transport`);
    await reveal(theme);
    await theme.selectOption('dark-dull');
    if (await themeDisclosure.count() && await themeDisclosure.getAttribute('open') !== null) await themeDisclosure.locator(':scope > summary').click();
    await directory('Event docket');
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  const theme = page.getByRole('combobox', { name: 'Theme', exact: true });
  await reveal(theme);
  await theme.selectOption('light-dull');
  await directory('Event docket');
  await shot('desktop-paper-investigation');
  assert.equal(report.owners.length, 2, 'Only the fresh demo and deliberately loaded registered owner are authorized');
} catch (error) {
  failure('journey', error);
  if (page && !page.isClosed()) {
    try {
      const bytes = await page.screenshot({ path: join(output, 'FAILURE.png'), fullPage: false });
      await chmod(join(output, 'FAILURE.png'), 0o600);
      journal('exceptions.jsonl', { kind: 'failure-screenshot', image: 'FAILURE.png', sha256: sha(bytes), visibleText: await page.locator('body').innerText() });
    } catch (captureError) { failure('failure-capture', captureError); }
  }
} finally {
  // Drain bodies already known to the collector before navigation can discard
  // them. Each create was tracked at request start, including rejected bodies.
  try { await drainKnownBodies(); } catch (error) { failure('pre-disposal-drain', error); }
  leavingPage = true;
  // One real pagehide; never retry/replace a DELETE or dispose another owner.
  if (page && !page.isClosed()) {
    try { await page.goto('about:blank'); } catch (error) { failure('pagehide', error); }
    try { await drainKnownBodies(); } catch (error) { failure('pagehide-drain', error); }
    try { await page.close(); } catch (error) { failure('page-close', error); }
  }
  try { await context?.close(); } catch (error) { failure('context-close', error); }
  try { await drainKnownBodies(); } catch (error) { failure('post-close-drain', error); }
  // Browser keepalive DELETE responses may disappear on navigation even when
  // native disposal succeeded. An independent, single loopback GET records
  // absence for ONLY decoded owners; it never cleans up the entire registry.
  let registryReader;
  try {
    registryReader = await httpRequest.newContext();
    const response = await registryReader.get(`${base.origin}/api/v1/sessions`, { maxRedirects: 0, maxRetries: 0, timeout: 10000 });
    const text = await response.text();
    journal('network.jsonl', { kind: 'disposal-registry-read', at: new Date().toISOString(), status: response.status(), text });
    assert(response.ok(), `Disposal registry: HTTP ${response.status()}`);
    const registry = JSON.parse(text);
    assert(Array.isArray(registry.sessions) && registry.sessions.every(session => typeof session.id === 'string'), 'Unknown session registry response');
    const remaining = new Set(registry.sessions.map(session => session.id));
    report.disposal = [...owned].map(owner => ({ owner, registryAbsent: !remaining.has(owner),
      deleteHTTPReceipt: closed.has(owner) ? 'successful' : 'missing-successful-receipt',
      deleteRequests: requests.filter(request => request.method === 'DELETE'
        && request.endpoint === `sessions/${encodeURIComponent(owner)}`).map(request => request.id),
      note: 'Registry absence verifies native disposal independently of the browser HTTP receipt.' }));
    report.unclosedOwners = report.disposal.filter(item => !item.registryAbsent).map(item => item.owner);
    if (report.unclosedOwners.length) failure('owner-cleanup', `Decoded owners remain in registry: ${report.unclosedOwners.join(', ')}`);
  } catch (error) {
    failure('owner-registry-verification', error);
    report.unclosedOwners = [...owned];
  } finally {
    try { await registryReader?.dispose(); } catch (error) { failure('registry-reader-close', error); }
  }
  for (const create of creates.values()) {
    if (!['decoded', 'rejected'].includes(create.entry.state)) {
      failure('unresolved-create', `Create request ${create.entry.requestId}: ${create.entry.state}; no guessed owner or replacement cleanup`);
    }
  }
  if (page?.video()) {
    try {
      const filename = await page.video().path();
      await chmod(filename, 0o600);
      const bytes = await readFile(filename);
      Object.assign(report.video, { status: 'recorded', filename: relative(output, filename), bytes: bytes.length, sha256: sha(bytes),
        note: 'Real short bounded public-control walkthrough using locked Playwright ffmpeg; no substituted frames.' });
    } catch (error) { failure('video', error); report.video.status = 'failed'; }
  }
  try { await browser?.close(); } catch (error) { failure('browser-close', error); }
  clearTimeout(deadline);
  await writes;
  if (ioError) report.failures.push({ kind: 'private-evidence-write', error: String(ioError) });
  report.status = report.failures.length ? 'failed' : 'collected';
  report.finishedAt = new Date().toISOString();
  await persist();
}
console.log(JSON.stringify({ status: report.status, manifest: join(output, 'manifest.json'), captures: report.captures.length }));
process.exitCode = report.status === 'collected' ? 0 : 1;
