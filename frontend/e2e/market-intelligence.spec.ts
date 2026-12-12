import { expect, test as base, type APIRequestContext, type Browser, type BrowserContext, type Locator, type Page } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';
import { chmod, mkdtemp, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Catalog, Frame } from '../src/api';
import type { IntelligenceView, Lane } from '../src/intelligence-client';
import { drainRoutes, routeGate, trackedRoute } from './route-lifecycle';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';

// Actual production HTTP handlers and native sessions. The isolated populated
// fixture authors only controlled input; interception below delays real bytes.
const root = fileURLToPath(new URL('../../', import.meta.url));
const python = process.env.PR8_PYTHON
  ? [process.env.PR8_PYTHON]
  : process.env.UV_PROJECT_ENVIRONMENT
    ? [join(process.env.UV_PROJECT_ENVIRONMENT, 'bin/python')]
    : ['uv', 'run', '--locked', '--offline', '--no-sync', 'python'];
const readPosts = Object.fromEntries(['market-data', 'visualization', 'visualization/ack', 'ladder', 'candles',
  'positioning', 'costs', 'proposal-risk', 'paper/query', 'paper/runs', 'paper/archive',
  'journal/query', 'alerts/query', 'alerts/evidence', 'context', 'research/query'].map(path => [path, true]));
type Population = { first_bundle: string; second_bundle: string; first_known_ns: string; second_known_ns: string };
type Server = { origin: string; directory: string; population: Population };
const program = `
import json, os, socket, sys
from pathlib import Path
import uvicorn
from tools.pr8_population import populate
from src.workstation.api import create_app
from src.workstation.runtime import TerminalRuntime
parent = Path(sys.argv[1])
root = parent / 'catalog'
population = populate(root)
os.environ['LOB_INTELLIGENCE_ROOT'] = str(root)
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
sock.listen(128)
origin = 'http://127.0.0.1:' + str(sock.getsockname()[1])
runtime = TerminalRuntime(enable_live=False, state_dir=parent / 'state')
app = create_app(runtime, allowed_origins=(origin,))
print('PR8_READY ' + json.dumps({'origin': origin, 'population': population}), flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning', timeout_graceful_shutdown=5)).run(sockets=[sock])
`;

function launch(args: string[]) {
  return spawn(python[0]!, [...python.slice(1), ...args], { cwd: root, env: process.env, stdio: ['ignore', 'pipe', 'pipe'] });
}
async function stopped(child: ChildProcess) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  const { promise, resolve, reject } = Promise.withResolvers<void>();
  const timer = setTimeout(() => reject(new Error('Owned isolated server did not stop within 10 seconds')), 10_000);
  child.once('exit', () => { clearTimeout(timer); resolve(); });
  child.kill('SIGTERM');
  await promise;
}
const test = base.extend<{ isolated: Server }>({
  isolated: [async ({ playwright }, use, info) => {
    const directory = await realpath(await mkdtemp(join(tmpdir(), 'pr8-browser-')));
    await chmod(directory, 0o700);
    const child = launch(['-c', program, directory]);
    let stderr = '';
    child.stderr!.on('data', bytes => { stderr = (stderr + String(bytes)).slice(-32_768); });
    const cleanup = { stop: { label: 'owned isolated server stop', available: false },
      files: { label: 'owned private test corpus removal', available: false } };
    let api: APIRequestContext | undefined;
    try {
      const startup = Promise.withResolvers<Omit<Server, 'directory'>>();
      let stdout = '';
      const timer = setTimeout(() => startup.reject(new Error(`Isolated startup timed out: ${stderr}`)), 30_000);
      child.once('error', error => { clearTimeout(timer); startup.reject(error); });
      child.once('exit', code => { clearTimeout(timer); startup.reject(new Error(`Isolated startup exited ${code}: ${stderr}`)); });
      child.stdout!.on('data', bytes => {
        stdout += String(bytes);
        const line = stdout.split('\n').find(value => value.startsWith('PR8_READY '));
        if (line) {
          clearTimeout(timer);
          try { startup.resolve(JSON.parse(line.slice(10))); } catch (error) { startup.reject(error); }
        }
      });
      const server = await startup.promise;
      api = await playwright.request.newContext({ baseURL: server.origin, extraHTTPHeaders: fixtureHttp.headers });
      await expect.poll(async () => {
        try {
          const response = await api!.get('/api/v1/instruments', { timeout: 1000 });
          if (!response.ok()) return false;
          return ((await response.json()) as Catalog).sources.some(source => source.mode === 'demo' && source.status === 'ready');
        } catch { return false; }
      }, { timeout: 25_000, message: 'Isolated production runtime and native demo ready' }).toBe(true);
      await use({ ...server, directory });
    } finally {
      await api?.dispose();
      try { await stopped(child); cleanup.stop.available = true; }
      finally {
        if (!cleanup.stop.available) child.kill('SIGKILL');
        if (cleanup.stop.available) {
          await rm(directory, { recursive: true });
          cleanup.files.available = true;
        }
        await info.attach('controlled-server-cleanup', { body: JSON.stringify({ ...cleanup, stderr }), contentType: 'application/json' });
      }
    }
  }, { timeout: 60_000 }],
});
test.afterEach(async () => { await drainRoutes(); });

