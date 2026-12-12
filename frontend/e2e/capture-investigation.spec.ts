import { expect, test } from '@playwright/test';
import type { APIRequestContext, Page, Request, Response } from '@playwright/test';
import type { Catalog, Frame } from '../src/api';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';
import type { RecordingsResponse } from '../src/workflow-api';
import { drainRoutes, routeGate, trackedRoute } from './route-lifecycle';

// Only the normal, offline demo is required. Fault cases hold or forward genuine
// backend responses; no event, frame, source, clock or application state is seeded.
type Envelope = {
  session_id: string;
  event_index: string;
  ingest_ordinal: string;
  clock_id: string;
  key: { instrument_id: string; channel: string };
  payload: Record<string, unknown>;
  [key: string]: unknown;
};
type History = { generation: string; cursor: string; events: Envelope[]; truncated: boolean };
type Creation = { frame: Frame } | { error: unknown };
type Write = { page: Page; method: string; path: string; body: unknown };
type Ledger = {
  pages: Set<Page>;
  creates: Map<Request, { page: Page; body: unknown; result: Promise<Creation> }>;
  writes: Write[];
  history: { page: Page; request: Request }[];
};
const ledgers = new WeakMap<Page, Ledger>();
const readPosts: Readonly<Record<string, true>> = {
  '/api/v1/market-data': true, '/api/v1/visualization': true, '/api/v1/visualization/ack': true,
  '/api/v1/ladder': true, '/api/v1/candles': true, '/api/v1/positioning': true, '/api/v1/costs': true,
  '/api/v1/proposal-risk': true, '/api/v1/paper/query': true, '/api/v1/paper/runs': true,
  '/api/v1/paper/archive': true, '/api/v1/journal/query': true, '/api/v1/alerts/query': true,
  '/api/v1/alerts/evidence': true, '/api/v1/context': true, '/api/v1/research/query': true,
};
const pathOf = (request: Request) => new URL(request.url()).pathname;
const docket = (page: Page) => page.getByRole('region', { name: 'Event docket', exact: true });
const rows = (page: Page) => docket(page).locator('button[data-delivery][data-event-index]');
const queryStatus = (page: Page) => docket(page).getByTestId('event-query-status');
const seekInput = (page: Page) => page.getByRole('textbox', { name: 'Seek delivery', exact: true });

async function body<T>(pending: Promise<Response>): Promise<T> {
  const response = await pending;
  expect(response.ok(), `${response.status()} ${response.url()}: ${await response.text()}`).toBe(true);
  return await response.json() as T;
}

function observe(page: Page, ledger: Ledger) {
  ledger.pages.add(page);
  ledgers.set(page, ledger);
  page.on('request', request => {
    const path = pathOf(request);
    const method = request.method();
    const decoded: unknown = request.postData() === null ? null : request.postDataJSON();
    if (path === '/api/v1/sessions' && method === 'POST') {
      // Register at request start, including its decoded input, before headers or
      // body arrival. A failed create is retained without an unhandled rejection.
      const result = (async (): Promise<Creation> => {
        try {
          const response = await request.response();
          if (response?.status() !== 201) throw new Error(`Session creation: ${response?.status() ?? 'no response'}`);
          const frame = await response.json() as Frame;
          expect(frame.session_id).toMatch(/^[0-9a-f]{32}$/);
          return { frame };
        } catch (error) { return { error }; }
      })();
      ledger.creates.set(request, { page, body: decoded, result });
    }
    if (path === '/api/v1/history' && method === 'GET') ledger.history.push({ page, request });
    if (path.startsWith('/api/v1/') && !['GET', 'HEAD', 'OPTIONS'].includes(method)
      && !(method === 'POST' && readPosts[path])) {
      ledger.writes.push({ page, method, path, body: decoded });
    }
  });
}

test.beforeEach(async ({ page }) => {
  observe(page, { pages: new Set(), creates: new Map(), writes: [], history: [] });
});

async function confirmAbsent(request: APIRequestContext, owned: ReadonlySet<string>) {
  const response = await request.get('/api/v1/sessions', fixtureHttp);
  expect(response.ok()).toBe(true);
  const listed = await response.json() as { sessions: { id: string }[] };
  expect(listed.sessions.filter(session => owned.has(session.id))).toEqual([]);
}

test.afterEach(async ({ page, request }) => {
  const ledger = ledgers.get(page)!;
  const errors: unknown[] = [];
  // Map iteration includes starts registered while earlier responses settle.
  for (const creation of ledger.creates.values()) await creation.result;
  for (const document of ledger.pages) {
    try { await drainRoutes(document); } catch (error) { errors.push(error); }
    try { await document.close(); } catch (error) { errors.push(error); }
  }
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
  try { await confirmAbsent(request, owned); } catch (error) { errors.push(error); }
  if (errors.length) throw new AggregateError(errors, `Capture investigation teardown: ${errors.map(String).join('; ')}`);
});

