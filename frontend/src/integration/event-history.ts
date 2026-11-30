import type { Frame, Instrument, Mode } from '../api';

export const MAX_EVENT_DELIVERY = 1_000_000_000_000_000_000n;
export const MAX_EVENT_WINDOW = 16n;
export const EVENT_MEMORY_BUDGET = 1_048_576;

export interface NativeAdmissionScope {
  sessionId: string; generation: string; sourceId: string; sourceIdentity: string;
  clockId: string | null; clockRevision: number; highwater: string;
}
export interface EventScope extends NativeAdmissionScope {
  clockId: string; instrumentId: string; mode: Mode; frontier: string;
}
export interface EventEnvelope {
  session_id: string; segment_id: string; stream_id: string;
  key: { venue: string; api_family: string; instrument_id: string; channel: string; depth: string | null; aggregation: unknown };
  instrument_metadata_version: string; connection_id: string; connection_epoch: string;
  clock_id: string; ingest_ordinal: string; event_index: string;
  receive_wall_ns: string; receive_mono_ns: string; exchange_event_wall_ns: string | null;
  exchange_time_kind: string | null; source_mode: string; payload: Record<string, unknown>;
  [field: string]: unknown;
}
export interface EventHistoryResponse { generation: string; cursor: string; truncated: boolean; events: EventEnvelope[] }
export interface EventWindow { start: string; end: string; limit: number }
export interface EventSingleton {
  session_id: string; generation: string; start_delivery: string; end_delivery: string; limit: number;
}
export interface EventRow {
  delivery: string; nativePosition: number; envelope: EventEnvelope;
  request: EventSingleton; responseCursor: string; responseTruncated: boolean; singletonComplete: boolean;
}
export interface EventSample {
  scope: EventScope; revision: number; window: EventWindow; rows: EventRow[];
  examined: string | null; completeThrough: string | null; complete: boolean;
  bytes: number; reason: string | null;
}
export type EventTransport = (query: EventSingleton, signal: AbortSignal) => Promise<EventHistoryResponse>;
interface QueryState { data: EventSample | null; busy: boolean; error: string | null }

function decimal(value: string): bigint | null {
  return /^\d{1,19}$/.test(value) && BigInt(value) <= MAX_EVENT_DELIVERY ? BigInt(value) : null;
}
export function eventScope(frame: Frame | null, admission: NativeAdmissionScope | null, usable: boolean): { scope: EventScope | null; reason: string | null } {
  if (!usable || !frame) return { scope: null, reason: 'Current terminal owner unavailable.' };
  if (!frame.selection.instrument_id) return { scope: null, reason: 'No primary instrument selected.' };
  if (!admission || admission.sessionId !== frame.session_id || admission.generation !== frame.generation || admission.sourceId !== frame.source.id) {
    return { scope: null, reason: 'Waiting for matching native admission evidence.' };
  }
  if (!admission.clockId || !admission.sourceIdentity) return { scope: null, reason: 'Native source clock or source identity unavailable; event reads are unsupported in this state.' };
  const frontier = frame.source.mode === 'live' ? admission.highwater : frame.replay?.cursor.delivery_index;
  if (frontier === undefined || decimal(frontier) === null || decimal(admission.highwater) === null) {
    return { scope: null, reason: 'Admitted delivery frontier unavailable.' };
  }
  if (BigInt(admission.highwater) > BigInt(frontier)) return { scope: null, reason: 'Native bridge admission is ahead of replay; waiting for reconciled evidence.' };
  return { scope: { ...admission, clockId: admission.clockId, instrumentId: frame.selection.instrument_id, mode: frame.source.mode, frontier }, reason: null };
}
export function sameEventScope(a: EventScope, b: EventScope): boolean {
  return a.sessionId === b.sessionId && a.generation === b.generation && a.sourceId === b.sourceId
    && a.sourceIdentity === b.sourceIdentity && a.clockId === b.clockId && a.clockRevision === b.clockRevision
    && a.instrumentId === b.instrumentId && a.mode === b.mode;
}
export function sampleIsAdmitted(sample: EventSample, scope: EventScope | null): boolean {
  return !!scope && sameEventScope(sample.scope, scope) && BigInt(scope.frontier) >= BigInt(sample.scope.frontier)
    && BigInt(scope.highwater) >= BigInt(sample.scope.highwater);
}
export function defaultEventWindow(scope: EventScope): EventWindow {
  const end = BigInt(scope.frontier);
  return { start: (end > 12n ? end - 11n : 1n).toString(), end: end.toString(), limit: 100 };
}
export function parseEventWindow(start: string, end: string, limit: string, scope: EventScope): EventWindow {
  const first = decimal(start), last = decimal(end);
  if (first === null || last === null || first < 1n || last < first || last - first + 1n > MAX_EVENT_WINDOW) {
    throw new Error('Choose an inclusive window of 1–16 deliveries between 1 and 10^18.');
  }
  if (last > BigInt(scope.frontier)) throw new Error(`Window exceeds admitted delivery ${scope.frontier}.`);
  if (!/^\d{1,4}$/.test(limit) || Number(limit) < 1 || Number(limit) > 1000) throw new Error('Event limit must be 1–1000 for the entire window.');
  return { start: first.toString(), end: last.toString(), limit: Number(limit) };
}
export function eventHistoryPath(query: EventSingleton): string {
  return `/history?${new URLSearchParams(Object.entries(query).map(([key, value]) => [key, String(value)]))}`;
}
function nativeIdentity(event: EventEnvelope): string {
  return JSON.stringify([event.session_id, event.segment_id, event.stream_id, event.key, event.connection_id,
    event.connection_epoch, event.clock_id, event.ingest_ordinal, event.event_index]);
}

