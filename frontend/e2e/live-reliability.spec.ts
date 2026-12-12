import { expect, type Page } from '@playwright/test';
import type { Catalog, Frame } from '../src/api';
import type { CandleHistory } from '../src/candle-model';
import type { RecordingMutationResponse, RecordingsResponse } from '../src/workflow-api';
import { distribution, frameNow, primary, test, type Controlled, type Station } from './pr10-controlled';

test.use({ trace: 'off', screenshot: 'off', video: 'off' });

const peer = 'kraken:spot-v2:spot:ETH/USD';
type Probe = {
  expected: { instrument: string; generation: string | null; session: string | null };
  cycle: number; event: string;
  flashes: string[]; paints: Record<string, number>;
  paintCycles: Record<string, number>; maxRafGapMs: number;
  watchStaleBook?: boolean; firstStaleBookAgeMs?: number;
  readiness: { frame: string; session: string; generation: string; eligible: boolean; epoch: string | null; integrity: string | null }[];
};
type ProbeWindow = Window & { __pr10Probe: Probe };

// Passive DOM observation only. Actual presentation receipts identify the DTO
// painted, never the requested market. One sample per painted native view ID.
function observePresentation() {
  const target = window as ProbeWindow;
  const saved = JSON.parse(localStorage.getItem('limit-orderbook.workspace.v1') ?? '{}') as { instrument?: string };
  const probe: Probe = { expected: { instrument: saved.instrument || 'kraken:spot-v2:spot:BTC/USD', generation: null, session: null },
    cycle: Number(sessionStorage.getItem('__pr10Cycle') ?? 0), event: 'document-start', flashes: [], paints: {}, paintCycles: {}, maxRafGapMs: 0, readiness: [] };
  target.__pr10Probe = probe;
  let lastDiagnostics = '';
  let previousRafTimestamp: number | undefined;
  const observe = (timestamp: number) => {
    if (previousRafTimestamp !== undefined) probe.maxRafGapMs = Math.max(probe.maxRafGapMs, timestamp - previousRafTimestamp);
    previousRafTimestamp = timestamp;
    for (const node of document.querySelectorAll<HTMLElement>('[data-presented-instrument]')) {
      if (!node.getClientRects().length) continue;
      const id = node.dataset.presentedInstrument, generation = node.dataset.presentedGeneration;
      const session = node.dataset.presentedSession ?? node.closest<HTMLElement>('[data-native-session]')?.dataset.nativeSession;
      if (id && (id !== probe.expected.instrument || probe.expected.generation !== null && generation !== probe.expected.generation ||
        probe.expected.session !== null && session !== probe.expected.session)) {
        const mismatch = JSON.stringify({ surface: node.dataset.testid, actual: { instrument: id, generation, session },
          expected: probe.expected, cycle: probe.cycle, event: probe.event,
          view: node.dataset.drawnViewId ?? null, source: node.dataset.presentedSourceIdentity ?? null });
        if (!probe.flashes.includes(mismatch)) probe.flashes.push(mismatch);
      }
    }
    if (probe.watchStaleBook && probe.firstStaleBookAgeMs === undefined) {
      const lane = document.querySelector<HTMLElement>(`[data-readiness-instrument-id="${probe.expected.instrument}"] [data-readiness-channel="book"]`);
      const age = lane?.dataset.observationAgeNs;
      if (lane?.dataset.state === 'stale' && lane.dataset.eligible === 'false' && age) probe.firstStaleBookAgeMs = Number(age) / 1e6;
    }
    for (const node of document.querySelectorAll<HTMLElement>('[data-testid="market-charts"]')) {
      const id = node.dataset.paintedViewId, elapsed = node.dataset.receiveToPaintMs;
      if (!id || id !== node.dataset.drawnViewId || elapsed === undefined) continue;
      const elapsedMs = Number(elapsed);
      if (!Number.isFinite(elapsedMs)) continue;
      const key = `${node.closest('[data-pane]')?.getAttribute('data-pane')}:${id}`;
      if (probe.paints[key] === undefined && node.getClientRects().length) {
        probe.paints[key] = elapsedMs;
        probe.paintCycles[key] = probe.cycle;
      }
    }
    const disclosure = [...document.querySelectorAll<HTMLDetailsElement>('.diagnostics details')]
      .find(node => node.querySelector(':scope > summary')?.textContent === 'All terminal incidents and exact causes');
    const diagnostics = disclosure?.querySelector('pre')?.textContent;
    if (diagnostics && diagnostics !== lastDiagnostics) {
      lastDiagnostics = diagnostics;
      const raw = JSON.parse(diagnostics) as { frameId: string; sessionId: string; generation: string;
        selection: Frame['selection'] | null; selectedBook: { connectionEpoch: string; quality: { integrity: string } } | null };
      const lane = raw.selection?.instrument_id && raw.frameId
        ? document.querySelector<HTMLElement>(`[data-readiness-instrument-id="${raw.selection.instrument_id}"] [data-readiness-channel="book"]`) : null;
      if (lane) probe.readiness.push({ frame: raw.frameId, session: raw.sessionId, generation: raw.generation,
        eligible: lane.dataset.eligible === 'true', epoch: raw.selectedBook?.connectionEpoch ?? null,
        integrity: raw.selectedBook?.quality.integrity ?? null });
    }
    requestAnimationFrame(observe);
  };
  requestAnimationFrame(observe);
}
async function directory(page: Page, id: string, view: 'Pinned markets' | 'Discover all' = 'Discover all') {
  const summary = page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ });
  if (await summary.locator('..').getAttribute('open') === null) await summary.click();
  await page.getByRole('button', { name: view, exact: true }).click();
  await page.getByLabel('Search instruments', { exact: true }).fill(id);
  return page.locator(`button[data-instrument-id="${id}"]`);
}
async function select(station: Station, id: string) {
  const { page } = station;
  const choice = await directory(page, id);
  await expect(choice).toBeEnabled();
  await choice.evaluate((node, instrument) => node.addEventListener('click', () => {
    const probe = (window as ProbeWindow).__pr10Probe;
    probe.expected = { ...probe.expected, instrument, generation: null };
    probe.event = 'selection-intent-before-response';
  }, { once: true }), id);
  const selected = page.waitForResponse(response => response.url().endsWith('/api/v1/subscriptions') && response.request().method() === 'POST');
  await choice.click();
  const response = await selected;
  if (!response.ok()) throw new Error(`Selection refused (${response.status()}): ${await response.text()}`);
  const frame = await response.json() as Frame;
  expect(frame.source.id).toBe('live');
  expect(frame.selection.instrument_id).toBe(id);
  await page.evaluate(expected => {
    const probe = (window as ProbeWindow).__pr10Probe;
    probe.expected = expected;
    probe.event = 'selection-response';
  }, { instrument: id, generation: frame.generation, session: frame.session_id });
  return frame;
}
async function ready(controlled: Controlled, page: Page, owner: string, id = primary) {
  await expect.poll(async () => {
    const frame = await frameNow(controlled, owner);
    const row = frame.market_readiness?.find(item => item.instrument_id === id);
    return { id: frame.selection.instrument_id, book: row?.book.eligible, trades: row?.trades.eligible };
  }, { timeout: 10000, message: 'Native CRC-valid book and genuine non-history print qualify independently' })
    .toEqual({ id, book: true, trades: true });
  const lane = page.locator(`[data-readiness-instrument-id="${id}"]`).first();
  await expect(lane.locator('[data-readiness-channel="book"]')).toHaveAttribute('data-eligible', 'true');
  await expect(lane.locator('[data-readiness-channel="trades"]')).toHaveAttribute('data-eligible', 'true');
  const frame = await frameNow(controlled, owner);
  expect(frame.book?.instrument_id).toBe(id);
  expect(frame.book!.quality.integrity).toBe('valid');
  expect(frame.book!.quality.source_mode).toBe('ws_delta');
  expect(frame.book!.bids.length).toBeGreaterThan(0);
  expect(frame.book!.asks.length).toBeGreaterThan(0);
  expect(frame.analytics!.tape.some(item => !item.trade.is_subscription_history)).toBe(true);
  return frame;
}

