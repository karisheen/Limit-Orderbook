#!/usr/bin/env node
/** Private real-Chromium PR5 research inspection; no research/paper/journal/replay writes. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { chmod, mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { basename, dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = await realpath(resolve(dirname(fileURLToPath(import.meta.url)), '..'));
const require = createRequire(join(root, 'frontend/package.json'));
const { chromium, expect, request: httpRequest } = require('@playwright/test');
const [lookupArgument, outputArgument, ...extra] = process.argv.slice(2);
assert(lookupArgument && outputArgument && !extra.length,
  'Usage: PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 node tools/capture_pr5_research.mjs PRIVATE_RUN/private-attempt-lookup.json NEW_PRIVATE_OUTPUT');
const base = new URL(process.env.PLAYWRIGHT_BASE_URL ?? '');
assert(base.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname)
  && !base.username && !base.password && base.pathname === '/' && !base.search && !base.hash,
'Only explicit loopback qualification origin is permitted');
const lookupFile = await realpath(resolve(lookupArgument));
const requestedOutput = resolve(outputArgument);
const output = join(await realpath(dirname(requestedOutput)), basename(requestedOutput));
const outside = relative(root, output);
assert(isAbsolute(outside) || outside === '..' || outside.startsWith('../'), 'Private output must be outside checkout');
const lookupOutside = relative(root, lookupFile);
assert(isAbsolute(lookupOutside) || lookupOutside === '..' || lookupOutside.startsWith('../'), 'Private population lookup must be outside checkout');
const lookup = JSON.parse(await readFile(lookupFile, 'utf8'));
assert(['known_fee', 'unknown_fee', 'stress', 'rejected_scan'].every(role => lookup.roles?.[role]?.attempt_id),
  'Run native PR5 population tool before collecting UI research');
const nativeTrials = new Map();
for (const role of ['known_fee', 'unknown_fee', 'stress']) {
  const pages = JSON.parse(await readFile(join(dirname(lookupFile), `${role}-pages.json`), 'utf8'));
  const rows = pages.flatMap(page => page.report.trials);
  assert.equal(rows.length, Number(lookup.roles[role].initial.trial_total), `${role}: private CLI pages incomplete`);
  nativeTrials.set(role, rows);
}
await mkdir(output, { mode: 0o700 }); // Exclusive; never replace prior receipts.
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const manifest = { schema: 1, status: 'running', base: base.origin, started: new Date().toISOString(),
  collectorSHA256: hash(await readFile(fileURLToPath(import.meta.url))), chromium: null,
  privacy: 'PRIVATE unredacted screenshots/IDs/paths/HTTP receipts; not publication',
  captures: [], comparisons: [], pages: [], requests: [], failures: [], retired: [] };
const persist = () => writeFile(join(output, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, { mode: 0o600 });
await persist();
const readOnlyPosts = new Set(['market-data', 'visualization', 'visualization/ack', 'ladder', 'candles',
  'positioning', 'costs', 'proposal-risk', 'paper/query', 'paper/runs', 'paper/archive',
  'journal/query', 'alerts/query', 'alerts/evidence', 'context', 'research/query']);
const owned = new Set();
const contextOwner = new WeakMap();
const contextPins = new WeakMap();
const receipts = [];
const pending = new Set();
const requestIds = new WeakMap();
const contexts = new Set();
const pendingContexts = new WeakMap();
const retiringContexts = new WeakSet();
const creates = new Map();
let browser;
let page;
let context;
let serial = 0;
const issue = (stage, error) => manifest.failures.push({ stage, error: String(error?.stack ?? error) });
const report = () => page.getByRole('region', { name: 'Selected immutable research report', exact: true });
const index = () => page.getByRole('region', { name: 'Research attempt index', exact: true }).locator(':scope > details');

async function attach(c) {
  const contextPending = new Set();
  pendingContexts.set(c, contextPending);
  await c.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const endpoint = url.pathname.replace(/^\/api\/v1\//, '');
    const method = request.method();
    let permitted = url.origin === base.origin;
    if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
      const create = method === 'POST' && endpoint === 'sessions' && request.postDataJSON()?.mode === 'demo';
      const read = method === 'POST' && readOnlyPosts.has(endpoint);
      const retirement = method === 'DELETE' && endpoint.startsWith('sessions/') && owned.has(decodeURIComponent(endpoint.slice(9)));
      permitted &&= create || read || retirement;
    }
    if (endpoint === 'candles' && method === 'POST') permitted &&= request.postDataJSON()?.source === 'session_trades';
    if (!permitted) {
      issue('blocked-request', `${method} ${url.href}`);
      await route.abort('blockedbyclient');
      return;
    }
    await route.continue();
  });
  c.on('request', request => {
    const url = new URL(request.url());
    if (!url.pathname.startsWith('/api/v1/')) return;
    let payload = null;
    try { payload = request.postDataJSON(); } catch { payload = request.postData(); }
    const entry = { id: ++serial, method: request.method(), url: request.url(), payload };
    manifest.requests.push(entry);
    requestIds.set(request, entry.id);
    if (entry.method === 'POST' && url.pathname === '/api/v1/sessions') {
      let finish;
      const done = new Promise(resolve => { finish = resolve; });
      creates.set(entry.id, { id: entry.id, state: 'requested', finish });
      pending.add(done);
      contextPending.add(done);
      void done.then(() => { pending.delete(done); contextPending.delete(done); });
    }
  });
  c.on('requestfailed', request => {
    const create = creates.get(requestIds.get(request));
    if (create && create.state === 'requested') {
      create.state = 'request-failed';
      issue('session-create-request', `request ${create.id}: ${request.failure()?.errorText ?? 'unavailable failure reason'}`);
      create.finish();
    }
  });
  c.on('response', response => {
    const path = new URL(response.url()).pathname;
    if (!path.startsWith('/api/v1/')) return;
    const id = requestIds.get(response.request());
    const create = creates.get(id);
    const method = response.request().method();
    const status = response.status();
    let stage = 'body-read';
    if (status >= 400) issue('http-response', `request ${id}: ${method} ${path}: HTTP ${status}`);
    const task = (async () => {
      const text = [204, 304].includes(response.status()) ? '' : await response.text();
      let body = null;
      stage = 'json-decode';
      if (text) body = JSON.parse(text);
      const receipt = { id, path, status: response.status(), body };
      receipts.push(receipt);
      if (create && !response.ok()) create.state = 'rejected';
      if (path === '/api/v1/sessions' && response.request().method() === 'POST' && response.ok()) {
        assert(typeof body?.session_id === 'string', 'Created session lacks identity');
        owned.add(body.session_id);
        contextOwner.set(c, body.session_id);
        create.state = 'decoded';
        create.owner = body.session_id;
      }
      if (response.request().method() === 'DELETE' && response.ok()) {
        manifest.retired.push({ owner: decodeURIComponent(path.slice('/api/v1/sessions/'.length)), httpStatus: response.status() });
      }
    })().catch(error => {
      const readOnly = method === 'GET' || method === 'POST' && readOnlyPosts.has(path.slice('/api/v1/'.length));
      const ownedRetirement = method === 'DELETE' && path.startsWith('/api/v1/sessions/')
        && owned.has(decodeURIComponent(path.slice('/api/v1/sessions/'.length)));
      const discarded = !create && retiringContexts.has(c) && stage === 'body-read' && status < 400
        && (readOnly || ownedRetirement)
        && String(error).includes('Protocol error (Network.getResponseBody): No resource with given identifier found');
      const detail = { id, method, path, status, stage, retiring: retiringContexts.has(c), error: String(error) };
      if (discarded) {
        // This is an unavailable body, not a decoded read or successful DELETE
        // receipt. Independent registry absence still decides actual retirement.
        (manifest.discardedDisposalBodies ??= []).push(detail);
      } else issue('response-body', JSON.stringify(detail));
      if (create) create.state = 'body-failed';
    }).finally(() => {
      create?.finish();
      pending.delete(task);
      contextPending.delete(task);
    });
    pending.add(task);
    contextPending.add(task);
  });
}
async function drainContext(c) {
  let timer;
  try {
    await Promise.race([
      Promise.all([...(pendingContexts.get(c) ?? [])]),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Owned response/create drain exceeded 10 seconds')), 10000); }),
    ]);
  } finally { clearTimeout(timer); }
}
async function retireContext(c) {
  try { await drainContext(c); } catch (error) { issue('pre-pagehide-drain', error); }
  retiringContexts.add(c);
  for (const tab of c.pages()) if (!tab.isClosed()) {
    try { await tab.goto('about:blank'); } catch (error) { issue('pagehide', error); }
  }
  try { await drainContext(c); } catch (error) { issue('pagehide-drain', error); }
  for (const tab of c.pages()) if (!tab.isClosed()) await tab.close();
  await c.close();
  try { await drainContext(c); } catch (error) { issue('post-close-drain', error); }
}
async function owner() {
  const session = contextOwner.get(context);
  assert(session && owned.has(session), 'No genuine native-created session for this context');
  const result = await context.request.get(`${base.origin}/api/v1/sessions/${encodeURIComponent(session)}`, { maxRedirects: 0 });
  assert(result.ok(), `Native session readback HTTP ${result.status()}`);
  const body = await result.json();
  assert.equal(body.session_id, session);
  return { session_id: session, generation: body.generation, source: body.source, cursor: body.replay?.cursor };
}
async function shot(label, evidence = {}) {
  await page.evaluate(() => document.fonts.ready); // Browser rendering only, no app-state access.
  const before = await owner();
  const geometry = await page.evaluate(() => {
    const rect = node => node ? node.getBoundingClientRect().toJSON() : null;
    const panel = document.querySelector('.research-panel');
    const workbench = document.querySelector('.research-workbench');
    return { viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio },
      document: { scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth,
        scrollHeight: document.documentElement.scrollHeight, horizontalOverflowPx:
          Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth) },
      panel: rect(panel), workbench: rect(workbench),
      scrollRegions: [...document.querySelectorAll('.research-panel *')].filter(node => node.scrollWidth > node.clientWidth + 2)
        .slice(0, 30).map(node => ({ className: node.className?.baseVal ?? node.className,
          clientWidth: node.clientWidth, scrollWidth: node.scrollWidth, rect: rect(node) })),
    };
  });
  const filename = `${String(manifest.captures.length + 1).padStart(2, '0')}-${label}.png`;
  const png = await page.screenshot({ path: join(output, filename), fullPage: false });
  await chmod(join(output, filename), 0o600);
  const after = await owner();
  assert.equal(after.session_id, before.session_id, 'Session changed across image');
  assert.equal(after.generation, before.generation, 'Generation changed across image');
  assert.deepEqual(after.cursor, before.cursor, 'Replay frontier changed across image');
  const native = receipts.filter(item => item.path === '/api/v1/research/query' && item.status === 200
    && item.body?.session_id === before.session_id && item.body?.generation === before.generation).at(-1)?.body;
  const identities = [...owned, ...Object.values(lookup.roles).flatMap(role => [
    role.attempt_id, ...['report_hash', 'config_hash', 'source_hash', 'observation_hash', 'label_hash']
      .map(field => role.initial?.report?.[field]),
  ])].filter(value => typeof value === 'string');
  const ranges = await page.evaluate(knownIdentities => {
    const sensitive = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b(?:[0-9a-f]{64}|[0-9a-f]{32})\b|(?:\/Users\/|\/private\/|\/tmp\/|\/var\/|\/Volumes\/)[^\s<>"']+/gi;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const boxes = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const parent = node.parentElement;
      if (!parent || ['SCRIPT', 'STYLE'].includes(parent.tagName)) continue;
      const matches = [...node.textContent.matchAll(sensitive)];
      // Published shortened IDs can be plain text or followed by an ellipsis.
      // Match only prefixes of identities we actually own, never guessed IDs.
      for (const match of node.textContent.matchAll(/\b[0-9a-f][0-9a-f-]{5,63}(?:…|\.\.\.)?/gi)) {
        const prefix = match[0].replace(/(?:…|\.\.\.)$/, '');
        if (knownIdentities.some(identity => identity.toLowerCase().startsWith(prefix.toLowerCase()))
          && !matches.some(existing => existing.index <= match.index
            && existing.index + existing[0].length >= match.index + match[0].length)) matches.push(match);
      }
      for (const match of matches) {
        const range = document.createRange();
        range.setStart(node, match.index); range.setEnd(node, match.index + match[0].length);
        for (const rect of range.getClientRects()) {
          if (rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight)
            boxes.push({ text: match[0], rect: rect.toJSON() });
        }
      }
    }
    return boxes;
  }, identities);
  manifest.captures.push({ label, filename, sha256: hash(png), bytes: png.length, geometry,
    before, after, evidence, selectedAttempt: native?.attempt?.attempt_id ?? null,
    trialPage: native?.report?.presentation ?? null, sensitiveTextRanges: ranges,
    visibleText: await page.locator('body').innerText(),
    note: 'Raw CSS-pixel text-range rectangles for possible private-ID/path masks; screenshot is unmodified, not atomic backend evidence.' });
  await persist();
}
async function comparisonShot(label, expected, evidence = {}) {
  // Navigate through the actual published control, never manufacture a comparison.
  await report().getByRole('link', { name: 'Inspect comparison', exact: true }).first().click();
  const comparison = page.getByRole('region', { name: 'Native trial comparison', exact: true });
  for (const slot of ['a', 'b']) {
    const stats = expected[slot].statistics;
    await expect(comparison.locator(`.research-comparison-net td[data-pin="${slot}"] .research-native`))
      .toHaveText(stats.expected_net_payoff_bps ?? 'Unavailable');
    const support = comparison.locator(`.research-comparison-support td[data-pin="${slot}"]`);
    await expect(support).toHaveText(`${stats.selected_samples} / ${stats.eligible_samples} / ${stats.net_samples}`);
  }
  await page.evaluate(() => document.fonts.ready);
  const visibility = await comparison.evaluate(element => {
    const intersect = (a, b) => ({
      left: Math.max(a.left, b.left), right: Math.min(a.right, b.right),
      top: Math.max(a.top, b.top), bottom: Math.min(a.bottom, b.bottom),
    });
    const observations = [];
    for (const slot of ['a', 'b']) {
      for (const kind of ['net', 'support']) {
        const selector = `.research-comparison-${kind} td[data-pin="${slot}"]${kind === 'net' ? ' .research-native' : ''}`;
        const node = element.querySelector(selector);
        if (!node) { observations.push({ slot, kind, visible: false, reason: 'missing native comparison cell' }); continue; }
        let clip = { left: 0, top: 0, right: innerWidth, bottom: innerHeight };
        const ancestors = [];
        let shown = true;
        for (let current = node; current; current = current.parentElement) {
          const style = getComputedStyle(current);
          shown &&= style.visibility === 'visible' && style.display !== 'none' && Number(style.opacity) > 0;
          const box = current.getBoundingClientRect();
          const clipsX = /auto|scroll|hidden|clip/.test(style.overflowX);
          const clipsY = /auto|scroll|hidden|clip/.test(style.overflowY);
          if (clipsX || clipsY) {
            clip = intersect(clip, { left: clipsX ? box.left : 0, right: clipsX ? box.right : innerWidth,
              top: clipsY ? box.top : 0, bottom: clipsY ? box.bottom : innerHeight });
            ancestors.push({ className: current.className, rect: box.toJSON(), clipsX, clipsY });
          }
        }
        const range = document.createRange();
        range.selectNodeContents(node);
        const rectangles = [...range.getClientRects()].filter(rect => rect.width > 0 && rect.height > 0).map(rect => {
          const visible = intersect(rect, clip);
          const fraction = Math.max(0, visible.right - visible.left) * Math.max(0, visible.bottom - visible.top)
            / (rect.width * rect.height);
          const x = (visible.left + visible.right) / 2;
          const y = (visible.top + visible.bottom) / 2;
          const hit = fraction > 0 ? document.elementFromPoint(x, y) : null;
          const unobscured = !!hit && (node.contains(hit) || hit.contains(node));
          return { rect: rect.toJSON(), clipped: visible, fraction, unobscured };
        });
        observations.push({ slot, kind, text: node.textContent, cell: node.closest('td').getBoundingClientRect().toJSON(),
          clip, ancestors, rectangles,
          visible: shown && rectangles.length > 0 && rectangles.every(rect => rect.fraction >= 0.98 && rect.unobscured) });
      }
    }
    const a = observations.find(item => item.slot === 'a' && item.kind === 'net')?.cell;
    const b = observations.find(item => item.slot === 'b' && item.kind === 'net')?.cell;
    const aligned = !!a && !!b && a.right <= b.left + 1 && Math.abs(a.top - b.top) <= 1;
    return { viewport: { width: innerWidth, height: innerHeight, dpr: devicePixelRatio }, aligned, observations };
  });
  // Preserve the actual failed composition before failing; hidden DOM text is not proof.
  await shot(label, { ...evidence, comparisonVisibility: visibility });
  assert(visibility.aligned && visibility.observations.length === 4 && visibility.observations.every(item => item.visible),
    `${label}: aligned A/B native net values and sample support must be visible together inside the clipped workflow viewport`);
}
async function choose(role) {
  const attempt = lookup.roles[role].attempt_id;
  if (await index().getAttribute('open') === null) await index().locator(':scope > summary').click();
  const row = index().locator('li').filter({ hasText: attempt });
  await expect(row).toHaveCount(1);
  const button = row.getByRole('button', { name: 'Inspect attempt', exact: true });
  if (await button.count()) await button.click();
  const selected = page.getByRole('region', { name: 'Selected research attempt', exact: true }).locator(':scope > details');
  await expect(selected).toContainText(attempt);
  if (await index().getAttribute('open') !== null) await index().locator(':scope > summary').click();
  if (role === 'rejected_scan') {
    if (await selected.getAttribute('open') === null) await selected.locator(':scope > summary').click();
    await expect(selected).toContainText(lookup.roles.rejected_scan.attempt.failure);
    await expect(page.getByText('No immutable report is available for this attempt', { exact: false })).toBeVisible();
    await expect(report()).toHaveCount(0);
  } else {
    await expect(report()).toBeVisible();
    if (await selected.getAttribute('open') !== null) await selected.locator(':scope > summary').click();
    const native = lookup.roles[role].initial.report;
    await expect(report()).toContainText(native.report_hash);
    assert.equal(native.synthetic, true, 'PR3 recording must retain synthetic provenance');
  }
  return attempt;
}
async function currentResearch() {
  const admitted = await owner();
  const valid = receipts.filter(item => item.path === '/api/v1/research/query' && item.status === 200
    && item.body?.session_id === admitted.session_id && item.body?.generation === admitted.generation);
  assert(valid.length, 'No owned native research query receipt');
  return valid.at(-1).body;
}
async function trial(role, predicate, pin, label) {
  const attempt = await choose(role);
  const all = nativeTrials.get(role);
  const position = all.findIndex(predicate);
  assert(position !== -1, `${role}: no genuine matching CLI trial`);
  const number = position + 1;
  const total = Number(lookup.roles[role].initial.trial_total);
  const offset = Math.floor(position / 12) * 12;
  const region = report().getByRole('region', { name: 'Paged native trials', exact: true });
  await region.getByRole('textbox', { name: 'Go to trial number', exact: true }).fill(String(number));
  await region.getByRole('button', { name: 'Go to trial', exact: true }).click();
  await expect.poll(async () => {
    const result = await currentResearch();
    return result.attempt?.attempt_id === attempt && result.report?.presentation.trial_offset === offset
      ? result.report?.report_hash : null;
  }, { timeout: 15000 }).toBe(lookup.roles[role].initial.report.report_hash);
  const response = await currentResearch();
  const value = response.report.trials[position - offset];
  assert.deepEqual(value, all[position], `${role}: UI research receipt differs from native CLI trial ${number}`);
  const row = region.locator('.research-trial-list > li').nth(position - offset);
  await expect(row).toContainText(`Trial ${number} · native row`);
  await expect(row).toContainText(value.scenario);
  await row.getByRole('button', { name: `Inspect trial ${number}`, exact: true }).click();
  await expect(report().getByRole('region', { name: `Inspected native trial ${number}`, exact: true })).toBeVisible();
  await row.getByRole('button', { name: `Pin trial ${number} as trial ${pin}`, exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Compare pinned native trials', exact: true })).toBeVisible();
  manifest.pages.push({ role, offset, total, nativeRow: number, trial: value, attempt, reportHash: response.report.report_hash });
  const pins = { ...(contextPins.get(context) ?? {}), [pin.toLowerCase()]: value };
  contextPins.set(context, pins);
  const evidence = { role, offset, nativeRow: number, trial: value,
    note: 'Explicit native row jump; UI value exactly matches genuine persisted CLI page and owned research/query receipt.' };
  if (pins.a && pins.b) await comparisonShot(label, pins, evidence);
  else {
    await row.getByRole('link', { name: 'Inspect comparison', exact: true }).click();
    await shot(label, { ...evidence, note: `${evidence.note} Only one pin selected; not an A/B comparison.` });
  }
  return value;
}
async function theme(value) {
  const select = page.getByRole('combobox', { name: 'Theme', exact: true });
  for (const details of await select.locator('xpath=ancestor::details').all()) {
    if (await details.getAttribute('open') === null) await details.locator(':scope > summary').click();
  }
  await select.selectOption(value);
  const details = select.locator('xpath=ancestor::details[1]');
  if (await details.count() && await details.getAttribute('open') !== null) await details.locator(':scope > summary').click();
}
const failuresBefore = () => manifest.failures.length;
try {
  browser = await chromium.launch({ headless: true, args: ['--disable-background-networking',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1, EXCLUDE [::1]'] });
  manifest.chromium = browser.version();
  context = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1,
    locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', reducedMotion: 'reduce' });
  contexts.add(context);
  await attach(context);
  page = await context.newPage();
  const catalogResponse = await context.request.get(`${base.origin}/api/v1/instruments`, { maxRedirects: 0 });
  assert(catalogResponse.ok());
  const catalog = await catalogResponse.json();
  const demo = catalog.sources.find(source => source.mode === 'demo' && source.status === 'ready');
  assert(demo && demo.synthetic, 'Explicit ready offline synthetic demo source required');
  await page.goto(`${base.origin}/?source=${encodeURIComponent(demo.id)}`);
  await expect(page.getByRole('navigation', { name: 'Task navigation', exact: true })).toBeVisible();
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Research', exact: true }).click();
  await expect(page.getByRole('main', { name: 'Research', exact: true })).toBeVisible();
  await expect(index()).toBeVisible();
  assert.equal((await owner()).source.id, demo.id, 'Reading persisted research must not replace demo owner');
  const baselineFailures = failuresBefore();
  await choose('rejected_scan');
  await shot('native-failed-attempt', { failure: lookup.roles.rejected_scan.attempt.failure,
    note: 'Real failed scan persisted by the research CLI; no inserted report or substitute status.' });
  const matchingBase = trial => trial.hypothesis === 'event_ofi' && trial.threshold === '0'
    && trial.horizon_ns === '1000000000' && trial.scenario === 'base' && trial.split === 'test' && trial.group === 'all';
  const known = await trial('known_fee', matchingBase, 'A', 'known-fee-trial-A');
  assert.notEqual(known.statistics.expected_net_payoff_bps, null, 'Chosen native known-fee trial must have net support');
  const unknown = await trial('unknown_fee', matchingBase, 'B', 'unknown-fee-trial-B');
  assert.equal(unknown.statistics.expected_net_payoff_bps, null, 'Unknown fee must not produce a zero-valued net');
  const comparison = page.getByRole('region', { name: 'Native trial comparison', exact: true });
  await expect(comparison).toContainText(lookup.roles.known_fee.initial.report.report_hash);
  await expect(comparison).toContainText(lookup.roles.unknown_fee.initial.report.report_hash);
  await expect(comparison).toContainText('Unavailable');
  await expect(comparison).toContainText(known.statistics.expected_net_payoff_bps);
  await comparisonShot('compare-known-versus-unknown', { a: known, b: unknown },
    { known, unknown, caveat: 'Null net is unavailable, not a zero payoff.' });
  for (const [width, height] of [[390, 844], [1440, 900]]) {
    await page.setViewportSize({ width, height });
    for (const [value, name] of [['dark-dull', 'graphite'], ['light-dull', 'paper']]) {
      await theme(value);
      await comparisonShot(`known-unknown-${width}-${name}`, { a: known, b: unknown },
        { selected: 'unknown_fee', area: 'engaged known/unknown A/B outcomes and sample support' });
    }
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  manifest.comparisons.push({ labels: ['known_fee', 'unknown_fee'], known, unknown,
    note: 'Two actual native trials pinned through page controls, without JS payoff arithmetic.' });
  const matchingFeeStress = candidate => candidate.hypothesis === known.hypothesis
    && candidate.threshold === known.threshold && candidate.horizon_ns === known.horizon_ns
    && candidate.scenario === 'fee_slippage' && candidate.split === known.split && candidate.group === known.group;
  const knownStress = await trial('known_fee', matchingFeeStress, 'A', 'known-fee-stress-trial-A');
  const stressed = await trial('stress', matchingFeeStress, 'B', 'stress-trial-B');
  await expect(comparison).toContainText(lookup.roles.stress.initial.report.report_hash);
  await expect(comparison).toContainText('Not like-for-like');
  await comparisonShot('compare-known-versus-stress', { a: knownStress, b: stressed }, { knownStress, stressed });
  manifest.comparisons.push({ labels: ['known_fee', 'stress'], known: knownStress, stressed,
    note: 'Same native scenario name/horizon/split/group; explicit stress fee/slippage assumptions differ (2/2 vs 8/8 bps). No JS payout arithmetic.' });
  const stressPage = (await currentResearch()).report.presentation.trial_offset;
  assert(stressPage >= 12, 'Selected stress evidence must exercise a non-initial native trial page');
  await report().getByRole('button', { name: 'Previous trial page', exact: true }).click();
  await expect.poll(async () => (await currentResearch()).report?.presentation.trial_offset).toBe(stressPage - 12);
  await expect(comparison).toContainText(lookup.roles.stress.initial.report.report_hash);
  await shot('native-previous-trial-page', { offset: stressPage - 12, note: 'Pinned comparison remains native across explicit previous page.' });
  await report().getByRole('button', { name: 'Next trial page', exact: true }).click();
  await expect.poll(async () => (await currentResearch()).report?.presentation.trial_offset).toBe(stressPage);
  await expect(comparison).toContainText(lookup.roles.known_fee.initial.report.report_hash);
  await shot('native-next-trial-page', { offset: stressPage, note: 'Explicit next page restores original native trial window.' });
  assert.equal(failuresBefore(), baselineFailures, 'Financial/research read journey caused blocked or failed requests');
  for (const [width, height] of [[390, 844], [800, 900], [1280, 900], [1440, 900],
    [1920, 1080], [2560, 1440], [3840, 2160]]) {
    await page.setViewportSize({ width, height });
    await theme('dark-dull');
    await comparisonShot(`research-${width}-comparison-graphite`, { a: knownStress, b: stressed },
      { selected: 'stress', area: 'engaged native A/B comparison' });
    await report().scrollIntoViewIfNeeded();
    await shot(`research-${width}-graphite`, { selected: 'stress', area: 'populated report header' });
    await theme('light-dull');
    await comparisonShot(`research-${width}-comparison-paper`, { a: knownStress, b: stressed },
      { selected: 'stress', area: 'engaged native A/B comparison' });
    await report().scrollIntoViewIfNeeded();
    await shot(`research-${width}-paper`, { selected: 'stress', area: 'populated report header' });
    if ([390, 1280, 1440].includes(width)) {
      await report().locator('.research-trial-index').scrollIntoViewIfNeeded();
      await shot(`research-${width}-paged-trials`, { area: 'real native trial index and page controls' });
      const limitations = report().locator('.research-limitations');
      if (await limitations.getAttribute('open') === null) await limitations.locator(':scope > summary').click();
      await report().locator('.research-limitations').scrollIntoViewIfNeeded();
      await shot(`research-${width}-exclusions`, { area: 'native limitations, unavailable accounting and reasons' });
    }
  }
  // Economical theme sweep at desktop: all actually exposed options, no guessed theme IDs.
  await page.setViewportSize({ width: 1440, height: 900 });
  const selector = page.getByRole('combobox', { name: 'Theme', exact: true });
  const options = await selector.locator('option').evaluateAll(nodes => nodes.map(node => ({ value: node.value, label: node.label })));
  for (const option of options) {
    await theme(option.value);
    await comparisonShot(`theme-${option.value}`, { a: knownStress, b: stressed }, { theme: option.label, role: 'stress' });
  }
  // DeviceScaleFactor is context-scoped, so use a distinct true-DPR2 browser context.
  const dpr = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2,
    locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', reducedMotion: 'reduce' });
  await attach(dpr);
  contexts.add(dpr);
  const priorContext = context;
  const priorPage = page;
  context = dpr;
  page = await dpr.newPage();
  await page.goto(`${base.origin}/?source=${encodeURIComponent(demo.id)}`);
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Research', exact: true }).click();
  await expect(index()).toBeVisible();
  await choose('known_fee');
  for (const [width, height] of [[390, 844], [1440, 900], [3840, 2160]]) {
    await page.setViewportSize({ width, height });
    await theme('dark-dull');
    await report().scrollIntoViewIfNeeded();
    await shot(`research-${width}-dpr2-graphite`, { dpr: 2 });
    await theme('light-dull');
    await shot(`research-${width}-dpr2-paper`, { dpr: 2 });
  }
  await retireContext(dpr);
  contexts.delete(dpr);
  page = priorPage;
  context = priorContext;
  // Drawer remains the actual Market workflow inspector, not a fabricated Research panel.
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Market', exact: true }).click();
  const inspector = page.getByRole('button', { name: 'Workflow inspector', exact: true });
  if (await inspector.count()) {
    await inspector.click();
    await expect(page.getByRole('tablist', { name: 'Research pane', exact: true })).toBeVisible();
    await page.getByRole('tablist', { name: 'Research pane', exact: true }).getByRole('tab', { name: 'Research', exact: true }).click();
    await expect(index()).toBeVisible();
    await choose('known_fee');
    await shot('research-workflow-drawer', { note: 'Real chart-adjacent workflow drawer.' });
  } else {
    throw new Error('Expected public Workflow inspector control for drawer observation');
  }
  // A separate short real-UI walkthrough records failed evidence and both explicit comparisons.
  const videoDir = join(output, 'private-video');
  await mkdir(videoDir, { mode: 0o700 });
  const videoContext = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1,
    locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block', reducedMotion: 'reduce',
    recordVideo: { dir: videoDir, size: { width: 1280, height: 800 } } });
  contexts.add(videoContext);
  await attach(videoContext);
  context = videoContext;
  page = await videoContext.newPage();
  const walkthrough = page.video();
  await page.goto(`${base.origin}/?source=${encodeURIComponent(demo.id)}`);
  await page.getByRole('navigation', { name: 'Task navigation', exact: true }).getByRole('button', { name: 'Research', exact: true }).click();
  await expect(index()).toBeVisible();
  await choose('rejected_scan');
  await trial('known_fee', matchingBase, 'A', 'walkthrough-known-fee');
  await trial('unknown_fee', matchingBase, 'B', 'walkthrough-unknown-fee');
  await trial('known_fee', matchingFeeStress, 'A', 'walkthrough-known-stress');
  await trial('stress', matchingFeeStress, 'B', 'walkthrough-explicit-stress');
  const clearBefore = await currentResearch();
  const clearOwner = await owner();
  const { trial_offset: clearOffset, trial_limit: clearLimit, trial_total: clearTotal } = clearBefore.report.presentation;
  const nativeRowRange = `Native rows ${clearTotal === 0 ? 0 : clearOffset + 1}–${Math.min(clearOffset + clearBefore.report.trials.length, clearTotal)} of ${clearTotal}`;
  const rowRange = report().locator('.research-trial-toolbar > span');
  await expect(rowRange).toHaveText(nativeRowRange);
  const inspectedText = await report().locator('.research-trial-card').allTextContents();
  const clearRequestStart = manifest.requests.length;
  const clearButton = page.getByRole('region', { name: 'Native trial comparison', exact: true })
    .getByRole('button', { name: 'Clear comparison', exact: true });
  await expect(clearButton).not.toHaveAttribute('aria-disabled', 'true');
  await clearButton.focus();
  await expect(clearButton).toBeFocused();
  await clearButton.press('Space');
  await expect(clearButton).toHaveAttribute('aria-disabled', 'true');
  await expect(clearButton).toBeFocused();
  await expect(page.getByRole('region', { name: 'Native trial comparison', exact: true }))
    .toContainText('A · empty / B · empty — pin two native trials below to compare.');
  await expect(report()).toContainText(clearBefore.report.report_hash);
  await expect(rowRange).toHaveText(nativeRowRange);
  assert.deepEqual(await report().locator('.research-trial-card').allTextContents(), inspectedText);
  assert.deepEqual(await owner(), clearOwner, 'Local clear changed native session/frontier');
  const clearAfter = await currentResearch();
  assert.equal(clearAfter.attempt.attempt_id, clearBefore.attempt.attempt_id, 'Local clear changed selected native attempt');
  assert.equal(clearAfter.report.report_hash, clearBefore.report.report_hash, 'Local clear changed report hash');
  assert.equal(clearAfter.report.presentation.trial_offset, clearOffset, 'Local clear changed native trial offset');
  assert.equal(clearAfter.report.presentation.trial_limit, clearLimit, 'Local clear changed native trial limit');
  assert.deepEqual(clearAfter.report, clearBefore.report, 'Local clear changed native immutable report/page');
  const clearRequests = manifest.requests.slice(clearRequestStart);
  assert(clearRequests.every(request => ['GET', 'HEAD', 'OPTIONS'].includes(request.method)
    || request.method === 'POST' && readOnlyPosts.has(new URL(request.url).pathname.replace(/^\/api\/v1\//, ''))),
  'Clear comparison issued an operational/financial write');
  contextPins.delete(context);
  await shot('comparison-cleared-keyboard', { before: clearBefore.report.presentation, after: clearAfter.report.presentation,
    attemptId: clearAfter.attempt.attempt_id, reportHash: clearAfter.report.report_hash, nativeRowRange, clearRequests,
    note: 'Focused real Clear comparison button, Space activation, retained focus, both local pins empty; native report/page/owner unchanged.' });
  await retireContext(videoContext);
  contexts.delete(videoContext);
  const videoPath = await walkthrough.path();
  await chmod(videoPath, 0o600);
  const videoBytes = await readFile(videoPath);
  manifest.video = { file: relative(output, videoPath), sha256: hash(videoBytes), bytes: videoBytes.length,
    note: 'Short real Chromium UI walkthrough, no app-state or response injection.' };
  context = priorContext;
  page = priorPage;
} catch (error) {
  issue('journey', error);
  if (page && !page.isClosed()) {
    try {
      const png = await page.screenshot({ path: join(output, 'FAILURE.png'), fullPage: false });
      await chmod(join(output, 'FAILURE.png'), 0o600);
      manifest.failureScreenshot = { sha256: hash(png), visibleText: await page.locator('body').innerText() };
    } catch (captureError) { issue('failure-screenshot', captureError); }
  }
} finally {
  for (const active of contexts) {
    try { await retireContext(active); } catch (error) { issue('context-close', error); }
  }
  manifest.sessionCreates = [...creates.values()].map(({ finish, ...entry }) => entry);
  for (const entry of manifest.sessionCreates) {
    if (entry.state !== 'decoded') issue('undecoded-session-create', `request ${entry.id}: ${entry.state}`);
  }
  try {
    const client = await httpRequest.newContext();
    const result = await client.get(`${base.origin}/api/v1/sessions`, { maxRedirects: 0 });
    assert(result.ok(), `Session retirement readback HTTP ${result.status()}`);
    const body = await result.json();
    const current = new Set(body.sessions.map(item => item.id));
    for (const id of owned) {
      const retired = !current.has(id);
      manifest.retired.push({ owner: id, registryAbsent: retired });
      assert(retired, `Owned session ${id} still exists after browser retirement`);
    }
    await client.dispose();
  } catch (error) { issue('retirement', error); }
  try { await browser?.close(); } catch (error) { issue('browser-close', error); }
  const forbidden = manifest.requests.filter(request => {
    if (['GET', 'HEAD', 'OPTIONS'].includes(request.method)) return false;
    const endpoint = new URL(request.url).pathname.replace(/^\/api\/v1\//, '');
    if (request.method === 'POST' && readOnlyPosts.has(endpoint)) return false;
    if (request.method === 'POST' && endpoint === 'sessions' && request.payload?.mode === 'demo') return false;
    if (request.method === 'DELETE' && endpoint.startsWith('sessions/')
      && owned.has(decodeURIComponent(endpoint.slice('sessions/'.length)))) return false;
    return true;
  });
  manifest.writeAudit = { forbidden, nativeOwnersCreated: owned.size,
    note: 'Only native demo session creation/retirement permitted; journal, paper, replay, research execution and all other writes forbidden.' };
  if (forbidden.length) issue('financial-write-audit', `${forbidden.length} forbidden browser requests observed`);
  manifest.status = manifest.failures.length ? 'failed' : 'collected';
  manifest.finished = new Date().toISOString();
  manifest.researchReceipts = receipts.filter(item => item.path === '/api/v1/research/query');
  await persist();
}
console.log(JSON.stringify({ status: manifest.status, privateManifest: join(output, 'manifest.json'), captures: manifest.captures.length }));
process.exitCode = manifest.status === 'collected' ? 0 : 1;
