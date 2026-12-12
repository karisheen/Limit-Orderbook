import { expect, test, type Locator, type Page, type Request, type Response } from '@playwright/test';
import { MUTATION_TIMEOUT_MS, type Catalog, type Frame, type Instrument, type NativeMarketData } from '../src/api';
import type { PaperResponse, RecordingsResponse } from '../src/workflow-api';
import { drainRoutes, routeGate, trackedRoute } from './route-lifecycle';

// Ordinary offline production demo. Only transport receipts and document visibility
// are controlled: all displayed market/accounting bodies come from the native owner.
type Creation = { frame: Frame } | { error: unknown };
type Observation = {
  creates: Promise<Creation>[];
  requests: { method: string; path: string; input: unknown }[];
  frames: Map<string, Frame>;
  acks: { type: string; frame_id: string; browser_receive_to_paint_ms: number; stream: number }[];
  streams: { url: string; session_id: string | null; frames: string[]; closed: boolean; errors: string[] }[];
  failures: { method: string; url: string; error: string | null }[];
  admission?: { initial: Frame; frame: Frame; creates: number; streams: number };
};
const documents = new WeakMap<Page, Observation>();
const ownedPages = new WeakMap<Page, Page[]>();
const readPosts: Readonly<Record<string, true>> = {
  '/api/v1/market-data': true, '/api/v1/visualization': true, '/api/v1/visualization/ack': true,
  '/api/v1/ladder': true, '/api/v1/candles': true, '/api/v1/positioning': true,
  '/api/v1/costs': true, '/api/v1/proposal-risk': true, '/api/v1/paper/query': true,
  '/api/v1/paper/runs': true, '/api/v1/paper/archive': true, '/api/v1/journal/query': true,
  '/api/v1/alerts/query': true, '/api/v1/alerts/evidence': true, '/api/v1/context': true,
  '/api/v1/research/query': true,
};
const chartPaths: Readonly<Record<string, true>> = {
  '/api/v1/visualization': true, '/api/v1/visualization/ack': true, '/api/v1/ladder': true,
  '/api/v1/candles': true, '/api/v1/positioning': true,
};
const workflowPaths: Readonly<Record<string, true>> = {
  '/api/v1/paper/query': true, '/api/v1/recordings': true, '/api/v1/market-data': true,
};

// The existing production display bridge remains mounted across destinations.
// Exempt only its exact request schema and current native owner; an arbitrary
// /market-data POST is not permission for System to start another reader.
function marketRead(request: Observation['requests'][number], owner: Pick<Frame, 'session_id' | 'generation'>, limit: 1 | 2000) {
  if (request.method !== 'POST' || request.path !== '/api/v1/market-data'
    || typeof request.input !== 'object' || request.input === null || Array.isArray(request.input)) return false;
  const input = request.input as Record<string, unknown>;
  return Object.keys(input).length === 5
    && input.session_id === owner.session_id && input.generation === owner.generation
    && input.limit === limit
    && (limit === 1 ? input.after_delivery === '0' && input.after_event === -1
      : typeof input.after_delivery === 'string' && /^(0|[1-9]\d*)$/.test(input.after_delivery)
        && typeof input.after_event === 'number' && Number.isSafeInteger(input.after_event) && input.after_event >= -1);
}
function nextRetention(page: Page, owner: Pick<Frame, 'session_id' | 'generation'>) {
  return page.waitForResponse(response => {
    const request = response.request();
    return request.method() === 'POST' && pathOf(request) === '/api/v1/market-data'
      && marketRead({ method: request.method(), path: pathOf(request), input: request.postDataJSON() }, owner, 1);
  });
}
const pathOf = (request: Request) => new URL(request.url()).pathname;
const system = (page: Page) => page.getByRole('region', { name: 'System', exact: true });
const scope = (page: Page) => system(page).getByTestId('system-scope');
const readButton = (page: Page) => system(page).getByRole('button', { name: 'Read workflow evidence', exact: true });
const next = (page: Page, endpoint: string, method = 'POST') => page.waitForResponse(response =>
  pathOf(response.request()) === `/api/v1/${endpoint}` && response.request().method() === method);
const mutations = (page: Page) => documents.get(page)!.requests.filter(({ method, path }) =>
  path.startsWith('/api/v1/') && !['GET', 'HEAD', 'OPTIONS'].includes(method) && !(method === 'POST' && readPosts[path]));
const frameKey = (frame: Pick<Frame, 'session_id' | 'generation' | 'frame_id'>, frameId = frame.frame_id) =>
  `${frame.session_id}:${frame.generation}:${frameId}`;

function observe(page: Page) {
  const state: Observation = { creates: [], requests: [], frames: new Map(), acks: [], streams: [], failures: [] };
  documents.set(page, state);
  page.on('request', request => {
    const path = pathOf(request);
    state.requests.push({ method: request.method(), path, input: request.postData() === null ? null : request.postDataJSON() });
    if (path !== '/api/v1/sessions' || request.method() !== 'POST') return;
    state.creates.push((async (): Promise<Creation> => {
      try {
        const response = await request.response();
        if (response?.status() !== 201) throw new Error(`Native CREATE returned ${response?.status() ?? 'no response'}`);
        const frame = await response.json() as Frame;
        state.frames.set(frameKey(frame), frame);
        return { frame };
      } catch (error) { return { error }; }
    })());
  });
  page.on('requestfailed', request => state.failures.push({
    method: request.method(), url: request.url(), error: request.failure()?.errorText ?? null,
  }));
  page.on('websocket', socket => {
    const stream = state.streams.length;
    const receipt: Observation['streams'][number] = {
      url: socket.url(), session_id: new URL(socket.url()).searchParams.get('session_id'),
      frames: [], closed: false, errors: [],
    };
    state.streams.push(receipt);
    socket.on('socketerror', error => receipt.errors.push(error));
    socket.on('close', () => { receipt.closed = true; });
    socket.on('framereceived', ({ payload }) => {
      const frame = JSON.parse(payload.toString()) as Frame;
      if (frame.type === 'frame') {
        const key = frameKey(frame);
        state.frames.set(key, frame);
        receipt.frames.push(key);
      }
    });
    socket.on('framesent', ({ payload }) => {
      const message = JSON.parse(payload.toString()) as Observation['acks'][number];
      if (message.type === 'ack') state.acks.push({ ...message, stream });
    });
  });
}

