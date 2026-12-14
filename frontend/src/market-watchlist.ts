import type { Frame } from './api';
import { displayOnly } from './display-mode';

export const marketPinsKey = 'limit-orderbook.market-pins.v1';
export const defaultMarketPin = 'kraken:spot-v2:spot:BTC/USD';

let displayPins: readonly string[] = [defaultMarketPin];
const displayPinObservers = new Set<(ids: string[]) => void>();

/** Native identities outlive chart layouts and source changes; absence is not a listing. */
export function parseMarketPins(raw: string | null): string[] {
  if (raw === null) return [defaultMarketPin];
  try {
    const value: unknown = JSON.parse(raw);
    if (value && typeof value === 'object' && 'version' in value && value.version === 1 && 'ids' in value && Array.isArray(value.ids)) {
      return [...new Set(value.ids.filter((id): id is string => typeof id === 'string' && id.length > 0))];
    }
  } catch { /* Corrupt browser storage must not prevent browsing. */ }
  return [defaultMarketPin];
}

export function loadMarketPins(): string[] {
  if (displayOnly) return [...displayPins];
  try { return parseMarketPins(localStorage.getItem(marketPinsKey)); }
  catch { return [defaultMarketPin]; }
}

export function saveMarketPins(ids: readonly string[]): void {
  if (displayOnly) {
    displayPins = [...ids];
    for (const onChange of displayPinObservers) onChange(loadMarketPins());
    return;
  }
  localStorage.setItem(marketPinsKey, JSON.stringify({ version: 1, ids }));
}

/** Apply one intent to the shared set, not a tab's potentially stale snapshot. */
export function updateMarketPin(id: string, enabled: boolean, fallback: readonly string[]): { ids: string[]; persisted: boolean } {
  let ids: readonly string[] = fallback;
  let persisted = true;
  try { ids = displayOnly ? displayPins : parseMarketPins(localStorage.getItem(marketPinsKey)); }
  catch { persisted = false; }
  const next = enabled ? [...new Set([...ids, id])] : ids.filter(pin => pin !== id);
  if (persisted) {
    try { saveMarketPins(next); }
    catch { persisted = false; }
  }
  return { ids: next, persisted };
}

export function observeMarketPins(onChange: (ids: string[]) => void): () => void {
  if (displayOnly) {
    displayPinObservers.add(onChange);
    return () => { displayPinObservers.delete(onChange); };
  }
  const target = window;
  const changed = (event: StorageEvent) => {
    if (event.key !== marketPinsKey && event.key !== null) return;
    if (event.storageArea && event.storageArea !== localStorage) return;
    // Read the latest value: a queued storage event may already be superseded.
    onChange(loadMarketPins());
  };
  target.addEventListener('storage', changed);
  return () => target.removeEventListener('storage', changed);
}

export function observationAge(age: string | null): string {
  if (age === null || !/^\d+$/.test(age)) return 'age unknown';
  const ns = BigInt(age);
  if (ns < 1_000_000_000n) return '<1 s ago';
  if (ns < 60_000_000_000n) return `${ns / 1_000_000_000n} s ago`;
  if (ns < 3_600_000_000_000n) return `${ns / 60_000_000_000n} min ago`;
  return `${ns / 3_600_000_000_000n} h ago`;
}

type Readiness = NonNullable<Frame['market_readiness']>[number];

/** Browser time may only age a retained LIVE observation, never qualify it. */
export function displayedChannel(channel: Readiness['book'] | undefined, live: boolean, receivedAt: number | null, now: number): Readiness['book'] | undefined {
  if (!channel || !live || receivedAt === null || channel.age_ns === null || !/^\d+$/.test(channel.age_ns)) return channel;
  const elapsed = Math.max(0, now - receivedAt);
  const age = BigInt(channel.age_ns) + BigInt(Math.floor(elapsed * 1_000_000));
  const expired = age >= 5_000_000_000n;
  return { ...channel, age_ns: age.toString(), eligible: channel.eligible && !expired,
    state: channel.state === 'current' && channel.eligible && expired ? 'stale' : channel.state };
}

