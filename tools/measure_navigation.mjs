#!/usr/bin/env node
/** Run from the repository root with its already-installed Playwright/Chromium.
 * node tools/measure_navigation.mjs BASE_URL OUT WIDTH [CYCLES] [--trace]
 * WIDTH: 1440, 1920 or 390. CYCLES: warm cycles, default 2, maximum 30.
 * OUT must be a NEW absolute directory outside the checkout. Never overwrites.
 * Use an ordinary production CLI `serve` process with the offline demo available.
 * --trace is a SEPARATE diagnostic invocation, not comparable timing evidence.
 * No server, build, fixture service, injected app state, transport or archive writes.
 */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
import { mkdir, realpath, readFile, writeFile, appendFile } from 'node:fs/promises';
import { dirname, relative, isAbsolute, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { cpus, platform, release, totalmem } from 'node:os';
import { performance as nodeClock } from 'node:perf_hooks';

const args = process.argv.slice(2);
const traceMode = args.at(-1) === '--trace';
if (traceMode) args.pop();
assert(args.length === 3 || args.length === 4,
  'Usage: node tools/measure_navigation.mjs BASE_URL OUT WIDTH [CYCLES] [--trace]');
const [base, output, widthText, cyclesText = '2'] = args;
const origin = new URL(base);
assert(origin.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(origin.hostname)
  && origin.port && origin.pathname === '/' && !origin.search && !origin.hash && !origin.username && !origin.password,
  'BASE_URL must be an explicit loopback HTTP port, with no path/query/credentials');
assert(['1440', '1920', '390'].includes(widthText), 'WIDTH must be 1440, 1920 or 390');
assert(/^\d+$/.test(cyclesText) && Number(cyclesText) >= 1 && Number(cyclesText) <= 30, 'CYCLES must be 1..30');
assert(isAbsolute(output), 'OUT must be absolute');
const root = await realpath(process.cwd());
const parent = await realpath(dirname(output));
const out = join(parent, output.split('/').filter(Boolean).at(-1));
const inside = relative(root, out);
assert(inside === '..' || inside.startsWith('../'), 'OUT must be outside the checkout');
await mkdir(out, { mode: 0o700 }); // exclusive: an existing evidence directory is never reused
const width = Number(widthText), height = width === 390 ? 844 : width === 1920 ? 1080 : 900;
const timeout = 15000;
const names = ['Market', 'Microstructure', 'Capture & Replay', 'Simulation', 'Research', 'System'];
const cycleOrder = [...names.slice(1), names[0]];
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const textError = error => String(error?.stack ?? error);
const report = {
  schema: 'phase-iv-browser-1', status: 'running', started: new Date().toISOString(),
  invocation: process.argv, baseURL: origin.href, viewport: { width, height }, warmCycles: Number(cyclesText),
  mode: traceMode ? 'separate-trace-diagnostic' : 'measurement',
  environment: { node: process.version, platform: platform(), release: release(), cpus: cpus().map(cpu => cpu.model), memoryBytes: totalmem() },
  failures: [], steps: [], requests: [], sockets: [], assets: [], cleanup: [], validatorResponses: [],
  methodology: {
    source: 'Only a ready synthetic demo selected by the real discovery endpoint; paused owner, no replay commands.',
    cold: 'Fresh nonpersistent browser context and ordinary cache policy. Startup is Market cold; five other first visits use task navigation. The first-cycle final Market click is explicitly a first return, NOT a cold sample. No OS/backend cache eviction.',
    warm: 'Each later cycle visits all six destinations via actual accessible navigation; no reload or no-op active-tab click.',
    useful: 'Visible active main, exactly one matching aria-current navigation item, and workspace-specific native content. Chart identity must match the actual created session/generation/instrument.',
    latency: 'Trusted passive click listener timestamps event delivery. DOM readiness is sampled on rAF; ready-frame and next-frame timestamps are paint opportunities, NOT compositor/GPU completion. Pre-click automation/scroll is reported separately.',
    startup: 'Navigation timing, paint/LCP/longtask entries, native session response, and first useful Market content plus next rAF; discovery preflight excluded and separately timed.',
    requests: 'Issue-phase attribution, not response-arrival attribution; request timing/sizes plus raw CDP initiator/cache/network events. Requests crossing phases remain attributed to their issue phase. Do not sum overlapping network and CPU durations.',
    heap: 'Unforced Runtime.getHeapUsage and Performance.getMetrics before/after each action. No GC, retained-size or leak claim.',
    frames: 'All rAF gaps with phase attribution; document visibility recorded. Evidence capture, waits, screenshots and CDP perturb execution and have separate phases.',
    safety: 'No fixtures/mocks, DOM changes, app-store/localStorage writes, canvas method patches, API action calls, source switching, archive operations or provider launch. Only own demo sessions are deleted at teardown.',
    trace: 'Optional CDP trace is a separate invocation with a fresh OUT; never pool its timings with ordinary measurements.',
  },
};
const reportPath = join(out, 'report.json');
let phase = 'setup', browser, context, page, cdp, traceStarted = false;
let eventChain = Promise.resolve(), eventWriteFailure = null;
const pending = new Set(), owners = new Set(), requestRecords = new WeakMap();
const fail = (stage, error) => { report.failures.push({ stage, phase, at: new Date().toISOString(), error: textError(error) }); };
const persist = () => writeFile(reportPath, JSON.stringify(report, null, 2) + '\n', { mode: 0o600 });
function event(kind, data) {
  const row = JSON.stringify({ kind, phase, nodeMs: nodeClock.now(), data }) + '\n';
  eventChain = eventChain.then(() => appendFile(join(out, 'events.ndjson'), row, { mode: 0o600 }))
    .catch(error => { eventWriteFailure ??= error; });
}
function track(promise, stage) {
  const task = promise.catch(error => fail(stage, error)).finally(() => pending.delete(task));
  pending.add(task);
}
async function drain() { while (pending.size) await Promise.all([...pending]); }
const distribution = values => {
  const sorted = values.filter(Number.isFinite).sort((a, b) => a - b);
  return { count: sorted.length, method: 'nearest-rank', p50: sorted[Math.ceil(sorted.length * .5) - 1] ?? null,
    p95: sorted[Math.ceil(sorted.length * .95) - 1] ?? null, p99: sorted[Math.ceil(sorted.length * .99) - 1] ?? null,
    max: sorted.at(-1) ?? null, over33ms: sorted.filter(value => value > 33.333).length,
    over50ms: sorted.filter(value => value > 50).length };
};

// Only the diagnostic pass installs React's standard global hook. Count commits
// (not render duration) and performed work by fiber name; never retain the tree.
function reactDiagnostics() {
  const commits = [];
  Object.defineProperty(window, '__phaseIVReact', { value: commits });
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true,
    inject: () => 1,
    onCommitFiberRoot(_renderer, root) {
      const counts = {}, stack = [root.current];
      while (stack.length) {
        const node = stack.pop();
        if (node.sibling) stack.push(node.sibling);
        if (node.child) stack.push(node.child);
        if (!(node.flags & 1)) continue;
        const type = node.type;
        const label = type?.displayName || type?.name || type?.render?.name;
        if (label) counts[label] = (counts[label] ?? 0) + 1;
      }
      commits.push({ at: performance.now(), phase: window.__phaseIVObserver?.phase, counts });
    },
  };
}

