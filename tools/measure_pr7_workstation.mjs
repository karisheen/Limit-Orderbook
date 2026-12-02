#!/usr/bin/env node
/**
 * PRIVATE, bounded production observations; no speed assertions or server setup.
 * Run the SAME collector/browser against separately served baseline and candidate:
 * node tools/measure_pr7_workstation.mjs --base http://127.0.0.1:8017 --output /private/existing-parent/base-measure --mode measure
 * node tools/measure_pr7_workstation.mjs --base http://127.0.0.1:8018 --output /private/existing-parent/candidate-measure --mode measure
 * Repeat with NEW output paths and --mode matrix for responsive screenshots.
 * Each server must be offline, with only its ready default synthetic demo and an
 * empty native registry. Never point this at a personal/shared workstation.
 * Only public UI presentation choices, native GET observations, and application
 * analytical reads are permitted. No replay, subscription, paper/configuration,
 * recording, preference API, database or global storage writes are performed.
 * Context closure is the ONLY cleanup: residual owners are reported, not deleted.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, realpath, stat, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { performance } from 'node:perf_hooks';
import { setTimeout as delay } from 'node:timers/promises';

process.umask(0o077);
const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const args = process.argv.slice(2);
const options = { mode: 'matrix' };
const seen = new Set();
for (let i = 0; i < args.length; i += 2) {
  const key = args[i].slice(2);
  assert(args[i].startsWith('--') && ['base', 'output', 'mode'].includes(key)
    && !seen.has(key) && args[i + 1] && !args[i + 1].startsWith('--'), 'Expected unique --base, --output, --mode values');
  seen.add(key);
  options[key] = args[i + 1];
}
assert(options.base && options.output, 'Explicit --base and --output required');
assert(['measure', 'matrix'].includes(options.mode), '--mode must be measure or matrix');
const base = new URL(options.base);
assert(base.protocol === 'http:' && ['127.0.0.1', '[::1]'].includes(base.hostname) && base.port
  && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash,
'An explicit numeric loopback HTTP origin with port is required');
const output = resolve(options.output);
const rel = relative(root, output);
assert(isAbsolute(rel) || rel === '..' || rel.startsWith('../'), 'Output must be outside the checkout');
assert.equal(await realpath(dirname(output)), dirname(output), 'Output parent must exist without symlink traversal');
await mkdir(output, { mode: 0o700 }); // Exclusive: never reuse, merge or overwrite evidence.
const outputStat = await stat(output);
assert(outputStat.uid === process.getuid() && (outputStat.mode & 0o777) === 0o700, 'Output must be owner-only');
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, request } = require('@playwright/test');
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const destinations = [
  ['market', 'Market'], ['microstructure', 'Microstructure'], ['capture', 'Capture & Replay'],
  ['simulation', 'Simulation'], ['research', 'Research'], ['system', 'System'],
];
const themes = ['dark', 'light', 'forest', 'futuristic', 'dark-dull', 'light-dull'];
const presets = ['balanced', 'price', 'liquidity', 'volatility', 'execution'];
const windowMs = 1500;
const started = performance.now();
const report = {
  version: 1, mode: options.mode, base: base.origin, startedAt: new Date().toISOString(), status: 'collecting',
  collectorSha256: sha(await readFile(fileURLToPath(import.meta.url))),
  protocol: { viewport: { width: 1440, height: 1000 }, locale: 'en-US', timezone: 'UTC',
    resourceCycles: 2, requestWindowMs: windowMs, surfaceSettleMs: 120, closeGraceMs: 750,
    maxRuntimeMs: options.mode === 'measure' ? 120000 : 300000,
    cache: 'Fresh disposable contexts; Playwright routing disables browser HTTP cache in both runs.',
    comparison: 'Compare external baseline/candidate JSON only when collector, browser, protocol, default source/cursor/selection and machine conditions match. Served asset digests identify the measured builds; no speed threshold.',
  },
  limitations: [
    'All evidence is private. Synthetic paused demo only; not exchange health or economic certification.',
    'Two rAFs and a fixed settle opportunity measure navigation scheduling/geometry, NOT GPU work, actual paint completion or data readiness.',
    'CDP DOM/JS heap snapshots are unforced-GC observations; deltas do not establish leaks, retained memory or peak usage.',
    'Request starts are browser-owned HTTP starts, not completions, server execution, bytes or WebSocket traffic.',
    'Hidden-panel windows use System with analytical panels hidden; document visibility is measured separately, never simulated.',
    'Native GET frames are separate non-atomic publications and are outside timed request windows.',
    'No financial mutations, replay advance, global reset, explicit native DELETE or garbage collection. Only disposable contexts close.',
    'Reachability probes use scrolling and trial actionability, not forced clicks, hidden element revelation or injected app state.',
  ],
  admissions: [], profiles: [], resources: [], windows: [], assets: [], cleanup: [], failures: [],
};
const save = () => writeFile(join(output, 'measurements.json'), `${JSON.stringify(report, null, 2)}\n`, { mode: 0o600 });
const fail = (kind, error) => report.failures.push({ kind, error: String(error), elapsedMs: performance.now() - started });
let browser;
let api;
let active;
let defaultCut;
const allOwners = new Set();
const pending = new Set();
const track = promise => {
  pending.add(promise);
  void promise.catch(error => fail('observation', error)).finally(() => pending.delete(promise));
};
async function drain() { while (pending.size) await Promise.allSettled([...pending]); }
async function native(path) {
  assert(path === 'sessions' || path === 'instruments' || /^sessions\/[a-f0-9]+$/.test(path) && allOwners.has(path.slice(9)));
  const response = await api.get(`${base.origin}/api/v1/${path}`, { maxRedirects: 0, maxRetries: 0, timeout: 8000 });
  assert(response.ok(), `Native GET ${path}: ${response.status()}`);
  return response.json();
}
function cut(frame) {
  assert.equal(frame.status, 'paused', 'Demo must stay paused');
  assert(frame.source?.synthetic && frame.source.mode === 'demo' && !frame.source.recording, 'Only actual default demo admitted');
  assert.equal(typeof frame.replay?.cursor?.delivery_index, 'string', 'Native prefix must retain exact string units');
  return { source: frame.source, selection: frame.selection, cursor: frame.replay.cursor };
}
async function sameOwner(label) {
  const frame = await native(`sessions/${active.owner.session_id}`);
  assert.equal(frame.session_id, active.owner.session_id, `${label}: owner changed`);
  assert.equal(frame.generation, active.owner.generation, `${label}: generation changed`);
  assert.deepEqual(cut(frame), active.cut, `${label}: exact source, selection or native prefix changed`);
  return { session_id: frame.session_id, generation: frame.generation, ...cut(frame) };
}
const reads = new Set(['market-data', 'visualization', 'visualization/ack', 'ladder', 'candles', 'positioning',
  'context', 'alerts/query', 'alerts/evidence', 'paper/query', 'paper/runs', 'journal/query', 'research/query', 'costs', 'proposal-risk']);
const gets = new Set(['sources', 'instruments', 'sessions', 'recordings', 'history']);

async function openProfile(name, viewport, deviceScaleFactor = 1) {
  assert.equal((await native('sessions')).sessions.length, 0, 'Nonempty registry refused; no foreign cleanup');
  const context = await browser.newContext({ viewport, deviceScaleFactor, locale: 'en-US', timezoneId: 'UTC',
    serviceWorkers: 'block', reducedMotion: 'reduce' });
  const p = { name, context, viewport, deviceScaleFactor, requests: [], assets: [], creates: 0, closing: false };
  active = p;
  await context.route('**/*', async route => {
    const req = route.request();
    const url = new URL(req.url());
    const endpoint = url.pathname.replace(/^\/api\/v1\//, '');
    let input;
    try { input = req.postDataJSON(); } catch { /* Non-JSON is rejected for API POST. */ }
    // The browser may consume CREATE before our asynchronous body observer does.
    // Hold dependent API admission, not its response or application state.
    if (!p.owner && p.creates > 0 && url.pathname.startsWith('/api/v1/') && endpoint !== 'sessions') await drain();
    const owned = p.owner && input?.session_id === p.owner.session_id;
    const ownerPath = p.owner && endpoint === `sessions/${p.owner.session_id}`;
    let allowed = url.origin === base.origin;
    if (url.pathname.startsWith('/api/v1/')) {
      allowed &&= req.method() === 'GET' && (gets.has(endpoint) || ownerPath)
        || req.method() === 'POST' && reads.has(endpoint) && owned
        || req.method() === 'DELETE' && ownerPath && p.closing
        || req.method() === 'POST' && endpoint === 'sessions' && p.creates === 0 && input?.mode === 'demo'
          && (!input.source_id || input.source_id === report.demo.id);
      if (endpoint === 'candles') allowed &&= input?.source === 'session_trades';
      if (allowed && req.method() === 'POST' && endpoint === 'sessions') p.creates++;
    } else {
      allowed &&= ['GET', 'HEAD'].includes(req.method()) && (url.pathname === '/' || url.pathname.startsWith('/assets/')
        || /^\/(coins|venues)\/[A-Za-z0-9_.-]+\.svg$/.test(url.pathname)
        || ['/favicon.ico', '/favicon.svg', '/vite.svg'].includes(url.pathname));
    }
    if (!allowed) { fail('blocked-request', `${name}: ${req.method()} ${url.href}`); await route.abort('blockedbyclient'); return; }
    await route.continue(); // Original production response and real browser transfer sizes.
  });
  assert(typeof context.routeWebSocket === 'function', 'Playwright WebSocket routing is required');
  await context.routeWebSocket('**/*', async socket => {
    await drain();
    const url = new URL(socket.url());
    if (url.protocol !== 'ws:' || url.host !== base.host || url.pathname !== '/api/v1/stream'
      || !p.owner || url.searchParams.get('session_id') !== p.owner.session_id) {
      fail('blocked-websocket', socket.url()); socket.close(); return;
    }
    socket.connectToServer(); // Automatic unchanged bidirectional forwarding; no fake frames.
  });
  context.on('request', req => {
    const url = new URL(req.url());
    if (!url.pathname.startsWith('/api/v1/')) return;
    let body;
    try { body = req.postDataJSON(); } catch { /* GET/DELETE */ }
    p.requests.push({ atMs: performance.now() - started, method: req.method(), endpoint: url.pathname,
      session_id: body?.session_id ?? null, generation: body?.generation ?? null });
  });
  context.on('response', response => {
    const req = response.request();
    const path = new URL(response.url()).pathname;
    if (req.method() === 'POST' && path === '/api/v1/sessions') track((async () => {
      assert(response.ok(), 'Default session creation failed');
      const frame = await response.json();
      assert(/^[a-f0-9]+$/.test(frame.session_id) && !allOwners.has(frame.session_id), 'Independent decoded owner required');
      p.owner = frame;
      allOwners.add(frame.session_id);
      p.cut = cut(frame);
      assert.equal(frame.source.id, report.demo.id, 'Preferred default demo required');
      if (defaultCut) assert.deepEqual(p.cut, defaultCut, 'Fresh contexts must admit the identical paused demo prefix/selection');
      else defaultCut = p.cut;
      report.admissions.push({ profile: name, session_id: frame.session_id, generation: frame.generation, ...p.cut });
    })());
    if (path.startsWith('/assets/') || path === '/') track((async () => {
      assert(response.ok(), `Served asset ${path}: ${response.status()}`);
      const bytes = await response.body();
      p.assets.push({ path, sha256: sha(bytes), decodedBytes: bytes.length, status: response.status() });
    })());
  });
  const page = await context.newPage();
  p.page = page;
  page.setDefaultTimeout(4000);
  page.setDefaultNavigationTimeout(15000);
  page.on('pageerror', error => fail('page-error', `${name}: ${error}`));
  p.cdp = await context.newCDPSession(page);
  await p.cdp.send('Performance.enable');
  await p.cdp.send('Network.enable');
  const transfers = new Map();
  p.transfers = transfers;
  p.cdp.on('Network.responseReceived', event => {
    const url = new URL(event.response.url);
    if (url.origin === base.origin && (url.pathname.startsWith('/assets/') || url.pathname === '/'))
      transfers.set(event.requestId, { path: url.pathname, fromDiskCache: event.response.fromDiskCache ?? false,
        fromServiceWorker: event.response.fromServiceWorker ?? false });
  });
  p.cdp.on('Network.loadingFinished', event => {
    const entry = transfers.get(event.requestId);
    if (entry) entry.encodedDataLength = event.encodedDataLength;
  });
  const admission = page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/sessions' && r.request().method() === 'POST');
  await page.goto(base.origin, { waitUntil: 'domcontentloaded' });
  await admission;
  await drain();
  assert(p.owner, 'No decoded independent admission');
  await page.getByTestId('replay-step').waitFor({ state: 'attached' });
  await page.locator('.terminal-shell[data-destination="market"]').waitFor();
  await opportunity();
  await sameOwner('admission');
  return p;
}
async function opportunity() {
  // Only the document's visible scheduling opportunity, never a hidden chart paint predicate.
  return active.page.evaluate(() => new Promise(resolve => {
    if (document.visibilityState !== 'visible') { resolve({ available: false, visibility: document.visibilityState }); return; }
    const start = performance.now();
    const timer = setTimeout(() => resolve({ available: false, reason: 'rAF opportunity timeout', elapsedMs: performance.now() - start }), 1200);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      clearTimeout(timer); resolve({ available: true, elapsedMs: performance.now() - start });
    }));
  }));
}
async function geometry() {
  return active.page.evaluate(() => {
    const rect = el => { const r = el.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height, right: r.right, bottom: r.bottom }; };
    const visible = el => {
      const style = getComputedStyle(el);
      return el.getClientRects().length > 0 && style.visibility !== 'hidden' && style.display !== 'none';
    };
    const name = el => el.getAttribute('aria-label') || el.getAttribute('data-testid') || el.id || el.className?.toString() || el.tagName;
    const selectors = ['.command-header', '.task-rail', '.scope-strip', '.task-stage', '.session-band', '.status-bar',
      '.native-chart-area', '.price-chart__plot', '.chart-canvas', '.grid-workspace', 'canvas'];
    const surfaces = selectors.flatMap(selector => [...document.querySelectorAll(selector)].map(el => ({ selector, name: name(el), visible: visible(el), rect: rect(el) })));
    const controls = [...document.querySelectorAll('button,select,input,summary,[role="tab"],[tabindex="0"]')].filter(visible);
    const clipped = controls.flatMap(el => {
      const r = el.getBoundingClientRect();
      const clips = [];
      for (let parent = el.parentElement; parent; parent = parent.parentElement) {
        const s = getComputedStyle(parent), p = parent.getBoundingClientRect();
        if ((['hidden', 'clip', 'auto', 'scroll'].includes(s.overflowX) && (r.left < p.left - 1 || r.right > p.right + 1))
          || (['hidden', 'clip', 'auto', 'scroll'].includes(s.overflowY) && (r.top < p.top - 1 || r.bottom > p.bottom + 1)))
          clips.push({ ancestor: name(parent), overflowX: s.overflowX, overflowY: s.overflowY });
      }
      return clips.length ? [{ name: name(el), rect: rect(el), clips }] : [];
    });
    const outside = [...document.querySelectorAll('body *')].filter(visible).flatMap(el => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.left < -1 || r.right > innerWidth + 1) ? [{ name: name(el), rect: rect(el) }] : [];
    });
    return { viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio }, visibility: document.visibilityState,
      theme: document.documentElement.dataset.theme, destination: document.querySelector('.terminal-shell')?.getAttribute('data-destination'),
      focus: document.activeElement ? name(document.activeElement) : null,
      document: { scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth,
        scrollHeight: document.documentElement.scrollHeight, clientHeight: document.documentElement.clientHeight,
        bodyScrollWidth: document.body.scrollWidth, overflowX: getComputedStyle(document.documentElement).overflowX,
        bodyOverflowX: getComputedStyle(document.body).overflowX, scrollX, scrollY },
      surfaces, clippedControls: clipped, horizontalOutliers: outside };
  });
}
async function navigate(id, label) {
  const begin = performance.now();
  await active.page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: label, exact: true }).click();
  await active.page.locator(`.terminal-shell[data-destination="${id}"]`).waitFor();
  const twoRaf = await opportunity();
  const twoRafMs = performance.now() - begin;
  await delay(report.protocol.surfaceSettleMs);
  const settledOpportunity = await opportunity();
  const settledMs = performance.now() - begin;
  return { id, label, twoRafMs, settledMs, twoRaf, settledOpportunity };
}
async function reachableControls() {
  const results = [];
  // First/last controls in each real chrome/workflow region catch concealed ends,
  // rather than declaring overflow safe merely because the root clips it.
  for (const selector of ['.command-header', '.task-rail', '.scope-strip', '.task-stage', '.session-band']) {
    const region = active.page.locator(selector).first();
    const controls = region.locator('button:visible,select:visible,input:visible,summary:visible,[role="tab"]:visible');
    const count = await controls.count();
    for (const index of [...new Set([0, Math.floor(count / 2), count - 1])].filter(i => i >= 0 && i < count)) {
      const control = controls.nth(index);
      const before = await control.boundingBox();
      const identity = await control.evaluate(el => {
        const nativeDisabled = el.matches(':disabled');
        const ariaOwner = el.closest('[aria-disabled="true"],[aria-disabled="false"]');
        const ariaDisabled = ariaOwner?.getAttribute('aria-disabled') === 'true';
        const disabledReasons = [
          ...(nativeDisabled ? ['native-disabled'] : []),
          ...(ariaDisabled ? ['aria-disabled'] : []),
        ];
        const descriptions = (el.getAttribute('aria-describedby') ?? '').split(/\s+/).filter(Boolean)
          .map(id => document.getElementById(id)?.textContent?.trim()).filter(Boolean);
        return { tag: el.tagName, name: el.getAttribute('aria-label') || el.textContent?.trim().slice(0, 120),
          disabled: nativeDisabled || ariaDisabled, nativeDisabled, ariaDisabled, disabledReasons,
          disabledExplanation: { title: el.getAttribute('title'), descriptions },
          ariaDisabledInherited: ariaDisabled && ariaOwner !== el };
      });
      let error = null;
      if (!identity.disabled) {
        try { await control.click({ trial: true, timeout: 750 }); } catch (cause) { error = String(cause); }
      }
      const hit = await control.evaluate(el => {
        const r = el.getBoundingClientRect();
        const x = Math.max(0, Math.min(innerWidth - 1, r.left + r.width / 2));
        const y = Math.max(0, Math.min(innerHeight - 1, r.top + r.height / 2));
        const top = document.elementFromPoint(x, y);
        return { centerInViewport: r.left + r.width / 2 >= 0 && r.left + r.width / 2 < innerWidth
          && r.top + r.height / 2 >= 0 && r.top + r.height / 2 < innerHeight,
        hitSelfOrDescendant: !!top && (top === el || el.contains(top)) };
      });
      results.push({ selector, index, ...identity, before, after: await control.boundingBox(), ...hit, trialError: error });
    }
  }
  return results;
}
async function capture(label, navigation = null) {
  const nativeScope = await sameOwner(label);
  const layout = await geometry();
  const image = `${active.name}-${label}.png`;
  const bytes = await active.page.screenshot({ path: join(output, image), timeout: 5000 });
  const controls = await reachableControls();
  const record = { profile: active.name, label, navigation, nativeScope, layout, controls, image, sha256: sha(bytes) };
  report.profiles.push(record);
  for (const control of controls) {
    if (control.disabled) continue;
    const reasons = [
      ...(control.trialError ? ['trial-actionability-failed'] : []),
      ...(!control.centerInViewport ? ['center-offscreen'] : []),
      ...(!control.hitSelfOrDescendant ? ['center-hit-miss'] : []),
    ];
    if (reasons.length) fail('control-reachability', JSON.stringify({
      profile: active.name, capture: label, name: control.name, selector: control.selector, index: control.index,
      reasons, trialError: control.trialError,
    }));
  }
}
async function chooseTheme(value) {
  const select = active.page.getByLabel('Theme', { exact: true });
  if (!await select.isVisible()) await active.page.getByRole('button', { name: 'Display', exact: true }).click();
  await select.selectOption(value);
  assert.equal(await select.inputValue(), value, 'Theme UI choice must be observed');
  await opportunity();
}
async function metrics() {
  const result = await active.cdp.send('Performance.getMetrics');
  const values = Object.fromEntries(result.metrics.map(item => [item.name, item.value]));
  return Object.fromEntries(['Timestamp', 'Documents', 'Nodes', 'JSEventListeners', 'JSHeapUsedSize', 'JSHeapTotalSize',
    'LayoutCount', 'RecalcStyleCount'].map(key => [key, values[key] ?? null]));
}
async function requestWindow(label) {
  const start = performance.now() - started;
  const before = await metrics();
  const visibility = await active.page.evaluate(() => document.visibilityState);
  await delay(windowMs);
  const end = performance.now() - started;
  const after = await metrics();
  const requests = active.requests.filter(item => item.atMs >= start && item.atMs < end);
  const counts = {};
  for (const req of requests) counts[`${req.method} ${req.endpoint}`] = (counts[`${req.method} ${req.endpoint}`] ?? 0) + 1;
  report.windows.push({ label, startMs: start, endMs: end, durationMs: end - start, visibility,
    endVisibility: await active.page.evaluate(() => document.visibilityState), before, after, counts, requests,
    owner: active.owner.session_id, nativeStatus: active.owner.status });
  await sameOwner(label);
}
async function workload() {
  await requestWindow('paused-visible-market-idle');
  const cover = await active.context.newPage();
  try {
    await cover.bringToFront();
    const visibility = await active.page.evaluate(() => document.visibilityState);
    if (visibility === 'hidden') await requestWindow('paused-document-hidden');
    else report.windows.push({ label: 'paused-document-hidden', available: false, visibility,
      reason: 'This Chromium session did not hide the document when another disposable tab was foregrounded; no visibility state was injected.' });
  } finally {
    await cover.close();
    await active.page.bringToFront();
  }
  for (let cycle = 0; cycle < report.protocol.resourceCycles; cycle++) {
    const before = await metrics();
    const navigation = [];
    for (const [id, label] of destinations) navigation.push(await navigate(id, label));
    report.resources.push({ cycle, before, after: await metrics(), navigation, nativeScope: await sameOwner(`cycle-${cycle}`) });
  }
  // System owns its surface; native analytical panels remain mounted but hidden.
  await requestWindow('paused-system-analytical-panels-hidden');
  await navigate('market', 'Market');
  // UI view changes induce real owned analytical requests, without advancing replay.
  const start = performance.now() - started;
  const before = await metrics();
  const navigation = await navigate('microstructure', 'Microstructure');
  await delay(Math.max(0, windowMs - (performance.now() - started - start)));
  const end = performance.now() - started;
  report.windows.push({ label: 'paused-active-owned-navigation', startMs: start, endMs: end, durationMs: end - start,
    before, after: await metrics(), navigation, owner: active.owner.session_id,
    requests: active.requests.filter(item => item.atMs >= start && item.atMs < end),
    visibility: await active.page.evaluate(() => document.visibilityState) });
  await sameOwner('active navigation window');
}
async function closeProfile() {
  if (!active) return;
  const p = active;
  p.closing = true;
  const before = await native('sessions');
  // A real tab close lets the production pagehide handler release its own owner.
  // Do not dispatch lifecycle events or issue a replacement DELETE ourselves.
  if (p.page && !p.page.isClosed()) await p.page.close({ runBeforeUnload: true });
  await delay(report.protocol.closeGraceMs);
  await p.context.close();
  await drain();
  await delay(report.protocol.closeGraceMs);
  const after = await native('sessions');
  report.cleanup.push({ profile: p.name, decodedOwner: p.owner?.session_id ?? null, before, after,
    cleanup: 'Context closed only; no native cleanup request issued by collector' });
  report.assets.push({ profile: p.name, bodies: p.assets, transfers: [...p.transfers?.values() ?? []],
    digest: sha(JSON.stringify(p.assets.map(({ path, sha256 }) => ({ path, sha256 })).sort((a, b) => a.path.localeCompare(b.path)))) });
  active = undefined;
  assert.equal(after.sessions.length, 0, 'Residual registry preserved after context close; stop rather than delete or reuse owners');
}

