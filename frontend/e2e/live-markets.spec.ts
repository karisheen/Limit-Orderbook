import { expect, type APIRequestContext, type Page } from '@playwright/test';
import type { Catalog, Frame } from '../src/api';
import { test } from './display-fixture';

const kraken = 'kraken:spot-v2:spot:BTC/USD';
const coinbase = 'coinbase:advanced-trade:spot:BTC-USD';
const binance = 'binance-us:spot-v3:spot:BTCUSDT';
const perpetual = 'hyperliquid:info:perpetual:BTC';
const usdc = 'kraken:spot-v2:spot:BTC/USDC';
const excludedUsdcAlias = 'coinbase:advanced-trade:spot:BTC-USDC';
const suspended = 'kraken:spot-v2:spot:ADA/USD';
const venues = [kraken, coinbase, binance, perpetual];
type Registry = { sessions: { id: string }[] };

async function json<T>(api: APIRequestContext, path: string): Promise<T> {
  const response = await api.get(path, { maxRedirects: 0 });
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

function markets(page: Page) {
  return page.getByRole('dialog', { name: 'Market directory', exact: true });
}

async function openMarkets(page: Page) {
  await page.getByRole('button', { name: 'Open market monitor' }).click();
  await expect(markets(page).getByRole('button', { name: 'Monitored', exact: true })).toBeVisible();
}

function row(page: Page, id: string) {
  return page.locator('tr[data-market-row]').filter({ has: page.locator(`[data-instrument-id="${id}"]`) });
}

async function selectedNative(api: APIRequestContext, id: string, oldGeneration?: string) {
  await expect.poll(async () => {
    const current = await frame(api);
    const readiness = current.market_readiness?.find(item => item.instrument_id === id && item.role === 'primary');
    const lanes = current.telemetry.ingestion.filter(item => item.key.instrument_id === id);
    return {
      identity: current.selection.instrument_id,
      changed: oldGeneration === undefined || current.generation !== oldGeneration,
      book: current.book?.instrument_id,
      depth: Boolean(current.book?.bids.length && current.book.asks.length),
      bookReady: readiness?.book.state,
      tradesReady: readiness?.trades.state,
      bookFrames: lanes.some(item => item.key.channel === 'book' || item.key.channel === 'level2' || item.key.channel.startsWith('depth') || item.key.channel === 'l2Book'),
      tradeFrames: lanes.some(item => (item.key.channel === 'trades' || item.key.channel === 'market_trades' || item.key.channel === 'trade') && BigInt(item.processed_frames) > 0n),
      actualTrade: current.analytics?.tape.some(item => !item.trade.is_subscription_history) ?? false,
    };
  }, { message: `Only ${id} owns the current native book and actual tape` }).toEqual({
    identity: id, changed: true, book: id, depth: true, bookReady: 'current', tradesReady: 'current',
    bookFrames: true, tradeFrames: true, actualTrade: true,
  });
}

async function choose(page: Page, api: APIRequestContext, id: string, previous: Frame) {
  const subscription = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/subscriptions'
    && response.request().method() === 'POST' && response.request().postDataJSON().instrument_id === id);
  await page.getByRole('button', { name: `Select ${id}`, exact: true }).click();
  const response = await subscription;
  expect(response.ok()).toBe(true);
  const switched = await response.json() as Frame;
  expect(switched.selection.instrument_id).toBe(id);
  expect(switched.generation).not.toBe(previous.generation);
  await expect(page.locator('header.market-context')).toHaveAttribute('data-primary-instrument', id);
  await expect(page.locator('header.market-context')).toHaveAttribute('data-generation', switched.generation);
  await selectedNative(api, id, previous.generation);
  await expect(page.getByRole('group', { name: new RegExp(`^Native primary touch: `) })).not.toContainText('—');
  return switched;
}

