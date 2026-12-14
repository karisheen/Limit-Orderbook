import { expect, type APIRequestContext, type Page } from '@playwright/test';
import type { Catalog, Frame } from '../src/api';
import { decodeDisplayFrame } from '../src/display-frame';
import { test } from './display-fixture';

const starter = 'kraken:spot-v2:spot:BTC/USD';
const perpetual = 'hyperliquid:info:perpetual:HYPE';
const spot = 'hyperliquid:info:spot:@107';
const suspended = 'kraken:spot-v2:spot:ADA/USD';
const savedKey = 'limit-orderbook.display-saved-watches.v1';
const hype = [perpetual, spot];
type Registry = { sessions: { id: string }[] };
type AcquisitionObservation = {
  actions: { path: string; method: string; body: Record<string, unknown> | null }[];
  chartReads: () => number;
};

async function json<T>(api: APIRequestContext, path: string): Promise<T> {
  const response = await api.get(path, { timeout: 2000, maxRedirects: 0 });
  try {
    expect(response.ok(), path).toBe(true);
    return await response.json() as T;
  } finally { await response.dispose(); }
}

async function frame(api: APIRequestContext): Promise<Frame> {
  const registry = await json<Registry>(api, '/api/v1/sessions');
  expect(registry.sessions).toHaveLength(1);
  return json<Frame>(api, `/api/v1/sessions/${registry.sessions[0]!.id}`);
}

const directory = (page: Page) => page.getByRole('dialog', { name: 'Market directory', exact: true });
const row = (page: Page, id: string) => directory(page).locator(`tr[data-market-row="${id}"]`);
const watchIds = (current: Frame) => current.monitor?.rows.map(item => item.instrument_id) ?? [];
const visibleIds = (page: Page) => directory(page).locator('tr[data-market-row]').evaluateAll(nodes =>
  nodes.map(node => node.getAttribute('data-market-row')!));

function acquisition(page: Page): AcquisitionObservation {
  const actions: AcquisitionObservation['actions'] = [];
  let chartReads = 0;
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    // useTerminal revalidates /sources and /instruments (often 304) every three seconds.
    // Those local reads are not discovery or provider admissions.
    if (request.method() === 'POST' && path === '/api/v1/candles') chartReads++;
    if (request.method() === 'POST' && /^\/api\/v1\/(sessions|subscriptions|comparisons|display\/(watch|listings))$/.test(path)
      || request.method() === 'GET' && path === '/api/v1/discovery') {
      actions.push({ path, method: request.method(), body: request.method() === 'POST' ? request.postDataJSON() as Record<string, unknown> : null });
    }
  });
  return { actions, chartReads: () => chartReads };
}

async function browse(page: Page) {
  await page.getByRole('button', { name: 'Browse markets', exact: true }).click();
  await expect(directory(page).getByRole('button', { name: 'Discover all', exact: true })).toHaveAttribute('aria-pressed', 'true');
}

async function closeDirectory(page: Page) {
  await page.keyboard.press('Escape');
  await expect(directory(page)).not.toBeVisible();
}

