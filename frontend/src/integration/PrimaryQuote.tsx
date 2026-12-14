import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import type { Metric, Reference } from '../api';
import { venueLabel } from '../format';
import { selectableInstrument } from '../instrument-metadata';
import { channelPresentation, displayedChannel, observationAge } from '../market-watchlist';
import { compareDecimal, quoteAt, quoteAge, quoteConnected } from '../quote-model';
import { useQuoteTime } from '../useQuoteTime';
import { useNativeTerminal } from './NativeContext';
import { FundingReference } from './FundingReference';

function sameReference(left: Reference | null, right: Reference): boolean {
  return !!left && left.session_id === right.session_id && left.clock_id === right.clock_id
    && left.ingest_ordinal === right.ingest_ordinal && left.event_index === right.event_index;
}

/** An explicit quote watch does not add analytical scope or replace the primary. */
function PrimaryMonitor({ available }: { available: boolean }) {
  const { terminal, instrument } = useNativeTerminal();
  const monitor = terminal.frame?.monitor;
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  const operation = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  if (!instrument || monitor?.rows.some(row => row.instrument_id === instrument.instrument_id)) return null;
  const reason = !available ? 'A current, authorized live display session is required.'
    : !selectableInstrument(instrument) ? 'Native listing is unavailable for monitoring.'
      : !monitor ? 'Quote monitoring is unavailable.'
        : monitor.rows.length >= monitor.limit ? `Quote capacity reached (${monitor.limit}). Stop monitoring another market first.`
          : pending ? 'Monitor request pending.' : null;
  const watch = async () => {
    if (reason || operation.current || !monitor) return;
    operation.current = true;
    setPending(true);
    setMessage('');
    try {
      const confirmed = await terminal.watch([...monitor.rows.map(row => row.instrument_id), instrument.instrument_id]);
      if (mounted.current) setMessage(confirmed ? 'Quote monitor confirmed; context freshness remains independent.'
        : 'Monitor not confirmed. Inspect the session message; no automatic retry.');
    } catch {
      if (mounted.current) setMessage('Monitor unavailable. No automatic retry.');
    } finally {
      operation.current = false;
      if (mounted.current) setPending(false);
    }
  };
  return <span className="hero-monitor-action">
    <button type="button" disabled={!!reason} title={reason ?? 'Add only this exact primary to quote monitoring, within the existing display caps. No analytical scope is added.'}
      onClick={() => { void watch(); }}>Monitor</button>
    {message && <span role="status">{message}</span>}
  </span>;
}

