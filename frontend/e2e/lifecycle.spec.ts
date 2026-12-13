import { expect, test } from '@playwright/test';
import type { Catalog, Frame, VisualGrid } from '../src/api';
import { MUTATION_TIMEOUT_MS, REQUEST_TIMEOUT_MS } from '../src/api';
import type { JournalPutResponse } from '../src/workflow-api';
import { drainRoutes, routeGate, trackedRoute } from './route-lifecycle';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';

test.afterEach(async () => { await drainRoutes(); });

// Fault injection surrounds the actual backend. Market frames/results are never
// replaced with fixtures: tests drop transport traffic, delay real responses,
// fail HTTP requests, or temporarily mark the real catalog not ready.
test('a silent open socket loses current status and recovers with a new session', async ({ page }) => {
  let suppress = false;
  let socketCount = 0;
  await page.routeWebSocket('**/api/v1/stream?*', client => {
    socketCount++;
    const server = client.connectToServer();
    server.onMessage(message => { if (!suppress) client.send(message); });
  });
  const initialCreated = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
  await page.goto('/');
  const initial = await (await initialCreated).json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.locator('.ladder tbody tr').first()).toBeVisible();
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
  const chart = page.getByTestId('chart-pane-heatmap').getByTestId('market-charts');
  await expect(chart).toHaveAttribute('data-painted-view-id', /.+/);
  const initialViewId = await chart.getAttribute('data-painted-view-id');
  if (!await page.getByRole('tablist', { name: 'Research pane', exact: true }).isVisible()) {
    await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  }
  await page.getByRole('tablist', { name: 'Research pane', exact: true }).getByRole('tab', { name: 'Costs & proposed risk', exact: true }).click();
  const estimate = page.getByTestId('estimate');
  await expect(estimate).toBeEnabled();
  const incident = page.getByTestId('terminal-incident');
  const incidentDisclosure = page.locator('details.session-incident');
  if (await incidentDisclosure.getAttribute('open') === null) await incidentDisclosure.locator(':scope > summary').click();
  await expect(incident).toBeVisible();
  await incident.getByRole('button', { name: /^Diagnostics/ }).click();
  const diagnostics = page.getByRole('region', { name: 'System', exact: true }).locator('.diagnostics');
  await expect(page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(diagnostics).toBeVisible();
  const exactCauses = diagnostics.getByText('All terminal incidents and exact causes', { exact: true }).locator('..').locator('pre');
  await expect(exactCauses).toBeVisible();
  await expect(exactCauses).toContainText(initial.session_id);
  // Return to the analytical destination before recovery: hidden canvases must
  // not paint, and the inspector must retain its selected costs panel.
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
  await expect(estimate).toBeVisible();
  const plot = chart.locator('.m4-chart-plot');
  await plot.scrollIntoViewIfNeeded();
  await expect(plot).toBeInViewport();
  const acceptedPaints: { session_id: string; generation: string; view_id: string }[] = [];
  page.on('response', response => {
    if (response.ok() && response.request().method() === 'POST' && response.url().endsWith('/api/v1/visualization/ack')) {
      const { session_id, generation, view_id } = response.request().postDataJSON();
      acceptedPaints.push({ session_id, generation, view_id });
    }
  });
  const replacementCreated = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
  const replacementView = page.waitForResponse(async response => {
    if (!response.url().endsWith('/api/v1/visualization') || response.request().method() !== 'POST') return false;
    const query = response.request().postDataJSON() as { session_id: string; rows: number };
    if (query.rows !== 128) return false;
    const replacement = await (await replacementCreated).json() as Frame;
    return query.session_id === replacement.session_id;
  });
  suppress = true;
  // Invalidation persists through retry; the one-second disconnected label does not.
  await expect(estimate).toBeDisabled({ timeout: 8000 });
  await expect(page.locator('.ladder tbody tr')).toHaveCount(0);
  await expect(chart).toHaveAttribute('data-painted-view-id', '');
  await expect(incident).toHaveCount(1);
  await expect(incident).toHaveAttribute('data-incident', /^(terminal|transport)$/);
  if (await incidentDisclosure.getAttribute('open') === null) await incidentDisclosure.locator(':scope > summary').click();
  await expect(incident).toBeVisible();
  await expect(incident.getByRole('button', { name: 'Reconnect', exact: true })).toBeEnabled();
  await incidentDisclosure.locator(':scope > summary').click();
  suppress = false;
  // Observe the first replacement paint as it happens. Waiting for unrelated
  // controls first can outlive this view's one-second refresh interval.
  const firstPaint = await page.waitForFunction(initialSession => {
    const node = document.querySelector<HTMLElement>('[data-testid="chart-pane-heatmap"] [data-testid="market-charts"]');
    const fresh = node?.querySelector<HTMLElement>('[data-testid="chart-freshness"]')?.dataset;
    if (!node?.dataset.paintedViewId || !fresh?.viewId || !fresh.sessionId || fresh.sessionId === initialSession) return null;
    return {
      session: fresh.sessionId, generation: fresh.generation, instrument: node.dataset.presentedInstrument,
      drawn: node.dataset.drawnViewId, painted: node.dataset.paintedViewId, freshness: fresh.viewId,
    };
  }, initial.session_id, { timeout: 15_000 });
  const replacement = await (await replacementCreated).json() as Frame;
  expect(replacement.session_id).not.toBe(initial.session_id);
  expect(replacement.source.id).toBe(initial.source.id);
  expect(replacement.selection.instrument_id).toBe(initial.selection.instrument_id);
  const visualization = await replacementView;
  expect(visualization.ok()).toBe(true);
  const recovered = await visualization.json() as VisualGrid;
  expect(recovered.generation).toBe(replacement.generation);
  expect(recovered.instrument_id).toBe(replacement.selection.instrument_id);
  expect(recovered.view_id).not.toBe(initialViewId);
  expect(await firstPaint.jsonValue()).toEqual({
    session: replacement.session_id, generation: replacement.generation, instrument: recovered.instrument_id,
    drawn: recovered.view_id, painted: recovered.view_id, freshness: recovered.view_id,
  });
  await firstPaint.dispose();
  await expect.poll(() => acceptedPaints).toContainEqual({
    session_id: replacement.session_id, generation: replacement.generation, view_id: recovered.view_id,
  });
  await expect(page.locator('.status')).toContainText('Connected');
  expect(socketCount).toBeGreaterThan(1);
  await expect(estimate).toBeEnabled();
  await expect(plot).toBeInViewport();
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true }).click();
  await expect(diagnostics.locator('.telemetry')).toBeVisible();
  await expect(diagnostics.locator('.telemetry')).toContainText(replacement.session_id.slice(0, 8));
  await expect(incident).not.toHaveAttribute('data-incident', /^(terminal|transport)$/);
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.locator('.ladder tbody tr').first()).toBeVisible();
});

