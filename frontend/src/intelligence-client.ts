export type IntelligenceBasis = 'aggregate' | 'execution' | 'kline' | 'observed';
export type IntelligenceResolution = 'minute' | 'hour' | 'day' | 'week' | 'year';
export type LaneId = 'datasets' | 'flow' | 'cohort' | 'forced' | 'thresholds' | 'zones';
export interface IntelligenceQuery {
  basis: IntelligenceBasis;
  resolution: IntelligenceResolution;
  bundle?: string;
  known_ns?: string;
  valid_ns?: string;
  start_ns?: string;
  limit?: number;
  offset?: number;
  /** Local intent token: changing it selects a new publication; never sent over HTTP. */
  reset?: string;
}
export interface Row {
  key: string; values: (string | null)[]; status: string; source: string;
  reason: string | null; valid_ns: string | null; known_ns: string | null;
}
export interface Tile {
  key: string; series: string; x: number; y: number; magnitude: number;
  value: string | null; state: string;
  /** Optional histogram extents; decoded together. Equal endpoints retain snapshot/subpixel geometry. */
  x0?: number; x1?: number; y0?: number; y1?: number;
}
export interface Lane {
  id: LaneId; title: string; status: string; source: string; unit: string;
  formula: string; coverage: string; note: string; columns: string[];
  rows: Row[]; total: number; omitted: number; tiles: Tile[];
}
export interface IntelligenceView {
  schema: 'market-intelligence.v1'; status: 'ready' | 'unavailable'; reason: string | null;
  bundle: string | null; published_ns: string | null; known_ns: string | null;
  valid_ns: string | null; start_ns: string | null; generation: string;
  basis: IntelligenceBasis; resolution: IntelligenceResolution; evidence: string; lanes: Lane[];
}
export interface IntelligenceRequest extends Omit<IntelligenceQuery, 'reset'> { generation: string }
export interface IntelligenceState { view: IntelligenceView | null; error: string | null; loading: boolean }
export type IntelligenceTransport = (request: IntelligenceRequest, signal: AbortSignal) => Promise<unknown>;
interface IntelligenceSnapshot extends IntelligenceState { key: string }

const laneIds: readonly LaneId[] = ['datasets', 'flow', 'cohort', 'forced', 'thresholds', 'zones'];
const bases = ['aggregate', 'execution', 'kline', 'observed'] as const;
const resolutions = ['minute', 'hour', 'day', 'week', 'year'] as const;
const MAX_BYTES = 2 * 1024 * 1024;
const MAX_ROWS = 240;
const MAX_TILES = 4096;
const queryFields: Record<string, true> = {
  basis: true, resolution: true, bundle: true, known_ns: true, valid_ns: true,
  start_ns: true, limit: true, offset: true, reset: true,
};
const idle: IntelligenceState = { view: null, error: null, loading: false };
const decimal = /^(0|[1-9][0-9]*)$/;
const digest = /^[a-f0-9]{64}$/;

function invalid(field: string): never { throw new Error(`Invalid intelligence ${field}`); }
function object(value: unknown, field: string): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) invalid(field);
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) invalid(field);
  return value as Record<string, unknown>;
}
function text(value: unknown, field: string, max = 4096, empty = false): string {
  if (typeof value !== 'string' || value.length > max || (!empty && !value.trim())) invalid(field);
  for (let index = 0; index < value.length; index++) {
    const code = value.charCodeAt(index);
    if ((code < 32 && code !== 9 && code !== 10 && code !== 13) || code === 127) invalid(field);
  }
  return value;
}
function nullableText(value: unknown, field: string): string | null {
  return value === null ? null : text(value, field);
}
function ns(value: unknown, field: string): string {
  const result = text(value, field, 19);
  if (!decimal.test(result) || BigInt(result) > 9223372036854775807n) invalid(field);
  return result;
}
function nullableNs(value: unknown, field: string): string | null {
  return value === null ? null : ns(value, field);
}
function integer(value: unknown, field: string, max: number, min = 0): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < min || value > max) invalid(field);
  return value;
}
function enumeration<T extends string>(value: unknown, choices: readonly T[], field: string): T {
  if (typeof value !== 'string' || !choices.includes(value as T)) invalid(field);
  return value as T;
}
function list(value: unknown, field: string, max: number): unknown[] {
  if (!Array.isArray(value) || value.length > max) invalid(field);
  return value;
}
function bundleId(value: unknown): string {
  const result = text(value, 'bundle', 64);
  if (!digest.test(result)) invalid('bundle');
  return result;
}

