import { expect, test as base, type Browser, type BrowserContext, type Page } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';
import { chmod, mkdtemp, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Frame, VisualGrid } from '../src/api';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';
import type { IntelligenceView, Lane, Row } from '../src/intelligence-client';

// Real isolated production runtime, native generated recording, controlled PR9
// catalog and served production assets. No fixture DTOs, fulfilled routes, live
// feeds, paper actions or storage/app-state seeding. All runtime artifacts private.
const root = fileURLToPath(new URL('../../', import.meta.url));
const python = process.env.PR9_PYTHON ? [process.env.PR9_PYTHON]
  : process.env.UV_PROJECT_ENVIRONMENT ? [join(process.env.UV_PROJECT_ENVIRONMENT, 'bin/python')]
    : ['uv', 'run', '--locked', '--offline', '--no-sync', 'python'];
const program = `
import json, os, socket, subprocess, sys
from pathlib import Path
import uvicorn
from src.workstation.api import create_app
from src.workstation.runtime import TerminalRuntime
parent = Path(sys.argv[1])
print('PR9_STAGE catalog', flush=True)
subprocess.run([sys.executable, '-m', 'tools.pr9_population', '--root', str(parent / 'catalog')],
               stdout=subprocess.DEVNULL, check=True)
print('PR9_STAGE recording', flush=True)
subprocess.run([sys.executable, 'tools/pr3_native_population.py', str(parent / 'recording')],
               stdout=subprocess.DEVNULL, check=True)
capture = parent / 'recording' / 'pr3-native-population-v1'
print('PR9_STAGE inspect', flush=True)
with (parent / 'inspect.json').open('x') as receipt:
    subprocess.run([sys.executable, '-m', 'src.workstation.cli', 'inspect',
                    str(capture), '--limit', '1'], stdout=receipt, check=True)
print('PR9_STAGE runtime', flush=True)
os.environ['LOB_INTELLIGENCE_ROOT'] = str(parent / 'catalog')
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
sock.listen(128)
origin = 'http://127.0.0.1:' + str(sock.getsockname()[1])
runtime = TerminalRuntime(enable_live=False, captures=(capture,), state_dir=parent / 'state')
app = create_app(runtime, allowed_origins=(origin,))
print('PR9_READY ' + json.dumps({'origin': origin}), flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning', timeout_graceful_shutdown=5)).run(sockets=[sock])
`;