test('setup retries survive repeated HTTP failure without a manual reconnect', async ({ page }) => {
  let failures = 0;
  let sessions = 0;
  page.on('request', request => { if (request.url().endsWith('/api/v1/sessions') && request.method() === 'POST') sessions++; });
  await page.route(/\/api\/v1\/instruments(?:\?.*)?$/, async route => {
    expect(route.request().method()).toBe('GET');
    if (failures < 3) { expect(sessions).toBe(0); failures++; await route.abort('connectionfailed'); }
    else await route.continue();
  });
  await page.goto('/');
  await expect(page.locator('.status')).toContainText('Connected', { timeout: 20_000 });
  expect(failures).toBe(3);
  expect(sessions).toBe(1);
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.locator('.ladder tbody tr').first()).toBeVisible();
});

for (const status of [403, 451, 404]) {
  test(`startup metadata HTTP ${status} does not retry discovery or create a session`, async ({ page }) => {
    let reads = 0;
    let sessions = 0;
    await page.clock.install();
    page.on('request', request => { if (request.url().endsWith('/api/v1/sessions') && request.method() === 'POST') sessions++; });
    await page.route(/\/api\/v1\/instruments(?:\?.*)?$/, route => {
      reads++;
      return route.fulfill({ status, json: { detail: 'Controlled permanent metadata refusal' } });
    });
    await page.goto('/');
    await expect(page.locator('.status')).toContainText('Selection unavailable');
    await page.clock.runFor(15_000);
    expect(reads).toBe(1);
    expect(sessions).toBe(0);
  });
}

