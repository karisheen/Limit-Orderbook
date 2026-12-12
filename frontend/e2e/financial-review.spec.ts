import { expect, test } from '@playwright/test';
import type { Page, Request, Response } from '@playwright/test';
import type { Frame, Instrument } from '../src/api';
import type { PaperResponse } from '../src/workflow-api';
import { drainRoutes, trackedRoute } from './route-lifecycle';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';

// Actual paused offline demo and native accounting only. Transport-failure tests
// forward real commands before hiding their receipts; no financial responses,
// document state, funds, source identities or fixtures are injected. Each test
// creates its own run, and teardown releases only decoded owned session IDs.
type Creation = { frame: Frame } | { error: unknown };
type Ledger = {
  creates: Map<Request, { input: unknown; result: Promise<Creation> }>;
  writes: { path: string; input: unknown }[];
};
const ledgers = new WeakMap<Page, Ledger>();
const readPosts = new Set([
  'market-data', 'visualization', 'visualization/ack', 'ladder', 'candles', 'positioning',
  'costs', 'proposal-risk', 'paper/query', 'paper/runs', 'paper/archive', 'journal/query',
  'alerts/query', 'alerts/evidence', 'context', 'research/query',
].map(path => `/api/v1/${path}`));
const pathOf = (request: Request) => new URL(request.url()).pathname;
const limits = { orders_limit: 100, fills_limit: 100, funding_payments_limit: 100, liquidations_limit: 100 };
const balance = '1000.12345678901234567890123456789';
const exactQuantity = '0.011000000000000000000000000000000000';
const paperPanel = (page: Page) => page.getByRole('tabpanel', { name: 'Paper', exact: true });
const review = (page: Page) => page.getByRole('region', { name: 'Simulated order review', exact: true });
const submit = (page: Page) => paperPanel(page).getByRole('button', { name: 'Submit simulated order', exact: true });
const orderWrites = (page: Page) => ledgers.get(page)!.writes.filter(write => write.path === '/api/v1/paper/orders');
const next = (page: Page, endpoint: string) => page.waitForResponse(response =>
  pathOf(response.request()) === `/api/v1/${endpoint}` && response.request().method() === 'POST');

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
    const input: unknown = request.postData() === null ? null : request.postDataJSON();
    if (path === '/api/v1/sessions' && method === 'POST') {
      // Register at request start, not only after successful response headers.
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
      && !(method === 'POST' && readPosts.has(path))) ledger.writes.push({ path, input });
  });
});

test.afterEach(async ({ page, request }) => {
  const ledger = ledgers.get(page)!;
  const errors: unknown[] = [];
  for (const creation of ledger.creates.values()) await creation.result;
  try { await drainRoutes(page); } catch (error) { errors.push(error); }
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
  if (errors.length) throw new AggregateError(errors, `Financial review teardown: ${errors.map(String).join('; ')}`);
});

async function navigate(page: Page, name: 'Market' | 'Microstructure' | 'Capture & Replay' | 'Simulation' | 'Research') {
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
  await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
}

async function openDemo(page: Page) {
  const catalog = await readFixtureCatalog(page.request);
  const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
  if (!source) throw new Error('Financial review requires the native ready offline demo');
  const created = next(page, 'sessions');
  await page.goto(`/?source=${encodeURIComponent(source.id)}`);
  let frame = await body<Frame>(created);
  expect(frame.source.id).toBe(source.id);
  expect(frame.source.synthetic).toBe(true);
  expect(frame.status).toBe('paused');
  await expect(page.locator('.status')).toContainText('Connected');
  const instrument = catalog.instruments.find(item => item.venue === 'binance-global' && item.market_type === 'spot' && item.base.ticker === 'ETH');
  if (!instrument) throw new Error('Native demo ETH spot instrument required');
  frame = await selectInstrument(page, instrument);
  expect(frame.book?.instrument_id).toBe(instrument.instrument_id);
  return { frame, instrument, catalog };
}

async function selectInstrument(page: Page, instrument: Instrument) {
  const watchlist = page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ });
  if (await watchlist.locator('..').getAttribute('open') === null) await watchlist.click();
  await page.getByLabel('Search instruments', { exact: true }).fill(instrument.instrument_id);
  const selected = next(page, 'subscriptions');
  await page.getByTitle(instrument.instrument_id, { exact: true }).click();
  const frame = await body<Frame>(selected);
  expect(frame.selection.instrument_id).toBe(instrument.instrument_id);
  return frame;
}

