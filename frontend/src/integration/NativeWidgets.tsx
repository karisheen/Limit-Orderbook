import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { Analytics, CostInput, Costs, Frame, Instrument, Metric, Pair, ReplayAction } from '../api';
import { errorMessage } from '../api';
import { exact, formatDisplayDecimal, label, timestamp, venueLabel } from '../format';
import { useAnalyticalPrecision } from './AnalyticalPrecision';
import { metadataVerified } from '../instrument-metadata';
import { displayOnly } from '../display-mode';
import { channelPresentation, displayedChannel } from '../market-watchlist';
import { useQuoteTime } from '../useQuoteTime';
import { useNativeTerminal } from './NativeContext';
import type { ChartCursor } from '../MarketCharts';
import { Freshness } from '../Freshness';
import type { WorkspacePreferences } from '../workspace';
import { Details, Empty, Panel, Reasons, Value } from '../WorkflowUI';
import { ownedSeekIntent, previewDelivery, previewKeyDelivery, previewMaximum, previewPosition, replayOwnerKey, replayScopeKey, replaySpeeds, seekTargetError } from './replay-position';
import type { ReplaySeekIntent } from './replay-position';
import './replay-transport.css';

const emptyTape: Readonly<Analytics['tape']> = [];

function MetricRow({ metric }: { metric: Metric }) {
  return <tr><th scope="row">{label(metric.name)}</th><td><Value value={metric.value} /></td><td className="muted">{metric.unit}</td><td>
    <details><summary className={metric.eligibility.eligible ? 'positive' : 'warning'}>{metric.eligibility.eligible ? 'Available' : 'Unavailable'}</summary>
      <Reasons reasons={metric.eligibility.reasons} />
      <dl className="metadata"><dt>As of (receive UTC)</dt><dd>{timestamp(metric.asof?.receive_wall_ns)}</dd><dt>Formula</dt><dd>{metric.formula_version}</dd><dt>Exact instrument</dt><dd>{metric.instrument_id}</dd></dl>
      <Details lazy title="Window, quality and reproducible references" value={metric} />
    </details>
  </td></tr>;
}

export function AnalyticsPanel({ analytics }: { analytics: Analytics | null }) {
  const [band, setBand] = useState('10');
  const [tab, setTab] = useState('metrics');
  const metrics = analytics?.metrics.filter(metric => !metric.name.startsWith('depth_') || metric.name.includes(`_${band}bps_`)) ?? [];
  return <Panel title="Core analytics" className="analytics-panel" extra={<div className="tabs" role="tablist" aria-label="Analytics view">{['metrics', 'profile', 'evidence'].map(name => <button key={name} role="tab" aria-selected={tab === name} onClick={() => setTab(name)}>{label(name)}</button>)}</div>}>
    <div className="panel-toolbar"><span>Exact shared-core values · no browser financial engine</span><label>Depth band <select aria-label="Depth band" value={band} onChange={event => setBand(event.target.value)}>{['5', '10', '25', '50'].map(value => <option key={value} value={value}>{value} bps</option>)}</select></label></div>
    <Reasons reasons={analytics?.reasons ?? []} />
    {analytics && (analytics.presentation.profile_omitted > 0 || analytics.presentation.evidence_omitted > 0) && <p className="caption warning">Bounded presentation: {analytics.presentation.profile_omitted} profile rows and {analytics.presentation.evidence_omitted} evidence records omitted. Metrics still use the full eligible native window.</p>}
    <div className="scroll analytics-scroll" role="tabpanel" tabIndex={0} aria-label={`Core analytics ${label(tab)}; scroll horizontally for all columns`}>
      {!analytics ? <Empty>Waiting for analytics evidence. Missing observations are not zero.</Empty> : tab === 'metrics' ? <table className="metrics-table"><thead><tr><th scope="col">Metric</th><th scope="col">Value</th><th scope="col">Unit</th><th scope="col">Quality / provenance</th></tr></thead><tbody>{metrics.map(metric => <MetricRow key={metric.name} metric={metric} />)}</tbody></table> : tab === 'profile' ? <>
        <p className="caption">Executed volume, not resting liquidity. Unknown aggressors remain separate. Availability and window evidence are in the profile metric.</p>
        {analytics.profile.length ? <table><thead><tr><th scope="col">Price</th><th scope="col">Buy base</th><th scope="col">Sell base</th><th scope="col">Unknown base</th><th scope="col">Quote notional</th></tr></thead><tbody>{analytics.profile.slice(0, 200).map(level => <tr key={level.price}><td><Value value={level.price} /></td><td><Value value={level.buy_base} /></td><td><Value value={level.sell_base} /></td><td><Value value={level.unknown_base} /></td><td><Value value={level.quote_notional} /></td></tr>)}</tbody></table> : <Empty>No eligible executed-volume profile. Inspect window/quality reasons in metrics.</Empty>}
      </> : <><p className="caption">Observed persistence/depletion/replenishment. Absorption and pulling are heuristics, not identity, intent, queue or hidden-size claims.</p>{analytics.display_evidence.length ? analytics.display_evidence.slice(0, 100).map((item, index) => <Details key={`${item.kind}:${item.price}:${item.end_mono_ns}:${index}`} title={`${label(item.kind)} · ${item.side} · ${item.price} × ${item.quantity}`} value={item} />) : <Empty>No eligible display evidence in this window.</Empty>}</>}
    </div>
  </Panel>;
}


