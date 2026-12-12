import { expect, test as base, type APIRequestContext, type Browser, type BrowserContext, type Page } from '@playwright/test';
import { execFile, spawn, type ChildProcess } from 'node:child_process';
import { chmod, mkdtemp, realpath, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Frame, VisualGrid } from '../src/api';
import { observeControlledBodies } from './pr10-response-bodies';
import { fixtureHttp } from './fixture-http';

export const primary = 'kraken:spot-v2:spot:BTC/USD';
const root = fileURLToPath(new URL('../../', import.meta.url));
export type Fault = 'hold_book' | 'recover' | 'checksum' | 'disconnect' | 'drop' | 'peer_failure';
type RestoreProof = {
  complete: boolean; provenance: string; evidence_class: string; raw_frames: number;
  raw: { batches: number; events: number; state_hash: string };
  normalized: { batches: number; events: number; state_hash: string };
  disk_bytes_including_indexes_checkpoints: number;
};
export type Controlled = {
  origin: string; api: APIRequestContext;
  fault: (kind: Fault) => Promise<void>;
  receipts: Record<string, unknown>;
  restoreCapture: (id: string) => Promise<{ original: RestoreProof; restored: RestoreProof }>;
};
export type Station = {
  page: Page; context: BrowserContext; frame: Frame; owners: Set<string>;
  mutations: string[]; errors: string[];
  frames: Frame[];
  visualizations: Map<string, { session: string; data: VisualGrid }>;
};

async function availablePort() {
  const server = createServer();
  const listening = Promise.withResolvers<void>();
  server.once('error', listening.reject);
  server.listen(0, '127.0.0.1', listening.resolve);
  await listening.promise;
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('No private loopback port');
  const closed = Promise.withResolvers<void>();
  server.close(error => error ? closed.reject(error) : closed.resolve());
  await closed.promise;
  return address.port;
}
async function stop(child: ChildProcess) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  const stopped = Promise.withResolvers<void>();
  const timer = setTimeout(() => { child.kill('SIGKILL'); stopped.reject(new Error('Controlled backend did not close within ten seconds')); }, 10000);
  child.once('exit', () => { clearTimeout(timer); stopped.resolve(); });
  child.kill('SIGTERM');
  await stopped.promise;
}

