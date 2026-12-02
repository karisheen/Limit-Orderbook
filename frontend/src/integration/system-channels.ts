import type { Frame, ProcessingObservation, SubscriptionStatus } from '../api';

/** Native aggregation pairs are already canonicalized by SubscriptionKey. */
export function nativeChannelKey(channel: SubscriptionStatus): string {
  const key = channel.key;
  return JSON.stringify([key.venue, key.api_family, key.instrument_id, key.channel, key.depth, key.aggregation, channel.stream_id]);
}

export function nativeChannelLabel(channel: SubscriptionStatus): string {
  const key = channel.key;
  return `${key.venue} / ${key.api_family} / ${key.instrument_id} / ${key.channel} / depth ${key.depth ?? 'unspecified'} / aggregation ${JSON.stringify(key.aggregation)} / stream ${channel.stream_id}`;
}

/** Transport-confirmed registry evidence is independent of analytical usability. */
export function channelEvidenceScope(frame: Frame | null, connected: boolean, usable: boolean) {
  const current = connected ? frame : null;
  return { frame: current, primaryFrame: usable ? current : null, registryFrame: current?.source.mode === 'live' ? current : null };
}

export function frameCollectionState(frame: Frame, channel: 'book' | 'trades'): 'missing' | 'empty' | 'observed' {
  const selected = frame.selection.instrument_id;
  if (channel === 'book') {
    const book = frame.book;
    if (!selected || !book || book.instrument_id !== selected) return 'missing';
    return book.bids.length || book.asks.length ? 'observed' : 'empty';
  }
  const analytics = frame.analytics;
  if (!selected || !analytics || analytics.instrument_id !== selected) return 'missing';
  return analytics.tape.length ? 'observed' : 'empty';
}

const stages = [
  ['Receive', 'receive_mono_ns'],
  ['Queue exit', 'queue_exit_mono_ns'],
  ['Decode start', 'decode_start_mono_ns'],
  ['Decode end', 'decode_end_mono_ns'],
  ['Validation end', 'validation_end_mono_ns'],
  ['Normalization', 'normalized_mono_ns'],
  ['Publish', 'publish_mono_ns'],
] as const;

export interface ProcessingStage {
  label: string;
  stampNs: string;
  elapsedNs: string;
  durationNs: string;
  /** Display geometry only, calculated after exact integer subtraction. */
  startPercent: number;
  widthPercent: number;
}

export type ProcessingWaterfall =
  | { status: 'unavailable' | 'invalid'; reason: string }
  | { status: 'measured'; clockId: string; ordinal: string; totalNs: string; stages: ProcessingStage[] };

function unsignedInteger(value: unknown): value is string {
  return typeof value === 'string' && /^\d+$/.test(value);
}

/** One completed observation is the only population; never join clocks or ordinals. */
export function processingWaterfall(observation: ProcessingObservation | null): ProcessingWaterfall {
  if (!observation) return { status: 'unavailable', reason: 'No completed raw-frame processing observation.' };
  if (!observation.clock_id?.trim()) return { status: 'unavailable', reason: 'Processing clock is missing.' };
  if (!unsignedInteger(observation.ingest_ordinal)) return { status: 'invalid', reason: 'Processing ordinal is missing or invalid.' };
  const stamps: bigint[] = [];
  for (const [label, key] of stages) {
    const value = observation[key];
    if (value == null || value === '') return { status: 'unavailable', reason: `${label} timestamp is missing.` };
    if (!unsignedInteger(value)) return { status: 'invalid', reason: `${label} timestamp is not an unsigned integer in ns.` };
    const stamp = BigInt(value);
    const previous = stamps[stamps.length - 1];
    if (previous !== undefined && stamp < previous) return { status: 'invalid', reason: `${label} precedes the prior stage: clock skew or out-of-order evidence. Durations unavailable.` };
    stamps.push(stamp);
  }
  const first = stamps[0]!;
  const total = stamps[stamps.length - 1]! - first;
  const percent = (value: bigint) => total === 0n ? 0 : Number(value * 10000n / total) / 100;
  return {
    status: 'measured', clockId: observation.clock_id, ordinal: observation.ingest_ordinal, totalNs: total.toString(),
    stages: stages.map(([label, key], index) => {
      const stamp = stamps[index]!;
      const previous = stamps[index - 1] ?? first;
      return { label, stampNs: observation[key], elapsedNs: (stamp - first).toString(), durationNs: (stamp - previous).toString(),
        startPercent: percent(previous - first), widthPercent: percent(stamp - previous) };
    }),
  };
}