/** Native trade and depth are independent evidence; ticker context never replaces either. */
export function PrimaryQuote({ children }: { children: ReactNode }) {
  const { terminal, instrument, usable, connected } = useNativeTerminal();
  const { frame, frameReceivedAt } = terminal;
  const now = useQuoteTime(true);
  const elapsed = frameReceivedAt === null ? Infinity : Math.max(0, now - frameReceivedAt);
  const budget = frame?.budget;
  const primary = !!instrument && frame?.selection.instrument_id === instrument.instrument_id
    && frame.selection.metadata_version === instrument.metadata_version
    && instrument.metadata_status === 'verified'
    && (!terminal.requestedInstrumentId || terminal.requestedInstrumentId === instrument.instrument_id);
  const available = primary && usable && !terminal.busy && !!instrument
    && quoteConnected(frame, instrument, connected) && !!budget && budget.remaining_seconds * 1000 > elapsed;
  const readiness = frame?.market_readiness?.find(row => row.instrument_id === instrument?.instrument_id && row.role === 'primary');
  const trades = displayedChannel(readiness?.trades, true, frameReceivedAt, now);
  const book = displayedChannel(readiness?.book, true, frameReceivedAt, now);
  const analytics = frame?.analytics?.instrument_id === instrument?.instrument_id ? frame?.analytics : null;
  const tape = analytics?.tape;
  const latest = useMemo(() => {
    if (tape) for (let index = tape.length - 1; index >= 0; index--) {
      const print = tape[index]!;
      if (!print.trade.is_subscription_history) return print;
    }
    return null;
  }, [tape]);
  const lastReady = available && trades?.eligible && trades.state === 'current' && trades.age_ns !== null
    && latest?.asof.clock_id === trades.clock_id
    && latest?.asof.receive_mono_ns === trades.last_observed_mono_ns;
  const last = lastReady ? latest?.trade.price ?? null : null;
  const touchReady = available && frame?.health.ready && book?.eligible && book.state === 'current'
    && book.age_ns !== null && !!frame.book && frame.book.instrument_id === instrument?.instrument_id
    && (!frame.book.metadata_version || frame.book.metadata_version === instrument?.metadata_version);
  const nativeMetric = (name: string): Metric | undefined => {
    if (!touchReady || !frame?.book || !instrument) return undefined;
    return analytics?.metrics.find(metric => metric.name === name && metric.eligibility.eligible
      && metric.instrument_id === instrument.instrument_id && metric.venue === instrument.venue
      && sameReference(metric.asof, frame.book!.asof));
  };
  const bidMetric = nativeMetric('best_bid');
  const askMetric = nativeMetric('best_ask');
  const validTouch = bidMetric?.value != null && askMetric?.value != null
    && compareDecimal(bidMetric.value, askMetric.value) <= 0;
  const bid = validTouch ? bidMetric.value : null;
  const ask = validTouch ? askMetric.value : null;
  const spread = validTouch ? nativeMetric('spread_native')?.value ?? null : null;
  const mid = validTouch ? nativeMetric('mid')?.value ?? null : null;
  const monitor = frame?.monitor;
  const row = instrument && monitor ? quoteAt(
    monitor.rows.find(item => item.instrument_id === instrument.instrument_id), instrument, monitor,
    !!available, frameReceivedAt, now,
  ) : null;
  const context = row?.context;
  const hasContext = instrument?.market_type === 'perpetual' || context?.mark !== undefined
    || context?.oracle !== undefined || context?.index !== undefined;
  const quote = instrument?.quote.ticker ?? 'Unknown unit';
  const hlDefault = primary && instrument?.venue === 'hyperliquid' && instrument.api_family === 'info'
    && instrument.market_type === 'perpetual' && instrument.dex_namespace === 'default';
  const owner = `${frame?.session_id}:${frame?.generation}:${instrument?.instrument_id}:${instrument?.metadata_version}`;
  const presentation = { connected, unavailable: !available, healthReasons: frame?.health.reasons };
  const tradePresentation = channelPresentation(trades, 'trades', presentation);
  const bookPresentation = channelPresentation(book, 'book', presentation);

  return <section className="hero hero-native" aria-label="Session statistics" tabIndex={0}>
    <div className="hero-main" tabIndex={0} role="group" aria-label="Native last actual trade"
      title="Latest admitted non-history trade for the selected native market. Age uses native receive observation plus browser residency, not exchange-to-screen latency.">
      <span className="hero-last-label">Last trade</span>
      <span className="hero-price-value">{last ?? '—'} <small>{quote}</small></span>
      <span className="hero-freshness" data-state={last ? 'current' : tradePresentation.state} title={tradePresentation.detail}>{last ? observationAge(trades?.age_ns ?? null) : tradePresentation.state === 'current' ? 'trade unavailable' : tradePresentation.summary}</span>
    </div>
    <div className="hero-primary-actions">
      {primary && frame?.source.display_only && <PrimaryMonitor key={owner} available={!!available} />}
      {hlDefault && frame?.source.display_only && frame.source.mode === 'live' && frame.source.perpfinder === true &&
        <FundingReference key={owner} available={!!available && !Object.hasOwn(budget?.blocked ?? {}, 'perpfinder')} nativeContext={context ?? null} />}
    </div>
    <div className="hero-touch" tabIndex={0} role="group"
      aria-label={`Native primary touch${instrument ? `: ${venueLabel(instrument.venue)} ${instrument.native_symbol}` : ''}${validTouch ? '' : '; touch unavailable'}`}>
      <span className="hero-touch-side" data-side="bid"><span>Bid</span><strong>{bid ?? '—'}</strong></span>
      <span className="hero-touch-side" data-side="ask"><span>Ask</span><strong>{ask ?? '—'}</strong></span>
      <span className="hero-touch-side" data-side="spread"><span>Spread</span><strong>{spread ?? '—'}</strong></span>
      <span className="hero-touch-side" data-side="mid"><span>Mid</span><strong>{mid ?? '—'}</strong></span>
      <small>{quote}</small>
      <span className="hero-freshness" data-state={validTouch ? 'current' : bookPresentation.state} title={`${bookPresentation.detail}. Age of qualified native book evidence, including browser residency`}>{validTouch ? observationAge(book?.age_ns ?? null) : bookPresentation.state === 'current' ? 'touch unavailable' : bookPresentation.summary}</span>
    </div>
    {hasContext && <div className="hero-context" role="group" aria-label="Separate venue reference prices" tabIndex={0}>
      {(['mark', 'oracle'] as const).map(name => <span className="hero-context-price" key={name}>
        <span>{name === 'mark' ? 'Mark' : 'Oracle'}</span><strong>{context?.[name] ?? '—'}</strong><small>{quote}</small>
      </span>)}
      {instrument?.market_type === 'perpetual' && <>
        <span className="hero-context-price"><span>Funding rate (native)</span><strong>{context?.funding ?? '—'}</strong></span>
        <span className="hero-context-price"><span>Open interest</span><strong>{context?.open_interest ?? '—'}</strong><small>{instrument.base.ticker} (base)</small></span>
      </>}
      <span className="hero-freshness" title={`Independent native context observation age; not book/trade age or exchange-to-screen latency. Missing values stay unavailable.${row?.reason ? ` ${row.reason}` : ''}`}>{context ? quoteAge(context) : 'context unavailable'}</span>
      <span className="hero-context-price"><span>Index</span><strong>{context?.index ?? '—'}</strong><small>{quote}</small></span>
      {instrument?.market_type === 'perpetual' && <>
        <span className="hero-context-price"><span>Day volume (native notional)</span><strong>{context?.day_notional_volume ?? '—'}</strong></span>
        {hlDefault && <span className="hero-context-price" title="Documented Hyperliquid payment frequency, not an inferred rate interval or a next-payment countdown."><span>Funding payment</span><strong>Every 1h (documented)</strong></span>}
      </>}
    </div>}
    {children}
  </section>;
}