/** An allowlist, not a generic URL/SQL/raw-data transport. Exact numeric strings stay strings. */
export function normalizeIntelligenceQuery(input: IntelligenceQuery): IntelligenceQuery {
  const value = object(input, 'query');
  for (const key of Object.keys(value)) if (!Object.hasOwn(queryFields, key)) invalid('query field');
  const query: IntelligenceQuery = {
    basis: enumeration(value.basis, bases, 'basis'),
    resolution: enumeration(value.resolution, resolutions, 'resolution'),
    limit: value.limit === undefined ? 60 : integer(value.limit, 'limit', MAX_ROWS, 1),
    offset: value.offset === undefined ? 0 : integer(value.offset, 'offset', 1_000_000),
  };
  if (value.bundle !== undefined) query.bundle = bundleId(value.bundle);
  if (value.known_ns !== undefined) query.known_ns = ns(value.known_ns, 'known_ns');
  if (value.valid_ns !== undefined) query.valid_ns = ns(value.valid_ns, 'valid_ns');
  if (value.start_ns !== undefined) query.start_ns = ns(value.start_ns, 'start_ns');
  if (value.reset !== undefined) query.reset = text(value.reset, 'reset', 128, true);
  if (query.start_ns !== undefined && query.valid_ns !== undefined
    && BigInt(query.start_ns) >= BigInt(query.valid_ns)) invalid('half-open interval');
  return query;
}
function generation(value: unknown): string {
  const result = text(value, 'generation', 19);
  if (!decimal.test(result) || BigInt(result) > 9223372036854775807n) invalid('generation');
  return result;
}
export function buildIntelligenceRequest(input: IntelligenceQuery, requestGeneration: string): IntelligenceRequest {
  const { reset: _reset, ...query } = normalizeIntelligenceQuery(input);
  void _reset;
  return { ...query, generation: generation(requestGeneration) };
}
export function intelligenceRequestPath(request: IntelligenceRequest): string {
  const { generation: requestGeneration, ...input } = request;
  const query = buildIntelligenceRequest(input, requestGeneration);
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) params.set(key, String(value));
  return `/api/v1/intelligence/view?${params.toString()}`;
}

