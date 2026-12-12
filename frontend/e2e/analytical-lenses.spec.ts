import { expect, test, type Locator, type Page, type Request, type Response } from '@playwright/test';
import type { Catalog, Frame, GroupedLadder, TapePrint, VisualGrid } from '../src/api';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';
import type { WorkspacePreferences } from '../src/workspace';
import { plotArea } from '../src/market-charts-model';
import type { CandleHistory } from '../src/candle-model';

// Standalone native-backend evidence: no routes, synthetic page events, injected
// runtime state, backend restarts, automatic retries, or substituted financial DTOs.
// Denied-storage cases install only a labelled throwing Storage fault before startup.
// They do not install preferences, native evidence, application state, or responses.
const workspaceKey = 'limit-orderbook.workspace.v1';
const coinbase = 'coinbase:advanced-trade:spot:BTC-USD';
const tabs = (page: Page) => page.getByRole('tablist', { name: 'Chart workspace', exact: true });
const lens = (page: Page, name: string) => tabs(page).getByRole('tab', { name, exact: true });
const nativeSide = (page: Page) => page.getByRole('combobox', { name: 'Side evidence', exact: true });
const pane = (page: Page, id: 'heatmap' | 'flow') => page.getByTestId(`chart-pane-${id}`);
const reads = new Set([
  'market-data', 'visualization', 'visualization/ack', 'ladder', 'candles', 'positioning',
  'costs', 'proposal-risk', 'paper/query', 'paper/runs', 'paper/archive', 'journal/query',
  'alerts/query', 'alerts/evidence', 'context', 'research/query',
].map(path => `/api/v1/${path}`));
type GridEvidence = {
  request: Pick<Frame, 'session_id' | 'generation'> & { rows: number };
  response: Response;
  outcome?: { view: VisualGrid } | { error: string };
};
const ledgers = new WeakMap<Page, { created: Promise<Frame>[]; connectedOwnerCount: number; owner: Frame | null; writes: string[]; requests: Request[]; grids: GridEvidence[] }>();

test.beforeEach(async ({ page }) => {
  const ledger = { created: [] as Promise<Frame>[], connectedOwnerCount: 0, owner: null as Frame | null, writes: [] as string[], requests: [] as Request[], grids: [] as GridEvidence[] };
  ledgers.set(page, ledger);
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (!path.startsWith('/api/v1/')) return;
    ledger.requests.push(request);
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method()) && !(request.method() === 'POST' && reads.has(path))) {
      ledger.writes.push(`${request.method()} ${path}`);
    }
  });
  page.on('response', response => {
    if (!response.ok() || response.request().method() !== 'POST') return;
    const path = new URL(response.url()).pathname;
    if (path === '/api/v1/sessions') ledger.created.push(response.json() as Promise<Frame>);
    if (path === '/api/v1/visualization') {
      const request = response.request().postDataJSON() as GridEvidence['request'];
      ledger.grids.push({ request, response });
    }
  });
});

test.afterEach(async ({ page, request }) => {
  await page.close();
  for (const id of new Set((await Promise.all(ledgers.get(page)!.created)).map(frame => frame.session_id))) {
    const released = await request.delete(`/api/v1/sessions/${id}`, fixtureHttp);
    expect(released.ok() || released.status() === 404).toBe(true);
  }
});

async function body<T>(pending: Promise<Response>): Promise<T> {
  const response = await pending;
  expect(response.ok(), `${response.status()} ${response.url()}: ${await response.text()}`).toBe(true);
  return await response.json() as T;
}
const next = (page: Page, path: string) => page.waitForResponse(response =>
  new URL(response.url()).pathname === `/api/v1/${path}` && response.request().method() === 'POST');

async function openDemo(page: Page) {
  const catalog = await readFixtureCatalog(page.request);
  const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
  if (!source) throw new Error('Analytical lens evidence requires the actual ready offline native demo');
  await page.goto(`/?source=${encodeURIComponent(source.id)}`);
  await expect(page.locator('.status')).toHaveText('Transport: Connected');
  // A failed cold socket can retire the first POST owner before connection.
  // Pin the connected owner once, before any selection or replay scenario.
  const ledger = ledgers.get(page)!;
  const frame = await ledger.created.at(-1)!;
  await expect(page.locator('.statusbar-native-session')).toContainText(`Session: ${frame.session_id} · generation: ${frame.generation}`);
  ledger.owner = frame;
  ledger.connectedOwnerCount = ledger.created.length;
  expect(frame.source.id).toBe(source.id);
  expect(frame.source.synthetic).toBe(true);
  expect(frame.status).toBe('paused');
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeEnabled();
  await expect(page.locator('.status')).toHaveText('Transport: Connected');
  return frame;
}