type Server = { origin: string; directory: string };
async function stop(child: ChildProcess) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  const { promise, resolve, reject } = Promise.withResolvers<void>();
  const timer = setTimeout(() => { child.kill('SIGKILL'); reject(new Error('Owned server did not stop within ten seconds')); }, 10000);
  child.once('exit', () => { clearTimeout(timer); resolve(); });
  child.kill('SIGTERM');
  await promise;
}
// The seven read-only journeys share one verified corpus and isolated runtime.
// Each document must still acquire and retire an independent native owner.
const test = base.extend<object, { isolated: Server }>({
  isolated: [async ({ playwright }, use) => {
    const directory = await realpath(await mkdtemp(join(tmpdir(), 'pr9-browser-')));
    await chmod(directory, 0o700);
    const child = spawn(python[0]!, [...python.slice(1), '-c', program, directory], {
      cwd: root, env: process.env, stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stderr = '';
    let ready = false;
    child.stderr!.on('data', bytes => { stderr = (stderr + String(bytes)).slice(-32768); });
    try {
      const startup = Promise.withResolvers<{ origin: string }>();
      let stdout = '';
      const timer = setTimeout(() => startup.reject(new Error('Private PR9 server startup exceeded 45 seconds')), 45000);
      child.once('error', error => { clearTimeout(timer); startup.reject(error); });
      child.once('close', (code, signal) => {
        clearTimeout(timer);
        const stage = stdout.match(/PR9_STAGE (catalog|recording|inspect|runtime)\n/g)?.at(-1)?.trim() ?? 'before first stage';
        startup.reject(new Error(`Private PR9 server exited during startup: ${stage}; ${signal ?? code}. Original stderr retained in its private fixture directory.`));
      });
      child.stdout!.on('data', bytes => {
        stdout += String(bytes);
        const line = stdout.split('\n').find(value => value.startsWith('PR9_READY '));
        if (line) {
          clearTimeout(timer);
          try { startup.resolve(JSON.parse(line.slice(10)) as { origin: string }); } catch (error) { startup.reject(error); }
        }
      });
      const server = await startup.promise;
      const api = await playwright.request.newContext({ baseURL: server.origin, extraHTTPHeaders: fixtureHttp.headers });
      try {
        await expect.poll(async () => {
          try {
            // Startup owns the serialized catalog executor. Read its lightweight
            // status here; do not enqueue timed-out instrument encodings behind it.
            const response = await api.get('/health/ready', { timeout: 1000, maxRedirects: 0 });
            if (![200, 503].includes(response.status())) return false;
            const health = await response.json() as { sources: { status: string; recording: boolean; synthetic: boolean }[] };
            // 503 is expected until a document owns a synchronized session.
            return health.sources.some(source => source.status === 'ready' && source.recording && source.synthetic);
          } catch { return false; }
        }, { timeout: 20000, message: 'Actual isolated PR3 recording must be registered and ready' }).toBe(true);
        ready = true;
        await use({ ...server, directory });
        const sessions = await api.get('/api/v1/sessions');
        expect(sessions.ok()).toBe(true);
        const registry = await sessions.json() as { sessions: unknown[] };
        expect(registry.sessions, 'Browser closes only its native owners').toEqual([]);
      } finally { await api.dispose(); }
    } finally {
      await stop(child);
      if (ready) await rm(directory, { recursive: true });
      else await writeFile(join(directory, 'server.stderr'), stderr, { mode: 0o600 });
    }
  }, { scope: 'worker', timeout: 90000 }],
});

// Functional browser coverage only. Hardware, timing and renderer lifecycle
// qualification remain in tools/measure_pr9_workstation.mjs, not duplicated here.
type Receipt = { url: string; status: number; body?: string; error?: string };
type Station = {
  page: Page; context: BrowserContext; frame: Frame; receipts: Receipt[];
  writes: string[]; sockets: string[];
};
const readPosts: Record<string, true> = Object.fromEntries(['market-data', 'visualization', 'visualization/ack', 'ladder', 'candles',
  'positioning', 'context', 'alerts/query', 'alerts/evidence', 'research/query', 'costs', 'proposal-risk',
  'journal/query', 'paper/query', 'paper/runs', 'paper/archive'].map(path => [path, true]));
const instrument = 'coinbase:advanced-trade:spot:BTC-USD';
const bench = (page: Page) => page.getByTestId('intelligence-workbench').filter({ visible: true });
const pathOf = (url: string) => new URL(url).pathname;
const functional = test.extend<{ station: Station; stationBrowser: Browser; graphicsUnavailable: boolean }>({
  graphicsUnavailable: [false, { option: true }],
  stationBrowser: async ({ browser, playwright, graphicsUnavailable }, use) => {
    if (!graphicsUnavailable) {
      await use(browser);
      return;
    }
    const controlled = await playwright.chromium.launch({ args: ['--disable-webgl'] });
    try { await use(controlled); } finally { await controlled.close(); }
  },
  station: async ({ stationBrowser, isolated, viewport, contextOptions }, use) => {
    const context = await stationBrowser.newContext({ ...contextOptions,
      baseURL: isolated.origin, viewport: viewport ?? { width: 1440, height: 1000 },
      locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block' });
    const page = await context.newPage();
    const receipts: Receipt[] = [], creates: Promise<Frame>[] = [], writes: string[] = [], sockets: string[] = [], failures: string[] = [];
    page.on('pageerror', error => failures.push(error.message));
    page.on('websocket', socket => sockets.push(socket.url()));
    page.on('response', response => {
      if (pathOf(response.url()) === '/api/v1/sessions' && response.request().method() === 'POST' && response.ok()) {
        creates.push(response.json() as Promise<Frame>);
      }
    });
    expect((await (await context.request.get('/api/v1/sessions', fixtureHttp)).json()).sessions).toEqual([]);
    const catalog = await readFixtureCatalog(context.request);
    const source = catalog.sources.find(item => item.recording && item.synthetic && item.status === 'ready'
      && item.mode !== 'live' && (item.label.includes('pr3-native-population-v1') || item.id.includes('pr3-native-population-v1')));
    if (!source) throw new Error('Controlled native recording required; no provider or demo fallback');
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url()), path = url.pathname.replace(/^\/api\/v1\//, '');
      let allowed = url.origin === isolated.origin && ['GET', 'HEAD'].includes(request.method());
      if (url.origin === isolated.origin && request.method() === 'POST') {
        const body = request.postDataJSON() as { source_id?: string; session_id?: string; action?: string; source?: string; instrument_id?: string };
        const owners = await Promise.all(creates);
        allowed = path === 'sessions' ? body.source_id === source.id
          : owners.some(frame => frame.session_id === body.session_id) && (Boolean(readPosts[path])
            || path === 'replay' && body.action === 'seek'
            || path === 'subscriptions' && body.instrument_id === instrument);
        if (path === 'candles') allowed &&= body.source === 'session_trades';
        if (!readPosts[path]) writes.push(path);
      }
      if (!allowed) { failures.push(`Forbidden request: ${request.method()} ${url.pathname}`); await route.abort(); }
      else await route.continue();
    });
    await context.routeWebSocket('**/*', async socket => {
      const url = new URL(socket.url()), owners = await Promise.all(creates);
      if (url.protocol === 'ws:' && url.host === new URL(isolated.origin).host && url.pathname === '/api/v1/stream'
        && owners.some(frame => frame.session_id === url.searchParams.get('session_id'))) socket.connectToServer();
      else { failures.push('Forbidden websocket'); socket.close(); }
    });
    // Tee actual production reads before their consumers read them. This does
    // not replace responses, seed application state, or perform a second read.
    await page.exposeBinding('__pr9FunctionalReceipt', (_source, receipt: Receipt) => receipts.push(receipt));
    await page.addInitScript(() => {
      // Playwright installs this observer binding before navigation.
      const observedWindow = window as unknown as { __pr9FunctionalReceipt: (receipt: Receipt) => Promise<void> };
      const report = observedWindow.__pr9FunctionalReceipt;
      const original = window.fetch;
      window.fetch = function (...args: Parameters<typeof fetch>) {
        const pending = original.apply(this, args), input = args[0];
        const url = new URL(input instanceof Request ? input.url : String(input), location.href).href;
        if (['/api/v1/intelligence/view', '/api/v1/visualization'].includes(new URL(url).pathname)) {
          void pending.then(async response => {
            let receipt: Receipt;
            try { receipt = { url, status: response.status, body: await response.clone().text() }; }
            catch (error) { receipt = { url, status: response.status, error: String(error) }; }
            await report(receipt);
          }, error => report({ url, status: 0, error: String(error) }));
        }
        return pending;
      };
    });
    try {
      const [created] = await Promise.all([
        page.waitForResponse(response => pathOf(response.url()) === '/api/v1/sessions' && response.request().method() === 'POST'),
        page.goto(`/?source=${encodeURIComponent(source.id)}`),
      ]);
      expect(created.ok()).toBe(true);
      let frame = await created.json() as Frame;
      await expect(page.locator('.status')).toContainText(/Connected/i);
      if (frame.selection.instrument_id !== instrument) {
        const watchlist = page.locator('details').filter({ has: page.locator(':scope > summary').filter({ hasText: /^Watchlist$/ }) });
        if (await watchlist.getAttribute('open') === null) await watchlist.locator(':scope > summary').click();
        await page.getByRole('searchbox', { name: 'Search instruments', exact: true }).fill('BTC');
        const [selected] = await Promise.all([
          page.waitForResponse(response => pathOf(response.url()) === '/api/v1/subscriptions' && response.request().method() === 'POST'),
          page.getByTitle(instrument, { exact: true }).click(),
        ]);
        frame = await selected.json() as Frame;
      }
      expect(frame.status).toBe('paused');
      expect(frame.source.id).toBe(source.id);
      expect(frame.selection.instrument_id).toBe(instrument);
      await use({ page, context, frame, receipts, writes, sockets });
    } finally {
      try {
        await page.close();
        for (const frame of await Promise.all(creates)) {
          const closed = await context.request.delete(`/api/v1/sessions/${frame.session_id}`, fixtureHttp);
          expect(closed.ok() || closed.status() === 404).toBe(true);
          expect((await context.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp)).status()).toBe(404);
        }
        expect((await (await context.request.get('/api/v1/sessions', fixtureHttp)).json()).sessions).toEqual([]);
        expect((await context.request.get('/health/live', fixtureHttp)).ok()).toBe(true);
        expect(failures, 'Only owned, local production interactions are permitted').toEqual([]);
      } finally { await context.close(); }
    }
  },
});
functional.use({ viewport: { width: 1440, height: 1000 }, trace: 'off', screenshot: 'off' });
functional.setTimeout(60000);

async function task(page: Page, name: 'Market' | 'Research' | 'Microstructure') {
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
  await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
}
async function viewAfter(station: Station, action: () => Promise<unknown>) {
  const { page, receipts } = station, start = receipts.length;
  const [request] = await Promise.all([
    page.waitForRequest(request => pathOf(request.url()) === '/api/v1/intelligence/view'),
    Promise.resolve().then(action),
  ]);
  const generation = new URL(request.url()).searchParams.get('generation')!;
  await expect(bench(page)).toHaveAttribute('data-generation', generation);
  await expect(bench(page)).toHaveAttribute('aria-busy', 'false');
  await expect.poll(() => receipts.slice(start).some(receipt => receipt.url === request.url())).toBe(true);
  const receipt = receipts.slice(start).find(receipt => receipt.url === request.url())!;
  expect(receipt.error).toBeUndefined();
  expect(receipt.status).toBe(200);
  const view = JSON.parse(receipt.body!) as IntelligenceView;
  expect(view.schema).toBe('market-intelligence.v1');
  expect(view.generation).toBe(generation);
  await expect(bench(page)).toHaveAttribute('data-bundle', view.bundle ?? '');
  return view;
}
async function research(station: Station) {
  await task(station.page, 'Research');
  return viewAfter(station, () => station.page.getByRole('tab', { name: 'Market intelligence', exact: true }).click());
}
async function exact(page: Page, view: IntelligenceView, id: Lane['id']) {
  const lane = view.lanes.find(candidate => candidate.id === id)!;
  expect(lane).toBeDefined();
  await bench(page).getByTestId(`intelligence-lane-${id}`).click();
  await expect(bench(page)).toHaveAttribute('data-lane', id);
  const table = bench(page).getByTestId('intelligence-exact');
  await expect(table).toBeVisible();
  const rows = await table.locator('tbody tr').evaluateAll(nodes => nodes.map(node => ({
    key: node.querySelector('button')?.getAttribute('aria-label'),
    cells: [...node.querySelectorAll('td')].map(cell => cell.textContent!.trim()),
  })));
  expect(rows).toEqual(lane.rows.map(row => ({ key: `Inspect ${row.key}`,
    cells: [...row.values.map(value => value ?? 'Unavailable'), row.status, row.source,
      row.valid_ns ?? 'Not supplied', row.known_ns ?? 'Not supplied', row.reason ?? '—'] })));
  return lane;
}
async function selected(page: Page, row: Row) {
  const inspector = bench(page).getByTestId('intelligence-selected');
  await expect(inspector.locator('.intelligence-row-key')).toHaveText(row.key);
  await expect(inspector.locator('.intelligence-selected-values dd')).toHaveText(row.values.map(value => value ?? 'Unavailable'));
  await expect(inspector.locator('.intelligence-row-provenance dd')).toHaveText([
    row.source, row.valid_ns ?? 'Not supplied', row.known_ns ?? 'Not supplied', row.reason ?? 'No additional row reason supplied',
  ]);
  await expect(bench(page).getByTestId('intelligence-exact').locator('tr[data-selected="true"] button')).toHaveAttribute('aria-label', `Inspect ${row.key}`);
}
const descriptor = (view: IntelligenceView) => ({
  bundle: view.bundle, start_ns: view.start_ns, valid_ns: view.valid_ns, known_ns: view.known_ns, basis: view.basis, resolution: view.resolution,
});
const ownerState = (frame: Frame) => ({
  id: frame.session_id, source: frame.source, selection: frame.selection, cursor: frame.replay?.cursor, generation: frame.generation, status: frame.status,
});
async function unchanged(station: Station, before: { writes: string[]; sockets: string[] }) {
  const response = await station.context.request.get(`/api/v1/sessions/${station.frame.session_id}`, fixtureHttp);
  expect(response.ok()).toBe(true);
  expect(ownerState(await response.json() as Frame)).toEqual(ownerState(station.frame));
  expect({ writes: station.writes, sockets: station.sockets }).toEqual(before);
}
const baseline = (station: Station) => ({ writes: [...station.writes], sockets: [...station.sockets] });
function nativePriceBin(grid: VisualGrid, index: number) {
  const edge = grid.prices[index]!;
  const decimal = (value: string) => {
    const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(value);
    expect(match, 'Native price boundary and grouped step must be exact decimals').not.toBeNull();
    const fraction = match![3] ?? '';
    return { units: BigInt(`${match![1]}${match![2]}${fraction}`), scale: fraction.length - Number(match![4] ?? 0) };
  };
  const lower = decimal(edge), step = decimal(grid.price_step), scale = Math.max(0, lower.scale, step.scale);
  const upper = lower.units * 10n ** BigInt(scale - lower.scale) + step.units * 10n ** BigInt(scale - step.scale);
  const digits = (upper < 0n ? -upper : upper).toString().padStart(scale + 1, '0');
  const boundary = `${upper < 0n ? '-' : ''}${scale ? `${digits.slice(0, -scale)}.${digits.slice(-scale)}` : digits}`;
  return `[${edge}, ${boundary})`;
}
async function cuts(page: Page) {
  const controls = bench(page).locator('.intelligence-time-controls');
  if (await controls.getAttribute('open') === null) await controls.locator(':scope > summary').click();
}
async function matrixSelection(page: Page, lane: Lane) {
  const surface = bench(page).getByTestId('projection-surface');
  await surface.getByRole('button', { name: 'Plan view', exact: true }).click();
  const matrix = surface.getByRole('region', { name: 'Exact categorical positioning matrix', exact: true });
  await matrix.getByRole('button').first().click();
  const key = await surface.getAttribute('data-selected');
  const row = lane.rows.find(row => row.key === key)!;
  expect(row).toBeDefined();
  expect(row.values[lane.columns.indexOf('Row kind')]).toBe('market cell');
  await selected(page, row);
  await expect(matrix.getByRole('button', { pressed: true }).locator('strong')).toHaveText(row.values[lane.columns.indexOf('Gross')] ?? 'Unavailable');
  return { surface, matrix, row };
}

functional('PR9 desktop: native cohort identity survives metric, projection and keyboard switches', async ({ station }) => {
  const { page } = station, before = baseline(station);
  const view = await research(station), lane = await exact(page, view, 'cohort');
  const { surface, matrix, row } = await matrixSelection(page, lane);
  await bench(page).getByRole('combobox', { name: 'Positioning metric', exact: true }).selectOption('Net');
  await selected(page, row);
  await expect(matrix.getByRole('button', { pressed: true }).locator('strong')).toHaveText(row.values[lane.columns.indexOf('Net')] ?? 'Unavailable');
  await surface.getByRole('button', { name: 'Perspective view', exact: true }).click();
  // Either real perspective or the explicit usable fallback is valid on CI.
  await expect.poll(async () => {
    const mode = await surface.getAttribute('data-mode'), status = await surface.getAttribute('data-status');
    return mode === 'perspective' && status === 'ready' || mode === 'plan' && status === 'unavailable';
  }).toBe(true);
  await selected(page, row);
  if (await surface.getAttribute('data-mode') === 'perspective') {
    const canvas = surface.getByTestId('projection-canvas'), original = await canvas.elementHandle();
    await canvas.scrollIntoViewIfNeeded();
    const draws = Number(await surface.getAttribute('data-draw-count'));
    await bench(page).getByRole('combobox', { name: 'Positioning metric', exact: true }).selectOption('Gross');
    await canvas.scrollIntoViewIfNeeded();
    await expect(surface).toHaveAttribute('data-mode', 'perspective');
    await expect(surface).toHaveAttribute('data-height-domain', 'positive');
    await expect.poll(async () => Number(await surface.getAttribute('data-draw-count'))).toBeGreaterThan(draws);
    expect(await original!.evaluate(node => node.isConnected)).toBe(true);
    await original!.dispose();
    await selected(page, row);
  }
  await surface.getByRole('button', { name: 'Plan view', exact: true }).click();
  await matrix.getByRole('button', { pressed: true }).focus();
  await page.keyboard.press('ArrowRight');
  // Selection comes from the user action and is matched to transport, never from geometry.
  const nextKey = await surface.getAttribute('data-selected');
  expect(nextKey).not.toBe(row.key);
  await selected(page, lane.rows.find(candidate => candidate.key === nextKey)!);
  await expect(matrix.getByRole('button', { pressed: true })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(bench(page).getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${nextKey}`, exact: true })).toBeFocused();
  await bench(page).getByTestId('intelligence-lane-cohort').focus();
  await page.keyboard.press('ArrowRight');
  await expect(bench(page)).toHaveAttribute('data-lane', 'forced');
  await page.keyboard.press('ArrowLeft');
  await exact(page, view, 'cohort');
  await unchanged(station, before);
});

functional('PR9 historical cuts: remember applied not draft, prior and missing cuts, two-way pinned handoff', async ({ station }) => {
  const { page } = station, before = baseline(station);
  const initial = await research(station);
  const lane = await exact(page, initial, 'cohort');
  const row = lane.rows.findLast(row => row.values[lane.columns.indexOf('Row kind')] === 'market cell')!;
  expect(row).toBeDefined();
  await bench(page).getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${row.key}`, exact: true }).click();
  await selected(page, row);
  await cuts(page);
  await bench(page).getByLabel('Known cutoff · UTC ns', { exact: true }).fill('1');
  await bench(page).getByRole('combobox', { name: 'Time basis', exact: true }).selectOption('observed');
  await bench(page).getByRole('combobox', { name: 'Resolution', exact: true }).selectOption('hour');
  await bench(page).getByRole('button', { name: 'Remember snapshot', exact: true }).click();
  const prior = await viewAfter(station, () => bench(page).getByRole('button', { name: 'Before this publication', exact: true }).click());
  expect(prior.status).toBe('ready');
  expect(prior.bundle).not.toBe(initial.bundle);
  expect(prior.known_ns).toBe((BigInt(initial.published_ns!) - 1n).toString());
  expect([prior.start_ns, prior.valid_ns, prior.basis, prior.resolution]).toEqual([initial.start_ns, initial.valid_ns, initial.basis, initial.resolution]);
  const priorLane = await exact(page, prior, 'cohort');
  const priorRow = priorLane.rows.find(candidate => candidate.key === row.key);
  if (priorRow) {
    expect(priorRow.values[priorLane.columns.indexOf('Row kind')]).toBe('market cell');
    await selected(page, priorRow);
  } else {
    await expect(bench(page).getByTestId('intelligence-selected').locator('.intelligence-row-key')).toHaveCount(0);
    await expect(bench(page).getByTestId('intelligence-selected')).toContainText(/unavailable|missing|outside|no.*row/i);
  }
  const missing = await viewAfter(station, () => bench(page).getByRole('button', { name: 'Before this publication', exact: true }).click());
  expect(missing.status).toBe('unavailable');
  expect(missing.bundle).toBeNull();
  expect(missing.known_ns).toBe((BigInt(prior.published_ns!) - 1n).toString());
  expect([missing.start_ns, missing.valid_ns]).toEqual([initial.start_ns, initial.valid_ns]);
  await expect(bench(page).getByTestId('intelligence-exact').locator('tbody tr')).toHaveCount(0);
  await expect(bench(page).getByTestId('intelligence-selected').locator('.intelligence-row-key')).toHaveCount(0);
  const expectRestored = async (view: IntelligenceView) => {
    expect(descriptor(view)).toEqual(descriptor(initial));
    const restoredLane = await exact(page, view, 'cohort');
    const restoredRow = restoredLane.rows.find(candidate => candidate.key === row.key);
    expect(restoredRow).toEqual(row);
    await selected(page, restoredRow!);
    await expect(bench(page).getByLabel('Known cutoff · UTC ns', { exact: true })).toHaveValue(view.known_ns!);
    await expect(bench(page).getByRole('combobox', { name: 'Time basis', exact: true })).toHaveValue(view.basis);
    await expect(bench(page).getByLabel('Bundle SHA-256', { exact: true })).toHaveValue(view.bundle!);
    await expect(bench(page).getByLabel('Valid start · UTC ns', { exact: true })).toHaveValue(view.start_ns!);
    await expect(bench(page).getByLabel('Valid end · UTC ns', { exact: true })).toHaveValue(view.valid_ns!);
    await expect(bench(page).getByRole('combobox', { name: 'Resolution', exact: true })).toHaveValue(view.resolution);
  };
  const returned = await viewAfter(station, () => bench(page).getByRole('button', { name: 'Return to original snapshot', exact: true }).click());
  await expectRestored(returned);
  const restored = await viewAfter(station, () => bench(page).getByRole('button', { name: 'Restore remembered snapshot', exact: true }).click());
  await expectRestored(restored);
  // A normal submit of the restored controls must not resurrect the unsent draft.
  await bench(page).getByRole('button', { name: 'Apply view', exact: true }).click();
  await expect(bench(page)).toHaveAttribute('aria-busy', 'false');
  await exact(page, restored, 'cohort');
  await selected(page, row);
  for (const [action, destination] of [['Inspect alongside native charts', 'Microstructure'], ['Open in Research', 'Research']] as const) {
    const linked = await viewAfter(station, () => bench(page).getByRole('button', { name: action, exact: true }).click());
    await expect(page.getByRole('main', { name: destination, exact: true })).toBeVisible();
    expect(descriptor(linked)).toEqual(descriptor(initial));
    await selected(page, row);
  }
  await unchanged(station, before);
});

functional('PR9.1 row budget changes preserve the applied cut, exact selection and missing-row state', async ({ station }) => {
  const { page } = station, before = baseline(station), original = await research(station);
  const benchPage = bench(page), budget = benchPage.getByRole('combobox', { name: 'Rows per page', exact: true });
  const apply = () => benchPage.getByRole('button', { name: 'Apply view', exact: true }).click();
  const first = await exact(page, original, 'zones');
  const chosen = first.rows.at(-1)!;
  await benchPage.getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${chosen.key}`, exact: true }).click();
  await selected(page, chosen);
  await budget.selectOption('240');
  const expanded = await viewAfter(station, apply);
  expect(descriptor(expanded)).toEqual(descriptor(original));
  const large = await exact(page, expanded, 'zones');
  expect(large.rows.slice(0, first.rows.length)).toEqual(first.rows);
  await selected(page, chosen);
  const outside = large.rows.find(row => !first.rows.some(old => old.key === row.key))!;
  expect(outside).toBeDefined();
  await benchPage.getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${outside.key}`, exact: true }).click();
  await selected(page, outside);
  await benchPage.getByRole('button', { name: 'Remember snapshot', exact: true }).click();
  await budget.selectOption('60');
  const smaller = await viewAfter(station, apply);
  expect(descriptor(smaller)).toEqual(descriptor(original));
  await expect(benchPage.getByTestId('intelligence-selected').locator('.intelligence-row-key')).toHaveCount(0);
  const returnedPage = await viewAfter(station, () => benchPage.getByRole('button', { name: 'Next page', exact: true }).click());
  expect(descriptor(returnedPage)).toEqual(descriptor(original));
  await selected(page, outside);
  const restored = await viewAfter(station, () => benchPage.getByRole('button', { name: 'Restore remembered snapshot', exact: true }).click());
  expect(descriptor(restored)).toEqual(descriptor(expanded));
  await expect(budget).toHaveValue('240');
  await selected(page, outside);
  await unchanged(station, before);
});