test.beforeEach(async ({ page }) => {
  observe(page);
  ownedPages.set(page, [page]);
});
test.afterEach(async ({ page, request }) => {
  const pages = ownedPages.get(page)!;
  const errors: unknown[] = [];
  // Decode every CREATE before closing; close every document before any cleanup.
  const results = (await Promise.all(pages.map(document => Promise.all(documents.get(document)!.creates)))).flat();
  // Preserve the original single-action transport evidence on both ordinary and
  // controlled paths, including failed cold sockets and every native CREATE.
  for (const [index, document] of pages.entries()) {
    const state = documents.get(document)!;
    await test.info().attach(`system-document-${index + 1}-raw-receipts`, {
      body: JSON.stringify({
        requests: state.requests, failures: state.failures, streams: state.streams,
        creates: (await Promise.all(state.creates)).map(result =>
          'error' in result ? { error: String(result.error) } : result),
        frames: [...state.frames.values()], acks: state.acks, admission: state.admission,
      }),
      contentType: 'application/json',
    });
  }
  for (const document of pages) {
    try { await drainRoutes(document); } catch (error) { errors.push(error); }
    try { if (!document.isClosed()) await document.close(); } catch (error) { errors.push(error); }
  }
  const ids = new Set<string>();
  for (const result of results) {
    if ('error' in result) errors.push(result.error);
    else ids.add(result.frame.session_id);
  }
  // Observe production pagehide disposal before fallback cleanup can conceal it.
  try {
    await expect.poll(async () => {
      const response = await request.get('/api/v1/sessions');
      expect(response.ok()).toBe(true);
      const registry = await response.json() as { sessions: { id: string }[] };
      return registry.sessions.filter(session => ids.has(session.id)).map(session => session.id);
    }).toEqual([]);
  } catch (error) { errors.push(error); }
  for (const id of ids) {
    try {
      const response = await request.delete(`/api/v1/sessions/${id}`);
      expect(response.ok() || response.status() === 404).toBe(true);
    } catch (error) { errors.push(error); }
  }
  if (errors.length) throw new AggregateError(errors, 'System regression owner teardown');
});