async function nativeReady(api: APIRequestContext, id: string) {
  await expect.poll(async () => {
    const current = await frame(api);
    const ready = current.market_readiness?.find(item => item.instrument_id === id && item.role === 'primary');
    const bookLane = current.telemetry.ingestion.find(item => item.key.instrument_id === id && item.key.channel === 'book');
    const tradeLane = current.telemetry.ingestion.find(item => item.key.instrument_id === id && item.key.channel === 'trades');
    return {
      primary: current.selection.instrument_id,
      book: current.book?.instrument_id,
      depth: Boolean(current.book?.bids.length && current.book.asks.length),
      analytics: current.analytics?.instrument_id,
      actualTrade: current.analytics?.tape.some(item => !item.trade.is_subscription_history && item.stream_id === tradeLane?.stream_id) ?? false,
      bookOwner: !!bookLane && !!current.book?.key && current.book.key.instrument_id === id
        && current.book.key.channel === bookLane.key.channel && current.book.connection_epoch === bookLane.connection_epoch,
      bookReady: ready?.book.state,
      bookEligible: ready?.book.eligible,
      tradesReady: ready?.trades.state,
      tradesEligible: ready?.trades.eligible,
      channels: current.telemetry.ingestion.map(item => ({
        id: item.key.instrument_id, channel: item.key.channel,
        received: BigInt(item.processed_frames) > 0n, owners: item.reference_count,
      })).sort((a, b) => a.channel.localeCompare(b.channel)),
    };
  }, { message: `${id} alone owns native depth and actual tape, not a ticker substitute` }).toEqual({
    primary: id, book: id, depth: true, analytics: id, actualTrade: true, bookOwner: true,
    bookReady: 'current', bookEligible: true, tradesReady: 'current', tradesEligible: true,
    channels: ['book', 'trades'].map(channel => ({
      id, channel, received: true, owners: '1',
    })),
  });
}

async function unchangedAcquisition(api: APIRequestContext, before: Frame, observed: AcquisitionObservation, chartsBefore: number) {
  const after = await frame(api);
  expect(after.session_id).toBe(before.session_id);
  expect(after.generation).toBe(before.generation);
  expect(after.selection).toEqual(before.selection);
  expect(watchIds(after)).toEqual(watchIds(before));
  expect(after.monitor?.subscriptions).toBe(before.monitor?.subscriptions);
  expect(after.monitor?.connections).toBe(before.monitor?.connections);
  expect(after.monitor?.attempts).toBe(before.monitor?.attempts);
  expect(after.budget?.connections).toBe(before.budget?.connections);
  expect(after.budget?.attempts).toBe(before.budget?.attempts);
  // Each ordinary chart poll can admit at most one provider HTTP request; catalog
  // revalidation is local. No HTTP charge can be attributed to browsing/favorites.
  const httpDelta = after.budget!.http_requests - before.budget!.http_requests;
  expect(httpDelta).toBeGreaterThanOrEqual(0);
  expect(httpDelta).toBeLessThanOrEqual(observed.chartReads() - chartsBefore);
  expect(after.telemetry.ingestion.map(item => [item.stream_id, item.connection_epoch].join(':')).sort())
    .toEqual(before.telemetry.ingestion.map(item => [item.stream_id, item.connection_epoch].join(':')).sort());
}

async function unmonitored(page: Page, id: string) {
  const candidate = row(page, id);
  await expect(candidate).toHaveAttribute('data-market-role', 'candidate');
  await expect(candidate).toHaveAttribute('data-quote-state', 'not monitored');
  await expect(candidate.locator('[data-field="mid"]')).toHaveText('Not monitored');
  await expect(candidate.locator('[data-field="mid"] > strong')).toHaveCount(0);
  for (const field of ['spread', 'bid', 'ask', 'bid_size', 'ask_size', 'last', 'state']) {
    await expect(candidate.locator(`[data-field="${field}"]`)).toHaveText('');
  }
  expect(await candidate.getAttribute('data-quote-epoch')).toBeNull();
  expect(await candidate.getAttribute('data-quote-received-ns')).toBeNull();
}

async function monitor(page: Page, id: string) {
  const response = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/display/watch'
    && response.request().method() === 'POST');
  await row(page, id).getByRole('button', { name: `Monitor ${id}`, exact: true }).click();
  expect((await response).ok()).toBe(true);
  await expect(row(page, id).getByRole('button', { name: `Stop monitoring ${id}`, exact: true })).toHaveAttribute('aria-pressed', 'true');
}

async function savedControls(page: Page) {
  const save = directory(page).getByRole('button', { name: 'Save list', exact: true });
  if (!await save.isVisible()) await directory(page).getByRole('button', { name: 'Saved lists', exact: true }).click();
  await expect(save).toBeVisible();
}

