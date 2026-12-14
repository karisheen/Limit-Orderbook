import { expect, test as base, type APIRequestContext, type Browser, type BrowserContext, type Page } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';
import { createServer } from 'node:net';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fixtureHttp } from './fixture-http';

const root = fileURLToPath(new URL('../../', import.meta.url));
type Display = { page: Page; origin: string; api: APIRequestContext };
type DisplayOptions = { displayDurationSeconds: number | undefined };
type Registry = { sessions: { id: string }[] };

async function availablePort() {
  const server = createServer();
  const listening = Promise.withResolvers<void>();
  server.once('error', listening.reject);
  server.listen(0, '127.0.0.1', listening.resolve);
  await listening.promise;
  const address = server.address();
  const closed = Promise.withResolvers<void>();
  server.close(error => error ? closed.reject(error) : closed.resolve());
  await closed.promise;
  if (!address || typeof address === 'string') throw new Error('No numeric loopback port');
  return address.port;
}

async function stop(child: ChildProcess) {
  if (!child.pid || child.exitCode !== null || child.signalCode !== null) return;
  let forced = false;
  const stopped = Promise.withResolvers<void>();
  child.once('exit', () => stopped.resolve());
  const timer = setTimeout(() => { forced = true; child.kill('SIGKILL'); }, 10000);
  child.kill('SIGTERM');
  try { await stopped.promise; } finally { clearTimeout(timer); }
  if (forced) throw new Error('Display backend required SIGKILL after SIGTERM');
  if (child.exitCode !== 0 && child.signalCode !== 'SIGTERM') {
    throw new Error(`Display backend shutdown failed: ${child.signalCode ?? child.exitCode}`);
  }
}

async function sessions(api: APIRequestContext) {
  const response = await api.get('/api/v1/sessions', { timeout: 2000, maxRedirects: 0 });
  try {
    expect(response.ok()).toBe(true);
    return (await response.json() as Registry).sessions;
  } finally { await response.dispose(); }
}

