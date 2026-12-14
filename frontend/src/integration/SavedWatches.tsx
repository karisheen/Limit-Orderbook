import { useId, useMemo, useRef, useState } from 'react';
import { displayOnly } from '../display-mode';
import { savedWatchRestoreReason, useDisplayFavorites } from '../display-favorites';
import { selectableInstrument } from '../instrument-metadata';
import { useNativeTerminal } from './NativeContext';
import './saved-watches.css';

export function SavedWatches() {
  const { terminal, connected } = useNativeTerminal();
  const favorites = useDisplayFavorites();
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(false);
  const operation = useRef(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const regionId = useId();
  const { frame, catalog } = terminal;
  const instrumentsById = useMemo(() => open ? new Map(catalog?.instruments.map(item => [item.instrument_id, item]) ?? []) : null,
    [open, catalog?.instruments]);
  const scope = `${frame?.session_id ?? ''}:${frame?.source.id ?? ''}`;
  const currentScope = useRef(scope);
  currentScope.current = scope;
  if (!displayOnly) return null;

  const live = !!frame?.source.display_only && frame.source.mode === 'live';
  const busy = pending || terminal.busy || terminal.selectionPending;
  const canSave = live && connected && !!frame?.monitor && !busy;
  const save = () => {
    if (!canSave || !frame?.monitor) return;
    setNotice(favorites.save(frame.monitor.rows.map(row => row.instrument_id))
      ? 'List saved in this browser. Only exact favorite and monitored IDs were saved; nothing reconnects automatically.' : '');
  };
  const restore = async () => {
    if (operation.current || busy || !favorites.saved) return;
    const saved = favorites.saved;
    let reason: string | null = null;
    if (!live) reason = 'Restore requires the current live display source. No source was changed and no markets were requested.';
    else if (!connected || !frame || frame.status !== 'live') reason = 'Connect the current live display source before restoring. No markets were requested.';
    else if (!catalog || terminal.catalogError || terminal.metadataError) reason = 'Current source metadata is unavailable. No markets were requested.';
    else {
      reason = savedWatchRestoreReason(saved.monitored, catalog.instruments);
      const budget = frame.budget;
      if (!reason && (!budget || budget.state !== 'open' || terminal.frameReceivedAt === null ||
          budget.remaining_seconds * 1000 <= Math.max(0, performance.now() - terminal.frameReceivedAt))) {
        reason = 'Display budget is unavailable or expired. No markets were requested.';
      }
      if (!reason && budget) {
        const blocked = catalog.instruments.filter(item => saved.monitored.includes(item.instrument_id) && budget.blocked[item.venue]);
        if (blocked.length) reason = `Display access is blocked for ${blocked.map(item => item.instrument_id).join(', ')}. No markets were requested.`;
      }
    }
    if (reason) { setNotice(reason); return; }
    operation.current = true;
    setPending(true);
    setNotice('Restoring the exact saved monitored list…');
    try {
      const confirmed = await terminal.watch([...saved.monitored]);
      setNotice(currentScope.current !== scope ? 'The session changed during Restore. Inspect the current monitored list; no automatic retry was made.'
        : confirmed ? 'Saved monitored list restored. The primary market and source were not changed.'
          : 'The exact saved list was not confirmed. No automatic retry or substitute was requested.');
    } catch {
      setNotice('Restore failed or the session changed. No automatic retry or substitute was requested. Inspect the current monitored list before trying again.');
    } finally {
      operation.current = false;
      setPending(false);
    }
  };
  return <div className="saved-watches" data-open={open || undefined}
    onBlur={event => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false);
    }}
    onKeyDown={event => {
      if (event.key !== 'Escape' || !open) return;
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      trigger.current?.focus();
    }}>
    <button type="button" ref={trigger} aria-expanded={open} aria-controls={regionId}
      onClick={() => setOpen(value => !value)}>Saved lists</button>
    {open && <section id={regionId} className="saved-watches-panel" aria-label="Saved watch list">
      <div className="saved-watches-commands">
        <button type="button" onClick={save} disabled={!canSave}>Save list</button>
        <button type="button" onClick={() => void restore()} disabled={!favorites.saved || busy}>Restore list</button>
        <button type="button" disabled={pending} onClick={() => {
          setNotice(favorites.forget() ? 'Saved list forgotten. Current stars and monitored markets are unchanged.' : '');
        }}>Forget list</button>
      </div>
      <p>Stars are passive. Save remembers this tab’s stars and ordered monitored IDs. Only Restore requests quotes; it never changes the source or primary market.</p>
      {!canSave && <p>Save needs a connected live display monitor with no pending market request.</p>}
      <p>{favorites.saved ? `${favorites.saved.favorites.length} saved favorites · ${favorites.saved.monitored.length} saved monitored markets` : 'No saved list.'}</p>
      {(notice || favorites.error) && <p className="saved-watches-notice" role="status">{[notice, favorites.error].filter(Boolean).join(' ')}</p>}
      <div className="saved-watches-favorites" aria-label="Current favorite IDs">
        {!favorites.ids.length ? <p>No favorites in this tab.</p> : <ul>{favorites.ids.map(id => {
          const item = instrumentsById?.get(id);
          const available = item?.metadata_status === 'verified' && !!item.metadata_version && item.status === 'active' && selectableInstrument(item);
          return <li key={id}><span><code>{id}</code>{!available && <small>{item ? 'Unavailable or unverified in this source' : 'Missing from this source'}</small>}</span>
            <button type="button" aria-label={`Remove favorite ${id}`} onClick={() => favorites.toggle(id)}>Remove</button></li>;
        })}</ul>}
      </div>
    </section>}
  </div>;
}