async function configure(page: Page, orderLatency = '0') {
  const opened = await openDemo(page);
  const { frame, instrument } = opened;
  const queried = next(page, 'paper/query');
  await navigate(page, 'Simulation');
  const initial = await body<PaperResponse>(queried);
  expect(initial.snapshot.run).toBeNull();
  const paper = paperPanel(page);
  for (const [label, value] of [
    ['Venue', instrument.venue], ['Asset ID', instrument.quote.asset_id],
    ['Starting available — exact', balance], ['Balance provenance', 'Explicit offline review-test allocation, not real account funds'],
    ['Fee basis points — exact', '10'], ['Fee asset ID', instrument.quote.asset_id],
    ['Fee source / provenance', 'Explicit simulation fee assumption, not a venue tier'],
    ['Feed latency (ns)', '0'], ['Decision latency (ns)', '0'], ['Order latency (ns)', orderLatency],
  ]) await paper.getByLabel(label, { exact: true }).fill(value);
  await paper.getByRole('combobox', { name: 'Fee instrument', exact: true }).selectOption(instrument.instrument_id);
  const wall = frame.book?.asof.receive_wall_ns;
  if (!wall) throw new Error('Actual native source wall clock required for fee provenance');
  await paper.getByLabel('Fee source date', { exact: true }).fill(new Date(Number(BigInt(wall) / 1_000_000n)).toISOString().slice(0, 10));
  await paper.getByRole('checkbox', { name: /^I explicitly intend a new run \/ fork/ }).check();
  const configured = next(page, 'paper/configure');
  await paper.getByRole('button', { name: 'Create new paper run', exact: true }).click();
  const receipt = await body<PaperResponse>(configured);
  expect(receipt.snapshot.run?.config.balances[0].available).toBe(balance);
  expect(receipt.snapshot.balances).toEqual([{ venue: instrument.venue, asset_id: instrument.quote.asset_id, available: balance }]);
  expect(receipt.snapshot.run?.config.order_latency_ns).toBe(orderLatency);
  await expect(paper.getByRole('button', { name: 'Review simulated order', exact: true })).toBeEnabled();
  return { ...opened, paper, configured: receipt };
}

async function inspect(page: Page, frame: Frame) {
  // Read the real owner without refreshing/changing the browser review itself.
  const response = await page.request.post('/api/v1/paper/query', { ...fixtureHttp, data: { session_id: frame.session_id, generation: frame.generation, ...limits } });
  expect(response.ok(), await response.text()).toBe(true);
  return await response.json() as PaperResponse;
}

async function refresh(page: Page) {
  const button = paperPanel(page).getByRole('button', { name: 'Refresh native state', exact: true });
  await expect(button).toBeEnabled();
  const queried = next(page, 'paper/query');
  await button.click();
  const receipt = await body<PaperResponse>(queried);
  await expect(button).toBeEnabled();
  return receipt;
}

async function stage(page: Page, quantity = exactQuantity) {
  await paperPanel(page).getByLabel('Base quantity — exact', { exact: true }).fill(quantity);
  await paperPanel(page).getByRole('button', { name: 'Review simulated order', exact: true }).click();
  await expect(review(page)).toBeVisible();
  await expect(submit(page)).toBeEnabled();
}

async function cannotConfirm(page: Page) {
  await expect(submit(page).and(paperPanel(page).locator(':enabled'))).toHaveCount(0);
}

async function seek(page: Page, delivery: string) {
  const pending = next(page, 'replay');
  await page.getByLabel('Seek delivery', { exact: true }).fill(delivery);
  await page.getByRole('button', { name: 'Seek', exact: true }).click();
  const frame = await body<Frame>(pending);
  expect(frame.replay?.cursor.delivery_index).toBe(delivery);
  return frame;
}

