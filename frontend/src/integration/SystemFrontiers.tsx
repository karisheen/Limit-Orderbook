import { useLayoutEffect, useRef, useState } from 'react';
import { errorMessage, request } from '../api';
import type { MarketDataCursor, NativeMarketData } from '../api';
import type { Destination } from '../navigation/commands';
import type { RecordingsResponse } from '../workflow-api';
import { useNativeTerminal } from './NativeContext';
import { captureFrontierSummaries, matchesFrontierOwner, readOnlyPaperFrontier, retentionFrontierSummary } from './system-frontiers';
import type { CaptureFrontierSummary, PaperFrontierSummary, RetentionFrontierSummary } from './system-frontiers';
import './system-frontiers.css';

type Evidence<T> = { state: 'idle' | 'loading' } | { state: 'error'; message: string } | { state: 'ready'; value: T };
const idle = { state: 'idle' } as const;
const cursorLabel = (cursor: MarketDataCursor) => `D${cursor.delivery} · event ${cursor.event}`;

function ReadState({ evidence, idleText }: { evidence: Evidence<unknown>; idleText: string }) {
  if (evidence.state === 'ready') return null;
  return <p role={evidence.state === 'error' ? 'alert' : 'status'} className={evidence.state === 'error' ? 'system-frontier-warning' : 'caption'}>
    {evidence.state === 'error' ? `Unavailable at this read: ${evidence.message}` : evidence.state === 'loading' ? 'Reading native evidence…' : idleText}
  </p>;
}

function Reasons({ reasons }: { reasons: string[] }) {
  return reasons.length > 0 ? <ul className="system-frontier-reasons">{reasons.map((reason, index) => <li key={index}><code>{reason}</code></li>)}</ul> : null;
}

