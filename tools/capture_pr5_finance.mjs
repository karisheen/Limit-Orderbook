#!/usr/bin/env node
/**
 * PRIVATE production evidence, through real public controls on a dedicated,
 * already-running offline qualification server (no --network; outbound network
 * disabled by its owner). Never starts servers, installs browsers, seeds storage,
 * mocks responses, calculates money, retries actions, or deletes unknown owners.
 * PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 node tools/capture_pr5_finance.mjs NEW_PRIVATE_DIRECTORY
 * Raw screenshots, decoded DTOs and short walkthrough videos are NOT public.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { appendFile, chmod, mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, expect, request: httpRequest } = require('@playwright/test');
const [argument, ...extra] = process.argv.slice(2);
assert(argument && !extra.length && process.env.PLAYWRIGHT_BASE_URL,
  'Usage: PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 node tools/capture_pr5_finance.mjs NEW_PRIVATE_DIRECTORY');
const base = new URL(process.env.PLAYWRIGHT_BASE_URL);
assert(base.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname)
  && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash,
'Explicit loopback HTTP origin required, without credentials, path, query or fragment');
const output = resolve(argument);
assert.equal(await realpath(dirname(output)), dirname(output), 'Output parent must exist and be canonical, without symlinks');
const difference = relative(root, output);
assert(isAbsolute(difference) || difference === '..' || difference.startsWith('../'), 'Private output must be outside the worktree');
await mkdir(output, { mode: 0o700 }); // Exclusive, nonrecursive: never overwrite an evidence directory.
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const manifest = {
  schema: 1, status: 'running', startedAt: new Date().toISOString(), baseURL: base.origin,
  collectorSHA256: sha(await readFile(fileURLToPath(import.meta.url))),
  playwrightVersion: require('@playwright/test/package.json').version,
  privacy: 'PRIVATE originals: owners, source identities, DTOs, DOM text, paths, screenshots and WebM. Crops remain private publication candidates pending manual review; no automatically public files.',
  prerequisites: 'Dedicated production qualification server; outbound networking disabled by operator. Collector verifies offline catalog preference, no ready live source and empty initial session registry. These checks are not an OS network-isolation attestation.',
  scope: 'Actual native synthetic-demo public-control journeys. No financial reconciliation, native oracle, performance, restart durability, exchange readiness or complete release-acceptance claim. Native qualification and baseline comparison are separate.',
  inputs: 'Explicit non-account synthetic allocations and dated simulation assumptions only; no confidential/example account funds.',
  scenarios: [], captures: [], actions: [], archiveQueries: [], owners: [], disposal: [], videos: [], failures: [],
};
const persist = () => writeFile(join(output, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, { mode: 0o600 });
let writes = Promise.resolve();
let ioError;
const journal = (file, value) => {
  writes = writes.then(() => appendFile(join(output, file), `${JSON.stringify(value)}\n`, { mode: 0o600 }))
    .catch(error => { ioError ??= error; });
};
const fail = (kind, error) => {
  const entry = { at: new Date().toISOString(), kind, error: error instanceof Error ? String(error.stack || error) : typeof error === 'string' ? error : JSON.stringify(error) };
  manifest.failures.push(entry);
  journal('failures.jsonl', entry);
};
const readonly = new Set(['candles', 'positioning', 'market-data', 'visualization', 'visualization/ack',
  'ladder', 'context', 'alerts/query', 'alerts/evidence', 'paper/query', 'paper/runs', 'paper/archive',
  'journal/query', 'research/query', 'costs', 'proposal-risk']);
const requests = [];
const receipts = [];
const pending = new Set();
const creates = new Map();
const owned = new Set();
const requestRecords = new WeakMap();
let browser;
let api;
let context;
let page;
let frame;
let planned;
let scenario = 'preflight';
let disposing = false;
let deadline;
let serial = 0;
const identity = value => ({ session_id: value.session_id, generation: value.generation,
  source: value.source, selection: value.selection, cursor: value.replay?.cursor });
const endpointOf = url => new URL(url).pathname.replace(/^\/api\/v1\//, '');
const mutationCount = () => requests.filter(item => item.method === 'POST' && !readonly.has(item.endpoint)).length;
async function saveJSON(filename, value) {
  await writeFile(join(output, filename), `${JSON.stringify(value, null, 2)}\n`, { flag: 'wx', mode: 0o600 });
}
async function drain() {
  let timer;
  try {
    await Promise.race([Promise.all([...pending, ...[...creates.values()].map(item => item.done)]),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Known native response bodies did not settle')), 10000); })]);
  } finally { clearTimeout(timer); }
}
async function get(path, label) {
  const response = await api.get(`${base.origin}${path}`, { maxRedirects: 0, maxRetries: 0, timeout: 10000 });
  const text = await response.text();
  journal('network.jsonl', { kind: 'collector-read', scenario, label, path, status: response.status(), text });
  assert(response.ok(), `${label}: HTTP ${response.status()}`);
  return JSON.parse(text);
}
function acceptFrame(value) {
  if (value?.type !== 'frame' || !owned.has(value.session_id)) return;
  if (!frame || frame.session_id === value.session_id && (BigInt(value.generation) > BigInt(frame.generation)
    || value.generation === frame.generation && BigInt(value.frame_id) >= BigInt(frame.frame_id))) frame = value;
}
async function action(endpoint, label, invoke, matches = () => true) {
  assert(!planned, 'Another public mutation is still authorized');
  if (!readonly.has(endpoint)) planned = endpoint;
  const before = frame ? identity(frame) : null;
  const since = requests.length;
  const [response] = await Promise.all([
    page.waitForResponse(reply => endpointOf(reply.url()) === endpoint && reply.request().method() === 'POST'
      && requestRecords.get(reply.request())?.id > since && matches(reply.request().postDataJSON())), invoke(),
  ]);
  const text = await response.text();
  assert(response.ok(), `${label}: HTTP ${response.status()} ${text}`);
  const body = JSON.parse(text);
  await drain();
  assert(!planned, `${label}: authorized mutation was never sent`);
  acceptFrame(body);
  const request = requestRecords.get(response.request());
  assert(request, `${label}: missing actual request record`);
  const result = { label, scenario, at: new Date().toISOString(), request, status: response.status(), body,
    before, after: frame ? identity(frame) : null, requestsSinceStart: requests.slice(since).map(item => item.id) };
  manifest.actions.push(result);
  if (endpoint === 'paper/archive') manifest.archiveQueries.push(result);
  await persist();
  return body;
}
async function disclose(locator) {
  for (const ancestor of await locator.locator('xpath=ancestor::details').all()) {
    if (await ancestor.getAttribute('open') === null) await ancestor.locator(':scope > summary').click();
  }
}
async function panel(name) {
  const tabs = page.getByRole('tablist', { name: 'Research pane', exact: true });
  if (!await tabs.isVisible()) await page.getByRole('button', { name: 'Workflow inspector', exact: true }).click();
  await tabs.getByRole('tab', { name, exact: true }).click();
  const pane = page.getByRole('tabpanel', { name, exact: true });
  await expect(pane).toBeVisible();
  return pane;
}
async function simulation() {
  await page.getByRole('navigation', { name: 'Task navigation', exact: true })
    .getByRole('button', { name: 'Simulation', exact: true }).click();
  return panel('Paper');
}
async function refresh(pane) {
  return action('paper/query', 'Explicit Refresh native state', () => pane.getByRole('button', { name: 'Refresh native state', exact: true }).click());
}
async function seek(delivery) {
  const target = page.getByLabel('Seek delivery', { exact: true });
  await disclose(target);
  await target.fill(delivery);
  const result = await action('replay', `Explicit seek delivery ${delivery}`, () => page.getByRole('button', { name: 'Seek', exact: true }).click(),
    input => input.action === 'seek' && input.delivery_index === delivery);
  assert.equal(result.replay.cursor.delivery_index, delivery);
  return result;
}
function privateIdentifiers(value, result = new Set()) {
  if (!value || typeof value !== 'object') return result;
  for (const [key, item] of Object.entries(value)) {
    if (/^(?:session_id|run_id|parent_run_id|order_id|fill_id|entry_id|clock_id|source_id|source_identity)$/.test(key)
      && typeof item === 'string' && item) result.add(item);
    if (item && typeof item === 'object') privateIdentifiers(item, result);
  }
  return result;
}
async function privacyGeometry(identifiers) {
  return page.evaluate(values => {
    const boxes = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const parent = node.parentElement;
      if (!parent || ['SCRIPT', 'STYLE', 'NOSCRIPT'].includes(parent.tagName)) continue;
      const style = getComputedStyle(parent);
      if (style.visibility !== 'visible' || style.display === 'none') continue;
      for (const identifier of values) {
        let start = node.textContent.indexOf(identifier);
        while (start !== -1) {
          const range = document.createRange();
          range.setStart(node, start);
          range.setEnd(node, start + identifier.length);
          for (const rect of range.getClientRects()) {
            if (rect.width && rect.height && rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight) {
              boxes.push({ identifier, text: node.textContent, label: parent.getAttribute('aria-label'),
                tag: parent.tagName, rect: rect.toJSON(),
                viewportClipped: { x: Math.max(0, rect.left), y: Math.max(0, rect.top),
                  width: Math.min(innerWidth, rect.right) - Math.max(0, rect.left),
                  height: Math.min(innerHeight, rect.bottom) - Math.max(0, rect.top) } });
            }
          }
          start = node.textContent.indexOf(identifier, start + identifier.length);
        }
      }
    }
    // Exact identifiers can also be visible values in native text controls.
    for (const control of document.querySelectorAll('input,textarea,select')) {
      if (!values.some(value => control.value.includes(value))) continue;
      const rect = control.getBoundingClientRect();
      if (rect.width && rect.height && rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight) {
        boxes.push({ control: control.tagName, value: control.value, rect: rect.toJSON(),
          label: [...(control.labels || [])].map(label => label.textContent).join(' '),
          note: 'Entire control bounds: value text clipping is browser-owned.' });
      }
    }
    return { coordinateSpace: 'CSS pixels relative to viewport screenshot top-left; multiply by DPR for raster masks',
      devicePixelRatio, scrollX, scrollY, viewport: { width: innerWidth, height: innerHeight }, boxes,
      limitation: 'Read-only DOM range observations adjacent to screenshot, not atomic paint. Manual review still required for labels, truncated IDs, canvas and unrecognized identifiers.' };
  }, [...identifiers]);
}
async function shot(name, evidence, focus, crop) {
  assert(frame && owned.has(frame.session_id), 'Screenshot requires an actual decoded owner');
  if (focus) { await disclose(focus); await focus.scrollIntoViewIfNeeded(); }
  await page.evaluate(() => document.fonts.ready); // Published DOM only, never application state.
  const before = await get(`/api/v1/sessions/${encodeURIComponent(frame.session_id)}`, `${name}: owner before screenshot`);
  const stem = `${String(manifest.captures.length + 1).padStart(2, '0')}-${name}`;
  const identifiers = privateIdentifiers({ before, evidence, receipts: receipts.filter(item => item.scenario === scenario) });
  identifiers.add(before.source.id);
  for (const owner of manifest.owners) identifiers.add(owner.id);
  const privacyBefore = await privacyGeometry(identifiers);
  const bytes = await page.screenshot({ path: join(output, `${stem}.png`), fullPage: false });
  await chmod(join(output, `${stem}.png`), 0o600);
  const visibleText = await page.locator('body').innerText();
  const privacyAfter = await privacyGeometry(identifiers);
  await writeFile(join(output, `${stem}.html`), await page.content(), { flag: 'wx', mode: 0o600 });
  const layout = await page.evaluate(() => ({ width: innerWidth, height: innerHeight,
    horizontalOverflow: document.documentElement.scrollWidth > innerWidth,
    theme: { html: document.documentElement.className, body: document.body.className,
      htmlDataTheme: document.documentElement.getAttribute('data-theme'), bodyDataTheme: document.body.getAttribute('data-theme') },
    regions: [...document.querySelectorAll('[role="region"],[role="tabpanel"]')].map(node => ({
      name: node.getAttribute('aria-label') || node.getAttribute('aria-labelledby'), rect: node.getBoundingClientRect().toJSON(),
    })),
  }));
  const after = await get(`/api/v1/sessions/${encodeURIComponent(frame.session_id)}`, `${name}: owner after screenshot`);
  assert.deepEqual(identity(after), identity(before), 'Screenshot owner/source/market cursor changed; no capture retry');
  await drain();
  const record = { name, scenario, image: `${stem}.png`, sha256: sha(bytes), bytes: bytes.length,
    capturedAt: new Date().toISOString(), viewport: page.viewportSize(), deviceScaleFactor: 1, layout,
    before, after, evidence, visibleText, documentSnapshot: `${stem}.html`,
    source: before.source, nativeCursor: before.replay?.cursor, privacy: { before: privacyBefore, after: privacyAfter },
    receipts: receipts.filter(item => item.scenario === scenario),
    note: 'Separate native receipt, screenshot and owner observations; not an atomic paint or independent accounting reconciliation.' };
  if (crop) {
    await disclose(crop);
    await crop.scrollIntoViewIfNeeded();
    const originBefore = await crop.boundingBox();
    const cropPrivacyBefore = await privacyGeometry(identifiers);
    const cropBytes = await crop.screenshot({ path: join(output, `${stem}-crop.png`) });
    await chmod(join(output, `${stem}-crop.png`), 0o600);
    record.crop = { image: `${stem}-crop.png`, sha256: sha(cropBytes), bytes: cropBytes.length,
      provenance: 'Real locator screenshot; no CSS hiding, masks, state injection or pixel substitution. Private candidate, manually inspect all text before publication.',
      visibleText: await crop.innerText(), originBefore, originAfter: await crop.boundingBox(),
      privacyBefore: cropPrivacyBefore, privacyAfter: await privacyGeometry(identifiers),
      coordinateSpace: 'Element crop origin is viewport CSS x/y; subtract origin from viewport privacy boxes, then multiply by DPR. Crop may cause native scrolling; use crop-specific geometry, not full-image boxes.' };
  }
  await saveJSON(`${stem}.json`, record);
  manifest.captures.push({ name, scenario, image: record.image, sha256: record.sha256, evidenceFile: `${stem}.json`, crop: record.crop });
  await persist();
}
let keyboardTraversal = 0;
async function keyboardTabTo(locator) {
  await expect(locator).toHaveCount(1);
  const traversal = ++keyboardTraversal;
  const initial = await keyboardGeometry(locator);
  const navigation = { traversal, target: locator.toString(), tabs: 0, backwardTabs: 0, initial };
  const retain = async (stage, geometry) => {
    journal('keyboard.jsonl', { scenario, at: new Date().toISOString(), stage, navigation, geometry });
    await writes; // Preserve failed focus evidence before asserting or taking another key action.
  };
  await retain('before-keyboard-entry', initial);
  if (initial.focused && !initial.visibleIntersection.intersects) {
    navigation.reason = 'Existing focus is outside the visible pane; retained resize/focus observation is not Tab-entry evidence.';
    await page.keyboard.press('Shift+Tab');
    navigation.backwardTabs = 1;
    const exited = await keyboardGeometry(locator);
    await retain('backward-keyboard-exit', exited);
    assert(!exited.focused, 'Backward keyboard exit failed; cannot claim a fresh focus entry');
  }
  for (let tabs = 0; tabs <= 400; tabs++) {
    navigation.tabs = tabs;
    if (await locator.evaluate(node => node === document.activeElement)) {
      navigation.reached = await keyboardGeometry(locator);
      await retain('keyboard-target-reached', navigation.reached);
      assert(navigation.reached.visibleIntersection.intersects, 'Genuine keyboard entry left the target outside the visible pane');
      return navigation;
    }
    if (tabs === 400) {
      await retain('keyboard-target-unreachable', await keyboardGeometry(locator));
      assert.fail('Public element was not reachable in one bounded keyboard traversal');
    }
    await page.keyboard.press('Tab');
  }
}
async function keyboardGeometry(locator) {
  return locator.evaluate(node => {
    const rect = node.getBoundingClientRect();
    let left = Math.max(0, rect.left), top = Math.max(0, rect.top);
    let right = Math.min(innerWidth, rect.right), bottom = Math.min(innerHeight, rect.bottom);
    const clipping = [];
    for (let parent = node.parentElement; parent; parent = parent.parentElement) {
      const style = getComputedStyle(parent);
      const bounds = parent.getBoundingClientRect();
      if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) {
        left = Math.max(left, bounds.left); right = Math.min(right, bounds.right);
      }
      if (/(auto|scroll|hidden|clip)/.test(style.overflowY)) {
        top = Math.max(top, bounds.top); bottom = Math.min(bottom, bounds.bottom);
      }
      if (/(auto|scroll|hidden|clip)/.test(`${style.overflowX} ${style.overflowY}`)) {
        clipping.push({ tag: parent.tagName, className: parent.className, rect: bounds.toJSON(),
          overflowX: style.overflowX, overflowY: style.overflowY });
      }
    }
    return { focused: document.activeElement === node, rect: rect.toJSON(), clipping,
      visibleIntersection: { left, top, right, bottom, intersects: right > left && bottom > top },
      scrollLeft: node.scrollLeft, scrollTop: node.scrollTop, scrollWidth: node.scrollWidth, scrollHeight: node.scrollHeight,
      clientWidth: node.clientWidth, clientHeight: node.clientHeight,
      viewport: { width: innerWidth, height: innerHeight, overflow: document.documentElement.scrollWidth > innerWidth },
      activeElement: document.activeElement?.outerHTML };
  });
}
async function keyboardPrecision(pane, active, exercise) {
  const quantity = active.snapshot.perpetual_positions[0].quantity;
  assert.equal(quantity, '0.001', 'Use the actual existing tiny native long, not a fabricated display value');
  const summary = page.locator('.analytical-precision > summary');
  exercise.precision = { quantity, interactions: [], scope: 'Keyboard-only public Precision controls and native details disclosure; no assistive-technology or physical-monitor claim.' };
  const record = exercise.precision;
  const choosePrecision = async (field, key, expected) => {
    const controlName = `${field} display precision`;
    const control = page.getByRole('combobox', { name: controlName, exact: true });
    const step = { control: controlName, key, expected, navigation: await keyboardTabTo(control),
      before: { value: await control.inputValue(), geometry: await keyboardGeometry(control) } };
    record.interactions.push(step);
    journal('keyboard.jsonl', { scenario, stage: 'native-select-before-typeahead', step });
    await writes;
    await page.keyboard.press(key);
    step.afterKey = { value: await control.inputValue(), geometry: await keyboardGeometry(control) };
    // Retain the precise observed key/value/focus receipt even when the assertion fails.
    await saveJSON(`${scenario}-precision-${field.toLowerCase()}-typeahead-${key}.json`, step);
    await expect(control).toHaveValue(expected); // Assert while still focused, before Tab commits/leaves.
    step.confirmedValueBeforeTab = await control.inputValue();
    journal('keyboard.jsonl', { scenario, stage: 'native-select-typeahead-confirmed-before-tab', step });
    await writes;
    await page.keyboard.press('Tab');
  };
  record.interactions.push({ control: 'Precision summary', ...await keyboardTabTo(summary) });
  if (await summary.locator('..').getAttribute('open') === null) await page.keyboard.press('Enter');
  for (const field of ['Price', 'Quantity']) await choosePrecision(field, '2', '2');
  const worksheet = pane.getByRole('region', { name: 'Isolated perpetual risk worksheet', exact: true });
  // This title identifies an actual keyboard-operable summary, not a hover-only tooltip.
  const disclosure = worksheet.getByTitle(`Exact: ${quantity}`, { exact: true });
  await expect(disclosure).toHaveCount(1);
  assert.equal(await disclosure.evaluate(node => node.tagName), 'SUMMARY');
  record.interactions.push({ control: 'Native tiny quantity exact disclosure', ...await keyboardTabTo(disclosure) });
  record.collapsed = { geometry: await keyboardGeometry(disclosure), text: await disclosure.innerText() };
  assert(record.collapsed.geometry.focused && record.collapsed.geometry.visibleIntersection.intersects, 'Exact disclosure focus must intersect the visible pane');
  await expect(disclosure).toContainText('≈');
  await page.keyboard.press('Enter');
  await expect(disclosure.locator('..')).toHaveAttribute('open', '');
  await expect(disclosure.locator('..').locator('.paper-number-native')).toContainText(`Native exact: ${quantity}`);
  record.enterOpened = { geometry: await keyboardGeometry(disclosure),
    exactGeometry: await keyboardGeometry(disclosure.locator('..').locator('.paper-number-native')),
    exactText: await disclosure.locator('..').innerText() };
  assert(record.enterOpened.exactGeometry.visibleIntersection.intersects, 'Native exact quantity must actually intersect the visible pane');
  await shot(`${scenario}-tiny-native-quantity-keyboard-enter-1440-dpr1`, { active, exercise, financialWrites: mutationCount() - exercise.mutationCountBefore });
  await page.keyboard.press('Space');
  await expect(disclosure.locator('..')).not.toHaveAttribute('open', '');
  await page.keyboard.press('Space');
  await expect(disclosure.locator('..')).toHaveAttribute('open', '');
  record.spaceOpened = { geometry: await keyboardGeometry(disclosure),
    exactGeometry: await keyboardGeometry(disclosure.locator('..').locator('.paper-number-native')),
    exactText: await disclosure.locator('..').innerText() };
  assert(record.spaceOpened.exactGeometry.visibleIntersection.intersects, 'Space-opened native exact quantity must actually intersect the visible pane');
  assert(record.spaceOpened.geometry.focused && record.spaceOpened.geometry.visibleIntersection.intersects, 'Space-opened exact evidence must remain visibly focused');
  await shot(`${scenario}-tiny-native-quantity-keyboard-space-1440-dpr1`, { active, exercise, financialWrites: mutationCount() - exercise.mutationCountBefore });
  // Revisit only after the actual quantity inspection; no rapid same-select typeahead or artificial wait.
  for (const field of ['Price', 'Quantity']) await choosePrecision(field, 'n', 'exact');
  record.restored = { price: await page.getByRole('combobox', { name: 'Price display precision', exact: true }).inputValue(),
    quantity: await page.getByRole('combobox', { name: 'Quantity display precision', exact: true }).inputValue() };
  record.interactions.push({ control: 'Close Precision summary', ...await keyboardTabTo(summary) });
  if (await summary.locator('..').getAttribute('open') !== null) await page.keyboard.press('Enter');
}
async function keyboardFilledScroller(pane, active, exercise, width) {
  const scroller = pane.getByRole('region', { name: 'Fill blotter', exact: true });
  const beforeResize = await keyboardGeometry(scroller);
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
  const postResize = await keyboardGeometry(scroller);
  const entry = { region: 'Fill blotter', width, beforeResize, postResize };
  exercise.scrollers.push(entry);
  await saveJSON(`${scenario}-filled-table-${width}-post-resize.json`, entry);
  if (postResize.focused && !postResize.visibleIntersection.intersects) {
    entry.resizeObservation = 'Resize retained focus without keeping the node in view. This is not evidence of a fresh Tab focus entry; genuine backward/forward keyboard re-entry follows.';
    await shot(`${scenario}-filled-table-resize-held-focus-offscreen-${width}-dpr1`, { active, entry, financialWrites: mutationCount() - exercise.mutationCountBefore });
  }
  entry.navigation = await keyboardTabTo(scroller);
  const before = await keyboardGeometry(scroller);
  entry.before = before;
  await saveJSON(`${scenario}-filled-table-${width}-focus-entry.json`, entry);
  assert(before.focused && before.visibleIntersection.intersects, 'Keyboard-focused filled table must intersect its visible pane and viewport');
  const horizontal = before.scrollWidth > before.clientWidth;
  const vertical = before.scrollHeight > before.clientHeight;
  const key = horizontal ? before.scrollLeft > 0 ? 'ArrowLeft' : 'ArrowRight'
    : vertical ? before.scrollTop > 0 ? 'ArrowUp' : 'ArrowDown' : null;
  if (key) {
    await page.keyboard.press(key);
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  }
  const after = await keyboardGeometry(scroller);
  const moved = horizontal ? after.scrollLeft !== before.scrollLeft : after.scrollTop !== before.scrollTop;
  Object.assign(entry, { after, horizontal, vertical, key, moved,
    outcome: !key ? 'No natural local overflow at this viewport; focused table only, no scroll claimed'
      : moved ? 'Actual keyboard local scroll observed' : 'Natural local overflow did not respond to the keyboard scroll' });
  await saveJSON(`${scenario}-filled-table-${width}-scroll-outcome.json`, entry);
  assert(after.focused && after.visibleIntersection.intersects, 'Focused filled-table scroller must remain in the visible pane');
  if (key) assert(moved, 'Natural local overflow did not respond to keyboard scrolling');
  await shot(`${scenario}-funded-fill-table-keyboard-${width}-dpr1`, { active, exercise, financialWrites: mutationCount() - exercise.mutationCountBefore });
}
async function fundedPresentation(pane, active, label, tiny = false) {
  const originalViewport = page.viewportSize();
  const mutationCountBefore = mutationCount();
  const picker = page.getByRole('combobox', { name: 'Theme', exact: true });
  await disclose(picker);
  const originalTheme = await picker.inputValue();
  const available = await picker.locator('option').evaluateAll(nodes => nodes.map(node => ({ value: node.value, label: node.textContent, disabled: node.disabled })));
  const chooseTheme = async value => {
    await disclose(picker);
    await picker.selectOption(value);
    await expect(picker).toHaveValue(value);
    for (const container of (await picker.locator('xpath=ancestor::details').all()).reverse()) {
      if (await container.getAttribute('open') !== null) await container.locator(':scope > summary').click();
    }
  };
  const expected = ['dark', 'light', 'forest', 'futuristic', 'dark-dull', 'light-dull'];
  assert.equal(available.length, expected.length, 'Record all six actual production themes, not a subset');
  const exercise = { label, scenario, source: frame.source, metadata: { selection: frame.selection, capability: active.capability },
    fiscalPrefix: { run: active.snapshot.run, delivery: active.snapshot.delivery_index, at: active.snapshot.at },
    mutationCountBefore, themes: [], scrollers: [], available,
    scope: 'Existing funded synthetic spot/perpetual states only. CSS viewport/DPR samples, not every financial state, physical monitor, or assistive technology.' };
  for (const value of expected) {
    const theme = available.find(item => item.value === value && !item.disabled);
    assert(theme, `Missing production theme ${value}`);
    await page.setViewportSize({ width: 1440, height: 900 });
    await chooseTheme(value);
    const themeLabel = theme.label.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-');
    exercise.themes.push({ ...theme, viewport: page.viewportSize(), dpr: 1 });
    assert.equal(mutationCount(), exercise.mutationCountBefore, 'Theme selection must not issue financial or owner mutations');
    await shot(`${scenario}-${label}-${themeLabel}-1440-dpr1`, { active, exercise, financialWrites: 0 }, pane.locator('.paper-accounting').first());
  }
  await page.setViewportSize({ width: 1536, height: 900 });
  await chooseTheme('light-dull');
  await shot(`${scenario}-${label}-paper-1536-dpr1`, { active, exercise, financialWrites: mutationCount() - exercise.mutationCountBefore }, pane.locator('.paper-accounting').first());
  await page.setViewportSize({ width: 1440, height: 900 });
  if (tiny) await keyboardPrecision(pane, active, exercise);
  for (const width of [1440, 390]) await keyboardFilledScroller(pane, active, exercise, width);
  await page.setViewportSize(originalViewport);
  await chooseTheme(originalTheme);
  const after = await refresh(pane);
  assert.deepEqual(after.snapshot, active.snapshot, 'Theme/precision/keyboard exercise changed the active fiscal prefix');
  exercise.mutationCountAfter = mutationCount();
  exercise.financialWrites = exercise.mutationCountAfter - exercise.mutationCountBefore;
  assert.equal(exercise.financialWrites, 0, 'Display exercise must issue zero financial/owner writes');
  exercise.after = after;
  (manifest.presentationExercises ??= []).push(exercise);
  await saveJSON(`${scenario}-${label}-presentation-exercise.json`, exercise);
  await persist();
}
async function configure(pane, instrument, options = {}) {
  const before = await refresh(pane);
  const wall = before.snapshot.at?.wall_ns ?? frame.book?.asof.receive_wall_ns;
  assert(wall, 'Native source wall clock required; never substitute browser time');
  const available = instrument.market_type === 'spot' ? '1000' : '10000';
  const asset = instrument.market_type === 'spot' ? instrument.quote.asset_id : instrument.settlement.asset_id;
  const fields = {
    Venue: instrument.venue, 'Asset ID': asset, 'Starting available — exact': available,
    'Balance provenance': 'PR5 explicit synthetic allocation; not a real account, deposit, or example customer balance',
    'Fee basis points — exact': '10', 'Fee asset ID': asset,
    'Fee source / provenance': 'PR5 explicit synthetic taker-fee assumption; not a verified exchange tier',
    'Fee source date': new Date(Number(BigInt(wall) / 1_000_000n)).toISOString().slice(0, 10),
    'Feed latency (ns)': '0', 'Decision latency (ns)': '0', 'Order latency (ns)': options.latency ?? '0',
  };
  await disclose(pane.getByLabel('Venue', { exact: true }));
  for (const [label, value] of Object.entries(fields)) await pane.getByLabel(label, { exact: true }).fill(value);
  await pane.getByRole('combobox', { name: 'Fee instrument', exact: true }).selectOption(instrument.instrument_id);
  let boundary;
  if (instrument.market_type === 'perpetual') {
    await pane.getByRole('button', { name: 'Add perpetual model', exact: true }).click();
    await pane.getByRole('combobox', { name: 'Risk / funding instrument', exact: true }).selectOption(instrument.instrument_id);
    for (const [label, value] of Object.entries({
      'Modeled leverage — exact': '2', 'Maintenance margin rate — exact': '0.01', 'Liquidation penalty rate — exact': '0.005',
      'Risk model provenance': 'PR5 explicit synthetic isolated-risk assumption; not venue tiers', 'Risk as-of wall ns': wall,
      'Funding model provenance': `PR5 explicit synthetic ${options.funding} funding assumption; not observed exchange funding`,
      'Funding as-of wall ns': wall,
    })) await pane.getByLabel(label, { exact: true }).fill(value);
    boundary = (BigInt(wall) + 1_000_000_000n).toString(); // Source-clock scheduling only, no money arithmetic.
    await pane.getByRole('combobox', { name: 'Funding assumption', exact: true }).selectOption(options.funding === 'freeze' ? 'periodic' : 'events');
    if (options.funding === 'freeze') {
      await pane.getByLabel('Periodic funding rate — exact', { exact: true }).fill('0.000000001');
      await pane.getByLabel('Funding interval ns', { exact: true }).fill('1');
      await pane.getByLabel('First funding boundary wall ns', { exact: true }).fill(boundary);
    } else {
      await pane.getByRole('button', { name: 'Add funding event', exact: true }).click();
      await pane.getByLabel('Event wall ns 1', { exact: true }).fill(boundary);
      await pane.getByLabel('Event funding rate — exact 1', { exact: true }).fill(options.funding === 'liquidation' ? '0.9' : '-0.0001');
    }
  }
  await pane.getByRole('checkbox', { name: /^I explicitly intend a new run \/ fork/ }).check();
  const result = await action('paper/configure', before.snapshot.run ? 'Explicit new fork with typed funds and latency' : 'Explicit synthetic run configuration',
    () => pane.getByRole('button', { name: before.snapshot.run ? 'Create explicit fork' : 'Create new paper run', exact: true }).click());
  assert(result.snapshot.run?.run_id, 'Native configured run required');
  assert.deepEqual(result.snapshot.balances, [{ venue: instrument.venue, asset_id: asset, available }]);
  assert.equal(result.snapshot.run.config.order_latency_ns, options.latency ?? '0');
  assert.equal(result.snapshot.run.config.feed_latency_ns, '0');
  assert.equal(result.snapshot.run.config.decision_latency_ns, '0');
  if (before.snapshot.run) assert.equal(result.snapshot.run.parent_run_id, before.snapshot.run.run_id);
  await shot(`${scenario}-configured`, { before, after: result, boundary }, pane.locator('.paper-accounting').first());
  return { result, boundary };
}
async function order(pane, instrument, quantity, type = 'market', limit, name = 'order') {
  await pane.getByRole('combobox', { name: 'Side', exact: true }).selectOption('buy');
  await pane.getByLabel(instrument.market_type === 'spot' ? 'Base quantity — exact' : 'Native quantity — exact', { exact: true }).fill(quantity);
  await pane.getByRole('combobox', { name: 'Order type', exact: true }).selectOption(type);
  if (type === 'limit') await pane.getByLabel('Limit price — exact', { exact: true }).fill(limit);
  return submitReviewed(pane, name);
}
async function submitReviewed(pane, name) {
  const before = await refresh(pane);
  const count = mutationCount();
  await pane.getByRole('button', { name: 'Review simulated order', exact: true }).click();
  const review = pane.getByRole('region', { name: 'Simulated order review', exact: true });
  await expect(review).toBeVisible();
  assert.equal(mutationCount(), count, 'Review must not submit an order');
  await shot(`${scenario}-${name}-review`, { before, mutationCount: count }, review);
  const after = await action('paper/orders', `Explicit Submit simulated order: ${name}`,
    () => review.getByRole('button', { name: 'Submit simulated order', exact: true }).click());
  assert.equal(after.snapshot.run.run_id, before.snapshot.run.run_id);
  assert.equal(after.snapshot.orders.length, before.snapshot.orders.length + 1, 'Exactly one native order expected');
  const newest = after.snapshot.orders.at(-1);
  const ledger = pane.getByRole('region', { name: 'Execution ledger', exact: true });
  await ledger.getByRole('region', { name: 'Order blotter', exact: true }).getByRole('button', { name: newest.order_id, exact: true }).click();
  await shot(`${scenario}-${name}-after`, { before, after }, ledger.getByRole('region', { name: 'Selected order receipt', exact: true }));
  const fill = after.snapshot.fills.find(item => item.order_id === newest.order_id);
  if (fill) {
    await ledger.getByRole('region', { name: 'Fill blotter', exact: true }).getByRole('button', { name: fill.fill_id, exact: true }).click();
    const consumed = ledger.getByRole('region', { name: 'Consumed native book levels', exact: true });
    await expect(consumed).toBeVisible();
    await shot(`${scenario}-${name}-native-consumed-depth`, { before, after, fill }, consumed, consumed);
  }
  return after;
}
function filled(result, type) {
  const order = result.snapshot.orders.at(-1);
  assert.equal(order.status, 'filled');
  assert.equal(order.request.order_type, type);
  const fill = result.snapshot.fills.find(item => item.order_id === order.order_id);
  assert(fill?.consumed_levels.length, 'Native consumed depth is required, not inferred from displayed quotes');
  assert.equal(fill.fees.assumed, true);
  assert.equal(fill.fees.rate, '0.001');
  assert.equal(typeof fill.fee_amount, 'string');
  return order;
}
async function archive(pane, expected) {
  const runId = expected.snapshot.run.run_id;
  const row = pane.locator('.paper-run-list article').filter({ has: page.locator('strong').filter({ hasText: runId }) });
  await disclose(row);
  const archived = await action('paper/archive', `Explicit archived audit query for ${runId}`,
    () => row.getByRole('button', { name: 'Open read-only archived audit', exact: true }).click(), input => input.run_id === runId);
  assert.equal(archived.snapshot.run.run_id, runId);
  for (const field of ['orders', 'fills', 'balances', 'positions', 'perpetual_positions', 'funding_payments', 'liquidations']) {
    assert.deepEqual(archived.snapshot[field], expected.snapshot[field], `Archive ${field} differs from the genuine latest transition`);
  }
  const region = pane.getByRole('region', { name: 'Read-only historical accounting audit', exact: true });
  await expect(region).toContainText('ARCHIVED AUDIT');
  await shot(`${scenario}-archived-audit`, { active: expected, archived,
    query: manifest.archiveQueries.at(-1).request.payload }, region);
  await pane.getByRole('button', { name: 'Close archive', exact: true }).click();
  const activeAfter = await refresh(pane);
  assert.deepEqual(activeAfter.snapshot, expected.snapshot, 'Opening read-only archive changed active accounting');
}
async function openScenario(name, predicate) {
  scenario = name;
  disposing = false;
  frame = undefined;
  planned = 'sessions';
  context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1,
    locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', reducedMotion: 'reduce',
    recordVideo: { dir: join(output, 'private-video'), size: { width: 1440, height: 1000 } } });
  await context.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const endpoint = endpointOf(request.url());
    let allowed = url.origin === base.origin;
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method())) {
      const deletion = request.method() === 'DELETE' && endpoint.startsWith('sessions/')
        && owned.has(decodeURIComponent(endpoint.slice('sessions/'.length)));
      allowed &&= deletion || request.method() === 'POST' && (readonly.has(endpoint) || endpoint === planned);
    }
    if (request.method() === 'POST' && endpoint === 'sessions') {
      const input = request.postDataJSON();
      allowed &&= input.mode === 'demo' && (!input.source_id || input.source_id === manifest.demo.id);
    }
    if (request.method() === 'POST' && endpoint === 'candles') allowed &&= request.postDataJSON().source === 'session_trades';
    if (!allowed) { fail('blocked-request', `${request.method()} ${request.url()}`); await route.abort('blockedbyclient'); return; }
    if (request.method() === 'POST' && !readonly.has(endpoint)) planned = undefined; // One authorized write, never an app retry.
    await route.continue();
  });
  context.on('request', request => {
    if (!new URL(request.url()).pathname.startsWith('/api/v1/')) return;
    let payload = null;
    try { payload = request.postDataJSON(); } catch { payload = request.postData(); }
    const record = { id: ++serial, scenario: name, at: new Date().toISOString(), method: request.method(), endpoint: endpointOf(request.url()), url: request.url(), payload };
    requests.push(record);
    requestRecords.set(request, record);
    if (record.method === 'POST' && record.endpoint === 'sessions') {
      const creation = { request: record, state: 'requested' };
      creation.done = new Promise(resolve => { creation.finish = resolve; });
      creates.set(record.id, creation);
    }
    journal('network.jsonl', { kind: 'request', ...record });
  });
  context.on('response', response => {
    const request = requestRecords.get(response.request());
    if (!request) return;
    const creation = creates.get(request.id);
    const task = (async () => {
      const text = [204, 304].includes(response.status()) ? '' : await response.text();
      const body = text ? JSON.parse(text) : null;
      const receipt = { scenario: name, at: new Date().toISOString(), request, status: response.status(), text, body };
      receipts.push(receipt);
      journal('network.jsonl', { kind: 'decoded-receipt', ...receipt });
      if (creation) {
        if (typeof body?.session_id === 'string' && body.session_id) {
          owned.add(body.session_id);
          manifest.owners.push({ id: body.session_id, scenario: name, createRequest: request.id });
          creation.owner = body.session_id;
        }
        creation.state = response.ok() && creation.owner ? 'decoded' : 'rejected';
        assert(!response.ok() || creation.owner, 'Successful native creation has no decoded owner');
      }
      if (response.status() >= 400 && !(disposing && request.method === 'DELETE' && response.status() === 404)) fail('http', receipt);
      acceptFrame(body);
    })().catch(error => {
      const essential = creation || request.method === 'POST' && !readonly.has(request.endpoint);
      journal('network.jsonl', { kind: 'body-error', scenario: name, request, error: String(error), disposing, verified: false });
      if (creation) creation.state = 'body-error';
      if (essential) fail('required-response-body', error);
    }).finally(() => creation?.finish());
    pending.add(task);
    void task.finally(() => pending.delete(task));
  });
  context.on('requestfailed', request => {
    const record = requestRecords.get(request);
    journal('network.jsonl', { kind: 'request-failed', request: record, error: request.failure(), disposing, verified: false });
    const creation = creates.get(record?.id);
    if (creation) { creation.state = 'request-failed'; creation.finish(); }
    if (creation || record?.method === 'POST' && !readonly.has(record.endpoint)) fail('required-request-failed', `${request.url()}: ${request.failure()?.errorText}`);
  });
  page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on('pageerror', error => fail('page', error));
  page.on('console', message => { if (message.type() === 'error') journal('failures.jsonl', { kind: 'console', scenario: name, text: message.text() }); });
  page.on('websocket', socket => {
    const url = new URL(socket.url());
    if (url.host !== base.host || url.protocol !== 'ws:') { fail('external-websocket', socket.url()); void context.close(); return; }
    socket.on('framereceived', event => {
      try {
        const body = JSON.parse(event.payload.toString());
        journal('frames.jsonl', { scenario: name, at: new Date().toISOString(), body });
        acceptFrame(body);
      } catch (error) { fail('websocket-decode', error); }
    });
  });
  const [creation, catalogResponse] = await Promise.all([
    page.waitForResponse(response => endpointOf(response.url()) === 'sessions' && response.request().method() === 'POST'),
    page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.pathname === '/api/v1/instruments' && url.searchParams.has('source_id') && url.searchParams.get('include_sources') === 'false';
    }), page.goto(base.origin, { waitUntil: 'domcontentloaded' }),
  ]);
  assert(creation.ok() && catalogResponse.ok(), 'Native startup and source-scoped catalog required');
  const initial = await creation.json();
  await drain();
  assert(owned.has(initial.session_id), 'Startup must be decoded before any journey');
  frame = initial;
  assert.equal(initial.source.mode, 'demo');
  assert.equal(initial.source.synthetic, true);
  assert.equal(initial.source.recording, false);
  assert.equal(initial.source.id, manifest.demo.id);
  assert.equal(initial.status, 'paused');
  const catalog = await catalogResponse.json();
  const instrument = catalog.instruments.find(predicate);
  assert(instrument, 'Required verified native demo instrument absent');
  const watchlist = page.locator('.native-controls summary').filter({ hasText: /^Watchlist$/ });
  if (await watchlist.locator('..').getAttribute('open') === null) await watchlist.click();
  await page.getByLabel('Search instruments', { exact: true }).fill(instrument.base.ticker);
  const selected = await action('subscriptions', 'Public watchlist selection of exact native instrument',
    () => page.getByTitle(instrument.instrument_id, { exact: true }).click(), input => input.instrument_id === instrument.instrument_id);
  assert.equal(selected.selection.instrument_id, instrument.instrument_id);
  assert.equal(selected.selection.metadata_status, 'verified');
  assert(selected.book?.asks.length && selected.book?.bids.length, 'Populated native book required');
  manifest.scenarios.push({ name, source: selected.source, instrument, initial: identity(selected) });
  return { instrument, pane: await simulation() };
}
async function disposeScenario() {
  try { await drain(); } catch (error) { fail('pre-disposal-drain', error); }
  disposing = true;
  planned = undefined;
  const video = page?.video();
  try { await page?.close(); } catch (error) { fail('page-close', error); }
  try { await context?.close(); } catch (error) { fail('context-close', error); }
  try { await drain(); } catch (error) { fail('post-close-drain', error); }
  if (video) {
    try {
      const filename = await video.path();
      await chmod(filename, 0o600);
      const bytes = await readFile(filename);
      manifest.videos.push({ scenario, filename: relative(output, filename), bytes: bytes.length, sha256: sha(bytes),
        provenance: 'Private actual Playwright recording of public-control journey, including explicit setup inputs. No fixture-control traffic or substituted frames.' });
    } catch (error) { fail('video', error); }
  }
  page = undefined;
  context = undefined;
  // Dedicated server is checked empty before startup. Only bodies from our own
  // create requests establish ownership; registry IDs are NEVER cleanup targets.
  try {
    const registry = await get('/api/v1/sessions', 'Cleanup registry before owned-only disposal');
    assert(Array.isArray(registry.sessions), 'Native session registry required');
    const remaining = new Set(registry.sessions.map(item => item.id));
    for (const owner of manifest.owners.filter(item => item.scenario === scenario)) {
      const record = { ...owner, presentBeforeCleanup: remaining.has(owner.id) };
      if (remaining.has(owner.id)) {
        const response = await api.delete(`${base.origin}/api/v1/sessions/${encodeURIComponent(owner.id)}`,
          { maxRedirects: 0, maxRetries: 0, timeout: 10000 });
        record.cleanupStatus = response.status();
        record.cleanupText = await response.text();
        journal('network.jsonl', { kind: 'collector-owned-disposal', ...record });
        assert(response.ok() || response.status() === 404, `Owned disposal: HTTP ${response.status()}`);
      }
      manifest.disposal.push(record);
    }
    const after = await get('/api/v1/sessions', 'Verify owned session absence');
    for (const item of manifest.disposal.filter(item => item.scenario === scenario)) {
      item.absent = !after.sessions.some(session => session.id === item.id);
      assert(item.absent, `Owned session still exists: ${item.id}`);
    }
  } catch (error) { fail('owned-disposal', error); }
  await persist();
}

await persist();
try {
  api = await httpRequest.newContext();
  const registry = await get('/api/v1/sessions', 'Dedicated server preflight');
  assert(Array.isArray(registry.sessions) && registry.sessions.length === 0, 'Require dedicated qualification server with no existing sessions; never delete foreign sessions');
  const catalog = await get('/api/v1/instruments', 'Offline catalog preflight');
  manifest.catalog = catalog;
  manifest.demo = catalog.sources.find(source => source.id === catalog.preferred_source_id && source.mode === 'demo' && source.synthetic && !source.recording && source.status === 'ready');
  assert(manifest.demo && !catalog.sources.some(source => source.mode === 'live' && source.status === 'ready'), 'Offline native demo preference and no ready live source required');
  const { registry: executables } = require('playwright-core/lib/server/registry/index');
  const encoder = executables.findExecutable('ffmpeg').executablePathOrDie('javascript');
  manifest.encoder = { path: encoder, sha256: sha(await readFile(encoder)) };
  await mkdir(join(output, 'private-video'), { mode: 0o700 });
  browser = await chromium.launch({ headless: true, args: ['--disable-background-networking',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1, EXCLUDE [::1]'] });
  manifest.browserVersion = browser.version();
  deadline = setTimeout(() => { fail('deadline', 'Five-minute collection bound exceeded; no retried actions'); void context?.close(); }, 300000);

  {
    const { instrument, pane } = await openScenario('spot', item => item.venue === 'binance-global' && item.market_type === 'spot' && item.base.ticker === 'ETH' && item.metadata_status === 'verified');
    const { result: configured } = await configure(pane, instrument);
    const market = await order(pane, instrument, '0.01', 'market', undefined, 'market');
    const marketOrder = filled(market, 'market');
    const limit = await order(pane, instrument, '0.01', 'limit', frame.book.asks[0].price, 'marketable-limit');
    filled(limit, 'limit');
    const partial = await order(pane, instrument, '1', 'market', undefined, 'partial-ioc');
    const partialOrder = partial.snapshot.orders.at(-1);
    assert.equal(partialOrder.status, 'partial', 'Explicit finite synthetic funds must produce genuine partial IOC');
    assert(partialOrder.reasons.includes('ioc_remainder_cancelled'));
    assert.notEqual(partialOrder.filled_quantity, '0');
    assert.notEqual(partialOrder.remaining_quantity, '0');
    assert(partial.snapshot.fills.some(fill => fill.order_id === partialOrder.order_id && fill.consumed_levels.length));
    await fundedPresentation(pane, partial, 'funded-partial');
    await archive(pane, partial);

    const journalPane = await panel('Journal');
    const rationale = 'PR5 manually authored synthetic IOC investigation: compare exact native consumed depth, fee evidence and the cancelled remainder. Not a recommendation or an observed signal.';
    await journalPane.getByLabel('Rationale (required)', { exact: true }).fill(rationale);
    await journalPane.getByLabel('Authored context', { exact: true }).fill('Explicit offline native demo; reviewer-authored note, not replay evidence or a research feature.');
    await journalPane.getByRole('checkbox', { name: /^Optionally link visible active run / }).check();
    await journalPane.getByRole('combobox', { name: 'Optional visible order for selected instrument', exact: true }).selectOption(marketOrder.order_id);
    const note = await action('journal/put', 'Explicit persist manually authored linked journal note',
      () => journalPane.getByRole('button', { name: 'Persist new journal note', exact: true }).click());
    assert.equal(note.entry.run_id, configured.snapshot.run.run_id);
    assert.equal(note.entry.order_id, marketOrder.order_id);
    assert.equal(note.entry.rationale, rationale);
    await shot('spot-authored-linked-journal', { note }, journalPane.locator('.paper-journal-list article').filter({ hasText: note.entry.entry_id }));

    await panel('Paper');
    for (const [width, height] of [[390, 844], [1280, 900], [1920, 1080]]) {
      await page.setViewportSize({ width, height });
      await shot(`spot-active-ledger-${width}`, { active: partial }, pane.locator('.paper-accounting').first());
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
    const drawer = await panel('Paper');
    await shot('spot-market-with-workflow-drawer', { active: partial }, drawer.locator('.paper-accounting').first());
    await simulation();
    await page.setViewportSize({ width: 1440, height: 1000 });
    await configure(pane, instrument, { latency: '10000000000' });
    const pendingOrder = await order(pane, instrument, '0.01', 'market', undefined, 'pending-latency');
    const pendingId = pendingOrder.snapshot.orders.at(-1).order_id;
    assert.equal(pendingOrder.snapshot.orders.at(-1).status, 'pending');
    const cancel = pane.getByRole('button', { name: 'Cancel pending order', exact: true });
    await disclose(cancel);
    const count = mutationCount();
    await cancel.click();
    const confirmation = pane.getByRole('checkbox', { name: 'I confirm cancellation of this pending order', exact: true });
    await expect(confirmation).toBeVisible();
    assert.equal(mutationCount(), count, 'Cancel review must not persist a cancellation');
    await shot('spot-pending-cancel-review', { before: pendingOrder }, confirmation);
    await confirmation.check();
    const cancelled = await action('paper/cancel', 'Explicit confirmed pending cancellation',
      () => pane.getByRole('button', { name: 'Confirm cancellation', exact: true }).click(), input => input.order_id === pendingId);
    assert.equal(cancelled.snapshot.orders.find(order => order.order_id === pendingId)?.status, 'cancelled');
    await shot('spot-pending-cancelled', { before: pendingOrder, after: cancelled }, pane.locator('.paper-accounting').first());
    await archive(pane, cancelled);
    await disposeScenario();
  }

  for (const funding of ['credit', 'liquidation', 'freeze']) {
    const { instrument, pane } = await openScenario(`perpetual-${funding}`, item => item.venue === 'hyperliquid' && item.market_type === 'perpetual' && item.base.ticker === 'BTC' && item.metadata_status === 'verified' && item.settlement);
    const { boundary } = await configure(pane, instrument, { funding });
    const opened = await order(pane, instrument, '0.001', 'market', undefined, 'open-long');
    filled(opened, 'market');
    assert.equal(opened.snapshot.perpetual_positions[0].quantity, '0.001');
    assert.equal(opened.snapshot.perpetual_positions[0].settlement_asset_id, instrument.settlement.asset_id);
    if (funding === 'credit') await fundedPresentation(pane, opened, 'funded-long', true);
    const target = (BigInt(opened.delivery_index) + BigInt(frame.source.streams) * 3n).toString();
    const advancedFrame = await seek(target);
    const advanced = await refresh(pane);
    if (funding === 'freeze') {
      assert(advanced.snapshot.reasons.includes('paper_frozen'));
      assert(advanced.snapshot.reasons.includes('funding_catchup_limit'));
      assert(BigInt(advanced.snapshot.delivery_index) < BigInt(advancedFrame.replay.cursor.delivery_index));
      await expect(pane.getByRole('alert').filter({ hasText: 'PAPER FROZEN' })).toBeVisible();
      await expect(pane.getByRole('button', { name: 'Review simulated order', exact: true })).toBeDisabled();
      await shot('perpetual-frozen-accounting-market-continues', { opened, advanced, market: advancedFrame }, pane.getByRole('alert').filter({ hasText: 'PAPER FROZEN' }));
      const nextMarket = await seek((BigInt(target) + BigInt(frame.source.streams) * 3n).toString());
      const held = await refresh(pane);
      assert.equal(held.snapshot.delivery_index, advanced.snapshot.delivery_index);
      assert.deepEqual(held.snapshot.perpetual_positions, advanced.snapshot.perpetual_positions);
      assert.deepEqual(held.snapshot.funding_payments, advanced.snapshot.funding_payments);
      assert(BigInt(nextMarket.replay.cursor.delivery_index) > BigInt(advancedFrame.replay.cursor.delivery_index));
      await shot('perpetual-frozen-prefix-held-after-market-progress', { before: advanced, after: held, market: nextMarket }, pane.getByRole('alert').filter({ hasText: 'PAPER FROZEN' }));
      await archive(pane, held);
    } else {
      const payment = advanced.snapshot.funding_payments.find(item => item.at.wall_ns === boundary);
      assert(payment && typeof payment.amount === 'string', 'Actual dated native funding settlement required');
      assert.equal(payment.settlement_asset_id, instrument.settlement.asset_id);
      assert.equal(payment.rate, funding === 'credit' ? '-0.0001' : '0.9');
      assert.equal(payment.amount.startsWith('-'), funding === 'credit', 'Native sign must match explicit long funding assumption');
      const payments = pane.getByRole('table', { name: 'Funding payments', exact: true });
      await disclose(payments);
      await expect(payments).toContainText(boundary);
      await shot(`${scenario}-dated-funding-settlement`, { before: opened, after: advanced, boundary }, payments, payments);
      if (funding === 'liquidation') {
        assert(advanced.snapshot.liquidations.length, 'Adverse dated funding must produce genuine protective liquidation');
        assert(advanced.snapshot.perpetual_positions.some(position => typeof position.debt === 'string' && !/^[-+]?0(?:\.0+)?$/.test(position.debt)), 'Native adverse liquidation debt must remain visible');
        const liquidations = pane.getByRole('table', { name: 'Protective liquidations', exact: true });
        await shot('perpetual-adverse-liquidation-and-debt', { before: opened, after: advanced }, liquidations);
        await archive(pane, advanced);
      } else {
        await pane.getByRole('button', { name: 'Prepare full reduce-only close', exact: true }).click();
        await expect(pane.getByRole('combobox', { name: 'Side', exact: true })).toHaveValue('sell');
        await expect(pane.getByRole('checkbox', { name: /^Reduce only/ })).toBeChecked();
        const closed = await submitReviewed(pane, 'reduce-only-close');
        assert.equal(closed.snapshot.perpetual_positions[0].quantity, '0');
        assert.equal(closed.snapshot.orders.at(-1).request.reduce_only, true);
        await archive(pane, closed);
      }
    }
    await disposeScenario();
  }
  assert.equal(manifest.scenarios.length, 4);
  assert.equal(manifest.videos.length, 4, 'Each actual scenario needs its own private walkthrough video');
  assert.equal(manifest.archiveQueries.length, 5, 'Spot, cancellation fork, settled perpetual, adverse liquidation and frozen archive queries required');
} catch (error) {
  fail('journey', error);
  if (page && !page.isClosed()) {
    try {
      const bytes = await page.screenshot({ path: join(output, 'FAILURE.png'), fullPage: false });
      await chmod(join(output, 'FAILURE.png'), 0o600);
      journal('failures.jsonl', { kind: 'failure-screenshot', sha256: sha(bytes), visibleText: await page.locator('body').innerText() });
    } catch (captureError) { fail('failure-capture', captureError); }
  }
} finally {
  if (context || page) await disposeScenario();
  clearTimeout(deadline);
  try { await browser?.close(); } catch (error) { fail('browser-close', error); }
  for (const creation of creates.values()) {
    if (!creation.owner || creation.state !== 'decoded') fail('unresolved-create', { request: creation.request, state: creation.state, owner: creation.owner ?? null });
  }
  if (api) {
    try {
      const final = await get('/api/v1/sessions', 'Final native owner absence');
      manifest.finalRegistry = final;
      assert(!final.sessions.some(item => owned.has(item.id)), 'Owned native sessions leaked after disposal');
    } catch (error) { fail('final-disposal-verification', error); }
    try { await api.dispose(); } catch (error) { fail('api-close', error); }
  }
  await writes;
  if (ioError) manifest.failures.push({ kind: 'private-write', error: String(ioError) });
  manifest.status = manifest.failures.length ? 'failed' : 'collected';
  manifest.finishedAt = new Date().toISOString();
  await persist();
}
console.log(JSON.stringify({ status: manifest.status, manifest: join(output, 'manifest.json'), captures: manifest.captures.length }));
process.exitCode = manifest.status === 'collected' ? 0 : 1;
