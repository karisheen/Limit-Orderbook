import { useEffect, useRef, useState } from 'react';
import { ApiError, request } from '../api';
import { venueLabel } from '../format';

interface VenueStatus {
  venue: string;
  kind: 'none' | 'reference' | 'venue';
  state: string;
  detail: string;
  started_wall_ns: string | null;
  settled_wall_ns: string | null;
  denial_status: number | null;
  instrument_id: string | null;
}
interface DiscoveryStatus { enabled: boolean; reason: string | null; venues: VenueStatus[] }

function statusText(row: VenueStatus): string {
  if (row.state === 'blocked') return row.kind === 'reference'
    ? 'This provider declined details for the requested contract. It is not verified. Choose a verified market.'
    : 'The requested market details were declined. Previously verified markets remain listed; this venue cannot be requested again this session.';
  if (row.state === 'loading') return 'Checking official market details; no market data subscription is started.';
  if (row.state === 'available') return row.kind === 'reference'
    ? 'Only Kraken BTC/USD metadata verified. Other products and live channels have not been checked.'
    : 'Official market catalog received. Live book and trades have not been checked.';
  if (row.state === 'degraded') return row.denial_status !== null
    ? 'One catalog family declined access. Markets verified from other families remain listed. This venue cannot be requested again this session; no alternate host will be tried.'
    : 'Only part of this venue’s catalog could be verified. Other products remain unverified.';
  if (row.state === 'unsupported') return 'Official market details are not supported for this request.';
  if (row.state === 'unavailable') return row.detail === 'metadata_timeout'
    ? 'Market details did not arrive before the deadline. No automatic retry was made.'
    : 'Market details could not be verified. Existing market selections are unchanged.';
  return 'Not checked this session.';
}

/** Browsing reads local status only. Provider metadata requires this explicit action. */
export function VenueDiscovery({ visible, onDiscovered }: { visible: boolean; onDiscovered?: () => void }) {
  const [status, setStatus] = useState<DiscoveryStatus | null>(null);
  const [venue, setVenue] = useState('');
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  const [statusFresh, setStatusFresh] = useState(false);
  const [statusMessage, setStatusMessage] = useState('');
  const [statusLoading, setStatusLoading] = useState(false);
  const [statusRefresh, setStatusRefresh] = useState(0);
  const statusRequest = useRef<AbortController | null>(null);
  const revision = useRef(0);
  const visibleNow = useRef(visible);
  visibleNow.current = visible;
  const active = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    setStatusFresh(false);
    if (!visible) {
      setStatusLoading(false);
      return;
    }
    const controller = new AbortController();
    statusRequest.current = controller;
    const requestedRevision = revision.current;
    setStatusLoading(true);
    setStatusMessage('Checking local discovery status…');
    void request<DiscoveryStatus>('/discovery', undefined, controller.signal).then(next => {
      if (controller.signal.aborted || revision.current !== requestedRevision) return;
      setStatus(next);
      setStatusFresh(!active.current);
      setStatusMessage('');
      setStatusLoading(false);
      if (!active.current) setMessage('');
    }).catch(() => {
      if (!controller.signal.aborted && revision.current === requestedRevision) {
        setStatusLoading(false);
        setStatusMessage('Local discovery status is unavailable. No provider request was made. Refresh local status to check again.');
      }
    });
    return () => { controller.abort(); };
  }, [visible, statusRefresh]);
  const discover = async () => {
    if (!visible || !statusFresh || !venue || active.current || !status?.enabled || !selected || selected.state === 'loading' || selected.state === 'blocked' || selected.denial_status != null) return;
    active.current = true;
    revision.current++;
    statusRequest.current?.abort();
    setStatusFresh(false);
    setPending(true);
    setMessage('');
    try {
      const next = await request<DiscoveryStatus>('/discovery', { venue });
      if (mounted.current) {
        setStatus(next);
        setStatusFresh(visibleNow.current);
      }
      window.dispatchEvent(new Event('terminal-directory-updated'));
      onDiscovered?.();
    } catch (error) {
      if (mounted.current) setMessage(error instanceof ApiError && error.status === 429
        ? 'Please wait before requesting this venue again. Refresh local status before requesting again. No automatic retry was made.'
        : error instanceof ApiError && error.status === 409
          ? 'A catalog request is already in progress. Refresh local status to check its outcome. No second request was started.'
          : error instanceof ApiError && error.status === 403
            ? 'Provider discovery is disabled or access was declined. Refresh local status to check current access. No automatic retry was made.'
            : 'Discovery outcome could not be confirmed. Refresh local status before requesting again.');
    } finally {
      // A read started while the POST was pending must not overwrite its outcome.
      revision.current++;
      statusRequest.current?.abort();
      active.current = false;
      if (mounted.current) {
        setPending(false);
        setStatusMessage('');
        setStatusLoading(false);
      }
    }
  };
  const selected = status?.venues.find(row => row.venue === venue);
  return <section aria-label="Official venue discovery">
    <p className="caption">Discover one official venue catalog explicitly. Browsing and pinning never subscribe to book, trades or context. This is not live qualification.</p>
    <label>Venue to discover<select aria-label="Venue to discover" value={venue} disabled={pending} onChange={event => setVenue(event.target.value)}>
      <option value="">Choose an exact venue</option>
      {status?.venues.map(row => <option key={row.venue} value={row.venue}>{venueLabel(row.venue)}</option>)}
    </select></label>
    <button disabled={!visible || !statusFresh || !status?.enabled || !venue || pending || !selected || selected.state === 'loading' || selected.state === 'blocked' || selected.denial_status != null} onClick={() => void discover()}>{pending ? 'Checking market details…' : 'Discover this venue'}</button>
    <button aria-disabled={!visible || pending || statusLoading} onClick={() => {
      if (!visible || active.current || statusLoading) return;
      setStatusFresh(false);
      setStatusLoading(true);
      setStatusRefresh(value => value + 1);
    }}>Refresh local status</button>
    {status && !status.enabled && <p role="status">Provider discovery is disabled for this offline or externally supplied directory.</p>}
    {selected && <p role="status" className={selected.state === 'blocked' || selected.denial_status != null ? 'warning' : undefined}>{statusText(selected)}{selected.settled_wall_ns && <> Checked {new Date(Number(BigInt(selected.settled_wall_ns) / 1_000_000n)).toLocaleString()}.</>}</p>}
    {selected?.denial_status != null && <details><summary>Exact discovery response</summary><small>Provider response: HTTP {selected.denial_status}</small></details>}
    {statusMessage && <p role="status">{statusMessage}</p>}
    {message && <p role="status">{message}</p>}
  </section>;
}