async function body<T>(pending: Promise<Response>): Promise<T> {
  const response = await pending;
  expect(response.ok(), `${response.status()} ${response.url()}: ${await response.text()}`).toBe(true);
  return await response.json() as T;
}
async function openDemo(page: Page) {
  const response = await page.request.get('/api/v1/instruments');
  expect(response.ok()).toBe(true);
  const catalog = await response.json() as Catalog;
  const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
  if (!source) throw new Error('System regressions require the ready native offline demo');
  const created = next(page, 'sessions');
  await page.goto(`/?source=${encodeURIComponent(source.id)}`);
  const frame = await body<Frame>(created);
  expect(frame.source).toMatchObject({ id: source.id, mode: 'demo', synthetic: true, recording: false });
  expect(frame.status).toBe('paused');
  expect(frame.telemetry.ingestion).toEqual([]);
  await expect(page.locator('.status')).toContainText('Connected');
  await expect(page.getByTestId('replay-step')).toBeEnabled();
  return { frame, catalog };
}
async function navigate(page: Page, name: 'System' | 'Market' | 'Simulation') {
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name, exact: true }).click();
  await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
  if (name === 'System') await expect(system(page)).toBeVisible();
}
async function pivot(page: Page, name: 'Overview' | 'Channels' | 'Timing') {
  await system(page).getByRole('button', { name, exact: true }).click();
}
async function assertScope(page: Page, frame: Frame) {
  await expect(scope(page)).toHaveAttribute('data-session-id', frame.session_id);
  await expect(scope(page)).toHaveAttribute('data-generation', frame.generation);
  await expect(scope(page)).toHaveAttribute('data-source-id', frame.source.id);
  await expect(scope(page)).toHaveAttribute('data-primary-id', frame.selection.instrument_id ?? '');
  await expect(scope(page)).toContainText(frame.session_id.slice(0, 8));
  await expect(scope(page)).toContainText('Transport: Connected');
}
async function nativeOwner(page: Page, id: string) {
  const response = await page.request.get(`/api/v1/sessions/${id}`);
  expect(response.ok()).toBe(true);
  return await response.json() as Frame;
}
async function admitTimingOwner(page: Page, initial: Frame) {
  const state = documents.get(page)!;
  let admitted: Frame | undefined;
  // Admission is the only boundary allowed to select the established owner.
  // A CREATE or an open socket alone is not received-and-acknowledged evidence.
  await expect.poll(async () => {
    const displayed = await scope(page).evaluate(node => ({
      session_id: node.getAttribute('data-session-id')!,
      generation: node.getAttribute('data-generation')!,
      frame_id: node.getAttribute('data-frame-id')!,
      connected: node.textContent?.includes('Transport: Connected'),
    }));
    const key = frameKey(displayed);
    const frame = state.frames.get(key);
    if (!displayed.connected || !frame) return false;
    const stream = state.streams.findIndex(item =>
      !item.closed && item.errors.length === 0 && item.session_id === frame.session_id && item.frames.includes(key));
    if (stream < 0 || !state.acks.some(ack => ack.stream === stream &&
      state.streams[stream].frames.includes(frameKey(frame, ack.frame_id)))) return false;
    admitted = frame;
    return true;
  }).toBe(true);
  const frame = admitted!;
  state.admission = { initial, frame, creates: state.creates.length, streams: state.streams.length };
  if (frame.session_id !== initial.session_id) test.info().annotations.push({
    type: 'pre-admission transport replacement',
    description: `${initial.session_id} → ${frame.session_id}; original CREATE and socket receipts retained`,
  });
  const creates = await Promise.all(state.creates);
  expect(creates.some(result => 'frame' in result && result.frame.session_id === frame.session_id)).toBe(true);
  expect(frame.generation).toBe(initial.generation);
  expect(frame.source).toEqual(initial.source);
  expect(frame.selection).toEqual(initial.selection);
  expect(frame.status).toBe(initial.status);
  expect(frame.replay?.cursor).toEqual(initial.replay?.cursor);
  expect(frame.telemetry.ingestion).toEqual(initial.telemetry.ingestion);
  await assertScope(page, frame);
  return frame;
}
async function readWorkflow(page: Page) {
  const owner = {
    session_id: (await scope(page).getAttribute('data-session-id'))!,
    generation: (await scope(page).getAttribute('data-generation'))!,
  };
  const paper = next(page, 'paper/query');
  const recordings = next(page, 'recordings', 'GET');
  const market = nextRetention(page, owner);
  await readButton(page).click();
  const [account, capture, retention] = await Promise.all([
    body<PaperResponse>(paper), body<RecordingsResponse>(recordings), body<NativeMarketData>(market),
  ]);
  return { account, capture, retention };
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
async function configureSpot(page: Page) {
  const { catalog } = await openDemo(page);
  const instrument = catalog.instruments.find(item => item.venue === 'binance-global' && item.market_type === 'spot' && item.base.ticker === 'ETH');
  if (!instrument) throw new Error('Native demo ETH spot instrument required');
  const frame = await selectInstrument(page, instrument);
  const initial = next(page, 'paper/query');
  await navigate(page, 'Simulation');
  await body<PaperResponse>(initial);
  const paper = page.getByRole('tabpanel', { name: 'Paper', exact: true });
  for (const [label, value] of [
    ['Venue', instrument.venue], ['Asset ID', instrument.quote.asset_id], ['Starting available — exact', '1000.1234567890123456789'],
    ['Balance provenance', 'Explicit offline System regression allocation; not account funds'],
    ['Fee basis points — exact', '10'], ['Fee asset ID', instrument.quote.asset_id],
    ['Fee source / provenance', 'Explicit offline simulation fee assumption'],
    ['Feed latency (ns)', '0'], ['Decision latency (ns)', '0'], ['Order latency (ns)', '0'],
  ]) await paper.getByLabel(label, { exact: true }).fill(value);
  await paper.getByRole('combobox', { name: 'Fee instrument', exact: true }).selectOption(instrument.instrument_id);
  const wall = frame.book?.asof.receive_wall_ns;
  if (!wall) throw new Error('Native fee provenance requires source wall clock');
  await paper.getByLabel('Fee source date', { exact: true }).fill(new Date(Number(BigInt(wall) / 1_000_000n)).toISOString().slice(0, 10));
  await paper.getByRole('checkbox', { name: /^I explicitly intend a new run \/ fork/ }).check();
  const configured = next(page, 'paper/configure');
  await paper.getByRole('button', { name: 'Create new paper run', exact: true }).click();
  const account = await body<PaperResponse>(configured);
  expect(account.snapshot.run).not.toBeNull();
  await navigate(page, 'System');
  return { frame, catalog, account };
}
async function accountingMatches(page: Page, account: PaperResponse) {
  const accounting = system(page).getByTestId('system-accounting');
  await expect(accounting).toHaveAttribute('data-envelope-delivery', account.delivery_index);
  await expect(accounting).toHaveAttribute('data-accounting-delivery', account.snapshot.delivery_index);
  await expect(accounting).toHaveAttribute('data-run-id', account.snapshot.run!.run_id);
  await expect(accounting).toHaveAttribute('data-generation', account.generation);
  await expect(accounting).toHaveAttribute('data-session-id', account.session_id);
  for (const delivery of [account.snapshot.delivery_index, account.delivery_index]) {
    await expect(accounting.locator('dd, b').filter({ hasText: new RegExp(`^D${delivery}(?: ·|$)`) }).first()).toBeVisible();
  }
  await expect(accounting).toContainText('Accounting prefix');
  await expect(accounting).toContainText('Market envelope');
}
async function fitsViewport(locator: Locator) {
  await locator.scrollIntoViewIfNeeded();
  expect(await locator.evaluate(node => {
    const rect = node.getBoundingClientRect();
    return rect.left >= -1 && rect.right <= window.innerWidth + 1;
  })).toBe(true);
}

async function tabTo(page: Page, target: Locator, maxTabs: number, key: 'Tab' | 'Shift+Tab' = 'Tab') {
  for (let step = 0; step < maxTabs && !await target.evaluate(node => node === document.activeElement); step++) {
    await page.keyboard.press(key);
    expect(await system(page).evaluate(node => node.contains(document.activeElement)),
      'Keyboard traversal must stay within System until its intended target').toBe(true);
  }
  await expect(target).toBeFocused();
}


test('System pivots retain sealed native scope and distinguish absent ingestion from measured zero at desktop and 390px', async ({ page }) => {
  const { frame } = await openDemo(page);
  const writes = [...mutations(page)];
  await navigate(page, 'System');
  const state = documents.get(page)!;
  const start = state.requests.length;
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await assertScope(page, frame);
    const overview = system(page).getByRole('button', { name: 'Overview', exact: true });
    const channels = system(page).getByRole('button', { name: 'Channels', exact: true });
    const timing = system(page).getByRole('button', { name: 'Timing', exact: true });
    await overview.focus();
    await overview.press('Enter');
    const filing = system(page).getByText('Exact filing scope & source provenance', { exact: true });
    await filing.click();
    const sourceFacts = system(page).getByRole('region', { name: 'Source & independent owner', exact: true });
    await expect(sourceFacts).toBeVisible();
    await expect(sourceFacts).toContainText(frame.source.id);
    await expect(sourceFacts).toContainText(frame.session_id);
    await expect(system(page).getByRole('region', { name: 'Instrument & retained observations', exact: true })).toContainText(frame.selection.instrument_id!);
    await filing.click();
    await overview.focus();
    await expect(readButton(page)).toBeVisible();
    await page.keyboard.press('Tab');
    await expect(channels).toBeFocused();
    await channels.press('Enter');
    await expect(system(page).getByRole('region', { name: 'Channel evidence', exact: true })).toBeVisible();
    const registry = system(page).getByTestId('system-registry');
    const evidence = system(page).getByRole('region', { name: 'Channel evidence', exact: true });
    expect(frame.book).not.toBeNull();
    await expect(evidence.locator('dt').filter({ hasText: /^Source session$/ }).locator('+ dd')).toHaveText(frame.book!.asof.session_id);
    await expect(evidence.locator('dt').filter({ hasText: /^Clock ID$/ }).locator('+ dd')).toHaveText(frame.book!.asof.clock_id);
    await expect(evidence.locator('dt').filter({ hasText: /^Receive monotonic \(ns\)$/ }).locator('+ dd')).toHaveText(frame.book!.asof.receive_mono_ns);
    await expect(registry).toContainText(/unavailable|not observed/i);
    await expect(registry).not.toContainText(/0 (frames|bytes)|healthy|zero loss/i);
    await expect(readButton(page)).toBeHidden();
    await page.keyboard.press('Tab');
    await expect(timing).toBeFocused();
    await timing.press('Space');
    await expect(readButton(page)).toBeHidden();
    expect(frame.telemetry.ack_expired).toBe(0);
    await expect(system(page).getByTestId('system-ack-expired')).toContainText('0');
    await expect(system(page).getByTestId('system-delivery')).toContainText(frame.replay!.cursor.delivery_index);
    for (const target of [overview, channels, timing, scope(page)]) await fitsViewport(target);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  }
  // Observe beyond both existing Paper (2s) and Capture (3s) polling cadences:
  // System adds neither poller nor chart query; the existing native display
  // bridge's exact owner-scoped 2000-item cursor request remains independent.
  await page.waitForTimeout(3300);
  expect(state.requests.slice(start).filter(item => (workflowPaths[item.path] || chartPaths[item.path]) && !marketRead(item, frame, 2000))).toEqual([]);
  const after = await nativeOwner(page, frame.session_id);
  expect(after.generation).toBe(frame.generation);
  expect(after.selection).toEqual(frame.selection);
  expect(after.replay?.cursor).toEqual(frame.replay?.cursor);
  expect(mutations(page)).toEqual(writes);
  expect(state.creates).toHaveLength(1);
});