export function ResizeHandle({ axis, value, min, max, reverse = false, proportional = false, onChange, name }: {
  axis: 'horizontal' | 'vertical'; value: number; min: number; max: number; reverse?: boolean; proportional?: boolean; onChange: (value: number) => void; name: string;
}) {
  const drag = useRef<{ position: number; value: number; extent: number } | null>(null);
  return <div className={`resize-handle resize-${axis}`} role="separator" aria-label={name} aria-orientation={axis === 'horizontal' ? 'vertical' : 'horizontal'} aria-valuemin={min} aria-valuemax={max} aria-valuenow={value} tabIndex={0}
    onPointerDown={event => { event.preventDefault(); event.currentTarget.focus(); drag.current = { position: axis === 'horizontal' ? event.clientX : event.clientY, value, extent: event.currentTarget.parentElement?.parentElement?.clientHeight ?? 1 }; event.currentTarget.setPointerCapture(event.pointerId); }}
    onPointerMove={event => {
      if (!drag.current) return;
      const distance = (axis === 'horizontal' ? event.clientX : event.clientY) - drag.current.position;
      const size = drag.current.value + distance * (reverse ? -1 : 1) * (proportional ? 100 / Math.max(1, drag.current.extent) : 1);
      onChange(Math.round(Math.max(min, Math.min(max, size))));
    }}
    onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }} onLostPointerCapture={() => { drag.current = null; }}
    onKeyDown={event => {
      const decrement = axis === 'horizontal' ? 'ArrowLeft' : 'ArrowUp';
      const increment = axis === 'horizontal' ? 'ArrowRight' : 'ArrowDown';
      if ([decrement, increment, 'Home', 'End'].includes(event.key)) {
        event.preventDefault();
        onChange(event.key === 'Home' ? min : event.key === 'End' ? max : Math.max(min, Math.min(max, value + (event.key === increment ? 1 : -1) * (proportional ? 2 : 10) * (reverse ? -1 : 1))));
      }
    }} />;
}

export function PaneActions({ pane, linked, onLinked, maximized, onMaximize }: { pane: string; linked: boolean; onLinked: () => void; maximized: boolean; onMaximize?: () => void }) {
  return <span className="pane-actions"><button aria-label={`Link ${pane} cursor`} aria-pressed={linked} onClick={onLinked}>Cursor</button>{onMaximize && <button aria-label={`${maximized ? 'Restore' : 'Maximize'} ${pane}`} onClick={onMaximize}>{maximized ? 'Restore' : 'Max'}</button>}</span>;
}

