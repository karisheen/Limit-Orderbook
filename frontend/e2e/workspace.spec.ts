import { expect, test } from '@playwright/test';
import type { Locator, Page, Request, Response } from '@playwright/test';
import type { Catalog, Costs, Frame, GroupedLadder, ProposalRisk, VisualGrid } from '../src/api';
import { plotArea, priceRowProjector } from '../src/market-charts-model';
import { observeControlledBodies } from './pr10-response-bodies';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';

// These scenarios use the actual server's explicitly synthetic demo and replay
// controls. Transport fault tests delay/block requests, never substitute frames
// or implement browser-side economics.
const preferenceKey = 'limit-orderbook.workspace.v1';
const primary = (page: Page) => page.getByTestId('chart-pane-heatmap');
const secondary = (page: Page) => page.getByTestId('chart-pane-flow');
// Native desktop content scrolls inside .terminal; mobile scrolls the page.
// Compare layout positions independently of either viewport's scroll offset.
const contentBounds = (locator: Locator) => locator.evaluate(node => {
  const box = node.getBoundingClientRect();
  const terminal = node.closest('.terminal')!;
  const root = terminal.getBoundingClientRect();
  return { x: box.x - root.x + terminal.scrollLeft, y: box.y - root.y + terminal.scrollTop, width: box.width, height: box.height };
});
const nextResponse = (page: Page, endpoint: string, matches: (body: Record<string, unknown>) => boolean = () => true, rows = 128) =>
  page.waitForResponse(response => {
    if (!response.url().endsWith(`/api/v1/${endpoint}`) || response.request().method() !== 'POST') return false;
    const request = response.request().postDataJSON() as Record<string, unknown>;
    // The default liquidity pane uses 128 rows; the simultaneous footprint pane
    // uses 32. Never let a secondary response stand in for primary canvas evidence.
    return (endpoint !== 'visualization' || request.rows === rows) && matches(request);
  });

async function body<T>(response: Promise<Response>): Promise<T> {
  const result = await response;
  expect(result.ok(), `${result.status()} ${result.url()}: ${await result.text()}`).toBe(true);
  return await result.json() as T;
}

async function openChartSettings(page: Page, pane = primary(page)) {
  const toggle = pane.locator('.chart-pane-actions').getByRole('button', { name: /settings$/ });
  if (await pane.locator('.m4-chart-inspector').isVisible()) await toggle.click();
  if (!await pane.locator('.chart-pane-settings').isVisible()) await toggle.click();
  await expect(pane.locator('.chart-pane-settings')).toBeVisible();
}

async function openChartInspector(page: Page, pane = primary(page)) {
  if (!await pane.locator('.m4-chart-inspector').isVisible()) {
    await openChartSettings(page, pane);
    await pane.getByRole('button', { name: /Inspector$/ }).click();
  }
  await expect(pane.locator('.m4-chart-inspector')).toBeVisible();
}

async function recenterChart(page: Page, pane = primary(page)) {
  await openChartSettings(page, pane);
  await pane.getByTestId('view-recenter').click();
  await expect(pane.locator('.chart-pane-settings')).toHaveCount(0);
  await expect(pane.locator('.chart-pane-actions').getByRole('button', { name: /settings$/ })).toBeFocused();
}

async function openPane(page: Page, name: 'Watchlist' | 'Costs & proposed risk') {
  if (name === 'Watchlist') {
    await openDisclosure(page.locator('.native-controls details').filter({ has: page.locator(':scope > summary', { hasText: /^Watchlist$/ }) }));
    return;
  }
  const tabs = page.getByRole('tablist', { name: 'Research pane', exact: true });
  if (!await tabs.isVisible()) await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  await expect(tabs).toBeVisible();
  const tab = page.getByRole('tablist', { name: 'Research pane', exact: true }).getByRole('tab', { name, exact: true });
  if (await tab.getAttribute('aria-selected') !== 'true') await tab.click();
}

async function openDisclosure(details: Locator) {
  if (await details.getAttribute('open') === null) await details.locator(':scope > summary').click();
}

async function openMarketView(page: Page, name: 'Liquidity & flow' | 'Native book & tape') {
  const market = page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true });
  if (await market.getAttribute('aria-current') !== 'page') await market.click();
  const tab = page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name, exact: true });
  if (await tab.getAttribute('aria-selected') !== 'true') await tab.click();
  await expect(name === 'Liquidity & flow' ? primary(page) : page.locator('[data-pane="dom"]')).toBeVisible();
}

async function openDemo(page: Page) {
  let latest: Frame | null = null;
  page.on('websocket', socket => {
    if (!socket.url().includes('/api/v1/stream?')) return;
    socket.on('framereceived', event => {
      const message = JSON.parse(event.payload.toString()) as Frame;
      if (message.type === 'frame') latest = message;
    });
  });
  const available = await readFixtureCatalog(page.request);
  const demo = available.sources.find(source => source.mode === 'demo' && source.status === 'ready');
  if (!demo) throw new Error('Actual native catalog must expose an explicitly synthetic demo source');
  const created = nextResponse(page, 'sessions');
  const catalogResponse = page.waitForResponse(response => {
    const url = new URL(response.url());
    return response.request().method() === 'GET' && url.pathname === '/api/v1/instruments'
      && url.searchParams.get('source_id') === demo.id && url.searchParams.get('include_sources') === 'false';
  });
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const frame = await body<Frame>(created);
  const catalog = await body<Catalog>(catalogResponse);
  expect(frame.source.mode).toBe('demo');
  expect(frame.source.synthetic).toBe(true);
  expect(frame.replay).not.toBeNull();
  await expect(page.locator('.status')).toContainText(/\bConnected$/i);
  await expect(page.locator('.source-banner')).toContainText('SYNTHETIC DEMO');
  // Exact charts and book/tape use explicit workspaces in the same session.
  await openMarketView(page, 'Liquidity & flow');
  await primary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
  if ((page.viewportSize()?.width ?? 1280) > 965) await expect(secondary(page)).toBeVisible();
  return { frame, catalog, latestFrame: () => latest ?? frame };
}

async function evidence<T>(locator: Locator): Promise<T> {
  return JSON.parse(await locator.textContent() ?? 'null') as T;
}
async function ladderEvidence(page: Page): Promise<GroupedLadder> {
  const settings = page.locator('.dom-settings');
  await openDisclosure(settings);
  await openDisclosure(settings.locator('.dom-scope'));
  await openDisclosure(settings.locator('.evidence'));
  await expect(settings.locator('.evidence pre')).toContainText('"generation"');
  const value = await evidence<GroupedLadder>(settings.locator('.evidence pre'));
  await settings.locator(':scope > summary').click();
  return value;
}

async function assertLadder(page: Page, expected: GroupedLadder) {
  await expect.poll(() => ladderEvidence(page)).toEqual(expected);
  await openDisclosure(page.locator('.dom-settings'));
  const displayed = [...expected.rows.filter(row => row.side === 'ask').reverse(), ...expected.rows.filter(row => row.side === 'bid')];
  const rows = page.getByTestId('grouped-ladder').locator('tbody tr[data-side]');
  const quote = await page.getByLabel('DOM quantity units').inputValue() === 'quote';
  const cumulative = await page.getByLabel('Cumulative depth', { exact: true }).isChecked();
  await page.locator('.dom-settings > summary').click();
  await expect(rows).toHaveCount(displayed.length);
  for (let index = 0; index < displayed.length; index++) {
    const level = displayed[index];
    await expect(rows.nth(index)).toHaveAttribute('data-side', level.side);
    expect(await rows.nth(index).locator('.number').evaluateAll(nodes => nodes.map(node => node.getAttribute('title'))))
      .toEqual([level.price, quote ? level.quote_notional : level.base_quantity, ...(cumulative ? [quote ? level.cumulative_quote : level.cumulative_base] : [])]);
  }
}

async function replay(page: Page, action: 'play' | 'pause' | 'step') {
  const response = nextResponse(page, 'replay', request => request.action === action);
  await page.getByTestId(`replay-${action}`).click();
  const frame = await body<Frame>(response);
  if (action !== 'play') await expect(page.locator('.cursor')).toContainText(`${frame.replay?.cursor.delivery_index} /`);
  return frame;
}

async function seekDemo(page: Page, frame: Frame, divisor = 2n) {
  if (!frame.replay) throw new Error('The native demo must provide a replay cursor');
  const delivery = (BigInt(frame.replay.total_deliveries) / divisor).toString();
  const response = nextResponse(page, 'replay', request => request.action === 'seek' && request.delivery_index === delivery);
  await page.getByLabel('Seek delivery').fill(delivery);
  await page.getByRole('button', { name: 'Seek', exact: true }).click();
  const advanced = await body<Frame>(response);
  expect(advanced.status).toBe('paused');
  expect(advanced.replay!.cursor.delivery_index).toBe(delivery);
  expect(BigInt(delivery)).toBeLessThan(BigInt(advanced.replay!.total_deliveries));
  await expect(page.locator('.cursor')).toContainText(`${delivery} /`);
  return advanced;
}

async function selectEther(page: Page, catalog: Catalog) {
  const instrument = catalog.instruments.find(item => item.base.ticker === 'ETH' && item.venue === 'binance-global' && item.market_type === 'spot');
  expect(instrument, 'Actual demo catalog must expose the native ETH spot cohort').toBeDefined();
  if (!instrument) throw new Error('Demo ETH spot instrument is unavailable');
  await openPane(page, 'Watchlist');
  await page.getByLabel('Search instruments').fill('ETH');
  const selected = nextResponse(page, 'subscriptions', request => request.instrument_id === instrument.instrument_id);
  const choice = page.locator('.native-watchlist').getByTitle(instrument.instrument_id, { exact: true });
  await choice.click();
  const frame = await body<Frame>(selected);
  const marketContext = page.getByRole('banner', { name: 'Market context', exact: true });
  await expect(marketContext).toBeVisible();
  await expect(marketContext).toHaveAttribute('data-primary-instrument', instrument.instrument_id);
  await expect(marketContext).toHaveAttribute('data-session-id', frame.session_id);
  await expect(marketContext).toHaveAttribute('data-generation', frame.generation);
  await expect(marketContext.getByRole('button', { name: /^Instrument:/ })).toContainText('ETH');
  const watchlist = page.locator('.native-controls details').filter({ has: page.locator(':scope > summary', { hasText: /^Watchlist$/ }) });
  await expect(watchlist).not.toHaveAttribute('open', '');
  await expect(watchlist.locator(':scope > summary')).toBeFocused();
  expect(frame.selection.instrument_id).toBe(instrument.instrument_id);
  return frame;
}

test('latest visibility in a batched notification resumes actual canvas painting', async ({ page }) => {
  // Real Chromium produced this hidden/visible batch during a rapid viewport
  // transition. Control only notification batching, never native market data.
  await page.addInitScript(() => {
    const NativeObserver = window.IntersectionObserver;
    window.IntersectionObserver = class extends NativeObserver {
      constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
        super((entries, observer) => {
          const latest = entries.at(-1);
          if (latest?.isIntersecting && latest.target.classList.contains('m4-chart-plot')) {
            const hidden: IntersectionObserverEntry = {
              target: latest.target, time: latest.time, isIntersecting: false, intersectionRatio: 0,
              boundingClientRect: latest.boundingClientRect, intersectionRect: latest.intersectionRect,
              rootBounds: latest.rootBounds,
            };
            callback([hidden, ...entries], observer);
          } else callback(entries, observer);
        }, options);
      }
    };
  });
  const views = new Map<string, VisualGrid>();
  const errors: string[] = [];
  await observeControlledBodies(page, false, errors, receipt => {
    if (receipt.path !== '/api/v1/visualization' || JSON.parse(receipt.requestBody ?? '').rows !== 128) return;
    const view = JSON.parse(receipt.text) as VisualGrid;
    views.set(view.view_id, view);
  });
  const { frame, catalog } = await openDemo(page);
  const chart = primary(page).getByTestId('market-charts');
  const canvas = primary(page).getByTestId('liquidity-canvas');
  const expectNativePaint = async (expected: Frame) => {
    await primary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    // Polling can supersede the first response before the native tab mounts.
    // Require the current paint, not an obsolete response, to match real data.
    await expect.poll(async () => {
      const displayed = await chart.evaluate(node => ({
        view: node.getAttribute('data-view-id'), painted: node.getAttribute('data-painted-view-id'),
        start: node.getAttribute('data-start-ns'), end: node.getAttribute('data-end-ns'),
      }));
      const view = views.get(displayed.painted ?? '');
      return !!view && displayed.view === view.view_id && displayed.start === view.start_ns
        && displayed.end === view.end_ns && view.generation === expected.generation
        && view.instrument_id === expected.selection.instrument_id;
    }).toBe(true);
  };
  await expectNativePaint(frame);
  const before = await canvas.evaluate(node => (node as HTMLCanvasElement).toDataURL());
  const selected = await selectEther(page, catalog);
  await expectNativePaint(selected);
  expect(await canvas.evaluate(node => (node as HTMLCanvasElement).toDataURL())).not.toBe(before);
  await page.close();
  expect(errors).toEqual([]);
});