type Owner = { page: Page; context: BrowserContext; frame: Frame; creates: Promise<Frame>[];
  writes: string[]; sockets: string[]; paper: string[]; reads: string[] };
type ViewReceipt = { url: string; status: number; body?: string; error?: string };
const viewReceipts = new WeakMap<Page, ViewReceipt[]>();
async function observeViews(page: Page) {
  const receipts: ViewReceipt[] = [];
  viewReceipts.set(page, receipts);
  await page.exposeBinding('__pr8ViewReceipt', (_source, receipt: ViewReceipt) => { receipts.push(receipt); });
  await page.addInitScript(() => {
    // Playwright installed this binding before navigation; it is not app state.
    const observedWindow = window as unknown as { __pr8ViewReceipt: (receipt: ViewReceipt) => Promise<void> };
    const report = observedWindow.__pr8ViewReceipt;
    const original = window.fetch;
    window.fetch = function (...args: Parameters<typeof fetch>) {
      const pending = original.apply(this, args);
      const input = args[0];
      const url = new URL(input instanceof Request ? input.url : String(input), location.href).href;
      if (new URL(url).pathname === '/api/v1/intelligence/view') {
        // Observe a tee of the actual fetch before its consumer starts reading.
        // Return the original promise/response unchanged: no second HTTP read,
        // response replacement, application state injection, delay or retry.
        void pending.then(async response => {
          let receipt: ViewReceipt;
          try { receipt = { url, status: response.status, body: await response.clone().text() }; }
          catch (error) { receipt = { url, status: response.status, error: String(error) }; }
          await report(receipt);
        }, error => report({ url, status: 0, error: String(error) }));
      }
      return pending;
    };
  });
}
async function openOwner(browser: Browser, origin: string, narrow = false): Promise<Owner> {
  const context = await browser.newContext({ baseURL: origin,
    viewport: narrow ? { width: 390, height: 932 } : { width: 1440, height: 1000 },
    reducedMotion: narrow ? 'reduce' : 'no-preference' });
  const page = await context.newPage();
  await observeViews(page);
  const creates: Promise<Frame>[] = [], writes: string[] = [], sockets: string[] = [], paper: string[] = [], reads: string[] = [];
  page.on('websocket', socket => sockets.push(new URL(socket.url()).pathname));
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (path === '/api/v1/intelligence/view') reads.push(request.url());
    if (path.startsWith('/api/v1/paper')) paper.push(`${request.method()} ${path}`);
    if (path.startsWith('/api/v1/') && !['GET', 'HEAD', 'OPTIONS'].includes(request.method())
      && !(request.method() === 'POST' && readPosts[path.slice(8)])) writes.push(`${request.method()} ${path}`);
  });
  page.on('response', response => {
    if (new URL(response.url()).pathname === '/api/v1/sessions' && response.request().method() === 'POST' && response.ok()) {
      creates.push(response.json() as Promise<Frame>);
    }
  });
  try {
    const catalog = await readFixtureCatalog(context.request);
    const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
    if (!source) throw new Error('A ready offline native demo is required; no live fallback');
    const created = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/sessions'
      && response.request().method() === 'POST' && response.ok());
    await page.goto(`/?source=${encodeURIComponent(source.id)}`);
    const frame = await (await created).json() as Frame;
    expect(frame.status).toBe('paused');
    expect(frame.source.id).toBe(source.id);
    await expect(page.locator('.status')).toContainText(/Connected/i);
    await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeEnabled();
    expect(sockets).toHaveLength(1);
    return { page, context, frame, creates, writes, sockets, paper, reads };
  } catch (error) {
    await page.close();
    try {
      for (const frame of await Promise.all(creates)) {
        const retired = await context.request.delete(`/api/v1/sessions/${frame.session_id}`, fixtureHttp);
        expect(retired.ok() || retired.status() === 404, 'Failed startup must retire its own native session').toBe(true);
      }
    } finally { await context.close(); }
    throw error;
  }
}
const workbench = (page: Page) => page.getByTestId('intelligence-workbench');
async function task(page: Page, name: 'Market' | 'Microstructure' | 'Research') {
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
  await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
}
const isView = (url: string) => new URL(url).pathname === '/api/v1/intelligence/view';
async function viewAfter(page: Page, action: () => Promise<unknown>): Promise<IntelligenceView> {
  const receipts = viewReceipts.get(page)!;
  const start = receipts.length;
  // Observe both promises immediately: an action failure must not leave an
  // unhandled request timeout when the owner closes during cleanup.
  const [request] = await Promise.all([
    page.waitForRequest(request => isView(request.url()) && request.method() === 'GET'),
    Promise.resolve().then(action),
  ]);
  const generation = new URL(request.url()).searchParams.get('generation')!;
  // Headers are not proof of a consumed response. Require the installed UI to
  // finish this exact requested generation before using its cloned transport.
  await expect(workbench(page)).toHaveAttribute('data-generation', generation);
  await expect(workbench(page)).toHaveAttribute('aria-busy', 'false');
  await expect.poll(() => receipts.some((receipt, index) => index >= start && receipt.url === request.url())).toBe(true);
  const receipt = receipts.find((receipt, index) => index >= start && receipt.url === request.url())!;
  expect(receipt.error, 'Actual page fetch clone must finish, without retry').toBeUndefined();
  expect(receipt.status).toBe(200);
  const view = JSON.parse(receipt.body!) as IntelligenceView;
  expect(view.schema).toBe('market-intelligence.v1');
  expect(view.generation).toBe(generation);
  await expect(workbench(page)).toHaveAttribute('data-bundle', view.bundle ?? '');
  await test.info().attach('ordinary-applied-view-read', {
    body: JSON.stringify({ evidence: 'actual page fetch clone; ordinary read, no added delay or independent HTTP read',
      request: new URL(request.url()).pathname + new URL(request.url()).search, applied_generation: generation,
      status: receipt.status, view }), contentType: 'application/json',
  });
  return view;
}
async function research(page: Page) {
  await task(page, 'Research');
  return viewAfter(page, () => page.getByRole('tab', { name: 'Market intelligence', exact: true }).click());
}
async function exactRows(page: Page, lane: Lane) {
  const rows = await page.getByTestId('intelligence-exact').locator('tbody tr').evaluateAll(nodes =>
    nodes.map(node => ({
      key: node.querySelector('button')!.getAttribute('aria-label'),
      cells: Array.from(node.querySelectorAll('td'), cell => cell.textContent!.trim()),
    })));
  expect(rows).toEqual(lane.rows.map(row => ({
    key: `Inspect ${row.key}`,
    cells: [...row.values.map(value => value ?? 'Unavailable'), row.status, row.source,
      row.valid_ns ?? 'Not supplied', row.known_ns ?? 'Not supplied', row.reason ?? '—'],
  })));
}
async function exact(page: Page, view: IntelligenceView, id: string) {
  const lane = view.lanes.find(lane => lane.id === id)!;
  expect(lane, `Production response contains ${id}`).toBeTruthy();
  await page.getByTestId(`intelligence-lane-${id}`).click();
  await expect(workbench(page)).toHaveAttribute('data-lane', id);
  const table = page.getByTestId('intelligence-exact');
  await expect(table).toBeVisible();
  await exactRows(page, lane);
  return lane;
}
async function keyboardTo(page: Page, target: Locator) {
  // Real browser key traversal, not focus() or injected key events.
  for (let index = 0; index < 250; index++) {
    if (await target.evaluate(node => node === document.activeElement)) return;
    await page.keyboard.press('Tab');
  }
  throw new Error('Control is unreachable through the actual keyboard tab order');
}
async function inspectTile(page: Page, lane: Lane) {
  expect(lane.tiles.length).toBeGreaterThan(0);
  const button = page.getByTestId('intelligence-plot').locator('[role="button"][tabindex="0"]').first();
  await keyboardTo(page, button);
  await page.keyboard.press('ArrowRight');
  const key = await page.locator(':focus').getAttribute('data-intelligence-key');
  const tile = lane.tiles.find(tile => tile.key === key);
  expect(tile).toBeTruthy();
  await expect(page.locator(':focus')).toHaveAttribute('aria-label', new RegExp(tile!.series.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  await page.keyboard.press('Enter');
  const selected = page.getByTestId('intelligence-exact').locator('tbody tr[data-selected="true"]');
  await expect(selected).toHaveCount(1);
  await expect(selected.getByRole('button')).toHaveAttribute('aria-label', `Inspect ${key}`);
  await expect.poll(() => selected.evaluate(node => node === document.activeElement || node.contains(document.activeElement))).toBe(true);
  await expect(page.getByTestId('intelligence-selected')).toBeVisible();
}
const markFor = (page: Page, key: string) => page.getByTestId('intelligence-plot')
  .locator(`[data-intelligence-key=${JSON.stringify(key)}]`);
async function selectedEvidence(page: Page, lane: Lane, key: string) {
  const row = lane.rows.find(row => row.key === key)!;
  expect(row, 'Selected key has an actual server row').toBeTruthy();
  await expect(page.getByTestId('intelligence-selected')).toBeVisible();
  const selected = await workbench(page).evaluate(node => {
    const inspector = node.querySelector('[data-testid="intelligence-selected"]')!;
    return {
      rows: Array.from(node.querySelectorAll('[data-testid="intelligence-exact"] tbody tr[data-selected="true"]'),
        row => row.querySelector('button')!.getAttribute('aria-label')),
      key: inspector.querySelector('.intelligence-row-key')!.textContent,
      values: Array.from(inspector.querySelectorAll('.intelligence-selected-values dd'), value => value.textContent),
      provenance: Array.from(inspector.querySelectorAll('.intelligence-row-provenance dd'), value => value.textContent),
      pressed: Array.from(node.querySelectorAll('[data-testid="intelligence-plot"] [data-intelligence-key][aria-pressed="true"]'),
        mark => mark.getAttribute('data-intelligence-key')),
    };
  });
  expect(selected.rows).toEqual([`Inspect ${key}`]);
  expect(selected.key).toBe(key);
  expect(selected.values).toEqual(row.values.map(value => value ?? 'Unavailable'));
  expect(selected.provenance)
    .toEqual([row.source, row.valid_ns ?? 'Not supplied', row.known_ns ?? 'Not supplied', row.reason ?? 'No additional row reason supplied']);
  if (lane.tiles.some(tile => tile.key === key)) expect(selected.pressed).toContain(key);
}
async function utcTicks(page: Page, lane: Lane) {
  const ticks = await page.getByTestId('intelligence-plot')
    .locator('time[data-intelligence-tick-key]:visible').evaluateAll(nodes => nodes.map(element => {
      const node = element as HTMLElement;
      const svg = node.closest('.intelligence-plot-panel')!.querySelector('svg')!;
      const x = Number(node.dataset.normalizedX);
      const expected = new DOMPoint(60 + x, 0).matrixTransform(svg.getScreenCTM()!);
      return { key: node.dataset.intelligenceTickKey, x, start: node.dataset.timeNs,
        anchor: node.offsetParent!.getBoundingClientRect().left + node.offsetLeft, expected: expected.x };
    }));
  expect(ticks.length).toBeGreaterThan(0);
  const column = lane.columns.findIndex(column => ['start_ns', 'time_start_ns'].includes(column.toLowerCase().replaceAll(' ', '_')));
  expect(column).toBeGreaterThanOrEqual(0);
  for (const tick of ticks) {
    const tile = lane.tiles.find(tile => tile.key === tick.key)!;
    const row = lane.rows.find(row => row.key === tick.key)!;
    expect(tile).toBeTruthy();
    expect(row).toBeTruthy();
    expect(tick.x).toBe(tile.x);
    expect(tick.start).toBe(row.values[column]);
    expect(Math.abs(tick.anchor - tick.expected), 'UTC tick labels its native coordinate, not the page endpoint').toBeLessThanOrEqual(1.5);
  }
  return ticks;
}
async function binGeometries(page: Page, lane: Lane, nativeKeys: string[]) {
  // One read-only browser sample for every visible identity and SVG bin.
  const marks = await page.getByTestId('intelligence-plot').locator('[data-intelligence-key]:visible')
    .evaluateAll(elements => elements.map(element => {
      const node = element.querySelector<SVGRectElement>('rect.intelligence-plot-glyph')!;
      const box = node.getBBox(), matrix = node.ownerSVGElement!.getCTM()!.inverse().multiply(node.getCTM()!);
      const a = new DOMPoint(box.x, box.y).matrixTransform(matrix);
      const b = new DOMPoint(box.x + box.width, box.y + box.height).matrixTransform(matrix);
      return { key: element.getAttribute('data-intelligence-key')!,
        x: a.x, y: a.y, width: b.x - a.x, height: b.y - a.y, opacity: Number(node.getAttribute('fill-opacity')) };
    }));
  expect(marks.map(mark => mark.key)).toEqual(nativeKeys);
  const tiles = new Map(lane.tiles.map(tile => [tile.key, tile]));
  for (const actual of marks) {
    const tile = tiles.get(actual.key)!;
    for (const value of [tile.x0, tile.x1, tile.y0, tile.y1]) {
      expect(Number.isInteger(value)).toBe(true);
      expect(value).toBeGreaterThanOrEqual(0);
      expect(value).toBeLessThanOrEqual(1000);
    }
    expect(actual.x).toBeCloseTo(60 + tile.x0!, 3);
    expect(actual.y).toBeCloseTo(20 + (1000 - tile.y1!) * 0.26, 3);
    expect(actual.width).toBeCloseTo(tile.x1! - tile.x0!, 3);
    expect(actual.height).toBeCloseTo((tile.y1! - tile.y0!) * 0.26, 3);
    expect(actual.opacity).toBe(tile.magnitude / 1000);
  }
  return marks;
}
type NativeBaseline = { writes: string[]; sockets: string[]; paper: string[] };
function baseline(owner: Owner): NativeBaseline {
  return { writes: [...owner.writes], sockets: [...owner.sockets], paper: [...owner.paper] };
}
async function unchanged(owner: Owner, before: NativeBaseline) {
  const response = await owner.context.request.get(`/api/v1/sessions/${owner.frame.session_id}`, fixtureHttp);
  expect(response.ok()).toBe(true);
  const frame = await response.json() as Frame;
  expect({ id: frame.session_id, generation: frame.generation, selection: frame.selection,
    source: frame.source, cursor: frame.replay?.cursor, status: frame.status }).toEqual({
    id: owner.frame.session_id, generation: owner.frame.generation, selection: owner.frame.selection,
    source: owner.frame.source, cursor: owner.frame.replay?.cursor, status: 'paused' });
  expect(owner.creates).toHaveLength(1);
  expect(baseline(owner)).toEqual(before);
}
async function closeOwner(owner: Owner) {
  const cleanup = { label: 'only this browser owner retired', available: false, backend: { label: 'backend remains live after browser close', available: false } };
  try {
    await owner.page.close();
    for (const frame of await Promise.all(owner.creates)) {
      const response = await owner.context.request.delete(`/api/v1/sessions/${frame.session_id}`, fixtureHttp);
      expect(response.ok() || response.status() === 404).toBe(true);
      expect((await owner.context.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp)).status()).toBe(404);
    }
    cleanup.available = true;
    const health = await owner.context.request.get('/health/live', fixtureHttp);
    expect(health.ok()).toBe(true);
    expect(await health.json()).toEqual({ live: true });
    cleanup.backend.available = true;
  } finally {
    await owner.context.close();
    await test.info().attach('native-owner-cleanup', { body: JSON.stringify(cleanup), contentType: 'application/json' });
  }
}
async function disclosure(page: Page) {
  const details = workbench(page).locator('details').filter({ has: page.locator('summary', { hasText: /^Time & publication$/ }) });
  if (await details.getAttribute('open') === null) await details.locator('summary').click();
}
async function apply(page: Page, values: Record<string, string>) {
  await disclosure(page);
  for (const [label, value] of Object.entries(values)) await workbench(page).getByLabel(label, { exact: true }).fill(value);
  return viewAfter(page, () => workbench(page).getByRole('button', { name: 'Apply view', exact: true }).click());
}

test('default no-catalog workstation exposes honest read-only Research and direct Microstructure', async ({ browser, baseURL }) => {
  const owner = await openOwner(browser, baseURL!);
  const before = baseline(owner);
  try {
    expect(owner.reads).toHaveLength(0);
    const view = await research(owner.page);
    await expect(workbench(owner.page)).toBeVisible();
    if (view.status === 'unavailable') {
      expect(view.bundle).toBeNull();
      expect(view.reason).toBeTruthy();
      await expect(workbench(owner.page)).toContainText(view.reason!);
    } else await expect(workbench(owner.page)).toHaveAttribute('data-bundle', view.bundle!);
    await task(owner.page, 'Microstructure');
    await expect(workbench(owner.page)).toHaveCount(0);
    const reads = owner.reads.length;
    await viewAfter(owner.page, () => owner.page.getByRole('button', { name: 'Cross-market CVD', exact: true }).click());
    await expect(workbench(owner.page)).toHaveAttribute('data-lane', 'flow');
    await viewAfter(owner.page, () => owner.page.getByRole('button', { name: 'Liquidation zones', exact: true }).click());
    await expect(workbench(owner.page)).toHaveAttribute('data-lane', 'zones');
    expect(owner.reads.length).toBe(reads + 2);
    await task(owner.page, 'Market');
    await expect(workbench(owner.page)).toHaveCount(0);
    await unchanged(owner, before);
  } finally { await closeOwner(owner); }
});

test('controlled production lanes, separate owners, keyboard exactness and direct projections', async ({ browser, isolated }) => {
  test.setTimeout(90_000);
  const first = await openOwner(browser, isolated.origin);
  let second: Owner | undefined;
  const firstBefore = baseline(first);
  try {
    second = await openOwner(browser, isolated.origin, true);
    const secondBefore = baseline(second);
    expect(first.frame.session_id).not.toBe(second.frame.session_id);
    const view = await research(first.page);
    expect(view.status).toBe('ready');
    expect(view.evidence).toMatch(/controlled/i);
    expect(view.bundle).toBe(isolated.population.second_bundle);
    const laneReads = first.reads.length;
    for (const id of ['datasets', 'flow', 'cohort', 'forced', 'thresholds', 'zones']) {
      const lane = await exact(first.page, view, id);
      expect(lane.rows.length, `${id} populated production rows`).toBeGreaterThan(0);
    }
    expect(first.reads.length).toBe(laneReads);
    const flow = await exact(first.page, view, 'flow');
    await inspectTile(first.page, flow);
    await task(first.page, 'Microstructure');
    const direct = await viewAfter(first.page, () => first.page.getByRole('button', { name: 'Cross-market CVD', exact: true }).click());
    expect(direct.bundle).toBe(view.bundle);
    await exact(first.page, direct, 'flow');
    const zones = await viewAfter(first.page, () => first.page.getByRole('button', { name: 'Liquidation zones', exact: true }).click());
    expect(zones.bundle).toBe(view.bundle);
    await expect(workbench(first.page)).toHaveAttribute('data-lane', 'zones');
    await exact(first.page, zones, 'zones');
    await inspectTile(first.page, zones.lanes.find(lane => lane.id === 'zones')!);
    const narrow = await research(second.page);
    const narrowFlow = await exact(second.page, narrow, 'flow');
    expect(await second.page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches)).toBe(true);
    await inspectTile(second.page, narrowFlow);
    const rows = second.page.getByTestId('intelligence-exact').locator('tbody tr');
    await keyboardTo(second.page, rows.first().getByRole('button'));
    await second.page.keyboard.press('Enter');
    await expect(rows.first()).toHaveAttribute('data-selected', 'true');
    await unchanged(first, firstBefore);
    await unchanged(second, secondBefore);
    await closeOwner(first);
    await unchanged(second, secondBefore); // Closing one owner cannot retire another.
  } finally {
    if (!first.page.isClosed()) await closeOwner(first);
    if (second) await closeOwner(second);
  }
});

