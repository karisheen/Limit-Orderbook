import { useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import type { KeyboardEvent, MouseEvent } from 'react';
import type { Instrument, QuoteRow } from '../api';
import { label, venueLabel } from '../format';
import { quoteOnlyInstrument, quoteOnlyReason, selectableInstrument } from '../instrument-metadata';
import { compareDecimal, quoteAge, quoteAt, quoteConnected } from '../quote-model';
import { useQuoteTime } from '../useQuoteTime';
import { VenueLogo } from '../orderflow/components/AssetLogo';
import { useNativeTerminal } from './NativeContext';
import './quote-ribbon.css';

function compareText(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

function primaryRank(ticker: string): number {
  return ticker === 'BTC' ? 0 : ticker === 'ETH' ? 1 : ticker === 'SOL' ? 2 : 3;
}

interface FocusIntent {
  id: string;
  sessionId: string;
  sourceId: string;
  scrollLeft: number;
}

function QuoteButton({ instrument, quote, selected, disabled, now, onSelect }: {
  instrument: Instrument; quote: QuoteRow | null; selected: boolean; disabled: boolean;
  now: number; onSelect: (id: string, event: MouseEvent<HTMLButtonElement>) => Promise<void>;
}) {
  const mid = quote?.state === 'current' ? quote.touch?.mid ?? null : null;
  // Never carry a movement baseline across a missing side.
  const comparableMid = quote?.touch?.bid !== undefined && quote.touch.ask !== undefined ? mid : null;
  const committedMovement = useRef<{ mid: string | null; direction: number; until: number } | null>(null);
  const movement = useMemo(() => {
    const previous = committedMovement.current;
    if (previous?.mid === comparableMid) return previous;
    return {
      mid: comparableMid,
      direction: comparableMid !== null && previous?.mid != null ? compareDecimal(comparableMid, previous.mid) : 0,
      until: now + 750,
    };
  }, [comparableMid, now]);
  // Commit the baseline without scheduling another render for every moving quote.
  // The existing shared quote clock expires the indicator; no row timers are needed.
  useLayoutEffect(() => { committedMovement.current = movement; }, [movement]);
  const direction = comparableMid !== null && now < movement.until ? movement.direction : 0;
  const movementLabel = direction > 0 ? 'Mid increased' : direction < 0 ? 'Mid decreased'
    : comparableMid === null ? 'Mid movement unavailable' : 'No recent mid movement indicator';
  const state = quote?.state ?? 'waiting';
  const quoteOnly = quoteOnlyInstrument(instrument);
  const market = quoteOnly ? 'Quotes only' : instrument.market_type === 'perpetual' ? 'Perp' : label(instrument.market_type);
  const ageOrState = mid !== null ? quoteAge(quote?.touch ?? null) : state === 'current' ? 'No touch' : label(state);
  return <button type="button" className="quote-ribbon-market"
    data-quote-id={instrument.instrument_id} data-quote-state={state}
    aria-label={`${quoteOnly ? 'Quotes only' : 'Select'} ${instrument.instrument_id}`} aria-pressed={selected} disabled={disabled || quoteOnly}
    aria-description={`${venueLabel(instrument.venue)} · ${market} · Mid ${mid ?? 'unavailable'} · ${ageOrState} · ${movementLabel}${quoteOnly ? ` · ${quoteOnlyReason}` : ''}`}
    title={`${instrument.instrument_id}${quoteOnly ? ` · ${quoteOnlyReason}` : ''}${quote?.reason ? ` · ${label(quote.reason)}` : ''}`}
    onClick={event => { if (!selected && !quoteOnly) void onSelect(instrument.instrument_id, event); }}>
    <span className="quote-ribbon-identity">
      <strong>{quoteOnly ? instrument.native_symbol : `${instrument.base.ticker}/${instrument.quote.ticker}`}</strong>
      <span className="quote-ribbon-market-type">{market}</span>
    </span>
    <span className="quote-ribbon-venue"><VenueLogo venue={instrument.venue} size={12} />{quoteOnly ? `Coinbase US perpetual · ${instrument.quote.ticker}` : venueLabel(instrument.venue)}</span>
    <span className="quote-ribbon-value">
      <span className="quote-ribbon-mid-label">Mid</span>
      <strong data-quote-mid data-direction={direction > 0 ? 'up' : direction < 0 ? 'down' : 'flat'}>{mid ?? '—'}</strong>
      <span className="quote-ribbon-direction" role="img" aria-label={movementLabel} title={movementLabel}>{direction > 0 ? '↑' : direction < 0 ? '↓' : '·'}</span>
      <span className="quote-ribbon-age">{ageOrState}</span>
    </span>
  </button>;
}

// Reveal only inside this rail, never scroll the chart or document ancestors.
function revealQuote(rail: HTMLDivElement, button: HTMLButtonElement): void {
  const viewport = rail.getBoundingClientRect();
  const target = button.getBoundingClientRect();
  const left = target.left < viewport.left ? target.left - viewport.left
    : target.right > viewport.right ? target.right - viewport.right : 0;
  if (left) rail.scrollBy({ left, behavior: 'instant' });
}

export function QuoteRibbon({ onOpen }: { onOpen: () => void }) {
  const { terminal, instruments, connected, selectInstrument } = useNativeTerminal();
  const { frame, frameReceivedAt } = terminal;
  const monitor = frame?.source.mode === 'live' ? frame.monitor : undefined;
  const now = useQuoteTime(!!monitor);
  const rail = useRef<HTMLDivElement>(null);
  const focusIntent = useRef<FocusIntent | null>(null);
  const instrumentById = useMemo(() => new Map(instruments.map(instrument => [instrument.instrument_id, instrument])), [instruments]);
  const rows = monitor?.rows;
  const rowsById = useMemo(() => new Map(rows?.map(row => [row.instrument_id, row])), [rows]);
  // Only membership/metadata changes sort the rail, never its quote clock or prices.
  const watchedIds = useMemo(() => rows?.map(row => row.instrument_id).join('\n') ?? '', [rows]);
  const markets = useMemo(() => watchedIds ? watchedIds.split('\n')
    .map(id => instrumentById.get(id)).filter((instrument): instrument is Instrument => !!instrument)
    .sort((a, b) => primaryRank(a.base.ticker) - primaryRank(b.base.ticker)
      || compareText(a.base.ticker, b.base.ticker) || compareText(a.venue, b.venue)
      || compareText(a.instrument_id, b.instrument_id)) : [], [watchedIds, instrumentById]);

  useEffect(() => {
    const cancelFocus = () => { focusIntent.current = null; };
    document.addEventListener('pointerdown', cancelFocus, true);
    window.addEventListener('blur', cancelFocus);
    return () => {
      document.removeEventListener('pointerdown', cancelFocus, true);
      window.removeEventListener('blur', cancelFocus);
    };
  }, []);

  useLayoutEffect(() => {
    const intent = focusIntent.current;
    const element = rail.current;
    if (!intent || !element) return;
    if (document.activeElement !== element || !connected
      || terminal.requestedInstrumentId !== intent.id
      || frame && (frame.session_id !== intent.sessionId || frame.source.id !== intent.sourceId || !monitor)) {
      focusIntent.current = null;
      return;
    }
    if (!frame || terminal.selectionPending || terminal.busy) return;
    focusIntent.current = null;
    if (frame.selection.instrument_id !== intent.id) return;
    const buttons = element.querySelectorAll<HTMLButtonElement>('button[data-quote-id]:not(:disabled)');
    for (let index = 0; index < buttons.length; index += 1) {
      const button = buttons[index]!;
      if (button.dataset.quoteId !== intent.id || button.getAttribute('aria-pressed') !== 'true') continue;
      element.scrollLeft = intent.scrollLeft;
      button.focus({ preventScroll: true });
      revealQuote(element, button);
      return;
    }
  }, [connected, frame, monitor, terminal.busy, terminal.requestedInstrumentId, terminal.selectionPending]);

  const selectFromRibbon = async (id: string, event: MouseEvent<HTMLButtonElement>) => {
    const candidate = instrumentById.get(id);
    if (!candidate || quoteOnlyInstrument(candidate)) return;
    const element = rail.current;
    // Park keyboard focus on the persistent rail, never retain quote rows across cutover.
    const intent: FocusIntent | null = event.detail === 0 && document.activeElement === event.currentTarget && element && frame
      ? { id, sessionId: frame.session_id, sourceId: frame.source.id, scrollLeft: element.scrollLeft } : null;
    focusIntent.current = intent;
    if (intent) element?.focus({ preventScroll: true });
    try {
      await selectInstrument(id);
    } finally {
      if (focusIntent.current === intent) focusIntent.current = null;
    }
  };

  const budgetCurrent = !!frame?.budget && frameReceivedAt !== null
    && frame.budget.remaining_seconds * 1000 > Math.max(0, now - frameReceivedAt);
  const scroll = (direction: number) => {
    const element = rail.current;
    if (element) element.scrollBy({ left: direction * Math.max(160, element.clientWidth * 0.75), behavior: 'instant' });
  };
  const showSelected = () => {
    const element = rail.current;
    const button = element?.querySelector<HTMLButtonElement>('button[data-quote-id][aria-pressed="true"]:not(:disabled)');
    if (!element || !button) return;
    button.focus({ preventScroll: true });
    revealQuote(element, button);
  };
  const navigate = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key) || event.altKey || event.ctrlKey || event.metaKey) return;
    const element = rail.current;
    if (!element) return;
    const buttons = element.querySelectorAll<HTMLButtonElement>('button[data-quote-id]:not(:disabled)');
    if (!buttons.length) return;
    const current = Array.prototype.indexOf.call(buttons, event.target) as number;
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1
      : Math.max(0, Math.min(buttons.length - 1, current + (event.key === 'ArrowRight' ? 1 : -1)));
    event.preventDefault();
    const button = buttons[index]!;
    button.focus({ preventScroll: true });
    revealQuote(element, button);
  };
  return <section className="quote-ribbon" aria-label="Monitored markets">
    <div className="quote-ribbon-controls">
      <button id="quote-monitor-trigger" type="button" className="quote-ribbon-open" aria-label="Open market monitor" onClick={onOpen}>
        <span>Monitor</span><span className="quote-ribbon-count">{monitor ? `${monitor.rows.length} / ${monitor.limit}` : 'Markets'}</span>
      </button>
      <div className="quote-ribbon-scroll-controls">
        <button type="button" aria-label="Scroll monitored markets left" onClick={() => scroll(-1)}>‹</button>
        <button type="button" className="quote-ribbon-selected" aria-label="Show selected market" title="Show selected market"
          disabled={!monitor || !connected || terminal.busy || terminal.selectionPending} onClick={showSelected}>◎</button>
        <button type="button" aria-label="Scroll monitored markets right" onClick={() => scroll(1)}>›</button>
      </div>
    </div>
    <div ref={rail} className="quote-ribbon-rail" onKeyDown={navigate}
      onFocus={event => {
        if (event.target === event.currentTarget) {
          // Do not trap Shift+Tab when it returns from a quote to the rail.
          const fromQuote = event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget);
          if (!focusIntent.current && !fromQuote) showSelected();
        } else if (event.target instanceof HTMLButtonElement) {
          revealQuote(event.currentTarget, event.target);
        }
      }}
      onBlurCapture={event => {
        if (event.relatedTarget !== event.currentTarget) focusIntent.current = null;
      }}
      tabIndex={0} role="group" aria-label="Market quotes; use Left and Right, Home or End to browse, Enter to select">
      {monitor && markets.map(instrument => {
        const row = rowsById.get(instrument.instrument_id);
        const quote = quoteAt(row, instrument, monitor,
          budgetCurrent && quoteConnected(frame, instrument, connected), frameReceivedAt, now);
        return <QuoteButton key={`${frame?.session_id}:${frame?.source.id}:${frame?.generation}:${instrument.instrument_id}:${instrument.metadata_version}:${row?.epoch}`}
          instrument={instrument} quote={quote} now={now}
          selected={!terminal.selectionPending && frame?.selection.instrument_id === instrument.instrument_id}
          disabled={!connected || terminal.busy || terminal.selectionPending || !selectableInstrument(instrument)}
          onSelect={selectFromRibbon} />;
      })}
      {!markets.length && <span className="quote-ribbon-empty">{terminal.selectionPending ? 'Connecting monitored markets' : monitor ? 'No monitored markets · open Monitor to choose' : 'Awaiting market monitor'}</span>}
    </div>
  </section>;
}