test('review preserves exact draft text, rejects Enter and edits, then submits one native receipt despite display precision', async ({ page }) => {
  const { frame, instrument, paper, configured } = await configure(page);
  const quantity = paper.getByLabel('Base quantity — exact', { exact: true });
  await quantity.fill(exactQuantity);
  await quantity.press('Enter');
  await cannotConfirm(page);
  expect((await inspect(page, frame)).snapshot.orders).toEqual([]);
  expect(orderWrites(page)).toEqual([]);
  await stage(page);
  await expect(review(page)).toContainText(exactQuantity);
  await expect(review(page)).toContainText(instrument.instrument_id);
  await expect(review(page)).toContainText(configured.source_identity);
  await expect(review(page)).toContainText(configured.snapshot.run!.run_id);
  await submit(page).press('Enter');
  expect((await inspect(page, frame)).snapshot.orders).toEqual([]);
  expect(orderWrites(page)).toEqual([]);
  await quantity.fill('0.02');
  await cannotConfirm(page);
  await stage(page);
  await review(page).getByRole('button', { name: 'Return to order draft', exact: true }).click();
  await cannotConfirm(page);
  await stage(page);
  const precision = page.locator('details.analytical-precision');
  await precision.locator(':scope > summary').click();
  await page.getByLabel('Quantity display precision', { exact: true }).selectOption('2');
  await page.getByLabel('Price display precision', { exact: true }).selectOption('2');
  await precision.locator(':scope > summary').click();
  await expect(quantity).toHaveValue(exactQuantity);
  await expect(review(page)).toContainText(exactQuantity);
  const submitted = next(page, 'paper/orders');
  await submit(page).click();
  const executed = await body<PaperResponse>(submitted);
  expect(orderWrites(page)).toHaveLength(1);
  expect(orderWrites(page)[0].input).toMatchObject({ session_id: frame.session_id, generation: frame.generation, instrument_id: instrument.instrument_id, quantity: exactQuantity, side: 'buy', order_type: 'market' });
  expect(executed.snapshot.orders).toHaveLength(1);
  expect(executed.snapshot.orders[0]).toMatchObject({ run_id: configured.snapshot.run!.run_id, status: 'filled', filled_quantity: '0.011', remaining_quantity: '0', request: { instrument_id: instrument.instrument_id, quantity: '0.011' } });
  expect(executed.snapshot.fills).toHaveLength(1);
  const fill = executed.snapshot.fills[0];
  expect(fill.quantity).toBe('0.011');
  expect(fill.book_key.instrument_id).toBe(instrument.instrument_id);
  expect(fill.fee_asset_id).toBe(instrument.quote.asset_id);
  expect(fill.consumed_levels.length).toBeGreaterThan(0);
  await expect(paper.locator('.paper-accounting')).toContainText(fill.fill_id);
  await expect(paper.locator('.paper-accounting')).toContainText(fill.fee_amount);
  const projectedQuantity = paper.getByRole('region', { name: 'Spot inventory and native P&L', exact: true }).getByTitle('Exact: 0.011', { exact: true });
  await expect(projectedQuantity).toContainText('≈ 0.01');
  await projectedQuantity.click();
  await expect(projectedQuantity.locator('..')).toContainText('Native exact: 0.011');
  await paper.getByRole('region', { name: 'Fill blotter', exact: true }).getByRole('button', { name: fill.fill_id, exact: true }).click();
  const receipt = paper.getByRole('region', { name: 'Selected fill receipt', exact: true });
  await expect(receipt).toContainText('0.011');
  await expect(receipt).toContainText(fill.fee_amount);
  await expect(receipt).toContainText(fill.book_revision);
  expect((await inspect(page, frame)).snapshot.fills).toEqual(executed.snapshot.fills);
  await cannotConfirm(page);
});

test('a committed order with an ambiguous transport receipt is reconciled without automatic resubmission', async ({ page }) => {
  const { frame, paper } = await configure(page);
  await stage(page);
  let recordCommit!: (receipt: PaperResponse) => void;
  let rejectCommit!: (error: unknown) => void;
  const committed = new Promise<PaperResponse>((resolve, reject) => {
    recordCommit = resolve;
    rejectCommit = reject;
  });
  await trackedRoute(page, '**/api/v1/paper/orders', async route => {
    try {
      const response = await route.fetch();
      expect(response.ok(), await response.text()).toBe(true);
      recordCommit(await response.json() as PaperResponse);
      await route.abort('connectionfailed');
    } catch (error) { rejectCommit(error); throw error; }
  });
  await submit(page).click();
  const actual = await committed;
  expect(actual.snapshot.orders).toHaveLength(1);
  await expect(paper.getByRole('status').filter({ hasText: 'no automatic retry was made' })).toBeVisible();
  await cannotConfirm(page);
  await drainRoutes(page);
  const reconciled = await refresh(page);
  expect(reconciled.snapshot.orders).toEqual(actual.snapshot.orders);
  expect(reconciled.snapshot.fills).toEqual(actual.snapshot.fills);
  expect(reconciled.snapshot.balances).toEqual(actual.snapshot.balances);
  expect((await inspect(page, frame)).snapshot.orders).toEqual(actual.snapshot.orders);
  expect(orderWrites(page)).toHaveLength(1);
  await stage(page);
  await review(page).getByRole('button', { name: 'Return to order draft', exact: true }).click();
  expect(orderWrites(page)).toHaveLength(1);
});

