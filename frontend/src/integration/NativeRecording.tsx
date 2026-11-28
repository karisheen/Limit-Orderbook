import { useLayoutEffect, useRef, useState } from 'react';
import { ApiError, errorMessage, request } from '../api';
import type { ManagedRecording, RecordingMutationResponse, RecordingsResponse } from '../workflow-api';
import { Reasons } from '../WorkflowUI';
import { useNativeTerminal } from './NativeContext';
import { ownedSessionRecording, settledRecordingStop } from './nativeWorkspace';
import { venueLabel } from '../format';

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
    <p className="recording-ownership" role="status">{!confirmed ? 'Recording ownership awaiting confirmation.' : ownedRecording ? `This session owns an active capture: ${ownedRecording.label} · ${ownedRecording.status}` : ambiguousStop.current ? 'Stop outcome awaiting native confirmation.' : 'This session has no active capture.'} {frame?.source.recording ? 'The selected recorded source is playback provenance, not an active recording.' : ''}</p>
    <p className="caption">Capture requires a connected public live session. Stop is available only for the recording owned by this session. Switching tasks does not change captured keys or stop recording. Ordinary listing pauses outside visible Capture &amp; Replay; uncertain Stop ownership continues settling without automatically retrying the operation. A fresh ownership confirmation permits another explicit Stop.</p>
    <details className="capture-scope-details"><summary>Capture scope and lifecycle</summary><p className="caption">Durable native capture. Selected instrument records all its current session channels, including any reference/context streams; Session cohort records all current session channels across instruments and aggregate venues. Unavailable channels can make a capture incomplete. Selection changes do not change captured keys. Closing the session finalizes its capture.</p></details>
    <label>Capture scope<select aria-label="Capture scope" value={ownedRecording?.scope ?? captureScope} disabled={pending || !!ownedId} onChange={event => setCaptureScope(event.target.value as ManagedRecording['scope'])}><option value="instrument">Selected instrument · all channels</option><option value="cohort">Session cohort</option></select></label>
    <button disabled={!confirmed || !connected || terminal.busy || pending || frame?.source.mode !== 'live' || !!ownedId || !!ambiguousStop.current} onClick={() => void capture('start')}>{captureScope === 'instrument' ? 'Record selected instrument' : 'Record session cohort'}</button>
    <button disabled={!confirmed || !connected || terminal.busy || pending || !ownedId} onClick={() => void capture('stop')}>Stop recording</button>
    <button disabled={pending} onClick={() => setRevision(value => value + 1)}>Refresh recordings</button>
    {frame?.source.mode !== 'live' && <p className="caption">Recording is available for public live data only.</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {listingError && listingError !== error && <p role="alert" className="error">{listingError}</p>}
    {confirmed && !ambiguousStop.current && !recordings.length && <p className="caption">No managed recordings.</p>}
    {confirmed && recordings.map(item => {
      const source = catalog?.sources.find(candidate => candidate.id === item.source_id);
      return <section key={item.id} className="native-recording-row"><strong>{item.label}</strong> <span>{item.status}</span><Reasons reasons={item.reasons} />
        <p className="caption">Scope: {item.scope === 'cohort' ? 'Session cohort' : 'Selected instrument'} · {item.instruments.length} instruments · {item.channels.length} channels</p>
        <details><summary>Captured instruments and channels</summary>
          <p>Instruments: {item.instruments.length ? item.instruments.join(', ') : 'None reported'}</p>
          {item.channels.length ? <ul>{item.channels.map(channel => <li key={JSON.stringify([channel.venue, channel.instrument_id, channel.stream])}>{venueLabel(channel.venue)} · {channel.instrument_id} · {channel.stream}</li>)}</ul> : <p>No channels reported.</p>}
        </details>
        {item.source_id && <button disabled={terminal.busy || source?.status !== 'ready'} onClick={() => { if (source) selectSource(source); }}>Replay recording</button>}
      </section>;
    })}
  </div></section>;
}
