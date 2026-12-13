import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import { Search } from 'lucide-react';
import { matchDirectory } from './commands';
import type { DirectoryEntry, ShellCommand } from './commands';
import { displayOnly } from '../display-mode';
import './directory.css';

const INTERACTIVE_CONTEXT = 'input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"],[role="combobox"],[role="searchbox"],[role="application"],canvas,.canvas-host,.chart-panel,.m4-charts,.price-chart,[data-pane],[data-interaction-pane]';
const OVERLAYS = 'dialog[open],[role="dialog"],[role="alertdialog"],[role="menu"],[role="listbox"],[aria-haspopup][aria-expanded="true"],[popover],details[open] > :is(.grid-saved-controls,.native-control-body,.workspace-configuration-body,.source-inspector-body,.session-popover,.display-status-content,.dom-settings-panel,.tape-toolbar)';

function shortcutBlocked(event: KeyboardEvent): boolean {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.altKey || event.shiftKey || event.repeat) return true;
  if (event.target instanceof Element && event.target.closest(INTERACTIVE_CONTEXT)) return true;
  return Array.from(document.querySelectorAll<HTMLElement>(OVERLAYS)).some(element =>
    !element.closest('[hidden],[inert],[aria-hidden="true"]') && element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden');
}

export function FunctionDirectory({ onCommand, chartAvailable, scope }: {
  scope: string;
  onCommand: (command: ShellCommand) => void;
  chartAvailable: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const helpHeading = useRef<HTMLHeadingElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const isOpen = useRef(false);
  const composing = useRef(false);
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState<'search' | 'help'>('search');
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const id = useId();
  const results = useMemo(() => {
    if (!open || page !== 'search') return [];
    const matches = matchDirectory(query, chartAvailable);
    if (!displayOnly) return matches;
    return matches.filter(({ action }) => {
      if (action.kind === 'destination') return action.destination !== 'simulation' && action.destination !== 'research';
      if (action.kind === 'panel') return action.tab === 'analytics' || action.tab === 'context';
      if (action.kind === 'control') return action.control !== 'docket' && action.control !== 'recordings';
      return true;
    }).map(entry => entry.id === 'destination-capture'
      ? { ...entry, label: 'Replay', description: 'Offline demo and registered replay source controls' }
      : entry.id === 'panel-analytics'
        ? { ...entry, description: 'Microstructure · inspect read-only native metrics and their eligibility' }
        : entry);
  }, [open, page, query, chartAvailable]);
  const selected = Math.min(active, Math.max(0, results.length - 1));

  const show = useCallback((from: HTMLElement | null) => {
    if (isOpen.current) return;
    opener.current = from;
    composing.current = false;
    isOpen.current = true;
    setQuery('');
    setActive(0);
    setPage('search');
    setOpen(true);
  }, []);
  const close = (command?: ShellCommand) => {
    if (!isOpen.current) return;
    isOpen.current = false;
    composing.current = false;
    // Close the modal/inert boundary before restoring or transferring focus to a real control.
    dialog.current?.close();
    setOpen(false);
    if (opener.current?.isConnected) opener.current.focus({ preventScroll: true });
    if (command) onCommand(command);
  };
  const choose = (entry: DirectoryEntry) => {
    if (entry.action.kind === 'help') {
      setPage('help');
    } else {
      // Handoffs are fresh, typed objects; queries never become executable commands.
      close({ ...entry.action });
    }
  };

  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== 'k' || shortcutBlocked(event)) return;
      event.preventDefault();
      show(document.activeElement instanceof HTMLElement ? document.activeElement : null);
    };
    document.addEventListener('keydown', keydown);
    return () => document.removeEventListener('keydown', keydown);
  }, [show]);

  useLayoutEffect(() => {
    if (!open) return;
    if (!dialog.current?.open) dialog.current?.showModal();
    if (page === 'search') input.current?.focus({ preventScroll: true });
    else helpHeading.current?.focus({ preventScroll: true });
  }, [open, page]);

  useLayoutEffect(() => {
    if (open && page === 'search') {
      dialog.current?.querySelector<HTMLElement>('[role="option"][aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
    }
  }, [open, page, selected, query, chartAvailable]);

  const keydown = (event: ReactKeyboardEvent<HTMLDialogElement>) => {
    if (event.key === 'Enter' && (composing.current || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || event.repeat)) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    if (event.key === 'Escape') {
      if (composing.current || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (event.key === 'Tab') {
      const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),[tabindex="0"]'))
        .filter(element => element.getClientRects().length > 0);
      const current = controls.indexOf(document.activeElement as HTMLElement);
      const next = event.shiftKey ? (current <= 0 ? controls.length - 1 : current - 1) : (current + 1) % controls.length;
      event.preventDefault();
      controls[next]?.focus();
      return;
    }
    if (page !== 'search' || event.target !== input.current || composing.current || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229 || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (results.length) setActive((selected + (event.key === 'ArrowDown' ? 1 : -1) + results.length) % results.length);
    } else if ((event.key === 'Home' || event.key === 'End') && !query && results.length) {
      event.preventDefault();
      setActive(event.key === 'Home' ? 0 : results.length - 1);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (results[selected]) choose(results[selected]);
    }
  };

  return <>
    <button type="button" className="function-directory-trigger" aria-label="Function directory" aria-haspopup="dialog" aria-expanded={open}
      title="Find a function (⌘ / Ctrl K)" onClick={event => show(event.currentTarget)}>
      <Search size={14} aria-hidden="true" />
      <span className="function-directory-trigger-full">Find a function</span>
      <span className="function-directory-trigger-short" aria-hidden="true">Find</span>
      <kbd>⌘ / Ctrl K</kbd>
    </button>
    <dialog ref={dialog} className="function-directory" aria-label="Function directory" onKeyDownCapture={keydown}
      onCancel={event => { event.preventDefault(); if (!composing.current) close(); }}
      onClose={event => { if (isOpen.current && !event.currentTarget.open) close(); }}>
      {open && <>
      <header className="directory-heading">
        <div><h2>Function directory</h2><p className="directory-scope">{scope}</p></div>
        {page === 'search' && <button type="button" onClick={() => setPage('help')}>Desk guide</button>}
        <button type="button" aria-label="Close function directory" onClick={() => close()}>Close <kbd>Esc</kbd></button>
      </header>
      {page === 'search' ? <>
        <div className="directory-search">
          <label htmlFor={`${id}-search`}>Search functions</label>
          <input ref={input} id={`${id}-search`} type="text" role="combobox" autoComplete="off" spellCheck={false}
            aria-autocomplete="list" aria-expanded="true" aria-controls={`${id}-results`}
            aria-activedescendant={results[selected] ? `${id}-${results[selected].id}` : undefined}
            aria-describedby={`${id}-guidance`} value={query} placeholder={displayOnly ? 'Try trade delta, basis, analytics, source…' : 'Try trade delta, basis, costs, alerts…'}
            onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }}
            onChange={event => { setQuery(event.target.value); setActive(0); }} />
          <p id={`${id}-guidance`}>{displayOnly
            ? 'Display only · read-only market analysis. Choose a source or use explicit replay controls; layouts last only for this tab.'
            : 'Navigate or open a control. Recording, replay, paper trading and saved-layout operations still require their explicit controls.'}</p>
        </div>
        <div className="directory-results" id={`${id}-results`} role="listbox" aria-label="Functions">
          {results.map((entry, index) => <div key={entry.id} id={`${id}-${entry.id}`} role="option" aria-label={entry.label}
            aria-selected={index === selected} className="directory-option"
            onPointerMove={() => setActive(index)} onPointerDown={event => event.preventDefault()} onClick={() => choose(entry)}>
            <div className="directory-option-title"><span>{entry.label}</span><small>{entry.category}</small></div>
            <p>{entry.description}</p>
          </div>)}
        </div>
        <div className="directory-footer">
          <span role="status">{results.length ? `${results.length} functions` : 'No matching functions. Try a destination, layout, instrument or help.'}</span>
          <span>↑ ↓ select · Enter open</span>
        </div>
      </> : <section className="directory-help" aria-labelledby={`${id}-help`}>
        <h3 id={`${id}-help`} ref={helpHeading} tabIndex={-1}>Keyboard shortcuts and help</h3>
        <div className="directory-guide">
          <strong>Read the auction</strong>
          <p>Start with one exact venue and product. On a paused demo, choose 1m and use Play or Seek to see more than the first bar.</p>
          <button type="button" onClick={() => close({ kind: 'control', control: 'transport' })}>Open delivery transport</button>
          {chartAvailable && <>
            <p>What traded? Inspect a candle with ← and →. Trade delta needs Session trades; unknown-side volume withholds the result.</p>
            <button type="button" onClick={() => close({ kind: 'study', study: 'delta' })}>Find trade delta</button>
            <p>What was resting? Liquidity is sampled depth. A vanished level is not proof of a fill.</p>
            <button type="button" onClick={() => close({ kind: 'view', view: 'resting' })}>Inspect resting liquidity</button>
          </>}
          <p>Can I compare the legs? Check quote, settlement and clock. Withheld basis is not zero.</p>
          <button type="button" onClick={() => close({ kind: 'panel', destination: 'market', tab: 'context' })}>Inspect market comparison</button>
        </div>
        <h4>Keyboard reference</h4>
        <dl>
          <dt>⌘ / Ctrl K</dt><dd>Open this directory outside text entry, charts and open menus or dialogs. The Find a function button is always available.</dd>
          <dt>↑ / ↓</dt><dd>Choose a result while Search functions is focused. The list wraps at either end.</dd>
          <dt>Enter</dt><dd>Open the selected result. Held keys and composition input do not activate results.</dd>
          <dt>Tab / Shift Tab</dt><dd>Move between the directory’s controls without leaving the dialog.</dd>
          <dt>Escape</dt><dd>Close the directory and return focus to the exact control that opened it.</dd>
          <dt>/</dt><dd>Search markets outside text entry. Choosing a market is separate.</dd>
          <dt>Arrows · Home / End</dt><dd>On the task rail move focus, then press Enter. In an empty function search, Home and End jump to the first and last result.</dd>
          <dt>Price chart</dt><dd>← / → inspect · + / − zoom · Home fits · End returns to Latest. Inspection never moves replay.</dd>
        </dl>
        <h4>What a result does</h4>
        <p>Destinations return to your workspace. Workflow results focus a specific tab or study control. Chart choices appear only when the grid contains a chart. A study result does not enable the study or switch its candle source.</p>
        <p>Every grid preset result opens Layout preset. Choose the preset there to apply it. Saved layouts opens the existing save, load, rename and delete controls; it never performs those operations itself.{displayOnly && ' Display-only layouts and preferences last only for this tab.'}</p>
        <p>Instrument search opens the watchlist. Select an exact native instrument there. Display settings opens Theme and Chart layers; it does not change either on entry.</p>
        <p>{displayOnly
          ? 'Chart navigation shortcuts remain local to the focused chart. Use its visible help and controls. Replay transport uses explicit controls; Source selection switches between live display, offline demo and registered immutable replay.'
          : 'Chart navigation shortcuts remain local to the focused chart. Use its visible help and controls. Replay transport, recording, paper orders and recovery actions are available only on their explicit controls.'}</p>
        <button type="button" onClick={() => setPage('search')}>Back to functions</button>
      </section>}
      </>}
    </dialog>
  </>;
}
