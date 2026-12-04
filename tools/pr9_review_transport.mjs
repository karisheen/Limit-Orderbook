import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';

const readPosts = new Set(['market-data', 'visualization', 'visualization/ack', 'ladder', 'candles',
  'positioning', 'context', 'alerts/query', 'alerts/evidence', 'research/query', 'costs', 'proposal-risk',
  'journal/query']);
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const same = (left, right) => JSON.stringify(Object.entries(left ?? {}).sort()) === JSON.stringify(Object.entries(right).sort());
export const initialQuery = { basis: 'aggregate', resolution: 'minute', limit: '60', offset: '0' };
export const resolvedQuery = view => Object.fromEntries(Object.entries({ ...initialQuery,
  ...Object.fromEntries(['basis', 'resolution', 'bundle', 'start_ns', 'valid_ns', 'known_ns'].map(key => [key, view[key]])),
}).filter(([, value]) => value !== null && value !== undefined).map(([key, value]) => [key, String(value)]));

// Per-page, single-use mutation capability. No retries, replacement sessions,
// response fabrication, body normalization or requests outside this UI owner.
export async function reviewTransport({ context, page, scope, base, source, owners, closing, drain, fail }) {
  const receipts = [], diagnostics = [], requestNumbers = new WeakMap();
  let sequence = 0, deniedEvidence = false, mutation = { path: 'sessions', body: { mode: source.mode, source_id: source.id } };
  const spent = new Set();
  const note = (kind, request, extra = {}) => {
    const path = new URL(request.url()).pathname;
    diagnostics.push({ kind, method: request.method(), endpoint: path.startsWith('/api/v1/')
      ? path.replace(/(\/sessions\/)[^/]+/, '$1[owner]') : request.resourceType(), ...extra });
    if (diagnostics.length > 80) diagnostics.shift();
  };
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/api/v1/intelligence/view') requestNumbers.set(request, ++sequence);
    note('request', request);
  });
  page.on('response', response => note('response', response.request(), { status: response.status() }));
  page.on('requestfailed', request => note('failed', request, {
    failure: /ERR_[A-Z_]+/.exec(request.failure()?.errorText ?? '')?.[0] ?? 'request failed',
  }));
  await context.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    let body;
    try { body = request.postDataJSON(); } catch { /* Bodyless read. */ }
    const path = url.pathname.replace(/^\/api\/v1\//, '');
    let inPage = false;
    try { inPage = request.frame().page() === page; } catch { /* Workers are not admitted. */ }
    let allowed = inPage && url.origin === base.origin && ['GET', 'HEAD'].includes(request.method());
    if (request.method() === 'DELETE') allowed = inPage && url.origin === base.origin && closing()
      && path.startsWith('sessions/') && owners.has(path.slice(9));
    if (request.method() === 'POST') {
      if (path !== 'sessions') await drain();
      allowed = inPage && url.origin === base.origin && owners.has(body?.session_id) && readPosts.has(path);
      if (path === 'candles') allowed &&= body?.source === 'session_trades';
      if (inPage && url.origin === base.origin && mutation?.path === path && same(body, mutation.body)) {
        allowed = path === 'sessions' ? owners.size === 0 : owners.has(body.session_id);
        if (allowed) { spent.add(path); mutation = null; }
      }
    }
    // Even paper/query may advance accounting. This walk has no Paper action.
    if (path === 'paper' || path.startsWith('paper/')) allowed = false;
    if (!allowed) {
      fail(new Error(`Blocked nonqualification request: ${request.method()} ${path.split('/')[0]}`));
      await route.abort('blockedbyclient');
      return;
    }
    if (path !== 'intelligence/view') { await route.continue(); return; }
    let response;
    try {
      assert.equal(request.method(), 'GET');
      assert(!deniedEvidence, 'Intelligence capture already closed');
      response = await route.fetch({ maxRedirects: 0, maxRetries: 0, timeout: 8000 });
      assert.equal(response.status(), 200, 'Intelligence response must be successful');
      const bytes = await response.body();
      assert(bytes.length <= 2 * 1024 * 1024, 'Intelligence byte budget exceeded');
      const dto = JSON.parse(bytes.toString('utf8'));
      // This guard precedes any retention or delivery, including prior cuts,
      // unavailable envelopes and the separately owned blocked-WebGL browser.
      assert.equal(dto.evidence, 'controlled', 'Intelligence evidence is not exactly controlled');
      assert.equal(dto.schema, 'market-intelligence.v1');
      assert(receipts.length < 64, 'Bounded intelligence receipt budget exceeded');
      const receipt = { sequence: requestNumbers.get(request), url: request.url(), status: response.status(),
        scope,
        sha256: sha256(bytes), bytes: bytes.length, body: dto };
      assert(Number.isInteger(receipt.sequence), 'Missing page-scoped request observation');
      // Original upstream body bytes only. Never reserialize the DTO.
      await route.fulfill({ response, body: bytes });
      receipts.push(receipt);
    } catch (error) {
      deniedEvidence = true;
      fail(error);
      await route.abort('blockedbyclient').catch(() => {});
    } finally { await response?.dispose(); }
  });
  await context.routeWebSocket('**/*', async socket => {
    await drain();
    const url = new URL(socket.url());
    if (url.protocol === 'ws:' && url.host === base.host && url.pathname === '/api/v1/stream'
      && owners.has(url.searchParams.get('session_id'))) socket.connectToServer();
    else { fail(new Error('Blocked nonowned websocket')); socket.close(); }
  });
  return {
    receipts, diagnostics,
    cursor: () => sequence,
    get deniedEvidence() { return deniedEvidence; },
    arm(path, body) {
      assert(!mutation && !spent.has(path), 'Mutation capability is single-use');
      assert(path === 'subscriptions' || path === 'replay', 'Unplanned mutation');
      if (path === 'replay') assert(same(body, { session_id: body.session_id, generation: body.generation, action: 'seek', delivery_index: '1672' }));
      if (path === 'subscriptions') assert(same(body, { session_id: body.session_id, generation: body.generation,
        instrument_id: 'coinbase:advanced-trade:spot:BTC-USD' }));
      mutation = { path, body };
    },
    receiptAfter(cursor, generation, expected) {
      assert(!deniedEvidence, 'Intelligence read closed after evidence rejection');
      return receipts.findLast(receipt => {
        if (receipt.sequence <= cursor || receipt.body.generation !== generation) return false;
        const params = new URL(receipt.url).searchParams;
        const query = Object.fromEntries(params);
        assert.equal(params.size, Object.keys(query).length, 'Duplicate query fields are not admitted');
        assert.equal(query.generation, generation);
        delete query.generation;
        assert.deepEqual(query, expected, 'Actual page request must match the exact planned query');
        for (const key of ['basis', 'resolution', 'bundle', 'start_ns', 'valid_ns', 'known_ns']) {
          if (expected[key] !== undefined) assert.equal(receipt.body[key], expected[key], `Resolved ${key} fence`);
        }
        return true;
      });
    },
  };
}