async function task(page: Page, name: 'Market' | 'Microstructure' | 'Research') {
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
  await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
}
async function disclose(details: Locator) {
  if (await details.getAttribute('open') === null) await details.locator(':scope > summary').click();
}
async function saved(page: Page) {
  return page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? 'null') as WorkspacePreferences | null, workspaceKey);
}
async function sameOwner(page: Page, before: Frame, writes: readonly string[]) {
  const response = await page.request.get(`/api/v1/sessions/${before.session_id}`, fixtureHttp);
  expect(response.ok()).toBe(true);
  const after = await response.json() as Frame;
  expect(after.session_id).toBe(before.session_id);
  expect(after.generation).toBe(before.generation);
  expect(after.selection).toEqual(before.selection);
  expect(after.source).toEqual(before.source);
  expect(after.replay?.cursor).toEqual(before.replay?.cursor);
  expect(after.status).toBe('paused');
  expect(ledgers.get(page)!.created).toHaveLength(ledgers.get(page)!.connectedOwnerCount);
  expect(ledgers.get(page)!.writes).toEqual(writes);
}
async function seek(page: Page, delivery: string) {
  const committed = next(page, 'replay');
  await page.getByRole('textbox', { name: 'Seek delivery', exact: true }).fill(delivery);
  await page.getByRole('button', { name: 'Seek', exact: true }).click();
  const frame = await body<Frame>(committed);
  expect(frame.session_id).toBe(ledgers.get(page)!.owner!.session_id);
  expect(ledgers.get(page)!.created).toHaveLength(ledgers.get(page)!.connectedOwnerCount);
  expect(frame.replay?.cursor.delivery_index).toBe(delivery);
  expect(frame.status).toBe('paused');
  await expect(page.locator('.cursor')).toHaveText(`${delivery} / ${frame.replay!.total_deliveries} · ${frame.replay!.speed}×`);
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeEnabled();
  return frame;
}
async function pinnedDemo(page: Page) {
  let frame = await openDemo(page);
  if (frame.selection.instrument_id !== coinbase) {
    await disclose(page.locator('details').filter({ has: page.locator(':scope > summary').filter({ hasText: /^Watchlist$/ }) }));
    await page.getByRole('searchbox', { name: 'Search instruments', exact: true }).fill('BTC');
    const selected = next(page, 'subscriptions');
    await page.getByTitle(coinbase, { exact: true }).click();
    frame = await body<Frame>(selected);
  }
  // Native side recommendations require confirmed singleton-primary display scope.
  // Fresh selection already resolves Coinbase; do not manufacture a side override.
  await expect(page.getByRole('button', { name: /^Venue:/ })).toHaveAttribute('aria-label', 'Venue: BTC/USD · Coinbase · BTC-USD');
  await expect(page.getByRole('button', { name: 'Venue: BTC/USD · Coinbase · BTC-USD', exact: true })).toHaveText('Coinbase');
  expect(frame.selection.instrument_id).toBe(coinbase);
  expect(frame.replay?.total_deliveries).toBe('6970');
  return await seek(page, '3485');
}
async function ladderEvidence(page: Page) {
  const settings = page.locator('.dom-settings');
  await disclose(settings);
  await disclose(settings.locator('.dom-scope'));
  await disclose(settings.locator('.evidence'));
  const json = settings.locator('.evidence pre');
  await expect(json).toContainText('"instrument_id"');
  const result = JSON.parse(await json.textContent() ?? 'null') as GroupedLadder;
  await settings.locator(':scope > summary').click();
  return result;
}
async function printedEvidence(page: Page, print: TapePrint) {
  await page.getByRole('button', { name: `Inspect trade ${print.trade.trade_id ?? print.trade.dedup_key}`, exact: true }).click();
  const inspector = page.getByRole('dialog', { name: 'Trade inspector', exact: true });
  await expect(inspector).toBeVisible();
  await disclose(inspector.locator('.evidence'));
  const result = JSON.parse(await inspector.locator('pre').textContent() ?? 'null') as { print: TapePrint; source: Frame['source'] };
  await inspector.getByRole('button', { name: 'Close trade inspector', exact: true }).click();
  return result;
}
async function paintedGrid(page: Page, id: 'heatmap' | 'flow', frame: Frame) {
  const chart = pane(page, id).getByTestId('market-charts');
  const matched: { view?: VisualGrid; requestRows?: number; first?: number; count?: number } = {};
  try {
    await expect.poll(async () => {
      // A successful paint and its drawn view must agree in ONE DOM observation.
      // Later polling may legitimately replace both; never wait for this ID again.
      const snapshot = await chart.evaluate(node => ({
        painted: node.getAttribute('data-painted-view-id') ?? '',
        drawn: node.getAttribute('data-drawn-view-id') ?? '',
        mode: node.getAttribute('data-drawn-mode') ?? '',
        first: Number(node.getAttribute('data-drawn-row-first') ?? 'NaN'),
        count: Number(node.getAttribute('data-drawn-row-count') ?? 'NaN'),
      }));
      const candidates = ledgers.get(page)!.grids.filter(evidence =>
        evidence.request.session_id === frame.session_id
        && evidence.request.generation === frame.generation);
      matched.view = undefined;
      if (snapshot.painted !== '' && snapshot.drawn === snapshot.painted) {
        // Only this consumer's fenced native scope is decoded, newest first.
        // Unavailable bodies stay explicit failures and can never stand in for a DTO.
        for (let index = candidates.length - 1; index >= 0; index--) {
          const evidence = candidates[index]!;
          if (!evidence.outcome) {
            try { evidence.outcome = { view: await evidence.response.json() as VisualGrid }; }
            catch (error) {
              evidence.outcome = { error: `${String(error)}; request failure: ${evidence.response.request().failure()?.errorText ?? 'not reported'}` };
            }
          }
          if ('view' in evidence.outcome && evidence.outcome.view.view_id === snapshot.painted
            && evidence.outcome.view.generation === frame.generation
            && evidence.outcome.view.instrument_id === frame.selection.instrument_id) {
            matched.view = evidence.outcome.view;
            matched.requestRows = evidence.request.rows;
            matched.first = snapshot.first;
            matched.count = snapshot.count;
            break;
          }
        }
      }
      return {
        ...snapshot, matched: !!matched.view,
        requestRows: matched.view ? matched.requestRows : undefined, responseRows: matched.view?.rows,
        requestSession: frame.session_id, requestGeneration: frame.generation,
        generation: matched.view?.generation, instrument: matched.view?.instrument_id,
        unavailableBodies: candidates.flatMap(evidence => evidence.outcome && 'error' in evidence.outcome
          ? [{ request: evidence.request, error: evidence.outcome.error }] : []),
      };
    }, { message: `Successful ${id} paint must match its drawn view and native request/DTO scope ${frame.session_id}/${frame.generation}/${frame.selection.instrument_id}` }).toMatchObject({ matched: true });
  } finally {
    const failures = ledgers.get(page)!.grids.flatMap(evidence =>
      evidence.request.session_id === frame.session_id && evidence.request.generation === frame.generation
      && evidence.outcome && 'error' in evidence.outcome ? [{ request: evidence.request, error: evidence.outcome.error }] : []);
    if (failures.length) await test.info().attach(`${id}-visualization-body-read-errors`, {
      body: JSON.stringify(failures, null, 2), contentType: 'application/json',
    });
  }
  if (!matched.view || matched.first === undefined || matched.count === undefined) {
    throw new Error('No actual native DTO and drawn crop observed for the current successful paint');
  }
  // Presentation mode is not query provenance: focused/frozen lenses can use
  // any legitimate native grid. Validate its actual request and drawn geometry.
  expect(matched.view.rows).toBe(matched.requestRows);
  expect(Number.isInteger(matched.first)).toBe(true);
  expect(Number.isInteger(matched.count)).toBe(true);
  expect(matched.first).toBeGreaterThanOrEqual(0);
  expect(matched.count).toBeGreaterThan(0);
  expect(matched.first + matched.count).toBeLessThanOrEqual(matched.view.rows);
  return matched.view;
}