export function bookObservationDetails(book: Frame['book'] | undefined, channel: Readiness['book'] | undefined): string {
  if (book) return `Observed book mode ${book.quality.source_mode} · ${book.quality.coverage.full_depth ? 'full depth' : `${book.quality.coverage.retained_bid_levels} bid / ${book.quality.coverage.retained_ask_levels} ask levels retained`}`;
  return channel && channel.last_observed_mono_ns === null && !channel.eligible
    ? 'Book mode / depth not observed'
    : 'Book mode / depth details unavailable in this view';
}

export function channelObservation(channel: Readiness['book'] | undefined, kind: 'book' | 'trades', connected = true): string {
  const name = kind === 'book' ? 'Book' : 'Trades';
  if (!channel) return `${name} · not checked this session`;
  const observed = channel.last_observed_mono_ns !== null;
  const state = !connected ? observed ? 'stale · transport disconnected' : 'pending · transport disconnected'
    : channel.state === 'current' && !channel.eligible ? 'degraded' : channel.state;
  const degradedBook = channel.state === 'degraded' || channel.reasons.includes('rest_snapshot_fallback') || channel.state === 'current' && !channel.eligible;
  const last = kind === 'trades' ? 'last actual print' : degradedBook ? 'last degraded book observation'
    : channel.state === 'current' && channel.eligible ? 'last qualified book' : 'last book observation';
  return `${name} ${state} · ${observed ? `${last} ${observationAge(channel.age_ns)}` : kind === 'book' ? 'no qualified book yet' : 'waiting for first actual print'}`;
}

/** Presentation health is not channel evidence; a completed view can be retained without a readiness clock. */
export function channelPresentation(channel: Readiness['book'] | undefined, kind: 'book' | 'trades', {
  connected = true, unavailable = false, budgetUnavailable = false, healthReasons = [],
}: { connected?: boolean; unavailable?: boolean; budgetUnavailable?: boolean; healthReasons?: readonly string[] } = {}) {
  const name = kind === 'book' ? 'Book' : 'Trades';
  const completed = healthReasons.includes('last_completed_presentation');
  const busy = completed || healthReasons.includes('owner_busy');
  const observed = channel?.last_observed_mono_ns != null;
  const state = !connected ? 'disconnected' : budgetUnavailable ? 'unavailable' : busy ? 'busy' : unavailable ? 'unavailable'
    : !channel ? 'not-checked' : channel.state === 'current' && !channel.eligible ? 'degraded' : channel.state;
  const age = observed ? ` · ${observationAge(channel!.age_ns)}` : '';
  const summary = state === 'disconnected' ? 'transport disconnected'
    : budgetUnavailable ? 'unavailable · display budget'
    : state === 'busy' ? `presentation busy · ${completed ? 'retained view' : 'waiting for view'}`
    : state === 'not-checked' ? 'not checked'
    : state === 'waiting' && !observed ? kind === 'trades' ? 'waiting for first trade' : 'waiting for book'
    : state === 'stale' && kind === 'trades' && observed ? `stale · last actual print${age}`
    : `${state}${age}`;
  const detail = state === 'busy'
    ? `${name} presentation busy · ${completed ? 'last completed view retained' : 'waiting for a completed view'} · not freshly qualified`
    : state === 'disconnected' && completed
      ? `${name} transport disconnected · last completed view retained · not freshly qualified`
      : (unavailable || budgetUnavailable) && connected
        ? `${name} unavailable${budgetUnavailable ? ' · display budget' : ''} · current presentation not qualified${observed ? ` · last ${kind === 'trades' ? 'actual print' : 'book observation'} ${observationAge(channel!.age_ns)}` : ''}`
        : channelObservation(channel, kind, connected);
  return { state, summary, detail, retained: state !== 'current', eligible: state === 'current' && channel?.eligible === true };
}

