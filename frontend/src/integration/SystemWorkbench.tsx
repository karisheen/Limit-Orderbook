import { useState } from 'react';
import { displayOnly } from '../display-mode';
import type { ReactNode, RefObject } from 'react';
import type { Destination } from '../navigation/commands';
import type { TerminalIncident } from '../terminal-incident';
import { terminalDiagnosticReasons, terminalIncidents, terminalSourceLabel, traderReason } from '../terminal-incident';
import { nativeReadinessEvidence } from '../instrument-metadata';
import { Details, ReasonPresentation } from '../WorkflowUI';
import { useNativeTerminal } from './NativeContext';
import { SystemFrontiers } from './SystemFrontiers';
import { SystemChannels } from './SystemChannels';
import { SystemTiming } from './SystemTiming';
import './system-workbench.css';

const incidentScope: Record<TerminalIncident['id'], string> = {
  overflow: 'Independent owner · analytical history',
  ambiguous: 'Independent owner · mutation acknowledgement',
  terminal: 'Independent owner · terminal transport / request',
  frame: 'Native frame · current owner',
  transport: 'Browser-to-native transport · not venue health',
  seeking: 'Replay reconstruction · current generation',
  readiness: 'Selected instrument · native book evidence',
  source: 'Non-live source · playback provenance',
  catalog: 'Source directory / selected metadata refresh',
  storage: 'Browser workspace persistence',
  synthetic: 'Source provenance · synthetic observations',
};

function nextAction(incident: TerminalIncident): string {
  switch (incident.id) {
    case 'ambiguous': return 'Reconcile the existing operation with authoritative native state. A displayed cursor is not an acknowledgement. Do not repeat the operation or replace its owner while the outcome is unknown.';
    case 'seeking': return 'Wait for native reconstruction. Previous-generation evidence is unavailable; do not treat connected transport as completion.';
    case 'catalog': return 'Inspect the directory disclosure below. The existing refresh owns retry; current session evidence is separate.';
    case 'storage': return 'Inspect browser storage permissions. Current settings remain in memory; navigation does not repair persistence.';
    case 'source': return 'Inspect the source descriptor and capture provenance before changing source in its owning workspace.';
    case 'terminal':
    case 'transport': return 'Inspect the transport and independent owner first. If deliberately reconnecting through session controls, expect a new owner, not recovery of the old history.';
    default: return 'Inspect exact reasons and the selected book separately from trades. Review the affected workflow before any deliberate source or selection change.';
  }
}

function RawReasons({ reasons, empty }: { reasons: readonly string[]; empty: string }) {
  return reasons.length ? <ul className="sys-reasons">{reasons.map((reason, index) => <li key={`${index}:${reason}`}><code>{reason}</code></li>)}</ul>
    : <p className="sys-note">{empty}</p>;
}