// One synchronous DOM cut: partial sides and withheld context are valid, not movement.
async function mids(page: Page) {
  return page.evaluate(ids => {
    const values = ids.map(id => {
      const button = document.querySelector(`[data-quote-id="${id}"]`);
      const value = button?.querySelector('[data-quote-mid]')?.textContent?.trim() ?? '';
      return button?.getAttribute('data-quote-state') === 'current' && /^\d+(?:\.\d+)?$/.test(value) ? value : null;
    });
    return values.every((value): value is string => value !== null) ? values : null;
  }, venues);
}

async function referencePrices(page: Page) {
  return page.getByRole('region', { name: `Exact market ${perpetual}`, exact: true }).evaluate(node => {
    const mark = node.querySelector('[data-field="mark"]')?.textContent?.trim() ?? '';
    const oracle = node.querySelector('[data-field="oracle"]')?.textContent?.trim() ?? '';
    return /^\d+(?:\.\d+)?$/.test(mark) && /^\d+(?:\.\d+)?$/.test(oracle) && mark !== oracle ? [mark, oracle] : null;
  });
}

// Independent exact fixed-point ordering; never round native prices through Number.
function comparePrices(left: string, right: string) {
  const [leftWhole, leftFraction = ''] = left.split('.');
  const [rightWhole, rightFraction = ''] = right.split('.');
  const places = Math.max(leftFraction.length, rightFraction.length);
  const a = BigInt(leftWhole + leftFraction.padEnd(places, '0'));
  const b = BigInt(rightWhole + rightFraction.padEnd(places, '0'));
  return a < b ? -1 : a > b ? 1 : 0;
}

async function inspect(page: Page, id: string) {
  const toggle = row(page, id).getByRole('button', { name: `Inspect ${id}`, exact: true });
  if (await toggle.getAttribute('aria-expanded') !== 'true') await toggle.click();
  const details = page.getByRole('region', { name: `Exact market ${id}`, exact: true });
  await expect(details).toBeVisible();
  return details;
}

async function closeMarkets(page: Page) {
  await page.keyboard.press('Escape');
  await expect(markets(page)).not.toBeVisible();
  await expect(page.getByRole('button', { name: 'Open market monitor', exact: true })).toBeFocused();
}

test('four independently moving native venue midpoints remain visible while only Kraken owns depth', async ({ display }) => {
  const { page, api } = display;
  const ribbon = page.getByRole('region', { name: 'Monitored markets' });
  await expect(ribbon).toBeVisible();
  await expect.poll(async () => {
    const current = await frame(api);
    const rows = current.monitor?.rows ?? [];
    return venues.map(id => {
      const quote = rows.find(item => item.instrument_id === id);
      return Boolean(quote?.state === 'current' && quote.touch?.mid && quote.epoch > 0);
    });
  }).toEqual([true, true, true, true]);
  let before: string[] | null = null;
  await expect.poll(async () => {
    before = await mids(page);
    return before !== null;
  }, { message: 'All four native midpoints coexist in one complete rendered cut' }).toBe(true);
  await expect.poll(async () => {
    const after = await mids(page);
    return after?.map((mid, i) => mid !== before?.[i]) ?? [];
  }, { message: 'Every native midpoint changes between complete rendered cuts' }).toEqual([true, true, true, true]);
  const current = await frame(api);
  expect(current.selection.instrument_id).toBe(kraken);
  expect(current.monitor?.rows).toHaveLength(12);
  expect(current.telemetry.ingestion.filter(item => venues.slice(1).includes(item.key.instrument_id)
    && ['book', 'level2', 'l2Book', 'trade', 'trades', 'market_trades'].includes(item.key.channel))).toEqual([]);
});

