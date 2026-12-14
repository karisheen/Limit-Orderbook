import { useEffect, useId, useRef, useState } from 'react';
import type { FundingReferenceResult, QuoteLane } from '../api';
import { quoteAge } from '../quote-model';
import { useQuoteTime } from '../useQuoteTime';
import { useNativeTerminal } from './NativeContext';
import './funding-reference.css';

const referenceLifetimeMs = 5 * 60 * 1000;
interface Receipt {
  result: FundingReferenceResult;
  owner: string;
  receivedAt: number;
  supplierAgeMs: number | null;
}

/** Manual, secondary supplier evidence only; never a native subscription or selector. */
export function FundingReference({ available, nativeContext }: { available: boolean; nativeContext: QuoteLane | null }) {
  const { terminal, instrument } = useNativeTerminal();
  const frame = terminal.frame;
  const owner = `${frame?.session_id}:${frame?.generation}:${frame?.source.id}:${instrument?.instrument_id}:${instrument?.metadata_version}`;
  const current = useRef({ owner, available });
  current.current = { owner, available };
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [message, setMessage] = useState('');
  const controller = useRef<AbortController | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const now = useQuoteTime(open);

  useEffect(() => {
    if (!available) {
      controller.current?.abort();
      controller.current = null;
      setOpen(false);
      setPending(false);
      setReceipt(null);
      setMessage('');
    }
    return () => {
      controller.current?.abort();
      controller.current = null;
    };
  }, [owner, available]);
  useEffect(() => {
    const element = dialog.current;
    if (open && available && element && !element.open) element.showModal();
  }, [open, available]);

  const dismiss = () => {
    controller.current?.abort();
    controller.current = null;
    dialog.current?.close();
    setOpen(false);
    setPending(false);
    setReceipt(null);
    setMessage('');
    trigger.current?.focus();
  };
  const load = async () => {
    if (!available || !frame || !instrument || controller.current) return;
    const requestController = new AbortController();
    controller.current = requestController;
    setOpen(true);
    setPending(true);
    setReceipt(null);
    setMessage('Requesting an independent reference once…');
    try {
      const result = await terminal.workflow<FundingReferenceResult>('/display/funding', {}, requestController.signal);
      if (requestController.signal.aborted || controller.current !== requestController || current.current.owner !== owner || !current.current.available) return;
      if (result.session_id !== frame.session_id || result.generation !== frame.generation || result.asset !== instrument.base.ticker) {
        setMessage('Reference withheld: response does not belong to this exact selection.');
        return;
      }
      // Supplier wall time is never compared to a native receive clock. After
      // receipt, only monotonic browser residency may increase its sampled age.
      const timestamp = Date.parse(result.updated_at);
      const supplierAgeMs = Number.isFinite(timestamp) ? Date.now() - timestamp : null;
      setReceipt({ result, owner, receivedAt: performance.now(),
        supplierAgeMs: supplierAgeMs !== null && supplierAgeMs >= 0 ? supplierAgeMs : null });
      setMessage('');
    } catch {
      if (!requestController.signal.aborted && controller.current === requestController && current.current.owner === owner && current.current.available) {
        setReceipt(null);
        setMessage('Reference unavailable or denied. Values withheld; no automatic retry. Inspect the session status before requesting again.');
      }
    } finally {
      if (controller.current === requestController) {
        controller.current = null;
        setPending(false);
      }
    }
  };
  const owned = available && receipt?.owner === owner ? receipt : null;
  const residency = owned ? Math.max(0, now - owned.receivedAt) : 0;
  const age = owned?.supplierAgeMs === null || !owned ? null : owned.supplierAgeMs + residency;
  const quality = !owned ? 'unavailable' : age === null ? 'unavailable'
    : age >= referenceLifetimeMs || owned.result.quality === 'stale' ? 'stale' : owned.result.quality;
  const showRows = !!owned && (quality === 'fresh' || quality === 'partial');

  return <>
    <button ref={trigger} type="button" className="funding-reference-trigger" aria-haspopup="dialog"
      disabled={!available} title="Open an independent PerpFinder funding reference with one explicit request. No polling or native venue access."
      onClick={() => { void load(); }}>Compare funding</button>
    {open && available && <dialog ref={dialog} className="funding-reference" aria-labelledby={titleId}
      onCancel={event => { event.preventDefault(); dismiss(); }} onClose={dismiss}>
      <header><div><h2 id={titleId}>Funding comparison</h2><p>Independent aggregated reference · {instrument?.base.ticker}</p></div>
        <button type="button" onClick={dismiss} aria-label="Close funding comparison">Close</button></header>
      <p className="funding-reference-credit"><a href="https://perpfinder.com" target="_blank" rel="noreferrer">Data: PerpFinder</a>
        <span>Secondary supplier · not native coverage or direct venue access</span></p>
      <section className="funding-reference-native" aria-label="Independent native funding evidence">
        <span>Hyperliquid native funding rate</span><strong>{nativeContext?.funding ?? '—'}</strong>
        <span>{nativeContext ? `Native context age ${quoteAge(nativeContext)}` : 'Native context unavailable'}</span>
        <span>Payment: Every 1h (documented). No next-payment countdown.</span>
      </section>
      <div className="funding-reference-status" role="status">
        <strong data-quality={quality}>{pending ? 'Pending' : `Supplier quality: ${quality}`}</strong>
        {message && <p>{message}</p>}
        {owned && <>
          <p>Supplier updated: <time>{owned.result.updated_at || 'Unavailable'}</time></p>
          <p>Supplier age: {age === null ? 'unavailable' : `${Math.floor(age / 1000)} s`} · Browser residency: {Math.floor(residency / 1000)} s</p>
          {quality === 'partial' && <p>Partial last-known reference. Missing values remain unavailable; this is not complete native evidence.</p>}
          {!showRows && <p>Last-known reference expired or unavailable. Rates withheld; request again explicitly if access remains authorized.</p>}
        </>}
      </div>
      {showRows && <div className="funding-reference-table" tabIndex={0} role="region" aria-label="Supplier funding reference rows">
        <table><thead><tr><th scope="col">Supplier venue</th><th scope="col">Normalized rate (1h)</th><th scope="col">Raw rate (supplier)</th>
          <th scope="col">Interval (h)</th><th scope="col">Interval source</th><th scope="col">Interval age at receipt (ms)</th></tr></thead>
          <tbody>{owned.result.rows.map((row, index) => <tr key={`${row.venue}:${index}`}>
            <th scope="row">{row.venue}</th><td>{row.rate_1h ?? '—'}</td><td>{row.raw_rate ?? '—'}</td>
            <td>{row.interval_hours ?? '—'}</td><td>{row.interval_source ?? '—'}</td><td>{row.interval_age_ms ?? '—'}</td>
          </tr>)}</tbody></table>
          {!owned.result.rows.length && <p>No matching supplier rows. Coverage is not inferred from the selected native asset.</p>}
        </div>}
      <p className="funding-reference-notice">Rates are exact, unconverted supplier fields, not percentages inferred here. Raw and normalized rates are not interchangeable with native funding. Interval age is the supplier value at receipt; browser residency is separate. Missing fields: —. No storage, automatic refresh, execution or additional watches.</p>
      <footer><button type="button" disabled={pending || !available} onClick={() => { void load(); }}>{pending ? 'Request pending…' : 'Refresh reference'}</button></footer>
    </dialog>}
  </>;
}
