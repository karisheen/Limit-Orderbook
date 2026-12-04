#!/usr/bin/env node
/** Run once against each isolated production build. Both invocations use the same
 * published PR91 catalog and registered pr91-native-depth-v1 recording. All output
 * stays in a new private directory outside the checkout.
 * node tools/compare_pr91_workstation.mjs --base http://127.0.0.1:PORT --output ABSENT_PRIVATE_DIR
 * PR91_GPU=metal|portable; PR91_FILM=1 records a separate, unmeasured walkthrough.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, realpath, stat, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { performance } from 'node:perf_hooks';
import { initialQuery, reviewTransport } from './pr9_review_transport.mjs';
import { inspectPNG, visibleRegion } from './pr9_renderer_probe.mjs';
import { startAuthorizedFilm } from './pr91_film.mjs';

const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, expect } = require('@playwright/test');
const sourceName = 'pr91-native-depth-v1';
const instrumentId = 'coinbase:advanced-trade:spot:BTC-USD';
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const summary = samples => {
  const sorted = samples.filter(Number.isFinite).sort((a, b) => a - b);
  return { count: sorted.length, median: sorted.length ? sorted[Math.ceil(sorted.length / 2) - 1] : null,
    p95: sorted.length ? sorted[Math.ceil(sorted.length * .95) - 1] : null };
};

// Passive, bounded observation of trusted input and the production renderer's
// own projection-frame event. No substituted RAF, DOM, application state or data.
function observe() {
  const state = { action: null, inputs: [], frames: [], longTasks: [], dropped: 0 };
  Object.defineProperty(window, '__pr91Probe', { value: state });
  for (const type of ['pointerdown', 'pointermove', 'pointerup', 'keydown', 'click', 'change']) {
    document.addEventListener(type, event => {
      if (!state.action || !event.isTrusted || document.visibilityState !== 'visible') return;
      if (state.inputs.length >= 2048) { state.dropped++; return; }
      const input = { action: state.action, type, at: performance.now(), firstRafMs: null, secondRafMs: null };
      state.inputs.push(input);
      requestAnimationFrame(() => {
        input.firstRafMs = performance.now() - input.at;
        requestAnimationFrame(() => { input.secondRafMs = performance.now() - input.at; });
      });
    }, { capture: true, passive: true });
  }
  document.addEventListener('projection-frame', event => {
    const target = event.target;
    if (!target?.isConnected || document.visibilityState !== 'visible') return;
    const box = target.getBoundingClientRect();
    if (box.bottom <= 0 || box.top >= innerHeight || box.right <= 0 || box.left >= innerWidth) return;
    if (state.frames.length >= 2048) { state.dropped++; return; }
    state.frames.push({ action: state.action, at: performance.now(), cpuDrawMs: event.detail?.durationMs,
      marks: event.detail?.marks });
  });
  try {
    new PerformanceObserver(list => {
      for (const item of list.getEntries()) {
        if (state.longTasks.length < 1024) state.longTasks.push({ at: item.startTime, durationMs: item.duration });
        else state.dropped++;
      }
    }).observe({ type: 'longtask', buffered: false });
  } catch { /* LongTask is optional: absence is explicit in the output. */ }
}