test('startup transient directory retries stop at their bound without creating a session', async ({ page }) => {
  let reads = 0;
  let sessions = 0;
  await page.clock.install();
  page.on('request', request => { if (request.url().endsWith('/api/v1/sessions') && request.method() === 'POST') sessions++; });
  await page.route('**/api/v1/sources', route => {
    reads++;
    return route.fulfill({ status: 503, json: { detail: 'Controlled directory outage' } });
  });
  await page.goto('/');
  await expect(page.locator('.status')).toContainText('Selection unavailable', { timeout: 10_000 });
  await page.clock.runFor(15_000);
  expect(reads).toBe(4);
  expect(sessions).toBe(0);
});

test('a committed creation with a failed transport receipt never retries the POST', async ({ page }) => {
  let sessions = 0;
  let committed: Frame | undefined;
  await page.clock.install();
  await trackedRoute(page, '**/api/v1/sessions', async route => {
    if (route.request().method() !== 'POST') { await route.continue(); return; }
    sessions++;
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    committed = await response.json() as Frame;
    await route.abort('connectionfailed');
  });
  try {
    await page.goto('/');
    await expect(page.locator('.status')).toContainText('Selection unavailable');
    await page.clock.runFor(15_000);
    expect(sessions).toBe(1);
    await expect(page.getByRole('button', { name: 'Instrument: Choose an exact market', exact: true })).toBeVisible();
  } finally {
    try { await drainRoutes(); } finally {
      if (committed) await page.request.delete(`/api/v1/sessions/${encodeURIComponent(committed.session_id)}`, fixtureHttp);
    }
  }
});

test('a replaced session does not inherit an obsolete mutation lock', async ({ page }) => {
  const { promise: held, resolve: release } = routeGate(page);
  const { promise: responseCaptured, resolve: captured } = Promise.withResolvers<void>();
  let delayNext = true;
  await trackedRoute(page, '**/api/v1/replay', async route => {
    if (!delayNext) { await route.continue(); return; }
    delayNext = false;
    const response = await route.fetch();
    captured();
    await held;
    // The old request is intentionally aborted when the document replaces its session.
    await route.fulfill({ response });
  });
  await page.goto('/');
  await expect(page.locator('.status')).toContainText('Connected');
  await page.getByTestId('replay-step').click();
  await responseCaptured;
  await expect(page.getByTestId('replay-step')).toBeDisabled();
  const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
  await page.getByLabel('Reconnect terminal').click();
  const replacement = await (await created).json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  await expect(page.getByTestId('replay-step')).toBeEnabled();
  const before = await page.locator('.cursor').textContent();
  await page.getByTestId('replay-step').click();
  await expect(page.locator('.cursor')).not.toHaveText(before ?? '');
  release();
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true }).click();
  await expect(page.locator('.telemetry')).toBeVisible();
  await expect(page.locator('.telemetry')).toContainText(replacement.session_id.slice(0, 8));
  await expect(page.getByTestId('replay-step')).toBeEnabled();
});

test('catalog readiness refreshes without replacing the active session', async ({ page }) => {
  let loading = false;
  await trackedRoute(page, '**/api/v1/sources', async route => {
    const response = await route.fetch({ headers: { ...route.request().headers(), 'if-none-match': '' } });
    const catalog = await response.json() as Catalog;
    if (loading) catalog.sources = catalog.sources.map(source => ({ ...source, status: 'loading', reasons: ['fault_injected_catalog_preparation'] }));
    // The injected body is not the origin's validated representation.
    const headers = response.headers();
    delete headers.etag;
    delete headers['content-length'];
    await route.fulfill({ response, headers, json: catalog });
  });
  const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
  await page.goto('/');
  const frame = await (await created).json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  const source = page.getByLabel('Data source').locator(`option[value="${frame.source.id}"]`);
  loading = true;
  await expect(source).toHaveJSProperty('disabled', true);
  loading = false;
  await expect(source).toHaveJSProperty('disabled', false, { timeout: 10_000 });
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true }).click();
  await expect(page.locator('.telemetry')).toBeVisible();
  await expect(page.locator('.telemetry')).toContainText(frame.session_id.slice(0, 8));
});