// The real packaged application and authored native transports only. This is
// deliberately independent of PLAYWRIGHT_BASE_URL and never starts --network.
export const test = base.extend<{ display: Display } & DisplayOptions>({
  displayDurationSeconds: [undefined, { option: true }],
  display: async ({ playwright, launchOptions, headless, channel, viewport, displayDurationSeconds }, use, testInfo) => {
    const port = await availablePort(), origin = `http://127.0.0.1:${port}`;
    const python = resolve(root, process.env.UV_PROJECT_ENVIRONMENT ?? '.venv', 'bin/python');
    const args = ['-B', '-m', 'src.workstation.cli', 'display', '--authored', '--port', String(port)];
    if (displayDurationSeconds !== undefined) args.push('--duration-seconds', String(displayDurationSeconds));
    const child = spawn(python, args, {
      cwd: root, env: process.env, stdio: ['ignore', 'pipe', 'pipe'],
    });
    let output = '', failure: Error | null = null;
    child.stdout!.on('data', bytes => { output = (output + String(bytes)).slice(-32768); });
    child.stderr!.on('data', bytes => { output = (output + String(bytes)).slice(-32768); });
    child.once('error', error => { failure = error; });
    child.once('exit', (code, signal) => { failure = new Error(`Display backend exited: ${signal ?? code}`); });
    let api: APIRequestContext | undefined, browser: Browser | undefined, context: BrowserContext | undefined;
    let ready = false;
    const violations: string[] = [], errors: unknown[] = [];
    try {
      api = await playwright.request.newContext({ baseURL: origin, extraHTTPHeaders: fixtureHttp.headers });
      const request = api;
      await expect.poll(async () => {
        if (failure) throw failure;
        try {
          const response = await request.get('/health/live', { timeout: 1000, maxRedirects: 0 });
          try { return response.ok(); } finally { await response.dispose(); }
        } catch { return false; }
      }, { message: 'Private authored display backend starts' }).toBe(true);
      ready = true;
      browser = await playwright.chromium.launch({ ...launchOptions, headless, channel });
      context = await browser.newContext({ baseURL: origin, viewport: viewport ?? { width: 1440, height: 900 },
        locale: 'en-US', timezoneId: 'UTC', serviceWorkers: 'block' });
      await context.route('**/*', async route => {
        const request = route.request(), url = new URL(request.url());
        if (url.origin !== origin) {
          violations.push(`Non-loopback browser request: ${url.protocol}`);
          await route.abort();
          return;
        }
        const method = request.method();
        // Legacy --authored remains four venues: even otherwise permitted
        // workflow routes must not silently admit or subscribe Gemini.
        if (url.pathname.startsWith('/api/') &&
          /gemini/i.test(`${url.pathname}${url.search}${request.postData() ?? ''}`)) {
          violations.push(`Gemini request outside authored scope: ${method} ${url.pathname}`);
          await route.abort();
          return;
        }
        const session = /^\/api\/v1\/sessions\/[a-f0-9]{1,64}$/.test(url.pathname);
        const allowed = method === 'GET' && (/^\/api\/v1\/(?:sources|instruments|sessions|discovery)$/.test(url.pathname) || session)
          || method === 'DELETE' && session
          || method === 'POST' && /^\/api\/v1\/(?:sessions|subscriptions|comparisons|display\/(?:watch|listings)|replay|market-data|visualization(?:\/ack)?|candles|ladder|context|positioning|costs|proposal-risk)$/.test(url.pathname);
        if (url.pathname.startsWith('/api/') && !allowed) {
          violations.push(`Forbidden background request: ${method} ${url.pathname}`);
          await route.abort();
          return;
        }
        await route.continue();
      });
      await context.routeWebSocket('**/*', socket => {
        const url = new URL(socket.url());
        if (url.protocol === 'ws:' && url.host === new URL(origin).host && url.pathname === '/api/v1/stream') {
          socket.connectToServer();
        } else {
          violations.push('Non-display websocket attempted');
          socket.close();
        }
      });
      context.on('page', page => page.on('pageerror', error => violations.push(error.message)));
      const page = await context.newPage();
      await page.goto('/');
      await expect(page.locator('.status')).toHaveText('Local transport: Connected');
      await use({ page, origin, api });
    } catch (error) {
      errors.push(error);
    } finally {
      // First observe the application's own unload cleanup. Emergency deletion
      // below always runs, but cannot turn an orphaned owner into a passing test.
      if (context) {
        for (const page of context.pages()) {
          try { await page.close(); } catch (error) { errors.push(error); }
        }
      }
      if (ready && api) {
        const request = api;
        try {
          await expect.poll(() => sessions(request), { message: 'Closed display tabs release every session' }).toEqual([]);
        } catch (error) { errors.push(error); }
        try {
          for (const session of await sessions(request)) {
            const response = await request.delete(`/api/v1/sessions/${session.id}`, { timeout: 2000, maxRedirects: 0 });
            try { expect(response.ok() || response.status() === 404).toBe(true); }
            finally { await response.dispose(); }
          }
          expect(await sessions(request)).toEqual([]);
        } catch (error) { errors.push(error); }
      }
      try { await context?.close(); } catch (error) { errors.push(error); }
      try { await browser?.close(); } catch (error) { errors.push(error); }
      try { await stop(child); } catch (error) { errors.push(error); }
      try { await api?.dispose(); } catch (error) { errors.push(error); }
      if (violations.length) errors.push(new Error(violations.join('\n')));
      if (testInfo.status !== testInfo.expectedStatus || errors.length) {
        try {
          await testInfo.attach('authored-display-backend', { body: output, contentType: 'text/plain' });
        } catch (error) { errors.push(error); }
      }
    }
    if (errors.length === 1) throw errors[0];
    if (errors.length > 1) throw new AggregateError(errors, 'Display setup, use, isolation or cleanup failed');
  },
});
