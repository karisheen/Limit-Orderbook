import { useEffect, useLayoutEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { request } from '../api';
import { useSessionStore } from '../orderflow/lib/session/SessionContext';
import { useNativeTerminal } from './NativeContext';
import { defaultEventWindow, describeEvent, EventHistoryQuery, eventHistoryPath, eventScope, eventUnits, parseEventWindow, sameEventScope, sampleIsAdmitted } from './event-history';
import type { EventHistoryResponse, EventSample, EventScope } from './event-history';
import { traderReason } from '../terminal-incident';
import './event-docket.css';

interface EventDocketProps {
  active: boolean;
  onClose: () => void;
  canOpenLens: boolean;
  onLens: (view: 'resting' | 'executed') => void;
  onStageSeek: (delivery: string) => void;
}
interface Draft { scope: EventScope; start: string; end: string; limit: string }
const filters = ['all', 'Book', 'Trade', 'Reference', 'Context', 'Control', 'Gap', 'Unknown payload'];

function ExactDisclosure({ label, active, value, testId }: {
  label: string; active: boolean; value: () => unknown; testId?: string;
}) {
  const [open, setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{label}</summary>
    {active && open && <pre data-testid={testId}>{JSON.stringify(value(), null, 2)}</pre>}
  </details>;
}

function describeTraderEvent(...args: Parameters<typeof describeEvent>) {
  const description = describeEvent(...args);
  const payload = args[0].payload;
  if (description.kind === 'Gap') return { ...description,
    summary: `History gap · continuity lost: ${payload.continuity_lost === true ? 'yes' : payload.continuity_lost === false ? 'no' : 'unknown'} · capture loss reported: ${payload.capture_lost === true ? 'yes' : payload.capture_lost === false ? 'no' : 'unknown'}. ${traderReason(String(payload.reason_code ?? 'gap'))}` };
  if (description.kind === 'Control') return { ...description,
    summary: `${payload.kind === 'disconnect' ? 'Connection ended' : payload.kind === 'source_change' ? 'Source observation period changed' : payload.kind === 'reset' ? 'Book reset' : 'Stream control'}. ${traderReason(String(payload.reason_code ?? 'unknown'))}` };
  if (description.kind === 'Book' && Array.isArray(payload.changes)) return { ...description,
    summary: `${payload.kind === 'snapshot' ? 'Book snapshot' : 'Book update'} · ${payload.changes.length} changes · depth ${payload.subscribed_depth ?? 'unknown'}${payload.reset_reason ? ` · ${traderReason(String(payload.reset_reason))}` : ''}` };
  return description;
}

function describeEventReadReason(reason: string) {
  if (reason === 'HTTP 409: obsolete session generation') {
    return 'The requested event window could not be read because the active session generation changed. This does not mean the window is empty or has no events. Read the event window again explicitly; no automatic retry was attempted.';
  }
  return traderReason(reason);
}

export function EventDocket({ active, onClose, canOpenLens, onLens, onStageSeek }: EventDocketProps) {
  const { terminal, usable, instrument } = useNativeTerminal();
  const admission = useSessionStore(state => state.nativeAdmission);
  const { frame } = terminal;
  const authority = eventScope(frame, admission, usable);
  const scope = authority.scope;
  const [visible, setVisible] = useState(() => document.visibilityState === 'visible');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);
  const [filter, setFilter] = useState('all');
  const [selection, setSelection] = useState<{ window: EventSample['window']; index: number } | null>(null);
  const [inputScope, setInputScope] = useState<EventScope | null>(scope);
  const matchingAdmission = frame && admission && admission.sessionId === frame.session_id
    && admission.generation === frame.generation && admission.sourceId === frame.source.id ? admission : null;
  const nativeDelivery = frame?.source.mode === 'live' ? matchingAdmission?.highwater : frame?.replay?.cursor.delivery_index;
  const inputScopeChanged = !!inputScope && (
    (!!scope && !sameEventScope(inputScope, scope))
    || (!!frame && (inputScope.sessionId !== frame.session_id || inputScope.generation !== frame.generation
      || inputScope.sourceId !== frame.source.id || inputScope.mode !== frame.source.mode
      || (!!frame.selection.instrument_id && inputScope.instrumentId !== frame.selection.instrument_id)))
    || (!!matchingAdmission && (inputScope.clockRevision !== matchingAdmission.clockRevision
      || (!!matchingAdmission.clockId && inputScope.clockId !== matchingAdmission.clockId)
      || (!!matchingAdmission.sourceIdentity && inputScope.sourceIdentity !== matchingAdmission.sourceIdentity)))
  );
  // Retain accepted input through unresolved evidence, but discard it on a proven
  // boundary before rendering new-owner controls. Returning to an old owner cannot revive it.
  if (inputScopeChanged) {
    setInputScope(scope);
    setDraft(null);
    setInputError(null);
    setSelection(null);
  } else if (!inputScope && scope) {
    setInputScope(scope);
  }
  const query = useMemo(() => new EventHistoryQuery((input, signal) => request<EventHistoryResponse>(
    eventHistoryPath(input), undefined, signal, 'GET', undefined, { timeoutMs: 10_000 })), []);
  const state = useSyncExternalStore(query.subscribe, query.getSnapshot);
  const mutationUnavailable = terminal.busy || !!frame?.health.reasons.some(reason => reason === 'owner_busy' || reason === 'last_completed_presentation');
  const replayNeedsPause = !!frame && frame.source.mode !== 'live' && !['paused', 'ended'].includes(frame.status);
  const zeroAdmission = usable && nativeDelivery === '0';
  const readReason = zeroAdmission ? 'No admitted deliveries to read.' : authority.reason
    ?? (mutationUnavailable ? 'Terminal mutation or retained owner-busy presentation; event reads unavailable.'
      : replayNeedsPause ? 'Pause replay before reading a fixed event window.'
        : scope && scope.mode !== 'live' && scope.highwater !== scope.frontier ? 'Waiting for native bridge admission to match the replay delivery and clock.'
          : !visible ? 'Event reads are suspended while the document is hidden.' : null);
  useLayoutEffect(() => {
    query.update(scope, active && visible && document.visibilityState === 'visible' && !readReason);
  });
  useEffect(() => {
    if (!active) return;
    const changed = () => {
      const next = document.visibilityState === 'visible';
      if (!next) query.suspend();
      setVisible(next);
    };
    changed();
    document.addEventListener('visibilitychange', changed);
    return () => { document.removeEventListener('visibilitychange', changed); };
  }, [active, query]);
  useEffect(() => () => query.dispose(), [query]);

  const sample = state.data && sampleIsAdmitted(state.data, scope) ? state.data : null;
  const defaults = scope ? defaultEventWindow(scope) : { start: '', end: '', limit: 100 };
  const fields = draft ?? { start: defaults.start, end: defaults.end, limit: String(defaults.limit) };
  const readReady = active && visible && document.visibilityState === 'visible' && !!scope && !readReason;
  const fieldsDisabled = !readReady || state.busy;
  const selectedIndex = selection && selection.window === sample?.window ? selection.index : null;
  const selected = selectedIndex === null ? null : sample?.rows[selectedIndex];
  const described = selected ? describeTraderEvent(selected.envelope, instrument) : null;
  const units = selected ? eventUnits(selected.envelope, instrument) : null;
  const descriptions = useMemo(() => active ? sample?.rows.map((row, index) => ({ row, index, description: describeTraderEvent(row.envelope, instrument) })) ?? [] : [], [active, sample, instrument]);
  const rows = useMemo(() => descriptions.filter(item => filter === 'all' || item.description.kind === filter), [descriptions, filter]);
  const selectedOutsideFilter = !!selected && !rows.some(item => item.index === selectedIndex);
  const status = state.busy ? 'reading' : readReason ? 'unavailable' : state.error ? 'error'
    : sample ? sample.complete ? 'complete' : 'incomplete' : 'idle';
  const editField = (field: 'start' | 'end' | 'limit', value: string) => {
    if (fieldsDisabled || !scope) return;
    setDraft({ ...fields, scope, [field]: value });
    setInputError(null);
  };
  if (!active) return null;
  return <section className="event-docket" aria-label="Event docket" aria-busy={state.busy}>
    <header className="event-docket-heading">
      <h2>Event docket</h2>
      <button type="button" onClick={onClose} aria-label="Close event docket">Close</button>
    </header>
    <div className="event-docket-owner">
      <strong>{frame?.source.label ?? 'Source unavailable'}</strong>
      <dl>
        <dt>Current delivery</dt><dd><span data-testid="docket-admission">{nativeDelivery !== undefined ? `D${nativeDelivery}` : 'unavailable'}</span> · {frame?.source.mode ?? 'unknown'}</dd>
        <dt>Terminal generation</dt><dd>{usable && frame ? frame.generation : 'unavailable'}</dd>
        <dt>Clock</dt><dd>{scope?.clockId ?? 'unavailable'}</dd>
        <dt>Primary</dt><dd>{frame?.selection.instrument_id ?? 'unavailable'}</dd>
      </dl>
    </div>
    <form className="event-window-form" onSubmit={event => {
      event.preventDefault();
      if (!scope || fieldsDisabled || document.visibilityState !== 'visible') return;
      try {
        const window = parseEventWindow(fields.start, fields.end, fields.limit, scope);
        setDraft({ scope, start: window.start, end: window.end, limit: String(window.limit) });
        setInputError(null);
        void query.read(window);
      } catch (error) { setInputError(error instanceof Error ? error.message : String(error)); }
    }}>
      <label>Start delivery<input aria-label="Start delivery" inputMode="numeric" pattern="[0-9]+" maxLength={19} required disabled={fieldsDisabled} value={fields.start} onChange={event => editField('start', event.target.value)} /></label>
      <label>End delivery<input aria-label="End delivery" inputMode="numeric" pattern="[0-9]+" maxLength={19} required disabled={fieldsDisabled} value={fields.end} onChange={event => editField('end', event.target.value)} /></label>
      <label>Event limit<input aria-label="Event limit" inputMode="numeric" pattern="[0-9]+" maxLength={4} required disabled={fieldsDisabled} value={fields.limit} onChange={event => editField('limit', event.target.value)} /></label>
      <button type="submit" disabled={fieldsDisabled}>Read event window</button>
    </form>
    {draft && !scope && <div className="event-draft-fence" role="status">
      <p>Draft retained for generation {draft.scope.generation} · clock {draft.scope.clockId}. Waiting for its owner and clock; entries are unchanged.</p>
    </div>}
    <details className="event-docket-policy"><summary>Read limits and evidence policy</summary>
      <p>Inclusive 1–16 deliveries · up to 1000 events total · 1 MiB retained-response budget. Sequential singleton reads only; no automatic polling or continuation.</p>
      <p>Retained evidence is not an atomic market snapshot or continuity certificate. Each delivery is queried separately.</p>
    </details>
    {inputError && <p role="alert">{traderReason(inputError)} Choose 1–16 deliveries within the current delivery and an event limit of 1–1000.</p>}
    {state.error && <p role="alert">{describeEventReadReason(state.error)}</p>}
    {(inputError || state.error || sample?.reason) && <ExactDisclosure label="Event read diagnostics" active={active && visible} value={() => ({ input_error: inputError, read_error: state.error, window_reason: sample?.reason })} />}
    <div className="event-docket-status" role="status" data-testid="event-query-status" data-state={status}>
      {state.busy ? 'Reading fixed event window…' : sample ? <>
        {readReason && <span>{readReason} </span>}
        <strong>{readReason ? sample.complete ? 'Retained completed read' : 'Retained incomplete window' : sample.complete ? 'Read complete' : 'Incomplete event window'}</strong>
        {' · '}{sample.rows.length} envelopes · requested D{sample.window.start}–D{sample.window.end}
        {' · '}last examined {sample.examined ? `D${sample.examined}` : 'none'} · complete through {sample.completeThrough ? `D${sample.completeThrough}` : 'none'}.
        {sample.reason && sample.reason !== state.error && <span> {describeEventReadReason(sample.reason)}</span>}
        {!sample.complete && <span> Unexamined suffix: {sample.examined && BigInt(sample.examined) < BigInt(sample.window.end)
          ? `D${BigInt(sample.examined) + 1n}–D${sample.window.end}` : sample.examined ? 'none; the last examined delivery may be incomplete' : `D${sample.window.start}–D${sample.window.end}`}.</span>}
        {sample.complete && sample.rows.length === 0 && <span> No matching primary-instrument envelopes in this admitted window.</span>}
      </> : readReason ?? (state.error ? describeEventReadReason(state.error) : 'Choose an admitted window and read explicitly.')}
    </div>
    {sample && <>
      <div className="event-docket-scope">
        <ExactDisclosure label="Exact query and terminal scope" active={active && visible} value={() => ({
          scope: sample.scope, requested_window: sample.window, last_examined_delivery: sample.examined,
          complete_through_delivery: sample.completeThrough, complete: sample.complete, accounted_bytes: sample.bytes,
        })} />
      </div>
      <label className="event-filter">Filter events<select aria-label="Filter events" value={filter} onChange={event => setFilter(event.target.value)}>
        {filters.map(kind => <option key={kind} value={kind}>{kind === 'all' ? 'All event types' : kind}</option>)}
      </select></label>
      {sample.rows.length > 0 && rows.length === 0 && <p>No matching event type in this retained sample. Filtering does not request more history.</p>}
      {!selected && sample.rows.length > 0 && <p className="event-selection-note">Select an event row to inspect its envelope or stage its delivery.</p>}
      {selectedOutsideFilter && selected && <p className="event-selection-note">Selected D{selected.delivery} · {described?.kind} is outside this filter. Its details remain below; filtering does not change selection.</p>}
      <div className="event-docket-body">
        <ol className="event-docket-list" aria-label="Native event envelopes">
          {rows.map(({ row, index, description }) => <li key={`${row.delivery}:${row.nativePosition}`}>
            <button type="button" data-delivery={row.delivery} data-event-index={row.envelope.event_index}
              aria-label={`Delivery ${row.delivery} ${description.kind} ordinal ${row.envelope.ingest_ordinal} event ${row.envelope.event_index}`}
              aria-pressed={index === selectedIndex} onClick={() => setSelection({ window: sample.window, index })}>
              <span className="event-row-identity"><strong>D{row.delivery}</strong><b>{description.kind}</b><span>{row.envelope.key.channel}</span></span>
              <span className="event-row-summary">{description.summary}</span>
              <span className="event-row-order">Ordinal {row.envelope.ingest_ordinal} · native event index {row.envelope.event_index}{!row.singletonComplete ? ' · partial singleton' : ''}</span>
            </button>
          </li>)}
        </ol>
        {selected && described && units && <section className="event-docket-detail" aria-label="Selected event envelope"
          key={`${selected.delivery}:${selected.nativePosition}`}
          data-delivery={selected.delivery} data-event-index={selected.envelope.event_index}>
          <h3>Selected D{selected.delivery} · {described.kind}</h3>
          {selectedOutsideFilter && <p className="event-selection-note">Outside the current event filter.</p>}
          <p>{described.summary}</p>
          <p className="event-selection-context">Selected event D{selected.delivery} · current admission {nativeDelivery !== undefined ? `D${nativeDelivery}` : 'unavailable'}. Current book and historical candles are separate evidence; no chart selection or clock alignment is implied.</p>
          <div className="event-docket-actions">
            <button type="button" disabled={!frame?.replay || !readReady || mutationUnavailable}
              onClick={() => { if (readReady && document.visibilityState === 'visible' && sampleIsAdmitted(sample, scope) && !terminal.busy) onStageSeek(selected.delivery); }}>Stage delivery for seek</button>
            <button type="button" disabled={!canOpenLens || !readReady || mutationUnavailable} onClick={() => onLens('resting')}>Inspect Resting</button>
            <button type="button" disabled={!canOpenLens || !readReady || mutationUnavailable} onClick={() => onLens('executed')}>Inspect Executed</button>
          </div>
          <p className="event-docket-policy">Stage fills Seek delivery only; press Seek to reconstruct. Inspect opens the current primary, not this event.</p>
          {!frame?.replay && <p>Replay seek is unavailable for this owner.</p>}
          {!canOpenLens && <p>Analytical lenses are unavailable for the current presentation.</p>}
          <dl>
            <dt>Delivery attribution</dt><dd>Singleton D{selected.delivery} · native position {selected.nativePosition + 1}</dd>
            <dt>Native receive order</dt><dd>Ordinal {selected.envelope.ingest_ordinal} · event index {selected.envelope.event_index}</dd>
            <dt>Generation</dt><dd>{sample.scope.generation}</dd>
            <dt>Event clock</dt><dd>{selected.envelope.clock_id ?? 'unavailable'}{selected.envelope.clock_id !== sample.scope.clockId ? ' · differs from admission clock; no cross-clock subtraction' : ''}</dd>
            <dt>Price / quantity / settlement units</dt><dd>{units.price} / {units.quantity} / {units.settlement}</dd>
          </dl>
          {described.boundary && <p>Native boundary evidence. Inspect its exact reason and stream scope; do not join analytical history across it by timestamp alone.</p>}
          <details><summary>Event provenance and eligibility</summary>
            <dl>
              <dt>Source session / segment</dt><dd>{selected.envelope.session_id} / {selected.envelope.segment_id}</dd>
              <dt>Terminal session / generation</dt><dd>{sample.scope.sessionId} / {sample.scope.generation}</dd>
              <dt>Stream / connection / epoch</dt><dd>{selected.envelope.stream_id} / {selected.envelope.connection_id} / {selected.envelope.connection_epoch}</dd>
              <dt>Metadata version / source mode</dt><dd>{selected.envelope.instrument_metadata_version} / {selected.envelope.source_mode}</dd>
              <dt>Receive wall / monotonic (ns)</dt><dd>{selected.envelope.receive_wall_ns ?? 'unavailable'} / {selected.envelope.receive_mono_ns ?? 'unavailable'}</dd>
              <dt>Exchange wall (ns) / kind</dt><dd>{selected.envelope.exchange_event_wall_ns ?? 'unavailable'} / {selected.envelope.exchange_time_kind ?? 'unavailable'}</dd>
              <dt>Per-event analytical eligibility</dt><dd>Not reported by history. A normalized event is not proof of candle, profile or current-book eligibility.</dd>
            </dl>
          </details>
          <ExactDisclosure label="Exact key" active={active && visible} value={() => selected.envelope.key} />
          <ExactDisclosure label="Exact event envelope" active={active && visible} testId="exact-event-envelope" value={() => selected.envelope} />
          <ExactDisclosure label="Exact delivery attribution" active={active && visible} value={() => ({
            request: selected.request,
            response: { generation: sample.scope.generation, cursor: selected.responseCursor, truncated: selected.responseTruncated },
            singleton_complete: selected.singletonComplete,
            native_array_position: selected.nativePosition, delivery_attributed_by_singleton: selected.delivery,
          })} />
        </section>}
      </div>
    </>}
    {frame?.book && <details className="event-current-book"><summary>Current book quality — not selected event eligibility</summary>
      <p>Current book {frame.book.instrument_id} · revision {frame.book.revision} · source clock {frame.book.asof.clock_id}.</p>
      <p>Lifecycle {frame.book.quality.lifecycle} · integrity {frame.book.quality.integrity} · capture complete {String(frame.book.quality.capture_complete)}.</p>
      <p>Reasons: {frame.book.quality.reason_codes.map(traderReason).join(' ') || 'none reported'}. History gaps can report continuity lost without capture lost.</p>
      <ExactDisclosure label="Exact current-book reason codes" active={active && visible} value={() => frame.book?.quality.reason_codes} />
    </details>}
  </section>;
}