test('receive-to-paint ACK includes frame decode time', async ({ page }) => {
  await page.addInitScript(() => {
    const parse = JSON.parse;
    JSON.parse = (text, reviver) => {
      if (text.includes('"frame_id"') && text.includes('"type"')) {
        const started = performance.now();
        while (performance.now() - started < 80) { /* Deliberate decode fault injection. */ }
      }
      return parse(text, reviver);
    };
  });
  let measured: number | null = null;
  await page.routeWebSocket('**/api/v1/stream?*', client => {
    const server = client.connectToServer();
    client.onMessage(message => {
      const acknowledgement = JSON.parse(message.toString()) as { type: string; browser_receive_to_paint_ms?: number };
      if (acknowledgement.type === 'ack' && measured === null) measured = acknowledgement.browser_receive_to_paint_ms ?? null;
      server.send(message);
    });
  });
  await page.goto('/');
  await expect.poll(() => measured).not.toBeNull();
  expect(measured).toBeGreaterThanOrEqual(80);
});

test('a real canvas render failure clears displayed freshness and cannot acknowledge the failed view', async ({ page }) => {
  await page.addInitScript(() => {
    const fillRect = CanvasRenderingContext2D.prototype.fillRect;
    CanvasRenderingContext2D.prototype.fillRect = function (this: CanvasRenderingContext2D, ...args: Parameters<CanvasRenderingContext2D['fillRect']>) {
      const pane = this.canvas.closest<HTMLElement>('[data-pane="heatmap"]');
      if (pane?.dataset.failCanvasPaint === 'true') {
        this.canvas.dataset.failedViewId = pane.querySelector<HTMLElement>('[data-testid="market-charts"]')?.dataset.viewId ?? '';
        throw new Error('Injected Canvas2D paint failure');
      }
      return fillRect.apply(this, args);
    };
  });
  const acknowledgments: string[] = [];
  page.on('request', request => {
    if (request.url().endsWith('/api/v1/visualization/ack') && request.method() === 'POST') {
      const acknowledgment: unknown = request.postDataJSON();
      if (acknowledgment && typeof acknowledgment === 'object' && 'view_id' in acknowledgment && typeof acknowledgment.view_id === 'string') acknowledgments.push(acknowledgment.view_id);
    }
  });
  const catalog = await readFixtureCatalog(page.request);
  const demo = catalog.sources.find(source => source.mode === 'demo' && source.status === 'ready');
  if (!demo) throw new Error('Actual native catalog must expose a ready synthetic demo source');
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  await expect(page.locator('.status')).toContainText('Connected');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
  const pane = page.getByTestId('chart-pane-heatmap');
  const chart = pane.getByTestId('market-charts');
  const freshness = pane.getByTestId('chart-freshness');
  const canvas = pane.getByTestId('liquidity-canvas');
  await expect(chart).toHaveAttribute('data-painted-view-id', /.+/);
  const initialId = await chart.getAttribute('data-painted-view-id');
  await expect(freshness).toHaveAttribute('data-view-id', initialId!);
  await expect.poll(() => acknowledgments.includes(initialId!)).toBe(true);

  const nextView = (bucket: string) => page.waitForResponse(response => {
    if (!response.url().endsWith('/api/v1/visualization') || response.request().method() !== 'POST') return false;
    const request = response.request().postDataJSON() as { rows: number; bucket_ns: string };
    return request.rows === 128 && request.bucket_ns === bucket;
  });
  await pane.evaluate(node => { node.setAttribute('data-fail-canvas-paint', 'true'); });
  const failedResponse = nextView('5000000000');
  await pane.getByLabel('Time bucket').selectOption('5000000000');
  const failedResult = await failedResponse;
  expect(failedResult.ok()).toBe(true);
  const failed = await failedResult.json() as VisualGrid;
  await expect(canvas).toHaveAttribute('data-failed-view-id', failed.view_id);
  await expect(pane.getByRole('alert')).toContainText('This pane could not draw the chart.');
  await expect(pane.getByRole('alert')).toContainText('Displayed freshness is unavailable and paint acknowledgement is withheld.');
  await expect(pane.getByRole('alert')).not.toContainText('Injected Canvas2D paint failure');
  const exactError = pane.getByText('Exact renderer diagnostics: Injected Canvas2D paint failure', { exact: true });
  await expect(exactError).toHaveCount(0);
  await pane.getByRole('button', { name: 'Exact measurement', exact: true }).click();
  await pane.getByText('Renderer diagnostics', { exact: true }).click();
  await expect(exactError).toBeVisible();
  await pane.getByRole('button', { name: 'Liquidity settings', exact: true }).click();
  await expect(exactError).toHaveCount(0);
  await expect(chart).toHaveAttribute('data-painted-view-id', '');
  await expect(freshness).not.toHaveAttribute('data-view-id');
  await expect(freshness).toHaveAttribute('data-unavailable-reason', 'chart identity mismatch / unavailable');
  await expect(freshness).not.toHaveAttribute('data-evidence-ns');
  await expect(freshness).not.toHaveAttribute('data-response-resident-ms');
  expect(await canvas.evaluate(node => {
    const surface = node as HTMLCanvasElement;
    const pixels = surface.getContext('2d')!.getImageData(0, 0, surface.width, surface.height).data;
    return pixels.every((value, index) => index % 4 === 3 || value === 0);
  })).toBe(true);
  // Allow both paint opportunities to pass: a failed draw must never emit an ACK.
  await page.evaluate(() => {
    const { promise, resolve } = Promise.withResolvers<void>();
    requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    return promise;
  });
  expect(acknowledgments).not.toContain(failed.view_id);

  await pane.evaluate(node => { node.removeAttribute('data-fail-canvas-paint'); });
  const recoveryResponse = nextView('10000000000');
  await pane.getByLabel('Time bucket').selectOption('10000000000');
  const recoveryResult = await recoveryResponse;
  expect(recoveryResult.ok()).toBe(true);
  const recovered = await recoveryResult.json() as VisualGrid;
  expect(recovered.view_id).not.toBe(failed.view_id);
  await expect(chart).toHaveAttribute('data-painted-view-id', recovered.view_id);
  await expect(freshness).toHaveAttribute('data-view-id', recovered.view_id);
  await expect(pane.getByRole('alert')).toHaveCount(0);
  await expect.poll(() => acknowledgments.includes(recovered.view_id)).toBe(true);
  expect(acknowledgments).not.toContain(failed.view_id);
  expect(acknowledgments.filter(id => id === initialId)).toHaveLength(1);
});