test('Separate view synchronizes high-reserve long, short and other alternatives before chart interaction', async ({ browser, isolated }) => {
  test.setTimeout(60_000);
  const owner = await openOwner(browser, isolated.origin);
  const before = baseline(owner);
  try {
    const researchView = await research(owner.page);
    for (const destination of ['Research', 'Microstructure'] as const) {
      const view = destination === 'Research' ? researchView : await (async () => {
        await task(owner.page, 'Microstructure');
        return viewAfter(owner.page, () => owner.page.getByRole('button', { name: 'Liquidation zones', exact: true }).click());
      })();
      const lane = await exact(owner.page, view, 'zones');
      const series = lane.columns.findIndex(value => value.toLowerCase().replaceAll(' ', '_') === 'series');
      const side = lane.columns.findIndex(value => value.toLowerCase().replaceAll(' ', '_') === 'side');
      expect(series).toBeGreaterThanOrEqual(0);
      expect(side).toBeGreaterThanOrEqual(0);
      const rowsByKey = new Map(lane.rows.map(row => [row.key, row]));
      const tilesByKey = new Map(lane.tiles.map(tile => [tile.key, tile]));
      const target = (scenario: string, direction: string) => {
        const tile = lane.tiles.find(tile => {
          const row = rowsByKey.get(tile.key)!;
          return row.values[series]?.split(':').includes(scenario) && row.values[side] === direction;
        });
        expect(tile, `Actual ${scenario}/${direction} bin exists`).toBeTruthy();
        return tile!;
      };
      const highLong = target('controlled-high-reserve', 'long');
      const highShort = target('controlled-high-reserve', 'short');
      const lowLong = target('controlled-low-reserve', 'long');
      const selector = owner.page.getByRole('combobox', { name: 'Separate view', exact: true });
      const options = await selector.locator('option').evaluateAll(nodes => nodes.map(node => (node as HTMLOptionElement).value));
      // Traverse the real tab order once; repeated alternative switches use
      // the ordinary pointer to focus rather than circling the entire desk.
      if (destination === 'Research') {
        await keyboardTo(owner.page, selector);
        await expect(selector).toBeFocused();
      }
      for (const tile of [highLong, highShort, lowLong, highLong]) {
        const priorKey = (await owner.page.getByTestId('intelligence-selected').locator('.intelligence-row-key').textContent())!;
        await selectedEvidence(owner.page, lane, priorKey);
        const row = rowsByKey.get(tile.key)!;
        const value = options.find(value => {
          const identity = JSON.parse(value)[5] as string[];
          return identity[0] === tile.series && identity[1] === row.source;
        });
        expect(value).toBeDefined();
        await selector.click();
        await owner.page.keyboard.press('Escape');
        await selector.selectOption(value!);
        await expect(selector).toHaveValue(value!);
        await expect(markFor(owner.page, tile.key)).toBeVisible();
        // This assertion precedes every chart click: a click cannot repair a stale inspector.
        await selectedEvidence(owner.page, lane, tile.key);
        await expect(selector).toBeFocused();
        await exactRows(owner.page, lane);
        const nativeKeys = lane.tiles.filter(candidate => candidate.series === tile.series
          && rowsByKey.get(candidate.key)!.source === row.source).map(tile => tile.key);
        const geometries = await binGeometries(owner.page, lane, nativeKeys);
        const masses = geometries.map(geometry => ({
          value: Number(tilesByKey.get(geometry.key)!.value), opacity: geometry.opacity,
        }));
        masses.sort((a, b) => a.value - b.value);
        expect(masses.at(-1)!.value).toBeGreaterThan(masses[0]!.value);
        expect(masses.at(-1)!.opacity).toBeGreaterThan(masses[0]!.opacity);
        await utcTicks(owner.page, lane);
        const nextKey = nativeKeys.find(key => key !== tile.key)!;
        expect(nextKey).toBeDefined();
        const next = markFor(owner.page, nextKey);
        await expect(next).toBeVisible();
        await next.click();
        await selectedEvidence(owner.page, lane, nextKey);
        await expect(next).toBeFocused();
        await expect(selector).toHaveValue(value!);
        await exactRows(owner.page, lane);
      }
      await expect(workbench(owner.page)).toHaveAttribute('data-generation', view.generation);
      await expect(workbench(owner.page)).toHaveAttribute('data-bundle', view.bundle!);
    }
    await unchanged(owner, before);
  } finally { await closeOwner(owner); }
});