test('fresh Market and Microstructure recommendations are reversible and never claim an explicit preference', async ({ page }) => {
  const frame = await openDemo(page);
  const writes = [...ledgers.get(page)!.writes];
  await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('price-chart')).toBeVisible();
  await task(page, 'Microstructure');
  await expect(lens(page, 'Resting')).toHaveAttribute('aria-selected', 'true');
  await expect(pane(page, 'heatmap')).toBeVisible();
  await expect(pane(page, 'flow')).toBeHidden();
  const workflow = page.getByRole('tablist', { name: 'Research pane', exact: true });
  await expect(workflow).toBeHidden();
  await expect(page.getByRole('tabpanel', { name: 'Core analytics', exact: true })).toBeHidden();
  await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  await expect(workflow.getByRole('tab', { name: 'Core analytics', exact: true })).toHaveAttribute('aria-selected', 'true');
  const core = page.getByRole('tabpanel', { name: 'Core analytics', exact: true });
  await expect(core.getByRole('tablist', { name: 'Analytics view', exact: true })).toBeVisible();
  await core.getByRole('combobox', { name: 'Depth band', exact: true }).selectOption('25');
  await expect(core.getByRole('combobox', { name: 'Depth band', exact: true })).toHaveValue('25');
  await expect(core.getByRole('columnheader', { name: 'Metric', exact: true })).toBeVisible();
  await core.getByRole('tab', { name: 'profile', exact: true }).click();
  await expect(core.getByText('Executed volume, not resting liquidity. Unknown aggressors remain separate. Availability and window evidence are in the profile metric.', { exact: true })).toBeVisible();
  await core.getByRole('tab', { name: 'metrics', exact: true }).click();
  await expect(core.getByRole('columnheader', { name: 'Quality / provenance', exact: true })).toBeVisible();
  await task(page, 'Market');
  await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
  await expect.poll(async () => (await saved(page))?.version).toBe(2);
  expect((await saved(page))?.nativeView).toBeUndefined();
  await sameOwner(page, frame, writes);
});

test('explicit Executed after fresh Microstructure entry keeps the inspector closed until keyboard authorization', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const frame = await pinnedDemo(page);
  const writes = [...ledgers.get(page)!.writes];
  await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
  expect((await saved(page))?.nativeView).toBeUndefined();
  await task(page, 'Microstructure');
  const inspector = page.getByRole('button', { name: 'Workflow inspector', exact: true });
  const workflow = page.getByRole('tablist', { name: 'Research pane', exact: true });
  const core = page.getByRole('tabpanel', { name: 'Core analytics', exact: true });
  const chart = pane(page, 'heatmap').getByTestId('market-charts');
  await expect(lens(page, 'Resting')).toHaveAttribute('aria-selected', 'true');
  await expect(inspector).toHaveAttribute('aria-expanded', 'false');
  await expect(workflow).toBeHidden();
  await expect(core).toBeHidden();
  await expect(chart).toHaveAttribute('data-mode', 'heatmap');
  await paintedGrid(page, 'heatmap', frame);

  // A chart display preference is not authorization to consume chart height
  // with the workflow drawer, even though it persists nativeView.
  await lens(page, 'Executed').click();
  await expect(lens(page, 'Executed')).toHaveAttribute('aria-selected', 'true');
  await expect.poll(async () => (await saved(page))?.nativeView).toBe('orderflow');
  await expect(inspector).toHaveAttribute('aria-expanded', 'false');
  await expect(workflow).toBeHidden();
  await expect(core).toBeHidden();
  await expect(pane(page, 'heatmap')).toHaveCount(1);
  await expect(pane(page, 'heatmap')).toBeVisible();
  await expect(pane(page, 'flow')).toBeHidden();
  await expect(chart).toHaveAttribute('data-mode', 'profile');
  await paintedGrid(page, 'heatmap', frame);
  await expect(chart).toHaveAttribute('data-drawn-mode', 'profile');
  await sameOwner(page, frame, writes);

  await inspector.focus();
  await expect(inspector).toBeFocused();
  await inspector.press('Enter');
  await expect(inspector).toHaveAttribute('aria-expanded', 'true');
  await expect(workflow.getByRole('tab', { name: 'Core analytics', exact: true })).toHaveAttribute('aria-selected', 'true');
  await expect(core.getByRole('tablist', { name: 'Analytics view', exact: true })).toBeVisible();
  await expect(core.getByRole('columnheader', { name: 'Quality / provenance', exact: true })).toBeVisible();
  await task(page, 'Market');
  await expect(lens(page, 'Executed')).toHaveAttribute('aria-selected', 'true');
  await task(page, 'Microstructure');
  await expect(lens(page, 'Executed')).toHaveAttribute('aria-selected', 'true');
  await expect(inspector).toHaveAttribute('aria-expanded', 'true');
  await expect(core.getByRole('tablist', { name: 'Analytics view', exact: true })).toBeVisible();
  await expect(chart).toHaveAttribute('data-mode', 'profile');
  await paintedGrid(page, 'heatmap', frame);
  await expect(chart).toHaveAttribute('data-drawn-mode', 'profile');
  await sameOwner(page, frame, writes);
});

for (const action of ['same-value tab', 'same-value named layout'] as const) {
  test(`${action} pins Price before the first Microstructure visit without native mutations`, async ({ page }) => {
    const frame = await openDemo(page);
    const writes = [...ledgers.get(page)!.writes];
    await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
    if (action === 'same-value tab') await lens(page, 'Price action').click();
    else {
      const layouts = page.locator('.grid-saved');
      await disclose(layouts);
      await layouts.getByRole('textbox', { name: 'Layout name', exact: true }).fill('Same visible Price');
      await layouts.getByRole('button', { name: 'Save layout', exact: true }).click();
      await expect(layouts.getByRole('combobox', { name: 'Saved layout', exact: true })).toHaveValue('Same visible Price');
      await layouts.getByRole('button', { name: 'Load layout', exact: true }).click();
    }
    await expect.poll(async () => (await saved(page))?.nativeView).toBe('price');
    await task(page, 'Microstructure');
    await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('button', { name: 'Workflow inspector', exact: true })).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByRole('tabpanel', { name: 'Core analytics', exact: true })).toBeVisible();
    await task(page, 'Market');
    await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
    await sameOwner(page, frame, writes);
  });
}

for (const scenario of [
  { name: 'legacy default-looking desktop Price', input: { version: 1, desktopView: 'price' }, initial: 'Price action', micro: 'Resting', inspector: false },
  { name: 'legacy explicit Footprint', input: { version: 1, nativeView: 'footprint' }, initial: 'Footprint', micro: 'Footprint', inspector: true },
  { name: 'current explicit Price', input: { version: 2, nativeView: 'price' }, initial: 'Price action', micro: 'Price action', inspector: true },
  { name: 'saved open inspector without chart intent', input: { version: 2, bottomOpen: true }, initial: 'Price action', micro: 'Resting', inspector: true },
] as const) {
  test.describe(scenario.name, () => {
    // Legitimate historical browser input before document creation, not app-state injection.
    test.use({ storageState: async ({ baseURL }, use) => {
      if (!baseURL) throw new Error('Native Playwright baseURL is required');
      await use({ cookies: [], origins: [{ origin: new URL(baseURL).origin, localStorage: [{ name: workspaceKey, value: JSON.stringify(scenario.input) }] }] });
    } });
    test('restores chart intent independently of destination recommendations', async ({ page }) => {
      const frame = await openDemo(page);
      const writes = [...ledgers.get(page)!.writes];
      await expect(lens(page, scenario.initial)).toHaveAttribute('aria-selected', 'true');
      await task(page, 'Microstructure');
      await expect(lens(page, scenario.micro)).toHaveAttribute('aria-selected', 'true');
      await expect(page.getByRole('button', { name: 'Workflow inspector', exact: true })).toHaveAttribute('aria-expanded', String(scenario.inspector));
      if (scenario.inspector) await expect(page.getByRole('tabpanel', { name: 'Core analytics', exact: true })).toBeVisible();
      else await expect(page.getByRole('tabpanel', { name: 'Core analytics', exact: true })).toBeHidden();
      await task(page, 'Market');
      await expect(lens(page, scenario.initial)).toHaveAttribute('aria-selected', 'true');
      await sameOwner(page, frame, writes);
    });
  });
}