async function openDemo(page: Page, bootstrapInstrument = false) {
  const catalog = await readFixtureCatalog(page.request);
  const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
  if (!source) throw new Error('The actual backend must provide its ready offline synthetic demo');
  const created = page.waitForResponse(response => pathOf(response.request()) === '/api/v1/sessions'
    && response.request().method() === 'POST');
  const streamed = page.waitForEvent('websocket', {
    predicate: socket => new URL(socket.url()).pathname === '/api/v1/stream',
  }).then(async socket => {
    const received = await socket.waitForEvent('framereceived', {
      predicate: event => (JSON.parse(event.payload.toString()) as Frame).type === 'frame',
    });
    return { url: new URL(socket.url()), frame: JSON.parse(received.payload.toString()) as Frame };
  });
  await page.goto(`/?source=${encodeURIComponent(source.id)}`);
  let frame = await body<Frame>(created);
  expect(frame.source.id).toBe(source.id);
  expect(frame.source.synthetic).toBe(true);
  expect(frame.status).toBe('paused');
  expect(BigInt(frame.replay!.cursor.delivery_index)).toBeGreaterThan(0n);
  expect(BigInt(frame.replay!.cursor.delivery_index)).toBeLessThanOrEqual(BigInt(frame.replay!.total_deliveries));
  const creationResponse = await created;
  const creation = ledgers.get(page)!.creates.get(creationResponse.request())!;
  expect(creation.page).toBe(page);
  expect(creation.body).toEqual(creationResponse.request().postDataJSON());
  expect(creation.body).toMatchObject({ mode: 'demo', source_id: source.id });
  const owner = await streamed;
  expect(owner.url.host).toBe(new URL(page.url()).host);
  expect(owner.url.searchParams.get('session_id')).toBe(frame.session_id);
  expect(owner.frame).toMatchObject({ session_id: frame.session_id, generation: frame.generation,
    source: frame.source, selection: frame.selection, status: frame.status, replay: frame.replay });
  await expect(page.locator('.status')).toContainText('Connected');
  await expect(seekInput(page)).toBeEnabled();
  await expect(page.locator('.replay-controls .cursor')).toHaveText(`${frame.replay!.cursor.delivery_index} / ${frame.replay!.total_deliveries} · ${frame.replay!.speed}×`);
  if (bootstrapInstrument) {
    // The demo's bootstrap includes book/gap/trade evidence for its first
    // Binance spot product. Resolve its real ID from the selected catalog and
    // select it through the ordinary picker, never through an injected store.
    const metadata = await page.request.get(`/api/v1/instruments?source_id=${encodeURIComponent(source.id)}&include_sources=false`, fixtureHttp);
    expect(metadata.ok()).toBe(true);
    const instruments = (await metadata.json() as Catalog).instruments;
    const instrument = instruments.find(item => item.venue === 'binance-global' && item.base.ticker === 'BTC' && item.market_type === 'spot');
    if (!instrument) throw new Error('The standard demo must expose its Binance BTC spot bootstrap instrument');
    if (frame.selection.instrument_id !== instrument.instrument_id) {
      await page.locator('summary').filter({ hasText: /^Watchlist$/ }).click();
      await page.getByLabel('Search instruments', { exact: true }).fill(instrument.instrument_id);
      const selected = page.waitForResponse(response => pathOf(response.request()) === '/api/v1/subscriptions'
        && response.request().method() === 'POST');
      await page.getByTitle(instrument.instrument_id, { exact: true }).click();
      frame = await body<Frame>(selected);
      expect(frame.selection.instrument_id).toBe(instrument.instrument_id);
    }
  }
  await unchangedOwner(page, frame);
  return frame;
}

async function discover(page: Page, name: 'Recording library' | 'Delivery transport' | 'Event docket') {
  await page.getByRole('button', { name: 'Function directory', exact: true }).click();
  const directory = page.getByRole('dialog', { name: 'Function directory', exact: true });
  const search = directory.getByRole('combobox', { name: 'Search functions', exact: true });
  await search.fill(name);
  await expect(directory.getByRole('option', { name, exact: true })).toBeVisible();
  await search.press('Enter');
  await expect(directory).toBeHidden();
}

async function seek(page: Page, delivery: string) {
  await expect(seekInput(page)).toBeEnabled();
  await seekInput(page).fill(delivery);
  return commitSeek(page, delivery);
}

