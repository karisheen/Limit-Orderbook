import type { Frame, Instrument, Mode } from './api';

/** Subscription candidates are not evidence that a feed is fresh or connected. */
export function streamableInstrument(instrument: Instrument): boolean {
  return instrument.status === 'active' || instrument.status === 'unknown' && instrument.metadata_status === 'streaming_only';
}

/** Price monitoring is not admission to primary or analytical market scope. */
export function quoteOnlyInstrument(instrument: Instrument): boolean {
  return instrument.venue === 'coinbase' && instrument.api_family === 'advanced-cde' && instrument.market_type === 'perpetual';
}

export const quoteOnlyReason = 'Quotes only: this Coinbase US perpetual supports price monitoring, not primary or analytical selection';

export function selectableInstrument(instrument: Instrument): boolean {
  return streamableInstrument(instrument) &&
    instrument.data_access !== 'blocked' && instrument.data_access !== 'unsupported' && instrument.data_access !== 'unavailable';
}

/** Explain the requested identity's refusal; never resolve it to another product. */
export function instrumentSelectionRefusal(instrumentId: string, instrument: Instrument | undefined, mode: Mode): string | null {
  let reason: string;
  if (!instrument) reason = 'not listed in this source catalog';
  else if (mode !== 'live') return null;
  else if (quoteOnlyInstrument(instrument)) reason = quoteOnlyReason;
  else if (selectableInstrument(instrument)) return null;
  else if (instrument.data_access === 'blocked') reason = 'blocked: the provider declined data access';
  else if (instrument.data_access === 'unsupported') reason = 'unsupported: this provider does not support data access for this product';
  else if (!streamableInstrument(instrument)) reason = `listing status is ${instrument.status}`;
  else reason = 'data access is unavailable';
  return `Requested exact market ${instrumentId}: ${reason}. Choose an eligible exact market explicitly; no other primary was selected.`;
}

export function initialLiveInstrument(instruments: readonly Instrument[]): Instrument | undefined {
  return instruments.find(instrument =>
    instrument.instrument_id === 'kraken:spot-v2:spot:BTC/USD' &&
    selectableInstrument(instrument) && instrument.metadata_status === 'verified' &&
    instrument.status === 'active');
}

/** Only native session-pinned metadata can enable financial operations. */
export function metadataVerified(frame: Pick<Frame, 'selection'> | null): boolean {
  return !!frame?.selection.instrument_id && !!frame.selection.metadata_version && frame.selection.metadata_status === 'verified';
}

/** Retained native observations, not a freshness or execution-support guarantee. */
export function nativeReadinessEvidence(frame: Pick<Frame, 'selection' | 'book' | 'analytics'> | null) {
  const id = frame?.selection.instrument_id;
  return {
    bookObserved: !!id && frame?.book?.instrument_id === id,
    tradesObserved: !!id && frame?.analytics?.instrument_id === id &&
      frame.analytics.tape.some(print => !print.trade.is_subscription_history),
    metadataVerified: metadataVerified(frame),
  };
}

export function metadataNotice(frame: Pick<Frame, 'selection'> | null, instruments: readonly Instrument[]): string | null {
  if (!frame?.selection.instrument_id) return null;
  const pinned = frame.selection;
  const latest = instruments.find(instrument => instrument.instrument_id === pinned.instrument_id);
  const refreshed = latest?.metadata_status === 'verified' && latest.metadata_version !== pinned.metadata_version;
  const notice = pinned.metadata_status === 'streaming_only'
    ? 'Streaming-only metadata: exchange tick, lot and order limits are unverified. Cost estimates, comparison, proposed risk and paper orders are unavailable. Subscription candidacy does not establish data access or native book/trade receipt; read-only studies are not financial execution inputs.'
    : !metadataVerified(frame) ? 'Session metadata is unavailable; metadata-dependent financial operations are disabled.' : '';
  const refresh = refreshed ? 'Newer verified metadata is available. This session retains its pinned metadata while shared streams are in use. Close other sessions and stop recordings using this instrument, then reconnect or reselect to adopt the verified metadata.' : '';
  return [notice, refresh].filter(Boolean).join(' ') || null;
}