test('390px observed venue CVD keeps native UTC positions and chart-local wheel and keyboard scrolling', async ({ browser, isolated }) => {
  const owner = await openOwner(browser, isolated.origin, true);
  const before = baseline(owner);
  try {
    await research(owner.page);
    const view = await viewAfter(owner.page, async () => {
      await owner.page.getByRole('combobox', { name: 'Time basis', exact: true }).selectOption('observed');
      await owner.page.getByRole('button', { name: 'Apply view', exact: true }).click();
    });
    const lane = await exact(owner.page, view, 'flow');
    expect(view.basis).toBe('observed');
    expect(lane.omitted, 'Paged observed population exercises early ticks, not full-domain endpoints').toBeGreaterThan(0);
    const ticks = await utcTicks(owner.page, lane);
    expect(ticks.some(tick => tick.x > 0 && tick.x < 1000)).toBe(true);
    const port = owner.page.getByTestId('intelligence-plot').locator('.intelligence-plot-scroll:visible').first();
    await expect(port).toHaveAttribute('role', 'region');
    await expect(port).toHaveAttribute('tabindex', '0');
    await keyboardTo(owner.page, port);
    await expect(port).toBeFocused();
    const outsideScroll = () => port.evaluate(node => ({
      x: scrollX, y: scrollY,
      others: Array.from(node.closest('[data-testid="intelligence-plot"]')!.querySelectorAll('.intelligence-plot-scroll'))
        .filter(other => other !== node).map(other => ({ left: other.scrollLeft, top: other.scrollTop })),
    }));
    const dimensions = await port.evaluate(node => ({ width: node.clientWidth, scrollWidth: node.scrollWidth, left: node.scrollLeft }));
    expect(dimensions.scrollWidth).toBeGreaterThan(dimensions.width);
    await port.hover();
    const outsideBefore = await outsideScroll();
    await owner.page.mouse.wheel(320, 0);
    await expect.poll(() => port.evaluate(node => node.scrollLeft)).toBeGreaterThan(dimensions.left);
    const afterWheel = await port.evaluate(node => node.scrollLeft);
    expect(await outsideScroll()).toEqual(outsideBefore);
    await expect(port).toBeFocused();
    await owner.page.keyboard.press('ArrowLeft');
    await expect.poll(() => port.evaluate(node => node.scrollLeft)).toBeLessThan(afterWheel);
    expect(await outsideScroll()).toEqual(outsideBefore);
    await utcTicks(owner.page, lane);
    await inspectTile(owner.page, lane);
    const selectedKey = (await owner.page.getByTestId('intelligence-selected').locator('.intelligence-row-key').textContent())!;
    await selectedEvidence(owner.page, lane, selectedKey);
    const documentBounds = await owner.page.evaluate(() => ({ width: innerWidth, client: document.documentElement.clientWidth,
      scroll: document.documentElement.scrollWidth, x: scrollX }));
    expect(documentBounds.width).toBe(390);
    expect(documentBounds.scroll).toBeLessThanOrEqual(documentBounds.client);
    expect(documentBounds.x).toBe(0);
    await expect(workbench(owner.page)).toHaveAttribute('data-generation', view.generation);
    await expect(workbench(owner.page)).toHaveAttribute('data-bundle', view.bundle!);
    await unchanged(owner, before);
  } finally { await closeOwner(owner); }
});