async function paintLiquidity(station: Station, frame: Frame, width: number) {
  const { page } = station;
  await page.getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
  if (width === 390) await page.getByRole('tablist', { name: 'Market panes', exact: true }).getByRole('tab', { name: 'Liquidity', exact: true }).click();
  const pane = page.getByTestId('chart-pane-heatmap');
  const chart = pane.getByTestId('market-charts');
  const plot = pane.getByRole('group', { name: 'Resting liquidity interactive plot', exact: true });
  await plot.scrollIntoViewIfNeeded();
  await expect(plot).toBeInViewport();
  await expect(chart).toHaveAttribute('data-presented-instrument', frame.selection.instrument_id!);
  await expect(chart).toHaveAttribute('data-presented-generation', frame.generation);
  // A fresh selection can paint its empty bootstrapping grid before the first
  // resting sample. Require the same successful paint and its native receipt.
  await expect.poll(async () => {
    const viewId = await chart.evaluate(node => {
      const { paintedViewId, drawnViewId } = (node as HTMLElement).dataset;
      return paintedViewId && paintedViewId === drawnViewId ? paintedViewId : null;
    });
    const receipt = viewId && station.visualizations.get(viewId);
    return !!receipt && receipt.session === frame.session_id && receipt.data.instrument_id === frame.selection.instrument_id
      && receipt.data.generation === frame.generation && receipt.data.columns.some(column => column.eligible);
  }, { message: 'The visible new-source liquidity plot paints an eligible native resting observation' }).toBe(true);
}

type DiagnosticFrame = {
  sessionId: string; generation: string; frameId: string;
  marketReadiness: Frame['market_readiness']; ingestion: Frame['telemetry']['ingestion'];
  selectedBook: { connectionEpoch: string; quality: NonNullable<Frame['book']>['quality'] } | null;
};
const bookLane = (frame: Frame) => frame.market_readiness?.find(row => row.instrument_id === primary)?.book;
const faultCause = { checksum: /checksum/, disconnect: /ws_closed/, drop: /required_queue_overflow/ };
async function faultRecovery(station: Station, controlled: Controlled, owner: string, kind: keyof typeof faultCause) {
  const { page } = station;
  const book = page.locator(`[data-readiness-instrument-id="${primary}"] [data-readiness-channel="book"]`).first();
  let prior!: Frame;
  await expect.poll(async () => {
    prior = await frameNow(controlled, owner);
    return bookLane(prior)?.eligible === true && prior.book?.quality.integrity === 'valid';
  }, { timeout: 10000, message: `Native eligible pre-${kind} book` }).toBe(true);
  await expect(book).toHaveAttribute('data-eligible', 'true');
  await page.getByRole('button', { name: 'Open System diagnostics', exact: true }).click();
  const raw = page.getByRole('region', { name: 'System', exact: true }).locator('.diagnostics')
    .getByText('All terminal incidents and exact causes', { exact: true }).locator('..').locator('pre');
  const uiFrame = async () => JSON.parse((await raw.textContent())!) as DiagnosticFrame;
  await expect.poll(async () => {
    const ui = await uiFrame();
    return { session: ui.sessionId, generation: ui.generation,
      eligible: ui.marketReadiness?.find(row => row.instrument_id === primary)?.book.eligible, epoch: ui.selectedBook?.connectionEpoch };
  }, { message: `UI confirms the same eligible pre-${kind} native epoch` })
    .toEqual({ session: owner, generation: prior.generation, eligible: true, epoch: prior.book?.connection_epoch });
  const streamStart = station.frames.length;
  const uiStart = await page.evaluate(() => (window as ProbeWindow).__pr10Probe.readiness.length);
  await controlled.fault(kind);
  let lost!: Frame;
  const hasCause = (readiness: Frame['market_readiness'], quality: DiagnosticFrame['selectedBook'], ingestion: Frame['telemetry']['ingestion']) => {
    const lane = readiness?.find(row => row.instrument_id === primary)?.book;
    const feed = ingestion.find(row => row.key.instrument_id === primary && row.key.channel === 'book');
    return lane?.eligible === false && !!feed && BigInt(feed.connection_epoch) >= BigInt(prior.book!.connection_epoch!)
      && [...lane.reasons, ...(quality?.quality.reason_codes ?? []), feed.reason].some(reason => faultCause[kind].test(reason));
  };
  await expect.poll(async () => {
    lost = await frameNow(controlled, owner);
    return BigInt(lost.frame_id) > BigInt(prior.frame_id) && hasCause(lost.market_readiness,
      lost.book ? { connectionEpoch: lost.book.connection_epoch!, quality: lost.book.quality } : null, lost.telemetry.ingestion);
  }, { timeout: 10000, message: `${kind} reaches the native decoder/epoch, not a prior stale UI state` }).toBe(true);
  await expect.poll(async () => {
    const ui = await uiFrame();
    return ui.sessionId === owner && ui.generation === prior.generation && BigInt(ui.frameId) >= BigInt(lost.frame_id)
      && hasCause(ui.marketReadiness, ui.selectedBook, ui.ingestion);
  }, { message: `UI discloses this exact native ${kind} gap before recovery` }).toBe(true);
  await expect(book).toHaveAttribute('data-eligible', 'false');
  await expect.poll(() => page.evaluate(frame => (window as ProbeWindow).__pr10Probe.readiness
    .some(sample => sample.session === frame.session_id && BigInt(sample.frame) >= BigInt(frame.frame_id) && !sample.eligible), lost),
  { message: 'A browser paint opportunity must witness the native gap before recovery' }).toBe(true);
  const beforeRecovery = await frameNow(controlled, owner);
  expect(bookLane(beforeRecovery)?.eligible, 'No healthy native book before explicit bootstrap recovery').toBe(false);
  const started = performance.now();
  await controlled.fault('recover');
  let recovered!: Frame;
  await expect.poll(async () => {
    recovered = await frameNow(controlled, owner);
    return recovered.book?.connection_epoch !== prior.book?.connection_epoch && recovered.book?.quality.integrity === 'valid'
      && bookLane(recovered)?.eligible === true;
  }, { timeout: 30000, message: 'Only a new native bootstrap can restore valid depth' }).toBe(true);
  await expect(book).toHaveAttribute('data-eligible', 'true');
  await expect.poll(async () => {
    const ui = await uiFrame();
    return ui.selectedBook?.connectionEpoch === recovered.book?.connection_epoch && ui.selectedBook?.quality.integrity === 'valid';
  }).toBe(true);
  const stream = station.frames.slice(streamStart).filter(frame => frame.session_id === owner);
  const gap = stream.findIndex(frame => hasCause(frame.market_readiness,
    frame.book ? { connectionEpoch: frame.book.connection_epoch!, quality: frame.book.quality } : null, frame.telemetry.ingestion));
  expect(gap, 'The browser actually receives the native fault').toBeGreaterThanOrEqual(0);
  for (const frame of stream.slice(gap)) {
    if (bookLane(frame)?.eligible) {
      expect(frame.book?.connection_epoch, 'Zero post-gap healthy old-epoch native frames').not.toBe(prior.book?.connection_epoch);
      expect(frame.book?.quality.integrity).toBe('valid');
    }
  }
  const samples = await page.evaluate(start => (window as ProbeWindow).__pr10Probe.readiness.slice(start), uiStart);
  const uiGap = samples.findIndex(sample => sample.session === owner && BigInt(sample.frame) >= BigInt(lost.frame_id) && !sample.eligible);
  expect(uiGap, 'A real browser paint opportunity discloses the gap').toBeGreaterThanOrEqual(0);
  for (const sample of samples.slice(uiGap)) {
    if (sample.eligible) {
      expect(sample.epoch, 'Zero post-gap healthy old-epoch UI samples').not.toBe(prior.book?.connection_epoch);
      expect(sample.integrity).toBe('valid');
    }
  }
  expect(recovered.selection.instrument_id).toBe(primary);
  expect(recovered.generation).toBe(prior.generation);
  if (kind === 'drop') expect(recovered.book?.quality.capture_complete).toBe(false);
  const observations = (controlled.receipts.fault_observations ??= []) as Record<string, unknown>[];
  observations.push({ kind, session: owner, generation: prior.generation, prior_epoch: prior.book?.connection_epoch,
    lost_frame: lost.frame_id, lost_reasons: bookLane(lost)?.reasons, recovered_epoch: recovered.book?.connection_epoch,
    native_frames: stream.slice(gap).map(frame => ({ frame: frame.frame_id, eligible: bookLane(frame)?.eligible,
      epoch: frame.book?.connection_epoch, integrity: frame.book?.quality.integrity })), ui_samples: samples.slice(uiGap) });
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
  return { kind, recovery_ms: performance.now() - started, segment: recovered.book?.segment_id };
}