test('a committed mutation with a held HTTP response times out without retry or session replacement', async ({ page }) => {
  test.setTimeout(45_000);
  const { promise: held, resolve: release } = routeGate(page);
  const { promise: responseCaptured, resolve: captured } = Promise.withResolvers<Frame>();
  let sessions = 0;
  let mutations = 0;
  page.on('request', request => {
    if (request.method() !== 'POST') return;
    if (request.url().endsWith('/api/v1/sessions')) sessions++;
    if (request.url().endsWith('/api/v1/replay')) mutations++;
  });
  await trackedRoute(page, '**/api/v1/replay', async route => {
    if (route.request().postDataJSON().action !== 'reset') { await route.continue(); return; }
    const response = await route.fetch();
    captured(await response.json() as Frame);
    await held;
    await route.fulfill({ response });
  });
  try {
    await page.goto('/');
    await expect(page.locator('.status')).toContainText('Connected');
    await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
    // Demo bootstrap can already be nonzero. Pin the displayed pre-reset
    // cursor to this Step's authoritative response, not the previous paint.
    const firstStep = page.waitForResponse(reply => reply.url().endsWith('/api/v1/replay')
      && reply.request().postDataJSON().action === 'step' && reply.ok());
    await page.getByTestId('replay-step').click();
    const advanced = await (await firstStep).json() as Frame;
    expect(BigInt(advanced.replay!.cursor.delivery_index)).toBeGreaterThan(0n);
    await expect(page.locator('.cursor')).toHaveText(new RegExp(`^${advanced.replay!.cursor.delivery_index} /`));
    const before = await page.locator('.cursor').textContent();
    await page.getByTestId('replay-reset').click();
    const committed = await responseCaptured;
    await expect(page.getByTestId('replay-step')).toBeDisabled();
    await expect(page.locator('.cursor')).toHaveText(before!);
    // Stream traffic remains live, including the committed reset generation.
    // The held HTTP body must not own the busy/drain fence indefinitely.
    await expect(page.getByTestId('terminal-incident')).toContainText('Action outcome unknown', { timeout: MUTATION_TIMEOUT_MS + 5000 });
    await expect(page.getByTestId('terminal-incident')).toContainText('do not repeat it');
    await expect(page.getByTestId('terminal-incident')).not.toContainText('Mutation response timed out');
    await expect(page.getByTestId('replay-step')).toBeEnabled();
    await expect(page.getByTestId('data-freshness').first()).toHaveAttribute('data-generation', committed.generation);
    await expect(page.locator('.cursor')).toHaveText(new RegExp(`^${committed.replay!.cursor.delivery_index} /`));
    expect(mutations).toBe(2);
    expect(sessions).toBe(1);
    await expect(page.locator('.status')).toContainText('Connected');
    // A later explicit action owns the newer evidence; the late old body cannot
    // reset it, even if transport delivery is eventually released.
    const stepped = page.waitForResponse(response => response.url().endsWith('/api/v1/replay') && response.request().postDataJSON().action === 'step');
    await page.getByTestId('replay-step').click();
    const newer = await (await stepped).json() as Frame;
    release();
    await expect(page.getByTestId('data-freshness').first()).toHaveAttribute('data-generation', newer.generation);
    await expect(page.locator('.cursor')).toHaveText(new RegExp(`^${newer.replay!.cursor.delivery_index} /`));
    expect(mutations).toBe(3);
    expect(sessions).toBe(1);
  } finally { release(); }
});

