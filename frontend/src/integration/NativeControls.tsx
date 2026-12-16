import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { ControlRequest, Destination } from '../navigation/commands';
import '../navigation/session.css';
import { label } from '../format';
import { displayOnly } from '../display-mode';
import { terminalDiagnosticReasons, terminalIncidents, terminalSourceLabel, traderReason } from '../terminal-incident';
import { Details, Value } from '../WorkflowUI';
import { ReplayControls } from './NativeWidgets';
import { NativeRecording } from './NativeRecording';
import { useNativeTerminal } from './NativeContext';
import { metadataNotice, nativeReadinessEvidence } from '../instrument-metadata';
import type { ReplaySeekIntent } from './replay-position';
import { SystemWorkbench } from './SystemWorkbench';
import { MarketDirectory, MarketReadinessBand } from './MarketDirectory';
import { LiveDirectory } from './LiveDirectory';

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
    selectSource: changeSource, workspace } = useNativeTerminal();
  const { catalog, frame } = terminal;
  const liveDirectory = displayOnly && terminal.selectionMode === 'live';
  const sourceLabel = displayOnly && frame?.source.mode === 'live' && !frame.source.synthetic
    ? 'Personal live display' : terminalSourceLabel(frame?.source);
  const sourceTitle = frame ? `${frame.source.label} · ${frame.source.id}` : undefined;
  const syntheticOptions = sourceLabel === 'Synthetic demo' ? 'Demo options' : `${sourceLabel} options`;
  const syntheticPlayLabel = `Play ${sourceLabel.toLowerCase()}`;
  const { storageError } = workspace;
  const capabilityNotice = metadataNotice(frame, instruments);
  const evidence = nativeReadinessEvidence(frame);
  const controls = useRef<HTMLElement | null>(null);
  const search = useRef<HTMLInputElement | null>(null);
  const watchlist = useRef<HTMLDetailsElement | null>(null);
  const watchlistInvoker = useRef<HTMLElement | null>(null);
  const diagnostics = useRef<HTMLDetailsElement | null>(null);
  const exactCauses = useRef<HTMLDetailsElement | null>(null);
  const sourceInspector = useRef<HTMLDetailsElement | null>(null);
  const focusDiagnostics = useRef(false);
  const handledRequest = useRef<ControlRequest | null>(null);
  const sourceConfiguration = useRef<HTMLDetailsElement | null>(null);
  const capturePage = useRef<HTMLElement | null>(null);
  const transportHeading = useRef<HTMLHeadingElement | null>(null);
  const [captureTransportHost, setCaptureTransportHost] = useState<HTMLElement | null>(null);
  const [directoryView, setDirectoryView] = useState<'monitored' | 'all' | 'favorites'>('all');
  const closeDetails = useCallback((details: HTMLDetailsElement, restoreFocus = false) => {
    details.open = false;
    if (details === watchlist.current) {
      update({ leftOpen: false });
      const invoker = watchlistInvoker.current;
      watchlistInvoker.current = null;
      if (restoreFocus && invoker?.isConnected && invoker !== document.body && invoker !== document.documentElement && invoker.getClientRects().length) {
        invoker.focus({ preventScroll: true });
        if (document.activeElement === invoker) return;
      }
      if (restoreFocus && liveDirectory) {
        // The original quote can disappear or become disabled during a request.
        // Return to a visible desk invoker before the off-screen Watchlist.
        for (const trigger of document.querySelectorAll<HTMLElement>('#desk-markets-trigger, #quote-monitor-trigger')) {
          if (!trigger.getClientRects().length || trigger.matches(':disabled')) continue;
          trigger.focus({ preventScroll: true });
          if (document.activeElement === trigger) return;
        }
      }
    }
    if (restoreFocus) details.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
  }, [update, liveDirectory]);
  useEffect(() => {
    const root = controls.current;
    if (!root) return;
    // Only floating disclosures dismiss on departure. Inline diagnostics and
    // nested workspace/metadata disclosures retain their state.
    const popovers = '.native-controls-toolbar > details[open], .source-inspector[open], .session-incident[open]';
    const dismissOutside = (event: PointerEvent | FocusEvent) => {
      if (!(event.target instanceof Node)) return;
      for (const details of root.querySelectorAll<HTMLDetailsElement>(popovers)) {
        // Disabling a pending action can send focus to the document. That is
        // not an intentional departure; actual outside focus still dismisses.
        if (liveDirectory && details === watchlist.current && event.type === 'focusin'
          && (event.target === document.body || event.target === document.documentElement)) continue;
        if (!details.contains(event.target)) closeDetails(details,
          event.type === 'pointerdown' && details.contains(document.activeElement) && !(liveDirectory && details === watchlist.current));
      }
    };
    const exclusive = (event: Event) => {
      const opened = event.target;
      if (!(opened instanceof HTMLDetailsElement) || !opened.matches(popovers)) return;
      for (const details of root.querySelectorAll<HTMLDetailsElement>(popovers)) {
        if (details !== opened) closeDetails(details);
      }
    };
    const rememberMarketInvoker = (event: MouseEvent) => {
      const invoker = event.target instanceof Element ? event.target.closest<HTMLElement>('#desk-markets-trigger, #quote-monitor-trigger') : null;
      if (invoker) {
        watchlistInvoker.current = invoker;
        setDirectoryView(invoker.id === 'quote-monitor-trigger' ? 'monitored' : 'all');
      }
    };
    document.addEventListener('click', rememberMarketInvoker, true);
    document.addEventListener('pointerdown', dismissOutside, true);
    document.addEventListener('focusin', dismissOutside);
    root.addEventListener('toggle', exclusive, true);
    return () => {
      document.removeEventListener('click', rememberMarketInvoker, true);
      document.removeEventListener('pointerdown', dismissOutside, true);
      document.removeEventListener('focusin', dismissOutside);
      root.removeEventListener('toggle', exclusive, true);
    };
  }, [closeDetails, liveDirectory]);
  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey
        || (event.repeat && !(liveDirectory && event.key === 'Tab'))) return;
      const target = event.target;
      const marketDialog = liveDirectory && watchlist.current?.open ? watchlist.current : null;
      const documentTarget = target === document || target === document.body || target === document.documentElement;
      const inMarketDialog = !!marketDialog && (documentTarget || target instanceof Node && marketDialog.contains(target));
      if (event.key === 'Escape') {
        // Close the innermost native disclosure first. Lost focus after a
        // pending action must still leave Escape owned by the open dialog.
        const nested = target instanceof Element ? target.closest<HTMLDetailsElement>('details[open]') : null;
        const disclosure = nested ?? (inMarketDialog ? marketDialog : null);
        if (disclosure && controls.current?.contains(disclosure)) { event.preventDefault(); closeDetails(disclosure, true); }
        return;
      }
      if (event.key === 'Tab' && inMarketDialog) {
        const panel = marketDialog?.querySelector<HTMLElement>('#desk-markets-panel');
        if (panel) {
          const focusable = Array.from(panel.querySelectorAll<HTMLElement>('button,input,select,textarea,a[href],summary,[tabindex]'))
            .filter(element => element.tabIndex >= 0 && !element.matches(':disabled')
              && !element.closest('[hidden],[inert]') && element.getClientRects().length > 0
              && getComputedStyle(element).visibility === 'visible');
          const first = focusable[0];
          const last = focusable[focusable.length - 1];
          const active = document.activeElement;
          if (!focusable.some(element => element === active)
            || (event.shiftKey && active === first) || (!event.shiftKey && active === last)) {
            event.preventDefault();
            // Let native focus reveal the destination inside the dialog's
            // scroll area; the background document stays locked while open.
            (event.shiftKey ? last : first)?.focus();
          }
        }
        return;
      }
      if (event.key === '/' && inMarketDialog && documentTarget) {
        event.preventDefault();
        setDirectoryView('all');
        search.current?.focus({ preventScroll: true });
        return;
      }
      if (target instanceof Element && (target.closest('input,select,textarea,[contenteditable]:not([contenteditable="false"]),[role="textbox"],[role="dialog"],[role="menu"]')
        || target.closest(liveDirectory ? '[role="application"],canvas,.price-chart,.chart-panel' : 'button'))) return;
      if (event.key === '/') {
        watchlistInvoker.current = liveDirectory && document.activeElement instanceof HTMLElement ? document.activeElement : null;
        setDirectoryView('all');
        event.preventDefault(); update({ leftOpen: true });
        if (watchlist.current) watchlist.current.open = true;
        search.current?.focus({ preventScroll: true });
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [update, closeDetails, liveDirectory]);
  useLayoutEffect(() => {
    if (p.leftOpen) search.current?.focus({ preventScroll: true });
  }, [p.leftOpen, liveDirectory]);
  useEffect(() => {
    if (request?.control !== 'instrument' || handledRequest.current === request) return;
    handledRequest.current = request;
    // A Find handoff briefly focuses the task stage, not the market invoker.
    // Only an explicit desk trigger owns return focus; otherwise use Watchlist.
    const invoker = document.activeElement;
    if (invoker instanceof HTMLElement && invoker.matches('#desk-markets-trigger, #quote-monitor-trigger')) {
      watchlistInvoker.current = invoker;
    }
    setDirectoryView(watchlistInvoker.current?.id === 'quote-monitor-trigger' ? 'monitored' : 'all');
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
    if (focusDiagnostics.current) {
      diagnostics.current.open = true;
      if (exactCauses.current) exactCauses.current.open = true;
      diagnostics.current.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
      focusDiagnostics.current = false;
    }
  }, [destination, pageHost]);
  const showDiagnostics = () => {
    focusDiagnostics.current = true;
    navigate('system');
    if (destination === 'system' && diagnostics.current) {
      diagnostics.current.open = true;
      if (exactCauses.current) exactCauses.current.open = true;
      diagnostics.current.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
      focusDiagnostics.current = false;
    }
  };
  const liveSource = catalog?.sources.find(source => source.mode === 'live' && source.status === 'ready');
  const liveSourceLabel = displayOnly
    ? liveSource?.synthetic ? 'Synthetic live display' : 'Personal live display'
    : 'Public live data';
  const { selectedReasons: qualityReasons, sourceReasons, providerReasons } = terminalDiagnosticReasons(frame);
  const incidents = terminalIncidents({ terminalError: terminal.error, frameError: frame?.error ?? null,
    catalogError: terminal.catalogError, storageError, connection: terminal.connection, status: frame?.status ?? null,
    ready: frame?.health.ready ?? false, qualityReasons, sourceReasons, source: frame?.source ?? null });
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
  return <><section ref={controls} className="native-controls native-surface" data-display-only={displayOnly || undefined} aria-label="Native session controls">
    <div className="native-controls-toolbar">
      <details ref={sourceConfiguration} className="workspace-configuration"><summary>{displayOnly ? 'Data source' : 'Source / workspace'}</summary><div className="workspace-configuration-body">
      <label className="source-control">Source<select aria-label="Data source" title={frame?.source.label} value={frame?.source.id ?? p.source?.id ?? ''} disabled={!catalog || (displayOnly && terminal.busy)} onChange={event => {
        const source = catalog?.sources.find(item => item.id === event.target.value);
        if (source && (source.status === 'ready' || (displayOnly && source.mode === 'demo' && source.on_demand))) changeSource(source);
      }}>{!frame && <option value="">Choose source…</option>}{catalog?.sources.map(source => {
        const onDemand = displayOnly && source.mode === 'demo' && source.on_demand;
        return <option key={source.id} value={source.id} disabled={source.status !== 'ready' && !onDemand} title={[source.label, ...source.reasons.map(traderReason)].join('; ')}>{abbreviateCaptureLabel(source.label)} · {source.mode} · {onDemand && source.status === 'loading' ? 'on demand' : source.status}{source.synthetic ? ' · SYNTHETIC' : ''}{source.reasons.length ? ` · ${[...new Set(source.reasons.map(traderReason))].join('; ')}` : ''}</option>;
      })}</select></label>
      <a href="/?study=reservoir">Open historical study</a>
      </div></details>
      <span className="status muted" title="Browser-to-native transport only; source readiness and pane freshness are separate.">{displayOnly ? 'Local transport' : 'Transport'}: {terminal.connection}</span><button onClick={terminal.reconnect} aria-label="Reconnect terminal" title={displayOnly ? 'Restore the local connection. Reconnecting does not renew an expired display budget or establish market readiness.' : undefined} disabled={incident?.recovery === 'choose-source'}>Reconnect</button>
      <button aria-label="Open System diagnostics" onClick={showDiagnostics}>Diagnostics</button>
      <details ref={watchlist} className="market-directory-disclosure" open={p.leftOpen} onToggle={event => {
        if (!event.currentTarget.open) watchlistInvoker.current = null;
        if (event.currentTarget.open !== p.leftOpen) update({ leftOpen: event.currentTarget.open });
      }}><summary onClick={event => { watchlistInvoker.current = event.currentTarget; setDirectoryView('all'); }}>Watchlist</summary><div id="desk-markets-panel" className="native-control-body market-directory-popover" data-live-directory={liveDirectory || undefined} role={liveDirectory ? 'dialog' : 'region'} aria-label="Market directory">
        <header className="market-directory-heading"><strong>Markets</strong><span className="caption">Select an exact native market · / to search</span><button aria-label="Close market directory" onClick={() => { if (watchlist.current) closeDetails(watchlist.current, true); }}>Close <kbd>Esc</kbd></button></header>
        {liveDirectory
          ? <LiveDirectory active={p.leftOpen} view={directoryView} onViewChange={setDirectoryView} searchRef={search} onSelect={() => { if (watchlist.current) closeDetails(watchlist.current, true); }} />
          : <MarketDirectory active={p.leftOpen} searchRef={search} onSelect={() => { if (watchlist.current) closeDetails(watchlist.current, true); }} />}
      </div></details>
    </div>
    <div className="source-banner"><strong title={sourceTitle}>{frame ? sourceLabel.toUpperCase() : 'NO ADMITTED SESSION'}</strong>{frame?.source.mode === 'live' ? <MarketReadinessBand /> : <><span className={`source-readiness ${evidence.bookObserved && frame?.health.ready && usable ? 'positive' : 'warning'}`} title="Selected native book only; not trade-stream readiness or execution support.">{!usable ? 'Book unavailable' : !evidence.bookObserved ? 'Book unobserved' : !frame?.health.ready ? 'Book observed · degraded' : frame.book?.quality.coverage.full_depth ? 'Book observed' : 'Book observed · bounded'}</span>{displayOnly && <span className="source-readiness" title="Retained non-history prints; independent from book readiness.">{!usable ? 'Trades unavailable' : evidence.tradesObserved ? 'Trades observed' : 'Trades unobserved'}</span>}<span className="source-state">{label(frame?.status ?? 'loading')}</span></>}
      {incident && <details className="session-incident"><summary className={incident.severity} title={incident.message}><span role={incident.severity === 'error' ? 'alert' : 'status'}>{incident.id === 'synthetic' ? syntheticOptions : `${label(incident.severity)} · ${incident.message}`}</span></summary><div className={`terminal-incident session-popover ${incident.severity}`} role={incident.severity === 'error' ? 'alert' : 'status'} data-testid="terminal-incident" data-incident={incident.id}>
        <span className="incident-message"><span>{incident.message}</span>{incidentHint && <span className="muted"> · {incidentHint}</span>}</span>
        {incident.recovery === 'reconnect' && <button onClick={terminal.reconnect}>Reconnect</button>}
        {incident.recovery === 'source' && <button onClick={() => openDetails(sourceInspector.current)}>Inspect source</button>}
        {incident.recovery === 'choose-source' && <button onClick={() => openDetails(sourceConfiguration.current)}>Choose source</button>}
        {incident.recovery === 'synthetic' && <>
          {(!displayOnly || frame?.replay) && <button aria-label={syntheticPlayLabel} title={syntheticPlayLabel} disabled={terminal.busy || !connected || frame?.status !== 'paused'} onClick={() => void terminal.replay('play')}>{sourceLabel === 'Synthetic demo' ? 'Play demo' : syntheticPlayLabel}</button>}
          {liveSource ? <button aria-label={`Switch to ${liveSourceLabel.toLowerCase()}`} title={`Switch to ${liveSourceLabel.toLowerCase()}`} disabled={terminal.busy || (displayOnly && frame?.source.id === liveSource.id)} onClick={() => changeSource(liveSource)}>{liveSourceLabel}</button>
            : <button aria-label="Inspect live availability" title="Inspect live availability" onClick={() => openDetails(sourceInspector.current)}>Live availability</button>}
        </>}
        <button onClick={() => { if (controls.current) for (const detail of controls.current.querySelectorAll<HTMLDetailsElement>('details[open]')) closeDetails(detail); showDiagnostics(); }}>Diagnostics{incidents.length > 1 ? ` (${incidents.length})` : ''}</button>
      </div></details>}
      <details ref={sourceInspector} className="source-inspector"><summary>Source &amp; instrument details</summary><div className="source-inspector-body">
        <p className="caption">Tapephase Terminal · {displayOnly ? 'display only · no recording or execution' : 'exact public-market workstation'}</p>
        {terminal.preferenceNotice && <p role="status" className="caption" data-testid="source-preference-notice">{traderReason(terminal.preferenceNotice)}</p>}
        {displayOnly ? <p>{frame?.source.recording ? 'Registered read-only replay.' : frame?.source.synthetic ? 'Synthetic observations, not live market data.' : 'Operator-authorized personal display.'} Recording disabled. Switch between available live, demo and registered replay sources using Data source.</p>
          : <p>{frame?.source.recording ? 'Recorded source · playback provenance, not active capture' : 'Source provenance is separate from active recording.'} Inspect capture ownership in <button onClick={() => { if (sourceInspector.current) closeDetails(sourceInspector.current, true); navigate('capture'); }}>Capture &amp; Replay</button>.</p>}
        {displayOnly && <p className="caption">Reconnect restores only the local transport; it does not renew the display budget. If the budget expires or is exhausted, use Data source for an offline demo or registered replay. Resuming live display requires a new operator-authorized session. Book and trade readiness remain independent of transport and quote monitoring.</p>}
        <p className="caption">{frame?.source.label ?? 'Opening independent session'}</p>
        <p className="source-state">{evidence.tradesObserved ? 'Trades observed' : 'Trades unobserved'} · {evidence.metadataVerified ? 'Metadata verified · pinned' : 'Metadata unverified · pinned'}</p>
        {capabilityNotice && <p className="caption warning">{capabilityNotice}</p>}
        <p className="caption">Selected-market evidence reasons</p>
        <p className="caption">Catalog symbols are subscription candidates, not received data. Book and trade observations are independent, retained evidence, not freshness guarantees. {displayOnly ? 'Charts and studies are indicative, never execution inputs. Financial and recording workflows are unavailable in this profile.' : 'Verified session-pinned metadata does not guarantee financial support. Aggregate charts and studies are indicative, never execution inputs; costs and paper target the exact native primary.'}</p>
        <div data-testid="selected-market-reasons">{qualityReasons.length ? [...new Set(qualityReasons.map(traderReason))].map(reason => <p className="caption" key={reason}>{reason}</p>) : <p className="caption">No selected-market quality reasons reported.</p>}</div>
        {sourceReasons.length > 0 && <p className="caption">{[...new Set(sourceReasons.map(traderReason))].join(' ')}</p>}
        {frame?.book && <p className="caption" data-testid="native-depth">Native retained depth: {frame.book.quality.coverage.retained_bid_levels} bid / {frame.book.quality.coverage.retained_ask_levels} ask levels · frame shows {frame.book.bids.length} / {frame.book.asks.length}. Grouped DOM and chart rows are presentation buckets, not a count of individual orders.</p>}
        <dl className="metadata"><dt>Native feed mode</dt><dd>{frame?.book?.quality.source_mode ?? 'Awaiting evidence'}</dd><dt>Recorded source mode</dt><dd>{frame?.book?.quality.recorded_source_mode ?? '—'}</dd><dt>Capture complete</dt><dd>{frame?.book ? String(frame.book.quality.capture_complete) : 'Unknown'}</dd><dt>Coverage</dt><dd>{frame?.book?.quality.coverage.full_depth ? 'Full depth' : 'Bounded / unknown outside scope'}</dd><dt>Source state</dt><dd>{frame?.source.status ?? 'Loading'}</dd><dt>Settlement</dt><dd>{selected?.settlement?.ticker ?? 'None declared'}</dd><dt>Tick / lot</dt><dd><Value value={selected?.tick_size} /> / <Value value={selected?.lot_size} /></dd><dt>Execution access</dt><dd>{selected?.execution_access ?? 'Unknown'}</dd></dl>
        {frame?.book && (frame.book.presentation.bids_omitted > 0 || frame.book.presentation.asks_omitted > 0) && <p className="caption">Frame carries the first {frame.book.presentation.depth_limit} levels per side. Native reconstruction, grouped ladder and cost walks retain full source depth.</p>}
        <button onClick={() => { if (sourceInspector.current) closeDetails(sourceInspector.current); showDiagnostics(); }}>Open exact diagnostics</button>
      </div></details>
    </div>
    {capabilityNotice && <button className="session-warning warning" title={capabilityNotice} data-testid="metadata-capability-notice" onClick={() => openDetails(sourceInspector.current)}><span role="status">{capabilityNotice}</span></button>}
    {storageError && incident?.id !== 'storage' && <button className="session-warning warning" title={traderReason(storageError)} onClick={showDiagnostics}>{traderReason(storageError)}</button>}
    {terminal.error && terminal.error !== incident?.message && <button className="session-warning error" title={traderReason(terminal.error)} onClick={showDiagnostics}><span role="alert">{traderReason(terminal.error)}</span></button>}
    {frame?.error && frame.error !== incident?.message && <button className="session-warning error" title={traderReason(frame.error)} onClick={showDiagnostics}><span role="alert">{traderReason(frame.error)}</span></button>}
    {(!displayOnly || terminal.selectionMode !== 'live') && <ReplayControls frame={frame} busy={terminal.busy || !connected} replay={terminal.replay}
      captureHost={destination === 'capture' ? captureTransportHost : null}
      seekIntent={destination === 'capture' && captureTransportHost ? seekIntent : null} />}
  </section>
  {pageHost && createPortal(<>
    <section ref={capturePage} className="native-task-page native-capture-page native-surface" data-display-only={displayOnly || undefined} hidden={destination !== 'capture'} aria-label={displayOnly ? 'Replay' : 'Capture & Replay'}>
      <header className="capture-task-heading">
        <h1>{displayOnly ? 'Replay' : 'Capture & Replay'}</h1>
        {!displayOnly && <button id="capture-docket-trigger" aria-expanded={docketOpen} aria-controls="capture-docket-host" onClick={onToggleDocket}>Event docket</button>}
      </header>
      {!displayOnly && <section className="capture-investigation" aria-label="Event investigation" hidden={!docketOpen}>
        <div id="capture-docket-host" ref={captureDocketHost} hidden={!docketOpen} />
      </section>}
      <div className="capture-workspace">
        <div className="capture-library">{displayOnly ? <section aria-label="Read-only replay">
          <h2>Recording disabled</h2>
          <p>Display only. Play the synthetic demo or a registered immutable replay using Data source. No recording or capture history is available in this profile.</p>
          <button aria-label="Start recording" disabled>Start recording</button>
        </section> : <NativeRecording active={destination === 'capture'} />}</div>
        <section className="capture-transport" aria-labelledby="capture-transport-heading">
          <h2 id="capture-transport-heading" ref={transportHeading} tabIndex={-1}>Delivery transport</h2>
          <dl className="capture-source-context">
            <dt>Admitted source</dt><dd title={sourceTitle}>{frame ? abbreviateCaptureLabel(frame.source.label) : 'Unavailable'}</dd>
            <dt>Source mode</dt><dd>{sourceLabel}</dd>
            <dt>Terminal state</dt><dd>{label(frame?.status ?? 'loading')} · {terminal.connection}</dd>
          </dl>
          {displayOnly && terminal.selectionMode === 'live' && <p>Live display has no replay transport. Choose a demo or registered replay source for playback.</p>}
          <div ref={setCaptureTransportHost} />
          <button className="capture-source-link" onClick={() => {
            openDetails(sourceConfiguration.current);
            sourceConfiguration.current?.querySelector<HTMLSelectElement>('[aria-label="Data source"]')?.focus({ preventScroll: true });
          }}>{displayOnly ? 'Data source' : 'Choose source'}</button>
        </section>
      </div>
    </section>
    {destination === 'system' && <SystemWorkbench navigate={navigate} diagnosticsRef={diagnostics} exactCausesRef={exactCauses} providerDiagnostics={providerDiagnostics} />}
  </>, pageHost)}
  </>;
}
