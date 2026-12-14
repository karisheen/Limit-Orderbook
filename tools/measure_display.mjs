// Offline production-UI characterization; never a provider launcher or load test.
// UV_PROJECT_ENVIRONMENT="$PWD/.venv" node tools/measure_display.mjs --output /absolute/new-private-dir [--baseline]
import { spawn, execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { createServer } from 'node:net';
import { createRequire } from 'node:module';
import { mkdir, realpath, rm, writeFile } from 'node:fs/promises';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { performance } from 'node:perf_hooks';

const ROOT = fileURLToPath(new URL('../', import.meta.url));
const BTC = 'kraken:spot-v2:spot:BTC/USD';
const ETH = 'kraken:spot-v2:spot:ETH/USD';
const HYPE = 'hyperliquid:info:perpetual:HYPE';
const HYPE_SPOT = 'hyperliquid:info:spot:@107';
const WAIT_MS = 12000;
const exec = promisify(execFile);
const pause = ms => new Promise(resolvePause => setTimeout(resolvePause, ms));
class MeasurementError extends Error {}
function requireThat(condition, message) {
  if (!condition) throw new MeasurementError(message);
}
function inside(parent, child) {
  const path = relative(parent, child);
  return path === '' || path !== '..' && !path.startsWith(`..${sep}`) && !isAbsolute(path);
}
function argumentsForRun() {
  let output, baseline = false;
  const args = process.argv.slice(2);
  for (let index = 0; index < args.length; index++) {
    if (args[index] === '--output' && output === undefined) output = args[++index];
    else if (args[index] === '--baseline' && !baseline) baseline = true;
    else throw new MeasurementError('Only --output /absolute/new-private-dir and optional --baseline are accepted');
  }
  requireThat(typeof output === 'string' && isAbsolute(output), '--output must be an absolute, new directory outside the checkout');
  requireThat(process.platform === 'darwin' || process.platform === 'linux', 'Process measurement supports Darwin and Linux only');
  return { output, baseline };
}
async function reservePort() {
  const server = createServer();
  await new Promise((resolvePort, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolvePort);
  });
  const address = server.address();
  await new Promise((resolveClose, reject) => server.close(error => error ? reject(error) : resolveClose()));
  requireThat(address && typeof address !== 'string', 'Could not reserve a numeric-loopback port');
  return address.port;
}
function isolatedEnvironment(home, tmp) {
  // Do not forward credentials, proxy settings, Python hooks or application state.
  return { PATH: '/usr/bin:/bin:/usr/sbin:/sbin', HOME: home, TMPDIR: tmp, TMP: tmp, TEMP: tmp,
    LANG: 'C', LC_ALL: 'C', PYTHONNOUSERSITE: '1', PYTHONDONTWRITEBYTECODE: '1' };
}
function startBackend(python, args, env) {
  const child = spawn(python, args, { cwd: ROOT, env, stdio: 'ignore' });
  const state = { child, exited: false, code: null, signal: null, spawnFailed: false };
  state.join = new Promise(resolveExit => {
    child.once('error', () => { state.spawnFailed = true; });
    child.once('close', (code, signal) => {
      Object.assign(state, { exited: true, code, signal });
      resolveExit();
    });
  });
  return state;
}
async function stopBackend(state) {
  if (!state) return { started: false };
  const alreadyExited = state.exited;
  let forced = false;
  if (!alreadyExited) state.child.kill('SIGTERM');
  const timer = setTimeout(() => { forced = true; state.child.kill('SIGKILL'); }, 5000);
  try { await state.join; } finally { clearTimeout(timer); }
  requireThat(!state.spawnFailed, 'Backend could not be spawned from the provisioned Python environment');
  requireThat(!forced, 'Backend needed SIGKILL; graceful cleanup failed');
  requireThat(!alreadyExited, 'Backend exited before requested cleanup');
  requireThat(state.code === 0 || state.signal === 'SIGTERM', 'Backend exited unsuccessfully during cleanup');
  return { started: true, joined: true, graceful: true };
}
function numericFields(object) {
  return Object.fromEntries(Object.entries(object ?? {}).filter(([, value]) => typeof value === 'number' && Number.isFinite(value)));
}
function difference(before, after) {
  return Object.fromEntries(Object.entries(after).map(([key, value]) => [key, value - (before[key] ?? 0)]));
}
function cpuSeconds(text) {
  const match = /^(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)$/.exec(text);
  requireThat(match, 'Unsupported ps CPU time format');
  return Number(match[1] ?? 0) * 86400 + Number(match[2] ?? 0) * 3600 + Number(match[3]) * 60 + Number(match[4]);
}
function nativeKeys(frame) {
  return (frame.telemetry?.ingestion ?? []).filter(row => BigInt(row.reference_count) > 0n)
    .map(row => JSON.stringify(row.key)).sort();
}
function resources(frame) {
  const ingestion = (frame.telemetry?.ingestion ?? []).filter(row => BigInt(row.reference_count) > 0n);
  return {
    budget: frame.budget ? { state: frame.budget.state, ...numericFields(frame.budget), blocked_venues: Object.keys(frame.budget.blocked).length } : null,
    monitor: frame.monitor ? { ...numericFields(frame.monitor), rows: frame.monitor.rows.length,
      current_rows: frame.monitor.rows.filter(row => row.state === 'current').length } : null,
    native: { subscriptions: ingestion.length, book_subscriptions: ingestion.filter(row => row.key.channel === 'book').length,
      trade_subscriptions: ingestion.filter(row => row.key.channel === 'trades').length,
      references: ingestion.reduce((count, row) => count + Number(row.reference_count), 0) },
  };
}
function evidence(frame, sourceMode = 'ws_delta') {
  const id = frame.selection.instrument_id;
  const row = frame.market_readiness?.find(item => item.instrument_id === id && item.role === 'primary');
  const book = row?.book.eligible === true && row.book.state === 'current' && frame.selection.metadata_status === 'verified'
    && frame.book?.instrument_id === id && frame.book.quality.integrity === 'valid'
    && frame.book.quality.source_mode === sourceMode && frame.book.bids.length > 0 && frame.book.asks.length > 0;
  const tradeStreams = (frame.telemetry?.ingestion ?? []).filter(item =>
    item.key.instrument_id === id && item.key.channel === 'trades' && BigInt(item.reference_count) > 0n);
  const trades = row?.trades.eligible === true && row.trades.state === 'current' && frame.analytics?.instrument_id === id
    && frame.analytics.tape.some(item => item.trade.is_subscription_history === false
      && tradeStreams.some(stream => stream.stream_id === item.stream_id));
  return { book, trades };
}