test('Graphite desktop and Paper 390px traverse System by keyboard without paints or operational handoffs', async ({ page }) => {
  const { frame } = await openDemo(page);
  const writes = [...mutations(page)];
  const state = documents.get(page)!;
  for (const { width, theme, handoff, destination } of [
    { width: 1440, theme: 'dark-dull', handoff: 'Inspect Simulation', destination: 'Simulation' },
    { width: 390, theme: 'light-dull', handoff: 'Inspect Capture', destination: 'Capture & Replay' },
  ] as const) {
    await page.setViewportSize({ width, height: 900 });
    await page.getByRole('combobox', { name: 'Theme', exact: true }).selectOption(theme);
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    await navigate(page, 'System');
    await assertScope(page, frame);
    const firstRequest = state.requests.length;
    // Pointer enters a native summary; every pivot, picker, disclosure and
    // workflow handoff below must be reached and activated by actual Tab keys.
    const diagnostics = system(page).locator('details.diagnostics');
    const summary = diagnostics.locator(':scope > summary');
    await summary.click();
    await expect(diagnostics).not.toHaveAttribute('open', '');
    await summary.press('Enter');
    await expect(diagnostics).toHaveAttribute('open', '');
    const overview = system(page).getByRole('button', { name: 'Overview', exact: true });
    const channels = system(page).getByRole('button', { name: 'Channels', exact: true });
    const timing = system(page).getByRole('button', { name: 'Timing', exact: true });
    await tabTo(page, overview, 2);
    await overview.press('Enter');
    await expect(overview).toHaveAttribute('aria-pressed', 'true');
    await tabTo(page, channels, 2);
    await channels.press('Enter');
    await expect(channels).toHaveAttribute('aria-pressed', 'true');
    await tabTo(page, timing, 2);
    await timing.press('Enter');
    await expect(timing).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('Shift+Tab');
    await expect(channels).toBeFocused();
    await channels.press('Enter');
    const channelScope = system(page).getByRole('region', { name: 'Channel explorer scope', exact: true });
    const disclosure = channelScope.locator('details > summary');
    await tabTo(page, disclosure, 3);
    await disclosure.press('Enter');
    await expect(disclosure.locator('..')).toHaveAttribute('open', '');
    await disclosure.press('Escape');
    await expect(disclosure.locator('..')).not.toHaveAttribute('open', '');
    await expect(disclosure).toBeFocused();
    const picker = channelScope.getByRole('combobox', { name: 'Channel evidence picker', exact: true });
    await tabTo(page, picker, 3);
    // Closed native-select typeahead commits this option on macOS Chromium;
    // ArrowDown/Enter can instead interact with the platform popup boundary.
    await picker.press('t');
    await expect(picker).toHaveValue('primary:trades');
    await expect(system(page).getByRole('region', { name: 'Channel evidence', exact: true })).toContainText('Selected primary · trades / tape');
    // Reverse real tab order back to the Overview pivot; do not synthesize
    // focus to turn a clickable button into false keyboard-access evidence.
    await tabTo(page, overview, 8, 'Shift+Tab');
    await overview.press('Enter');
    const handoffButton = system(page).getByRole('button', { name: handoff, exact: true });
    await tabTo(page, handoffButton, 8);
    expect(state.requests.slice(firstRequest).filter(item => chartPaths[item.path] || (workflowPaths[item.path] && !marketRead(item, frame, 2000)))).toEqual([]);
    const handoffRead = next(page, destination === 'Simulation' ? 'paper/query' : 'recordings', destination === 'Simulation' ? 'POST' : 'GET');
    await handoffButton.press('Enter');
    await expect(page.getByRole('main', { name: destination, exact: true })).toBeVisible();
    if (destination === 'Simulation') {
      const receipt = await body<PaperResponse>(handoffRead);
      expect(receipt.session_id).toBe(frame.session_id);
      expect(receipt.generation).toBe(frame.generation);
      expect(receipt.snapshot.run).toBeNull();
    } else {
      const receipt = await body<RecordingsResponse>(handoffRead);
      expect(receipt.version).toBe('1');
      expect(receipt.recordings.filter(recording => recording.session_id === frame.session_id)).toEqual([]);
    }
    await navigate(page, 'System');
    await assertScope(page, frame);
    const actual = await nativeOwner(page, frame.session_id);
    expect(actual.generation).toBe(frame.generation);
    expect(actual.source.id).toBe(frame.source.id);
    expect(actual.selection).toEqual(frame.selection);
    expect(actual.replay?.cursor).toEqual(frame.replay?.cursor);
    expect(mutations(page)).toEqual(writes);
    expect(state.creates).toHaveLength(1);
  }
});