test('explicit watch addition and removal never acquire native depth or replace primary', async ({ display }) => {
  const { page, api } = display;
  const catalog = await json<Catalog>(api, '/api/v1/instruments?source_id=live&include_sources=false');
  expect(catalog.instruments.map(item => item.instrument_id)).not.toContain(excludedUsdcAlias);
  const spot = catalog.instruments.find(item => item.instrument_id === usdc)!;
  expect(spot).toBeDefined();
  expect(spot.quote.ticker).toBe('USDC');
  await openMarkets(page);
  const directory = markets(page);
  await directory.getByRole('button', { name: 'Discover all' }).click();
  await directory.getByLabel('Filter venue').selectOption('kraken');
  await directory.getByLabel('Filter quote').selectOption(spot.quote.asset_id);
  await directory.getByLabel('Filter market').selectOption('spot');
  await directory.getByLabel('Search instruments').fill('BTC');
  await expect(row(page, usdc)).toBeVisible();
  await expect(row(page, kraken)).toHaveCount(0);
  await expect(row(page, coinbase)).toHaveCount(0);
  await expect(row(page, excludedUsdcAlias)).toHaveCount(0);
  const before = await frame(api);
  const added = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/display/watch'
    && response.request().method() === 'POST');
  await row(page, usdc).getByRole('button', { name: `Monitor ${usdc}` }).click();
  expect((await added).ok()).toBe(true);
  await expect.poll(async () => {
    const current = await frame(api);
    const watched = current.monitor?.rows.find(item => item.instrument_id === usdc);
    return { count: current.monitor?.rows.length, quote: Boolean(watched?.state === 'current' && watched.touch?.mid),
      primary: current.selection.instrument_id, generation: current.generation,
      depthOrTape: current.telemetry.ingestion.some(item => item.key.instrument_id === usdc
        && ['book', 'level2', 'trade', 'market_trades'].includes(item.key.channel)) };
  }).toEqual({ count: 13, quote: true, primary: kraken, generation: before.generation, depthOrTape: false });
  await expect(directory.getByRole('status')).toContainText(`Monitor ${usdc} confirmed.`);
  await closeMarkets(page);
  await openMarkets(page);
  await expect(await inspect(page, usdc)).toContainText('USDC');
  const removed = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/display/watch'
    && response.request().method() === 'POST');
  await row(page, usdc).getByRole('button', { name: `Stop monitoring ${usdc}` }).click();
  expect((await removed).ok()).toBe(true);
  await expect.poll(async () => (await frame(api)).monitor?.rows.map(item => item.instrument_id)).not.toContain(usdc);
  expect((await frame(api)).selection.instrument_id).toBe(kraken);
  await expect(directory.getByRole('status')).toContainText(`Stop monitoring ${usdc} confirmed.`);
  await closeMarkets(page);
});

test('discovery filters preserve exact settlement, disabled listings and non-invented derivative context', async ({ display }) => {
  const { page, api } = display;
  const catalog = await json<Catalog>(api, '/api/v1/instruments?source_id=live&include_sources=false');
  expect(catalog.instruments.map(item => item.instrument_id)).not.toContain(excludedUsdcAlias);
  const spot = catalog.instruments.find(item => item.instrument_id === usdc)!;
  expect(spot).toBeDefined();
  const perp = catalog.instruments.find(item => item.instrument_id === perpetual)!;
  expect(spot.quote.ticker).toBe('USDC');
  expect(perp.quote.ticker).toBe('USDT');
  expect(perp.settlement?.ticker).toBe('USDC');
  await openMarkets(page);
  const directory = markets(page);
  await directory.getByRole('button', { name: 'Discover all' }).click();
  await directory.getByLabel('Filter venue').selectOption('kraken');
  await directory.getByLabel('Filter quote').selectOption(spot.quote.asset_id);
  await directory.getByLabel('Filter market').selectOption('spot');
  await directory.getByLabel('Search instruments').fill('BTC');
  await expect(row(page, usdc)).toBeVisible();
  await expect(row(page, kraken)).toHaveCount(0);
  await expect(row(page, coinbase)).toHaveCount(0);
  await expect(row(page, excludedUsdcAlias)).toHaveCount(0);
  await directory.getByLabel('Filter quote').selectOption('');
  await directory.getByLabel('Filter venue').selectOption('');
  await directory.getByLabel('Filter market').selectOption('');
  await directory.getByLabel('Search instruments').fill('ADA');
  await expect(row(page, suspended)).toContainText(/suspended/i);
  await expect(row(page, suspended).getByRole('button', { name: `Open ${suspended}` })).toBeDisabled();
  await expect(row(page, suspended).getByRole('button', { name: `Monitor ${suspended}` })).toBeDisabled();
  expect((await frame(api)).selection.instrument_id).toBe(kraken);
  await directory.getByLabel('Search instruments').fill('BTC');
  await directory.getByLabel('Filter market').selectOption('perpetual');
  await expect(row(page, perpetual)).toBeVisible();
  const details = await inspect(page, perpetual);
  await expect(details).toContainText('USDC');
  for (const field of ['Mark', 'Oracle', 'Index', 'Funding', 'Open interest']) {
    await expect(details).toContainText(field);
  }
  let before: string[] | null = null;
  await expect.poll(async () => {
    before = await referencePrices(page);
    return before !== null;
  }, { message: 'Distinct native mark and oracle coexist in a complete rendered cut' }).toBe(true);
  await expect.poll(async () => {
    const after = await referencePrices(page);
    return after?.map((price, i) => price !== before?.[i]) ?? [];
  }, { message: 'Both mark and oracle change without counting withheld context as movement' }).toEqual([true, true]);
  await expect(details.locator('[data-field="index"]')).toContainText('—');
  expect((await frame(api)).selection.instrument_id).toBe(kraken);
});