async function commitSeek(page: Page, delivery: string) {
  // Do not refill the form here: pointer, keyboard and docket staging must
  // commit the draft they actually produced, not a repaired test-side value.
  await expect(seekInput(page)).toHaveValue(delivery);
  const sought = page.waitForResponse(response => pathOf(response.request()) === '/api/v1/replay'
    && response.request().postDataJSON().action === 'seek');
  await page.getByRole('button', { name: 'Seek', exact: true }).click();
  const frame = await body<Frame>(sought);
  const response = await sought;
  expect(response.request().postDataJSON()).toMatchObject({ action: 'seek', delivery_index: delivery, session_id: frame.session_id });
  expect(frame.replay!.cursor.delivery_index).toBe(delivery);
  await expect(page.locator('.replay-controls .cursor')).toHaveText(`${delivery} / ${frame.replay!.total_deliveries} · ${frame.replay!.speed}×`);
  await expect(seekInput(page)).toBeEnabled();
  return frame;
}

async function admittedDemo(page: Page) {
  await openDemo(page, true);
  await discover(page, 'Delivery transport');
  const frame = await seek(page, '16');
  await discover(page, 'Event docket');
  await expect(docket(page)).toBeVisible();
  await expect(docket(page).getByRole('button', { name: 'Read event window', exact: true })).toBeEnabled();
  return frame;
}

async function startWindow(page: Page, start: string, end: string, limit = '100') {
  await expect(docket(page).getByRole('button', { name: 'Read event window', exact: true })).toBeEnabled();
  await docket(page).getByRole('textbox', { name: 'Start delivery', exact: true }).fill(start);
  await docket(page).getByRole('textbox', { name: 'End delivery', exact: true }).fill(end);
  await docket(page).getByLabel('Event limit', { exact: true }).fill(limit);
  await docket(page).getByRole('button', { name: 'Read event window', exact: true }).click();
}

async function readWindow(page: Page, frame: Frame, start = '1', end = '16', limit = 100) {
  const ledger = ledgers.get(page)!;
  const first = ledger.history.length;
  // Observe the response immediately: preparation can fail before the waiter is
  // awaited. Keep either failure observable without a teardown-time rejection.
  const finished = body<History>(page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.pathname === '/api/v1/history' && response.request().method() === 'GET'
      && url.searchParams.get('session_id') === frame.session_id
      && url.searchParams.get('generation') === frame.generation
      && url.searchParams.get('start_delivery') === end && url.searchParams.get('end_delivery') === end;
  })).then(value => ({ value }), (error: unknown) => ({ error }));
  await startWindow(page, start, end, String(limit));
  const outcome = await finished;
  if ('error' in outcome) throw outcome.error;
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'complete');
  const requests = ledger.history.slice(first).filter(item => item.page === page).map(item => item.request);
  expect(requests).toHaveLength(Number(BigInt(end) - BigInt(start) + 1n));
  const singletons: { delivery: string; data: History }[] = [];
  let remaining = limit;
  for (const [index, request] of requests.entries()) {
    const delivery = (BigInt(start) + BigInt(index)).toString();
    const url = new URL(request.url());
    expect(request.method()).toBe('GET');
    expect(request.postData()).toBeNull();
    expect(Object.fromEntries(url.searchParams)).toEqual({
      session_id: frame.session_id, generation: frame.generation,
      start_delivery: delivery, end_delivery: delivery, limit: String(remaining),
    });
    const response = await request.response();
    expect(response?.ok()).toBe(true);
    const data = await response!.json() as History;
    expect(data.generation).toBe(frame.generation);
    expect(data.cursor).toBe(frame.replay!.cursor.delivery_index);
    expect(data.truncated).toBe(false);
    expect(data.events.every(event => event.key.instrument_id === frame.selection.instrument_id)).toBe(true);
    remaining -= data.events.length;
    singletons.push({ delivery, data });
  }
  const expected = singletons.flatMap(({ delivery, data }) => data.events.map(event => ({ delivery, event })));
  await expect(rows(page)).toHaveCount(expected.length);
  for (const [index, item] of expected.entries()) {
    await expect(rows(page).nth(index)).toHaveAttribute('data-delivery', item.delivery);
    await expect(rows(page).nth(index)).toHaveAttribute('data-event-index', item.event.event_index);
  }
  return { singletons, expected, requests };
}

async function exactSelection(page: Page, index: number, event: Envelope, keyboard = false) {
  const row = rows(page).nth(index);
  if (keyboard) { await row.focus(); await row.press('Enter'); } else await row.click();
  await expect(row).toHaveAttribute('aria-pressed', 'true');
  const exact = docket(page).locator('details').filter({ has: page.getByText('Exact event envelope', { exact: true }) });
  if (await exact.getAttribute('open') === null) await exact.locator(':scope > summary').click();
  const json = docket(page).getByTestId('exact-event-envelope');
  await expect(json).toBeVisible();
  expect(JSON.parse(await json.innerText())).toEqual(event);
}

async function unchangedOwner(page: Page, frame: Frame) {
  const response = await page.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp);
  expect(response.ok()).toBe(true);
  const current = await response.json() as Frame;
  expect(current).toMatchObject({ session_id: frame.session_id, generation: frame.generation,
    source: frame.source, selection: frame.selection, status: 'paused' });
  expect(current.replay!.cursor).toEqual(frame.replay!.cursor);
}

