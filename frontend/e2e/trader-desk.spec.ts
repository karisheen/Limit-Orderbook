import { expect, test as base, type Page } from '@playwright/test';
import type { Catalog, Frame } from '../src/api';
import type { CandleHistory, PriceCandle } from '../src/candle-model';
import type { ContextResponse } from '../src/workflow-api';
import { frameNow, test as controlledTest } from './pr10-controlled';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';

base.use({ trace: 'off', screenshot: 'off', video: 'off' });

// Real offline production handlers and admitted synthetic input only. No response
// replacement, provider access, injected application state or seeded storage.
type Desk = { frame: Frame; catalog: Catalog; mutations: string[]; owners: Set<string> };
const priceChart = (page: Page) => page.getByTestId('price-chart');
const plotFor = (page: Page) => priceChart(page).getByRole('group', { name: 'Price action chart', exact: true });
const deltaReadout = (page: Page) => priceChart(page).getByLabel('Trade delta at the inspected time', { exact: true });

const test = base.extend<{ desk: Desk }>({
  desk: async ({ page, request }, use) => {
    const owners = new Set<string>(), mutations: string[] = [], errors: unknown[] = [];
    const creations: Promise<void>[] = [];
    page.on('request', input => {
      const path = new URL(input.url()).pathname;
      if (input.method() === 'POST'
        && /^\/api\/v1\/(sessions|subscriptions|comparisons|replay|recordings(?:\/.*)?|paper\/.*)$/.test(path)) mutations.push(path);
      if (input.method() === 'POST' && new URL(input.url()).pathname === '/api/v1/sessions') {
        creations.push((async () => {
          const reply = await input.response();
          expect(reply?.status()).toBe(201);
          owners.add(((await reply!.json()) as Frame).session_id);
        })().catch(error => { errors.push(error); }));
      }
    });
    page.on('pageerror', error => errors.push(error));
    try {
      const catalog = await readFixtureCatalog(request);
      const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
      expect(source, 'Trusted harness must supply its real offline synthetic demo').toBeDefined();
      expect(source!.synthetic).toBe(true);
      await page.goto(`/?source=${encodeURIComponent(source!.id)}`);
      await expect(page.locator('.status')).toHaveText('Transport: Connected');
      await page.getByRole('tablist', { name: 'Chart workspace', exact: true })
        .getByRole('tab', { name: 'Price action', exact: true }).click();
      await page.getByLabel('Seek delivery', { exact: true }).fill('5000');
      const seek = page.waitForResponse(reply => reply.url().endsWith('/api/v1/replay')
        && reply.request().postDataJSON().action === 'seek');
      await page.getByRole('button', { name: 'Seek', exact: true }).click();
      const reply = await seek;
      expect(reply.ok()).toBe(true);
      const frame = await reply.json() as Frame;
      expect(frame.source).toMatchObject({ id: source!.id, mode: 'demo', synthetic: true });
      expect(frame.status).toBe('paused');
      expect(frame.replay?.cursor.delivery_index).toBe('5000');
      await plotFor(page).scrollIntoViewIfNeeded();
      await expect(priceChart(page)).toHaveAttribute('data-presented-generation', frame.generation);
      await Promise.all(creations);
      expect(owners.has(frame.session_id)).toBe(true);
      await use({ frame, catalog, mutations, owners });
    } finally {
      await page.close();
      await Promise.all(creations);
      try {
        // Require document retirement before emergency cleanup can hide a leak.
        await expect.poll(async () => {
          const reply = await request.get('/api/v1/sessions', fixtureHttp);
          expect(reply.ok()).toBe(true);
          const active = await reply.json() as { sessions: { id: string }[] };
          return active.sessions.filter(owner => owners.has(owner.id));
        }, { message: 'The closed desk releases its own native sessions' }).toEqual([]);
      } finally {
        for (const id of owners) {
          const reply = await request.delete(`/api/v1/sessions/${id}`, fixtureHttp);
          expect(reply.ok() || reply.status() === 404).toBe(true);
        }
      }
      expect(errors).toEqual([]);
    }
  },
});

async function unchanged(page: Page, desk: Desk, before: { mutations: string[]; owners: string[] }) {
  const reply = await page.request.get(`/api/v1/sessions/${desk.frame.session_id}`, fixtureHttp);
  expect(reply.ok()).toBe(true);
  const current = await reply.json() as Frame;
  expect(current).toMatchObject({ session_id: desk.frame.session_id, generation: desk.frame.generation,
    source: desk.frame.source, selection: desk.frame.selection, status: 'paused' });
  expect(current.replay).toEqual(desk.frame.replay);
  expect(current.book?.asof).toEqual(desk.frame.book?.asof);
  expect(desk.mutations).toEqual(before.mutations);
  expect([...desk.owners]).toEqual(before.owners);
}