export async function collect({ base: address, output: outputPath }) {
  process.umask(0o077);
  const base = new URL(address);
  assert(base.protocol === 'http:' && ['127.0.0.1', '[::1]'].includes(base.hostname) && base.port
    && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash,
  'Explicit numeric loopback HTTP origin and port required');
  assert(isAbsolute(outputPath), '--output must be an absolute absent private directory');
  const output = resolve(outputPath), outside = relative(root, output);
  assert(isAbsolute(outside) || outside === '..' || outside.startsWith('../'), 'Output must be outside checkout');
  assert.equal(await realpath(dirname(output)), dirname(output), 'Output parent must exist without symlink traversal');
  const receiptPath = process.env.PR91_NATIVE_RECEIPT;
  assert(receiptPath && isAbsolute(receiptPath), 'PR91_NATIVE_RECEIPT must be an absolute private population.json path');
  const receiptFile = resolve(receiptPath), receiptOutside = relative(root, receiptFile);
  assert(isAbsolute(receiptOutside) || receiptOutside === '..' || receiptOutside.startsWith('../'),
    'Native receipt must be outside checkout');
  assert.equal(await realpath(receiptFile), receiptFile, 'Native receipt may not traverse symlinks');
  const receiptParent = await stat(dirname(receiptFile)), receiptInfo = await stat(receiptFile);
  assert(receiptParent.isDirectory() && receiptParent.uid === process.getuid() && (receiptParent.mode & 0o077) === 0,
    'Native receipt parent must be private and owned');
  assert(receiptInfo.isFile() && receiptInfo.uid === process.getuid() && (receiptInfo.mode & 0o077) === 0
    && receiptInfo.size > 0 && receiptInfo.size <= 1024 * 1024, 'Bounded private owned native receipt required');
  const receiptBytes = await readFile(receiptFile), nativeReceipt = JSON.parse(receiptBytes.toString('utf8'));
  assert.equal(nativeReceipt.scope, 'TEST ONLY generation receipt; not independent verification or renderer DTOs');
  assert.equal(nativeReceipt.session_id, sourceName);
  assert.equal(nativeReceipt.capture, sourceName);
  assert.equal(nativeReceipt.manifest_complete, true);
  assert.match(nativeReceipt.manifest_sha256, /^[a-f0-9]{64}$/);
  assert.equal(nativeReceipt.source_identity, `recording:${sourceName}:${nativeReceipt.manifest_sha256}`);
  const authoredCut = nativeReceipt.cuts?.['end-tick-276'];
  assert.equal(authoredCut?.delivery, '1672');
  assert.equal(authoredCut.tick, '276');
  assert(nativeReceipt.streams?.some(item => item.instrument_id === instrumentId && item.channel === 'book'),
    'Authored Coinbase book stream required');
  const gpu = process.env.PR91_GPU ?? 'portable', film = process.env.PR91_FILM === '1';
  assert(['portable', 'metal'].includes(gpu) && ['0', '1'].includes(process.env.PR91_FILM ?? '0'));
  await mkdir(output, { mode: 0o700 });
  const permission = await stat(output);
  assert(permission.uid === process.getuid() && (permission.mode & 0o777) === 0o700);
  const report = { schema: 'pr91-matched-production.v1', status: 'running', collectorSha256: sha(await readFile(fileURLToPath(import.meta.url))),
    method: { gpu, film, desktop: { width: 1600, height: 1100, deviceScaleFactor: 1 },
      mobile: { width: 390, height: 844, deviceScaleFactor: 1 }, repeatedDesktopActions: film ? 0 : 3,
      warmupDesktopActions: film ? 0 : 1,
      eventToFrame: 'Triggering trusted change/click/keydown, or pointerdown for orbit, to next actual visible projection-frame in the same labeled gesture; null if none. No unrelated aggregate events, GPU completion or scanout. Warmup excluded from groups.',
      raf: 'The same triggering trusted event to first and second RAF opportunities, independently of actual projection frames.',
      cpuDraw: 'Production projection-frame durationMs, CPU renderer work only.',
      metrics: 'CDP Performance.getMetrics before/after each action, not timings attributed to an unrelated frame; LongTasks overlap the gesture interval.',
      retention: 'After timing ends: forced-GC endpoints around three additional plan/perspective cycles in the same paused native view. Whole-document JS heap and DOM; not VRAM or proof of leak freedom.',
      admission: 'Numeric loopback production origin, private owned complete generation receipt with exact recording identity, empty session registry, sole ready exact-label synthetic recording, exact controlled intelligence evidence checked before forwarding; no live provider or unowned mutation.',
      population: 'Controlled PR91 published catalog and registered synthetic pr91-native-depth-v1 only; no prices or quantities inferred from geometry.' },
    source: null, nativeReceipt: { sha256: sha(receiptBytes), sourceIdentity: nativeReceipt.source_identity,
      manifestSha256: nativeReceipt.manifest_sha256, session: nativeReceipt.session_id, deliveryIndex: authoredCut.delivery },
    catalogSha256: null, runs: [], failures: [], cleanup: [] };
  let browser;
  const save = () => writeFile(join(output, 'measurements.json'), `${JSON.stringify(report, null, 2)}\n`, { mode: 0o600 });
  const deadline = setTimeout(() => { report.failures.push('Exceeded bounded 300 second collection deadline'); void browser?.close(); }, 300000);
  try {
    browser = await chromium.launch({ headless: gpu !== 'metal',
      args: gpu === 'metal' ? ['--use-angle=metal', '--ignore-gpu-blocklist'] : [] });
    report.browser = browser.version();
    for (const [viewportName, viewport] of [['desktop', report.method.desktop], ['mobile', report.method.mobile]]) {
      const run = { viewport: viewportName, scenes: [], actions: [], groups: {}, receipts: [], native: {}, failures: [] };
      report.runs.push(run);
      // The optional film is a separate desktop capture, never a performance baseline.
      if (film && viewportName === 'mobile') continue;
      const context = await browser.newContext({ viewport, deviceScaleFactor: 1, locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block' });
      let page, transport, closing = false, stage = 'bootstrap', owner = null, frame = null, video;
      const owners = new Set(), pending = new Set();
      const fail = error => { run.failures.push({ stage, message: String(error) }); };
      const track = promise => { pending.add(promise); void promise.catch(fail).finally(() => pending.delete(promise)); };
      const drain = async () => { while (pending.size) await Promise.allSettled([...pending]); };
      const read = async path => {
        const response = await context.request.get(`${base.origin}/api/v1/${path}`, { maxRedirects: 0, timeout: 8000 });
        assert(response.ok(), `Native read ${path}: ${response.status()}`);
        return response.json();
      };
      const raf = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const pointerField = async canvas => {
        await canvas.evaluate(node => node.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' }));
        await raf();
        const box = await canvas.evaluate(visibleRegion);
        assert(box.width >= 100 && box.height >= 80);
        assert(await canvas.evaluate((node, b) => document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2) === node, box),
          'The orbit gesture must reach the visible canvas rather than another panel');
        return box;
      };
      const showOrbit = async (canvas, panel) => {
        const box = await pointerField(canvas);
        const start = await panel.getAttribute('data-camera');
        await page.mouse.move(box.x + box.width * .42, box.y + box.height * .52);
        await page.mouse.down();
        await page.mouse.move(box.x + box.width * .62, box.y + box.height * .59, { steps: 32 });
        await page.mouse.up();
        await expect(panel).not.toHaveAttribute('data-camera', start);
        await panel.getByRole('button', { name: 'Reset camera', exact: true }).click();
        await expect(panel).toHaveAttribute('data-camera', start);
      };
      const bench = () => page.getByTestId('intelligence-workbench').filter({ visible: true });
      const surface = () => bench().getByTestId('projection-surface');
      const task = async name => {
        await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
        await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
      };
      const cdpMetric = async cdp => Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics
        .filter(item => ['TaskDuration', 'ScriptDuration', 'LayoutDuration', 'RecalcStyleDuration', 'JSHeapUsedSize', 'Nodes', 'Documents'].includes(item.name))
        .map(item => [item.name, item.value]));
      const heap = async () => {
        const cdp = await context.newCDPSession(page);
        try { return await cdp.send('Runtime.getHeapUsage'); } finally { await cdp.detach(); }
      };
      let warming = false;
      const gesture = async (name, action, outcome) => {
        stage = `gesture:${name}`;
        const cdp = await context.newCDPSession(page);
        await cdp.send('Performance.enable');
        const before = await cdpMetric(cdp);
        const cursor = await page.evaluate(label => {
          const state = window.__pr91Probe;
          state.action = label;
          return { start: performance.now(), input: state.inputs.length, frame: state.frames.length,
            longTask: state.longTasks.length, resource: performance.getEntriesByType('resource').length };
        }, name);
        try {
          await action();
          await outcome();
          await raf();
          const observation = await page.evaluate(({ label, cursor }) => {
            const state = window.__pr91Probe, end = performance.now();
            const inputs = state.inputs.slice(cursor.input).filter(item => item.action === label);
            const frames = state.frames.slice(cursor.frame).filter(item => item.action === label);
            const trigger = label.includes('pointer-orbit') ? inputs.find(item => item.type === 'pointerdown')
              : inputs.find(item => item.type === 'change') ?? inputs.find(item => item.type === 'click')
                ?? inputs.find(item => item.type === 'keydown') ?? inputs.find(item => item.type === 'pointerdown');
            const nextFrame = trigger && frames.find(item => item.at >= trigger.at);
            return { start: cursor.start, end, inputs, frames, dropped: state.dropped,
              triggerType: trigger?.type ?? null, triggerAt: trigger?.at ?? null,
              eventToFrameMs: nextFrame ? nextFrame.at - trigger.at : null,
              firstRafMs: trigger?.firstRafMs ?? null, secondRafMs: trigger?.secondRafMs ?? null,
              longTasks: state.longTasks.slice(cursor.longTask).filter(item => item.at < end && item.at + item.durationMs >= cursor.start),
              networkReads: performance.getEntriesByType('resource').slice(cursor.resource).filter(item => /\/api\/v1\//.test(item.name))
                .map(item => ({ endpoint: new URL(item.name).pathname, durationMs: item.duration, transferSize: item.transferSize })),
              dom: { nodes: document.querySelectorAll('*').length, canvases: document.querySelectorAll('canvas').length },
              viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio } };
          }, { label: name, cursor });
          const after = await cdpMetric(cdp);
          const metricDelta = Object.fromEntries(Object.entries(after).map(([key, value]) => [key, value - (before[key] ?? 0)]));
          run.actions.push({ name, warmup: warming, ...observation, cdpBefore: before, cdpAfter: after, metricDelta });
        } finally {
          await page.evaluate(() => { window.__pr91Probe.action = null; }).catch(() => {});
          await cdp.detach();
        }
      };
      let chapterClock;
      const shot = async (name, subject, identity, detail = {}) => {
        stage = `capture:${name}`;
        assert(!transport.deniedEvidence && !run.failures.length, 'Capture forbidden after denied evidence or transport failure');
        await subject.evaluate(node => node.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' }));
        await expect(subject).toBeVisible();
        await raf();
        const painted = await subject.evaluate(node => {
          const box = node.getBoundingClientRect();
          return box.width >= 200 && box.height >= 100 && box.right > 0 && box.bottom > 0
            && box.left < innerWidth && box.top < innerHeight;
        });
        assert(painted, `${name}: subject not in viewport`);
        const label = await page.locator('body').innerText();
        assert(/controlled|synthetic/i.test(label), `${name}: visible controlled/synthetic designation required`);
        const visibleLabels = () => page.evaluate(() => [...document.querySelectorAll('strong,small,span,p')]
          .filter(node => node.children.length === 0 && /controlled|synthetic/i.test(node.textContent ?? ''))
          .filter(node => {
            const box = node.getBoundingClientRect();
            return box.width > 0 && box.height > 0 && box.right > 0 && box.bottom > 0
              && box.left < innerWidth && box.top < innerHeight && node.checkVisibility();
          }).slice(0, 8).map(node => node.textContent.trim().slice(0, 120)));
        let visibleEvidenceLabels = await visibleLabels(), evidenceProof = null;
        if (!visibleEvidenceLabels.length) {
          const proofHost = bench().locator('.cohort-terrain-evidence, .intelligence-evidence').filter({ visible: true }).first();
          const nativeProof = page.getByTestId('liquidity-landscape').locator('header + p').filter({ visible: true }).first();
          const anchor = await proofHost.count() ? proofHost : nativeProof;
          assert(await anchor.count(), `${name}: no actual evidence label owner`);
          await anchor.scrollIntoViewIfNeeded();
          await raf();
          const proofLabels = await visibleLabels();
          assert(proofLabels.length, `${name}: controlled/synthetic label is not visible even at its owner`);
          const proofFile = `${viewportName}-${name}-evidence.png`;
          const proofBytes = await page.screenshot({ path: join(output, proofFile), fullPage: false });
          inspectPNG(proofBytes, viewport.width, viewport.height, {});
          evidenceProof = { file: proofFile, sha256: sha(proofBytes), visibleLabels: proofLabels };
          await subject.evaluate(node => node.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' }));
          await raf();
          visibleEvidenceLabels = await visibleLabels();
        }
        const filename = name === 'dense-risk' ? 'dense-risk.png' : `${viewportName}-${name}.png`;
        const bytes = await page.screenshot({ path: join(output, filename), fullPage: false });
        inspectPNG(bytes, viewport.width, viewport.height, {});
        const semantic = await page.evaluate(() => ({
          heading: document.querySelector('main[aria-label]')?.getAttribute('aria-label'),
          projection: [...document.querySelectorAll('[data-testid="projection-surface"]')].filter(node => node.getBoundingClientRect().width)
            .map(node => ({ mode: node.getAttribute('data-mode'), selected: node.getAttribute('data-selected'),
              title: node.querySelector('.projection-heading')?.textContent?.trim(), axes: node.querySelector('.projection-axis-summary')?.textContent?.trim(),
              draws: node.getAttribute('data-draw-count'), camera: node.getAttribute('data-camera') })),
          selectedExact: document.querySelector('[data-testid="intelligence-selected"] .intelligence-row-key')?.textContent?.trim() ?? null,
          riskAlternative: document.querySelector('.intelligence-plot-alternative select')?.value ?? null,
          metric: document.querySelector('select[aria-label="Positioning metric"]')?.value ?? null,
          flowCursor: document.querySelector('[data-testid="flow-slice"] .flow-slice-picker select')?.value ?? null,
          native: (() => { const node = document.querySelector('[data-testid="liquidity-landscape"]');
            return node ? { viewId: node.getAttribute('data-view-id'), generation: node.getAttribute('data-generation'),
              clockId: node.getAttribute('data-clock-id'), sourceIdentity: node.getAttribute('data-source-identity'),
              column: node.querySelector('[data-testid="liquidity-landscape-selection"]')?.getAttribute('data-column-id'),
              price: node.querySelector('[data-testid="liquidity-landscape-selection"]')?.getAttribute('data-price'),
              side: node.querySelector('select[aria-label="Liquidity side"]')?.value,
              timeSlice: node.querySelector('select[aria-label="Time slice"]')?.value,
              priceSlice: node.querySelector('select[aria-label="Price slice"]')?.value } : null; })(),
          viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio } }));
        if (identity.lane === 'flow') assert.equal(semantic.flowCursor, identity.key, 'Displayed native flow cursor must match the capture');
        run.scenes.push({ name, file: filename, sha256: sha(bytes), identity, ...detail, semantic,
          visibleEvidenceLabels, evidenceProof, chapterSeconds: film ? (performance.now() - chapterClock) / 1000 : null });
      };
      try {
        const sessions = await read('sessions');
        assert.equal(sessions.sessions.length, 0, 'Refusing nonempty registry; no foreign cleanup');
        const catalog = await read('instruments');
        assert(!catalog.sources.some(item => item.mode === 'live' && item.status === 'ready'), 'Offline controlled registry required');
        const recordings = catalog.sources.filter(item => item.status === 'ready' && item.recording && item.mode === 'replay');
        assert.equal(recordings.length, 1, 'Refusing ambiguous or foreign ready recording registration');
        const [source] = recordings;
        assert.equal(source.label, nativeReceipt.capture, 'Exact registered capture label must match trusted receipt');
        assert(source.synthetic && source.recording, 'Only the authored synthetic recording is admitted');
        assert(!report.source || report.source.id === source.id);
        report.source = source;
        const catalogDigest = sha(Buffer.from(JSON.stringify(catalog)));
        assert(!report.catalogSha256 || report.catalogSha256 === catalogDigest, 'Desktop/mobile catalog mismatch');
        report.catalogSha256 = catalogDigest;
        page = await context.newPage();
        page.setDefaultTimeout(10000);
        page.setDefaultNavigationTimeout(15000);
        page.on('pageerror', fail);
        const bootstrap = run.bootstrap = { sources: false, instruments: false };
        await page.addInitScript(observe);
        transport = await reviewTransport({ context, page, scope: viewportName, base, source, owners,
          closing: () => closing, drain, fail });
        page.on('response', response => {
          const url = new URL(response.url());
          if (response.ok() && response.request().method() === 'GET' && url.origin === base.origin) {
            if (url.pathname === '/api/v1/sources') bootstrap.sources = true;
            if (url.pathname === '/api/v1/instruments' && url.searchParams.get('source_id') === source.id)
              bootstrap.instruments = true;
          }
          if (response.ok() && url.origin === base.origin && ['document', 'script', 'stylesheet'].includes(response.request().resourceType())) {
            track((async () => {
              const bytes = await response.body();
              assert(bytes.length <= 8 * 1024 * 1024, 'Bounded static asset response required');
              (run.buildAssets ??= []).push({ kind: response.request().resourceType(), path: url.pathname,
                sha256: sha(bytes), bytes: bytes.length });
            })());
          }
          if (url.pathname !== '/api/v1/sessions' || response.request().method() !== 'POST') return;
          track((async () => {
            assert(response.ok(), 'Recording bind failed');
            const bound = await response.json();
            assert.equal(bound.source.id, source.id);
            assert.equal(bound.source.label, nativeReceipt.capture);
            assert.equal(bound.source.mode, 'replay');
            assert(bound.source.synthetic && bound.source.recording);
            owners.add(bound.session_id);
            assert.equal(owners.size, 1);
            owner = bound.session_id;
            frame = bound;
          })());
        });
        stage = 'navigate';
        await page.goto(`${base.origin}/?source=${encodeURIComponent(source.id)}`, { waitUntil: 'domcontentloaded' });
        stage = 'bootstrap:source-directory';
        await expect.poll(() => bootstrap.sources, { timeout: 25000 }).toBe(true);
        stage = 'bootstrap:selected-instruments';
        await expect.poll(() => bootstrap.instruments, { timeout: 25000 }).toBe(true);
        stage = 'bind:single-create-response';
        await expect.poll(() => frame !== null, { timeout: 25000 }).toBe(true);
        await drain();
        await expect(page.locator('.status')).toContainText(/Connected/i);
        if (frame.selection.instrument_id !== instrumentId) {
          transport.arm('subscriptions', { session_id: owner, generation: frame.generation, instrument_id: instrumentId });
          const watchlist = page.locator('details').filter({ has: page.locator(':scope > summary').filter({ hasText: /^Watchlist$/ }) });
          if (await watchlist.getAttribute('open') === null) await watchlist.locator(':scope > summary').click();
          await page.getByRole('searchbox', { name: 'Search instruments', exact: true }).fill('BTC');
          const selected = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/subscriptions' && response.request().method() === 'POST');
          await page.getByTitle(instrumentId, { exact: true }).click();
          frame = await (await selected).json();
        }
        assert.equal(frame.selection.instrument_id, instrumentId);
        // Catalog IDs are ephemeral UUIDs and labels alone do not certify
        // manifest bytes. Verify the owned, unadvanced native observer's actual
        // source identity before staging the single allowed seek.
        const identityResponse = await context.request.post(`${base.origin}/api/v1/visualization`, {
          data: { session_id: owner, generation: frame.generation, bucket_ns: '5000000000', max_columns: 1 },
          maxRedirects: 0, timeout: 8000,
        });
        assert(identityResponse.ok(), `Pre-seek native identity read failed: ${identityResponse.status()}`);
        const identityView = await identityResponse.json();
        assert.equal(identityView.time_axis.source_identity, nativeReceipt.source_identity,
          'Bound native observer differs from trusted generation receipt; seek refused');
        assert.equal(identityView.instrument_id, instrumentId);
        assert.equal(identityView.generation, frame.generation);
        run.native.preSeekIdentity = { sourceIdentity: identityView.time_axis.source_identity,
          clockId: identityView.clock_id, instrumentId: identityView.instrument_id, generation: identityView.generation };
        transport.arm('replay', { session_id: owner, generation: frame.generation, action: 'seek', delivery_index: '1672' });
        const seek = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/replay' && response.request().method() === 'POST');
        await page.getByRole('textbox', { name: 'Seek delivery', exact: true }).fill('1672');
        await page.getByRole('button', { name: 'Seek', exact: true }).click();
        frame = await (await seek).json();
        assert.equal(frame.replay.cursor.delivery_index, '1672');
        assert.equal(frame.status, 'paused');
        run.native.owner = { sourceId: source.id, instrumentId, deliveryIndex: frame.replay.cursor.delivery_index,
          generation: frame.generation, selection: frame.selection };
        const readCursor = transport.cursor();
        await task('Research');
        await page.getByRole('tab', { name: 'Market intelligence', exact: true }).click();
        await expect(bench()).toHaveAttribute('aria-busy', 'false');
        let receipt;
        await expect.poll(async () => {
          receipt = transport.receiptAfter(readCursor, await bench().getAttribute('data-generation'), initialQuery);
          return Boolean(receipt);
        }).toBe(true);
        let view = receipt.body;
        assert.equal(view.evidence, 'controlled');
        report.localOnlyCaptureAuthorized = true;
        run.admission = { loopback: base.origin, sourceId: source.id, synthetic: source.synthetic, recording: source.recording,
          nativeReceiptSha256: sha(receiptBytes), sourceIdentity: nativeReceipt.source_identity,
          manifestSha256: nativeReceipt.manifest_sha256, evidence: view.evidence,
          emptyRegistryBeforeBind: true, cut: frame.replay.cursor.delivery_index };
        assert.equal(await bench().getAttribute('data-bundle'), view.bundle ?? '');
        run.receipts.push({ sequence: receipt.sequence, sha256: receipt.sha256, query: Object.fromEntries(new URL(receipt.url).searchParams),
          applied: { bundle: view.bundle, basis: view.basis, resolution: view.resolution, start_ns: view.start_ns,
            valid_ns: view.valid_ns, known_ns: view.known_ns, published_ns: view.published_ns, generation: view.generation },
          lanes: view.lanes.map(lane => ({ id: lane.id, status: lane.status, unit: lane.unit, source: lane.source,
            total: lane.total, omitted: lane.omitted, rows: lane.rows.length, tiles: lane.tiles?.length ?? 0,
            keys: lane.rows.map(row => row.key), method: lane.formula })) });
        // Bootstrap is controlled, but only the explicit UI-applied publication
        // and finite observed-time window are eligible for matched screenshots.
        assert(view.published_ns && view.bundle, 'Published bundle and fixed local publication instant required');
        const fixedQuery = { basis: 'observed', resolution: 'minute', limit: '60', offset: '0',
          bundle: view.bundle, start_ns: '1735691040000000000', valid_ns: '1735691400000000000',
          known_ns: view.published_ns };
        const controls = bench().locator('.intelligence-time-controls');
        if (await controls.getAttribute('open') === null) await controls.locator(':scope > summary').click();
        await bench().getByRole('combobox', { name: 'Time basis', exact: true }).selectOption(fixedQuery.basis);
        for (const [name, value] of [['Valid start · UTC ns', fixedQuery.start_ns],
          ['Valid end · UTC ns', fixedQuery.valid_ns], ['Known cutoff · UTC ns', fixedQuery.known_ns],
          ['Bundle SHA-256', fixedQuery.bundle]]) await bench().getByLabel(name, { exact: true }).fill(value);
        const pinnedCursor = transport.cursor();
        await bench().getByRole('button', { name: 'Apply view', exact: true }).click();
        await controls.locator(':scope > summary').click();
        await expect(bench()).toHaveAttribute('aria-busy', 'false');
        await expect.poll(async () => {
          receipt = transport.receiptAfter(pinnedCursor, await bench().getAttribute('data-generation'), fixedQuery);
          return Boolean(receipt);
        }).toBe(true);
        view = receipt.body;
        assert.equal(view.evidence, 'controlled');
        assert.equal(view.bundle, fixedQuery.bundle);
        assert.equal(view.known_ns, fixedQuery.known_ns);
        run.receipts.push({ sequence: receipt.sequence, sha256: receipt.sha256,
          query: Object.fromEntries(new URL(receipt.url).searchParams),
          applied: { bundle: view.bundle, basis: view.basis, resolution: view.resolution, start_ns: view.start_ns,
            valid_ns: view.valid_ns, known_ns: view.known_ns, published_ns: view.published_ns, generation: view.generation },
          lanes: view.lanes.map(item => ({ id: item.id, status: item.status, unit: item.unit, source: item.source,
            total: item.total, omitted: item.omitted, rows: item.rows.length, tiles: item.tiles?.length ?? 0,
            keys: item.rows.map(row => row.key), method: item.formula })) });
        run.admission.appliedQuery = fixedQuery;
        if (film) {
          video = await startAuthorizedFilm(context, page, output, viewport,
            () => run.native.preSeekIdentity?.sourceIdentity === nativeReceipt.source_identity
              && view.evidence === 'controlled' && !transport.deniedEvidence && !run.failures.length, require);
          chapterClock = video.origin;
        }
        const lane = id => { const item = view.lanes.find(candidate => candidate.id === id); assert(item); return item; };
        const inspectButton = key => bench().getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${key}`, exact: true });
        const chooseRow = async (id, row) => {
          assert(lane(id).rows.some(candidate => candidate.key === row.key));
          await inspectButton(row.key).click();
          await expect(bench().getByTestId('intelligence-selected')).toContainText(row.key);
        };
        const repeat = film || viewportName !== 'desktop' ? 0 : 4;
        await bench().getByTestId('intelligence-lane-cohort').click();
        const cohort = lane('cohort');
        const rowKind = cohort.columns.indexOf('Row kind'), quoteColumn = cohort.columns.indexOf('Quote');
        assert(rowKind >= 0 && quoteColumn >= 0, 'Native cohort row and quote columns required');
        const usdtCells = cohort.rows.filter(row => row.values[rowKind] === 'market cell' && row.values[quoteColumn] === 'USDT');
        assert.equal(usdtCells.length, 34, 'Expected 34 actually published primary USDT market cells at the pinned 30-minute cut');
        const cohortRow = usdtCells[0];
        assert(cohortRow, 'Published projected cohort market cell required');
        await chooseRow('cohort', cohortRow);
        const cohortSurface = surface();
        const metric = bench().getByRole('combobox', { name: 'Positioning metric', exact: true });
        await metric.selectOption('Gross');
        await cohortSurface.getByRole('button', { name: 'Perspective view', exact: true }).click();
        await expect(cohortSurface).toHaveAttribute('data-mode', 'perspective');
        await expect(cohortSurface).toHaveAttribute('data-status', 'ready');
        await cohortSurface.getByTestId('projection-canvas').scrollIntoViewIfNeeded();
        const hardwareCanvas = cohortSurface.getByTestId('projection-canvas');
        await expect.poll(async () => Number(await cohortSurface.getAttribute('data-draw-count'))).toBeGreaterThan(0);
        run.gpu = await hardwareCanvas.evaluate(canvas => {
          const gl = canvas.getContext('webgl2'), debug = gl?.getExtension('WEBGL_debug_renderer_info');
          const renderer = debug ? gl.getParameter(debug.UNMASKED_RENDERER_WEBGL) : null;
          return { renderer, hardwareReported: typeof renderer === 'string' && !/swiftshader|llvmpipe|softpipe|software/i.test(renderer)
            && /angle metal|intel|nvidia|radeon|apple/i.test(renderer), cssWidth: canvas.clientWidth, cssHeight: canvas.clientHeight,
            backingWidth: canvas.width, backingHeight: canvas.height };
        });
        await shot('cohort-3d', cohortSurface.getByTestId('projection-canvas'), { lane: 'cohort', key: cohortRow.key, row: cohortRow,
          unit: cohort.unit, metric: 'Gross', applied: run.receipts.at(-1).applied });
        if (film) await showOrbit(cohortSurface.getByTestId('projection-canvas'), cohortSurface);
        for (let index = 0; index < repeat; index++) {
          warming = index === 0;
          const canvas = cohortSurface.getByTestId('projection-canvas');
          const box = await pointerField(canvas);
          const camera = await cohortSurface.getAttribute('data-camera');
          await gesture('cohort:pointer-orbit', async () => {
            await page.mouse.move(box.x + box.width * .5, box.y + box.height * .5);
            await page.mouse.down();
            await page.mouse.move(box.x + box.width * .65, box.y + box.height * .6, { steps: 4 });
            await page.mouse.up();
          }, () => expect(cohortSurface).not.toHaveAttribute('data-camera', camera));
          await gesture('cohort:keyboard-reset', () => canvas.press('Home'),
            () => expect(cohortSurface).toHaveAttribute('data-camera', camera));
          await gesture('cohort:metric', () => metric.press('n'), async () => {
            await expect(metric).toHaveValue('Net');
            await expect(cohortSurface).toHaveAttribute('data-selected', cohortRow.key);
          });
          // A new typeahead sequence: Home does not commit a native select choice on macOS.
          await cohortSurface.getByRole('button', { name: 'Reset camera', exact: true }).focus();
          await gesture('cohort:metric-restore', () => metric.press('g'), async () => {
            await expect(metric).toHaveValue('Gross');
            await expect(cohortSurface).toHaveAttribute('data-selected', cohortRow.key);
          });
          const cohortRows = await cohortSurface.getByRole('combobox', { name: 'Exact row', exact: true }).locator('option')
            .evaluateAll(nodes => nodes.map(node => node.value).filter(Boolean));
          const rowIndex = cohortRows.indexOf(cohortRow.key);
          assert(rowIndex >= 0 && cohortRows.length >= 2);
          const forward = rowIndex + 1 < cohortRows.length;
          const otherCohort = cohortRows[forward ? rowIndex + 1 : rowIndex - 1];
          assert(cohort.rows.some(row => row.key === otherCohort));
          await gesture('cohort:row-pick', () => inspectButton(otherCohort).click(),
            () => expect(cohortSurface).toHaveAttribute('data-selected', otherCohort));
          await gesture('cohort:row-restore', () => inspectButton(cohortRow.key).click(),
            () => expect(cohortSurface).toHaveAttribute('data-selected', cohortRow.key));
          await gesture('cohort:plan', () => cohortSurface.getByRole('button', { name: 'Plan view', exact: true }).click(),
            () => expect(cohortSurface).toHaveAttribute('data-mode', 'plan'));
          await gesture('cohort:perspective', () => cohortSurface.getByRole('button', { name: 'Perspective view', exact: true }).click(),
            () => expect(cohortSurface).toHaveAttribute('data-mode', 'perspective'));
        }
        warming = false;
        await cohortSurface.getByRole('button', { name: 'Plan view', exact: true }).click();
        await shot('cohort-matrix', cohortSurface.getByRole('region', { name: 'Exact categorical positioning matrix' }), { lane: 'cohort', key: cohortRow.key, row: cohortRow,
          unit: cohort.unit, metric: 'Gross', publishedCells: cohort.rows.filter(row => row.values[cohort.columns.indexOf('Row kind')] === 'market cell').length,
          applied: run.receipts[1].applied });
        await bench().getByTestId('intelligence-lane-zones').click();
        const risk = lane('zones');
        const riskRow = risk.rows.find(row => risk.tiles?.some(tile => tile.key === row.key));
        assert(riskRow, 'Published risk time/price row required');
        await chooseRow('zones', riskRow);
        await surface().getByRole('button', { name: 'Plan view', exact: true }).click();
        const alternative = bench().getByRole('combobox', { name: 'Separate view', exact: true });
        const alternativeId = await alternative.inputValue();
        await expect(bench().getByRole('region', { name: 'Native time / price cross section' })).toBeVisible();
        const riskField = () => surface().locator('.intelligence-plot-histogram .intelligence-plot-svg').filter({ visible: true });
        await shot('risk-plan', riskField(), { lane: 'zones', key: riskRow.key, row: riskRow,
          unit: risk.unit, method: risk.formula, alternative: alternativeId, tiles: risk.tiles.length,
          applied: run.receipts[1].applied });
        for (let index = 0; index < repeat; index++) {
          warming = index === 0;
          const series = risk.tiles.find(tile => tile.key === riskRow.key).series;
          const other = risk.tiles.find(tile => tile.series !== series);
          assert(other, 'Two distinct scenario/side fields must be present on the measured page');
          await gesture('risk:alternative', () => inspectButton(other.key).click(), async () => {
            await expect(alternative).not.toHaveValue(alternativeId);
            await expect(surface()).toHaveAttribute('data-selected', other.key);
          });
          await gesture('risk:alternative-restore', () => inspectButton(riskRow.key).click(),
            () => expect(alternative).toHaveValue(alternativeId));
          const riskRows = await surface().getByRole('combobox', { name: 'Exact row', exact: true }).locator('option')
            .evaluateAll(nodes => nodes.map(node => node.value).filter(Boolean));
          const rowIndex = riskRows.indexOf(riskRow.key);
          assert(rowIndex >= 0 && riskRows.length >= 2, 'At least two rows in one risk alternative required');
          const next = rowIndex + 1 < riskRows.length;
          const otherRisk = riskRows[next ? rowIndex + 1 : rowIndex - 1];
          assert(risk.rows.some(row => row.key === otherRisk));
          await gesture('risk:row-pick', () => inspectButton(otherRisk).click(),
            () => expect(surface()).toHaveAttribute('data-selected', otherRisk));
          await gesture('risk:row-restore', () => inspectButton(riskRow.key).click(),
            () => expect(surface()).toHaveAttribute('data-selected', riskRow.key));
          await gesture('risk:perspective', () => surface().getByRole('button', { name: 'Perspective view', exact: true }).click(),
            () => expect(surface()).toHaveAttribute('data-mode', 'perspective'));
          await gesture('risk:plan', () => surface().getByRole('button', { name: 'Plan view', exact: true }).click(),
            () => expect(surface()).toHaveAttribute('data-mode', 'plan'));
        }
        warming = false;
        // Only a build with a genuine page-size control can show the full
        // 240-row density. This is explicitly unpaired with frozen PR9.
        const rowsPerPage = bench().getByRole('combobox', { name: 'Rows per page', exact: true });
        if (viewportName === 'desktop' && await rowsPerPage.count()) {
          const options = await rowsPerPage.locator('option').evaluateAll(nodes => nodes.map(node => node.value));
          assert(options.includes('60') && options.includes('240'), 'Bounded density control required');
          if (await controls.getAttribute('open') === null) await controls.locator(':scope > summary').click();
          await rowsPerPage.selectOption('240');
          const denseQuery = { ...fixedQuery, start_ns: '1735689600000000000',
            valid_ns: '1735690200000000000', limit: '240' };
          await bench().getByLabel('Valid start · UTC ns', { exact: true }).fill(denseQuery.start_ns);
          await bench().getByLabel('Valid end · UTC ns', { exact: true }).fill(denseQuery.valid_ns);
          const denseCursor = transport.cursor();
          await bench().getByRole('button', { name: 'Apply view', exact: true }).click();
          await expect(bench()).toHaveAttribute('aria-busy', 'false');
          let denseReceipt;
          await expect.poll(async () => {
            denseReceipt = transport.receiptAfter(denseCursor, await bench().getAttribute('data-generation'), denseQuery);
            return Boolean(denseReceipt);
          }).toBe(true);
          assert.equal(denseReceipt.body.evidence, 'controlled');
          view = denseReceipt.body;
          const denseRisk = denseReceipt.body.lanes.find(item => item.id === 'zones');
          assert(denseRisk && denseRisk.rows.length > risk.rows.length, 'Dense scene needs more published exact rows');
          const denseRow = denseRisk.rows.find(row => denseRisk.tiles.some(tile => tile.key === row.key));
          assert(denseRow);
          await chooseRow('zones', denseRow);
          await surface().getByRole('button', { name: 'Plan view', exact: true }).click();
          await shot('dense-risk', riskField(), { lane: 'zones', key: denseRow.key, row: denseRow,
            unit: denseRisk.unit, alternative: await alternative.inputValue(), tiles: denseRisk.tiles.length,
            total: denseRisk.total, omitted: denseRisk.omitted, query: denseQuery },
          { comparable: false, reason: 'Candidate-only 240-row UI view; no frozen PR9 counterpart' });
          run.supplemental = run.scenes.at(-1);
          run.supplementalReceipt = { sha256: denseReceipt.sha256, query: denseQuery,
            rows: denseRisk.rows.length, tiles: denseRisk.tiles.length, status: denseRisk.status };
          await rowsPerPage.selectOption('60');
          await bench().getByLabel('Valid start · UTC ns', { exact: true }).fill(fixedQuery.start_ns);
          await bench().getByLabel('Valid end · UTC ns', { exact: true }).fill(fixedQuery.valid_ns);
          const restoreCursor = transport.cursor();
          await bench().getByRole('button', { name: 'Apply view', exact: true }).click();
          await expect(bench()).toHaveAttribute('aria-busy', 'false');
          let restored;
          await expect.poll(async () => {
            restored = transport.receiptAfter(restoreCursor, await bench().getAttribute('data-generation'), fixedQuery);
            return Boolean(restored);
          }).toBe(true);
          view = restored.body;
          assert.equal(view.evidence, 'controlled');
        }
        // Flow deliberately uses a separate paired, explicitly pinned window
        // containing the authored minute-12 gap; no cut is inferred from pixels.
        const flowQuery = { ...fixedQuery, start_ns: '1735690200000000000', valid_ns: '1735690440000000000' };
        if (await controls.getAttribute('open') === null) await controls.locator(':scope > summary').click();
        await bench().getByLabel('Valid start · UTC ns', { exact: true }).fill(flowQuery.start_ns);
        await bench().getByLabel('Valid end · UTC ns', { exact: true }).fill(flowQuery.valid_ns);
        const flowReadCursor = transport.cursor();
        await bench().getByRole('button', { name: 'Apply view', exact: true }).click();
        await controls.locator(':scope > summary').click();
        await expect(bench()).toHaveAttribute('aria-busy', 'false');
        let flowReceipt;
        await expect.poll(async () => {
          flowReceipt = transport.receiptAfter(flowReadCursor, await bench().getAttribute('data-generation'), flowQuery);
          return Boolean(flowReceipt);
        }).toBe(true);
        view = flowReceipt.body;
        assert.equal(view.evidence, 'controlled');
        run.receipts.push({ sequence: flowReceipt.sequence, sha256: flowReceipt.sha256,
          query: Object.fromEntries(new URL(flowReceipt.url).searchParams),
          applied: { bundle: view.bundle, basis: view.basis, resolution: view.resolution, start_ns: view.start_ns,
            valid_ns: view.valid_ns, known_ns: view.known_ns, published_ns: view.published_ns, generation: view.generation },
          lanes: view.lanes.map(item => ({ id: item.id, status: item.status, unit: item.unit, source: item.source,
            total: item.total, omitted: item.omitted, rows: item.rows.length, tiles: item.tiles?.length ?? 0,
            keys: item.rows.map(row => row.key), method: item.formula })) });
        await bench().getByTestId('intelligence-lane-flow').click();
        const flow = lane('flow');
        const cursor = bench().getByRole('combobox', { name: 'Time cursor · exact row', exact: true });
        const flowKeys = (await cursor.locator('option').evaluateAll(nodes => nodes.filter(node => !node.disabled && node.value)
          .map(node => node.value))).filter(key => flow.rows.some(row => row.key === key));
        assert(flowKeys.length >= 2, 'At least two exact synchronized flow cursor rows required');
        await cursor.selectOption(flowKeys[0]);
        await expect(bench().getByTestId('flow-slice')).toBeVisible();
        const visibleFlowPanels = bench().getByTestId('intelligence-plot').locator('.intelligence-plot-flow').filter({ visible: true });
        const flowIdentity = { lane: 'flow', key: flowKeys[0], row: flow.rows.find(row => row.key === flowKeys[0]),
          unit: flow.unit, method: flow.formula, applied: run.receipts.at(-1).applied,
          synchronizedKeys: await bench().getByTestId('flow-slice').locator('[data-flow-key]')
            .evaluateAll(nodes => nodes.map(node => node.getAttribute('data-flow-key'))) };
        assert(await visibleFlowPanels.count() >= 2, 'Two independently published venue strips required');
        await shot('flow-synchronized', visibleFlowPanels.nth(1), flowIdentity);
        await shot('flow-ledger', bench().getByTestId('flow-slice').locator('table'), flowIdentity);
        run.flowDetail = run.scenes.pop();
        for (let index = 0; index < repeat; index++) {
          warming = index === 0;
          const key = index % 2 ? flowKeys[0] : (flow.rows.find(row => row.status !== 'full' && row.key !== flowKeys[0])?.key ?? flowKeys[1]);
          await gesture('flow:cursor', () => inspectButton(key).click(), () => expect(cursor).toHaveValue(key));
        }
        warming = false;
        await task('Market');
        await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Executed', exact: true }).click();
        await page.getByRole('combobox', { name: 'Side evidence', exact: true }).selectOption('native');
        const pane = page.getByTestId('chart-pane-heatmap');
        await pane.getByRole('combobox', { name: 'Chart mode', exact: true }).selectOption('heatmap');
        await expect(pane.getByTestId('liquidity-landscape-open')).toBeEnabled();
        if (await pane.getByTestId('view-freeze').getAttribute('aria-pressed') !== 'true') await pane.getByTestId('view-freeze').click();
        await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
        const bucketPicker = pane.getByRole('combobox', { name: 'Time bucket', exact: true });
        const bucket = await bucketPicker.inputValue() === '5000000000' ? '10000000000' : '5000000000';
        const gridResponse = page.waitForResponse(response => {
          if (new URL(response.url()).pathname !== '/api/v1/visualization' || response.request().method() !== 'POST') return false;
          const request = response.request().postDataJSON();
          return request.session_id === owner && request.generation === frame.generation
            && request.bucket_ns === bucket && !Object.hasOwn(request, 'after_column');
        });
        await bucketPicker.selectOption(bucket);
        const nativeResponse = await gridResponse;
        assert(nativeResponse.ok());
        const grid = await nativeResponse.json();
        assert(grid.replace && grid.instrument_id === instrumentId && grid.generation === frame.generation && grid.bucket_ns === bucket);
        assert.equal(grid.time_axis.source_identity, nativeReceipt.source_identity,
          'Rendered native source identity must match the private manifest receipt');
        await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-view-id', grid.view_id);
        await pane.getByTestId('liquidity-landscape-open').click();
        const landscape = page.getByTestId('liquidity-landscape');
        await expect(landscape).toHaveAttribute('data-view-id', grid.view_id);
        const scene = landscape.getByTestId('liquidity-landscape-scene');
        const timePicker = landscape.getByRole('combobox', { name: 'Time slice', exact: true });
        const pricePicker = landscape.getByRole('combobox', { name: 'Price slice', exact: true });
        await landscape.getByRole('combobox', { name: 'Liquidity side', exact: true }).selectOption('bid');
        // Select an actual eligible, measured native bid from the finite admitted
        // slice. No geometry-based price, interpolated instant or fabricated row.
        const times = await timePicker.locator('option').evaluateAll(nodes => nodes.map(node => ({ value: node.value, text: node.textContent })));
        const prices = await pricePicker.locator('option').evaluateAll(nodes => nodes.map(node => ({ value: node.value, text: node.textContent })));
        const ranges = entries => entries.map(entry => {
          const match = /(?:Columns|Rows) (\d+)–(\d+) of (\d+)/.exec(entry.text);
          assert(match); return { value: entry.value, first: Number(match[1]) - 1, end: Number(match[2]), total: Number(match[3]) };
        });
        const timeRanges = ranges(times), priceRanges = ranges(prices);
        const visibleColumns = grid.columns.filter(column => BigInt(column.time_ns) < BigInt(grid.end_ns)
          && BigInt(column.end_ns) > BigInt(grid.start_ns)).slice(-timeRanges[0].total);
        const admittedEnd = BigInt(grid.now_ns) < BigInt(grid.end_ns) ? BigInt(grid.now_ns) : BigInt(grid.end_ns);
        const admittedStart = grid.retained_start_ns !== null && BigInt(grid.retained_start_ns) > BigInt(grid.start_ns)
          ? BigInt(grid.retained_start_ns) : BigInt(grid.start_ns);
        // Prefer the latest complete sequential slice, rather than the short
        // trailing page. Selection uses this historical sample's own book touch.
        const width = Math.max(...timeRanges.map(range => range.end - range.first));
        const selectedTime = timeRanges.findLast(range => range.end - range.first === width);
        const decimal = value => {
          assert(typeof value === 'string' && value.length <= 64);
          const match = /^(\d+)(?:\.(\d+))?$/.exec(value);
          assert(match, 'Exact nonnegative native price required');
          return { digits: `${match[1]}${match[2] ?? ''}`, scale: (match[2] ?? '').length };
        };
        const parsed = grid.prices.map(decimal);
        let target;
        for (let ci = selectedTime.end - 1; ci >= selectedTime.first && !target; ci--) {
          const column = visibleColumns[ci];
          if (!column?.eligible || !column.asof || column.asof.clock_id !== grid.clock_id || !column.segment_id
            || column.best_bid == null || BigInt(column.time_ns) < admittedStart || BigInt(column.time_ns) > admittedEnd
            || BigInt(column.end_ns) < BigInt(column.time_ns) || BigInt(column.asof.receive_mono_ns) > BigInt(column.time_ns)) continue;
          const touch = decimal(column.best_bid), scale = Math.max(touch.scale, ...parsed.map(item => item.scale));
          const units = item => BigInt(item.digits) * 10n ** BigInt(scale - item.scale);
          const touchUnits = units(touch);
          let distance;
          for (const price of priceRanges) for (let row = price.first; row < price.end; row++) {
            if (!/[1-9]/.test(column.cells[row]?.[0] ?? '')) continue;
            const delta = units(parsed[row]) - touchUnits, absolute = delta < 0n ? -delta : delta;
            if (distance === undefined || absolute < distance) {
              distance = absolute; target = { column, row, time: selectedTime, price };
            }
          }
        }
        assert(target?.time && target.price, 'Newest eligible native bid nearest the owned touch required');
        await timePicker.selectOption(target.time.value);
        await pricePicker.selectOption(target.price.value);
        const cell = landscape.getByRole('button', { name: `Select cell ${target.column.id} / ${grid.prices[target.row]}`, exact: true });
        for (let index = 0; index < 8 && await cell.count() === 0; index++)
          await landscape.getByRole('button', { name: 'Next exact rows', exact: true }).click();
        await expect(cell).toBeVisible();
        await cell.click();
        const selection = landscape.getByTestId('liquidity-landscape-selection');
        await expect(selection).toHaveAttribute('data-column-id', target.column.id);
        await expect(selection).toHaveAttribute('data-price', grid.prices[target.row]);
        const nativeIdentity = { viewId: grid.view_id, gridId: grid.grid_id, generation: grid.generation, instrumentId: grid.instrument_id,
          clockId: grid.clock_id, sourceIdentity: grid.time_axis.source_identity, bucketNs: bucket,
          columnId: target.column.id, timeNs: target.column.time_ns, segmentId: target.column.segment_id,
          liquidityHash: target.column.liquidity_hash, asof: target.column.asof, price: grid.prices[target.row],
          priceStep: grid.price_step, quantityUnit: grid.quantity_unit, bid: target.column.cells[target.row][0],
          ask: target.column.cells[target.row][1], nativeTouch: target.column.best_bid, selectionRule: 'latest complete sequential slice; latest eligible bid nearest the same historical sample touch',
          side: 'bid', timeSlice: target.time.value, priceSlice: target.price.value };
        run.native.grid = nativeIdentity;
        await scene.scrollIntoViewIfNeeded();
        await landscape.getByRole('button', { name: 'Perspective view', exact: true }).click();
        await expect(landscape.getByTestId('projection-canvas')).toBeVisible();
        const nativeSurface = scene.getByTestId('projection-surface');
        const nativeKey = await nativeSurface.getAttribute('data-selected');
        assert(nativeKey, 'Selected exact native cell key required');
        nativeIdentity.key = nativeKey;
        await shot('native-landscape', nativeSurface.getByTestId('projection-canvas'), nativeIdentity);
        if (film) await showOrbit(nativeSurface.getByTestId('projection-canvas'), nativeSurface);
        const nativeRows = await nativeSurface.getByRole('combobox', { name: 'Exact row', exact: true })
          .locator('option').evaluateAll(nodes => nodes.map(node => node.value).filter(Boolean));
        const nativeIndex = nativeRows.indexOf(nativeKey);
        assert(nativeIndex >= 0 && nativeRows.length >= 2, 'Native scene needs two actual projected cell selections');
        const nativeForward = nativeIndex + 1 < nativeRows.length;
        const otherNative = nativeRows[nativeForward ? nativeIndex + 1 : nativeIndex - 1];
        const steadyHeapBefore = repeat ? await heap() : null;
        for (let index = 0; index < repeat; index++) {
          warming = index === 0;
          const canvas = landscape.getByTestId('projection-canvas');
          const box = await pointerField(canvas);
          const camera = await scene.getByTestId('projection-surface').getAttribute('data-camera');
          await gesture('native:pointer-orbit', async () => {
            await page.mouse.move(box.x + box.width * .5, box.y + box.height * .5);
            await page.mouse.down();
            await page.mouse.move(box.x + box.width * .65, box.y + box.height * .6, { steps: 4 });
            await page.mouse.up();
          }, () => expect(scene.getByTestId('projection-surface')).not.toHaveAttribute('data-camera', camera));
          await gesture('native:keyboard-reset', () => canvas.press('Home'),
            () => expect(scene.getByTestId('projection-surface')).toHaveAttribute('data-camera', camera));
          // Opaque-key selection through the actual native dropdown. No trusted
          // latency is attributed when the browser reports an untrusted change.
          await gesture('native:row-pick', () => nativeSurface.getByRole('combobox', { name: 'Exact row', exact: true })
            .selectOption(otherNative), () => expect(nativeSurface).toHaveAttribute('data-selected', otherNative));
          await gesture('native:row-restore', () => nativeSurface.getByRole('combobox', { name: 'Exact row', exact: true })
            .selectOption(nativeKey), () => expect(nativeSurface).toHaveAttribute('data-selected', nativeKey));
          await gesture('native:plan', () => landscape.getByRole('button', { name: 'Plan view', exact: true }).click(),
            () => expect(scene.getByTestId('projection-surface')).toHaveAttribute('data-mode', 'plan'));
          await gesture('native:perspective', () => landscape.getByRole('button', { name: 'Perspective view', exact: true }).click(),
            () => expect(scene.getByTestId('projection-surface')).toHaveAttribute('data-mode', 'perspective'));
        }
        const steadyHeapAfter = repeat ? await heap() : null;
        if (repeat) {
          const retained = async () => {
            const session = await context.newCDPSession(page);
            try {
              await session.send('HeapProfiler.collectGarbage');
              return { heap: await session.send('Runtime.getHeapUsage'), dom: await session.send('Memory.getDOMCounters') };
            } finally { await session.detach(); }
          };
          const reads = transport.cursor(), start = await retained();
          for (let cycle = 0; cycle < 3; cycle++) {
            await nativeSurface.getByRole('button', { name: 'Plan view', exact: true }).click();
            await expect(nativeSurface.getByTestId('projection-canvas')).toHaveCount(0);
            await nativeSurface.getByRole('button', { name: 'Perspective view', exact: true }).click();
            await pointerField(nativeSurface.getByTestId('projection-canvas'));
            await expect.poll(async () => Number(await nativeSurface.getAttribute('data-draw-count'))).toBeGreaterThan(0);
            await expect(nativeSurface).toHaveAttribute('data-selected', nativeKey);
          }
          const end = await retained();
          assert.equal(transport.cursor(), reads, 'Rendering cycles must not fetch a new intelligence cut');
          run.retention = { cycles: 3, start, end, usedDeltaBytes: end.heap.usedSize - start.heap.usedSize,
            nodeDelta: end.dom.nodes - start.dom.nodes, listenerDelta: end.dom.jsEventListeners - start.dom.jsEventListeners };
        }
        warming = false;
        await landscape.getByRole('button', { name: 'Plan view', exact: true }).click();
        await shot('native-plan', scene.locator('.liquidity-raster-scroll, .projection-plan-scroll').filter({ visible: true }).first(), nativeIdentity);
        const after = await read(`sessions/${owner}`);
        assert.deepEqual({ source: after.source, selection: after.selection, cursor: after.replay.cursor, generation: after.generation },
          { source: frame.source, selection: frame.selection, cursor: frame.replay.cursor, generation: frame.generation },
        'Inspection must not mutate native owner or cut');
        const grouped = new Map();
        for (const action of run.actions) if (!action.warmup) {
          if (!grouped.has(action.name)) grouped.set(action.name, []);
          grouped.get(action.name).push(action);
        }
        run.groups = Object.fromEntries([...grouped].map(([name, actions]) => [name, {
          eventToFrameMs: summary(actions.map(action => action.eventToFrameMs)),
          firstRafMs: summary(actions.map(action => action.firstRafMs)),
          secondRafMs: summary(actions.map(action => action.secondRafMs)),
          cpuDrawMs: summary(actions.flatMap(action => action.frames.map(item => item.cpuDrawMs))),
          taskDurationS: summary(actions.map(action => action.metricDelta.TaskDuration)),
          layoutDurationS: summary(actions.map(action => action.metricDelta.LayoutDuration)),
          longTaskMs: summary(actions.flatMap(action => action.longTasks.map(item => item.durationMs))),
          networkReads: actions.map(action => action.networkReads.length) }]));
        run.steady = { heapBefore: steadyHeapBefore, heapAfter: steadyHeapAfter,
          usedDeltaBytes: steadyHeapBefore && steadyHeapAfter ? steadyHeapAfter.usedSize - steadyHeapBefore.usedSize : null,
          note: repeat ? 'Unforced same native perspective scene around one warmup and three measured cycles; not a leak or GPU residency claim.'
            : 'Mobile and film are capture-only, not performance baselines.',
          cdp: await (async () => { const cdp = await context.newCDPSession(page);
            try { await cdp.send('Performance.enable'); return cdpMetric(cdp); } finally { await cdp.detach(); } })(),
          probe: await page.evaluate(() => ({ frames: window.__pr91Probe.frames.length,
            inputs: window.__pr91Probe.inputs.length, dropped: window.__pr91Probe.dropped,
            resources: performance.getEntriesByType('resource').length })) };
        await drain();
        run.buildAssets.sort((a, b) => `${a.kind}:${a.path}`.localeCompare(`${b.kind}:${b.path}`));
        assert(run.buildAssets.some(item => item.kind === 'document') && run.buildAssets.some(item => item.kind === 'script'),
          'Actual served HTML and entry JS required for production fingerprint');
        run.buildFingerprint = sha(Buffer.from(JSON.stringify(run.buildAssets)));
        assert.equal(run.failures.length, 0, JSON.stringify(run.failures));
        run.status = 'passed';
      } catch (error) {
        run.status = 'failed'; fail(error);
        run.failure = { stage, stack: error?.stack ?? String(error), bootstrap: run.bootstrap ?? null,
          diagnostics: transport?.diagnostics ?? [] };
        throw error;
      } finally {
        closing = true;
        if (video) await video.stop().catch(fail);
        await page?.close().catch(fail);
        await drain();
        for (const id of owners) {
          try {
            const response = await context.request.delete(`${base.origin}/api/v1/sessions/${id}`, { maxRedirects: 0, timeout: 8000 });
            assert(response.ok() || response.status() === 404, 'Owned session cleanup failed');
            report.cleanup.push({ viewport: viewportName, session: id, closed: true });
          } catch (error) { fail(error); }
        }
        if (video) await video.finish(run.status === 'passed' && !transport.deniedEvidence && !run.failures.length).catch(fail);
        if (video && run.status === 'passed' && !transport.deniedEvidence && !run.failures.length) {
          await writeFile(join(output, 'walk-chapters.json'), `${JSON.stringify({ schema: 'pr91-private-walk.v1',
            chapters: run.scenes.map(scene => ({ title: scene.name, seconds: scene.chapterSeconds, screenshot: scene.file })) }, null, 2)}\n`, { mode: 0o600 });
        }
        await context.close();
      }
    }
    assert(report.runs.every(run => run.status === 'passed' && run.failures.length === 0 || film && run.viewport === 'mobile'),
      'Incomplete collection or owned cleanup failure');
    report.status = 'passed';
  } catch (error) {
    report.status = 'failed';
    report.failures.push(error?.stack ?? String(error));
    throw error;
  } finally {
    clearTimeout(deadline);
    await browser?.close().catch(error => report.failures.push(`Browser cleanup: ${String(error)}`));
    if (report.failures.length) report.status = 'failed';
    await save();
  }
  return report;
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
  try { await collect(options); }
  catch { process.stderr.write('PR91 collection failed; inspect the private output if it was created.\n'); process.exitCode = 1; }
}
