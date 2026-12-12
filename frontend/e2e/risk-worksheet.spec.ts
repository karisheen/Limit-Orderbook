import { expect, test } from '@playwright/test';
import type { Page, Request, Response } from '@playwright/test';
import type { Catalog, Costs, Frame, ProposalRisk } from '../src/api';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';

// Real offline native calculations only: no routes, injected state, fabricated
// responses, account setup or order writes. Track session ownership at request start.
type Creation = { frame: Frame } | { error: unknown };
type Ledger = { creates: Map<Request, { input: unknown; result: Promise<Creation> }>; writes: string[] };
const ledgers = new WeakMap<Page, Ledger>();
const reads = new Set([
  'market-data', 'visualization', 'visualization/ack', 'ladder', 'candles', 'positioning',
  'costs', 'proposal-risk', 'paper/query', 'paper/runs', 'paper/archive', 'journal/query',
  'alerts/query', 'alerts/evidence', 'context', 'research/query',
].map(path => `/api/v1/${path}`));
const pathOf = (request: Request) => new URL(request.url()).pathname;
const next = (page: Page, endpoint: string) => page.waitForResponse(response =>
  pathOf(response.request()) === `/api/v1/${endpoint}` && response.request().method() === 'POST');
const tabs = (page: Page) => page.getByRole('tablist', { name: 'Research pane', exact: true });
const riskPanel = (page: Page) => page.getByRole('region', { name: 'Proposed trade risk', exact: true });
const costsPanel = (page: Page) => page.locator('.costs-panel').filter({
  has: page.getByRole('heading', { name: 'Proposed order & comparable venue costs', exact: true }),
});

async function body<T>(pending: Promise<Response>): Promise<T> {
  const response = await pending;
  expect(response.ok(), `${response.status()} ${response.url()}: ${await response.text()}`).toBe(true);
  return await response.json() as T;
}

test.beforeEach(async ({ page }) => {
  const ledger: Ledger = { creates: new Map(), writes: [] };
  ledgers.set(page, ledger);
  page.on('request', request => {
    const path = pathOf(request);
    const method = request.method();
    if (path === '/api/v1/sessions' && method === 'POST') {
      const input: unknown = request.postDataJSON();
      const result = (async (): Promise<Creation> => {
        try {
          const response = await request.response();
          if (response?.status() !== 201) throw new Error(`Session creation: ${response?.status() ?? 'no response'}`);
          const frame = await response.json() as Frame;
          expect(frame.session_id).toMatch(/^[0-9a-f]{32}$/);
          return { frame };
        } catch (error) { return { error }; }
      })();
      ledger.creates.set(request, { input, result });
    }
    if (path.startsWith('/api/v1/') && !['GET', 'HEAD', 'OPTIONS'].includes(method)
      && !(method === 'POST' && reads.has(path))) ledger.writes.push(`${method} ${path}`);
  });
});

test.afterEach(async ({ page, request }) => {
  const ledger = ledgers.get(page)!;
  const errors: unknown[] = [];
  for (const creation of ledger.creates.values()) await creation.result;
  try { await page.close(); } catch (error) { errors.push(error); }
  const owned = new Set<string>();
  for (const creation of ledger.creates.values()) {
    const result = await creation.result;
    if ('error' in result) errors.push(result.error);
    else owned.add(result.frame.session_id);
  }
  for (const id of owned) {
    try {
      const response = await request.delete(`/api/v1/sessions/${id}`, fixtureHttp);
      expect(response.ok() || response.status() === 404).toBe(true);
    } catch (error) { errors.push(error); }
  }
  try {
    const response = await request.get('/api/v1/sessions', fixtureHttp);
    expect(response.ok()).toBe(true);
    const listed = await response.json() as { sessions: { id: string }[] };
    expect(listed.sessions.filter(session => owned.has(session.id))).toEqual([]);
  } catch (error) { errors.push(error); }
  if (errors.length) throw new AggregateError(errors, `Risk worksheet teardown: ${errors.map(String).join('; ')}`);
});