for (const width of [1440, 390]) {
  test.describe(`PR10 controlled production Chromium ${width}px`, () => {
    test.use({ viewport: { width, height: 1000 } });
    test.setTimeout(240000);

    test('exact pin, independent channels, actual event, gap and optional peer isolation', async ({ station, controlled }) => {
      const { page, mutations } = station;
      await page.addInitScript(observePresentation);
      await page.evaluate(observePresentation);
      const first = await ready(controlled, page, station.frame.session_id);
      // This controlled feed is already synthetic; do not present its cross-clock
      // wall delta as a live latency measurement or infer severity from its size.
      expect(first.source).toMatchObject({ mode: 'live', synthetic: true });
      await expect(page.locator('.statusbar-source')).toHaveText('Synthetic live');
      await expect(page.getByTestId('primary-timing')).toHaveText('Timing · synthetic');
      await expect(page.getByTestId('primary-timing').locator('.tone-warn, .tone-critical')).toHaveCount(0);
      const coverageSummary = page.locator('.display-status > summary');
      await coverageSummary.focus();
      await coverageSummary.press('Enter');
      const coverage = page.locator('.display-status > .display-status-content');
      await expect(coverage).toBeVisible();
      await expect(coverage).toContainText('Primary clock observation · Synthetic live');
      await expect(coverage).toContainText('Synthetic/demo timestamps do not establish live exchange latency');
      await expect(coverage).toContainText('Clock synchronization is unverified even when the delta is zero or positive');
      await expect(coverage).toContainText('Latest retained non-history primary print');
      // Capture the visible drawer once. The latest print keeps advancing, so
      // correlate this immutable presentation with retained native evidence,
      // never with the latest row from a different asynchronous cut.
      const clockSnapshot = await coverage.evaluate(element =>
        Array.from(element.children, child => child.textContent ?? '').join('\n'));
      const clockFrame = await frameNow(controlled, first.session_id);
      expect(clockFrame).toMatchObject({ session_id: first.session_id, generation: first.generation,
        source: { id: first.source.id }, selection: { instrument_id: primary } });
      expect(clockSnapshot).toContain(`ID: ${clockFrame.source.id} · session: ${clockFrame.session_id} · generation: ${clockFrame.generation} · primary: ${primary}`);
      const identity = /Latest retained non-history primary print · stream: ([^\n]+?) · trade: ([^\n]+)/.exec(clockSnapshot);
      expect(identity, 'Visible clock observation identifies its exact native print').not.toBeNull();
      const clockPrint = clockFrame.analytics!.tape.find(item => !item.trade.is_subscription_history &&
        item.stream_id === identity![1] && (item.trade.trade_id ?? item.trade.dedup_key) === identity![2]);
      expect(clockPrint, 'The displayed print remains in the subsequent same-scope native tape').toBeDefined();
      const reference = clockPrint!.asof;
      expect(reference.exchange_event_wall_ns, 'Controlled print has an exchange timestamp').not.toBeNull();
      expect(clockSnapshot).toContain(`Receive wall: ${reference.receive_wall_ns} ns · exchange event wall: ${reference.exchange_event_wall_ns} ns`);
      expect(clockSnapshot).toContain(`Native reference session: ${reference.session_id} · clock: ${reference.clock_id} · receive monotonic: ${reference.receive_mono_ns} ns · ordinal: ${reference.ingest_ordinal} · event: ${reference.event_index}`);
      const signedDeltaMs = Number(BigInt(reference.receive_wall_ns) - BigInt(reference.exchange_event_wall_ns!)) / 1_000_000;
      expect(clockSnapshot).toContain(`Observed wall delta: ${signedDeltaMs} ms`);
      await coverageSummary.press('Escape');
      await expect(coverage).not.toBeVisible();
      await expect(coverageSummary).toBeFocused();
      const initialStatus = await (await controlled.api.get('/__pr10/status')).json();
      expect(initialStatus.physical_key_count).toBe(2);
      expect(initialStatus.socket_count).toBe(2);
      expect(initialStatus.physical_keys.map((key: { instrument_id: string }) => key.instrument_id)).toEqual([primary, primary]);
      const before = [...mutations];
      const exact = await directory(page, primary, 'Pinned markets');
      await expect(exact).toBeVisible();
      await expect(exact).toHaveAttribute('aria-pressed', 'true');
      await page.getByRole('button', { name: `Unpin ${primary}`, exact: true }).click();
      await directory(page, primary);
      await page.getByRole('button', { name: `Pin ${primary}`, exact: true }).click();
      await directory(page, peer);
      await expect(page.locator('.market-directory-row').filter({ has: page.locator(`button[data-instrument-id="${peer}"]`) })).toContainText(/not checked this session/i);
      await directory(page, primary, 'Pinned markets');
      await expect(page.locator(`button[data-instrument-id="${primary}"]`)).toBeVisible();
      await page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ }).click();
      const observed = await frameNow(controlled, first.session_id);
      const print = observed.analytics!.tape.filter(item => !item.trade.is_subscription_history).at(-1)!;
      expect(observed.analytics!.metrics.find(metric => metric.name === 'observed_cvd_base'))
        .toMatchObject({ value: expect.any(String), eligibility: { eligible: true } });
      await page.getByRole('button', { name: 'Inspect retained print', exact: true }).click();
      await page.getByLabel('Retained actual print', { exact: true }).selectOption(JSON.stringify([print.stream_id, print.trade.dedup_key]));
      await expect(page.locator('.price-chart__print')).toContainText(print.trade.price);
      await expect(page.locator('.price-chart__print')).toContainText(print.trade.quantity);
      await expect(page.locator('.price-chart__print')).toContainText(print.trade.trade_id ?? print.trade.dedup_key);
      await expect(page.locator('.price-chart__print')).toContainText(/receive/i);
      await expect(page.locator('.price-chart__print')).toContainText(/exchange/i);
      await expect(page.getByLabel('Native observation horizons', { exact: true })).toContainText(/Last eligible rolling flow/i);
      await page.getByRole('button', { name: 'Inspect 2D resting + prints', exact: true }).click();
      const painted = page.getByTestId('market-charts').filter({ visible: true }).first();
      await painted.scrollIntoViewIfNeeded();
      await expect(painted).toHaveAttribute('data-painted-view-id', /.+/);
      await expect(page.getByTestId('chart-freshness').filter({ visible: true }).first())
        .toContainText('Synthetic live');
      await page.getByRole('tab', { name: 'Native book & tape', exact: true }).click();
      const marketPanes = page.getByRole('tablist', { name: 'Market panes', exact: true });
      if (width === 390) await marketPanes.getByRole('tab', { name: 'Book', exact: true }).click();
      await expect(page.getByTestId('grouped-ladder')).toBeVisible();
      await expect(page.getByTestId('grouped-ladder')).toHaveAttribute('data-presented-instrument', primary);
      if (width === 390) await marketPanes.getByRole('tab', { name: 'Tape', exact: true }).click();
      await expect(page.locator('[data-pane="tape"] .tape-time').first()).toBeVisible();
      await page.getByRole('tab', { name: 'Price action', exact: true }).click();
      expect(mutations, 'Browsing, pinning and inspection never acquire native channels').toEqual(before);
      const afterBrowsing = await frameNow(controlled, first.session_id);
      expect(afterBrowsing.generation).toBe(first.generation);
      expect(afterBrowsing.selection).toEqual(first.selection);
      const browsedStatus = await (await controlled.api.get('/__pr10/status')).json();
      expect(browsedStatus.physical_keys).toEqual(initialStatus.physical_keys);
      expect(browsedStatus.counters.subscription_requests).toBe(initialStatus.counters.subscription_requests);
      expect(browsedStatus.counters.connection_attempts).toBe(initialStatus.counters.connection_attempts);
      expect(afterBrowsing.telemetry.ingestion.map(item => item.key).sort((a, b) => a.channel.localeCompare(b.channel)))
        .toEqual(first.telemetry.ingestion.map(item => item.key).sort((a, b) => a.channel.localeCompare(b.channel)));
      expect(first.telemetry.ingestion.map(item => [item.key.instrument_id, item.key.channel]).sort())
        .toEqual([[primary, 'book'], [primary, 'trades']]);

      // Explicit comparison is the only acquisition. A broken peer cannot reset
      // primary generation, print history or its current native book.
      await directory(page, peer);
      const peerRow = page.locator('.market-directory-row').filter({ has: page.locator(`button[data-instrument-id="${peer}"]`) });
      const beforeComparison = await frameNow(controlled, first.session_id);
      const retainedPrint = beforeComparison.analytics!.tape.at(-1)!.trade.dedup_key;
      const compared = page.waitForResponse(response => response.url().endsWith('/api/v1/comparisons') && response.request().method() === 'POST');
      await peerRow.getByRole('button', { name: 'Add comparison', exact: true }).click();
      const compareResponse = await compared;
      expect(compareResponse.request().postDataJSON()).toMatchObject({ instrument_id: peer, enabled: true, scope: 'market', generation: first.generation });
      expect(compareResponse.ok()).toBe(true);
      expect(await compareResponse.json() as Frame).toMatchObject({ generation: first.generation,
        selection: { instrument_id: primary, comparison_ids: [peer], context_ids: [] } });
      await expect.poll(async () => (await (await controlled.api.get('/__pr10/status')).json()).physical_key_count).toBe(4);
      await expect.poll(async () => {
        const row = (await frameNow(controlled, first.session_id)).market_readiness?.find(item => item.instrument_id === peer);
        return { book: row?.book.eligible, trades: row?.trades.eligible };
      }, { timeout: 10000, message: 'Both exact ETH lanes qualify before the isolated fault' })
        .toEqual({ book: true, trades: true });
      await controlled.fault('peer_failure');
      await expect.poll(async () => (await frameNow(controlled, first.session_id)).market_readiness?.find(row => row.instrument_id === peer)?.book.eligible).toBe(false);
      const isolated = await ready(controlled, page, first.session_id);
      expect(isolated.generation).toBe(first.generation);
      expect(isolated.analytics!.tape.some(item => item.trade.dedup_key === retainedPrint)).toBe(true);
      const removed = page.waitForResponse(response => response.url().endsWith('/api/v1/comparisons') && response.request().method() === 'POST');
      await peerRow.getByRole('button', { name: 'Remove comparison', exact: true }).click();
      expect((await removed).ok()).toBe(true);
      await page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ }).click();
      await controlled.fault('recover');
      await ready(controlled, page, first.session_id);

      // Ticker candles are an independent exact source. Keep their actual
      // response frontier, not a spinner or successful selection, as evidence.
      const firstTicker = page.waitForResponse(response => response.url().endsWith('/api/v1/candles')
        && response.request().postDataJSON().source === 'venue_ohlcv' && response.ok());
      await page.getByRole('button', { name: 'Venue history', exact: true }).click();
      await page.getByRole('group', { name: 'Price action chart', exact: true }).scrollIntoViewIfNeeded();
      const initialTicker = await (await firstTicker).json() as CandleHistory;
      expect(initialTicker).toMatchObject({ source: 'venue_ohlcv', instrument_id: primary, status: 'ready' });
      expect(initialTicker.candles.length).toBeGreaterThan(0);
      await expect(page.getByTestId('price-chart')).toHaveAttribute('data-presented-source', 'venue_ohlcv');
      const ticker = page.waitForResponse(response => response.url().endsWith('/api/v1/candles')
        && response.request().postDataJSON().source === 'venue_ohlcv' && response.ok());
      await page.evaluate(() => { (window as ProbeWindow).__pr10Probe.watchStaleBook = true; });
      await controlled.fault('hold_book');
      const book = page.locator(`[data-readiness-instrument-id="${primary}"] [data-readiness-channel="book"]`).first();
      await page.waitForFunction(() => (window as ProbeWindow).__pr10Probe.firstStaleBookAgeMs !== undefined,
        undefined, { polling: 'raf', timeout: 6000 });
      await expect(book).toHaveAttribute('data-state', 'stale');
      await expect(book).toHaveAttribute('data-eligible', 'false');
      const staleDisclosureMs = await page.evaluate(() => (window as ProbeWindow).__pr10Probe.firstStaleBookAgeMs!);
      expect(staleDisclosureMs).toBeGreaterThanOrEqual(5000);
      expect(staleDisclosureMs).toBeLessThanOrEqual(6000);
      const updatedTicker = await (await ticker).json() as CandleHistory;
      expect(updatedTicker).toMatchObject({ source: 'venue_ohlcv', instrument_id: primary, status: 'ready' });
      expect(BigInt(updatedTicker.fetched_at_ns)).toBeGreaterThan(BigInt(initialTicker.fetched_at_ns));
      expect(updatedTicker.candles.length).toBeGreaterThan(0);
      await expect(page.getByTestId('price-chart')).toHaveAttribute('data-presented-instrument', primary);
      await expect(page.getByTestId('price-chart')).toHaveAttribute('data-presented-source', 'venue_ohlcv');
      await expect(page.getByLabel('Native observation horizons', { exact: true })).toContainText(/stale|last|gap/i);
      await page.getByRole('button', { name: 'Open System diagnostics', exact: true }).click();
      const diagnostics = page.getByRole('region', { name: 'System', exact: true }).locator('.diagnostics');
      await expect(diagnostics).toBeVisible();
      await expect(diagnostics).toContainText(primary);
      await expect(diagnostics).toContainText(/generation|clock|receive/i);
      const raw = diagnostics.getByText('All terminal incidents and exact causes', { exact: true }).locator('..').locator('pre');
      await expect(raw, 'One diagnostics action reveals exact causes without a second disclosure').toBeVisible();
      await expect(raw).toContainText(primary);
      await expect(raw).toContainText(first.generation);
      await expect(raw).toContainText('receive_mono_ns');
      await controlled.fault('recover');
      await ready(controlled, page, first.session_id);
      await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();

      const faults: { kind: string; recovery_ms: number; segment: string | undefined }[] = [];
      for (const kind of ['checksum', 'disconnect', 'drop'] as const) {
        faults.push(await faultRecovery(station, controlled, first.session_id, kind));
        await expect(page.getByLabel('Native observation horizons', { exact: true })).toContainText(/Last eligible rolling flow/i);
      }
      const probe = await page.evaluate(() => (window as ProbeWindow).__pr10Probe);
      const receipt = { pr10: 'controlled-desktop-and-narrow', width, evidence: 'authored native protocol; not live qualification',
        acquisition: { initial_keys: initialStatus.physical_key_count, browsing_keys: browsedStatus.physical_key_count,
          subscription_requests_before: initialStatus.counters.subscription_requests, subscription_requests_after: browsedStatus.counters.subscription_requests }, faults,
        stale_deadline_ms: 6000, stale_disclosure_ms: staleDisclosureMs,
        browser_receive_to_paint_opportunity_ms: distribution(Object.values(probe.paints)) };
      controlled.receipts.presentation = receipt;
      controlled.receipts.presentation_paint_diagnostics = {
        measurements: Object.fromEntries(Object.entries(probe.paints).map(([key, elapsed_ms]) =>
          [`${first.session_id}:${key}`, { cycle: probe.paintCycles[key], elapsed_ms }])),
        document_max_raf_gap_ms: { [first.session_id]: probe.maxRafGapMs },
      };
      expect(probe.flashes).toEqual([]);
      expect(Object.keys(probe.paints).length).toBeGreaterThan(0);
      expect(receipt.browser_receive_to_paint_opportunity_ms.p95).toBeLessThanOrEqual(100);
      console.log(JSON.stringify(receipt));
    });

    test('20 exact switches/restores count refusals and measure independent browser heap', async ({ station, controlled }) => {
      const { page, context } = station;
      const attempts = Array.from({ length: 20 }, (_, cycle) => ({
        cycle: cycle + 1, kind: ['eligible', 'restore', 'unknown', 'denied', 'unsupported', 'eligible', 'interval', 'outage', 'suspended', 'restore'][cycle % 10]!,
        requested: null as string | null, outcome: 'not-reached', attempted: false, ms: null as number | null,
        native_ready_ms: null as number | null, error: null as string | null,
      }));
      controlled.receipts.lifecycle = { scheduled: 20, attempts };
      await page.addInitScript(observePresentation);
      await page.evaluate(observePresentation);
      const catalog = await (await controlled.api.get('/api/v1/instruments?source_id=live')).json() as Catalog;
      const unknown = catalog.instruments.find(item => item.status === 'unknown' && item.metadata_status === 'streaming_only' && item.data_access !== 'blocked');
      const denied = catalog.instruments.find(item => item.data_access === 'blocked');
      const unsupported = catalog.instruments.find(item => item.data_access === 'unsupported');
      const suspended = catalog.instruments.find(item => item.status === 'suspended');
      expect(unknown, 'Authored streaming-only exact candidate').toBeDefined();
      expect(denied, 'Authored explicit provider denial').toBeDefined();
      expect(unsupported, 'Authored unsupported exact product').toBeDefined();
      expect(suspended, 'Authored suspended exact product').toBeDefined();
      expect([unknown!.instrument_id, denied!.instrument_id, unsupported!.instrument_id, suspended!.instrument_id])
        .toEqual(['SOL', 'XRP', 'DOGE', 'ADA'].map(symbol => `kraken:spot-v2:spot:${symbol}/USD`));
      const cdp = await context.newCDPSession(page);
      const heap: number[] = [], timings: number[] = [];
      const paints = new Map<string, number>(), flashes: string[] = [];
      // One diagnostic per existing sample key and one scalar per document;
      // keep these out of the aggregate receipt printed to the console.
      const paintDiagnostics: {
        measurements: Record<string, { cycle: number; elapsed_ms: number }>;
        document_max_raf_gap_ms: Record<string, number>;
      } = { measurements: {}, document_max_raf_gap_ms: {} };
      controlled.receipts.lifecycle_paint_diagnostics = paintDiagnostics;
      let failures = 0, current = station.frame;
      const collect = async () => {
        const probe = await page.evaluate(() => (window as ProbeWindow).__pr10Probe);
        for (const [key, value] of Object.entries(probe.paints)) {
          const sampleKey = `${current.session_id}:${key}`;
          paints.set(sampleKey, value);
          paintDiagnostics.measurements[sampleKey] = { cycle: probe.paintCycles[key], elapsed_ms: value };
        }
        flashes.push(...probe.flashes);
        paintDiagnostics.document_max_raf_gap_ms[current.session_id] = probe.maxRafGapMs;
      };
      try {
        for (let cycle = 0; cycle < 20; cycle++) {
          const attempt = attempts[cycle]!, kind = attempt.kind;
          const requested = kind === 'unknown' ? unknown!.instrument_id : kind === 'denied' ? denied!.instrument_id
            : kind === 'unsupported' ? unsupported!.instrument_id : kind === 'suspended' ? suspended!.instrument_id
              : kind === 'eligible' ? (current.selection.instrument_id === primary ? peer : primary) : current.selection.instrument_id!;
          const started = performance.now();
          Object.assign(attempt, { attempted: true, requested, outcome: 'pending' });
          await page.evaluate(value => {
            const probe = (window as ProbeWindow).__pr10Probe;
            probe.cycle = value.cycle;
            probe.event = value.kind;
            probe.expected.session = value.session;
            sessionStorage.setItem('__pr10Cycle', String(value.cycle));
          }, { cycle: cycle + 1, kind, session: current.session_id });
          let outcome = 'accepted';
          try {
            if (kind === 'denied' || kind === 'unsupported' || kind === 'suspended') {
              const before = await frameNow(controlled, current.session_id), mutations = station.mutations.length;
              const choice = await directory(page, requested);
              await expect(choice).toBeDisabled();
              await expect(choice.locator('..')).toContainText(kind === 'denied' ? /declined|blocked|restricted|refused/i : kind === 'suspended' ? /suspended/i : /unsupported|not supported/i);
              expect(station.mutations).toHaveLength(mutations);
              const after = await frameNow(controlled, current.session_id);
              expect(after.selection).toEqual(before.selection);
              expect(after.generation).toBe(before.generation);
              expect(after.source).toEqual(before.source);
              outcome = 'explicit-refusal';
              await page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ }).click();
            } else if (kind === 'interval') {
              await page.getByRole('button', { name: 'Venue history', exact: true }).click();
              await page.getByRole('combobox', { name: 'All candle intervals', exact: true }).selectOption('3m');
              await expect(page.getByTestId('price-chart')).toContainText(/unsupported|not supported|unavailable/i);
              expect((await frameNow(controlled, current.session_id)).selection.instrument_id).toBe(requested);
              await page.getByRole('combobox', { name: 'All candle intervals', exact: true }).selectOption('1m');
              outcome = 'interval-refusal';
            } else if (kind === 'outage') {
              await faultRecovery(station, controlled, current.session_id, 'disconnect');
              expect((await frameNow(controlled, current.session_id)).selection.instrument_id).toBe(requested);
              outcome = 'outage-disclosed';
            } else if (kind !== 'restore') {
              current = await select(station, requested);
              if (kind === 'eligible') {
                await ready(controlled, page, current.session_id, requested);
                attempt.native_ready_ms = performance.now() - started;
                timings.push(attempt.native_ready_ms);
                await paintLiquidity(station, current, width);
                await page.getByRole('tab', { name: 'Native book & tape', exact: true }).click();
                if (width === 390) await page.getByRole('tablist', { name: 'Market panes', exact: true }).getByRole('tab', { name: 'Book', exact: true }).click();
                await expect(page.getByTestId('grouped-ladder')).toBeVisible();
                await expect(page.getByTestId('grouped-ladder')).toHaveAttribute('data-presented-instrument', requested);
                await page.getByRole('tab', { name: 'Price action', exact: true }).click();
              } else {
                expect(current.selection.metadata_status).toBe('streaming_only');
                await expect.poll(async () => {
                  const frame = await frameNow(controlled, current.session_id);
                  return { id: frame.selection.instrument_id, integrity: frame.book?.quality.integrity };
                }, { timeout: 10000, message: 'Streaming-only selection receives its exact native book' })
                  .toEqual({ id: requested, integrity: 'valid' });
                await expect(page.getByTestId('metadata-capability-notice')).toBeVisible();
                outcome = 'exact-unverified';
              }
            }
            await collect();
            // Every cycle closes/restores the real document, not just a React
            // pane. The old owner must disappear before the next cycle starts.
            const oldOwner = current.session_id;
            const expected = current.selection.instrument_id;
            const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
            await page.reload();
            const response = await created;
            expect(response.ok()).toBe(true);
            current = await response.json() as Frame;
            station.owners.add(current.session_id);
            await expect(page.locator('.status')).toContainText(/Connected/i);
            expect(current.selection.instrument_id).toBe(expected);
            expect(current.source.id).toBe('live');
            await page.evaluate(value => {
              const probe = (window as ProbeWindow).__pr10Probe;
              probe.expected = value;
              probe.event = 'document-restored';
            }, { instrument: current.selection.instrument_id!, generation: current.generation, session: current.session_id });
            await expect.poll(async () => (await controlled.api.get(`/api/v1/sessions/${oldOwner}`)).status()).toBe(404);
            const status = await (await controlled.api.get('/__pr10/status')).json();
            expect(status.session_count).toBe(1);
            expect(status.orphan_owners).toEqual([]);
            await cdp.send('HeapProfiler.collectGarbage');
            const usage = await cdp.send('Runtime.getHeapUsage') as { usedSize: number };
            heap.push(usage.usedSize);
            expect(performance.now() - started, 'Truthful selection/refusal/restore within 20 seconds').toBeLessThanOrEqual(20000);
          } catch (error) {
            failures++;
            outcome = error instanceof Error && /Selection refused/.test(error.message) ? 'unexpected-refusal'
              : error instanceof Error && /timeout/i.test(error.message) ? 'timed-out' : 'failed';
            attempt.error = String(error);
            // Ownership may be ambiguous after failure. Preserve the remaining
            // schedule as not-reached rather than creating additional owners.
            break;
          } finally { Object.assign(attempt, { outcome, ms: performance.now() - started }); }
        }
        await collect();
        expect(attempts).toHaveLength(20);
        expect(failures).toBe(0);
        expect(flashes).toEqual([]);
        expect(distribution(timings).p95).toBeLessThanOrEqual(10000);
        expect(paints.size).toBeGreaterThan(0);
        expect(distribution([...paints.values()]).p95).toBeLessThanOrEqual(100);
        expect(heap.at(-1)! - heap[0]!, 'Retained JS heap, after GC; not Chromium process RSS').toBeLessThan(16 * 1024 * 1024);
        expect(heap.every((value, index) => index === 0 || value > heap[index - 1]!), 'No monotone retained heap growth across 20 document lifecycles').toBe(false);
      } finally {
        const receipt: Record<string, unknown> = {
          pr10: 'controlled-20-cycles', width, scheduled: 20,
          attempted: attempts.filter(row => row.attempted).length,
          not_reached: attempts.filter(row => !row.attempted).length, failures, attempts, stale_flashes: flashes,
          selection_to_native_ready: {
            population: 'eligible selections only; successful-only percentiles',
            scheduled: attempts.filter(row => row.kind === 'eligible').length,
            attempted: attempts.filter(row => row.kind === 'eligible' && row.attempted).length,
            succeeded: timings.length,
            timed_out: attempts.filter(row => row.kind === 'eligible' && row.outcome === 'timed-out' && row.native_ready_ms === null).length,
            failed: attempts.filter(row => row.kind === 'eligible' && row.outcome === 'failed' && row.native_ready_ms === null).length,
            refused: attempts.filter(row => row.kind === 'eligible' && row.outcome === 'unexpected-refusal').length,
            all_qualifying_within_deadline: attempts.filter(row => row.kind === 'eligible')
              .every(row => row.native_ready_ms !== null && row.native_ready_ms <= 10000),
            not_reached: attempts.filter(row => row.kind === 'eligible' && !row.attempted).length,
            successful_only_ms: distribution(timings),
          },
          browser_receive_to_paint_opportunity_ms: distribution([...paints.values()]),
          browser_footprint: { metric: 'Chromium Runtime.getHeapUsage usedSize after explicit GC; JS heap only, not process RSS', samples: heap },
        };
        controlled.receipts.lifecycle = receipt;
        try {
          receipt.before_retirement = await (await controlled.api.get('/__pr10/status', { timeout: 2000 })).json();
        } catch (error) { receipt.status_error = String(error); }
        finally {
          console.log(JSON.stringify(receipt));
          try { await cdp.detach(); } catch (error) { receipt.detach_error = String(error); }
        }
      }
    });
  });
}