test('discovery, library search and catalog inspection do not mutate or read event history', async ({ page }) => {
  const frame = await openDemo(page);
  const ledger = ledgers.get(page)!;
  const writes = [...ledger.writes];
  const listed = page.waitForResponse(response => pathOf(response.request()) === '/api/v1/recordings'
    && response.request().method() === 'GET');
  await discover(page, 'Recording library');
  const listing = await body<RecordingsResponse>(listed);
  const library = page.getByRole('region', { name: 'Recordings', exact: true });
  await expect(library).toBeVisible();
  await expect(library.getByRole('searchbox', { name: 'Search recordings', exact: true })).toBeFocused();
  await expect(library.getByRole('button', { name: 'Record selected instrument', exact: true })).toBeDisabled();
  await expect(library.getByRole('button', { name: 'Stop recording', exact: true })).toBeDisabled();
  if (!listing.recordings.length) await expect(library).toContainText('No managed recordings.');
  await library.getByRole('searchbox', { name: 'Search recordings', exact: true }).fill('no-such-recording-investigation');
  await expect(library.locator('.native-recording-row')).toHaveCount(0);
  await library.getByRole('searchbox', { name: 'Search recordings', exact: true }).fill('');
  await library.getByLabel('Filter recordings', { exact: true }).selectOption('managed');
  await expect(library.locator('.native-recording-row')).toHaveCount(listing.recordings.length);
  for (const [index, recording] of listing.recordings.entries()) {
    const row = library.locator('.native-recording-row').nth(index);
    // Sorting is presentation-only: resolve the row by its native human label.
    const matching = library.locator('.native-recording-row').filter({ has: page.getByRole('button', { name: `Inspect ${recording.label}`, exact: true }) });
    await expect(row).toBeVisible();
    await matching.getByRole('button', { name: `Inspect ${recording.label}`, exact: true }).click();
    await expect(library.getByRole('region', { name: 'Recording details', exact: true })).toContainText(recording.label);
  }
  const refresh = page.waitForResponse(response => pathOf(response.request()) === '/api/v1/recordings'
    && response.request().method() === 'GET');
  await library.getByRole('button', { name: 'Refresh recordings', exact: true }).click();
  await body<RecordingsResponse>(refresh);
  await discover(page, 'Delivery transport');
  await expect(page.getByRole('slider', { name: 'Preview delivery', exact: true })).toBeVisible();
  await discover(page, 'Event docket');
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'idle');
  await expect(rows(page)).toHaveCount(0);
  await expect(docket(page).getByRole('button', { name: 'Read event window', exact: true })).toBeEnabled();
  await expect(docket(page).getByTestId('docket-admission')).toHaveText(`D${frame.replay!.cursor.delivery_index}`);
  expect(ledger.history).toHaveLength(0);
  expect(ledger.writes).toEqual(writes);
  expect(ledger.creates.size).toBe(1);
  await unchangedOwner(page, frame);
});

