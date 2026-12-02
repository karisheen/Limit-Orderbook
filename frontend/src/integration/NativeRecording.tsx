import { useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ApiError, errorMessage, request } from '../api';
import type { ManagedRecording, RecordingMutationResponse, RecordingsResponse } from '../workflow-api';
import { useNativeTerminal } from './NativeContext';
import { ownedSessionRecording, settledRecordingStop } from './nativeWorkspace';
import { recordingCatalog, recordingLabel, recordingScopeKnown, visibleRecordings } from './recordingCatalog';
import type { RecordingEntry, RecordingFilter, RecordingSort } from './recordingCatalog';
import './recording-catalog.css';

export function NativeRecording({ active }: { active: boolean }) {
  const { terminal, connected, fence, selectSource } = useNativeTerminal();
  const { frame, catalog } = terminal;
  const [recordings, setRecordings] = useState<RecordingsResponse['recordings']>([]);
  const [captureScope, setCaptureScope] = useState<ManagedRecording['scope']>('instrument');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [listingError, setListingError] = useState<string | null>(null);
  const ambiguousStop = useRef<{ id: string; message: string } | null>(null);
  const operation = useRef<AbortController | null>(null);
  const listing = useRef<AbortController | null>(null);
  const [revision, setRevision] = useState(0);
  const [listingReady, setListingReady] = useState(false);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<RecordingFilter>('all');
  const [sort, setSort] = useState<RecordingSort>('label');
  const [inspectedKey, setInspectedKey] = useState<string | null>(null);
  const loadNoticeId = useId();
  useLayoutEffect(() => {
    operation.current?.abort();
    setPending(false);
    setError(null);
    setListingError(null);
    ambiguousStop.current = null;
    setCaptureScope('instrument');
    return () => operation.current?.abort();
  }, [fence]);
  useLayoutEffect(() => {
    let timer: number | undefined;
    let controller: AbortController | undefined;
    const visible = () => active && document.visibilityState === 'visible';
    const stop = () => {
      controller?.abort();
      clearTimeout(timer);
      setListingReady(false);
    };
    const refresh = async () => {
      if (pending || (!visible() && !ambiguousStop.current)) return;
      const flight = new AbortController();
      controller = flight;
      listing.current = flight;
      try {
        const result = await request<RecordingsResponse>('/recordings', undefined, flight.signal);
        if (!flight.signal.aborted) {
          setRecordings(result.recordings);
          setListingError(null);
          setListingReady(visible());
          const stopped = ambiguousStop.current;
          if (stopped && settledRecordingStop(result.recordings, stopped.id)) {
            ambiguousStop.current = null;
            setError(current => current === stopped.message ? null : current);
          }
        }
      } catch (cause) {
        if (!flight.signal.aborted) { setListingReady(false); setListingError(errorMessage(cause)); }
      } finally {
        if (!flight.signal.aborted && !pending && (visible() || ambiguousStop.current)) {
          timer = window.setTimeout(() => void refresh(), 3000);
        }
      }
    };
    // Departure/visibility changes synchronously cancel ordinary reads. Only
    // an ambiguous Stop may keep reading until native ownership is released.
    // Mutation controllers belong to the native fence, never this task gate.
    const visibility = () => { stop(); void refresh(); };
    document.addEventListener('visibilitychange', visibility);
    visibility();
    return () => { stop(); document.removeEventListener('visibilitychange', visibility); };
  }, [active, fence, revision, pending]);
  const confirmed = active && document.visibilityState === 'visible' && listingReady;
  const ownedRecording = confirmed ? ownedSessionRecording(recordings, frame?.session_id) : undefined;
  const ownedId = ownedRecording?.id;
  // A retained directory with a failed refresh cannot authorize source loading.
  const sources = catalog && !terminal.catalogError ? catalog.sources : null;
  const library = useMemo(() => recordingCatalog(confirmed ? recordings : null, sources, frame?.session_id),
    [confirmed, recordings, sources, frame?.session_id]);
  const rows = useMemo(() => visibleRecordings(library.entries, search, filter, sort), [library.entries, search, filter, sort]);
  const inspected = library.entries.find(entry => entry.key === inspectedKey);
  const loadBlocked = !confirmed || !connected || terminal.busy || pending || !!ownedId || !!ambiguousStop.current;
  const capture = async (action: 'start' | 'stop') => {
    if (!confirmed || pending || !frame || (action === 'stop' ? !ownedRecording : !!ownedRecording || !!ambiguousStop.current)) return;
    operation.current?.abort();
    listing.current?.abort();
    const controller = new AbortController();
    operation.current = controller;
    setPending(true);
    setError(null);
    ambiguousStop.current = null;
    try {
      // Durable reconnect/finalization is not a ten-second analytical query.
      // The owner fence still aborts obsolete requests; the server joins cleanup.
      const result = await request<RecordingMutationResponse>(`/recordings/${action}`, {
        session_id: frame.session_id, generation: frame.generation,
        ...(action === 'stop' ? { id: ownedId } : { scope: captureScope }),
      }, controller.signal);
      if (controller.signal.aborted) return;
      setRecordings(result.recordings);
      setRevision(value => value + 1);
    } catch (cause) {
      if (!controller.signal.aborted) {
        const message = errorMessage(cause);
        if (action === 'stop' && ownedId && cause instanceof ApiError && cause.status === 408) {
          ambiguousStop.current = { id: ownedId, message };
        }
        setError(message);
        setRevision(value => value + 1);
      }
    } finally { if (!controller.signal.aborted) setPending(false); }
  };
  return <section className="native-recording" aria-label="Recordings" aria-busy={pending}><h2>Recordings</h2><div className="native-control-body">
    <section className="recording-library" aria-label="Recording library">
      <div className="recording-library-tools">
        <label>Search recordings<input type="search" aria-label="Search recordings" placeholder="Label, key, channel or reason" value={search} onChange={event => setSearch(event.target.value)} /></label>
        <label>Filter<select aria-label="Filter recordings" value={filter} onChange={event => setFilter(event.target.value as RecordingFilter)}><option value="all">All recordings</option><option value="managed">Managed captures</option><option value="registered">Registered sources</option><option value="available">Replay available</option><option value="active">Active captures</option><option value="failed">Incomplete / unavailable</option></select></label>
        <label>Sort<select aria-label="Sort recordings" value={sort} onChange={event => setSort(event.target.value as RecordingSort)}><option value="label">Label</option><option value="status">Native status</option><option value="streams">Stream count</option></select></label>
      </div>
      {!library.directoryKnown && <p className="caption" role="status">Source directory awaiting confirmation. Replay loading is unavailable.{terminal.catalogError && ` ${terminal.catalogError}`}</p>}
      {confirmed && !ambiguousStop.current && library.managedState === 'empty' && <p className="caption">No managed recordings.</p>}
      {confirmed && library.directoryKnown && !library.entries.some(entry => entry.kind === 'registered') && <p className="caption">No registered recording sources.</p>}
      {confirmed && library.entries.length > 0 && rows.length === 0 && <p className="caption" role="status">No recordings match these filters.</p>}
      {!!rows.length && <p className="caption recording-count">{rows.length} shown · {library.entries.length} discovered{ownedId ? ' · owned capture stays visible' : ''}</p>}
      <div id={loadNoticeId} className="caption recording-load-notice">
        <p><strong>Load recording</strong> replaces this document's native session with the selected source. Inspect and preview do not load. Play and Seek operate the loaded source.</p>
        {ownedId ? <p>Stop recording deliberately before loading another source.</p> : ambiguousStop.current ? <p>Loading is disabled until Stop ownership settles.</p> : null}
      </div>
      <div className="recording-library-list">
        {rows.map((entry, index) => <section key={entry.key} className="native-recording-row" data-entry-kind={entry.kind} data-warning={recordingFailure(entry) || undefined}>
          <button className="recording-inspect" aria-label={`Inspect ${recordingLabel(entry)}`} aria-pressed={inspectedKey === entry.key} onClick={() => setInspectedKey(entry.key)}>
            <span className="recording-inspect-label">Inspect · read-only</span>
            <strong id={`${loadNoticeId}-label-${index}`}>{recordingLabel(entry)}</strong>
            <span className="recording-row-status">{entry.managed && !entry.availability.startsWith(entry.managed.status) ? `${entry.managed.status} · ${entry.availability}` : entry.availability}{entry.owned ? ' · this session owns capture' : entry.managed?.session_id ? ' · another session owns capture' : ''}</span>
            <span>{entry.managed ? recordingScopeKnown(entry.managed) ? `${entry.managed.scope === 'cohort' ? 'Cohort' : 'Instrument'} capture · ${countLabel(entry.managed.instruments.length, 'instrument')} · ${countLabel(entry.managed.channels.length, 'channel')}` : 'Declared scope and membership unavailable' : `Registered · ${entry.source?.status === 'ready' ? `${countLabel(entry.source.streams, 'stream')} · ${entry.source.synthetic ? 'synthetic' : 'not marked synthetic'}` : 'stream metadata unavailable'}`}</span>
          </button>
          <div className="recording-row-action">
            <span className="recording-load-consequence">Replaces native session</span>
            <button aria-describedby={`${loadNoticeId}-label-${index} ${loadNoticeId}`} disabled={loadBlocked || !entry.eligible} onClick={() => { if (!loadBlocked && entry.eligible && entry.source) selectSource(entry.source); }}>Load recording</button>
          </div>
        </section>)}
      </div>
      {inspected && <RecordingDetails key={inspected.key} entry={inspected} />}
    </section>
    <section className="recording-operator" aria-label="Capture controls">
      <p className="recording-ownership" role="status">{!confirmed ? 'Recording ownership awaiting confirmation.' : ownedRecording ? `This session owns an active capture: ${ownedRecording.label} · ${ownedRecording.status}` : ambiguousStop.current ? 'Stop outcome awaiting native confirmation.' : 'This session has no active capture.'}</p>
      <div className="recording-operator-actions">
        <label>Capture scope<select aria-label="Capture scope" value={ownedRecording?.scope ?? captureScope} disabled={!confirmed || pending || !!ownedId} onChange={event => setCaptureScope(event.target.value as ManagedRecording['scope'])}><option value="instrument">Selected instrument · all channels</option><option value="cohort">Session cohort</option></select></label>
        <button disabled={!confirmed || !connected || terminal.busy || pending || frame?.source.mode !== 'live' || !!ownedId || !!ambiguousStop.current} onClick={() => void capture('start')}>{captureScope === 'instrument' ? 'Record selected instrument' : 'Record session cohort'}</button>
        <button disabled={!confirmed || !connected || terminal.busy || pending || !ownedId} onClick={() => void capture('stop')}>Stop recording</button>
        <button disabled={pending} onClick={() => setRevision(value => value + 1)}>Refresh recordings</button>
      </div>
      {pending && <p role="status">Capture request pending · waiting for native ownership confirmation.</p>}
      {frame?.source.mode !== 'live' && <p className="caption">Recording is available for public live data only.</p>}
      {ownedRecording && <div className="recording-owned-scope">
        <p>Frozen scope: {ownedRecording.scope === 'cohort' ? 'Session cohort' : 'Selected instrument'} · {countLabel(ownedRecording.instruments.length, 'instrument')} · {countLabel(ownedRecording.channels.length, 'channel')}</p>
        <CapturedKeys recording={ownedRecording} />
        {!!ownedRecording.reasons.length && <details open><summary>Active capture reasons</summary><NativeReasons reasons={ownedRecording.reasons} /></details>}
      </div>}
      <details className="capture-scope-details"><summary>Capture scope and lifecycle</summary>
        <p>Selected instrument freezes all its current native session channels, including reference/context streams. Session cohort freezes all current session instruments and channels, not a watchlist or all markets. Selection and task changes do not retarget or stop capture. Declared channels do not prove delivery; missing evidence can make a capture incomplete.</p>
        <p>Only this session can stop its capture, including incomplete/error captures. Closing or replacing a session finalizes its capture. A timed-out Stop continues read-only settlement; it is never automatically retried. Refresh confirms ownership, not a successful mutation. Recorded-source provenance does not indicate an active capture.</p>
        <p>Native limits: one active capture per session, two active captures total, 64 managed rows, 24 instruments and 48 channels per scope, 128 MiB recorder budget. Native rejection is authoritative; scope is never silently narrowed.</p>
      </details>
    </section>
    {error && <p role="alert" className="error">{error}</p>}
    {listingError && listingError !== error && <p role="alert" className="error">{listingError}</p>}
    {terminal.error && terminal.error !== error && <p role="alert" className="error">Native session: {terminal.error}</p>}
  </div></section>;
}