test('catalog refresh failures retain selected evidence and surface stale metadata without replacing the session', async ({ page }) => {
  let failDirectory = false;
  let failMetadata = false;
  let sessions = 0;
  let subscriptions = 0;
  page.on('request', request => {
    if (request.method() !== 'POST') return;
    if (request.url().endsWith('/api/v1/sessions')) sessions++;
    if (request.url().endsWith('/api/v1/subscriptions')) subscriptions++;
  });
  await page.route('**/api/v1/sources', route => failDirectory
    ? route.fulfill({ status: 503, json: { detail: 'fault_injected_directory_failure' } }) : route.continue());
  await page.route(/\/api\/v1\/instruments\?/, route => failMetadata
    ? route.fulfill({ status: 503, json: { detail: 'fault_injected_metadata_failure' } }) : route.continue());
  const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
  await page.goto('/');
  const initial = await (await created).json() as Frame;
  await expect(page.locator('.status')).toContainText('Connected');
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.locator('.ladder tbody tr').first()).toBeVisible();
  await page.getByText('Watchlist', { exact: true }).click();
  const selected = page.locator(`[data-instrument-id="${initial.selection.instrument_id}"]`);
  await expect(selected).toBeVisible();
  await expect(selected).toHaveAttribute('aria-pressed', 'true');
  failDirectory = true;
  await expect(page.getByTestId('terminal-incident')).toContainText('Source directory could not be refreshed', { timeout: 10_000 });
  await expect(page.getByTestId('terminal-incident')).not.toContainText('fault_injected_directory_failure');
  await expect(page.locator('.ladder tbody tr').first()).toBeVisible();
  await expect(selected).toHaveAttribute('aria-pressed', 'true');
  failMetadata = true;
  await expect(page.getByTestId('terminal-incident')).toContainText('Source directory and selected contract details could not be refreshed', { timeout: 10_000 });
  await expect(page.getByTestId('terminal-incident')).not.toContainText('fault_injected_metadata_failure');
  await expect(page.locator('.ladder tbody tr').first()).toBeVisible();
  await expect(selected).toHaveAttribute('aria-pressed', 'true');
  failDirectory = false;
  failMetadata = false;
  await expect(page.getByTestId('terminal-incident')).not.toHaveAttribute('data-incident', 'catalog', { timeout: 10_000 });
  expect(sessions).toBe(1);
  expect(subscriptions).toBe(0);
});