test('one-sided native liquidity marks the sampled boundary without painting through silence', async ({ page }) => {
  await openDemo(page);
  const response = nextResponse(page, 'visualization', request => request.recenter === true);
  await recenterChart(page);
  const view = await body<VisualGrid>(response);
  await primary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
  await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', view.view_id);
  const canvas = primary(page).getByTestId('liquidity-canvas');
  const bounds = await canvas.boundingBox();
  if (!bounds) throw new Error('Native liquidity canvas is not visible');
  const area = plotArea(Math.floor(bounds.width), Math.floor(bounds.height));
  const samples = await canvas.evaluate((node, { view, area }) => {
    const canvas = node as HTMLCanvasElement;
    const context = canvas.getContext('2d')!;
    const ratio = canvas.width / Math.floor(canvas.getBoundingClientRect().width);
    const pixel = (x: number, y: number) => [...context.getImageData(x, y, 1, 1).data];
    const field = canvas.closest<HTMLElement>('[data-testid="market-charts"]')!;
    const first = Number(field.dataset.rowFirst), count = Number(field.dataset.rowCount);
    const swatch = document.createElement('canvas').getContext('2d')!;
    const start = BigInt(view.start_ns);
    const span = Number(BigInt(view.end_ns) - start);
    return [0, 1].map(side => {
      const saturated = (cell: [string | null, string | null], row: number) =>
        row >= first && row < first + count && Number(cell[side]) >= 1 && cell[1 - side] === '0';
      const column = view.columns.find(column => column.eligible && column.asof?.clock_id === view.clock_id
        && BigInt(column.time_ns) >= start && BigInt(column.end_ns) <= BigInt(view.end_ns)
        && Number(BigInt(column.end_ns) - BigInt(column.time_ns)) / span * area.width > 6 && column.cells.some(saturated));
      if (!column) throw new Error(`No visible saturated one-sided native sample for side ${side}`);
      const row = column.cells.findIndex(saturated);
      const left = area.x + Number(BigInt(column.time_ns) - start) / span * area.width;
      const width = Number(BigInt(column.end_ns) - BigInt(column.time_ns)) / span * area.width;
      const y = Math.floor((area.y + area.height * (1 - (row - first + 0.5) / count)) * ratio);
      swatch.fillStyle = getComputedStyle(canvas).getPropertyValue(side === 0 ? '--buy' : '--sell').trim();
      swatch.fillRect(0, 0, 1, 1);
      return { side, expected: [...swatch.getImageData(0, 0, 1, 1).data],
        observed: pixel(Math.ceil(left * ratio), y), quiet: pixel(Math.floor((left + width * 0.75) * ratio), y) };
    });
  }, { view, area });
  for (const sample of samples) {
    expect(sample.observed, `saturated native side ${sample.side} is visible at its evaluation boundary`).toEqual(sample.expected);
    for (const side of samples) expect(sample.quiet, 'no resting size carried across the unsampled bucket').not.toEqual(side.expected);
  }
});

test('8x replay pacing advances delivered evidence and pause holds the cursor', async ({ page }) => {
  const { frame, latestFrame } = await openDemo(page);
  const speed = nextResponse(page, 'replay', request => request.action === 'speed' && request.speed === '8');
  await page.getByLabel('Replay speed').selectOption('8');
  expect((await body<Frame>(speed)).status).toBe('paused');
  await expect(page.locator('.cursor')).toContainText('8×');
  const start = BigInt(frame.book!.asof.receive_mono_ns);
  const startedAt = performance.now();
  expect((await replay(page, 'play')).status).toBe('playing');
  await expect.poll(() => BigInt(latestFrame().book?.asof.receive_mono_ns ?? '0')).toBeGreaterThan(start);
  const paused = await replay(page, 'pause');
  expect(paused.status).toBe('paused');
  const elapsed = performance.now() - startedAt;
  const advanced = BigInt(paused.book!.asof.receive_mono_ns) - start;
  expect(advanced).toBeGreaterThan(0n);
  // Allow native one-second batch boundaries, but never unpaced delivery.
  expect(Number(advanced)).toBeLessThanOrEqual((elapsed * 8 + 2000) * 1_000_000);
  const cursor = paused.replay!.cursor.delivery_index;
  await expect(page.getByTestId('replay-pause')).toBeDisabled();
  await expect(page.getByTestId('replay-play')).toBeEnabled();
  await page.waitForTimeout(600);
  const held = await page.request.get(`/api/v1/sessions/${paused.session_id}`, fixtureHttp);
  expect(held.ok()).toBe(true);
  expect((await held.json() as Frame).replay!.cursor.delivery_index).toBe(cursor);
  await expect(page.locator('.cursor')).toContainText(`${cursor} /`);
});

test('exact instrument selection, grouped cumulative depth and pinned time range use server evidence', async ({ page }) => {
  const { catalog } = await openDemo(page);
  const selected = await selectEther(page, catalog);
  // Seek reconstructs actual delivered history; this test concerns bounds, not
  // scheduler throughput. A paused midpoint leaves history and a later step.
  const frame = await seekDemo(page, selected);
  expect(BigInt(frame.book!.asof.receive_mono_ns)).toBeGreaterThan(35_000_000_000n);
  await openChartSettings(page);
  const initial = await body<VisualGrid>(nextResponse(page, 'visualization', request => request.generation === frame.generation));
  expect(initial.instrument_id).toBe(frame.selection.instrument_id);
  expect(initial.step_options.length).toBeGreaterThan(0);
  const step = initial.step_options.at(-1)!;
  const regrouped = nextResponse(page, 'visualization', request => request.price_step === step);
  await primary(page).getByLabel('Price aggregation').selectOption(step);
  const grid = await body<VisualGrid>(regrouped);
  await openMarketView(page, 'Native book & tape');
  const ungrouped = await ladderEvidence(page);
  expect(ungrouped.step).toBe(catalog.instruments.find(item => item.instrument_id === frame.selection.instrument_id)!.tick_size);
  await openDisclosure(page.locator('.dom-settings'));
  const ladderResponse = nextResponse(page, 'ladder', request => request.price_step === step);
  await page.getByLabel('DOM price grouping').selectOption(step);
  await page.getByLabel('Cumulative depth', { exact: true }).check();
  const ladder = await body<GroupedLadder>(ladderResponse);
  expect(grid.price_step).toBe(step);
  expect(grid.instrument_id).toBe(frame.selection.instrument_id);
  expect(ladder.step).toBe(step);
  expect(ladder.instrument_id).toBe(frame.selection.instrument_id);
  expect(ladder.rows.length).toBeGreaterThan(0);
  await assertLadder(page, ladder);
  await openMarketView(page, 'Liquidity & flow');
  await openChartSettings(page);

  const bucketResponse = nextResponse(page, 'visualization', request => request.bucket_ns === '5000000000');
  await primary(page).getByLabel('Time bucket').selectOption('5000000000');
  expect((await body<VisualGrid>(bucketResponse)).bucket_ns).toBe('5000000000');
  const rangeResponse = nextResponse(page, 'visualization', request => typeof request.end_ns === 'string' && typeof request.start_ns === 'string'
    && BigInt(request.start_ns) === (BigInt(request.end_ns) > 30_000_000_000n ? BigInt(request.end_ns) - 30_000_000_000n : 0n));
  await primary(page).getByLabel('Chart range').selectOption('30');
  const ranged = await body<VisualGrid>(rangeResponse);
  expect(BigInt(ranged.end_ns) - BigInt(ranged.start_ns)).toBeLessThanOrEqual(30_000_000_000n);
  expect(BigInt(ranged.end_ns)).toBeLessThanOrEqual(BigInt(ranged.now_ns));
  const pinnedResponse = nextResponse(page, 'visualization', request => request.start_ns === ranged.start_ns && request.end_ns === ranged.end_ns);
  await primary(page).getByLabel('Follow time', { exact: true }).uncheck();
  const pinned = await body<VisualGrid>(pinnedResponse);
  const before = await page.locator('.cursor').textContent();
  await replay(page, 'step');
  await expect(page.locator('.cursor')).not.toHaveText(before ?? '');
  const afterStep = await body<VisualGrid>(nextResponse(page, 'visualization', request => request.start_ns === pinned.start_ns && request.end_ns === pinned.end_ns));
  expect(afterStep.start_ns).toBe(pinned.start_ns);
  expect(afterStep.end_ns).toBe(pinned.end_ns);
  const cursorBeforePan = await page.locator('.cursor').textContent();
  const chart = primary(page).getByTestId('market-charts');
  await expect(chart).toHaveAttribute('data-start-ns', afterStep.start_ns);
  await primary(page).getByRole('button', { name: 'Close Liquidity settings', exact: true }).click();
  const plot = primary(page).getByRole('group', { name: 'Resting liquidity interactive plot', exact: true });
  await plot.scrollIntoViewIfNeeded();
  const bounds = await plot.boundingBox();
  expect(bounds).not.toBeNull();
  const pointerPan = nextResponse(page, 'visualization', request => typeof request.start_ns === 'string'
    && typeof request.end_ns === 'string' && BigInt(request.start_ns) < BigInt(afterStep.start_ns)
    && BigInt(request.end_ns) < BigInt(afterStep.end_ns));
  await page.mouse.move(bounds!.x + bounds!.width / 2, bounds!.y + bounds!.height / 2);
  await page.mouse.down();
  await page.mouse.move(bounds!.x + bounds!.width / 2 + 20, bounds!.y + bounds!.height / 2, { steps: 4 });
  await page.mouse.up();
  const dragged = await body<VisualGrid>(pointerPan);
  await expect(chart).toHaveAttribute('data-start-ns', dragged.start_ns);
  await expect(chart).toHaveAttribute('data-end-ns', dragged.end_ns);
  expect(BigInt(dragged.end_ns)).toBeLessThan(BigInt(afterStep.end_ns));
  await openChartSettings(page);
  await expect(primary(page).getByLabel('Follow time', { exact: true })).not.toBeChecked();
  const keyboardPan = nextResponse(page, 'visualization', request => typeof request.end_ns === 'string'
    && BigInt(request.end_ns) < BigInt(dragged.end_ns));
  await plot.press('ArrowLeft');
  const shifted = await body<VisualGrid>(keyboardPan);
  await expect(chart).toHaveAttribute('data-start-ns', shifted.start_ns);
  await expect(chart).toHaveAttribute('data-end-ns', shifted.end_ns);
  expect(BigInt(shifted.end_ns)).toBeLessThan(BigInt(dragged.end_ns));
  const pricePan = nextResponse(page, 'visualization', request => request.price_offset_rows === 4);
  await plot.press('ArrowUp');
  const repriced = await body<VisualGrid>(pricePan);
  expect(repriced.price_min).not.toBe(shifted.price_min);
  expect(repriced.price_step).toBe(shifted.price_step);
  await expect(chart).toHaveAttribute('data-price-min', repriced.price_min);
  await expect(page.locator('.cursor')).toHaveText(cursorBeforePan ?? '');
  await expect(page.getByTestId('replay-pause')).toBeDisabled();
  const centeredResponse = nextResponse(page, 'visualization', request => request.recenter === true && request.price_offset_rows === 0);
  await recenterChart(page);
  const centered = await body<VisualGrid>(centeredResponse);
  expect(centered.start_ns).toBe(repriced.start_ns);
  expect(centered.end_ns).toBe(repriced.end_ns);
  await expect(chart).toHaveAttribute('data-painted-view-id', centered.view_id);
  await openChartSettings(page);
  await expect(primary(page).getByLabel('Follow time', { exact: true })).not.toBeChecked();
  // A pinned poll has the same span. Follow must end at the paused native frontier.
  expect(BigInt(centered.end_ns)).toBeLessThan(BigInt(centered.now_ns));
  const followingResponse = nextResponse(page, 'visualization', request => request.session_id === frame.session_id
    && request.generation === centered.generation && request.end_ns === centered.now_ns && typeof request.start_ns === 'string'
    && BigInt(request.end_ns) - BigInt(request.start_ns) === BigInt(centered.end_ns) - BigInt(centered.start_ns));
  await primary(page).getByRole('button', { name: 'Follow latest', exact: true }).click();
  const following = await body<VisualGrid>(followingResponse);
  expect(following.end_ns).toBe(centered.now_ns);
  await expect(chart).toHaveAttribute('data-painted-view-id', following.view_id);
  await plot.press('Escape');
  await openChartInspector(page);
  await openDisclosure(primary(page).locator('.chart-pane-diagnostics'));
  await openMarketView(page, 'Native book & tape');
  const row = page.getByTestId('grouped-ladder').locator('tbody tr[data-side]').first();
  const price = await row.getAttribute('data-price');
  await row.getByRole('button', { name: `Pin DOM price ${price}`, exact: true }).click();
  await openMarketView(page, 'Liquidity & flow');
  await openChartInspector(page);
  await openDisclosure(primary(page).locator('.chart-pane-diagnostics'));
  const linked = await primary(page).locator('.linked-readout').textContent();
  const linkedTime = BigInt(/source monotonic ns (\d+)/.exec(linked ?? '')![1]!);
  expect(linkedTime).toBeGreaterThanOrEqual(BigInt(following.start_ns));
  expect(linkedTime).toBeLessThan(BigInt(following.end_ns));
});

test('linked DOM price outside the chart viewport never selects a different price row', async ({ page }) => {
  await openDemo(page);
  await body<VisualGrid>(nextResponse(page, 'visualization'));
  await openChartInspector(page);
  await openDisclosure(primary(page).locator('.m4-chart-guide'));
  const panned = nextResponse(page, 'visualization', request => request.price_offset_rows === 128);
  for (let index = 0; index < 16; index++) await primary(page).getByRole('button', { name: 'Pan prices higher', exact: true }).click();
  const grid = await body<VisualGrid>(panned);
  await primary(page).locator('.m4-chart-readout summary').first().click();
  await openMarketView(page, 'Native book & tape');
  const bid = page.getByTestId('grouped-ladder').locator('tr.bid').first();
  const price = await bid.getAttribute('data-price');
  expect(price).not.toBeNull();
  expect(grid.prices).not.toContain(price);
  await bid.getByRole('button', { name: `Pin DOM price ${price}`, exact: true }).press('Enter');
  await openMarketView(page, 'Liquidity & flow');
  await openChartInspector(page);
  await openDisclosure(primary(page).locator('.m4-chart-readout'));
  await expect(primary(page).getByRole('tooltip')).toContainText(price!);
  await expect(primary(page).getByRole('combobox', { name: 'Exact visible price row', exact: true })).toHaveValue('');
  await expect(primary(page).locator('.m4-chart-readout table').first().locator('tbody tr')).toHaveCount(0);
});

