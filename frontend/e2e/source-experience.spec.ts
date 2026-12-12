import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';
import type { Catalog, Frame } from '../src/api';
import { drainRoutes, trackedRoute } from './route-lifecycle';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';

test.afterEach(async () => { await drainRoutes(); });

// Real server sessions only: these checks do not substitute live frames or trades.
const preferenceKey = 'limit-orderbook.workspace.v1';
const creation = (page: Page) => page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
async function demoCatalog(page: Page) {
  const catalog = await readFixtureCatalog(page.request);
  const demo = catalog.sources.find(source => source.mode === 'demo');
  expect(demo).toBeDefined();
  return { catalog, demo: demo! };
}

async function openIncident(page: Page) {
  const disclosure = page.locator('details.session-incident');
  if (await disclosure.getAttribute('open') === null) await disclosure.locator(':scope > summary').click();
  await expect(page.getByTestId('terminal-incident')).toBeVisible();
}

test('startup loads only the source directory and selected metadata; status refresh retains conditional metadata', async ({ page }) => {
  const { demo } = await demoCatalog(page);
  const instrumentUrls: string[] = [];
  const metadataStatuses: number[] = [];
  let changeStatus = false;
  let directoryRefreshes = 0;
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/v1/instruments') instrumentUrls.push(request.url());
  });
  page.on('response', response => {
    if (new URL(response.url()).pathname === '/api/v1/instruments') metadataStatuses.push(response.status());
  });
  await trackedRoute(page, '**/api/v1/sources', async route => {
    const response = await route.fetch({ headers: { ...route.request().headers(), 'if-none-match': '' } });
    const directory = await response.json() as Catalog;
    expect(directory.instruments).toEqual([]);
    if (changeStatus) {
      directory.sources = directory.sources.map(source => ({ ...source, reasons: [...source.reasons, 'fault_injected_directory_only_change'] }));
      directoryRefreshes++;
    }
    const headers = response.headers();
    delete headers.etag;
    delete headers['content-length'];
    await route.fulfill({ response, headers, json: directory });
  });
  const created = creation(page);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const frame = await (await created).json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  expect(instrumentUrls).toHaveLength(1);
  expect(metadataStatuses).toEqual([200]);
  changeStatus = true;
  await expect.poll(() => directoryRefreshes).toBeGreaterThan(0);
  await expect.poll(() => metadataStatuses.length).toBeGreaterThan(1);
  expect(metadataStatuses.slice(1).every(status => status === 304)).toBe(true);
  for (const url of instrumentUrls) {
    expect(new URL(url).searchParams.get('source_id')).toBe(demo.id);
    expect(new URL(url).searchParams.get('include_sources')).toBe('false');
  }
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true }).click();
  await expect(page.locator('.diagnostics')).toBeVisible();
  await expect(page.locator('.diagnostics')).toContainText('fault_injected_directory_only_change');
  const retained = await (await page.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp)).json() as Frame;
  expect(retained.selection).toEqual(frame.selection);
  expect(retained.generation).toBe(frame.generation);
});