type ObservationFrame = Pick<Frame, 'session_id' | 'generation' | 'source' | 'market_readiness' | 'book'>;

export interface RetainedChannelObservation {
  sessionId: string;
  sourceId: string;
  generation: string;
  clockId: string | null;
  observedMonoNs: string;
  ageNs: string | null;
  receivedAt: number | null;
}

export interface RetainedMarketObservation {
  book?: RetainedChannelObservation;
  trades?: RetainedChannelObservation;
  bookDetails?: string;
}

/** One mounted document owner, never pin storage or a subscription. No depth arrays are retained. */
export class MarketObservationMemory {
  private sessionId: string | null = null;
  private sourceId: string | null = null;
  private readonly observations = new Map<string, RetainedMarketObservation>();

  observe(frame: ObservationFrame | null, receivedAt: number | null): void {
    if (!frame || frame.source.mode !== 'live' || frame.session_id !== this.sessionId || frame.source.id !== this.sourceId) {
      this.observations.clear();
      this.sessionId = frame?.source.mode === 'live' ? frame.session_id : null;
      this.sourceId = frame?.source.mode === 'live' ? frame.source.id : null;
    }
    if (!frame || frame.source.mode !== 'live') return;
    for (const row of frame.market_readiness ?? []) {
      const qualifiedBook = row.book.state === 'current' && row.book.eligible &&
        !row.book.reasons.includes('rest_snapshot_fallback') && row.book.last_observed_mono_ns !== null;
      const actualPrint = row.trades.last_observed_mono_ns !== null;
      if (!qualifiedBook && !actualPrint) continue;
      const previous = this.observations.get(row.instrument_id);
      const observation: RetainedMarketObservation = { ...previous };
      const retain = (channel: Readiness['book']): RetainedChannelObservation => ({
        sessionId: frame.session_id, sourceId: frame.source.id, generation: frame.generation,
        clockId: channel.clock_id, observedMonoNs: channel.last_observed_mono_ns!,
        ageNs: channel.age_ns, receivedAt,
      });
      if (qualifiedBook) {
        observation.book = retain(row.book);
        observation.bookDetails = bookObservationDetails(
          frame.book?.instrument_id === row.instrument_id ? frame.book : undefined, row.book);
      }
      if (actualPrint) observation.trades = retain(row.trades);
      this.observations.delete(row.instrument_id);
      this.observations.set(row.instrument_id, observation);
      // Bound passive history independently of an arbitrarily large saved pin set.
      if (this.observations.size > 100) this.observations.delete(this.observations.keys().next().value!);
    }
  }

  get(frame: ObservationFrame | null, id: string): RetainedMarketObservation | undefined {
    return frame?.source.mode === 'live' && frame.session_id === this.sessionId && frame.source.id === this.sourceId
      ? this.observations.get(id) : undefined;
  }
}

/** Native age at measurement and browser elapsed time are separate clocks, not fresh eligibility. */
export function retainedChannelObservation(observation: RetainedChannelObservation | undefined, kind: 'book' | 'trades', now: number): string {
  const name = kind === 'book' ? 'Book' : 'Trades';
  if (!observation) return `${name} · no retained ${kind === 'book' ? 'qualified book' : 'actual print'} observation`;
  const elapsed = observation.receivedAt === null ? 'browser elapsed unavailable'
    : `browser elapsed ${Math.floor(Math.max(0, now - observation.receivedAt) / 1000)} s since receipt`;
  return `${name} · last ${kind === 'book' ? 'qualified book' : 'actual print'} · ${observationAge(observation.ageNs)} at native measurement · ${elapsed} · receive-monotonic reference ${observation.observedMonoNs} ns · clock ${observation.clockId ?? 'unknown'} · session ${observation.sessionId} · source ${observation.sourceId} · generation ${observation.generation} · historical only, not actionable`;
}