test('price sort compares exact compatible native markets rather than converting settlement units', async ({ display }) => {
  const { page } = display;
  const before = await frame(display.api);
  expect(before.source).toMatchObject({ id: 'live', mode: 'live', synthetic: true, display_only: true });
  expect(before.selection.instrument_id).toBe(kraken);
  type Receipt = Readonly<{
    session_id: string; generation: string; frame_id: string;
    instrument_id: string; state: string; epoch: string; received_wall_ns: string;
    bid: string; ask: string; mid: string; spread: string;
  }>;
  const receipts: Receipt[] = [];
  const cdp = await page.context().newCDPSession(page);
  // This authored fixture permits only its display socket. Observe Chromium's
  // receipts without replacing handlers, routing messages or touching app state.
  cdp.on('Network.webSocketFrameReceived', ({ response }) => {
    if (response.opcode !== 1) return;
    // references-v1 interns analytical evidence, not these native monitor fields.
    const current = JSON.parse(response.payloadData) as Frame & { reference_table?: unknown[] };
    if (current.version !== '1' || current.type !== 'frame' || !Array.isArray(current.reference_table)
      || current.session_id !== before.session_id || current.source.id !== 'live'
      || current.source.mode !== 'live' || !current.source.synthetic || !current.source.display_only) return;
    const native = current.monitor?.rows.find(item => item.instrument_id === kraken);
    const quote = native?.touch;
    if (native?.state !== 'current' || !quote?.mid || !quote.bid || !quote.ask || !quote.spread) return;
    receipts.push(Object.freeze({
      session_id: current.session_id, generation: current.generation, frame_id: current.frame_id,
      instrument_id: native.instrument_id, state: native.state, epoch: String(native.epoch),
      received_wall_ns: quote.received_wall_ns,
      bid: quote.bid, ask: quote.ask, mid: quote.mid, spread: quote.spread,
    }));
    if (receipts.length > 128) receipts.shift();
  });
  try {
    await cdp.send('Network.enable');
    await openMarkets(page);
    const directory = markets(page);
    await directory.getByRole('button', { name: 'Discover all' }).click();
    await directory.getByLabel('Search instruments').fill('BTC');
    await directory.getByLabel('Filter quote').selectOption('');
    await directory.getByRole('button', { name: 'Monitored', exact: true }).click();
    const usd = [kraken, coinbase];
    await expect.poll(() => page.locator('tr[data-market-row]').evaluateAll((nodes, ids) =>
      ids.every(id => {
        const node = nodes.find(candidate => candidate.getAttribute('data-market-row') === id);
        return node?.getAttribute('data-quote-state') === 'current'
          && /^\d+(?:\.\d+)?$/.test(node.querySelector('[data-field="mid"] > strong')?.textContent?.trim() ?? '');
      }), usd)).toBe(true);
    const sort = directory.getByRole('button', { name: 'Sort by Mid', exact: true });
    // Observe the real click before React's delegated handler. Ordering deliberately
    // holds this cut while later prices move; comparing against a later cut is wrong.
    const [sortCut] = await Promise.all([
      sort.evaluate(node => {
        const cut = Promise.withResolvers<{ id: string; mid: string }[]>();
        node.addEventListener('click', () => cut.resolve(Array.from(document.querySelectorAll('tr[data-market-row]'), row => ({
          id: row.getAttribute('data-market-row') ?? '',
          mid: row.querySelector('[data-field="mid"] > strong')?.textContent?.trim() ?? '',
        }))), { once: true });
        return cut.promise;
      }),
      sort.click(),
    ]);
    const usdRows = sortCut.filter(item => usd.includes(item.id));
    expect(usdRows).toHaveLength(2);
    for (const item of usdRows) expect(item.mid).toMatch(/^\d+(?:\.\d+)?$/);
    const expected = [...usdRows].sort((a, b) => comparePrices(a.mid, b.mid) || a.id.localeCompare(b.id)).map(item => item.id);
    await expect(directory.getByRole('columnheader').filter({
      has: page.getByRole('button', { name: 'Sort by Mid', exact: true }),
    })).toHaveAttribute('aria-sort', 'ascending');
    await expect.poll(() => page.locator('tr[data-market-row]').evaluateAll((nodes, ids) =>
      nodes.map(node => node.getAttribute('data-market-row')).filter(id => id !== null && ids.includes(id)), usd)).toEqual(expected);
    type RenderedQuote = {
      receipt: { [Field in keyof Receipt]: string | null | undefined };
      instrument: string | null | undefined; symbol: string | undefined; quote: string | undefined;
      bidUnit: string | undefined; askUnit: string | undefined;
    };
    const sample = (): Promise<RenderedQuote> => row(page, kraken).evaluate(node => {
      const owner = node.closest('section.live-directory');
      return {
        receipt: {
          session_id: owner?.getAttribute('data-session-id'),
          generation: owner?.getAttribute('data-generation'),
          frame_id: owner?.getAttribute('data-frame-id'),
          instrument_id: node.getAttribute('data-market-row'),
          state: node.getAttribute('data-quote-state'),
          epoch: node.getAttribute('data-quote-epoch'),
          received_wall_ns: node.getAttribute('data-quote-received-ns'),
          mid: node.querySelector('[data-field="mid"] > strong')?.textContent?.trim(),
          bid: node.querySelector('[data-field="bid"] > span')?.textContent?.trim(),
          ask: node.querySelector('[data-field="ask"] > span')?.textContent?.trim(),
          spread: node.querySelector('[data-field="spread"]')?.textContent?.trim(),
        },
        instrument: node.querySelector('[data-instrument-id]')?.getAttribute('data-instrument-id'),
        symbol: node.querySelector('.live-symbol')?.textContent?.trim(),
        quote: node.querySelector('[data-field="mid"] > small')?.textContent?.trim(),
        bidUnit: node.querySelector('[data-field="bid_size"] > span')?.textContent?.trim(),
        askUnit: node.querySelector('[data-field="ask_size"] > span')?.textContent?.trim(),
      };
    });
    let witness: { rendered: RenderedQuote; receipt: Receipt } | undefined;
    await expect.poll(async () => {
      const rendered = await sample();
      const receipt = receipts.find(item => item.session_id === rendered.receipt.session_id
        && item.generation === rendered.receipt.generation && item.frame_id === rendered.receipt.frame_id);
      if (!receipt) return false;
      witness = { rendered, receipt };
      return true;
    }, { message: 'The visible native quote identifies an observed completed display frame' }).toBe(true);
    // Poll only for an observed frame, never for agreeing values. Once matched,
    // a wrong epoch, receipt, state or decimal must fail this very DOM cut.
    expect(witness!.receipt.session_id).toBe(before.session_id);
    expect(witness!.receipt.generation).toBe(before.generation);
    expect(witness!.rendered.receipt).toEqual(witness!.receipt);
    expect(witness!.rendered).toMatchObject({
      instrument: kraken, symbol: 'BTC/USD', quote: 'USD', bidUnit: 'BTC', askUnit: 'BTC',
    });
    const after = await frame(display.api);
    expect(after.session_id).toBe(before.session_id);
    expect(after.generation).toBe(before.generation);
    expect(after.selection.instrument_id).toBe(kraken);
    await expect(row(page, binance).locator('[data-field="last"]')).toContainText('—');
    await expect(row(page, binance).locator('[data-field="mid"]')).toContainText('USDT');
  } finally {
    await cdp.detach();
  }
});