// All browser-side state belongs ONLY to this observer. No app state or DOM mutation.
function observe() {
  const state = { phase: 'startup', frames: [], clicks: [], entries: [], visibility: [], startup: null, owner: null, overflow: 0 };
  Object.defineProperty(window, '__phaseIVObserver', { value: state });
  const visible = node => {
    // Canvas layers are intentionally aria-hidden; that does not hide their pixels.
    if (!node || !node.isConnected || node.closest('[hidden],[inert]')) return false;
    const style = getComputedStyle(node), box = node.getBoundingClientRect();
    if (style.display === 'none' || style.visibility !== 'visible' || Number(style.opacity) === 0 || box.width <= 0 || box.height <= 0) return false;
    let left = Math.max(0, box.left), right = Math.min(innerWidth, box.right);
    let top = Math.max(0, box.top), bottom = Math.min(innerHeight, box.bottom);
    for (let p = node.parentElement; p; p = p.parentElement) {
      const s = getComputedStyle(p), b = p.getBoundingClientRect();
      if (s.display === 'none' || s.visibility !== 'visible' || Number(s.opacity) === 0) return false;
      if (/(auto|scroll|hidden|clip)/.test(s.overflowX)) { left = Math.max(left, b.left + p.clientLeft); right = Math.min(right, b.left + p.clientLeft + p.clientWidth); }
      if (/(auto|scroll|hidden|clip)/.test(s.overflowY)) { top = Math.max(top, b.top + p.clientTop); bottom = Math.min(bottom, b.top + p.clientTop + p.clientHeight); }
    }
    return right > left && bottom > top;
  };
  state.visible = visible;
  const chart = main => {
    const price = main.querySelector('[data-testid="price-chart"]');
    if (visible(price) && price.dataset.presentedSession && price.dataset.presentedGeneration && price.dataset.presentedInstrument
      && price.dataset.presentationActive === 'true' && !price.querySelector('.price-chart__empty,.is-stale')
      && [...price.querySelectorAll('canvas')].some(c => c.width > 0 && c.height > 0 && visible(c))
      && price.querySelector('.price-chart__legend dd[title]')) {
      if (state.owner && (price.dataset.presentedSession !== state.owner.session_id || price.dataset.presentedGeneration !== String(state.owner.generation)
        || price.dataset.presentedInstrument !== state.owner.selection.instrument_id)) return null;
      return { kind: 'price', attributes: { ...price.dataset }, readout: price.querySelector('.price-chart__legend')?.textContent };
    }
    const market = [...main.querySelectorAll('[data-testid="market-charts"]')].find(node => visible(node)
      && node.dataset.paintedViewId && node.dataset.paintedViewId === node.dataset.drawnViewId
      && node.dataset.paintedViewId === node.dataset.viewId && node.dataset.presentedInstrument && node.dataset.presentedGeneration
      && !node.querySelector('.m4-chart-empty,.m4-chart-error')
      && [...node.querySelectorAll('canvas')].some(c => c.width > 0 && c.height > 0 && visible(c)));
    if (!market) return null;
    if (state.owner && (market.dataset.presentedGeneration !== String(state.owner.generation)
      || market.dataset.presentedInstrument !== state.owner.selection.instrument_id)) return null;
    return { kind: 'native-canvas', attributes: { ...market.dataset } };
  };
  state.ready = name => {
    if (document.visibilityState !== 'visible') return null;
    const mains = [...document.querySelectorAll('main,[role="main"]')].filter(visible);
    const current = document.querySelectorAll('nav[aria-label="Task navigation"] [aria-current="page"]');
    if (mains.length !== 1 || mains[0].getAttribute('aria-label') !== name || current.length !== 1 || current[0].getAttribute('aria-label') !== name) return null;
    const main = mains[0], buttons = [...main.querySelectorAll('button')];
    const button = label => buttons.find(node => node.textContent.trim() === label && visible(node) && !node.disabled);
    let evidence;
    if (name === 'Market' || name === 'Microstructure') {
      evidence = chart(main);
      if (!evidence) return null;
      if (name === 'Microstructure') {
        const selected = main.querySelector('[role="tablist"][aria-label="Chart workspace"] [aria-selected="true"]');
        if (!selected || !/Resting|Liquidity/.test(selected.textContent)) return null;
        evidence.selectedChart = selected.textContent;
      }
    } else if (name === 'Capture & Replay') {
      const scope = main.querySelector('select[aria-label="Capture scope"]');
      const disabled = buttons.filter(node => /^Record (selected instrument|session cohort)$/.test(node.textContent.trim()));
      if (!visible(scope) || !main.textContent.includes('Recording is available for public live data only.') || disabled.length !== 1 || !disabled[0].disabled) return null;
      evidence = { scope: scope.value, recordingDisabled: true, mode: 'demo read-only capture availability' };
    } else if (name === 'Simulation') {
      if (!button('Refresh native state') || ![...main.querySelectorAll('h2,h3')].some(node => visible(node) && node.textContent === 'Paper execution — native spot / perpetual simulation')) return null;
      evidence = { heading: 'Paper execution — native spot / perpetual simulation', refreshEnabled: true, text: main.innerText };
    } else if (name === 'Research') {
      const index = main.querySelector('section[aria-label="Research attempt index"]');
      if (!button('Refresh research') || !visible(index) || !main.textContent.includes('Offline research history')) return null;
      evidence = { heading: 'Offline research history', index: index.innerText, refreshEnabled: true };
    } else if (name === 'System') {
      const scope = main.querySelector('[data-testid="system-scope"]');
      if (!visible(scope) || !main.querySelector('.diagnostics[open]') || !scope.dataset.sessionId || !main.textContent.includes('Selected-market evidence reasons')) return null;
      if (state.owner && (scope.dataset.sessionId !== state.owner.session_id || scope.dataset.generation !== String(state.owner.generation))) return null;
      evidence = { attributes: { ...scope.dataset }, text: scope.innerText };
    }
    return { name, at: performance.now(), evidence };
  };
  document.addEventListener('click', event => {
    if (!event.isTrusted) return;
    const target = event.target instanceof Element ? event.target.closest('button') : null;
    if (!target?.closest('nav[aria-label="Task navigation"]')) return;
    const name = target.getAttribute('aria-label');
    if (!['Market', 'Microstructure', 'Capture & Replay', 'Simulation', 'Research', 'System'].includes(name)) return;
    const sample = { name, phase: state.phase, at: performance.now(), trusted: true,
      wasCurrent: target.getAttribute('aria-current') === 'page', firstFrame: null, secondFrame: null, useful: null, usefulSecondFrame: null };
    state.clicks.push(sample);
    requestAnimationFrame(() => { sample.firstFrame = performance.now(); requestAnimationFrame(() => { sample.secondFrame = performance.now(); }); });
  }, { capture: true, passive: true });
  document.addEventListener('visibilitychange', () => state.visibility.push({ at: performance.now(), value: document.visibilityState }), { passive: true });
  performance.setResourceTimingBufferSize(20000);
  performance.addEventListener('resourcetimingbufferfull', () => { state.overflow++; });
  for (const type of ['paint', 'largest-contentful-paint', 'longtask', 'layout-shift']) {
    if (PerformanceObserver.supportedEntryTypes.includes(type)) new PerformanceObserver(list => {
      for (const entry of list.getEntries()) state.entries.push({ phase: state.phase, type, entry: entry.toJSON() });
    }).observe({ type, buffered: true });
  }
  let previous = null;
  function frame(at) {
    if (previous !== null) state.frames.push({ at, gap: at - previous, phase: state.phase, visibility: document.visibilityState });
    previous = at;
    if (!state.startup) { const useful = state.ready('Market'); if (useful) state.startup = { useful, secondFrame: null }; }
    else if (state.startup.secondFrame === null) state.startup.secondFrame = performance.now();
    const click = state.clicks.at(-1);
    if (click && !click.useful) click.useful = state.ready(click.name);
    else if (click?.useful && click.usefulSecondFrame === null) click.usefulSecondFrame = performance.now();
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

async function setPhase(value) {
  phase = value;
  if (page && !page.isClosed()) await page.evaluate(value => { window.__phaseIVObserver.phase = value; }, value);
}
async function metrics() {
  return { nodeMs: nodeClock.now(), browserMs: await page.evaluate(() => performance.now()),
    heap: await cdp.send('Runtime.getHeapUsage'), performance: await cdp.send('Performance.getMetrics') };
}
async function screenshot(label, record) {
  await setPhase(`evidence:${label}`);
  const path = join(out, `${label}.png`);
  const bytes = await page.screenshot({ path, fullPage: false, timeout });
  record.screenshot = { file: `${label}.png`, sha256: sha256(bytes), bytes: bytes.length, viewportOnly: true };
  record.visible = await page.evaluate(() => {
    const s = window.__phaseIVObserver, main = [...document.querySelectorAll('main,[role="main"]')].find(s.visible);
    return { main: main?.getAttribute('aria-label'), text: main?.innerText, documentWidth: document.documentElement.scrollWidth,
      viewportWidth: innerWidth, canvases: [...document.querySelectorAll('canvas')].map(canvas => {
        const b = canvas.getBoundingClientRect();
        return { backingWidth: canvas.width, backingHeight: canvas.height, visible: s.visible(canvas), bounds: { x: b.x, y: b.y, width: b.width, height: b.height } };
      }) };
  });
  assert.equal(record.visible.main, record.name, 'Screenshot must show the intended active workspace');
}
async function saveObserver() {
  if (!page || page.isClosed()) return;
  const data = await page.evaluate(() => {
    const s = window.__phaseIVObserver;
    return { phase: s.phase, timeOrigin: performance.timeOrigin, now: performance.now(), startup: s.startup, clicks: s.clicks,
      frames: s.frames, entries: s.entries, visibility: s.visibility, overflow: s.overflow, commits: window.__phaseIVReact,
      navigation: performance.getEntriesByType('navigation').map(e => e.toJSON()), resources: performance.getEntriesByType('resource').map(e => e.toJSON()) };
  });
  await writeFile(join(out, 'browser-raw.json'), JSON.stringify(data, null, 2) + '\n', { mode: 0o600 });
  report.frameGapsByPhase = Object.fromEntries([...new Set(data.frames.map(f => f.phase))].map(p => [p, distribution(data.frames.filter(f => f.phase === p).map(f => f.gap))]));
  report.interactions = data.clicks.map(c => ({ ...c, clickToUsefulMs: c.useful ? c.useful.at - c.at : null,
    clickToUsefulSecondFrameMs: c.usefulSecondFrame === null ? null : c.usefulSecondFrame - c.at }));
  report.startup = data.startup;
  if (data.overflow) fail('resource-buffer-overflow', `${data.overflow} resource timing overflows`);
}
async function visit(name, cohort, firstVisit) {
  const label = `${cohort}-${name.toLowerCase().replaceAll(/[^a-z]+/g, '-').replace(/-$/, '')}`;
  const step = { name, label, cohort, firstVisit, status: 'running' };
  report.steps.push(step);
  try {
    await setPhase(`prepare:${label}`);
    const navigation = page.getByRole('navigation', { name: 'Task navigation', exact: true });
    const button = navigation.getByRole('button', { name, exact: true });
    assert.notEqual(await button.getAttribute('aria-current'), 'page', 'Active-tab no-op is not a navigation measurement');
    await button.scrollIntoViewIfNeeded({ timeout });
    step.before = await metrics();
    const index = await page.evaluate(() => window.__phaseIVObserver.clicks.length);
    await setPhase(label);
    step.actionStartedNodeMs = nodeClock.now();
    await button.click({ timeout });
    await page.waitForFunction(({ index, name }) => {
      const s = window.__phaseIVObserver, c = s.clicks[index];
      return c && c.name === name && c.usefulSecondFrame !== null && s.ready(name);
    }, { index, name }, { timeout });
    step.actionCompletedNodeMs = nodeClock.now();
    step.observation = await page.evaluate(index => window.__phaseIVObserver.clicks[index], index);
    assert(!step.observation.wasCurrent, 'No-op navigation sample');
    step.after = await metrics();
    // Fixed, finite steady visible window; not a substitute for readiness.
    await setPhase(`dwell:${label}`);
    await page.waitForTimeout(500);
    if (firstVisit || cohort === 'first-cycle' || cohort === `warm-${cyclesText}`) await screenshot(label, step);
    step.status = 'passed';
  } catch (error) {
    step.status = 'failed'; step.error = textError(error); fail(label, error);
    try { await screenshot(`${label}-failure`, step); } catch (captureError) { fail(`${label}-failure-screenshot`, captureError); }
  }
  if (step.status === 'failed') throw new Error(`Incomplete destination: ${label}`);
  if (name === 'Market') await persist();
}

const interrupt = signal => {
  fail('interrupted', signal);
  event('interrupted', signal);
  if (page && !page.isClosed()) track(page.close(), 'interrupted-page-close');
};
const onInterrupt = () => interrupt('SIGINT'), onTerminate = () => interrupt('SIGTERM');
process.on('SIGINT', onInterrupt);
process.on('SIGTERM', onTerminate);
await persist();
try {
  const require = createRequire(process.cwd() + '/frontend/package.json');
  const { chromium } = require('@playwright/test');
  report.environment.playwright = require('@playwright/test/package.json').version;
  report.toolSha256 = sha256(await readFile(fileURLToPath(import.meta.url)));
  report.frontendPackageSha256 = sha256(await readFile(join(root, 'frontend/package.json')));
  browser = await chromium.launch({ headless: true });
  report.environment.chromium = browser.version();
  context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1, locale: 'en-US', timezoneId: 'UTC',
    colorScheme: 'dark', reducedMotion: 'no-preference', serviceWorkers: 'block', acceptDownloads: false });
  context.setDefaultTimeout(timeout);
  // Out-of-band, read-only discovery; never a fixture endpoint or provider command.
  const discoveryStart = nodeClock.now();
  const discovery = await context.request.get(new URL('/api/v1/instruments', origin).href, { timeout, maxRedirects: 0 });
  assert(discovery.ok(), `Discovery HTTP ${discovery.status()}`);
  const catalog = await discovery.json();
  const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
  assert(source, 'No real ready demo source; refusing live/replay fallback');
  report.discovery = { durationMs: nodeClock.now() - discoveryStart, source, status: discovery.status() };
  await discovery.dispose();
  await context.addInitScript(observe);
  if (traceMode) await context.addInitScript(reactDiagnostics);
  page = await context.newPage();
  page.on('console', message => { event('console', { type: message.type(), text: message.text(), location: message.location() }); if (message.type() === 'error') fail('console', message.text()); });
  page.on('pageerror', error => { event('pageerror', textError(error)); fail('pageerror', error); });
  page.on('crash', () => fail('page-crash', 'Chromium page crashed'));
  page.on('websocket', socket => { report.sockets.push({ url: socket.url(), phase }); if (!socket.url().startsWith(origin.href.replace('http:', 'ws:'))) fail('external-websocket', socket.url()); });
  const readPosts = new Set(['/api/v1/market-data', '/api/v1/visualization', '/api/v1/visualization/ack', '/api/v1/ladder', '/api/v1/candles', '/api/v1/positioning', '/api/v1/costs', '/api/v1/proposal-risk', '/api/v1/paper/query', '/api/v1/paper/runs', '/api/v1/journal/query', '/api/v1/alerts/query', '/api/v1/alerts/evidence', '/api/v1/context', '/api/v1/research/query']);
  page.on('request', request => {
    const url = new URL(request.url());
    const row = { id: report.requests.length + 1, phase, nodeStartMs: nodeClock.now(), url: request.url(), method: request.method(),
      resourceType: request.resourceType(), postData: request.postData(), status: null, finished: false };
    report.requests.push(row); requestRecords.set(request, row); event('request', row);
    if (url.origin !== origin.origin) fail('external-request', request.url());
    if (/\/@vite\/|\/@react-refresh|\/src\/.*\.[jt]sx?$/.test(url.pathname)) fail('nonproduction-frontend', request.url());
    if (!['GET', 'HEAD', 'OPTIONS'].includes(row.method)) {
      if (url.pathname === '/api/v1/sessions' && row.method === 'POST') {
        try { const input = request.postDataJSON(); assert(input.mode === 'demo' && input.source_id === source.id, 'Session creation must explicitly select the chosen demo'); }
        catch (error) { fail('unsafe-session-request', error); track(page.close(), 'unsafe-session-page-close'); }
      } else if (row.method !== 'POST' || !readPosts.has(url.pathname)) fail('unexpected-mutation', `${row.method} ${url.pathname}`);
    }
  });
  page.on('response', response => {
    const row = requestRecords.get(response.request());
    if (row) { row.status = response.status(); row.nodeResponseMs = nodeClock.now(); }
    if (response.status() >= 400) fail('http-response', `${response.status()} ${response.url()}`);
    const path = new URL(response.url()).pathname;
    if (path === '/api/v1/sessions' && response.request().method() === 'POST' && response.ok()) track((async () => {
      const frame = await response.json();
      if (frame.source?.mode === 'demo' && frame.source.id === source.id) owners.add(frame.session_id);
      else fail('non-demo-session', 'Created owner is not the selected demo');
    })(), 'session-owner-observation');
    if (['document', 'script', 'stylesheet'].includes(response.request().resourceType()) && response.ok()) track((async () => {
      const body = await response.body(); report.assets.push({ url: response.url(), status: response.status(), bytes: body.length, sha256: sha256(body) });
    })(), 'served-asset-hash');
  });
  page.on('requestfinished', request => track((async () => {
    const row = requestRecords.get(request);
    if (!row) return;
    row.finished = true; row.nodeEndMs = nodeClock.now(); row.timing = request.timing(); row.sizes = await request.sizes();
    row.durationMs = row.timing.responseEnd >= 0 ? row.timing.responseEnd : null;
    event('request-finished', row);
  })(), 'request-finish'));
  page.on('requestfailed', request => {
    const row = requestRecords.get(request);
    if (row) { row.finished = true; row.failure = request.failure(); row.timing = request.timing(); }
    event('request-failed', row ?? { url: request.url(), failure: request.failure() });
    // A conditional 304 catalog response has no body. Chromium reports
    // net::ERR_ABORTED after it delivers the 304 headers to fetch. Preserve
    // both events and never treat an absent/failed HTTP response as a 304.
    if (row?.status === 304 && request.method() === 'GET' &&
        ['/api/v1/instruments', '/api/v1/sources'].includes(new URL(request.url()).pathname) &&
        request.failure()?.errorText === 'net::ERR_ABORTED' && request.headers()['if-none-match']) {
      report.validatorResponses.push(row.id);
    } else fail('request-failed', `${request.url()} ${request.failure()?.errorText}`);
  });
  cdp = await context.newCDPSession(page);
  await cdp.send('Performance.enable');
  await cdp.send('Network.enable');
  for (const name of ['requestWillBeSent', 'responseReceived', 'loadingFinished', 'loadingFailed', 'requestServedFromCache', 'dataReceived']) cdp.on(`Network.${name}`, data => event(`CDP.Network.${name}`, data));
  if (traceMode) {
    await cdp.send('Tracing.start', { categories: 'devtools.timeline,v8,blink.user_timing,loading,disabled-by-default-devtools.timeline', transferMode: 'ReturnAsStream' });
    traceStarted = true;
  }
  report.preNavigationMetrics = await metrics();
  phase = 'startup';
  const createdPromise = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/sessions' && response.request().method() === 'POST', { timeout });
  // Attach rejection immediately, retaining it for the awaited startup boundary.
  createdPromise.catch(error => event('startup-response-wait-failure', textError(error)));
  report.navigationStartNodeMs = nodeClock.now();
  await page.goto(new URL(`/?source=${encodeURIComponent(source.id)}`, origin).href, { waitUntil: 'domcontentloaded', timeout });
  const created = await createdPromise;
  assert(created.ok(), `Session creation HTTP ${created.status()}`);
  const owner = await created.json();
  report.owner = owner;
  assert(owner.source.mode === 'demo' && owner.source.synthetic === true && owner.source.id === source.id && owner.status === 'paused' && owner.replay,
    'Actual created owner must be the paused synthetic replay demo');
  owners.add(owner.session_id);
  await page.evaluate(owner => { window.__phaseIVObserver.owner = owner; }, { session_id: owner.session_id, generation: owner.generation, selection: owner.selection });
  await page.waitForFunction(() => window.__phaseIVObserver.startup?.secondFrame !== null && window.__phaseIVObserver.startup
    && window.__phaseIVObserver.ready('Market') && /Connected/i.test(document.querySelector('.status')?.textContent ?? ''), null, { timeout });
  const startup = { name: 'Market', label: 'cold-startup-market', firstVisit: true, status: 'passed', after: await metrics() };
  report.steps.push(startup);
  await screenshot(startup.label, startup);
  await saveObserver(); await persist();
  for (const name of cycleOrder) await visit(name, 'first-cycle', name !== 'Market');
  for (let cycle = 1; cycle <= Number(cyclesText); cycle++) for (const name of cycleOrder) await visit(name, `warm-${cycle}`, false);
  await setPhase('final-owner-proof');
  const current = await context.request.get(new URL(`/api/v1/sessions/${encodeURIComponent(owner.session_id)}`, origin).href, { timeout, maxRedirects: 0 });
  assert(current.ok(), `Final owner HTTP ${current.status()}`);
  const finalOwner = await current.json(); await current.dispose();
  report.finalOwner = finalOwner;
  for (const key of ['session_id', 'generation', 'source', 'selection', 'status']) assert.deepEqual(finalOwner[key], owner[key], `Owner ${key} changed across navigation`);
  assert.deepEqual(finalOwner.replay?.cursor, owner.replay.cursor, 'Navigation advanced replay');
  assert.equal(owners.size, 1, 'Navigation replaced the owner');
  report.finalMetrics = await metrics();
} catch (error) {
  fail('run', error);
  if (page && !page.isClosed()) {
    try { await page.screenshot({ path: join(out, 'fatal.png'), timeout }); } catch (captureError) { fail('fatal-screenshot', captureError); }
  }
} finally {
  try { await saveObserver(); } catch (error) { fail('final-observer', error); }
  if (traceStarted) {
    try {
      const complete = new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('Trace completion timeout')), timeout);
        cdp.once('Tracing.tracingComplete', value => { clearTimeout(timer); resolve(value); });
      });
      complete.catch(error => event('trace-completion-failure', textError(error)));
      await cdp.send('Tracing.end');
      const { stream, dataLossOccurred } = await complete;
      report.trace = { file: 'chromium-trace.json', dataLossOccurred };
      if (dataLossOccurred) fail('trace', 'Chromium reports trace data loss');
      assert(stream, 'Trace stream missing');
      await writeFile(join(out, 'chromium-trace.json'), '', { flag: 'wx', mode: 0o600 });
      for (;;) {
        const part = await cdp.send('IO.read', { handle: stream, size: 1048576 });
        await appendFile(join(out, 'chromium-trace.json'), part.base64Encoded ? Buffer.from(part.data, 'base64') : part.data);
        if (part.eof) break;
      }
      await cdp.send('IO.close', { handle: stream });
    } catch (error) { fail('trace-finalization', error); }
  }
  phase = 'teardown';
  try { if (page && !page.isClosed()) await page.close(); } catch (error) { fail('page-close', error); }
  await drain();
  for (const id of owners) {
    try {
      const response = await context.request.delete(new URL(`/api/v1/sessions/${encodeURIComponent(id)}`, origin).href, { timeout, maxRedirects: 0 });
      report.cleanup.push({ ownedSession: id, status: response.status() });
      assert(response.ok() || response.status() === 404, `Owned-session cleanup HTTP ${response.status()}`);
      await response.dispose();
    } catch (error) { fail('owned-session-cleanup', error); }
  }
  try { await context?.close(); } catch (error) { fail('context-close', error); }
  try { await browser?.close(); } catch (error) { fail('browser-close', error); }
  await eventChain;
  if (eventWriteFailure) fail('event-persistence', eventWriteFailure);
  report.unfinishedRequests = report.requests.filter(row => !row.finished).map(row => row.id);
  if (report.unfinishedRequests.length) fail('unfinished-requests', JSON.stringify(report.unfinishedRequests));
  report.requestSummary = Object.fromEntries([...new Set(report.requests.map(row => row.phase))].map(p => {
    const rows = report.requests.filter(row => row.phase === p);
    return [p, { count: rows.length, durationMs: distribution(rows.map(row => row.durationMs).filter(value => value !== null && value !== undefined)),
      responseBodyBytes: rows.reduce((total, row) => total + (row.sizes?.responseBodySize ?? 0), 0),
      responseHeaderBytes: rows.reduce((total, row) => total + (row.sizes?.responseHeadersSize ?? 0), 0),
      missingSizes: rows.filter(row => !row.sizes).length }];
  }));
  report.finished = new Date().toISOString();
  report.status = report.failures.length ? 'failed' : 'passed';
  await persist();
  console.log(JSON.stringify({ status: report.status, report: reportPath, failures: report.failures.length }));
  process.exitCode = report.failures.length ? 1 : 0;
  process.off('SIGINT', onInterrupt);
  process.off('SIGTERM', onTerminate);
}
