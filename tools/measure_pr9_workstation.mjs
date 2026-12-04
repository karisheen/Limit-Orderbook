#!/usr/bin/env node
/** Private, bounded qualification against an already running isolated production
 * server: tools.pr9_population --root CATALOG and registered PR3 native recording.
 * No server setup, provider access, paper actions, mocked bytes or UI injection.
 * node tools/measure_pr9_workstation.mjs --base http://127.0.0.1:PORT --output ABSENT_PRIVATE_DIR
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, realpath, stat, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { performance } from 'node:perf_hooks';
import { initialQuery, resolvedQuery, reviewTransport } from './pr9_review_transport.mjs';
import { inspectPNG, visibleRegion } from './pr9_renderer_probe.mjs';

const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, expect } = require('@playwright/test');
const sourceName = 'pr3-native-population-v1';
const instrument = 'coinbase:advanced-trade:spot:BTC-USD';
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const distribution = values => {
  const sorted = [...values].sort((a, b) => a - b);
  const at = fraction => sorted.length ? sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * fraction) - 1)] : null;
  return { count: sorted.length, min: sorted[0] ?? null, median: at(0.5), p95: at(0.95), max: sorted.at(-1) ?? null };
};
function nativePriceBin(grid, index) {
  const edge = grid.prices[index];
  const decimal = value => {
    const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(value);
    assert(match, 'Native price boundary and grouped step must be exact decimals');
    const fraction = match[3] ?? '';
    return { units: BigInt(`${match[1]}${match[2]}${fraction}`), scale: fraction.length - Number(match[4] ?? 0) };
  };
  const lower = decimal(edge), step = decimal(grid.price_step), scale = Math.max(0, lower.scale, step.scale);
  const upper = lower.units * 10n ** BigInt(scale - lower.scale) + step.units * 10n ** BigInt(scale - step.scale);
  const digits = (upper < 0n ? -upper : upper).toString().padStart(scale + 1, '0');
  const boundary = `${upper < 0n ? '-' : ''}${scale ? `${digits.slice(0, -scale)}.${digits.slice(-scale)}` : digits}`;
  return `[${edge}, ${boundary})`;
}

// Passive instrumentation only: original return values, arguments and exceptions
// are preserved. Weak bookkeeping does not retain GL objects or DOM canvases.
function observeRenderer() {
  const canvases = new WeakMap();
  const objects = new WeakMap();
  const contexts = new WeakSet();
  let sequence = 0;
  const records = [];
  const samples = [];
  const frames = [], inputs = [], events = new WeakSet();
  const state = { records, samples, frames, inputs, dropped: 0, action: null, frameSequence: 0 };
  Object.defineProperty(window, '__pr9Renderer', { value: state });
  for (const type of ['pointerdown', 'pointermove', 'pointerup', 'wheel', 'keydown', 'click', 'change']) {
    document.addEventListener(type, event => {
      if (!event.isTrusted || document.visibilityState !== 'visible') return;
      if (inputs.length >= 12000) { state.dropped++; return; }
      const input = { sequence: inputs.length + 1, type, action: state.action, at: performance.now(),
        frameBefore: state.frameSequence, firstPaintOpportunityMs: null, secondPaintOpportunityMs: null };
      inputs.push(input);
      requestAnimationFrame(() => {
        input.firstPaintOpportunityMs = performance.now() - input.at;
        requestAnimationFrame(() => {
          input.secondPaintOpportunityMs = performance.now() - input.at;
          input.frameAfter = state.frameSequence;
        });
      });
    }, { capture: true, passive: true });
  }
  const original = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (...args) {
    const context = Reflect.apply(original, this, args);
    if (!context || !['webgl', 'webgl2', 'experimental-webgl'].includes(args[0])) return context;
    if (!contexts.has(context)) {
      contexts.add(context);
      const extension = context.getExtension('WEBGL_debug_renderer_info');
      const record = { id: ++sequence, kind: args[0], created: {}, deleted: {}, submits: 0,
        lost: 0, restored: 0, renderer: extension ? context.getParameter(extension.UNMASKED_RENDERER_WEBGL) : null,
        vendor: extension ? context.getParameter(extension.UNMASKED_VENDOR_WEBGL) : null,
        maskedRenderer: context.getParameter(context.RENDERER) };
      canvases.set(this, record);
      records.push(record);
      this.addEventListener('webglcontextlost', () => record.lost++);
      this.addEventListener('webglcontextrestored', () => record.restored++);
      this.addEventListener('projection-frame', event => {
        if (events.has(event)) return;
        events.add(event);
        const box = this.getBoundingClientRect();
        let left = Math.max(0, box.left), top = Math.max(0, box.top);
        let right = Math.min(innerWidth, box.right), bottom = Math.min(innerHeight, box.bottom);
        for (let parent = this.parentElement; parent; parent = parent.parentElement) {
          const style = getComputedStyle(parent), clip = parent.getBoundingClientRect();
          if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) {
            left = Math.max(left, clip.left + parent.clientLeft); right = Math.min(right, clip.left + parent.clientLeft + parent.clientWidth);
          }
          if (/(auto|scroll|hidden|clip)/.test(style.overflowY)) {
            top = Math.max(top, clip.top + parent.clientTop); bottom = Math.min(bottom, clip.top + parent.clientTop + parent.clientHeight);
          }
          if (parent.matches(':modal')) break;
        }
        if (right <= left || bottom <= top) return;
        if (document.visibilityState !== 'visible' || !this.isConnected || box.bottom <= 0 || box.top >= innerHeight
          || box.right <= 0 || box.left >= innerWidth) return;
        if (frames.length >= 12000) { state.dropped++; return; }
        frames.push({ sequence: ++state.frameSequence, id: record.id, action: state.action,
          at: performance.now(), durationMs: event.detail?.durationMs, marks: event.detail?.marks });
      });
    }
    return context;
  };
  state.markDeliberateFault = canvas => {
    const record = canvases.get(canvas);
    if (!record) throw new Error('Fault target has no observed renderer owner');
    record.deliberateFault = Object.fromEntries(Object.entries(record.created)
      .map(([kind, count]) => [kind, count - (record.deleted[kind] ?? 0)]));
    record.invalidated = { ...record.deliberateFault };
    record.epoch = (record.epoch ?? 0) + 1;
    return record.id;
  };
  for (const constructor of [window.WebGLRenderingContext, window.WebGL2RenderingContext]) {
    if (!constructor) continue;
    const prototype = constructor.prototype;
    for (const kind of ['Buffer', 'Texture', 'Program', 'Shader', 'Framebuffer', 'Renderbuffer', 'VertexArray', 'Query', 'Sampler', 'TransformFeedback', 'Sync']) {
      for (const operation of ['create', 'delete']) {
        const name = operation === 'create' && kind === 'Sync' ? 'fenceSync' : `${operation}${kind}`;
        // WebGL2 inherits WebGL1 methods; wrapping inherited methods twice would
        // double-count calls. Only wrap each actual declaring prototype once.
        if (!Object.hasOwn(prototype, name)) continue;
        const method = prototype[name];
        prototype[name] = function (...args) {
          const value = Reflect.apply(method, this, args);
          const record = canvases.get(this.canvas);
          const object = operation === 'create' ? value : args[0];
          if (record && object) {
            if (operation === 'create') {
              objects.set(object, record.epoch ?? 0);
              record.created[kind] = (record.created[kind] ?? 0) + 1;
            } else if (objects.has(object)) {
              const epoch = objects.get(object);
              objects.delete(object);
              record.deleted[kind] = (record.deleted[kind] ?? 0) + 1;
              // A later explicit delete of a fault-invalidated handle cannot
              // conceal a leaked resource created during recovery.
              if (epoch < (record.epoch ?? 0)) record.invalidated[kind]--;
            }
          }
          return value;
        };
      }
    }
    for (const name of ['drawArrays', 'drawElements', 'drawArraysInstanced', 'drawElementsInstanced']) {
      if (!Object.hasOwn(prototype, name)) continue;
      const method = prototype[name];
      prototype[name] = function (...args) {
        const start = performance.now();
        const value = Reflect.apply(method, this, args);
        const elapsed = performance.now() - start;
        const record = canvases.get(this.canvas);
        if (record) {
          record.submits++;
          if (samples.length < 12000) samples.push({ id: record.id, ms: elapsed });
          else state.dropped++;
        }
        return value;
      };
    }
  }
  state.snapshot = () => ({ records: records.map(record => ({ ...record,
    created: { ...record.created }, deleted: { ...record.deleted },
    outstanding: Object.fromEntries(Object.entries(record.created).map(([kind, count]) => [kind, count - (record.deleted[kind] ?? 0)])),
    connected: [...document.querySelectorAll('canvas')].some(canvas => canvases.get(canvas) === record),
  })), samples: [...samples], frames: frames.map(frame => ({ ...frame })), inputs: inputs.map(input => ({ ...input })), dropped: state.dropped,
  canvasElements: document.querySelectorAll('canvas').length, visibility: document.visibilityState });
}

export async function qualify({ base: address, output: outputPath, viewport = { width: 1600, height: 1200 } }) {
  process.umask(0o077);
  const base = new URL(address);
  const desktop = viewport.width >= 600;
  const film = process.env.PR9_FILM === '1';
  const measuring = desktop && !film;
  const cycles = measuring ? 3 : 1;
  assert(['0', '1'].includes(process.env.PR9_FILM ?? '0'), 'PR9_FILM must be 0 or 1');
  const chapters = { schema: 'pr9-private-walk.v1', chapters: {} };
  let filmOrigin = null, filmVideo = null;
  const chapter = name => { if (filmOrigin !== null) chapters.chapters[name] = (performance.now() - filmOrigin) / 1000; };
  assert(base.protocol === 'http:' && ['127.0.0.1', '[::1]'].includes(base.hostname) && base.port
    && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash,
  'Explicit numeric loopback HTTP origin and port required');
  assert(isAbsolute(outputPath), '--output must be an absolute absent private directory');
  const output = resolve(outputPath);
  const rel = relative(root, output);
  assert(isAbsolute(rel) || rel === '..' || rel.startsWith('../'), 'Output must be outside checkout');
  assert.equal(await realpath(dirname(output)), dirname(output), 'Output parent must exist without symlink traversal');
  await mkdir(output, { mode: 0o700 });
  const permissions = await stat(output);
  assert(permissions.uid === process.getuid() && (permissions.mode & 0o777) === 0o700);
  const report = { version: 1, status: 'running', startedAt: new Date().toISOString(), viewport,
    collectorSha256: digest(await readFile(fileURLToPath(import.meta.url))),
    method: { cycles, maximumRuntimeMs: 180000, profile: measuring ? 'desktop-measurement' : 'narrow-behavior',
      videoEnabled: film, performanceBaselineEligible: measuring && !film,
      chapterClock: 'Approximate monotonic seconds since the normal video page was created; chapter marks precede actual visible user actions. Video passes are not performance baselines.',
      rendererSubmit: 'CPU wall duration of individual original WebGL draw calls; not a frame or GPU completion.',
      rendererFrame: 'Unique visible canvas projection-frame events; actual renderer durationMs and marks. No repeated DOM counters.',
      interactionVisible: 'Trusted input event to first and second requestAnimationFrame opportunities, independent of frame submission; not physical scanout. Playwright action-to-outcome recorded separately.',
      heap: 'CDP Runtime.getHeapUsage, same paused document before/after three actual plan/perspective cycles; unforced GC. No leak or retained-size claim.',
      resources: 'Actual getContext/create/delete calls and DOM attachment, weak object bookkeeping. Outstanding means not explicitly deleted, not driver residency. Context-loss release reported separately.',
      visibility: 'Real owned foreground tab transition, document.visibilityState; unavailable explicitly reported when Chromium does not hide the original page.',
      snapshots: 'Remembered and original restores must match the resolved applied query, all visible controls and the exact selected row including values/provenance; unsubmitted drafts are not restored.',
      nativePriceBins: 'Exact half-open boundaries computed from the native price grid and grouped price_step with decimal integer arithmetic; table and selected cursor checked without projection-derived prices.',
      population: 'Controlled PR9 catalog and synthetic PR3 native recording only. Geometry never supplies economic values.' },
    browser: {}, views: [], native: [], screenshots: [], interactions: [], resources: [], suspension: [], failures: [], cleanup: [] };
  const save = () => writeFile(join(output, 'measurements.json'), `${JSON.stringify(report, null, 2)}\n`, { mode: 0o600 });
  let browser, context, page, transport;
  let closing = false, stage = 'initializing', bindResult, bootstrap;
  const owners = new Set();
  const pending = new Set();
  const fail = error => {
    report.failures.push(String(error));
    (report.errors ??= []).push({ stage, stack: error?.stack ?? String(error) });
  };
  const track = operation => {
    pending.add(operation);
    void operation.catch(fail).finally(() => pending.delete(operation));
  };
  const drain = async () => { while (pending.size) await Promise.allSettled([...pending]); };
  const deadline = setTimeout(() => {
    report.failures.push('Qualification exceeded bounded 180 second deadline');
    void browser?.close();
  }, 180000);
  const read = async path => {
    const response = await context.request.get(`${base.origin}/api/v1/${path}`, { maxRedirects: 0, timeout: 8000 });
    assert(response.ok(), `Native read failed: ${path} ${response.status()}`);
    return response.json();
  };
  const closeOwner = async () => {
    closing = true;
    await page?.close();
    await drain();
    if (context) for (const id of owners) {
      const response = await context.request.delete(`${base.origin}/api/v1/sessions/${id}`, { maxRedirects: 0, timeout: 8000 });
      assert(response.ok() || response.status() === 404, 'Owned session close failed');
      report.cleanup.push({ session: id, closed: true });
    }
    owners.clear();
    await context?.close();
    if (filmVideo) {
      if (!transport?.deniedEvidence) {
        await filmVideo.saveAs(join(output, 'production-walk.webm'));
        await writeFile(join(output, 'walk-chapters.json'), `${JSON.stringify(chapters, null, 2)}\n`, { mode: 0o600 });
      }
      await filmVideo.delete();
      filmVideo = null;
    }
    context = undefined;
    await browser?.close();
    browser = undefined;
  };
  const task = async name => {
    stage = `task:${name}`;
    await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
    await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
  };
  const raf = () => page.evaluate(() => {
    const { promise, resolve } = Promise.withResolvers();
    requestAnimationFrame(() => requestAnimationFrame(() => resolve(performance.now())));
    return promise;
  });
  const interaction = async (name, action, outcome) => {
    stage = name;
    const start = await page.evaluate(label => { window.__pr9Renderer.action = label; return performance.now(); }, name);
    await action();
    await outcome();
    const end = await raf();
    assert.equal(await page.evaluate(() => document.visibilityState), 'visible');
    report.interactions.push({ name, ms: end - start });
    await page.evaluate(() => { window.__pr9Renderer.action = null; });
  };
  const snapshot = async name => {
    const value = await page.evaluate(() => window.__pr9Renderer.snapshot());
    stage = `resources:${name}`;
    report.resources.push({ name, ...value });
    for (const record of value.records.filter(item => !item.connected)) {
      for (const [kind, outstanding] of Object.entries(record.outstanding)) {
        assert.equal(outstanding, record.invalidated?.[kind] ?? 0,
          `${name}: normal ${kind} teardown requires actual delete calls, including explicit loseContext teardown`);
      }
    }
    return value;
  };
  const shot = async (name, region, bottom = region, host = region,
    contentSelector = 'canvas[data-testid="projection-canvas"], svg.intelligence-plot-svg') => {
    stage = `capture:${name}`;
    assert(!transport.deniedEvidence && report.failures.length === 0, 'No capture after a rejected read or transport failure');
    // Native selection can scroll the scene out of view and unmount its canvas.
    // Bring the persistent host back first; never wait on an unmounted child.
    await host.scrollIntoViewIfNeeded();
    const plotted = region.locator(contentSelector).filter({ visible: true }).first();
    await expect(region).toBeVisible();
    await expect(plotted).toBeVisible();
    const instrument = region.locator('.projection-instrument').filter({ visible: true });
    if (desktop && await instrument.count()) {
      await region.locator('.projection-heading').evaluate(node => node.scrollIntoView({ block: 'start', inline: 'nearest' }));
      await expect(region.locator('.projection-anchors text')).not.toHaveCount(0);
    } else await host.evaluate((node, wide) => node.scrollIntoView({ block: wide ? 'center' : 'start', inline: 'nearest' }), desktop);
    await raf();
    const regionBox = await region.evaluate(visibleRegion), bottomBox = await bottom.evaluate(visibleRegion);
    const box = { ...regionBox, height: Math.min(regionBox.height, bottomBox.y + bottomBox.height - regionBox.y) };
    assert(box.width >= 280 && box.height >= 180, 'Capture must fit the actual clipped viewport');
    const plot = await plotted.evaluate(visibleRegion);
    const calibration = await region.locator('.projection-heading, .projection-axis-summary > span, .projection-instrument, .projection-anchors text, .intelligence-plot-axis-title, .intelligence-plot-y-axis > span, .intelligence-plot-time-axis time')
      .evaluateAll(nodes => nodes.filter(node => node.checkVisibility()).map(node => {
        const bounds = node.getBoundingClientRect();
        return { text: node.textContent, x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height };
      }));
    if (desktop) for (const label of calibration) {
      assert(label.x >= box.x - 1 && label.y >= box.y - 1
        && label.x + label.width <= box.x + box.width + 1 && label.y + label.height <= box.y + box.height + 1,
      `${name}: calibration at (${label.x}, ${label.y}, ${label.width}, ${label.height}) outside real crop (${box.x}, ${box.y}, ${box.width}, ${box.height})`);
    }
    const label = await region.evaluate((node, clip) => {
      const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const text = walker.currentNode, match = /controlled|synthetic|TEST ONLY/i.exec(text.textContent ?? '');
        if (!match || !text.parentElement?.checkVisibility()) continue;
        const range = document.createRange();
        range.setStart(text, match.index); range.setEnd(text, match.index + match[0].length);
        for (const rect of range.getClientRects()) {
          const x = Math.floor(rect.left), y = Math.floor(rect.top), right = Math.ceil(rect.right), bottom = Math.ceil(rect.bottom);
          if (x < clip.x || y < clip.y || right > clip.x + clip.width || bottom > clip.y + clip.height) continue;
          const hit = document.elementFromPoint((x + right) / 2, (y + bottom) / 2);
          if (hit && (hit === text.parentElement || text.parentElement.contains(hit))) {
            return { x, y, width: right - x, height: bottom - y, text: match[0] };
          }
        }
      }
      return null;
    }, box);
    assert(label, `${name}: a controlled label must be painted within the actual candidate crop`);
    const intersection = area => {
      const x = Math.max(box.x, area.x), y = Math.max(box.y, area.y);
      return { x: x - box.x, y: y - box.y, width: Math.min(box.x + box.width, area.x + area.width) - x,
        height: Math.min(box.y + box.height, area.y + area.height) - y };
    };
    const plottedPixels = intersection(plot);
    assert(plottedPixels.width >= 100 && plottedPixels.height >= 80, 'Actual plotted content must be on screen, not an offscreen element');
    const viewportBytes = await page.screenshot({ path: join(output, `${name}-viewport.png`), fullPage: false });
    inspectPNG(viewportBytes, viewport.width, viewport.height, {});
    const scroll = await page.evaluate(() => ({ x: scrollX, y: scrollY }));
    const bytes = await page.screenshot({ path: join(output, `${name}.png`), fullPage: false,
      clip: { ...box, x: box.x + scroll.x, y: box.y + scroll.y } });
    const pixels = inspectPNG(bytes, box.width, box.height, {
      [contentSelector === 'table' ? 'comparison' : 'plot']: plottedPixels, label: intersection(label),
    });
    report.screenshots.push({ name: `${name}.png`, sha256: digest(bytes), box, pixels, visibleLabel: label.text, calibration,
      viewport: { name: `${name}-viewport.png`, sha256: digest(viewportBytes), width: viewport.width, height: viewport.height } });
  };
  let source;
  const open = async blocked => {
    stage = blocked ? 'blocked:launch' : 'normal:launch';
    bindResult = { observed: false, error: null, frame: null };
    bootstrap = { sources: false, instruments: false };
    closing = false;
    const gpuMode = process.env.PR9_GPU ?? 'portable';
    assert(['portable', 'metal'].includes(gpuMode), 'PR9_GPU must be portable or metal');
    const flags = blocked ? ['--disable-webgl'] : gpuMode === 'metal' ? ['--use-angle=metal', '--ignore-gpu-blocklist'] : [];
    browser = await chromium.launch({ headless: gpuMode !== 'metal', args: flags });
    report.browser[blocked ? 'blocked' : 'normal'] = { version: browser.version(), flags, gpuMode };
    context = await browser.newContext({ viewport, locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block',
      ...(film && !blocked ? { recordVideo: { dir: output, size: viewport } } : {}) });
    const initial = await read('sessions');
    assert.equal(initial.sessions.length, 0, 'Refusing nonempty registry; no foreign cleanup');
    const catalog = await read('instruments');
    assert(!catalog.sources.some(item => item.mode === 'live' && item.status === 'ready'), 'Qualification requires an offline controlled server, not a live provider registry');
    const sources = catalog.sources.filter(item => item.status === 'ready' && item.synthetic && item.recording && item.mode !== 'live'
      && (item.label?.includes(sourceName) || item.id?.includes(sourceName)));
    assert.equal(sources.length, 1, 'One registered controlled PR3 recording required; no demo/live fallback');
    source = sources[0];
    report.native.push({ kind: 'catalog-source', source });
    page = await context.newPage();
    if (film && !blocked) { filmOrigin = performance.now(); filmVideo = page.video(); }
    page.setDefaultTimeout(10000);
    page.setDefaultNavigationTimeout(15000);
    page.on('pageerror', fail);
    await page.addInitScript(observeRenderer);
    transport = await reviewTransport({ context, page, scope: blocked ? 'blocked' : 'normal',
      base, source, owners, closing: () => closing, drain, fail });
    page.on('response', response => {
      const path = new URL(response.url()).pathname;
      if (response.request().method() === 'GET' && response.ok()) {
        if (path === '/api/v1/sources') bootstrap.sources = true;
        if (path === '/api/v1/instruments' && new URL(response.url()).searchParams.get('source_id') === source.id) bootstrap.instruments = true;
      }
      if (path === '/api/v1/sessions' && response.request().method() === 'POST') track((async () => {
        try {
          assert(!bindResult.observed, 'Exactly one actual session create response per page');
          bindResult.observed = true;
          assert(response.ok(), 'Real recording bind failed');
          const frame = await response.json();
          owners.add(frame.session_id);
          assert.equal(owners.size, 1);
          assert.equal(frame.source.id, source.id);
          assert(frame.source.recording && frame.source.synthetic);
          report.native.push({ kind: 'bound', frame });
          bindResult.frame = frame;
        } catch (error) { bindResult.error = error; throw error; }
      })());
      if (path === '/api/v1/visualization' && response.request().method() === 'POST' && response.ok()) track((async () => {
        let body;
        try { body = await response.json(); }
        catch (error) {
          report.native.push({ kind: 'unavailable-visualization-body', error: String(error) });
          return; // Cancelled, unpainted reads never substitute for the scene's required native DTO.
        }
        report.native.push({ kind: 'visualization', request: response.request().postDataJSON(), body });
        if (report.native.filter(item => item.kind === 'visualization').length > 64) {
          const oldest = report.native.findIndex(item => item.kind === 'visualization');
          report.native.splice(oldest, 1);
        }
      })());
    });
    stage = 'navigation';
    await page.goto(`${base.origin}/?source=${encodeURIComponent(source.id)}`, { waitUntil: 'domcontentloaded' });
    stage = 'bootstrap:source-directory';
    await expect.poll(() => bootstrap.sources).toBe(true);
    stage = 'bootstrap:selected-instruments';
    await expect.poll(() => bootstrap.instruments).toBe(true);
    // Observation is registered before navigation, but the bind operation's
    // existing ten-second wait starts only after native metadata bootstrap.
    stage = 'bind:observed-create-result';
    await expect.poll(() => {
      if (bindResult.error) throw bindResult.error;
      return bindResult.frame !== null;
    }, { timeout: 10000 }).toBe(true);
    await drain();
    await expect(page.locator('.status')).toContainText(/Connected/i);
    assert.equal(owners.size, 1);
    return [...owners][0];
  };
  const workbench = () => page.getByTestId('intelligence-workbench').filter({ visible: true });
  const applied = async (cursor, expectedQuery) => {
    assert(Number.isInteger(cursor) && expectedQuery, 'A fresh pre-action read cursor and exact query are mandatory');
    const bench = workbench();
    // Match the production read client's deadline, then require its exact receipt.
    await expect(bench).toHaveAttribute('aria-busy', 'false', { timeout: 10_000 });
    let receipt;
    await expect.poll(async () => {
      receipt = transport.receiptAfter(cursor, await bench.getAttribute('data-generation'), expectedQuery);
      return !!receipt;
    }).toBe(true);
    assert.equal(receipt.status, 200);
    assert.equal(receipt.body.evidence, 'controlled');
    assert.equal(await bench.getAttribute('data-bundle'), receipt.body.bundle ?? '');
    report.views.push(receipt);
    return receipt.body;
  };
  const readAction = async (name, expectedQuery, action) => {
    stage = name;
    const cursor = transport.cursor();
    await action();
    return applied(cursor, expectedQuery);
  };
  const exact = async (view, laneId) => {
    const lane = view.lanes.find(item => item.id === laneId);
    assert(lane, `Missing native ${laneId} lane`);
    const rows = await workbench().getByTestId('intelligence-exact').locator('tbody tr').evaluateAll(nodes => nodes.map(node => ({
      key: node.querySelector('button')?.getAttribute('aria-label'),
      cells: [...node.querySelectorAll('td')].map(cell => cell.textContent.trim()),
    })));
    assert.deepEqual(rows, lane.rows.map(row => ({ key: `Inspect ${row.key}`, cells: [...row.values.map(value => value ?? 'Unavailable'),
      row.status, row.source, row.valid_ns ?? 'Not supplied', row.known_ns ?? 'Not supplied', row.reason ?? '—'] })));
    return lane;
  };
  try {
    const owner = await open(false);
    let frame = await read(`sessions/${owner}`);
    if (frame.selection.instrument_id !== instrument) {
      stage = 'select:exact-instrument';
      transport.arm('subscriptions', { session_id: owner, generation: frame.generation, instrument_id: instrument });
      const watchlist = page.locator('details').filter({ has: page.locator(':scope > summary').filter({ hasText: /^Watchlist$/ }) });
      if (await watchlist.getAttribute('open') === null) await watchlist.locator(':scope > summary').click();
      await page.getByRole('searchbox', { name: 'Search instruments', exact: true }).fill('BTC');
      const selection = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/subscriptions' && response.request().method() === 'POST');
      await page.getByTitle(instrument, { exact: true }).click();
      frame = await (await selection).json();
    }
    assert.equal(frame.selection.instrument_id, instrument);
    stage = 'seek:D1672';
    transport.arm('replay', { session_id: owner, generation: frame.generation, action: 'seek', delivery_index: '1672' });
    const seek = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/replay' && response.request().method() === 'POST');
    await page.getByRole('textbox', { name: 'Seek delivery', exact: true }).fill('1672');
    await page.getByRole('button', { name: 'Seek', exact: true }).click();
    frame = await (await seek).json();
    assert.equal(frame.replay.cursor.delivery_index, '1672');
    assert.equal(frame.status, 'paused');
    report.native.push({ kind: 'explicit-seek', frame });
    const view = await readAction('read:initial', initialQuery, async () => {
      await task('Research');
      await page.getByRole('tab', { name: 'Market intelligence', exact: true }).click();
    });
    await workbench().getByTestId('intelligence-lane-cohort').click();
    await workbench().getByTestId('projection-surface').getByRole('button', { name: 'Plan view', exact: true }).click();
    const cdp = await context.newCDPSession(page);
    if (measuring) report.heap = { before: await cdp.send('Runtime.getHeapUsage') };
    for (const [id, name] of [['cohort', 'terrain'], ['zones', 'risk']]) {
      chapter(id === 'cohort' ? 'cohort' : 'liquidations');
      await workbench().getByTestId(`intelligence-lane-${id}`).click();
      const lane = await exact(view, id);
      assert(lane.rows.length > 0, `${name}: populated controlled evidence required`);
      const surface = workbench().getByTestId('projection-surface');
      await expect(surface).toHaveCount(1);
      await surface.getByRole('button', { name: 'Plan view', exact: true }).click();
      await expect(surface).toHaveAttribute('data-mode', 'plan');
      const row = id === 'cohort'
        ? lane.rows.find(item => item.values[lane.columns.indexOf('Row kind')] === 'market cell')
        : lane.rows.find(item => lane.tiles.some(tile => tile.key === item.key));
      assert(row, `${name}: actual projected exact row required`);
      await workbench().getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${row.key}`, exact: true }).click();
      await expect(workbench().getByTestId('intelligence-selected')).toContainText(row.key);
      for (let cycle = 0; cycle < cycles; cycle++) {
        await interaction(`${name}:perspective:${cycle}`, () => surface.getByRole('button', { name: 'Perspective view', exact: true }).click(),
          () => expect(surface).toHaveAttribute('data-mode', 'perspective'));
        const canvas = surface.getByTestId('projection-canvas');
        await canvas.scrollIntoViewIfNeeded();
        await expect(canvas).toBeVisible();
        const initialCamera = await surface.getAttribute('data-camera');
        assert(initialCamera, 'Published camera matrix required');
        const box = await canvas.boundingBox();
        assert(box);
        await interaction(`${name}:camera-drag:${cycle}`, async () => {
          await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5);
          await page.mouse.down();
          await page.mouse.move(box.x + box.width * 0.65, box.y + box.height * 0.6, { steps: 4 });
          await page.mouse.up();
        }, () => expect(surface).not.toHaveAttribute('data-camera', initialCamera));
        await interaction(`${name}:camera-reset:${cycle}`,
          () => surface.getByRole('button', { name: 'Reset camera', exact: true }).click(),
          () => expect(surface).toHaveAttribute('data-camera', initialCamera));
        if (cycle === 0) {
          await canvas.focus();
          await canvas.press('Shift+ArrowRight');
          await expect(surface).not.toHaveAttribute('data-camera', initialCamera);
          await canvas.press('Home');
          await expect(surface).toHaveAttribute('data-camera', initialCamera);
          await canvas.press('+');
          await expect(surface).not.toHaveAttribute('data-camera', initialCamera);
          await canvas.press('Home');
          await expect(surface).toHaveAttribute('data-camera', initialCamera);
          if (id === 'cohort') {
            const beforePick = Number(await surface.getAttribute('data-pick-draws'));
            let picked;
            // Actual pointer hits against the renderer's real pick framebuffer.
            // Bounded viewport search; no projected key/coordinate injection.
            for (const y of [0.55, 0.4, 0.7, 0.25, 0.85]) {
              for (const x of [0.5, 0.35, 0.65, 0.2, 0.8]) {
                await canvas.click({ position: { x: box.width * x, y: box.height * y } });
                const key = await surface.getAttribute('data-selected');
                if (key && key !== row.key) { picked = lane.rows.find(candidate => candidate.key === key); if (picked) break; }
              }
              if (picked) break;
            }
            assert(picked, 'A real GPU hit-test must select a different exact native market cell');
            assert(Number(await surface.getAttribute('data-pick-draws')) > beforePick, 'Actual pick draw required');
            await expect(workbench().getByTestId('intelligence-selected')).toContainText(picked.key);
            report.gpuPick = { key: picked.key, row: picked };
            await workbench().getByRole('combobox', { name: 'Positioning metric', exact: true }).selectOption('Net');
            await expect(surface).toHaveAttribute('data-selected', picked.key);
            await exact(view, id);
            await workbench().getByRole('combobox', { name: 'Positioning metric', exact: true }).selectOption('Gross');
            await surface.getByRole('combobox', { name: 'Exact row', exact: true }).selectOption(row.key);
          }
        }
        await expect(surface).toHaveAttribute('data-selected', row.key);
        await exact(view, id);
        await expect(workbench().getByTestId('intelligence-selected')).toContainText(row.key);
        if (cycle === 0) await shot(name, surface, surface.locator('.projection-axis-key'));
        await interaction(`${name}:plan:${cycle}`, () => surface.getByRole('button', { name: 'Plan view', exact: true }).click(),
          () => expect(surface).toHaveAttribute('data-mode', 'plan'));
      }
      await snapshot(`${name}:cycles`);
      if (id === 'zones') {
        const alternative = workbench().getByRole('combobox', { name: 'Separate view', exact: true });
        const alternatives = await alternative.locator('option').evaluateAll(nodes => nodes.map(node => node.value));
        assert(alternatives.length > 1, 'Controlled risk fixture must expose distinct nonadditive alternatives');
        const firstKeys = await surface.getByRole('combobox', { name: 'Exact row', exact: true }).locator('option')
          .evaluateAll(nodes => nodes.map(node => node.value).filter(Boolean));
        const previous = await alternative.inputValue();
        await alternative.selectOption(alternatives.find(value => value !== previous));
        const alternateKey = await surface.getAttribute('data-selected');
        assert(lane.rows.some(candidate => candidate.key === alternateKey) && lane.tiles.some(tile => tile.key === alternateKey));
        await expect(workbench().getByTestId('intelligence-selected')).toContainText(alternateKey);
        const alternateKeys = await surface.getByRole('combobox', { name: 'Exact row', exact: true }).locator('option')
          .evaluateAll(nodes => nodes.map(node => node.value).filter(Boolean));
        assert(alternateKeys.length > 0 && alternateKeys.every(key => !firstKeys.includes(key)), 'Alternatives must not merge projected row keys');
        await exact(view, id);
      }
    }
    chapter('flow');
    await workbench().getByTestId('intelligence-lane-flow').click();
    const flow = await exact(view, 'flow');
    const cursor = workbench().getByRole('combobox', { name: 'Time cursor · exact row', exact: true });
    const flowOptions = (await cursor.locator('option').evaluateAll(nodes => nodes.filter(node => !node.disabled && node.value).map(node => node.value)))
      .filter(key => flow.rows.some(row => row.key === key));
    assert(flowOptions.length > 0, 'Controlled flow must expose actual time cursor rows');
    for (const key of flowOptions.slice(0, measuring ? 3 : 1)) {
      await interaction('flow:exact-time-cursor', () => cursor.selectOption(key),
        () => expect(workbench().getByTestId('intelligence-selected')).toContainText(key));
      await exact(view, 'flow');
      assert(flow.rows.some(row => row.key === key), 'Flow cursor identity must be a server row, not interpolated geometry');
      await expect(workbench().getByTestId('flow-slice').locator('[data-flow-key]').first()).toBeVisible();
      const comparisons = await workbench().getByTestId('flow-slice').locator('[data-flow-key]').evaluateAll(nodes => nodes.map(node => ({
        key: node.getAttribute('data-flow-key'), metrics: [...node.querySelectorAll('td[data-flow-metric]')].map(item => ({
          label: item.getAttribute('data-flow-metric'), value: item.querySelector('[data-flow-value]')?.textContent,
        })),
      })));
      for (const comparison of comparisons) {
        const sourceRow = flow.rows.find(row => row.key === comparison.key);
        assert(sourceRow, 'Comparison must refer to a published exact row');
        assert(comparison.metrics.length > 0, 'At least one actually painted native ledger metric is required');
        for (const metric of comparison.metrics) {
          const index = flow.columns.indexOf(metric.label);
          assert(index >= 0, 'Comparison metric must be an existing native column');
          assert.equal(metric.value, sourceRow.values[index] ?? 'Unavailable — not zero');
        }
      }
    }
    const flowPanels = workbench().getByTestId('intelligence-plot').locator('.intelligence-plot-panel').filter({ visible: true });
    assert(await flowPanels.count() > 0, 'At least one painted flow panel is required');
    for (let index = 0; index < await flowPanels.count(); index++) {
      await shot(index === 0 ? 'flow' : `flow-panel-${index + 1}`, flowPanels.nth(index));
    }
    const comparison = workbench().getByTestId('flow-slice');
    await shot('flow-comparison', comparison, comparison, comparison, 'table');
    await workbench().getByTestId('intelligence-lane-cohort').click();
    await workbench().getByTestId('projection-surface').getByRole('button', { name: 'Plan view', exact: true }).click();
    if (measuring) {
      report.heap.after = await cdp.send('Runtime.getHeapUsage');
      report.heap.usedDeltaBytes = report.heap.after.usedSize - report.heap.before.usedSize;
    }
    report.interactionVisibleMs = distribution(report.interactions.map(item => item.ms));
    const resources = await snapshot('after-cycles');
    for (const record of resources.records.filter(item => !item.connected)) {
      assert(Object.values(record.outstanding).every(count => count === 0), 'Normal teardown must delete every GL object, even if it also loses the context');
    }
    report.rendererSubmitMs = distribution(resources.samples.map(item => item.ms));
    assert(resources.frames.length > 0, 'Unique visible renderer-frame events required');
    for (const event of resources.frames) {
      assert(Number.isFinite(event.durationMs) && event.durationMs >= 0 && Number.isInteger(event.marks) && event.marks > 0,
        'Each visible frame must publish its actual duration and drawn mark count');
    }
    assert.equal(new Set(resources.frames.map(event => event.sequence)).size, resources.frames.length);
    report.rendererFrames = resources.frames;
    report.rendererFrameSubmitMs = distribution(resources.frames.map(event => event.durationMs));
    report.inputPaintOpportunityMs = distribution(resources.inputs.map(input => input.secondPaintOpportunityMs).filter(Number.isFinite));
    report.gpu = resources.records.map(record => ({ renderer: record.renderer, vendor: record.vendor, maskedRenderer: record.maskedRenderer,
      classification: !record.renderer ? 'unavailable: unmasked renderer extension absent'
        : /swiftshader|llvmpipe|software|softpipe/i.test(record.renderer) ? 'software'
          : /intel|amd|radeon|nvidia|apple/i.test(record.renderer) ? 'hardware-reported' : 'unknown' }));
    assert(resources.records.length > 0 && resources.samples.length > 0, 'Normal Chromium must submit real projection WebGL draws; no pretend hardware evidence');
    report.method.performanceBaselineEligible &&= report.gpu.every(gpu => gpu.classification === 'hardware-reported');
    // Further lifecycle, cut and handoff checks below use the same real owner.
    if (!film) await qualifyLifecycle({ page, context, workbench, snapshot, report, raf, readAction, view, interaction });
    await qualifyCutsAndHandoffs({ page, workbench, readAction, exact, view, report, chapter });
    await task('Market');
    await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Executed', exact: true }).click();
    stage = 'native:open-landscape';
    await page.getByRole('combobox', { name: 'Side evidence', exact: true }).selectOption('native');
    const pane = page.getByTestId('chart-pane-heatmap');
    await pane.getByRole('combobox', { name: 'Chart mode', exact: true }).selectOption('heatmap');
    await expect(pane.getByTestId('liquidity-landscape-open')).toBeEnabled();
    if (await pane.getByTestId('view-freeze').getAttribute('aria-pressed') !== 'true') await pane.getByTestId('view-freeze').click();
    await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
    // Use a declared fixed display ceiling in this disposable pane, not a scale
    // fitted retrospectively to each frame. No native quantity is changed.
    await pane.locator('button.chart-pane-disclosure').click();
    const contrastScale = pane.getByRole('slider', { name: 'Fixed contrast', exact: true });
    const steps = Math.round((-0.5 - Number(await contrastScale.inputValue())) * 10);
    for (let i = 0; i < Math.abs(steps); i++) await contrastScale.press(steps < 0 ? 'ArrowLeft' : 'ArrowRight');
    await expect(contrastScale).toHaveValue('-0.5');
    await pane.locator('button.chart-pane-disclosure').click();
    stage = 'native:resolve-owned-grid';
    const bucketPicker = pane.getByRole('combobox', { name: 'Time bucket', exact: true });
    const previousBucket = await bucketPicker.inputValue();
    const bucket = previousBucket === '5000000000' ? '10000000000' : '5000000000';
    const previousView = await pane.getByTestId('market-charts').getAttribute('data-view-id');
    // A different supported presentation bucket refreshes this frozen pane with
    // a full DTO. A polling delta (even an empty one) is not a standalone grid.
    const refresh = page.waitForResponse(response => {
      if (new URL(response.url()).pathname !== '/api/v1/visualization' || response.request().method() !== 'POST') return false;
      const request = response.request().postDataJSON();
      return request.session_id === owner && request.generation === frame.generation
        && request.bucket_ns === bucket && !Object.hasOwn(request, 'after_column');
    });
    await bucketPicker.selectOption(bucket);
    const refreshed = await refresh;
    assert(refreshed.ok(), 'Frozen pane full-grid refresh must succeed');
    const grid = { request: refreshed.request().postDataJSON(), body: await refreshed.json() };
    assert.equal(grid.body.replace, true, 'Only the newly requested full grid can bind native scene evidence');
    assert.equal(grid.body.bucket_ns, bucket);
    assert.equal(grid.body.generation, frame.generation);
    assert.equal(grid.body.instrument_id, instrument);
    assert.notEqual(grid.body.view_id, previousView);
    await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-view-id', grid.body.view_id);
    await expect(pane.getByTestId('chart-telemetry')).toHaveAttribute('data-view-id', grid.body.view_id);
    await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
    await expect(pane.getByTestId('liquidity-landscape-open')).toBeEnabled();
    await drain();
    assert(report.native.some(item => item.kind === 'visualization' && item.body.view_id === grid.body.view_id
      && item.request.session_id === owner && item.body.replace === true && !Object.hasOwn(item.request, 'after_column')),
    'The actual full-grid response must be recorded before opening the scene');
    await pane.getByTestId('liquidity-landscape-open').click();
    const landscape = page.getByTestId('liquidity-landscape');
    chapter('resting');
    await expect(landscape).toBeVisible();
    await expect(landscape).toHaveAttribute('data-view-id', grid.body.view_id);
    await expect(landscape.getByTestId('liquidity-landscape-table').locator('tbody tr')).not.toHaveCount(0);
    const sceneHost = landscape.getByTestId('liquidity-landscape-scene');
    await sceneHost.scrollIntoViewIfNeeded();
    await landscape.getByRole('button', { name: 'Perspective view', exact: true }).click();
    await expect(landscape.getByTestId('projection-canvas')).toBeVisible();
    assert.equal(await landscape.getAttribute('data-generation'), grid.body.generation);
    assert.equal(await landscape.getAttribute('data-clock-id'), grid.body.clock_id);
    assert.equal(await landscape.getAttribute('data-source-identity'), grid.body.time_axis.source_identity);
    const timePicker = landscape.getByRole('combobox', { name: 'Time slice', exact: true });
    const pricePicker = landscape.getByRole('combobox', { name: 'Price slice', exact: true });
    await landscape.getByRole('combobox', { name: 'Liquidity side', exact: true }).selectOption('bid');
    const options = locator => locator.locator('option').evaluateAll(nodes => nodes.map(node => ({ value: node.value, text: node.textContent })));
    const timeOptions = await options(timePicker), priceOptions = await options(pricePicker);
    const ranges = entries => entries.map(entry => {
      const match = /(?:Columns|Rows) (\d+)–(\d+) of (\d+)/.exec(entry.text);
      assert(match, 'Native slice controls must expose their actual bounded range');
      return { value: entry.value, first: Number(match[1]) - 1, end: Number(match[2]), total: Number(match[3]) };
    });
    const times = ranges(timeOptions), prices = ranges(priceOptions);
    const visibleColumns = grid.body.columns.filter(column => BigInt(column.time_ns) < BigInt(grid.body.end_ns)
      && BigInt(column.end_ns) > BigInt(grid.body.start_ns)).slice(-times[0].total);
    let target;
    const admittedEnd = BigInt(grid.body.now_ns) < BigInt(grid.body.end_ns) ? BigInt(grid.body.now_ns) : BigInt(grid.body.end_ns);
    const admittedStart = grid.body.retained_start_ns !== null && BigInt(grid.body.retained_start_ns) > BigInt(grid.body.start_ns)
      ? BigInt(grid.body.retained_start_ns) : BigInt(grid.body.start_ns);
    // Inspect the most recent full time slice, rather than a trailing partial page.
    const block = times.findLast(range => range.end - range.first === times[0].end - times[0].first);
    for (let columnIndex = (block?.end ?? visibleColumns.length) - 1; columnIndex >= 0 && !target; columnIndex--) {
      const column = visibleColumns[columnIndex];
      if (!column.eligible || !column.asof || column.asof.clock_id !== grid.body.clock_id || !column.segment_id) continue;
      if (BigInt(column.end_ns) < BigInt(column.time_ns) || BigInt(column.time_ns) > admittedEnd
        || BigInt(column.end_ns) < admittedStart || BigInt(column.asof.receive_mono_ns) > admittedEnd
        || BigInt(column.asof.receive_mono_ns) > BigInt(column.end_ns)) continue;
      for (let rowIndex = prices[0].first; rowIndex < prices.at(-1).end; rowIndex++) {
        const quantity = column.cells[rowIndex]?.[0];
        if (quantity !== null && quantity !== undefined && /[1-9]/.test(quantity)) {
          target = { column, rowIndex, time: times.find(range => columnIndex >= range.first && columnIndex < range.end),
            price: prices.find(range => rowIndex >= range.first && rowIndex < range.end) };
          break;
        }
      }
    }
    assert(target?.time && target.price, 'Actual presented native grid must contain eligible nonzero bid depth in its admitted row viewport');
    await timePicker.selectOption(target.time.value);
    await pricePicker.selectOption(target.price.value);
    const targetButton = landscape.getByRole('button', { name: `Select cell ${target.column.id} / ${grid.body.prices[target.rowIndex]}`, exact: true });
    for (let index = 0; index < 8 && await targetButton.count() === 0; index++) {
      await landscape.getByRole('button', { name: 'Next exact rows', exact: true }).click();
    }
    await targetButton.scrollIntoViewIfNeeded();
    await expect(targetButton).toBeVisible();
    stage = 'native:exact-price-bins';
    const nativeRows = await landscape.getByTestId('liquidity-landscape-table').locator('tbody tr').evaluateAll(nodes => nodes.map(node => ({
      column: node.getAttribute('data-column-id'), price: node.getAttribute('data-price'),
      cells: [...node.querySelectorAll('td')].map(cell => cell.textContent.trim()),
    })));
    let eligible;
    for (const row of nativeRows) {
      const column = grid.body.columns.find(item => item.id === row.column);
      const index = grid.body.prices.indexOf(row.price);
      assert(column && index >= 0, 'Each scene row must identify its exact native column and price');
      assert.deepEqual(row.cells.slice(1, 5), [column.id, column.time_ns, column.end_ns,
        `${nativePriceBin(grid.body, index)}step ${grid.body.price_step} · cursor ${grid.body.prices[index]}`]);
      assert.equal(row.cells[8], column.segment_id);
      assert.equal(row.cells[9], column.liquidity_hash);
      assert.equal(row.cells[11], column.asof ? JSON.stringify(column.asof) : 'Unavailable');
      if (row.cells[7] === 'Eligible') {
        assert.equal(row.cells[5], column.cells[index]?.[0] ?? 'Absent / unknown');
        assert.equal(row.cells[6], column.cells[index]?.[1] ?? 'Absent / unknown');
        if (row.column === target.column.id && row.price === grid.body.prices[target.rowIndex]) eligible = row;
      }
    }
    assert(eligible, 'Selected native scene requires eligible depth, not just a context/canvas');
    await landscape.getByRole('button', { name: `Select cell ${eligible.column} / ${eligible.price}`, exact: true }).click();
    await expect(landscape.getByTestId('liquidity-landscape-selection')).toHaveAttribute('data-column-id', eligible.column);
    await expect(landscape.getByTestId('liquidity-landscape-selection')).toHaveAttribute('data-price', eligible.price);
    await expect(landscape.getByTestId('liquidity-landscape-selection')).toContainText(
      `price bin ${nativePriceBin(grid.body, target.rowIndex)} · exact step ${grid.body.price_step} · cursor lower edge ${eligible.price}`);
    await shot('native-recording', sceneHost, sceneHost.locator('.projection-axis-key'), sceneHost);
    await expect(landscape).toHaveAttribute('data-view-id', grid.body.view_id);
    await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-view-id', grid.body.view_id);
    await expect(pane.getByTestId('chart-telemetry')).toHaveAttribute('data-view-id', grid.body.view_id);
    await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
    await expect(landscape.getByTestId('liquidity-landscape-selection')).toHaveAttribute('data-column-id', eligible.column);
    await expect(landscape.getByTestId('liquidity-landscape-selection')).toHaveAttribute('data-price', eligible.price);
    await expect(landscape.getByTestId('liquidity-landscape-selection')).toContainText(`bid ${eligible.cells[5]} ${grid.body.quantity_unit}`);
    stage = 'native:inspector-handoff';
    await landscape.getByRole('button', { name: 'Inspect selected cell in chart', exact: true }).click();
    await expect(landscape).not.toBeVisible();
    const inspector = pane.getByRole('complementary', { name: 'Chart Inspector', exact: true });
    await expect(inspector).toBeVisible();
    await expect(inspector.getByRole('combobox', { name: 'Exact visible price row', exact: true })).toHaveValue(eligible.price);
    await expect(inspector.getByRole('combobox', { name: 'Exact sampled time', exact: true })).toHaveValue(target.column.time_ns);
    const priceIndex = grid.body.prices.indexOf(eligible.price);
    await expect(inspector.getByRole('rowheader', { name: eligible.price, exact: true }).locator('..').locator('td'))
      .toHaveText([target.column.cells[priceIndex]?.[0] ?? 'Unknown', target.column.cells[priceIndex]?.[1] ?? 'Unknown']);
    await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
    report.native.push({ kind: 'verified-inspector-handoff', column: target.column, price: eligible.price, bid: eligible.cells[5], ask: eligible.cells[6] });
    const after = await read(`sessions/${owner}`);
    assert.deepEqual({ source: after.source, selection: after.selection, cursor: after.replay.cursor, generation: after.generation },
      { source: frame.source, selection: frame.selection, cursor: frame.replay.cursor, generation: frame.generation }, 'Analytical operations must not mutate native owner/cut');
    const finalResources = await snapshot('native-scene-closed');
    report.rendererFrames = finalResources.frames;
    report.rendererFrameSubmitMs = distribution(finalResources.frames.map(event => event.durationMs));
    report.inputEvents = finalResources.inputs;
    report.inputPaintOpportunityMs = distribution(finalResources.inputs.map(input => input.secondPaintOpportunityMs).filter(Number.isFinite));
    report.recoveryLatency = report.interactions.filter(item => /:recovery$/.test(item.name));
    report.interactionVisibleMs = distribution(report.interactions.map(item => item.ms));
    report.method.profile = film ? 'separate-film' : report.method.performanceBaselineEligible ? 'hardware-benchmark'
      : measuring ? 'desktop-behavior-not-hardware-baseline' : 'narrow-behavior';
    await closeOwner();
    if (measuring) {
    // Separate browser, never simultaneous GPU processes. Fault is Chromium's
    // actual WebGL disable flag, not a script replacing getContext or app state.
    await open(true);
    const blockedView = await readAction('blocked:read-initial', initialQuery, async () => {
      await task('Research');
      await page.getByRole('tab', { name: 'Market intelligence', exact: true }).click();
    });
    await workbench().getByTestId('intelligence-lane-cohort').click();
    const blockedLane = await exact(blockedView, 'cohort');
    const blockedSurface = workbench().getByTestId('projection-surface');
    await blockedSurface.getByRole('button', { name: 'Perspective view', exact: true }).click();
    await expect(blockedSurface).toHaveAttribute('data-mode', 'plan');
    await expect(blockedSurface).toHaveAttribute('data-status', 'unavailable');
    const matrix = blockedSurface.getByRole('region', { name: 'Exact categorical positioning matrix', exact: true });
    await matrix.getByRole('button').first().click();
    const fallbackKey = await blockedSurface.getAttribute('data-selected');
    const fallbackRow = blockedLane.rows.find(row => row.key === fallbackKey);
    assert(fallbackRow && fallbackRow.values[blockedLane.columns.indexOf('Row kind')] === 'market cell');
    await expect(workbench().getByTestId('intelligence-selected')).toContainText(fallbackKey);
    await expect(matrix.getByRole('button', { pressed: true }).locator('strong'))
      .toHaveText(fallbackRow.values[blockedLane.columns.indexOf('Gross')] ?? 'Unavailable');
    await blockedSurface.getByRole('button', { name: 'Plan view', exact: true }).click();
    await expect(blockedSurface).toHaveAttribute('data-mode', 'plan');
    const blockedRow = blockedLane.rows[0];
    assert(blockedRow);
    await workbench().getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${blockedRow.key}`, exact: true }).click();
    await expect(workbench().getByTestId('intelligence-selected')).toContainText(blockedRow.key);
    const blockedResources = await snapshot('blocked-webgl-usable-plan');
    assert.equal(blockedResources.records.length, 0, 'Blocked run must not create a GL context');
    }
    assert.equal(report.failures.length, 0, report.failures.join('\n'));
    report.status = 'passed';
  } catch (error) {
    report.status = 'failed';
    fail(error);
    report.failure = { stage, stack: error?.stack ?? String(error), bootstrap,
      createObserved: bindResult?.observed ?? false, ownedSessions: owners.size,
      diagnostics: transport?.diagnostics ?? [] };
    if (page && !page.isClosed()) {
      try {
        report.failure.page = await page.evaluate(() => ({ readyState: document.readyState, visibility: document.visibilityState,
          status: document.querySelector('.status')?.textContent?.replace(/[a-f0-9]{16,}/gi, '[identity]').slice(0, 256),
          canvases: document.querySelectorAll('canvas').length, workbenches: document.querySelectorAll('[data-testid="intelligence-workbench"]').length }));
        if (!transport?.deniedEvidence) await page.screenshot({ path: join(output, 'failure-viewport.png'), fullPage: false, timeout: 2000 });
      } catch (diagnosticError) { report.failure.diagnosticError = String(diagnosticError).slice(0, 1000); }
    }
    throw error;
  } finally {
    clearTimeout(deadline);
    try { await closeOwner(); } catch (error) { report.status = 'failed'; report.failures.push(`Cleanup: ${String(error)}`); }
    await save();
  }
  assert.equal(report.status, 'passed', 'Qualification cleanup failed');
  return report;
}

async function qualifyLifecycle({ page, context, workbench, snapshot, report, raf, readAction, view, interaction }) {
  const surface = workbench().getByTestId('projection-surface');
  await surface.getByRole('button', { name: 'Perspective view', exact: true }).click();
  const canvas = surface.getByTestId('projection-canvas');
  await canvas.scrollIntoViewIfNeeded();
  await expect(surface).toHaveAttribute('data-status', 'ready');
  await raf();
  await workbench().getByTestId('intelligence-exact').locator('tbody tr').last().scrollIntoViewIfNeeded();
  const offscreen = await canvas.evaluate(visibleRegion);
  assert.equal(offscreen.height, 0, 'Real exact-table scroll must clip the perspective canvas offscreen');
  await expect(surface).toHaveAttribute('data-suspended', 'true');
  const before = await snapshot('offscreen-before');
  await raf();
  const after = await snapshot('offscreen-after');
  assert.deepEqual(after.records.map(item => item.submits), before.records.map(item => item.submits), 'Offscreen scene must suspend renderer submissions');
  report.suspension.push({ kind: 'offscreen', available: true, before: before.records, after: after.records });
  await interaction('offscreen:recovery', () => canvas.scrollIntoViewIfNeeded(),
    () => expect(surface).toHaveAttribute('data-suspended', 'false'));
  // A real foreground page, not a synthetic visibilitychange or rewritten DOM.
  const foreground = await context.newPage();
  const foregroundVideo = foreground.video();
  try {
    await foreground.bringToFront();
    const hidden = await page.evaluate(() => document.visibilityState === 'hidden');
    if (hidden) {
      await expect(canvas).toHaveCount(0);
      await expect.poll(() => page.evaluate(() => window.__pr9Renderer.snapshot().records
        .every(record => !record.connected && Object.values(record.outstanding).every(count => count === 0)))).toBe(true);
      const beforeHidden = await snapshot('hidden-disposed');
      await foreground.evaluate(() => new Promise(resolve => setTimeout(resolve, 150)));
      const afterHidden = await snapshot('hidden-after');
      assert.deepEqual(afterHidden.records.map(item => item.submits), beforeHidden.records.map(item => item.submits));
      let fresh;
      await interaction('visibility:recovery', async () => {
        fresh = await readAction('visibility:fresh-read', resolvedQuery(view), async () => {
          await foreground.close();
          await page.bringToFront();
        });
        await surface.getByRole('button', { name: 'Perspective view', exact: true }).click();
        await canvas.scrollIntoViewIfNeeded();
      }, () => expect(surface).toHaveAttribute('data-status', 'ready'));
      assert.notEqual(fresh.generation, view.generation, 'Visibility recovery must consume a new read, not cached generation');
      const reopened = await snapshot('visible-reopened');
      assert(reopened.records.some(record => record.connected && !beforeHidden.records.some(old => old.id === record.id)),
        'Visibility return must reopen a fresh renderer owner');
      report.suspension.push({ kind: 'document-hidden', available: true, disposed: true, freshRead: true, reopened: true });
    } else report.suspension.push({ kind: 'document-hidden', available: false,
      reason: 'Owned Chromium tab activation did not change document.visibilityState; no simulated visibility' });
  } finally {
    if (!foreground.isClosed()) await foreground.close();
    await foregroundVideo?.delete();
    await page.bringToFront();
  }
  await canvas.scrollIntoViewIfNeeded();
  await expect(surface).toHaveAttribute('data-suspended', 'false');
  // Only this deliberate fault may account for resources invalidated without a
  // delete. Normal unmount, hide and explicit loseContext teardown never may.
  const loss = await canvas.evaluate(node => {
    const gl = node.getContext('webgl2');
    const extension = gl?.getExtension('WEBGL_lose_context');
    if (!extension) return null;
    const id = window.__pr9Renderer.markDeliberateFault(node);
    window.__pr9RestoreContext = () => extension.restoreContext();
    extension.loseContext();
    return id;
  });
  assert(loss, 'Real WEBGL_lose_context extension required for context-loss qualification');
  await expect(surface).toHaveAttribute('data-mode', 'plan');
  await expect(surface).toHaveAttribute('data-status', 'unavailable');
  await expect.poll(() => page.evaluate(id => window.__pr9Renderer.records.find(item => item.id === id)?.lost ?? 0, loss)).toBeGreaterThan(0);
  const frameCursor = await page.evaluate(() => window.__pr9Renderer.frameSequence);
  await interaction('context-loss:recovery', () => page.evaluate(() => window.__pr9RestoreContext()), async () => {
    await expect.poll(() => page.evaluate(id => window.__pr9Renderer.records.find(item => item.id === id)?.restored ?? 0, loss)).toBeGreaterThan(0);
    await expect(surface).toHaveAttribute('data-mode', 'perspective');
    await expect(surface).toHaveAttribute('data-status', 'ready');
    await expect(canvas).toBeVisible();
    await expect.poll(() => page.evaluate(() => window.__pr9Renderer.frameSequence)).toBeGreaterThan(frameCursor);
  });
  await snapshot('context-restored');
}

async function qualifyCutsAndHandoffs({ page, workbench, readAction, exact, view, report, chapter }) {
  const bench = workbench();
  await bench.getByTestId('intelligence-lane-cohort').click();
  const lane = await exact(view, 'cohort');
  const selected = lane.rows.find(row => row.values[lane.columns.indexOf('Row kind')] === 'market cell');
  assert(selected);
  await bench.getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${selected.key}`, exact: true }).click();
  const expected = resolvedQuery(view);
  const exactSelection = async current => {
    const currentLane = await exact(current, 'cohort');
    const row = currentLane.rows.find(candidate => candidate.key === selected.key);
    assert.deepEqual(row, selected, 'Restored selection must match the same exact published row');
    const inspector = workbench().getByTestId('intelligence-selected');
    await expect(inspector.locator('.intelligence-row-key')).toHaveText(row.key);
    await expect(inspector.locator('.intelligence-selected-values dd')).toHaveText(row.values.map(value => value ?? 'Unavailable'));
    await expect(inspector.locator('.intelligence-row-provenance dd')).toHaveText([
      row.source, row.valid_ns ?? 'Not supplied', row.known_ns ?? 'Not supplied', row.reason ?? 'No additional row reason supplied',
    ]);
    await expect(workbench().getByTestId('intelligence-exact').locator('tr[data-selected="true"] button'))
      .toHaveAttribute('aria-label', `Inspect ${row.key}`);
  };
  const appliedRestore = async current => {
    assert.deepEqual(resolvedQuery(current), expected);
    await expect(workbench().getByRole('combobox', { name: 'Resolution', exact: true })).toHaveValue(current.resolution);
    await expect(workbench().getByRole('combobox', { name: 'Time basis', exact: true })).toHaveValue(current.basis);
    for (const [name, value] of [['Known cutoff · UTC ns', current.known_ns], ['Bundle SHA-256', current.bundle],
      ['Valid start · UTC ns', current.start_ns], ['Valid end · UTC ns', current.valid_ns]]) {
      await expect(workbench().getByLabel(name, { exact: true })).toHaveValue(value);
    }
    await exactSelection(current);
  };
  // A dirty draft must not travel as if it were applied evidence.
  await bench.getByRole('combobox', { name: 'Resolution', exact: true }).selectOption('hour');
  chapter('handoff');
  const linked = await readAction('handoff:microstructure', expected,
    () => bench.getByRole('button', { name: 'Inspect alongside native charts', exact: true }).click());
  await expect(page.getByRole('main', { name: 'Microstructure', exact: true })).toBeVisible();
  await expect(workbench()).toHaveAttribute('data-lane', 'cohort');
  assert.deepEqual(resolvedQuery(linked), expected);
  await expect(workbench().getByRole('combobox', { name: 'Resolution', exact: true })).toHaveValue(view.resolution);
  await exactSelection(linked);
  const returned = await readAction('handoff:research', expected,
    () => workbench().getByRole('button', { name: 'Open in Research', exact: true }).click());
  await expect(page.getByRole('main', { name: 'Research', exact: true })).toBeVisible();
  assert.deepEqual(resolvedQuery(returned), expected);
  await exactSelection(returned);
  const controls = workbench().locator('.intelligence-time-controls');
  if (await controls.getAttribute('open') === null) await controls.locator(':scope > summary').click();
  assert(view.published_ns, 'Controlled catalog must supply exact publication time');
  chapter('knowledge');
  const draftKnown = (BigInt(view.known_ns) + 1n).toString();
  await workbench().getByRole('combobox', { name: 'Resolution', exact: true }).selectOption('hour');
  await workbench().locator('input[name="known_ns"]').fill(draftKnown);
  await workbench().getByRole('button', { name: 'Remember snapshot', exact: true }).click();
  const cutoff = (BigInt(view.published_ns) - 1n).toString();
  const priorQuery = { ...expected, known_ns: cutoff };
  delete priorQuery.bundle;
  const cut = await readAction('snapshot:before-publication', priorQuery,
    () => workbench().getByRole('button', { name: 'Before this publication', exact: true }).click());
  assert.equal(cut.known_ns, cutoff);
  assert.notEqual(cut.bundle, view.bundle, 'Before-publication must resolve prior evidence rather than silently keep current');
  await exact(cut, 'cohort');
  const restored = await readAction('snapshot:restore-remembered', expected,
    () => workbench().getByRole('button', { name: 'Restore remembered snapshot', exact: true }).click());
  await appliedRestore(restored);
  // Return-to-original independently restores the same applied cut and exact
  // selected row, never the unsubmitted controls.
  const original = await readAction('snapshot:return-original', expected,
    () => workbench().getByRole('button', { name: 'Return to original snapshot', exact: true }).click());
  await appliedRestore(original);
  report.cuts = { before: view, after: cut, restored, original, cutoff, draftKnown, draftResolution: 'hour',
    appliedResolution: restored.resolution, appliedKnown: restored.known_ns, restoredAppliedControls: true,
    selectedRowKey: selected.key, exactSelectedRowRestored: true, twoWayHandoff: true };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const options = {}, seen = new Set(), args = process.argv.slice(2);
  for (let index = 0; index < args.length; index += 2) {
    const key = args[index]?.slice(2);
    assert(args[index]?.startsWith('--') && ['base', 'output'].includes(key) && !seen.has(key)
      && args[index + 1] && !args[index + 1].startsWith('--'), 'Expected unique --base and --output values');
    seen.add(key); options[key] = args[index + 1];
  }
  assert(options.base && options.output, 'Explicit --base and --output required');
  try { await qualify(options); }
  catch { process.stderr.write('PR9 qualification failed; inspect the private output if it was created.\n'); process.exitCode = 1; }
}
