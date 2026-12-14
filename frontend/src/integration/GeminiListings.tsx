import { useEffect, useId, useRef, useState } from 'react';
import { request } from '../api';
import { useNativeTerminal } from './NativeContext';

interface GeminiProduct { venue: string; symbol: string; status: string }

/** Mounted only for the selected, explicitly scoped display venue. */
export function GeminiListings({ disabledReason }: { disabledReason: string | null }) {
  const { terminal } = useNativeTerminal();
  const [open, setOpen] = useState(false);
  const [symbols, setSymbols] = useState<string[]>([]);
  const [symbol, setSymbol] = useState('');
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState(false);
  const [confirmed, setConfirmed] = useState<string | null>(null);
  const [message, setMessage] = useState('');
  const listingRequest = useRef<AbortController | null>(null);
  const verification = useRef<AbortController | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    listingRequest.current = controller;
    setLoading(true);
    setSymbols([]);
    setSymbol('');
    setConfirmed(null);
    setMessage('Reading cached Gemini candidates…');
    void request<{ gemini_symbols?: unknown }>('/discovery', undefined, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      const candidates = result?.gemini_symbols;
      if (!Array.isArray(candidates) || !candidates.every(value => typeof value === 'string' && value.length > 0)) {
        setMessage('Gemini candidates are unavailable in this display scope. No provider request was made.');
        return;
      }
      setSymbols(candidates);
      setMessage(candidates.length ? '' : 'No cached Gemini candidates are available. No provider request was made.');
    }).catch(() => {
      if (!controller.signal.aborted) setMessage('Local Gemini candidates are unavailable. Dismiss and reopen to try again; no provider request was made.');
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => {
      controller.abort();
      verification.current?.abort();
      verification.current = null;
    };
  }, [open]);

  useEffect(() => {
    if (!disabledReason || !verification.current) return;
    verification.current.abort();
    verification.current = null;
    setPending(false);
    setMessage('Verification is no longer available. Its outcome was not confirmed; no automatic retry was sent.');
  }, [disabledReason]);

  const dismiss = () => {
    listingRequest.current?.abort();
    verification.current?.abort();
    verification.current = null;
    setPending(false);
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  };
  const exactCandidate = symbols.includes(symbol);
  const reason = disabledReason ?? (loading ? 'Reading cached candidates.' : pending ? 'Verification is pending.' :
    !symbols.length ? 'Cached Gemini candidates are unavailable.' : !exactCandidate ? 'Choose one exact cached symbol.' :
      confirmed === symbol ? 'This pair was already confirmed. Inspect its catalog listing.' : null);
  const verify = async () => {
    if (!open || reason || verification.current) return;
    const selected = symbol;
    const controller = new AbortController();
    verification.current = controller;
    setPending(true);
    setMessage(`Verifying ${selected} spot metadata…`);
    try {
      const result = await terminal.workflow<GeminiProduct>('/display/gemini-product', { symbol: selected }, controller.signal);
      if (controller.signal.aborted || verification.current !== controller) return;
      if (!result || result.venue !== 'gemini' || result.symbol !== selected || typeof result.status !== 'string' || !result.status) {
        setMessage('Verification response did not confirm the exact pair. No automatic retry was sent.');
        return;
      }
      setConfirmed(selected);
      setMessage(`${selected} verified. Listing status: ${result.status}. Catalog refresh requested; no market was selected or monitored.`);
      window.dispatchEvent(new Event('terminal-directory-updated'));
    } catch (error) {
      if (!controller.signal.aborted && verification.current === controller) {
        setMessage(`${error instanceof Error ? error.message : 'Verification was not confirmed.'} No automatic retry was sent.`);
      }
    } finally {
      if (verification.current === controller) {
        verification.current = null;
        setPending(false);
      }
    }
  };

  return <>
    <button ref={trigger} aria-expanded={open} aria-controls={`${id}-panel`} onClick={() => {
      if (open) dismiss();
      else { setLoading(true); setOpen(true); }
    }}>Verify Gemini pair</button>
    {open && <section id={`${id}-panel`} className="live-listing-confirmation live-gemini-listings" aria-label="Verify Gemini spot pair"
      onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); dismiss(); } }}>
      <strong>Verify one Gemini spot pair</strong>
      <p>Cached symbols are unverified candidates, not eligible markets. Confirming checks one exact spot listing for personal display only. It does not select a market, start monitoring or subscribe to feeds.</p>
      <label htmlFor={`${id}-symbol`}>Gemini symbol
        <input id={`${id}-symbol`} list={`${id}-symbols`} value={symbol} autoComplete="off" spellCheck={false}
          disabled={loading || pending || !symbols.length} placeholder="Choose an exact native symbol"
          onChange={event => { setSymbol(event.target.value); setMessage(''); }} />
      </label>
      <datalist id={`${id}-symbols`}>{symbols.map(value => <option key={value} value={value} />)}</datalist>
      <div><button disabled={!!reason} aria-describedby={`${id}-status`} onClick={() => { void verify(); }}>Confirm Gemini pair</button>
        <button onClick={dismiss}>Dismiss Gemini verification</button></div>
      <p id={`${id}-status`} role="status">{[message, reason].filter(Boolean).join(' ') || 'Ready to verify the exact candidate. Nothing is subscribed.'}</p>
    </section>}
  </>;
}
