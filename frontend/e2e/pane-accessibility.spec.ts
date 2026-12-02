import { expect, test } from '@playwright/test';
import type { Locator, Page, Request } from '@playwright/test';
import type { Catalog, Frame, VisualGrid, VisualizationInput } from '../src/api';

// Exercise real native demo sessions and browser hit testing; no substituted data.
async function openDemo(page: Page) {
  const response = await page.request.get('/api/v1/instruments');
  expect(response.ok()).toBe(true);
  const catalog = await response.json() as Catalog;
  const demo = catalog.sources.find(source => source.mode === 'demo' && source.status === 'ready');
  if (!demo) throw new Error('A ready native synthetic demo source is required');
  const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions')
    && response.request().method() === 'POST'
    && response.request().postDataJSON().source_id === demo.id && response.status() === 201);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  await expect(page.locator('.status')).toContainText(/\bConnected$/i);
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
  if ((page.viewportSize()?.width ?? 1440) <= 965) {
    await page.getByRole('tablist', { name: 'Market panes', exact: true }).getByRole('tab', { name: 'Liquidity', exact: true }).click();
  }
  const frame = await (await created).json() as Frame;
  if (!frame.replay) throw new Error('The native demo must provide a replay cursor');
  const middle = (BigInt(frame.replay.total_deliveries) / 2n).toString();
  await page.getByLabel('Seek delivery').fill(middle);
  const [seekRequest] = await Promise.all([
    page.waitForRequest(request => {
      if (!request.url().endsWith('/api/v1/replay') || request.method() !== 'POST') return false;
      const input = request.postDataJSON();
      return input.session_id === frame.session_id && input.generation === frame.generation
        && input.action === 'seek' && input.delivery_index === middle;
    }),
    page.getByRole('button', { name: 'Seek', exact: true }).click(),
  ]);
  const soughtHTTP = await completedNativeResponse(seekRequest, `Seek for session ${frame.session_id}`);
  expect(soughtHTTP.ok()).toBe(true);
  const sought = await soughtHTTP.json() as Frame;
  expect(sought.session_id).toBe(frame.session_id);
  expect(sought.source.id).toBe(frame.source.id);
  expect(sought.selection.instrument_id).toBe(frame.selection.instrument_id);
  expect(sought.replay?.cursor.delivery_index).toBe(middle);
  const admission = page.getByTestId('data-freshness').first();
  await expect(admission).toHaveAttribute('data-session-id', sought.session_id);
  await expect(admission).toHaveAttribute('data-generation', sought.generation);
  await expect(page.locator('.cursor')).toContainText(`${middle} /`);
  return sought;
}

async function completedNativeResponse(request: Request, scope: string) {
  const response = await request.response();
  if (!response) throw new Error(`${scope}: native request failed without a response (${request.failure()?.errorText ?? 'aborted'})`);
  expect(await response.finished(), `${scope}: native response must complete without abortion`).toBeNull();
  return response;
}

async function expectUnclipped(controls: Locator, scrollTarget = controls, selectNames: string[] = []) {
  await scrollTarget.scrollIntoViewIfNeeded();
  const snapshot = await controls.evaluateAll((elements, names) => ({
    counts: names.map(name => ({ name, count: elements.filter(element => element instanceof HTMLSelectElement
      && element.getAttribute('aria-label') === name).length })),
    controls: elements.map(element => {
      const bounds = element.getBoundingClientRect();
      const pane = element.closest('.chart-pane')!.getBoundingClientRect();
      const center = document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
      return {
        label: element.getAttribute('aria-label') ?? element.textContent,
        inViewportY: bounds.top >= 0 && bounds.bottom <= window.innerHeight,
        unclipped: bounds.left >= pane.left && bounds.right <= pane.right
          && bounds.left >= 0 && bounds.right <= window.innerWidth
          && bounds.top >= pane.top && bounds.bottom <= pane.bottom
          && (center === element || !!center && element.contains(center)),
      };
    }),
  }), selectNames);
  for (const { name, count } of snapshot.counts) expect(count, `${name}: exactly one select`).toBe(1);
  expect(snapshot.controls.length, 'Controls must be present').toBeGreaterThan(0);
  for (const [index, control] of snapshot.controls.entries()) {
    // A wrapped toolbar taller than the viewport still needs every control checked
    // at its real scrolled position; offscreen geometry is never treated as a pass.
    if (!control.inViewportY && snapshot.controls.length > 1) {
      await expectUnclipped(controls.nth(index));
    } else {
      expect(control.inViewportY, `${control.label}: vertically inside viewport`).toBe(true);
      expect(control.unclipped, `${control.label}: inside pane and viewport, with an unobstructed center`).toBe(true);
    }
  }
}