function exactFlow(bar: PriceCandle) {
  const flow = bar.flow;
  expect(flow, 'Actual admitted session bars carry attributed native evidence').toBeDefined();
  const values = [bar.volume, flow!.buy_base, flow!.sell_base, flow!.unknown_base, flow!.delta_base ?? '0'];
  const places = Math.max(...values.map(value => value.split('.')[1]?.length ?? 0));
  const integer = (value: string) => {
    const [whole, fraction = ''] = value.split('.');
    return BigInt(`${whole}${fraction.padEnd(places, '0')}`);
  };
  expect(integer(flow!.buy_base) + integer(flow!.sell_base) + integer(flow!.unknown_base)).toBe(integer(bar.volume));
  if (integer(flow!.unknown_base) === 0n) {
    expect(flow!.delta_base).not.toBeNull();
    expect(integer(flow!.delta_base!)).toBe(integer(flow!.buy_base) - integer(flow!.sell_base));
  } else expect(flow!.delta_base).toBeNull();
}

async function exactCandle(page: Page, history: CandleHistory, bar: PriceCandle, baseTicker: string) {
  const chart = priceChart(page);
  await expect(chart).toHaveAttribute('data-inspected-start-ns', bar.start_ns);
  const time = chart.locator('.price-chart__bar-time');
  await expect(time).toHaveAttribute('title', `Exact bucket [${bar.start_ns}, ${bar.end_ns}) ns`);
  await expect(time).toHaveText(`${new Date(Number(BigInt(bar.start_ns) / 1_000_000n)).toISOString().slice(0, 19).replace('T', ' ')} UTC`);
  for (const field of ['open', 'high', 'low', 'close'] as const) {
    await expect(chart.locator(`.price-chart__value--${field} dd`)).toHaveAttribute('title', bar[field]);
  }
  const unit = history.volume_unit === 'base' ? baseTicker : history.volume_unit;
  await expect(chart.locator('.price-chart__volume dd')).toHaveAttribute('title', `${bar.volume} ${unit}`);
}

async function exactDelta(page: Page, bar: PriceCandle, ticker: string) {
  const readout = deltaReadout(page), flow = bar.flow!;
  const value = (label: string) => readout.getByText(label, { exact: true }).locator('..').locator('dd');
  const signed = flow.delta_base === null ? '—'
    : !/^[+-]/.test(flow.delta_base) && /[1-9]/.test(flow.delta_base) ? `+${flow.delta_base}` : flow.delta_base;
  await expect(value('Trade delta')).toHaveText(`${signed} ${ticker}`);
  for (const [label, native] of [['Buy', flow.buy_base], ['Sell', flow.sell_base], ['Unknown', flow.unknown_base]]) {
    await expect(value(label!)).toHaveText(`${native} ${ticker}`);
  }
  await expect(readout).toContainText(flow.delta_base === null
    ? 'Unknown-side mass · delta unavailable' : 'Buy − sell · observed buckets only');
  await expect(readout).toContainText('Partial retained trades · not the full tape');
}