/** Mounted only in System Overview. No mount, visibility-resume or frame-driven queries. */
export function SystemFrontiers({ navigate }: { navigate: (destination: Destination) => void }) {
  const { terminal, connected, usable, fence } = useNativeTerminal();
  const { frame, busy, workflow } = terminal;
  const [visible, setVisible] = useState(() => document.visibilityState === 'visible');
  const [paper, setPaper] = useState<Evidence<PaperFrontierSummary>>(idle);
  const [capture, setCapture] = useState<Evidence<CaptureFrontierSummary[]>>(idle);
  const [retention, setRetention] = useState<Evidence<RetentionFrontierSummary>>(idle);
  const controllers = useRef<AbortController[]>([]);
  const ownedCaptureIds = useRef(new Set<string>());
  // Analytical unavailability does not erase a known connected native owner.
  // In particular, GET /recordings does not depend on /paper/query succeeding.
  const ownerReadable = connected && !!frame && !busy && !['loading', 'seeking'].includes(frame.status);
  const marketReadable = ownerReadable && usable && frame?.selection.instrument_id !== null;
  const paperReadable = ownerReadable && frame?.source.mode !== 'live';
  const metadataStatus = frame?.selection.metadata_status;
  const metadataVersion = frame?.selection.metadata_version;

  useLayoutEffect(() => { ownedCaptureIds.current.clear(); }, [fence]);
  useLayoutEffect(() => {
    const discard = () => {
      for (const controller of controllers.current) controller.abort();
      controllers.current = [];
      setPaper(idle);
      setCapture(idle);
      setRetention(idle);
    };
    discard();
    const visibility = () => {
      setVisible(document.visibilityState === 'visible');
      if (document.visibilityState !== 'visible') discard();
    };
    document.addEventListener('visibilitychange', visibility);
    return () => {
      for (const controller of controllers.current) controller.abort();
      controllers.current = [];
      document.removeEventListener('visibilitychange', visibility);
    };
  }, [fence, ownerReadable, marketReadable, paperReadable, metadataStatus, metadataVersion]);

  const pending = paper.state === 'loading' || capture.state === 'loading' || retention.state === 'loading';
  const read = () => {
    if (!ownerReadable || !frame || document.visibilityState !== 'visible' || pending) return;
    for (const controller of controllers.current) controller.abort();
    const captureController = new AbortController();
    controllers.current = [captureController];
    const current = (controller: AbortController) => !controller.signal.aborted && document.visibilityState === 'visible';
    setPaper(paperReadable ? { state: 'loading' } : idle);
    setCapture({ state: 'loading' });
    setRetention(marketReadable ? { state: 'loading' } : idle);

    if (paperReadable) {
      const paperController = new AbortController();
      controllers.current.push(paperController);
      void readOnlyPaperFrontier(frame,
        (path, input, signal) => workflow(path, input, signal, undefined, signal), paperController.signal)
        .then(summary => {
          if (current(paperController)) setPaper(summary ? { state: 'ready', value: summary } : idle);
        }).catch(cause => { if (current(paperController)) setPaper({ state: 'error', message: errorMessage(cause) }); });
    }

    void request<RecordingsResponse>('/recordings', undefined, captureController.signal)
      .then(response => {
        if (!current(captureController)) return;
        const summaries = captureFrontierSummaries(response.recordings, frame, frame.selection.instrument_id, ownedCaptureIds.current);
        for (const summary of summaries) if (summary.relation === 'owner') ownedCaptureIds.current.add(summary.id);
        setCapture({ state: 'ready', value: summaries });
      }).catch(cause => { if (current(captureController)) setCapture({ state: 'error', message: errorMessage(cause) }); });

    if (marketReadable) {
      const marketController = new AbortController();
      controllers.current.push(marketController);
      void workflow<NativeMarketData>('/market-data', { after_delivery: '0', after_event: -1, limit: 1 }, marketController.signal, undefined, marketController.signal)
        .then(response => {
          if (!current(marketController)) return;
          if (!matchesFrontierOwner(response, frame)) throw new Error('Retention evidence belongs to another native owner or generation.');
          setRetention({ state: 'ready', value: retentionFrontierSummary(response) });
        }).catch(cause => { if (current(marketController)) setRetention({ state: 'error', message: errorMessage(cause) }); });
    }
  };

  // Render gates prevent obsolete facts flashing before layout cleanup runs.
  const financial = visible && paperReadable && paper.state === 'ready' ? paper.value : null;
  const captures = visible && ownerReadable && capture.state === 'ready' ? capture.value : null;
  const retained = visible && marketReadable && retention.state === 'ready' ? retention.value : null;
  const currentMarket = visible && connected && !busy && frame && !['loading', 'seeking'].includes(frame.status) ? frame : null;
  return <section className="system-frontiers" aria-label="Workflow evidence" data-testid="system-frontiers">
    <header className="system-frontiers-heading">
      <div><h2>Workflow frontiers</h2><p className="caption">Independent native evidence · read once, never polled.</p></div>
      <button type="button" onClick={read} disabled={!ownerReadable || !visible || pending}>Read workflow evidence</button>
    </header>
    {!ownerReadable && <p className="caption" role="status">A known connected owner is required. Evidence is cleared while changing source, disconnected, loading, seeking or busy.</p>}
    <div className="system-frontier-ledger" role="table" aria-label="Market capture and financial evidence ledger">
      <div className="system-frontier-row" role="row" data-testid="system-accounting"
        data-session-id={financial?.envelope.session_id}
        data-generation={financial?.envelope.generation}
        data-run-id={financial?.run?.id}
        data-envelope-delivery={financial?.envelope.delivery_index}
        data-accounting-delivery={financial?.accountingDelivery ?? undefined}>
        <h4 role="rowheader">Financial</h4>
        <div role="cell">
          {frame?.source.mode === 'live' ? <>
            <strong className="system-frontier-state system-frontier-warning">Live accounting unavailable to read-only inspection</strong>
            <details><summary>Why System does not read live accounting</summary><p>Native /paper/query can advance accounting time and settle funding or freeze the run. System does not issue this request for live sources, even if accounting might already be frozen. Use Simulation for the deliberate existing operator workflow.</p></details>
          </> : <ReadState evidence={paper} idleText="Accounting not read · no prefix inferred." />}
          {financial && <>
            <strong className={`system-frontier-state${financial.reasons.includes('paper_frozen') ? ' system-frontier-warning' : ''}`}>{financial.state}</strong>
            {financial.comparable ? <div className="system-frontier-graphic" role="img" aria-label={`Accounting prefix D${financial.accountingDelivery}; Market envelope D${financial.envelope.delivery_index}; ${financial.relation === 'same' ? 'same native delivery' : 'accounting behind read-time market'}; ordinal comparison, not elapsed time`}>
              <span>Accounting prefix <b>D{financial.accountingDelivery}</b></span><span className="system-frontier-link" aria-hidden="true" /><span>Market envelope <b>D{financial.envelope.delivery_index}</b></span>
              <small>{financial.relation === 'same' ? 'Same native delivery' : 'Accounting behind market'} · at paper read, not latest market · ordinal, not elapsed time</small>
            </div> : <dl className="system-frontier-values">
              <div><dt>Accounting prefix</dt><dd>{financial.accountingDelivery === null ? 'Unavailable · no configured run' : `D${financial.accountingDelivery} · not comparable as current accounting`}</dd></div>
              <div><dt>Market envelope</dt><dd>D{financial.envelope.delivery_index} · at paper read, not latest market</dd></div>
            </dl>}
            {financial.reasons.includes('paper_frozen') && <p className="system-frontier-warning" role="alert"><code>paper_frozen</code>{financial.reasons.includes('observation_gap') && <> · <code>observation_gap</code></>} · retained accounting only; reading does not resume or revalue.</p>}
            <details><summary>Native reasons, read identity and accounting clock</summary>
              <Reasons reasons={financial.reasons} />
              {financial.reasons.includes('paper_frozen') && <p>Balances and exposure remain at the last valid accounting prefix. Marks and unrealized values are not current market valuation. Reading again does not settle skipped funding.</p>}
              {financial.reasons.includes('observation_gap') && <p>Missing observations are not recovered by a later market envelope.</p>}
              <p>Owner {financial.envelope.session_id} · generation {financial.envelope.generation} · native source {financial.envelope.source_identity}</p>
              {financial.run && <p>Run {financial.run.id} · revision {financial.run.revision} · run source {financial.run.source}</p>}
              <p>Accounting snapshot.at: {financial.at ? `clock ${financial.at.clock_id} · mono ns ${financial.at.mono_ns} · wall ns ${financial.at.wall_ns ?? 'unavailable'}` : 'unavailable'}. No subtraction across clocks. Equal delivery is not a health or recovery verdict.</p>
              <p>Retained balances and accounting exposure are separate from book marks and unrealized values. Exact balances, positions and valuation reasons belong in Simulation; no totals or browser valuation here.</p>
            </details>
          </>}
          <div className="system-frontier-actions"><button type="button" onClick={() => navigate('simulation')}>Inspect Simulation</button><span>Navigation only</span></div>
        </div>
      </div>
      <div className="system-frontier-row" role="row">
        <h4 role="rowheader">Market</h4>
        <div role="cell">
          {currentMarket ? <>
            <strong className="system-frontier-state">Selected-market readiness: {currentMarket.health.ready ? 'ready' : 'not ready'}</strong>
            <p className="system-frontier-market-state"><span>Latest frame · {currentMarket.status}</span><b>{currentMarket.replay ? `D${currentMarket.replay.cursor.delivery_index}` : 'Delivery unavailable in live frame'}</b>{currentMarket.health.reasons.length > 0 && <code>{currentMarket.health.reasons[0]}</code>}</p>
            <details><summary>Selected market, native health and book quality</summary>
              <p>{currentMarket.source.mode} · {currentMarket.selection.instrument_id ?? 'Selected instrument unavailable'} · {currentMarket.source.synthetic ? 'synthetic' : 'not marked synthetic'}</p>
              <Reasons reasons={currentMarket.health.reasons} />
              <p>Selected book: {currentMarket.book ? `${currentMarket.book.quality.lifecycle} · ${currentMarket.book.quality.integrity}` : 'unavailable'}. Book presence alone does not establish readiness.</p>
              {currentMarket.book && <Reasons reasons={currentMarket.book.quality.reason_codes} />}
              <p>Read-time envelopes remain separate from this latest frame. Book quality and recorded-source provenance are not managed capture ownership or financial eligibility.</p>
            </details>
          </> : <p>Current market evidence unavailable.</p>}
        </div>
      </div>
      <div className="system-frontier-row" role="row" data-testid="system-capture">
        <h4 role="rowheader">Capture</h4>
        <div role="cell">
          <ReadState evidence={capture} idleText="Managed capture not read." />
          {captures && (captures.length ? captures.map(row => <div className="system-capture-evidence" key={row.id} data-recording-id={row.id} data-relation={row.relation}>
            <strong className="system-frontier-state">{row.status} · {row.relation === 'owner' ? 'owned at read' : row.relation === 'admitted-source' ? 'exact admitted recording source' : 'previously owned · now released'}</strong>
            <details><summary>Capture identity, declared scope and native reasons</summary>
              <p>{row.label || 'Managed capture'} · {row.id}</p>
              <p>{row.scope === null ? 'Declared scope unavailable' : `Declared ${row.scope} scope · ${row.instruments} instruments · ${row.channels} channels`}{row.selectedIncluded === null ? '' : row.selectedIncluded ? ' · selected instrument included' : ' · selected instrument outside declared scope'}</p>
              <Reasons reasons={row.reasons} />
              <p>Exact admitted recording source is not ownership. Released ownership alone does not prove a complete capture.</p>
            </details>
          </div>) : <strong className="system-frontier-state">No capture matched this inspection scope.</strong>)}
          <div className="system-frontier-actions"><button type="button" onClick={() => navigate('capture')}>Inspect Capture</button><span>Navigation only</span></div>
        </div>
      </div>
    </div>
    <details><summary>Inspection boundaries and safe handoffs</summary>
      <p>Explicit point-in-time inspection, not monitoring. Reads finish independently; no polling, retry or financial action. Later market movement does not resume or revalue accounting. Inspect Simulation and Inspect Capture only navigate to the existing operator workflows.</p>
      <p>Capture matches require this owner, the exact admitted recording source, or a previously observed owned capture. Foreign and unlinked released captures are not attributed to this session. Read-time directory state and declared scope do not prove per-channel delivery coverage.</p>
    </details>
    <details className="system-frontier-retention" data-testid="system-retention">
      <summary>Market retention · independent read-time bounds</summary>
      <ReadState evidence={retention} idleText={marketReadable ? 'Retention not read.' : 'Selected-market retention unavailable; the connected owner can still be inspected for capture and paper evidence.'} />
      {retained && <>
        <dl className="system-frontier-values">
          <div><dt>Global inclusive retirement floor</dt><dd>{cursorLabel(retained.retention.floor)}</dd></div>
          <div><dt>Returned page cursor</dt><dd>{cursorLabel(retained.cursor)}</dd></div>
          <div><dt>Admitted highwater at read</dt><dd>D{retained.highwater}</dd></div>
          <div><dt>Requested cursor gap</dt><dd>{retained.gap ? 'true' : 'false'}</dd></div>
          <div><dt>More page data</dt><dd>{retained.has_more ? 'true · not fetched' : 'false'}</dd></div>
        </dl>
        <h4>Per-stream inclusive retirement floors</h4>
        {Object.keys(retained.retention.stream_floors).length ? <ul>{Object.entries(retained.retention.stream_floors).map(([stream, cursor]) => <li key={stream}><code>{stream}</code>: {cursorLabel(cursor)}</li>)}</ul> : <p>No per-stream floors reported; not proof of complete retention.</p>}
        <p className="caption">Source {retained.source_identity} · owner {retained.session_id} · generation {retained.generation}. Bounds apply independently of the returned page. The one-item page is discarded; no page draining or chart query.</p>
      </>}
      <p className="caption">Rows at or below each applicable floor are retired. Cursor and highwater are separate from those inclusive bounds. A false gap or an empty page does not prove continuity or capture completeness.</p>
    </details>
  </section>;
}