functional('PR9 risk: alternatives retain multiple native time slices and forced reports stay distinct from thresholds', async ({ station }) => {
  const { page } = station, before = baseline(station), view = await research(station);
  const lane = await exact(page, view, 'zones');
  const surface = bench(page).getByTestId('projection-surface');
  await surface.getByRole('button', { name: 'Plan view', exact: true }).click();
  const selector = bench(page).getByRole('combobox', { name: 'Separate view', exact: true });
  const options = await selector.locator('option').evaluateAll(nodes => nodes.map(node => node.getAttribute('value')!));
  // PR9 authors two alternatives, each with long and short lanes. Publication
  // times are samples inside those lanes, not extra alternatives.
  expect(options).toHaveLength(4);
  const seen = new Set<string>();
  for (const option of options) {
    await selector.selectOption(option);
    const keys = await surface.getByRole('combobox', { name: 'Exact row', exact: true }).locator('option')
      .evaluateAll(nodes => nodes.map(node => node.getAttribute('value')!).filter(Boolean));
    const rows = keys.map(key => lane.rows.find(row => row.key === key)!);
    expect(rows.every(Boolean)).toBe(true);
    const times = new Set(rows.map(row => row.valid_ns));
    expect(times.size, 'One alternative spans multiple native validity cuts').toBeGreaterThan(1);
    expect(keys.every(key => !seen.has(key)), 'Alternatives never combine projected keys').toBe(true);
    keys.forEach(key => seen.add(key));
    for (const row of [rows[0]!, rows.find(row => row.valid_ns !== rows[0]!.valid_ns)!]) {
      await surface.getByRole('combobox', { name: 'Exact row', exact: true }).selectOption(row.key);
      await selected(page, row);
      await expect(selector).toHaveValue(option);
      await expect(bench(page).getByRole('region', { name: 'Native time / price cross section', exact: true })).toContainText(row.key);
      const alignment = await surface.evaluate((node, key) => {
        const bin = [...node.querySelectorAll('[data-intelligence-key]')].find(el => el.getAttribute('data-intelligence-key') === key)
          ?.querySelector('rect[data-y0]')?.getBoundingClientRect();
        const bar = [...node.querySelectorAll('[data-cross-section-key]')].find(el => el.getAttribute('data-cross-section-key') === key)
          ?.querySelector('rect[data-y0]')?.getBoundingClientRect();
        if (!bin || !bar || bin.height <= 0 || bar.left < bin.right) return Infinity;
        return Math.max(Math.abs(bin.top - bar.top), Math.abs(bin.bottom - bar.bottom));
      }, row.key);
      expect(alignment, 'Selected bin and its marginal occupy the same physical price interval').toBeLessThanOrEqual(1);
    }
  }
  await exact(page, view, 'zones');
  for (const [id, warning] of [['forced', 'Forced reports · report counts, not executed quantities.'],
    ['thresholds', 'Source-reported thresholds · not executed liquidations.']] as const) {
    const separate = await exact(page, view, id);
    await expect(bench(page).getByTestId('intelligence-plot')).toContainText(warning);
    expect(separate.rows.length).toBeGreaterThan(0);
    const row = separate.rows[0]!;
    await bench(page).getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${row.key}`, exact: true }).click();
    await selected(page, row);
    expect(lane.rows.some(candidate => candidate.key === row.key)).toBe(false);
  }
  await unchanged(station, before);
});

functional('PR9 observed flow: exact cursor preserves gap values and comparison provenance', async ({ station }) => {
  const { page } = station, before = baseline(station);
  const initial = await research(station);
  await cuts(page);
  await bench(page).getByLabel('Valid start · UTC ns', { exact: true }).fill(initial.start_ns!);
  await bench(page).getByLabel('Valid end · UTC ns', { exact: true }).fill((BigInt(initial.start_ns!) + 4n * 60_000_000_000n).toString());
  await bench(page).getByRole('combobox', { name: 'Time basis', exact: true }).selectOption('observed');
  const view = await viewAfter(station, () => bench(page).getByRole('button', { name: 'Apply view', exact: true }).click());
  expect(view.basis).toBe('observed');
  const lane = await exact(page, view, 'flow');
  const gap = lane.rows.find(row => row.status !== 'full' && /gap|partial|missing/i.test([row.status, row.reason].join(' ')));
  expect(gap, 'Controlled observed evidence contains the authored coverage gap').toBeDefined();
  const full = lane.rows.find(row => row.status === 'full')!;
  expect(full).toBeDefined();
  const divergence = bench(page).locator('.intelligence-plot-secondary');
  await divergence.locator(':scope > summary').click();
  for (const row of [full, gap!]) {
    await bench(page).getByRole('combobox', { name: 'Time cursor · exact row', exact: true }).selectOption(row.key);
    await selected(page, row);
    const slice = bench(page).getByTestId('flow-slice');
    await expect(slice.locator('[data-flow-key]').first()).toBeVisible();
    const comparisons = await slice.locator('[data-flow-key]').evaluateAll(nodes => nodes.map(node => ({
      key: node.getAttribute('data-flow-key'),
      metrics: [...node.querySelectorAll('td[data-flow-metric]')].map(item => ({
        label: item.getAttribute('data-flow-metric')!, value: item.querySelector('[data-flow-value]')?.textContent,
      })),
    })));
    expect(comparisons.some(comparison => comparison.key === row.key)).toBe(true);
    for (const comparison of comparisons) {
      const native = lane.rows.find(candidate => candidate.key === comparison.key)!;
      expect(native).toBeDefined();
      expect(comparison.metrics.map(metric => metric.label.toLowerCase().replaceAll(' ', '_'))).toEqual(
        expect.arrayContaining(['cvd_btc', 'observed_net_btc', 'divergence']));
      for (const metric of comparison.metrics) {
        const index = lane.columns.indexOf(metric.label);
        expect(index).toBeGreaterThanOrEqual(0);
        expect(metric.value).toBe(native.values[index] ?? 'Unavailable — not zero');
      }
    }
    // A vertical SVG path has zero box width even when its stroke is painted.
    const positions = await bench(page).locator('[data-flow-cursor]').evaluateAll(nodes => nodes
      .filter(node => node.checkVisibility() && node.getBoundingClientRect().height > 0)
      .map(node => ({ at: node.getAttribute('data-normalized-x'), left: node.getBoundingClientRect().left })));
    expect(positions.length).toBeGreaterThan(1);
    expect(new Set(positions.map(item => item.at)).size).toBe(1);
    const xs = positions.map(item => item.left);
    expect(Math.max(...xs) - Math.min(...xs), 'CVD and divergence share a physical time cursor').toBeLessThanOrEqual(1);
    if (row === gap) {
      await expect(slice).toContainText(/gap|partial|missing/i);
      await expect(slice).toContainText(/Unavailable — not zero|No exact match/);
    }
  }
  await exact(page, view, 'flow');
  await unchanged(station, before);
});

functional.describe('PR9 narrow inclusive interactions', () => {
  functional.use({ viewport: { width: 390, height: 932 }, contextOptions: { reducedMotion: 'reduce' } });
  functional('390px plan and exact table remain readable, scroll locally and perform real handoffs', async ({ station }) => {
    const { page } = station, before = baseline(station), view = await research(station);
    const lane = await exact(page, view, 'cohort');
    const { matrix, row } = await matrixSelection(page, lane);
    await matrix.scrollIntoViewIfNeeded();
    const bounds = await matrix.boundingBox();
    expect(bounds!.width).toBeGreaterThanOrEqual(280);
    expect(bounds!.width).toBeLessThanOrEqual(390);
    const cell = matrix.getByRole('button', { pressed: true });
    expect(await cell.evaluate(node => parseFloat(getComputedStyle(node).fontSize))).toBeGreaterThanOrEqual(12);
    const local = await matrix.evaluate(node => ({ width: node.clientWidth, content: node.scrollWidth, before: node.scrollLeft }));
    expect(local.content).toBeGreaterThan(local.width);
    await matrix.focus();
    await page.keyboard.press('ArrowRight');
    await expect.poll(() => matrix.evaluate(node => node.scrollLeft)).toBeGreaterThan(local.before);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    const tableRegion = bench(page).getByRole('region', { name: 'Cohort positioning exact table', exact: true });
    await tableRegion.scrollIntoViewIfNeeded();
    const tableBounds = await tableRegion.boundingBox();
    expect(tableBounds!.width).toBeGreaterThanOrEqual(280);
    expect(tableBounds!.width).toBeLessThanOrEqual(390);
    const tableCell = tableRegion.locator('tbody td').first();
    expect(await tableCell.evaluate(node => parseFloat(getComputedStyle(node).fontSize))).toBeGreaterThanOrEqual(12);
    const tableScroll = await tableRegion.evaluate(node => ({ before: node.scrollLeft, width: node.clientWidth, content: node.scrollWidth }));
    expect(tableScroll.content).toBeGreaterThan(tableScroll.width);
    await tableRegion.focus();
    await page.keyboard.press('ArrowRight');
    await expect.poll(() => tableRegion.evaluate(node => node.scrollLeft)).toBeGreaterThan(tableScroll.before);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await selected(page, row);
    const exactButton = bench(page).getByTestId('intelligence-exact').getByRole('button', { name: `Inspect ${row.key}`, exact: true });
    await exactButton.click();
    await selected(page, row);
    for (const [action, destination] of [['Inspect alongside native charts', 'Microstructure'], ['Open in Research', 'Research']] as const) {
      const linked = await viewAfter(station, () => bench(page).getByRole('button', { name: action, exact: true }).click());
      expect(descriptor(linked)).toEqual(descriptor(view));
      await expect(page.getByRole('main', { name: destination, exact: true })).toBeVisible();
      await selected(page, row);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    }
    await unchanged(station, before);
  });
});

functional.describe('PR9 unavailable graphics', () => {
  functional.use({ graphicsUnavailable: true });
  functional('real Chromium WebGL disable retains usable exact plan selection', async ({ station }) => {
    const { page } = station, view = await research(station), lane = await exact(page, view, 'cohort');
    const surface = bench(page).getByTestId('projection-surface');
    await surface.getByRole('button', { name: 'Perspective view', exact: true }).click();
    await expect(surface).toHaveAttribute('data-mode', 'plan');
    await expect(surface).toHaveAttribute('data-status', 'unavailable');
    const { row } = await matrixSelection(page, lane);
    await selected(page, row);
    await exact(page, view, 'cohort');
  });
});

functional('PR9 native depth: selected actual sample transfers to existing chart inspector without moving owner', async ({ station }) => {
  const { page } = station;
  const [seek] = await Promise.all([
    page.waitForResponse(response => pathOf(response.url()) === '/api/v1/replay' && response.request().method() === 'POST'),
    (async () => {
      await page.getByRole('textbox', { name: 'Seek delivery', exact: true }).fill('1672');
      await page.getByRole('button', { name: 'Seek', exact: true }).click();
    })(),
  ]);
  station.frame = await seek.json() as Frame;
  expect(station.frame.replay?.cursor.delivery_index).toBe('1672');
  const before = baseline(station);
  await task(page, 'Market');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Executed', exact: true }).click();
  await page.getByRole('combobox', { name: 'Side evidence', exact: true }).selectOption('native');
  const pane = page.getByTestId('chart-pane-heatmap');
  await pane.getByRole('combobox', { name: 'Chart mode', exact: true }).selectOption('heatmap');
  await expect(pane.getByTestId('liquidity-landscape-open')).toBeEnabled();
  if (await pane.getByTestId('view-freeze').getAttribute('aria-pressed') !== 'true') await pane.getByTestId('view-freeze').click();
  await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
  const bucketPicker = pane.getByRole('combobox', { name: 'Time bucket', exact: true });
  const bucket = await bucketPicker.inputValue() === '5000000000' ? '10000000000' : '5000000000';
  const previousView = await pane.getByTestId('market-charts').getAttribute('data-view-id');
  const refresh = page.waitForResponse(response => {
    if (pathOf(response.url()) !== '/api/v1/visualization' || response.request().method() !== 'POST') return false;
    const request = response.request().postDataJSON() as Record<string, unknown>;
    return request.session_id === station.frame.session_id && request.generation === station.frame.generation
      && request.bucket_ns === bucket && !Object.hasOwn(request, 'after_column');
  });
  await bucketPicker.selectOption(bucket);
  const response = await refresh;
  expect(response.ok()).toBe(true);
  const native = await response.json() as VisualGrid;
  expect(native.replace, 'Fresh frozen-pane evidence must be full, never an unmerged delta').toBe(true);
  expect(native.bucket_ns).toBe(bucket);
  expect(native.view_id).not.toBe(previousView);
  expect(native.generation).toBe(station.frame.generation);
  expect(native.instrument_id).toBe(instrument);
  await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-view-id', native.view_id);
  await expect(pane.getByTestId('chart-telemetry')).toHaveAttribute('data-view-id', native.view_id);
  await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
  await expect(pane.getByTestId('liquidity-landscape-open')).toBeEnabled();
  await pane.getByTestId('liquidity-landscape-open').click();
  const landscape = page.getByTestId('liquidity-landscape');
  await expect(landscape).toBeVisible();
  await expect(landscape).toHaveAttribute('data-view-id', native.view_id);
  await landscape.getByTestId('liquidity-landscape-scene').scrollIntoViewIfNeeded();
  await landscape.getByRole('button', { name: 'Plan view', exact: true }).click();
  await expect(landscape).toHaveAttribute('data-source-identity', native.time_axis.source_identity);
  await expect(landscape).toHaveAttribute('data-clock-id', native.clock_id);
  await landscape.getByRole('combobox', { name: 'Liquidity side', exact: true }).selectOption('bid');
  let target: { column: string; price: string; cells: string[] } | undefined;
  for (let pageIndex = 0; pageIndex < 8 && !target; pageIndex++) {
    const rows = await landscape.getByTestId('liquidity-landscape-table').locator('tbody tr').evaluateAll(nodes => nodes.map(node => ({
      column: node.getAttribute('data-column-id')!, price: node.getAttribute('data-price')!,
      cells: [...node.querySelectorAll('td')].map(cell => cell.textContent!.trim()),
    })));
    for (const row of rows) {
      const column = native.columns.find(column => column.id === row.column)!;
      expect(column).toBeDefined();
      const index = native.prices.indexOf(row.price);
      expect(index).toBeGreaterThanOrEqual(0);
      expect(row.cells.slice(1, 5)).toEqual([column.id, column.time_ns, column.end_ns,
        `${nativePriceBin(native, index)}step ${native.price_step} · cursor ${native.prices[index]}`]);
      expect(row.cells[8]).toBe(column.segment_id);
      expect(row.cells[9]).toBe(column.liquidity_hash);
      expect(row.cells[11]).toBe(column.asof ? JSON.stringify(column.asof) : 'Unavailable');
      if (row.cells[7] === 'Eligible' && /[1-9]/.test(row.cells[5]!)) { target = row; break; }
    }
    if (!target) {
      const next = landscape.getByRole('button', { name: 'Next exact rows', exact: true });
      if (!await next.isEnabled()) break;
      await next.click();
    }
  }
  expect(target, 'Presented native slice contains an eligible nonzero bid sample').toBeDefined();
  const row = target!, column = native.columns.find(column => column.id === row.column)!, index = native.prices.indexOf(row.price);
  expect(index).toBeGreaterThanOrEqual(0);
  expect(row.cells.slice(5, 7)).toEqual([column.cells[index]?.[0] ?? 'Absent / unknown', column.cells[index]?.[1] ?? 'Absent / unknown']);
  await landscape.getByRole('button', { name: `Select cell ${row.column} / ${row.price}`, exact: true }).click();
  await expect(landscape.getByTestId('liquidity-landscape-selection')).toHaveAttribute('data-column-id', row.column);
  await expect(landscape.getByTestId('liquidity-landscape-selection')).toHaveAttribute('data-price', row.price);
  await expect(landscape.getByTestId('liquidity-landscape-selection')).toContainText(
    `price bin ${nativePriceBin(native, index)} · exact step ${native.price_step} · cursor lower edge ${row.price}`);
  await expect(landscape).toHaveAttribute('data-view-id', native.view_id);
  await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-view-id', native.view_id);
  await expect(pane.getByTestId('chart-telemetry')).toHaveAttribute('data-view-id', native.view_id);
  await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
  await landscape.getByRole('button', { name: 'Inspect selected cell in chart', exact: true }).click();
  await expect(landscape).not.toBeVisible();
  const inspector = pane.getByRole('complementary', { name: 'Chart Inspector', exact: true });
  await expect(inspector).toBeVisible();
  await expect(inspector.getByRole('combobox', { name: 'Exact sampled time', exact: true })).toHaveValue(column.time_ns);
  await expect(inspector.getByRole('combobox', { name: 'Exact visible price row', exact: true })).toHaveValue(row.price);
  await expect(inspector.getByRole('rowheader', { name: row.price, exact: true }).locator('..').locator('td'))
    .toHaveText([column.cells[index]?.[0] ?? 'Unknown', column.cells[index]?.[1] ?? 'Unknown']);
  await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
  await pane.getByTestId('liquidity-landscape-open').click();
  await expect(landscape).toBeVisible();
  await landscape.getByRole('button', { name: 'Close liquidity landscape', exact: true }).click();
  await expect(landscape).not.toBeVisible();
  await unchanged(station, before);
});
