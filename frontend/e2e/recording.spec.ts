import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';
import type { Catalog, Frame, NativeMarketData } from '../src/api';
import type { ManagedRecording, RecordingMutationResponse } from '../src/workflow-api';
import { selectableInstrument } from '../src/instrument-metadata';
import { recordingCatalog, settledRecordingStart } from '../src/integration/recordingCatalog';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';
import { drainRoutes, routeGate, trackedRoute } from './route-lifecycle';

test.afterEach(async () => { await drainRoutes(); });

test('ambiguous recording starts never match foreign, historical, or unknown initiating owners', () => {
  const row: ManagedRecording = {
    id: 'foreign', label: 'Same capture label', session_id: null, initiating_session_id: 'another-owner',
    status: 'complete', source_id: null, reasons: [], scope: 'instrument', instruments: ['kraken:spot-v2:spot:BTC/USD'], channels: [],
  };
  const prior = { ...row, id: 'prior', initiating_session_id: 'original-owner' };
  const legacy = { ...row, id: 'legacy', initiating_session_id: undefined };
  expect(settledRecordingStart([row, prior, legacy], 'original-owner', ['prior'])).toBeUndefined();
  // Current ownership or a reused label cannot substitute for initiating identity.
  expect(settledRecordingStart([{ ...row, session_id: 'original-owner' }], 'original-owner', [])).toBeUndefined();
  const first = { ...prior, id: 'first-new' };
  const second = { ...prior, id: 'second-new' };
  expect(settledRecordingStart([first, second], 'original-owner', ['prior'])).toBeUndefined();
});

test('a finalized initiating owner resolves the lost start without granting the replacement ownership', () => {
  const finished: ManagedRecording = {
    id: 'committed-start', label: 'Capture', session_id: null, initiating_session_id: 'original-owner',
    status: 'incomplete', source_id: null, reasons: ['capture_interrupted'], scope: 'instrument',
    instruments: ['kraken:spot-v2:spot:BTC/USD'], channels: [],
  };
  const foreign = { ...finished, id: 'unrelated', initiating_session_id: 'replacement-owner' };
  const settled = settledRecordingStart([foreign, finished], 'original-owner', []);
  expect(settled?.action).toBe('start');
  expect(settled?.recording).toBe(finished);
  expect(settled?.recording.status).toBe('incomplete');
  const entry = recordingCatalog([finished], [], 'replacement-owner').entries[0];
  expect(entry.owned).toBe(false);
  expect(entry.eligible).toBe(false);
  const complete = { ...finished, status: 'complete' as const, source_id: 'capture-committed-start', reasons: [] };
  const replay = { id: complete.source_id, label: 'Controlled capture', mode: 'replay' as const, status: 'ready',
    synthetic: true, recording: true, duration_ns: null, streams: 2, reasons: [] };
  expect(settledRecordingStart([complete], 'original-owner', [])).toEqual({ action: 'start', recording: complete });
  const loadable = recordingCatalog([complete], [replay], 'replacement-owner').entries[0];
  expect(loadable.owned).toBe(false);
  expect(loadable.eligible).toBe(true);
  // Active starts resolve too; an old capture from the same owner does not.
  const active = { ...finished, session_id: 'original-owner', status: 'recording' as const };
  expect(settledRecordingStart([active], 'original-owner', [])).toEqual({ action: 'start', recording: active });
  expect(settledRecordingStart([active], 'original-owner', [active.id])).toBeUndefined();
});

async function openSource(page: Page, sourceId: string, instrumentId?: string) {
  const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
  await page.goto(`/?source=${encodeURIComponent(sourceId)}`);
  const response = await created;
  expect(response.ok()).toBe(true);
  let frame = await response.json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  if (instrumentId && frame.selection.instrument_id !== instrumentId) {
    await page.locator('summary').filter({ hasText: /^Watchlist$/ }).click();
    await page.getByLabel('Search instruments', { exact: true }).fill(instrumentId);
    const selection = page.waitForResponse(reply => reply.url().endsWith('/api/v1/subscriptions') && reply.request().method() === 'POST');
    await page.getByTitle(instrumentId, { exact: true }).click();
    const selected = await selection;
    expect(selected.ok(), await selected.text()).toBe(true);
    frame = await selected.json() as Frame;
    expect(frame.selection.instrument_id).toBe(instrumentId);
  }
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Capture & Replay', exact: true }).click();
  await expect(page.locator('.native-recording')).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Record selected instrument', exact: true })).toBeVisible();
  return frame;
}