// Each test owns one real production backend and its private state. This command
// is the controlled native protocol generator, NEVER the ordinary --network CLI.
export const test = base.extend<{ controlled: Controlled; station: Station; stationBrowser: Browser; recordingAuthorization: 'primary-instrument-once' | null }>({
  recordingAuthorization: [null, { option: true }],
  stationBrowser: [async ({ playwright, launchOptions, headless, channel }, use) => {
    const browser = await playwright.chromium.launch({ ...launchOptions, headless, channel });
    try {
      await use(browser);
    } finally {
      await browser.close();
    }
  }, { scope: 'test' }],
  controlled: [async ({ playwright, recordingAuthorization }, use, testInfo) => {
    const environment = process.env.UV_PROJECT_ENVIRONMENT;
    if (!environment) throw new Error('Set UV_PROJECT_ENVIRONMENT to the approved existing Python environment');
    const directory = await realpath(await mkdtemp(join(tmpdir(), 'pr10-chromium-')));
    await chmod(directory, 0o700);
    const port = await availablePort(), origin = `http://127.0.0.1:${port}`;
    const child = spawn(join(environment, 'bin/python'), ['-m', 'tools.pr10_controlled', '--port', String(port), '--state-dir', directory], {
      cwd: root, env: process.env, stdio: ['ignore', 'pipe', 'pipe'],
    });
    let output = '', failure: Error | null = null, completed = false;
    const receipts: Record<string, unknown> = { evidence: 'synthetic_controlled', live_qualification: 'BLOCKED' };
    child.stdout!.on('data', bytes => { output = (output + String(bytes)).slice(-32768); });
    child.stderr!.on('data', bytes => { output = (output + String(bytes)).slice(-32768); });
    child.once('error', error => { failure = error; });
    child.once('exit', (code, signal) => { failure = new Error(`Controlled backend exited: ${signal ?? code}`); });
    const api = await playwright.request.newContext({ baseURL: origin, extraHTTPHeaders: fixtureHttp.headers });
    try {
      await expect.poll(async () => {
        if (failure) throw failure;
        try { return (await api.get('/__pr10/status', { timeout: 1000, maxRedirects: 0 })).ok(); }
        catch { return false; }
      }, { timeout: 30000, message: 'Private controlled production backend starts' }).toBe(true);
      await use({ origin, api, receipts, restoreCapture: async id => {
        expect(recordingAuthorization).toBe('primary-instrument-once');
        expect(id).toMatch(/^[a-f0-9]{32}$/);
        // Read the actual sealed recording, then an actual byte-for-byte copy.
        // No second recording, replay mutation, inferred parity or provider I/O.
        const script = `
import json, shutil, sys
from pathlib import Path
from tools.pr10_controlled import readback
directory, capture_id = Path(sys.argv[1]), sys.argv[2]
capture = directory / "native" / "recordings" / capture_id
metadata = json.loads((capture / "capture.json").read_text())
path = capture / metadata["session_id"]
original = readback(path)
assert original["complete"] and original["evidence_class"] == "synthetic_controlled"
assert original["raw_frames"] > 0
for field in ("batches", "events", "state_hash"):
    assert original["raw"][field] == original["normalized"][field]
copy = directory / ("restore-" + capture_id)
shutil.copytree(path, copy)
restored = readback(copy)
assert restored == original
shutil.rmtree(copy)
for result in (original, restored):
    result.pop("files")
print(json.dumps({"original": original, "restored": restored}))
`;
        const completed = Promise.withResolvers<{ original: RestoreProof; restored: RestoreProof }>();
        execFile(join(environment, 'bin/python'), ['-c', script, directory, id],
          { cwd: root, env: process.env, timeout: 30000, maxBuffer: 1024 * 1024 }, (error, stdout, stderr) => {
            if (error) { completed.reject(new Error(`Strict capture restore failed: ${error.message}\n${stderr}`)); return; }
            try { completed.resolve(JSON.parse(stdout)); } catch (cause) { completed.reject(cause); }
          });
        const proof = await completed.promise;
        receipts.capture_restore = { recording_id: id, ...proof };
        return proof;
      }, fault: async kind => {
        const response = await api.post('/__pr10/fault', { data: { kind }, maxRedirects: 0 });
        expect(response.ok(), `Controlled ${kind} admitted`).toBe(true);
        const receipt = await response.json() as Record<string, unknown>;
        const faults = (receipts.fault_admissions ??= []) as Record<string, unknown>[];
        faults.push(receipt);
      } });
      expect((await (await api.get('/api/v1/sessions')).json()).sessions, 'Every native document owner closed').toEqual([]);
      await expect.poll(async () => {
        const status = await (await api.get('/__pr10/status')).json();
        return { sessions: status.session_count, keys: status.physical_key_count, sockets: status.socket_count,
          leases: status.leases, orphans: status.orphan_owners, writers: status.writer_threads.filter((item: { alive: boolean }) => item.alive) };
      }, { timeout: 10000, message: 'No orphan production leases, authored transports or writer threads' })
        .toEqual({ sessions: 0, keys: 0, sockets: 0, leases: [], orphans: [], writers: [] });
      console.log(JSON.stringify({ pr10: 'closed-owners', sessions: 0, physical_keys: 0, authored_transports: 0, leases: 0, orphan_owners: 0, writer_threads: 0 }));
      completed = testInfo.status === testInfo.expectedStatus;
    } finally {
      const cleanupErrors: string[] = [];
      try { receipts.postcleanup = await (await api.get('/__pr10/status', { timeout: 2000 })).json(); }
      catch (error) { cleanupErrors.push(`status: ${String(error)}`); }
      try { await stop(child); }
      catch (error) { cleanupErrors.push(`stop: ${String(error)}`); }
      try { await api.dispose(); }
      catch (error) { cleanupErrors.push(`request context: ${String(error)}`); }
      receipts.cleanup_errors = cleanupErrors;
      receipts.test_status = testInfo.status;
      await writeFile(join(directory, 'acceptance-receipt.json'), JSON.stringify(receipts, null, 2), { mode: 0o600 });
      await testInfo.attach('controlled-receipt', { path: join(directory, 'acceptance-receipt.json'), contentType: 'application/json' });
      if (completed && cleanupErrors.length === 0) await rm(directory, { recursive: true });
      else await writeFile(join(directory, 'acceptance-backend.log'), output, { mode: 0o600 });
      expect(cleanupErrors, 'Controlled cleanup failures retained separately').toEqual([]);
    }
  }, { timeout: 45000 }],
  station: async ({ stationBrowser, controlled, viewport, recordingAuthorization }, use) => {
    const context = await stationBrowser.newContext({ baseURL: controlled.origin, viewport: viewport ?? { width: 1440, height: 1000 },
      locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block' });
    const owners = new Set<string>(), mutations: string[] = [], errors: string[] = [];
    const frames: Frame[] = [];
    const visualizations: Station['visualizations'] = new Map();
    const capture = { starts: 0, stops: 0, id: null as string | null, session: '', generation: '' };
    if (recordingAuthorization) controlled.receipts.capture_authorization = capture;
    // No fulfilled responses, no seeded UI state and no provider routes.
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.origin !== controlled.origin) { errors.push(`External request blocked: ${url.protocol}`); await route.abort(); return; }
      const paperRead = /^\/api\/v1\/paper\/(?:query|runs|archive)$/.test(url.pathname);
      if (request.method() === 'POST' && !paperRead && /\/api\/v1\/(sessions|subscriptions|comparisons|recordings|replay|paper\/)/.test(url.pathname)) {
        mutations.push(url.pathname);
        if (/\/(recordings|replay|paper\/)/.test(url.pathname)) {
          if (!recordingAuthorization) { errors.push(`Unrequested mutation: ${url.pathname}`); await route.abort(); return; }
          const body = request.postDataJSON() as { session_id?: string; generation?: string; scope?: string; id?: string };
          const owned = recordingAuthorization === 'primary-instrument-once'
            && body.session_id === capture.session && body.generation === capture.generation && owners.has(capture.session);
          if (owned && url.pathname === '/api/v1/recordings/start' && capture.starts === 0
            && body.scope === 'instrument' && Object.keys(body).sort().join() === 'generation,scope,session_id') capture.starts++;
          else if (owned && url.pathname === '/api/v1/recordings/stop' && capture.starts === 1 && capture.stops === 0
            && capture.id !== null && body.id === capture.id && Object.keys(body).sort().join() === 'generation,id,session_id') capture.stops++;
          else { errors.push(`Unrequested mutation: ${url.pathname}`); await route.abort(); return; }
        }
        if (recordingAuthorization && /\/(subscriptions|comparisons)$/.test(url.pathname)) {
          errors.push(`Unrequested selection mutation: ${url.pathname}`); await route.abort(); return;
        }
      }
      await route.continue();
    });
    await context.routeWebSocket('**/*', socket => {
      const url = new URL(socket.url());
      if (url.protocol === 'ws:' && url.host === new URL(controlled.origin).host && url.pathname === '/api/v1/stream') {
        const server = socket.connectToServer();
        server.onMessage(message => {
          const frame = JSON.parse(String(message)) as Frame;
          if (frame.type === 'frame') frames.push(frame);
          socket.send(message);
        });
      } else { errors.push('External websocket blocked'); socket.close(); }
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    controlled.receipts.body_reads = await observeControlledBodies(page, Boolean(recordingAuthorization), errors, receipt => {
      if (receipt.path === '/api/v1/sessions') owners.add((JSON.parse(receipt.text) as Frame).session_id);
      else if (receipt.path === '/api/v1/recordings/start') capture.id = JSON.parse(receipt.text).recording_id;
      else {
        const data = JSON.parse(receipt.text) as VisualGrid;
        const session = JSON.parse(receipt.requestBody ?? '').session_id;
        if (typeof session !== 'string') throw new Error('Missing visualization request session');
        visualizations.set(data.view_id, { session, data });
      }
    });
    try {
      const created = page.waitForResponse(response => response.url().endsWith('/api/v1/sessions') && response.request().method() === 'POST');
      await page.goto('/?source=live');
      const response = await created;
      expect(response.ok()).toBe(true);
      const frame = await response.json() as Frame;
      owners.add(frame.session_id);
      expect(frame.source.id).toBe('live');
      expect(frame.selection.instrument_id).toBe(primary);
      capture.session = frame.session_id;
      capture.generation = frame.generation;
      await expect(page.locator('.status')).toContainText(/Connected/i);
      await use({ page, context, frame, owners, mutations, errors, frames, visualizations });
      if (recordingAuthorization) expect({ starts: capture.starts, stops: capture.stops }).toEqual({ starts: 1, stops: 1 });
    } finally {
      try { controlled.receipts.before_owner_retirement = await (await controlled.api.get('/__pr10/status', { timeout: 2000 })).json(); }
      catch (error) { controlled.receipts.before_owner_retirement_error = String(error); }
      try {
        await page.close();
        // First require the UI's close path to release owners; cleanup below is
        // not allowed to manufacture a passing lifecycle assertion.
        await expect.poll(async () => (await (await controlled.api.get('/api/v1/sessions')).json()).sessions,
          { timeout: 10000, message: 'Closed browser releases every owned session' }).toEqual([]);
        expect(errors).toEqual([]);
      } finally {
        const cleanupErrors: string[] = [];
        for (const id of owners) {
          try {
            const response = await controlled.api.delete(`/api/v1/sessions/${id}`, { timeout: 2000 });
            if (!response.ok() && response.status() !== 404) cleanupErrors.push(`DELETE ${response.status()}`);
          } catch (error) { cleanupErrors.push(`DELETE: ${String(error)}`); }
        }
        try { await context.close(); } catch (error) { cleanupErrors.push(`browser context: ${String(error)}`); }
        controlled.receipts.owner_cleanup_errors = cleanupErrors;
        expect(cleanupErrors).toEqual([]);
      }
    }
  },
});

export async function frameNow(controlled: Controlled, id: string): Promise<Frame> {
  const response = await controlled.api.get(`/api/v1/sessions/${id}`);
  expect(response.ok()).toBe(true);
  return response.json() as Promise<Frame>;
}
export function distribution(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  const percentile = (fraction: number) => sorted.length ? sorted[Math.min(sorted.length - 1, Math.ceil(fraction * sorted.length) - 1)] : null;
  return { count: sorted.length, p50: percentile(0.5), p95: percentile(0.95), p99: percentile(0.99), max: sorted.at(-1) ?? null };
}
