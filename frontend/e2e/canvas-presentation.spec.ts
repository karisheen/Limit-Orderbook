import { expect, test, type Locator, type Page } from '@playwright/test';
import type { Catalog, Frame, NativeMarketData } from '../src/api';
import { fixtureHttp } from './fixture-http';

// Real demo sessions and canvas pixels. Only the drawing operation is fault
// injected; backend market evidence and successful draws are never substituted.
async function settlePresentation(page: Page) {
  await page.evaluate(async () => {
    for (let index = 0; index < 4; index++) {
      const { promise, resolve } = Promise.withResolvers<void>();
      requestAnimationFrame(() => resolve());
      await promise;
    }
  });
}

async function seek(page: Page, delivery: string) {
  const committed = page.waitForResponse(response => response.url().endsWith('/api/v1/replay') && response.request().method() === 'POST' && response.ok())
    .then(response => response.json() as Promise<Frame>);
  const drained = page.waitForResponse(async response => {
    const request = response.request();
    if (!/\/market-data(?:\?|$)/.test(response.url()) || request.method() !== 'POST' || !response.ok()) return false;
    const frame = await committed;
    const payload = request.postDataJSON() as Pick<Frame, 'session_id' | 'generation'>;
    if (payload.session_id !== frame.session_id || payload.generation !== frame.generation) return false;
    const batch = await response.json() as NativeMarketData;
    return batch.session_id === frame.session_id && batch.generation === frame.generation && !batch.has_more;
  });
  await page.getByLabel('Seek delivery').fill(delivery);
  await page.getByRole('button', { name: 'Seek', exact: true }).click();
  await expect(page.locator('.cursor')).toContainText(`${delivery} /`);
  await drained;
  await settlePresentation(page);
  return committed;
}

async function openDemo(page: Page) {
  await page.setViewportSize({ width: 1600, height: 1200 });
  await page.addInitScript(() => {
    const clear = CanvasRenderingContext2D.prototype.clearRect;
    CanvasRenderingContext2D.prototype.clearRect = function (...args) {
      if (this.canvas.closest('.canvas-host')) {
        this.canvas.dataset.testPaints = String(Number(this.canvas.dataset.testPaints ?? '0') + 1);
      }
      return clear.apply(this, args);
    };
    const fill = CanvasRenderingContext2D.prototype.fillRect;
    CanvasRenderingContext2D.prototype.fillRect = function (...args) {
      if (this.canvas.dataset.testFailDraw === 'true') throw new Error('Injected shared panel draw failure');
      return fill.apply(this, args);
    };
  });
  const response = await page.request.get('/api/v1/sources', fixtureHttp);
  expect(response.ok()).toBe(true);
  const catalog = await response.json() as Catalog;
  const demo = catalog.sources.find(source => source.mode === 'demo' && source.status === 'ready');
  if (!demo) throw new Error('A ready native synthetic demo source is required');
  const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.status() === 201);
  await page.goto(`/?source=${encodeURIComponent(demo.id)}`);
  const initial = await (await created).json() as Frame;
  await expect(page.locator('.status')).toContainText(/\bConnected$/i);
  await page.getByRole('combobox', { name: 'Layout preset', exact: true }).selectOption('execution');
  if (!initial.replay) throw new Error('The native demo must provide a replay cursor');
  const frame = await seek(page, (BigInt(initial.replay.total_deliveries) / 2n).toString());
  const panel = page.getByRole('region', { name: 'Book Imbalance', exact: true });
  const canvas = panel.locator('canvas');
  await canvas.scrollIntoViewIfNeeded();
  await expect(canvas).toHaveAttribute('data-test-paints', /^[1-9]\d*$/);
  await settlePresentation(page);
  return { frame, panel, canvas };
}

async function expectThemePixel(canvas: Locator) {
  await expect.poll(() => canvas.evaluate(node => {
    const canvas = node as HTMLCanvasElement;
    const reference = document.createElement('canvas');
    reference.width = reference.height = 1;
    const context = reference.getContext('2d')!;
    context.fillStyle = getComputedStyle(canvas).getPropertyValue('--bg-chart').trim();
    context.fillRect(0, 0, 1, 1);
    return [...canvas.getContext('2d')!.getImageData(0, 0, 1, 1).data].join(',')
      === [...context.getImageData(0, 0, 1, 1).data].join(',');
  })).toBe(true);
}