async function tabTo(page: Page, control: Locator, key: 'Tab' | 'Shift+Tab' = 'Tab') {
  // Traverse with real keys. Measure the local, currently tabbable candidates only
  // on the first focus observation, rather than adding a page-wide protocol scan.
  let candidates = 1;
  for (let index = 0; index < candidates; index++) {
    await page.keyboard.press(key);
    const state = await control.evaluate((element, countCandidates) => {
      const focused = element === document.activeElement;
      if (focused || !countCandidates) return { focused, candidates: 0 };
      const scope = element.closest('[data-pane], .workspace-configuration');
      if (!scope) throw new Error('Keyboard traversal requires its pane or workspace configuration scope');
      const candidates = Array.from(scope.querySelectorAll<HTMLElement>('button, input, select, textarea, a[href], summary, [tabindex]'))
        .filter(candidate => candidate.tabIndex >= 0 && !candidate.matches(':disabled')
          && candidate.getClientRects().length > 0 && getComputedStyle(candidate).visibility !== 'hidden').length;
      return { focused, candidates };
    }, index === 0);
    if (state.focused) return;
    if (index === 0) candidates = state.candidates;
  }
  await expect(control).toBeFocused();
}

for (const width of [320, 390, 1280, 1920]) {
  for (const [id, title, rows] of [['heatmap', 'Liquidity', 128], ['flow', 'Order flow', 32]] as const) {
    test(`${title} pane actions, Escape focus and Inspector navigation remain usable at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      const owner = await openDemo(page);
      if (width <= 965) await page.getByRole('tablist', { name: 'Market panes', exact: true }).getByRole('tab', { name: id === 'heatmap' ? 'Liquidity' : 'Flow', exact: true }).click();
      const pane = page.getByTestId(`chart-pane-${id}`);
      const chart = pane.getByTestId('market-charts');
      await pane.locator('.m4-chart-plot').scrollIntoViewIfNeeded();
      await expect(chart).toHaveAttribute('data-painted-view-id', /.+/);
      const freshness = pane.getByTestId('chart-freshness');
      await expect(freshness).toHaveAttribute('data-session-id', owner.session_id);
      await expect(freshness).toHaveAttribute('data-generation', owner.generation);
      const toolbarControls = pane.getByLabel('Chart mode', { exact: true })
        .or(pane.getByLabel('Time bucket', { exact: true }))
        .or(pane.getByLabel('Price aggregation', { exact: true }))
        .or(pane.locator('.chart-pane-actions button'));
      await expectUnclipped(toolbarControls, pane.locator('.chart-pane-header'), ['Chart mode', 'Time bucket', 'Price aggregation']);

      // Price recenter remains keyboard reachable without resuming frozen time.
      const freeze = pane.getByTestId('view-freeze');
      await freeze.click();
      await expect(freeze).toHaveAttribute('aria-pressed', 'true');
      const frozenStart = await chart.getAttribute('data-start-ns');
      const frozenEnd = await chart.getAttribute('data-end-ns');
      await expect(freshness).toHaveAttribute('data-view-id', (await chart.getAttribute('data-painted-view-id'))!);
      await expect(freshness).toHaveAttribute('data-clock-id', /.+/);
      const frozenClock = await freshness.getAttribute('data-clock-id');
      const settings = pane.getByRole('button', { name: `${title} settings`, exact: true });
      const settingsPanel = pane.locator('.chart-pane-settings');
      await tabTo(page, settings);
      await page.keyboard.press('Enter');
      await expect(settingsPanel).toBeVisible();
      await expect(settings).toBeFocused();
      const recenter = pane.getByTestId('view-recenter');
      await tabTo(page, recenter);
      expect(await recenter.evaluate(element => {
        const style = getComputedStyle(element);
        return element.matches(':focus-visible') && style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0;
      })).toBe(true);
      const recenterScope = `${id} recenter for session ${owner.session_id}, generation ${owner.generation}, clock ${frozenClock}`;
      await expect(freshness, recenterScope).toHaveAttribute('data-session-id', owner.session_id);
      await expect(freshness, recenterScope).toHaveAttribute('data-generation', owner.generation);
      const recenterBoundary = await page.evaluate(() => Date.now());
      // Observe a new request start, not late headers from an outstanding automatic
      // recenter. Its exact request owns the response, including a failed/aborted one.
      const [centeredRequest] = await Promise.all([
        page.waitForRequest(request => {
          if (!request.url().endsWith('/api/v1/visualization') || request.method() !== 'POST') return false;
          const input = request.postDataJSON() as VisualizationInput & Pick<Frame, 'session_id' | 'generation'>;
          if (input.rows !== rows || input.recenter !== true) return false;
          expect(input.session_id, `${recenterScope}: owner changed before explicit recenter`).toBe(owner.session_id);
          expect(input.generation, `${recenterScope}: generation changed before explicit recenter`).toBe(owner.generation);
          return input.start_ns === frozenStart && input.end_ns === frozenEnd;
        }),
        page.keyboard.press('Enter'),
      ]);
      const centeredHTTP = await completedNativeResponse(centeredRequest, recenterScope);
      expect(centeredRequest.timing().startTime, `${recenterScope}: request must start after the action boundary`).toBeGreaterThanOrEqual(recenterBoundary);
      expect(centeredHTTP.ok()).toBe(true);
      const centered = await centeredHTTP.json() as VisualGrid;
      expect(centered.generation, recenterScope).toBe(owner.generation);
      expect(centered.instrument_id, recenterScope).toBe(owner.selection.instrument_id);
      expect(centered.clock_id, recenterScope).toBe(frozenClock);
      await expect(freshness, recenterScope).toHaveAttribute('data-session-id', owner.session_id);
      await expect(freshness, recenterScope).toHaveAttribute('data-generation', owner.generation);
      expect(centered.start_ns).toBe(frozenStart);
      expect(centered.end_ns).toBe(frozenEnd);
      await pane.locator('.m4-chart-plot').scrollIntoViewIfNeeded();
      await expect(chart).toHaveAttribute('data-painted-view-id', centered.view_id);
      await expect(freeze).toHaveAttribute('aria-pressed', 'true');
      await expect(settingsPanel).toHaveCount(0);
      await expect(settings).toBeFocused();
      // Resume is explicit; subsequent navigation does not rely on price fitting
      // to silently restart automatic chart refresh.
      await tabTo(page, freeze, 'Shift+Tab');
      await page.keyboard.press('Enter');
      await expect(freeze).toHaveAttribute('aria-pressed', 'false');
      const maximize = pane.getByRole('button', { name: `Maximize ${title}`, exact: true });
      await maximize.press('Enter');
      await expect(page.getByTestId('workspace')).toHaveAttribute('data-maximized', id);
      await page.keyboard.press('Enter');
      await expect(maximize).toBeFocused();
      await expect(page.getByTestId('workspace')).toHaveAttribute('data-maximized', '');

      await settings.click();
      await expect(settingsPanel).toBeVisible();
      expect(await settingsPanel.evaluate(element => element.getBoundingClientRect().top >= element.parentElement!.querySelector('header')!.getBoundingClientRect().bottom)).toBe(true);
      await tabTo(page, pane.getByLabel('Chart range', { exact: true }));
      await page.keyboard.press('Escape');
      await expect(settingsPanel).toHaveCount(0);
      await expect(settings).toBeFocused();
      await expect(settings).toHaveAttribute('aria-expanded', 'false');
      await page.keyboard.press('Enter');
      await tabTo(page, pane.getByRole('button', { name: `Close ${title} settings`, exact: true }));
      await page.keyboard.press('Enter');
      await expect(settingsPanel).toHaveCount(0);
      await expect(settings).toBeFocused();

      const inspector = pane.getByRole('button', { name: `${title} Inspector`, exact: true });
      await page.keyboard.press('Enter');
      await tabTo(page, inspector);
      await page.keyboard.press('Enter');
      await expect(settingsPanel).toHaveCount(0);
      await expect(settings).toHaveAttribute('aria-expanded', 'true');
      await expect(pane.getByRole('button', { name: 'Close Chart Inspector', exact: true })).toBeFocused();
      // Navigation belongs to the explicit Legend & navigation disclosure.
      // A normal click verifies actual browser hit testing, not DOM dispatch.
      await pane.locator('.m4-chart-guide > summary').click();
      await expect(pane.locator('.m4-chart-guide')).toHaveAttribute('open', '');
      const beforeStart = BigInt((await chart.getAttribute('data-start-ns'))!);
      const beforeEnd = BigInt((await chart.getAttribute('data-end-ns'))!);
      const zoom = pane.getByRole('button', { name: 'Zoom chart in', exact: true });
      await expectUnclipped(zoom);
      const [zoomRequest] = await Promise.all([
        page.waitForRequest(request => {
          if (!request.url().endsWith('/api/v1/visualization') || request.method() !== 'POST') return false;
          const input = request.postDataJSON() as VisualizationInput & Pick<Frame, 'session_id' | 'generation'>;
          return input.session_id === owner.session_id && input.generation === owner.generation
            && input.rows === rows && input.start_ns != null && input.end_ns != null
            && BigInt(input.end_ns) - BigInt(input.start_ns) < beforeEnd - beforeStart;
        }),
        zoom.click(),
      ]);
      const response = await completedNativeResponse(zoomRequest, `${id} zoom for session ${owner.session_id}, generation ${owner.generation}`);
      expect(response.ok()).toBe(true);
      const changed = await response.json() as VisualGrid;
      expect(changed.generation).toBe(owner.generation);
      expect(changed.instrument_id).toBe(owner.selection.instrument_id);
      expect(changed.clock_id).toBe(frozenClock);
      expect(BigInt(changed.end_ns) - BigInt(changed.start_ns)).toBeLessThan(beforeEnd - beforeStart);
      await pane.locator('.m4-chart-plot').scrollIntoViewIfNeeded();
      await expect(chart).toHaveAttribute('data-painted-view-id', changed.view_id);
      await expect(pane.locator('.chart-pane-follow')).toHaveText('Pinned');
      await page.keyboard.press('Escape');
      await expect(pane.locator('.m4-chart-guide')).not.toHaveAttribute('open', '');
      await expect(pane.locator('.m4-chart-guide > summary')).toBeFocused();
      await expect(pane.getByRole('complementary', { name: 'Chart Inspector' })).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(pane.getByRole('complementary', { name: 'Chart Inspector' })).toBeHidden();
      await expect(settings).toHaveAttribute('aria-expanded', 'false');
      await expect(settings).toBeFocused();
      await page.keyboard.press('Enter');
      await tabTo(page, inspector);
      await page.keyboard.press('Enter');
      await expect(pane.getByRole('button', { name: 'Close Chart Inspector', exact: true })).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(pane.getByRole('complementary', { name: 'Chart Inspector' })).toBeHidden();
      await expect(settings).toBeFocused();
      await expect(settings).toHaveAttribute('aria-expanded', 'false');
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    });
  }
}

test('Escape closes focused DOM disclosures before restoring a maximized pane', async ({ page }) => {
  await openDemo(page);
  await page.getByRole('tablist', { name: 'Chart workspace', exact: true }).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  const workspace = page.getByTestId('workspace');
  const dom = page.locator('[data-pane="dom"]');
  const settings = dom.locator('.dom-settings');
  const settingsSummary = settings.locator(':scope > summary');
  await dom.getByRole('button', { name: 'Maximize DOM', exact: true }).click();
  await expect(workspace).toHaveAttribute('data-maximized', 'dom');
  await settingsSummary.click();
  await tabTo(page, settings.getByLabel('DOM quantity units', { exact: true }));
  await page.keyboard.press('Escape');
  await expect(settings).not.toHaveAttribute('open', '');
  await expect(settingsSummary).toBeFocused();
  await expect(workspace).toHaveAttribute('data-maximized', 'dom');
  await page.keyboard.press('Escape');
  await expect(workspace).toHaveAttribute('data-maximized', '');
  await expect(page.locator('[data-pane="tape"]')).toBeVisible();

  await settingsSummary.click();
  const scope = settings.locator('.dom-scope');
  const scopeSummary = scope.locator(':scope > summary');
  await scopeSummary.click();
  await expect(scope).toHaveAttribute('open', '');
  await expect(scopeSummary).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(scope).not.toHaveAttribute('open', '');
  await expect(scopeSummary).toBeFocused();
  await expect(settings).toHaveAttribute('open', '');
  await page.keyboard.press('Escape');
  await expect(settings).not.toHaveAttribute('open', '');
  await expect(settingsSummary).toBeFocused();
});

for (const width of [320, 390]) {
  test(`market tabs support keyboard selection, view changes and desktop resize at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await openDemo(page);
    const tabs = page.getByRole('tablist', { name: 'Market panes', exact: true });
    const charts = page.getByRole('tablist', { name: 'Chart workspace', exact: true });
    const liquidity = tabs.getByRole('tab', { name: 'Liquidity', exact: true });
    await liquidity.focus();
    for (const [key, name, id] of [
      ['ArrowRight', 'Flow', 'flow'], ['End', 'Tape', 'tape'],
      ['ArrowRight', 'Price', 'price'], ['ArrowLeft', 'Tape', 'tape'],
      ['Home', 'Price', 'price'], ['ArrowRight', 'Liquidity', 'heatmap'],
      ['ArrowRight', 'Flow', 'flow'], ['ArrowRight', 'Book', 'dom'],
    ] as const) {
      await page.keyboard.press(key);
      const tab = tabs.getByRole('tab', { name, exact: true });
      await expect(tab).toBeFocused();
      await expect(tab).toHaveAttribute('aria-selected', 'true');
      await expect(tabs.locator('[tabindex="0"]')).toHaveCount(1);
      await expect(page.locator(`#market-panel-${id}`)).toBeVisible();
      await expect(page.locator('[id^="market-panel-"]:visible')).toHaveCount(1);
      expect(await tab.evaluate(element => element.matches(':focus-visible')
        && getComputedStyle(element).outlineStyle !== 'none')).toBe(true);
    }
    await page.getByRole('button', { name: 'Maximize DOM', exact: true }).click();
    await expect(page.getByTestId('workspace')).toHaveAttribute('data-maximized', 'dom');
    await tabs.getByRole('tab', { name: 'Flow', exact: true }).click();
    await expect(page.getByTestId('workspace')).toHaveAttribute('data-maximized', '');
    await expect(page.getByTestId('chart-pane-flow')).toBeVisible();
    await tabs.getByRole('tab', { name: 'Book', exact: true }).click();
    await page.getByRole('button', { name: 'Maximize DOM', exact: true }).click();
    await charts.getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
    await expect(page.getByTestId('workspace')).toHaveAttribute('data-maximized', '');
    await expect(liquidity).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('chart-pane-heatmap')).toBeVisible();
    await expect(page.getByTestId('price-chart')).toBeHidden();
    await expect(page.locator('[id^="market-panel-"]:visible')).toHaveCount(1);
    await tabs.getByRole('tab', { name: 'Price', exact: true }).click();
    await tabs.getByRole('tab', { name: 'Book', exact: true }).click();
    await charts.getByRole('tab', { name: 'Price action', exact: true }).click();
    await expect(tabs.getByRole('tab', { name: 'Price', exact: true })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('price-chart')).toBeVisible();
    await expect(page.getByTestId('chart-pane-heatmap')).toBeHidden();
    await expect(page.locator('[id^="market-panel-"]:visible')).toHaveCount(1);
    await tabs.getByRole('tab', { name: 'Flow', exact: true }).click();
    await tabs.getByRole('tab', { name: 'Tape', exact: true }).click();
    await expect(charts.getByRole('tab', { name: 'Native book & tape', exact: true })).toHaveAttribute('aria-selected', 'true');
    await expect(page.locator('[data-pane="tape"]')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

    await tabs.getByRole('tab', { name: 'Flow', exact: true }).focus();
    await page.setViewportSize({ width: 966, height: 900 });
    await expect(tabs).toBeHidden();
    expect(await page.evaluate(() => {
      const active = document.activeElement;
      return active instanceof HTMLElement && active !== document.body && active.getClientRects().length > 0;
    })).toBe(true);
    for (const id of ['dom', 'tape']) await expect(page.locator(`#market-panel-${id}`)).toBeVisible();
    for (const id of ['price', 'heatmap', 'flow']) await expect(page.locator(`#market-panel-${id}`)).toBeHidden();
    await page.setViewportSize({ width, height: 900 });
    await expect(tabs.getByRole('tab', { name: 'Tape', exact: true })).toHaveAttribute('aria-selected', 'true');
    await expect(page.locator('[data-pane="tape"]')).toBeVisible();
    await charts.getByRole('tab', { name: 'Liquidity & flow', exact: true }).click();
    await expect(liquidity).toHaveAttribute('aria-selected', 'true');
    await page.setViewportSize({ width: 966, height: 900 });
    for (const id of ['heatmap', 'flow']) await expect(page.locator(`#market-panel-${id}`)).toBeVisible();
    for (const id of ['price', 'dom', 'tape']) await expect(page.locator(`#market-panel-${id}`)).toBeHidden();
    const split = page.getByRole('separator', { name: 'Chart split', exact: true });
    await split.press('Home');
    await expect(split).toHaveAttribute('aria-valuenow', '30');
    await page.setViewportSize({ width, height: 900 });
    await expect(liquidity).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('chart-pane-heatmap')).toBeVisible();

    const configuration = page.locator('.workspace-configuration > summary').filter({ hasText: 'Source / workspace' });
    await configuration.press('Enter');
    await tabTo(page, page.getByLabel('Data source', { exact: true }));
    await page.keyboard.press('Escape');
    await expect(page.getByLabel('Data source', { exact: true })).toBeHidden();
    await expect(configuration).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
}

test('unified chart tabs support keyboard selection across reference and native views', async ({ page }) => {
  await openDemo(page);
  const tabs = page.getByRole('tablist', { name: 'Chart workspace', exact: true });
  await tabs.getByRole('tab', { name: 'Liquidity & flow', exact: true }).focus();
  for (const [key, name, panel] of [
    ['ArrowRight', 'Native book & tape', 'dom'],
    ['ArrowRight', 'Price action', 'price'],
    ['ArrowRight', 'Resting', 'heatmap'],
    ['ArrowRight', 'Executed', 'heatmap'],
    ['ArrowRight', 'Footprint', null],
    ['ArrowRight', 'Liquidity & flow', 'heatmap'],
    ['End', 'Native book & tape', 'tape'],
    ['Home', 'Price action', 'price'],
    ['ArrowLeft', 'Native book & tape', 'dom'],
  ] as const) {
    await page.keyboard.press(key);
    const tab = tabs.getByRole('tab', { name, exact: true });
    await expect(tab).toBeFocused();
    await expect(tab).toHaveAttribute('aria-selected', 'true');
    await expect(tabs.locator('[tabindex="0"]')).toHaveCount(1);
    if (panel) await expect(page.locator(`#market-panel-${panel}`)).toBeVisible();
    if (name === 'Footprint') {
      await expect(page.locator('#native-footprint')).toBeVisible();
      await expect(page.getByTestId('price-chart')).toBeHidden();
      await expect(page.getByTestId('chart-pane-heatmap')).toBeHidden();
      await expect(page.locator('#market-panel-dom')).toBeHidden();
    }
    expect(await tab.evaluate(element => element.matches(':focus-visible')
      && getComputedStyle(element).outlineStyle !== 'none')).toBe(true);
  }
});

test('closed Inspector bodies are absent and reopening preserves exact disclosures and navigation', async ({ page }) => {
  await openDemo(page);
  const pane = page.getByTestId('chart-pane-heatmap');
  await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-painted-view-id', /.+/);
  await pane.getByTestId('view-freeze').click();
  const inspector = pane.locator('.m4-chart-inspector');
  await expect(inspector.locator('table, select, pre')).toHaveCount(0);
  const open = async () => {
    await pane.getByRole('button', { name: 'Liquidity settings', exact: true }).click();
    await pane.getByRole('button', { name: 'Liquidity Inspector', exact: true }).click();
  };
  await open();
  await expect(inspector.locator('table, select, pre')).toHaveCount(0);
  await inspector.locator('.m4-chart-guide > summary').click();
  await inspector.locator('.m4-chart-readout > summary').click();
  await inspector.locator('.m4-clock-mapping > summary').click();
  await expect(inspector.getByLabel('Exact visible price row')).toBeVisible();
  await expect(inspector.locator('.m4-clock-mapping pre')).toBeVisible();
  const bounds = await pane.getByTestId('market-charts').getAttribute('data-start-ns');
  await pane.getByRole('button', { name: 'Close Chart Inspector', exact: true }).click();
  await expect(inspector.locator('table, select, pre')).toHaveCount(0);
  await open();
  for (const selector of ['.m4-chart-guide', '.m4-chart-readout', '.m4-clock-mapping']) {
    await expect(inspector.locator(selector)).toHaveAttribute('open', '');
  }
  await expect(inspector.getByLabel('Exact visible price row')).toBeVisible();
  await expect(pane.getByTestId('market-charts')).toHaveAttribute('data-start-ns', bounds!);
  await expect(pane.getByTestId('view-freeze')).toHaveAttribute('aria-pressed', 'true');
});

test('one pointer owns chart pan and foreign cancellation cannot commit or cancel it', async ({ page }) => {
  await openDemo(page);
  const pane = page.getByTestId('chart-pane-heatmap');
  const chart = pane.getByTestId('market-charts');
  const plot = pane.locator('.m4-chart-plot');
  await expect(chart).toHaveAttribute('data-painted-view-id', /.+/);
  await pane.getByTestId('view-freeze').click();
  const before = await chart.getAttribute('data-start-ns');
  const bounds = (await plot.boundingBox())!;
  await plot.evaluate(element => element.addEventListener('pointerdown', event => {
    if (event instanceof PointerEvent) element.setAttribute('data-test-pointer', String(event.pointerId));
  }, { once: true }));
  await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
  await page.mouse.down();
  await expect(plot).toHaveAttribute('data-dragging', 'true');
  await plot.dispatchEvent('pointerdown', { pointerId: 99, isPrimary: false, button: 0, clientX: bounds.x + 10, clientY: bounds.y + 10 });
  await plot.dispatchEvent('pointercancel', { pointerId: 99, isPrimary: false });
  await plot.dispatchEvent('pointerup', { pointerId: 99, isPrimary: false, clientX: bounds.x + 200, clientY: bounds.y + 200 });
  await expect(plot).toHaveAttribute('data-dragging', 'true');
  await expect(chart).toHaveAttribute('data-start-ns', before!);
  await plot.evaluate(element => {
    const pointerId = Number(element.getAttribute('data-test-pointer'));
    element.dispatchEvent(new PointerEvent('pointercancel', { pointerId, isPrimary: true, bubbles: true }));
  });
  await expect(plot).not.toHaveAttribute('data-dragging', 'true');
  await page.mouse.move(bounds.x + bounds.width / 2 + 60, bounds.y + bounds.height / 2);
  await page.mouse.up();
  await expect(chart).toHaveAttribute('data-start-ns', before!);
});
