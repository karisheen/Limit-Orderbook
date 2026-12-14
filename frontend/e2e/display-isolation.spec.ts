import { expect, type APIRequestContext, type Page, type Request } from '@playwright/test';
import type { Catalog, Frame } from '../src/api';
import type { CandleHistory } from '../src/candle-model';
import { test } from './display-fixture';

const primary = 'kraken:spot-v2:spot:BTC/USD';
type Registry = { sessions: { id: string; generation: string; source_id: string; mode: string }[] };

async function json<T>(api: APIRequestContext, path: string): Promise<T> {
  const response = await api.get(path, { maxRedirects: 0 });
  try {
    expect(response.ok(), path).toBe(true);
    expect(response.headers()['cache-control']).toContain('no-store');
    return await response.json() as T;
  } finally { await response.dispose(); }
}

async function currentFrame(api: APIRequestContext) {
  const registry = await json<Registry>(api, '/api/v1/sessions');
  expect(registry.sessions).toHaveLength(1);
  return json<Frame>(api, `/api/v1/sessions/${registry.sessions[0]!.id}`);
}

async function nativeReady(api: APIRequestContext, owner: string) {
  await expect.poll(async () => {
    const frame = await json<Frame>(api, `/api/v1/sessions/${owner}`);
    const readiness = frame.market_readiness?.find(row => row.instrument_id === primary && row.role === 'primary');
    const lanes = frame.telemetry.ingestion.filter(row => row.key.instrument_id === primary);
    return {
      primary: frame.selection.instrument_id,
      book: readiness?.book.state,
      trades: readiness?.trades.state,
      bookReceived: lanes.some(row => row.key.channel === 'book' && BigInt(row.processed_frames) > 0n),
      tradesReceived: lanes.some(row => row.key.channel === 'trades' && BigInt(row.processed_frames) > 0n),
      depth: Boolean(frame.book?.bids.length && frame.book.asks.length),
      actualPrint: frame.analytics?.tape.some(row => !row.trade.is_subscription_history) ?? false,
    };
  }, { message: 'Kraken primary has independent native book and actual trade evidence' }).toEqual({
    primary, book: 'current', trades: 'current', bookReceived: true, tradesReceived: true, depth: true, actualPrint: true,
  });
}

async function onlyOwner(api: APIRequestContext, frame: Frame) {
  await expect.poll(async () => (await json<Registry>(api, '/api/v1/sessions')).sessions.map(row => row.id),
    { message: 'Source cutover retires every prior session' }).toEqual([frame.session_id]);
}

async function switchSource(page: Page, id: string) {
  const picker = page.getByRole('combobox', { name: 'Data source', exact: true });
  const disclosure = page.locator('summary').filter({ hasText: /^Data source$/ });
  if (!await picker.isVisible()) await disclosure.click();
  const created = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/sessions'
    && response.request().method() === 'POST');
  await picker.selectOption(id);
  const response = await created;
  expect(response.status()).toBe(201);
  const frame = await response.json() as Frame;
  expect(frame.source.id).toBe(id);
  await expect(picker).toHaveValue(id);
  if (await picker.isVisible()) await disclosure.click();
  return frame;
}

async function emptyBrowserStorage(page: Page) {
  // Read actual Chromium stores, never install replacement Storage APIs or seed
  // state with page scripts. Preference changes below use the real controls.
  expect(await page.context().storageState({ indexedDB: true })).toEqual({ cookies: [], origins: [] });
  expect(await page.evaluate(async () => ({
    local: Object.entries(localStorage),
    session: Object.entries(sessionStorage),
    databases: await indexedDB.databases(),
    caches: await caches.keys(),
    workers: (await navigator.serviceWorker.getRegistrations()).map(worker => worker.scope),
  }))).toEqual({ local: [], session: [], databases: [], caches: [], workers: [] });
}

const navigation = (page: Page) => page.getByRole('navigation', { name: 'Task navigation', exact: true });