test('System Channels separates inbound and accepted-book ages at the authored frame publication', async ({ display }) => {
  const { page, api } = display;
  await selectedNative(api, kraken);
  const before = await frame(api);
  expect(before.source).toMatchObject({ id: 'live', mode: 'live', synthetic: true, display_only: true });
  const receipts: Frame[] = [];
  const cdp = await page.context().newCDPSession(page);
  // Observe the authored offline socket, without routing frames or changing app state.
  cdp.on('Network.webSocketFrameReceived', ({ response }) => {
    if (response.opcode !== 1) return;
    const current = JSON.parse(response.payloadData) as Frame;
    if (current.type !== 'frame' || current.session_id !== before.session_id
      || current.source.id !== 'live' || !current.source.synthetic || !current.source.display_only) return;
    receipts.push(current);
    if (receipts.length > 128) receipts.shift();
  });
  try {
    await cdp.send('Network.enable');
    await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true }).click();
    const system = page.getByRole('region', { name: 'System', exact: true });
    await system.getByRole('button', { name: 'Channels', exact: true }).click();
    const detail = system.getByRole('region', { name: 'Channel evidence', exact: true });
    const operational = detail.getByRole('region', { name: 'Operational time evidence', exact: true });
    await expect(operational).toBeVisible();
    await expect(operational).toContainText('Neither clock nor an empty backlog grants market validity, freshness, or recovery credit.');
    await expect(detail.getByRole('region', { name: 'Raw frame processing', exact: true })).toBeVisible();
    type RenderedTiming = {
      session: string | null; generation: string | null; frame: string | null;
      stream: string | null | undefined; epoch: string | null | undefined;
      facts: Record<string, string>;
    };
    const sample = (): Promise<RenderedTiming> => detail.evaluate(node => {
      const registry = node.querySelector('.sys-channel-registry');
      return {
        session: node.getAttribute('data-session-id'), generation: node.getAttribute('data-generation'), frame: node.getAttribute('data-frame-id'),
        stream: registry?.getAttribute('data-stream-id'), epoch: registry?.getAttribute('data-connection-epoch'),
        facts: Object.fromEntries(Array.from(node.querySelectorAll('dd[data-field]'), field =>
          [field.getAttribute('data-field')!, field.textContent?.trim() ?? ''])),
      };
    });
    let witness: { rendered: RenderedTiming; receipt: Frame } | undefined;
    await expect.poll(async () => {
      const rendered = await sample();
      const receipt = receipts.find(item => item.session_id === rendered.session && item.generation === rendered.generation && item.frame_id === rendered.frame);
      if (!receipt) return false;
      witness = { rendered, receipt };
      return true;
    }, { message: 'Operational time evidence identifies one observed authored frame, not a later API cut' }).toBe(true);
    const { rendered, receipt } = witness!;
    const native = receipt.telemetry.ingestion.find(item => item.stream_id === rendered.stream)!;
    expect(native).toBeDefined();
    expect(native.key.instrument_id).toBe(kraken);
    expect(native.key.channel).toBe('book');
    expect(rendered.epoch).toBe(native.connection_epoch);
    expect(rendered.facts.published_mono_ns).toBe(receipt.telemetry.published_mono_ns);
    expect(native.last_receive_mono_ns).toMatch(/^\d+$/);
    expect(native.last_book_observation_mono_ns).toMatch(/^\d+$/);
    expect(native.analytical_queue_depth).toMatch(/^\d+$/);
    expect(rendered.facts.last_receive_mono_ns).toBe(native.last_receive_mono_ns);
    expect(rendered.facts.last_book_observation_mono_ns).toBe(native.last_book_observation_mono_ns);
    expect(rendered.facts.analytical_queue_depth).toBe(native.analytical_queue_depth);
    const published = BigInt(receipt.telemetry.published_mono_ns);
    const inboundAge = published - BigInt(native.last_receive_mono_ns!);
    const bookAge = published - BigInt(native.last_book_observation_mono_ns!);
    expect(inboundAge >= 0n && bookAge >= 0n).toBe(true);
    expect(rendered.facts.last_receive_age_ns).toBe(inboundAge.toString());
    expect(rendered.facts.last_book_observation_age_ns).toBe(bookAge.toString());
    const after = await frame(api);
    expect(after.session_id).toBe(before.session_id);
    expect(after.generation).toBe(before.generation);
    expect(after.selection.instrument_id).toBe(kraken);
  } finally {
    await cdp.detach();
  }
});