/** Validate identities and display metadata, never derive economic values from cells. */
export function decodeIntelligenceView(input: unknown, expected: IntelligenceRequest): IntelligenceView {
  // Validate the request too: callers cannot bypass the public request builder.
  intelligenceRequestPath(expected);
  const value = object(input, 'envelope');
  if (value.schema !== 'market-intelligence.v1') invalid('schema');
  const status = enumeration(value.status, ['ready', 'unavailable'] as const, 'status');
  const reason = nullableText(value.reason, 'reason');
  const bundle = value.bundle === null ? null : bundleId(value.bundle);
  const published_ns = nullableNs(value.published_ns, 'published_ns');
  const known_ns = nullableNs(value.known_ns, 'known_ns');
  const valid_ns = nullableNs(value.valid_ns, 'valid_ns');
  const start_ns = nullableNs(value.start_ns, 'start_ns');
  const responseGeneration = generation(value.generation);
  const basis = enumeration(value.basis, bases, 'basis');
  const resolution = enumeration(value.resolution, resolutions, 'resolution');
  if (responseGeneration !== expected.generation || basis !== expected.basis || resolution !== expected.resolution) invalid('request fence');
  if (status === 'ready' && (bundle === null || published_ns === null || known_ns === null || valid_ns === null || start_ns === null)) invalid('ready pin');
  if ((bundle === null) !== (published_ns === null)) invalid('publication identity');
  if (status === 'unavailable' && reason === null) invalid('unavailable reason');
  if (published_ns !== null && known_ns !== null && BigInt(published_ns) > BigInt(known_ns)) invalid('publication after knowledge cut');
  if (start_ns !== null && valid_ns !== null && BigInt(start_ns) >= BigInt(valid_ns)) invalid('half-open interval');
  for (const [key, actual] of [['bundle', bundle], ['known_ns', known_ns], ['valid_ns', valid_ns], ['start_ns', start_ns]] as const) {
    if (expected[key] !== undefined && actual !== null && actual !== expected[key]) invalid(`${key} fence`);
  }
  let tileCount = 0;
  const seenLanes = new Set<LaneId>();
  const lanes = list(value.lanes, 'lanes', laneIds.length).map((inputLane): Lane => {
    const item = object(inputLane, 'lane');
    const id = enumeration(item.id, laneIds, 'lane id');
    if (seenLanes.has(id)) invalid('duplicate lane');
    seenLanes.add(id);
    const columns = list(item.columns, 'columns', 64).map(column => text(column, 'column', 256));
    if (new Set(columns).size !== columns.length) invalid('duplicate column');
    const rowsByKey = new Map<string, Row>();
    const rows = list(item.rows, 'rows', expected.limit ?? 60).map((inputRow): Row => {
      const row = object(inputRow, 'row');
      const key = text(row.key, 'row key', 512);
      if (rowsByKey.has(key)) invalid('duplicate row key');
      const values = list(row.values, 'row cells', 64).map(cell => nullableText(cell, 'cell'));
      if (values.length !== columns.length) invalid('row alignment');
      const rowReason = nullableText(row.reason, 'row reason');
      if (values.includes(null) && rowReason === null) invalid('null cell reason');
      const rowValid = nullableNs(row.valid_ns, 'row valid_ns');
      const rowKnown = nullableNs(row.known_ns, 'row known_ns');
      if (rowKnown !== null && (known_ns === null || BigInt(rowKnown) > BigInt(known_ns))) invalid('row knowledge cut');
      if (rowValid !== null && (valid_ns === null || BigInt(rowValid) > BigInt(valid_ns))) invalid('row valid cut');
      const result: Row = { key, values, status: text(row.status, 'row status', 128), source: text(row.source, 'row source'),
        reason: rowReason, valid_ns: rowValid, known_ns: rowKnown };
      rowsByKey.set(key, result);
      return result;
    });
    const tileKeys = new Set<string>();
    const tiles = list(item.tiles, 'tiles', MAX_TILES).map((inputTile): Tile => {
      if (++tileCount > MAX_TILES) invalid('tile budget');
      const tile = object(inputTile, 'tile');
      const key = text(tile.key, 'tile key', 512);
      const series = text(tile.series, 'tile series', 512);
      const linked = rowsByKey.get(key);
      const exact = nullableText(tile.value, 'tile value');
      if (!linked || !linked.values.includes(exact)) invalid('tile exact-row link');
      const identity = JSON.stringify([key, series]);
      if (tileKeys.has(identity)) invalid('duplicate tile');
      tileKeys.add(identity);
      const result: Tile = { key, series, value: exact, state: text(tile.state, 'tile state', 128),
        x: integer(tile.x, 'tile x', 1000), y: integer(tile.y, 'tile y', 1000), magnitude: integer(tile.magnitude, 'tile magnitude', 1000) };
      if ('x0' in tile || 'x1' in tile || 'y0' in tile || 'y1' in tile) {
        if (id === 'flow') invalid('flow tile extents');
        const x0 = integer(tile.x0, 'tile x0', 1000);
        const x1 = integer(tile.x1, 'tile x1', 1000);
        const y0 = integer(tile.y0, 'tile y0', 1000);
        const y1 = integer(tile.y1, 'tile y1', 1000);
        if (x0 > result.x || result.x > x1 || y0 > result.y || result.y > y1) invalid('tile extent containment');
        result.x0 = x0; result.x1 = x1; result.y0 = y0; result.y1 = y1;
      }
      return result;
    });
    const total = integer(item.total, 'total', Number.MAX_SAFE_INTEGER);
    const omitted = integer(item.omitted, 'omitted', Number.MAX_SAFE_INTEGER);
    if (total < rows.length || omitted !== total - rows.length) invalid('row omissions');
    if (rows.length !== Math.min(expected.limit ?? 60, Math.max(0, total - (expected.offset ?? 0)))) invalid('page alignment');
    return { id, title: text(item.title, 'title', 256), status: text(item.status, 'lane status', 128),
      source: text(item.source, 'lane source'), unit: text(item.unit, 'unit', 1024), formula: text(item.formula, 'formula'),
      coverage: text(item.coverage, 'coverage'), note: text(item.note, 'note', 4096, true), columns, rows, total, omitted, tiles };
  });
  if (seenLanes.size !== laneIds.length) invalid('missing lanes');
  if (status === 'unavailable' && lanes.some(lane => lane.rows.length || lane.tiles.length)) invalid('unavailable data');
  return { schema: 'market-intelligence.v1', status, reason, bundle, published_ns, known_ns, valid_ns, start_ns,
    generation: responseGeneration, basis, resolution, evidence: text(value.evidence, 'evidence'), lanes };
}