test('diagnostics recovery inspection separates provider scope without resetting session ownership', async ({ page }) => {
  const { demo } = await demoCatalog(page);
  const mutations: string[] = [];
  page.on('request', request => {
    if (request.method() === 'POST' && /\/api\/v1\/(?:subscriptions|replay|paper\/|recordings)/.test(request.url())) mutations.push(request.url());
  });
  const created = creation(page);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const initial = await (await created).json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  await openIncident(page);
  await page.getByTestId('terminal-incident').getByRole('button', { name: /^Diagnostics/ }).click();
  const diagnostics = page.locator('.diagnostics');
  await expect(page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(diagnostics).toBeVisible();
  await expect(diagnostics).toContainText('Selected-market evidence reasons');
  await expect(diagnostics).toContainText('Analytical queue overflow is loss of analytical history');
  await expect(diagnostics).toContainText('reconnecting cannot recover missing observations or fix capacity');
  await expect(diagnostics).toContainText('Reselection starts fresh observed history, not recovery of the missing period');
  await expect(diagnostics).toContainText('inspect paper and capture state before any deliberate reselection');
  await expect(diagnostics.getByRole('button', { name: /reconnect|reset|recover|reselect/i })).toHaveCount(0);
  const providers = diagnostics.locator('.all-provider-diagnostics');
  await providers.getByText('All-provider availability diagnostics', { exact: true }).click();
  await expect(providers).toContainText('not selected-market health');
  await expect(providers).toContainText('HTTP 451 means the provider reports unavailability for legal reasons');
  await expect(providers).toContainText('HTTP 403 means the provider refused access');
  await expect(providers).toContainText('Neither response alone identifies your location');
  await providers.getByText('Available source descriptors & raw provider reasons', { exact: true }).click();
  await expect(providers.locator('pre').last()).toBeVisible();
  await expect(providers.locator('pre').last()).toContainText('"reasons":');
  await page.getByText('Source & instrument details', { exact: true }).click();
  await expect(page.getByTestId('selected-market-reasons')).toBeVisible();
  await expect(page.getByTestId('selected-market-reasons').locator('.all-provider-diagnostics')).toHaveCount(0);
  const retained = await (await page.request.get(`/api/v1/sessions/${initial.session_id}`, fixtureHttp)).json() as Frame;
  expect(retained.session_id).toBe(initial.session_id);
  expect(retained.generation).toBe(initial.generation);
  expect(retained.selection).toEqual(initial.selection);
  expect(retained.replay?.cursor).toEqual(initial.replay?.cursor);
  expect(mutations).toEqual([]);
});

test('paused fixture supports scale recovery and independent replay controls', async ({ page, context }) => {
  const { demo } = await demoCatalog(page);
  let plays = 0;
  page.on('request', request => {
    if (request.url().endsWith('/api/v1/replay') && request.method() === 'POST' && request.postDataJSON().action === 'play') plays++;
  });
  const created = creation(page);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const frame = await (await created).json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.getByTestId('grouped-ladder').locator('tr.bid').first()).toBeInViewport();
  await expect(page.getByTestId('grouped-ladder').locator('tr.ask').last()).toBeInViewport();
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
  const primary = page.getByTestId('chart-pane-heatmap');
  await expect(primary).toBeVisible();
  const secondary = page.getByTestId('chart-pane-flow');
  await expect(secondary).toBeVisible();
  // Choose distinct native buckets so responses remain attributable when the
  // primary changes to footprint; native requests have no presentation pane ID.
  await primary.getByLabel('Time bucket', { exact: true }).selectOption('1000000000');
  const secondaryReady = page.waitForResponse(response => response.url().endsWith('/api/v1/visualization')
    && response.request().method() === 'POST' && response.request().postDataJSON().rows === 32
    && response.request().postDataJSON().bucket_ns === '5000000000');
  await secondary.getByLabel('Time bucket', { exact: true }).selectOption('5000000000');
  expect((await secondaryReady).ok()).toBe(true);
  expect(frame.status).toBe('paused');
  await expect(page.getByTestId('terminal-incident')).toHaveAttribute('data-incident', 'synthetic');
  await openIncident(page);
  await expect(page.getByTestId('terminal-incident').getByRole('button', { name: 'Play synthetic demo', exact: true })).toBeEnabled();
  await page.locator('details.session-incident > summary').click();
  expect(plays).toBe(0);
  const aggregation = primary.getByLabel('Price aggregation');
  await expect(aggregation.locator('option').nth(1)).toBeAttached();
  const explicitStep = await aggregation.locator('option').nth(1).getAttribute('value') ?? await aggregation.locator('option').nth(1).textContent();
  const explicit = page.waitForResponse(response => response.url().endsWith('/api/v1/visualization')
    && response.request().method() === 'POST' && response.request().postDataJSON().rows === 128
    && response.request().postDataJSON().bucket_ns === '1000000000'
    && response.request().postDataJSON().price_step === explicitStep);
  await aggregation.selectOption(explicitStep!);
  const narrow = await (await explicit).json();
  expect(Number(narrow.price_min) + narrow.rows * Number(narrow.price_step)).toBeLessThan(Number(frame.book!.asks[0].price));
  const footprintResponse = page.waitForResponse(response => response.url().endsWith('/api/v1/visualization')
    && response.request().method() === 'POST' && response.request().postDataJSON().rows === 32
    && response.request().postDataJSON().bucket_ns === '1000000000'
    && response.request().postDataJSON().price_step === explicitStep);
  await primary.getByLabel('Chart mode', { exact: true }).selectOption('footprint');
  const footprint = await (await footprintResponse).json();
  expect(footprint.price_step).toBe(narrow.price_step);
  expect(footprint.trades).toEqual(narrow.trades);
  const automatic = page.waitForResponse(response => response.url().endsWith('/api/v1/visualization')
    && response.request().method() === 'POST' && response.request().postDataJSON().rows === 32
    && response.request().postDataJSON().bucket_ns === '1000000000'
    && response.request().postDataJSON().recenter === true && response.request().postDataJSON().price_step === undefined);
  await aggregation.selectOption('');
  const refit = await (await automatic).json();
  expect(Number(refit.price_min)).toBeLessThanOrEqual(Number(frame.book!.bids[0].price));
  expect(Number(refit.price_min) + refit.rows * Number(refit.price_step)).toBeGreaterThan(Number(frame.book!.asks[0].price));
  expect((await (await page.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp)).json() as Frame).status).toBe('paused');

  const second = await context.newPage();
  const secondCreated = creation(second);
  await second.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const other = await (await secondCreated).json() as Frame;
  expect(other.session_id).not.toBe(frame.session_id);
  const play = page.waitForResponse(response => response.url().endsWith('/api/v1/replay') && response.request().postDataJSON().action === 'play');
  await openIncident(page);
  await page.getByRole('button', { name: 'Play synthetic demo', exact: true }).click();
  expect((await (await play).json() as Frame).status).toBe('playing');
  expect((await (await page.request.get(`/api/v1/sessions/${other.session_id}`, fixtureHttp)).json() as Frame).status).toBe('paused');
  await expect(second.locator('.cursor')).toContainText(`${other.replay!.cursor.delivery_index} /`);
  expect(plays).toBe(1);
  await second.close();
});