function nativeOwnership(frame) {
  return JSON.stringify({ session: frame.session_id, generation: frame.generation, primary: frame.selection.instrument_id,
    comparisons: frame.selection.comparison_ids ?? [], contexts: frame.selection.context_ids ?? [],
    keys: nativeKeys(frame), references: (frame.telemetry?.ingestion ?? [])
      .reduce((total, row) => total + Number(row.reference_count), 0) });
}
function requirePrimaryOnly(frame, id) {
  const active = (frame.telemetry?.ingestion ?? []).filter(row => BigInt(row.reference_count) > 0n);
  requireThat(frame.selection.instrument_id === id && active.length === 2
    && active.every(row => row.key.instrument_id === id && BigInt(row.reference_count) === 1n)
    && active.some(row => row.key.channel === 'book') && active.some(row => row.key.channel === 'trades')
    && !frame.selection.comparison_ids?.length && !frame.selection.context_ids?.length,
  'Expected only the exact primary native book and individual-trade owner');
}

// DOM context is observed independently of presentation-frame receipt. Keep only
// one previous open-interest observation, never a history or values in the summary.
// Mark and oracle must remain present; their prices need not move on every update.
async function observeQuoteContext(page, scope, previous = null) {
  const handle = await page.waitForFunction(({ scope, previous }) => {
    const visible = node => !!node && node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden';
    const directory = document.querySelector('.live-directory');
    const generation = directory?.getAttribute('data-generation');
    if (directory?.getAttribute('data-session-id') !== scope.session
      || generation !== scope.generation) return false;
    const row = directory.querySelector(`tr[data-market-row="${scope.id}"]`);
    const inspection = directory.querySelector(`[data-market-inspection="${scope.id}"]`);
    const mark = inspection?.querySelector('[data-field="mark"]');
    const oracle = inspection?.querySelector('[data-field="oracle"]');
    const openInterest = inspection?.querySelector('[data-field="open_interest"]');
    const mid = row?.querySelector('[data-field="mid"] strong');
    const epoch = row?.getAttribute('data-quote-epoch');
    if (!visible(row) || row.getAttribute('data-quote-state') !== 'current' || !epoch
      || ![mid, mark, oracle, openInterest].every(node => visible(node) && /^\d+(?:\.\d+)?$/.test(node.textContent.trim()))) return false;
    const values = { open_interest: openInterest.textContent.trim() };
    if (previous && (generation !== previous.generation || epoch !== previous.epoch
      || values.open_interest === previous.values.open_interest)) return false;
    return { generation, epoch, values };
  }, { scope, previous }, { timeout: WAIT_MS, polling: 'raf' });
  const observed = performance.now();
  try { return { observed, ...await handle.jsonValue() }; }
  finally { await handle.dispose(); }
}

// This document-start observer owns only a closure and reports two small identity
// receipts. It never inserts controls, patches app state or keeps market values.
function observeStartupTouch(primary) {
  const deadline = performance.now() + 12000;
  const visible = node => !!node && node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden';
  const sample = () => {
    const header = document.querySelector('[data-primary-instrument]');
    const session = header?.getAttribute('data-session-id'), generation = header?.getAttribute('data-generation');
    const ready = visible(header) && header.getAttribute('data-primary-instrument') === primary && session && generation
      && ['bid', 'ask'].every(side => {
        const node = header.querySelector(`.hero-touch [data-side="${side}"] strong`);
        return visible(node) && /^\d+(?:\.\d+)?$/.test(node.textContent.trim());
      });
    if (ready) {
      void window.__displayMeasurementTouch({ session, generation, phase: 'visible' });
      requestAnimationFrame(() => requestAnimationFrame(() => {
        void window.__displayMeasurementTouch({ session, generation, phase: 'two-raf' });
      }));
    } else if (performance.now() < deadline) requestAnimationFrame(sample);
  };
  requestAnimationFrame(sample);
}

// Read actual rendered labels only. No app store, DOM, preferences or network state is changed.
async function observeDOM(page, scope) {
  await page.waitForFunction(scope => {
    const visible = node => !!node && node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden';
    const header = [...document.querySelectorAll('[data-primary-instrument]')].find(node =>
      node.getAttribute('data-primary-instrument') === scope.id && node.getAttribute('data-session-id') === scope.session
      && node.getAttribute('data-generation') === scope.generation);
    if (!visible(header)) return false;
    const lane = [...document.querySelectorAll('[data-readiness-instrument-id]')]
      .find(node => node.getAttribute('data-readiness-instrument-id') === scope.id && visible(node));
    return ['book', 'trades'].every(channel => visible(lane?.querySelector(`[data-readiness-channel="${channel}"][data-eligible="true"]`)));
  }, scope, { timeout: WAIT_MS, polling: 'raf' });
  const observed = performance.now();
  await page.evaluate(() => new Promise(resolvePaint => requestAnimationFrame(() => requestAnimationFrame(() => resolvePaint()))));
  return { observed, twoFrames: performance.now() };
}
async function rafInterval(page, duration) {
  return page.evaluate(duration => new Promise(resolveInterval => {
    let previous, start, gaps = 0, total = 0, maximum = 0, over33 = 0, over50 = 0;
    const sample = timestamp => {
      start ??= timestamp;
      if (previous !== undefined) {
        const gap = timestamp - previous;
        gaps++; total += gap; maximum = Math.max(maximum, gap);
        if (gap > 33.4) over33++;
        if (gap > 50) over50++;
      }
      previous = timestamp;
      if (timestamp - start >= duration) resolveInterval({ duration_ms: timestamp - start, gaps,
        mean_gap_ms: gaps ? total / gaps : null, max_gap_ms: maximum, gaps_over_33_4ms: over33, gaps_over_50ms: over50 });
      else requestAnimationFrame(sample);
    };
    requestAnimationFrame(sample);
  }), duration);
}