test('known-before withholding, new publication refresh and previous immutable pin', async ({ browser, isolated }) => {
  const owner = await openOwner(browser, isolated.origin);
  const before = baseline(owner);
  try {
    const initial = await research(owner.page);
    const unavailable = await apply(owner.page, { 'Known cutoff · UTC ns': (BigInt(isolated.population.first_known_ns) - 1n).toString() });
    expect(unavailable.status).toBe('unavailable');
    expect(unavailable.bundle).toBeNull();
    await expect(owner.page.getByTestId('intelligence-exact').locator('tbody tr')).toHaveCount(0);
    await apply(owner.page, { 'Known cutoff · UTC ns': '', 'Bundle SHA-256': '' });
    const rollback = launch(['-c', `import json,sys\nfrom pathlib import Path\nfrom src.market_intelligence.catalog import Catalog\nb=Catalog(Path(sys.argv[1])).rollback(sys.argv[2],reason='controlled browser qualification rollback')\nprint(json.dumps({'id':b.id,'known_ns':str(b.known_ns)}))`, join(isolated.directory, 'catalog'), isolated.population.first_bundle]);
    const completion = Promise.withResolvers<{ id: string; known_ns: string }>();
    let stdout = '', stderr = '';
    const timer = setTimeout(() => { rollback.kill('SIGKILL'); completion.reject(new Error('Controlled rollback exceeded 10 seconds')); }, 10_000);
    rollback.stdout!.on('data', bytes => { stdout += String(bytes); });
    rollback.stderr!.on('data', bytes => { stderr += String(bytes); });
    rollback.once('error', error => { clearTimeout(timer); completion.reject(error); });
    rollback.once('exit', code => {
      clearTimeout(timer);
      if (code !== 0) { completion.reject(new Error(stderr)); return; }
      try { completion.resolve(JSON.parse(stdout)); } catch (error) { completion.reject(error); }
    });
    const publication = await completion.promise;
    expect(publication.id).not.toBe(initial.bundle);
    expect(BigInt(publication.known_ns)).toBeGreaterThan(BigInt(isolated.population.second_known_ns));
    await owner.page.getByTestId('intelligence-lane-flow').click();
    await expect(workbench(owner.page)).toHaveAttribute('data-bundle', initial.bundle!);
    const fresh = await viewAfter(owner.page, () => owner.page.getByRole('button', { name: 'Refresh current publication', exact: true }).click());
    expect(fresh.bundle).toBe(publication.id);
    const previous = await apply(owner.page, { 'Bundle SHA-256': initial.bundle!,
      'Known cutoff · UTC ns': initial.known_ns!, 'Valid start · UTC ns': initial.start_ns!, 'Valid end · UTC ns': initial.valid_ns! });
    expect(previous.bundle).toBe(initial.bundle);
    expect(previous.lanes).toEqual(initial.lanes);
    await exact(owner.page, previous, 'flow');
    await unchanged(owner, before);
  } finally { await closeOwner(owner); }
});