test('pointer and native keyboard preview are read-only until the exact shared Seek commits', async ({ page }) => {
  const initial = await openDemo(page);
  await discover(page, 'Delivery transport');
  const ledger = ledgers.get(page)!;
  const writes = ledger.writes.length;
  const slider = page.getByRole('slider', { name: 'Preview delivery', exact: true });
  const box = await slider.boundingBox();
  if (!box) throw new Error('Preview delivery must have real pointer geometry');
  await page.mouse.move(box.x + box.width * 0.2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
  await page.mouse.up();
  const pointerTarget = await seekInput(page).inputValue();
  expect(BigInt(pointerTarget)).toBeGreaterThan(0n);
  expect(BigInt(pointerTarget)).toBeLessThan(BigInt(initial.replay!.total_deliveries));
  expect(ledger.writes).toHaveLength(writes);
  await unchangedOwner(page, initial);
  const pointerFrame = await commitSeek(page, pointerTarget);
  expect(ledger.writes.slice(writes).map(item => item.path)).toEqual(['/api/v1/replay']);
  await slider.focus();
  await slider.press('End');
  await expect(seekInput(page)).toHaveValue(pointerFrame.replay!.total_deliveries);
  await slider.press('Home');
  await expect(seekInput(page)).toHaveValue('0');
  await slider.press('ArrowRight');
  await slider.press('ArrowRight');
  await expect(seekInput(page)).toHaveValue('2');
  await slider.press('ArrowLeft');
  await expect(seekInput(page)).toHaveValue('1');
  expect(ledger.writes).toHaveLength(writes + 1);
  await unchangedOwner(page, pointerFrame);
  const keyboardFrame = await commitSeek(page, await seekInput(page).inputValue());
  expect(keyboardFrame.generation).not.toBe(pointerFrame.generation);
  expect(ledger.writes.slice(writes).map(item => item.path)).toEqual(['/api/v1/replay', '/api/v1/replay']);
  expect(ledger.history).toHaveLength(0);
  expect(ledger.creates.size).toBe(1);
});

test('an out-of-bounds target cannot submit and a subsequent valid target remains usable', async ({ page }) => {
  const initial = await openDemo(page);
  await discover(page, 'Delivery transport');
  const ledger = ledgers.get(page)!;
  const writes = [...ledger.writes];
  const invalid = (BigInt(initial.replay!.total_deliveries) + 1n).toString();
  await seekInput(page).fill(invalid);
  await expect(seekInput(page)).toHaveValue(invalid);
  await expect(page.getByRole('button', { name: 'Seek', exact: true })).toBeDisabled();
  await seekInput(page).press('Enter');
  await expect(seekInput(page)).toBeFocused();
  await expect(seekInput(page)).toHaveValue(invalid);
  await unchangedOwner(page, initial);
  expect(ledger.writes).toEqual(writes);
  expect(ledger.history).toHaveLength(0);
  await seekInput(page).fill('1');
  await expect(page.getByRole('button', { name: 'Seek', exact: true })).toBeEnabled();
  await expect(seekInput(page)).toBeFocused();
  expect(ledger.writes).toEqual(writes);
  const admitted = await commitSeek(page, '1');
  expect(admitted.session_id).toBe(initial.session_id);
  expect(admitted.generation).not.toBe(initial.generation);
  await unchangedOwner(page, admitted);
  expect(ledger.writes.slice(writes.length).map(item => item.path)).toEqual(['/api/v1/replay']);
  expect(ledger.history).toHaveLength(0);
  expect(ledger.creates.size).toBe(1);
});

test('finite singleton history preserves native order, empty deliveries and exact read-only envelopes', async ({ page }) => {
  const frame = await admittedDemo(page);
  const ledger = ledgers.get(page)!;
  const writes = [...ledger.writes];
  const window = await readWindow(page, frame);
  const requests = ledger.history.length;
  expect(window.expected.length).toBeGreaterThan(1);
  expect(window.singletons.some(singleton => singleton.data.events.length === 0)).toBe(true);
  // The selected Binance BTC bootstrap occupies D1–D12; D13–D16 belong
  // to another primary. Match actual native payloads, not a generic type tag.
  expect(window.singletons.slice(0, 12).every(singleton => singleton.data.events.length > 0)).toBe(true);
  expect(window.singletons.slice(12).map(singleton => singleton.data.events)).toEqual([[], [], [], []]);
  const trade = window.expected.findIndex(item => 'trade_id' in item.event.payload);
  const gap = window.expected.findIndex(item => 'affected_streams' in item.event.payload);
  expect(trade).toBeGreaterThanOrEqual(0);
  expect(gap).toBeGreaterThanOrEqual(0);
  expect(window.expected[trade].delivery).toBe('11');
  expect(window.expected[gap].delivery).toBe('4');
  await exactSelection(page, trade, window.expected[trade].event, true);
  await exactSelection(page, gap, window.expected[gap].event);
  await docket(page).getByLabel('Filter events', { exact: true }).selectOption('Trade');
  const actualTrades = window.expected.filter(item => 'trade_id' in item.event.payload);
  await expect(rows(page)).toHaveCount(actualTrades.length);
  await exactSelection(page, 0, actualTrades[0].event, true);
  await docket(page).getByLabel('Filter events', { exact: true }).selectOption('all');
  await expect(rows(page)).toHaveCount(window.expected.length);
  expect(ledger.history).toHaveLength(requests);
  expect(ledger.writes).toEqual(writes);
  await unchangedOwner(page, frame);
  const empty = window.singletons.find(singleton => singleton.data.events.length === 0)!;
  await readWindow(page, frame, empty.delivery, empty.delivery);
  await expect(rows(page)).toHaveCount(0);
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'complete');
  await expect(docket(page).getByRole('region', { name: 'Selected event envelope', exact: true })).toHaveCount(0);
  expect(ledger.writes).toEqual(writes);
});

test('an aggregate event limit stops at the actual singleton cut without silently reading its suffix', async ({ page }) => {
  const frame = await admittedDemo(page);
  const ledger = ledgers.get(page)!;
  const before = ledger.history.length;
  const writes = [...ledger.writes];
  await startWindow(page, '1', '16', '1');
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'incomplete');
  const requests = ledger.history.slice(before).map(item => item.request);
  expect(requests).toHaveLength(1);
  const response = await requests[0].response();
  expect(response?.ok()).toBe(true);
  const actual = await response!.json() as History;
  expect(actual.events).toHaveLength(1);
  expect(new URL(requests[0].url()).searchParams.get('limit')).toBe('1');
  await expect(rows(page)).toHaveCount(actual.events.length);
  await expect(queryStatus(page)).toContainText('last examined D1');
  await expect(queryStatus(page)).toContainText('Unexamined suffix: D2–D16');
  await exactSelection(page, 0, actual.events[0], true);
  expect(ledger.history).toHaveLength(before + 1);
  expect(ledger.writes).toEqual(writes);
  await unchangedOwner(page, frame);
  await readWindow(page, frame);
});