for (const fault of ['localStorage acquisition', 'workspace writes'] as const) {
  test(`denied ${fault} leaves React hydration and explicit analytical intent usable in memory`, async ({ page }) => {
    const pageErrors: string[] = [];
    let crashed = false;
    page.on('pageerror', error => pageErrors.push(error.message));
    page.on('crash', () => { crashed = true; });
    // Isolated browser capability fault, not a substitute storage implementation:
    // reads/writes either remain the browser's own operation or throw SecurityError.
    await page.addInitScript(({ fault, key }) => {
      if (fault === 'localStorage acquisition') {
        Object.defineProperty(window, 'localStorage', {
          configurable: true,
          get() { throw new DOMException('Test-only denied localStorage acquisition', 'SecurityError'); },
        });
      } else {
        const setItem = Storage.prototype.setItem;
        Storage.prototype.setItem = function (name: string, value: string) {
          if (name === key) throw new DOMException('Test-only denied workspace persistence', 'SecurityError');
          setItem.call(this, name, value);
        };
      }
    }, { fault, key: workspaceKey });
    const frame = await openDemo(page);
    const writes = [...ledgers.get(page)!.writes];
    const warning = page.getByRole('navigation', { name: 'Workspace layout', exact: true }).getByRole('status');
    await expect(warning).toHaveText('Workspace preferences cannot be saved in this browser. This session remains usable.');
    await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('price-chart')).toBeVisible();
    await task(page, 'Microstructure');
    await expect(lens(page, 'Resting')).toHaveAttribute('aria-selected', 'true');
    await expect(pane(page, 'heatmap')).toBeVisible();
    await lens(page, 'Footprint').click();
    await expect(page.getByRole('region', { name: 'Footprint', exact: true })).toBeVisible();
    await task(page, 'Market');
    await expect(lens(page, 'Footprint')).toHaveAttribute('aria-selected', 'true');
    await task(page, 'Research');
    await task(page, 'Microstructure');
    await expect(lens(page, 'Footprint')).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('region', { name: 'Footprint', exact: true })).toBeVisible();
    await expect(warning).toHaveText('Workspace preferences cannot be saved in this browser. This session remains usable.');
    await sameOwner(page, frame, writes);
    expect(pageErrors).toEqual([]);
    expect(crashed).toBe(false);
  });
}

test.describe('malformed historical workspace JSON', () => {
  test.use({ storageState: async ({ baseURL }, use) => {
    if (!baseURL) throw new Error('Native Playwright baseURL is required');
    await use({ cookies: [], origins: [{
      origin: new URL(baseURL).origin,
      localStorage: [{ name: workspaceKey, value: '{"version":2,"nativeView":' }],
    }] });
  } });
  test('manual hydration recovers recommendations and persists later explicit intent without replacing native ownership', async ({ page }) => {
    const pageErrors: string[] = [];
    let crashed = false;
    page.on('pageerror', error => pageErrors.push(error.message));
    page.on('crash', () => { crashed = true; });
    const frame = await openDemo(page);
    const writes = [...ledgers.get(page)!.writes];
    await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
    await task(page, 'Microstructure');
    await expect(lens(page, 'Resting')).toHaveAttribute('aria-selected', 'true');
    await expect.poll(() => page.evaluate(key => {
      try { return JSON.parse(localStorage.getItem(key) ?? 'null')?.version as unknown; }
      catch { return null; }
    }, workspaceKey)).toBe(2);
    expect((await saved(page))?.nativeView).toBeUndefined();
    await lens(page, 'Footprint').click();
    await expect(page.getByRole('region', { name: 'Footprint', exact: true })).toBeVisible();
    await task(page, 'Market');
    await expect(lens(page, 'Footprint')).toHaveAttribute('aria-selected', 'true');
    await task(page, 'Research');
    await task(page, 'Microstructure');
    await expect(lens(page, 'Footprint')).toHaveAttribute('aria-selected', 'true');
    await expect.poll(async () => (await saved(page))?.nativeView).toBe('footprint');
    await expect(page.getByRole('navigation', { name: 'Workspace layout', exact: true }).getByRole('status')).not.toContainText('cannot be saved');
    await sameOwner(page, frame, writes);
    expect(pageErrors).toEqual([]);
    expect(crashed).toBe(false);
  });
});

test('four lenses and safe directory handoffs use existing owners without operational actions', async ({ page }) => {
  const frame = await pinnedDemo(page);
  const writes = [...ledgers.get(page)!.writes];
  await expect(tabs(page).getByRole('tab')).toHaveCount(6);
  for (const [index, name] of ['Price action', 'Resting', 'Executed', 'Footprint', 'Liquidity & flow', 'Native book & tape'].entries()) {
    await expect(tabs(page).getByRole('tab').nth(index)).toHaveAccessibleName(name);
  }
  for (const name of ['Price action', 'Resting', 'Executed', 'Footprint'] as const) {
    await lens(page, name).click();
    await expect(lens(page, name)).toHaveAttribute('aria-selected', 'true');
    if (name === 'Price action') await expect(page.getByTestId('price-chart')).toBeVisible();
    if (name === 'Resting') {
      await expect(pane(page, 'heatmap').getByTestId('market-charts')).toHaveAttribute('data-mode', 'heatmap');
      await paintedGrid(page, 'heatmap', frame);
    }
    if (name === 'Executed') {
      await expect(pane(page, 'heatmap')).toBeVisible();
      await expect(pane(page, 'heatmap').getByTestId('market-charts')).toHaveAttribute('data-mode', 'profile');
      await paintedGrid(page, 'heatmap', frame);
    }
    if (name === 'Footprint') await expect(page.getByRole('region', { name: 'Footprint', exact: true })).toBeVisible();
    await task(page, 'Research');
    await page.getByRole('button', { name: 'Function directory', exact: true }).click();
    const directory = page.getByRole('dialog', { name: 'Function directory', exact: true });
    const search = directory.getByRole('combobox', { name: 'Search functions', exact: true });
    await search.fill(name);
    await search.press('Enter');
    await expect(directory).toBeHidden();
    await expect(page.getByRole('main', { name: 'Market', exact: true })).toBeVisible();
    await expect(lens(page, name)).toHaveAttribute('aria-selected', 'true');
    await sameOwner(page, frame, writes);
  }
});