test('missing URL source never opens demo and explicit recovery persists the source choice', async ({ page }) => {
  const { demo } = await demoCatalog(page);
  let sessions = 0;
  page.on('request', request => { if (request.url().endsWith('/api/v1/sessions') && request.method() === 'POST') sessions++; });
  await page.goto('/?source=missing-source-regression');
  const incident = page.getByTestId('terminal-incident');
  await expect(incident).toHaveCount(1);
  await expect(incident).toHaveAttribute('data-incident', 'terminal');
  await openIncident(page);
  await expect(incident).toContainText('Requested source is missing from the source directory.');
  await expect(incident).toContainText('Choose an available source explicitly; no substitute was selected.');
  await expect(incident.getByRole('button', { name: 'Reconnect', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Reconnect terminal', exact: true })).toBeDisabled();
  await expect(incident.getByRole('button', { name: 'Choose source', exact: true })).toBeEnabled();
  await expect(page.locator('.source-banner > strong')).toHaveText('NO ADMITTED SESSION');
  expect(sessions).toBe(0);
  await incident.getByRole('button', { name: /^Diagnostics/ }).click();
  await expect(page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('.diagnostics')).toBeVisible();
  const exactCauses = page.getByRole('region', { name: 'System', exact: true })
    .getByText('All terminal incidents and exact causes', { exact: true }).locator('..').locator('pre');
  await expect(exactCauses).toBeVisible();
  await expect(exactCauses).toContainText('missing-source-regression');
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.getByTestId('grouped-ladder')).toHaveCount(0);
  expect(sessions).toBe(0);
  await openIncident(page);
  await incident.getByRole('button', { name: 'Choose source', exact: true }).click();
  await expect(page.getByLabel('Data source')).toBeVisible();
  await expect(page.getByLabel('Data source')).toBeEnabled();
  expect(sessions).toBe(0);
  const created = creation(page);
  await page.getByLabel('Data source').selectOption(demo.id);
  await page.locator('.workspace-configuration > summary').click();
  expect((await (await created).json() as Frame).source.id).toBe(demo.id);
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), preferenceKey)).toMatchObject({ source: { id: demo.id, mode: 'demo' }, sourceExplicit: true });
  expect(new URL(page.url()).searchParams.get('source')).toBe(demo.id);
  const reloaded = creation(page);
  await page.reload();
  expect((await (await reloaded).json() as Frame).source.id).toBe(demo.id);
});

test('explicit source refusal persists no departed product, including reload before any new frame', async ({ page }) => {
  const { catalog, demo } = await demoCatalog(page);
  const refusedSource = { ...demo, id: 'refused-source-regression', label: 'Refused source regression' };
  const creations: { source_id?: string; instrument_id?: string }[] = [];
  await trackedRoute(page, '**/api/v1/sources', async route => {
    const response = await route.fetch({ headers: { ...route.request().headers(), 'if-none-match': '' } });
    const directory = await response.json() as Catalog;
    await route.fulfill({ response, json: { ...directory, sources: [...directory.sources, refusedSource] } });
  });
  await page.route('**/api/v1/instruments?*', async route => {
    if (new URL(route.request().url()).searchParams.get('source_id') !== refusedSource.id) return route.continue();
    await route.fulfill({ json: { ...catalog, sources: [] } });
  });
  await page.route('**/api/v1/sessions', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    const input = route.request().postDataJSON() as { source_id?: string; instrument_id?: string };
    creations.push(input);
    if (input.source_id !== refusedSource.id) return route.continue();
    await route.fulfill({ status: 409, json: { detail: 'Controlled source admission refusal; no session created.' } });
  });
  const created = creation(page);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const initial = await (await created).json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), preferenceKey))
    .toMatchObject({ instrument: initial.selection.instrument_id });
  const refused = creation(page);
  await page.locator('.workspace-configuration > summary').click();
  await page.getByLabel('Data source').selectOption(refusedSource.id);
  expect((await refused).status()).toBe(409);
  await expect(page.locator('.status')).toContainText('Selection unavailable');
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), preferenceKey))
    .toMatchObject({ source: { id: refusedSource.id, mode: demo.mode }, sourceExplicit: true, instrument: '' });
  expect(creations).toHaveLength(2);
  expect(creations[1]).not.toHaveProperty('instrument_id');
  const restored = creation(page);
  await page.reload();
  expect((await restored).status()).toBe(409);
  await expect(page.locator('.status')).toContainText('Selection unavailable');
  expect(creations).toHaveLength(3);
  expect(creations[2]).toMatchObject({ source_id: refusedSource.id });
  expect(creations[2]).not.toHaveProperty('instrument_id');
  await expect(page.getByRole('button', { name: 'Instrument: Choose an exact market', exact: true })).toBeVisible();
});