test('zero admission and a generation rewind revoke old history without automatically querying', async ({ page }) => {
  const bootstrap = await openDemo(page, true);
  await discover(page, 'Delivery transport');
  const initial = await seek(page, '0');
  expect(initial.session_id).toBe(bootstrap.session_id);
  expect(initial.generation).not.toBe(bootstrap.generation);
  await unchangedOwner(page, initial);
  const ledger = ledgers.get(page)!;
  const writes = [...ledger.writes];
  await discover(page, 'Event docket');
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'unavailable');
  await expect(docket(page).getByRole('button', { name: 'Read event window', exact: true })).toBeDisabled();
  expect(ledgers.get(page)!.history).toHaveLength(0);
  expect(ledger.writes).toEqual(writes);
  await unchangedOwner(page, initial);
  await discover(page, 'Delivery transport');
  const admitted = await seek(page, '16');
  await discover(page, 'Event docket');
  const window = await readWindow(page, admitted);
  await exactSelection(page, 0, window.expected[0].event);
  // Leave a distinct read-only draft behind as well as a selected envelope.
  // Neither may require a reset gesture after the native generation changes.
  await docket(page).getByRole('textbox', { name: 'Start delivery', exact: true }).fill('9');
  await docket(page).getByRole('textbox', { name: 'End delivery', exact: true }).fill('12');
  await docket(page).getByLabel('Event limit', { exact: true }).fill('7');
  const count = ledgers.get(page)!.history.length;
  const reset = await seek(page, '0');
  expect(reset.session_id).toBe(initial.session_id);
  expect(reset.generation).not.toBe(admitted.generation);
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'unavailable');
  await expect(rows(page)).toHaveCount(0);
  await expect(docket(page).getByRole('region', { name: 'Selected event envelope', exact: true })).toHaveCount(0);
  await expect(docket(page).getByRole('button', { name: 'Read event window', exact: true })).toBeDisabled();
  expect(ledgers.get(page)!.history).toHaveLength(count);
  const current = await seek(page, '16');
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'idle');
  await expect(rows(page)).toHaveCount(0);
  await expect(docket(page).getByRole('region', { name: 'Selected event envelope', exact: true })).toHaveCount(0);
  await expect(docket(page).getByRole('textbox', { name: 'Start delivery', exact: true })).toHaveValue('5');
  await expect(docket(page).getByRole('textbox', { name: 'End delivery', exact: true })).toHaveValue('16');
  await expect(docket(page).getByLabel('Event limit', { exact: true })).toHaveValue('100');
  await expect(docket(page).getByRole('button', { name: 'Read event window', exact: true })).toBeEnabled();
  expect(ledgers.get(page)!.history).toHaveLength(count);
  const currentWrites = [...ledger.writes];
  const fresh = await readWindow(page, current, '3', '8', 25);
  await exactSelection(page, 0, fresh.expected[0].event);
  expect(ledger.writes).toEqual(currentWrites);
  await unchangedOwner(page, current);
  expect(current.generation).not.toBe(admitted.generation);
  expect(ledgers.get(page)!.creates.size).toBe(1);
});

test('a held obsolete real history GET is cancelled and cannot repopulate the rewound generation', async ({ page }) => {
  const frame = await admittedDemo(page);
  const { promise: gate, resolve: release } = routeGate(page);
  const { promise: captured, resolve: capture } = Promise.withResolvers<{ request: Request; data: History }>();
  const { promise: settled, resolve: settle } = Promise.withResolvers<void>();
  await trackedRoute(page, '**/api/v1/history?*', async route => {
    const response = await route.fetch();
    const data = await response.json() as History;
    capture({ request: route.request(), data });
    await gate;
    try { await route.fulfill({ response }); } finally { settle(); }
  }, { times: 1 });
  try {
    const first = ledgers.get(page)!.history.length;
    await startWindow(page, '1', '16');
    const held = await captured;
    expect(held.data.generation).toBe(frame.generation);
    expect(held.data.events.length).toBeGreaterThan(0);
    await expect(queryStatus(page)).toHaveAttribute('data-state', 'reading');
    const cancelled = page.waitForEvent('requestfailed', { predicate: request => request === held.request });
    const rewound = await seek(page, '0');
    expect(rewound.generation).not.toBe(frame.generation);
    await cancelled;
    expect(held.request.failure()?.errorText).toMatch(/abort|cancel/i);
    release();
    await settled;
    await expect(queryStatus(page)).toHaveAttribute('data-state', 'unavailable');
    await expect(rows(page)).toHaveCount(0);
    expect(ledgers.get(page)!.history).toHaveLength(first + 1);
    const current = await seek(page, '16');
    const fresh = await readWindow(page, current);
    await exactSelection(page, 0, fresh.expected[0].event);
  } finally { release(); await drainRoutes(page); }
});

