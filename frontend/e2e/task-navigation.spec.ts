import { expect, test, type Locator, type Page, type Request, type Response } from '@playwright/test';
import type { Frame, GroupedLadder } from '../src/api';
import type { GridLayout } from '../src/grid/layout';
import { fixtureHttp, readFixtureCatalog } from './fixture-http';

// Run against the normal Playwright server and its real, offline synthetic source.
// No intercepted responses, injected stores, global resets or durable paper writes.
const destinations = ['Market', 'Microstructure', 'Capture & Replay', 'Simulation', 'Research', 'System'] as const;
type TaskName = typeof destinations[number];
const rail = (page: Page) => page.getByRole('navigation', { name: 'Task navigation', exact: true });
const directory = (page: Page) => page.getByRole('dialog', { name: 'Function directory', exact: true });
const searchFunctions = (page: Page) => directory(page).getByRole('combobox', { name: 'Search functions', exact: true });
const workflowTabs = (page: Page) => page.getByRole('tablist', { name: 'Research pane', exact: true });
const chartTabs = (page: Page) => page.getByRole('tablist', { name: 'Chart workspace', exact: true });

// POST is also the native read protocol. Exempt only known reads and paint ACKs;
// every other write-method/path pair is an operational mutation, including new
// sessions, subscriptions, transport, capture, paper, journal and alert writes.
const readPosts: Readonly<Record<string, true>> = {
  '/api/v1/market-data': true,
  '/api/v1/visualization': true,
  '/api/v1/visualization/ack': true,
  '/api/v1/ladder': true,
  '/api/v1/candles': true,
  '/api/v1/positioning': true,
  '/api/v1/costs': true,
  '/api/v1/proposal-risk': true,
  '/api/v1/paper/query': true,
  '/api/v1/paper/runs': true,
  '/api/v1/paper/archive': true,
  '/api/v1/journal/query': true,
  '/api/v1/alerts/query': true,
  '/api/v1/alerts/evidence': true,
  '/api/v1/context': true,
  '/api/v1/research/query': true,
};
function mutation(request: Request) {
  const path = new URL(request.url()).pathname;
  const method = request.method();
  if (!path.startsWith('/api/v1/') || ['GET', 'HEAD', 'OPTIONS'].includes(method)) return null;
  return method === 'POST' && readPosts[path] ? null : `${method} ${path}`;
}
const observed = new WeakMap<Page, { created: Promise<Frame>[]; mutations: string[] }>();
test.beforeEach(async ({ page }) => {
  const ledger = { created: [] as Promise<Frame>[], mutations: [] as string[] };
  observed.set(page, ledger);
  page.on('request', request => {
    const operation = mutation(request);
    if (operation) ledger.mutations.push(operation);
  });
  page.on('response', response => {
    if (new URL(response.url()).pathname === '/api/v1/sessions' && response.request().method() === 'POST' && response.ok()) {
      ledger.created.push(response.json() as Promise<Frame>);
    }
  });
});
test.afterEach(async ({ page, request }) => {
  // Close this document before releasing only its own IDs. Never clear backend state.
  await page.close();
  for (const id of new Set((await Promise.all(observed.get(page)!.created)).map(frame => frame.session_id))) {
    const response = await request.delete(`/api/v1/sessions/${id}`, fixtureHttp);
    expect(response.ok() || response.status() === 404).toBe(true);
  }
});