test('admitted owner awaiting its first stream cannot create another owner through the market picker', async ({ page }) => {
  const { catalog, demo } = await demoCatalog(page);
  let creates = 0;
  let deletes = 0;
  let release: (() => void) | undefined;
  const firstStreamHeld = Promise.withResolvers<void>();
  // Let navigation and React mount run normally. The socket gate holds evidence
  // first; only pause timers after admission and its awaiting-stream UI commit.
  await page.clock.install();
  await page.routeWebSocket('**/api/v1/stream?*', client => {
    const server = client.connectToServer();
    let held = true;
    let latest: string | Buffer | null = null;
    server.onMessage(message => {
      if (held) {
        latest = message;
        firstStreamHeld.resolve();
      } else client.send(message);
    });
    release = () => {
      held = false;
      if (latest !== null) client.send(latest);
    };
  });
  page.on('request', request => {
    if (request.url().endsWith('/api/v1/sessions') && request.method() === 'POST') creates++;
    if (new URL(request.url()).pathname.startsWith('/api/v1/sessions/') && request.method() === 'DELETE') deletes++;
  });
  const created = creation(page);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const initial = await (await created).json() as Frame;
  await firstStreamHeld.promise;
  await expect(page.locator('.status')).toContainText('Awaiting stream evidence');
  await expect(page.getByRole('button', { name: /^Instrument:/ })).toBeVisible();
  // The emulated browser clock and the runner's wall clock need not agree.
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 250));
  const current = catalog.instruments.find(item => item.instrument_id === initial.selection.instrument_id);
  expect(current).toBeDefined();
  const alternative = catalog.instruments.find(item => item.instrument_id !== current!.instrument_id && item.market_type === current!.market_type);
  expect(alternative).toBeDefined();
  await page.getByRole('button', { name: /^Instrument:/ }).click();
  await page.getByRole('combobox', { name: 'Search instrument', exact: true }).fill(alternative!.instrument_id);
  const option = page.getByRole('listbox', { name: 'Instrument', exact: true }).getByRole('option');
  await expect(option).toHaveCount(1);
  await expect(option).toBeDisabled();
  // A real pointer hit on a disabled option must be inert, as must Enter.
  const bounds = await option.boundingBox();
  expect(bounds).not.toBeNull();
  await page.mouse.click(bounds!.x + bounds!.width / 2, bounds!.y + bounds!.height / 2);
  await page.getByRole('combobox', { name: 'Search instrument', exact: true }).press('Enter');
  await expect(option).toBeDisabled();
  await expect(page.locator('.status')).toContainText('Awaiting stream evidence');
  expect(creates).toBe(1);
  expect(deletes).toBe(0);
  release!();
  await page.clock.resume();
  await expect(page.locator('.status')).toContainText('Connected');
  await expect(option).toBeEnabled();
  const selected = page.waitForResponse(response => response.url().endsWith('/api/v1/subscriptions') && response.request().method() === 'POST');
  await option.click();
  const next = await (await selected).json() as Frame;
  expect(next.session_id).toBe(initial.session_id);
  expect(next.selection.instrument_id).toBe(alternative!.instrument_id);
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), preferenceKey))
    .toMatchObject({ instrument: alternative!.instrument_id });
  expect(creates).toBe(1);
  expect(deletes).toBe(0);
});