async function openDemo(page: Page) {
  const catalog = await readFixtureCatalog(page.request);
  const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
  if (!source) throw new Error('Risk worksheet requires the actual ready offline synthetic demo');
  const created = next(page, 'sessions');
  const scoped = page.waitForResponse(response => {
    const url = new URL(response.url());
    return response.request().method() === 'GET' && url.pathname === '/api/v1/instruments'
      && url.searchParams.get('source_id') === source.id && url.searchParams.get('include_sources') === 'false';
  });
  await page.goto(`/?source=${encodeURIComponent(source.id)}`);
  let frame = await body<Frame>(created);
  const selectedCatalog = await body<Catalog>(scoped);
  expect(frame.source.id).toBe(source.id);
  expect(frame.source.synthetic).toBe(true);
  expect(frame.status).toBe('paused');
  const creation = ledgers.get(page)!.creates.get((await created).request())!;
  expect(creation.input).toMatchObject({ mode: 'demo', source_id: source.id });
  await expect(page.locator('.status')).toContainText('Connected');
  const instrument = selectedCatalog.instruments.find(item => item.base.ticker === 'ETH'
    && item.venue === 'binance-global' && item.market_type === 'spot');
  if (!instrument) throw new Error('Native demo ETH spot instrument is required');
  if (frame.selection.instrument_id !== instrument.instrument_id) {
    const watchlist = page.locator('.native-controls details').filter({ has: page.locator(':scope > summary', { hasText: /^Watchlist$/ }) });
    if (await watchlist.getAttribute('open') === null) await watchlist.locator(':scope > summary').click();
    await page.getByLabel('Search instruments').fill('ETH');
    const selected = next(page, 'subscriptions');
    await page.locator('.native-watchlist').getByTitle(instrument.instrument_id, { exact: true }).click();
    frame = await body<Frame>(selected);
  }
  expect(frame.selection.instrument_id).toBe(instrument.instrument_id);
  expect(frame.book?.asks.length).toBeGreaterThan(0);
  expect(frame.book?.bids.length).toBeGreaterThan(0);
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Simulation', exact: true }).click();
  await tabs(page).getByRole('tab', { name: 'Costs & proposed risk', exact: true }).click();
  return frame;
}

async function assertRisk(page: Page, response: ProposalRisk) {
  const pane = riskPanel(page);
  await expect(pane.locator('.estimate-grid .number')).toHaveText([
    response.base_quantity, response.suggested_base_quantity, response.gross_loss, response.fee_cost, response.estimated_loss,
  ].map(value => value ?? 'Unavailable'));
  const evidence = pane.locator('details').filter({ has: page.getByText('Exact inputs, source identity and server evidence', { exact: true }) });
  await expect.poll(async () => JSON.parse(await evidence.locator('pre').textContent() ?? 'null').response).toEqual(response);
  await expect(pane.getByRole('table', { name: 'Native hypothetical loss worksheet', exact: true })).toContainText(response.quote_asset_id);
}

