import type { Frame, Instrument, QuoteLane, QuoteMonitor, QuoteRow } from './api';

// Frames are immutable. Index once per monitor, not once per visible row/tick.
const monitorRows = new WeakMap<QuoteMonitor, Map<string, QuoteRow>>();

function currentRow(monitor: QuoteMonitor, id: string): QuoteRow | undefined {
  let rows = monitorRows.get(monitor);
  if (!rows) {
    rows = new Map();
    for (const row of monitor.rows) rows.set(row.instrument_id, row);
    monitorRows.set(monitor, rows);
  }
  return rows.get(id);
}

/** Transport permission is necessary, but never evidence of a fresh quote. */
export function quoteConnected(frame: Frame | null, instrument: Instrument, connected: boolean): boolean {
  const budget = frame?.budget;
  return connected && frame?.source.mode === 'live' && !!budget && budget.state === 'open'
    && budget.remaining_seconds > 0 && !Object.hasOwn(budget.blocked, instrument.venue);
}

function agedLane(lane: QuoteLane | null, elapsed: bigint, stale: bigint): QuoteLane | null {
  if (!lane) return null;
  const age = BigInt(lane.age_ns) + elapsed;
  if (age >= stale) return null;
  return elapsed === 0n ? lane : { ...lane, age_ns: age.toString() };
}

/** Browser residency can only expire native evidence, never make it current. */
export function quoteAt(row: QuoteRow | undefined, instrument: Instrument, monitor: QuoteMonitor, connected: boolean, receivedAt: number | null, now: number): QuoteRow | null {
  if (!row || row.instrument_id !== instrument.instrument_id || row.metadata_version !== instrument.metadata_version) return null;
  const current = currentRow(monitor, instrument.instrument_id);
  if (!current || current.metadata_version !== instrument.metadata_version || current.epoch !== row.epoch) return null;
  // Always use this frame's evidence, including when a caller retained an older
  // row from the same epoch. A new epoch never inherits the old epoch's lanes.
  row = current;
  if (!connected || receivedAt === null) {
    return { ...row, touch: null, context: null,
      state: row.state === 'current' ? 'unavailable' : row.state,
      reason: row.reason ?? (connected ? 'quote_age_unavailable' : 'quote_connection_unavailable') };
  }
  if (row.state === 'blocked' || row.state === 'unavailable' || row.state === 'recovering' || row.state === 'connecting') {
    return row.touch || row.context ? { ...row, touch: null, context: null } : row;
  }
  // Quantize after converting milliseconds: truncating milliseconds first would
  // incorrectly extend a lane's TTL by up to a millisecond.
  const elapsed = BigInt(Math.floor(Math.max(0, now - receivedAt) * 1_000_000));
  const stale = BigInt(monitor.stale_ns);
  const touch = row.state === 'current' ? agedLane(row.touch, elapsed, stale) : null;
  const context = agedLane(row.context, elapsed, stale);
  const expired = row.state === 'current' && !touch;
  if (!expired && touch === row.touch && context === row.context) return row;
  return { ...row, touch, context, state: expired ? 'stale' : row.state, reason: expired ? row.reason ?? 'stale' : row.reason };
}

function decimalParts(value: string): { integer: string; fraction: string; negative: boolean } {
  const match = /^([+-]?)(\d+)(?:\.(\d*))?$/.exec(value);
  if (!match) throw new TypeError('Expected a fixed-point decimal.');
  const integer = match[2]!.replace(/^0+/, '') || '0';
  const fraction = match[3] ?? '';
  const zero = integer === '0' && !/[1-9]/.test(fraction);
  return { integer, fraction, negative: match[1] === '-' && !zero };
}

/** Exact fixed-point ordering without Number conversion or powers-of-ten work. */
export function compareDecimal(a: string, b: string): number {
  const left = decimalParts(a), right = decimalParts(b);
  if (left.negative !== right.negative) return left.negative ? -1 : 1;
  const direction = left.negative ? -1 : 1;
  if (left.integer.length !== right.integer.length) return (left.integer.length < right.integer.length ? -1 : 1) * direction;
  if (left.integer !== right.integer) return (left.integer < right.integer ? -1 : 1) * direction;
  for (let i = 0, length = Math.max(left.fraction.length, right.fraction.length); i < length; i++) {
    const x = left.fraction[i] ?? '0', y = right.fraction[i] ?? '0';
    if (x !== y) return (x < y ? -1 : 1) * direction;
  }
  return 0;
}

/** A compact observation age, not exchange-to-screen latency. */
export function quoteAge(lane: QuoteLane | null): string {
  if (!lane) return '—';
  const ns = BigInt(lane.age_ns);
  if (ns > 0n && ns < 1_000_000n) return '<1 ms';
  if (ns < 1_000_000_000n) return `${ns / 1_000_000n} ms`;
  return `${ns / 1_000_000_000n}.${ns / 100_000_000n % 10n} s`;
}