test('explicit saved paused demo survives a server live preference and URL override wins saved source', async ({ page }) => {
  const { demo } = await demoCatalog(page);
  const savedView = { paused: true, range: { start_ns: '0', end_ns: '1000000000' }, follow: false, priceStep: '100', priceOffset: 7 };
  await page.addInitScript(({ key, id, view }) => localStorage.setItem(key, JSON.stringify({
    version: 1, source: { id, mode: 'demo' }, sourceExplicit: true,
    ...view, secondary: view, domPriceStep: '100', domFrozen: true, tapeFrozen: true,
  })), { key: preferenceKey, id: demo.id, view: savedView });
  const created = creation(page);
  await page.goto('/');
  const frame = await (await created).json() as Frame;
  expect(frame.source.id).toBe(demo.id);
  expect(frame.status).toBe('paused');
  await expect(page.locator('.status')).toContainText('Connected');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
  await expect(page.getByTestId('chart-pane-heatmap').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('chart-pane-flow').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), preferenceKey))
    .toMatchObject({ ...savedView, secondary: savedView, domPriceStep: '100', domFrozen: true, tapeFrozen: true });
  const reloaded = creation(page);
  await page.reload();
  const restored = await (await reloaded).json() as Frame;
  expect(restored.source.id).toBe(demo.id);
  await expect(page.locator('.status')).toContainText('Connected');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), preferenceKey))
    .toMatchObject({ ...savedView, secondary: savedView, domPriceStep: '100', domFrozen: true, tapeFrozen: true });
  // A replacement in this document must not inherit the old evidence fence.
  const reconnected = creation(page);
  await page.getByLabel('Reconnect terminal').click();
  const replacement = await (await reconnected).json() as Frame;
  expect(replacement.session_id).not.toBe(restored.session_id);
  await expect(page.locator('.status')).toContainText('Connected');
  await expect(page.getByTestId('chart-pane-heatmap').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByTestId('chart-pane-flow').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), preferenceKey))
    .toMatchObject({ paused: false, range: null, follow: true, domFrozen: false, tapeFrozen: false,
      secondary: { paused: false, range: null, follow: true } });
  await page.goto('/?source=missing-explicit-override');
  await expect(page.getByTestId('terminal-incident')).toHaveAttribute('data-incident', 'terminal');
  await expect(page.getByRole('button', { name: 'Play synthetic demo', exact: true })).toHaveCount(0);
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.getByTestId('grouped-ladder')).toHaveCount(0);
});

for (const resolution of ['URL override', 'server preference'] as const) {
  test(`${resolution} clears another source's saved ranges, scales and freezes on first attachment`, async ({ page }) => {
    const { catalog, demo } = await demoCatalog(page);
    const expectedSource = resolution === 'URL override' ? demo.id : catalog.preferred_source_id ?? demo.id;
    const savedView = { paused: true, range: { start_ns: '0', end_ns: '1000000000' }, follow: false, priceStep: '100', priceOffset: 7 };
    await page.addInitScript(({ key, view, explicit }) => localStorage.setItem(key, JSON.stringify({
      version: 1, source: { id: 'retired-recording-regression', mode: 'replay' }, sourceExplicit: explicit,
      ...view, secondary: { ...view, priceOffset: -7 }, domPriceStep: '100', domFrozen: true, tapeFrozen: true,
    })), { key: preferenceKey, view: savedView, explicit: resolution === 'URL override' });
    const created = creation(page);
    await page.goto(resolution === 'URL override' ? `/?source=${encodeURIComponent(demo.id)}` : '/');
    expect((await (await created).json() as Frame).source.id).toBe(expectedSource);
    await expect(page.locator('.status')).toContainText('Connected');
    await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
    await expect(page.getByTestId('chart-pane-heatmap').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
    await expect(page.getByTestId('chart-pane-flow').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
    await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Freeze tape', exact: true })).toHaveAttribute('aria-pressed', 'false');
    await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), preferenceKey))
      .toMatchObject({
        source: { id: expectedSource }, paused: false, range: null, follow: true, priceStep: '', priceOffset: 0,
        secondary: { paused: false, range: null, follow: true, priceStep: '', priceOffset: 0 },
        domPriceStep: '', domFrozen: false, tapeFrozen: false,
      });
  });
}

test('persisted tape freeze captures first eligible trades and holds them until resumed', async ({ page }) => {
  const { demo } = await demoCatalog(page);
  await page.addInitScript(({ key, id }) => localStorage.setItem(key, JSON.stringify({
    version: 1, source: { id, mode: 'demo' }, sourceExplicit: true, tapeFrozen: true,
  })), { key: preferenceKey, id: demo.id });
  const created = creation(page);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const initial = await (await created).json() as Frame;
  expect(initial.analytics!.tape.length).toBeGreaterThan(0);
  await expect(page.locator('.status')).toContainText('Connected');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  const tape = page.locator('[data-pane="tape"]');
  const rows = tape.locator('tbody tr');
  const prices = tape.locator('.tape-price');
  await expect(rows).toHaveCount(initial.analytics!.tape.slice(-50).length);
  await expect.poll(() => prices.evaluateAll(nodes => nodes.map(node => node.getAttribute('aria-label'))))
    .toEqual(initial.analytics!.tape.slice(-50).reverse().map(item => `Link trade price ${item.trade.price}`));
  await expect(page.getByRole('button', { name: 'Resume tape', exact: true })).toHaveAttribute('aria-pressed', 'true');
  const frozenRows = await rows.allTextContents();

  // Advance real source deliveries far enough to include new selected-instrument
  // trades. Unlike seek/reset, stepping retains the evidence generation.
  const response = await page.request.post('/api/v1/replay', {
    ...fixtureHttp,
    data: { session_id: initial.session_id, generation: initial.generation, action: 'step', count: 100 },
  });
  expect(response.ok()).toBe(true);
  const advanced = await response.json() as Frame;
  expect(advanced.generation).toBe(initial.generation);
  expect(advanced.analytics!.tape.length).toBeGreaterThan(initial.analytics!.tape.length);
  await expect(page.locator('.cursor')).toContainText(`${advanced.replay!.cursor.delivery_index} /`);
  await expect(rows).toHaveText(frozenRows);
  await expect(page.getByRole('button', { name: 'Resume tape', exact: true })).toHaveAttribute('aria-pressed', 'true');

  await page.getByRole('button', { name: 'Resume tape', exact: true }).click();
  await expect(rows).toHaveCount(advanced.analytics!.tape.slice(-50).length);
  await expect.poll(() => prices.evaluateAll(nodes => nodes.map(node => node.getAttribute('aria-label'))))
    .toEqual(advanced.analytics!.tape.slice(-50).reverse().map(item => `Link trade price ${item.trade.price}`));
  await expect(page.getByRole('button', { name: 'Freeze tape', exact: true })).toHaveAttribute('aria-pressed', 'false');
});