export function SystemWorkbench({ navigate, diagnosticsRef, exactCausesRef, providerDiagnostics }: {
  navigate: (destination: Destination) => void;
  diagnosticsRef: RefObject<HTMLDetailsElement | null>;
  exactCausesRef: RefObject<HTMLDetailsElement | null>;
  providerDiagnostics: ReactNode;
}) {
  const { terminal, instrument, connected, usable, workspace } = useNativeTerminal();
  const { frame } = terminal;
  const [section, setSection] = useState<'Overview' | 'Channels' | 'Timing'>('Overview');
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(true);
  const [exactCausesOpen, setExactCausesOpen] = useState(false);
  const { selectedReasons, sourceReasons } = terminalDiagnosticReasons(frame);
  const incidents = terminalIncidents({ terminalError: terminal.error, frameError: frame?.error ?? null,
    catalogError: terminal.catalogError, storageError: workspace.storageError, connection: terminal.connection,
    status: frame?.status ?? null, ready: frame?.health.ready ?? false, qualityReasons: selectedReasons,
    sourceReasons, source: frame?.source ?? null });
  const ownerCurrent = connected && !!frame;
  const analyticalLoss = incidents.some(incident => incident.id === 'overflow');
  const isOverflowReason = (reason: string) => reason.includes('analytical_queue_overflow');
  const lossScopes = analyticalLoss ? [
    'Analytical owner',
    ...(terminal.error && isOverflowReason(terminal.error) ? ['Terminal request'] : []),
    ...(frame?.error && isOverflowReason(frame.error) ? ['Native frame'] : []),
    ...(frame?.health.reasons.some(isOverflowReason) ? ['Selected market'] : []),
    ...(frame?.book?.quality.reason_codes.some(isOverflowReason) ? ['Book quality'] : []),
    ...(sourceReasons.some(isOverflowReason) ? ['Non-live source'] : []),
  ] : [];
  const displayedIncidents = incidents.flatMap(incident => {
    if (incident.id === 'synthetic' || incident.id === 'overflow') return [];
    if (!analyticalLoss) return [incident];
    if ((incident.id === 'frame' && frame?.error && isOverflowReason(frame.error)) || (incident.id === 'terminal' && terminal.error && isOverflowReason(terminal.error))) return [];
    const reasons = incident.id === 'readiness' ? selectedReasons : incident.id === 'source' ? sourceReasons : null;
    if (!reasons?.some(isOverflowReason)) return [incident];
    const otherReasons = reasons.filter(reason => !isOverflowReason(reason));
    return otherReasons.length ? [{ ...incident, message: [...new Set(otherReasons.map(traderReason))].join(' ') }] : [];
  });
  const evidence = nativeReadinessEvidence(frame);
  const book = usable && evidence.bookObserved ? frame?.book : null;
  const analytics = usable && frame?.analytics?.instrument_id === frame?.selection.instrument_id ? frame?.analytics : null;
  const trade = analytics?.tape.find(print => !print.trade.is_subscription_history);
  const sourceLabel = displayOnly && frame?.source.mode === 'live' && !frame.source.synthetic
    ? 'Personal live display' : terminalSourceLabel(frame?.source);
  const bookState = !usable ? 'Unavailable' : !book ? 'Unobserved' : !frame?.health.ready ? 'Observed · degraded' : 'Observed · native scope only';

  return <ReasonPresentation.Provider value="diagnostic"><section className="native-task-page native-system-page native-surface" aria-label="System">
    <header className="sys-page-heading"><h1>System</h1><p className="sys-note">Scoped native evidence · not exchange health</p></header>
    <details ref={diagnosticsRef} className="diagnostics" open onToggle={event => {
      if (event.target === event.currentTarget) setDiagnosticsOpen(event.currentTarget.open);
    }} onKeyDown={event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      const disclosure = event.target instanceof Element ? event.target.closest<HTMLDetailsElement>('details[open]') : null;
      if (!disclosure) return;
      event.preventDefault();
      disclosure.open = false;
      disclosure.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
    }}>
      <summary>Diagnostics</summary>
      <div className="telemetry sys-scope" data-testid="system-scope" data-session-id={frame?.session_id ?? ''}
        data-generation={frame?.generation ?? ''} data-source-id={frame?.source.id ?? ''}
        data-primary-id={frame?.selection.instrument_id ?? ''} data-frame-id={frame?.frame_id ?? ''}>
        <span>Session {frame?.session_id.slice(0, 8) ?? '—'} · generation {frame?.generation ?? '—'}</span>
        <span>Transport: {terminal.connection} · status: {frame?.status ?? 'unavailable'}</span>
        <span>{sourceLabel}{frame?.source.synthetic ? ' · fixture, not live' : ''} · independent owner</span>
        {!ownerCurrent ? <span>Owner evidence unavailable · retained frame context only</span>
          : !usable && <span>Selected analytical evidence unavailable · owner and capture scopes are separate</span>}
      </div>
      {diagnosticsOpen && <>
      <nav className="sys-navigation" aria-label="System sections">{(['Overview', 'Channels', 'Timing'] as const).map(name =>
        <button key={name} type="button" aria-pressed={section === name} onClick={() => setSection(name)}>{name}</button>)}</nav>
      {section === 'Overview' && <div className="sys-overview">
        <div className="sys-working">
        <section className="sys-section sys-incidents" aria-labelledby="sys-incidents-heading" data-testid="system-incidents">
          <div className="sys-heading"><h2 id="sys-incidents-heading">Current evidence</h2>{!analyticalLoss && !displayedIncidents.length && <span className="sys-kicker">No terminal incident reported</span>}</div>
          {analyticalLoss && <article className="sys-incident sys-warning">
            <h3>analytical_queue_overflow · selected analytical history lost</h3>
            <ul className="sys-scope-chips" aria-label="Affected overflow scopes">{lossScopes.map(scope => <li key={scope}>{scope}</li>)}</ul>
            <p className="sys-note"><strong>Next action:</strong> Inspect Channels and the workflow owner. Investigate collector capacity; reconnect and reselection cannot recover lost observations.</p>
          </article>}
          {displayedIncidents.map(incident => <article key={incident.id} className={`sys-incident ${incident.severity !== 'info' ? 'sys-warning' : ''}`}>
            <h3>{incidentScope[incident.id]}</h3>
            <p className="sys-incident-reason">{incident.message}</p>
            <p className="sys-note"><strong>Next action:</strong> {nextAction(incident)}</p>
          </article>)}
        </section>
        {!displayOnly && <SystemFrontiers navigate={navigate} />}
        </div>
        <div className="sys-context">
        <section className="sys-section" aria-labelledby="sys-selected-heading">
          <div className="sys-heading"><h2 id="sys-selected-heading">Selected-market evidence reasons</h2><span className="sys-kicker">Book ≠ trades</span></div>
          <p className="sys-note">Book: {bookState}. Trades: {!usable ? 'unavailable' : evidence.tradesObserved ? 'observed in retained native tape, not a freshness guarantee' : 'unobserved — no retained non-history print'}.</p>
          {!ownerCurrent && frame && <p className="sys-warning">Reasons below belong to the retained frame, not current evidence.</p>}
          <RawReasons reasons={selectedReasons} empty={frame ? 'No selected-market quality reasons reported; absence is not a health verdict.' : 'Unavailable · no native frame.'} />
          {frame?.source.mode !== 'live' && sourceReasons.length > 0 && <><h3>Non-live source reasons</h3><RawReasons reasons={sourceReasons} empty="No source reasons reported." /></>}
        </section>
        <section className="sys-section" aria-label="Directory and exact diagnostics">
          {providerDiagnostics}
          <p className="sys-note">Directory availability cannot establish selected-book or trade-stream health.</p>
        </section>
        <details className="sys-section sys-filing">
          <summary>Exact filing scope & source provenance</summary>
          {!ownerCurrent ? <p className="sys-warning">Owner evidence unavailable. Any retained owner, source, selection and replay fields below are historical frame context only; book and trade references are fenced out.</p>
            : !usable && <p className="sys-warning">Current native owner/frame context remains inspectable. Selected analytical evidence is unavailable; book and trade references are fenced out. Registry and capture observations have independent scopes.</p>}
          <div className="sys-evidence-grid">
            <section aria-labelledby="sys-instrument-heading">
              <h3 id="sys-instrument-heading">Instrument & retained observations</h3>
              <dl className="sys-facts">
                <dt>Exact instrument</dt><dd>{frame?.selection.instrument_id ?? 'Unavailable'}</dd>
                <dt>Venue / API family</dt><dd>{instrument ? `${instrument.venue} / ${instrument.api_family}` : 'Unavailable · metadata not admitted'}</dd>
                <dt>Book lifecycle / integrity</dt><dd>{book ? `${book.quality.lifecycle} / ${book.quality.integrity}` : 'Unavailable'}</dd>
                <dt>Trade provenance</dt><dd>{trade ? `${trade.stream_id} · non-subscription-history print` : 'Unavailable · subscription history is not current trade evidence'}</dd>
                <dt>Pinned metadata</dt><dd>{!usable ? 'Unavailable as current evidence' : evidence.metadataVerified ? 'Verified' : 'Unverified / unavailable'} · {frame?.selection.metadata_version ?? 'no version'}</dd>
                <dt>Book reference session</dt><dd>{book?.asof.session_id ?? 'Unavailable'}</dd>
                <dt>Book clock</dt><dd>{book?.asof.clock_id ?? 'Unavailable'}</dd>
                <dt>Book ingest / event</dt><dd>{book ? `${book.asof.ingest_ordinal} / ${book.asof.event_index}` : 'Unavailable'}</dd>
                <dt>Native / recorded mode</dt><dd>{book ? `${book.quality.source_mode} / ${book.quality.recorded_source_mode ?? 'not recorded'}` : 'Unavailable'}</dd>
              </dl>
              <Details title="Exact book and retained trade references" value={{ book: book?.asof ?? null, trade: trade?.asof ?? null, analyticsReasons: analytics?.reasons ?? null }} />
            </section>
            <section aria-labelledby="sys-source-heading">
              <h3 id="sys-source-heading">Source & independent owner</h3>
              <dl className="sys-facts">
                <dt>Source</dt><dd>{frame?.source.label ?? 'Unavailable'} · {sourceLabel}</dd>
                <dt>Exact source ID</dt><dd>{frame?.source.id ?? 'Unavailable'}</dd>
                <dt>Source status</dt><dd>{frame?.source.status ?? 'Unavailable'}</dd>
                <dt>Independent owner</dt><dd>{frame?.session_id ?? 'Unavailable'}</dd>
                <dt>Generation / frame</dt><dd>{frame ? `${frame.generation} / ${frame.frame_id}` : 'Unavailable'}</dd>
                <dt>Replay delivery</dt><dd>{frame?.replay?.cursor.delivery_index ?? 'Not available for this source'}</dd>
              </dl>
              <Details title="Exact source & pinned selection" value={frame ? { source: frame.source, selection: frame.selection } : null} />
            </section>
          </div>
          <p className="sys-note">File the exact owner, generation, frame, source, instrument, channel key, clock, ordinal and raw reason together. Book reference identity is not the browser owner; replay time is not a wall-clock date.</p>
        </details>
        </div>
        {displayOnly ? <section className="sys-section sys-handoff" aria-label="Display-only navigation">
          <h2>Display only</h2>
          <p className="sys-note">Read-only market evidence. Recording, financial archives and simulation are unavailable. Data source switches between the authorized live display, synthetic demo and registered immutable replay.</p>
          <div className="sys-actions"><button onClick={() => navigate('market')}>Market</button><button onClick={() => navigate('capture')}>Replay</button></div>
        </section> :
        <section className="sys-section sys-handoff" aria-labelledby="sys-handoff-heading">
          <div className="sys-heading"><h2 id="sys-handoff-heading">Inspect with the owner</h2><span className="sys-kicker">Navigation only</span></div>
          <p className="sys-note sys-handoff-safety"><strong>No recovery or mutation runs here.</strong> Market recovery does not resume or revalue accounting. Inspect paper and capture state before any deliberate reselection.</p>
          <div className="sys-actions"><button onClick={() => navigate('market')}>Market</button><button onClick={() => navigate('capture')}>Capture &amp; Replay</button><button onClick={() => navigate('simulation')}>Simulation</button></div>
          <details className="sys-operating-constraints">
            <summary>Native operating constraints · accounting, owner &amp; history</summary>
            <div className="sys-constraint-list">
              <section><h3>Live accounting</h3><p className="sys-note">System does not query live paper accounting: the native query can advance settlement or freeze the run. Live accounting state stays unavailable here; inspect it only in its owning workflow, whose native read semantics still apply. Connected transport and advancing market evidence cannot establish accounting health.</p></section>
              <section><h3>Owner &amp; capture</h3><p className="sys-note">No recovery or mutation runs here. Reconnection creates a NEW independent owner and resets replay; the old owner’s active capture finalizes separately. Owner absence alone does not prove capture finalization: inspect that capture’s terminal state.</p></section>
              <section><h3>Lost analytical history</h3><p className="sys-note">Analytical queue overflow is loss of analytical history and requires investigation of native ingestion; reconnecting cannot recover missing observations or fix capacity. Reselection starts fresh observed history, not recovery of the missing period, and resets analytical views. No automatic reset is performed; inspect paper and capture state before any deliberate reselection.</p></section>
            </div>
          </details>
        </section>}
      </div>}
      {section === 'Channels' && <SystemChannels />}
      {section === 'Timing' && <SystemTiming />}
      </>}
      <details ref={exactCausesRef} className="evidence" onToggle={event => {
        if (event.target === event.currentTarget) setExactCausesOpen(event.currentTarget.open);
      }}>
        <summary>All terminal incidents and exact causes</summary>
        {diagnosticsOpen && exactCausesOpen && <pre>{JSON.stringify({
          incidents, selectedMarketReasons: selectedReasons, nonLiveSourceReasons: sourceReasons,
          terminalError: terminal.error, nativeFrameError: frame?.error ?? null, catalogError: terminal.catalogError,
          metadataError: terminal.metadataError, preferenceNotice: terminal.preferenceNotice, storageError: workspace.storageError,
          connection: terminal.connection, status: frame?.status ?? null, sessionId: frame?.session_id ?? null,
          generation: frame?.generation ?? null, frameId: frame?.frame_id ?? null,
          source: frame?.source ?? null, selection: frame?.selection ?? null, marketReadiness: frame?.market_readiness ?? null,
          selectedHealth: frame?.health ?? null, bookQuality: frame?.book?.quality ?? null, bookReference: frame?.book?.asof ?? null,
          selectedBook: frame?.book ? { key: frame.book.key, asof: frame.book.asof, quality: frame.book.quality,
            segmentId: frame.book.segment_id, connectionEpoch: frame.book.connection_epoch } : null,
          retainedTradeReference: trade?.asof ?? null, ingestion: frame?.telemetry.ingestion ?? null,
        }, null, 2)}</pre>}
      </details>
      <Details title="Exact instrument metadata" value={instrument ?? null} />
      <Details title={displayOnly ? 'Source descriptor' : 'Source & capture descriptor'} value={frame?.source ?? null} />
      <Details title="Session-pinned metadata identity" value={frame?.selection ?? null} />
      <Details title={frame?.telemetry.ingestion.length ? `Live ingestion evidence · ${frame.telemetry.ingestion.length} subscriptions` : 'Live ingestion evidence · unavailable / not observed'} value={frame?.telemetry.ingestion.length ? frame.telemetry.ingestion : null} />
    </details>
  </section></ReasonPresentation.Provider>;
}