test('equivalent metadata and source status refresh do not restart a held native drain; a new generation does', async ({ page }) => {
  const { promise: held, resolve: release } = routeGate(page);
  const { promise: drainCaptured, resolve: captured } = Promise.withResolvers<void>();
  let hold = false;
  let heldRequests = 0;
  let aborted = 0;
  let catalogRefreshes = 0;
  let sourceRefreshes = 0;
  await trackedRoute(page, /\/api\/v1\/instruments\?/, async route => {
    const response = await route.fetch({ headers: { ...route.request().headers(), 'if-none-match': '' } });
    const catalog = await response.json() as Catalog;
    const headers = response.headers();
    delete headers.etag;
    delete headers['content-length'];
    await route.fulfill({ response, headers, json: catalog });
    if (hold) catalogRefreshes++;
  });
  await trackedRoute(page, '**/api/v1/sources', async route => {
    const response = await route.fetch({ headers: { ...route.request().headers(), 'if-none-match': '' } });
    const catalog = await response.json() as Catalog;
    if (hold) {
      catalog.sources = catalog.sources.map(source => ({ ...source, reasons: [...source.reasons, 'fault_injected_status_only_refresh'] }));
      sourceRefreshes++;
    }
    const headers = response.headers();
    delete headers.etag;
    delete headers['content-length'];
    await route.fulfill({ response, headers, json: catalog });
  });
  page.on('requestfailed', request => {
    if (request.url().endsWith('/api/v1/market-data') && hold) aborted++;
  });
  await trackedRoute(page, '**/api/v1/market-data', async route => {
    if (!hold) { await route.continue(); return; }
    heldRequests++;
    const response = await route.fetch();
    captured();
    await held;
    await route.fulfill({ response });
  });
  try {
    await page.goto('/');
    await expect(page.locator('.status')).toContainText('Connected');
    await expect(page.getByTestId('replay-step')).toBeEnabled();
    hold = true;
    await drainCaptured;
    await expect.poll(() => catalogRefreshes).toBeGreaterThan(0);
    await expect.poll(() => sourceRefreshes).toBeGreaterThan(0);
    await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true }).click();
    await expect(page.locator('.diagnostics')).toBeVisible();
    await expect(page.locator('.diagnostics')).toContainText('fault_injected_status_only_refresh');
    expect(heldRequests).toBe(1);
    expect(aborted).toBe(0);
    const reset = page.waitForResponse(response => response.url().endsWith('/api/v1/replay'));
    await page.getByTestId('replay-reset').click();
    const frame = await (await reset).json() as Frame;
    await expect.poll(() => aborted).toBe(1);
    release();
    await expect.poll(() => heldRequests).toBeGreaterThan(1);
    await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
    await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
    await expect(page.getByTestId('data-freshness').first()).toHaveAttribute('data-generation', frame.generation);
  } finally { release(); }
});

test('late session creation is deleted without replacing the newer document scope', async ({ page }) => {
  const { promise: held, resolve: release } = routeGate(page);
  const { promise: firstCaptured, resolve: captured } = Promise.withResolvers<Frame>();
  const deleted: string[] = [];
  const mutations: string[] = [];
  const readPosts: Readonly<Record<string, true>> = {
    '/api/v1/market-data': true, '/api/v1/visualization': true, '/api/v1/visualization/ack': true,
    '/api/v1/ladder': true, '/api/v1/candles': true, '/api/v1/positioning': true,
    '/api/v1/costs': true, '/api/v1/proposal-risk': true, '/api/v1/paper/query': true,
    '/api/v1/paper/runs': true, '/api/v1/paper/archive': true, '/api/v1/journal/query': true,
    '/api/v1/alerts/query': true, '/api/v1/alerts/evidence': true, '/api/v1/context': true,
    '/api/v1/research/query': true,
  };
  let holdFirst = true;
  page.on('request', request => {
    const method = request.method();
    const path = new URL(request.url()).pathname;
    if (method === 'DELETE') deleted.push(path);
    if (path.startsWith('/api/v1/') && !['GET', 'HEAD', 'OPTIONS'].includes(method)
      && !(method === 'POST' && readPosts[path])) mutations.push(`${method} ${path}`);
  });
  await trackedRoute(page, '**/api/v1/sessions', async route => {
    if (!holdFirst || route.request().method() !== 'POST') { await route.continue(); return; }
    holdFirst = false;
    const response = await route.fetch();
    captured(await response.json() as Frame);
    await held;
    await route.fulfill({ response });
  });
  try {
    await page.goto('/');
    const obsolete = await firstCaptured;
    const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
    await page.getByLabel('Reconnect terminal').click();
    const replacement = await (await created).json() as Frame;
    expect(replacement.session_id).not.toBe(obsolete.session_id);
    await expect(page.locator('.status')).toContainText('Connected');
    release();
    await expect.poll(() => deleted).toContain(`/api/v1/sessions/${obsolete.session_id}`);
    await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'System', exact: true }).click();
    const system = page.getByRole('region', { name: 'System', exact: true });
    const scope = system.getByTestId('system-scope');
    await expect(system).toBeVisible();
    await expect(scope).toBeVisible();
    await expect(scope).toContainText(replacement.session_id.slice(0, 8));
    await expect(scope).toHaveAttribute('data-session-id', replacement.session_id);
    await expect(scope).toHaveAttribute('data-generation', replacement.generation);
    await expect(scope).toHaveAttribute('data-source-id', replacement.source.id);
    await expect.poll(async () => {
      const response = await page.request.get('/api/v1/sessions', fixtureHttp);
      expect(response.ok()).toBe(true);
      const registry = await response.json() as { sessions: { id: string }[] };
      return {
        obsolete: registry.sessions.some(session => session.id === obsolete.session_id),
        replacement: registry.sessions.some(session => session.id === replacement.session_id),
      };
    }).toEqual({ obsolete: false, replacement: true });
    await expect(page.locator('.status')).toContainText('Connected');
    expect(deleted).not.toContain(`/api/v1/sessions/${replacement.session_id}`);
    await expect(page.getByTestId('replay-step')).toBeEnabled();
    expect(mutations).toEqual([
      'POST /api/v1/sessions',
      'POST /api/v1/sessions',
      `DELETE /api/v1/sessions/${obsolete.session_id}`,
    ]);
  } finally { release(); }
});