test('receive-time price, volume and trade delta inspect the same admitted bars without seeking replay', async ({ page, desk }) => {
  const chart = priceChart(page), plot = plotFor(page);
  const interval = page.getByRole('combobox', { name: 'All candle intervals', exact: true });
  await interval.selectOption('1h');
  await expect(chart).toHaveAttribute('data-presented-interval', '1h');
  const response = page.waitForResponse(reply => reply.url().endsWith('/api/v1/candles') && reply.ok()
    && reply.request().postDataJSON().interval === '1m'
    && reply.request().postDataJSON().generation === desk.frame.generation);
  await interval.selectOption('1m');
  const reply = await response;
  const history = await reply.json() as CandleHistory;
  expect(history).toMatchObject({ session_id: desk.frame.session_id, generation: desk.frame.generation,
    instrument_id: desk.frame.selection.instrument_id, instrument_ids: reply.request().postDataJSON().instrument_ids,
    source: 'session_trades', time_basis: 'receive_utc', interval: '1m', status: 'ready' });
  expect(history.highwater).toBeDefined();
  expect(BigInt(history.highwater!)).toBeLessThanOrEqual(BigInt(desk.frame.replay!.cursor.delivery_index));
  expect(history.candles.length).toBeGreaterThanOrEqual(2);
  history.candles.forEach(exactFlow);
  const instrument = desk.catalog.instruments.find(item => item.instrument_id === history.instrument_id)!;
  expect(instrument).toBeDefined();
  const positioning = chart.getByRole('button', { name: 'OI & funding', exact: true });
  if (await positioning.getAttribute('aria-pressed') === 'true') await positioning.click();
  await expect(plot).toHaveAttribute('data-positioning-pane-count', '0');
  const before = { mutations: [...desk.mutations], owners: [...desk.owners] };
  const toggle = chart.getByRole('button', { name: 'Trade delta', exact: true });
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await expect(plot).toHaveAttribute('data-delta-pane-count', '1');
  await expect(plot).toHaveAttribute('data-chart-pane-count', '3');
  await page.mouse.move(0, 0);
  await plot.press('End');
  await exactCandle(page, history, history.candles.at(-1)!, instrument.base.ticker);
  await exactDelta(page, history.candles.at(-1)!, instrument.base.ticker);
  // Traverse only real admitted buckets, including any unknown-side bars. A
  // naturally missing interval must be skipped, not synthesized or zero-filled.
  for (let index = history.candles.length - 2; index >= 0; index--) {
    await plot.press('ArrowLeft');
    await exactCandle(page, history, history.candles[index]!, instrument.base.ticker);
    await exactDelta(page, history.candles[index]!, instrument.base.ticker);
    await expect(chart.locator('.price-chart__legend')).toHaveAttribute('aria-live', 'polite');
    await expect(deltaReadout(page)).toHaveAttribute('aria-live', 'polite');
    await expect(plot).toBeFocused();
  }
  await plot.press('ArrowRight');
  const selected = history.candles[1]!;
  await exactCandle(page, history, selected, instrument.base.ticker);
  await exactDelta(page, selected, instrument.base.ticker);
  await toggle.click();
  await expect(plot).toHaveAttribute('data-delta-pane-count', '0');
  await expect(deltaReadout(page)).toHaveCount(0);
  await exactCandle(page, history, selected, instrument.base.ticker);
  await toggle.click();
  await exactDelta(page, selected, instrument.base.ticker);
  // A price inspector must still expose real study panes and the UTC axis
  // while comparing references, not just a nonzero off-screen plot box.
  await page.getByRole('button', { name: 'Compare markets', exact: true }).click();
  await expect(page.locator('#workflow-panel-context')).toBeVisible();
  for (const [width, height] of [[1440, 900], [1280, 800]] as const) {
    await page.setViewportSize({ width, height });
    await expect.poll(() => plot.evaluate(node => {
      const bounds = node.getBoundingClientRect();
      const rows = node.querySelectorAll('table tr');
      const axis = rows[rows.length - 1]?.getBoundingClientRect();
      if (!axis || axis.height < 20 || bounds.height < 110) return false;
      const x = bounds.left + bounds.width / 2;
      return [bounds.top + 2, axis.bottom - 2].every(y => node.contains(document.elementFromPoint(x, y)));
    })).toBe(true);
    await exactCandle(page, history, selected, instrument.base.ticker);
    await exactDelta(page, selected, instrument.base.ticker);
  }
  await unchanged(page, desk, before);
});