test('exact primary switches supersede generation, book, actual trades and visible native touch', async ({ display }) => {
  const { page, api } = display;
  let previous = await frame(api);
  await selectedNative(api, kraken);
  for (const id of [coinbase, binance, perpetual, kraken]) {
    previous = await choose(page, api, id, previous);
    const current = await frame(api);
    expect(current.session_id).toBe(previous.session_id);
    expect(current.book?.instrument_id).toBe(id);
    const native = page.getByRole('group', { name: /^Native primary touch:/ });
    await expect(native).toContainText(id === perpetual ? 'USDT' : id === binance ? 'USDT' : 'USD');
    await expect(page.getByRole('group', { name: 'Native last actual trade', exact: true }).locator('.hero-price-value')).not.toContainText('—');
    const depth = page.locator('.depth-ladder');
    await expect(depth.getByTestId('grouped-ladder')).toBeVisible();
    await expect(depth.getByLabel('Ungrouped native best prices')).toBeVisible();
    // The grouped cut has its own frontier; require its displayed identity and
    // valid native touch, not atomic price/as-of equality with the primary frame.
    await expect.poll(async () => {
      const shown = await depth.evaluate(node => {
        const ladder = node.querySelector('[data-testid="grouped-ladder"]');
        const touch = node.querySelector('.dom-touch-strip');
        const bid = touch?.querySelector('.bid strong');
        const ask = touch?.querySelector('.ask strong');
        return {
          instrument: ladder?.getAttribute('data-presented-instrument'),
          generation: ladder?.getAttribute('data-presented-generation'),
          diagnostic: ladder?.classList.contains('dom-diagnostic') ?? true,
          bid: bid?.getAttribute('title') ?? '',
          ask: ask?.getAttribute('title') ?? '',
          bidText: bid?.textContent?.trim().replaceAll(',', '') ?? '',
          askText: ask?.textContent?.trim().replaceAll(',', '') ?? '',
        };
      });
      const prices = [shown.bid, shown.ask, shown.bidText, shown.askText];
      return {
        instrument: shown.instrument,
        generation: shown.generation,
        diagnostic: shown.diagnostic,
        validTouch: prices.every(price => /^\d+(?:\.\d+)?$/.test(price) && comparePrices(price, '0') > 0)
          && comparePrices(shown.bid, shown.ask) < 0,
      };
    }, { message: `${id} renders current grouped depth and ungrouped native bid/ask` }).toEqual({
      instrument: id, generation: previous.generation, diagnostic: false, validTouch: true,
    });
  }
});