test('a held generic workflow mutation releases pending with an ambiguous outcome and never repeats the write', async ({ page }) => {
  test.setTimeout(60_000);
  const { promise: held, resolve: release } = routeGate(page);
  const { promise: responseCaptured, resolve: captured } = Promise.withResolvers<JournalPutResponse>();
  let mutations = 0;
  let sessions = 0;
  page.on('request', request => {
    if (request.method() !== 'POST') return;
    if (request.url().endsWith('/api/v1/journal/put')) mutations++;
    if (request.url().endsWith('/api/v1/sessions')) sessions++;
  });
  await trackedRoute(page, '**/api/v1/journal/put', async route => {
    const response = await route.fetch();
    captured(await response.json() as JournalPutResponse);
    await held;
    await route.fulfill({ response });
  });
  try {
    await page.goto('/');
    await expect(page.locator('.status')).toContainText('Connected');
    if (!await page.getByRole('tablist', { name: 'Research pane', exact: true }).isVisible()) {
      await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
    }
    await page.getByRole('tablist', { name: 'Research pane', exact: true }).getByRole('tab', { name: 'Journal', exact: true }).click();
    const journal = page.getByRole('tabpanel', { name: 'Journal', exact: true });
    // A controlled textarea's text node becomes part of its wrapping label's
    // text after typing. Use the stable textbox accessible name, not label text.
    const rationale = journal.getByRole('textbox', { name: 'Rationale (required)', exact: true });
    const save = journal.getByRole('button', { name: 'Persist new journal note', exact: true });
    await expect(save).toBeEnabled();
    await rationale.fill('Real persisted note with intentionally withheld HTTP response');
    const submittedAt = performance.now();
    await save.click();
    const committed = await responseCaptured;
    await expect(save).toBeDisabled();
    await expect(rationale).toBeDisabled();
    await expect(rationale).toHaveValue('Real persisted note with intentionally withheld HTTP response');
    await expect(journal).toContainText('API response timed out after 30 seconds', { timeout: REQUEST_TIMEOUT_MS + 5000 });
    await expect(journal).toContainText('Outcome is ambiguous');
    await expect(journal).toContainText('No automatic retry or session replacement was made');
    expect(performance.now() - submittedAt).toBeGreaterThanOrEqual(REQUEST_TIMEOUT_MS);
    await expect(rationale).toBeEnabled();
    await expect(save).toBeEnabled();
    await expect(rationale).toHaveValue('Real persisted note with intentionally withheld HTTP response');
    // A read refresh may observe the already committed note. It must not replay
    // the write, clear the retained draft, or create a replacement session.
    await expect(journal.locator('.paper-journal-list article').filter({ hasText: committed.entry.entry_id })).toHaveCount(1);
    expect(mutations).toBe(1);
    expect(sessions).toBe(1);
    await rationale.fill('New draft owned after ambiguous timeout');
    const refreshed = page.waitForResponse(response => response.url().endsWith('/api/v1/journal/query'));
    release();
    await refreshed;
    await expect(rationale).toHaveValue('New draft owned after ambiguous timeout');
    await expect(save).toBeEnabled();
    expect(mutations).toBe(1);
    expect(sessions).toBe(1);
  } finally { release(); }
});