export function Tape({ frame, connected, active = true, instrument, preferences: p, update, crosshair, onCrosshair, maximized, onMaximize }: {
  frame: Frame | null; connected: boolean; active?: boolean; instrument?: Instrument; preferences: WorkspacePreferences;
  update: (value: Partial<WorkspacePreferences>) => void; crosshair: ChartCursor | null;
  onCrosshair: (value: ChartCursor | null) => void; maximized: boolean; onMaximize?: () => void;
}) {
  const precision = useAnalyticalPrecision();
  const { terminal } = useNativeTerminal();
  const liveUnfrozen = frame?.source.mode === 'live' && !p.tapeFrozen;
  const now = useQuoteTime(active && liveUnfrozen);
  const [snapshot, setSnapshot] = useState<Analytics['tape'] | null>(null);
  const [localCursor, setLocalCursor] = useState<ChartCursor | null>(null);
  const [inspected, setInspected] = useState<{ print: Analytics['tape'][number]; source: Frame['source']; trigger: HTMLButtonElement } | null>(null);
  const headerAction = useRef<HTMLButtonElement | null>(null);
  const inspector = useRef<HTMLDivElement | null>(null);
  const focusedPrint = useRef<HTMLElement | null>(null);
  const settings = useRef<HTMLDetailsElement | null>(null);
  const settingsSummary = useRef<HTMLElement | null>(null);
  const settingsToolbar = useRef<HTMLDivElement | null>(null);
  const positionSettings = useCallback(() => {
    const menu = settingsToolbar.current;
    const summary = settingsSummary.current;
    if (!menu || !summary) return;
    if (!active || !settings.current?.open) {
      menu.style.visibility = 'hidden';
      return;
    }
    // Stay inside the analytical stage: shell header and session/footer bands
    // sit above the grid's stacking context and must not cover this menu.
    const viewport = window.visualViewport;
    const stage = summary.closest<HTMLElement>('.task-stage')?.getBoundingClientRect();
    const left = Math.max(viewport?.offsetLeft ?? 0, stage?.left ?? 0) + 8;
    const top = Math.max(viewport?.offsetTop ?? 0, stage?.top ?? 0) + 8;
    const right = Math.min((viewport?.offsetLeft ?? 0) + (viewport?.width ?? document.documentElement.clientWidth), stage?.right ?? Infinity) - 8;
    const bottom = Math.min((viewport?.offsetTop ?? 0) + (viewport?.height ?? document.documentElement.clientHeight), stage?.bottom ?? Infinity) - 8;
    const anchor = summary.getBoundingClientRect();
    const below = Math.max(0, bottom - anchor.bottom - 4);
    const above = Math.max(0, anchor.top - top - 4);
    const placeBelow = below >= above;
    menu.style.width = `${Math.min(225, Math.max(0, right - left))}px`;
    menu.style.maxHeight = `${placeBelow ? below : above}px`;
    const bounds = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(left, Math.min(anchor.right - bounds.width, right - bounds.width))}px`;
    menu.style.top = `${placeBelow ? anchor.bottom + 4 : anchor.top - 4 - bounds.height}px`;
    menu.style.visibility = 'visible';
  }, [active]);
  useLayoutEffect(() => {
    positionSettings();
    if (!active || !settings.current?.open) return;
    const frame = requestAnimationFrame(positionSettings);
    return () => cancelAnimationFrame(frame);
  });
  useLayoutEffect(() => {
    if (!active) return;
    const disclosure = settings.current;
    const summary = settingsSummary.current;
    const menu = settingsToolbar.current;
    if (!disclosure || !summary || !menu) return;
    const observer = new ResizeObserver(positionSettings);
    observer.observe(summary);
    observer.observe(menu);
    const stage = disclosure.closest('.task-stage');
    if (stage) observer.observe(stage);
    const panel = disclosure.closest('.tape-panel');
    if (panel) observer.observe(panel);
    const workspace = disclosure.closest('.workstation-workspace');
    if (workspace) observer.observe(workspace);
    const dismissOutside = (event: PointerEvent | FocusEvent) => {
      if (!disclosure.open || !(event.target instanceof Node) || disclosure.contains(event.target)) return;
      const restoreFocus = event.type === 'pointerdown' && disclosure.contains(document.activeElement);
      disclosure.open = false;
      positionSettings();
      if (restoreFocus) summary.focus({ preventScroll: true });
    };
    const dismissWithEscape = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== 'Escape' || !disclosure.open) return;
      event.preventDefault();
      event.stopPropagation();
      disclosure.open = false;
      positionSettings();
      summary.focus({ preventScroll: true });
    };
    document.addEventListener('pointerdown', dismissOutside, true);
    document.addEventListener('focusin', dismissOutside);
    disclosure.addEventListener('keydown', dismissWithEscape);
    disclosure.addEventListener('toggle', positionSettings);
    window.addEventListener('resize', positionSettings);
    window.addEventListener('scroll', positionSettings, true);
    const viewport = window.visualViewport;
    viewport?.addEventListener('resize', positionSettings);
    viewport?.addEventListener('scroll', positionSettings);
    return () => {
      observer.disconnect();
      document.removeEventListener('pointerdown', dismissOutside, true);
      document.removeEventListener('focusin', dismissOutside);
      disclosure.removeEventListener('keydown', dismissWithEscape);
      disclosure.removeEventListener('toggle', positionSettings);
      window.removeEventListener('resize', positionSettings);
      window.removeEventListener('scroll', positionSettings, true);
      viewport?.removeEventListener('resize', positionSettings);
      viewport?.removeEventListener('scroll', positionSettings);
    };
  }, [active, positionSettings]);
  const tapeCursor = p.links.tape ? crosshair : localCursor;
  const setTapeCursor = p.links.tape ? onCrosshair : setLocalCursor;
  useEffect(() => {
    const clear = () => setLocalCursor(null);
    window.addEventListener('terminal-clear-cursor', clear);
    return () => window.removeEventListener('terminal-clear-cursor', clear);
  }, []);
  const available = connected && !!frame && !['seeking', 'unavailable', 'error', 'loading'].includes(frame.status);
  useEffect(() => {
    if (!p.tapeFrozen) setSnapshot(null);
    else if (active && available && frame?.analytics && snapshot === null) setSnapshot(frame.analytics.tape);
  }, [active, p.tapeFrozen, available, frame?.analytics, snapshot]);
  const tape = available ? (p.tapeFrozen ? snapshot : frame?.analytics?.tape) ?? emptyTape : emptyTape;
  const filtered = useMemo(() => tape.filter(item => p.tapeSide === 'all' || (p.tapeSide === 'unknown' ? !['buy', 'sell'].includes(item.trade.taker_side) : item.trade.taker_side === p.tapeSide)), [tape, p.tapeSide]);
  const prints = useMemo(() => filtered.slice(-p.tapeRows).reverse(), [filtered, p.tapeRows]);
  const latest = prints[0];
  const displayLive = displayOnly && frame?.source.mode === 'live';
  const readiness = frame?.market_readiness?.find(row => row.instrument_id === frame.selection.instrument_id && row.role === 'primary');
  const trades = displayedChannel(readiness?.trades, liveUnfrozen, terminal.frameReceivedAt, now);
  const presentation = channelPresentation(trades, 'trades', { connected, unavailable: !available, healthReasons: frame?.health.reasons });
  const retainedLive = liveUnfrozen && presentation.retained;
  const latestPrint = latest && <div className="tape-latest" aria-label={retainedLive ? 'Latest retained native print; not current evidence' : 'Latest shown native print'}>
    <span className="muted">Latest {retainedLive ? 'retained ' : ''}{timestamp(latest.asof.receive_wall_ns).replace(/\.\d{3}$/, '')} UTC</span>
    <strong className="number" title={latest.trade.price}>{formatDisplayDecimal(latest.trade.price, precision.price)}</strong><span>{instrument?.quote.ticker ?? 'quote unit unknown'}</span>
    <span className="number" title={exact(latest.base_quantity)}>{formatDisplayDecimal(latest.base_quantity, precision.quantity)}</span><span>{instrument?.base.ticker ?? 'base unit unknown'}</span>
    <span className={latest.trade.taker_side === 'buy' ? 'bid' : latest.trade.taker_side === 'sell' ? 'ask' : 'muted'} title={latest.trade.side_provenance}>{latest.trade.taker_side}</span>
  </div>;
  useLayoutEffect(() => {
    if (active && inspected && (document.activeElement === inspected.trigger || document.activeElement === document.body)) inspector.current?.focus();
  }, [active, inspected]);
  useLayoutEffect(() => {
    if (!active) return;
    if (!inspected && focusedPrint.current && !focusedPrint.current.isConnected) {
      focusedPrint.current = null;
      if (document.activeElement === document.body) headerAction.current?.focus();
    }
  });
  const closeInspector = () => {
    if (!inspected) return;
    const target = inspected.trigger.isConnected && !inspected.trigger.closest('[hidden], [inert]') && inspected.trigger.getClientRects().length ? inspected.trigger : headerAction.current;
    setInspected(null);
    if (active && target && !target.closest('[hidden], [inert]') && target.getClientRects().length) target.focus({ preventScroll: true });
  };
  return <Panel title="Time & sales" className="tape-panel" extra={<>
    <button ref={headerAction} aria-label={p.tapeFrozen ? 'Resume tape' : 'Freeze tape'} aria-pressed={p.tapeFrozen} onClick={() => { setSnapshot(p.tapeFrozen || !available ? null : frame?.analytics?.tape ?? null); update({ tapeFrozen: !p.tapeFrozen }); }}>{p.tapeFrozen ? 'Resume' : 'Freeze'}</button>
    <PaneActions pane="tape" linked={p.links.tape} onLinked={() => { onCrosshair(null); setLocalCursor(null); update({ links: { ...p.links, tape: !p.links.tape } }); }} maximized={maximized} onMaximize={onMaximize} />
    <details ref={settings} className="tape-settings"><summary ref={settingsSummary} aria-label="Tape settings">More</summary><div ref={settingsToolbar} className="tape-toolbar">
      <label>Rows<select aria-label="Tape rows" value={p.tapeRows} onChange={event => update({ tapeRows: Number(event.target.value) })}>{[25, 50, 100].map(rows => <option key={rows}>{rows}</option>)}</select></label>
      <label>Side<select aria-label="Tape side" value={p.tapeSide} onChange={event => update({ tapeSide: event.target.value as WorkspacePreferences['tapeSide'] })}>{['all', 'buy', 'sell', 'unknown'].map(side => <option key={side}>{side}</option>)}</select></label>
      <span>Receive time UTC · native prints. Select a time for exact provenance.</span>
    </div></details>
  </>}>
    <Freshness frame={frame} reference={prints[0]?.asof ?? null} connected={connected} label="Trades" frozen={p.tapeFrozen} />
    {liveUnfrozen && (!displayLive || retainedLive) && <p className={`tape-counts${retainedLive ? ' warning' : ''}`} data-state={presentation.state} data-retained={retainedLive} title={presentation.detail}>
      {displayLive && prints.length > 0 && presentation.state === 'busy' ? 'Presentation busy' : `Trades ${presentation.summary}`}{retainedLive && (displayLive ? prints.length : tape.length) > 0 ? ' · retained prints, not current evidence' : ''}
    </p>}
    {displayLive ? <details className="tape-coverage">
      <summary>Bounded · Shown {prints.length} · filtered out {tape.length - filtered.length} · retained {tape.length}</summary>
      <p className="tape-counts">Bounded native prints · not complete market history. Counts reflect the selected side filter and displayed row limit.</p>
      {latestPrint}
    </details> : <>
      {latestPrint}
      <p className="tape-counts">Shown {prints.length} · filtered out {tape.length - filtered.length} · retained {tape.length}<span>Bounded native prints · not complete market history</span></p>
    </>}
    <div className="scroll tape-scroll" role="region" tabIndex={0} aria-label="Native trades; scroll for retained prints">{!prints.length ? <Empty>{available ? filtered.length ? 'No prints in this displayed row limit.' : tape.length ? 'No retained native prints match this side filter.' : liveUnfrozen ? `${presentation.detail}. No retained prints to display.` : 'No public trades observed at this cursor. No past prints are invented.' : liveUnfrozen ? presentation.detail : 'Stream evidence unavailable.'}</Empty> : <table>
      <thead><tr><th scope="col">TIME <span className="muted">UTC</span></th><th scope="col">PRICE <span className="muted">{instrument?.quote.ticker}</span></th><th scope="col">SIZE <span className="muted">{instrument?.base.ticker ?? 'base'}</span></th><th scope="col">SIDE</th></tr></thead>
      <tbody>{prints.map(item => <tr key={JSON.stringify([item.stream_id, item.trade.dedup_key])} className={tapeCursor?.price === item.trade.price ? 'cursor-linked' : ''}
        onFocusCapture={event => { focusedPrint.current = event.target as HTMLElement; }}
        onBlurCapture={event => { if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget as Node)) focusedPrint.current = null; }}
        onPointerEnter={() => setTapeCursor({ time_ns: item.asof.receive_mono_ns, price: item.trade.price })} onPointerLeave={() => setTapeCursor(null)}>
        <td><button className="tape-time" aria-label={`Inspect trade ${item.trade.trade_id ?? item.trade.dedup_key}`}
          title={`Receive UTC ${timestamp(item.asof.receive_wall_ns)}; receive ns ${item.asof.receive_wall_ns}; exchange ns ${exact(item.asof.exchange_event_wall_ns)}`}
          onClick={event => { if (frame) setInspected({ print: item, source: frame.source, trigger: event.currentTarget }); }}>{timestamp(item.asof.receive_wall_ns).replace(/\.\d{3}$/, '')}</button></td>
        <td className="numeric"><button className="tape-price" aria-label={`Link trade price ${item.trade.price}`}
          title={item.trade.price} onFocus={() => setTapeCursor({ time_ns: item.asof.receive_mono_ns, price: item.trade.price })} onBlur={() => setTapeCursor(null)}>{formatDisplayDecimal(item.trade.price, precision.price)}</button></td>
        <td className="numeric" title={exact(item.base_quantity)}>{formatDisplayDecimal(item.base_quantity, precision.quantity)}</td>
        <td className={item.trade.taker_side === 'buy' ? 'bid' : item.trade.taker_side === 'sell' ? 'ask' : 'muted'} title={item.trade.side_provenance}>
          {item.trade.taker_side}
          {item.trade.is_subscription_history && <span className="tape-origin warning">History</span>}
          {frame?.source.synthetic && <span className="tape-origin warning">Synthetic</span>}
          {item.trade.side_provenance === 'unknown' && ['buy', 'sell'].includes(item.trade.taker_side) && <span className="tape-origin warning">Unknown provenance</span>}
        </td>
      </tr>)}</tbody></table>}</div>
    {inspected && <div ref={inspector} className="tape-inspector" role="dialog" aria-label="Trade inspector" tabIndex={-1}
      onKeyDown={event => {
        if (event.key !== 'Escape') return;
        event.preventDefault(); event.stopPropagation();
        const disclosure = (event.target as HTMLElement).closest<HTMLDetailsElement>('details[open]');
        if (disclosure) { disclosure.open = false; disclosure.querySelector<HTMLElement>(':scope > summary')?.focus(); }
        else closeInspector();
      }}>
      <div className="tape-inspector-heading"><strong>Native print · pinned snapshot</strong><button onClick={closeInspector} aria-label="Close trade inspector">Close</button></div>
      <dl className="metadata"><dt>Receive UTC</dt><dd>{timestamp(inspected.print.asof.receive_wall_ns)}</dd><dt>Source</dt><dd>{inspected.source.label} · {inspected.source.synthetic ? 'Synthetic' : inspected.source.recording ? 'Recorded' : inspected.source.mode}</dd><dt>Origin</dt><dd>{inspected.print.trade.is_subscription_history ? 'Subscription history' : 'Observed print'}</dd><dt>Side provenance</dt><dd>{inspected.print.trade.side_provenance}</dd></dl>
      <Details lazy active={active} title="Exact native print, timestamps, units and source" value={{ print: inspected.print, source: inspected.source }} />
    </div>}
  </Panel>;
}

export function ReplayControls({ frame, busy, replay, captureHost, seekIntent }: {
  frame: Frame | null;
  busy: boolean;
  replay: (action: ReplayAction, payload?: Record<string, unknown>) => Promise<void>;
  captureHost?: HTMLElement | null;
  seekIntent?: ReplaySeekIntent | null;
}) {
  const native = frame?.replay;
  const available = !!native && (frame?.status === 'paused' || frame?.status === 'playing' || frame?.status === 'ended');
  const ownership = frame ? { sessionId: frame.session_id, generation: frame.generation, sourceId: frame.source.id, instrumentId: frame.selection.instrument_id } : null;
  const owner = ownership ? replayOwnerKey(ownership) : null;
  const scope = available && ownership ? replayScopeKey(ownership) : null;
  const [draft, setDraft] = useState<{ scope: string; delivery: string } | null>(null);
  const [lastRequest, setLastRequest] = useState<{ owner: string; generation: string; delivery: string; action: 'seek' | 'reset' } | null>(null);
  const seekInput = useRef<HTMLInputElement | null>(null);
  const handledIntent = useRef<ReplaySeekIntent | null>(null);
  const edited = draft !== null && draft.scope === scope;
  const seek = edited ? draft.delivery : native?.cursor.delivery_index ?? '';
  const requested = lastRequest?.owner === owner ? lastRequest : null;
  const disabled = !available || busy;
  const seekError = native ? seekTargetError(native.total_deliveries, seek) : 'Native delivery bounds unavailable.';
  useLayoutEffect(() => {
    setDraft(previous => previous?.scope === scope ? previous : null);
  }, [scope]);
  useLayoutEffect(() => {
    setLastRequest(previous => previous?.owner === owner ? previous : null);
  }, [owner]);
  useLayoutEffect(() => {
    if (!seekIntent || handledIntent.current === seekIntent) return;
    const target = ownedSeekIntent(scope, seekIntent);
    if (target === null) {
      handledIntent.current = seekIntent;
      return;
    }
    // Capture's portal can mount after navigation. Do not consume the intent or
    // focus the old band input before its final host exists.
    if (busy || !captureHost || scope === null) return;
    handledIntent.current = seekIntent;
    setDraft({ scope, delivery: target });
    seekInput.current?.focus();
  }, [seekIntent, scope, busy, captureHost]);
  const stage = (delivery: string) => {
    if (!disabled && scope !== null) setDraft({ scope, delivery });
  };
  const requestPosition = (action: 'seek' | 'reset') => {
    if (disabled || scope === null || owner === null || !frame || action === 'seek' && seekError !== null) return;
    const target = action === 'reset' ? '0' : seek;
    setLastRequest({ owner, generation: frame.generation, delivery: target, action });
    // Neither Promise<void> settlement nor a matching cursor proves HTTP acknowledgement.
    void replay(action, action === 'seek' ? { delivery_index: target } : undefined);
  };
  const position = native ? previewPosition(native.total_deliveries, seek) : null;
  const observation = available && !busy && frame?.book && frame.book.instrument_id === frame.selection.instrument_id ? frame.book.asof : null;
  const speed = native?.speed;
  const controls = <div className={`replay-controls${captureHost ? ' replay-transport-expanded' : ''}`} aria-label="Replay controls">
    {!captureHost && <span className="section-label">REPLAY</span>}
    {available ? <>
      <div className="replay-transport-admission"><span>Admitted</span><span className="cursor number">{`${native.cursor.delivery_index} / ${native.total_deliveries} · ${native.speed}×`}</span></div>
      <div className="replay-transport-actions">
        <button data-testid="replay-play" disabled={disabled || frame?.status === 'playing'} onClick={() => void replay('play')}>Play</button>
        <button data-testid="replay-pause" disabled={disabled || frame?.status !== 'playing'} onClick={() => void replay('pause')}>Pause</button>
        <button data-testid="replay-step" disabled={disabled} onClick={() => void replay('step', { count: 1 })}>Step</button>
        <button data-testid="replay-reset" disabled={disabled} onClick={() => requestPosition('reset')}>Reset</button>
        <label>Speed <select aria-label="Replay speed" disabled={disabled} value={speed ?? ''} onChange={event => { void replay('speed', { speed: event.target.value }); }}>
          {speed !== undefined && !replaySpeeds.some(value => value === speed) && <option value={speed}>{speed}×</option>}
          {replaySpeeds.map(value => <option key={value} value={value}>{value}×</option>)}
        </select></label>
      </div>
      <form noValidate onSubmit={event => { event.preventDefault(); requestPosition('seek'); }}>
        <label>Delivery <input ref={seekInput} aria-label="Seek delivery" aria-invalid={seekError !== null} aria-describedby={seekError ? 'replay-seek-error' : undefined} value={seek} onChange={event => stage(event.target.value)} inputMode="numeric" required disabled={disabled} /></label>
        <button disabled={disabled || seekError !== null}>Seek</button>
      </form>
      {seekError && <p id="replay-seek-error" className="replay-transport-validation" role="status">{seekError}</p>}
      {captureHost && <div className="replay-transport-preview">
        <label>Preview delivery<input type="range" aria-label="Preview delivery" min="0" max={previewMaximum(native.total_deliveries)} step="1" value={position ?? previewPosition(native.total_deliveries, native.cursor.delivery_index) ?? 0}
          aria-valuetext={position === null ? 'Preview unavailable · enter a delivery within the source bounds' : `Delivery ${seek} of ${native.total_deliveries}`}
          disabled={disabled || previewMaximum(native.total_deliveries) === 0}
          onChange={event => { const target = previewDelivery(native.total_deliveries, event.target.value); if (target !== null) stage(target); }}
          onKeyDown={event => {
            const target = previewKeyDelivery(native.total_deliveries, position === null ? native.cursor.delivery_index : seek, event.key);
            if (target !== null) { event.preventDefault(); stage(target); }
          }} /></label>
        <div className="replay-transport-bounds"><span>0 · empty prefix</span><span>{native.total_deliveries} · full source</span></div>
        <p>{edited ? 'Draft' : 'Following admission'} · <span className="number">{seek || 'Empty'}</span> · Seek to apply</p>
      </div>}
    </> : <span className="cursor">{frame?.source.mode === 'live' ? 'Live mode · replay unavailable' : 'Replay state unavailable'}</span>}
    {captureHost && <>
      {requested && <p className="replay-transport-intent"><strong>LOCAL INTENT</strong> · {requested.action === 'reset' ? 'Reset' : 'Seek'} delivery <span className="number">{requested.delivery}</span> · originating generation <span className="number">{requested.generation}</span><br />Not acknowledgement; compare admitted state before retrying.</p>}
      {available && <p className="replay-transport-consequence">Seek / Reset pause and rebuild in a new generation. Pane freeze only holds the display.</p>}
      <dl className="replay-transport-evidence">
        <div><dt>Selected book observation clock</dt><dd>{observation?.clock_id || 'Unavailable'}</dd></div>
      </dl>
      <details className="replay-transport-details">
        <summary>Timing and seek semantics</summary>
        <dl className="replay-transport-evidence">
          <div><dt>Observation receive monotonic ns</dt><dd>{observation?.clock_id ? observation.receive_mono_ns : 'Unavailable'}</dd></div>
          <div><dt>Observation receive wall ns</dt><dd>{observation?.clock_id ? observation.receive_wall_ns : 'Unavailable'}</dd></div>
        </dl>
        <p>Preview stages a local draft only. Play, Pause and Speed control source playback, separately from pane freeze. Seek and Reset reconstruct the delivered prefix.</p>
        <p>The replay owner has a 15-second deadline. A timeout may follow a server commit; no automatic retry or session replacement occurs. Local intent retains its originating generation and never proves HTTP acknowledgement, even if the cursor matches.</p>
        <p>Observation clocks belong to the selected book, not a replay cursor timestamp or elapsed timer.</p>
      </details>
      {frame?.error && <p role="alert">{frame.error}</p>}
    </>}
  </div>;
  return captureHost ? createPortal(controls, captureHost) : controls;
}

function PairTable({ pairs, instruments }: { pairs: Pair[]; instruments: Instrument[] }) {
  const venue = (id: string) => {
    const instrument = instruments.find(item => item.instrument_id === id);
    return instrument ? venueLabel(instrument.venue) : id;
  };
  return <table className="pair-table"><caption>Same-quote decomposition · each amount retains the returned numeraire; base exposure and bps are separate units. Unavailable is never zero.</caption><thead><tr><th scope="col">Buy → sell</th><th scope="col">Feasible base</th><th scope="col">Gross ref.</th><th scope="col">Depth cost</th><th scope="col">Buy fee</th><th scope="col">Sell fee</th><th scope="col">Rebalance</th><th scope="col">Latency</th><th scope="col">Net</th><th scope="col">Net bps</th><th scope="col">Eligibility / assumptions</th></tr></thead><tbody>{pairs.map(pair => <tr key={`${pair.buy_instrument_id}:${pair.sell_instrument_id}`} className={pair.eligible ? '' : 'excluded'}>
    <th scope="row" title={`${pair.buy_instrument_id} → ${pair.sell_instrument_id}`}>{venue(pair.buy_instrument_id)} → {venue(pair.sell_instrument_id)}<small>{pair.numeraire}</small></th>
    <td><span className="number" title={exact(pair.feasible_base_quantity)}>{pair.feasible_base_quantity}</span><small>base exposure</small></td>
    {[pair.gross_reference, pair.depth_slippage, pair.buy_fee, pair.sell_fee, pair.rebalance_cost, pair.latency_stress, pair.net].map((value, index) => <td key={index}><span className="number" title={exact(value)}>{value ?? 'Unavailable'}</span><small>{pair.numeraire}</small></td>)}
    <td><span className="number" title={exact(pair.net_bps)}>{pair.net_bps ?? 'Unavailable'}</span><small>bps</small></td>
    <td><details><summary className={pair.eligible ? 'positive' : 'warning'}>{pair.eligible ? 'Conditional' : 'Excluded'}</summary><Reasons reasons={pair.reasons} /><Reasons reasons={pair.assumptions} /><p className="caption">Native conversion cost: {pair.fx_cost ?? 'Unavailable'} · {pair.numeraire}. No conversion is inferred by this worksheet.</p><Details title="Exact pair inputs and decomposition" value={pair} /></details></td>
  </tr>)}</tbody></table>;
}

export function CostsPanel({ frame, instruments, connected, calculate }: { frame: Frame | null; instruments: Instrument[]; connected: boolean; calculate: (input: CostInput, signal: AbortSignal) => Promise<Costs> }) {
  const [side, setSide] = useState<'buy' | 'sell'>('buy');
  const [sizeMode, setSizeMode] = useState('base');
  const [size, setSize] = useState('0.01');
  const [feeMode, setFeeMode] = useState('unknown');
  const [fee, setFee] = useState('10');
  const [feeDate, setFeeDate] = useState(new Date().toISOString().slice(0, 10));
  const [provenance, setProvenance] = useState('User-entered informational assumption');
  const [latency, setLatency] = useState('0');
  const [rebalance, setRebalance] = useState('0');
  const [result, setResult] = useState<{ data: Costs; input: string; request: CostInput; cursor: string; identity: string } | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const selected = instruments.find(item => item.instrument_id === frame?.selection.instrument_id
    && item.metadata_version === frame.selection.metadata_version && item.metadata_status === frame.selection.metadata_status);
  const verified = metadataVerified(frame) && !!selected;
  const derivative = !!selected && selected.market_type !== 'spot';
  const identity = JSON.stringify([frame?.session_id, frame?.generation, frame?.source.id, frame?.source.mode, frame?.selection.instrument_id, frame?.selection.metadata_status, frame?.selection.metadata_version]);
  const unavailable = !frame || !connected || frame.status === 'seeking' || frame.status === 'loading' || frame.status === 'unavailable' || frame.status === 'error' || !verified;
  const input: CostInput = { side, ...(sizeMode === 'base' ? { base_quantity: size } : { quote_budget: size }), ...(feeMode === 'assumed' ? { fee_bps: fee, fee_provenance: provenance, fee_date: feeDate } : {}), latency_bps: latency, rebalance_quote: rebalance };
  const inputKey = JSON.stringify(input);
  useEffect(() => () => abort.current?.abort(), []);
  useLayoutEffect(() => { abort.current?.abort(); setPending(false); setResult(null); setError(null); }, [identity]);
  useLayoutEffect(() => { abort.current?.abort(); abort.current = null; setPending(false); setError(null); }, [inputKey, unavailable]);
  const submit = async () => {
    if (!frame || unavailable || pending) return;
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    setPending(true); setError(null);
    try {
      const data = await calculate(input, controller.signal);
      if (controller.signal.aborted || abort.current !== controller) return;
      if (data.generation !== frame.generation || (data.estimate && data.estimate.instrument_id !== frame.selection.instrument_id)) {
        setError('Calculation returned an obsolete generation or instrument. Estimate again for the current selection.');
        return;
      }
      setResult({ data, input: inputKey, request: input, cursor: frame.replay?.cursor.delivery_index ?? 'live observation', identity });
    } catch (cause) { if (!controller.signal.aborted) setError(errorMessage(cause)); }
    finally { if (!controller.signal.aborted) setPending(false); }
  };
  const data = result?.data;
  const estimate = data?.estimate;
  const valid = verified && result && result.identity === identity && data?.generation === frame?.generation;
  return <Panel title="Proposed order & comparable venue costs" className="costs-panel scenario-worksheet" extra={<span className="muted">Informational · not an order ticket</span>}>
    <p className="scenario-kicker">Scenario worksheet · depth → fees → same-quote net</p>
    <p className="caption">Inspect one native depth snapshot and its comparable pairs. This read-only calculation neither funds a paper account nor creates an order. The entry/stop worksheet below is a separate request.</p>
    <form className="cost-form" onSubmit={event => { event.preventDefault(); void submit(); }}>
      <label>Side<select aria-label="Order side" value={side} onChange={event => setSide(event.target.value as 'buy' | 'sell')}><option value="buy">Buy</option><option value="sell">Sell</option></select></label>
      <label>Size convention<select aria-label="Size convention" value={sizeMode} onChange={event => setSizeMode(event.target.value)}><option value="base">Base quantity ({selected?.base.ticker ?? 'base'})</option><option value="budget">{derivative ? 'Contract/quote notional limit' : 'Native quote budget'} ({selected?.quote.ticker ?? 'quote'})</option></select></label>
      <label>{sizeMode === 'base' ? 'Base quantity' : derivative ? 'Quote notional limit' : 'Quote budget'}<input aria-label="Order size" value={size} onChange={event => setSize(event.target.value)} inputMode="decimal" maxLength={128} required /></label>
      <label>Fees<select aria-label="Fee assumption" value={feeMode} onChange={event => setFeeMode(event.target.value)}><option value="unknown">Unknown fees</option><option value="assumed">Explicit user assumption</option></select></label>
      {feeMode === 'assumed' && <><label>Fee bps / leg<input aria-label="Fee basis points" value={fee} onChange={event => setFee(event.target.value)} inputMode="decimal" maxLength={128} required /></label><label>Assumption date<input aria-label="Fee date" type="date" value={feeDate} onChange={event => setFeeDate(event.target.value)} required /></label><label className="provenance-input">Provenance<input aria-label="Fee provenance" value={provenance} onChange={event => setProvenance(event.target.value)} maxLength={200} required /></label></>}
      <label>Latency stress bps<input aria-label="Latency stress basis points" value={latency} onChange={event => setLatency(event.target.value)} inputMode="decimal" maxLength={128} /></label>
      <label>Rebalance ({selected?.quote.ticker ?? 'quote'})<input aria-label="Rebalance cost" value={rebalance} onChange={event => setRebalance(event.target.value)} inputMode="decimal" maxLength={128} /></label>
      <button className="primary" data-testid="estimate" disabled={unavailable || pending}>{pending ? 'Calculating…' : 'Estimate & compare'}</button>
    </form>
    {frame?.selection.instrument_id && !verified && <p className="caption warning" role="status">Streaming-only or unverified session metadata: cost estimates require verified session-pinned instrument metadata. Market data and analytics remain available.</p>}
    <p className="caption">Same native quote / market cohorts only. USD ≠ USDT ≠ USDC. Same feasible base on both legs; prefunded inventory unknown unless supplied by the engine. No atomic execution or market-impact claim.</p>
    {derivative && <p className="caption">Native quantity unit: {selected.quantity_unit}; settlement: {selected.settlement ? `${selected.settlement.ticker} (${selected.settlement.asset_id})` : 'unavailable'}. Contract/quote notional is exposure, not cash paid, available collateral or required margin. Settlement follows native contract rules; no currency equivalence is assumed.</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {!valid ? <Empty>Choose an exact instrument and request an estimate. Unknown fees never become zero.</Empty> : <>
      <div className="result-heading"><span>Snapshot estimate · requested at delivery {result.cursor} · use Estimate again to refresh</span>{result.input !== inputKey && <strong className="warning">Inputs changed · recalculate</strong>}</div>
      {unavailable && <p className="caption warning">Previous snapshot only · current source unavailable.</p>}
      {pending && <p className="caption">Calculating · previous snapshot remains visible until the response arrives.</p>}
      {error && <p className="caption warning">Latest calculation failed · values below are from the previous successful response.</p>}
      <dl className="scenario-context" aria-label="Calculated depth-cost inputs">
        <div><dt>Side / size convention</dt><dd>{result.request.side} · {result.request.base_quantity !== undefined ? 'base exposure' : derivative ? 'quote notional limit' : 'native quote budget'}</dd></div>
        <div><dt>Requested size</dt><dd>{result.request.base_quantity ?? result.request.quote_budget ?? 'Unavailable'} · {result.request.base_quantity !== undefined ? selected?.base.asset_id ?? 'base unit unavailable' : selected?.quote.asset_id ?? 'quote unit unavailable'}</dd></div>
        <div><dt>Fee assumption · bps / leg</dt><dd>{result.request.fee_bps ?? 'Unknown · not zero'}</dd></div>
        <div><dt>Assumption date / provenance</dt><dd>{result.request.fee_date ?? 'Unavailable'} · {result.request.fee_provenance ?? 'No dated fee supplied'}</dd></div>
        <div><dt>Latency stress · bps</dt><dd>{result.request.latency_bps ?? 'Unavailable'}</dd></div>
        <div><dt>Rebalance · {selected?.quote.asset_id ?? 'quote unit unavailable'}</dt><dd>{result.request.rebalance_quote ?? 'Unavailable'}</dd></div>
      </dl>
      <Reasons reasons={data?.reasons ?? []} />
      {!estimate ? <Empty>Execution estimate unavailable. See the exclusion reasons.</Empty> : <><table className="estimate-grid scenario-ledger" aria-label="Native depth-cost worksheet">
        <caption>Depth snapshot · {estimate.instrument_id} · as-of receive wall ns {estimate.asof.receive_wall_ns}</caption>
        <thead><tr><th scope="col">Measure</th><th scope="col">Exact native value</th><th scope="col">Denomination</th></tr></thead>
        <tbody>{[
          ['Filled base', estimate.filled_base_quantity, selected?.base.asset_id ?? 'base unit unavailable'],
          ['Unfilled base', estimate.unfilled_base_quantity, selected?.base.asset_id ?? 'base unit unavailable'],
          ['Filled native quantity', estimate.filled_native_quantity, selected?.quantity_unit ?? 'quantity unit unavailable'],
          [`VWAP (${selected?.quote.ticker})`, estimate.vwap, `${estimate.quote_asset_id} / base`],
          [`${derivative ? 'Contract/quote notional' : 'Cash notional'} (${selected?.quote.ticker})`, estimate.notional_quote, estimate.quote_asset_id],
          ['Depth slippage', estimate.slippage_quote, estimate.quote_asset_id],
          ['Slippage bps', estimate.slippage_bps, 'bps'],
          [`Fee (${estimate.fee_asset_id ?? 'unknown'})`, estimate.fee_amount, estimate.fee_asset_id ?? 'fee asset unavailable'],
          ['Effective price', estimate.effective_price, `${estimate.quote_asset_id} / base`],
        ].map(([name, value, unit]) => <tr key={name}><th scope="row">{name}</th><td><span className="number" title={exact(value)}>{value ?? 'Unavailable'}</span></td><td>{unit}</td></tr>)}
          <tr><th scope="row">Coverage</th><td colSpan={2}><strong className={estimate.partial ? 'warning' : ''}>{estimate.partial ? 'Partial known depth' : estimate.eligibility.eligible ? 'Eligible' : 'Unavailable'}</strong></td></tr>
        </tbody>
      </table><Reasons reasons={estimate.reasons} /><Reasons reasons={estimate.assumptions} /><Details title="Exact execution ledger, fee assumptions, consumed levels & provenance" value={estimate} /></>}
      <div className="scroll matrix-scroll">{data?.matrix.length ? <PairTable pairs={data.matrix} instruments={instruments} /> : <Empty>No pair estimates for this size/cohort. No cross-quote conversion is assumed.</Empty>}</div>
    </>}
  </Panel>;
}