function countLabel(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`;
}

function recordingFailure(entry: RecordingEntry): boolean {
  return entry.managed?.status === 'incomplete' || entry.managed?.status === 'error' || entry.source?.status === 'unavailable';
}

function NativeReasons({ reasons }: { reasons: string[] }) {
  return reasons.length ? <ul>{reasons.map((reason, index) => <li key={index}><code>{reason}</code></li>)}</ul> : <p>No reasons reported.</p>;
}

function CapturedKeys({ recording }: { recording: ManagedRecording }) {
  if (!recordingScopeKnown(recording)) {
    return <details><summary>Captured instruments and channels</summary>
      <p>Declared scope and membership unavailable. Empty native fields do not verify zero instruments or channels.</p>
    </details>;
  }
  return <details><summary>Captured instruments and channels</summary>
    <p>Declared frozen keys, not per-channel health or evidence of continuous coverage.</p>
    <p>Instruments: {recording.instruments.length ? recording.instruments.join(', ') : 'None reported'}</p>
    {recording.channels.length ? <ul>{recording.channels.map(channel => <li key={JSON.stringify([channel.venue, channel.instrument_id, channel.stream])}><code>{channel.venue} · {channel.instrument_id} · {channel.stream}</code></li>)}</ul> : <p>No channels reported.</p>}
  </details>;
}

function RecordingDetails({ entry }: { entry: RecordingEntry }) {
  const row = entry.managed;
  const source = entry.source;
  const verified = source?.status === 'ready' ? source : undefined;
  const missingSource = row && !row.source_id
    ? !row.session_id && (row.status === 'incomplete' || row.status === 'error') ? 'No linked replay source' : 'No replay source reported'
    : 'Source metadata unavailable';
  return <section className="recording-detail" aria-label="Recording details" data-warning={recordingFailure(entry) || undefined}>
    <h3>{recordingLabel(entry)}</h3><p className="recording-row-status">{row && !entry.availability.startsWith(row.status) ? `${row.status} · ${entry.availability}` : entry.availability}</p>
    <details className="recording-reasons" open={recordingFailure(entry)}><summary>Native capture and source reasons</summary>
      {row && <><h4>Capture reasons</h4><NativeReasons reasons={row.reasons} /></>}
      {source && <><h4>Source reasons</h4><NativeReasons reasons={source.reasons} /></>}
      {!source && <p>{missingSource}.</p>}
    </details>
    <dl>
      <dt>Ownership</dt><dd>{row ? row.session_id ? entry.owned ? 'This session' : 'Another session' : 'Released' : 'No managed capture association'}</dd>
      <dt>Frozen scope</dt><dd>{row ? recordingScopeKnown(row) ? `${row.scope === 'cohort' ? 'Session cohort' : 'Selected instrument'} · ${countLabel(row.instruments.length, 'instrument')} · ${countLabel(row.channels.length, 'channel')}` : 'Declared scope and membership unavailable' : 'Not reported'}</dd>
      <dt>Source</dt><dd>{source ? `${source.status} · ${source.mode}${verified ? ` · ${countLabel(verified.streams, 'stream')}` : ''}` : missingSource}</dd>
    </dl>
    {row && <CapturedKeys recording={row} />}
    {source && <details><summary>Source metadata</summary><dl>
      <dt>Duration</dt><dd>{verified ? verified.duration_ns == null ? 'Not reported' : `${verified.duration_ns} ns` : 'Unavailable'}</dd>
      <dt>Provenance</dt><dd>{verified ? `recording: ${verified.recording} · synthetic: ${verified.synthetic}` : 'Unavailable'}</dd>
    </dl><p>Stream count is not instrument count. Not marked synthetic is not proof of actual market activity. Completeness applies to declared evidence, not full-market coverage.</p></details>}
    <details><summary>Exact recording identity</summary><dl>
      <dt>Native label</dt><dd>{entry.label}</dd>
      <dt>Capture ID</dt><dd><code>{row?.id ?? 'Not reported'}</code></dd>
      <dt>Owner session ID</dt><dd><code>{row ? row.session_id ?? 'null (released)' : 'Not reported'}</code></dd>
      <dt>Linked source ID</dt><dd><code>{row ? row.source_id ?? 'null (not registered)' : source?.id ?? 'Not reported'}</code></dd>
      {row && <>
        <dt>Native capture status</dt><dd><code>{row.status}</code></dd>
        <dt>Native scope field</dt><dd><code>{row.scope}</code></dd>
        <dt>Native instruments field</dt><dd><code>{JSON.stringify(row.instruments)}</code></dd>
        <dt>Native channels field</dt><dd><code>{JSON.stringify(row.channels)}</code></dd>
        <dt>Native reasons field</dt><dd><code>{JSON.stringify(row.reasons)}</code></dd>
      </>}
      <dt>Directory source ID</dt><dd><code>{source?.id ?? missingSource}</code></dd>
      <dt>Directory label</dt><dd>{source?.label ?? 'Not reported'}</dd>
    </dl></details>
  </section>;
}