test('authored display starts on native Kraken, labels authority honestly, and exposes only read-only Replay', async ({ display }) => {
  const { page, origin, api } = display;
  expect(new URL(origin).hostname).toBe('127.0.0.1');
  expect(Number(new URL(origin).port)).toBeGreaterThan(0);
  expect(new URL(page.url()).origin).toBe(origin);
  await expect(page.locator('html')).toHaveAttribute('data-display-only', 'true');
  const catalog = await json<Catalog>(api, '/api/v1/sources');
  const authority = catalog.sources.find(source => source.id === 'live');
  expect(catalog.preferred_source_id).toBe('live');
  expect(authority).toMatchObject({ mode: 'live', synthetic: true, recording: false,
    display_only: true, display_primary: primary, status: 'ready' });
  const frame = await currentFrame(api);
  expect(frame.source).toMatchObject({ id: 'live', mode: 'live', synthetic: true, recording: false, display_only: true });
  expect(frame.selection.instrument_id).toBe(primary);
  await nativeReady(api, frame.session_id);
  await expect(page.locator('.source-banner > strong[title]')).toHaveText(/synthetic live/i);
  await expect(page.getByText('Display only', { exact: true }).first()).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'All candle intervals', exact: true })).toHaveValue('1m');
  await expect(page.getByTestId('price-chart')).toBeVisible();
  await expect(page.getByTestId('replay-step')).toHaveCount(0);

  await navigation(page).getByRole('button', { name: 'Replay', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Replay', exact: true })).toBeVisible();
  await expect(page.getByText('Recording disabled', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start recording', exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Event docket', exact: true })).toHaveCount(0);
  await navigation(page).getByRole('button', { name: 'System', exact: true }).click();
  await expect(page.getByRole('region', { name: 'System', exact: true })).toBeVisible();
  await navigation(page).getByRole('button', { name: 'Market', exact: true }).click();
  await expect(page.getByTestId('price-chart')).toBeVisible();
  await onlyOwner(api, frame);
  // The fixture watches all browser HTTP/WS through teardown, including hidden
  // Replay/System mounts, and fails any forbidden or non-loopback attempt.
});