test('watched prices do not silently enroll books; analytical comparison and context require separate intent', async ({ display }) => {
  const { page, api } = display;
  const context = perpetual;
  await openMarkets(page);
  const directory = markets(page);
  await directory.getByRole('button', { name: 'Discover all' }).click();
  await directory.getByLabel('Search instruments').fill('BTC-USD');
  await expect(row(page, coinbase)).toBeVisible();
  const before = await frame(api);
  expect(before.selection).toMatchObject({ instrument_id: kraken, comparison_ids: [], context_ids: [] });
  await (await inspect(page, coinbase)).getByRole('button', { name: `Add comparison ${coinbase}`, exact: true }).click();
  await expect.poll(async () => (await frame(api)).selection.comparison_ids).toEqual([coinbase]);
  await directory.getByLabel('Search instruments').fill(context);
  await (await inspect(page, context)).getByRole('button', { name: `Add context ${context}`, exact: true }).click();
  await expect.poll(async () => (await frame(api)).selection.context_ids).toEqual([context]);
  const enrolled = await frame(api);
  expect(enrolled.selection.instrument_id).toBe(kraken);
  expect(enrolled.monitor?.rows.map(item => item.instrument_id)).toEqual(before.monitor?.rows.map(item => item.instrument_id));
  await (await inspect(page, context)).getByRole('button', { name: `Remove context ${context}`, exact: true }).click();
  await expect.poll(async () => (await frame(api)).selection.context_ids).toEqual([]);
  await directory.getByLabel('Search instruments').fill('BTC-USD');
  await (await inspect(page, coinbase)).getByRole('button', { name: `Remove comparison ${coinbase}`, exact: true }).click();
  await expect.poll(async () => (await frame(api)).selection.comparison_ids).toEqual([]);
});