test('narrow Browse markets inspects and pins passively; Compare markets preserves native references and withholds missing FX', async ({ page, desk }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const before = { mutations: [...desk.mutations], owners: [...desk.owners] };
  const browse = page.getByRole('button', { name: 'Browse markets', exact: true });
  await browse.click();
  const directory = page.locator('#desk-markets-panel');
  await expect(directory).toBeVisible();
  const candidate = desk.catalog.instruments.find(item => item.instrument_id !== desk.frame.selection.instrument_id
    && item.venue === 'kraken' && item.base.ticker === 'ETH')!;
  expect(candidate).toBeDefined();
  await directory.getByRole('searchbox', { name: 'Search instruments', exact: true }).fill(candidate.instrument_id);
  const row = directory.locator('.market-directory-row').filter({ has: page.locator(`button[data-instrument-id="${candidate.instrument_id}"]`) });
  await row.locator('.market-row-inspection > summary').click();
  const metadata = row.locator('.market-inspection-body');
  for (const [label, value] of [['Exact product', candidate.instrument_id], ['Quote asset', candidate.quote.asset_id],
    ['Settlement asset', candidate.settlement?.asset_id ?? 'Not declared'], ['Tick / lot', `${candidate.tick_size ?? 'Unknown'} / ${candidate.lot_size ?? 'Unknown'}`]]) {
    await expect(metadata.getByText(label!, { exact: true }).locator('+ dd')).toHaveText(value!);
  }
  await row.getByRole('button', { name: `Pin ${candidate.instrument_id}`, exact: true }).click();
  await expect(row.getByRole('button', { name: `Unpin ${candidate.instrument_id}`, exact: true })).toHaveAttribute('aria-pressed', 'true');
  await unchanged(page, desk, before);
  await page.keyboard.press('Escape');
  await expect(directory).not.toBeVisible();
  await expect(browse).toBeFocused();
  await browse.press('Enter');
  await directory.getByRole('button', { name: 'Pinned markets', exact: true }).click();
  await expect(row.getByRole('button', { name: `Unpin ${candidate.instrument_id}`, exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(browse).toBeFocused();

  const contextReply = page.waitForResponse(reply => reply.url().endsWith('/api/v1/context') && reply.ok()
    && reply.request().postDataJSON().session_id === desk.frame.session_id
    && reply.request().postDataJSON().generation === desk.frame.generation);
  await page.getByRole('button', { name: 'Compare markets', exact: true }).click();
  const context = await (await contextReply).json() as ContextResponse;
  expect(context).toMatchObject({ session_id: desk.frame.session_id, generation: desk.frame.generation,
    delivery_index: desk.frame.replay!.cursor.delivery_index, snapshot: { instrument_id: desk.frame.selection.instrument_id } });
  const panel = page.locator('#workflow-panel-context');
  await expect(panel).toBeVisible();
  await expect(panel.locator('.context-scope')).toContainText(/synthetic/i);
  expect(context.snapshot.watchlist.some(item => item.value !== null)).toBe(true);
  expect(context.snapshot.contexts.some(item => item.value?.mark !== null && item.value?.mark !== undefined)).toBe(true);
  for (const item of context.snapshot.watchlist) {
    const row = panel.locator(`tr[data-context-kind="reference"][data-stream-id="${item.stream_id}"][data-instrument-id="${item.instrument.instrument_id}"]`);
    await expect(row.locator('[data-reference-value="mid"]')).toHaveText(item.value?.price ?? 'Not supplied');
    await expect(row).toHaveAttribute('data-eligible', String(item.eligibility.eligible));
    await expect(row.locator('td').nth(2)).toContainText(`Quote: ${item.instrument.quote.asset_id}`);
    if (item.asof) await expect(row).toContainText(`Clock ${item.asof.clock_id} · received ${item.asof.receive_mono_ns} ns`);
  }
  for (const item of context.snapshot.contexts) {
    const row = panel.locator(`tr[data-context-kind="asset"][data-stream-id="${item.stream_id}"][data-instrument-id="${item.instrument.instrument_id}"]`);
    await expect(row.locator('[data-reference-value="mark"]')).toHaveText(item.value?.mark ?? 'Not supplied');
    await expect(row.locator('[data-reference-value="oracle"]')).toHaveText(item.value?.oracle ?? 'Not supplied');
    await expect(row).toHaveAttribute('data-eligible', String(item.eligibility.eligible));
    await expect(row).toContainText(`Settlement: ${item.instrument.settlement?.asset_id ?? 'not specified'}`);
    if (item.asof) await expect(row).toContainText(`Clock ${item.asof.clock_id} · received ${item.asof.receive_mono_ns} ns`);
  }
  const comparisonRows = panel.locator('.context-comparison-table tr[data-reference-kind]');
  await expect(comparisonRows).toHaveCount(context.snapshot.basis.length);
  for (const [index, item] of context.snapshot.basis.entries()) {
    const row = comparisonRows.nth(index);
    await expect(row).toHaveAttribute('data-spot-instrument-id', item.spot_instrument_id);
    await expect(row).toHaveAttribute('data-perpetual-instrument-id', item.perpetual_instrument_id);
    await expect(row).toHaveAttribute('data-reference-kind', item.reference_kind);
    await expect(row.locator('[data-reference-value="spot-mid"]')).toHaveText(item.spot_mid ?? 'Not supplied');
    await expect(row.locator('[data-reference-value="perpetual"]')).toHaveText(item.perpetual_reference ?? 'Not supplied');
    const eligible = item.reasons.length === 0 && item.proceeds_basis_bps !== null && item.funding_basis_bps !== null;
    await expect(row.locator('td').last()).toContainText(eligible ? 'Eligible reference basis' : 'Basis withheld');
    if (eligible) {
      await expect(row.locator('td').last()).toContainText(`Proceeds ${item.proceeds_basis_bps} bps`);
      await expect(row.locator('td').last()).toContainText(`Funding ${item.funding_basis_bps} bps`);
      await expect(row.locator('td').last()).not.toHaveAttribute('aria-describedby');
    } else {
      const association = await row.locator('td').last().getAttribute('aria-describedby');
      expect(association).toBeTruthy();
      await expect(row.locator('..').locator('.context-pair-reason')).toHaveAttribute('id', association!);
    }
  }
  const missingIndex = context.snapshot.basis.findIndex(item => item.reasons.some(reason => reason.startsWith('missing_fx:'))
    && item.spot_mid !== null && item.perpetual_reference !== null);
  expect(missingIndex, 'Offline native USD/USDT pair has observations but no admitted FX conversion').toBeGreaterThanOrEqual(0);
  const basis = context.snapshot.basis[missingIndex]!;
  expect(basis.quote_asset_id).not.toBe(basis.perpetual_quote_asset_id);
  expect([basis.proceeds_in_spot_quote, basis.funding_cost_in_spot_quote, basis.proceeds_basis_bps, basis.funding_basis_bps]).toEqual([null, null, null, null]);
  const pair = panel.locator(`.context-comparison-table tr[data-spot-instrument-id="${basis.spot_instrument_id}"][data-perpetual-instrument-id="${basis.perpetual_instrument_id}"][data-reference-kind="${basis.reference_kind}"]`);
  await expect(pair.locator('[data-reference-value="spot-mid"]')).toHaveText(basis.spot_mid!);
  await expect(pair.locator('[data-reference-value="perpetual"]')).toHaveText(basis.perpetual_reference!);
  await expect(pair).toContainText('Basis withheld');
  const reasonId = await pair.locator('td').last().getAttribute('aria-describedby');
  expect(reasonId).toBeTruthy();
  const reason = panel.locator(`#${reasonId}`);
  await expect(reason).toBeVisible();
  await expect(reason).toContainText('Costed FX unavailable; USD, USDT and USDC are not interchangeable.');
  const pairGroup = pair.locator('..');
  await expect(pairGroup.locator('.context-pair-reason')).toHaveAttribute('id', reasonId!);
  await pairGroup.getByText('Pair provenance & native basis inputs', { exact: true }).click();
  const pairEvidence = pairGroup.locator('.context-pair-evidence pre');
  await expect(pairEvidence).toBeVisible();
  const inspectedPair = JSON.parse((await pairEvidence.textContent())!);
  expect(inspectedPair.rows).toContainEqual(basis);
  for (const item of inspectedPair.rows as ContextResponse['snapshot']['basis']) {
    expect(item.reasons).toEqual(basis.reasons);
    expect(item.spot_instrument_id).toBe(basis.spot_instrument_id);
    expect(item.perpetual_instrument_id).toBe(basis.perpetual_instrument_id);
    expect(item.quote_asset_id).toBe(basis.quote_asset_id);
    expect(item.perpetual_quote_asset_id).toBe(basis.perpetual_quote_asset_id);
    expect(item.cost_scope).toBe(basis.cost_scope);
    expect(item.spot_mid === null).toBe(basis.spot_mid === null);
    expect(item.perpetual_reference === null).toBe(basis.perpetual_reference === null);
    expect(item.proceeds_basis_bps === null).toBe(basis.proceeds_basis_bps === null);
    expect(item.funding_basis_bps === null).toBe(basis.funding_basis_bps === null);
  }
  await pairGroup.getByText('Pair provenance & native basis inputs', { exact: true }).click();
  await panel.locator('.context-full-details > summary').click();
  const native = panel.getByRole('region', { name: 'Non-executable reference basis', exact: true }).locator('tbody tr').nth(missingIndex);
  await native.getByText('Reference clocks, quote compatibility and cost scope', { exact: true }).click();
  expect(JSON.parse((await native.locator('pre').textContent())!)).toEqual(basis);
  await unchanged(page, desk, before);
});

controlledTest('authored exchange-time OHLCV never exposes receive-time trade delta', async ({ station, controlled }) => {
  const { page } = station;
  expect(station.frame.source.synthetic).toBe(true);
  const chart = priceChart(page), plot = plotFor(page);
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true })
    .getByRole('tab', { name: 'Price action', exact: true }).click();
  await plot.scrollIntoViewIfNeeded();
  await chart.getByRole('button', { name: 'Session trades', exact: true }).click();
  await expect(chart).toHaveAttribute('data-source', 'session_trades');
  await chart.getByRole('button', { name: 'Trade delta', exact: true }).click();
  const response = page.waitForResponse(reply => reply.url().endsWith('/api/v1/candles') && reply.ok()
    && reply.request().postDataJSON().source === 'venue_ohlcv');
  const before = [...station.mutations];
  await chart.getByRole('button', { name: 'Venue history', exact: true }).click();
  const history = await (await response).json() as CandleHistory;
  expect(history).toMatchObject({ source: 'venue_ohlcv', time_basis: 'exchange_utc', session_id: station.frame.session_id,
    generation: station.frame.generation, instrument_id: station.frame.selection.instrument_id });
  expect(history.candles.length).toBeGreaterThan(0);
  for (const bar of history.candles) expect(Object.hasOwn(bar, 'flow')).toBe(false);
  await expect(chart).toHaveAttribute('data-presented-source', 'venue_ohlcv');
  await expect(chart.getByRole('button', { name: 'Trade delta', exact: true })).toBeDisabled();
  await expect(chart.getByRole('button', { name: 'Trade delta', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await expect(plot).toHaveAttribute('data-delta-pane-count', '0');
  await expect(deltaReadout(page)).toHaveCount(0);
  await page.mouse.move(0, 0);
  await plot.press('End');
  await exactCandle(page, history, history.candles.at(-1)!, 'BTC');
  const current = await frameNow(controlled, station.frame.session_id);
  expect(current).toMatchObject({ session_id: station.frame.session_id, generation: station.frame.generation,
    selection: station.frame.selection, source: station.frame.source });
  expect(current.replay).toBeNull();
  expect(station.mutations).toEqual(before);
  expect([...station.owners]).toEqual([station.frame.session_id]);

  // The injected controlled directory cannot discover providers. Reopening must
  // still read fresh local status, never turn browsing into an explicit POST.
  const discoveryMethods: string[] = [];
  page.on('request', input => {
    if (new URL(input.url()).pathname === '/api/v1/discovery') discoveryMethods.push(input.method());
  });
  const browse = page.getByRole('button', { name: 'Browse markets', exact: true });
  const directory = page.locator('#desk-markets-panel');
  const discovery = directory.getByRole('region', { name: 'Official venue discovery', exact: true });
  const nextStatus = () => page.waitForResponse(reply => new URL(reply.url()).pathname === '/api/v1/discovery'
    && reply.request().method() === 'GET');
  await browse.click();
  expect(discoveryMethods).toEqual([]);
  const firstStatus = nextStatus();
  await directory.getByRole('button', { name: 'Discover all', exact: true }).click();
  expect((await firstStatus).ok()).toBe(true);
  await expect(discovery).toContainText('Provider discovery is disabled for this offline or externally supplied directory.');
  await discovery.getByRole('combobox', { name: 'Venue to discover', exact: true }).selectOption('kraken');
  await expect(discovery.getByRole('button', { name: 'Discover this venue', exact: true })).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(directory).not.toBeVisible();
  await expect(browse).toBeFocused();
  expect(discoveryMethods).toEqual(['GET']);
  const reopenedStatus = nextStatus();
  await browse.press('Enter');
  expect((await reopenedStatus).ok()).toBe(true);
  await expect(discovery.getByRole('combobox', { name: 'Venue to discover', exact: true })).toHaveValue('kraken');
  await expect(discovery.getByRole('button', { name: 'Discover this venue', exact: true })).toBeDisabled();
  await directory.getByRole('button', { name: 'Pinned markets', exact: true }).click();
  await expect(discovery).not.toBeVisible();
  expect(discoveryMethods).toEqual(['GET', 'GET']);
  const switchedStatus = nextStatus();
  await directory.getByRole('button', { name: 'Discover all', exact: true }).click();
  expect((await switchedStatus).ok()).toBe(true);
  await expect(discovery.getByRole('button', { name: 'Discover this venue', exact: true })).toBeDisabled();
  expect(discoveryMethods).toEqual(['GET', 'GET', 'GET']);
  expect(station.mutations).toEqual(before);
  expect([...station.owners]).toEqual([station.frame.session_id]);
});