async function run() {
  const options = argumentsForRun();
  const root = await realpath(ROOT);
  requireThat(await realpath(process.cwd()) === root, 'Run from the checkout containing this script and its provisioned production assets');
  const requested = resolve(options.output);
  const output = join(await realpath(dirname(requested)), basename(requested));
  requireThat(!inside(root, output), 'Output must be outside the checkout, including through symlinks');
  process.umask(0o077);
  await mkdir(output, { mode: 0o700 }); // Exclusive: an existing file, directory or symlink is refused.
  const scratch = join(output, 'private-runtime');
  const summary = { schema: 'display-measurement.v1', profile: options.baseline ? 'PR10 authored baseline' : 'IV.6 authored display',
    evidence: 'SYNTHETIC / AUTHORED ONLY; not provider or live-market evidence',
    environment: { platform: process.platform, architecture: process.arch, node: process.version, viewport: { width: 1440, height: 900 } },
    controls: { serial_documents: 1, mode: 'live', numeric_loopback_only: true, headless: true, fresh_context: true,
      service_workers: 'blocked', http_cache: 'disabled by request routing', websocket_guard: 'pass-through exact-origin route',
      credentials_forwarded: false, provider_requests: false, storage_injection: false,
      raw_payload_retention: false, idle_requested_ms: 3500, stress_requested_ms: options.baseline ? null : 1000 },
    observations: [
      'All timing is monotonic driver observation, not exchange-to-screen latency or proof of physical paint.',
      'Launch starts at backend spawn after Chromium setup; startup includes health/source safety checks. DOM times include observer delivery overhead.',
      'The same route guards, document-start touch observer and CDP collection apply to baseline and candidate; no app state is patched.',
      'DOM readiness and two animation-frame opportunities are separate from independent WebSocket native evidence.',
      'Discovery input timing includes sequential HYPE keystrokes; visible result identity is matched to verified catalog metadata.',
      'Quote touch and derivative context use their own lane ages. Frame receipts, rendered context changes and native book/prints have independent observation clocks.',
      'HTTP bytes are CDP encodedDataLength; WebSocket bytes are decoded payload bytes, not network wire bytes.',
      'CPU is sampled process CPU; RSS is a point-in-time gauge. CDP script/task/layout times are cumulative renderer metrics.',
      'No shared-owner warm switch is claimed. Revisits reacquire native ownership; quote monitoring is not native-depth warmth.',
      'Reconnect timing is not exercised here; it belongs to the separate controller tests, without production fault routes.',
    ], measurements: {}, cleanup: {}, errors: [] };
  let stage = 'private runtime setup', backend, browser, context, page, cdp, browserCDP;
  let origin, launchedAt, latest, probe, backendReady = false, syntheticValidated = false, interrupted = false;
  let closingForInterrupt, deadline, startupTouch, quoteProbe, ownershipGuard;
  const counters = { api_requests: 0, http_encoded_bytes: 0, websocket_frames: 0, websocket_decoded_payload_bytes: 0,
    websocket_sent_frames: 0, websocket_sent_decoded_payload_bytes: 0 };
  const apiCounts = {}, driverCounts = {}, violations = new Set();
  const recordFailure = (where, error) => summary.errors.push({ stage: where,
    message: error instanceof MeasurementError ? error.message : `Operation failed (${error?.name ?? 'Error'}); no response or application payload retained` });
  const stopForInterrupt = () => {
    interrupted = true;
    closingForInterrupt ??= context?.close().catch(() => {});
  };
  process.on('SIGINT', stopForInterrupt);
  process.on('SIGTERM', stopForInterrupt);
  function healthy() {
    requireThat(!interrupted, 'Measurement interrupted or exceeded its 60-second bounded deadline');
    requireThat(!backend?.spawnFailed && !backend?.exited, 'Authored backend exited before measurement completed');
    requireThat(violations.size === 0, [...violations].join('; '));
  }
  async function until(predicate, label, timeout = WAIT_MS) {
    const end = performance.now() + timeout;
    while (performance.now() < end) {
      healthy();
      if (predicate()) return;
      await pause(25);
    }
    throw new MeasurementError(`Timed out: ${label}`);
  }
  async function api(path, method = 'GET', body, timeout = 2000) {
    requireThat(origin && path.startsWith('/') && !path.startsWith('//'), 'Invalid private service request');
    const sessionPath = /^\/api\/v1\/sessions\/[a-f0-9]{1,64}$/.test(path);
    const allowed = method === 'GET' && ['/health/live', '/api/v1/sources', '/api/v1/instruments?source_id=live', '/api/v1/sessions',
      ...(options.baseline ? ['/__pr10/status'] : [])].includes(path)
      || method === 'POST' && path === '/api/v1/display/watch' && !options.baseline && syntheticValidated
      || method === 'DELETE' && sessionPath && syntheticValidated;
    requireThat(allowed, 'Driver attempted a non-measurement API operation');
    const category = sessionPath ? '/api/v1/sessions/:owner' : path.split('?')[0];
    const key = `${method} ${category}`;
    driverCounts[key] = (driverCounts[key] ?? 0) + 1;
    const response = await fetch(origin + path, { method, redirect: 'error', signal: AbortSignal.timeout(timeout),
      headers: { Origin: origin, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}) });
    requireThat(response.ok, `Private ${category} returned HTTP ${response.status}`);
    return response.json();
  }
  function validateSource(source) {
    requireThat(source?.id === 'live' && source.mode === 'live' && source.synthetic === true && source.recording === false,
      'Refusing a source that is not positively identified as synthetic, live-mode and non-recording');
    if (!options.baseline) requireThat(source.display_only === true && source.display_primary === BTC,
      'Display source does not advertise the authored exact-primary display contract');
  }
  function receiveFrame(event) {
    counters.websocket_frames++;
    const payload = event.response.payloadData;
    counters.websocket_decoded_payload_bytes += event.response.opcode === 2 ? Buffer.byteLength(payload, 'base64') : Buffer.byteLength(payload);
    if (event.response.opcode !== 1) return;
    if (payload.length > 2_000_000) { violations.add('Oversized presentation frame'); return; }
    try {
      const frame = JSON.parse(payload);
      requireThat(frame.type === 'frame' && frame.version === '1', 'Unsupported presentation stream message');
      validateSource(frame.source);
      requireThat(typeof frame.session_id === 'string' && /^[a-f0-9]{1,64}$/.test(frame.session_id)
        && typeof frame.generation === 'string' && /^\d+$/.test(frame.generation), 'Invalid presentation ownership envelope');
      requireThat(!latest || latest.session_id === frame.session_id, 'Document unexpectedly changed its display owner');
      if (latest && BigInt(frame.generation) < BigInt(latest.generation)) return;
      latest = frame;
      if (ownershipGuard) requireThat(nativeOwnership(frame) === ownershipGuard,
        'Passive discovery or quote monitoring changed native primary or analytical ownership');
      if (quoteProbe && frame.session_id === quoteProbe.session && frame.generation === quoteProbe.generation) {
        const row = frame.monitor?.rows.find(item => item.instrument_id === quoteProbe.id
          && item.metadata_version === quoteProbe.metadataVersion);
        const fresh = lane => lane && BigInt(lane.age_ns) >= 0n && BigInt(lane.age_ns) < BigInt(frame.monitor.stale_ns);
        const now = performance.now();
        const touch = row?.state === 'current' && fresh(row.touch) && row.touch.channel === 'bbo'
          && typeof row.touch.mid === 'string';
        const reference = fresh(row?.context) && row.context.channel === 'activeAssetCtx'
          && typeof row.context.mark === 'string' && typeof row.context.oracle === 'string'
          && typeof row.context.open_interest === 'string';
        if (touch) quoteProbe.touchAt ??= now;
        if (reference) {
          quoteProbe.contextAt ??= now;
          if (!quoteProbe.firstContext) quoteProbe.firstContext = { epoch: row.epoch,
            received: row.context.received_wall_ns, open_interest: row.context.open_interest };
          else if (row.epoch === quoteProbe.firstContext.epoch
            && row.context.received_wall_ns !== quoteProbe.firstContext.received
            && row.context.open_interest !== quoteProbe.firstContext.open_interest) {
            quoteProbe.contextChangedAt ??= now;
          }
        }
        if (touch && reference) quoteProbe.jointAt ??= now;
      }
      if (!probe || frame.selection.instrument_id !== probe.id || probe.previousGeneration === frame.generation) return;
      probe.session ??= frame.session_id;
      probe.generation ??= frame.generation;
      if (probe.session !== frame.session_id || probe.generation !== frame.generation) return;
      const now = performance.now(), native = evidence(frame, probe.sourceMode);
      if (native.book) probe.bookAt ??= now;
      if (native.trades) probe.tradesAt ??= now;
      if (native.book && native.trades) probe.jointAt ??= now;
    } catch (error) {
      violations.add(error instanceof MeasurementError ? error.message : 'Malformed presentation stream evidence');
    }
  }
  function newProbe(id, previousGeneration = null, sourceMode = 'ws_delta') {
    probe = { id, previousGeneration, sourceMode, started: performance.now(), session: latest?.session_id ?? null,
      generation: null, bookAt: null, tradesAt: null, jointAt: null };
    return probe;
  }
  async function qualify(active) {
    await until(() => active.jointAt !== null, 'matching new-generation verified two-sided book and non-history trade evidence');
    const dom = await observeDOM(page, { id: active.id, session: active.session, generation: active.generation });
    healthy();
    requireThat(latest.session_id === active.session && latest.generation === active.generation
      && latest.selection.instrument_id === active.id && evidence(latest, active.sourceMode).book && evidence(latest, active.sourceMode).trades,
    'Native ownership or independent eligibility changed before DOM readiness completed');
    return { frame_book_ms: active.bookAt - active.started, frame_individual_trades_ms: active.tradesAt - active.started,
      frame_joint_ms: active.jointAt - active.started, dom_ready_ms: dom.observed - active.started,
      dom_ready_plus_two_raf_ms: dom.twoFrames - active.started };
  }
  async function processSample() {
    const { processInfo } = await browserCDP.send('SystemInfo.getProcessInfo');
    const ids = [...new Set([backend.child.pid, ...processInfo.map(item => item.id)])];
    requireThat(ids.every(id => Number.isSafeInteger(id) && id > 0), 'CDP returned invalid process identifiers');
    const { stdout } = await exec('/bin/ps', ['-p', ids.join(','), '-o', 'pid=', '-o', 'time=', '-o', 'rss='], {
      timeout: 2000, maxBuffer: 65536, env: { PATH: '/usr/bin:/bin', LANG: 'C', LC_ALL: 'C' },
    });
    const rows = new Map(stdout.trim().split('\n').filter(Boolean).map(line => {
      const fields = line.trim().split(/\s+/);
      requireThat(fields.length === 3 && /^\d+$/.test(fields[0]) && /^\d+$/.test(fields[2]), 'Unexpected ps sample');
      return [Number(fields[0]), { cpu_seconds: cpuSeconds(fields[1]), rss_bytes: Number(fields[2]) * 1024 }];
    }));
    requireThat(rows.has(backend.child.pid), 'Backend disappeared from the process sample');
    return { rows, backend: rows.get(backend.child.pid), browserIds: ids.filter(id => id !== backend.child.pid) };
  }
  async function snapshot() {
    healthy();
    const processes = await processSample();
    const metrics = Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics
      .filter(item => ['ScriptDuration', 'TaskDuration', 'LayoutDuration', 'JSHeapUsedSize'].includes(item.name)).map(item => [item.name, item.value]));
    requireThat(Object.keys(metrics).length === 4, 'Required renderer performance metrics are unavailable');
    let controlled = null;
    if (options.baseline) {
      const status = await api('/__pr10/status');
      requireThat(status.schema === 'pr10-controlled.v1', 'Baseline status instrumentation is unavailable; use PR10 revision b1c4b9c9');
      controlled = { counters: numericFields(status.counters), physical_key_count: status.physical_key_count,
        socket_count: status.socket_count, session_count: status.session_count, resources: numericFields(status.resources) };
    }
    return { at: performance.now(), processes, metrics, counters: { ...counters }, apiCounts: { ...apiCounts },
      resources: resources(latest), controlled };
  }
  async function interval(duration) {
    const before = await snapshot();
    const raf = await rafInterval(page, duration);
    const after = await snapshot();
    const elapsed = (after.at - before.at) / 1000;
    const backendCPU = after.processes.backend.cpu_seconds - before.processes.backend.cpu_seconds;
    const browserPids = after.processes.browserIds.filter(id => after.processes.rows.has(id));
    const common = browserPids.filter(id => before.processes.rows.has(id));
    const browserCPU = common.reduce((total, id) => total + after.processes.rows.get(id).cpu_seconds - before.processes.rows.get(id).cpu_seconds, 0);
    const rendererTimes = names => Object.fromEntries(names.map(name => [name, after.metrics[name] - before.metrics[name]]));
    return { elapsed_ms: elapsed * 1000, raf, browser_traffic_delta: difference(before.counters, after.counters),
      browser_api_request_delta: difference(before.apiCounts, after.apiCounts),
      backend: { cpu_seconds_delta: backendCPU, one_core_percent: 100 * backendCPU / elapsed,
        rss_before_bytes: before.processes.backend.rss_bytes, rss_after_bytes: after.processes.backend.rss_bytes,
        rss_delta_bytes: after.processes.backend.rss_bytes - before.processes.backend.rss_bytes },
      chromium: { cpu_seconds_delta_surviving_processes: browserCPU, sampled_processes_before: before.processes.browserIds.length,
        sampled_processes_after: browserPids.length, common_processes: common.length,
        rss_after_bytes: browserPids.reduce((total, id) => total + after.processes.rows.get(id).rss_bytes, 0),
        performance_seconds_delta: rendererTimes(['ScriptDuration', 'TaskDuration', 'LayoutDuration']),
        js_heap_before_bytes: before.metrics.JSHeapUsedSize, js_heap_after_bytes: after.metrics.JSHeapUsedSize,
        js_heap_delta_bytes: after.metrics.JSHeapUsedSize - before.metrics.JSHeapUsedSize },
      resources_before: before.resources, resources_after: after.resources,
      transport_counter_delta: before.resources.budget && after.resources.budget ? Object.fromEntries(
        ['attempts', 'http_requests', 'payload_bytes', 'subscriptions'].map(key => [key, after.resources.budget[key] - before.resources.budget[key]])) : null,
      quote_counter_delta: before.resources.monitor && after.resources.monitor ? Object.fromEntries(
        ['attempts', 'messages', 'payload_bytes'].map(key => [key, after.resources.monitor[key] - before.resources.monitor[key]])) : null,
      baseline: before.controlled && after.controlled ? { before: before.controlled, after: after.controlled,
        counter_delta: difference(before.controlled.counters, after.controlled.counters) } : null };
  }
  async function directoryChoice(id) {
    await page.locator('#desk-markets-trigger').click();
    await page.getByRole('button', { name: 'Discover all', exact: true }).click();
    await page.getByLabel('Search instruments', { exact: true }).fill(id);
    const choice = page.locator(`button[data-instrument-id="${id}"]`);
    await choice.waitFor({ state: 'visible' });
    requireThat(await choice.isEnabled(), 'Exact discovered market is not selectable');
    return choice;
  }
  async function discoverHype(entry) {
    const openedAt = performance.now();
    if (entry === 'slash') await page.keyboard.press('/');
    else await page.getByRole('button', { name: 'Browse markets', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Market directory', exact: true });
    const input = dialog.getByLabel('Search instruments', { exact: true });
    await input.waitFor({ state: 'visible' });
    requireThat(await dialog.getByRole('button', { name: 'Discover all', exact: true }).getAttribute('aria-pressed') === 'true',
      'Discovery entry did not open the full catalog');
    await input.fill('');
    const inputAt = performance.now();
    await input.pressSequentially('HYPE', { delay: 35 });
    const typedAt = performance.now();
    const result = await page.waitForFunction(id => {
      const input = document.querySelector('.live-directory input[aria-label="Search instruments"]');
      const row = document.querySelector(`tr[data-market-row="${id}"]`);
      const button = row?.querySelector(`button[data-instrument-id="${id}"]`);
      const meta = row?.querySelector('.live-market-meta');
      return input?.value === 'HYPE' && !!button && !button.disabled && button.getClientRects().length > 0
        && getComputedStyle(button).visibility !== 'hidden' && row.textContent.includes('HYPE')
        && meta?.textContent.includes('Hyperliquid') && meta.textContent.includes('perpetual');
    }, HYPE, { timeout: WAIT_MS, polling: 'raf' });
    const visibleAt = performance.now();
    await result.dispose();
    await page.evaluate(() => new Promise(resolvePaint => requestAnimationFrame(() => requestAnimationFrame(resolvePaint))));
    const paintedAt = performance.now();
    healthy();
    return { entry, exact_instrument_id: HYPE, metadata_status: 'verified', typing_delay_ms: 35,
      open_to_search_input_ms: inputAt - openedAt, input_to_visible_result_ms: visibleAt - inputAt,
      final_keystroke_to_visible_result_ms: visibleAt - typedAt,
      input_to_result_plus_two_raf_ms: paintedAt - inputAt };
  }
  async function switchTo(id, choice, ownership, sourceMode = 'ws_delta') {
    requireThat(latest.selection.instrument_id !== id, 'Selection measurement must change exact primary');
    const active = newProbe(id, latest.generation, sourceMode); // Immediately before the real UI click, including actionability cost.
    await choice.click();
    return { ownership, ...await qualify(active) };
  }
  try {
    await mkdir(scratch, { mode: 0o700 });
    const home = join(scratch, 'home'), tmp = join(scratch, 'tmp');
    await mkdir(home, { mode: 0o700 });
    await mkdir(tmp, { mode: 0o700 });
    const env = isolatedEnvironment(home, tmp);
    const python = resolve(root, process.env.UV_PROJECT_ENVIRONMENT ?? '.venv', 'bin/python');
    const requireFrontend = createRequire(join(root, 'frontend/package.json'));
    const { chromium } = requireFrontend('@playwright/test');
    stage = 'locked Chromium launch before backend timing';
    browser = await chromium.launch({ headless: true, env, timeout: WAIT_MS,
      args: ['--disable-background-networking', '--disable-component-update', '--disable-sync', '--no-first-run', '--no-proxy-server',
        '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'] });
    summary.environment.chromium = browser.version();
    summary.environment.playwright = requireFrontend('@playwright/test/package.json').version;
    browserCDP = await browser.newBrowserCDPSession();
    const port = await reservePort();
    origin = `http://127.0.0.1:${port}`;
    context = await browser.newContext({ viewport: summary.environment.viewport, locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block' });
    context.setDefaultTimeout(WAIT_MS);
    context.setDefaultNavigationTimeout(WAIT_MS);
    await context.exposeBinding('__displayMeasurementTouch', ({ page: observedPage }, receipt) => {
      if (observedPage !== page || !receipt || !/^[a-f0-9]{1,64}$/.test(receipt.session)
        || !/^\d+$/.test(receipt.generation)) return;
      if (receipt.phase === 'visible' && !startupTouch) {
        startupTouch = { session: receipt.session, generation: receipt.generation, observed: performance.now(), twoFrames: null };
      } else if (receipt.phase === 'two-raf' && startupTouch?.session === receipt.session && startupTouch.generation === receipt.generation) {
        startupTouch.twoFrames ??= performance.now();
      }
    });
    await context.addInitScript(observeStartupTouch, BTC);
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      const method = request.method(), session = /^\/api\/v1\/sessions\/[a-f0-9]{1,64}$/.test(url.pathname);
      const allowedAPI = method === 'GET' && (/^\/api\/v1\/(?:sources|instruments|sessions|discovery)$/.test(url.pathname) || session)
        || method === 'DELETE' && session
        || method === 'POST' && /^\/api\/v1\/(?:sessions|subscriptions|comparisons|display\/watch|market-data|visualization(?:\/ack)?|candles|ladder|context|positioning|costs|proposal-risk)$/.test(url.pathname);
      if (url.origin !== origin || url.username || url.password || url.pathname.startsWith('/api/') && !allowedAPI
        || !url.pathname.startsWith('/api/') && (method !== 'GET' || url.pathname.startsWith('/__'))) {
        violations.add('Browser attempted a non-display, non-loopback or forbidden operation');
        await route.abort();
      } else await route.continue();
    });
    await context.routeWebSocket('**/*', socket => {
      const url = new URL(socket.url());
      if (url.protocol === 'ws:' && url.host === new URL(origin).host && !url.username && !url.password && url.pathname === '/api/v1/stream') socket.connectToServer();
      else { violations.add('Browser attempted a forbidden WebSocket'); socket.close(); }
    });
    page = await context.newPage();
    page.on('pageerror', () => violations.add('Production document raised an uncaught JavaScript error'));
    context.on('page', extra => { if (extra !== page) { violations.add('Unexpected additional document'); void extra.close(); } });
    page.on('request', request => {
      const url = new URL(request.url());
      if (url.pathname.startsWith('/api/')) {
        counters.api_requests++;
        const path = url.pathname.replace(/\/sessions\/[a-f0-9]{1,64}$/, '/sessions/:owner');
        // Only known routes are retained; a forbidden request cannot persist its URL.
        const key = /^\/api\/v1\/(?:sources|instruments|sessions(?::owner|\/:owner)?|discovery|subscriptions|comparisons|display\/watch|market-data|visualization(?:\/ack)?|candles|ladder|context|positioning|costs|proposal-risk)$/.test(path)
          ? `${request.method()} ${path}` : 'forbidden';
        apiCounts[key] = (apiCounts[key] ?? 0) + 1;
      }
    });
    cdp = await context.newCDPSession(page);
    await cdp.send('Performance.enable');
    await cdp.send('Network.enable');
    cdp.on('Network.loadingFinished', event => { counters.http_encoded_bytes += event.encodedDataLength; });
    cdp.on('Network.webSocketFrameReceived', receiveFrame);
    cdp.on('Network.webSocketFrameSent', event => {
      counters.websocket_sent_frames++;
      counters.websocket_sent_decoded_payload_bytes += event.response.opcode === 2
        ? Buffer.byteLength(event.response.payloadData, 'base64') : Buffer.byteLength(event.response.payloadData);
    });
    stage = 'authored backend startup and positive source validation';
    launchedAt = performance.now();
    deadline = setTimeout(stopForInterrupt, 60000);
    backend = startBackend(python, options.baseline
      ? ['-B', '-m', 'tools.pr10_controlled', '--state-dir', join(scratch, 'baseline-state'), '--port', String(port)]
      : ['-B', '-m', 'src.workstation.cli', 'display', '--authored', '--port', String(port)], env);
    const healthDeadline = performance.now() + WAIT_MS;
    while (!backendReady && performance.now() < healthDeadline) {
      healthy();
      try { backendReady = (await api('/health/live', 'GET', undefined, 500)).live === true; }
      catch (error) { if (error instanceof MeasurementError) throw error; }
      if (!backendReady) await pause(100);
    }
    requireThat(backendReady, 'Authored backend did not become live within 12 seconds');
    summary.measurements.backend_health_ms = performance.now() - launchedAt;
    const directory = await api('/api/v1/sources');
    const source = directory.sources?.find(item => item.id === 'live');
    validateSource(source);
    requireThat(source.status === 'ready', 'Synthetic live source is not ready');
    syntheticValidated = true;
    requireThat((await api('/api/v1/sessions')).sessions.length === 0, 'Private backend already has a display owner');
    stage = 'startup exact native evidence and visible touch';
    const startup = newProbe(BTC);
    startup.started = launchedAt;
    const navigationAt = performance.now();
    summary.measurements.launch_to_navigation_start_ms = navigationAt - launchedAt;
    await page.goto(`${origin}/?source=live`, { waitUntil: 'commit' });
    summary.measurements.navigation_commit_ms = performance.now() - navigationAt;
    await until(() => startup.generation !== null, 'first exact-primary synthetic presentation frame');
    // The touch observer starts before hydration, independent of first WS evidence.
    // Match its ownership receipt to the same admitted startup generation.
    const native = await qualify(startup);
    await until(() => startupTouch?.twoFrames !== null && startupTouch?.twoFrames !== undefined,
      'first visibly useful exact-selected native touch and two animation frames');
    requireThat(startupTouch.session === startup.session && startupTouch.generation === startup.generation,
      'Visible startup touch did not match the independently observed native owner generation');
    summary.measurements.startup = { launch_to_visible_native_touch_ms: startupTouch.observed - launchedAt,
      launch_to_touch_plus_two_raf_ms: startupTouch.twoFrames - launchedAt, navigation_to_visible_native_touch_ms: startupTouch.observed - navigationAt,
      launch_to_native: native, navigation_to_native_dom_plus_two_raf_ms: launchedAt + native.dom_ready_plus_two_raf_ms - navigationAt };
    const owners = (await api('/api/v1/sessions')).sessions;
    requireThat(owners.length === 1 && owners[0].id === latest.session_id, 'Expected exactly one document-owned display session');
    if (!options.baseline) await until(() => latest.monitor?.rows.length === 12 && latest.monitor.connections === 4,
      'authored startup with twelve quote watches and four quote readers');
    summary.measurements.startup_resources = resources(latest);
    stage = 'serial idle observation';
    summary.measurements.idle = await interval(3500);
    stage = 'four exact Kraken UI selections';
    summary.measurements.switches = [];
    for (const [index, id] of [ETH, BTC, ETH, BTC].entries()) {
      stage = `exact Kraken UI selection ${index + 1}`;
      healthy();
      const choice = options.baseline ? await directoryChoice(id) : page.locator(`button[data-quote-id="${id}"]`);
      summary.measurements.switches.push({ ordinal: index + 1, market: id === ETH ? 'Kraken ETH/USD spot' : 'Kraken BTC/USD spot',
        ...await switchTo(id, choice, index === 0 ? 'first_native_visit; quote warmth is independent' : 'native_revisit; fresh ownership, not shared-native warmth') });
    }
    if (!options.baseline) {
      stage = 'authored discovery catalog GET and JSON parse';
      const catalogAt = performance.now();
      const catalog = await api('/api/v1/instruments?source_id=live');
      const catalogParsedAt = performance.now();
      validateSource(catalog.sources?.find(item => item.id === 'live'));
      // Hyperliquid has a variable significant-digit rule, not a fixed tick.
      const eligible = catalog.instruments.filter(item => item.status === 'active' && item.metadata_status === 'verified'
        && (item.tick_size !== null || item.venue === 'hyperliquid' && item.api_family === 'info')
        && item.lot_size !== null && !['blocked', 'unsupported'].includes(item.data_access));
      const hype = eligible.find(item => item.instrument_id === HYPE);
      const hypeSpot = eligible.find(item => item.instrument_id === HYPE_SPOT);
      const activeCount = catalog.instruments.filter(item => item.status === 'active').length;
      requireThat(activeCount === 51 && eligible.length === 51 && hype && hypeSpot
        && hype.native_symbol === 'HYPE' && hype.market_type === 'perpetual'
        && hypeSpot.native_symbol === '@107' && hypeSpot.market_type === 'spot',
      'Authored catalog must supply 51 active verified identities including distinct HYPE perpetual and spot');
      summary.measurements.discovery = { catalog: { get_and_parse_ms: catalogParsedAt - catalogAt,
        instruments: catalog.instruments.length, active_instruments: activeCount, eligible_instruments: eligible.length },
        searches: [] };
      stage = 'previously unmonitored exact native selection';
      const watched = new Set(latest.monitor.rows.map(row => row.instrument_id));
      const unmonitored = eligible.find(item => item.venue === 'kraken' && !watched.has(item.instrument_id) && item.instrument_id !== latest.selection.instrument_id);
      requireThat(unmonitored, 'No eligible previously unmonitored Kraken market was available');
      summary.measurements.unmonitored_selection = await switchTo(unmonitored.instrument_id,
        await directoryChoice(unmonitored.instrument_id), 'first_native_visit; not previously quote-monitored');
      stage = 'passive exact HYPE discovery through slash and Browse markets';
      requirePrimaryOnly(latest, unmonitored.instrument_id);
      requireThat(latest.monitor.rows.length === 12 && !latest.monitor.rows.some(row => [HYPE, HYPE_SPOT].includes(row.instrument_id)),
        'HYPE discovery must begin outside the twelve starter quote watches');
      ownershipGuard = nativeOwnership(latest);
      summary.measurements.discovery.searches.push(await discoverHype('slash'));
      await page.keyboard.press('Escape');
      await page.getByRole('dialog', { name: 'Market directory', exact: true }).waitFor({ state: 'hidden' });
      summary.measurements.discovery.searches.push(await discoverHype('Browse markets'));
      const hypeRow = page.locator(`tr[data-market-row="${HYPE}"]`);
      await hypeRow.getByRole('button', { name: `Inspect ${HYPE}`, exact: true }).click();
      const inspection = page.getByRole('region', { name: `Exact market ${HYPE}`, exact: true });
      await inspection.waitFor({ state: 'visible' });
      requireThat(await inspection.locator('dt').filter({ hasText: /^Metadata version$/ }).evaluate(node =>
        node.nextElementSibling?.textContent) === `${hype.metadata_version} · verified`,
      'Visible exact HYPE result does not match verified catalog metadata');
      requireThat(latest.monitor.rows.length === 12 && nativeOwnership(latest) === ownershipGuard,
        'Passive discovery or inspection changed subscriptions');

      stage = 'explicit UI HYPE monitoring and independent quote context observations';
      const monitorBefore = resources(latest);
      const watchRequestsBefore = apiCounts['POST /api/v1/display/watch'] ?? 0;
      quoteProbe = { id: HYPE, metadataVersion: hype.metadata_version, session: latest.session_id,
        generation: latest.generation, started: performance.now(),
        touchAt: null, contextAt: null, jointAt: null, contextChangedAt: null, firstContext: null };
      const quoteScope = { id: HYPE, session: quoteProbe.session, generation: quoteProbe.generation };
      // Arm the rendered observer before the click, not after a frame qualifies.
      const firstDOMPending = observeQuoteContext(page, quoteScope);
      void firstDOMPending.catch(() => {}); // Context cleanup cancels it if the click fails.
      await hypeRow.getByRole('button', { name: `Monitor ${HYPE}`, exact: true }).click();
      const firstDOMContext = await firstDOMPending;
      const changedDOMContext = await observeQuoteContext(page, quoteScope, firstDOMContext);
      await until(() => quoteProbe.jointAt !== null && latest.monitor.rows.length === 13
        && latest.monitor.connections === 4, 'explicitly monitored HYPE current touch and independently fresh derivative context');
      await until(() => quoteProbe.contextChangedAt !== null, 'subsequent same-epoch HYPE open-interest context change with mark and oracle');
      healthy();
      requireThat(firstDOMContext.generation === quoteProbe.generation
        && firstDOMContext.epoch === String(quoteProbe.firstContext.epoch),
      'Rendered HYPE quote context did not match the independently observed owner generation and epoch');
      requireThat((apiCounts['POST /api/v1/display/watch'] ?? 0) - watchRequestsBefore === 1
        && await hypeRow.getByRole('button', { name: `Stop monitoring ${HYPE}`, exact: true }).getAttribute('aria-pressed') === 'true'
        && nativeOwnership(latest) === ownershipGuard,
      'Explicit monitoring must issue one quote mutation without acquiring native ownership');
      summary.measurements.discovery.monitoring = { exact_instrument_id: HYPE,
        same_epoch_context_change_field: 'open_interest', context_required_fields: ['mark', 'oracle', 'open_interest'],
        frame_current_touch_ms: quoteProbe.touchAt - quoteProbe.started,
        frame_current_context_ms: quoteProbe.contextAt - quoteProbe.started,
        frame_current_touch_and_context_ms: quoteProbe.jointAt - quoteProbe.started,
        frame_subsequent_context_change_ms: quoteProbe.contextChangedAt - quoteProbe.started,
        frame_context_change_after_first_ms: quoteProbe.contextChangedAt - quoteProbe.contextAt,
        dom_current_touch_and_context_ms: firstDOMContext.observed - quoteProbe.started,
        dom_subsequent_context_change_ms: changedDOMContext.observed - quoteProbe.started,
        dom_context_change_after_first_ms: changedDOMContext.observed - firstDOMContext.observed,
        resources_before: monitorBefore, resources_after: resources(latest), native_ownership_unchanged: true };
      quoteProbe = null;
      stage = 'exact discovered HYPE native primary book and print readiness';
      ownershipGuard = null;
      summary.measurements.discovery.native_selection = { exact_instrument_id: HYPE, source_mode: 'ws_snapshot',
        ...await switchTo(HYPE, hypeRow.getByRole('button', { name: `Open ${HYPE}`, exact: true }),
          'first_native_visit; explicitly quote-monitored, not native-depth warmth', 'ws_snapshot') };
      requirePrimaryOnly(latest, HYPE);
      ownershipGuard = nativeOwnership(latest);

      stage = 'explicit bounded 48-market quote stress';
      const selected = eligible.find(item => item.instrument_id === latest.selection.instrument_id);
      const candidates = [selected, hypeSpot, ...eligible.filter(item => item !== selected && item !== hypeSpot)].slice(0, 48);
      const ids = candidates.map(item => item.instrument_id);
      requireThat(ids.length === 48 && new Set(ids).size === 48 && new Set(candidates.map(item => item.venue)).size === 4,
        'Catalog cannot supply 48 unique eligible identities across the four authored venues');
      const keysBefore = nativeKeys(latest), nativeBefore = resources(latest).native;
      requireThat(nativeBefore.book_subscriptions === 1 && nativeBefore.trade_subscriptions === 1,
        'Stress must start with one primary native book/trades pair and no analytical subscriptions');
      const session = latest.session_id, generation = latest.generation;
      const watchAt = performance.now();
      const reply = await api('/api/v1/display/watch', 'POST', { session_id: session, generation, instrument_ids: ids }, WAIT_MS);
      validateSource(reply.source);
      requireThat(reply.session_id === session && reply.selection.instrument_id === selected.instrument_id,
        'Quote watch mutation changed the native primary owner');
      const exact = new Map(candidates.map(item => [item.instrument_id, item.metadata_version]));
      await until(() => latest.session_id === session && latest.generation === reply.generation && latest.monitor?.subscriptions === 48
        && latest.monitor.connections === 4 && latest.monitor.rows.length === 48
        && new Set(latest.monitor.rows.map(row => row.instrument_id)).size === 48
        && latest.monitor.rows.every(row => exact.get(row.instrument_id) === row.metadata_version && row.state === 'current' && row.touch
          && BigInt(row.touch.age_ns) < BigInt(latest.monitor.stale_ns)), '48 current quote rows admitted by the actual presentation stream');
      requireThat(JSON.stringify(nativeKeys(latest)) === JSON.stringify(keysBefore), 'Quote watch acquired or changed native depth subscriptions');
      summary.measurements.quote_stress = { eligible_catalog_count: eligible.length, instruments: 48, quote_readers: 4,
        venue_instruments: Object.fromEntries([...new Set(candidates.map(item => item.venue))]
          .map(venue => [venue, candidates.filter(item => item.venue === venue).length])),
        admission_ms: performance.now() - watchAt, native_before: nativeBefore, observation: await interval(1000) };
      requireThat(JSON.stringify(nativeKeys(latest)) === JSON.stringify(keysBefore)
        && latest.monitor.connections === 4 && latest.monitor.subscriptions === 48,
      'Active quote stress changed native ownership or exceeded its quote-reader contract');
      ownershipGuard = null;
    }
    healthy();
    summary.measurements.total_observation_ms = performance.now() - launchedAt;
  } catch (error) {
    recordFailure(stage, error);
  } finally {
    clearTimeout(deadline);
    stage = 'cleanup';
    const cleanupAt = performance.now();
    // Close the actual document first and observe its own unload retirement, before emergency cleanup.
    try { await closingForInterrupt; } catch (error) { recordFailure('interrupt document close', error); }
    try { if (context) for (const openPage of context.pages()) await openPage.close(); }
    catch (error) { recordFailure('document close', error); }
    if (backendReady && syntheticValidated && !backend.exited) {
      try {
        let remaining = (await api('/api/v1/sessions')).sessions;
        const untilRetired = performance.now() + 3000;
        while (remaining.length && performance.now() < untilRetired) {
          await pause(100);
          remaining = (await api('/api/v1/sessions')).sessions;
        }
        summary.cleanup.document_retired_owners = remaining.length === 0;
        if (remaining.length) {
          recordFailure('document owner retirement', new MeasurementError('Document close left an owner; emergency deletion cannot make this run pass'));
          for (const owner of remaining) {
            requireThat(/^[a-f0-9]{1,64}$/.test(owner.id), 'Invalid owner identifier during cleanup');
            await api(`/api/v1/sessions/${owner.id}`, 'DELETE');
          }
        }
        const finalOwners = (await api('/api/v1/sessions')).sessions;
        summary.cleanup.remaining_owners = finalOwners.length;
        requireThat(finalOwners.length === 0, 'Display owners remain after cleanup');
        if (options.baseline) {
          // The registry drops the document before joining its physical readers.
          // Require both cuts within the original cleanup window.
          let status = await api('/__pr10/status');
          const drained = () => status.physical_key_count === 0 && status.socket_count === 0 && status.session_count === 0;
          while (!drained() && performance.now() < untilRetired) {
            await pause(25);
            status = await api('/__pr10/status');
          }
          summary.cleanup.baseline_resources = { physical_key_count: status.physical_key_count, socket_count: status.socket_count, session_count: status.session_count };
          requireThat(drained(), 'Baseline retained native resources after owner retirement');
        }
      } catch (error) { recordFailure('owner cleanup', error); }
    }
    try { await context?.close(); } catch (error) { recordFailure('context cleanup', error); }
    try { await browser?.close(); } catch (error) { recordFailure('browser cleanup', error); }
    try { summary.cleanup.backend = await stopBackend(backend); } catch (error) { recordFailure('backend cleanup', error); }
    try { await rm(scratch, { recursive: true, force: true }); } catch (error) { recordFailure('private runtime cleanup', error); }
    for (const violation of violations) if (!summary.errors.some(error => error.message.includes(violation))) {
      recordFailure('isolation or document observation', new MeasurementError(violation));
    }
    summary.cleanup.elapsed_ms = performance.now() - cleanupAt;
    summary.browser_totals = counters;
    summary.browser_api_requests = apiCounts;
    summary.driver_api_requests = driverCounts;
    summary.success = summary.errors.length === 0;
    latest = null;
    startupTouch = null;
    quoteProbe = null;
    ownershipGuard = null;
    process.off('SIGINT', stopForInterrupt);
    process.off('SIGTERM', stopForInterrupt);
    await writeFile(join(output, 'summary.json'), JSON.stringify(summary, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
  }
  console.log(`${summary.success ? 'Completed' : 'Failed'} authored display observation; private summary.json written.`);
  if (!summary.success) process.exitCode = 1;
}

await run().catch(error => {
  console.error(error instanceof MeasurementError ? error.message : `Measurement setup/output failed (${error?.code ?? error?.name ?? 'Error'}); no payload retained`);
  process.exitCode = 1;
});
