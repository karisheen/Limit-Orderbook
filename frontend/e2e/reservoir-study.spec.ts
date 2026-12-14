import { expect, type APIRequestContext, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import type { Study } from '../src/history/study-model';
import { test } from './display-fixture';

const source = JSON.parse(readFileSync(new URL('../src/history/reservoir.json', import.meta.url), 'utf8')) as Study;
const day = (hour: number, minute: number, second = 0) => Date.UTC(2026, 10, 17, hour, minute, second);
const first = day(4, 6);
const initial = day(4, 9, 31);
const last = day(4, 10, 30);

async function sessions(api: APIRequestContext) {
  const response = await api.get('/api/v1/sessions', { timeout: 2000, maxRedirects: 0 });
  try {
    expect(response.ok()).toBe(true);
    return (await response.json() as { sessions: { id: string }[] }).sessions;
  } finally { await response.dispose(); }
}

async function storage(page: Page) {
  // Observe the real browser stores, without seeding state or replacing APIs.
  return page.evaluate(async () => ({
    local: Object.entries(localStorage), session: Object.entries(sessionStorage),
    databases: await indexedDB.databases(), caches: await caches.keys(),
    workers: (await navigator.serviceWorker.getRegistrations()).map(worker => worker.scope),
  }));
}

async function temporalEvidence(page: Page, cursor: number, symbol = 'BTC') {
  const root = page.getByTestId('reservoir-study');
  const market = source.markets.find(item => item.symbol === symbol)!;
  await expect(root.getByTestId('study-playhead')).toHaveAttribute('datetime', new Date(cursor).toISOString());
  const chart = root.locator('[data-study-chart]');
  await expect(chart).toBeVisible();
  const closed = market.candles.filter(bar => bar[0] + 60_000 <= cursor);
  await expect(chart).toHaveAttribute('data-candle-count', String(closed.length));
  const lastClosed = closed.at(-1)!;
  await expect(chart).toHaveAttribute('data-last-closed-end', new Date(lastClosed[0] + 60_000).toISOString());
  for (const item of source.markets) {
    const latest = item.candles.filter(bar => bar[0] + 60_000 <= cursor).at(-1);
    const time = root.getByRole('button', { name: `Select ${item.symbol} perpetual` }).locator('time[datetime]');
    if (latest) await expect(time).toHaveAttribute('datetime', new Date(latest[0] + 60_000).toISOString());
    else await expect(time).toHaveCount(0);
  }
  const sampled = root.getByRole('region', { name: 'Sampled L2' });
  await expect(sampled).toBeVisible();
  const book = market.books.filter(item => item[0] <= cursor).at(-1);
  if (cursor === first) {
    expect(book).toBeUndefined();
    expect(await sampled.getAttribute('data-book-ms')).toBeNull();
    await expect(sampled.locator('time[datetime]')).toHaveCount(0);
  } else {
    expect(book).toBeDefined();
    await expect(sampled).toHaveAttribute('data-book-ms', String(book![0]));
    await expect(sampled.locator('time[datetime]')).toHaveAttribute('datetime', new Date(book![0]).toISOString());
    await expect(sampled).toContainText(`Block ${book![1]}`);
  }
  const shown = await root.getByRole('region', { name: 'Crossed executions' })
    .locator('tr[data-trade-ms]').evaluateAll(rows => rows.map(row => ({
      ms: row.getAttribute('data-trade-ms'), time: row.querySelector('time')?.getAttribute('datetime'),
    })));
  const crossed = market.trades.filter(item => item[0] <= cursor);
  if (crossed.length) expect(shown.length).toBeGreaterThan(0);
  expect(shown.map(item => Number(item.ms))).toEqual(
    shown.length ? crossed.slice(-shown.length).reverse().map(item => item[0]) : [],
  );
  for (const row of shown) expect(row.time).toBe(new Date(Number(row.ms)).toISOString());
}

async function noRootOverflow(page: Page) {
  await expect.poll(() => page.evaluate(() =>
    document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1
  )).toBe(true);
}

test('licensed historical study is offline, bounded, inspectable and responsive in the real packaged display', async ({ display }) => {
  const { page: terminal, api, origin } = display;
  expect(new URL(origin).hostname).toBe('127.0.0.1');
  const entry = terminal.getByRole('link', { name: 'Open historical study' });
  if (!await entry.isVisible()) await terminal.locator('summary').filter({ hasText: /^Data source$/ }).click();
  await expect(entry).toHaveAttribute('href', '/?study=reservoir');
  // The fixture boots the normal display first. Close its real owner before entering
  // the study so backend cleanup cannot masquerade as study isolation.
  await terminal.close();
  await expect.poll(() => sessions(api), { message: 'Normal display releases its owner before the study opens' }).toEqual([]);

  const page = await terminal.context().newPage();
  const apiRequests: string[] = [], websockets: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/')) apiRequests.push(`${request.method()} ${url.pathname}`);
  });
  page.on('websocket', socket => websockets.push(socket.url()));
  await page.goto('/?study=reservoir');
  const root = page.getByRole('main', { name: 'Historical reservoir study' });
  await expect(root).toBeVisible();
  await expect(root).toHaveAttribute('data-testid', 'reservoir-study');
  await expect(root.getByText('Historical', { exact: true })).toBeVisible();
  await expect(root).toContainText('17 Nov 2026 UTC');
  await expect(root.getByRole('link', { name: 'Return to normal terminal' })).toHaveAttribute('href', '/');
  const chartCredit = root.getByRole('link', { name: 'Charts by TradingView', exact: true });
  const chartLibraryCredit = root.getByRole('link', { name: 'Charting by TradingView', exact: true });
  const license = root.getByRole('link', { name: /CC BY/i });
  const issuer = root.getByRole('link', { name: 'Hydromancer B.V.' });
  const reservoir = root.getByRole('link', { name: /Hydromancer Reservoir/ });
  const mirror = root.getByRole('link', { name: 'Official HF mirror revision 6b40203b4363771c26d4b1ecfda7dca92263e3d4', exact: true });
  for (const link of [chartCredit, chartLibraryCredit, license, issuer, reservoir, mirror]) await expect(link).toBeVisible();
  await expect(chartCredit).toHaveAttribute('href', 'https://www.tradingview.com/');
  await expect(chartLibraryCredit).toHaveAttribute('href', /tradingview\.com/i);
  await expect(license).toHaveAttribute('href', 'https://creativecommons.org/licenses/by/4.0/');
  await expect(issuer).toHaveAttribute('href', 'https://hydromancer.xyz/');
  await expect(reservoir).toHaveAttribute('href', 'https://reservoir.hydromancer.xyz/');
  await expect(mirror).toHaveAttribute('href', /huggingface\.co\/.*6b40203b4363771c26d4b1ecfda7dca92263e3d4/);
  await expect(root).toContainText(/Hyperliquid/i);
  await expect(root.getByRole('button', { name: 'Select BTC perpetual' })).toHaveAttribute('aria-pressed', 'true');
  await expect(root.getByRole('img', { name: /Historical BTC 1-minute UTC candlesticks and base volume/ })).toBeVisible();
  await expect(root.locator('[data-study-chart] canvas').first()).toBeVisible();
  await expect(root.getByRole('combobox', { name: 'Historical speed' })).toHaveValue('4');
  await expect(root.getByRole('button', { name: 'Play historical study' })).toBeVisible();

  const timeline = root.getByRole('slider', { name: 'Historical time' });
  await expect(timeline).toHaveAttribute('min', String(first));
  await expect(timeline).toHaveAttribute('max', String(last));
  await expect(timeline).toHaveValue(String(initial));
  await temporalEvidence(page, initial);
  const stored = await storage(page);
  expect(stored).toEqual({ local: [], session: [], databases: [], caches: [], workers: [] });
  await noRootOverflow(page);

  await root.getByRole('button', { name: 'Select HYPE perpetual' }).click();
  await expect(root.getByRole('button', { name: 'Select HYPE perpetual' })).toHaveAttribute('aria-pressed', 'true');
  await expect(root.locator('[data-study-chart]')).toHaveAttribute('aria-label', 'HYPE historical publisher candles');
  await expect(root.getByLabel('Selected market evidence')).toContainText('HYPE / USDC');
  await temporalEvidence(page, initial, 'HYPE');
  await root.getByRole('button', { name: 'Select BTC perpetual' }).click();
  await expect(root.getByRole('button', { name: 'Select BTC perpetual' })).toHaveAttribute('aria-pressed', 'true');
  await expect(root.locator('[data-study-chart]')).toHaveAttribute('aria-label', 'BTC historical publisher candles');
  await expect(root.getByLabel('Selected market evidence')).toContainText('BTC / USDT');
  await temporalEvidence(page, initial);

  await timeline.focus();
  await timeline.press('ArrowLeft');
  await expect(timeline).toHaveValue(String(initial - 1000));
  await temporalEvidence(page, initial - 1000);
  await timeline.press('ArrowRight');
  await expect(timeline).toHaveValue(String(initial));
  await temporalEvidence(page, initial);
  await timeline.press('Home');
  await expect(timeline).toHaveValue(String(first));
  await temporalEvidence(page, first);
  const countAtStart = Number(await root.locator('[data-study-chart]').getAttribute('data-candle-count'));
  await timeline.press('ArrowLeft');
  await expect(timeline).toHaveValue(String(first));
  await timeline.press('End');
  await expect(timeline).toHaveValue(String(last));
  await temporalEvidence(page, last);
  const countAtEnd = Number(await root.locator('[data-study-chart]').getAttribute('data-candle-count'));
  expect(countAtEnd).toBeGreaterThan(countAtStart);
  await timeline.press('ArrowRight');
  await expect(timeline).toHaveValue(String(last));
  await timeline.press('ArrowLeft');
  await expect(timeline).toHaveValue(String(last - 1000));
  await root.getByRole('button', { name: 'Play historical study' }).click();
  await expect(timeline).toHaveValue(String(last));
  await expect(root.getByRole('button', { name: 'Play historical study' })).toBeVisible();
  await expect(root.getByRole('button', { name: 'Pause historical study' })).toHaveCount(0);
  await temporalEvidence(page, last);
  await expect(root.getByText(/\bstale\b/i)).toHaveCount(0);
  await expect(root.locator('.hero-freshness, .source-banner, [data-testid="replay-step"]')).toHaveCount(0);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(root).toBeVisible();
  await expect(root.locator('[data-study-chart]')).toBeVisible();
  await noRootOverflow(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await noRootOverflow(page);
  expect(await storage(page)).toEqual(stored);
  await page.reload();
  await expect(root).toBeVisible();
  await expect(timeline).toHaveValue(String(initial));
  await expect(root.getByRole('button', { name: 'Select BTC perpetual' })).toHaveAttribute('aria-pressed', 'true');
  await expect(root.getByRole('button', { name: 'Play historical study' })).toBeVisible();
  expect(await storage(page)).toEqual(stored);
  expect(apiRequests).toEqual([]);
  expect(websockets).toEqual([]);
  expect(await sessions(api)).toEqual([]);
});