test('review cannot survive pane visibility, instrument ownership, rewind or replacement session', async ({ page }) => {
  const { frame, paper, instrument, catalog, configured } = await configure(page);
  await stage(page);
  await page.getByRole('tab', { name: 'Journal', exact: true }).click();
  await expect(paper).toBeHidden();
  await page.getByRole('tab', { name: 'Paper', exact: true }).click();
  await refresh(page);
  await cannotConfirm(page);
  expect((await inspect(page, frame)).snapshot.orders).toEqual([]);
  await navigate(page, 'Market');
  const tabs = page.getByRole('tablist', { name: 'Research pane', exact: true });
  if (!await tabs.isVisible()) await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  await tabs.getByRole('tab', { name: 'Paper', exact: true }).click();
  await stage(page);
  await page.getByRole('button', { name: 'Collapse workflow drawer', exact: true }).click();
  await expect(paper).toBeHidden();
  await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  await expect(paper).toBeVisible();
  await cannotConfirm(page);
  await expect(paper.getByLabel('Base quantity — exact', { exact: true })).toHaveValue(exactQuantity);
  await navigate(page, 'Simulation');
  await refresh(page);
  await stage(page);
  const other = catalog.instruments.find(item => item.market_type === 'spot' && item.instrument_id !== instrument.instrument_id);
  if (!other) throw new Error('Native demo must expose a second spot instrument');
  const switched = await selectInstrument(page, other);
  expect(switched.generation).not.toBe(frame.generation);
  await cannotConfirm(page);
  const restored = await selectInstrument(page, instrument);
  await refresh(page);
  await cannotConfirm(page);
  await stage(page);
  const rewound = await seek(page, '0');
  const empty = await refresh(page);
  expect(empty.generation).toBe(rewound.generation);
  expect(empty.snapshot.reasons).toContain('run_not_active_at_cursor');
  for (const values of [empty.snapshot.balances, empty.snapshot.orders, empty.snapshot.fills, empty.snapshot.positions]) expect(values).toEqual([]);
  await cannotConfirm(page);
  await expect(paper.getByRole('button', { name: 'Review simulated order', exact: true })).toBeDisabled();
  await seek(page, configured.delivery_index);
  const recovered = await refresh(page);
  expect(recovered.snapshot.run?.run_id).toBe(configured.snapshot.run!.run_id);
  expect(recovered.snapshot.balances).toEqual(configured.snapshot.balances);
  await stage(page);
  const created = next(page, 'sessions');
  await page.getByLabel('Reconnect terminal', { exact: true }).click();
  const replacement = await body<Frame>(created);
  expect(replacement.session_id).not.toBe(restored.session_id);
  expect(replacement.source.id).toBe(frame.source.id);
  await expect(page.locator('.status')).toContainText('Connected');
  const fresh = await refresh(page);
  expect(fresh.snapshot.run).toBeNull();
  await cannotConfirm(page);
  expect(orderWrites(page)).toEqual([]);
});

