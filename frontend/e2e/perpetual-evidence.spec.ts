import { expect, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import type { Frame } from '../src/api';
import { decodeDisplayFrame } from '../src/display-frame';
import { test } from './display-fixture';

type RenderedEvidence = {
  session: string | null | undefined; generation: string | null | undefined; frame: string | null | undefined;
  identity: string | null | undefined; primaryState: string | null | undefined;
  primaryTouch: Record<string, string>; monitorTouch: Record<string, string>;
  context: Record<string, string>; inspected: Record<string, string | undefined>;
};

const perpetual = 'hyperliquid:info:perpetual:HYPE';
const spot = 'hyperliquid:info:spot:@107';
const referenceFields = ['mark', 'oracle', 'index', 'funding', 'open_interest', 'day_notional_volume'] as const;
const directory = (page: Page) => page.getByRole('dialog', { name: 'Market directory', exact: true });
const row = (page: Page) => directory(page).locator(`tr[data-market-row="${perpetual}"]`);
const reference = (page: Page) => page.getByRole('group', { name: 'Separate venue reference prices', exact: true });
const statistic = (page: Page, name: string) => reference(page).locator('.hero-context-price').filter({
  has: page.getByText(name, { exact: true }),
});
const fact = (details: Locator, name: string) => details.locator('dt').filter({ hasText: new RegExp(`^${name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`) }).locator('+ dd');

async function json<T>(api: APIRequestContext, path: string): Promise<T> {
  const response = await api.get(path, { timeout: 2000, maxRedirects: 0 });
  try {
    expect(response.ok(), path).toBe(true);
    return await response.json() as T;
  } finally { await response.dispose(); }
}

async function frame(api: APIRequestContext): Promise<Frame> {
  const registry = await json<{ sessions: { id: string }[] }>(api, '/api/v1/sessions');
  expect(registry.sessions).toHaveLength(1);
  return json<Frame>(api, `/api/v1/sessions/${registry.sessions[0]!.id}`);
}

async function slash(page: Page) {
  await page.getByRole('button', { name: 'Open market monitor', exact: true }).focus();
  await page.keyboard.press('/');
  await expect(directory(page).getByLabel('Search instruments', { exact: true })).toBeFocused();
  await expect(directory(page).getByRole('button', { name: 'Discover all', exact: true })).toHaveAttribute('aria-pressed', 'true');
}

async function inspect(page: Page) {
  await row(page).getByRole('button', { name: `Inspect ${perpetual}`, exact: true }).click();
  const details = page.getByRole('region', { name: `Exact market ${perpetual}`, exact: true });
  await expect(details).toBeVisible();
  return details;
}

async function nativeReady(api: APIRequestContext) {
  await expect.poll(async () => {
    const current = await frame(api);
    const ready = current.market_readiness?.find(item => item.instrument_id === perpetual && item.role === 'primary');
    return {
      primary: current.selection.instrument_id, book: current.book?.instrument_id,
      depth: Boolean(current.book?.bids.length && current.book.asks.length),
      tape: current.analytics?.instrument_id === perpetual && current.analytics.tape.some(item => !item.trade.is_subscription_history),
      bookCurrent: ready?.book.state, tradesCurrent: ready?.trades.state,
      channels: current.telemetry.ingestion.map(item => [item.key.instrument_id, item.key.channel]).sort(),
    };
  }, { message: 'Exact HYPE owns native book and actual tape, independently of quote context' }).toEqual({
    primary: perpetual, book: perpetual, depth: true, tape: true,
    bookCurrent: 'current', tradesCurrent: 'current',
    channels: [[perpetual, 'book'], [perpetual, 'trades']],
  });
}

// Independent integer arithmetic checks the displayed native decimals, not rounded Numbers.
function exactTouch(values: Record<string, string>) {
  const prices = ['bid', 'ask', 'mid', 'spread'].map(field => values[field]!);
  for (const price of prices) expect(price).toMatch(/^\d+(?:\.\d+)?$/);
  const places = Math.max(...prices.map(price => price.split('.')[1]?.length ?? 0));
  const [bid, ask, mid, spread] = prices.map(price => {
    const [whole, fraction = ''] = price.split('.');
    return BigInt(whole + fraction.padEnd(places, '0'));
  });
  expect(ask! > bid!).toBe(true);
  expect(spread).toBe(ask! - bid!);
  expect(2n * mid!).toBe(bid! + ask!);
}

test('slash selects exact nonstarter HYPE; explicit monitoring supplies independently labeled native perpetual context', async ({ display }) => {
  const { page, api } = display;
  const before = await frame(api);
  expect(before.source).toMatchObject({ id: 'live', mode: 'live', synthetic: true, display_only: true });
  const starters = before.monitor!.rows.map(item => item.instrument_id);
  expect(starters).toHaveLength(12);
  expect(starters).not.toContain(perpetual);
  expect(starters).not.toContain(spot);

  await slash(page);
  await directory(page).getByLabel('Search instruments', { exact: true }).fill('HYPE');
  await expect.poll(() => directory(page).locator('tr[data-market-row]').evaluateAll(nodes =>
    nodes.map(node => node.getAttribute('data-market-row')).sort())).toEqual([perpetual, spot].sort());
  await expect(row(page)).toHaveAttribute('data-quote-state', 'not monitored');
  await expect(row(page).locator('[data-field="mid"]')).toHaveText('Not monitored');
  await directory(page).getByLabel('Search instruments', { exact: true }).fill(perpetual);
  const selecting = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/subscriptions'
    && response.request().method() === 'POST' && response.request().postDataJSON().instrument_id === perpetual);
  await row(page).getByRole('button', { name: `Open ${perpetual}`, exact: true }).click();
  const selectedResponse = await selecting;
  expect(selectedResponse.ok()).toBe(true);
  const selected = await selectedResponse.json() as Frame;
  expect(selected.session_id).toBe(before.session_id);
  expect(selected.generation).not.toBe(before.generation);
  expect(selected.selection.instrument_id).toBe(perpetual);
  await expect(directory(page)).not.toBeVisible();
  await expect(page.locator('header.market-context')).toHaveAttribute('data-primary-instrument', perpetual);
  await expect(page.locator('header.market-context')).toHaveAttribute('data-generation', selected.generation);
  await nativeReady(api);
  expect((await frame(api)).monitor!.rows.map(item => item.instrument_id)).toEqual(starters);

  // Selecting native book/tape is not permission to acquire an additional quote watch.
  for (const name of ['Mark', 'Oracle', 'Index', 'Funding rate (native)', 'Open interest', 'Day volume (native notional)']) {
    await expect(statistic(page, name).locator('strong')).toHaveText('—');
  }
  await expect(reference(page).locator('.hero-freshness')).toHaveText('context unavailable');
  await expect(statistic(page, 'Funding payment').locator('strong')).toHaveText('Every 1h (documented)');
  await expect(page.locator('.hero-touch .hero-freshness')).toHaveAttribute('data-state', 'current');

  await slash(page);
  await directory(page).getByLabel('Search instruments', { exact: true }).fill(perpetual);
  await expect(row(page)).toHaveAttribute('data-market-role', 'current');
  const details = await inspect(page);
  for (const field of referenceFields) {
    await expect.poll(() => details.locator(`[data-field="${field}"]`).evaluate(node => node.firstChild?.textContent?.trim())).toBe('—');
  }
  await expect(fact(details, 'Reference channel / age')).toHaveText('Unavailable');
  await expect(fact(details, 'Base ticker')).toHaveText('HYPE');
  await expect(fact(details, 'Quote ticker')).toHaveText('USDC');
  await expect(fact(details, 'Settlement ticker')).toHaveText('USDC');

  const receipts: Frame[] = [];
  const cdp = await page.context().newCDPSession(page);
  // Observe real authored display frames only; no routed replies, clock overrides or app-state writes.
  cdp.on('Network.webSocketFrameReceived', ({ response }) => {
    if (response.opcode !== 1) return;
    const raw = JSON.parse(response.payloadData) as Frame;
    if (raw.type !== 'frame' || raw.session_id !== selected.session_id || raw.generation !== selected.generation
      || raw.selection.instrument_id !== perpetual || !raw.source.synthetic || !raw.source.display_only) return;
    receipts.push(decodeDisplayFrame(raw));
    if (receipts.length > 48) receipts.shift();
  });
  try {
    await cdp.send('Network.enable');
    const watching = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/display/watch'
      && response.request().method() === 'POST');
    await row(page).getByRole('button', { name: `Monitor ${perpetual}`, exact: true }).click();
    expect((await watching).ok()).toBe(true);
    await expect(row(page).getByRole('button', { name: `Stop monitoring ${perpetual}`, exact: true })).toHaveAttribute('aria-pressed', 'true');

    // One synchronous DOM cut joins the primary and inspector to an actually received frame.
    const sample = (): Promise<RenderedEvidence> => row(page).evaluate((node, fields) => {
      const owner = node.closest('section.live-directory');
      const primary = document.querySelector('.hero-native');
      const inspection = owner?.querySelector('[data-market-inspection]');
      const text = (root: Element | null | undefined, selector: string) => root?.querySelector(selector)?.textContent?.trim() ?? '';
      return {
        session: owner?.getAttribute('data-session-id'), generation: owner?.getAttribute('data-generation'), frame: owner?.getAttribute('data-frame-id'),
        identity: document.querySelector('header.market-context')?.getAttribute('data-primary-instrument'),
        primaryState: primary?.querySelector('.hero-touch .hero-freshness')?.getAttribute('data-state'),
        primaryTouch: Object.fromEntries(['bid', 'ask', 'mid', 'spread'].map(field => [field, text(primary, `.hero-touch [data-side="${field}"] strong`)])),
        monitorTouch: Object.fromEntries(['bid', 'ask', 'mid', 'spread'].map(field => [field,
          text(node, field === 'mid' ? '[data-field="mid"] > strong' : field === 'spread' ? '[data-field="spread"]' : `[data-field="${field}"] > span`)])),
        context: Object.fromEntries(Array.from(primary?.querySelectorAll('.hero-context-price') ?? [], item =>
          [text(item, ':scope > span'), text(item, 'strong')])),
        inspected: Object.fromEntries(fields.map(field => [field, inspection?.querySelector(`[data-field="${field}"]`)?.firstChild?.textContent?.trim()])),
      };
    }, referenceFields);
    let witness: { rendered: RenderedEvidence; receipt: Frame } | undefined;
    await expect.poll(async () => {
      const rendered = await sample();
      const receipt = receipts.find(item => item.session_id === rendered.session && item.generation === rendered.generation && item.frame_id === rendered.frame);
      const quote = receipt?.monitor?.rows.find(item => item.instrument_id === perpetual);
      // Partial optional-field frames are valid; do not require observing their short window.
      if (!receipt || !quote?.touch?.mid || !quote.context?.mark || !quote.context.oracle || !quote.context.funding
        || !quote.context.open_interest || !quote.context.day_notional_volume || rendered.primaryState !== 'current') return false;
      witness = { rendered, receipt };
      return true;
    }, { message: 'Complete native perpetual evidence is associated with one observed authored frame' }).toBe(true);
    const { rendered, receipt } = witness!;
    const quote = receipt.monitor!.rows.find(item => item.instrument_id === perpetual)!;
    const context = quote.context!;
    expect(rendered.identity).toBe(perpetual);
    expect(receipt.selection).toMatchObject({ instrument_id: perpetual, comparison_ids: [], context_ids: [] });
    for (const [field, metricName] of [['bid', 'best_bid'], ['ask', 'best_ask'], ['mid', 'mid'], ['spread', 'spread_native']]) {
      const metric = receipt.analytics!.metrics.find(item => item.name === metricName)!;
      expect(metric.eligibility.eligible).toBe(true);
      expect(metric.instrument_id).toBe(perpetual);
      expect(metric.asof).toEqual(receipt.book!.asof);
      expect(rendered.primaryTouch[field!]).toBe(metric.value);
      expect(rendered.monitorTouch[field!]).toBe(quote.touch![field as 'bid' | 'ask' | 'mid' | 'spread']);
    }
    exactTouch(rendered.primaryTouch);
    exactTouch(rendered.monitorTouch);
    expect(context.channel).toBe('activeAssetCtx');
    expect(context.exchange_ns).toBeNull();
    expect(context.funding).toBe('0.000012');
    expect(context.day_notional_volume).toBe('1234567.890000');
    expect(context.index).toBeUndefined();
    for (const [field, name] of [['mark', 'Mark'], ['oracle', 'Oracle'], ['funding', 'Funding rate (native)'],
      ['open_interest', 'Open interest'], ['day_notional_volume', 'Day volume (native notional)']] as const) {
      expect(rendered.context[name]).toBe(context[field]);
      expect(rendered.inspected[field]).toBe(context[field]);
    }
    expect(rendered.context.Index).toBe('—');
    expect(rendered.inspected.index).toBe('—');
    expect(rendered.context['Funding payment']).toBe('Every 1h (documented)');
    await expect(statistic(page, 'Open interest')).toContainText('HYPE (base)');
    await expect(statistic(page, 'Funding payment')).toHaveAttribute('title', /payment frequency, not an inferred rate interval or a next-payment countdown/);
    await expect(fact(details, 'Funding rate (native)')).toContainText('Exact native rate; no annualization or inferred rate interval');
    await expect(fact(details, 'Funding payment')).toContainText('Every 1h (documented)');
    await expect(fact(details, 'Funding payment')).toContainText('Exchange funding timestamp and next payment time unavailable; no countdown inferred from receipt time.');
    await expect(fact(details, 'Open interest (HYPE)')).toContainText('Native base quantity; not quote notional');
    await expect(fact(details, 'Day volume (native notional)')).toContainText('Native dayNtlVlm · independently aged with context; no USD / USDT / USDC conversion.');
    await expect(fact(details, 'Reference channel / age')).toContainText('activeAssetCtx');
    await expect(fact(details, 'Reference exchange UTC')).toContainText('Not reported; receipt time is not exchange time');
    await expect(fact(details, 'Reference received UTC')).toContainText(/\d+ ns/);
    await expect(fact(details, 'Index (USDC)')).toContainText('Only a reported index; never an oracle substitute');
    await expect(fact(details, 'Quote channel / age')).toContainText('bbo');
    const monitored = await frame(api);
    expect(monitored.monitor!.rows.map(item => item.instrument_id)).toEqual([...starters, perpetual]);
    expect(monitored.session_id).toBe(selected.session_id);
    expect(monitored.generation).toBe(selected.generation);
    await nativeReady(api);

    // Real stop-monitoring removes context, not the separately acquired primary book/tape.
    const stopping = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/display/watch'
      && response.request().method() === 'POST');
    await row(page).getByRole('button', { name: `Stop monitoring ${perpetual}`, exact: true }).click();
    expect((await stopping).ok()).toBe(true);
    await expect(row(page)).toHaveAttribute('data-quote-state', 'not monitored');
    await expect(reference(page).locator('.hero-freshness')).toHaveText('context unavailable');
    for (const name of ['Mark', 'Oracle', 'Funding rate (native)', 'Open interest', 'Day volume (native notional)']) {
      await expect(statistic(page, name).locator('strong')).toHaveText('—');
    }
    await expect(fact(details, 'Reference channel / age')).toHaveText('Unavailable');
    for (const field of referenceFields) {
      await expect.poll(() => details.locator(`[data-field="${field}"]`).evaluate(node => node.firstChild?.textContent?.trim())).toBe('—');
    }
    await page.keyboard.press('Escape');
    await expect(directory(page)).not.toBeVisible();
    await nativeReady(api);
    const stopped = await frame(api);
    expect(stopped.monitor!.rows.map(item => item.instrument_id)).toEqual(starters);
    expect(stopped.generation).toBe(selected.generation);
  } finally { await cdp.detach(); }
});