test('real Chromium preferences and chart interaction remain volatile across reload', async ({ display }) => {
  const { page, api } = display;
  const initial = await currentFrame(api);
  await nativeReady(api, initial.session_id);
  await emptyBrowserStorage(page);
  const theme = page.getByRole('combobox', { name: 'Theme', exact: true });
  const initialTheme = await theme.inputValue();
  const interval = page.getByRole('combobox', { name: 'All candle intervals', exact: true });
  const chart = page.getByTestId('price-chart');
  await expect(theme.locator('option')).toHaveCount(6);
  await theme.selectOption({ label: 'Paper' });
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light-dull');
  await chart.getByRole('button', { name: 'Session trades', exact: true }).click();
  await expect(chart.getByRole('button', { name: 'Session trades', exact: true })).toHaveAttribute('aria-pressed', 'true');
  const candles = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/candles'
    && response.request().method() === 'POST' && response.request().postDataJSON().interval === '5m'
    && response.request().postDataJSON().source === 'session_trades');
  await interval.selectOption('5m');
  const response = await candles;
  expect(response.ok()).toBe(true);
  const history = await response.json() as CandleHistory;
  expect(history).toMatchObject({ session_id: initial.session_id, generation: initial.generation,
    instrument_id: primary, instrument_ids: [primary], scope: 'primary', interval: '5m', source: 'session_trades' });
  expect(history.candles.length).toBeGreaterThan(0);
  await expect(chart).toHaveAttribute('data-presented-interval', '5m');
  await expect(chart).toHaveAttribute('data-presented-session', initial.session_id);
  await chart.getByRole('button', { name: 'Auto scale', exact: true }).click();
  await expect(chart.getByRole('button', { name: 'Auto scale', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await chart.getByRole('spinbutton', { name: 'Chart right margin in bars', exact: true }).fill('12');
  await expect(chart.getByRole('spinbutton', { name: 'Chart right margin in bars', exact: true })).toHaveValue('12');
  await onlyOwner(api, initial);
  await emptyBrowserStorage(page);

  const created = page.waitForResponse(result => new URL(result.url()).pathname === '/api/v1/sessions'
    && result.request().method() === 'POST');
  await page.reload();
  const reloadedResponse = await created;
  expect(reloadedResponse.status()).toBe(201);
  const reloaded = await reloadedResponse.json() as Frame;
  expect(reloaded.session_id).not.toBe(initial.session_id);
  expect(reloaded.source.id).toBe('live');
  await onlyOwner(api, reloaded);
  await nativeReady(api, reloaded.session_id);
  await expect(theme).toHaveValue(initialTheme);
  await expect(interval).toHaveValue('1m');
  await expect(chart.getByRole('button', { name: 'Auto source', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(chart.getByRole('button', { name: 'Auto scale', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await emptyBrowserStorage(page);
});

test('Data source switches to an actual stepping demo and back without retired ownership', async ({ display }) => {
  const { page, api } = display;
  const initial = await currentFrame(api);
  const catalog = await json<Catalog>(api, '/api/v1/sources');
  const demo = catalog.sources.find(source => source.mode === 'demo' && source.status === 'ready');
  expect(demo).toBeDefined();
  const retired = new Set<string>(), retiredRequests: string[] = [];
  page.on('request', request => {
    if (request.method() !== 'POST' || !new URL(request.url()).pathname.startsWith('/api/v1/')) return;
    const owner = (request.postDataJSON() as { session_id?: string } | null)?.session_id;
    if (owner && retired.has(owner)) retiredRequests.push(new URL(request.url()).pathname);
  });
  const offline = await switchSource(page, demo!.id);
  expect(offline.session_id).not.toBe(initial.session_id);
  expect(offline.source).toMatchObject({ mode: 'demo', synthetic: true, recording: false, display_only: true });
  await onlyOwner(api, offline);
  retired.add(initial.session_id);
  await expect(page.locator('.source-banner > strong[title]')).toHaveText(/synthetic demo/i);
  await expect(page.getByText('Display only', { exact: true }).first()).toBeVisible();
  const stepped = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/replay'
    && response.request().method() === 'POST' && response.request().postDataJSON().action === 'step');
  await page.getByTestId('replay-step').click();
  const stepResponse = await stepped;
  expect(stepResponse.ok()).toBe(true);
  const afterStep = await stepResponse.json() as Frame;
  expect(afterStep.session_id).toBe(offline.session_id);
  expect(afterStep.source.id).toBe(demo!.id);
  expect(BigInt(afterStep.replay!.cursor.delivery_index)).toBeGreaterThan(BigInt(offline.replay!.cursor.delivery_index));
  await onlyOwner(api, afterStep);
  await navigation(page).getByRole('button', { name: 'Replay', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Start recording', exact: true })).toBeDisabled();
  await navigation(page).getByRole('button', { name: 'Market', exact: true }).click();

  const live = await switchSource(page, 'live');
  expect(live.session_id).not.toBe(initial.session_id);
  expect(live.session_id).not.toBe(offline.session_id);
  await onlyOwner(api, live);
  retired.add(offline.session_id);
  await nativeReady(api, live.session_id);
  await expect(page.locator('.source-banner > strong[title]')).toHaveText(/synthetic live/i);
  await expect(page.getByTestId('price-chart')).toHaveAttribute('data-presented-session', live.session_id);
  await expect(page.getByTestId('price-chart')).toHaveAttribute('data-presented-instrument', primary);
  await expect(page.getByTestId('replay-step')).toHaveCount(0);
  for (const owner of retired) {
    const response = await api.get(`/api/v1/sessions/${owner}`, { maxRedirects: 0 });
    try { expect(response.status()).toBe(404); } finally { await response.dispose(); }
  }
  expect(retiredRequests).toEqual([]);
  await emptyBrowserStorage(page);
});

test.describe('authored display budget expiration', () => {
  test.use({ displayDurationSeconds: 10 });

  test('expiration withdraws live evidence and polling while offline Step remains useful', async ({ display }) => {
    const { page, api } = display;
    const initial = await currentFrame(api);
    const catalog = await json<Catalog>(api, '/api/v1/sources');
    const demo = catalog.sources.find(source => source.mode === 'demo' && source.status === 'ready');
    expect(demo).toBeDefined();
    const candleRequest = {
      session_id: initial.session_id, generation: initial.generation,
      instrument_ids: [primary], interval: '1m', source: 'venue_ohlcv', limit: 300,
    };
    await nativeReady(api, initial.session_id);
    const historyResponse = await api.post('/api/v1/candles', { data: candleRequest, maxRedirects: 0 });
    try {
      expect(historyResponse.status()).toBe(200);
      const history = await historyResponse.json() as CandleHistory;
      expect(history).toMatchObject({
        session_id: initial.session_id, generation: initial.generation, instrument_id: primary,
        scope: 'primary', interval: '1m', source: 'venue_ohlcv', status: 'ready',
      });
      expect(history.candles.length).toBeGreaterThan(0);
      expect(Number(history.candles.at(-1)!.close)).toBeGreaterThan(0);
      expect(history.candles.at(-1)!.closed).toBe(false);
    } finally { await historyResponse.dispose(); }

    const chart = page.getByTestId('price-chart');
    const headline = page.getByRole('group', { name: 'Native last actual trade', exact: true });
    const quote = page.locator(`[data-quote-id="${primary}"]`);
    await expect(chart).toBeVisible();
    await expect(chart).toHaveAttribute('data-presented-session', initial.session_id);
    await expect(chart).toHaveAttribute('data-presented-source', 'venue_ohlcv');
    await expect(chart.locator('.price-chart__value--close dd')).toHaveText(/\d/);
    await expect(chart.getByText('Active bar', { exact: true })).toBeVisible();
    await expect(chart.locator('.price-chart__status')).toContainText('Polling');
    await expect(page.getByTestId('grouped-ladder')).toBeVisible();
    await expect(page.locator('[data-pane="tape"] .tape-time').first()).toBeVisible();
    await expect(headline.locator('.hero-freshness')).toHaveAttribute('data-state', 'current');
    await expect(headline.locator('.hero-price-value')).toHaveText(/\d/);
    await expect(page.locator('.hero-touch [data-side="bid"] strong')).toHaveText(/\d/);
    await expect(page.locator('.hero-touch [data-side="ask"] strong')).toHaveText(/\d/);
    await expect(page.locator('.hero-touch [data-side="mid"] strong')).toHaveText(/\d/);
    await expect(quote).toHaveAttribute('data-quote-state', 'current');
    await expect(quote.locator('[data-quote-mid]')).toHaveText(/\d/);
    const admitted = await json<Frame>(api, `/api/v1/sessions/${initial.session_id}`);
    expect(admitted.budget?.state).toBe('open');
    expect(admitted.budget!.connections).toBeGreaterThan(0);

    // Let the real transport deadline close authority; no clock substitution or
    // reconnect can manufacture the expired state.
    const ended = page.getByRole('status', { name: 'Display access ended', exact: true });
    await expect(ended).toBeVisible();
    await expect(ended.getByRole('heading', { name: 'Display access ended', exact: true })).toBeVisible();
    await expect(page.getByLabel('Display monitoring and expiry', { exact: true })).toContainText(/Budget expired/i);
    const readiness = page.getByRole('region', { name: 'Independent market readiness', exact: true });
    await expect(readiness).toContainText('Live budget ended');
    await expect(readiness).toContainText('Book unavailable · display budget');
    await expect(readiness).toContainText('Trades unavailable · display budget');
    await expect.poll(async () => (await json<Frame>(api, `/api/v1/sessions/${initial.session_id}`)).budget,
      { message: 'Expired authored authority releases every physical connection' })
      .toMatchObject({ state: 'expired', remaining_seconds: 0, connections: 0 });
    await expect(headline.locator('.hero-freshness')).toHaveAttribute('data-state', 'unavailable');
    await expect(headline.locator('.hero-price-value')).toHaveText('— USD');
    await expect(page.locator('.hero-touch [data-side] strong')).toHaveText(['—', '—', '—', '—']);
    await expect(quote).toHaveAttribute('data-quote-state', 'unavailable');
    const expired = await json<Frame>(api, `/api/v1/sessions/${initial.session_id}`);

    const refused = await api.post('/api/v1/candles', { data: candleRequest, maxRedirects: 0 });
    try {
      expect(refused.status()).toBe(403);
      expect(refused.headers()['cache-control']).toContain('no-store');
    } finally { await refused.dispose(); }

    const polling: string[] = [];
    const observePolling = (request: Request) => {
      if (new URL(request.url()).pathname === '/api/v1/candles') polling.push(request.url());
    };
    page.on('request', observePolling);
    try {
      // Observe beyond the real five-second candle poll cadence. These are
      // immediate assertions on every sample: a transient revival cannot be
      // retried into a passing result.
      const until = Date.now() + 5500;
      do {
        expect(await ended.isVisible()).toBe(true);
        expect(await page.locator('.analytic-workspace, [data-testid="price-chart"], [data-testid="grouped-ladder"], [data-pane="tape"]').count()).toBe(0);
        expect(await page.locator('.hero-freshness[data-state="current"], [data-quote-state="current"]').count()).toBe(0);
        expect((await page.locator('[data-quote-mid]').allTextContents()).every(value => value === '—')).toBe(true);
        expect(await page.getByText(/Polling|Forming bar|Active bar|Book Imbalance|Cumulative Delta|Volume Z-Score/).filter({ visible: true }).count()).toBe(0);
        expect(polling).toEqual([]);
        await page.waitForTimeout(250);
      } while (Date.now() < until);
      expect(polling).toEqual([]);
    } finally { page.off('request', observePolling); }
    const closed = await json<Frame>(api, `/api/v1/sessions/${initial.session_id}`);
    expect(closed.budget).toMatchObject({ state: 'expired', remaining_seconds: 0, connections: 0 });
    expect(closed.budget?.attempts).toBe(expired.budget?.attempts);
    expect(closed.budget?.http_requests).toBe(expired.budget?.http_requests);

    await ended.getByRole('button', { name: 'Data source', exact: true }).click();
    await expect(page.getByRole('combobox', { name: 'Data source', exact: true })).toBeVisible();
    const offline = await switchSource(page, demo!.id);
    expect(offline.session_id).not.toBe(initial.session_id);
    expect(offline.source.mode).toBe('demo');
    await onlyOwner(api, offline);
    await expect(ended).toHaveCount(0);
    await expect(page.locator('.source-banner > strong[title]')).toHaveText(/synthetic demo/i);
    const stepped = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/replay'
      && response.request().method() === 'POST' && response.request().postDataJSON().action === 'step');
    await page.getByTestId('replay-step').click();
    const stepResponse = await stepped;
    expect(stepResponse.ok()).toBe(true);
    const afterStep = await stepResponse.json() as Frame;
    expect(afterStep.session_id).toBe(offline.session_id);
    expect(afterStep.source.id).toBe(demo!.id);
    expect(BigInt(afterStep.replay!.cursor.delivery_index)).toBeGreaterThan(BigInt(offline.replay!.cursor.delivery_index));
    await expect(chart).toBeVisible();
    await onlyOwner(api, afterStep);
  });
});

test('the real display API refuses recording, history, export and orders for an admitted owner', async ({ display }) => {
  const { api } = display;
  const frame = await currentFrame(api);
  const identity = { session_id: frame.session_id, generation: frame.generation };
  const attempts = [
    { method: 'GET', path: '/api/v1/recordings' },
    { method: 'POST', path: '/api/v1/recordings/start', data: { ...identity, scope: 'instrument' } },
    { method: 'POST', path: '/api/v1/recordings/stop', data: { ...identity, id: 'a'.repeat(32) } },
    { method: 'GET', path: `/api/v1/history?${new URLSearchParams(identity)}` },
    { method: 'GET', path: `/api/v1/export?${new URLSearchParams(identity)}` },
    { method: 'POST', path: '/api/v1/orders', data: { ...identity, instrument_id: primary, side: 'buy', quantity: '0.001', order_type: 'market' } },
    { method: 'POST', path: '/api/v1/paper/orders', data: { ...identity, instrument_id: primary, side: 'buy', quantity: '0.001', order_type: 'market' } },
  ];
  for (const { method, path, data } of attempts) {
    const response = await api.fetch(path, { method, data, maxRedirects: 0 });
    try {
      expect(response.status(), `${method} ${path}`).toBe(403);
      expect(response.headers()['cache-control']).toContain('no-store');
      expect(await response.json()).toEqual({ detail: 'display operation not allowed' });
    } finally { await response.dispose(); }
  }
  await onlyOwner(api, frame);
  await nativeReady(api, frame.session_id);
});