test('a shared panel draw failure is accessible, clears pixels, isolates siblings and retries explicitly', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const { panel, canvas } = await openDemo(page);
  const sibling = page.locator('[data-grid-panel="cvd"] canvas');
  await sibling.scrollIntoViewIfNeeded();
  await expect(sibling).toHaveAttribute('data-test-paints', /^[1-9]\d*$/);
  const siblingBefore = Number(await sibling.getAttribute('data-test-paints'));
  await canvas.evaluate(node => { (node as HTMLCanvasElement).dataset.testFailDraw = 'true'; });
  await page.getByRole('combobox', { name: 'Theme', exact: true }).selectOption('light');
  const alert = panel.getByRole('alert');
  await expect(alert).toContainText('Book Imbalance could not be drawn');
  await expect(alert).toContainText('Injected shared panel draw failure');
  expect(await canvas.evaluate(node => (node as HTMLCanvasElement).width)).toBe(0);
  await expect.poll(async () => Number(await sibling.getAttribute('data-test-paints'))).toBeGreaterThan(siblingBefore);
  const failedPaints = await canvas.getAttribute('data-test-paints');
  await page.getByRole('combobox', { name: 'Theme', exact: true }).selectOption('forest');
  await settlePresentation(page);
  expect(await canvas.getAttribute('data-test-paints')).toBe(failedPaints);
  await canvas.evaluate(node => { delete (node as HTMLCanvasElement).dataset.testFailDraw; });
  await alert.getByRole('button', { name: 'Retry drawing', exact: true }).click();
  await expect(alert).toHaveCount(0);
  await expect(canvas).toBeVisible();
  await expectThemePixel(canvas);
  expect(errors).toEqual([]);
});

test('paused shared panels repaint all themes and atomically follow DPR without an idle RAF loop', async ({ page, context }) => {
  const { frame, canvas } = await openDemo(page);
  for (const theme of ['light', 'forest', 'futuristic', 'dark-dull', 'light-dull', 'dark']) {
    const before = Number(await canvas.getAttribute('data-test-paints'));
    await page.getByRole('combobox', { name: 'Theme', exact: true }).selectOption(theme);
    await canvas.scrollIntoViewIfNeeded();
    await expect.poll(async () => Number(await canvas.getAttribute('data-test-paints'))).toBeGreaterThan(before);
    await expectThemePixel(canvas);
  }
  const cdp = await context.newCDPSession(page);
  await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1600, height: 1200, deviceScaleFactor: 2, mobile: false });
  await expect.poll(() => canvas.evaluate(node => {
    const canvas = node as HTMLCanvasElement;
    return { width: canvas.width, expectedWidth: canvas.parentElement!.clientWidth * devicePixelRatio,
      height: canvas.height, expectedHeight: canvas.parentElement!.clientHeight * devicePixelRatio,
      ratio: devicePixelRatio, transform: canvas.getContext('2d')!.getTransform().a };
  }).then(surface => surface.ratio === 2 && surface.width === surface.expectedWidth && surface.height === surface.expectedHeight && surface.transform === 2)).toBe(true);
  await settlePresentation(page);
  const paints = await canvas.getAttribute('data-test-paints');
  await settlePresentation(page);
  expect(await canvas.getAttribute('data-test-paints')).toBe(paints);
  const active = await (await page.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp)).json() as Frame;
  expect(active.replay?.cursor).toEqual(frame.replay?.cursor);
  expect(active.generation).toBe(frame.generation);
  await cdp.send('Emulation.clearDeviceMetricsOverride');
  await cdp.detach();
});

test('offscreen shared panels stop drawing while native data drains and return with current retained evidence', async ({ page }) => {
  const { frame, canvas } = await openDemo(page);
  const host = canvas.locator('..');
  await host.evaluate(node => { (node as HTMLElement).style.transform = 'translateX(-20000px)'; });
  await settlePresentation(page);
  const before = await canvas.getAttribute('data-test-paints');
  if (!frame.replay) throw new Error('The native demo must provide a replay cursor');
  const next = await seek(page, (BigInt(frame.replay.total_deliveries) * 3n / 4n).toString());
  await page.getByRole('combobox', { name: 'Theme', exact: true }).selectOption('light');
  await settlePresentation(page);
  expect(await canvas.getAttribute('data-test-paints')).toBe(before);
  expect(next.replay?.cursor).not.toEqual(frame.replay.cursor);
  await host.evaluate(node => { (node as HTMLElement).style.transform = ''; });
  await canvas.scrollIntoViewIfNeeded();
  await expect.poll(async () => Number(await canvas.getAttribute('data-test-paints'))).toBeGreaterThan(Number(before));
  await expectThemePixel(canvas);
  const returned = await canvas.evaluate(node => (node as HTMLCanvasElement).toDataURL());
  // A fresh panel at the same native cursor must agree with re-entry pixels.
  await page.getByRole('combobox', { name: 'Layout preset', exact: true }).selectOption('price');
  await page.getByRole('combobox', { name: 'Layout preset', exact: true }).selectOption('execution');
  const fresh = page.getByRole('region', { name: 'Book Imbalance', exact: true }).locator('canvas');
  await fresh.scrollIntoViewIfNeeded();
  await expect(fresh).toHaveAttribute('data-test-paints', /^[1-9]\d*$/);
  await expect.poll(() => fresh.evaluate(node => (node as HTMLCanvasElement).toDataURL())).toBe(returned);
});

