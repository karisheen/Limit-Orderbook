#!/usr/bin/env node
/**
 * Offline PRIVATE PR3 production evidence, not fixtures or a test runner.
 * PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 node tools/capture_pr3_evidence.mjs "$NEW_PRIVATE_OUTPUT"
 * Use an already-running disposable backend with the generated recording loaded.
 * No server startup, downloads, live data, execution, response interception, state
 * injection, store/library inspection, operational actions or automatic retries.
 * Every document owns its one application-created native session. Raw evidence
 * stays outside the checkout; failures retain the manifest and captured bytes.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { appendFile, mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium } = require('./node_modules/playwright');
const [argument, ...extra] = process.argv.slice(2);
assert(argument && !extra.length, 'Usage: PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 node tools/capture_pr3_evidence.mjs NEW_PRIVATE_DIRECTORY');
assert(process.env.PLAYWRIGHT_BASE_URL, 'Explicit PLAYWRIGHT_BASE_URL required');
const base = new URL(process.env.PLAYWRIGHT_BASE_URL);
assert(base.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname)
  && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash,
'PLAYWRIGHT_BASE_URL must be a loopback HTTP origin without credentials/path/query/fragment');
const within = (parent, child) => {
  const path = relative(parent, child);
  return !path || (!isAbsolute(path) && path !== '..' && !path.startsWith('../'));
};
const output = resolve(argument);
// Existing, real parent and non-recursive mkdir deliberately reject reuse and
// symlink destinations. Private evidence must not become tracked artifacts.
const parent = await realpath(dirname(output));
assert.equal(parent, dirname(output), 'Use a canonical existing output parent (on macOS /private/tmp, not /tmp)');
assert(!within(root, output), 'Raw evidence must remain outside the worktree');
await mkdir(output, { mode: 0o700 });
const manifestPath = join(output, 'manifest.json');
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const sleep = ms => new Promise(done => setTimeout(done, ms));
const SOURCE = 'pr3-native-population-v1';
const SPOT = 'coinbase:advanced-trade:spot:BTC-USD';
const PERP = 'hyperliquid:info:perpetual:BTC';
const matrix = [
  { width: 1920, height: 1080, dpr: 1 },
  { width: 1280, height: 800, dpr: 1 },
  { width: 390, height: 844, dpr: 1 },
  { width: 1920, height: 1080, dpr: 2 },
];
const report = {
  schema: 1, status: 'running', startedAt: new Date().toISOString(), baseURL: base.origin,
  collectorSHA256: sha(await readFile(fileURLToPath(import.meta.url))),
  playwrightVersion: require('./node_modules/playwright/package.json').version,
  population: SOURCE, requestedCut: { delivery: '1672', total: '1744', instrument: SPOT, source: 'session_trades', interval: '1m', buckets: 16 },
  matrix, themes: [{ value: 'dark-dull', label: 'Graphite' }, { value: 'light-dull', label: 'Paper' }],
  scope: 'Dense production collection only; sparse and remaining themes/viewports belong to capture_shell_frame.mjs',
  privacy: 'ALL files private unredacted originals, including video and identifiers. No public derivatives.',
  measurement: 'Existing DOM paint instrumentation only. Read-only DOM/canvas observations are not FPS, GPU completion or new instrumentation. Price/display timing unavailable unless published by their owner.',
  quantitative: 'Session stats displayed POC/VAL/VAH are preserved separately from native DTOs for independent raw reconciliation; no financial calculation or agreement claim here.',
  nativePresentation: { bucket_ns: '5000000000', restingContrastLog10: '-0.7', manualProfileQuantityCeiling: '0.01',
    note: 'First Executed entry is captured before operator adjustments. Later captures explicitly distinguish 5s grouping, fixed approximately 0.20 BTC resting contrast, manual profile-only 0.01 BTC ceiling, and explicit Fit quantity. Native amounts and resting contrast are not normalized by profile fit.' },
  runs: [], captures: [], activities: [], failures: [], video: { status: 'pending', privacy: 'private' },
};
const persist = () => writeFile(manifestPath, `${JSON.stringify(report, null, 2)}\n`, { mode: 0o600 });
await persist();
async function until(label, predicate, milliseconds = 25000) {
  const end = Date.now() + milliseconds;
  while (Date.now() < end) {
    const value = await predicate();
    if (value) return value;
    await sleep(100);
  }
  throw new Error(`Timed out observing ${label}; no retry or substituted data`);
}
async function reveal(locator) {
  const ancestors = locator.locator('xpath=ancestor::details');
  for (let index = 0; index < await ancestors.count(); index++) {
    const details = ancestors.nth(index);
    if (await details.getAttribute('open') === null) await details.locator(':scope > summary').click();
  }
}
async function closeDetails(page) {
  // Close deepest first through actual summaries. Never set details.open.
  const details = page.locator('details[open]');
  for (let index = await details.count() - 1; index >= 0; index--) {
    const node = details.nth(index);
    if (await node.isVisible()) await node.locator(':scope > summary').click();
  }
}
async function disclosure(page, label) {
  const summary = page.locator('summary').filter({ hasText: new RegExp(`^${label}$`) });
  await reveal(summary);
  const details = summary.locator('..');
  if (await details.getAttribute('open') === null) await summary.click();
  return details;
}
const frameIdentity = frame => frame && ({ session_id: frame.session_id, generation: frame.generation,
  frame_id: frame.frame_id, status: frame.status, source: frame.source, selection: frame.selection, replay: frame.replay });

// Only published DOM is sampled; never access React, chart objects, stores or
// private module globals. Hidden nodes contribute identities/bounds, not readouts.
async function domSample(page) {
  return page.evaluate(() => {
    const rect = node => {
      const r = node.getBoundingClientRect();
      return { x: r.x, y: r.y, width: r.width, height: r.height };
    };
    const visible = node => {
      const r = node.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && getComputedStyle(node).visibility !== 'hidden' && !node.closest('[hidden]');
    };
    const attributes = node => Object.fromEntries([...node.attributes]
      .filter(item => item.name.startsWith('data-') || item.name.startsWith('aria-')).map(item => [item.name, item.value]));
    const describe = node => ({ tag: node.tagName, id: node.id, className: node.getAttribute('class'),
      attributes: attributes(node), visible: visible(node), css: rect(node), text: visible(node) ? node.innerText : null });
    const selectors = '[data-testid="price-chart"], [data-testid="market-charts"], [data-testid="chart-freshness"], [data-testid="chart-telemetry"], [data-testid="native-measurement"], [aria-label="Display footprint measurement"], [aria-label="Observed price overlay status"], [data-interaction-pane], .footprint-panel, .hero, .price-chart__legend, .price-chart__positioning, .m4-chart-tooltip, [role="tooltip"], [role="status"], [role="alert"], .linked-readout';
    return {
      capturedAt: new Date().toISOString(), visibility: document.visibilityState,
      destination: document.querySelector('.terminal')?.getAttribute('data-destination'),
      viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio },
      document: { width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight },
      horizontalOverflow: Math.max(0, document.documentElement.scrollWidth - innerWidth),
      theme: document.documentElement.getAttribute('data-theme'), scroll: { x: scrollX, y: scrollY },
      focused: document.activeElement ? describe(document.activeElement) : null,
      evidence: [...document.querySelectorAll(selectors)].map(describe),
      plots: [...document.querySelectorAll('.price-chart__plot-frame, .price-chart__plot, .m4-chart-plot, .canvas-host')].map(describe),
      canvases: [...document.querySelectorAll('canvas')].map(canvas => {
        const css = rect(canvas);
        return { css, width: canvas.width, height: canvas.height, visible: visible(canvas),
          backingScaleX: css.width ? canvas.width / css.width : null,
          backingScaleY: css.height ? canvas.height / css.height : null,
          owner: canvas.closest('[data-testid], .footprint-panel')?.getAttribute('data-testid') ?? canvas.closest('.footprint-panel')?.className };
      }),
      controls: [...document.querySelectorAll('select, input, button[aria-pressed], [role="radio"], [role="tab"], summary')].filter(visible).map(node => ({
        ...describe(node), name: node.getAttribute('aria-label'), value: 'value' in node ? node.value : null,
        disabled: 'disabled' in node ? node.disabled : null,
        selected: node instanceof HTMLSelectElement ? [...node.selectedOptions].map(option => option.textContent) : null,
        options: node instanceof HTMLSelectElement ? [...node.options].map(option => ({ value: option.value, label: option.textContent, disabled: option.disabled })) : null,
      })),
      nativeSideReadouts: [...document.querySelectorAll('.dom-native-spread, .dom-touch-strip, .tape-scroll tbody tr:first-child')].filter(visible).map(node => ({
        ...describe(node), exactTitles: [...node.querySelectorAll('[title]')].filter(visible)
          .map(item => ({ text: item.innerText, title: item.getAttribute('title') })),
      })),
      nativeSide: [...document.querySelectorAll('.native-book-tape, .depth-ladder, .tape-pane, .hero-touch, [data-testid="native-depth"]')].filter(visible).map(describe),
    };
  });
}
async function paintSample(locator) {
  return locator.evaluate(node => {
    const attrs = Object.fromEntries([...node.attributes].filter(item => item.name.startsWith('data-')).map(item => [item.name, item.value]));
    const canvases = [...node.querySelectorAll('canvas')].map(canvas => {
      const r = canvas.getBoundingClientRect();
      // Read only existing pixels, off-DOM, once per bounded observation. This
      // does not alter application canvases or supply a substitute renderer.
      const sample = new OffscreenCanvas(24, 24);
      const ctx = sample.getContext('2d', { willReadFrequently: true });
      let hash = 2166136261, opaque = 0;
      const colors = new Set();
      if (canvas.width && canvas.height) {
        ctx.drawImage(canvas, 0, 0, 24, 24);
        const pixels = ctx.getImageData(0, 0, 24, 24).data;
        for (let i = 0; i < pixels.length; i += 4) {
          if (pixels[i + 3]) { opaque++; colors.add(`${pixels[i]},${pixels[i + 1]},${pixels[i + 2]},${pixels[i + 3]}`); }
          for (let c = 0; c < 4; c++) hash = Math.imul(hash ^ pixels[i + c], 16777619) >>> 0;
        }
      }
      return { width: canvas.width, height: canvas.height, css: { x: r.x, y: r.y, width: r.width, height: r.height },
        fingerprint: hash.toString(16), opaque, colors: colors.size,
        viewportArea: Math.max(0, Math.min(innerWidth, r.right) - Math.max(0, r.left)) * Math.max(0, Math.min(innerHeight, r.bottom) - Math.max(0, r.top)) };
    });
    const pane = node.closest('.chart-pane');
    const freshness = node.querySelector('[data-testid="chart-freshness"]');
    return { attributes: attrs, canvases,
      controls: { mode: pane?.querySelector('select[aria-label="Chart mode"]')?.value,
        bucket_ns: pane?.querySelector('select[aria-label="Time bucket"]')?.value,
        profileQuantityCeiling: pane?.querySelector('input[aria-label="Profile quantity ceiling"]')?.value,
        profileQuantityLabel: pane?.querySelector('[data-testid="profile-quantity-scale"]')?.textContent,
        frozen: pane?.querySelector('[data-testid="view-freeze"]')?.getAttribute('aria-pressed') },
      freshness: freshness ? Object.fromEntries([...freshness.attributes].filter(item => item.name.startsWith('data-')).map(item => [item.name, item.value])) : null };
  });
}
async function presentationTokens(page, expected = null) {
  return page.evaluate(expected => [...document.querySelectorAll('[data-testid="market-charts"], [data-testid="price-chart"], .footprint-panel')]
    .filter(node => node.getClientRects().length && !node.closest('[hidden]'))
    .map(node => {
      const pane = node.closest('.chart-pane');
      const owner = node.closest('[data-interaction-pane]')?.getAttribute('data-interaction-pane') ?? node.getAttribute('aria-label');
      const attributes = Object.fromEntries([...node.attributes].filter(item => item.name.startsWith('data-')).map(item => [item.name, item.value]));
      const frozen = pane?.querySelector('[data-testid="view-freeze"]')?.getAttribute('aria-pressed');
      const canvases = [...node.querySelectorAll('canvas')].map(canvas => {
        const rect = canvas.getBoundingClientRect();
        return { width: canvas.width, height: canvas.height, x: rect.x, y: rect.y, cssWidth: rect.width, cssHeight: rect.height };
      });
      const token = { owner, attributes, frozen, canvases };
      if (!expected || owner !== expected.owner || node.getAttribute('data-testid') !== 'market-charts') return token;
      // Match the renderer's boundedSize geometry contract, using THIS layout,
      // not a prior ResizeObserver notification or a remembered backing size.
      const plot = node.querySelector('.m4-chart-plot');
      const bounds = plot?.getBoundingClientRect();
      const width = Math.max(1, Math.floor(bounds?.width ?? 0));
      const height = Math.max(1, Math.floor(bounds?.height ?? 0));
      const ratio = Math.min(2, Math.max(1, devicePixelRatio || 1), 2048 / width, 1280 / height);
      const pixelWidth = Math.max(1, Math.floor(width * ratio));
      const pixelHeight = Math.max(1, Math.floor(height * ratio));
      const inspector = node.querySelector('.m4-chart-inspector');
      const inspectorOpen = !!inspector && !inspector.hidden;
      const inspectorWidth = inspectorOpen ? inspector.getBoundingClientRect().width : null;
      const separator = node.querySelector('[role="separator"][aria-label="Exact measurement width"]');
      const controlWidth = separator ? Number(separator.getAttribute('aria-valuenow')) : null;
      const disclosure = pane?.querySelector('button[aria-label="Exact measurement"]')?.getAttribute('aria-expanded');
      const mode = pane?.querySelector('select[aria-label="Chart mode"]')?.value;
      const freshness = node.querySelector('[data-testid="chart-freshness"]');
      const freshnessView = freshness?.getAttribute('data-view-id');
      const freshnessGeneration = freshness?.getAttribute('data-generation');
      const fatal = [], pending = [];
      for (const field of ['data-painted-view-id', 'data-drawn-view-id']) {
        const value = attributes[field];
        if (value && value !== expected.viewId) fatal.push(`${field} changed to ${value}`);
        else if (value !== expected.viewId) pending.push(`${field} not yet republished`);
      }
      if (attributes['data-drawn-mode'] && attributes['data-drawn-mode'] !== expected.mode) fatal.push('drawn mode changed');
      else if (attributes['data-drawn-mode'] !== expected.mode) pending.push('drawn mode not yet published');
      if (mode !== expected.mode || frozen !== 'true') fatal.push('public mode/freeze changed');
      if (freshnessView && freshnessView !== expected.viewId) fatal.push('freshness view changed');
      if (freshnessGeneration && freshnessGeneration !== expected.generation) fatal.push('freshness generation changed');
      if (freshnessView !== expected.viewId || freshnessGeneration !== expected.generation) pending.push('freshness not yet republished');
      if (innerWidth !== expected.viewport.width || innerHeight !== expected.viewport.height || devicePixelRatio !== expected.viewport.dpr) fatal.push('viewport/DPR changed');
      if (!bounds || bounds.width <= 0 || bounds.height <= 0) pending.push('plot has no measured layout');
      if (inspectorOpen !== expected.inspectorOpen || disclosure !== String(expected.inspectorOpen)) pending.push('inspector open state not committed');
      if (expected.inspectorOpen && (controlWidth !== expected.inspectorWidth
        || inspectorWidth === null || Math.abs(inspectorWidth - expected.inspectorWidth) >= 1)) pending.push('requested inspector width not laid out');
      if (!expected.inspectorOpen && separator) pending.push('closed inspector separator still present');
      if (canvases.length !== 3 || canvases.some(canvas => canvas.width !== pixelWidth || canvas.height !== pixelHeight)) pending.push('canvas backing does not match current bounded plot size');
      if (Number(attributes['data-pixel-width']) !== pixelWidth || Number(attributes['data-pixel-height']) !== pixelHeight) pending.push('draw report belongs to earlier layout');
      return { ...token, frozenValidation: { ready: fatal.length === 0 && pending.length === 0, fatal, pending,
        plot: bounds && { x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height },
        boundedSize: { width, height, ratio, pixelWidth, pixelHeight }, inspectorOpen, inspectorWidth, controlWidth,
        expectedInspectorWidth: expected.inspectorWidth, freshnessView, freshnessGeneration } };
    }), expected);
}
async function obiSample(page) {
  return page.evaluate(() => {
    const host = document.querySelector('.obi-history');
    const canvas = host?.querySelector('canvas');
    if (!host || !canvas) return { present: false, intersects: false };
    const rect = canvas.getBoundingClientRect();
    const intersects = !host.closest('[hidden]') && rect.width > 0 && rect.height > 0
      && rect.right > 0 && rect.left < innerWidth && rect.bottom > 0 && rect.top < innerHeight;
    const css = getComputedStyle(document.documentElement).getPropertyValue('--bg-chart').trim();
    const hex = /^#([0-9a-f]{6})$/i.exec(css);
    const rgb = /^rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i.exec(css);
    const expected = hex ? [0, 2, 4].map(index => parseInt(hex[1].slice(index, index + 2), 16))
      : rgb ? rgb.slice(1, 4).map(Number) : null;
    const context = canvas.getContext('2d');
    const transform = context?.getTransform();
    const corner = context && canvas.width && canvas.height ? [...context.getImageData(0, 0, 1, 1).data] : null;
    const center = context && canvas.width && canvas.height
      ? [...context.getImageData(Math.floor(canvas.width / 2), Math.floor(canvas.height / 2), 1, 1).data] : null;
    const dpr = devicePixelRatio;
    const backingMatches = canvas.width === Math.max(1, Math.round(Math.floor(host.clientWidth) * dpr))
      && canvas.height === Math.max(1, Math.round(Math.floor(host.clientHeight) * dpr));
    const transformMatches = transform?.a === dpr && transform?.d === dpr && transform?.b === 0 && transform?.c === 0
      && transform?.e === 0 && transform?.f === 0;
    const backgroundMatches = expected !== null && corner?.[3] === 255 && expected.every((value, index) => corner[index] === value);
    return { present: true, intersects, theme: document.documentElement.getAttribute('data-theme'), cssBackground: css,
      expectedRGB: expected, cornerRGBA: corner, centerRGBA: center, width: canvas.width, height: canvas.height,
      css: { x: rect.x, y: rect.y, width: rect.width, height: rect.height }, dpr,
      transform: transform && { a: transform.a, b: transform.b, c: transform.c, d: transform.d, e: transform.e, f: transform.f },
      failed: host.hasAttribute('data-canvas-failed'), backingMatches, transformMatches, backgroundMatches,
      completedVisibleThemePaint: intersects && !host.hasAttribute('data-canvas-failed') && backingMatches && transformMatches
        && backgroundMatches && center?.[3] === 255,
      note: 'Existing scheduler failure marker and actual opaque background pixels; no invented paint counter or RAF-completion claim' };
  });
}
async function visibleOBIPaint(page) {
  const initial = await obiSample(page);
  if (!initial.intersects) return { ...initial, disposition: 'Offscreen/hidden: existing pixels are diagnostic only; repaint is suspended' };
  return until('intersecting OBI actual theme pixels and DPR backing/transform', async () => {
    const sample = await obiSample(page);
    return sample.completedVisibleThemePaint ? sample : null;
  });
}
async function settledPaint(page, locator) {
  await locator.scrollIntoViewIfNeeded();
  await page.mouse.move(0, 0);
  let previous = '', repeats = 0;
  return until('visible stable meaningful paint', async () => {
    const sample = await paintSample(locator);
    const key = JSON.stringify(sample);
    repeats = previous === key ? repeats + 1 : 1;
    previous = key;
    return repeats >= 3 && sample.canvases.some(canvas => canvas.viewportArea > 10000 && canvas.opaque > 8 && canvas.colors > 2) ? sample : null;
  });
}

const readOnlyPosts = new Set(['candles', 'positioning', 'market-data', 'visualization', 'visualization/ack', 'ladder', 'context',
  'alerts/query', 'alerts/evidence', 'paper/query', 'paper/runs', 'paper/archive', 'journal/query', 'research/query', 'costs', 'proposal-risk']);
let browser;
const deadline = setTimeout(() => {
  report.failures.push({ reason: 'Bounded 12-minute collection deadline exceeded' });
  void browser?.close();
}, 12 * 60 * 1000);
try {
  // Existing locked cache only; executablePathOrDie never downloads ffmpeg.
  const { registry } = require('playwright-core/lib/server/registry/index');
  const encoder = registry.findExecutable('ffmpeg').executablePathOrDie('javascript');
  report.video.encoder = encoder;
  report.video.encoderSHA256 = sha(await readFile(encoder));
  await mkdir(join(output, 'private-video'), { mode: 0o700 });
  browser = await chromium.launch({ headless: true, args: ['--disable-background-networking',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1, EXCLUDE [::1]'] });
  report.browserVersion = browser.version();
  for (const viewport of matrix) {
    const runId = `${viewport.width}x${viewport.height}-dpr${viewport.dpr}`;
    const directory = join(output, runId);
    await mkdir(directory, { mode: 0o700 });
    const recordVideo = viewport.width === 1920 && viewport.dpr === 1;
    const context = await browser.newContext({ viewport: { width: viewport.width, height: viewport.height }, deviceScaleFactor: viewport.dpr,
      locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', reducedMotion: 'reduce',
      ...(recordVideo ? { recordVideo: { dir: join(output, 'private-video'), size: { width: 1920, height: 1080 } } } : {}) });
    const run = { id: runId, viewport, status: 'running', nativeCreates: 0, requests: [], requestFailures: [], responseReadErrors: [],
      pageErrors: [], httpErrors: [], networkViolations: [], observations: [], actions: [], failures: [], dtoFile: `${runId}/network.jsonl`, frameFile: `${runId}/frames.jsonl` };
    report.runs.push(run);
    const pending = new Set();
    let writes = Promise.resolve(), ioError = null, serial = 0;
    const journal = (filename, value) => {
      writes = writes.then(() => appendFile(join(directory, filename), `${JSON.stringify(value)}\n`, { mode: 0o600 }))
        .catch(error => { ioError ??= error; });
    };
    const observed = { frame: null, bodies: [] };
    const requestIds = new WeakMap();
    const page = await context.newPage();
    page.setDefaultTimeout(25000);
    page.setDefaultNavigationTimeout(30000);
    const acceptFrame = (body, transport) => {
      if (body?.type !== 'frame') return;
      journal('frames.jsonl', { at: new Date().toISOString(), transport, body });
      const old = observed.frame;
      if (!old || body.session_id !== old.session_id || BigInt(body.generation) > BigInt(old.generation)
        || body.generation === old.generation && BigInt(body.frame_id) >= BigInt(old.frame_id)) observed.frame = body;
    };
    const checkNetwork = address => {
      const url = new URL(address);
      if (['about:', 'blob:', 'data:'].includes(url.protocol)) return;
      if (!(['http:', 'ws:'].includes(url.protocol) && url.hostname === base.hostname && url.port === base.port)) {
        run.networkViolations.push(address);
        void context.close(); // fail closed, without intercepting financial bodies
      }
    };
    context.on('request', request => {
      checkNetwork(request.url());
      const path = new URL(request.url()).pathname;
      if (!path.startsWith('/api/v1/')) return;
      const id = ++serial;
      requestIds.set(request, id);
      let payload = null;
      try { payload = request.postDataJSON(); } catch { payload = request.postData(); }
      const entry = { id, at: new Date().toISOString(), method: request.method(), path, payload };
      run.requests.push(entry);
      journal('network.jsonl', { kind: 'request', ...entry });
      if (path === '/api/v1/sessions' && request.method() === 'POST') run.nativeCreates++;
      const endpoint = path.replace(/^\/api\/v1\//, '');
      if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())
        && !(request.method() === 'POST' && (readOnlyPosts.has(endpoint) || ['sessions', 'subscriptions', 'replay'].includes(endpoint)))) {
        run.networkViolations.push(`Unexpected mutation: ${request.method()} ${path}`);
        void context.close();
      }
    });
    page.on('websocket', socket => {
      checkNetwork(socket.url());
      socket.on('framereceived', event => {
        try { acceptFrame(JSON.parse(String(event.payload)), 'websocket'); }
        catch (error) { run.responseReadErrors.push({ transport: 'websocket', error: String(error) }); }
      });
    });
    page.on('pageerror', error => run.pageErrors.push(String(error.stack || error)));
    page.on('console', message => { if (message.type() === 'error') journal('network.jsonl', { kind: 'console-error', text: message.text() }); });
    page.on('requestfailed', request => {
      const failure = { id: requestIds.get(request), path: new URL(request.url()).pathname, error: request.failure()?.errorText, at: new Date().toISOString() };
      run.requestFailures.push(failure); // cancellations are evidence, never discarded
      journal('network.jsonl', { kind: 'request-failed', ...failure });
    });
    page.on('response', response => {
      const path = new URL(response.url()).pathname;
      if (!path.startsWith('/api/v1/')) return;
      const task = (async () => {
        const entry = { id: requestIds.get(response.request()), path, status: response.status(), at: new Date().toISOString() };
        if (response.status() >= 400) run.httpErrors.push(entry);
        if (response.status() === 304) {
          journal('network.jsonl', { kind: 'response', ...entry, body: null, bodyDisposition: 'HTTP 304 has no response body' });
          observed.bodies.push({ ...entry, body: null });
          return;
        }
        let body;
        try {
          const text = await response.text();
          try { body = JSON.parse(text); } catch { body = text; }
        } catch (error) {
          const failure = { ...entry, error: String(error) };
          run.responseReadErrors.push(failure);
          journal('network.jsonl', { kind: 'response-read-error', ...failure });
          return;
        }
        journal('network.jsonl', { kind: 'response', ...entry, body });
        acceptFrame(body, path);
        observed.bodies.push({ ...entry, body });
      })().catch(error => run.responseReadErrors.push({ path, error: String(error.stack || error) }));
      pending.add(task); void task.finally(() => pending.delete(task));
    });
    const ready = async () => {
      const frame = await until('settled admitted frame', () => observed.frame && !['loading', 'playing', 'seeking'].includes(observed.frame.status) && observed.frame);
      await page.getByTestId('replay-step').waitFor({ state: 'visible' });
      await until('enabled replay transport', async () => !await page.getByTestId('replay-step').isDisabled());
      return frame;
    };
    const action = async (endpoint, label, invoke) => {
      const previous = await ready();
      const at = Date.now();
      const [response] = await Promise.all([page.waitForResponse(reply => new URL(reply.url()).pathname === `/api/v1/${endpoint}` && reply.request().method() === 'POST'), invoke()]);
      const responseAt = Date.now();
      const mutation = run.requests.find(request => request.id === requestIds.get(response.request()));
      const pendingStarts = mutation ? run.requests.filter(request => request.id !== mutation.id
        && Date.parse(request.at) >= Date.parse(mutation.at) && Date.parse(request.at) <= responseAt
        && readOnlyPosts.has(request.path.replace(/^\/api\/v1\//, ''))) : [];
      run.observations.push({ kind: 'mutation-pending-query-starts', label, mutation,
        responseAt: new Date(responseAt).toISOString(), queryStarts: pendingStarts,
        note: 'Request starts inside observed mutation request→response-header interval. Earlier in-flight requests crossing this interval remain uncertain; HTTP errors are never waived.' });
      assert(response.ok(), `${label}: HTTP ${response.status()}`);
      const frame = await response.json();
      assert.equal(frame.session_id, previous.session_id, 'Action replaced document native session');
      assert(BigInt(frame.generation) > BigInt(previous.generation), 'Action did not advance generation');
      acceptFrame(frame, `control:${label}`);
      await ready();
      run.actions.push({ label, elapsedMs: Date.now() - at, before: frameIdentity(previous), after: frameIdentity(frame), note: 'Control response wall time, not paint latency' });
      return frame;
    };
    const assertPin = (frame, delivery = '1672', instrument = SPOT) => {
      assert.equal(frame.source.id, run.source.id);
      assert.equal(frame.source.synthetic, true);
      assert.equal(frame.source.recording, true);
      assert.notEqual(frame.source.mode, 'live');
      assert.equal(frame.selection.instrument_id, instrument);
      assert.equal(frame.replay.cursor.delivery_index, delivery);
      assert.equal(frame.replay.total_deliveries, '1744');
      assert(['paused', 'ended'].includes(frame.status));
    };
    const seek = async delivery => {
      const input = page.getByLabel('Seek delivery', { exact: true });
      await reveal(input); await input.fill(delivery);
      const frame = await action('replay', `Seek D${delivery}`, () => page.getByRole('button', { name: 'Seek', exact: true }).click());
      assertPin(frame, delivery, observed.frame.selection.instrument_id);
      await closeDetails(page);
      return frame;
    };
    const selectInstrument = async (id, venueName) => {
      if (observed.frame.selection.instrument_id !== id) {
        const search = page.getByLabel('Search instruments', { exact: true });
        await reveal(search); await search.fill('BTC');
        for (const label of ['Filter venue', 'Filter quote', 'Filter market']) await page.getByRole('combobox', { name: label, exact: true }).selectOption('');
        await action('subscriptions', `Select ${id}`, () => page.getByTitle(id, { exact: true }).click());
      }
      const venue = page.getByRole('button', { name: /^Venue:/ });
      if (await venue.getAttribute('aria-label') !== `Venue: ${venueName}`) {
        await venue.click();
        await action('subscriptions', `Exact ${venueName} cohort`, () => page.getByRole('listbox', { name: 'Venue', exact: true })
          .getByRole('option', { name: new RegExp(`^${venueName}(?:\\s|$)`) }).click());
      }
      await closeDetails(page);
      assert.equal(observed.frame.selection.instrument_id, id);
    };
    const tabs = page.getByRole('tablist', { name: 'Chart workspace', exact: true });
    const lens = async name => {
      const tab = tabs.getByRole('tab', { name, exact: true });
      await tab.click();
      assert.equal(await tab.getAttribute('aria-selected'), 'true');
    };
    const shot = async (name, evidence = {}, expectedFrozen = null) => {
      await page.evaluate(() => document.fonts.ready);
      const obi = name === 'FAILURE' ? await obiSample(page) : await visibleOBIPaint(page);
      const stem = `${String(report.captures.length + 1).padStart(3, '0')}-${name}`;
      const filename = `${runId}/${stem}.png`;
      const boundary = async () => {
        if (!expectedFrozen) return presentationTokens(page);
        return until('frozen screenshot identity and current measured layout/backing agree', async () => {
          assertPin(observed.frame);
          assert.equal(observed.frame.session_id, expectedFrozen.session_id);
          assert.equal(observed.frame.generation, expectedFrozen.generation);
          const tokens = await presentationTokens(page, expectedFrozen);
          const token = tokens.find(item => item.owner === expectedFrozen.owner && item.frozenValidation);
          if (!token) return null;
          assert.equal(token.frozenValidation.fatal.length, 0, token.frozenValidation.fatal.join('; '));
          return token.frozenValidation.ready ? tokens : null;
        });
      };
      // The exact browser sample that passes is the retained screenshot token.
      // Do not replace it with a second, unvalidated token before the screenshot.
      const screenshotBefore = await boundary();
      const bytes = await page.screenshot({ path: join(output, filename), fullPage: false });
      const screenshotAfter = await boundary();
      const dom = await domSample(page);
      const domFile = `${runId}/${stem}.json`;
      await writeFile(join(output, domFile), `${JSON.stringify(dom, null, 2)}\n`, { flag: 'wx', mode: 0o600 });
      const capture = { filename, domFile, sha256: sha(bytes), bytes: bytes.length, name,
        frame: frameIdentity(observed.frame), requestOffset: run.requests.length, evidence, obi,
        screenshotIdentity: { before: screenshotBefore, after: screenshotAfter, expectedFrozen,
          unchangedAtBoundaries: JSON.stringify(screenshotBefore) === JSON.stringify(screenshotAfter),
          note: 'Readiness pixels and screenshot are separate observations. These are screenshot boundary tokens, not an atomic screenshot/view-ID or GPU-completion claim. Changed identities are retained, not retried.' } };
      report.captures.push(capture);
      if (dom.horizontalOverflow) run.observations.push({ name, horizontalDocumentOverflow: dom.horizontalOverflow });
      await persist();
      return capture;
    };
    const configureNative = async (pane, mode) => {
      await pane.getByRole('combobox', { name: 'Chart mode', exact: true }).selectOption(mode);
      await pane.getByRole('combobox', { name: 'Time bucket', exact: true }).selectOption('5000000000');
      if (mode === 'profile') {
        const ceiling = pane.getByRole('spinbutton', { name: 'Profile quantity ceiling', exact: true });
        const previous = await ceiling.inputValue();
        await ceiling.fill('0.01');
        await ceiling.press('Tab');
        run.observations.push({ kind: 'explicit-profile-only-ceiling', previous, selected: await ceiling.inputValue(),
          scale: await pane.getByTestId('profile-quantity-scale').innerText(), bucket_ns: '5000000000',
          note: 'Manual operator magnitude ceiling, separate from resting Fixed contrast and initial held Fit quantity' });
        return;
      }
      await pane.getByRole('button', { name: / settings$/ }).click();
      const slider = pane.getByRole('slider', { name: 'Fixed contrast', exact: true });
      const before = await slider.inputValue();
      const target = -0.7;
      const steps = Math.round((target - Number(before)) / 0.1);
      await slider.focus();
      for (let index = 0; index < Math.abs(steps); index++) await slider.press(steps > 0 ? 'ArrowRight' : 'ArrowLeft');
      const selected = await slider.inputValue();
      assert(Math.abs(Number(selected) - target) < 0.000001, `Fixed contrast real slider did not reach ${target}`);
      run.observations.push({ kind: 'explicit-native-presentation', mode, bucket_ns: '5000000000',
        previousContrastLog10: before, selectedContrastLog10: selected, saturationLabel: await slider.getAttribute('aria-valuetext'),
        priceAggregation: await pane.getByRole('combobox', { name: 'Price aggregation', exact: true }).inputValue() });
      await pane.getByRole('button', { name: /^Close .* settings$/ }).click();
    };
    const nativeReady = async (pane, expectedRequestSpanNs = null) => {
      const chart = pane.getByTestId('market-charts');
      await chart.scrollIntoViewIfNeeded();
      await page.mouse.move(0, 0);
      return until('one successful native pixel/identity sample matching its actual request and DTO', async () => {
        // Identity, public controls, freshness and existing pixels are read in
        // the same synchronous DOM task, never paired across polling epochs.
        const paint = await paintSample(chart);
        const attrs = paint.attributes;
        const id = attrs['data-painted-view-id'];
        const mode = attrs['data-drawn-mode'];
        if (!id || id !== attrs['data-drawn-view-id'] || mode !== paint.controls.mode
          || !paint.canvases.some(canvas => canvas.viewportArea > 10000 && canvas.opaque > 8 && canvas.colors > 2)) return null;
        if (mode === 'profile') {
          const publishedMode = attrs['data-profile-quantity-mode'];
          const label = paint.controls.profileQuantityLabel ?? '';
          if (paint.controls.profileQuantityCeiling === '' || !['fit', 'manual'].includes(publishedMode)
            || Number(attrs['data-profile-quantity-ceiling']) !== Number(paint.controls.profileQuantityCeiling)
            || publishedMode === 'fit' && !label.startsWith('Fit quantity')
            || publishedMode === 'manual' && !label.startsWith('Manual')) return null;
        }
        const frame = observed.frame;
        const response = [...observed.bodies].reverse().find(item => item.path === '/api/v1/visualization'
          && item.status === 200 && item.body?.view_id === id && item.body.generation === frame.generation
          && item.body.instrument_id === frame.selection.instrument_id && item.body.bucket_ns === paint.controls.bucket_ns);
        if (!response) return null;
        const request = run.requests.find(item => item.id === response.id);
        if (request?.payload?.session_id !== frame.session_id || request.payload.generation !== frame.generation
          || request.payload.bucket_ns !== paint.controls.bucket_ns
          || paint.freshness?.['data-generation'] !== frame.generation || paint.freshness?.['data-view-id'] !== id) return null;
        if (expectedRequestSpanNs !== null && (typeof request.payload.start_ns !== 'string' || typeof request.payload.end_ns !== 'string'
          || BigInt(request.payload.end_ns) - BigInt(request.payload.start_ns) !== BigInt(expectedRequestSpanNs))) return null;
        return { attributes: attrs, responseId: response.id, status: response.status, generation: response.body.generation,
          viewId: id, mode, bucket_ns: response.body.bucket_ns, instrument_id: response.body.instrument_id,
          sourceIdentity: response.body.time_axis.source_identity, sourceScope: response.body.time_axis.scope_id,
          quantityUnit: response.body.quantity_unit, request: { id: request.id, payload: request.payload },
          scope: 'Selected native primary; visualization DTO is shared across native modes, so mode is checked against the sampled public control rather than invented as a request field.',
          paint, frame: frameIdentity(frame) };
      });
    };
    const priceReady = async (count = 16, instrument = SPOT) => {
      const chart = page.getByTestId('price-chart');
      await chart.scrollIntoViewIfNeeded();
      const body = await until('exact observed 1m candle response and accepted generation', async () => {
        if (await chart.getAttribute('data-presented-generation') !== observed.frame.generation) return null;
        return [...observed.bodies].reverse().find(item => item.path === '/api/v1/candles' && item.body?.generation === observed.frame.generation
          && item.body.instrument_id === instrument && item.body.source === 'session_trades' && item.body.scope === 'primary'
          && item.body.instrument_ids?.length === 1 && item.body.instrument_ids[0] === instrument
          && item.body.interval === '1m' && item.body.status === 'ready' && item.body.candles?.length === count);
      });
      await chart.getByRole('button', { name: 'Fit', exact: true }).click();
      return { responseId: body.id, count: body.body.candles.length, first: body.body.candles[0], last: body.body.candles.at(-1),
        paint: await settledPaint(page, chart), timing: 'No native-grid paint ACK inferred for PriceChart' };
    };
    const activity = async (label, milliseconds = 6200) => {
      await page.mouse.move(0, 0);
      await sleep(300);
      const offset = run.requests.length, start = await domSample(page), began = Date.now();
      await sleep(milliseconds);
      const end = await domSample(page);
      const item = { runId, label, elapsedMs: Date.now() - began, start, end,
        requests: run.requests.slice(offset), note: 'Bounded DOM/request observation; equal counters do not establish uninstrumented paint count or FPS' };
      const path = `${runId}/activity-${report.activities.length + 1}.json`;
      await writeFile(join(output, path), `${JSON.stringify(item, null, 2)}\n`, { mode: 0o600, flag: 'wx' });
      report.activities.push({ runId, label, file: path, elapsedMs: item.elapsedMs, requestCount: item.requests.length });
    };
    const productFailure = (name, evidence) => {
      run.failures.push(name);
      report.failures.push({ runId, reason: name, evidence });
    };
    const inspectorJourney = async (pane, label, footprintMode = false) => {
      const freeze = pane.getByTestId('view-freeze');
      const wasFrozen = await freeze.getAttribute('aria-pressed') === 'true';
      if (!wasFrozen) await freeze.click();
      const held = await nativeReady(pane);
      const acknowledgement = await until('ACK for the frozen successfully painted view', () => observed.bodies.find(item => {
        if (item.path !== '/api/v1/visualization/ack' || item.status !== 200) return false;
        const request = run.requests.find(candidate => candidate.id === item.id);
        return request?.payload?.view_id === held.viewId && request.payload.session_id === held.frame.session_id
          && request.payload.generation === held.generation;
      }));
      const owner = await pane.getAttribute('data-pane');
      const capture = async (suffix, extra = {}) => {
        const inspectorOpen = suffix !== 'closed-focus-return';
        const inspectorWidth = inspectorOpen
          ? Number(extra.current?.value ?? await pane.getByRole('separator', { name: 'Exact measurement width', exact: true }).getAttribute('aria-valuenow'))
          : null;
        const expected = { owner, viewId: held.viewId, mode: held.mode, generation: held.generation,
          session_id: held.frame.session_id, inspectorOpen, inspectorWidth, viewport };
        return shot(`${label}-inspector-${suffix}`, { frozenEvidence: held,
          acknowledgementResponseId: acknowledgement.id,
          repaintContract: 'Existing ACK belongs to the held view. After open/resize, its painted ID must republish with backing and draw-report dimensions matching current bounded plot geometry; no new ACK is invented for a deduplicated resize repaint.',
          ...extra }, expected);
      };
      await pane.getByRole('button', { name: 'Exact measurement', exact: true }).click();
      await capture('open');
      const time = pane.getByRole('combobox', { name: 'Exact sampled time', exact: true });
      const price = pane.getByRole('combobox', { name: 'Exact visible price row', exact: true });
      await time.waitFor({ state: 'visible' });
      await price.waitFor({ state: 'visible' });
      const times = await time.locator('option').evaluateAll(nodes => nodes.filter(node => !node.disabled).map(node => node.value));
      const prices = await price.locator('option').evaluateAll(nodes => nodes.filter(node => !node.disabled).map(node => node.value));
      const dto = observed.bodies.find(item => item.id === held.responseId)?.body;
      let selected;
      if (footprintMode) {
        selected = dto.footprints.find(cell => times.includes(cell.time_ns) && prices.includes(cell.price)
          && [cell.buy_base, cell.sell_base, cell.unknown_base].some(value => typeof value === 'string' && /[1-9]/.test(value)));
        assert(selected, 'Frozen footprint has no occupied cell among the actual visible selectable rows/times');
      } else {
        assert(times.length && prices.length, 'Exact native selectors must expose actual rows/times');
        selected = { time_ns: times[0], price: prices[Math.floor(prices.length / 2)] };
      }
      await time.selectOption(selected.time_ns);
      await price.selectOption(selected.price);
      assert.equal(await time.inputValue(), selected.time_ns);
      assert.equal(await price.inputValue(), selected.price);
      // The displayed grid retains unchanged columns from earlier responses.
      // Locate native provenance without importing/rebuilding the UI's grid or
      // demanding that an incremental response resend the whole time selector.
      const heldIndex = observed.bodies.findIndex(item => item.id === held.responseId);
      const columnResponse = observed.bodies.slice(0, heldIndex + 1).reverse().find(item => {
        if (item.path !== '/api/v1/visualization' || item.status !== 200 || item.body?.grid_id !== dto.grid_id
          || item.body.generation !== held.generation || item.body.instrument_id !== held.instrument_id
          || item.body.clock_id !== dto.clock_id || item.body.time_axis.source_identity !== held.sourceIdentity
          || !item.body.columns?.some(column => column.time_ns === selected.time_ns)) return false;
        return run.requests.find(request => request.id === item.id)?.payload?.session_id === held.frame.session_id;
      });
      const nativeColumn = columnResponse?.body.columns.find(column => column.time_ns === selected.time_ns);
      assert(nativeColumn, 'Selected UI time has no observed same-scope native column provenance');
      await capture('historical-selection', { selected, complete_window: dto.complete_window, truncated: dto.truncated, reasons: dto.reasons,
        nativeColumnProvenance: { responseId: columnResponse.id, responseViewId: columnResponse.body.view_id,
          paintedViewId: held.viewId, gridId: dto.grid_id, unchangedFromEarlierResponse: columnResponse.id !== held.responseId,
          column: nativeColumn, note: 'Original native column retained by the drawn grid; earlier column provenance is not current admission.' } });
      const separator = pane.getByRole('separator', { name: 'Exact measurement width', exact: true });
      const sizing = () => separator.evaluate(node => ({ value: node.getAttribute('aria-valuenow'), min: node.getAttribute('aria-valuemin'),
        max: node.getAttribute('aria-valuemax'), focused: document.activeElement === node,
        inspectorWidth: node.closest('.m4-chart-body')?.querySelector('.m4-chart-inspector')?.getBoundingClientRect().width }));
      await separator.focus();
      const original = await sizing();
      // Reverse horizontal separator: Right reduces, Left increases width.
      await separator.press('ArrowRight');
      const right = await sizing();
      await capture('keyboard-right', { original, current: right });
      await separator.press('ArrowLeft');
      const left = await sizing();
      await capture('keyboard-left', { previous: right, current: left });
      if (right.value === original.value || left.value === right.value) productFailure(`${label}: inspector keyboard resize did not change width`, { original, right, left });
      await separator.scrollIntoViewIfNeeded();
      const bounds = await separator.boundingBox();
      assert(bounds, 'Visible inspector separator must have pointer bounds');
      const x = bounds.x + bounds.width / 2, y = bounds.y + Math.min(bounds.height / 2, 80);
      await page.mouse.move(x, y); await page.mouse.down();
      await page.mouse.move(x + 24, y, { steps: 4 }); await page.mouse.up();
      const dragged = await sizing();
      await capture('pointer-resized', { previous: left, current: dragged, pointerDeltaCSS: 24 });
      if (dragged.value === left.value) productFailure(`${label}: inspector pointer resize did not change width`, { left, dragged });
      if (viewport.width === 390) {
        const exact = pane.getByRole('region', { name: 'Exact aggregates, scroll horizontally for full values', exact: true });
        await exact.focus();
        const before = await exact.evaluate(node => ({ left: node.scrollLeft, width: node.clientWidth, scrollWidth: node.scrollWidth }));
        for (let index = 0; index < 12; index++) await exact.press('ArrowRight');
        const after = await exact.evaluate(node => ({ left: node.scrollLeft, width: node.clientWidth, scrollWidth: node.scrollWidth }));
        await capture('narrow-exact-horizontal-keyboard', { before, after });
        if (before.scrollWidth > before.width && after.left <= before.left) productFailure(`${label}: exact evidence keyboard scroll did not move`, { before, after });
      }
      await pane.getByRole('button', { name: 'Close Chart Inspector', exact: true }).click();
      const returnedFocus = await pane.evaluate(node => {
        const active = document.activeElement;
        return { withinPane: node.contains(active), name: active?.getAttribute('aria-label'), text: active?.textContent,
          visible: !!active?.getClientRects().length && !active?.closest('[hidden]') };
      });
      await capture('closed-focus-return', { returnedFocus });
      if (!returnedFocus.withinPane || !returnedFocus.visible) productFailure(`${label}: inspector close lost visible pane focus`, returnedFocus);
      if (!wasFrozen) await freeze.click();
    };
    const narrowPriceJourney = async label => {
      const chart = page.getByTestId('price-chart');
      await chart.getByRole('button', { name: 'Fit', exact: true }).focus();
      await page.keyboard.press('Tab');
      await shot(`${label}-narrow-latest-keyboard-focus`);
      await page.keyboard.press('Tab'); await page.keyboard.press('Tab');
      await shot(`${label}-narrow-final-viewport-control-keyboard`);
      const right = chart.getByRole('button', { name: 'Scroll Exact candle readout; scroll horizontally for all values right', exact: true });
      await right.focus();
      for (let index = 0; index < 3; index++) await right.press('Enter');
      const volume = await chart.locator('.price-chart__volume').evaluate(node => {
        const rect = node.getBoundingClientRect(), row = node.closest('.price-chart__legend').getBoundingClientRect();
        return { text: node.innerText, exact: node.querySelector('dd')?.getAttribute('title'),
          fullyVisible: rect.left >= Math.max(0, row.left) && rect.right <= Math.min(innerWidth, row.right),
          left: rect.left, right: rect.right, rowLeft: row.left, rowRight: row.right };
      });
      await shot(`${label}-narrow-final-volume-keyboard`, { volume });
      if (!volume.fullyVisible) productFailure(`${label}: final exact volume is not horizontally reachable`, volume);
      await chart.getByRole('button', { name: 'Scroll Exact candle readout; scroll horizontally for all values left', exact: true }).click();
    };
    try {
      const catalogResponse = await context.request.get(`${base.origin}/api/v1/instruments`, { maxRedirects: 0 });
      assert(catalogResponse.ok(), 'Native source discovery failed');
      const catalog = await catalogResponse.json();
      await writeFile(join(directory, 'catalog.json'), `${JSON.stringify(catalog, null, 2)}\n`, { flag: 'wx', mode: 0o600 });
      const sources = catalog.sources.filter(source => source.status === 'ready' && source.synthetic && source.recording
        && source.mode !== 'live' && (source.label?.includes(SOURCE) || source.id?.includes(SOURCE)));
      assert.equal(sources.length, 1, 'Require exactly one ready synthetic recorded pr3-native-population-v1, with actual runtime id; no guessed UUID or fallback');
      run.source = sources[0];
      const directoryResponse = await context.request.get(`${base.origin}/api/v1/instruments?source_id=${encodeURIComponent(run.source.id)}&include_sources=false`, { maxRedirects: 0 });
      assert(directoryResponse.ok(), 'Instrument discovery failed');
      const instruments = await directoryResponse.json();
      await writeFile(join(directory, 'instruments.json'), `${JSON.stringify(instruments, null, 2)}\n`, { flag: 'wx', mode: 0o600 });
      run.instruments = [SPOT, PERP].map(id => {
        const item = instruments.instruments.find(instrument => instrument.instrument_id === id);
        assert(item, `Missing exact native instrument ${id}`); return item;
      });
      await page.goto(`${base.origin}/?source=${encodeURIComponent(run.source.id)}`, { waitUntil: 'domcontentloaded' });
      await ready();
      await selectInstrument(SPOT, 'Coinbase');
      await seek('1672');
      assertPin(observed.frame);
      // Fresh grid defaults intentionally match the dense before capture; do not
      // impose the sparse collector's balanced preset or seed preferences.
      await lens('Price action');
      const side = page.getByRole('combobox', { name: 'Side evidence', exact: true });
      await side.selectOption('native');
      await page.getByRole('button', { name: 'Session trades', exact: true }).click();
      await page.getByRole('combobox', { name: 'All candle intervals', exact: true }).selectOption('1m');
      const positioning = page.getByRole('button', { name: 'OI & funding', exact: true });
      if (await positioning.getAttribute('aria-pressed') === 'true') await positioning.click();
      for (const theme of report.themes) {
        const picker = page.getByRole('combobox', { name: 'Theme', exact: true });
        await reveal(picker); await picker.selectOption(theme.value); await closeDetails(page);
        await lens('Price action');
        await shot(`${theme.label}-price-fit-D1672`, await priceReady());
        if (viewport.width === 390) await narrowPriceJourney(theme.label);
        await lens('Executed');
        const primary = page.getByTestId('chart-pane-heatmap');
        const entry = await nativeReady(primary);
        if (theme.value === 'dark-dull') assert.equal(entry.attributes['data-profile-quantity-mode'], 'fit', 'First Executed entry must use its initial held fit');
        await shot(`${theme.label}-executed-entry-before-operator-adjustment`, { ...entry,
          firstExecutedEntryInDocument: theme.value === 'dark-dull',
          note: 'Unadjusted on-entry presentation; Paper reuses this document’s explicitly retained earlier settings, not a new default claim' });
        if (viewport.width === 390) {
          await page.locator('#market-panel-dom').scrollIntoViewIfNeeded();
          await shot(`${theme.label}-narrow-native-book`);
          await page.locator('#market-panel-tape').scrollIntoViewIfNeeded();
          await shot(`${theme.label}-narrow-native-tape`);
          await page.locator('.obi-history').scrollIntoViewIfNeeded();
          await shot(`${theme.label}-narrow-obi-visible-theme-paint`, { phase: 'After real scrolling into the visible OBI canvas' });
          if (theme.value === 'light-dull') {
            for (const reverse of [{ value: 'dark-dull', label: 'Graphite-reverse' }, { value: 'light-dull', label: 'Paper-return' }]) {
              await reveal(picker); await picker.selectOption(reverse.value); await closeDetails(page);
              await page.getByRole('button', { name: 'Function directory', exact: true }).scrollIntoViewIfNeeded();
              const hidden = await obiSample(page);
              assert.equal(hidden.intersects, false, 'Theme change offscreen OBI evidence requires actual non-intersection');
              await shot(`${reverse.label}-narrow-obi-offscreen`, { obiBeforeReentry: hidden });
              await page.locator('.obi-history').scrollIntoViewIfNeeded();
              await shot(`${reverse.label}-narrow-obi-reentered`, { phase: 'Actual current-theme pixels required after reentry; no sleep or injected invalidation' });
            }
          }
        }
        for (const [name, mode] of [['Resting', 'heatmap'], ['Executed', 'profile']]) {
          await lens(name);
          // Resting/Executed are lenses of the primary native owner. The
          // secondary flow owner is the separate Native footprint surface.
          const pane = page.getByTestId('chart-pane-heatmap');
          await configureNative(pane, mode);
          await shot(`${theme.label}-${name.toLowerCase()}-D1672`, await nativeReady(pane));
          if (mode === 'heatmap') await inspectorJourney(pane, `${theme.label}-resting`);
          else {
            await pane.getByRole('button', { name: 'Fit quantity', exact: true }).click();
            await shot(`${theme.label}-executed-explicit-refit`, { ...await nativeReady(pane), action: 'Explicit Fit quantity, distinct from initial entry and manual ceiling' });
          }
        }
        await lens('Footprint');
        const footprint = page.getByRole('region', { name: 'Footprint', exact: true });
        await footprint.getByRole('radio', { name: 'Bid × Ask', exact: true }).click();
        await shot(`${theme.label}-display-footprint-D1672`, { paint: await settledPaint(page, footprint), source: 'Display projection, not native-grid footprint' });
        const displayMeasurement = page.getByRole('group', { name: 'Display footprint measurement', exact: true });
        await displayMeasurement.focus(); await displayMeasurement.press('ArrowLeft'); await displayMeasurement.press('ArrowUp');
        await shot(`${theme.label}-display-footprint-keyboard-selected-labels`, { paint: await settledPaint(page, footprint),
          interaction: 'Real keyboard-selected column/row; corrected axis/overlay labels remain the renderer’s own pixels' });
        if (viewport.width === 390) {
          for (const mode of ['Delta', 'Volume']) {
            const radio = footprint.getByRole('radio', { name: mode, exact: true });
            await radio.focus(); await radio.press('Space');
            await shot(`${theme.label}-narrow-display-${mode.toLowerCase()}-keyboard`, { paint: await settledPaint(page, footprint) });
            assert.equal(await radio.getAttribute('aria-checked'), 'true');
          }
        }
        await page.getByRole('button', { name: 'Native footprint', exact: true }).click();
        await configureNative(page.getByTestId('chart-pane-flow'), 'footprint');
        await shot(`${theme.label}-native-footprint-D1672`, await nativeReady(page.getByTestId('chart-pane-flow')));
        await inspectorJourney(page.getByTestId('chart-pane-flow'), `${theme.label}-native-footprint`, true);
      }
      if (recordVideo) {
        const picker = page.getByRole('combobox', { name: 'Theme', exact: true });
        await reveal(picker); await picker.selectOption('dark-dull'); await closeDetails(page);
        await lens('Price action');
        await priceReady();
        const plot = page.getByRole('group', { name: 'Price action chart', exact: true });
        await plot.focus(); await plot.press('Escape');
        await shot('price-current');
        await plot.press('ArrowLeft'); await plot.press('ArrowLeft');
        await shot('price-inspected', { interaction: 'Real focused keyboard ArrowLeft twice; current and inspected are not conflated' });
        await activity('price-visible-idle');
        await lens('Footprint');
        const footprint = page.getByRole('region', { name: 'Footprint', exact: true });
        for (const mode of ['Bid × Ask', 'Delta', 'Volume']) {
          await footprint.getByRole('radio', { name: mode, exact: true }).click();
          await shot(`display-${mode === 'Bid × Ask' ? 'bid-ask' : mode.toLowerCase()}`, { paint: await settledPaint(page, footprint) });
        }
        const measurement = page.getByRole('group', { name: 'Display footprint measurement', exact: true });
        await measurement.focus(); await measurement.press('ArrowLeft');
        await shot('display-inspected');
        const stats = await disclosure(page, 'Session stats');
        await stats.scrollIntoViewIfNeeded();
        run.sessionStats = { text: await stats.innerText(), frame: frameIdentity(observed.frame),
          displayedTickAndCoverage: await footprint.locator('footer').innerText(),
          interpretation: 'Displayed POC and VA low/high only; preserve with default rounded-row tick and unchanged VA% for independent raw comparison, not native exact-bin truth' };
        await shot('session-stats-poc-val-vah', run.sessionStats);
        await stats.locator(':scope > summary').click();
        await footprint.getByRole('button', { name: 'Indicators', exact: true }).click();
        const va = page.getByRole('radiogroup', { name: 'Value area size', exact: true });
        run.sessionStats.valueAreaControl = await va.evaluate(node => ({ text: node.innerText,
          choices: [...node.querySelectorAll('[role="radio"]')].map(button => ({ text: button.textContent, checked: button.getAttribute('aria-checked') })) }));
        await shot('display-default-value-area', { control: run.sessionStats.valueAreaControl });
        await page.keyboard.press('Escape');
        await closeDetails(page);
        await lens('Resting');
        const pane = page.getByTestId('chart-pane-heatmap');
        await configureNative(pane, 'heatmap');
        await nativeReady(pane);
        const nativePlot = pane.locator('.m4-chart-plot');
        await nativePlot.focus();
        const nativeBounds = await nativePlot.boundingBox();
        assert(nativeBounds, 'Native plot must have real bounds');
        await page.mouse.move(nativeBounds.x + nativeBounds.width * 0.45, nativeBounds.y + nativeBounds.height * 0.4);
        await shot('native-inspected-focus');
        const freeze = pane.getByTestId('view-freeze');
        await freeze.click();
        assert.equal(await freeze.getAttribute('aria-pressed'), 'true');
        const frozenView = await pane.getByTestId('market-charts').getAttribute('data-painted-view-id');
        await shot('resting-frozen');
        await lens('Footprint');
        await page.getByRole('button', { name: 'Native footprint', exact: true }).click();
        const flow = page.getByTestId('chart-pane-flow');
        assert.equal(await flow.getByTestId('view-freeze').getAttribute('aria-pressed'), 'false', 'Primary native freeze leaked to the secondary native owner');
        await nativeReady(flow);
        await activity('resting-hidden-frozen-native-footprint-visible');
        await lens('Resting');
        assert.equal(await freeze.getAttribute('aria-pressed'), 'true', 'Hidden resting freeze was lost');
        assert.equal(await pane.getByTestId('market-charts').getAttribute('data-painted-view-id'), frozenView, 'Hidden frozen painted identity changed');
        await shot('resting-return-frozen');
        await freeze.click();
        await nativeReady(pane);
        await activity('resting-visible-idle');
        await pane.getByRole('button', { name: 'Exact measurement', exact: true }).click();
        await shot('native-exact-measurement');
        const timeSelect = pane.getByRole('combobox', { name: 'Exact sampled time', exact: true });
        await timeSelect.waitFor({ state: 'visible' });
        const times = await timeSelect.locator('option').evaluateAll(nodes => nodes.filter(node => !node.disabled).map(node => node.value));
        assert(times.length > 1, 'Dense exact measurement needs multiple actual samples');
        await timeSelect.selectOption(times[0]);
        await shot('native-exact-historical-sample');
        await pane.getByRole('button', { name: 'Close Chart Inspector', exact: true }).click();
        await closeDetails(page);
        await lens('Price action');
        await disclosure(page, 'Precision');
        await shot('precision-defaults');
        const precision = page.locator('details[open]').filter({ has: page.locator('summary').filter({ hasText: /^Precision$/ }) });
        const selects = precision.getByRole('combobox');
        assert(await selects.count() > 0, 'Precision must expose actual selects');
        for (let index = 0; index < await selects.count(); index++) {
          const select = selects.nth(index);
          const initial = await select.inputValue();
          const options = await select.locator('option').evaluateAll(nodes => nodes.filter(node => !node.disabled).map(node => ({ value: node.value, label: node.textContent })));
          const alternative = options.find(option => option.value !== initial);
          if (alternative) {
            await select.selectOption(alternative.value);
            await shot(`precision-select-${index + 1}`, { initial, selected: alternative, options, semantics: 'Presentation only; actual requests/DTOs retained in network journal' });
            await select.selectOption(initial);
          }
        }
        await closeDetails(page);
        await lens('Resting');
        const overlay = pane.getByRole('checkbox', { name: 'Observed price overlay', exact: true });
        const overlayStatus = pane.getByRole('status', { name: 'Observed price overlay status', exact: true });
        await reveal(overlay);
        if (await overlay.isDisabled()) {
          await shot('observed-overlay-unavailable', { reason: await overlayStatus.innerText(), title: await overlay.getAttribute('title') });
        } else {
          await overlay.uncheck();
          await shot('observed-overlay-off', { status: await overlayStatus.innerText() });
          await overlay.check();
          await nativeReady(pane);
          await shot('observed-overlay-on-or-reason', { status: await overlayStatus.innerText(),
            note: 'Enabled does not imply compatible; the actual visible compatibility/refusal reason owns the claim' });
          await overlay.uncheck();
        }
        await closeDetails(page);
        await lens('Footprint');
        await page.getByRole('button', { name: 'Native footprint', exact: true }).click();
        await shot('native-footprint', await nativeReady(flow));
        // Retain the preceding short-window baseline. This is an explicit
        // operator qualification view, not a change to production defaults.
        await flow.getByRole('combobox', { name: 'Time bucket', exact: true }).selectOption('5000000000');
        await flow.getByRole('button', { name: / settings$/ }).click();
        const footprintRange = flow.getByRole('combobox', { name: 'Chart range', exact: true });
        const previousFootprintRange = await footprintRange.inputValue();
        await footprintRange.selectOption('30');
        const detailedFootprintSettings = {
          previousRange: previousFootprintRange, requestedRangeSeconds: await footprintRange.inputValue(),
          bucket_ns: await flow.getByRole('combobox', { name: 'Time bucket', exact: true }).inputValue(),
          requestedPriceAggregation: await flow.getByRole('combobox', { name: 'Price aggregation', exact: true }).inputValue(),
          contrastLog10: await flow.getByRole('slider', { name: 'Fixed contrast', exact: true }).inputValue(),
          contrastLabel: await flow.getByRole('slider', { name: 'Fixed contrast', exact: true }).getAttribute('aria-valuetext'),
          scope: 'Explicit 30s / 5s native selected-primary footprint at paused D1672; short-window baseline remains separate',
        };
        await flow.getByRole('button', { name: /^Close .* settings$/ }).click();
        await shot('native-footprint-explicit-30s-5s', { ...await nativeReady(flow, '30000000000'), operatorSettings: detailedFootprintSettings });
        const footprintFreeze = flow.getByTestId('view-freeze');
        const wasFootprintFrozen = await footprintFreeze.getAttribute('aria-pressed') === 'true';
        if (!wasFootprintFrozen) await footprintFreeze.click();
        const footprintEvidence = await nativeReady(flow, '30000000000');
        await flow.getByRole('button', { name: 'Exact measurement', exact: true }).click();
        const footprintPrice = flow.getByRole('combobox', { name: 'Exact visible price row', exact: true });
        const footprintTime = flow.getByRole('combobox', { name: 'Exact sampled time', exact: true });
        await footprintPrice.waitFor({ state: 'visible' });
        await footprintTime.waitFor({ state: 'visible' });
        const visiblePrices = await footprintPrice.locator('option').evaluateAll(nodes => nodes.filter(node => !node.disabled).map(node => node.value));
        const visibleTimes = await footprintTime.locator('option').evaluateAll(nodes => nodes.filter(node => !node.disabled).map(node => node.value));
        const footprintDTO = observed.bodies.find(item => item.id === footprintEvidence.responseId)?.body;
        const occupied = footprintDTO?.footprints.find(cell => visiblePrices.includes(cell.price) && visibleTimes.includes(cell.time_ns)
          && [cell.buy_base, cell.sell_base, cell.unknown_base].some(value => typeof value === 'string' && /[1-9]/.test(value)));
        assert(occupied, 'No occupied native footprint cell among the actual visible row/time options');
        await footprintTime.selectOption(occupied.time_ns);
        await footprintPrice.selectOption(occupied.price);
        const occupiedTimeGroups = [...new Set(footprintDTO.footprints.filter(cell =>
          [cell.buy_base, cell.sell_base, cell.unknown_base].some(value => typeof value === 'string' && /[1-9]/.test(value)))
          .map(cell => cell.time_ns))];
        const detailedExpected = { owner: 'flow', viewId: footprintEvidence.viewId, mode: footprintEvidence.mode,
          generation: footprintEvidence.generation, session_id: footprintEvidence.frame.session_id,
          inspectorOpen: true, inspectorWidth: Number(await flow.getByRole('separator', { name: 'Exact measurement width', exact: true }).getAttribute('aria-valuenow')),
          viewport };
        const detailedEvidence = { ...footprintEvidence, selectedNativeCell: occupied, operatorSettings: detailedFootprintSettings,
          resolvedPriceStep: footprintDTO.price_step, actualStartNs: footprintDTO.start_ns, actualEndNs: footprintDTO.end_ns,
          occupiedTimeGroups, explicitlyFrozenForInspection: true,
          complete_window: footprintDTO.complete_window, truncated: footprintDTO.truncated,
          reasons: footprintDTO.reasons, help: await flow.locator('.m4-chart-help').innerText(),
          scope: 'Exact selected native footprint bucket and visible price row; partial/truncated native window is not full market history' };
        await shot('native-footprint-30s-occupied-exact', detailedEvidence, detailedExpected);
        const aggregates = flow.getByRole('region', { name: 'Exact aggregates, scroll horizontally for full values', exact: true });
        const caption = aggregates.locator('caption');
        const selectedRow = aggregates.getByRole('rowheader', { name: occupied.price, exact: true }).locator('..');
        await caption.scrollIntoViewIfNeeded();
        await selectedRow.scrollIntoViewIfNeeded();
        await shot('native-footprint-30s-occupied-table-in-viewport', { ...detailedEvidence,
          tableCaption: await caption.innerText(), selectedRowText: await selectedRow.innerText(),
          selectedRowBounds: await selectedRow.boundingBox(),
          privacy: 'Private original; table reached by normal scrolling. Any downstream identifier crop/mask must be a separate derivative.' }, detailedExpected);
        await flow.getByRole('button', { name: 'Close Chart Inspector', exact: true }).click();
        if (!wasFootprintFrozen) await footprintFreeze.click();
        // Exact selected native side evidence is not a display/cohort selection.
        await lens('Price action');
        await side.selectOption('native');
        await priceReady();
        await shot('native-side-book-tape-touch-latest', { sideEvidence: 'Native primary, distinct from display cohort', frame: frameIdentity(observed.frame) });
        const book = page.locator('#market-panel-dom');
        await book.scrollIntoViewIfNeeded();
        await book.getByTestId('grouped-ladder').waitFor({ state: 'visible' });
        await shot('native-book-ungrouped-touch-spread', { scope: 'Native selected-instrument ladder; header health is not rewritten to match ladder eligibility' });
        const tape = page.locator('#market-panel-tape');
        await tape.scrollIntoViewIfNeeded();
        const latestTrade = tape.locator('.tape-scroll tbody tr').first();
        await latestTrade.waitFor({ state: 'visible' });
        await shot('native-latest-retained-trade', { latestVisibleRow: await latestTrade.innerText() });
        await latestTrade.getByRole('button', { name: /^Inspect trade / }).click();
        await shot('native-trade-exact-provenance');
        await page.getByRole('dialog', { name: 'Trade inspector', exact: true }).press('Escape');
        const domFreeze = page.getByRole('button', { name: 'Freeze DOM', exact: true });
        await domFreeze.click();
        const tapeFreeze = page.getByRole('button', { name: 'Freeze tape', exact: true });
        await tapeFreeze.click();
        await shot('native-side-independent-freezes');
        await lens('Resting'); await lens('Price action');
        assert.equal(await page.getByRole('button', { name: 'Unfreeze DOM', exact: true }).getAttribute('aria-pressed'), 'true');
        assert.equal(await page.getByRole('button', { name: 'Resume tape', exact: true }).getAttribute('aria-pressed'), 'true');
        await page.getByRole('button', { name: 'Unfreeze DOM', exact: true }).click();
        await page.getByRole('button', { name: 'Resume tape', exact: true }).click();
        const nav = page.getByRole('navigation', { name: 'Task navigation', exact: true });
        await nav.getByRole('button', { name: 'Microstructure', exact: true }).click();
        assert.equal(await nav.getByRole('button', { name: 'Microstructure', exact: true }).getAttribute('aria-current'), 'page');
        await shot('microstructure-entry', { drawerExpanded: await page.getByRole('button', { name: 'Workflow inspector', exact: true }).getAttribute('aria-expanded') });
        const collapse = page.getByRole('button', { name: 'Collapse workflow drawer', exact: true });
        if (await collapse.isVisible()) await collapse.click();
        await lens('Resting');
        await configureNative(pane, 'heatmap');
        await shot('microstructure-resting-D1672', { ...await nativeReady(pane),
          task: 'Microstructure', drawer: 'Collapsed through public control if initially open' });
        await activity('microstructure-resting-visible-price-hidden');
        // Microstructure is analytical, not a hidden Market workspace. System
        // provides a genuinely hidden analytical stage without a new owner.
        await nav.getByRole('button', { name: 'System', exact: true }).click();
        await activity('analytical-panes-hidden-system');
        await nav.getByRole('button', { name: 'Market', exact: true }).click();
        await lens('Price action');
        await priceReady();
        await selectInstrument(PERP, 'Hyperliquid');
        await seek('1672');
        await lens('Price action');
        await page.getByRole('button', { name: 'Session trades', exact: true }).click();
        await positioning.click();
        const positioningResponse = await until('separate selected Hyperliquid positioning response', () => [...observed.bodies].reverse().find(item => item.path === '/api/v1/positioning'
          && item.body?.generation === observed.frame.generation && item.body.instrument_id === PERP && item.status === 200));
        await until('positioning visible selected identity', async () => await page.getByTestId('price-chart').getAttribute('data-positioning-instrument') === PERP);
        await page.getByTestId('price-chart').getByRole('button', { name: 'Fit', exact: true }).click();
        await shot('hyperliquid-perp-positioning-D1672', { responseId: positioningResponse.id, instrument: PERP,
          scope: 'Separate primary perpetual selection at D1672; no Coinbase/Hyperliquid financial or atomic-prefix equivalence' });
        await positioning.click();
        await selectInstrument(SPOT, 'Coinbase');
        for (const delivery of ['583', '584', '0', '590', '592']) {
          await seek(delivery);
          await lens('Price action');
          // A truly unavailable cohort can correctly issue no candle query.
          // Observe the bounded public state instead of retrying or demanding
          // fabricated empty DTOs; keep any actual response in the journal.
          await page.getByTestId('price-chart').scrollIntoViewIfNeeded();
          await sleep(1000);
          run.observations.push({ kind: 'cut-candle-request', delivery, generation: observed.frame.generation,
            responses: observed.bodies.filter(item => item.path === '/api/v1/candles' && item.body?.generation === observed.frame.generation)
              .map(item => ({ id: item.id, status: item.status, candleStatus: item.body.status })),
            visibleState: await page.getByTestId('price-chart').innerText() });
          await shot(`D${delivery}-price-native-side`, { expectedScenario: delivery === '0' ? 'Unavailable, not zero' : ['583', '584'].includes(delivery) ? 'Real recorded gap' : 'Recorded recovery; book/trade readiness independent', actualFrame: frameIdentity(observed.frame) });
          await lens('Resting');
          await pane.scrollIntoViewIfNeeded();
          await sleep(400);
          await shot(`D${delivery}-resting-state`, { note: 'Actual empty/ineligible/partial/ready presentation preserved; no inferred gap status' });
        }
        await seek('1672'); await lens('Price action');
        await shot('recovered-dense-D1672', await priceReady());
      }
      assertPin(observed.frame);
      assert.equal(run.nativeCreates, 1, 'Exactly one native owner per document required');
      assert.equal(run.networkViolations.length, 0, 'Unexpected network or operational mutation');
      assert.equal(run.pageErrors.length, 0, 'Browser runtime errors are evidence failures');
      assert.equal(run.httpErrors.length, 0, 'HTTP errors retained; collection cannot be declared passed');
      run.status = run.failures.length ? 'failed' : 'collected';
    } catch (error) {
      run.status = 'failed';
      run.failures.push(String(error.stack || error));
      report.failures.push({ runId, reason: String(error.stack || error) });
      try { await shot('FAILURE', { error: String(error.stack || error) }); }
      catch (failure) { run.failures.push(`Failure screenshot unavailable: ${failure}`); }
    } finally {
      await context.close().catch(error => run.failures.push(`Close: ${error}`));
      await Promise.all([...pending]);
      await writes;
      if (ioError) { report.failures.push({ runId, reason: `Evidence write failed: ${ioError}` }); run.status = 'failed'; }
      if (recordVideo && page.video()) {
        try {
          const filename = await page.video().path();
          const bytes = await readFile(filename);
          Object.assign(report.video, { status: 'recorded', filename: relative(output, filename), bytes: bytes.length, sha256: sha(bytes),
            note: 'Private real-control walkthrough in the already-required 1920 document; no second native session' });
        } catch (error) { report.failures.push({ runId, reason: `Video unavailable: ${error}` }); report.video.status = 'failed'; }
      }
      await persist();
    }
  }
  report.status = report.failures.length ? 'failed' : 'collected';
} catch (error) {
  report.status = 'failed';
  report.failures.push({ reason: String(error.stack || error) });
} finally {
  clearTimeout(deadline);
  await browser?.close();
  report.finishedAt = new Date().toISOString();
  report.nativeCreateCount = report.runs.reduce((count, run) => count + run.nativeCreates, 0);
  await persist();
}
console.log(JSON.stringify({ status: report.status, manifest: manifestPath, captures: report.captures.length, nativeCreates: report.nativeCreateCount }));
process.exitCode = report.status === 'collected' ? 0 : 1;
