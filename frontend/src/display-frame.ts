import type { Frame } from './api';

type RecordValue = Record<string, unknown>;
const REFERENCE = 1;
const QUALITY = 2;
const TRADE_EVIDENCE = 4;
// Even one-character indices cannot exceed this count in the 2M-character wire limit.
const MAX_ITEMS = 1_000_000;

function record(value: unknown): value is RecordValue {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function nullableString(value: unknown): boolean {
  return value === null || typeof value === 'string';
}

function strings(value: unknown): boolean {
  if (!Array.isArray(value) || value.length > MAX_ITEMS) return false;
  for (const item of value) if (typeof item !== 'string') return false;
  return true;
}

function own(value: RecordValue, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(value, key);
}

function entryKind(value: unknown): number {
  if (!record(value)) return 0;
  if (typeof value.session_id === 'string' && typeof value.ingest_ordinal === 'string' &&
    typeof value.event_index === 'string' && typeof value.clock_id === 'string' &&
    typeof value.receive_wall_ns === 'string' && typeof value.receive_mono_ns === 'string' &&
    nullableString(value.exchange_event_wall_ns)) return REFERENCE;
  if (typeof value.lifecycle === 'string' && typeof value.integrity === 'string' &&
    typeof value.source_mode === 'string' && nullableString(value.recorded_source_mode) &&
    strings(value.reason_codes) && typeof value.capture_complete === 'boolean' &&
    record(value.coverage) && nullableString(value.coverage.subscribed_depth) &&
    typeof value.coverage.retained_bid_levels === 'string' && typeof value.coverage.retained_ask_levels === 'string' &&
    typeof value.coverage.full_depth === 'boolean') return QUALITY;
  if (typeof value.instrument_id === 'string' && typeof value.metadata_version === 'string' &&
    typeof value.stream_id === 'string' && typeof value.clock_id === 'string' &&
    typeof value.connection_epoch === 'string' && typeof value.healthy === 'boolean' &&
    strings(value.reason_codes) && typeof value.continuity_scope === 'string' &&
    nullableString(value.established_mono_ns) && nullableString(value.last_validated_mono_ns) &&
    (!own(value, 'last_print_mono_ns') || nullableString(value.last_print_mono_ns)) &&
    (!own(value, 'last_print_dedup_key') || nullableString(value.last_print_dedup_key))) return TRADE_EVIDENCE;
  return 0;
}

function invalid(): never {
  throw new Error('Invalid references-v1 presentation frame');
}

/** Expand only this negotiated snapshot; never retain evidence from another frame. */
export function decodeDisplayFrame(value: unknown): Frame {
  if (!record(value) || value.version !== '1' || value.type !== 'frame' ||
    typeof value.session_id !== 'string' || typeof value.generation !== 'string' || !/^\d+$/.test(value.generation) ||
    typeof value.frame_id !== 'string' || !/^\d+$/.test(value.frame_id) ||
    !record(value.source) || typeof value.source.id !== 'string' ||
    value.source.display_only !== true || value.source.mode !== 'live' ||
    !own(value, 'reference_table') || !Array.isArray(value.reference_table) || value.reference_table.length > MAX_ITEMS) invalid();

  const table = value.reference_table;
  // Validate each immutable object once, not once per metric/reference occurrence.
  const kinds = new Uint8Array(table.length);
  for (let index = 0; index < table.length; index++) {
    const kind = entryKind(table[index]);
    if (!kind) invalid();
    kinds[index] = kind;
  }
  const resolve = (index: unknown, expected: number): RecordValue => {
    if (typeof index !== 'number' || !Number.isSafeInteger(index) || index < 0 || index >= table.length ||
      !(kinds[index]! & expected)) invalid();
    return table[index] as RecordValue;
  };
  const references = (value: unknown): unknown[] => {
    if (!Array.isArray(value) || value.length > MAX_ITEMS) invalid();
    if (!value.length) return value;
    const result = new Array<RecordValue>(value.length);
    for (let index = 0; index < value.length; index++) result[index] = resolve(value[index], REFERENCE);
    return result;
  };
  const hydrate = (value: unknown, metric: boolean): RecordValue => {
    if (!record(value) || !own(value, 'references') ||
      (metric && (!own(value, 'asof') || !own(value, 'quality')))) invalid();
    let result = value;
    const replace = (key: string, next: unknown) => {
      if (next === value[key]) return;
      if (result === value) result = { ...value };
      result[key] = next;
    };
    if (metric) {
      if (value.asof !== null) replace('asof', resolve(value.asof, REFERENCE));
      // Trade-only metrics legitimately carry TradeEvidence in their quality field.
      if (value.quality !== null) replace('quality', resolve(value.quality, QUALITY | TRADE_EVIDENCE));
      if (own(value, 'trade_evidence') && value.trade_evidence !== null) replace('trade_evidence', resolve(value.trade_evidence, TRADE_EVIDENCE));
      if (own(value, 'trade_references')) replace('trade_references', references(value.trade_references));
    }
    replace('references', references(value.references));
    return result;
  };
  const rows = (value: unknown, metric: boolean): unknown[] => {
    if (!Array.isArray(value) || value.length > MAX_ITEMS) invalid();
    let result = value;
    for (let index = 0; index < value.length; index++) {
      const next = hydrate(value[index], metric);
      if (next !== value[index]) {
        if (result === value) result = value.slice();
        result[index] = next;
      }
    }
    return result;
  };

  const frame = { ...value };
  delete frame.reference_table;
  if (own(value, 'analytics') && value.analytics !== null) {
    if (!record(value.analytics)) invalid();
    const analytics = value.analytics;
    const metrics = rows(analytics.metrics, true);
    const evidence = rows(analytics.display_evidence, false);
    if (metrics !== analytics.metrics || evidence !== analytics.display_evidence) {
      frame.analytics = { ...analytics, metrics, display_evidence: evidence };
    }
  }
  return frame as unknown as Frame;
}
