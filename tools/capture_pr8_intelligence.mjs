#!/usr/bin/env node
/** Private controlled-workstation qualification. Never seeds or restarts a backend. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { chmod, mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { basename, dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const args = process.argv.slice(2);
assert(args.length === 4 && args[0] === '--base' && args[2] === '--output',
  'Usage: node tools/capture_pr8_intelligence.mjs --base http://127.0.0.1:PORT --output ABSENT_PRIVATE_DIR');
const base = new URL(args[1]);
assert(base.protocol === 'http:' && base.hostname === '127.0.0.1' && base.port
  && base.pathname === '/' && !base.search && !base.hash && !base.username && !base.password,
'An explicit IPv4 loopback-only HTTP origin is required');
const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const output = join(await realpath(dirname(resolve(args[3]))), basename(resolve(args[3])));
const outside = relative(root, output);
assert(isAbsolute(outside) || outside === '..' || outside.startsWith('../'), 'Private output must be outside checkout');
await mkdir(output, { mode: 0o700 }); // Exclusive: no replacement, reuse or public directory.
await mkdir(join(output, 'originals'), { mode: 0o700 });
await mkdir(join(output, 'clips'), { mode: 0o700 });
await mkdir(join(output, 'receipts'), { mode: 0o700 });
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, expect, request: httpRequest } = require('@playwright/test');
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const manifest = {
  schema: 'pr8-browser-qualification.v1', status: 'running', evidence: 'controlled software qualification, not market evidence',
  started: new Date().toISOString(), collector_sha256: sha(await readFile(fileURLToPath(import.meta.url))),
  readback: 'Preattached actual page fetch clones, bound to installed DOM generation and completion. No independent reads, response substitution or artificial response delay.',
  privacy: 'All files PRIVATE. Originals may contain native identifiers. Only bounded clips are admission candidates; no masking or injected styles.',
  captures: [], comparisons: [], assets: [], timings: [], errors: [], transport_failures: [], metadata_receipts: [], owners: [],
  cleanup: { label: 'only collector-owned sessions retired', available: false },
  stop: { label: 'collector browser stopped; backend deliberately left running', available: false },
  backend_after_close: { label: 'production backend remains live', available: false },
};
const persist = () => writeFile(join(output, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, { mode: 0o600 });
const readPosts = Object.fromEntries(['market-data', 'visualization', 'visualization/ack', 'ladder', 'candles',
  'positioning', 'costs', 'proposal-risk', 'paper/query', 'paper/runs', 'paper/archive',
  'journal/query', 'alerts/query', 'alerts/evidence', 'context', 'research/query'].map(path => [path, true]));
const owners = [];
const pending = new Set();
const served = new Set();
let browser;
const api = await httpRequest.newContext({ baseURL: base.origin, timeout: 15_000, maxRedirects: 0 });
const issue = (stage, error) => manifest.errors.push({ stage, error: String(error?.stack ?? error) });
function track(promise, stage) {
  const task = promise.catch(error => issue(stage, error)).finally(() => pending.delete(task));
  pending.add(task);
}
async function drain() {
  const { promise, reject } = Promise.withResolvers();
  const timer = setTimeout(() => reject(new Error('Collector receipt drain exceeded 10 seconds')), 10_000);
  try { await Promise.race([Promise.all([...pending]), promise]); }
  finally { clearTimeout(timer); }
}
async function step(label, action) {
  const started = performance.now();
  let available = false;
  try { const result = await action(); available = true; return result; }
  finally { manifest.timings.push({ label, available, elapsed_ms: Math.round((performance.now() - started) * 1000) / 1000 }); }
}
function conditionalRevalidation(receipt, requests, receipts) {
  const previous = receipt?.previous;
  const request = requests.get(`${receipt?.url}\n${receipt?.generation}`);
  const representation = receipts.find(candidate => candidate.url === previous?.url
    && candidate.generation === previous?.generation);
  return receipt?.phase === 'received' && receipt.method === 'GET' && receipt.status === 304 && !receipt.error
    // Chromium may expose a non-null ReadableStream for an empty 304.
    // Only a successfully consumed clone proves emptiness; a stream handle does not.
    && typeof receipt.null_body === 'boolean' && receipt.body_bytes === 0 && receipt.response_url === receipt.url
    && request?.method === 'GET' && request.if_none_match === receipt.if_none_match
    && previous?.url === receipt.url && previous.response_url === receipt.url
    && previous.status === 200 && previous.body_bytes > 0 && previous.body_sha256
    && Number.isSafeInteger(previous.generation) && previous.generation < receipt.generation
    && representation?.phase === 'received' && !representation.error && representation.status === 200
    && representation.response_url === receipt.url && representation.body_bytes === previous.body_bytes
    && representation.body_sha256 === previous.body_sha256 && representation.headers.etag === previous.etag
    && previous.etag && receipt.if_none_match === previous.etag && receipt.headers.etag === previous.etag;
}
function classifyTransport(owner) {
  for (const [url, count] of owner.metadataRequests) {
    if (owner.metadata.filter(receipt => receipt.url === url).length !== count) {
      issue(`${owner.label}:metadata-correlation`, `${url}: page fetch generations do not match actual browser requests`);
    }
  }
  for (const failure of manifest.transport_failures.filter(failure => failure.owner === owner.label && !failure.classified)) {
    const receipt = owner.metadata.find(receipt => receipt.url === failure.url && receipt.generation === failure.generation);
    const revalidated = failure.method === 'GET' && failure.error === 'net::ERR_ABORTED'
      && failure.if_none_match === receipt?.if_none_match && conditionalRevalidation(receipt, owner.metadataNetwork, owner.metadata);
    failure.classified = true;
    failure.conditional_revalidation = !!revalidated;
    failure.receipt = receipt ?? null;
    if (revalidated) failure.label = 'actual conditional GET received 304; consumed zero-byte clone; exact prior representation and ETag matched (stream nullness recorded, not inferred)';
    else if (!failure.expectedDisposal) issue(`${owner.label}:requestfailed`, `${failure.method} ${failure.url}: ${failure.error}`);
  }
  for (const receipt of owner.metadata) {
    receipt.conditional_revalidation = !!conditionalRevalidation(receipt, owner.metadataNetwork, owner.metadata);
    receipt.actual_request = owner.metadataNetwork.get(`${receipt.url}\n${receipt.generation}`) ?? null;
    if (receipt.status === 304) receipt.classification = receipt.conditional_revalidation
      ? 'verified empty conditional response reusing exact prior 200 representation'
      : 'unproven conditional response; qualification failure';
    if (receipt.phase === 'received' && (receipt.response_url !== receipt.url || ![200, 304].includes(receipt.status))) {
      issue(`${owner.label}:metadata-endpoint`, `${receipt.url}: unexpected response URL or HTTP ${receipt.status}`);
    }
    if (receipt.status === 304 && !receipt.conditional_revalidation) {
      issue(`${owner.label}:metadata-revalidation`, `${receipt.url}: conditional 304 lacks actual request, exact prior representation/ETag/URL or consumed zero-byte body evidence`);
    }
    if (receipt.phase === 'requested') issue(`${owner.label}:metadata-receipt`, `${receipt.url}: no actual page response receipt before disposal`);
    if (receipt.error && !manifest.transport_failures.some(failure => failure.owner === owner.label
      && failure.url === receipt.url && failure.generation === receipt.generation && failure.expectedDisposal)) {
      issue(`${owner.label}:metadata-receipt`, `${receipt.url}: ${receipt.error}`);
    }
  }
}
async function createOwner(label, narrow = false) {
  const context = await browser.newContext({ baseURL: base.origin,
    viewport: narrow ? { width: 390, height: 932 } : { width: 1440, height: 1000 },
    reducedMotion: narrow ? 'reduce' : 'no-preference', colorScheme: 'dark' });
  const owner = { label, context, page: await context.newPage(), ids: new Set(), creates: 0,
    sockets: 0, mutations: [], paper: [], views: [], metadata: [], metadataRequests: new Map(), metadataNetwork: new Map(),
    requestGenerations: new WeakMap(), closed: false, frame: null };
  owners.push(owner);
  await owner.page.exposeBinding('__pr8ViewReceipt', (_source, receipt) => { owner.views.push(receipt); });
  await owner.page.exposeBinding('__pr8MetadataReceipt', (_source, receipt) => {
    const index = owner.metadata.findIndex(prior => prior.url === receipt.url && prior.generation === receipt.generation);
    if (index < 0) owner.metadata.push(receipt);
    else owner.metadata[index] = receipt;
  });
  await owner.page.addInitScript(() => {
    const report = window.__pr8ViewReceipt;
    const metadataReport = window.__pr8MetadataReceipt;
    const original = window.fetch;
    const generations = new Map(), received = new Map();
    window.fetch = function (...args) {
      const input = args[0], init = args[1];
      const url = new URL(input instanceof Request ? input.url : String(input), location.href).href;
      const method = (init?.method ?? (input instanceof Request ? input.method : 'GET')).toUpperCase();
      const metadata = method === 'GET' && new URL(url).origin === location.origin
        && ['/api/v1/sources', '/api/v1/instruments'].includes(new URL(url).pathname);
      let observation;
      if (metadata) {
        const generation = (generations.get(url) ?? 0) + 1;
        generations.set(url, generation);
        observation = { url, method, generation, phase: 'requested',
          if_none_match: new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined)).get('if-none-match'),
          previous: received.get(url) ?? null };
        void metadataReport(observation);
      }
      const pending = original.apply(this, args);
      if (observation) {
        void pending.then(async response => {
          const receipt = { ...observation, phase: 'received', status: response.status, response_url: response.url,
            headers: Object.fromEntries(response.headers), null_body: response.body === null };
          try {
            const body = await response.clone().arrayBuffer();
            receipt.body_bytes = body.byteLength;
            if (response.status === 200) {
              JSON.parse(new TextDecoder().decode(body));
              receipt.body_sha256 = [...new Uint8Array(await crypto.subtle.digest('SHA-256', body))]
                .map(byte => byte.toString(16).padStart(2, '0')).join('');
              received.set(url, { url, response_url: response.url, generation: observation.generation, status: response.status,
                etag: response.headers.get('etag'), body_bytes: body.byteLength, body_sha256: receipt.body_sha256 });
            }
          } catch (error) { receipt.error = String(error); }
          await metadataReport(receipt);
        }, error => metadataReport({ ...observation, phase: 'rejected', error: String(error) }));
      }
      if (new URL(url).pathname === '/api/v1/intelligence/view') {
        // Observe only a tee; preserve the original promise/response and signal.
        // No duplicate request, response substitution, delay, retry or UI write.
        void pending.then(async response => {
          let receipt;
          try { receipt = { url, status: response.status, body: await response.clone().text() }; }
          catch (error) { receipt = { url, status: response.status, error: String(error) }; }
          await report(receipt);
        }, error => report({ url, status: 0, error: String(error) }));
      }
      return pending;
    };
  });
  await context.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    const endpoint = url.pathname.replace(/^\/api\/v1\//, '');
    let allowed = url.origin === base.origin;
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())) {
      allowed &&= request.method() === 'POST' && (readPosts[endpoint]
        || endpoint === 'sessions' && request.postDataJSON()?.mode === 'demo')
        || request.method() === 'DELETE' && endpoint.startsWith('sessions/') && owner.ids.has(decodeURIComponent(endpoint.slice(9)));
    }
    if (!allowed) { issue('blocked-request', `${request.method()} ${url.pathname}`); await route.abort('blockedbyclient'); }
    else await route.continue();
  });
  await context.routeWebSocket('**', route => {
    const url = new URL(route.url());
    if (url.origin !== base.origin.replace(/^http:/, 'ws:') || url.pathname !== '/api/v1/stream') {
      issue('blocked-websocket', url.pathname); route.close(); return;
    }
    owner.sockets++;
    route.connectToServer(); // Unmodified production stream; no message substitution.
  });
  owner.page.on('pageerror', error => issue(`${label}:pageerror`, error));
  owner.page.on('console', message => { if (message.type() === 'error') issue(`${label}:console`, message.text()); });
  owner.page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (request.method() === 'GET' && ['/api/v1/sources', '/api/v1/instruments'].includes(path)) {
      const generation = (owner.metadataRequests.get(request.url()) ?? 0) + 1;
      owner.metadataRequests.set(request.url(), generation);
      owner.requestGenerations.set(request, generation);
      owner.metadataNetwork.set(`${request.url()}\n${generation}`, { method: request.method(),
        url: request.url(), generation, if_none_match: request.headers()['if-none-match'] ?? null });
    }
    if (path.startsWith('/api/v1/paper')) owner.paper.push(`${request.method()} ${path}`);
    if (path.startsWith('/api/v1/') && !['GET', 'HEAD', 'OPTIONS'].includes(request.method())
      && !(request.method() === 'POST' && readPosts[path.slice(8)])) owner.mutations.push(`${request.method()} ${path}`);
    if (path === '/api/v1/sessions' && request.method() === 'POST') owner.creates++;
  });
  owner.page.on('requestfailed', request => {
    const path = new URL(request.url()).pathname;
    const error = request.failure()?.errorText ?? 'unavailable failure reason';
    const readOnly = request.method() === 'GET' || request.method() === 'POST' && readPosts[path.slice(8)];
    const expectedDisposal = !!owner.retiring && readOnly && /ERR_ABORTED/.test(error);
    manifest.transport_failures.push({ owner: label, path, url: request.url(), method: request.method(),
      if_none_match: request.headers()['if-none-match'] ?? null,
      generation: owner.requestGenerations.get(request) ?? null, error, available: false,
      label: expectedDisposal ? 'read cancelled during owned browser disposal' : 'unclassified failed browser request', expectedDisposal });
    // Receipt and requestfailed events can arrive in either order. Classify only
    // after the owned page has finished; retain every adverse event in the ledger.
  });
  owner.page.on('response', response => {
    const url = new URL(response.url()), request = response.request();
    if (response.status() >= 400) issue(`${label}:http`, `${request.method()} ${url.pathname}: ${response.status()}`);
    if (url.pathname === '/api/v1/sessions' && request.method() === 'POST' && response.ok()) {
      track(response.json().then(frame => { owner.ids.add(frame.session_id); }), `${label}:session-receipt`);
    }
    if (url.origin === base.origin && ['script', 'stylesheet'].includes(request.resourceType()) && response.ok()) {
      track(response.body().then(bytes => {
        const digest = sha(bytes), key = `${url.pathname}:${digest}`;
        if (!served.has(key)) {
          served.add(key);
          manifest.assets.push({ path: url.pathname, type: request.resourceType(), bytes: bytes.length, sha256: digest });
        }
      }), `${label}:served-asset`);
    }
  });
  const catalogHTTP = await api.get('/api/v1/instruments');
  assert(catalogHTTP.ok(), 'Native instrument catalog unavailable');
  const source = (await catalogHTTP.json()).sources.find(source => source.mode === 'demo' && source.status === 'ready');
  assert(source, 'Ready offline native demo required; collector never creates live sources');
  const created = owner.page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/sessions'
    && response.request().method() === 'POST' && response.ok());
  await owner.page.goto(`/?source=${encodeURIComponent(source.id)}`);
  owner.frame = await (await created).json();
  owner.ids.add(owner.frame.session_id);
  assert.equal(owner.frame.status, 'paused');
  await expect(owner.page.locator('.status')).toContainText(/Connected/i);
  await expect(owner.page.getByRole('button', { name: 'Play', exact: true })).toBeEnabled();
  assert.equal(owner.creates, 1);
  assert.equal(owner.sockets, 1);
  owner.baseline = { mutations: [...owner.mutations], paper: [...owner.paper], sockets: owner.sockets };
  manifest.owners.push({ label, evidence: 'independent native paused demo owner', cleanup: { label: `${label} retired`, available: false } });
  return owner;
}
async function unchanged(owner) {
  const response = await api.get(`/api/v1/sessions/${encodeURIComponent(owner.frame.session_id)}`);
  assert(response.ok(), 'Owned paused native session disappeared');
  const frame = await response.json();
  for (const key of ['session_id', 'generation', 'selection', 'source', 'status']) assert.deepEqual(frame[key], owner.frame[key], `${owner.label}: ${key} changed`);
  assert.deepEqual(frame.replay?.cursor, owner.frame.replay?.cursor, 'Native paused cursor changed');
  assert.equal(owner.creates, 1, 'Extra native session');
  assert.deepEqual({ mutations: owner.mutations, paper: owner.paper, sockets: owner.sockets }, owner.baseline,
    'Intelligence added a mutation, Paper request or WebSocket');
}
async function task(page, name) {
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
  await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
}
async function activate(owner, action) {
  const start = owner.views.length;
  const pendingView = owner.page.waitForRequest(request =>
    new URL(request.url()).pathname === '/api/v1/intelligence/view' && request.method() === 'GET');
  await action();
  const request = await pendingView;
  const url = new URL(request.url()), generation = url.searchParams.get('generation');
  assert(generation, 'Actual browser request must identify its generation');
  const surface = owner.page.getByTestId('intelligence-workbench');
  await expect(surface).toHaveAttribute('data-generation', generation);
  await expect(surface).toHaveAttribute('aria-busy', 'false');
  await expect.poll(() => owner.views.some((receipt, index) => index >= start && receipt.url === request.url())).toBe(true);
  const read = owner.views.find((receipt, index) => index >= start && receipt.url === request.url());
  assert.equal(read.error, undefined, 'Actual page fetch clone failed; no retry or fallback is permitted');
  assert.equal(read.status, 200);
  const bytes = Buffer.from(read.body, 'utf8'), view = JSON.parse(read.body);
  assert.equal(view.generation, generation);
  const receipt = `${owner.label}-${owner.receiptCount = (owner.receiptCount ?? 0) + 1}.json`;
  await writeFile(join(output, 'receipts', receipt), bytes, { mode: 0o600 });
  owner.receipt = { path: `receipts/${receipt}`, sha256: sha(bytes), status: read.status,
    request: url.pathname + url.search, applied_generation: generation,
    evidence: 'ordinary actual page fetch clone; UI-applied and complete; no added delay or independent read' };
  assert.equal(view.schema, 'market-intelligence.v1');
  assert.equal(view.status, 'ready', `Populated gate requires an actual catalog: ${view.reason}`);
  assert.match(view.evidence, /controlled/i, 'This collector admits only controlled software evidence, never market evidence');
  assert.match(view.bundle, /^[0-9a-f]{64}$/);
  await expect(owner.page.getByTestId('intelligence-workbench')).toHaveAttribute('data-bundle', view.bundle);
  return view;
}
// Bound parsing and cross-products without rounding native economics to Number.
// Keep the source spelling in receipts/labels; reduction is unnecessary for ordering.
function exactRational(value) {
  assert(typeof value === 'string' && value.length > 0 && value.length <= 1024,
    'Native economic value must be a bounded exact string');
  let numerator, denominator;
  if (value.includes('/')) {
    assert(/^[+-]?\d+\/[+-]?\d+$/.test(value), `Invalid native rational: ${value}`);
    const parts = value.split('/');
    numerator = BigInt(parts[0]); denominator = BigInt(parts[1]);
    assert(denominator !== 0n, 'Native rational denominator must be nonzero');
  } else {
    assert(/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value), `Invalid native decimal: ${value}`);
    const unsigned = value.replace(/^[+-]/, ''), [whole, fraction = ''] = unsigned.split('.');
    numerator = BigInt(`${whole || '0'}${fraction}`) * (value.startsWith('-') ? -1n : 1n);
    denominator = 10n ** BigInt(fraction.length);
  }
  if (denominator < 0n) { numerator = -numerator; denominator = -denominator; }
  return { numerator, denominator };
}
function compareRationals(left, right) {
  const difference = left.numerator * right.denominator - right.numerator * left.denominator;
  return difference < 0n ? -1 : difference > 0n ? 1 : 0;
}
const markFor = (page, key) => page.getByTestId('intelligence-plot')
  .locator(`[data-intelligence-key=${JSON.stringify(key)}]`);
async function selectedEvidence(page, lane, key) {
  const row = lane.rows.find(row => row.key === key);
  assert(row, 'Selected identity must have an actual server row');
  const surface = page.getByTestId('intelligence-workbench');
  await expect(page.getByTestId('intelligence-selected').locator('.intelligence-row-key')).toHaveText(key);
  const selected = await surface.evaluate(node => {
    const inspector = node.querySelector('[data-testid="intelligence-selected"]');
    return {
      rows: [...node.querySelectorAll('[data-testid="intelligence-exact"] tbody tr[data-selected="true"]')]
        .map(row => row.querySelector('button').getAttribute('aria-label')),
      key: inspector.querySelector('.intelligence-row-key').textContent,
      values: [...inspector.querySelectorAll('.intelligence-selected-values dd')].map(cell => cell.textContent),
      provenance: [...inspector.querySelectorAll('.intelligence-row-provenance dd')].map(cell => cell.textContent),
      marks: [...node.querySelectorAll('[data-intelligence-key][aria-pressed="true"]')]
        .map(mark => mark.getAttribute('data-intelligence-key')),
    };
  });
  assert.deepEqual(selected.rows, [`Inspect ${key}`]);
  assert.equal(selected.key, key);
  assert.deepEqual(selected.values, row.values.map(value => value ?? 'Unavailable'),
    'Inspector must equal the exact native row before and after interaction');
  assert.deepEqual(selected.provenance,
    [row.source, row.valid_ns ?? 'Not supplied', row.known_ns ?? 'Not supplied', row.reason ?? 'No additional row reason supplied']);
  if (lane.tiles.some(tile => tile.key === key)) assert.deepEqual(selected.marks, [key]);
}
async function panelEvidence(page) {
  // A single native DOM read retains every ordered label and glyph, including
  // coincident native prices. No label is keyed/deduplicated by its price.
  return page.getByTestId('intelligence-plot').locator('.intelligence-plot-panel:visible').evaluateAll(panels =>
    panels.map(panel => {
      const svg = panel.querySelector('svg');
      return {
        label: panel.getAttribute('aria-label'), svg_label: svg.getAttribute('aria-label'),
        text: panel.textContent,
        labels: [...panel.querySelectorAll('[title], time, .intelligence-plot-axis-title, .intelligence-plot-legend li')]
          .map(node => ({ text: node.textContent, title: node.getAttribute('title') })),
        marks: [...svg.querySelectorAll('[data-intelligence-key]')].map(mark => {
          const glyph = mark.querySelector('.intelligence-plot-glyph');
          const box = glyph.getBBox(), matrix = svg.getCTM().inverse().multiply(glyph.getCTM());
          const a = new DOMPoint(box.x, box.y).matrixTransform(matrix);
          const b = new DOMPoint(box.x + box.width, box.y + box.height).matrixTransform(matrix);
          return { key: mark.getAttribute('data-intelligence-key'), label: mark.getAttribute('aria-label'),
            title: mark.querySelector('title')?.textContent, state: mark.getAttribute('data-state'),
            geometry: { x: a.x, y: a.y, width: b.x - a.x, height: b.y - a.y,
              opacity: Number(glyph.getAttribute('fill-opacity')) } };
        }),
        ticks: [...panel.querySelectorAll('time[data-intelligence-tick-key]')].map(node => {
          const point = new DOMPoint(60 + Number(node.dataset.normalizedX), 0).matrixTransform(svg.getScreenCTM());
          return { key: node.dataset.intelligenceTickKey, label: node.textContent, title: node.getAttribute('title'),
            x: Number(node.dataset.normalizedX), start_ns: node.dataset.timeNs,
            anchor: node.offsetParent.getBoundingClientRect().left + node.offsetLeft, expected_anchor: point.x };
        }),
      };
    }));
}
async function compareTicks(owner, lane, panels = null) {
  const ticks = (panels ?? await panelEvidence(owner.page)).flatMap(panel => panel.ticks);
  assert(ticks.length > 0, 'Visible chart requires source-linked UTC ticks');
  const tiles = new Map(lane.tiles.map(tile => [tile.key, tile])), rows = new Map(lane.rows.map(row => [row.key, row]));
  const column = lane.columns.findIndex(column => ['start_ns', 'time_start_ns'].includes(column.toLowerCase().replaceAll(' ', '_')));
  assert(column >= 0);
  for (const tick of ticks) {
    const tile = tiles.get(tick.key), row = rows.get(tick.key);
    assert(tile && row);
    assert.equal(tick.start_ns, row.values[column], 'Tick time must come from its exact server row');
    assert.equal(tick.x, tile.x, 'Tick must use the server sample coordinate, not the page edge');
    assert(Math.abs(tick.anchor - tick.expected_anchor) <= 1.5, 'Rendered UTC tick anchor differs from the actual sample position');
  }
  return ticks;
}
async function compareZones(owner, lane) {
  const page = owner.page, plot = page.getByTestId('intelligence-plot');
  const selector = plot.getByRole('combobox', { name: 'Separate view', exact: true });
  const control = await selector.evaluateAll(nodes => nodes.map(node => ({
    value: node.value, options: [...node.options].map(option => ({ value: option.value, label: option.label })),
  })));
  assert(control.length <= 1);
  const options = control[0]?.options ?? [{ value: null, label: 'Single native panel' }];
  if (lane.id === 'zones') assert(options.length > 1, 'Zones require separate native alternatives');
  assert.equal(new Set(options.map(option => option.value)).size, options.length);
  const initial = control[0]?.value ?? null;
  const columns = new Map(lane.columns.map((column, index) => [column.toLowerCase().replaceAll(' ', '_'), index]));
  const cell = (row, column) => {
    assert(columns.has(column), `Missing native bin column: ${column}`);
    const value = row.values[columns.get(column)];
    assert(value !== null && value !== undefined, `Missing native bin value: ${column}`);
    return value;
  };
  const seen = new Set(), alternatives = [];
  const rows = new Map(lane.rows.map(row => [row.key, row])), tiles = new Map(lane.tiles.map(tile => [tile.key, tile]));
  const masses = new Map();
  if (lane.id === 'zones') await expect(plot).toContainText(/alternatives.*(?:never additive|not additive)/i);
  // Start with a genuine change, so synchronization cannot be hidden by a later mark click.
  const ordered = [...options.filter(option => option.value !== initial), ...options.filter(option => option.value === initial)];
  for (const option of ordered) {
    const beforeKey = await page.getByTestId('intelligence-selected').locator('.intelligence-row-key').textContent();
    await selectedEvidence(page, lane, beforeKey);
    const identity = option.value === null ? null : JSON.parse(option.value)[5];
    const expectedKeys = identity ? lane.tiles.filter(tile => tile.series === identity[0]
      && rows.get(tile.key)?.source === identity[1]
      && cell(rows.get(tile.key), 'price_unit') === identity[2]).map(tile => tile.key) : null;
    if (option.value !== null) {
      assert(expectedKeys?.length, 'Requested alternative must have native identities before interaction');
      await keyboardTo(page, selector);
      await selector.selectOption(option.value);
      await expect(selector).toHaveValue(option.value);
      await expect(markFor(page, expectedKeys[0])).toBeVisible();
      await selectedEvidence(page, lane, expectedKeys[0]);
      await expect(selector).toBeFocused();
    }
    const panels = await panelEvidence(page);
    assert.equal(panels.length, 1, 'Exactly one native histogram panel must be visible');
    assert.match(panels[0].svg_label, /time × price; intensity/);
    const keys = panels[0].marks.map(mark => mark.key);
    assert(keys.length > 0, 'Each alternative requires native bin marks');
    if (expectedKeys) assert.deepEqual([...keys].sort(), [...expectedKeys].sort(),
      'Applied panel must contain exactly the requested native series/source');
    const automaticKey = await page.getByTestId('intelligence-selected').locator('.intelligence-row-key').textContent();
    if (option.value !== null) assert(keys.includes(automaticKey), 'Separate view must synchronize inspector immediately, before any chart click');
    await selectedEvidence(page, lane, automaticKey);
    let fence;
    const bins = [];
    for (const observed of panels[0].marks) {
      const key = observed.key, mark = markFor(page, key);
      const tile = tiles.get(key), row = rows.get(key);
      assert(tile && row && !seen.has(key), 'Bin must link once to its native tile and row, never a duplicated aggregate');
      seen.add(key);
      const bounds = { start_ns: cell(row, 'time_start_ns'), end_ns: cell(row, 'time_end_ns'),
        price_low: cell(row, 'price_low'), price_high: cell(row, 'price_high') };
      assert(BigInt(bounds.start_ns) < BigInt(bounds.end_ns), 'Native time bounds must remain ordered');
      assert(compareRationals(exactRational(bounds.price_low), exactRational(bounds.price_high)) < 0,
        'Native price bounds must remain exactly ordered');
      assert.equal(tile.value, cell(row, lane.id === 'forced' ? 'value' : 'base_size'));
      masses.set(key, exactRational(tile.value));
      assert.equal(observed.label, observed.title, 'Accessible and tooltip evidence must retain the same complete native label');
      assert(observed.label.includes(`price [${bounds.price_low}, ${bounds.price_high}) ${cell(row, 'price_unit')}; `),
        'Every bin label must retain its full native rational/decimal price interval');
      assert(observed.label.includes(`; ${tile.value} ${cell(row, 'unit')}; `),
        'Every bin label must retain its full native mass and unit');
      assert(observed.label.includes(`exact interval [${bounds.start_ns}, ${bounds.end_ns}) ns`));
      assert(observed.label.includes(row.source) && observed.label.endsWith(`series ${tile.series}`));
      const nativeIdentity = [tile.series, cell(row, 'side'), row.source, cell(row, 'unit'), cell(row, 'price_unit')];
      if (fence) assert.deepEqual(nativeIdentity, fence, 'Alternative/source/side/unit fences must remain separate');
      else fence = nativeIdentity;
      for (const coordinate of ['x0', 'x1', 'y0', 'y1']) assert(Number.isInteger(tile[coordinate])
        && tile[coordinate] >= 0 && tile[coordinate] <= 1000, 'Histogram requires complete native normalized extents');
      assert(tile.x0 <= tile.x && tile.x <= tile.x1 && tile.y0 <= tile.y && tile.y <= tile.y1);
      const geometry = observed.geometry;
      const expected = { x: 60 + tile.x0, y: 20 + (1000 - tile.y1) * 0.26,
        width: tile.x1 - tile.x0, height: (tile.y1 - tile.y0) * 0.26, opacity: tile.magnitude / 1000 };
      for (const field of Object.keys(expected)) assert(Math.abs(geometry[field] - expected[field]) < 0.001,
        `Native ${field} extent/intensity must not be inflated by the independent hit target`);
      assert.equal(observed.state, tile.state);
      // Click the actual fixed inspection target, not the center of a possibly
      // overlapping, wide native glyph bounding box. Never force an event.
      await mark.locator('.intelligence-plot-hit').click();
      await selectedEvidence(page, lane, key);
      await expect(mark).toBeFocused();
      if (option.value !== null) await expect(selector).toHaveValue(option.value);
      bins.push({ key, label: observed.label, title: observed.title, ...bounds,
        mass: tile.value, magnitude: tile.magnitude, state: tile.state, geometry });
    }
    alternatives.push({ label: option.label, identity: fence, before_key: beforeKey, automatic_key: automaticKey,
      panels, ticks: await compareTicks(owner, lane, panels), bins });
  }
  assert.equal(seen.size, lane.tiles.length, 'Every native bin must appear in exactly one selectable alternative');
  assert.equal(new Set(alternatives.map(alternative => JSON.stringify(alternative.identity))).size, alternatives.length);
  if (lane.id === 'zones') {
    const bins = alternatives.flatMap(alternative => alternative.bins);
    const orderedMass = [...bins].sort((a, b) => compareRationals(masses.get(a.key), masses.get(b.key)));
    assert(compareRationals(masses.get(orderedMass.at(-1).key), masses.get(orderedMass[0].key)) > 0,
      'Controlled bins must exercise exactly unequal native mass');
    assert(orderedMass.at(-1).geometry.opacity > orderedMass[0].geometry.opacity,
      'Unequal native masses must be visibly discriminable in actual glyph intensity');
  }
  return alternatives;
}
async function compare(owner, view, id) {
  const lane = view.lanes.find(lane => lane.id === id);
  assert(lane?.rows.length, `${id}: missing actual populated native rows`);
  await owner.page.getByTestId(`intelligence-lane-${id}`).click();
  const surface = owner.page.getByTestId('intelligence-workbench');
  await expect(surface).toHaveAttribute('data-lane', id);
  const table = owner.page.getByTestId('intelligence-exact');
  await expect(table.locator('tbody tr')).toHaveCount(lane.rows.length);
  const exact = await table.evaluate(node => ({
    columns: [...node.querySelectorAll('thead th')].map(cell => cell.textContent.trim()),
    rows: [...node.querySelectorAll('tbody tr')].map(row => ({
      key: row.querySelector('th button').textContent,
      label: row.querySelector('th button').getAttribute('aria-label'),
      cells: [...row.querySelectorAll('td')].map(cell => cell.textContent.trim()),
    })),
  }));
  assert.deepEqual(exact.columns, ['Inspect row', ...lane.columns, 'Status', 'Source', 'Valid UTC ns', 'Known UTC ns', 'Reason / limits']);
  assert.deepEqual(exact.rows, lane.rows.map(row => ({
    key: row.key, label: `Inspect ${row.key}`,
    cells: [...row.values.map(value => value ?? 'Unavailable'), row.status, row.source,
      row.valid_ns ?? 'Not supplied', row.known_ns ?? 'Not supplied', row.reason ?? '—'],
  })), `${id}: ordered native column/value alignment`);
  await expect(surface).toContainText(lane.unit);
  await expect(surface).toContainText(lane.source);
  if (id === 'flow') {
    const panels = await panelEvidence(owner.page), keys = panels.flatMap(panel => panel.marks.map(mark => mark.key));
    const tiles = new Set(lane.tiles.map(tile => tile.key));
    assert(keys.length > 0 && new Set(keys).size === keys.length, 'Flow marks must have unique native identities');
    for (const key of keys) assert(tiles.has(key), 'Flow mark must refer to an actual native tile');
    owner.flowPanels = panels;
    owner.tickComparison = await compareTicks(owner, lane, panels);
  }
  if (['zones', 'forced', 'thresholds'].includes(id)) owner.zoneComparison = await compareZones(owner, lane);
  manifest.comparisons.push({ owner: owner.label, lane: id, bundle: view.bundle, generation: view.generation, receipt: owner.receipt,
    rows: lane.rows.length, exact_cells: lane.rows.reduce((sum, row) => sum + row.values.filter(value => value !== null).length, 0),
    unit: lane.unit, source: lane.source, status: lane.status, available: true,
    exact_table: exact,
    ...(id === 'flow' ? { panels: owner.flowPanels, ticks: owner.tickComparison } : {}),
    ...(['zones', 'forced', 'thresholds'].includes(id) ? { alternatives: owner.zoneComparison } : {}) });
  return lane;
}
async function keyboardTo(page, target) {
  for (let index = 0; index < 250; index++) {
    if (await target.evaluate(node => node === document.activeElement)) return;
    await page.keyboard.press('Tab');
  }
  throw new Error('Actual keyboard traversal cannot reach exact inspection control');
}
async function narrowScroll(owner) {
  const page = owner.page;
  const port = page.getByTestId('intelligence-plot').locator('.intelligence-plot-scroll:visible').first();
  await expect(port).toHaveAttribute('role', 'region');
  await expect(port).toHaveAttribute('tabindex', '0');
  const dimensions = await port.evaluate(node => ({ width: node.clientWidth, scroll_width: node.scrollWidth, left: node.scrollLeft }));
  assert(dimensions.scroll_width > dimensions.width, '390px view must retain a genuinely scrollable chart, not shrink every mark');
  await port.hover();
  await page.mouse.wheel(320, 0);
  await expect.poll(() => port.evaluate(node => node.scrollLeft)).toBeGreaterThan(dimensions.left);
  const afterWheel = await port.evaluate(node => node.scrollLeft);
  await keyboardTo(page, port);
  await page.keyboard.press('ArrowLeft');
  await expect.poll(() => port.evaluate(node => node.scrollLeft)).toBeLessThan(afterWheel);
  const afterKeyboard = await port.evaluate(node => node.scrollLeft);
  const documentBounds = await page.evaluate(() => ({ width: document.documentElement.clientWidth,
    scroll_width: document.documentElement.scrollWidth, x: scrollX }));
  assert(documentBounds.scroll_width <= documentBounds.width && documentBounds.x === 0, 'Only the chart may scroll horizontally');
  manifest.comparisons.push({ owner: owner.label, operation: 'actual chart-local wheel and keyboard scroll', available: true,
    viewport: page.viewportSize(), dimensions, after_wheel: afterWheel, after_keyboard: afterKeyboard, document: documentBounds });
}
async function capture(owner, label, target = owner.page.getByTestId('intelligence-plot'), requireChart = false) {
  await unchanged(owner);
  await target.evaluate(node => node.scrollIntoView({ block: 'start', inline: 'start', behavior: 'instant' }));
  await owner.page.evaluate(() => document.fonts.ready);
  const viewport = owner.page.viewportSize();
  assert.deepEqual(viewport, owner.label === 'narrow-reduced-motion' ? { width: 390, height: 932 } : { width: 1440, height: 1000 },
    'Owner image registration requires a stable viewport');
  const layout = await owner.page.evaluate(() => ({ inner_width: innerWidth, inner_height: innerHeight,
    client_width: document.documentElement.clientWidth, root_scroll_width: document.documentElement.scrollWidth }));
  assert.equal(layout.inner_width, viewport.width, 'Actual browser width differs from registered width');
  assert(layout.root_scroll_width <= layout.client_width, 'Root horizontal overflow is not admissible');
  const clip = await target.evaluate(node => {
    const bounds = node.getBoundingClientRect();
    let left = Math.max(0, bounds.left), top = Math.max(0, bounds.top);
    let right = Math.min(innerWidth, bounds.right), bottom = Math.min(innerHeight, bounds.bottom);
    for (let parent = node.parentElement; parent; parent = parent.parentElement) {
      const style = getComputedStyle(parent), rect = parent.getBoundingClientRect();
      if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) {
        left = Math.max(left, rect.left); right = Math.min(right, rect.right);
      }
      if (/(auto|scroll|hidden|clip)/.test(style.overflowY)) {
        top = Math.max(top, rect.top); bottom = Math.min(bottom, rect.bottom);
      }
    }
    return { x: left, y: top, width: right - left, height: bottom - top };
  });
  assert(clip.width > 100 && clip.height > 100, 'Controlled surface clip is not visible');
  const chartVisibility = await owner.page.getByTestId('intelligence-plot').locator('svg:visible').evaluateAll((nodes, rect) =>
    nodes.map(node => {
      const bounds = node.getBoundingClientRect();
      const width = Math.max(0, Math.min(bounds.right, rect.x + rect.width) - Math.max(bounds.left, rect.x));
      const height = Math.max(0, Math.min(bounds.bottom, rect.y + rect.height) - Math.max(bounds.top, rect.y));
      return { label: node.getAttribute('aria-label'), width: bounds.width, height: bounds.height,
        clipped_width: width, clipped_height: height, fully_visible: width >= bounds.width && height >= bounds.height };
    }), clip);
  if (requireChart) assert(chartVisibility.some(chart => chart.clipped_width > 100 && chart.clipped_height > 100),
    'Research context capture must include an actual chart, not only prose');
  // Inspect only visible text rectangles intersecting the real clip. No DOM/CSS,
  // app state, masking, or economic values are changed to manufacture an image.
  const visible = await owner.page.evaluate(rect => {
    const texts = [], walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.parentElement || ['SCRIPT', 'STYLE'].includes(node.parentElement.tagName)) continue;
      const range = document.createRange(); range.selectNodeContents(node);
      // Chromium can report text-range rectangles for the unpainted contents
      // of a closed disclosure. Its first summary, including private text, is visible.
      let hiddenByDisclosure = false;
      for (let parent = node.parentElement; parent; parent = parent.parentElement) {
        if (parent instanceof HTMLDetailsElement && !parent.open
            && !parent.querySelector(':scope > summary')?.contains(node)) {
          hiddenByDisclosure = true;
          break;
        }
      }
      if (hiddenByDisclosure) continue;
      if ([...range.getClientRects()].some(box => box.width > 0 && box.height > 0 && box.right > rect.x
        && box.left < rect.x + rect.width && box.bottom > rect.y && box.top < rect.y + rect.height)) texts.push(node.textContent);
    }
    return texts.join('\n');
  }, clip);
  assert(!/(?:https?:\/\/|file:\/\/|\/Users\/|\/private\/|\/var\/|\/tmp\/)/i.test(visible), 'Raw URL/path would enter admission clip');
  for (const owned of owners) for (const id of owned.ids) {
    assert(!visible.includes(id) && !visible.includes(id.slice(0, 8)), 'Native session identifier would enter admission clip');
  }
  assert(!/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/i.test(visible), 'Opaque identifier in admission clip');
  const partialFields = await target.locator('label, dt, dd, time, th, td').evaluateAll((nodes, rect) => nodes.flatMap(node => {
    const bounds = node.getBoundingClientRect();
    if (bounds.width <= 0 || bounds.height <= 0 || bounds.right <= rect.x || bounds.left >= rect.x + rect.width
      || bounds.bottom <= rect.y || bounds.top >= rect.y + rect.height) return [];
    const clipped = bounds.left < rect.x || bounds.right > rect.x + rect.width || bounds.top < rect.y
      || bounds.bottom > rect.y + rect.height || node.scrollWidth > node.clientWidth;
    return clipped ? [{ label: node.tagName === 'DD' ? node.previousElementSibling?.textContent : node.getAttribute('title') ?? node.textContent,
      text: node.textContent, status: 'partially clipped; this image does not prove the complete field' }] : [];
  }), clip);
  const originalPath = join(output, 'originals', `${label}.png`);
  const clippedPath = join(output, 'clips', `${label}.png`);
  const original = await owner.page.screenshot({ path: originalPath, fullPage: false });
  const clipped = await owner.page.screenshot({ path: clippedPath, clip });
  await chmod(originalPath, 0o600); await chmod(clippedPath, 0o600);
  manifest.captures.push({ label, original: `originals/${label}.png`, original_sha256: sha(original),
    clip: `clips/${label}.png`, clip_sha256: sha(clipped), geometry: clip, viewport, layout,
    original_scope: 'unaltered full registered viewport, not a full scrollable document',
    target: await target.getAttribute('aria-label') ?? await target.getAttribute('data-testid'),
    charts: chartVisibility, partial_fields: partialFields,
    current_state: { bundle: await owner.page.getByTestId('intelligence-workbench').getAttribute('data-bundle'),
      generation: await owner.page.getByTestId('intelligence-workbench').getAttribute('data-generation'),
      lane: await owner.page.getByTestId('intelligence-workbench').getAttribute('data-lane'),
      selected_key: await owner.page.getByTestId('intelligence-selected').locator('.intelligence-row-key').textContent() },
    admission: 'privacy-checked bounded controlled surface; private candidate, not automatically published',
    native_comparison: manifest.comparisons.length - 1, available: true });
  await unchanged(owner);
  await persist();
}
async function captureResearch(owner, view, id, label) {
  await compare(owner, view, id);
  // Keep the registered desktop viewport. Record partial chart visibility rather
  // than manufacturing a tall layout or claiming offscreen charts were captured.
  await capture(owner, label, owner.page.getByRole('main', { name: 'Research', exact: true }), true);
}
async function retire(owner) {
  if (owner.closed) return;
  await drain();
  try {
    await expect.poll(() => owner.metadata.every(receipt => receipt.phase !== 'requested'),
      { message: 'Actual metadata fetch observations must settle before disposal' }).toBe(true);
  } catch (error) {
    // Preserve the failed receipt gate, but still retire our native owner.
    issue(`${owner.label}:metadata-settlement`, error);
  }
  owner.retiring = true;
  await owner.page.close();
  await drain();
  assert.equal(owner.ids.size, owner.creates, 'Cannot claim cleanup: a created native owner lacks a decoded identity');
  for (const id of owner.ids) {
    const response = await api.delete(`/api/v1/sessions/${encodeURIComponent(id)}`);
    assert(response.ok() || response.status() === 404, 'Owned session retirement failed');
    assert.equal((await api.get(`/api/v1/sessions/${encodeURIComponent(id)}`)).status(), 404);
  }
  await owner.context.close();
  owner.closed = true;
  classifyTransport(owner);
  manifest.metadata_receipts.push(...owner.metadata.map(receipt => ({ owner: owner.label, ...receipt })));
  const entry = manifest.owners.find(entry => entry.label === owner.label);
  if (entry) entry.cleanup.available = true;
}

await persist();
try {
  browser = await chromium.launch({ headless: true });
  manifest.chromium = browser.version();
  const desktop = await step('desktop owner', () => createOwner('desktop'));
  await task(desktop.page, 'Research');
  const view = await step('Research Market intelligence', () => activate(desktop,
    () => desktop.page.getByRole('tab', { name: 'Market intelligence', exact: true }).click()));
  for (const [id, label] of [['flow', 'research-cvd'], ['datasets', 'research-source-grid'],
    ['cohort', 'research-cohort'], ['zones', 'research-zones-price-time']]) {
    await step(label, async () => {
      await compare(desktop, view, id);
      await capture(desktop, label, id === 'datasets' || id === 'cohort'
        ? desktop.page.getByRole('region', { name: 'Exact evidence page', exact: true })
        : desktop.page.getByTestId('intelligence-plot'));
    });
  }
  for (const [id, label] of [['flow', 'research-full-controlled'], ['forced', 'research-forced-liquidations'],
    ['thresholds', 'research-reported-thresholds']]) {
    await step(label, () => captureResearch(desktop, view, id, label));
  }
  await task(desktop.page, 'Microstructure');
  const direct = await activate(desktop, () => desktop.page.getByRole('button', { name: 'Cross-market CVD', exact: true }).click());
  assert.equal(direct.bundle, view.bundle);
  await compare(desktop, direct, 'flow');
  await capture(desktop, 'microstructure-cvd');
  const zones = await activate(desktop, () => desktop.page.getByRole('button', { name: 'Liquidation zones', exact: true }).click());
  assert.equal(zones.bundle, view.bundle);
  await compare(desktop, zones, 'zones');
  await capture(desktop, 'microstructure-liquidation');
  const observed = await activate(desktop, async () => {
    const basis = desktop.page.getByRole('combobox', { name: 'Time basis', exact: true });
    await basis.selectOption('observed');
    await expect(basis).toHaveValue('observed');
    await desktop.page.getByRole('button', { name: 'Apply view', exact: true }).click();
  });
  assert.equal(observed.bundle, view.bundle);
  assert.equal(observed.basis, 'observed');
  await compare(desktop, observed, 'flow');
  await capture(desktop, 'observed-venue-cvd');

  const narrow = await step('narrow independent owner', () => createOwner('narrow-reduced-motion', true));
  assert.notEqual(narrow.frame.session_id, desktop.frame.session_id);
  await task(narrow.page, 'Research');
  const narrowInitial = await activate(narrow, () => narrow.page.getByRole('tab', { name: 'Market intelligence', exact: true }).click());
  const narrowView = await activate(narrow, async () => {
    const basis = narrow.page.getByRole('combobox', { name: 'Time basis', exact: true });
    await basis.selectOption('observed');
    await expect(basis).toHaveValue('observed');
    await narrow.page.getByRole('button', { name: 'Apply view', exact: true }).click();
  });
  assert.equal(narrowView.bundle, narrowInitial.bundle);
  assert.equal(narrowView.basis, 'observed', '390px headless controls must apply the actual observed basis');
  await compare(narrow, narrowView, 'flow');
  assert(await narrow.page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches));
  await capture(narrow, 'narrow-current-controls', narrow.page.getByRole('form', { name: 'Intelligence view controls' }));
  await narrowScroll(narrow);
  await compareTicks(narrow, narrowView.lanes.find(lane => lane.id === 'flow'));
  await capture(narrow, 'narrow-local-scroll-chart');
  const narrowLane = narrowView.lanes.find(lane => lane.id === 'flow');
  const keyboardEntry = narrow.page.getByTestId('intelligence-plot').locator('[role="button"][tabindex="0"]:visible').first();
  const navigation = await keyboardEntry.evaluate(node => ({
    entry: node.getAttribute('data-intelligence-key'),
    keys: [...node.parentElement.querySelectorAll('[data-intelligence-key]')].map(mark => mark.getAttribute('data-intelligence-key')),
  }));
  const entryIndex = navigation.keys.indexOf(navigation.entry);
  assert(entryIndex >= 0 && entryIndex + 1 < navigation.keys.length, 'Keyboard scene requires a meaningful next native mark');
  await keyboardTo(narrow.page, markFor(narrow.page, navigation.entry));
  await narrow.page.keyboard.press('ArrowRight');
  const selectedKey = navigation.keys[entryIndex + 1];
  await expect(markFor(narrow.page, selectedKey)).toBeFocused();
  assert(narrowLane.rows.some(row => row.key === selectedKey));
  await narrow.page.keyboard.press('Enter');
  const selected = narrow.page.getByTestId('intelligence-exact').locator('tbody tr[data-selected="true"]');
  await expect(selected).toHaveCount(1);
  await expect(selected.getByRole('button')).toHaveAttribute('aria-label', `Inspect ${selectedKey}`);
  await expect.poll(() => selected.evaluate(node => node === document.activeElement || node.contains(document.activeElement))).toBe(true);
  await selectedEvidence(narrow.page, narrowView.lanes.find(lane => lane.id === 'flow'), selectedKey);
  await capture(narrow, 'narrow-current-inspector', narrow.page.getByTestId('intelligence-selected'));
  await capture(narrow, 'narrow-keyboard-exact', narrow.page.getByRole('region', { name: 'Exact evidence page', exact: true }));
  await unchanged(desktop); await unchanged(narrow);
  await retire(desktop);
  await unchanged(narrow); // Retirement of the other owner cannot change this one.
  await retire(narrow);
  await drain();
  assert.equal(manifest.captures.length, 14, 'All ten original scenes, observed venue CVD and three additional narrow current-state scenes are required');
  assert(manifest.assets.some(asset => asset.type === 'script'), 'No actual served JavaScript hashes');
  assert(manifest.assets.some(asset => asset.type === 'stylesheet'), 'No actual served CSS hashes');
  assert.equal(manifest.errors.length, 0, 'Browser error ledger is nonempty');
  manifest.status = 'completed';
} catch (error) {
  issue('qualification', error);
  manifest.status = 'failed';
  process.exitCode = 1;
} finally {
  for (const owner of owners) {
    try { await retire(owner); } catch (error) { issue(`${owner.label}:cleanup`, error); }
  }
  for (const owner of owners.filter(owner => !owner.closed)) {
    classifyTransport(owner);
    manifest.metadata_receipts.push(...owner.metadata.map(receipt => ({ owner: owner.label, ...receipt })));
  }
  for (const owner of owners) {
    // Retain even unapplied/failed clone receipts; never overwrite a failed run.
    const bytes = Buffer.from(JSON.stringify({ views: owner.views, metadata: owner.metadata,
      actual_metadata_requests: [...owner.metadataNetwork.values()] }, null, 2));
    const receipt = `receipts/${owner.label}-all-fetch-observations.json`;
    await writeFile(join(output, receipt), bytes, { mode: 0o600 });
    const entry = manifest.owners.find(entry => entry.label === owner.label);
    if (entry) entry.fetch_observations = { path: receipt, sha256: sha(bytes) };
  }
  manifest.cleanup.available = owners.every(owner => owner.closed);
  try { if (browser) { await browser.close(); manifest.stop.available = true; } }
  catch (error) { issue('browser-stop', error); }
  try {
    const health = await api.get('/health/live');
    assert(health.ok()); assert.deepEqual(await health.json(), { live: true });
    manifest.backend_after_close.available = true;
  } catch (error) { issue('backend-after-close', error); }
  await api.dispose();
  if (manifest.errors.length || !manifest.cleanup.available || !manifest.stop.available || !manifest.backend_after_close.available) {
    manifest.status = 'failed'; process.exitCode = 1;
  }
  manifest.finished = new Date().toISOString();
  await writeFile(join(output, 'errors.json'), `${JSON.stringify(manifest.errors, null, 2)}\n`, { mode: 0o600 });
  await writeFile(join(output, 'timings.json'), `${JSON.stringify(manifest.timings, null, 2)}\n`, { mode: 0o600 });
  await persist();
}