for (const [origin, width] of [['Market', 390], ['Microstructure', 1280], ['Capture & Replay', 1920]] as const) {
  test(`${origin} analytical handoff at ${width}px preserves the owner and never creates financial intent`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const { frame, paper, configured } = await configure(page);
    await paper.getByLabel('Base quantity — exact', { exact: true }).fill(exactQuantity);
    await navigate(page, origin);
    const before = [...ledgers.get(page)!.writes];
    await page.getByRole('button', { name: `Analytical handoff from ${origin}`, exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Analytical handoff', exact: true });
    await expect(dialog).toContainText(frame.selection.instrument_id!);
    await dialog.getByRole('button', { name: 'Continue to Simulation', exact: true }).click();
    const context = page.getByRole('region', { name: 'Analytical handoff context', exact: true });
    await context.getByText('Handoff source context', { exact: true }).click();
    await expect(context).toContainText(frame.selection.instrument_id!);
    await expect(context).toContainText(frame.source.id);
    await expect(paper.getByLabel('Base quantity — exact', { exact: true })).toHaveValue(exactQuantity);
    await cannotConfirm(page);
    const after = await inspect(page, frame);
    expect(after.snapshot.run?.run_id).toBe(configured.snapshot.run!.run_id);
    expect(after.snapshot.balances).toEqual(configured.snapshot.balances);
    expect(after.snapshot.orders).toEqual([]);
    await context.getByRole('button', { name: 'Dismiss handoff context', exact: true }).click();
    await navigate(page, origin);
    await page.getByRole('button', { name: `Analytical handoff from ${origin}`, exact: true }).click();
    await dialog.getByRole('button', { name: 'Continue to Research', exact: true }).click();
    await expect(page.getByRole('main', { name: 'Research', exact: true })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Analytical handoff context', exact: true })).toContainText(frame.selection.instrument_id!);
    const ownerResponse = await page.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp);
    expect(ownerResponse.ok()).toBe(true);
    const owner = await ownerResponse.json() as Frame;
    expect(owner.generation).toBe(frame.generation);
    expect(owner.selection).toEqual(frame.selection);
    expect(owner.source).toEqual(frame.source);
    expect(owner.replay?.cursor).toEqual(frame.replay?.cursor);
    expect(ledgers.get(page)!.writes).toEqual(before);
  });
}

test('pending cancellation advances the native account revision and consumes stale order review authorization', async ({ page }) => {
  const latency = '1000000001';
  const { frame, paper, configured } = await configure(page, latency);
  await stage(page);
  const openedResponse = next(page, 'paper/orders');
  await submit(page).click();
  const opened = await body<PaperResponse>(openedResponse);
  expect(opened.snapshot.orders).toHaveLength(1);
  const pending = opened.snapshot.orders[0];
  expect(pending).toMatchObject({ status: 'pending', filled_quantity: '0', request: { quantity: '0.011' } });
  expect(BigInt(pending.arrival_at.mono_ns) - BigInt(pending.submitted_at.mono_ns)).toBe(BigInt(latency));
  expect(opened.snapshot.fills).toEqual([]);
  expect(opened.snapshot.balances).toEqual(configured.snapshot.balances);
  await stage(page, '0.02');
  const row = paper.getByRole('region', { name: 'Order blotter', exact: true }).getByRole('row').filter({ hasText: pending.order_id });
  await row.getByRole('button', { name: 'Cancel pending order', exact: true }).click();
  const confirm = row.getByRole('button', { name: 'Confirm cancellation', exact: true });
  await expect(confirm).toBeDisabled();
  await row.getByRole('checkbox', { name: 'I confirm cancellation of this pending order', exact: true }).check();
  await confirm.press('Enter');
  expect((await inspect(page, frame)).snapshot.orders).toEqual(opened.snapshot.orders);
  expect(ledgers.get(page)!.writes.filter(write => write.path === '/api/v1/paper/cancel')).toEqual([]);
  const cancelledResponse = next(page, 'paper/cancel');
  await confirm.click();
  const cancelled = await body<PaperResponse>(cancelledResponse);
  expect(cancelled.snapshot.orders).toHaveLength(1);
  expect(cancelled.snapshot.orders[0]).toMatchObject({ order_id: pending.order_id, status: 'cancelled', filled_quantity: '0' });
  expect(cancelled.snapshot.run?.run_id).toBe(opened.snapshot.run!.run_id);
  expect(BigInt(cancelled.snapshot.run!.revision)).toBeGreaterThan(BigInt(opened.snapshot.run!.revision));
  expect(cancelled.snapshot.fills).toEqual([]);
  expect(cancelled.snapshot.balances).toEqual(opened.snapshot.balances);
  await cannotConfirm(page);
  const refreshed = await refresh(page);
  expect(refreshed.snapshot.orders).toEqual(cancelled.snapshot.orders);
  expect(refreshed.snapshot.run?.revision).toBe(cancelled.snapshot.run!.revision);
  await stage(page, '0.02');
  await expect(review(page)).toContainText(cancelled.snapshot.run!.run_id);
  await review(page).getByRole('button', { name: 'Return to order draft', exact: true }).click();
  expect(orderWrites(page)).toHaveLength(1);
  expect(ledgers.get(page)!.writes.filter(write => write.path === '/api/v1/paper/cancel')).toHaveLength(1);
});