test('independent chart and DOM freezes hold evidence while replay continues', async ({ page }) => {
  const { latestFrame } = await openDemo(page);
  await body<VisualGrid>(nextResponse(page, 'visualization'));
  await primary(page).getByTestId('view-freeze').click();
  const chart = primary(page).getByTestId('market-charts');
  await expect(chart).toBeVisible();
  const frozenView = await chart.getAttribute('data-view-id');
  expect(frozenView).toBeTruthy();
  await expect(chart).toHaveAttribute('data-painted-view-id', frozenView!);
  const frozenPixels = await primary(page).getByTestId('liquidity-canvas').screenshot();
  await openMarketView(page, 'Native book & tape');
  await expect(page.getByTestId('grouped-ladder').locator('tbody tr').first()).toBeVisible();
  await page.getByTestId('dom-freeze').click();
  const frozenDOM = await ladderEvidence(page);
  const before = await page.locator('.cursor').textContent();
  await replay(page, 'play');
  await expect(page.getByTestId('replay-pause')).toBeEnabled();
  await expect(page.locator('.cursor')).not.toHaveText(before ?? '');
  // Observe native selected-book progress across multiple polling intervals,
  // not merely a heartbeat or an unrelated instrument's next delivery.
  expect(frozenDOM.asof).not.toBeNull();
  await expect.poll(() => BigInt(latestFrame().book?.asof.receive_mono_ns ?? '0')
    > BigInt(frozenDOM.asof!.receive_mono_ns) + 2_000_000_000n).toBe(true);
  const paused = await replay(page, 'pause');
  expect(paused.status).toBe('paused');
  expect(await ladderEvidence(page)).toEqual(frozenDOM);
  await openMarketView(page, 'Liquidity & flow');
  await expect(primary(page).getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
  await expect(chart).toHaveAttribute('data-view-id', frozenView!);
  await expect(chart).toHaveAttribute('data-painted-view-id', frozenView!);
  expect(await primary(page).getByTestId('liquidity-canvas').screenshot()).toEqual(frozenPixels);
  const resumed = nextResponse(page, 'visualization');
  await primary(page).getByTestId('view-freeze').click();
  const refreshed = await body<VisualGrid>(resumed);
  expect(refreshed.generation).toBe(paused.generation);
  await expect(page.getByTestId('replay-play')).toBeEnabled();
  await expect(page.getByTestId('replay-pause')).toBeDisabled();
});

test('DOM-only freeze keeps exact cumulative snapshot while chart receives advancing replay evidence', async ({ page }) => {
  const { latestFrame } = await openDemo(page);
  const initialGrid = await body<VisualGrid>(nextResponse(page, 'visualization'));
  await openMarketView(page, 'Native book & tape');
  await expect(page.getByTestId('grouped-ladder').locator('tbody tr').first()).toBeVisible();
  await page.getByTestId('dom-freeze').click();
  await expect(page.getByTestId('dom-freeze')).toHaveAttribute('aria-pressed', 'true');
  const frozen = await ladderEvidence(page);
  const text = await page.getByTestId('grouped-ladder').textContent();
  await openMarketView(page, 'Liquidity & flow');
  await replay(page, 'play');
  let advanced = initialGrid;
  await expect.poll(async () => {
    advanced = await body<VisualGrid>(nextResponse(page, 'visualization'));
    return BigInt(advanced.now_ns) > BigInt(initialGrid.now_ns);
  }).toBe(true);
  expect(frozen.asof).not.toBeNull();
  await expect.poll(() => latestFrame().book?.asof.receive_mono_ns).not.toBe(frozen.asof!.receive_mono_ns);
  const paused = await replay(page, 'pause');
  expect(advanced.instrument_id).toBe(frozen.instrument_id);
  await expect(primary(page).getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
  await openMarketView(page, 'Native book & tape');
  expect(await ladderEvidence(page)).toEqual(frozen);
  await expect(page.getByTestId('grouped-ladder')).toHaveText(text ?? '');
  const unfrozen = nextResponse(page, 'ladder');
  await page.getByTestId('dom-freeze').click();
  const current = await body<GroupedLadder>(unfrozen);
  expect(current.generation).toBe(paused.generation);
  expect(current.asof).not.toEqual(frozen.asof);
  await assertLadder(page, current);
});

test('independent chart settings and saved resized workspace survive reload without session ownership', async ({ page }) => {
  const { frame: first, catalog } = await openDemo(page);
  const selected = await selectEther(page, catalog);
  const modes = primary(page).getByLabel('Chart mode', { exact: true });
  for (const mode of ['candles', 'footprint', 'profile', 'cvd', 'ofi', 'heatmap']) {
    await modes.selectOption(mode);
    await expect(modes).toHaveValue(mode);
    await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-mode', mode);
  }
  await modes.selectOption('footprint');
  await secondary(page).getByLabel('Chart mode', { exact: true }).selectOption('candles');
  await page.getByRole('combobox', { name: 'Layout preset', exact: true }).selectOption('liquidity');
  await openPane(page, 'Costs & proposed risk');
  const separators = [
    ['Chart split', 'ArrowUp'], ['DOM and tape split', 'ArrowUp'], ['Research pane height', 'ArrowUp'],
  ] as const;
  const dimensions: [string, string][] = [];
  for (const [name, key] of separators) {
    await openMarketView(page, name === 'DOM and tape split' ? 'Native book & tape' : 'Liquidity & flow');
    const divider = page.getByRole('separator', { name, exact: true });
    const before = await divider.getAttribute('aria-valuenow');
    await divider.press(key);
    await expect(divider).not.toHaveAttribute('aria-valuenow', before!);
    dimensions.push([name, (await divider.getAttribute('aria-valuenow'))!]);
  }
  await openMarketView(page, 'Native book & tape');
  await openDisclosure(page.locator('.dom-settings'));
  await page.getByLabel('Ladder rows').selectOption('25');
  await page.locator('.dom-settings > summary').click();
  await openMarketView(page, 'Liquidity & flow');
  await openChartSettings(page);
  await openChartSettings(page, secondary(page));
  await primary(page).getByLabel('Time bucket').selectOption('5000000000');
  await primary(page).getByLabel('Chart range').selectOption('60');
  await primary(page).getByLabel('Trades', { exact: true }).uncheck();
  await secondary(page).getByLabel('Time bucket').selectOption('10000000000');
  await secondary(page).getByLabel('Chart range').selectOption('300');
  const expected = {
    mode: 'footprint', nativeView: 'orderflow', leftOpen: false, domRows: 25, bucket: '5000000000',
    rangeSeconds: 60, showTrades: false, instrument: selected.selection.instrument_id,
    secondary: { mode: 'candles', bucket: '10000000000', rangeSeconds: 300 },
  };
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}') as Record<string, unknown>, preferenceKey)).toMatchObject(expected);
  const layouts = page.getByRole('navigation', { name: 'Workspace layout', exact: true });
  await layouts.getByText('Saved layouts', { exact: true }).click();
  await layouts.getByRole('textbox', { name: 'Layout name', exact: true }).fill('Native analysis');
  await layouts.getByRole('button', { name: 'Save layout', exact: true }).click();
  await page.getByRole('combobox', { name: 'Layout preset', exact: true }).selectOption('execution');
  await openMarketView(page, 'Liquidity & flow');
  await openChartSettings(page);
  await primary(page).getByLabel('Chart range').selectOption('30');
  await layouts.getByText('Saved layouts', { exact: true }).click();
  await layouts.getByRole('button', { name: 'Load layout', exact: true }).click();
  await expect(layouts.getByRole('status')).toContainText('Native analysis loaded');
  await openChartSettings(page);
  await expect(primary(page).getByLabel('Chart range')).toHaveValue('60');
  const saved = await page.evaluate(() => Object.values(localStorage).join('\n'));
  expect(saved).not.toContain(first.session_id);
  expect(saved).not.toContain('session_id');
  await openPane(page, 'Watchlist');
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}') as Record<string, unknown>, preferenceKey))
    .toMatchObject({ leftOpen: true });
  const created = nextResponse(page, 'sessions');
  await page.reload();
  const replacement = await body<Frame>(created);
  expect(replacement.session_id).not.toBe(first.session_id);
  expect(replacement.selection).toEqual(selected.selection);
  expect(replacement.source.id).toBe(first.source.id);
  await expect(page.locator('.status')).toContainText(/\bConnected$/i);
  await expect(page.getByLabel('Search instruments')).toBeVisible();
  await page.getByLabel('Search instruments').press('Escape');
  await page.getByRole('combobox', { name: 'Layout preset', exact: true }).selectOption('balanced');
  await layouts.getByText('Saved layouts', { exact: true }).click();
  await layouts.getByRole('combobox', { name: 'Saved layout', exact: true }).selectOption('Native analysis');
  await layouts.getByRole('button', { name: 'Load layout', exact: true }).click();
  await expect(layouts.getByRole('status')).toContainText('Native analysis loaded');
  await expect(modes).toHaveValue('footprint');
  await expect(secondary(page).getByLabel('Chart mode', { exact: true })).toHaveValue('candles');
  for (const [name, value] of dimensions) {
    await openMarketView(page, name === 'DOM and tape split' ? 'Native book & tape' : 'Liquidity & flow');
    await expect(page.getByRole('separator', { name, exact: true })).toHaveAttribute('aria-valuenow', value);
  }
  await openMarketView(page, 'Native book & tape');
  await openDisclosure(page.locator('.dom-settings'));
  await expect(page.getByLabel('Ladder rows')).toHaveValue('25');
  await page.locator('.dom-settings > summary').click();
  await openMarketView(page, 'Liquidity & flow');
  await openChartSettings(page);
  await openChartSettings(page, secondary(page));
  await expect(primary(page).getByLabel('Time bucket')).toHaveValue('5000000000');
  await expect(primary(page).getByLabel('Chart range')).toHaveValue('60');
  await expect(primary(page).getByLabel('Trades', { exact: true })).not.toBeChecked();
  await expect(secondary(page).getByLabel('Time bucket')).toHaveValue('10000000000');
  await expect(secondary(page).getByLabel('Chart range')).toHaveValue('300');
});

test('unified chart navigation and grid sizing are keyboard accessible without replacing the session', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const { frame, latestFrame } = await openDemo(page);
  const tabs = page.getByRole('tablist', { name: 'Chart workspace', exact: true });
  const liquidity = tabs.getByRole('tab', { name: 'Liquidity & flow', exact: true });
  await liquidity.press('Home');
  await expect(tabs.getByRole('tab', { name: 'Price action', exact: true })).toBeFocused();
  await expect(page.getByTestId('price-chart')).toBeVisible();
  await expect(primary(page)).toBeHidden();
  await tabs.getByRole('tab', { name: 'Price action', exact: true }).press('End');
  const book = tabs.getByRole('tab', { name: 'Native book & tape', exact: true });
  await expect(book).toBeFocused();
  await expect(book).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  await expect(page.locator('.native-book-tape .tape-panel')).toBeVisible();
  await book.press('ArrowLeft');
  await expect(liquidity).toBeFocused();
  await expect(primary(page)).toBeVisible();
  await expect(secondary(page)).toBeVisible();
  await page.getByRole('button', { name: 'Edit layout', exact: true }).click();
  const tile = page.locator('[data-grid-panel="chart"]');
  const width = (await tile.boundingBox())!.width;
  const resize = tile.getByRole('button', { name: 'Resize Chart', exact: true });
  await resize.press('ArrowLeft');
  await expect.poll(async () => (await tile.boundingBox())!.width).toBeLessThan(width);
  await resize.press('ArrowRight');
  await expect.poll(async () => (await tile.boundingBox())!.width).toBe(width);
  await page.getByRole('button', { name: 'Finish editing', exact: true }).click();
  expect(latestFrame().session_id).toBe(frame.session_id);
  expect(latestFrame().generation).toBe(frame.generation);
  expect(latestFrame().selection).toEqual(frame.selection);
});