test('Timing describes actual session frame ACK bounds and replay delivery, not exchange latency or chart freshness', async ({ page }) => {
  const { frame: initial } = await openDemo(page);
  await navigate(page, 'System');
  const frame = await admitTimingOwner(page, initial);
  const writes = [...mutations(page)];
  await pivot(page, 'Timing');
  await assertScope(page, frame);
  const state = documents.get(page)!;
  const ack = system(page).getByTestId('system-frame-ack');
  const paint = system(page).getByTestId('system-frame-paint');
  await expect(ack).toHaveAttribute('data-ms', /\d/);
  const exactTiming = system(page).getByText('Exact frame timing values', { exact: true }).locator('..');
  await exactTiming.locator(':scope > summary').click();
  await expect(exactTiming.locator('dd').first()).toBeVisible();
  // Take one atomic DOM observation and bind it to the decoded frame that painted it.
  const displayed = await system(page).evaluate(node => ({
    frameId: node.querySelector('[data-testid="system-scope"]')!.getAttribute('data-frame-id')!,
    session_id: node.querySelector('[data-testid="system-scope"]')!.getAttribute('data-session-id')!,
    generation: node.querySelector('[data-testid="system-scope"]')!.getAttribute('data-generation')!,
    ack: node.querySelector('[data-testid="system-frame-ack"]')!.getAttribute('data-ms'),
    paint: node.querySelector('[data-testid="system-frame-paint"]')!.getAttribute('data-ms'),
    ackText: node.querySelector('[data-testid="system-frame-ack"]')!.textContent,
    paintText: node.querySelector('[data-testid="system-frame-paint"]')!.textContent,
    expired: node.querySelector('[data-testid="system-ack-expired"]')!.textContent,
    delivery: node.querySelector('[data-testid="system-delivery"]')!.textContent,
    rawTiming: Object.fromEntries(Array.from(node.querySelectorAll('details.sys-timing-raw dt'), dt => [dt.textContent, dt.nextElementSibling?.textContent])),
  }));
  await test.info().attach('system-timing-atomic-observation', {
    body: JSON.stringify(displayed), contentType: 'application/json',
  });
  expect(displayed.session_id).toBe(frame.session_id);
  expect(displayed.generation).toBe(frame.generation);
  const native = state.frames.get(frameKey(frame, displayed.frameId));
  expect(native).toBeDefined();
  expect(native!.session_id).toBe(frame.session_id);
  expect(native!.generation).toBe(frame.generation);
  expect(native!.replay?.cursor).toEqual(frame.replay?.cursor);
  expect(displayed.ack).toBe(String(native!.telemetry.publish_to_ack_upper_bound_ms));
  expect(displayed.paint).toBe(String(native!.telemetry.browser_receive_to_paint_ms));
  expect(displayed.rawTiming['publish_to_ack_upper_bound_ms · ms']).toBe(String(native!.telemetry.publish_to_ack_upper_bound_ms));
  expect(displayed.rawTiming['browser_receive_to_paint_ms · ms']).toBe(String(native!.telemetry.browser_receive_to_paint_ms));
  // ACK upper bounds stay exact; only paint duration is compact. Neither may
  // round a positive observation into zero or tighten the native ACK bound.
  expect(displayed.ackText).toBe(`≤ ${native!.telemetry.publish_to_ack_upper_bound_ms} ms`);
  expect(displayed.paintText).toMatch(/^(?:<0\.001|\d+(?:\.\d{1,3})?) ms$/);
  for (const [text, exactMs, upperBound] of [
    [displayed.ackText, native!.telemetry.publish_to_ack_upper_bound_ms!, true],
    [displayed.paintText, native!.telemetry.browser_receive_to_paint_ms!, false],
  ] as const) {
    if (text!.startsWith('<')) {
      expect(exactMs).toBeGreaterThan(0);
      expect(exactMs).toBeLessThan(0.001);
    } else {
      const rounded = Number(text!.replace(/^≤ /, '').replace(/ ms$/, ''));
      if (upperBound) {
        expect(rounded, 'A displayed ACK upper bound must never be tighter than the native bound').toBeGreaterThanOrEqual(exactMs);
        expect(rounded - exactMs).toBeLessThanOrEqual(0.001000001);
      } else expect(Math.abs(rounded - exactMs)).toBeLessThanOrEqual(0.000500001);
      if (exactMs > 0) expect(rounded).toBeGreaterThan(0);
    }
  }
  expect(displayed.expired).toContain(String(native!.telemetry.ack_expired));
  expect(displayed.delivery).toContain(native!.replay!.cursor.delivery_index);
  expect(state.acks.some(item => state.streams[item.stream].session_id === frame.session_id &&
    state.streams[item.stream].frames.includes(frameKey(frame, item.frame_id)) &&
    BigInt(item.frame_id) < BigInt(native!.frame_id) &&
    item.browser_receive_to_paint_ms === native!.telemetry.browser_receive_to_paint_ms)).toBe(true);
  await expect(ack).toContainText(/ms/);
  await expect(paint).toContainText(/ms/);
  await expect(system(page)).toContainText(/upper bound/i);
  await expect(system(page)).toContainText(/browser.*(paint|render)/i);
  await expect(system(page)).toContainText(/not.*(exchange|venue)/i);
  await expect(system(page)).toContainText(/chart/i);
  await assertScope(page, frame);
  expect(state.creates).toHaveLength(state.admission!.creates);
  expect(state.streams).toHaveLength(state.admission!.streams);
  expect(mutations(page)).toEqual(writes);
});