async function storage(page: Page) {
  // Observe actual Chromium stores. No seeds, replacement Storage APIs or app-state writes.
  return page.evaluate(async () => ({
    local: Object.entries(localStorage), session: Object.entries(sessionStorage),
    databases: await indexedDB.databases(), caches: await caches.keys(),
  }));
}

async function choose(page: Page, id: string, previous: Frame) {
  await browse(page);
  await directory(page).getByLabel('Search instruments', { exact: true }).fill(id);
  const response = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/subscriptions'
    && response.request().method() === 'POST' && response.request().postDataJSON().instrument_id === id);
  await row(page, id).getByRole('button', { name: `Open ${id}`, exact: true }).click();
  const selected = await response;
  expect(selected.ok()).toBe(true);
  const next = await selected.json() as Frame;
  expect(next.session_id).toBe(previous.session_id);
  expect(next.generation).not.toBe(previous.generation);
  expect(next.selection.instrument_id).toBe(id);
  await expect(page.locator('header.market-context')).toHaveAttribute('data-primary-instrument', id);
  await expect(page.locator('header.market-context')).toHaveAttribute('data-generation', next.generation);
  await expect(directory(page)).not.toBeVisible();
  return next;
}

test('slash and Browse markets discover the full native universe without acquiring it', async ({ display }) => {
  const { page, api } = display;
  await nativeReady(api, starter);
  const catalog = await json<Catalog>(api, '/api/v1/instruments?source_id=live&include_sources=false');
  expect(catalog.instruments.filter(item => item.status === 'active')).toHaveLength(51);
  expect(catalog.instruments.find(item => item.instrument_id === suspended)?.status).toBe('suspended');
  const perp = catalog.instruments.find(item => item.instrument_id === perpetual)!;
  const cash = catalog.instruments.find(item => item.instrument_id === spot)!;
  expect(perp).toMatchObject({ native_symbol: 'HYPE', market_type: 'perpetual', status: 'active' });
  expect(cash).toMatchObject({ native_symbol: '@107', market_type: 'spot', status: 'active', base: { ticker: 'HYPE' }, quote: { ticker: 'USDC' } });
  expect(cash.base.asset_id).not.toBe(perp.base.asset_id);
  expect(perp.settlement?.asset_id).toBe(cash.quote.asset_id);
  expect(perp.quote.asset_id).not.toBe(cash.quote.asset_id);
  const observed = acquisition(page);
  const before = await frame(api);
  const chartsBefore = observed.chartReads();
  expect(watchIds(before)).toHaveLength(12);
  for (const id of hype) expect(watchIds(before)).not.toContain(id);
  const requests = observed.actions;

  await page.getByRole('button', { name: 'Open market monitor', exact: true }).focus();
  await page.keyboard.press('/');
  await expect(directory(page).getByRole('button', { name: 'Discover all', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(directory(page).getByLabel('Search instruments', { exact: true })).toBeFocused();
  await expect(directory(page).locator('tr[data-market-row]')).toHaveCount(48);
  const first = await visibleIds(page);
  await directory(page).getByRole('button', { name: 'Next instrument page', exact: true }).click();
  await expect(directory(page).locator('tr[data-market-row]')).toHaveCount(catalog.instruments.length - 48);
  expect([...first, ...await visibleIds(page)].sort()).toEqual(catalog.instruments.map(item => item.instrument_id).sort());
  await expect(directory(page).getByRole('button', { name: 'Next instrument page', exact: true })).toBeDisabled();
  await directory(page).getByLabel('Search instruments', { exact: true }).fill('HYPE');
  await expect.poll(async () => (await visibleIds(page)).sort()).toEqual([...hype].sort());
  for (const id of hype) {
    await expect(row(page, id).getByRole('button', { name: `Open ${id}`, exact: true })).toBeEnabled();
    await unmonitored(page, id);
  }
  const settlement = perp.settlement!.asset_id;
  await directory(page).getByLabel('Filter settlement', { exact: true }).selectOption(settlement);
  await expect(directory(page).getByLabel('Filter settlement', { exact: true })).toHaveValue(settlement);
  await expect.poll(() => visibleIds(page)).toEqual(hype.filter(id => catalog.instruments.find(item => item.instrument_id === id)?.settlement?.asset_id === settlement));
  await expect(row(page, perpetual)).toBeVisible();
  await expect(row(page, spot)).toHaveCount(0);
  await directory(page).getByLabel('Filter settlement', { exact: true }).selectOption('');
  await directory(page).getByLabel('Search instruments', { exact: true }).fill(suspended);
  await expect(row(page, suspended).getByRole('button', { name: `Open ${suspended}`, exact: true })).toBeDisabled();
  await expect(row(page, suspended).getByRole('button', { name: `Monitor ${suspended}`, exact: true })).toBeDisabled();
  await closeDirectory(page);

  await page.getByRole('button', { name: 'Open market monitor', exact: true }).click();
  await expect(directory(page).getByRole('button', { name: 'Monitored', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await directory(page).getByLabel('Search instruments', { exact: true }).fill('');
  await expect.poll(async () => (await visibleIds(page)).sort()).toEqual([...watchIds(before)].sort());
  await closeDirectory(page);
  await browse(page);
  await directory(page).getByLabel('Search instruments', { exact: true }).fill('HYPE');
  await expect.poll(async () => (await visibleIds(page)).sort()).toEqual([...hype].sort());
  await unchangedAcquisition(api, before, observed, chartsBefore);
  expect(requests).toEqual([]);
});

test('favorites stay passive and only explicit Restore list reacquires saved exact watches after reload', async ({ display }) => {
  const { page, api } = display;
  await nativeReady(api, starter);
  const observed = acquisition(page);
  const before = await frame(api);
  const chartsBefore = observed.chartReads();
  const starters = watchIds(before);
  expect(starters).toHaveLength(12);
  const requests = observed.actions;
  await browse(page);
  await directory(page).getByLabel('Search instruments', { exact: true }).fill('HYPE');
  for (const id of hype) {
    const favorite = row(page, id).getByRole('button', { name: `Favorite ${id}`, exact: true });
    await expect(favorite).toHaveAttribute('aria-pressed', 'false');
    await favorite.click();
    await expect(favorite).toHaveAttribute('aria-pressed', 'true');
  }
  const favorite = row(page, spot).getByRole('button', { name: `Favorite ${spot}`, exact: true });
  await favorite.click();
  await expect(favorite).toHaveAttribute('aria-pressed', 'false');
  await favorite.click();
  await expect(favorite).toHaveAttribute('aria-pressed', 'true');
  await directory(page).getByRole('button', { name: 'Favorites', exact: true }).click();
  await expect.poll(async () => (await visibleIds(page)).sort()).toEqual([...hype].sort());
  await directory(page).getByRole('button', { name: 'Monitored', exact: true }).click();
  await expect(directory(page).locator('tr[data-market-row]')).toHaveCount(0);
  await directory(page).getByRole('button', { name: 'Favorites', exact: true }).click();
  await unchangedAcquisition(api, before, observed, chartsBefore);
  expect(requests).toEqual([]);
  expect(await storage(page)).toEqual({ local: [], session: [], databases: [], caches: [] });

  await monitor(page, spot);
  const savedIds = [...starters, spot];
  await expect.poll(async () => watchIds(await frame(api))).toEqual(savedIds);
  await expect(row(page, spot)).toHaveAttribute('data-quote-state', 'current');
  await expect(row(page, spot).locator('[data-field="mid"] > strong')).toHaveText(/^\d+(?:\.\d+)?$/);
  const watching = await frame(api);
  const watchingCharts = observed.chartReads();
  expect(watching.selection).toEqual(before.selection);
  expect(watching.generation).toBe(before.generation);
  expect(watching.monitor?.subscriptions).toBe(13);
  expect(watching.telemetry.ingestion.some(item => item.key.instrument_id === spot)).toBe(false);
  expect(requests).toHaveLength(1);
  expect(requests[0]).toMatchObject({ path: '/api/v1/display/watch', body: { instrument_ids: savedIds } });
  await directory(page).getByRole('button', { name: 'Monitored', exact: true }).click();
  await expect.poll(() => visibleIds(page)).toEqual([spot]);
  await directory(page).getByRole('button', { name: 'Favorites', exact: true }).click();
  await expect.poll(async () => (await visibleIds(page)).sort()).toEqual([...hype].sort());
  await savedControls(page);
  await directory(page).getByRole('button', { name: 'Save list', exact: true }).click();
  const saved = await storage(page);
  expect(saved.local).toHaveLength(1);
  expect(saved.local[0]![0]).toBe(savedKey);
  expect(JSON.parse(saved.local[0]![1])).toEqual({ version: 1, favorites: hype, monitored: savedIds });
  expect({ ...saved, local: [] }).toEqual({ local: [], session: [], databases: [], caches: [] });
  await unchangedAcquisition(api, watching, observed, watchingCharts);
  expect(requests).toHaveLength(1);

  const reloadStart = requests.length;
  await page.reload();
  await expect(page.locator('.status')).toHaveText('Local transport: Connected');
  await nativeReady(api, starter);
  const reloaded = await frame(api);
  const reloadedCharts = observed.chartReads();
  expect(reloaded.session_id).not.toBe(before.session_id);
  expect(watchIds(reloaded)).toEqual(starters);
  expect(reloaded.monitor?.subscriptions).toBe(12);
  expect(requests.slice(reloadStart).filter(item => item.path === '/api/v1/sessions')).toHaveLength(1);
  expect(requests.slice(reloadStart).filter(item => ['/api/v1/display/watch', '/api/v1/subscriptions', '/api/v1/comparisons', '/api/v1/display/listings', '/api/v1/discovery'].includes(item.path))).toEqual([]);
  const retired = await api.get(`/api/v1/sessions/${before.session_id}`, { timeout: 2000, maxRedirects: 0 });
  try { expect(retired.status()).toBe(404); } finally { await retired.dispose(); }
  await browse(page);
  await directory(page).getByRole('button', { name: 'Favorites', exact: true }).click();
  await expect.poll(async () => (await visibleIds(page)).sort()).toEqual([...hype].sort());
  for (const id of hype) {
    await expect(row(page, id).getByRole('button', { name: `Favorite ${id}`, exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(row(page, id).getByRole('button', { name: `Monitor ${id}`, exact: true })).toHaveAttribute('aria-pressed', 'false');
    await unmonitored(page, id);
  }
  await unchangedAcquisition(api, reloaded, observed, reloadedCharts);
  await savedControls(page);
  const restoreStart = requests.length;
  const restored = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/display/watch' && response.request().method() === 'POST');
  await directory(page).getByRole('button', { name: 'Restore list', exact: true }).click();
  expect((await restored).ok()).toBe(true);
  await expect.poll(async () => watchIds(await frame(api))).toEqual(savedIds);
  await expect(row(page, spot)).toHaveAttribute('data-quote-state', 'current');
  const afterRestore = await frame(api);
  const restoredCharts = observed.chartReads();
  expect(afterRestore.selection).toEqual(reloaded.selection);
  expect(afterRestore.generation).toBe(reloaded.generation);
  expect(afterRestore.monitor?.subscriptions).toBe(13);
  expect(afterRestore.telemetry.ingestion.some(item => hype.includes(item.key.instrument_id))).toBe(false);
  expect(requests.slice(restoreStart)).toHaveLength(1);
  expect(requests[restoreStart]).toMatchObject({ path: '/api/v1/display/watch', body: { instrument_ids: savedIds } });
  await directory(page).getByRole('button', { name: 'Forget list', exact: true }).click();
  expect(await storage(page)).toEqual({ local: [], session: [], databases: [], caches: [] });
  await expect(directory(page).getByRole('button', { name: 'Restore list', exact: true })).toBeDisabled();
  await unchangedAcquisition(api, afterRestore, observed, restoredCharts);
  expect(requests.slice(restoreStart)).toHaveLength(1);
  for (const id of hype) await expect(row(page, id).getByRole('button', { name: `Favorite ${id}`, exact: true })).toHaveAttribute('aria-pressed', 'true');
});

test('exact nonstarter HYPE spot and perpetual selections retire native streams across rapid switches', async ({ display }) => {
  const { page, api } = display;
  await nativeReady(api, starter);
  const initial = await frame(api);
  const starters = watchIds(initial);
  for (const id of hype) expect(starters).not.toContain(id);
  const { actions: requests } = acquisition(page);
  const receipts: Frame[] = [];
  const cdp = await page.context().newCDPSession(page);
  // Read the real authored socket; no route substitutions or application mutations.
  cdp.on('Network.webSocketFrameReceived', ({ response }) => {
    if (response.opcode !== 1) return;
    const wire = JSON.parse(response.payloadData) as { type?: string; session_id?: string; source?: Frame['source'] };
    if (wire.type !== 'frame' || wire.session_id !== initial.session_id
      || wire.source?.id !== 'live' || !wire.source.synthetic || !wire.source.display_only) return;
    receipts.push(decodeDisplayFrame(wire));
    if (receipts.length > 128) receipts.shift();
  });
  const retiredStreams = new Set(initial.telemetry.ingestion.map(item => item.stream_id));
  let previous = initial;
  try {
    await cdp.send('Network.enable');
    for (const id of [spot, perpetual]) {
      previous = await choose(page, id, previous);
      await nativeReady(api, id);
      await expect(page.getByRole('group', { name: /^Native primary touch:/ })).toBeVisible();
      await expect(page.getByRole('group', { name: 'Native last actual trade', exact: true })).toBeVisible();
      await browse(page);
      type Cut = { session: string | null; generation: string | null; frame: string | null;
        primary: string | null; bid: string; ask: string; spread: string; last: string; unit: string };
      let witness: { cut: Cut; receipt: Frame } | undefined;
      await expect.poll(async () => {
        const cut = await page.evaluate(() => {
          const owner = document.querySelector('section.live-directory')!;
          const header = document.querySelector('header.market-context')!;
          const last = header.querySelector('.hero-price-value');
          return {
            session: owner.getAttribute('data-session-id'), generation: owner.getAttribute('data-generation'),
            frame: owner.getAttribute('data-frame-id'), primary: header.getAttribute('data-primary-instrument'),
            bid: header.querySelector('[data-side="bid"] strong')?.textContent?.trim() ?? '',
            ask: header.querySelector('[data-side="ask"] strong')?.textContent?.trim() ?? '',
            spread: header.querySelector('[data-side="spread"] strong')?.textContent?.trim() ?? '',
            last: Array.from(last?.childNodes ?? []).filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent).join('').trim(),
            unit: last?.querySelector('small')?.textContent?.trim() ?? '',
          };
        });
        const receipt = receipts.find(item => item.session_id === cut.session && item.generation === cut.generation && item.frame_id === cut.frame);
        if (!receipt || ![cut.bid, cut.ask, cut.spread, cut.last].every(value => /^\d+(?:\.\d+)?$/.test(value))) return false;
        witness = { cut, receipt };
        return true;
      }, { message: `${id} visible exact values identify a received native frame, not a later API cut` }).toBe(true);
      // Wait for a qualified DOM cut, not for agreeing decimals: wrong values fail immediately.
      const { cut, receipt } = witness!;
      expect(cut.primary).toBe(id);
      expect(cut.generation).toBe(previous.generation);
      expect(receipt.selection.instrument_id).toBe(id);
      expect(receipt.book?.instrument_id).toBe(id);
      expect(receipt.analytics?.instrument_id).toBe(id);
      const bookLane = receipt.telemetry.ingestion.find(item => item.key.instrument_id === id && item.key.channel === 'book');
      const tradeLane = receipt.telemetry.ingestion.find(item => item.key.instrument_id === id && item.key.channel === 'trades');
      expect(bookLane).toBeDefined();
      expect(tradeLane).toBeDefined();
      expect(receipt.book?.key).toEqual(bookLane!.key);
      expect(receipt.book?.connection_epoch).toBe(bookLane!.connection_epoch);
      const actualTrade = receipt.analytics?.tape.filter(item => !item.trade.is_subscription_history).at(-1);
      expect(actualTrade?.stream_id).toBe(tradeLane!.stream_id);
      const metric = (name: string) => receipt.analytics?.metrics.find(item => item.name === name && item.eligibility.eligible);
      expect(cut.bid).toBe(metric('best_bid')?.value);
      expect(cut.ask).toBe(metric('best_ask')?.value);
      expect(cut.spread).toBe(metric('spread_native')?.value);
      expect(cut.last).toBe(actualTrade?.trade.price);
      expect(cut.unit).toBe('USDC');
      const current = await frame(api);
      expect(watchIds(current)).toEqual(starters);
      expect(current.monitor?.subscriptions).toBe(12);
      expect(current.monitor?.limit).toBe(48);
      expect(current.telemetry.ingestion.some(item => retiredStreams.has(item.stream_id))).toBe(false);
      await expect.poll(async () => (await frame(api)).budget?.connections).toBe(6);
      for (const lane of current.telemetry.ingestion) retiredStreams.add(lane.stream_id);
      await closeDirectory(page);
    }
    // Product pickers are navigation only, even when the base ticker matches.
    // Consecutive confirmed intents do not wait for depth/tape between switches.
    for (const id of [spot, perpetual, spot, perpetual]) {
      const label = id === spot ? 'Spot markets for selected base' : 'Perpetual markets for selected base';
      const beforeOpen = requests.length;
      await page.getByRole('button', { name: new RegExp(`^${label}: `) }).click();
      const option = page.getByRole('dialog', { name: label, exact: true }).getByRole('option').filter({ hasText: id });
      await expect(option).toHaveCount(1);
      await expect(option).toContainText(id === spot ? 'hyperliquid:hypercore:token:authored-hype-token' : 'base HYPE (HYPE)');
      await expect(page.locator('header.market-context')).toHaveAttribute('data-primary-instrument', previous.selection.instrument_id!);
      expect(requests).toHaveLength(beforeOpen);
      const selected = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/subscriptions'
        && response.request().method() === 'POST' && response.request().postDataJSON().instrument_id === id);
      await option.click();
      const response = await selected;
      expect(response.ok()).toBe(true);
      const next = await response.json() as Frame;
      expect(next.session_id).toBe(initial.session_id);
      expect(next.generation).not.toBe(previous.generation);
      expect(next.selection.instrument_id).toBe(id);
      await expect(page.locator('header.market-context')).toHaveAttribute('data-primary-instrument', id);
      await expect(page.locator('header.market-context')).toHaveAttribute('data-generation', next.generation);
      previous = next;
    }
    await nativeReady(api, perpetual);
    const final = await frame(api);
    expect(final.session_id).toBe(initial.session_id);
    expect(final.generation).toBe(previous.generation);
    expect(watchIds(final)).toEqual(starters);
    expect(final.monitor?.subscriptions).toBe(12);
    expect(final.telemetry.ingestion).toHaveLength(2);
    expect(final.telemetry.ingestion.some(item => retiredStreams.has(item.stream_id))).toBe(false);
    await expect.poll(async () => (await frame(api)).budget?.connections).toBe(6);
    expect(requests.map(item => item.path)).toEqual(Array(6).fill('/api/v1/subscriptions'));
    expect(requests.map(item => item.body?.instrument_id)).toEqual([spot, perpetual, spot, perpetual, spot, perpetual]);
    expect(await storage(page)).toEqual({ local: [], session: [], databases: [], caches: [] });
  } finally { await cdp.detach(); }
});