/** One deliberate finite extraction; no polling, cursor pagination, or automatic retry. */
export class EventHistoryQuery {
  private scope: EventScope | null = null;
  private enabled = false;
  private revision = 0;
  private flight: AbortController | null = null;
  private state: QueryState = { data: null, busy: false, error: null };
  private listeners = new Set<() => void>();
  constructor(private readonly transport: EventTransport) {}
  getSnapshot = (): QueryState => this.state;
  subscribe = (listener: () => void): (() => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  private publish(state: QueryState) { this.state = state; this.listeners.forEach(listener => listener()); }
  update(scope: EventScope | null, enabled: boolean) {
    const invalid = this.scope !== null && (!scope || !sameEventScope(this.scope, scope)
      || BigInt(scope.frontier) < BigInt(this.scope.frontier) || BigInt(scope.highwater) < BigInt(this.scope.highwater));
    const movedDuringReplay = !!this.flight && !!scope && this.scope?.mode !== 'live' && scope.frontier !== this.scope?.frontier;
    this.scope = scope;
    this.enabled = enabled && !!scope && (scope.mode === 'live' || scope.highwater === scope.frontier);
    if (invalid) this.revision++;
    if (invalid || !this.enabled || movedDuringReplay) {
      const cancelled = !!this.flight;
      this.flight?.abort();
      this.flight = null;
      if (invalid || cancelled) this.publish({ data: invalid ? null : this.state.data, busy: false,
        error: cancelled && !invalid ? 'Read cancelled. Request the fixed event window again deliberately.' : null });
    }
  }
  dispose = () => { this.flight?.abort(); this.flight = null; };
  suspend = () => { this.update(this.scope, false); };
  async read(window: EventWindow): Promise<void> {
    if (!this.scope || !this.enabled || this.flight) return;
    const scope = { ...this.scope }, revision = this.revision;
    parseEventWindow(window.start, window.end, String(window.limit), scope);
    const controller = new AbortController();
    this.flight = controller;
    const sample: EventSample = { scope, revision, window: { ...window }, rows: [], examined: null,
      completeThrough: null, complete: false, bytes: 0, reason: null };
    this.publish({ data: null, busy: true, error: null });
    const current = () => this.flight === controller && !controller.signal.aborted && this.enabled && this.revision === revision
      && !!this.scope && sampleIsAdmitted(sample, this.scope)
      && (scope.mode === 'live' || scope.frontier === this.scope.frontier);
    const identities = new Set<string>();
    try {
      for (let delivery = BigInt(window.start); delivery <= BigInt(window.end); delivery++) {
        if (!current()) return;
        const remaining = window.limit - sample.rows.length;
        if (!remaining) { sample.reason = 'Aggregate event limit reached; no continuation was attempted.'; break; }
        const query: EventSingleton = { session_id: scope.sessionId, generation: scope.generation,
          start_delivery: delivery.toString(), end_delivery: delivery.toString(), limit: remaining };
        const response = await this.transport(query, controller.signal);
        if (!current()) return;
        if (response.generation !== scope.generation || decimal(response.cursor) === null
          || BigInt(response.cursor) < delivery || BigInt(response.cursor) < BigInt(scope.frontier)
          || (scope.mode !== 'live' && response.cursor !== scope.frontier)) throw new Error('Obsolete or unadmitted history response discarded.');
        if (!Array.isArray(response.events) || typeof response.truncated !== 'boolean' || response.events.length > remaining) {
          throw new Error('Invalid native event response; extraction stopped.');
        }
        sample.examined = delivery.toString();
        // UTF-16 JSON accounting deliberately exceeds typical wire bytes. Whole singletons
        // are rejected on this local bound; never skip an oversized row to keep scanning.
        const bytes = JSON.stringify(response).length * 2;
        if (sample.bytes + bytes > EVENT_MEMORY_BUDGET) { sample.reason = 'Conservative 1 MiB retained-response budget reached at this delivery.'; break; }
        sample.bytes += bytes;
        const rows: EventRow[] = [];
        for (const [nativePosition, envelope] of response.events.entries()) {
          if (!envelope || !envelope.key || envelope.key.instrument_id !== scope.instrumentId
            || typeof envelope.ingest_ordinal !== 'string' || typeof envelope.event_index !== 'string'
            || !envelope.payload || typeof envelope.payload !== 'object') throw new Error('Unexpected native envelope scope or schema; extraction stopped.');
          const identity = nativeIdentity(envelope);
          if (identities.has(identity)) { sample.reason = 'Repeated native envelope identity; stopped without deduplicating or skipping a suffix.'; break; }
          identities.add(identity);
          rows.push({ delivery: delivery.toString(), nativePosition, envelope, request: query,
            responseCursor: response.cursor, responseTruncated: response.truncated, singletonComplete: !response.truncated });
        }
        if (sample.reason) rows.forEach(row => { row.singletonComplete = false; });
        sample.rows.push(...rows);
        if (response.truncated) sample.reason = 'Native singleton truncated: retention, event count or size may have cut this delivery. No event-offset continuation is supported.';
        if (sample.reason) break;
        sample.completeThrough = delivery.toString();
      }
      sample.complete = sample.completeThrough === window.end && !sample.reason;
      if (current()) this.publish({ data: sample, busy: false, error: null });
    } catch (error) {
      if (current()) {
        sample.reason = error instanceof Error ? error.message : String(error);
        this.publish({ data: sample, busy: false, error: sample.reason });
      }
    } finally { if (this.flight === controller) this.flight = null; }
  }
}

function value(value: unknown): string { return value === null || value === undefined ? 'unavailable' : String(value); }
export function eventUnits(event: EventEnvelope, instrument?: Instrument): { price: string; quantity: string; settlement: string } {
  const exact = instrument?.instrument_id === event.key.instrument_id && instrument.metadata_version === event.instrument_metadata_version ? instrument : undefined;
  const settlement = exact?.settlement;
  return { price: exact?.quote.asset_id ?? 'price unit unavailable for this metadata version',
    quantity: exact ? `${exact.quantity_unit}; base asset ${exact.base.asset_id}` : 'quantity unit unavailable for this metadata version',
    settlement: settlement === null ? 'None declared' : settlement
      ? settlement.ticker && settlement.ticker !== settlement.asset_id ? `${settlement.asset_id} (${settlement.ticker})` : settlement.asset_id
      : 'unavailable' };
}
export function describeEvent(event: EventEnvelope, instrument?: Instrument): { kind: string; summary: string; boundary: boolean } {
  const p = event.payload, units = eventUnits(event, instrument);
  if ('continuity_lost' in p && 'capture_lost' in p) return { kind: 'Gap', boundary: true,
    summary: `${value(p.reason_code)} · continuity lost: ${value(p.continuity_lost)} · capture lost: ${value(p.capture_lost)}` };
  if ('dedup_key' in p && 'taker_side' in p) {
    const quantityUnit = p.quantity_unit === 'base'
      ? instrument?.instrument_id === event.key.instrument_id && instrument.metadata_version === event.instrument_metadata_version && instrument.quantity_unit === 'base'
        ? instrument.base.ticker || instrument.base.asset_id : 'base (asset unavailable for this metadata version)'
      : value(p.quantity_unit);
    return { kind: 'Trade', boundary: false,
      summary: `${value(p.taker_side)} · ${value(p.quantity)} ${quantityUnit} @ ${value(p.price)} ${units.price} · subscription history: ${value(p.is_subscription_history)}` };
  }
  if ('changes' in p && Array.isArray(p.changes)) return { kind: 'Book', boundary: false,
    summary: `${value(p.kind)} · ${p.changes.length} changes · depth ${value(p.subscribed_depth)} · reset ${value(p.reset_reason)}` };
  if ('currency' in p && 'price' in p) return { kind: 'Reference', boundary: false,
    summary: `${value(p.kind)} · ${value(p.price)} ${value(p.currency)} · interval ${value(p.interval_ns)} ns` };
  if ('open_interest' in p && 'funding_rate' in p) return { kind: 'Context', boundary: false,
    summary: `mark ${value(p.mark)} ${units.price} · OI ${value(p.open_interest)} ${value(p.open_interest_unit)} · funding ${value(p.funding_rate)} / ${value(p.funding_interval_ns)} ns` };
  if ('kind' in p && 'reason_code' in p && 'detail' in p) return { kind: 'Control',
    boundary: ['reset', 'disconnect', 'source_change'].includes(String(p.kind)), summary: `${value(p.kind)} · ${value(p.reason_code)}` };
  return { kind: 'Unknown payload', summary: 'Unsupported native payload schema; inspect the exact envelope.', boundary: false };
}