test('only explicit Overview reads request separate native workflow populations without mutations or chart queries', async ({ page }) => {
  const { frame } = await openDemo(page);
  await navigate(page, 'System');
  const state = documents.get(page)!;
  const start = state.requests.length;
  const writes = [...mutations(page)];
  await pivot(page, 'Channels');
  await expect(readButton(page)).toBeHidden();
  await pivot(page, 'Timing');
  await expect(readButton(page)).toBeHidden();
  await pivot(page, 'Overview');
  expect(state.requests.slice(start).filter(item => workflowPaths[item.path] && !marketRead(item, frame, 2000))).toEqual([]);
  const { account, capture, retention } = await readWorkflow(page);
  expect(account.session_id).toBe(frame.session_id);
  expect(account.generation).toBe(frame.generation);
  expect(retention.session_id).toBe(frame.session_id);
  expect(retention.generation).toBe(frame.generation);
  expect(retention.source_identity).toBe(account.source_identity);
  expect(account.snapshot.run).toBeNull();
  expect(capture.recordings.filter(recording => recording.session_id === frame.session_id)).toEqual([]);
  const accounting = system(page).getByTestId('system-accounting');
  await expect(accounting).toContainText('No configured run · no accounting prefix');
  await expect(accounting).toHaveAttribute('data-session-id', account.session_id);
  await expect(accounting).toHaveAttribute('data-generation', account.generation);
  await expect(accounting).toHaveAttribute('data-envelope-delivery', account.delivery_index);
  await expect(accounting).not.toHaveAttribute('data-accounting-delivery', /.+/);
  await expect(system(page).getByTestId('system-capture')).toContainText('No capture matched this inspection scope.');
  const bounds = system(page).getByTestId('system-retention');
  await bounds.locator(':scope > summary').click();
  const floor = bounds.locator('dt').filter({ hasText: /^Global inclusive retirement floor$/ }).locator('+ dd');
  await expect(floor).toBeVisible();
  await expect(floor).toHaveText(`D${retention.retention.floor.delivery} · event ${retention.retention.floor.event}`);
  await expect(bounds.locator('dt').filter({ hasText: /^Returned page cursor$/ }).locator('+ dd')).toHaveText(`D${retention.cursor.delivery} · event ${retention.cursor.event}`);
  await expect(bounds.locator('dt').filter({ hasText: /^Admitted highwater at read$/ }).locator('+ dd')).toHaveText(`D${retention.highwater}`);
  await expect(bounds).toContainText(retention.source_identity);
  await expect(bounds).toContainText('A false gap or an empty page does not prove continuity or capture completeness.');
  await page.waitForTimeout(3300);
  const reads = state.requests.slice(start).filter(item => workflowPaths[item.path] && !marketRead(item, frame, 2000));
  expect(reads.map(({ method, path }) => `${method} ${path}`).sort()).toEqual([
    'GET /api/v1/recordings', 'POST /api/v1/market-data', 'POST /api/v1/paper/query',
  ]);
  for (const read of reads.filter(item => item.method === 'POST')) {
    expect(read.input).toMatchObject({ session_id: frame.session_id, generation: frame.generation });
  }
  expect(marketRead(reads.find(item => item.path === '/api/v1/market-data')!, frame, 1)).toBe(true);
  expect(state.requests.slice(start).filter(item => item.method === 'POST' && item.path.startsWith('/api/v1/') && !marketRead(item, frame, 2000))
    .map(item => item.path).sort()).toEqual(['/api/v1/market-data', '/api/v1/paper/query']);
  expect(state.requests.slice(start).filter(({ path }) => chartPaths[path])).toEqual([]);
  expect(mutations(page)).toEqual(writes);
});