test('late actual generations cannot repaint after replacement, pane hiding or navigation', async ({ browser, isolated }) => {
  const owner = await openOwner(browser, isolated.origin);
  const before = baseline(owner);
  const releases: (() => void)[] = [];
  try {
    await research(owner.page);
    const failures: string[] = [];
    owner.page.on('requestfailed', request => { if (isView(request.url())) failures.push(request.url()); });
    for (const action of ['replace', 'hide', 'navigate'] as const) {
      const held = routeGate(owner.page);
      const captured = Promise.withResolvers<string | null>();
      const delivered = Promise.withResolvers<void>();
      releases.push(held.resolve);
      let delay = true;
      await trackedRoute(owner.page, '**/api/v1/intelligence/view?*', async route => {
        if (!delay) { await route.continue(); return; }
        delay = false;
        const response = await route.fetch({ maxRetries: 0, maxRedirects: 0 });
        expect(response.ok()).toBe(true);
        const delayed = await response.json() as IntelligenceView;
        const requestedGeneration = new URL(route.request().url()).searchParams.get('generation');
        expect(delayed.schema).toBe('market-intelligence.v1');
        expect(delayed.generation).toBe(requestedGeneration);
        await test.info().attach(`delayed-${action}-read`, {
          body: JSON.stringify({ evidence: 'deliberately held production route read; not an ordinary applied browser read',
            generation: requestedGeneration, status: response.status(), bundle: delayed.bundle }), contentType: 'application/json',
        });
        captured.resolve(requestedGeneration);
        await held.promise;
        // Only delayed real bytes. Never manufacture a replacement financial response.
        await route.fulfill({ response });
        delivered.resolve();
      });
      await owner.page.getByRole('button', { name: 'Refresh current publication', exact: true }).click();
      const generation = await captured.promise;
      if (action === 'replace') {
        const replacement = await apply(owner.page, {
          'Known cutoff · UTC ns': (BigInt(isolated.population.first_known_ns) - 1n).toString(),
        });
        expect(replacement.generation).not.toBe(generation);
        expect(replacement.status).toBe('unavailable');
      } else if (action === 'hide') {
        await owner.page.getByRole('tab', { name: 'Research', exact: true }).click();
      } else await task(owner.page, 'Market');
      held.resolve();
      await delivered.promise;
      await expect.poll(() => failures.length).toBeGreaterThan(releases.length - 1);
      if (action === 'replace') {
        await expect(workbench(owner.page)).toHaveAttribute('data-bundle', '');
        await expect(owner.page.getByTestId('intelligence-exact').locator('tbody tr')).toHaveCount(0);
      } else await expect(workbench(owner.page)).toHaveCount(0);
      const requests = owner.reads.length;
      await owner.page.waitForTimeout(300); // Bounded absence window; no polling expected.
      expect(owner.reads.length).toBe(requests);
      await drainRoutes(owner.page);
      if (action === 'hide') {
        await viewAfter(owner.page, () => owner.page.getByRole('tab', { name: 'Market intelligence', exact: true }).click());
      }
    }
    await unchanged(owner, before);
  } finally {
    for (const release of releases) release();
    try { await drainRoutes(owner.page); }
    finally { await closeOwner(owner); }
  }
});