// Qualification frame 017 captured the retained Graphite bitmap immediately
// after scrolling; frame 018 already contains Paper pixels. DOM visibility and
// matching backing dimensions alone do not acknowledge an offscreen repaint.
async function expectNarrowOBIPixels(canvas: Locator, theme: 'dark-dull' | 'light-dull', ratio: number) {
  await expect.poll(() => canvas.evaluate((node, expected) => {
    const canvas = node as HTMLCanvasElement;
    const host = canvas.parentElement!;
    const bounds = canvas.getBoundingClientRect();
    const width = Math.floor(host.clientWidth), height = Math.floor(host.clientHeight);
    const context = canvas.getContext('2d')!;
    const transform = context.getTransform();
    const style = getComputedStyle(canvas);
    const colors = expected.theme === 'light-dull'
      ? { background: '#fafafa', grid: '#e0e0e0', label: '#555555' }
      : { background: '#0c0c0c', grid: '#292929', label: '#a3a3a3' };
    const tokens = {
      background: style.getPropertyValue('--bg-chart').trim(),
      grid: style.getPropertyValue('--grid').trim(),
      label: style.getPropertyValue('--text-muted').trim(),
      font: style.getPropertyValue('--font-mono').trim(),
    };
    const checks = {
      theme: document.documentElement.dataset.theme === expected.theme,
      ratio: devicePixelRatio === expected.ratio,
      viewport: bounds.top >= 0 && bounds.bottom <= innerHeight && bounds.left >= 0 && bounds.right <= innerWidth,
      hostSize: width > 0 && height >= 24,
      backing: canvas.width === Math.round(width * expected.ratio) && canvas.height === Math.round(height * expected.ratio),
      transform: transform.a === expected.ratio && transform.d === expected.ratio
        && transform.b === 0 && transform.c === 0 && transform.e === 0 && transform.f === 0,
      notFailed: !host.hasAttribute('data-canvas-failed'),
      backgroundToken: tokens.background === colors.background,
      gridToken: tokens.grid === colors.grid,
      labelToken: tokens.label === colors.label,
    };
    const diagnostics = {
      expected, checks, colors, tokens, theme: document.documentElement.dataset.theme, ratio: devicePixelRatio,
      bounds: bounds.toJSON(), viewport: { width: innerWidth, height: innerHeight },
      host: { width, height }, backing: { width: canvas.width, height: canvas.height },
      transform: { a: transform.a, b: transform.b, c: transform.c, d: transform.d, e: transform.e, f: transform.f },
    };
    if (Object.values(checks).some(value => !value)) return { ready: false, stage: 'geometry and tokens', ...diagnostics };
    const gray = (color: string) => Number.parseInt(color.slice(1, 3), 16);
    const background = gray(colors.background), gridColor = gray(colors.grid);
    const corner = context.getImageData(0, 0, 1, 1).data;
    if (corner[0] !== background || corner[1] !== background || corner[2] !== background || corner[3] !== 255) {
      return { ready: false, stage: 'background pixel', corner: [...corner], ...diagnostics };
    }
    const yOf = (value: number) => 6 + ((1 - value) / 2) * (height - 12);
    // Either grid line may be covered by real imbalance bars; require actual
    // unoccluded theme-colored grid pixels, not a draw counter or DOM token.
    const grid = [0.5, -0.5].some(level => {
      const row = context.getImageData(0, Math.round(yOf(level)) * expected.ratio, canvas.width, 1).data;
      for (let offset = 0; offset < row.length; offset += 4) {
        if (row[offset] === gridColor && row[offset + 1] === gridColor && row[offset + 2] === gridColor && row[offset + 3] === 255) return true;
      }
      return false;
    });
    // Inspect actual neutral ink in both label regions. Independent canvases
    // can rasterize the same tiny font differently; glyph-for-glyph equality is
    // not a theme contract. Require opaque ink blended toward the expected text
    // color, including strong contrast that excludes the opposite theme's ink.
    const labelColor = gray(colors.label);
    const labelInk = [0.8, -0.8].map(level => {
      const x = 3 * expected.ratio, y = Math.floor((yOf(level) - 5) * expected.ratio);
      const w = 24 * expected.ratio, h = 10 * expected.ratio;
      const actual = context.getImageData(x, y, w, h).data;
      let pixels = 0, strongestCoverage = 0;
      for (let offset = 0; offset < actual.length; offset += 4) {
        const value = actual[offset]!;
        if (value !== actual[offset + 1] || value !== actual[offset + 2] || actual[offset + 3] !== 255) continue;
        const coverage = (value - background) / (labelColor - background);
        if (coverage >= 0.2 && coverage <= 1) {
          pixels++;
          strongestCoverage = Math.max(strongestCoverage, coverage);
        }
      }
      return { label: level > 0 ? 'BID' : 'ASK', pixels, strongestCoverage };
    });
    return grid && labelInk.every(ink => ink.pixels >= 8 && ink.strongestCoverage >= 0.6) ? { ready: true }
      : { ready: false, stage: 'grid and label pixels', grid, labelInk, corner: [...corner], ...diagnostics };
  }, { theme, ratio })).toEqual({ ready: true });
}