test('a genuine native history generation error is not reported as empty and explicit reread recovers', async ({ page }) => {
  const frame = await admittedDemo(page);
  const current = await seek(page, '16');
  expect(current.generation).not.toBe(frame.generation);
  const { promise: failed, resolve: failedResponse } = Promise.withResolvers<{ status: number; detail: string }>();
  await trackedRoute(page, '**/api/v1/history?*', async route => {
    // Ask the actual backend with this owner's obsolete generation, then relay
    // its unmodified 409 body. This is a real read error, not synthetic JSON.
    const url = new URL(route.request().url());
    url.searchParams.set('generation', frame.generation);
    const response = await route.fetch({ url: url.toString() });
    const error = await response.json() as { detail: string };
    failedResponse({ status: response.status(), detail: error.detail });
    await route.fulfill({ response });
  }, { times: 1 });
  const writes = [...ledgers.get(page)!.writes];
  const count = ledgers.get(page)!.history.length;
  await startWindow(page, '1', '16');
  const error = await failed;
  expect(error.status).toBe(409);
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'error');
  const alert = docket(page).getByRole('alert');
  await expect(alert).toContainText('The requested event window could not be read because the active session generation changed.');
  await expect(alert).toContainText('This does not mean the window is empty or has no events.');
  await expect(alert).toContainText('Read the event window again explicitly; no automatic retry was attempted.');
  await expect(docket(page)).not.toContainText(error.detail);
  await expect(queryStatus(page)).toContainText('Incomplete event window');
  await expect(queryStatus(page)).toContainText('requested D1–D16 · last examined none · complete through none.');
  await expect(queryStatus(page)).toContainText('Unexamined suffix: D1–D16.');
  await expect(queryStatus(page)).not.toContainText('No matching primary-instrument envelopes');
  const diagnostics = docket(page).locator('details').filter({ has: page.getByText('Event read diagnostics', { exact: true }) });
  await diagnostics.locator(':scope > summary').click();
  await expect(diagnostics.locator('pre')).toBeVisible();
  expect(JSON.parse(await diagnostics.locator('pre').innerText())).toMatchObject({
    read_error: `HTTP ${error.status}: ${error.detail}`,
    window_reason: `HTTP ${error.status}: ${error.detail}`,
  });
  await diagnostics.locator(':scope > summary').click();
  await expect(docket(page)).not.toContainText(error.detail);
  await expect(rows(page)).toHaveCount(0);
  expect(ledgers.get(page)!.history).toHaveLength(count + 1);
  expect(ledgers.get(page)!.writes).toEqual(writes);
  await unchangedOwner(page, current);
  expect(ledgers.get(page)!.history).toHaveLength(count + 1);
  const recovered = await readWindow(page, current);
  expect(recovered.expected.length).toBeGreaterThan(0);
  await expect(alert).toHaveCount(0);
  expect(ledgers.get(page)!.history).toHaveLength(count + 17);
  expect(ledgers.get(page)!.writes).toEqual(writes);
});

test('contextual lenses retain exact evidence and staging hands off to one explicit seek owner', async ({ page }) => {
  const frame = await admittedDemo(page);
  const window = await readWindow(page, frame);
  const index = window.expected.findIndex(item => 'affected_streams' in item.event.payload);
  expect(index).toBeGreaterThanOrEqual(0);
  const selected = window.expected[index];
  await exactSelection(page, index, selected.event, true);
  const ledger = ledgers.get(page)!;
  const writes = [...ledger.writes];
  const reads = ledger.history.length;
  for (const view of ['Resting', 'Executed'] as const) {
    await docket(page).getByRole('button', { name: `Inspect ${view}`, exact: true }).click();
    await expect(page.getByRole('main', { name: 'Microstructure', exact: true })).toBeVisible();
    await expect(page.getByRole('tablist', { name: 'Chart workspace', exact: true })
      .getByRole('tab', { name: view, exact: true })).toHaveAttribute('aria-selected', 'true');
    await expect(docket(page)).toBeVisible();
    expect(JSON.parse(await docket(page).getByTestId('exact-event-envelope').innerText())).toEqual(selected.event);
  }
  await unchangedOwner(page, frame);
  expect(ledger.writes).toEqual(writes);
  expect(ledger.history).toHaveLength(reads);
  await docket(page).getByRole('button', { name: 'Stage delivery for seek', exact: true }).click();
  await expect(page.getByRole('main', { name: 'Capture & Replay', exact: true })).toBeVisible();
  await expect(seekInput(page)).toHaveValue(selected.delivery);
  await expect(seekInput(page)).toBeFocused();
  await expect(page.getByRole('button', { name: 'Seek', exact: true })).toHaveCount(1);
  expect(ledger.writes).toEqual(writes);
  expect(ledger.history).toHaveLength(reads);
  await unchangedOwner(page, frame);
  const committed = await commitSeek(page, selected.delivery);
  expect(committed.session_id).toBe(frame.session_id);
  expect(committed.generation).not.toBe(frame.generation);
  expect(ledger.writes.slice(writes.length).map(item => item.path)).toEqual(['/api/v1/replay']);
  await expect(rows(page)).toHaveCount(0);
  await expect(queryStatus(page)).toHaveAttribute('data-state', 'idle');
  await expect(docket(page).getByRole('region', { name: 'Selected event envelope', exact: true })).toHaveCount(0);
  await expect(docket(page).getByRole('textbox', { name: 'Start delivery', exact: true })).toHaveValue('1');
  await expect(docket(page).getByRole('textbox', { name: 'End delivery', exact: true })).toHaveValue(selected.delivery);
  await expect(docket(page).getByLabel('Event limit', { exact: true })).toHaveValue('100');
  await expect(docket(page).getByRole('button', { name: 'Read event window', exact: true })).toBeEnabled();
  expect(ledger.history).toHaveLength(reads);
  const fresh = await readWindow(page, committed, '2', selected.delivery, 25);
  await exactSelection(page, 0, fresh.expected[0].event);
  expect(ledger.writes.slice(writes.length).map(item => item.path)).toEqual(['/api/v1/replay']);
  await unchangedOwner(page, committed);
});