test('native side evidence matches the pinned DTO and preserves independent freezes across projection, placement and task changes', async ({ page }) => {
  const frame = await pinnedDemo(page);
  await nativeSide(page).selectOption('native');
  await expect(nativeSide(page)).toHaveValue('native');
  const grouping = page.getByRole('combobox', { name: 'DOM price grouping', exact: true });
  await grouping.selectOption('');
  await expect(grouping).toHaveValue('');
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  const native = await page.request.post('/api/v1/ladder', { ...fixtureHttp, data: { session_id: frame.session_id, generation: frame.generation, rows: 15 } });
  expect(native.ok()).toBe(true);
  const authoritative = await native.json() as GroupedLadder;
  expect(authoritative.instrument_id).toBe(coinbase);
  expect(authoritative.eligible).toBe(true);
  expect(authoritative.summary).not.toBeNull();
  expect(authoritative.summary!.best_bid).toBe(frame.book!.bids[0]!.price);
  expect(authoritative.summary!.best_ask).toBe(frame.book!.asks[0]!.price);
  expect(await ladderEvidence(page)).toEqual(authoritative);
  const touch = page.locator('.dom-touch-strip .number');
  await expect(touch).toHaveText([authoritative.summary!.best_bid, authoritative.summary!.best_ask]);
  await expect(touch.nth(0)).toHaveAttribute('title', authoritative.summary!.best_bid);
  await expect(touch.nth(1)).toHaveAttribute('title', authoritative.summary!.best_ask);
  await expect(page.locator('.dom-native-spread')).toContainText(authoritative.summary!.spread);
  const latest = frame.analytics!.tape.at(-1)!;
  expect(latest).toBeDefined();
  expect(await printedEvidence(page, latest)).toEqual({ print: latest, source: frame.source });
  const writes = [...ledgers.get(page)!.writes];
  await page.getByRole('button', { name: 'Freeze DOM', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Freeze tape', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await page.getByRole('button', { name: 'Freeze tape', exact: true }).click();
  const snapshot = await ladderEvidence(page);
  await nativeSide(page).selectOption('display');
  await expect(page.getByRole('region', { name: 'Order Book', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Time & Sales', exact: true })).toBeVisible();
  await expect(page.getByTestId('grouped-ladder')).toBeHidden();
  await nativeSide(page).selectOption('native');
  for (const name of ['Resting', 'Native book & tape', 'Executed', 'Price action'] as const) {
    await lens(page, name).click();
    await expect(page.getByTestId('grouped-ladder')).toHaveCount(1);
    await expect(page.getByTestId('grouped-ladder')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Unfreeze DOM', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('button', { name: 'Resume tape', exact: true })).toHaveAttribute('aria-pressed', 'true');
    expect(await ladderEvidence(page)).toEqual(snapshot);
    expect(await printedEvidence(page, latest)).toEqual({ print: latest, source: frame.source });
  }
  await task(page, 'Research');
  await expect(page.getByTestId('grouped-ladder')).toBeHidden();
  await task(page, 'Microstructure');
  await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
  expect(await ladderEvidence(page)).toEqual(snapshot);
  await page.getByRole('button', { name: 'Edit layout', exact: true }).click();
  await page.getByRole('button', { name: 'Remove Chart', exact: true }).click();
  await page.getByRole('button', { name: 'Finish editing', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Chart panel', exact: true })).toHaveCount(0);
  await expect(nativeSide(page)).toHaveValue('native');
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  expect(await ladderEvidence(page)).toEqual(snapshot);
  expect(await printedEvidence(page, latest)).toEqual({ print: latest, source: frame.source });
  await page.getByRole('button', { name: 'Edit layout', exact: true }).click();
  await page.getByRole('combobox', { name: 'Add panel', exact: true }).selectOption('chart');
  await page.getByRole('button', { name: 'Add panel', exact: true }).click();
  await page.getByRole('button', { name: 'Finish editing', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Chart panel', exact: true })).toBeVisible();
  await expect(lens(page, 'Price action')).toHaveAttribute('aria-selected', 'true');
  expect(await ladderEvidence(page)).toEqual(snapshot);
  await page.getByRole('button', { name: 'Resume tape', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Freeze tape', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByRole('button', { name: 'Unfreeze DOM', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await sameOwner(page, frame, writes);
});

test('native footprint and directly reachable measurement inspect successful paints without future-prefix leakage', async ({ page }) => {
  let frame = await pinnedDemo(page);
  const writes = [...ledgers.get(page)!.writes];
  await lens(page, 'Footprint').click();
  await page.getByRole('button', { name: 'Native footprint', exact: true }).click();
  const flow = pane(page, 'flow');
  await expect(flow).toBeVisible();
  await expect(flow.getByTestId('market-charts')).toHaveAttribute('data-mode', 'footprint');
  const grid = await paintedGrid(page, 'flow', frame);
  expect(grid.instrument_id).toBe(coinbase);
  expect(grid.generation).toBe(frame.generation);
  expect(grid.footprints.length).toBeGreaterThan(0);
  for (const trade of grid.trades) expect(BigInt(trade.asof.ingest_ordinal)).toBeLessThanOrEqual(BigInt(frame.replay!.cursor.ordinal));
  const exact = flow.getByRole('button', { name: 'Exact measurement', exact: true });
  await expect(exact).toBeVisible();
  await exact.focus();
  await exact.press('Enter');
  const readout = flow.locator('.m4-chart-readout');
  await expect(readout).toHaveAttribute('open', '');
  const chart = flow.getByTestId('market-charts');
  const first = Number(await chart.getAttribute('data-row-first'));
  const count = Number(await chart.getAttribute('data-row-count'));
  const prices = grid.prices.slice(first, first + count);
  const cell = grid.footprints.find(item => prices.includes(item.price) && grid.columns.some(column => column.time_ns === item.time_ns));
  if (!cell) throw new Error('Pinned native footprint requires a returned cell inside the successfully painted crop');
  const selectedTime = flow.getByRole('combobox', { name: 'Exact sampled time', exact: true });
  const selectedPrice = flow.getByRole('combobox', { name: 'Exact visible price row', exact: true });
  await selectedTime.selectOption(cell.time_ns);
  await selectedPrice.selectOption(cell.price);
  const row = readout.getByRole('row').filter({ has: page.getByRole('rowheader', { name: cell.price, exact: true }) });
  await expect(row.locator('td')).toHaveText([cell.sell_base, cell.buy_base, cell.unknown_base]);
  const inspector = flow.locator('.m4-chart-inspector');
  const plot = flow.locator('.m4-chart-plot');
  const separator = flow.getByRole('separator', { name: 'Exact measurement width', exact: true });
  const detailWidth = (await inspector.boundingBox())!.width;
  const plotWidth = (await plot.boundingBox())!.width;
  await separator.press('ArrowLeft');
  await expect.poll(async () => (await inspector.boundingBox())!.width).toBeGreaterThan(detailWidth);
  await expect.poll(async () => (await plot.boundingBox())!.width).toBeLessThan(plotWidth);
  await separator.press('ArrowRight');
  await expect.poll(async () => (await inspector.boundingBox())!.width).toBeCloseTo(detailWidth, 0);
  const seam = (await separator.boundingBox())!;
  await page.mouse.move(seam.x + seam.width / 2, seam.y + 20);
  await page.mouse.down();
  await page.mouse.move(seam.x + seam.width / 2 - 20, seam.y + 20);
  await page.mouse.up();
  await expect.poll(async () => (await inspector.boundingBox())!.width).toBeGreaterThan(detailWidth);
  await expect(selectedTime).toHaveValue(cell.time_ns);
  await expect(selectedPrice).toHaveValue(cell.price);
  await flow.getByRole('button', { name: 'Close Chart Inspector', exact: true }).click();
  await expect(readout.locator('table')).toHaveCount(0);
  await exact.click();
  await expect(selectedTime).toHaveValue(cell.time_ns);
  await expect(selectedPrice).toHaveValue(cell.price);
  await expect(row.locator('td')).toHaveText([cell.sell_base, cell.buy_base, cell.unknown_base]);
  await sameOwner(page, frame, writes);

  await lens(page, 'Resting').click();
  const resting = pane(page, 'heatmap');
  await paintedGrid(page, 'heatmap', frame);
  const overlay = resting.getByRole('checkbox', { name: 'Observed price overlay', exact: true });
  await expect(overlay).toBeVisible();
  await overlay.check();
  await expect(resting.getByRole('status', { name: 'Observed price overlay status', exact: true })).toContainText(/Compatible · [1-9]\d* observed bucket closes/);
  await overlay.uncheck();
  await expect(resting.getByRole('status', { name: 'Observed price overlay status', exact: true })).toContainText('Off');
  await sameOwner(page, frame, writes);

  frame = await seek(page, '0');
  const reset = await paintedGrid(page, 'heatmap', frame);
  expect(reset.generation).toBe(frame.generation);
  expect(BigInt(reset.end_ns)).toBeLessThanOrEqual(BigInt(reset.now_ns));
  expect(reset.trades).toHaveLength(0);
  expect(reset.footprints).toHaveLength(0);
  for (const column of reset.columns) {
    if (column.asof) expect(BigInt(column.asof.ingest_ordinal)).toBeLessThanOrEqual(BigInt(frame.replay!.cursor.ordinal));
  }
  await overlay.check();
  await expect(resting.getByRole('status', { name: 'Observed price overlay status', exact: true })).toContainText('Unavailable');
  await task(page, 'Research');
  await expect(resting).toBeHidden();
  await expect(flow).toBeHidden();
  const boundary = ledgers.get(page)!.requests.length;
  const stepped = next(page, 'replay');
  await page.getByRole('button', { name: 'Step', exact: true }).click();
  frame = await body<Frame>(stepped);
  await expect(page.locator('.cursor')).toContainText(`${frame.replay!.cursor.delivery_index} /`);
  const hiddenReads = ledgers.get(page)!.requests.slice(boundary).filter(request =>
    ['/api/v1/visualization', '/api/v1/ladder', '/api/v1/candles'].includes(new URL(request.url()).pathname));
  expect(hiddenReads).toEqual([]);
  await task(page, 'Market');
  await expect(lens(page, 'Resting')).toHaveAttribute('aria-selected', 'true');
  const resumed = await paintedGrid(page, 'heatmap', frame);
  expect(resumed.generation).toBe(frame.generation);
  expect(resumed.instrument_id).toBe(frame.selection.instrument_id);
  expect(ledgers.get(page)!.created).toHaveLength(ledgers.get(page)!.connectedOwnerCount);
  expect(ledgers.get(page)!.writes).toEqual([...writes, 'POST /api/v1/replay', 'POST /api/v1/replay']);
});

test('display precision preserves native monetary titles, original price selection and historical candle inspection', async ({ page }) => {
  const frame = await pinnedDemo(page);
  await nativeSide(page).selectOption('native');
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  const original = await ladderEvidence(page);
  const latest = frame.analytics!.tape.at(-1)!;
  expect(original.summary).not.toBeNull();
  const nativeBid = original.summary!.best_bid;
  const nativeAsk = original.summary!.best_ask;
  const priceChart = page.getByTestId('price-chart');
  await priceChart.getByRole('button', { name: 'Session trades', exact: true }).click();
  const minuteResponse = page.waitForResponse(response => {
    if (new URL(response.url()).pathname !== '/api/v1/candles' || response.request().method() !== 'POST') return false;
    const input = response.request().postDataJSON() as Pick<CandleHistory, 'session_id' | 'generation' | 'interval' | 'source' | 'instrument_ids'>;
    return input.session_id === frame.session_id && input.generation === frame.generation
      && input.interval === '1m' && input.source === 'session_trades'
      && input.instrument_ids.length === 1 && input.instrument_ids[0] === coinbase;
  });
  await page.getByRole('combobox', { name: 'All candle intervals', exact: true }).selectOption('1m');
  const minute = await body<CandleHistory>(minuteResponse);
  expect(minute.session_id).toBe(frame.session_id);
  expect(minute.generation).toBe(frame.generation);
  expect(minute.instrument_id).toBe(coinbase);
  expect(minute.scope).toBe('primary');
  expect(minute.interval).toBe('1m');
  expect(minute.source).toBe('session_trades');
  expect(minute.candles).toHaveLength(2);
  await expect(priceChart).toHaveAttribute('data-presented-interval', '1m');
  await expect(priceChart).toHaveAttribute('data-presented-generation', frame.generation);
  const plot = priceChart.getByRole('group', { name: 'Price action chart', exact: true });
  await plot.focus();
  await plot.press('ArrowLeft');
  await expect(priceChart).toHaveAttribute('data-inspected-start-ns', /^\d+$/);
  await expect(priceChart).toHaveAttribute('data-inspection', 'historical');
  const selected = await priceChart.getAttribute('data-inspected-start-ns');
  expect(selected).toBe(minute.candles[0]!.start_ns);
  const originalTitles = await priceChart.locator('.price-chart__legend dd').evaluateAll(nodes => nodes.map(node => node.getAttribute('title')));
  expect(originalTitles).toHaveLength(5);
  expect(originalTitles.slice(0, 4)).toEqual([
    minute.candles[0]!.open, minute.candles[0]!.high,
    minute.candles[0]!.low, minute.candles[0]!.close,
  ]);
  expect(originalTitles.every(value => value !== null)).toBe(true);
  const exactData = priceChart.locator('details').filter({ has: page.locator(':scope > summary').filter({ hasText: /^Exact candle data$/ }) });
  await disclose(exactData);
  const originalRows = await exactData.locator('tbody').innerText();
  expect(originalRows).not.toBe('');
  await exactData.locator(':scope > summary').click();
  const writes = [...ledgers.get(page)!.writes];
  for (const value of ['2', '4', '8', 'exact']) {
    const precision = page.locator('details.analytical-precision');
    await disclose(precision);
    await precision.getByRole('combobox', { name: 'Price display precision', exact: true }).selectOption(value);
    await precision.getByRole('combobox', { name: 'Quantity display precision', exact: true }).selectOption(value);
    await precision.locator(':scope > summary').click();
    const touch = page.locator('.dom-touch-strip .number');
    await expect(touch.nth(0)).toHaveAttribute('title', nativeBid);
    await expect(touch.nth(1)).toHaveAttribute('title', nativeAsk);
    if (value === 'exact') await expect(touch).toHaveText([nativeBid, nativeAsk]);
    else for (const number of await touch.all()) await expect(number).toHaveText(new RegExp(`^-?\\d+\\.\\d{${value}}$`));
    const originalPin = page.getByRole('button', { name: `Pin DOM price ${nativeBid}`, exact: true });
    await originalPin.click();
    await expect(originalPin).toHaveAttribute('aria-pressed', 'true');
    await originalPin.click();
    const printPrice = page.locator('.tape-panel').getByRole('button', { name: `Link trade price ${latest.trade.price}`, exact: true }).first();
    await expect(printPrice).toHaveAttribute('title', latest.trade.price);
    const printRow = page.locator('.tape-panel tr').filter({ has: page.getByRole('button', { name: `Inspect trade ${latest.trade.trade_id ?? latest.trade.dedup_key}`, exact: true }) });
    const quantity = printRow.locator('td.numeric').last();
    await expect(quantity).toHaveAttribute('title', latest.base_quantity!);
    if (value === 'exact') await expect(quantity).toHaveText(latest.base_quantity!);
    else await expect(quantity).toHaveText(new RegExp(`^-?\\d+\\.\\d{${value}}$`));
    expect(await printedEvidence(page, latest)).toEqual({ print: latest, source: frame.source });
    expect(await ladderEvidence(page)).toEqual(original);
    await expect(priceChart).toHaveAttribute('data-inspected-start-ns', selected!);
    expect(await priceChart.locator('.price-chart__legend dd').evaluateAll(nodes => nodes.map(node => node.getAttribute('title')))).toEqual(originalTitles);
    await disclose(exactData);
    expect(await exactData.locator('tbody').innerText()).toBe(originalRows);
    await exactData.locator(':scope > summary').click();
    await sameOwner(page, frame, writes);
  }
});

test('native instrument cutover clears frozen old-identity evidence without replacing the document owner', async ({ page }) => {
  const before = await pinnedDemo(page);
  await nativeSide(page).selectOption('native');
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  await page.getByRole('button', { name: 'Freeze DOM', exact: true }).click();
  await page.getByRole('button', { name: 'Freeze tape', exact: true }).click();
  await lens(page, 'Resting').click();
  const oldGrid = await paintedGrid(page, 'heatmap', before);
  await pane(page, 'heatmap').getByTestId('view-freeze').click();
  await expect(pane(page, 'heatmap').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
  const response = await page.request.get(`/api/v1/instruments?source_id=${encodeURIComponent(before.source.id)}&include_sources=false`, fixtureHttp);
  expect(response.ok()).toBe(true);
  const catalog = await response.json() as Catalog;
  const perpetual = catalog.instruments.find(item => item.venue === 'hyperliquid' && item.base.ticker === 'BTC');
  if (!perpetual) throw new Error('The native demo must expose its Hyperliquid BTC perpetual identity');
  expect(perpetual.quote.ticker).toBe('USDT');
  expect(perpetual.settlement?.ticker).toBe('USDC');
  const writes = [...ledgers.get(page)!.writes];
  await disclose(page.locator('details').filter({ has: page.locator(':scope > summary').filter({ hasText: /^Watchlist$/ }) }));
  await page.getByRole('searchbox', { name: 'Search instruments', exact: true }).fill('BTC');
  const selected = next(page, 'subscriptions');
  await page.getByTitle(perpetual.instrument_id, { exact: true }).click();
  const after = await body<Frame>(selected);
  expect(after.session_id).toBe(before.session_id);
  expect(after.selection.instrument_id).toBe(perpetual.instrument_id);
  await expect(page.getByRole('button', { name: 'Freeze DOM', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByRole('button', { name: 'Freeze tape', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await expect(pane(page, 'heatmap').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
  const current = await paintedGrid(page, 'heatmap', after);
  expect(current.view_id).not.toBe(oldGrid.view_id);
  expect(current.instrument_id).toBe(perpetual.instrument_id);
  const ladder = await ladderEvidence(page);
  expect(ladder.instrument_id).toBe(perpetual.instrument_id);
  expect(ladder.generation).toBe(after.generation);
  expect(ladder.quote_unit).toBe('USDT');
  expect(ladder.unit).toBe('BTC');
  await sameOwner(page, after, [...writes, 'POST /api/v1/subscriptions']);
});

test('fresh recommended native sides remain exact after chart removal and directory commands cannot recreate the chart', async ({ page }) => {
  const frame = await pinnedDemo(page);
  const writes = [...ledgers.get(page)!.writes];
  // Do not select Side evidence: this specifically exercises the unchosen
  // recommendation, not the already-covered explicit native override.
  await expect(nativeSide(page)).toHaveValue('native');
  await expect.poll(async () => (await saved(page))?.version).toBe(2);
  expect((await saved(page))?.nativeView).toBeUndefined();
  await page.getByRole('button', { name: 'Edit layout', exact: true }).click();
  await page.getByRole('button', { name: 'Remove Chart', exact: true }).click();
  await page.getByRole('button', { name: 'Finish editing', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Chart panel', exact: true })).toHaveCount(0);
  await expect(nativeSide(page)).toHaveValue('native');
  await expect(page.getByTestId('grouped-ladder')).toHaveCount(1);
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  await expect(page.locator('.tape-panel')).toHaveCount(1);
  await expect(page.locator('.tape-panel')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Order Book', exact: true })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Time & Sales', exact: true })).toHaveCount(0);
  const response = await page.request.post('/api/v1/ladder', {
    ...fixtureHttp,
    data: { session_id: frame.session_id, generation: frame.generation, rows: 15 },
  });
  expect(response.ok()).toBe(true);
  const authoritative = await response.json() as GroupedLadder;
  expect(authoritative.instrument_id).toBe(frame.selection.instrument_id);
  expect(authoritative.generation).toBe(frame.generation);
  expect(await ladderEvidence(page)).toEqual(authoritative);
  expect(authoritative.summary).not.toBeNull();
  await expect(page.locator('.dom-touch-strip .number')).toHaveText([
    authoritative.summary!.best_bid, authoritative.summary!.best_ask,
  ]);
  const latest = frame.analytics!.tape.at(-1)!;
  expect(latest).toBeDefined();
  expect(await printedEvidence(page, latest)).toEqual({ print: latest, source: frame.source });

  await page.getByRole('button', { name: 'Function directory', exact: true }).click();
  const directory = page.getByRole('dialog', { name: 'Function directory', exact: true });
  const search = directory.getByRole('combobox', { name: 'Search functions', exact: true });
  for (const name of ['Price action', 'Resting', 'Executed', 'Footprint']) {
    await search.fill(name);
    await expect(directory.getByRole('option')).toHaveCount(0);
    await search.press('Enter');
    await expect(directory).toBeVisible();
    await expect(search).toHaveValue(name);
    await expect(page.getByRole('region', { name: 'Chart panel', exact: true })).toHaveCount(0);
  }
  await search.press('Escape');
  await expect(directory).toBeHidden();
  await expect.poll(async () => (await saved(page))?.grid.cells.some(cell => cell.id === 'chart')).toBe(false);
  await expect(nativeSide(page)).toHaveValue('native');
  await expect(page.getByTestId('grouped-ladder')).toHaveCount(1);
  await expect(page.locator('.tape-panel')).toHaveCount(1);
  await sameOwner(page, frame, writes);
});

test.describe('native touch selection without hover', () => {
  test.use({ hasTouch: true });
  test('a linked DOM pin does not mask a touched drawn chart cell or become a new pin', async ({ page }) => {
    const frame = await pinnedDemo(page);
    const writes = [...ledgers.get(page)!.writes];
    await expect(nativeSide(page)).toHaveValue('native');
    await lens(page, 'Resting').click();
    const resting = pane(page, 'heatmap');
    await paintedGrid(page, 'heatmap', frame);
    await resting.getByTestId('view-freeze').click();
    await expect(resting.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
    await resting.getByRole('button', { name: 'Exact measurement', exact: true }).click();
    for (const link of [
      resting.getByRole('button', { name: 'Link Liquidity cursor', exact: true }),
      page.getByRole('button', { name: 'Link DOM cursor', exact: true }),
    ]) {
      if (await link.getAttribute('aria-pressed') !== 'true') await link.click();
      await expect(link).toHaveAttribute('aria-pressed', 'true');
    }
    const pin = page.getByTestId('grouped-ladder').getByRole('button', { name: /^Pin DOM price / }).first();
    const pinnedPrice = (await pin.getAttribute('aria-label'))!.slice('Pin DOM price '.length);
    await pin.focus();
    await pin.press('Enter');
    await expect(pin).toHaveAttribute('aria-pressed', 'true');
    const plot = resting.locator('.m4-chart-plot');
    await plot.scrollIntoViewIfNeeded();
    await plot.focus();
    const measurement = resting.getByTestId('native-measurement');
    await expect(measurement).toHaveAttribute('data-cursor-price', pinnedPrice);
    const previousTime = await measurement.getAttribute('data-time-ns');
    const grid = await paintedGrid(page, 'heatmap', frame);
    const chart = resting.getByTestId('market-charts');
    const first = Number(await chart.getAttribute('data-row-first'));
    const count = Number(await chart.getAttribute('data-row-count'));
    const targetRow = grid.prices.findIndex((price, index) => index >= first + 1
      && index < first + count - 1 && price !== pinnedPrice);
    expect(targetRow).toBeGreaterThanOrEqual(first);
    const candidates = grid.columns.filter(column => column.eligible && column.time_ns !== previousTime
      && BigInt(column.time_ns) >= BigInt(grid.start_ns) && BigInt(column.end_ns) <= BigInt(grid.end_ns));
    expect(candidates.length).toBeGreaterThan(0);
    const targetColumn = candidates[Math.floor(candidates.length / 2)]!;
    const targetPrice = grid.prices[targetRow]!;
    const bounds = (await plot.boundingBox())!;
    const area = plotArea(bounds.width, bounds.height);
    const midpoint = (BigInt(targetColumn.time_ns) + BigInt(targetColumn.end_ns)) / 2n;
    const fraction = Number(midpoint - BigInt(grid.start_ns)) / Number(BigInt(grid.end_ns) - BigInt(grid.start_ns));
    const x = bounds.x + area.x + fraction * area.width;
    const y = bounds.y + area.y + (1 - (targetRow - first + 0.5) / count) * area.height;
    // Native touchscreen input produces no preceding hover/pointer-move step;
    // keyboard focus above only activates this existing pane owner.
    await page.touchscreen.tap(x, y);
    await expect(measurement).toHaveAttribute('data-drawn-view-id', grid.view_id);
    await expect(measurement).toHaveAttribute('data-time-ns', targetColumn.time_ns);
    await expect(measurement).toHaveAttribute('data-price', targetPrice);
    await expect(measurement).toHaveAttribute('data-cursor-price', targetPrice);
    await expect(measurement).toHaveAttribute('data-row', String(targetRow));
    await expect(resting.getByRole('combobox', { name: 'Exact sampled time', exact: true })).toHaveValue(targetColumn.time_ns);
    await expect(resting.getByRole('combobox', { name: 'Exact visible price row', exact: true })).toHaveValue(targetPrice);
    const selectedRow = resting.locator('.m4-chart-readout').getByRole('row')
      .filter({ has: page.getByRole('rowheader', { name: targetPrice, exact: true }) });
    await expect(selectedRow.locator('td')).toHaveText([
      targetColumn.cells[targetRow]![0] ?? 'Unknown', targetColumn.cells[targetRow]![1] ?? 'Unknown',
    ]);
    await expect(pin).toHaveAttribute('aria-pressed', 'true');
    // A separate cancelled trusted contact must not navigate the frozen view.
    const touch = await page.context().newCDPSession(page);
    let touching = false;
    try {
      await touch.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y, id: 1 }] });
      touching = true;
      await touch.send('Input.dispatchTouchEvent', { type: 'touchCancel', touchPoints: [] });
      touching = false;
      await expect(chart).toHaveAttribute('data-start-ns', grid.start_ns);
      await expect(chart).toHaveAttribute('data-end-ns', grid.end_ns);
      await expect(chart).toHaveAttribute('data-price-min', grid.price_min);
      await expect(pin).toHaveAttribute('aria-pressed', 'true');
      await expect(page.getByTestId('grouped-ladder').locator('.dom-pinned')).toHaveCount(1);
      await expect(page.getByTestId('grouped-ladder').locator('.dom-pinned')).toHaveAttribute('data-price', pinnedPrice);
      await expect(resting.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
      await sameOwner(page, frame, writes);
    } finally {
      if (touching) await touch.send('Input.dispatchTouchEvent', { type: 'touchCancel', touchPoints: [] });
      await touch.detach();
    }
  });
});