test('keyboard market discovery and local scrolling do not overflow Chromium at wide or narrow widths', async ({ display }) => {
  const { page } = display;
  const quoteButtons = page.getByRole('region', { name: 'Monitored markets' }).locator('[data-quote-id]');
  await expect(quoteButtons).toHaveCount(12);
  await quoteButtons.first().focus();
  await page.keyboard.press('ArrowRight');
  await expect(quoteButtons.nth(1)).toBeFocused();
  await page.keyboard.press('End');
  await expect(quoteButtons.last()).toBeFocused();
  await page.keyboard.press('Home');
  await expect(quoteButtons.first()).toBeFocused();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await quoteButtons.first().focus();
    await page.keyboard.press('/');
    const search = markets(page).getByLabel('Search instruments');
    await expect(search).toBeFocused();
    await search.fill('BTC');
    if (width === 390) {
      const hyperliquid = row(page, perpetual);
      await hyperliquid.scrollIntoViewIfNeeded();
      await expect(hyperliquid.locator('.live-identity')).toContainText('Hyperliquid');
      await expect(hyperliquid.getByText('USDT quote', { exact: true })).toBeVisible();
      await expect(hyperliquid.getByText('USDC settle', { exact: true })).toBeVisible();
      await expect.poll(() => hyperliquid.evaluate(node => {
        const identity = node.querySelector('.live-open small');
        const mid = node.querySelector('[data-field="mid"]');
        if (!identity || !mid) return false;
        const text = document.createRange();
        text.selectNodeContents(identity);
        const lines = Array.from(text.getClientRects());
        const price = mid.getBoundingClientRect();
        return lines.length > 0 && price.width > 0 && lines.every(line => line.right <= price.left + 0.5);
      }), { message: 'Long Hyperliquid identity never intrudes into the native midpoint at 390px' }).toBe(true);
    }
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    await page.keyboard.press('Escape');
    await expect(markets(page)).not.toBeVisible();
    await expect(quoteButtons.first()).toBeFocused();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    await expect(page.getByRole('region', { name: 'Monitored markets' })).toBeVisible();
    if (width === 390) {
      const workspace = page.getByRole('button', { name: 'Workspace controls' });
      await workspace.click();
      await expect(page.getByRole('combobox', { name: 'Theme', exact: true })).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(workspace).toHaveAttribute('aria-expanded', 'false');
      await expect(workspace).toBeFocused();
      await expect(page.getByRole('tablist', { name: 'Market panes' })).toBeVisible();
      await expect(page.getByRole('tab', { name: /Book/i }).first()).toBeVisible();
      await expect(page.getByRole('tab', { name: /Tape/i }).first()).toBeVisible();
    }
  }
});