export const fetchIntelligence: IntelligenceTransport = async (request, signal) => {
  const response = await fetch(intelligenceRequestPath(request), {
    method: 'GET', signal, cache: 'no-store', credentials: 'same-origin', redirect: 'error',
    headers: { Accept: 'application/json' },
  });
  const reader = response.body?.getReader();
  let complete = false;
  try {
    if (!response.ok || response.redirected) throw new Error(`Intelligence read failed (${response.status})`);
    if (!/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '')) invalid('content type');
    const length = response.headers.get('content-length');
    if (length !== null && (!decimal.test(length) || BigInt(length) > BigInt(MAX_BYTES))) invalid('response size');
    if (!reader) invalid('response body');
    const decoder = new TextDecoder('utf-8', { fatal: true });
    let bytes = 0;
    let body = '';
    for (;;) {
      const part = await reader.read();
      complete = part.done;
      if (signal.aborted) throw new Error('Intelligence read cancelled');
      if (part.done) break;
      bytes += part.value.byteLength;
      if (bytes > MAX_BYTES) invalid('response size');
      body += decoder.decode(part.value, { stream: true });
    }
    body += decoder.decode();
    return JSON.parse(body) as unknown;
  } finally {
    if (!complete) await reader?.cancel().catch(() => undefined);
    reader?.releaseLock();
  }
};

/** One bounded owner shared by the hook and deterministic lifecycle tests. No polling. */
export class IntelligenceReadClient {
  private state: IntelligenceSnapshot = { ...idle, key: '' };
  private listeners = new Set<() => void>();
  private controller: AbortController | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private epoch = 0n;
  private key = '';
  private publication: Pick<IntelligenceView, 'published_ns' | 'evidence'> | null = null;
  private selection = '';
  private pin: Pick<IntelligenceQuery, 'bundle' | 'known_ns' | 'valid_ns' | 'start_ns'> | null = null;
  private cached: { key: string; view: IntelligenceView } | null = null;

  constructor(private transport: IntelligenceTransport = fetchIntelligence) {}
  getSnapshot = (): IntelligenceSnapshot => this.state;
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  private publish(state: IntelligenceState) {
    this.state = { ...state, key: this.key };
    for (const listener of this.listeners) listener();
  }
  /** Also fences transports that incorrectly resolve after their signal was aborted. */
  disconnect = () => {
    this.epoch++;
    clearTimeout(this.timer);
    this.timer = undefined;
    this.controller?.abort();
    this.controller = null;
    this.key = '';
    this.publish(idle);
  };
  async configure(active: boolean, fence: string, input: IntelligenceQuery): Promise<void> {
    let query: IntelligenceQuery;
    try { query = normalizeIntelligenceQuery(input); }
    catch (error) {
      this.disconnect();
      this.publish({ view: null, loading: false, error: error instanceof Error ? error.message : 'Invalid intelligence query' });
      return;
    }
    const selection = JSON.stringify([query.bundle, query.known_ns, query.valid_ns, query.start_ns, query.reset]);
    if (selection !== this.selection) {
      this.pin = null; this.publication = null; this.cached = null; this.selection = selection;
    }
    const key = JSON.stringify([fence, query]);
    if (!active || !fence) { this.disconnect(); return; }
    if (key === this.key) return;
    this.disconnect();
    this.key = key;
    if (this.cached?.key === key) { this.publish({ view: this.cached.view, error: null, loading: false }); return; }
    this.cached = null;
    const epoch = this.epoch;
    const controller = new AbortController();
    this.controller = controller;
    const request = buildIntelligenceRequest({ ...query, ...this.pin }, epoch.toString());
    this.publish({ view: null, error: null, loading: true });
    const timer = setTimeout(() => {
      if (this.controller !== controller) return;
      this.epoch++;
      controller.abort();
      this.controller = null;
      this.publish({ view: null, loading: false, error: 'Intelligence read timed out' });
    }, 10_000);
    this.timer = timer;
    try {
      const response = await this.transport(request, controller.signal);
      if (controller.signal.aborted || epoch !== this.epoch || this.key !== key) return;
      const view = decodeIntelligenceView(response, request);
      if (view.status === 'ready') {
        if (this.publication && (view.published_ns !== this.publication.published_ns || view.evidence !== this.publication.evidence)) {
          invalid('immutable publication metadata');
        }
        this.publication = { published_ns: view.published_ns, evidence: view.evidence };
        this.pin = { bundle: view.bundle!, known_ns: view.known_ns!, valid_ns: view.valid_ns!, start_ns: view.start_ns! };
      }
      this.cached = { key, view };
      this.publish({ view, error: null, loading: false });
    } catch (error) {
      if (controller.signal.aborted || epoch !== this.epoch || this.key !== key) return;
      this.publish({ view: null, loading: false, error: error instanceof Error ? error.message : 'Intelligence read failed' });
    } finally {
      clearTimeout(timer);
      if (this.controller === controller) { this.controller = null; this.timer = undefined; }
    }
  }
}