test('research tabs support roving keyboard focus without chart shortcuts', async ({ page }) => {
  const { demo } = await demoCatalog(page);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
  await expect(page.getByTestId('chart-pane-heatmap').getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  const tabs = page.getByRole('tablist', { name: 'Research pane', exact: true });
  if (!await tabs.isVisible()) await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  await expect(tabs).toBeVisible();
  const names = await tabs.getByRole('tab').allTextContents();
  expect(names).toEqual(['Costs & proposed risk', 'Core analytics', 'Alerts', 'Context', 'Paper', 'Journal', 'Research']);
  const first = tabs.getByRole('tab').first();
  const last = tabs.getByRole('tab').last();
  await first.click();
  await first.press('End');
  await expect(last).toBeFocused();
  await expect(last).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('tabpanel', { name: names.at(-1)!, exact: true })).toBeVisible();
  await last.press('ArrowRight');
  await expect(first).toBeFocused();
  await expect(first).toHaveAttribute('aria-selected', 'true');
  await first.press('ArrowLeft');
  await expect(last).toBeFocused();
  await last.press('Home');
  await expect(first).toBeFocused();
  await first.press('ArrowRight');
  await expect(tabs.getByRole('tab').nth(1)).toBeFocused();
  await expect(tabs.getByRole('tab').nth(1)).toHaveAttribute('aria-selected', 'true');
  await expect(tabs.locator('[role="tab"][tabindex="0"]')).toHaveCount(1);
  await expect(page.getByRole('tabpanel', { name: names[1], exact: true })).toBeVisible();
  await expect(page.getByTestId('chart-pane-heatmap').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByTestId('chart-pane-flow').getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
});

test('trade inspection retains exact native print identity and restores focus through Escape and generation changes', async ({ page }) => {
  const { demo } = await demoCatalog(page);
  const created = creation(page);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const initial = await (await created).json() as Frame;
  const print = initial.analytics!.tape.at(-1)!;
  expect(print).toBeDefined();
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  const tape = page.locator('[data-pane="tape"]');
  const maximize = tape.getByRole('button', { name: 'Maximize tape', exact: true });
  await maximize.click();
  const workspace = page.getByTestId('workspace');
  await expect(workspace).toHaveAttribute('data-maximized', 'tape');
  const trigger = tape.getByRole('button', { name: `Inspect trade ${print.trade.trade_id ?? print.trade.dedup_key}`, exact: true });
  await trigger.click();
  const inspector = page.getByRole('dialog', { name: 'Trade inspector', exact: true });
  await expect(inspector).toBeFocused();
  const details = inspector.getByText('Exact native print, timestamps, units and source', { exact: true });
  await details.click();
  const inspected = JSON.parse(await inspector.locator('pre').innerText()) as { print: typeof print; source: Frame['source'] };
  expect(inspected.print).toEqual(print);
  expect(inspected.source.id).toBe(initial.source.id);

  // Innermost disclosure, inspector, then maximize: one layer per Escape.
  await page.keyboard.press('Escape');
  await expect(inspector.locator('details')).not.toHaveAttribute('open');
  await expect(details).toBeFocused();
  await expect(workspace).toHaveAttribute('data-maximized', 'tape');
  await page.keyboard.press('Escape');
  await expect(inspector).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await expect(workspace).toHaveAttribute('data-maximized', 'tape');
  await page.keyboard.press('Escape');
  await expect(workspace).toHaveAttribute('data-maximized', '');
  await expect(maximize).toBeFocused();

  // Filtering out the trigger must not retarget the inspector or recycle focus
  // onto another print when it closes.
  await trigger.click();
  await details.click();
  // New real deliveries update the tape, not the selected native snapshot.
  const response = await page.request.post('/api/v1/replay', {
    ...fixtureHttp,
    data: { session_id: initial.session_id, generation: initial.generation, action: 'step', count: 100 },
  });
  expect(response.ok()).toBe(true);
  const advanced = await response.json() as Frame;
  expect(advanced.generation).toBe(initial.generation);
  expect(advanced.analytics!.tape.length).toBeGreaterThan(initial.analytics!.tape.length);
  await expect(page.locator('.cursor')).toContainText(`${advanced.replay!.cursor.delivery_index} /`);
  expect(JSON.parse(await inspector.locator('pre').innerText())).toEqual(inspected);
  await expect(details).toBeFocused();

  await tape.getByLabel('Tape settings', { exact: true }).click();
  await tape.getByLabel('Tape side', { exact: true }).selectOption(print.trade.taker_side === 'buy' ? 'sell' : 'buy');
  await expect(trigger).toHaveCount(0);
  await tape.getByLabel('Tape settings', { exact: true }).click();
  expect(JSON.parse(await inspector.locator('pre').innerText())).toEqual(inspected);
  await inspector.getByRole('button', { name: 'Close trade inspector', exact: true }).click();
  await expect(tape.getByRole('button', { name: 'Freeze tape', exact: true })).toBeFocused();

  await tape.getByLabel('Tape settings', { exact: true }).click();
  await tape.getByLabel('Tape side', { exact: true }).selectOption('all');
  await tape.getByLabel('Tape settings', { exact: true }).click();
  await tape.locator('.tape-time').first().click();
  await expect(inspector).toBeFocused();
  const seek = await page.request.post('/api/v1/replay', {
    ...fixtureHttp,
    data: { session_id: advanced.session_id, generation: advanced.generation, action: 'seek', delivery_index: '0' },
  });
  expect(seek.ok()).toBe(true);
  const rewound = await seek.json() as Frame;
  expect(rewound.generation).not.toBe(advanced.generation);
  await expect(page.locator('.cursor')).toContainText('0 /');
  await expect(inspector).toHaveCount(0);
  await expect(tape.locator('.tape-time')).toHaveCount(0);
  await expect(tape.getByRole('button', { name: 'Freeze tape', exact: true })).toBeFocused();
});

test('network launch migrates automatic legacy demo to actual public live with an inspectable notice', async ({ page }) => {
  test.setTimeout(90_000);
  const { catalog, demo } = await demoCatalog(page);
  if (catalog.preferred_source_id !== 'live') {
    expect(catalog.preferred_source_id).toBe(demo.id);
    expect(catalog.sources.some(source => source.mode === 'live')).toBe(false);
    test.skip(true, 'Requires operator-enabled public live server; offline mode is not promoted to network access.');
  }
  await page.addInitScript(({ key, id }) => localStorage.setItem(key, JSON.stringify({ version: 1, source: { id, mode: 'demo' } })), { key: preferenceKey, id: demo.id });
  const created = creation(page);
  await page.goto('/');
  const frame = await (await created).json() as Frame;
  expect(frame.source.mode).toBe('live');
  expect(frame.source.synthetic).toBe(false);
  await page.getByText('Source & instrument details', { exact: true }).click();
  await expect(page.getByTestId('source-preference-notice')).toBeVisible();
  const providerDiagnostics = page.locator('.source-inspector .all-provider-diagnostics');
  await providerDiagnostics.getByText('All-provider availability diagnostics', { exact: true }).click();
  await providerDiagnostics.getByText('Raw all-provider reasons · current live source', { exact: true }).click();
  for (const reason of frame.source.reasons) await expect(providerDiagnostics.locator('pre').first()).toContainText(reason);
  await expect(page.getByTestId('selected-market-reasons')).toBeVisible();
  const readiness = page.getByRole('region', { name: 'Independent market readiness' });
  await expect(readiness.locator(`[data-readiness-instrument-id="${frame.selection.instrument_id}"] [data-readiness-channel="book"]`)).toBeVisible();
  await expect(readiness.locator(`[data-readiness-instrument-id="${frame.selection.instrument_id}"] [data-readiness-channel="trades"]`)).toBeVisible();
  await page.getByText('Source & instrument details', { exact: true }).click();
  await expect(page.locator('[data-testid="terminal-incident"][data-incident="synthetic"]')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Play synthetic demo', exact: true })).toHaveCount(0);
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.getByTestId('grouped-ladder').locator('tr.bid').first()).toBeInViewport();
  await expect(page.getByTestId('grouped-ladder').locator('tr.ask').last()).toBeInViewport();
  await page.getByLabel('Layout preset', { exact: true }).selectOption('execution');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.getByTestId('grouped-ladder').locator('tr.bid').first()).toBeInViewport();
  await expect(page.getByTestId('grouped-ladder').locator('tr.ask').last()).toBeInViewport();
  await page.locator('.dom-settings > summary').click();
  const scroll = page.locator('.ladder-scroll');
  await scroll.evaluate(node => { node.scrollTop = 50; });
  await page.waitForResponse(response => response.url().endsWith('/api/v1/ladder') && response.request().method() === 'POST');
  await page.waitForResponse(response => response.url().endsWith('/api/v1/ladder') && response.request().method() === 'POST');
  expect(await scroll.evaluate(node => node.scrollTop)).toBe(50);
  await expect(page.getByLabel('Follow midpoint', { exact: true })).not.toBeChecked();
  await scroll.evaluate(node => { node.scrollTop = 0; });
  await page.waitForResponse(response => response.url().endsWith('/api/v1/ladder') && response.request().method() === 'POST');
  await page.waitForResponse(response => response.url().endsWith('/api/v1/ladder') && response.request().method() === 'POST');
  expect(await scroll.evaluate(node => node.scrollTop)).toBe(0);
  const regrouped = page.waitForResponse(response => response.url().endsWith('/api/v1/ladder') && response.request().method() === 'POST' && response.request().postDataJSON().rows === 50);
  await page.getByLabel('Ladder rows').selectOption('50');
  expect((await regrouped).ok()).toBe(true);
  expect(await scroll.evaluate(node => node.scrollTop)).toBe(0);
  await page.getByRole('button', { name: 'Recenter DOM', exact: true }).click();
  await expect(page.getByLabel('Follow midpoint', { exact: true })).toBeChecked();
  await expect(page.getByTestId('grouped-ladder').locator('tr.bid').first()).toBeInViewport();
  await expect(page.getByTestId('grouped-ladder').locator('tr.ask').last()).toBeInViewport();
  const watchlist = page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ });
  if (await watchlist.locator('..').getAttribute('open') === null) await watchlist.click();
  await page.getByRole('button', { name: 'Discover all', exact: true }).click();
  const instruments = page.locator('[data-instrument-id]');
  const firstPage = await instruments.evaluateAll(nodes => nodes.map(node => node.getAttribute('data-instrument-id')));
  expect(firstPage.length).toBeLessThanOrEqual(100);
  await page.getByRole('button', { name: 'Next instrument page', exact: true }).click();
  const secondPageId = await instruments.first().getAttribute('data-instrument-id');
  expect(firstPage).not.toContain(secondPageId);
  await page.getByLabel('Search instruments').fill(secondPageId!);
  await expect(instruments).toHaveCount(1);
  await expect(instruments).toHaveAttribute('data-instrument-id', secondPageId!);
  await expect(page.getByRole('navigation', { name: 'Instrument pages' })).toHaveCount(0);
  await page.getByLabel('Search instruments').fill('');
  expect(await instruments.evaluateAll(nodes => nodes.map(node => node.getAttribute('data-instrument-id')))).toEqual(firstPage);
  expect((await (await page.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp)).json() as Frame).selection).toEqual(frame.selection);
  await page.getByLabel('Search instruments').fill('BTC');
  await page.getByLabel('Filter venue').selectOption('hyperliquid');
  const subscribed = page.waitForResponse(response => response.url().endsWith('/api/v1/subscriptions')
    && response.request().method() === 'POST' && response.request().postDataJSON().instrument_id === 'hyperliquid:info:perpetual:BTC');
  await page.locator('[data-instrument-id="hyperliquid:info:perpetual:BTC"]').click();
  expect(((await (await subscribed).json()) as Frame).selection.instrument_id).toBe('hyperliquid:info:perpetual:BTC');
  await expect(watchlist.locator('..')).not.toHaveAttribute('open', '');
  await expect(watchlist).toBeFocused();
  if (await page.locator('.dom-settings').getAttribute('open') === null) {
    await page.locator('.dom-settings > summary').click();
  }
  await page.getByLabel('DOM price grouping').selectOption('100');
  await expect(page.getByTestId('grouped-ladder').locator('tr.bid').first()).toBeVisible();
  await expect(page.getByTestId('grouped-ladder').locator('tr.ask').last()).toBeVisible();
  await expect.poll(() => scroll.evaluate(node => node.scrollHeight <= node.clientHeight)).toBe(true);
  await page.getByLabel('DOM price grouping').selectOption('');
  await expect.poll(() => scroll.evaluate(node => node.scrollHeight > node.clientHeight)).toBe(true);
  await expect(page.getByLabel('Follow midpoint', { exact: true })).toBeChecked();
  await expect(page.getByTestId('grouped-ladder').locator('tr.bid').first()).toBeInViewport();
  await expect(page.getByTestId('grouped-ladder').locator('tr.ask').last()).toBeInViewport();
});
