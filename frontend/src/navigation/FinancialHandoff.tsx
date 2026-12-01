import { useEffect, useRef, useState } from 'react';
import type { EventScope } from '../integration/event-history';

export type FinancialDestination = 'simulation' | 'research';
export type HandoffOrigin = 'Market' | 'Microstructure' | 'Capture & Replay';
export interface FinancialHandoffContext {
  origin: HandoffOrigin;
  destination: FinancialDestination;
  sourceLabel: string;
  scope: EventScope;
}

function ScopeDetails({ scope, sourceLabel }: { scope: EventScope | null; sourceLabel: string }) {
  return <dl className="financial-handoff-scope">
    <div><dt>Source</dt><dd>{sourceLabel || 'unavailable'} · {scope?.mode ?? 'unavailable'}<br />{scope?.sourceId ?? 'unavailable'}</dd></div>
    <div><dt>Instrument</dt><dd>{scope?.instrumentId ?? 'unavailable'}</dd></div>
    <div><dt>Session / generation</dt><dd>{scope ? `${scope.sessionId} / ${scope.generation}` : 'unavailable'}</dd></div>
    <div><dt>Admitted delivery at handoff</dt><dd>{scope?.highwater ?? 'unavailable'}{scope?.highwater === '0' ? ' · no deliveries admitted' : ''}</dd></div>
    <div><dt>Market frontier at handoff</dt><dd>{scope?.frontier ?? 'unavailable'}</dd></div>
    <div><dt>Source clock</dt><dd>{scope?.clockId ?? 'unavailable'}</dd></div>
  </dl>;
}

export function FinancialHandoffEntry({ origin, scope, sourceLabel, reason, onContinue }: {
  origin: HandoffOrigin;
  scope: EventScope | null;
  sourceLabel: string;
  reason: string | null;
  onContinue: (context: FinancialHandoffContext) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const identity = scope ? JSON.stringify([scope.sessionId, scope.generation, scope.sourceId, scope.sourceIdentity,
    scope.instrumentId, scope.mode, scope.clockId, scope.clockRevision]) : null;
  useEffect(() => {
    dialog.current?.close();
    setOpen(false);
  }, [identity, origin]);
  const close = () => {
    dialog.current?.close();
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  };
  return <>
    <button ref={trigger} type="button" className="financial-handoff-trigger" aria-label={`Analytical handoff from ${origin}`}
      title={`Analytical handoff from ${origin}`} aria-haspopup="dialog" aria-expanded={open} onClick={() => {
        dialog.current?.showModal();
        setOpen(true);
      }}>Handoff</button>
    <dialog ref={dialog} className="financial-handoff-dialog native-surface" aria-label="Analytical handoff"
      onCancel={event => { event.preventDefault(); close(); }} onClose={() => setOpen(false)}>
      <header><h2>Analytical handoff</h2><button type="button" aria-label="Close analytical handoff" onClick={close}>Close</button></header>
      {open && <>
        <p>From <strong>{origin}</strong> · current admitted source context only.</p>
        <ScopeDetails scope={scope} sourceLabel={sourceLabel} />
        {reason && <p role="status">Unavailable: {reason}</p>}
        <p>The destination receives one transient display reference at click time, not a selected historical docket event. No price, draft, run, report or seek is transferred. Existing tab choices and drafts stay unchanged.</p>
        <div className="financial-handoff-actions">
          {(['simulation', 'research'] as const).map(destination => <button key={destination} type="button" disabled={!scope}
            onClick={() => {
              if (!scope) return;
              close();
              onContinue({ origin, destination, sourceLabel, scope: { ...scope } });
            }}>Continue to {destination === 'simulation' ? 'Simulation' : 'Research'}</button>)}
        </div>
        <p>Simulation keeps its current account and native accounting frontier. Research reports remain independent offline evidence. Navigation does not configure, submit, resume or select either.</p>
      </>}
    </dialog>
  </>;
}

export function FinancialHandoffArrival({ context, onDismiss }: { context: FinancialHandoffContext; onDismiss: () => void }) {
  return <section className="financial-handoff-arrival" aria-label="Analytical handoff context">
    <header><strong>From {context.origin} → {context.destination === 'simulation' ? 'Simulation' : 'Research'}</strong>
      <button type="button" aria-label="Dismiss handoff context" onClick={onDismiss}>Dismiss</button></header>
    <p>Historical handoff reference · not current account state, an accounting frontier or an independent research report. No docket selection or economic actionability is transferred.</p>
    <details><summary>Handoff source context</summary><ScopeDetails scope={context.scope} sourceLabel={context.sourceLabel} /></details>
    <p>Current source may advance. Scope changes discard this reference; no draft, run, report, instrument or replay position was selected.</p>
  </section>;
}