for (const width of [1440, 1280]) {
  test(`streaming updates do not move workspace panes at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 1440 ? 900 : 800 });
    await openDemo(page);
    await openPane(page, 'Watchlist');
    await expect(page.getByLabel('Search instruments')).toBeVisible();
    await page.getByLabel('Search instruments').press('Escape');
    await openPane(page, 'Costs & proposed risk');
    const initial = await body<VisualGrid>(nextResponse(page, 'visualization'));
    await primary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
    const selectors = ['.grid-surface', '[data-grid-panel="chart"]', '.native-chart-area', '[data-grid-panel="orderBook"]', '[data-testid="chart-pane-heatmap"]', '[data-testid="chart-pane-flow"]', '.native-tools-content'];
    const baseline = await Promise.all(selectors.map(selector => contentBounds(page.locator(selector))));
    expect(baseline.every(box => box !== null && box.width > 0 && box.height > 0)).toBe(true);
    await replay(page, 'play');
    let latest = initial;
    for (let sample = 0; sample < 3; sample++) {
      latest = await body<VisualGrid>(nextResponse(page, 'visualization'));
      await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-end-ns', latest.end_ns);
      const current = await Promise.all(selectors.map(selector => contentBounds(page.locator(selector))));
      for (let pane = 0; pane < selectors.length; pane++) {
        expect(current[pane], selectors[pane]).not.toBeNull();
        for (const dimension of ['x', 'y', 'width', 'height'] as const) {
          expect(Math.abs(current[pane]![dimension] - baseline[pane]![dimension]), `${selectors[pane]} ${dimension}`).toBeLessThanOrEqual(1);
        }
      }
    }
    expect(BigInt(latest.now_ns)).toBeGreaterThan(BigInt(initial.now_ns));
    await openMarketView(page, 'Native book & tape');
    await expect(page.getByTestId('grouped-ladder')).toBeVisible();
    const bookSelectors = ['.grid-surface', '[data-grid-panel="chart"]', '.native-chart-area', '[data-grid-panel="obi"]', '[data-pane="dom"]', '[data-pane="tape"]', '.native-tools-content'];
    const bookBaseline = await Promise.all(bookSelectors.map(selector => contentBounds(page.locator(selector))));
    expect(bookBaseline.every(box => box.width > 0 && box.height > 0)).toBe(true);
    const firstBook = await body<GroupedLadder>(nextResponse(page, 'ladder'));
    let lastBook = firstBook;
    for (let sample = 0; sample < 3; sample++) {
      lastBook = await body<GroupedLadder>(nextResponse(page, 'ladder'));
      const current = await Promise.all(bookSelectors.map(selector => contentBounds(page.locator(selector))));
      for (let pane = 0; pane < bookSelectors.length; pane++) {
        for (const dimension of ['x', 'y', 'width', 'height'] as const) {
          expect(Math.abs(current[pane][dimension] - bookBaseline[pane][dimension]), `${bookSelectors[pane]} ${dimension}`).toBeLessThanOrEqual(1);
        }
      }
    }
    expect(BigInt(lastBook.asof!.receive_mono_ns)).toBeGreaterThan(BigInt(firstBook.asof!.receive_mono_ns));
    await replay(page, 'pause');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
}

async function assertRisk(page: Page, response: ProposalRisk) {
  const panel = page.getByRole('region', { name: 'Proposed trade risk', exact: true });
  const ledger = panel.locator('details').filter({ has: page.getByText('Exact inputs, source identity and server evidence', { exact: true }) });
  await expect.poll(async () => (await evidence<{ response: ProposalRisk }>(ledger.locator('pre'))).response).toEqual(response);
  await expect(panel.locator('.result-heading strong')).toHaveText(response.eligible ? 'Scenario available · non-guaranteed' : 'Scenario unavailable');
  await expect(panel.locator('.estimate-grid .number')).toHaveText([
    response.base_quantity, response.suggested_base_quantity, response.gross_loss, response.fee_cost, response.estimated_loss,
  ].map(value => value ?? 'Unavailable'));
  if (response.reasons.length) await expect(panel.getByLabel('Proposal risk reasons').locator('li')).toHaveText(response.reasons);
  for (const assumption of response.assumptions) await expect(panel.getByText(assumption, { exact: true })).toBeVisible();
}

test('proposal risk preserves exact inputs and actual results, unknown fees and HTTP errors; cost comparison remains usable', async ({ page }) => {
  const { catalog } = await openDemo(page);
  await openPane(page, 'Costs & proposed risk');
  const frame = await selectEther(page, catalog);
  expect(frame.book?.asks.length).toBeGreaterThan(0);
  expect(frame.book?.bids.length).toBeGreaterThan(0);
  const nativeEntry = frame.book!.asks[0].price;
  const entry = `${nativeEntry}${nativeEntry.includes('.') ? '' : '.'}000000000000000000`;
  const stop = frame.book!.bids[0].price;
  const feeDate = new Date(Number(BigInt(frame.book!.asof.receive_wall_ns) / 1_000_000n)).toISOString().slice(0, 10);
  const panel = page.getByRole('region', { name: 'Proposed trade risk', exact: true });
  await page.getByLabel('Proposal entry price').fill(entry);
  await page.getByLabel('Proposal stop price').fill(stop);
  await page.getByLabel('Proposal base quantity').fill('0.010000000000000000');
  await page.getByLabel('Proposal fee assumption').selectOption('assumed');
  await page.getByLabel('Proposal fee basis points').fill('12.500000000000000001');
  await page.getByLabel('Proposal fee date').fill(feeDate);
  await page.getByLabel('Proposal fee provenance').fill('Browser scenario explicit user assumption');
  const calculation = nextResponse(page, 'proposal-risk');
  await page.getByTestId('proposal-risk-calculate').click();
  const response = await calculation;
  expect(response.request().postDataJSON()).toEqual({
    session_id: frame.session_id, generation: frame.generation, side: 'buy', entry_price: entry, stop_price: stop,
    base_quantity: '0.010000000000000000', fee_bps: '12.500000000000000001', fee_date: feeDate, fee_provenance: 'Browser scenario explicit user assumption',
  });
  const result = await body<ProposalRisk>(Promise.resolve(response));
  expect(result.instrument_id).toBe(frame.selection.instrument_id);
  expect(result.eligible).toBe(true);
  expect(result.estimated_loss).not.toBeNull();
  await assertRisk(page, result);

  await page.getByLabel('Proposal size convention').selectOption('risk');
  await page.getByLabel('Proposal risk budget').fill('10.000000000000000001');
  await page.getByLabel('Proposal fee assumption').selectOption('unknown');
  await expect(panel).toContainText('Inputs changed · stale result');
  const unknownResponse = nextResponse(page, 'proposal-risk');
  await page.getByTestId('proposal-risk-calculate').click();
  const unknownHTTP = await unknownResponse;
  const unknownInput = unknownHTTP.request().postDataJSON() as Record<string, unknown>;
  expect(unknownInput.risk_budget).toBe('10.000000000000000001');
  for (const omitted of ['base_quantity', 'fee_bps', 'fee_date', 'fee_provenance']) expect(unknownInput).not.toHaveProperty(omitted);
  const unknown = await body<ProposalRisk>(Promise.resolve(unknownHTTP));
  expect(unknown.eligible).toBe(false);
  expect(unknown.suggested_base_quantity).toBeNull();
  expect(unknown.estimated_loss).toBeNull();
  expect(unknown.reasons.length).toBeGreaterThan(0);
  await assertRisk(page, unknown);

  await page.getByLabel('Proposal entry price').fill('not-a-decimal');
  const failed = nextResponse(page, 'proposal-risk');
  await page.getByTestId('proposal-risk-calculate').click();
  const error = await failed;
  expect(error.status()).toBe(422);
  const detail = (await error.json() as { detail: unknown }).detail;
  await expect(panel.getByRole('alert')).toContainText(`HTTP ${error.status()}`);
  await expect(panel.getByRole('alert')).toContainText(typeof detail === 'string' ? detail : JSON.stringify(detail));
  await expect(panel).toContainText('Latest calculation failed');
  await expect(page.getByTestId('proposal-risk-calculate')).toBeEnabled();

  await page.getByLabel('Order size', { exact: true }).fill('0.01');
  await page.getByLabel('Fee assumption', { exact: true }).selectOption('assumed');
  await page.getByLabel('Fee basis points', { exact: true }).fill('12.5');
  const costsResponse = nextResponse(page, 'costs');
  await page.getByTestId('estimate').click();
  const costs = await body<Costs>(costsResponse);
  expect(costs.estimate).not.toBeNull();
  expect(costs.matrix.length).toBeGreaterThan(0);
  const costsPanel = page.locator('.costs-panel').filter({ has: page.getByRole('heading', { name: 'Proposed order & comparable venue costs', exact: true }) });
  const executionLedger = costsPanel.locator('details.evidence').filter({ has: page.getByText('Exact execution ledger, fee assumptions, consumed levels & provenance', { exact: true }) });
  await expect.poll(() => evidence(executionLedger.locator('pre'))).toEqual(costs.estimate);
  await expect(costsPanel.locator('.pair-table tbody tr')).toHaveCount(costs.matrix.length);
  for (let index = 0; index < costs.matrix.length; index++) {
    const pair = costs.matrix[index];
    const row = costsPanel.locator('.pair-table tbody tr').nth(index);
    await expect(row.locator('th')).toHaveAttribute('title', `${pair.buy_instrument_id} → ${pair.sell_instrument_id}`);
    expect(await row.locator('.number').evaluateAll(nodes => nodes.map(node => node.getAttribute('title')))).toEqual([
      pair.feasible_base_quantity, pair.gross_reference, pair.depth_slippage, pair.buy_fee, pair.sell_fee,
      pair.rebalance_cost, pair.latency_stress, pair.net, pair.net_bps,
    ].map(value => value ?? '—'));
  }
});

test('corrupt and out-of-bound saved preferences recover without resurrecting session ownership', async ({ page }) => {
  await page.addInitScript(({ key }) => {
    localStorage.setItem(key, JSON.stringify({
      version: 1, session_id: 'must-never-be-reused', source: { mode: 'invalid', id: 'invalid' }, instrument: 42,
      leftWidth: -1000, rightWidth: 1e9, bottomHeight: 'invalid', mode: 'invalid', preset: 'invalid',
      bucket: 'NaN', priceStep: '-1', rangeSeconds: -1, range: { start_ns: '99', end_ns: '1' },
      follow: 'false', paused: 'true', domFrozen: 'true', domRows: 1e9, priceOffset: 'invalid', contrast: 'invalid',
    }));
  }, { key: preferenceKey });
  const { frame } = await openDemo(page);
  expect(frame.session_id).not.toBe('must-never-be-reused');
  await openPane(page, 'Watchlist');
  await expect(page.getByLabel('Search instruments')).toBeVisible();
  await page.getByLabel('Search instruments').press('Escape');
  await openPane(page, 'Costs & proposed risk');
  await openChartSettings(page);
  await openMarketView(page, 'Native book & tape');
  await openDisclosure(page.locator('.dom-settings'));
  await expect(page.getByLabel('Ladder rows')).toHaveValue('100');
  await expect(page.getByTestId('dom-freeze')).toHaveAttribute('aria-pressed', 'false');
  await page.locator('.dom-settings > summary').click();
  await openMarketView(page, 'Liquidity & flow');
  await openChartSettings(page);
  await expect(primary(page).getByLabel('Price aggregation')).toHaveValue('');
  await expect(primary(page).getByLabel('Time bucket')).toHaveValue('1000000000');
  await expect(primary(page).getByLabel('Follow time', { exact: true })).toBeChecked();
  await expect(primary(page).getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
  await expect(primary(page).getByLabel('Chart mode', { exact: true })).toHaveValue('heatmap');
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}') as Record<string, unknown>, preferenceKey))
    .toMatchObject({ leftWidth: 180, rightWidth: 500, range: null, priceOffset: 0, contrast: 1 });
  expect(await page.evaluate(key => localStorage.getItem(key), preferenceKey)).not.toContain('must-never-be-reused');
});

test('malformed JSON preferences are replaced by a usable default workspace', async ({ page }) => {
  await page.addInitScript(key => { localStorage.setItem(key, '{"version":1,'); }, preferenceKey);
  await openDemo(page);
  await openPane(page, 'Watchlist');
  await expect(page.getByLabel('Search instruments')).toBeVisible();
  await page.getByLabel('Search instruments').press('Escape');
  await openPane(page, 'Costs & proposed risk');
  await expect.poll(async () => {
    const stored = await page.evaluate(key => localStorage.getItem(key), preferenceKey);
    try { return JSON.parse(stored ?? 'null') as unknown; }
    catch { return null; }
  }).toMatchObject({ version: 2, preset: 'balanced', mode: 'heatmap', paused: false, domFrozen: false });
  await expect(page.getByTestId('proposal-risk-calculate')).toBeEnabled();
});

test('workspace keyboard shortcuts ignore editable fields and act outside them', async ({ page }) => {
  await openDemo(page);
  await body<VisualGrid>(nextResponse(page, 'visualization'));
  await openPane(page, 'Costs & proposed risk');
  await openChartSettings(page);
  await primary(page).getByLabel('Follow time', { exact: true }).uncheck();
  await primary(page).getByLabel('Chart mode', { exact: true }).selectOption('cvd');
  await primary(page).getByTestId('view-freeze').click();
  await openMarketView(page, 'Native book & tape');
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  await page.getByTestId('dom-freeze').click();
  await openMarketView(page, 'Liquidity & flow');
  await openChartSettings(page);
  for (const name of ['Search instruments', 'Order size']) {
    if (name === 'Search instruments') await openPane(page, 'Watchlist');
    const input = page.getByLabel(name, { exact: true });
    await input.fill('');
    await input.pressSequentially('r f F d / 123456');
    await expect(input).toHaveValue('r f F d / 123456');
    await expect(input).toBeFocused();
    await expect(primary(page).getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
    await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key)!).domFrozen, preferenceKey)).toBe(true);
    await expect(primary(page).getByLabel('Follow time', { exact: true })).not.toBeChecked();
    await expect(primary(page).getByLabel('Chart mode', { exact: true })).toHaveValue('cvd');
    if (name === 'Search instruments') await input.press('Escape');
  }
  await primary(page).locator('.m4-chart-plot').focus();
  await page.keyboard.press('/');
  await expect(page.getByLabel('Search instruments')).toBeFocused();
  await page.getByLabel('Search instruments').fill('');
  await page.getByLabel('Search instruments').press('Escape');
  await primary(page).locator('.m4-chart-plot').focus();
  await page.keyboard.press('Space');
  await expect(primary(page).getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'false');
  await page.keyboard.press('d');
  await expect.poll(() => page.evaluate(key => JSON.parse(localStorage.getItem(key)!).domFrozen, preferenceKey)).toBe(false);
  await page.keyboard.press('2');
  await expect(primary(page).getByLabel('Chart mode', { exact: true })).toHaveValue('candles');
  await page.keyboard.press('r');
  await expect(primary(page).getByLabel('Follow time', { exact: true })).not.toBeChecked();
  await page.keyboard.press('f');
  await expect(primary(page).getByLabel('Follow time', { exact: true })).toBeChecked();
  await expect(page.getByTestId('replay-play')).toBeEnabled();
  await expect(page.getByTestId('replay-pause')).toBeDisabled();
  await openMarketView(page, 'Native book & tape');
  await expect(page.getByTestId('dom-freeze')).toHaveAttribute('aria-pressed', 'false');
});

test('compact charts pin quality while overlays preserve plot geometry and footprint detail', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const { frame } = await openDemo(page);
  for (const pane of [primary(page), secondary(page)]) {
    await pane.locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
    const plot = pane.locator('.m4-chart-plot');
    const initial = await plot.boundingBox();
    expect(initial!.height).toBeGreaterThan(60);
    const assertPinned = async () => {
      await expect(pane.locator('.m4-chart-quality')).toBeInViewport();
      expect(await pane.getByTestId('market-charts').evaluate(element => element.scrollHeight <= element.clientHeight)).toBe(true);
      const current = await plot.boundingBox();
      expect(current!.height).toBe(initial!.height);
    };
    await assertPinned();
    await openChartSettings(page, pane);
    await assertPinned();
    await openChartInspector(page, pane);
    await expect(pane.locator('.m4-chart-inspector')).toBeVisible();
    await openDisclosure(pane.locator('.m4-chart-readout'));
    await expect(pane.getByRole('combobox', { name: 'Exact visible price row', exact: true })).toBeVisible();
    await assertPinned();
    await pane.getByRole('button', { name: 'Close Chart Inspector', exact: true }).click();
  }
  await secondary(page).getByRole('button', { name: /^Maximize / }).click();
  await openChartSettings(page, secondary(page));
  await secondary(page).getByLabel('Time bucket').selectOption('10000000000');
  // Startup source transitions invalidate the first 10s footprint bucket.
  // Deliver a clean native bucket, still within the requested 30s prefix.
  const advanced = await seekDemo(page, frame, 10n);
  expect(BigInt(advanced.book!.asof.receive_mono_ns)).toBeGreaterThanOrEqual(11_000_000_000n);
  expect(BigInt(advanced.book!.asof.receive_mono_ns)).toBeLessThan(30_000_000_000n);
  await openChartSettings(page, secondary(page));
  const detailedResponse = nextResponse(page, 'visualization', request => request.bucket_ns === '10000000000'
    && typeof request.start_ns === 'string' && typeof request.end_ns === 'string'
    && BigInt(request.start_ns) === (BigInt(request.end_ns) > 30_000_000_000n ? BigInt(request.end_ns) - 30_000_000_000n : 0n), 32);
  await secondary(page).getByLabel('Chart range').selectOption('30');
  await expect(secondary(page).getByLabel('Chart range')).toHaveValue('30');
  const detailed = await body<VisualGrid>(detailedResponse);
  expect(detailed.start_ns).toBe('0');
  expect(BigInt(detailed.end_ns)).toBeLessThan(30_000_000_000n);
  expect(BigInt(detailed.end_ns)).toBeLessThanOrEqual(BigInt(detailed.now_ns));
  expect(detailed.footprints.length).toBeGreaterThan(0);
  await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
  await expect(secondary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', detailed.view_id);
  await secondary(page).getByRole('button', { name: 'Close Order flow settings', exact: true }).click();
  const enlarged = await secondary(page).locator('.m4-chart-plot').boundingBox();
  const area = plotArea(enlarged!.width, enlarged!.height);
  const chart = secondary(page).getByTestId('market-charts');
  const rowFirst = Number(await chart.getAttribute('data-row-first'));
  const rowCount = Number(await chart.getAttribute('data-row-count'));
  expect(rowFirst).toBeGreaterThanOrEqual(0);
  expect(rowCount).toBeGreaterThan(0);
  expect(rowFirst + rowCount).toBeLessThanOrEqual(detailed.rows);
  expect(area.height / rowCount).toBeGreaterThanOrEqual(13);
  expect(Number(BigInt(detailed.bucket_ns)) / Number(BigInt(detailed.end_ns) - BigInt(detailed.start_ns)) * area.width).toBeGreaterThanOrEqual(125);
  await openChartInspector(page, secondary(page));
  await openDisclosure(secondary(page).locator('.m4-chart-readout'));
  await expect(secondary(page).getByRole('combobox', { name: 'Exact visible price row', exact: true })).toBeVisible();
  const visiblePrices = detailed.prices.slice(rowFirst, rowFirst + rowCount);
  const priceSelector = secondary(page).getByRole('combobox', { name: 'Exact visible price row', exact: true });
  await expect(priceSelector.locator('option:not([disabled])')).toHaveText(visiblePrices);
  const footprint = detailed.footprints.find(cell => visiblePrices.includes(cell.price)
    && detailed.columns.some(column => column.time_ns === cell.time_ns));
  expect(footprint, 'Native footprint must have an inspectable sampled time and price').toBeDefined();
  await secondary(page).getByRole('combobox', { name: 'Exact sampled time', exact: true }).selectOption(footprint!.time_ns);
  await priceSelector.selectOption(footprint!.price);
  const exactRow = secondary(page).locator('.m4-chart-readout table').first().getByRole('row')
    .filter({ has: page.getByRole('rowheader', { name: footprint!.price, exact: true }) });
  await expect(exactRow.locator('td')).toHaveText([footprint!.sell_base, footprint!.buy_base, footprint!.unknown_base]);
  await secondary(page).getByRole('button', { name: 'Close Chart Inspector', exact: true }).click();
  if (await secondary(page).getByTestId('view-freeze').getAttribute('aria-pressed') !== 'true') await secondary(page).getByTestId('view-freeze').click();
  await openChartSettings(page, secondary(page));
  // The original .05 grid can legitimately crop both native quotes. Use the
  // public aggregation control before requiring quote ink, retaining raw quotes.
  const regroupedResponse = nextResponse(page, 'visualization', request => request.price_step === '1', 32);
  await secondary(page).getByLabel('Price aggregation', { exact: true }).selectOption('1');
  const overlayGrid = await body<VisualGrid>(regroupedResponse);
  expect(overlayGrid.price_step).toBe('1');
  expect(overlayGrid.view_id).not.toBe(detailed.view_id);
  await expect(chart).toHaveAttribute('data-painted-view-id', overlayGrid.view_id);
  await expect(chart).toHaveAttribute('data-drawn-view-id', overlayGrid.view_id);
  const overlayFirst = Number(await chart.getAttribute('data-drawn-row-first'));
  const overlayCount = Number(await chart.getAttribute('data-drawn-row-count'));
  const quoteRow = priceRowProjector(overlayGrid.price_min, overlayGrid.price_step);
  const visibleQuoteColumn = overlayGrid.columns.find(column => column.eligible
    && BigInt(column.time_ns) < BigInt(overlayGrid.end_ns) && BigInt(column.end_ns) > BigInt(overlayGrid.start_ns)
    && column.best_bid !== null && column.best_ask !== null
    && quoteRow(column.best_bid) > overlayFirst && quoteRow(column.best_bid) < overlayFirst + overlayCount
    && quoteRow(column.best_ask) > overlayFirst && quoteRow(column.best_ask) < overlayFirst + overlayCount);
  expect(visibleQuoteColumn, 'Both exact eligible native quotes must be inside the drawn crop before requiring visible quote ink').toBeDefined();
  const overlayBounds = await secondary(page).locator('.m4-chart-plot').boundingBox();
  const overlayArea = plotArea(overlayBounds!.width, overlayBounds!.height);
  const overlayFootprint = overlayGrid.footprints.find(cell => {
    const row = overlayGrid.prices.indexOf(cell.price);
    return row >= overlayFirst && row < overlayFirst + overlayCount
      && BigInt(cell.time_ns) >= BigInt(overlayGrid.start_ns) && BigInt(cell.time_ns) < BigInt(overlayGrid.end_ns)
      && overlayGrid.columns.some(column => column.time_ns === cell.time_ns);
  });
  expect(overlayFootprint, 'Regrouped native footprint must retain a visible quantity label/mark').toBeDefined();
  const overlay = secondary(page).locator('.m4-chart-overlay');
  const overlayPixels = async () => overlay.evaluate(canvas => {
    if (!(canvas instanceof HTMLCanvasElement)) throw new Error('Missing native overlay canvas');
    const context = canvas.getContext('2d');
    if (!context) throw new Error('Missing native overlay context');
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
    let occupied = 0;
    for (let index = 3; index < pixels.length; index += 4) if (pixels[index] !== 0) occupied++;
    return occupied;
  });
  await secondary(page).getByLabel('Trades', { exact: true }).uncheck();
  await secondary(page).getByLabel('Quotes', { exact: true }).uncheck();
  await expect(chart).toHaveAttribute('data-overlay-points', '0');
  await expect.poll(overlayPixels).toBe(0);
  await secondary(page).getByLabel('Quotes', { exact: true }).check();
  await expect.poll(overlayPixels).toBeGreaterThan(0);
  await expect(chart).toHaveAttribute('data-overlay-points', '0');
  await secondary(page).getByLabel('Quotes', { exact: true }).uncheck();
  await secondary(page).getByLabel('Trades', { exact: true }).check();
  await expect.poll(async () => Number(await chart.getAttribute('data-overlay-points'))).toBeGreaterThan(0);
  await expect.poll(overlayPixels).toBeGreaterThan(0);
  await expect.poll(async () => Number(await chart.getAttribute('data-footprint-protected-labels'))).toBeGreaterThan(0);
  const protectedPixels = await overlay.evaluate((canvas, { grid, cell, first, count, plot, cssWidth }) => {
    if (!(canvas instanceof HTMLCanvasElement)) throw new Error('Missing native overlay canvas');
    const context = canvas.getContext('2d');
    const base = canvas.parentElement?.querySelector<HTMLCanvasElement>('.m4-chart-base')?.getContext('2d');
    if (!context || !base) throw new Error('Missing native footprint contexts');
    const x = (time: string) => plot.x + Number(BigInt(time) - BigInt(grid.start_ns)) / Number(BigInt(grid.end_ns) - BigInt(grid.start_ns)) * plot.width;
    const bucketWidth = Number(BigInt(grid.bucket_ns)) / Number(BigInt(grid.end_ns) - BigInt(grid.start_ns)) * plot.width;
    const cells = grid.footprints.slice(-12000).filter(item => {
      const row = grid.prices.indexOf(item.price);
      return row >= first && row < first + count && x(item.time_ns) < plot.x + plot.width && x(item.time_ns) + bucketWidth > plot.x;
    });
    const lanes = cells.some(item => Number(item.unknown_base) !== 0) ? 3 : 2;
    const left = Math.max(plot.x, x(cell.time_ns));
    const width = Math.min(plot.x + plot.width, x(cell.time_ns) + bucketWidth) - left;
    const rowHeight = plot.height / count;
    const detailedLane = (width - 18) / lanes;
    const compact = rowHeight < 18 || detailedLane < 34;
    const laneWidth = compact ? width / lanes : detailedLane;
    const labelWidth = base.measureText(cell.sell_base).width;
    const centerY = plot.y + plot.height - (grid.prices.indexOf(cell.price) - first + 0.5) * rowHeight;
    const fits = !compact && labelWidth <= laneWidth - 6;
    const right = left + 10 + laneWidth - 4;
    const markWidth = Math.min(4, Math.max(0, laneWidth - 2));
    const startX = fits ? right - labelWidth : left + (compact ? 0 : 10) + laneWidth / 2 - markWidth / 2;
    const sampleWidth = fits ? labelWidth : markWidth;
    const ratio = canvas.width / cssWidth;
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
    let samples = 0, occupied = 0;
    const py = Math.floor(centerY * ratio);
    for (let px = Math.ceil(startX * ratio); px < Math.floor((startX + sampleWidth) * ratio); px++) {
      samples++;
      if (pixels[(py * canvas.width + px) * 4 + 3] !== 0) occupied++;
    }
    return { samples, occupied };
  }, { grid: overlayGrid, cell: overlayFootprint!, first: overlayFirst, count: overlayCount, plot: overlayArea, cssWidth: overlayBounds!.width });
  expect(protectedPixels.samples).toBeGreaterThan(0);
  expect(protectedPixels.occupied).toBe(0);
  await secondary(page).getByLabel('Quotes', { exact: true }).check();
  await secondary(page).getByRole('button', { name: 'Close Order flow settings', exact: true }).click();
  await expect(secondary(page).getByTestId('footprint-density')).toContainText('overlay strokes masked at labels');
  expect((await secondary(page).locator('.m4-chart-plot').boundingBox())!.height).toBe(enlarged!.height);
});

for (const width of [320, 390]) {
  test(`narrow pane selection preserves native views and settings without overflow at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const { catalog, latestFrame } = await openDemo(page);
    const initial = latestFrame();
    // Both coarse buckets need native source history before pinning or freezing.
    const seek = await page.request.post('/api/v1/replay', {
      ...fixtureHttp,
      data: { session_id: initial.session_id, generation: initial.generation, action: 'seek', delivery_index: '2000' },
    });
    expect(seek.ok()).toBe(true);
    const advanced = await seek.json() as Frame;
    expect(advanced.replay!.cursor.delivery_index).toBe('2000');
    const populatedResponse = page.waitForResponse(async response => {
      if (!response.url().endsWith('/api/v1/visualization') || response.request().method() !== 'POST' || !response.ok()) return false;
      const request = response.request().postDataJSON() as Record<string, unknown>;
      if (request.rows !== 128 || request.generation !== advanced.generation) return false;
      const view = await response.json() as VisualGrid;
      return view.columns.some(column => column.eligible);
    });
    await expect.poll(() => ({
      generation: latestFrame().generation,
      cursor: latestFrame().replay?.cursor.delivery_index,
    })).toEqual({ generation: advanced.generation, cursor: '2000' });
    await expect(page.locator('.replay-controls .cursor')).toContainText('2000 /');
    const populated = await body<VisualGrid>(populatedResponse);
    const tabs = page.getByRole('tablist', { name: 'Market panes', exact: true });
    const chart = primary(page).getByTestId('market-charts');
    await primary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(chart).toHaveAttribute('data-painted-view-id', populated.view_id);
    await primary(page).getByLabel('Time bucket', { exact: true }).selectOption('5000000000');
    await openChartSettings(page);
    const rangedResponse = nextResponse(page, 'visualization', request => request.bucket_ns === '5000000000'
      && typeof request.start_ns === 'string' && typeof request.end_ns === 'string'
      && BigInt(request.end_ns) - BigInt(request.start_ns) === 30_000_000_000n);
    await primary(page).getByLabel('Chart range', { exact: true }).selectOption('30');
    const ranged = await body<VisualGrid>(rangedResponse);
    await primary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(chart).toHaveAttribute('data-painted-view-id', ranged.view_id);
    // A pending incremental poll can have identical bounds but no new columns.
    // Pinning requests a full view; do not mistake that prior delta for its response.
    const pinnedResponse = nextResponse(page, 'visualization', request => request.bucket_ns === '5000000000'
      && typeof request.start_ns === 'string' && typeof request.end_ns === 'string'
      && request.after_column === undefined);
    await primary(page).getByLabel('Follow time', { exact: true }).uncheck();
    const pinned = await body<VisualGrid>(pinnedResponse);
    expect(pinned.generation).toBe(advanced.generation);
    expect(pinned.columns.some(column => column.eligible)).toBe(true);
    await primary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(chart).toHaveAttribute('data-painted-view-id', pinned.view_id);
    await primary(page).getByRole('button', { name: 'Close Liquidity settings', exact: true }).click();
    await primary(page).getByTestId('view-freeze').click();
    await expect(primary(page).getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
    const held = await chart.getAttribute('data-view-id');
    const range = [await chart.getAttribute('data-start-ns'), await chart.getAttribute('data-end-ns')];
    const cursor = await page.locator('.replay-controls .cursor').textContent();
    await primary(page).getByRole('button', { name: 'Link Liquidity cursor', exact: true }).click();

    await tabs.getByRole('tab', { name: 'Flow', exact: true }).click();
    await expect(primary(page)).toBeHidden();
    await expect(secondary(page)).toBeVisible();
    await secondary(page).getByLabel('Chart mode', { exact: true }).selectOption('candles');
    await openChartSettings(page, secondary(page));
    await secondary(page).getByLabel('Chart range', { exact: true }).selectOption('30');
    await secondary(page).getByRole('button', { name: 'Close Order flow settings', exact: true }).click();
    const flowResponse = nextResponse(page, 'visualization', request => request.generation === advanced.generation && request.bucket_ns === '10000000000');
    await secondary(page).getByLabel('Time bucket', { exact: true }).selectOption('10000000000');
    const flow = await body<VisualGrid>(flowResponse);
    expect(flow.columns.some(column => column.eligible)).toBe(true);
    await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(secondary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', flow.view_id);
    await tabs.getByRole('tab', { name: 'Book', exact: true }).click();
    await expect(secondary(page)).toBeHidden();
    await expect(page.getByTestId('grouped-ladder').locator('tbody tr').first()).toBeVisible();
    await page.getByTestId('dom-freeze').click();
    await openDisclosure(page.locator('.dom-settings'));
    await page.getByLabel('DOM quantity units', { exact: true }).selectOption('quote');
    await page.getByLabel('Follow midpoint', { exact: true }).uncheck();
    await page.locator('.dom-settings > summary').click();
    await tabs.getByRole('tab', { name: 'Tape', exact: true }).click();
    await expect(page.locator('[data-pane="dom"]')).toBeHidden();
    await expect(page.locator('.tape-panel .tape-scroll')).toBeVisible();
    await page.getByRole('button', { name: 'Freeze tape', exact: true }).click();
    await openDisclosure(page.locator('.tape-settings'));
    await page.getByLabel('Tape side', { exact: true }).selectOption('buy');
    await page.locator('.tape-settings > summary').click();
    await expect(page.locator('.tape-panel .freshness')).toBeVisible();

    await tabs.getByRole('tab', { name: 'Liquidity', exact: true }).click();
    await expect(chart).toHaveAttribute('data-painted-view-id', held!);
    expect([await chart.getAttribute('data-start-ns'), await chart.getAttribute('data-end-ns')]).toEqual(range);
    await expect(primary(page).getByLabel('Time bucket', { exact: true })).toHaveValue('5000000000');
    await expect(primary(page).getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('.replay-controls .cursor')).toHaveText(cursor!);
    await expect(primary(page).getByRole('button', { name: 'Link Liquidity cursor', exact: true })).toHaveAttribute('aria-pressed', 'false');
    for (const [id, name] of [['heatmap', 'Liquidity'], ['flow', 'Flow'], ['dom', 'Book'], ['tape', 'Tape']] as const) {
      await tabs.getByRole('tab', { name, exact: true }).click();
      const pane = page.locator(`#market-panel-${id}`);
      await expect(pane).toBeVisible();
      await expect(page.locator('[id^="market-panel-"]:visible')).toHaveCount(1);
      const box = await pane.boundingBox();
      expect(box!.x).toBeGreaterThanOrEqual(0);
      expect(box!.x + box!.width).toBeLessThanOrEqual(width);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    }
    await expect(page.getByRole('button', { name: 'Resume tape', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await openDisclosure(page.locator('.tape-settings'));
    await expect(page.getByLabel('Tape side', { exact: true })).toHaveValue('buy');
    await page.locator('.tape-settings > summary').click();
    await tabs.getByRole('tab', { name: 'Book', exact: true }).click();
    await expect(page.getByTestId('dom-freeze')).toHaveAttribute('aria-pressed', 'true');
    await openDisclosure(page.locator('.dom-settings'));
    await expect(page.getByLabel('DOM quantity units', { exact: true })).toHaveValue('quote');
    await expect(page.getByLabel('Follow midpoint', { exact: true })).not.toBeChecked();
    await page.locator('.dom-settings > summary').click();
    await tabs.getByRole('tab', { name: 'Book', exact: true }).press('End');
    await expect(tabs.getByRole('tab', { name: 'Tape', exact: true })).toBeFocused();
    await expect(page.locator('#market-panel-tape')).toBeVisible();
    await tabs.getByRole('tab', { name: 'Tape', exact: true }).press('ArrowLeft');
    await expect(tabs.getByRole('tab', { name: 'Book', exact: true })).toBeFocused();
    await expect(page.getByTestId('dom-freeze')).toHaveAttribute('aria-pressed', 'true');

    await openDisclosure(page.locator('.workspace-configuration'));
    await expect(page.getByLabel('Data source', { exact: true })).toBeVisible();
    await expect(page.getByLabel('Layout preset', { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.locator('.workspace-configuration > summary').click();
    await openPane(page, 'Costs & proposed risk');
    await page.getByRole('tablist', { name: 'Research pane' }).getByRole('tab', { name: 'Core analytics', exact: true }).click();
    await expect(page.locator('.analytics-panel .metrics-table tbody tr').first()).toBeVisible();
    const analyticsTab = page.getByRole('tablist', { name: 'Research pane', exact: true }).getByRole('tab', { name: 'Core analytics', exact: true });
    await analyticsTab.press('Home');
    await expect(page.getByTestId('proposal-risk-calculate')).toBeVisible();
    await page.getByRole('button', { name: 'Collapse workflow drawer', exact: true }).press('Enter');
    await expect(page.locator('.native-tools-content')).toBeHidden();
    await expect(page.getByRole('tablist', { name: 'Research pane', exact: true })).toBeHidden();
    const workflowInspector = page.getByRole('button', { name: 'Workflow inspector', exact: true });
    await expect(workflowInspector).toBeFocused();
    await workflowInspector.press('Enter');
    await expect(page.getByRole('tablist', { name: 'Research pane', exact: true })).toBeVisible();
    await analyticsTab.press('Enter');
    await expect(page.locator('.analytics-panel .metrics-table tbody tr').first()).toBeVisible();
    await page.getByRole('button', { name: 'Collapse workflow drawer', exact: true }).click();
    await expect(page.locator('.native-tools-content')).toBeHidden();
    await expect(workflowInspector).toBeFocused();
    await selectEther(page, catalog);
    await expect(page.getByRole('banner', { name: 'Market context', exact: true }).getByRole('button', { name: /^Instrument:/ })).toContainText('ETH');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await tabs.getByRole('tab', { name: 'Liquidity', exact: true }).click();
    for (const [id, name] of [['orderBook', 'Order Book'], ['timeSales', 'Time & Sales']] as const) {
      const tile = page.locator(`[data-grid-panel="${id}"]`);
      await tile.scrollIntoViewIfNeeded();
      await expect(tile).toBeInViewport();
      const bounds = await tile.boundingBox();
      expect(bounds!.x).toBeGreaterThanOrEqual(0);
      expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width);
      await expect(tile.getByRole('region', { name, exact: true })).toBeVisible();
    }

    await page.setViewportSize({ width: 1280, height: 900 });
    await expect(tabs).toBeHidden();
    await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
    for (const id of ['heatmap', 'flow']) await expect(page.locator(`#market-panel-${id}`)).toBeVisible();
    for (const id of ['dom', 'tape']) await expect(page.locator(`#market-panel-${id}`)).toBeHidden();
    await expect(secondary(page).getByLabel('Chart mode', { exact: true })).toHaveValue('candles');
    await expect(secondary(page).getByLabel('Time bucket', { exact: true })).toHaveValue('10000000000');
    await expect(page.getByRole('separator', { name: 'Chart split', exact: true })).toBeVisible();
    await openMarketView(page, 'Native book & tape');
    for (const id of ['dom', 'tape']) await expect(page.locator(`#market-panel-${id}`)).toBeVisible();
    for (const id of ['heatmap', 'flow']) await expect(page.locator(`#market-panel-${id}`)).toBeHidden();
  });
}

test('narrow inactive chart and book queries stop while replay continues', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { latestFrame } = await openDemo(page);
  await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  const tabs = page.getByRole('tablist', { name: 'Market panes', exact: true });
  await tabs.getByRole('tab', { name: 'Book', exact: true }).click();
  await expect(page.getByTestId('grouped-ladder').locator('tbody tr').first()).toBeVisible();
  await tabs.getByRole('tab', { name: 'Tape', exact: true }).click();
  const queries: string[] = [];
  const observe = (request: Request) => {
    const path = new URL(request.url()).pathname;
    if (path === '/api/v1/visualization' || path === '/api/v1/ladder') queries.push(path);
  };
  page.on('request', observe);
  try {
    await replay(page, 'play');
    const before = BigInt(latestFrame().replay!.cursor.delivery_index);
    await page.waitForTimeout(2300);
    expect(queries).toEqual([]);
    expect(BigInt(latestFrame().replay!.cursor.delivery_index)).toBeGreaterThan(before);
    await replay(page, 'pause');
    const resumed = nextResponse(page, 'visualization');
    await tabs.getByRole('tab', { name: 'Liquidity', exact: true }).click();
    const view = await body<VisualGrid>(resumed);
    await primary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', view.view_id);
  } finally {
    page.off('request', observe);
  }
});

test('narrow active panes keep loading, empty, stale and disconnected evidence visible', async ({ page, context }) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await openDemo(page);
  const chart = primary(page).getByTestId('market-charts');
  await expect(chart).toHaveAttribute('data-painted-view-id', /.+/);
  const retainedView = await chart.getAttribute('data-painted-view-id');
  expect(retainedView).toBeTruthy();
  const tabs = page.getByRole('tablist', { name: 'Market panes', exact: true });
  const network = await context.newCDPSession(page);
  await network.send('Network.enable');
  try {
    await network.send('Network.emulateNetworkConditions', { offline: false, latency: 1500, downloadThroughput: -1, uploadThroughput: -1 });
    await tabs.getByRole('tab', { name: 'Flow', exact: true }).click();
    await expect(secondary(page).locator('.m4-chart-empty')).toContainText('Loading');
    await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(secondary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
    await network.send('Network.emulateNetworkConditions', { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
    await tabs.getByRole('tab', { name: 'Book', exact: true }).click();
    await expect(page.getByTestId('grouped-ladder').locator('tbody tr').first()).toBeVisible();
    await network.send('Network.setBlockedURLs', { urls: ['*/api/v1/ladder', '*/api/v1/visualization'] });
    await expect(page.locator('.dom-status [role="alert"]')).toContainText('Stale');
    await expect(page.locator('.status')).toContainText(/\bConnected$/i);
    await tabs.getByRole('tab', { name: 'Liquidity', exact: true }).click();
    // The blocked refresh adds a stale banner, resizing the backing store.
    // A cleared canvas must earn two visible frames again, with the exact
    // identity seen before departure, not just any nonempty presentation.
    await expect(chart).toHaveAttribute('data-painted-view-id', retainedView!);
    await primary(page).getByLabel('Time bucket', { exact: true }).selectOption('5000000000');
    await expect(primary(page).getByRole('alert')).toContainText('stale');
    await expect(primary(page).getByRole('alert')).toBeVisible();
    await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-drawn-view-id', retainedView!);
    await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', retainedView!);
    await expect(primary(page).getByTestId('liquidity-canvas')).toBeVisible();
    await expect(primary(page).getByRole('alert')).not.toContainText('Market evidence is unavailable');
    await expect(page.locator('.status')).toContainText(/\bConnected$/i);
    await network.send('Network.setBlockedURLs', { urls: [] });
    const resetting = nextResponse(page, 'replay', request => request.action === 'reset');
    await page.getByTestId('replay-reset').click();
    const empty = await body<Frame>(resetting);
    expect(empty.book).toBeNull();
    for (const [id, name] of [['heatmap', 'Liquidity'], ['flow', 'Flow'], ['dom', 'Book'], ['tape', 'Tape']] as const) {
      await tabs.getByRole('tab', { name, exact: true }).click();
      const pane = page.locator(`#market-panel-${id}`);
      await expect(pane.locator(id === 'heatmap' || id === 'flow' ? '.m4-chart-empty' : '.empty')).toBeVisible();
      await expect(pane.locator('.freshness')).toBeVisible();
    }

    await context.setOffline(true);
    await page.getByRole('button', { name: 'Reconnect terminal', exact: true }).click();
    await expect(page.locator('.status')).not.toContainText(/\bConnected$/i);
    await expect(page.locator('.source-readiness')).toHaveClass(/\bwarning\b/);
    for (const [id, name] of [['heatmap', 'Liquidity'], ['flow', 'Flow'], ['dom', 'Book'], ['tape', 'Tape']] as const) {
      await tabs.getByRole('tab', { name, exact: true }).click();
      const pane = page.locator(`#market-panel-${id}`);
      await expect(pane.locator('.freshness--unavailable')).toBeVisible();
      if (id === 'heatmap' || id === 'flow') await expect(pane.getByRole('alert')).toContainText('No current stream evidence');
      else if (id === 'tape') await expect(pane.locator('.empty')).toBeVisible();
      else await expect(pane.locator('.dom-status [role="alert"]')).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    }
    await expect(page.getByRole('button', { name: 'Reconnect terminal', exact: true })).toBeEnabled();
  } finally {
    await context.setOffline(false);
    await network.send('Network.setBlockedURLs', { urls: [] });
    await network.detach();
  }
});

test('hidden documents and inactive native book panes stop queries without pausing replay', async ({ page }) => {
  const { latestFrame } = await openDemo(page);
  await openMarketView(page, 'Native book & tape');
  await expect(page.getByTestId('grouped-ladder').locator('tbody tr').first()).toBeVisible();
  await openMarketView(page, 'Liquidity & flow');
  await replay(page, 'play');
  const initial = await body<VisualGrid>(nextResponse(page, 'visualization'));
  const queries: string[] = [];
  const observe = (request: Request) => {
    const path = new URL(request.url()).pathname;
    if (path === '/api/v1/visualization' || path === '/api/v1/ladder') queries.push(path);
  };
  page.on('request', observe);
  try {
    await expect(page.locator('[data-pane="dom"]')).toBeHidden();
    queries.length = 0;
    // A bounded negative observation spans three nominal ladder polling periods.
    await page.waitForTimeout(2300);
    expect(queries.filter(path => path.endsWith('/ladder'))).toEqual([]);
    const advancing = await body<VisualGrid>(nextResponse(page, 'visualization'));
    expect(BigInt(advancing.now_ns)).toBeGreaterThan(BigInt(initial.now_ns));
    const beforeHidden = BigInt(latestFrame().replay!.cursor.delivery_index);
    await page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    queries.length = 0;
    await page.waitForTimeout(2300);
    expect(queries).toEqual([]);
    expect(BigInt(latestFrame().replay!.cursor.delivery_index)).toBeGreaterThan(beforeHidden);
    const resumed = nextResponse(page, 'visualization');
    await page.evaluate(() => {
      Reflect.deleteProperty(document, 'visibilityState');
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(BigInt((await body<VisualGrid>(resumed)).now_ns)).toBeGreaterThan(BigInt(advancing.now_ns));
    // Replay progress is proven above; hold one book for the exact row comparison.
    await replay(page, 'pause');
    const reopened = nextResponse(page, 'ladder');
    await openMarketView(page, 'Native book & tape');
    await assertLadder(page, await body<GroupedLadder>(reopened));
  } finally {
    page.off('request', observe);
    await page.evaluate(() => {
      Reflect.deleteProperty(document, 'visibilityState');
      document.dispatchEvent(new Event('visibilitychange'));
    });
  }
});

test('chart aggregation and freeze are independent native queries', async ({ page }) => {
  const { latestFrame } = await openDemo(page);
  await openChartSettings(page);
  await openChartSettings(page, secondary(page));
  const flowResponse = nextResponse(page, 'visualization', request => request.bucket_ns === '5000000000', 32);
  await secondary(page).getByLabel('Time bucket').selectOption('5000000000');
  const flow = await body<VisualGrid>(flowResponse);
  await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
  await expect(secondary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', flow.view_id);
  await expect(primary(page).getByLabel('Time bucket')).toHaveValue('1000000000');
  const primaryResponse = nextResponse(page, 'visualization', request => request.bucket_ns === '10000000000');
  await primary(page).getByLabel('Time bucket').selectOption('10000000000');
  const liquidity = await body<VisualGrid>(primaryResponse);
  expect(liquidity.bucket_ns).toBe('10000000000');
  expect(flow.bucket_ns).toBe('5000000000');
  expect(flow.instrument_id).toBe(liquidity.instrument_id);
  await expect(secondary(page).getByLabel('Time bucket')).toHaveValue('5000000000');
  await primary(page).getByTestId('view-freeze').click();
  const heldView = await primary(page).getByTestId('market-charts').getAttribute('data-view-id');
  await openMarketView(page, 'Native book & tape');
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  const heldDOM = await ladderEvidence(page);
  await openMarketView(page, 'Liquidity & flow');
  await replay(page, 'play');
  const advancing = await body<VisualGrid>(nextResponse(page, 'visualization',
    request => request.bucket_ns === '5000000000', 32));
  await expect.poll(() => BigInt(latestFrame().book?.asof.receive_mono_ns ?? '0') > BigInt(liquidity.now_ns)).toBe(true);
  const later = await body<VisualGrid>(nextResponse(page, 'visualization',
    request => request.bucket_ns === '5000000000', 32));
  expect(BigInt(later.now_ns)).toBeGreaterThan(BigInt(advancing.now_ns));
  await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
  await expect(secondary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', later.view_id);
  await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-view-id', heldView!);
  await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', heldView!);
  await replay(page, 'pause');
  await openMarketView(page, 'Native book & tape');
  await expect.poll(async () => (await ladderEvidence(page)).asof?.receive_mono_ns)
    .not.toBe(heldDOM.asof?.receive_mono_ns);
  await expect(page.getByTestId('dom-freeze')).toHaveAttribute('aria-pressed', 'false');
});

test('native book settings dismiss before a toolbar popover takes focus', async ({ page }) => {
  await openDemo(page);
  await openMarketView(page, 'Native book & tape');
  const settings = page.locator('.dom-settings');
  await openDisclosure(settings);
  await expect(settings).toHaveAttribute('open', '');
  await openPane(page, 'Watchlist');
  await expect(settings).not.toHaveAttribute('open', '');
  await expect(page.getByLabel('Search instruments', { exact: true })).toBeVisible();
  await page.getByLabel('Search instruments', { exact: true }).fill('BTC');
});

test('cursor links propagate exact DOM prices only to opted-in chart panes', async ({ page }) => {
  await openDemo(page);
  await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
  await expect(secondary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  // The native startup book has one bid and one ask, not two bid levels.
  await openMarketView(page, 'Native book & tape');
  const bid = page.getByTestId('grouped-ladder').locator('tr.bid').first();
  const ask = page.getByTestId('grouped-ladder').locator('tr.ask').first();
  const firstPrice = await bid.getAttribute('data-price');
  const nextPrice = await ask.getAttribute('data-price');
  expect(firstPrice).toBeTruthy();
  expect(nextPrice).toBeTruthy();
  expect(nextPrice).not.toBe(firstPrice);
  await bid.getByRole('button', { name: `Pin DOM price ${firstPrice}`, exact: true }).click();
  await openMarketView(page, 'Liquidity & flow');
  for (const pane of [primary(page), secondary(page)]) {
    await expect(pane.getByRole('tooltip')).toContainText(firstPrice!);
  }
  await secondary(page).getByRole('button', { name: 'Link Order flow cursor', exact: true }).click();
  await expect(secondary(page).getByRole('button', { name: 'Link Order flow cursor', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await openMarketView(page, 'Native book & tape');
  await ask.getByRole('button', { name: `Pin DOM price ${nextPrice}`, exact: true }).press('Enter');
  await openMarketView(page, 'Liquidity & flow');
  await expect(primary(page).getByRole('tooltip')).toContainText(nextPrice!);
  await expect(secondary(page).getByRole('tooltip')).toHaveCount(0);
  await secondary(page).getByRole('button', { name: 'Link Order flow cursor', exact: true }).click();
  await openMarketView(page, 'Native book & tape');
  await bid.getByRole('button', { name: `Pin DOM price ${firstPrice}`, exact: true }).press('Space');
  await openMarketView(page, 'Liquidity & flow');
  await expect(secondary(page).getByRole('tooltip')).toContainText(firstPrice!);
  await primary(page).locator('.m4-chart-plot').focus();
  await page.keyboard.press('Escape');
  for (const pane of [primary(page), secondary(page)]) await expect(pane.getByRole('tooltip')).toHaveCount(0);
});

test('keyboard maximize and Escape restore panes without replacing native views', async ({ page }) => {
  await openDemo(page);
  const workspace = page.getByTestId('workspace');
  const chart = primary(page).getByTestId('market-charts');
  await expect(chart).toHaveAttribute('data-painted-view-id', /.+/);
  await primary(page).getByTestId('view-freeze').click();
  const before = await chart.getAttribute('data-view-id');
  const original = await contentBounds(primary(page));
  await primary(page).getByRole('button', { name: 'Maximize Liquidity', exact: true }).press('Enter');
  await expect(workspace).toHaveAttribute('data-maximized', 'heatmap');
  await expect(secondary(page)).not.toBeVisible();
  await expect(page.locator('[data-pane="dom"]')).not.toBeVisible();
  const maximized = await contentBounds(primary(page));
  expect(maximized!.height).toBeGreaterThan(original!.height);
  await expect(chart).toHaveAttribute('data-view-id', before!);
  await page.keyboard.press('Escape');
  await expect(workspace).toHaveAttribute('data-maximized', '');
  await expect(secondary(page)).toBeVisible();
  await expect(page.locator('[data-pane="dom"]')).toBeHidden();
  await expect(chart).toHaveAttribute('data-painted-view-id', before!);
  const restored = await contentBounds(primary(page));
  for (const dimension of ['x', 'y', 'width', 'height'] as const) {
    expect(Math.abs(restored![dimension] - original![dimension])).toBeLessThanOrEqual(1);
  }
  await openMarketView(page, 'Native book & tape');
  await page.getByRole('button', { name: 'Maximize DOM', exact: true }).press('Enter');
  await expect(workspace).toHaveAttribute('data-maximized', 'dom');
  await page.getByRole('button', { name: 'Restore DOM', exact: true }).press('Enter');
  await expect(workspace).toHaveAttribute('data-maximized', '');
  await expect(page.locator('[data-pane="dom"]')).toBeVisible();
  await expect(page.locator('[data-pane="tape"]')).toBeVisible();
  await page.getByRole('button', { name: 'Maximize DOM', exact: true }).press('Enter');
  await openMarketView(page, 'Liquidity & flow');
  await expect(workspace).toHaveAttribute('data-maximized', '');
  await expect(primary(page)).toBeVisible();
  await expect(secondary(page)).toBeVisible();
  await expect(chart).toHaveAttribute('data-painted-view-id', before!);
});

test('overlapping native chart queries and paint acknowledgments complete for both panes', async ({ page }) => {
  type PaintBoundary = { viewId: string; activeViewId: string | null; pane: string | null; drawFrame: number | null; ackFrame: number; visibleFrames: number; visibleAtAck: boolean };
  await page.addInitScript(() => {
    const observations: PaintBoundary[] = [];
    (window as typeof window & { __nativePaintBoundary: PaintBoundary[] }).__nativePaintBoundary = observations;
    let frame = 0;
    type Draw = { viewId: string; canvas: HTMLCanvasElement; pane: string | null; frame: number; visibleFrames: number };
    const draws = new Map<string, Draw>();
    const activeDraws = new Map<HTMLCanvasElement, Draw>();
    const visible = (canvas: HTMLCanvasElement) => {
      if (document.visibilityState !== 'visible' || !canvas.isConnected || canvas.closest('[hidden]')) return false;
      const bounds = canvas.getBoundingClientRect();
      return bounds.width > 1 && bounds.height > 1 && bounds.bottom > 0 && bounds.right > 0
        && bounds.top < innerHeight && bounds.left < innerWidth;
    };
    // Registered before application callbacks, then requeued first each frame.
    // Count visible opportunities for the current canvas draw, not just elapsed
    // callbacks for a historical view that may already have been overwritten.
    const countFrame = () => {
      frame++;
      for (const draw of activeDraws.values()) {
        draw.visibleFrames = visible(draw.canvas) ? draw.visibleFrames + 1 : 0;
      }
      requestAnimationFrame(countFrame);
    };
    requestAnimationFrame(countFrame);
    const fillRect = CanvasRenderingContext2D.prototype.fillRect;
    CanvasRenderingContext2D.prototype.fillRect = function (...args: Parameters<typeof fillRect>) {
      fillRect.apply(this, args);
      if (!this.canvas.matches('[data-testid="liquidity-canvas"]')) return;
      const chart = this.canvas.closest('[data-testid="market-charts"]');
      const viewId = chart?.getAttribute('data-view-id');
      if (viewId && (activeDraws.get(this.canvas)?.viewId !== viewId || draws.get(viewId)?.frame !== frame)) {
        const draw = {
          viewId, canvas: this.canvas,
          pane: chart!.closest('[data-testid^="chart-pane-"]')?.getAttribute('data-testid') ?? null,
          frame, visibleFrames: 0,
        };
        draws.set(viewId, draw);
        activeDraws.set(this.canvas, draw);
      }
    };
    const nativeFetch = window.fetch;
    window.fetch = function (...args: Parameters<typeof nativeFetch>) {
      const pending = nativeFetch.apply(this, args);
      const [input, init] = args;
      // The real native API submits JSON through fetch; do not await responses
      // or depend on React committing data-drawn-view-id before submission.
      if (typeof input === 'string' && new URL(input, location.href).pathname === '/api/v1/visualization/ack' &&
        init?.method === 'POST' && typeof init.body === 'string') {
        const { view_id: viewId } = JSON.parse(init.body) as { view_id: string };
        const draw = draws.get(viewId);
        observations.push({
          viewId, activeViewId: draw ? activeDraws.get(draw.canvas)?.viewId ?? null : null,
          pane: draw?.pane ?? null, drawFrame: draw?.frame ?? null, ackFrame: frame,
          visibleFrames: draw?.visibleFrames ?? 0, visibleAtAck: !!draw && visible(draw.canvas),
        });
      }
      return pending;
    };
  });
  await page.setViewportSize({ width: 1440, height: 1600 });
  await openDemo(page);
  await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  await expect(secondary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  // Delay the real connection, not responses or economics. Both visualization
  // requests and their actual native paint ACKs remain concurrently in flight.
  const network = await page.context().newCDPSession(page);
  await network.send('Network.enable');
  await network.send('Network.emulateNetworkConditions', {
    offline: false, latency: 350, downloadThroughput: -1, uploadThroughput: -1,
  });
  const acknowledgments: Response[] = [];
  const observe = (response: Response) => {
    if (response.url().endsWith('/api/v1/visualization/ack') && response.request().method() === 'POST') acknowledgments.push(response);
  };
  page.on('response', observe);
  try {
    const liquidityResponse = nextResponse(page, 'visualization', request => request.recenter === true);
    const flowResponse = nextResponse(page, 'visualization', request => request.recenter === true, 32);
    await recenterChart(page);
    await recenterChart(page, secondary(page));
    const [liquidity, flow] = await Promise.all([body<VisualGrid>(liquidityResponse), body<VisualGrid>(flowResponse)]);
    for (const [pane, view] of [[primary(page), liquidity], [secondary(page), flow]] as const) {
      const chart = pane.getByTestId('market-charts');
      await expect(chart).toHaveAttribute('data-painted-view-id', view.view_id);
      await expect(chart).toHaveAttribute('data-receive-to-paint-ms', /\d/);
      await expect.poll(() => acknowledgments.some(response => {
        const request = response.request().postDataJSON() as { view_id: string };
        return request.view_id === view.view_id;
      })).toBe(true);
      const response = acknowledgments.find(item => {
        const request: unknown = item.request().postDataJSON();
        return request !== null && typeof request === 'object' && 'view_id' in request && request.view_id === view.view_id;
      })!;
      const measurement = await body<{ publish_to_ack_upper_bound_ms: number; browser_receive_to_paint_ms: number }>(Promise.resolve(response));
      expect(measurement.publish_to_ack_upper_bound_ms).toBeGreaterThanOrEqual(0);
      expect(measurement.browser_receive_to_paint_ms).toBeGreaterThanOrEqual(0);
      const submissions = await page.evaluate(viewId =>
        (window as typeof window & { __nativePaintBoundary: PaintBoundary[] }).__nativePaintBoundary.filter(item => item.viewId === viewId),
      view.view_id);
      expect(submissions.length).toBeGreaterThan(0);
      for (const submission of submissions) {
        expect(submission.pane).toBe(await pane.getAttribute('data-testid'));
        expect(submission.drawFrame).not.toBeNull();
        expect(submission.ackFrame - submission.drawFrame!).toBeGreaterThanOrEqual(2);
      }
    }
    // Include startup and superseded requests, not just the two successful
    // recenter responses: an obsolete ACK must not hide behind a later success.
    const submissions = await page.evaluate(() =>
      (window as typeof window & { __nativePaintBoundary: PaintBoundary[] }).__nativePaintBoundary);
    for (const submission of submissions) {
      expect(submission.activeViewId).toBe(submission.viewId);
      expect(submission.visibleAtAck).toBe(true);
      expect(submission.visibleFrames).toBeGreaterThanOrEqual(2);
    }
  } finally {
    page.off('response', observe);
    await network.detach();
  }
});

test('both frozen chart panes replace native evidence after replay reset and reconnect', async ({ page }) => {
  const { frame: first, catalog } = await openDemo(page);
  const selected = await selectEther(page, catalog);
  await replay(page, 'step');
  await expect(primary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
  await expect(secondary(page).getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  await primary(page).getByTestId('view-freeze').click();
  await secondary(page).getByTestId('view-freeze').click();
  await openMarketView(page, 'Native book & tape');
  await expect(page.getByTestId('grouped-ladder')).toBeVisible();
  await page.getByTestId('dom-freeze').click();
  await expect(page.locator('.tape-panel tbody tr').first()).toBeVisible();
  await page.getByRole('button', { name: 'Freeze tape', exact: true }).click();
  const staleViews = await Promise.all([primary(page), secondary(page)].map(pane => pane.getByTestId('market-charts').getAttribute('data-view-id')));
  const resetResponse = nextResponse(page, 'replay', request => request.action === 'reset');
  const liquidityReset = nextResponse(page, 'visualization', request => request.generation !== selected.generation);
  const flowReset = nextResponse(page, 'visualization', request => request.generation !== selected.generation, 32);
  const domReset = nextResponse(page, 'ladder', request => request.generation !== selected.generation);
  await page.getByTestId('replay-reset').click();
  const reset = await body<Frame>(resetResponse);
  expect(reset.generation).not.toBe(selected.generation);
  expect(reset.book).toBeNull();
  expect(reset.analytics).toBeNull();
  expect(reset.replay?.cursor.delivery_index).toBe('0');
  // Hiding a native pane aborts its request; retain the completed body first.
  const ladder = await body<GroupedLadder>(domReset);
  await openMarketView(page, 'Liquidity & flow');
  const resetViews = await Promise.all([body<VisualGrid>(liquidityReset), body<VisualGrid>(flowReset)]);
  for (const [index, pane] of [primary(page), secondary(page)].entries()) {
    const view = resetViews[index];
    expect(view.generation).toBe(reset.generation);
    expect(view.instrument_id).toBe(reset.selection.instrument_id);
    expect(view.view_id).not.toBe(staleViews[index]);
    await pane.locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', view.view_id);
    expect(view.trades).toEqual([]);
    expect(view.profile).toEqual([]);
    expect(view.footprints).toEqual([]);
    await expect(pane.locator('.m4-chart-empty')).toBeVisible();
  }
  await openMarketView(page, 'Native book & tape');
  expect(ladder.generation).toBe(reset.generation);
  await assertLadder(page, ladder);
  await expect(page.getByTestId('grouped-ladder')).toHaveCount(0);
  await expect(page.locator('.tape-panel tbody tr')).toHaveCount(0);
  const replacementResponse = nextResponse(page, 'sessions');
  const liquidityReconnect = nextResponse(page, 'visualization', request => request.session_id !== first.session_id);
  const flowReconnect = nextResponse(page, 'visualization', request => request.session_id !== first.session_id, 32);
  const domReconnect = nextResponse(page, 'ladder', request => request.session_id !== first.session_id);
  await page.getByRole('button', { name: 'Reconnect terminal', exact: true }).click();
  const replacement = await body<Frame>(replacementResponse);
  expect(replacement.session_id).not.toBe(first.session_id);
  expect(replacement.selection).toEqual(reset.selection);
  const reconnectedDOM = await body<GroupedLadder>(domReconnect);
  await openMarketView(page, 'Liquidity & flow');
  const replacementViews = await Promise.all([body<VisualGrid>(liquidityReconnect), body<VisualGrid>(flowReconnect)]);
  for (const [index, pane] of [primary(page), secondary(page)].entries()) {
    const view = replacementViews[index];
    expect(view.generation).toBe(replacement.generation);
    expect(view.instrument_id).toBe(replacement.selection.instrument_id);
    expect(view.view_id).not.toBe(resetViews[index].view_id);
    await pane.locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', view.view_id);
  }
  await openMarketView(page, 'Native book & tape');
  expect(reconnectedDOM.generation).toBe(replacement.generation);
  expect(reconnectedDOM.instrument_id).toBe(replacement.selection.instrument_id);
  await assertLadder(page, reconnectedDOM);
});

test.describe('pane-owned native price origins', () => {
  test('displayable flow without sampled depth stays pinned when its sibling recenters', async ({ page }) => {
    const firstResponse = nextResponse(page, 'visualization', request => request.bucket_ns === '5000000000', 32);
    const { frame } = await openDemo(page);
    await secondary(page).getByLabel('Time bucket', { exact: true }).selectOption('5000000000');
    const flow = await body<VisualGrid>(firstResponse);
    // The actual paused demo has trades before the first five-second depth
    // sample. Require that native case, not a substituted response or source assertion.
    expect(frame.health.ready).toBe(true);
    expect(frame.book?.bids.length).toBeGreaterThan(0);
    expect(frame.book?.asks.length).toBeGreaterThan(0);
    expect(flow.columns.some(column => column.eligible)).toBe(false);
    expect(flow.trades.length).toBeGreaterThan(0);
    expect(flow.footprints.length).toBeGreaterThan(0);
    const chart = secondary(page).getByTestId('market-charts');
    await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
    await expect(chart).toHaveAttribute('data-painted-view-id', flow.view_id);
    await expect(secondary(page).locator('.m4-chart-empty')).toHaveCount(0);

    const assertPinned = async (response: Promise<Response>, offset: number) => {
      const received = await response;
      const request = received.request().postDataJSON() as Record<string, unknown>;
      expect(request.price_min).toBe(flow.price_min);
      expect(request.price_step).toBe(flow.price_step);
      expect(request.price_offset_rows).toBe(offset);
      expect(request.recenter).toBeUndefined();
      const view = await body<VisualGrid>(Promise.resolve(received));
      expect(view.price_step).toBe(flow.price_step);
      await secondary(page).locator('.m4-chart-plot').scrollIntoViewIfNeeded();
      await expect(chart).toHaveAttribute('data-painted-view-id', view.view_id);
      return view;
    };
    const held = await assertPinned(nextResponse(page, 'visualization', () => true, 32), 0);
    expect(held.price_min).toBe(flow.price_min);
    // Request native-grid navigation explicitly; the default detailed footprint
    // pans its local painted crop before asking the server for another origin.
    await openChartSettings(page, secondary(page));
    await secondary(page).getByLabel('Full native-grid overview', { exact: true }).check();
    await secondary(page).getByRole('button', { name: 'Close Order flow settings', exact: true }).click();

    const pannedResponse = nextResponse(page, 'visualization', request => request.price_offset_rows === 4, 32);
    await secondary(page).locator('.m4-chart-plot').press('ArrowUp');
    const panned = await assertPinned(pannedResponse, 4);
    expect(panned.price_min).not.toBe(flow.price_min);
    const siblingResponse = nextResponse(page, 'visualization', request => request.recenter === true);
    await recenterChart(page);
    await body<VisualGrid>(siblingResponse);
    const afterSibling = await assertPinned(nextResponse(page, 'visualization', () => true, 32), 4);
    expect(afterSibling.price_min).toBe(panned.price_min);
    const repeated = await assertPinned(nextResponse(page, 'visualization', () => true, 32), 4);
    expect(repeated.price_min).toBe(panned.price_min);
  });

  test('unobserved reset geometry is retried until native depth can fit the viewport', async ({ page }) => {
    const { frame } = await openDemo(page);
    const resetResponse = nextResponse(page, 'replay', request => request.action === 'reset');
    const emptyResponse = nextResponse(page, 'visualization', request => request.generation !== frame.generation);
    await page.getByTestId('replay-reset').click();
    const reset = await body<Frame>(resetResponse);
    const empty = await body<VisualGrid>(emptyResponse);
    expect(reset.book).toBeNull();
    expect(reset.analytics).toBeNull();
    expect(empty.columns.some(column => column.eligible)).toBe(false);
    expect(empty.trades).toEqual([]);
    expect(empty.footprints).toEqual([]);

    const retry = await body<VisualGrid>(nextResponse(page, 'visualization', request => request.generation === reset.generation));
    expect(retry.columns.some(column => column.eligible)).toBe(false);
    expect(retry.trades).toEqual([]);

    const fittedResponse = page.waitForResponse(async response => {
      if (!response.url().endsWith('/api/v1/visualization') || response.request().method() !== 'POST' || !response.ok()) return false;
      const request = response.request().postDataJSON() as Record<string, unknown>;
      if (request.rows !== 128 || request.generation !== reset.generation) return false;
      const view = await response.json() as VisualGrid;
      return view.columns.some(column => column.eligible);
    });
    await replay(page, 'play');
    const fitted = await fittedResponse;
    const view = await body<VisualGrid>(Promise.resolve(fitted));
    expect(view.price_min).not.toBe(empty.price_min);
    await replay(page, 'pause');
    const pinned = await body<VisualGrid>(nextResponse(page, 'visualization', request => request.generation === reset.generation));
    expect(pinned.price_min).toBe(view.price_min);
    expect(pinned.price_step).toBe(view.price_step);
  });
});