async function capture(page: Page, action: 'start' | 'stop') {
  const pending = page.waitForResponse(response => response.url().endsWith(`/api/v1/recordings/${action}`) && response.request().method() === 'POST');
  await page.getByRole('button', { name: action === 'start' ? 'Record selected instrument' : 'Stop recording', exact: true }).click();
  const response = await pending;
  expect(response.ok(), await response.text()).toBe(true);
  return { body: await response.json() as RecordingMutationResponse, input: response.request().postDataJSON() as { id?: string; session_id: string; generation: string } };
}

async function observedLiveBook(page: Page, frame: Frame, receivedAfter = 0n) {
  await expect.poll(async () => {
    const response = await page.request.post('/api/v1/market-data', {
      ...fixtureHttp,
      data: { session_id: frame.session_id, generation: frame.generation },
    });
    expect(response.ok(), await response.text()).toBe(true);
    const market = await response.json() as NativeMarketData;
    const book = market.books.find(item => item.instrument_id === frame.selection.instrument_id);
    return !!book?.eligibility?.eligible && book.bids.length > 0 && book.asks.length > 0
      && BigInt(book.asof.receive_wall_ns) >= receivedAfter;
  }, { timeout: 30_000 }).toBe(true);
}

test('synthetic replay cannot claim a live recording', async ({ page }) => {
  const catalog = await readFixtureCatalog(page.request);
  const demo = catalog.sources.find(source => source.mode === 'demo' && source.status === 'ready');
  if (!demo) throw new Error('Actual backend must provide its ready synthetic source');
  let starts = 0, lists = 0, creates = 0;
  page.on('request', request => {
    if (request.url().endsWith('/api/v1/recordings/start')) starts++;
    if (request.url().endsWith('/api/v1/recordings') && request.method() === 'GET') lists++;
    if (request.url().endsWith('/api/v1/sessions') && request.method() === 'POST') creates++;
  });
  const firstList = page.waitForResponse(reply => reply.url().endsWith('/api/v1/recordings') && reply.request().method() === 'GET');
  const owner = await openSource(page, demo.id);
  expect((await firstList).ok()).toBe(true);
  await expect(page.getByRole('button', { name: 'Record selected instrument', exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeDisabled();
  await expect(page.locator('.native-recording')).toContainText('Recording is available for public live data only.');
  const listed = page.waitForResponse(reply => reply.url().endsWith('/api/v1/recordings') && reply.request().method() === 'GET');
  await page.getByRole('button', { name: 'Refresh recordings', exact: true }).click();
  expect((await listed).ok()).toBe(true);
  await expect(page.locator('.recording-ownership')).not.toContainText('awaiting confirmation');
  await page.getByRole('combobox', { name: 'Capture scope', exact: true }).selectOption('cohort');
  const visibleLists = lists;
  expect(visibleLists).toBeGreaterThan(0);
  const firstResearch = page.waitForResponse(reply => reply.url().endsWith('/api/v1/research/query')
    && reply.request().method() === 'POST');
  const rail = page.getByRole('navigation', { name: 'Task navigation', exact: true });
  await rail.getByRole('button', { name: 'Research', exact: true }).click();
  await expect(page.locator('.native-recording')).toBeHidden();
  const research = await firstResearch;
  expect(research.ok()).toBe(true);
  expect(await research.finished()).toBeNull();
  // Research is completion-paced at 5s: its next real response crosses the
  // hidden recordings owner's 3s cadence without sleeps or mocked responses.
  const nextResearch = await page.waitForResponse(reply => reply.url().endsWith('/api/v1/research/query')
    && reply.request().method() === 'POST');
  expect(nextResearch.ok()).toBe(true);
  expect(await nextResearch.finished()).toBeNull();
  expect(lists).toBe(visibleLists);
  // Hold only the real re-entry response, not a fabricated recording state.
  // Cached rows/empty-state claims must remain unavailable until it arrives.
  const { promise: heldListing, resolve: releaseListing } = routeGate(page);
  await trackedRoute(page, '**/api/v1/recordings', async route => {
    const response = await route.fetch();
    await heldListing;
    await route.fulfill({ response });
  }, { times: 1 });
  const returningRequest = page.waitForRequest(request => request.url().endsWith('/api/v1/recordings') && request.method() === 'GET');
  const returnedList = page.waitForResponse(reply => reply.url().endsWith('/api/v1/recordings') && reply.request().method() === 'GET');
  try {
    await rail.getByRole('button', { name: 'Capture & Replay', exact: true }).click();
    await returningRequest;
    await expect(page.locator('.recording-ownership')).toContainText('awaiting confirmation');
    await expect(page.locator('.native-recording-row')).toHaveCount(0);
    await expect(page.getByText('No managed recordings.', { exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Record session cohort', exact: true })).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeDisabled();
  } finally { releaseListing(); }
  expect((await returnedList).ok()).toBe(true);
  expect(lists).toBe(visibleLists + 1);
  await expect(page.locator('.recording-ownership')).not.toContainText('awaiting confirmation');
  await expect(page.getByRole('combobox', { name: 'Capture scope', exact: true })).toHaveValue('cohort');
  await expect(page.getByRole('button', { name: 'Record session cohort', exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeDisabled();
  const retained = await page.request.get(`/api/v1/sessions/${encodeURIComponent(owner.session_id)}`, fixtureHttp);
  expect(retained.ok()).toBe(true);
  expect(await retained.json()).toMatchObject({ session_id: owner.session_id, generation: owner.generation,
    source: owner.source, selection: owner.selection });
  expect(creates).toBe(1);
  expect(starts).toBe(0);
});

// Opt in only against a real public live collector with at least two instruments.
// The ordinary offline suite does not substitute synthetic books for live capture.
// PLAYWRIGHT_RECORDING_SOURCE_ID is the exact ready source ID from the native catalog.
test('live recording ownership survives a generation-fenced response and replays its original instrument', async ({ page, context, request }) => {
  const sourceId = process.env.PLAYWRIGHT_RECORDING_SOURCE_ID;
  test.skip(!sourceId, 'Set PLAYWRIGHT_RECORDING_SOURCE_ID to exercise real public-live capture; demo is intentionally ineligible');
  test.setTimeout(90_000);
  const catalogResponse = await request.get(`/api/v1/instruments?source_id=${encodeURIComponent(sourceId!)}`, fixtureHttp);
  expect(catalogResponse.ok()).toBe(true);
  const catalog = await catalogResponse.json() as Catalog;
  expect(catalog.sources.find(source => source.id === sourceId)).toMatchObject({ mode: 'live', status: 'ready' });
  const instrumentId = process.env.PLAYWRIGHT_RECORDING_INSTRUMENT_ID;
  if (instrumentId) expect(catalog.instruments.filter(selectableInstrument).map(item => item.instrument_id)).toContain(instrumentId);
  const second = await context.newPage();
  let startRequests = 0;
  page.on('request', request => {
    if (request.url().endsWith('/api/v1/recordings/start') && request.method() === 'POST') startRequests++;
  });
  const { promise: held, resolve: release } = routeGate(page);
  const { promise: started, resolve: captured } = Promise.withResolvers<RecordingMutationResponse>();
  let delay = true;
  await trackedRoute(page, '**/api/v1/recordings/start', async route => {
    if (!delay) { await route.continue(); return; }
    delay = false;
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    captured(await response.json() as RecordingMutationResponse);
    await held;
    // Selection aborts the obsolete browser response, not the real server capture.
    await route.fulfill({ response });
  });
  try {
    const first = await openSource(page, sourceId!, instrumentId);
    const other = await openSource(second, sourceId!, instrumentId);
    expect(first.session_id).not.toBe(other.session_id);
    const primary = catalog.instruments.find(instrument => instrument.instrument_id === first.selection.instrument_id);
    const alternatives = catalog.instruments.filter(instrument => selectableInstrument(instrument)
      && instrument.instrument_id !== first.selection.instrument_id);
    const alternative = alternatives.find(instrument => instrument.base.asset_id === primary?.base.asset_id
      && instrument.quote.asset_id === primary?.quote.asset_id) ?? alternatives[0];
    if (!alternative) throw new Error('Live recording generation coverage requires at least two streamable public native instruments');
    await observedLiveBook(page, first);
    const firstCaptureBoundary = BigInt(Date.now()) * 1_000_000n;
    await page.getByRole('button', { name: 'Record selected instrument', exact: true }).click();
    const recording = await started;
    const original = recording.recordings.find(item => item.id === recording.recording_id);
    expect(original).toMatchObject({ session_id: first.session_id, initiating_session_id: first.session_id, status: 'recording' });
    await expect(second.getByRole('button', { name: 'Stop recording', exact: true })).toBeDisabled();
    await observedLiveBook(page, first, firstCaptureBoundary);

    await page.locator('summary').filter({ hasText: /^Watchlist$/ }).click();
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeVisible();
    await page.getByLabel('Search instruments', { exact: true }).fill(alternative.instrument_id);
    const selection = page.waitForResponse(response => response.url().endsWith('/api/v1/subscriptions') && response.ok());
    await page.getByTitle(alternative.instrument_id, { exact: true }).click();
    const selected = await (await selection).json() as Frame;
    expect(selected.session_id).toBe(first.session_id);
    expect(selected.generation).not.toBe(first.generation);
    expect(selected.selection.instrument_id).toBe(alternative.instrument_id);
    await expect(page.getByLabel('Search instruments', { exact: true })).toBeHidden();
    await expect(page.locator('summary').filter({ hasText: /^Watchlist$/ })).toBeFocused();
    // GET ownership recovery must work even though the start response was fenced.
    await expect(page.getByRole('button', { name: 'Stop recording', exact: true })).toBeEnabled();
    release();
    await expect(page.getByRole('button', { name: 'Record selected instrument', exact: true })).toBeDisabled();
    expect(startRequests).toBe(1);

    const secondCaptureBoundary = BigInt(Date.now()) * 1_000_000n;
    const secondCapture = await capture(second, 'start');
    expect(secondCapture.body.recording_id).not.toBe(recording.recording_id);
    expect(secondCapture.body.recordings.find(item => item.id === secondCapture.body.recording_id))
      .toMatchObject({ session_id: other.session_id, status: 'recording' });
    await observedLiveBook(second, other, secondCaptureBoundary);
    const finished = await capture(page, 'stop');
    expect(finished.input).toMatchObject({ id: recording.recording_id, session_id: first.session_id, generation: selected.generation });
    const complete = finished.body.recordings.find(item => item.id === recording.recording_id);
    expect(complete).toMatchObject({ status: 'complete', session_id: null, initiating_session_id: first.session_id });
    expect(complete?.source_id).toBeTruthy();
    await expect(second.getByRole('button', { name: 'Stop recording', exact: true })).toBeEnabled();
    const secondFinished = await capture(second, 'stop');
    expect(secondFinished.input).toMatchObject({ id: secondCapture.body.recording_id, session_id: other.session_id });
    expect(startRequests).toBe(1);

    const row = page.locator('.native-recording-row').filter({ has: page.locator('strong').filter({ hasText: complete!.label }) });
    const replay = row.getByRole('button', { name: 'Load recording', exact: true });
    await expect(replay).toBeEnabled();
    await expect(replay).toHaveAccessibleDescription(/replaces this document's native session.*Inspect and preview do not load/);
    const replayCreated = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
    await replay.click();
    const replayResponse = await replayCreated;
    expect(replayResponse.ok()).toBe(true);
    const replayFrame = await replayResponse.json() as Frame;
    expect(replayFrame.session_id).not.toBe(first.session_id);
    expect(replayFrame.source).toMatchObject({ id: complete!.source_id, mode: 'replay', recording: true });
    expect(replayFrame.selection.instrument_id).toBe(first.selection.instrument_id);
    await expect(page.locator('.source-banner')).toContainText('RECORDED');
    await expect(page.getByTestId('replay-step')).toBeEnabled();
  } finally {
    release();
    await drainRoutes();
    await page.close();
    await second.close();
  }
});
