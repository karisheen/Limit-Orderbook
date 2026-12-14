import { expect, type APIRequestContext, type Page } from '@playwright/test';
import type { Catalog, Frame } from '../src/api';
import { selectableInstrument } from '../src/instrument-metadata';
import { test } from './display-fixture';

const hypeSpot = 'hyperliquid:info:spot:@107';
const hypePerpetual = 'hyperliquid:info:perpetual:HYPE';
const extraWatch = 'kraken:spot-v2:spot:BTC/USDC';
type Registry = { sessions: { id: string }[] };

async function json<T>(api: APIRequestContext, path: string): Promise<T> {
  const response = await api.get(path, { timeout: 2000, maxRedirects: 0 });
  try {
    expect(response.ok(), path).toBe(true);
    return await response.json() as T;
  } finally { await response.dispose(); }
}

async function currentFrame(api: APIRequestContext): Promise<Frame> {
  const registry = await json<Registry>(api, '/api/v1/sessions');
  expect(registry.sessions).toHaveLength(1);
  return json<Frame>(api, `/api/v1/sessions/${registry.sessions[0]!.id}`);
}

async function confirmRefresh(page: Page) {
  const directory = page.getByRole('dialog', { name: 'Market directory', exact: true });
  await directory.getByLabel('Filter venue').selectOption('hyperliquid');
  await directory.getByRole('button', { name: 'Refresh listings', exact: true }).click();
  const response = page.waitForResponse(item => new URL(item.url()).pathname === '/api/v1/display/listings'
    && item.request().method() === 'POST');
  await page.getByRole('button', { name: 'Refresh and reconnect', exact: true }).click();
  return response;
}