for (const change of ['hidden', 'seek', 'selection'] as const) {
  test(`a late same-owner workflow receipt after ${change} cannot authorize the old ledger`, async ({ page }) => {
    const { frame, catalog, account } = await configureSpot(page);
    const first = await readWorkflow(page);
    await accountingMatches(page, first.account);
    const { promise: held, resolve: release } = routeGate(page);
    const { promise: captured, resolve: capture } = Promise.withResolvers<PaperResponse>();
    const { promise: finished, resolve: finish } = Promise.withResolvers<void>();
    let hold = true;
    await trackedRoute(page, '**/api/v1/paper/query', async route => {
      if (!hold) { await route.continue(); return; }
      hold = false;
      const response = await route.fetch();
      capture(await response.json() as PaperResponse);
      await held;
      // The real native receipt, never a DTO fixture.
      await route.fulfill({ response });
      finish();
    });
    try {
      const captureRead = next(page, 'recordings', 'GET');
      const retentionRead = nextRetention(page, first.account);
      const paperReadsBefore = documents.get(page)!.requests.filter(item => item.path === '/api/v1/paper/query').length;
      await readButton(page).click();
      const old = await captured;
      expect(old.session_id).toBe(frame.session_id);
      expect(old.snapshot.run!.run_id).toBe(account.snapshot.run!.run_id);
      const [captureResult, retained] = await Promise.all([
        body<RecordingsResponse>(captureRead), body<NativeMarketData>(retentionRead),
      ]);
      expect(captureResult.recordings.filter(recording => recording.session_id === frame.session_id)).toEqual([]);
      expect(retained.session_id).toBe(frame.session_id);
      await expect(system(page).getByTestId('system-capture')).toContainText('No capture matched this inspection scope.');
      const bounds = system(page).getByTestId('system-retention');
      await bounds.locator(':scope > summary').click();
      await expect(bounds.locator('dt').filter({ hasText: /^Admitted highwater at read$/ }).locator('+ dd')).toHaveText(`D${retained.highwater}`);
      await expect(system(page).getByTestId('system-accounting')).toContainText('Reading native evidence');
      await expect(system(page).getByTestId('system-accounting')).not.toHaveAttribute('data-run-id', /.+/);
      let current = frame;
      const writes = [...mutations(page)];
      if (change === 'hidden') {
        await page.evaluate(() => {
          Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
          document.dispatchEvent(new Event('visibilitychange'));
        });
      } else if (change === 'seek') {
        const sought = next(page, 'replay');
        await page.getByLabel('Seek delivery', { exact: true }).fill('0');
        await page.getByRole('button', { name: 'Seek', exact: true }).click();
        current = await body<Frame>(sought);
        expect(current.generation).not.toBe(old.generation);
      } else {
        const instrument = catalog.instruments.find(item => item.market_type === 'spot' && item.metadata_status === 'verified' && item.instrument_id !== frame.selection.instrument_id);
        if (!instrument) throw new Error('Second verified offline native instrument required');
        current = await selectInstrument(page, instrument);
        expect(current.selection.instrument_id).not.toBe(frame.selection.instrument_id);
      }
      release();
      await finished;
      if (change === 'hidden') await page.evaluate(() => {
        Reflect.deleteProperty(document, 'visibilityState');
        document.dispatchEvent(new Event('visibilitychange'));
      });
      await assertScope(page, current);
      const accounting = system(page).getByTestId('system-accounting');
      await expect(accounting).not.toHaveAttribute('data-run-id', /.+/);
      await expect(accounting).not.toHaveAttribute('data-accounting-delivery', /.+/);
      await expect(accounting).not.toHaveAttribute('data-session-id', /.+/);
      await expect(accounting).toContainText('Accounting not read · no prefix inferred.');
      expect(documents.get(page)!.requests.filter(item => item.path === '/api/v1/paper/query')).toHaveLength(paperReadsBefore + 1);
      await expect(readButton(page)).toBeEnabled();
      const refreshed = await readWorkflow(page);
      expect(refreshed.account.session_id).toBe(frame.session_id);
      expect(refreshed.account.generation).toBe(current.generation);
      if (refreshed.account.snapshot.run) await accountingMatches(page, refreshed.account);
      expect(documents.get(page)!.creates).toHaveLength(1);
      const addedWrites = mutations(page).slice(writes.length);
      expect(addedWrites.map(item => item.path)).toEqual(change === 'hidden' ? [] : [change === 'seek' ? '/api/v1/replay' : '/api/v1/subscriptions']);
    } finally {
      release();
      await page.evaluate(() => {
        Reflect.deleteProperty(document, 'visibilityState');
        document.dispatchEvent(new Event('visibilitychange'));
      });
    }
  });
}

