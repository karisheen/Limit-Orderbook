import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { ControlRequest, Destination } from '../navigation/commands';
import '../navigation/session.css';
import { label, milliseconds, venueLabel } from '../format';
import { searchPickerGroups } from '../picker-search';
import { terminalDiagnosticReasons, terminalIncidents, terminalSourceLabel } from '../terminal-incident';
import { Details, Empty, Panel, Reasons, Value } from '../WorkflowUI';
import { ReplayControls } from './NativeWidgets';
import { NativeRecording } from './NativeRecording';
import { useNativeTerminal } from './NativeContext';
import { metadataNotice, nativeReadinessEvidence, selectableInstrument } from '../instrument-metadata';
import type { ReplaySeekIntent } from './replay-position';

const instrumentPageSize = 100;
const abbreviateCaptureLabel = (value: string) => value.replace(/\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b/gi, id => `${id.slice(0, 8)}…`);

export function NativeControls({ destination, navigate, pageHost, request, captureDocketHost, docketOpen, onToggleDocket, seekIntent }: {
  destination: Destination;
  navigate: (destination: Destination) => void;
  pageHost: HTMLElement | null;
  request: ControlRequest | null;
  captureDocketHost: (host: HTMLElement | null) => void;
  docketOpen: boolean;
  onToggleDocket: () => void;
  seekIntent: ReplaySeekIntent | null;
}) {
  const { terminal, preferences: p, updatePreferences: update, instrument: selected, instruments, connected, usable,
    selectInstrument: selectContextInstrument, selectSource: changeSource, workspace } = useNativeTerminal();
  const { catalog, frame } = terminal;
  const sourceLabel = terminalSourceLabel(frame?.source);
  const sourceTitle = frame ? `${frame.source.label} · ${frame.source.id}` : undefined;
  const syntheticOptions = sourceLabel === 'Synthetic demo' ? 'Demo options' : `${sourceLabel} options`;
  const syntheticPlayLabel = `Play ${sourceLabel.toLowerCase()}`;
  const { storageError } = workspace;
  const capabilityNotice = metadataNotice(frame, instruments);
  const evidence = nativeReadinessEvidence(frame);
  const [query, setQuery] = useState('');
  const [venue, setVenue] = useState('');
  const [quote, setQuote] = useState('');
  const [market, setMarket] = useState('');
  const [instrumentPage, setInstrumentPage] = useState(0);
  const controls = useRef<HTMLElement | null>(null);
  const search = useRef<HTMLInputElement | null>(null);
  const watchlist = useRef<HTMLDetailsElement | null>(null);
  const diagnostics = useRef<HTMLDetailsElement | null>(null);
  const sourceInspector = useRef<HTMLDetailsElement | null>(null);
  const focusDiagnostics = useRef(false);
  const handledRequest = useRef<ControlRequest | null>(null);
  const sourceConfiguration = useRef<HTMLDetailsElement | null>(null);
  const capturePage = useRef<HTMLElement | null>(null);
  const transportHeading = useRef<HTMLHeadingElement | null>(null);
  const [captureTransportHost, setCaptureTransportHost] = useState<HTMLElement | null>(null);
  const sourceId = frame?.source.id;
  const choices = useMemo(() => ({
    venues: [...new Set(instruments.map(item => item.venue))].sort(),
    quotes: [...new Map(instruments.map(item => [item.quote.asset_id, item.quote])).values()],
    markets: [...new Set(instruments.map(item => item.market_type))],
    cohorts: [...new Map(instruments.map(item => [JSON.stringify([item.quote.asset_id, item.market_type]), item])).entries()],
  }), [instruments]);
  const filtered = useMemo(() => {
    const options = instruments.filter(item => (!venue || item.venue === venue) && (!quote || item.quote.asset_id === quote) && (!market || item.market_type === market))
      .map(item => ({ label: item.native_symbol, keywords: [item.instrument_id, item.venue, venueLabel(item.venue), item.base.ticker, item.quote.ticker, item.market_type].join(' '), instrument: item }));
    return searchPickerGroups(options, query).flatMap(group => group.options.map(option => option.instrument));
  }, [instruments, venue, quote, market, query]);
  const pageCount = Math.max(1, Math.ceil(filtered.length / instrumentPageSize));
  const page = Math.min(instrumentPage, pageCount - 1);
  const pageInstruments = filtered.slice(page * instrumentPageSize, (page + 1) * instrumentPageSize);
  useEffect(() => { setInstrumentPage(0); }, [query, venue, quote, market, sourceId]);
  const closeDetails = useCallback((details: HTMLDetailsElement, restoreFocus = false) => {
    details.open = false;
    if (details === watchlist.current) update({ leftOpen: false });
    if (restoreFocus) details.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
  }, [update]);
  useEffect(() => {
    const root = controls.current;
    if (!root) return;
    // Only floating disclosures dismiss on departure. Inline diagnostics and
    // nested workspace/metadata disclosures retain their state.
    const popovers = '.native-controls-toolbar > details[open], .source-inspector[open], .session-incident[open]';
    const dismissOutside = (event: PointerEvent | FocusEvent) => {
      if (!(event.target instanceof Node)) return;
      for (const details of root.querySelectorAll<HTMLDetailsElement>(popovers)) {
        if (!details.contains(event.target)) closeDetails(details, event.type === 'pointerdown' && details.contains(document.activeElement));
      }
    };
    const exclusive = (event: Event) => {
      const opened = event.target;
      if (!(opened instanceof HTMLDetailsElement) || !opened.matches(popovers)) return;
      for (const details of root.querySelectorAll<HTMLDetailsElement>(popovers)) {
        if (details !== opened) closeDetails(details);
      }
    };
    document.addEventListener('pointerdown', dismissOutside, true);
    document.addEventListener('focusin', dismissOutside);
    root.addEventListener('toggle', exclusive, true);
    return () => {
      document.removeEventListener('pointerdown', dismissOutside, true);
      document.removeEventListener('focusin', dismissOutside);
      root.removeEventListener('toggle', exclusive, true);
    };
  }, [closeDetails]);
  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
      const target = event.target;
      if (event.key === 'Escape') {
        const disclosure = target instanceof Element ? target.closest<HTMLDetailsElement>('details[open]') : null;
        if (disclosure && controls.current?.contains(disclosure)) { event.preventDefault(); closeDetails(disclosure, true); }
        return;
      }
      if (target instanceof Element && target.closest('input,select,textarea,button,[contenteditable]:not([contenteditable="false"]),[role="textbox"],[role="dialog"],[role="menu"]')) return;
      if (event.key === '/') {
        event.preventDefault(); update({ leftOpen: true });
        if (watchlist.current) watchlist.current.open = true;
        search.current?.focus();
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [update, closeDetails]);
  useEffect(() => {
    if (request?.control !== 'instrument' || handledRequest.current === request) return;
    handledRequest.current = request;
    update({ leftOpen: true });
    if (watchlist.current) watchlist.current.open = true;
    search.current?.focus({ preventScroll: true });
  }, [request, update]);
  useEffect(() => {
    if (!request || handledRequest.current === request) return;
    if (request.control === 'source' && sourceConfiguration.current) {
      sourceConfiguration.current.open = true;
      sourceConfiguration.current.querySelector<HTMLSelectElement>('[aria-label="Data source"]')?.focus({ preventScroll: true });
      handledRequest.current = request;
    } else if (destination === 'capture' && capturePage.current && !capturePage.current.hidden) {
      const target = request.control === 'recordings'
        ? capturePage.current.querySelector<HTMLInputElement>('[aria-label="Search recordings"]')
        : request.control === 'transport' ? transportHeading.current : null;
      if (!target) return;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: 'nearest' });
      handledRequest.current = request;
    }
  }, [request, destination, pageHost, captureTransportHost]);
  useEffect(() => {
    if (destination !== 'system' || !diagnostics.current) return;
    diagnostics.current.open = true;
    if (focusDiagnostics.current) {
      diagnostics.current.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
      focusDiagnostics.current = false;
    }
  }, [destination, pageHost]);
  const showDiagnostics = () => {
    focusDiagnostics.current = true;
    navigate('system');
    if (destination === 'system' && diagnostics.current) {
      diagnostics.current.open = true;
      diagnostics.current.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
      focusDiagnostics.current = false;
    }
  };
  const liveSource = catalog?.sources.find(source => source.mode === 'live' && source.status === 'ready');
  const { selectedReasons: qualityReasons, providerReasons } = terminalDiagnosticReasons(frame);
  const incidents = terminalIncidents({ terminalError: terminal.error, frameError: frame?.error ?? null,
    catalogError: terminal.catalogError, storageError, connection: terminal.connection, status: frame?.status ?? null,
    ready: frame?.health.ready ?? false, qualityReasons, source: frame?.source ?? null });
  const incident = incidents[0];
  const incidentHint = incident?.recovery === 'wait'
    ? incident.id === 'catalog' ? 'Retrying automatically · current session retained' : 'Reconstruction in progress'
    : incident?.recovery === 'storage' ? 'Settings remain in memory; allow browser storage to persist.' : '';
  const openDetails = (details: HTMLDetailsElement | null) => {
    if (!details) return;
    details.open = true;
    details.querySelector<HTMLElement>(':scope > summary')?.focus();
  };
  const providerDiagnostics = <details className="all-provider-diagnostics"><summary>All-provider availability diagnostics</summary>
    <p className="caption">Provider-wide discovery and availability, not selected-market health. An unavailable provider does not establish failure of the selected book or trade stream.</p>
    <p className="caption">HTTP 451 means the provider reports unavailability for legal reasons. HTTP 403 means the provider refused access. Neither response alone identifies your location or a more specific cause; inspect the raw provider response below.</p>
    <Details title="Raw all-provider reasons · current live source" value={providerReasons} />
    <Details title="Available source descriptors & raw provider reasons" value={catalog?.sources ?? []} />
  </details>;
  return <><section ref={controls} className="native-controls native-surface" aria-label="Native session controls">
    <div className="native-controls-toolbar">
      <details ref={sourceConfiguration} className="workspace-configuration"><summary>Source / workspace</summary><div className="workspace-configuration-body">
      <label className="source-control">Source<select aria-label="Data source" title={frame?.source.label} value={frame?.source.id ?? p.source?.id ?? ''} disabled={!catalog} onChange={event => { const source = catalog?.sources.find(item => item.id === event.target.value); if (source?.status === 'ready') changeSource(source); }}>{!frame && <option value="">Choose source…</option>}{catalog?.sources.map(source => <option key={source.id} value={source.id} disabled={source.status !== 'ready'} title={[source.label, ...source.reasons].join('; ')}>{abbreviateCaptureLabel(source.label)} · {source.mode} · {source.status}{source.synthetic ? ' · SYNTHETIC' : ''}{source.reasons.length ? ` · ${source.reasons.join('; ')}` : ''}</option>)}</select></label>
      </div></details>
      <span className="status muted" title="Transport connection only; source readiness and pane freshness are separate.">Transport: {terminal.connection}</span><button onClick={terminal.reconnect} aria-label="Reconnect terminal">Reconnect</button>
      <button aria-label="Open System diagnostics" onClick={showDiagnostics}>Diagnostics</button>
      <details ref={watchlist} open={p.leftOpen} onToggle={event => { if (event.currentTarget.open !== p.leftOpen) update({ leftOpen: event.currentTarget.open }); }}><summary>Watchlist</summary><div className="native-control-body">
        <label>Search instruments<input ref={search} aria-label="Search instruments" aria-controls="instrument-results" placeholder="Symbol, venue, quote…" type="search" value={query} onChange={event => setQuery(event.target.value)} /></label>
      <div id="instrument-results" className="native-watchlist"><Panel title="Instruments" extra={<span className="muted">{filtered.length}</span>}>
        <div className="instrument-filters">
          <select aria-label="Filter venue" value={venue} onChange={event => setVenue(event.target.value)}><option value="">All venues</option>{choices.venues.map(value => <option key={value} value={value}>{venueLabel(value)}</option>)}</select>
          <select aria-label="Filter quote" value={quote} onChange={event => setQuote(event.target.value)}><option value="">All exact quote assets</option>{choices.quotes.map(asset => <option key={asset.asset_id} value={asset.asset_id}>{asset.ticker} · {asset.asset_id}</option>)}</select>
          <select aria-label="Filter market" value={market} onChange={event => setMarket(event.target.value)}><option value="">All markets</option>{choices.markets.map(value => <option key={value}>{value}</option>)}</select>
      <label className="cohort-control">Cohort<select aria-label="Native cohort" value={quote && market ? JSON.stringify([quote, market]) : quote || market ? 'custom' : ''} onChange={event => { const [nextQuote, nextMarket] = event.target.value ? JSON.parse(event.target.value) as [string, string] : ['', '']; setQuote(nextQuote); setMarket(nextMarket); update({ leftOpen: true }); }}><option value="">All native cohorts</option>{(quote || market) && !(quote && market) && <option value="custom" disabled>Custom filters</option>}{choices.cohorts.map(([value, item]) => <option key={value} value={value}>{item.quote.ticker} · {item.market_type} · {item.quote.asset_id}</option>)}</select></label>
        </div>
        <div className="instrument-list scroll" key={JSON.stringify([sourceId, query, venue, quote, market, page])}>{!filtered.length ? <Empty>{catalog ? 'No exact instruments match these filters.' : 'Loading instrument catalog…'}</Empty> : pageInstruments.map(item => <button className={`instrument ${item.instrument_id === frame?.selection.instrument_id ? 'selected' : ''}`} key={item.instrument_id} title={item.instrument_id} data-instrument-id={item.instrument_id} aria-pressed={item.instrument_id === frame?.selection.instrument_id} disabled={terminal.busy || !connected || frame?.status === 'seeking' || frame?.source.mode === 'live' && !selectableInstrument(item)} onClick={() => { if (watchlist.current) closeDetails(watchlist.current, true); void selectContextInstrument(item.instrument_id); }}><span><strong>{item.native_symbol}</strong><small>{venueLabel(item.venue)}</small></span><span><small>{item.market_type} · {item.quote.ticker}</small><small>{item.data_access === 'blocked' ? 'Data blocked' : selectableInstrument(item) ? 'Catalog candidate' : item.status} · {item.metadata_status === 'verified' ? 'catalog verified' : 'metadata unverified'}</small></span></button>)}</div>
        {pageCount > 1 && <nav className="panel-toolbar" aria-label="Instrument pages"><button aria-label="Previous instrument page" disabled={page === 0} onClick={() => setInstrumentPage(page - 1)}>Prev</button><span>{page + 1} / {pageCount} · {instrumentPageSize}/page</span><button aria-label="Next instrument page" disabled={page + 1 >= pageCount} onClick={() => setInstrumentPage(page + 1)}>Next</button></nav>}
      </Panel></div>
      </div></details>
    </div>
    <div className="source-banner"><strong title={sourceTitle}>{frame ? sourceLabel.toUpperCase() : 'CONNECTING'}</strong><span className={`source-readiness ${evidence.bookObserved && frame?.health.ready && usable ? 'positive' : 'warning'}`} title={`Selected native book only; not trade-stream readiness or execution support. ${qualityReasons.join('; ')}`}>{!usable ? 'Book unavailable' : !evidence.bookObserved ? 'Book unobserved' : !frame?.health.ready ? 'Book observed · degraded' : frame.book?.quality.coverage.full_depth ? 'Book observed' : 'Book observed · bounded'}</span><span className="source-state">{label(frame?.status ?? 'loading')}</span>
      {incident && <details className="session-incident"><summary className={incident.severity} title={incident.message}><span role={incident.severity === 'error' ? 'alert' : 'status'}>{incident.id === 'synthetic' ? syntheticOptions : `${label(incident.severity)} · ${incident.message}`}</span></summary><div className={`terminal-incident session-popover ${incident.severity}`} role={incident.severity === 'error' ? 'alert' : 'status'} data-testid="terminal-incident" data-incident={incident.id}>
        <span className="incident-message"><span>{incident.message}</span>{incidentHint && <span className="muted"> · {incidentHint}</span>}</span>
        {incident.recovery === 'reconnect' && <button onClick={terminal.reconnect}>Reconnect</button>}
        {incident.recovery === 'source' && <button onClick={() => openDetails(sourceInspector.current)}>Inspect source</button>}
        {incident.recovery === 'synthetic' && <>
          <button aria-label={syntheticPlayLabel} title={syntheticPlayLabel} disabled={terminal.busy || !connected || frame?.status !== 'paused'} onClick={() => void terminal.replay('play')}>{sourceLabel === 'Synthetic demo' ? 'Play demo' : syntheticPlayLabel}</button>
          {liveSource ? <button aria-label="Switch to public live data" title="Switch to public live data" disabled={terminal.busy} onClick={() => changeSource(liveSource)}>Public live data</button>
            : <button aria-label="Inspect live availability" title="Inspect live availability" onClick={() => openDetails(sourceInspector.current)}>Live availability</button>}
        </>}
        <button onClick={() => { if (controls.current) for (const detail of controls.current.querySelectorAll<HTMLDetailsElement>('details[open]')) closeDetails(detail); showDiagnostics(); }}>Diagnostics{incidents.length > 1 ? ` (${incidents.length})` : ''}</button>
      </div></details>}
      <details ref={sourceInspector} className="source-inspector"><summary>Source &amp; instrument details</summary><div className="source-inspector-body">
        <p className="caption">Limit Orderbook · exact public-market workstation</p>
        {terminal.preferenceNotice && <p role="status" className="caption" data-testid="source-preference-notice">{terminal.preferenceNotice}</p>}
        <p>{frame?.source.recording ? 'Recorded source · playback provenance, not active capture' : 'Source provenance is separate from active recording.'} Inspect capture ownership in <button onClick={() => { if (sourceInspector.current) closeDetails(sourceInspector.current, true); navigate('capture'); }}>Capture &amp; Replay</button>.</p>
        <p className="caption">{frame?.source.label ?? 'Opening independent session'}</p>
        <p className="source-state">{evidence.tradesObserved ? 'Trades observed' : 'Trades unobserved'} · {evidence.metadataVerified ? 'Metadata verified · pinned' : 'Metadata unverified · pinned'}</p>
        {capabilityNotice && <p className="caption warning">{capabilityNotice}</p>}
        <p className="caption">Selected-market evidence reasons</p>
        <p className="caption">Catalog symbols are subscription candidates, not received data. Book and trade observations are independent, retained evidence, not freshness guarantees. Verified session-pinned metadata does not guarantee financial support. Aggregate charts and studies are indicative, never execution inputs; costs and paper target the exact native primary.</p>
        <div data-testid="selected-market-reasons">{qualityReasons.length ? <Reasons reasons={qualityReasons} /> : <p className="caption">No selected-market quality reasons reported.</p>}</div>
        {frame?.book && <p className="caption" data-testid="native-depth">Native retained depth: {frame.book.quality.coverage.retained_bid_levels} bid / {frame.book.quality.coverage.retained_ask_levels} ask levels · frame shows {frame.book.bids.length} / {frame.book.asks.length}. Grouped DOM and chart rows are presentation buckets, not a count of individual orders.</p>}
        <dl className="metadata"><dt>Native feed mode</dt><dd>{frame?.book?.quality.source_mode ?? 'Awaiting evidence'}</dd><dt>Recorded source mode</dt><dd>{frame?.book?.quality.recorded_source_mode ?? '—'}</dd><dt>Capture complete</dt><dd>{frame?.book ? String(frame.book.quality.capture_complete) : 'Unknown'}</dd><dt>Coverage</dt><dd>{frame?.book?.quality.coverage.full_depth ? 'Full depth' : 'Bounded / unknown outside scope'}</dd><dt>Source state</dt><dd>{frame?.source.status ?? 'Loading'}</dd><dt>Settlement</dt><dd>{selected?.settlement?.ticker ?? 'None declared'}</dd><dt>Tick / lot</dt><dd><Value value={selected?.tick_size} /> / <Value value={selected?.lot_size} /></dd><dt>Execution access</dt><dd>{selected?.execution_access ?? 'Unknown'}</dd></dl>
        {frame?.book && (frame.book.presentation.bids_omitted > 0 || frame.book.presentation.asks_omitted > 0) && <p className="caption">Frame carries the first {frame.book.presentation.depth_limit} levels per side. Native reconstruction, grouped ladder and cost walks retain full source depth.</p>}
        <Details title="Exact instrument metadata" value={selected ?? null} /><Details title="Source & capture descriptor" value={frame?.source ?? null} />
        <Details title="Session-pinned metadata identity" value={frame?.selection ?? null} />
        {providerDiagnostics}
        <Details title={`Live ingestion evidence · ${frame?.telemetry.ingestion.length ?? 0} streams`} value={frame?.telemetry.ingestion ?? []} />
        <Details title="All terminal incidents and exact causes" value={{ incidents, selectedMarketReasons: qualityReasons }} />
      </div></details>
    </div>
    {capabilityNotice && <button className="session-warning warning" title={capabilityNotice} data-testid="metadata-capability-notice" onClick={() => openDetails(sourceInspector.current)}><span role="status">{capabilityNotice}</span></button>}
    {storageError && incident?.id !== 'storage' && <button className="session-warning warning" title={storageError} onClick={showDiagnostics}>{storageError}</button>}
    {terminal.error && terminal.error !== incident?.message && <span className="session-warning error" title={terminal.error} role="alert">{terminal.error}</span>}
    {frame?.error && frame.error !== incident?.message && <span className="session-warning error" title={frame.error} role="alert">{frame.error}</span>}
    <ReplayControls frame={frame} busy={terminal.busy || !connected} replay={terminal.replay}
      captureHost={destination === 'capture' ? captureTransportHost : null}
      seekIntent={destination === 'capture' && captureTransportHost ? seekIntent : null} />
  </section>
  {pageHost && createPortal(<>
    <section ref={capturePage} className="native-task-page native-capture-page native-surface" hidden={destination !== 'capture'} aria-label="Capture & Replay">
      <header className="capture-task-heading">
        <h1>Capture &amp; Replay</h1>
        <button id="capture-docket-trigger" aria-expanded={docketOpen} aria-controls="capture-docket-host" onClick={onToggleDocket}>Event docket</button>
      </header>
      <section className="capture-investigation" aria-label="Event investigation" hidden={!docketOpen}>
        <div id="capture-docket-host" ref={captureDocketHost} hidden={!docketOpen} />
      </section>
      <div className="capture-workspace">
        <div className="capture-library"><NativeRecording active={destination === 'capture'} /></div>
        <section className="capture-transport" aria-labelledby="capture-transport-heading">
          <h2 id="capture-transport-heading" ref={transportHeading} tabIndex={-1}>Delivery transport</h2>
          <dl className="capture-source-context">
            <dt>Admitted source</dt><dd title={sourceTitle}>{frame ? abbreviateCaptureLabel(frame.source.label) : 'Unavailable'}</dd>
            <dt>Source mode</dt><dd>{sourceLabel}</dd>
            <dt>Terminal state</dt><dd>{label(frame?.status ?? 'loading')} · {terminal.connection}</dd>
          </dl>
          <div ref={setCaptureTransportHost} />
          <button className="capture-source-link" onClick={() => openDetails(sourceConfiguration.current)}>Choose source</button>
        </section>
      </div>
    </section>
    <section className="native-task-page native-system-page native-surface" hidden={destination !== 'system'} aria-label="System">
      <header className="native-task-heading"><h1>System</h1><p>Selected-market health, provider availability and transport diagnostics.</p></header>
      <div className="system-session-context"><span>Transport: {terminal.connection} · {label(frame?.status ?? 'loading')}</span></div>
      <details ref={diagnostics} className="diagnostics" open><summary>Diagnostics</summary>
      <Details title="All terminal incidents and exact causes" value={{ incidents, selectedMarketReasons: qualityReasons }} />
      <p className="caption">Selected-market evidence reasons</p>
      <Reasons reasons={qualityReasons} />
      {providerDiagnostics}
      <p className="caption">Transport connection and browser rendering timings do not establish market-data freshness. Analytical queue overflow is loss of analytical history and requires investigation of native ingestion; reconnecting cannot recover missing observations or fix capacity. Reselection starts fresh observed history, not recovery of the missing period, and resets analytical views. No automatic reset is performed; inspect paper and capture state before any deliberate reselection.</p>
      <footer className="telemetry"><span>Session {frame?.session_id.slice(0, 8) ?? '—'} · generation {frame?.generation ?? '—'}</span><span>Queue {frame?.telemetry.queue_depth ?? '—'} / high {frame?.telemetry.queue_highwater ?? '—'}</span><span>Coalesced {frame?.telemetry.coalesced ?? '—'} · overflow {frame?.telemetry.overflows ?? '—'}</span><span title="ACKs evicted from the bounded server buffer">ACK expired {frame?.telemetry.ack_expired ?? '—'}</span><span>Observer {milliseconds(frame?.telemetry.observer_duration_ms)}</span><span title="Two paint opportunities; not GPU completion">Receive→paint {milliseconds(frame?.telemetry.browser_receive_to_paint_ms)}</span><span title="Conservative round-trip upper bound">Publish→ACK ≤ {milliseconds(frame?.telemetry.publish_to_ack_upper_bound_ms)}</span></footer><Details title={`Live ingestion evidence · ${frame?.telemetry.ingestion.length ?? 0} streams`} value={frame?.telemetry.ingestion ?? []} /></details>
    </section>
  </>, pageHost)}
  </>;
}