test('explicit listing refresh releases its owner before native discovery and preserves the exact HYPE spot primary', async ({ display }) => {
  const { page, api } = display;
  await expect.poll(async () => {
    const frame = await currentFrame(api);
    return frame.monitor?.rows.filter(row => row.state === 'current').length;
  }).toBe(12);
  const initial = await currentFrame(api);
  const starters = initial.monitor!.rows.map(row => row.instrument_id);
  const requests: string[] = [];
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (path === '/api/v1/display/listings' || path === '/api/v1/sessions' || path.startsWith('/api/v1/sessions/')
      || path === '/api/v1/sources' || path === '/api/v1/instruments') requests.push(`${request.method()} ${path}`);
  });
  page.on('response', response => {
    if (response.request().method() === 'DELETE' && response.ok()) requests.push(`RELEASED ${new URL(response.url()).pathname}`);
    if (response.request().method() === 'POST' && new URL(response.url()).pathname === '/api/v1/display/listings' && response.ok()) {
      requests.push('LISTINGS UPDATED');
    }
  });
  await page.getByRole('button', { name: 'Browse markets', exact: true }).click();
  let directory = page.getByRole('dialog', { name: 'Market directory', exact: true });
  await expect(directory.getByRole('button', { name: 'Discover all', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await directory.getByLabel('Filter venue').selectOption('hyperliquid');
  await directory.getByLabel('Search instruments').fill('HYPE');
  await expect(directory.getByRole('button', { name: `Open ${hypeSpot}`, exact: true })).toBeEnabled();
  await expect(directory.getByRole('button', { name: `Open ${hypePerpetual}`, exact: true })).toBeEnabled();
  await directory.getByRole('button', { name: 'Monitored', exact: true }).click();
  await directory.getByRole('button', { name: 'Discover all', exact: true }).click();
  const browsed = await currentFrame(api);
  expect(browsed.session_id).toBe(initial.session_id);
  expect(browsed.selection).toEqual(initial.selection);
  expect(browsed.monitor!.rows.map(row => row.instrument_id)).toEqual(starters);
  expect(browsed.budget?.http_requests).toBe(initial.budget?.http_requests);
  expect(browsed.budget?.subscriptions).toBe(initial.budget?.subscriptions);
  expect(requests.filter(item => item.startsWith('POST ') || item.startsWith('DELETE '))).toEqual([]);

  await directory.getByLabel('Filter venue').selectOption('kraken');
  await directory.getByLabel('Search instruments').fill(extraWatch);
  const watched = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/display/watch'
    && response.request().method() === 'POST');
  await directory.getByRole('button', { name: `Monitor ${extraWatch}`, exact: true }).click();
  expect((await watched).ok()).toBe(true);
  await directory.getByLabel('Filter venue').selectOption('hyperliquid');
  await directory.getByLabel('Search instruments').fill('HYPE');
  await directory.getByRole('button', { name: `Open ${hypeSpot}`, exact: true }).click();
  await expect(page.locator('header.market-context')).toHaveAttribute('data-primary-instrument', hypeSpot);
  await expect.poll(async () => (await currentFrame(api)).book?.instrument_id).toBe(hypeSpot);
  const selected = await currentFrame(api);
  expect(selected.monitor!.rows.map(row => row.instrument_id)).toContain(extraWatch);
  await page.getByRole('button', { name: 'Browse markets', exact: true }).click();
  directory = page.getByRole('dialog', { name: 'Market directory', exact: true });
  await directory.getByLabel('Filter venue').selectOption('hyperliquid');
  await directory.getByRole('button', { name: 'Refresh listings', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Refresh and reconnect', exact: true })).toBeVisible();
  expect(requests.filter(item => item === 'POST /api/v1/display/listings')).toEqual([]);
  expect((await currentFrame(api)).session_id).toBe(selected.session_id);
  requests.length = 0;
  const updated = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/display/listings'
    && response.request().method() === 'POST');
  const replacementCreated = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/sessions'
    && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Refresh and reconnect', exact: true }).click();
  const response = await updated;
  expect(response.ok()).toBe(true);
  expect(response.request().postDataJSON()).toEqual({ venue: 'hyperliquid' });
  const result = await response.json() as { venue: string; active: number; total: number };
  expect(result.venue).toBe('hyperliquid');
  expect(result.active).toBeGreaterThan(0);
  expect(result.total).toBeGreaterThanOrEqual(result.active);
  await expect(page.locator('.status')).toHaveText('Local transport: Connected');
  await expect(page.locator('header.market-context')).toHaveAttribute('data-primary-instrument', hypeSpot);
  const creationResponse = await replacementCreated;
  expect(creationResponse.ok()).toBe(true);
  const admitted = await creationResponse.json() as Frame;
  expect(admitted.session_id).not.toBe(selected.session_id);
  expect(admitted.selection.instrument_id).toBe(hypeSpot);
  let refreshed!: Frame;
  await expect.poll(async () => {
    refreshed = await currentFrame(api);
    // Missing evidence may settle; a populated foreign identity must fail on
    // this very cut below, not disappear inside a readiness retry.
    if (refreshed.session_id !== admitted.session_id || refreshed.generation !== admitted.generation ||
      refreshed.selection.instrument_id !== hypeSpot ||
      refreshed.book && refreshed.book.instrument_id !== hypeSpot ||
      refreshed.analytics && refreshed.analytics.instrument_id !== hypeSpot) return true;
    const readiness = refreshed.market_readiness?.find(item => item.instrument_id === hypeSpot && item.role === 'primary');
    return Boolean(refreshed.book?.bids.length && refreshed.book.asks.length &&
      refreshed.analytics?.tape.some(print => !print.trade.is_subscription_history) &&
      readiness?.book.state === 'current' && readiness.book.eligible &&
      readiness.trades.state === 'current' && readiness.trades.eligible);
  }, { message: 'The new exact HYPE spot owner publishes eligible native book and actual tape in one generation' }).toBe(true);
  expect(refreshed.session_id).not.toBe(selected.session_id);
  expect(refreshed.session_id).toBe(admitted.session_id);
  expect(refreshed.generation).toBe(admitted.generation);
  expect(refreshed.source).toMatchObject({ id: selected.source.id, mode: 'live', display_only: true });
  expect(refreshed.selection.instrument_id).toBe(hypeSpot);
  expect(refreshed.book?.instrument_id).toBe(hypeSpot);
  expect(refreshed.book!.bids.length).toBeGreaterThan(0);
  expect(refreshed.book!.asks.length).toBeGreaterThan(0);
  expect(refreshed.analytics?.instrument_id).toBe(hypeSpot);
  expect(refreshed.analytics!.tape.some(print => !print.trade.is_subscription_history)).toBe(true);
  expect(refreshed.market_readiness?.find(item => item.instrument_id === hypeSpot && item.role === 'primary')).toMatchObject({
    book: { state: 'current', eligible: true }, trades: { state: 'current', eligible: true },
  });
  const watches = refreshed.monitor!.rows.map(row => row.instrument_id);
  for (const starter of starters) expect(watches).toContain(starter);
  expect(watches).not.toContain(extraWatch);
  expect(refreshed.budget!.remaining_seconds).toBeLessThanOrEqual(selected.budget!.remaining_seconds);
  const released = requests.indexOf(`RELEASED /api/v1/sessions/${selected.session_id}`);
  const listingPost = requests.indexOf('POST /api/v1/display/listings');
  const listingConfirmed = requests.indexOf('LISTINGS UPDATED');
  const freshDirectory = requests.indexOf('GET /api/v1/sources', listingConfirmed + 1);
  const freshMetadata = requests.indexOf('GET /api/v1/instruments', listingConfirmed + 1);
  const replacement = requests.indexOf('POST /api/v1/sessions');
  expect(released).toBeGreaterThanOrEqual(0);
  expect(listingPost).toBeGreaterThan(released);
  expect(listingConfirmed).toBeGreaterThan(listingPost);
  expect(freshDirectory).toBeGreaterThan(listingConfirmed);
  expect(freshMetadata).toBeGreaterThan(freshDirectory);
  expect(replacement).toBeGreaterThan(freshMetadata);
  expect(requests.filter(item => item === `DELETE /api/v1/sessions/${selected.session_id}`)).toHaveLength(1);
  expect(requests.filter(item => item === 'POST /api/v1/display/listings')).toHaveLength(1);
  expect(requests.filter(item => item === 'POST /api/v1/sessions')).toHaveLength(1);
  const catalog = await json<Catalog>(api, '/api/v1/instruments?source_id=live&include_sources=false');
  expect(catalog.instruments.filter(item => item.status === 'active' && selectableInstrument(item))).toHaveLength(51);
  expect(catalog.instruments.find(item => item.instrument_id === hypeSpot)).toMatchObject({ instrument_id: hypeSpot, market_type: 'spot' });
  expect(catalog.instruments.find(item => item.instrument_id === hypePerpetual)).toMatchObject({ instrument_id: hypePerpetual, market_type: 'perpetual' });
  expect(catalog.instruments.find(item => item.instrument_id === 'kraken:spot-v2:spot:ADA/USD')?.status).toBe('suspended');
});

test('another live tab refuses refresh after only the requesting owner retires and browsing does not retry', async ({ display }) => {
  const { page, api } = display;
  const first = await currentFrame(api);
  const other = await page.context().newPage();
  try {
    await other.goto('/');
    await expect(other.locator('.status')).toHaveText('Local transport: Connected');
    const registry = await json<Registry>(api, '/api/v1/sessions');
    expect(registry.sessions).toHaveLength(2);
    const otherId = registry.sessions.find(item => item.id !== first.session_id)!.id;
    const mutations: string[] = [];
    page.on('request', request => {
      const path = new URL(request.url()).pathname;
      if (request.method() === 'POST' && ['/api/v1/display/listings', '/api/v1/sessions'].includes(path)) mutations.push(path);
    });
    await page.getByRole('button', { name: 'Browse markets', exact: true }).click();
    const response = await confirmRefresh(page);
    expect(response.status()).toBe(409);
    const directory = page.getByRole('dialog', { name: 'Market directory', exact: true });
    await expect(directory.getByRole('status')).toContainText('No automatic retry or replacement session was made.');
    await expect(page.locator('.status')).toHaveText('Local transport: Listings refresh unavailable');
    await directory.getByLabel('Search instruments').fill('HYPE');
    await directory.getByRole('button', { name: 'Monitored', exact: true }).click();
    await directory.getByRole('button', { name: 'Discover all', exact: true }).click();
    expect((await json<Registry>(api, '/api/v1/sessions')).sessions.map(item => item.id)).toEqual([otherId]);
    expect(mutations).toEqual(['/api/v1/display/listings']);
    await expect(other.locator('.status')).toHaveText('Local transport: Connected');
    expect((await json<Frame>(api, `/api/v1/sessions/${otherId}`)).selection.instrument_id).toBe(first.selection.instrument_id);
  } finally { await other.close(); }
});

test('a repeated explicit refresh surfaces cooldown without recreating or renewing an owner', async ({ display }) => {
  const { page, api } = display;
  await page.getByRole('button', { name: 'Browse markets', exact: true }).click();
  expect((await confirmRefresh(page)).ok()).toBe(true);
  await expect(page.locator('.status')).toHaveText('Local transport: Connected');
  const mutations: string[] = [];
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (request.method() === 'POST' && ['/api/v1/display/listings', '/api/v1/sessions'].includes(path)) mutations.push(path);
  });
  const response = await confirmRefresh(page);
  expect(response.status()).toBe(429);
  await expect(page.locator('.status')).toHaveText('Local transport: Listings refresh unavailable');
  const directory = page.getByRole('dialog', { name: 'Market directory', exact: true });
  await expect(directory.getByRole('status')).toContainText('429');
  await directory.getByLabel('Search instruments').fill(hypeSpot);
  expect((await json<Registry>(api, '/api/v1/sessions')).sessions).toEqual([]);
  expect(mutations).toEqual(['/api/v1/display/listings']);
});