test.describe('PR10 controlled desktop primary plus one independent recorder', () => {
  test.use({ viewport: { width: 1440, height: 1000 }, recordingAuthorization: 'primary-instrument-once' });
  test('one synthetic instrument capture survives Market activity and seals before fresh bootstrap', async ({ station, controlled }) => {
    test.setTimeout(90000);
    const { page, context } = station;
    const startedAt = performance.now(), documentStart = await page.evaluate(() => performance.timeOrigin);
    const first = await ready(controlled, page, station.frame.session_id);
    const status = async () => {
      const response = await controlled.api.get('/__pr10/status');
      expect(response.ok()).toBe(true);
      return response.json();
    };
    const before = await status();
    const exactKeys = (value: typeof before) => {
      expect(value.physical_key_count).toBe(2);
      expect(value.socket_count).toBe(2);
      expect(value.physical_keys.map((key: { instrument_id: string; channel: string }) => [key.instrument_id, key.channel]).sort())
        // Both keys remain the exact original venue/API/depth contracts.
        .toEqual([[primary, 'book'], [primary, 'trades']]);
      expect(value.orphan_owners).toEqual([]);
      expect(value.physical_keys).toEqual(before.physical_keys);
    };
    exactKeys(before);
    expect(before.writer_threads).toEqual([]);
    expect(first.selection).toMatchObject({ instrument_id: primary, comparison_ids: [], context_ids: [] });
    expect(first.source).toMatchObject({ id: 'live', synthetic: true, label: expect.stringContaining('SYNTHETIC / CONTROLLED') });
    await expect(await directory(page, primary, 'Pinned markets')).toHaveAttribute('aria-pressed', 'true');
    await page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ }).click();
    const navigate = async (name: string) => {
      await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
    };
    const capture = async (action: 'start' | 'stop'): Promise<RecordingMutationResponse> => {
      const pending = page.waitForResponse(response => response.url().endsWith(`/api/v1/recordings/${action}`) && response.request().method() === 'POST');
      await page.getByRole('button', { name: action === 'start' ? 'Record selected instrument' : 'Stop recording', exact: true }).click();
      const response = await pending;
      expect(response.ok(), await response.text()).toBe(true);
      expect(response.request().postDataJSON()).toEqual({ session_id: first.session_id, generation: first.generation,
        ...(action === 'start' ? { scope: 'instrument' } : { id: recording.recording_id }) });
      return response.json() as Promise<RecordingMutationResponse>;
    };
    await navigate('Capture & Replay');
    await page.getByRole('combobox', { name: 'Capture scope', exact: true }).selectOption('instrument');
    const recording = await capture('start');
    expect(recording.recordings).toHaveLength(1);
    const row = recording.recordings[0]!;
    expect(row).toMatchObject({ id: recording.recording_id, initiating_session_id: first.session_id,
      session_id: first.session_id, scope: 'instrument', instruments: [primary], status: 'recording', reasons: [] });
    expect(row.channels.map(key => [key.venue, key.instrument_id, key.stream]).sort())
      .toEqual([['kraken', primary, 'book'], ['kraken', primary, 'trades']]);
    const active = await status(), recordingStartedAt = performance.now();
    exactKeys(active);
    expect(active.writer_threads).toEqual([{ id: row.id, alive: true, active: true }]);
    expect(active.leases).toHaveLength(4);
    const recorderOwners = [...new Set(active.leases.map((lease: { client_id: string }) => lease.client_id))];
    expect(recorderOwners).toContain(first.session_id);
    expect(recorderOwners.filter(owner => owner !== first.session_id)).toEqual([expect.stringMatching(/^recorder:/)]);
    await expect(page.getByRole('region', { name: 'Capture controls', exact: true })).toContainText('2 channels');

    // Observe new non-history executions after recorder admission, not old rows.
    const baseline = await ready(controlled, page, first.session_id);
    expect(BigInt(baseline.book!.connection_epoch!)).toBeGreaterThan(BigInt(first.book!.connection_epoch!));
    const oldPrints = new Set(baseline.analytics!.tape.map(print => print.trade.dedup_key));
    await navigate('Market');
    await page.getByRole('tab', { name: 'Price action', exact: true }).click();
    await page.getByRole('button', { name: 'Session trades', exact: true }).click();
    await expect.poll(async () => (await frameNow(controlled, first.session_id)).analytics!.tape
      .filter(print => !print.trade.is_subscription_history && !oldPrints.has(print.trade.dedup_key)).length,
    { timeout: 10000, message: 'At least two additional genuine authored executions while the independent writer is active' }).toBeGreaterThanOrEqual(2);
    const during = await ready(controlled, page, first.session_id);
    expect(during.generation).toBe(first.generation);
    expect(BigInt(during.book!.asof.receive_mono_ns)).toBeGreaterThan(BigInt(baseline.book!.asof.receive_mono_ns));
    const print = during.analytics!.tape.filter(item => !item.trade.is_subscription_history && !oldPrints.has(item.trade.dedup_key)).at(-1)!;
    await expect(page.getByTestId('price-chart')).toHaveAttribute('data-presented-instrument', primary);
    await expect(page.getByTestId('price-chart')).toHaveAttribute('data-presented-source', 'session_trades');
    await page.getByRole('button', { name: 'Inspect retained print', exact: true }).click();
    await page.getByLabel('Retained actual print', { exact: true }).selectOption(JSON.stringify([print.stream_id, print.trade.dedup_key]));
    await expect(page.locator('.price-chart__print')).toContainText(print.trade.price);
    await expect(page.locator('.price-chart__print')).toContainText(print.trade.quantity);
    await expect(page.locator('.price-chart__print')).toContainText(print.trade.trade_id ?? print.trade.dedup_key);
    await page.getByRole('tab', { name: 'Native book & tape', exact: true }).click();
    await expect(page.getByRole('button', { name: `Inspect trade ${print.trade.trade_id ?? print.trade.dedup_key}`, exact: true })).toBeVisible();
    await expect(page.getByTestId('grouped-ladder')).toHaveAttribute('data-presented-instrument', primary);
    const inflight = await status();
    controlled.receipts.capture_inflight = { recording_id: row.id, raw: inflight.raw, analytical: inflight.analytical, writer: inflight.writer };
    exactKeys(inflight);
    expect(inflight.writer_threads).toEqual(active.writer_threads);
    expect(inflight.counters.authored_frames).toBeGreaterThan(active.counters.authored_frames);
    expect(inflight.counters.authored_bytes).toBeGreaterThan(active.counters.authored_bytes);
    const cdp = await context.newCDPSession(page);
    let heap: number;
    try { heap = (await cdp.send('Runtime.getHeapUsage') as { usedSize: number }).usedSize; }
    finally { await cdp.detach(); }
    await navigate('Capture & Replay');
    const stopped = await capture('stop'), recordingDuration = performance.now() - recordingStartedAt;
    expect(stopped.recording_id).toBe(row.id);
    expect(stopped.recordings).toHaveLength(1);
    const sealed = stopped.recordings[0]!;
    expect(sealed).toMatchObject({ id: row.id, initiating_session_id: first.session_id, scope: row.scope,
      instruments: row.instruments, channels: row.channels, status: 'complete', session_id: null, source_id: `capture-${row.id}`, reasons: [] });
    const terminal = await status();
    controlled.receipts.capture_terminal = { recording: sealed, writer: terminal.writer, ownership: terminal.writer_threads };
    exactKeys(terminal);
    expect(terminal.writer_threads).toEqual([{ id: row.id, alive: false, active: false }]);
    expect(terminal.leases).toHaveLength(2);
    expect(terminal.leases.every((lease: { client_id: string }) => lease.client_id === first.session_id)).toBe(true);
    expect(await page.evaluate(() => performance.timeOrigin)).toBe(documentStart);
    expect((await frameNow(controlled, first.session_id)).generation).toBe(first.generation);
    const proof = await controlled.restoreCapture(row.id);
    expect(proof.original).toMatchObject({ complete: true, evidence_class: 'synthetic_controlled', provenance: expect.stringContaining('SYNTHETIC / CONTROLLED') });
    expect(proof.original.raw_frames).toBeGreaterThanOrEqual(4);
    expect(proof.original.raw.batches).toBeGreaterThan(0);
    expect(proof.original.raw.events).toBeGreaterThan(0);
    expect(proof.restored).toEqual(proof.original);

    // Real reload creates a fresh native owner and rediscovers the same sealed row.
    const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
    await page.reload();
    const response = await created;
    expect(response.ok()).toBe(true);
    const fresh = await response.json() as Frame;
    station.owners.add(fresh.session_id);
    expect(fresh.session_id).not.toBe(first.session_id);
    expect(await page.evaluate(() => performance.timeOrigin)).not.toBe(documentStart);
    await navigate('Market');
    await ready(controlled, page, fresh.session_id);
    expect(fresh.selection).toMatchObject({ instrument_id: primary, comparison_ids: [], context_ids: [] });
    await expect.poll(async () => (await controlled.api.get(`/api/v1/sessions/${first.session_id}`)).status()).toBe(404);
    const listing = await (await controlled.api.get('/api/v1/recordings')).json() as RecordingsResponse;
    expect(listing.recordings).toEqual([sealed]);
    const catalog = await (await controlled.api.get('/api/v1/instruments?source_id=live')).json() as Catalog;
    expect(catalog.sources.find(source => source.id === sealed.source_id)).toMatchObject({ status: 'ready', synthetic: true, recording: true, mode: 'replay', streams: 2 });
    await navigate('Capture & Replay');
    await expect(page.locator('.native-recording-row').filter({ hasText: 'Instrument capture' })).toHaveCount(1);
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeDisabled();

    const highwater = (count: string | number, bytes: string | number, limits: { count_bound: number; byte_bound: number }) => {
      expect(BigInt(count)).toBeGreaterThan(0n);
      expect(BigInt(count)).toBeLessThanOrEqual(BigInt(limits.count_bound));
      expect(BigInt(bytes)).toBeGreaterThan(0n);
      expect(BigInt(bytes)).toBeLessThanOrEqual(BigInt(limits.byte_bound));
      return { count: String(count), bytes: String(bytes), count_limit: limits.count_bound, byte_limit: limits.byte_bound };
    };
    const raw = inflight.raw.streams.map((stream: Frame['telemetry']['ingestion'][number]) => {
      expect(stream.capture_complete).toBe(true);
      return { channel: stream.key.channel, ...highwater(stream.queue_highwater_count, stream.queue_highwater_bytes, inflight.raw) };
    });
    expect(inflight.analytical.sessions).toHaveLength(1);
    const analytical = inflight.analytical.sessions[0].telemetry;
    expect(analytical.overflows).toBe(0);
    const writer = inflight.writer[0], finalWriter = terminal.writer[0];
    expect(inflight.writer).toHaveLength(1);
    expect(writer.id).toBe(row.id);
    expect(writer.health.incomplete_reasons).toEqual([]);
    expect(finalWriter.health).toMatchObject({ state: 'finalized', queue_count: '0', queue_bytes: '0', incomplete_reasons: [] });
    for (const stream of terminal.raw.streams) expect(stream.capture_complete).toBe(true);
    expect(terminal.analytical.sessions[0].telemetry.overflows).toBe(0);
    for (const retired of Object.values(terminal.raw.retired_highwater_by_key) as { capture_complete: boolean }[]) expect(retired.capture_complete).toBe(true);
    const receipt = { pr10: 'controlled-primary-plus-one-recorder', evidence: 'SYNTHETIC / CONTROLLED; NOT live qualification',
      recording_id: row.id, n: 1, duration_ms: performance.now() - startedAt, recording_duration_ms: recordingDuration,
      in_flight_status_samples: 2, authored_frames_during_sample: inflight.counters.authored_frames - active.counters.authored_frames,
      raw: { population: 'nominal queue highwaters; cumulative fixture, not fault burst', streams: raw, loss: 0 },
      analytical: { population: 'all admissions including in-flight', ...highwater(analytical.queue_highwater, analytical.queue_highwater_bytes, inflight.analytical), loss: 0 },
      writer: { population: 'all admissions including in-flight', ...highwater(writer.health.high_water_count, writer.health.high_water_bytes, writer), terminal_state: finalWriter.health.state },
      backend_only: terminal.resources,
      browser_heap: { metric: 'Chromium Runtime.getHeapUsage usedSize; no GC; JS heap only, not process RSS', n: 1, bytes: heap },
      restore: { raw_frames: proof.original.raw_frames, batches: proof.original.raw.batches, events: proof.original.raw.events,
        raw_state_hash: proof.original.raw.state_hash, normalized_state_hash: proof.original.normalized.state_hash,
        restored_state_hash: proof.restored.raw.state_hash, disk_bytes: proof.original.disk_bytes_including_indexes_checkpoints },
    };
    controlled.receipts.capture = receipt;
    expect(station.mutations.filter(path => path !== '/api/v1/sessions')).toEqual(['/api/v1/recordings/start', '/api/v1/recordings/stop']);
    await page.close();
    await expect.poll(async () => {
      const final = await status();
      return { sessions: final.session_count, keys: final.physical_key_count, sockets: final.socket_count, leases: final.leases,
        orphans: final.orphan_owners, writers: final.writer_threads.filter((item: { alive: boolean }) => item.alive) };
    }, { timeout: 10000 }).toEqual({ sessions: 0, keys: 0, sockets: 0, leases: [], orphans: [], writers: [] });
    console.log(JSON.stringify({ ...receipt, final: { sessions: 0, physical_keys: 0, sockets: 0, leases: 0, writers: 0 } }));
  });
});