test('independent document teardown closes only its confirmed owner and leaves the other docket usable', async ({ page, context, request }) => {
  const first = await admittedDemo(page);
  const firstWindow = await readWindow(page, first);
  await exactSelection(page, 0, firstWindow.expected[0].event);
  const ledger = ledgers.get(page)!;
  const other = await context.newPage();
  observe(other, ledger);
  const second = await admittedDemo(other);
  expect(second.session_id).not.toBe(first.session_id);
  expect(ledger.creates.size).toBe(2);
  const secondWrites = ledger.writes.filter(item => item.page === other);
  await page.close();
  // Observe automatic retirement without deleting or renewing the closed owner.
  // The normal bounded assertion window must leave the other owner present.
  await expect.poll(async () => {
    const response = await request.get('/api/v1/sessions', fixtureHttp);
    expect(response.ok()).toBe(true);
    const listed = await response.json() as { sessions: { id: string }[] };
    return listed.sessions
      .filter(session => session.id === first.session_id || session.id === second.session_id)
      .map(session => session.id);
  }).toEqual([second.session_id]);
  await other.bringToFront();
  await expect(other.locator('.status')).toContainText('Connected');
  await unchangedOwner(other, second);
  const survivingWindow = await readWindow(other, second);
  await exactSelection(other, 0, survivingWindow.expected[0].event, true);
  expect(ledger.writes.filter(item => item.page === other)).toEqual(secondWrites);
  expect(ledger.creates.size).toBe(2);
});

for (const width of [390, 320]) {
  test(`${width}px investigation discovery and preview remain reachable without operational writes`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const frame = await openDemo(page);
    const writes = [...ledgers.get(page)!.writes];
    await discover(page, 'Recording library');
    await expect(page.getByRole('searchbox', { name: 'Search recordings', exact: true })).toBeVisible();
    await discover(page, 'Delivery transport');
    const preview = page.getByRole('slider', { name: 'Preview delivery', exact: true });
    const admitted = frame.replay!.cursor.delivery_index;
    await expect(seekInput(page)).toHaveValue(admitted);
    await expect(preview).toHaveAttribute('aria-valuetext', `Delivery ${admitted} of ${frame.replay!.total_deliveries}`);
    const target = BigInt(admitted) < BigInt(frame.replay!.total_deliveries) ? (BigInt(admitted) + 1n).toString() : admitted;
    await preview.focus();
    await preview.press('ArrowRight');
    await expect(seekInput(page)).toHaveValue(target);
    await expect(preview).toHaveAttribute('aria-valuetext', `Delivery ${target} of ${frame.replay!.total_deliveries}`);
    await discover(page, 'Event docket');
    await expect(docket(page)).toBeVisible();
    await expect(queryStatus(page)).toHaveAttribute('data-state', 'idle');
    await expect(rows(page)).toHaveCount(0);
    await expect(docket(page).getByRole('button', { name: 'Read event window', exact: true })).toBeEnabled();
    await expect(docket(page).getByTestId('docket-admission')).toHaveText(`D${frame.replay!.cursor.delivery_index}`);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    expect(ledgers.get(page)!.writes).toEqual(writes);
    expect(ledgers.get(page)!.history).toHaveLength(0);
    await unchangedOwner(page, frame);
    await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
    await expect(page.getByRole('main', { name: 'Market', exact: true })).toBeVisible();
  });
}