async function responseBody<T>(pending: Promise<Response>): Promise<T> {
  const response = await pending;
  expect(response.ok(), `${response.status()} ${response.url()}: ${await response.text()}`).toBe(true);
  return await response.json() as T;
}
async function openDemo(page: Page) {
  const catalog = await readFixtureCatalog(page.request);
  const source = catalog.sources.find(item => item.mode === 'demo' && item.status === 'ready');
  if (!source) throw new Error('Task navigation requires the actual ready offline synthetic demo');
  const pending = page.waitForResponse(reply => new URL(reply.url()).pathname === '/api/v1/sessions' && reply.request().method() === 'POST');
  await page.goto(`/?source=${encodeURIComponent(source.id)}`);
  const frame = await responseBody<Frame>(pending);
  expect(frame.source.id).toBe(source.id);
  expect(frame.source.synthetic).toBe(true);
  expect(frame.status).toBe('paused');
  expect(frame.replay).not.toBeNull();
  await expect(page.locator('.status')).toContainText(/Connected/i);
  await expect(page.getByTestId('replay-play')).toBeEnabled();
  await expect(page.getByRole('main', { name: 'Market', exact: true })).toBeVisible();
  return frame;
}
async function sameOwner(page: Page, before: Frame, writes: readonly string[]) {
  const response = await page.request.get(`/api/v1/sessions/${before.session_id}`, fixtureHttp);
  expect(response.ok()).toBe(true);
  const after = await response.json() as Frame;
  expect(after.session_id).toBe(before.session_id);
  expect(after.generation).toBe(before.generation);
  expect(after.source).toEqual(before.source);
  expect(after.selection).toEqual(before.selection);
  expect(after.replay?.cursor).toEqual(before.replay?.cursor);
  expect(after.status).toBe('paused');
  await expect(page.locator('.cursor')).toHaveText(`${before.replay!.cursor.delivery_index} / ${before.replay!.total_deliveries} · ${before.replay!.speed}×`);
  await expect(page.locator('.source-banner')).toContainText('SYNTHETIC DEMO');
  expect(observed.get(page)!.created).toHaveLength(1);
  expect(observed.get(page)!.mutations).toEqual(writes);
}
async function task(page: Page, name: TaskName) {
  await rail(page).getByRole('button', { name, exact: true }).click();
  await expect(rail(page).getByRole('button', { name, exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(rail(page).locator('[aria-current="page"]')).toHaveCount(1);
  await expect(page.getByRole('main')).toHaveCount(1);
  await expect(page.getByRole('main', { name, exact: true })).toBeVisible();
}
async function actualPanel(page: Page, name: TaskName) {
  const main = page.getByRole('main', { name, exact: true });
  switch (name) {
    case 'Market':
      await expect(main.getByRole('region', { name: 'Chart panel', exact: true })).toBeVisible();
      await expect(chartTabs(page)).toBeVisible();
      break;
    case 'Microstructure':
      await expect(main.getByRole('region', { name: 'Chart panel', exact: true })).toBeVisible();
      await expect(workflowTabs(page).getByRole('tab', { name: 'Core analytics', exact: true })).toHaveAttribute('aria-selected', 'true');
      await expect(main.getByRole('tabpanel', { name: 'Core analytics', exact: true }).getByRole('tablist', { name: 'Analytics view', exact: true })).toBeVisible();
      break;
    case 'Capture & Replay':
      await expect(main.getByRole('combobox', { name: 'Capture scope', exact: true })).toBeVisible();
      await expect(main.getByText('Recording is available for public live data only.', { exact: true })).toBeVisible();
      await expect(main.getByRole('button', { name: /^Record (selected instrument|session cohort)$/ })).toBeDisabled();
      await expect(main.getByRole('button', { name: 'Stop recording', exact: true })).toBeDisabled();
      break;
    case 'Simulation':
      await expect(main.getByRole('tabpanel', { name: 'Paper', exact: true })).toBeVisible();
      await expect(main.getByRole('heading', { name: 'Paper execution — native spot / perpetual simulation', exact: true })).toBeVisible();
      await expect(main.getByRole('button', { name: 'Refresh native state', exact: true })).toBeEnabled();
      break;
    case 'Research':
      await expect(main.getByRole('tabpanel', { name: 'Research', exact: true })).toBeVisible();
      await expect(main.getByRole('heading', { name: 'Offline research history', exact: true })).toBeVisible();
      await expect(main.getByRole('region', { name: 'Research attempt index', exact: true })).toBeVisible();
      await expect(main.getByRole('button', { name: 'Refresh research', exact: true })).toBeEnabled();
      break;
    case 'System':
      await expect(main.locator('.diagnostics')).toHaveAttribute('open', '');
      await expect(main.locator('.telemetry')).toBeVisible();
      await expect(main.getByText('Selected-market evidence reasons', { exact: true })).toBeVisible();
      break;
  }
}
async function disclose(details: Locator) {
  if (await details.getAttribute('open') === null) await details.locator(':scope > summary').click();
}
async function frozenBook(page: Page) {
  const settings = page.locator('.dom-settings');
  await disclose(settings);
  await disclose(settings.locator('.dom-scope'));
  await disclose(settings.locator('.evidence'));
  const evidence = settings.locator('.evidence pre');
  await expect(evidence).toContainText('"generation"');
  const result = JSON.parse(await evidence.textContent() ?? 'null') as GroupedLadder;
  await settings.locator(':scope > summary').click();
  return result;
}
async function watchlist(page: Page) {
  const summary = page.locator('summary').filter({ hasText: /^Watchlist$/ });
  await disclose(summary.locator('..'));
  await expect(page.getByRole('searchbox', { name: 'Search instruments', exact: true })).toBeVisible();
  return summary;
}

// Native JSON below comes from the consumer's visible exact-evidence disclosure,
// not application internals. The paper inputs are deliberately an unsubmitted draft.
test('six task panels retain one owner, native scope, cursor, frozen evidence and paper draft without mutations', async ({ page }) => {
  const frame = await openDemo(page);
  const writes = [...observed.get(page)!.mutations];
  await expect(workflowTabs(page)).toBeHidden();
  await chartTabs(page).getByRole('tab', { name: 'Native book & tape', exact: true }).click();
  await expect(page.getByTestId('grouped-ladder').locator('tbody tr').first()).toBeVisible();
  await page.getByRole('button', { name: 'Freeze DOM', exact: true }).click();
  const frozen = await frozenBook(page);
  expect(frozen.asof?.session_id).toBe(frame.book?.asof.session_id);
  expect(frozen.generation).toBe(frame.generation);
  expect(frozen.instrument_id).toBe(frame.selection.instrument_id);
  expect(frozen.asof).not.toBeNull();

  await watchlist(page);
  await expect(page.getByRole('button', { name: 'Discover all', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTitle(frame.selection.instrument_id!, { exact: true })).toBeVisible();
  const cohort = page.getByRole('combobox', { name: 'Native cohort', exact: true });
  const cohortValue = await cohort.locator('option').filter({ hasText: /·/ }).first().getAttribute('value');
  expect(cohortValue).toBeTruthy();
  await cohort.selectOption(cohortValue!);
  await cohort.press('Escape');
  const venue = page.getByRole('button', { name: /^Venue:/ });
  const displayCohort = await venue.getAttribute('aria-label');

  await task(page, 'Simulation');
  await actualPanel(page, 'Simulation');
  const draft = page.getByRole('tabpanel', { name: 'Paper', exact: true });
  await draft.getByLabel('Starting available — exact', { exact: true }).fill('1234.567890123456789');
  await draft.getByLabel('Balance provenance', { exact: true }).fill('Unsubmitted synthetic navigation draft');
  await draft.getByLabel('Fee basis points — exact', { exact: true }).fill('7.25');

  for (const name of ['Market', 'Microstructure', 'Capture & Replay', 'Research', 'System', 'Simulation'] as const) {
    await task(page, name);
    await actualPanel(page, name);
    await expect(venue).toHaveAttribute('aria-label', displayCohort!);
    if (name === 'Market' || name === 'Microstructure') {
      await expect(chartTabs(page).getByRole('tab', { name: 'Native book & tape', exact: true })).toHaveAttribute('aria-selected', 'true');
      await expect(page.getByRole('button', { name: 'Unfreeze DOM', exact: true })).toHaveAttribute('aria-pressed', 'true');
      expect(await frozenBook(page)).toEqual(frozen);
    }
    if (name === 'Microstructure') {
      await page.getByRole('button', { name: 'Collapse workflow drawer', exact: true }).click();
      await expect(page.getByRole('tabpanel', { name: 'Core analytics', exact: true })).toBeHidden();
    }
    if (name === 'Capture & Replay') await page.getByLabel('Capture scope', { exact: true }).selectOption('cohort');
    if (name === 'System') await expect(page.locator('.telemetry')).toContainText(`Session ${frame.session_id.slice(0, 8)} · generation ${frame.generation}`);
    await watchlist(page);
    await expect(cohort).toHaveValue(cohortValue!);
    await cohort.press('Escape');
    await sameOwner(page, frame, writes);
  }
  await expect(draft.getByLabel('Starting available — exact', { exact: true })).toHaveValue('1234.567890123456789');
  await expect(draft.getByLabel('Balance provenance', { exact: true })).toHaveValue('Unsubmitted synthetic navigation draft');
  await expect(draft.getByLabel('Fee basis points — exact', { exact: true })).toHaveValue('7.25');
  await task(page, 'Capture & Replay');
  await expect(page.getByLabel('Capture scope', { exact: true })).toHaveValue('cohort');
  await task(page, 'Market');
  await expect(workflowTabs(page)).toBeHidden();
  await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  await expect(workflowTabs(page).getByRole('tab')).toHaveCount(7);
  const first = workflowTabs(page).getByRole('tab', { name: 'Costs & proposed risk', exact: true });
  await first.focus();
  await first.press('End');
  const last = workflowTabs(page).getByRole('tab', { name: 'Research', exact: true });
  await expect(last).toBeFocused();
  await expect(last).toHaveAttribute('aria-selected', 'true');
  await last.press('ArrowRight');
  await expect(first).toBeFocused();
  await expect(first).toHaveAttribute('aria-selected', 'true');
  await sameOwner(page, frame, writes);
});

test('directory keyboard navigation, IME, no results and focus containment cannot execute operations', async ({ page }) => {
  const frame = await openDemo(page);
  const writes = [...observed.get(page)!.mutations];
  const trigger = page.getByRole('button', { name: 'Function directory', exact: true });
  await trigger.focus();
  await page.keyboard.press('Control+k');
  await expect(directory(page)).toBeVisible();
  const input = searchFunctions(page);
  await expect(input).toBeFocused();
  await expect(directory(page).getByRole('option', { name: 'Market', exact: true })).toHaveAttribute('aria-selected', 'true');
  await input.press('ArrowDown');
  await expect(directory(page).getByRole('option', { name: 'Microstructure', exact: true })).toHaveAttribute('aria-selected', 'true');
  await expect(input).toBeFocused();
  await input.press('ArrowUp');
  await expect(directory(page).getByRole('option', { name: 'Market', exact: true })).toHaveAttribute('aria-selected', 'true');
  await input.press('ArrowDown');
  await input.press('Enter');
  await expect(directory(page)).toBeHidden();
  await expect(page.getByRole('main', { name: 'Microstructure', exact: true })).toBeFocused();
  await expect(chartTabs(page).getByRole('tab', { name: 'Resting', exact: true })).toHaveAttribute('aria-selected', 'true');
  await expect(workflowTabs(page)).toBeHidden();
  await expect(page.getByRole('tabpanel', { name: 'Core analytics', exact: true })).toBeHidden();
  await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  await actualPanel(page, 'Microstructure');
  const core = page.getByRole('tabpanel', { name: 'Core analytics', exact: true });
  await core.getByRole('combobox', { name: 'Depth band', exact: true }).selectOption('25');
  await expect(core.getByRole('combobox', { name: 'Depth band', exact: true })).toHaveValue('25');
  await expect(core.getByRole('columnheader', { name: 'Metric', exact: true })).toBeVisible();
  await core.getByRole('tab', { name: 'profile', exact: true }).click();
  await expect(core.getByText('Executed volume, not resting liquidity. Unknown aggressors remain separate. Availability and window evidence are in the profile metric.', { exact: true })).toBeVisible();
  await core.getByRole('tab', { name: 'metrics', exact: true }).click();
  await expect(core.getByRole('columnheader', { name: 'Quality / provenance', exact: true })).toBeVisible();
  // Resume the directory shortcut from its original non-editable destination,
  // not from a table control that correctly owns its own keyboard interaction.
  await page.getByRole('main', { name: 'Microstructure', exact: true }).focus();
  await expect(page.getByRole('main', { name: 'Microstructure', exact: true })).toBeFocused();

  await page.keyboard.press('Meta+k');
  await expect(input).toBeFocused();
  await input.fill('replay');
  await expect(directory(page).getByRole('option')).toHaveCount(1);
  await expect(directory(page).getByRole('option', { name: 'Capture & Replay', exact: true })).toBeVisible();
  await input.press('Enter');
  await expect(page.getByRole('main', { name: 'Capture & Replay', exact: true })).toBeFocused();
  await actualPanel(page, 'Capture & Replay');
  await sameOwner(page, frame, writes);
  await page.keyboard.press('Meta+k');
  await expect(input).toBeFocused();
  await input.press('Escape');
  await expect(page.getByRole('main', { name: 'Capture & Replay', exact: true })).toBeFocused();

  await trigger.click();
  for (const query of ['submit simulated order', '{"action":"play"}', 'no-such-function-zzzz']) {
    await input.fill(query);
    await expect(directory(page).getByRole('option')).toHaveCount(0);
    await expect(directory(page).getByRole('status')).toContainText('No matching functions');
    await input.press('Enter');
    await expect(directory(page)).toBeVisible();
    await expect(input).toHaveValue(query);
    await expect(rail(page).getByRole('button', { name: 'Capture & Replay', exact: true })).toHaveAttribute('aria-current', 'page');
  }
  await input.fill('Research');
  await expect(directory(page).getByRole('option', { name: 'Research', exact: true })).toBeVisible();
  // Browser input events exercise the real handler; no app state is injected.
  await input.dispatchEvent('compositionstart', { data: 'Research' });
  await input.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', isComposing: true });
  await expect(directory(page)).toBeVisible();
  await input.dispatchEvent('compositionend', { data: 'Research' });
  await input.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 229 });
  await input.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', repeat: true });
  await expect(directory(page)).toBeVisible();
  await expect(rail(page).getByRole('button', { name: 'Capture & Replay', exact: true })).toHaveAttribute('aria-current', 'page');
  const stops = await directory(page).locator('button, input, select, textarea, a[href], [tabindex="0"]').evaluateAll(nodes =>
    nodes.filter(node => node instanceof HTMLElement && node.tabIndex >= 0 && !node.matches(':disabled') && node.getClientRects().length > 0).length);
  expect(stops).toBeGreaterThan(0);
  for (const key of ['Tab', 'Shift+Tab']) {
    for (let index = 0; index <= stops; index++) {
      await page.keyboard.press(key);
      expect(await directory(page).evaluate(node => node.contains(document.activeElement))).toBe(true);
    }
  }
  await page.keyboard.press('Escape');
  await expect(directory(page)).toBeHidden();
  await expect(trigger).toBeFocused();
  await sameOwner(page, frame, writes);
});

test('explicit directory routes override prior tabs and restore the chosen comparison without carrying evidence', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const before = await openDemo(page);
  const writes = [...observed.get(page)!.mutations];
  const trigger = page.getByRole('button', { name: 'Function directory', exact: true });
  const open = async (query: string) => {
    await trigger.focus();
    await page.keyboard.press('Control+k');
    await searchFunctions(page).fill(query);
    await searchFunctions(page).press('Enter');
    await expect(directory(page)).toBeHidden();
  };
  const taskButton = (name: TaskName) => rail(page).getByRole('button', { name, exact: true });
  await taskButton('Market').press('End');
  await expect(taskButton('System')).toBeFocused();
  await expect(taskButton('Market')).toHaveAttribute('aria-current', 'page');
  await page.keyboard.press('ArrowRight');
  await expect(taskButton('Market')).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main', { name: 'Microstructure' })).toBeFocused();
  await trigger.click();
  await directory(page).getByRole('button', { name: 'Desk guide' }).click();
  await directory(page).getByRole('button', { name: 'Find trade delta' }).click();
  const delta = page.getByRole('button', { name: 'Trade delta', exact: true });
  await expect(delta).toBeFocused();
  await expect(delta).toHaveAttribute('aria-pressed', 'false');
  for (const [query, tab] of [['journal', 'Journal'], ['fees', 'Costs & proposed risk'], ['paper', 'Paper'],
    ['alerts', 'Alerts'], ['metrics', 'Core analytics'], ['basis', 'Context']] as const) {
    await open(query);
    await expect(workflowTabs(page).getByRole('tab', { name: tab, exact: true })).toBeFocused();
    await expect(page.getByRole('tabpanel', { name: tab, exact: true })).toBeVisible();
  }
  await expect(page.getByRole('button', { name: 'Compare markets', exact: true })).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('.context-scope')).toBeInViewport();
  await sameOwner(page, before, writes);
  await rail(page).getByRole('button', { name: 'Expand navigation' }).click();
  await expect(rail(page)).toHaveAttribute('data-expanded', 'true');
  const next = page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/sessions' && r.request().method() === 'POST');
  await page.reload();
  const replacement = await responseBody<Frame>(next);
  expect(replacement.session_id).not.toBe(before.session_id);
  await expect(rail(page)).toHaveAttribute('data-expanded', 'true');
  await expect(workflowTabs(page).getByRole('tab', { name: 'Context', exact: true })).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.context-scope')).toContainText(/synthetic/i);
  const afterReload = observed.get(page)!.mutations.slice(writes.length);
  // Pagehide can close the named owner via its WebSocket before Chromium
  // exposes the keepalive DELETE. No other mutation is allowed.
  expect(afterReload.filter(path => path !== `DELETE /api/v1/sessions/${before.session_id}`)).toEqual(['POST /api/v1/sessions']);
  expect(afterReload.length).toBeLessThanOrEqual(2);
});

test('form editing suppresses global shortcuts and directory handoffs only expose existing controls', async ({ page }) => {
  const frame = await openDemo(page);
  const writes = [...observed.get(page)!.mutations];
  await task(page, 'Simulation');
  await actualPanel(page, 'Simulation');
  const provenance = page.getByLabel('Balance provenance', { exact: true });
  await provenance.fill('Unsubmitted draft ');
  await provenance.press('k');
  await expect(provenance).toHaveValue('Unsubmitted draft k');
  for (const shortcut of ['Control+k', 'Meta+k']) {
    await provenance.press(shortcut);
    await expect(directory(page)).toBeHidden();
    await expect(provenance).toBeFocused();
  }
  // Required run inputs remain empty; Enter must not become a directory action.
  await provenance.press('Enter');
  await expect(directory(page)).toBeHidden();
  await expect(rail(page).getByRole('button', { name: 'Simulation', exact: true })).toHaveAttribute('aria-current', 'page');

  await page.getByRole('button', { name: 'Function directory', exact: true }).click();
  await searchFunctions(page).fill('Instrument search');
  await searchFunctions(page).press('Enter');
  await expect(directory(page)).toBeHidden();
  const instruments = page.getByRole('searchbox', { name: 'Search instruments', exact: true });
  await expect(instruments).toBeFocused();
  await expect(page.getByRole('button', { name: 'Discover all', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await instruments.fill(frame.selection.instrument_id);
  await expect(page.getByTitle(frame.selection.instrument_id!, { exact: true })).toBeVisible();
  await instruments.press('Enter');
  await expect(instruments).toHaveValue(frame.selection.instrument_id);
  await instruments.press('Escape');
  await expect(page.locator('summary').filter({ hasText: /^Watchlist$/ })).toBeFocused();
  await page.locator('summary').filter({ hasText: /^Watchlist$/ }).click();
  const instrument = page.locator('.native-watchlist button.instrument').first();
  await instrument.focus();
  // A non-editable control inside a real popover must retain shortcut ownership too.
  for (const shortcut of ['Control+k', 'Meta+k']) {
    await instrument.press(shortcut);
    await expect(directory(page)).toBeHidden();
    await expect(instrument).toBeFocused();
    await expect(instruments).toBeVisible();
  }
  await instrument.press('Escape');
  await expect(page.locator('summary').filter({ hasText: /^Watchlist$/ })).toBeFocused();
  await page.locator('summary').filter({ hasText: /^Watchlist$/ }).click();
  await page.getByRole('button', { name: 'Pinned markets', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Pinned markets', exact: true })).toHaveAttribute('aria-pressed', 'true');
  const venueFilter = page.getByRole('combobox', { name: 'Filter venue', exact: true });
  const firstVenue = await venueFilter.locator('option').nth(1).getAttribute('value');
  expect(firstVenue).toBeTruthy();
  await venueFilter.selectOption(firstVenue!);
  await expect(page.getByRole('button', { name: 'Pinned markets', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await venueFilter.selectOption('');
  await instruments.fill('no-such-exact-market');
  await expect(page.getByRole('button', { name: 'Pinned markets', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await instruments.fill('');
  await page.getByRole('button', { name: 'Discover all', exact: true }).click();
  await instruments.fill(frame.selection.instrument_id!);
  await expect(page.getByRole('button', { name: 'Discover all', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTitle(frame.selection.instrument_id!, { exact: true })).toBeVisible();
  await instruments.press('Escape');
  await expect(page.locator('summary').filter({ hasText: /^Watchlist$/ })).toBeFocused();

  await task(page, 'System');
  await actualPanel(page, 'System');
  const system = page.getByRole('main', { name: 'System', exact: true });
  await system.focus();
  for (const shortcut of ['Control+k', 'Meta+k']) {
    await page.keyboard.press(shortcut);
    await expect(directory(page)).toBeVisible();
    await expect(searchFunctions(page)).toBeFocused();
    await searchFunctions(page).press('Escape');
    await expect(directory(page)).toBeHidden();
    await expect(system).toBeFocused();
    await expect(system.locator('.diagnostics')).toHaveAttribute('open', '');
  }
  await sameOwner(page, frame, writes);
});

async function bounds(locator: Locator) {
  await expect(locator).toBeVisible();
  const rect = await locator.boundingBox();
  expect(rect).not.toBeNull();
  return rect!;
}

test('expanded rail and chart divider change real geometry without replacing native ownership', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const frame = await openDemo(page);
  const writes = [...observed.get(page)!.mutations];
  const main = page.getByRole('main', { name: 'Market', exact: true });
  const compact = await bounds(rail(page));
  const before = await bounds(main);
  await rail(page).getByRole('button', { name: 'Expand navigation', exact: true }).click();
  const collapse = rail(page).getByRole('button', { name: 'Collapse navigation', exact: true });
  await expect(collapse).toHaveAttribute('aria-expanded', 'true');
  await expect.poll(async () => (await bounds(rail(page))).width).toBeGreaterThan(compact.width);
  const expanded = await bounds(rail(page));
  const shifted = await bounds(main);
  expect(shifted.x).toBeGreaterThan(before.x);
  expect(shifted.x + shifted.width).toBeCloseTo(before.x + before.width, 0);
  expect(expanded.x + expanded.width).toBeLessThanOrEqual(shifted.x + 1);
  for (const name of destinations) await expect(rail(page).getByRole('button', { name, exact: true })).toBeVisible();
  await collapse.click();
  await expect.poll(async () => (await bounds(rail(page))).width).toBeCloseTo(compact.width, 0);

  // Preset acknowledgement stays in the persistent polite status without
  // opening Saved layouts or shifting the header or a real pointer-click target.
  await page.setViewportSize({ width: 1280, height: 800 });
  const header = page.locator('.command-header');
  const priceTab = chartTabs(page).getByRole('tab', { name: 'Price action', exact: true });
  const footprintTab = chartTabs(page).getByRole('tab', { name: 'Footprint', exact: true });
  const presentationBounds = () => Promise.all([bounds(header), bounds(chartTabs(page)), bounds(priceTab)]);
  await expect(priceTab).toHaveAttribute('aria-selected', 'true');
  const normalPresentation = await presentationBounds();
  const layoutToolbar = page.getByRole('navigation', { name: 'Workspace layout', exact: true });
  const preset = layoutToolbar.getByRole('combobox', { name: 'Layout preset', exact: true });
  const savedLayouts = layoutToolbar.locator('details').filter({ has: page.locator('summary').filter({ hasText: /^Saved layouts$/ }) });
  const feedback = layoutToolbar.getByRole('status');
  await expect(savedLayouts).not.toHaveAttribute('open', '');
  await expect(feedback).toHaveAttribute('aria-live', 'polite');
  await preset.focus();
  await preset.selectOption('balanced');
  await expect(feedback).toHaveText('Order flow layout applied. Market selection is unchanged.');
  await expect(savedLayouts).not.toHaveAttribute('open', '');
  const acknowledgedPresentation = await presentationBounds();
  expect(acknowledgedPresentation).toEqual(normalPresentation);
  const priceTarget = acknowledgedPresentation[2];
  await page.mouse.move(priceTarget.x + priceTarget.width / 2, priceTarget.y + priceTarget.height / 2);
  await expect(savedLayouts).not.toHaveAttribute('open', '');
  await page.mouse.down();
  const pressedPresentation = await presentationBounds();
  await page.mouse.up();
  const releasedPresentation = await presentationBounds();
  expect(pressedPresentation).toEqual(acknowledgedPresentation);
  expect(releasedPresentation).toEqual(acknowledgedPresentation);
  await expect(savedLayouts).not.toHaveAttribute('open', '');
  await expect(priceTab).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('price-chart').getByRole('button', { name: 'Session trades', exact: true })).toBeVisible();
  const savedSummary = savedLayouts.locator(':scope > summary');
  await savedSummary.click();
  await expect(savedLayouts).toHaveAttribute('open', '');
  await expect(savedLayouts.getByText('Order flow layout applied. Market selection is unchanged.', { exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(savedLayouts).not.toHaveAttribute('open', '');
  await expect(savedSummary).toBeFocused();
  await sameOwner(page, frame, writes);

  // Select the balanced preset's Footprint view and desktop dimensions
  // before exercising the existing keyboard and pointer seam geometry.
  await footprintTab.click();
  await expect(footprintTab).toHaveAttribute('aria-selected', 'true');
  await page.setViewportSize({ width: 1440, height: 900 });

  const divider = page.getByRole('separator', { name: 'Chart and side panels', exact: true });
  const chart = main.getByRole('region', { name: 'Chart panel', exact: true });
  const book = main.getByRole('region', { name: 'Order book panel', exact: true });
  const chartBefore = await bounds(chart);
  const sideBefore = await bounds(book);
  const column = Number(await divider.getAttribute('aria-valuenow'));
  const max = Number(await divider.getAttribute('aria-valuemax'));
  const direction = column < max ? 1 : -1;
  await divider.press(direction === 1 ? 'ArrowRight' : 'ArrowLeft');
  await expect(divider).toHaveAttribute('aria-valuenow', String(column + direction));
  await expect.poll(async () => ((await bounds(chart)).width - chartBefore.width) * direction).toBeGreaterThan(0);
  const chartAfter = await bounds(chart);
  const sideAfter = await bounds(book);
  expect((sideBefore.width - sideAfter.width) * direction).toBeGreaterThan(0);
  expect(chartAfter.x + chartAfter.width).toBeLessThanOrEqual(sideAfter.x + 1);
  await expect(divider).toBeFocused();

  const tape = main.getByRole('region', { name: 'Time & sales panel', exact: true });
  await expect(tape).toBeVisible();
  const geometry = () => main.locator('.grid-panel').evaluateAll(nodes => nodes.map(node => {
    const style = getComputedStyle(node);
    const rect = node.getBoundingClientRect();
    return {
      cell: {
        id: node.getAttribute('data-grid-panel')!,
        x: Number(style.gridColumnStart) - 1, y: Number(style.gridRowStart) - 1,
        w: Number(style.gridColumnEnd.replace('span ', '')), h: Number(style.gridRowEnd.replace('span ', '')),
      },
      rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
    };
  }));
  const persistedCells = () => page.evaluate(() => {
    const saved: { grid: GridLayout } = JSON.parse(localStorage.getItem('limit-orderbook.workspace.v1')!);
    return saved.grid.cells;
  });
  const keyboardLayout = await geometry();
  await expect.poll(persistedCells).toEqual(keyboardLayout.map(panel => panel.cell));
  const pointerColumn = column + direction;
  const pointerDirection = pointerColumn < max ? 1 : -1;
  const columnWidth = await main.locator('.grid-surface').evaluate(node => {
    const style = getComputedStyle(node);
    return Number.parseFloat(style.gridTemplateColumns) + Number.parseFloat(style.columnGap);
  });
  // Observe the browser's actual pointer ID, without synthesizing events or changing app state.
  const captureMouse = async () => {
    const observation = await divider.evaluateHandle(node => {
      const pointer = { id: -1 };
      node.addEventListener('pointerdown', event => {
        if (event instanceof PointerEvent) pointer.id = event.pointerId;
      }, { once: true });
      return pointer;
    });
    await page.mouse.down();
    const pointerId = await observation.evaluate(pointer => pointer.id);
    await observation.dispose();
    expect(await divider.evaluate((node, id) => node.hasPointerCapture(id), pointerId)).toBe(true);
    await expect(divider).toBeFocused();
    return pointerId;
  };
  const dividerBefore = await bounds(divider);
  const startX = dividerBefore.x + dividerBefore.width / 2;
  const startY = dividerBefore.y + Math.min(dividerBefore.height / 2, 40);
  await page.mouse.move(startX, startY);
  const pointerId = await captureMouse();
  await page.mouse.move(startX + pointerDirection * columnWidth, startY);
  await expect.poll(async () => (await bounds(divider)).x - dividerBefore.x).toBeCloseTo(pointerDirection * columnWidth, 0);
  expect(await divider.evaluate((node, id) => node.hasPointerCapture(id), pointerId)).toBe(true);
  // The separator previews the boundary, but no panel or persisted cell moves before release.
  expect(await geometry()).toEqual(keyboardLayout);
  expect(await persistedCells()).toEqual(keyboardLayout.map(panel => panel.cell));
  await page.mouse.up();
  expect(await divider.evaluate((node, id) => node.hasPointerCapture(id), pointerId)).toBe(false);
  await expect(divider).toHaveAttribute('aria-valuenow', String(pointerColumn + pointerDirection));
  const expectedCells = keyboardLayout.map(({ cell }) => cell.x === pointerColumn
    ? { ...cell, x: cell.x + pointerDirection, w: cell.w - pointerDirection }
    : cell.x + cell.w === pointerColumn ? { ...cell, w: cell.w + pointerDirection } : cell);
  await expect.poll(async () => (await geometry()).map(panel => panel.cell)).toEqual(expectedCells);
  await expect.poll(persistedCells).toEqual(expectedCells);
  const committed = await geometry();
  for (const id of ['chart', 'orderBook', 'timeSales']) {
    const previous = keyboardLayout.find(panel => panel.cell.id === id)!;
    const current = committed.find(panel => panel.cell.id === id)!;
    expect(current.rect.x - previous.rect.x).toBeCloseTo(id === 'chart' ? 0 : pointerDirection * columnWidth, 0);
    expect(current.rect.width - previous.rect.width).toBeCloseTo((id === 'chart' ? 1 : -1) * pointerDirection * columnWidth, 0);
    expect(current.rect.y).toBeCloseTo(previous.rect.y, 0);
    expect(current.rect.height).toBeCloseTo(previous.rect.height, 0);
  }
  const committedChart = await bounds(chart);
  for (const side of [book, tape]) {
    const rect = await bounds(side);
    expect(committedChart.x + committedChart.width).toBeLessThanOrEqual(rect.x + 1);
    expect(rect.x + rect.width).toBeCloseTo(sideAfter.x + sideAfter.width, 0);
  }

  // Cancel a second allowable captured drag, then release the mouse: neither path may commit.
  const cancelDirection = -pointerDirection;
  const dividerCommitted = await bounds(divider);
  const cancelX = dividerCommitted.x + dividerCommitted.width / 2;
  await page.mouse.move(cancelX, startY);
  const cancelPointerId = await captureMouse();
  await page.mouse.move(cancelX + cancelDirection * columnWidth, startY);
  await expect.poll(async () => (await bounds(divider)).x - dividerCommitted.x).toBeCloseTo(cancelDirection * columnWidth, 0);
  expect(await divider.evaluate((node, id) => node.hasPointerCapture(id), cancelPointerId)).toBe(true);
  expect(await geometry()).toEqual(committed);
  expect(await persistedCells()).toEqual(expectedCells);
  await page.keyboard.press('Escape');
  expect(await divider.evaluate((node, id) => node.hasPointerCapture(id), cancelPointerId)).toBe(false);
  await expect.poll(() => bounds(divider)).toEqual(dividerCommitted);
  expect(await geometry()).toEqual(committed);
  expect(await persistedCells()).toEqual(expectedCells);
  await page.mouse.up();
  await expect(divider).toHaveAttribute('aria-valuenow', String(pointerColumn + pointerDirection));
  await expect(divider).toBeFocused();
  expect(await geometry()).toEqual(committed);
  await expect.poll(persistedCells).toEqual(expectedCells);
  await sameOwner(page, frame, writes);
});

test('390px tasks, directory, watchlist and explicit replay transport remain reachable without page overflow', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let frame = await openDemo(page);
  const writes = [...observed.get(page)!.mutations];
  const reachable = async (control: Locator) => {
    await control.scrollIntoViewIfNeeded();
    const rect = await bounds(control);
    expect(rect.x).toBeGreaterThanOrEqual(-1);
    expect(rect.x + rect.width).toBeLessThanOrEqual(391);
    expect(rect.y).toBeGreaterThanOrEqual(-1);
    expect(rect.y + rect.height).toBeLessThanOrEqual(845);
  };
  for (const name of destinations) {
    await reachable(rail(page).getByRole('button', { name, exact: true }));
    await task(page, name);
    await expect(page.getByRole('main', { name, exact: true })).toBeFocused();
    if (name === 'Microstructure') {
      await expect(chartTabs(page).getByRole('tab', { name: 'Resting', exact: true })).toHaveAttribute('aria-selected', 'true');
      await expect(workflowTabs(page)).toBeHidden();
      await expect(page.getByRole('tabpanel', { name: 'Core analytics', exact: true })).toBeHidden();
      const inspector = page.getByRole('button', { name: 'Workflow inspector', exact: true });
      await reachable(inspector);
      await inspector.click();
    }
    await actualPanel(page, name);
    await reachable(page.getByTestId('replay-step'));
    await watchlist(page);
    await reachable(page.getByRole('searchbox', { name: 'Search instruments', exact: true }));
    await page.getByRole('searchbox', { name: 'Search instruments', exact: true }).press('Escape');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await sameOwner(page, frame, writes);
    // Only an explicit transport click may advance this task's shared cursor.
    const stepped = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/replay'
      && response.request().method() === 'POST' && response.request().postDataJSON().action === 'step');
    await page.getByTestId('replay-step').click();
    const next = await responseBody<Frame>(stepped);
    expect(next.session_id).toBe(frame.session_id);
    expect(next.replay?.cursor.delivery_index).not.toBe(frame.replay!.cursor.delivery_index);
    await expect(page.locator('.cursor')).toContainText(`${next.replay!.cursor.delivery_index} /`);
    writes.push('POST /api/v1/replay');
    expect(observed.get(page)!.mutations).toEqual(writes);
    frame = next;
  }
  const trigger = page.getByRole('button', { name: 'Function directory', exact: true });
  await reachable(trigger);
  await trigger.click();
  await reachable(searchFunctions(page));
  await searchFunctions(page).fill('Market');
  await directory(page).getByRole('option', { name: 'Market', exact: true }).click();
  await expect(page.getByRole('main', { name: 'Market', exact: true })).toBeFocused();
  await sameOwner(page, frame, writes);
});