for (const width of [1280, 390]) {
  test(`native scenario worksheet retains unknown fees, dated assumptions and read-only ownership at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const frame = await openDemo(page);
    const writes = [...ledgers.get(page)!.writes];
    const entry = frame.book!.asks[0].price;
    const stop = frame.book!.bids[0].price;
    const feeDate = new Date(Number(BigInt(frame.book!.asof.receive_wall_ns) / 1_000_000n)).toISOString().slice(0, 10);
    await page.getByLabel('Proposal entry price', { exact: true }).fill(entry);
    await page.getByLabel('Proposal stop price', { exact: true }).fill(stop);
    await page.getByLabel('Proposal base quantity', { exact: true }).fill('0.010000000000000000');
    const unknownResponse = next(page, 'proposal-risk');
    await page.getByTestId('proposal-risk-calculate').click();
    const unknown = await body<ProposalRisk>(unknownResponse);
    expect((await unknownResponse).request().postDataJSON()).toEqual({
      session_id: frame.session_id, generation: frame.generation, side: 'buy', entry_price: entry,
      stop_price: stop, base_quantity: '0.010000000000000000',
    });
    expect(unknown.gross_loss).not.toBeNull();
    expect(unknown.fee_cost).toBeNull();
    expect(unknown.estimated_loss).toBeNull();
    await assertRisk(page, unknown);
    await expect(riskPanel(page).getByLabel('Calculated scenario inputs')).toContainText('Unknown · not zero');

    await page.getByLabel('Proposal fee assumption', { exact: true }).selectOption('assumed');
    await page.getByLabel('Proposal fee basis points', { exact: true }).fill('12.500000000000000001');
    await page.getByLabel('Proposal fee date', { exact: true }).fill(feeDate);
    await page.getByLabel('Proposal fee provenance', { exact: true }).fill('Explicit dated worksheet assumption');
    await expect(riskPanel(page)).toContainText('Inputs changed · stale result');
    await assertRisk(page, unknown);
    const assumedResponse = next(page, 'proposal-risk');
    await page.getByTestId('proposal-risk-calculate').click();
    const assumed = await body<ProposalRisk>(assumedResponse);
    expect((await assumedResponse).request().postDataJSON()).toMatchObject({
      fee_bps: '12.500000000000000001', fee_date: feeDate, fee_provenance: 'Explicit dated worksheet assumption',
    });
    expect(assumed.eligible).toBe(true);
    expect(assumed.fee_cost).not.toBeNull();
    expect(assumed.estimated_loss).not.toBeNull();
    await assertRisk(page, assumed);
    await expect(riskPanel(page).getByLabel('Calculated scenario inputs')).toContainText(feeDate);
    await expect(riskPanel(page)).not.toContainText('Inputs changed · stale result');
    await page.getByLabel('Proposal base quantity', { exact: true }).fill('0.02');
    await expect(riskPanel(page)).toContainText('Inputs changed · stale result');
    await assertRisk(page, assumed);

    const unknownCostsResponse = next(page, 'costs');
    await page.getByTestId('estimate').click();
    const unknownCosts = await body<Costs>(unknownCostsResponse);
    expect(unknownCosts.estimate).not.toBeNull();
    expect(unknownCosts.estimate!.fee_amount).toBeNull();
    expect(unknownCosts.estimate!.effective_price).toBeNull();
    await expect(costsPanel(page).getByRole('table', { name: 'Native depth-cost worksheet', exact: true })).toContainText('Unavailable');
    await page.getByLabel('Fee assumption', { exact: true }).selectOption('assumed');
    await page.getByLabel('Fee basis points', { exact: true }).fill('12.5');
    await page.getByLabel('Fee date', { exact: true }).fill(feeDate);
    await page.getByLabel('Fee provenance', { exact: true }).fill('Explicit dated worksheet assumption');
    await expect(costsPanel(page)).toContainText('Inputs changed · recalculate');
    const costsResponse = next(page, 'costs');
    await page.getByTestId('estimate').click();
    const costs = await body<Costs>(costsResponse);
    expect(costs.estimate!.fee_amount).not.toBeNull();
    expect(costs.matrix.length).toBeGreaterThan(0);
    const estimate = costs.estimate!;
    await expect(costsPanel(page).locator('.estimate-grid .number')).toHaveText([
      estimate.filled_base_quantity, estimate.unfilled_base_quantity, estimate.filled_native_quantity,
      estimate.vwap, estimate.notional_quote, estimate.slippage_quote, estimate.slippage_bps,
      estimate.fee_amount, estimate.effective_price,
    ].map(value => value ?? 'Unavailable'));
    for (let index = 0; index < costs.matrix.length; index++) {
      const pair = costs.matrix[index];
      const row = costsPanel(page).locator('.pair-table tbody tr').nth(index);
      await expect(row.locator('.number')).toHaveText([
        pair.feasible_base_quantity, pair.gross_reference, pair.depth_slippage, pair.buy_fee,
        pair.sell_fee, pair.rebalance_cost, pair.latency_stress, pair.net, pair.net_bps,
      ].map(value => value ?? 'Unavailable'));
      await expect(row).toContainText(pair.numeraire);
    }
    await expect(costsPanel(page).getByLabel('Calculated depth-cost inputs')).toContainText(feeDate);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

    // The same worksheet remains inspectable in the analytical drawer, without
    // copying values into an order or changing its native request ownership.
    await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
    if (!await tabs(page).isVisible()) await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
    await tabs(page).getByRole('tab', { name: 'Costs & proposed risk', exact: true }).click();
    await assertRisk(page, assumed);
    await tabs(page).getByRole('tab', { name: 'Core analytics', exact: true }).click();
    const analytics = page.locator('.analytics-panel');
    await expect(analytics.getByText('Exact shared-core values · no browser financial engine', { exact: true })).toBeVisible();
    await analytics.getByLabel('Depth band', { exact: true }).selectOption('25');
    await analytics.getByRole('tablist', { name: 'Analytics view', exact: true }).getByRole('tab', { name: 'profile', exact: true }).click();
    await expect(analytics).toContainText('Executed volume, not resting liquidity.');
    await analytics.getByRole('tablist', { name: 'Analytics view', exact: true }).getByRole('tab', { name: 'evidence', exact: true }).click();
    await expect(analytics).toContainText('not identity, intent, queue or hidden-size claims');
    const currentResponse = await page.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp);
    expect(currentResponse.ok()).toBe(true);
    const current = await currentResponse.json() as Frame;
    expect(current).toMatchObject({ session_id: frame.session_id, generation: frame.generation, source: frame.source,
      selection: frame.selection, status: 'paused', replay: frame.replay });
    expect(ledgers.get(page)!.creates.size).toBe(1);
    expect(ledgers.get(page)!.writes).toEqual(writes);
    expect(writes.every(write => write === 'POST /api/v1/sessions' || write === 'POST /api/v1/subscriptions')).toBe(true);
  });
}