test('390px paused Paper and Graphite OBI reentry paints actual theme pixels and DPR backing', async ({ page, context }) => {
  // Use the ordinary real offline demo for permanent CI coverage. The separate
  // production collector exercises the populated recorded D1672 qualification.
  const { frame, panel, canvas } = await openDemo(page);
  expect(frame.source.synthetic).toBe(true);
  expect(frame.status).toBe('paused');
  // The execution preset omits Book/Tape grid cells. Balanced supplies the
  // normal side slots used by the narrow book/OBI/tape scrolling scenario.
  await page.getByRole('combobox', { name: 'Layout preset', exact: true }).selectOption('balanced');
  await page.setViewportSize({ width: 390, height: 844 });
  // Select the analytical chart before enabling duplicate-free native sides.
  const price = page.getByRole('tablist', { name: 'Chart workspace', exact: true })
    .getByRole('tab', { name: 'Price action', exact: true });
  await price.click();
  await expect(price).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('price-chart')).toBeVisible();
  await expect(panel).toBeVisible();
  await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeEnabled();
  await expect(page.getByRole('combobox', { name: 'Side evidence', exact: true })).toBeEnabled();
  await page.getByRole('combobox', { name: 'Side evidence', exact: true }).selectOption('native');
  await expect(page.locator('[data-grid-panel="orderBook"] #market-panel-dom')).toBeVisible();
  await expect(page.locator('[data-grid-panel="timeSales"] #market-panel-tape')).toBeVisible();
  const picker = page.getByRole('combobox', { name: 'Theme', exact: true });
  const disclosures = picker.locator('xpath=ancestor::details');
  for (let index = 0; index < await disclosures.count(); index++) {
    const details = disclosures.nth(index);
    if (await details.getAttribute('open') === null) await details.locator(':scope > summary').click();
  }
  const offscreen = () => canvas.evaluate(node => {
    const { promise, resolve } = Promise.withResolvers<void>();
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.target === node.parentElement && !entry.isIntersecting)) {
        observer.disconnect();
        resolve();
      }
    });
    observer.observe(node.parentElement!);
    return promise;
  });
  const cdp = await context.newCDPSession(page);
  try {
    for (const [theme, ratio] of [
      ['dark-dull', 1], ['light-dull', 1], ['dark-dull', 1],
      ['light-dull', 2], ['dark-dull', 2], ['light-dull', 1],
    ] as const) {
      await picker.scrollIntoViewIfNeeded();
      await offscreen();
      const retained = await canvas.evaluate(node => (node as HTMLCanvasElement).toDataURL());
      await picker.selectOption(theme);
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
      await cdp.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: ratio, mobile: false });
      await expect.poll(() => page.evaluate(() => devicePixelRatio)).toBe(ratio);
      await offscreen();
      // Theme/DPR changes must not clear or repaint a suspended surface.
      expect(await canvas.evaluate(node => (node as HTMLCanvasElement).toDataURL())).toBe(retained);
      await canvas.scrollIntoViewIfNeeded();
      await expectNarrowOBIPixels(canvas, theme, ratio);
      await expect(panel.getByRole('alert')).toHaveCount(0);
    }
    const response = await page.request.get(`/api/v1/sessions/${frame.session_id}`, fixtureHttp);
    expect(response.ok()).toBe(true);
    const active = await response.json() as Frame;
    expect(active.status).toBe('paused');
    expect(active.generation).toBe(frame.generation);
    expect(active.replay?.cursor).toEqual(frame.replay?.cursor);
  } finally {
    await cdp.send('Emulation.clearDeviceMetricsOverride');
    await cdp.detach();
  }
});