test('a real committed seek held past the existing deadline stays ambiguous without retry, replacement or reconnect advice', async ({ page }) => {
  const { frame } = await openDemo(page);
  await navigate(page, 'System');
  const { promise: held, resolve: release } = routeGate(page);
  const { promise: captured, resolve: capture } = Promise.withResolvers<Frame>();
  const { promise: finished, resolve: finish } = Promise.withResolvers<void>();
  await trackedRoute(page, '**/api/v1/replay', async route => {
    const response = await route.fetch();
    capture(await response.json() as Frame);
    await held;
    await route.fulfill({ response });
    finish();
  });
  const writes = mutations(page).length;
  try {
    const target = (BigInt(frame.replay!.cursor.delivery_index) + 1n).toString();
    await page.getByLabel('Seek delivery', { exact: true }).fill(target);
    await page.getByRole('button', { name: 'Seek', exact: true }).click();
    const committed = await captured;
    expect(committed.session_id).toBe(frame.session_id);
    expect(committed.replay!.cursor.delivery_index).toBe(target);
    await expect(page.getByTestId('replay-step')).toBeDisabled();
    // Keep the actual response held beyond the unchanged native-client deadline.
    await page.waitForTimeout(MUTATION_TIMEOUT_MS + 100);
    const exactError = `Mutation response timed out after ${MUTATION_TIMEOUT_MS / 1000} seconds. Outcome is ambiguous: the server may have committed it. Inspect current selection, replay or paper run state before any deliberate retry. No automatic retry or session replacement was made.`;
    const incidents = system(page).getByTestId('system-incidents');
    await expect(incidents).toContainText('Action outcome unknown');
    await expect(incidents).not.toContainText(exactError);
    await expect(incidents.getByRole('button', { name: /reconnect/i })).toHaveCount(0);
    await expect(incidents).toContainText('Do not repeat the operation or replace its owner while the outcome is unknown.');
    const exactCauses = system(page).getByText('All terminal incidents and exact causes', { exact: true });
    await expect(exactCauses.locator('..')).not.toHaveAttribute('open', '');
    await page.getByRole('button', { name: 'Open System diagnostics', exact: true }).click();
    await expect(exactCauses.locator('..').locator('pre')).toBeVisible();
    await expect(exactCauses.locator('..').locator('pre')).toContainText(exactError);
    await expect(page.getByTestId('replay-step')).toBeEnabled();
    await assertScope(page, committed);
    const actual = await nativeOwner(page, frame.session_id);
    expect(actual.generation).toBe(committed.generation);
    expect(actual.replay!.cursor).toEqual(committed.replay!.cursor);
    await pivot(page, 'Timing');
    await expect(system(page).getByTestId('system-delivery')).toContainText(target);
    await expect(page.locator('.cursor')).toHaveText(`${target} / ${committed.replay!.total_deliveries} · ${committed.replay!.speed}×`);
    release();
    await finished;
    await pivot(page, 'Overview');
    await expect(incidents).toContainText('Action outcome unknown');
    await expect(exactCauses.locator('..').locator('pre')).toContainText(exactError);
    await expect(page.locator('.status')).toContainText('Connected');
    expect(mutations(page).slice(writes).map(item => item.path)).toEqual(['/api/v1/replay']);
    expect(documents.get(page)!.creates).toHaveLength(1);
  } finally { release(); }
});

test('two System documents never cross native owner identity and close before owned cleanup', async ({ page, context }) => {
  const first = await openDemo(page);
  await navigate(page, 'System');
  const secondPage = await context.newPage();
  observe(secondPage);
  ownedPages.get(page)!.push(secondPage);
  const second = await openDemo(secondPage);
  await navigate(secondPage, 'System');
  expect(second.frame.session_id).not.toBe(first.frame.session_id);
  await page.bringToFront();
  const firstEvidence = await readWorkflow(page);
  await secondPage.bringToFront();
  const secondEvidence = await readWorkflow(secondPage);
  for (const [document, own, foreign, evidence] of [
    [page, first.frame, second.frame, firstEvidence],
    [secondPage, second.frame, first.frame, secondEvidence],
  ] as const) {
    await assertScope(document, own);
    expect(evidence.account.session_id).toBe(own.session_id);
    expect(evidence.retention.session_id).toBe(own.session_id);
    await expect(system(document)).not.toContainText(foreign.session_id);
    expect(documents.get(document)!.creates).toHaveLength(1);
  }
  const sought = next(secondPage, 'replay');
  await secondPage.getByLabel('Seek delivery', { exact: true }).fill('0');
  await secondPage.getByRole('button', { name: 'Seek', exact: true }).click();
  const changed = await body<Frame>(sought);
  await assertScope(secondPage, changed);
  await assertScope(page, first.frame);
  const unchanged = await nativeOwner(page, first.frame.session_id);
  expect(unchanged.generation).toBe(first.frame.generation);
  expect(unchanged.replay?.cursor).toEqual(first.frame.replay?.cursor);
  expect(mutations(page).map(item => item.path)).toEqual(['/api/v1/sessions']);
  // The shared afterEach drains both CREATE bodies and observes both exact IDs
  // absent after document close, before attempting any owner-specific fallback.
});