let timedOut = false;
const watchdog = setTimeout(() => {
  timedOut = true;
  fail('runtime-bound', 'Collector runtime bound exceeded; closing disposable browser');
  void browser?.close();
}, report.protocol.maxRuntimeMs);
try {
  api = await request.newContext();
  report.initialRegistry = await native('sessions');
  assert.equal(report.initialRegistry.sessions.length, 0, 'Nonempty native registry refused');
  const catalog = await native('instruments');
  assert(Array.isArray(catalog.sources) && catalog.sources.length === 1, 'Only the default offline demo source is permitted');
  const demo = catalog.sources[0];
  assert(demo.mode === 'demo' && demo.synthetic === true && demo.recording === false
    && demo.status === 'ready' && catalog.preferred_source_id === demo.id, 'Live/nonoffline/not-ready service refused');
  report.demo = demo;
  browser = await chromium.launch({ headless: true, args: ['--disable-background-networking',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE [::1]'] });
  report.browserVersion = browser.version();
  await openProfile('controlled', report.protocol.viewport);
  assert.equal(await active.page.getByLabel('Theme', { exact: true }).inputValue(), 'dark-dull', 'Fresh default must remain Graphite');
  await workload();
  await closeProfile();
  if (options.mode === 'matrix') {
    for (const width of [320, 390, 800, 1280, 1440, 1920, 2560, 3840]) {
      await openProfile(`w${width}`, { width, height: width <= 390 ? 844 : 1000 });
      for (const [id, label] of destinations) await capture(id, await navigate(id, label));
      if (width === 1440) {
        await navigate('market', 'Market');
        const themeChoices = await active.page.getByLabel('Theme', { exact: true }).locator('option').evaluateAll(nodes => nodes.map(n => n.value));
        assert.deepEqual([...themeChoices].sort(), [...themes].sort(), 'All six production theme identities required');
        for (const theme of themes) { await chooseTheme(theme); await capture(`theme-${theme}`); }
        await chooseTheme('dark-dull');
        const select = active.page.getByLabel('Layout preset', { exact: true });
        const choices = await select.locator('option').evaluateAll(nodes => nodes.filter(n => !n.disabled).map(n => n.value));
        assert.deepEqual([...choices].sort(), [...presets].sort(), 'All five production presets required');
        for (const preset of presets) {
          await select.selectOption(preset);
          await opportunity();
          await capture(`preset-${preset}`);
        }
      }
      await closeProfile();
    }
    await openProfile('paper-dpr2', { width: 1920, height: 1080 }, 2);
    await chooseTheme('light-dull');
    for (const [id, label] of destinations) await capture(id, await navigate(id, label));
    await closeProfile();
  }
  assert(!timedOut, 'Runtime bound exceeded');
  assert.equal(report.failures.length, 0, 'Blocked requests or observation failures; inspect private measurements.json');
  report.status = 'complete';
} catch (error) {
  fail('collection', error);
  report.status = 'failed';
  process.exitCode = 1;
} finally {
  clearTimeout(watchdog);
  try { await closeProfile(); } catch (error) { fail('close', error); }
  try { await browser?.close(); } catch (error) { fail('browser-close', error); }
  if (api) {
    try { report.finalRegistry = await native('sessions'); } catch (error) { fail('final-registry', error); }
    await api.dispose();
  }
  if (report.failures.length) { report.status = 'failed'; process.exitCode = 1; }
  report.elapsedMs = performance.now() - started;
  report.completedAt = new Date().toISOString();
  await save();
}
console.log(JSON.stringify({ status: report.status, output: join(output, 'measurements.json'), elapsedMs: report.elapsedMs }));
