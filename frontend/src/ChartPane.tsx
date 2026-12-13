import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { Frame, GroupedLadder, Instrument, LadderInput, VisualGrid, VisualizationAck, VisualizationInput } from './api';
import type { ChartCursor, ChartMode, ChartRange, ChartRowViewport } from './market-charts-model';
import { observedPriceAdmission } from './market-charts-model';
import { chartTimeZoneLabel } from './chart-time';
import type { ChartTimeIntent, WorkspacePreferences } from './workspace';
import { retainedChartRange } from './workspace';
import { MarketCharts } from './MarketCharts';
import { ChartFreshness } from './Freshness';
import { useMarketView } from './useMarketView';
import { useChartTelemetry } from './useChartTelemetry';
import type { ChartMeasurement } from './useChartTelemetry';
import { useNativeChartReceipts } from './integration/NativeContext';
import { milliseconds } from './format';
import { LiquidityLandscape, liquidityAdmission, liquidityInspectorCursor } from './LiquidityLandscape';
import type { LiquidityCell } from './LiquidityLandscape';
import { traderReason } from './terminal-incident';
import './liquidity-landscape.css';

export interface ChartPaneProps {
  id: string;
  title: string;
  frame: Frame | null;
  instrument?: Instrument;
  connected: boolean;
  preferences: WorkspacePreferences;
  presentationMode?: ChartMode;
  onPresentationModeChange?: (mode: ChartMode) => void;
  update: (value: Partial<WorkspacePreferences>) => void;
  visualization: (input: VisualizationInput, signal: AbortSignal, onReceive?: (receivedAtMs: number) => void) => Promise<VisualGrid>;
  ladder: (input: LadderInput, signal: AbortSignal) => Promise<GroupedLadder>;
  acknowledgeVisualization: (viewId: string, duration: number, signal: AbortSignal) => Promise<VisualizationAck>;
  crosshair: ChartCursor | null;
  onCrosshair: (value: ChartCursor | null) => void;
  linked: boolean;
  onLinked: () => void;
  timeLinked: boolean;
  onTimeChange: (intent: ChartTimeIntent) => void;
  onTimeLinked: (intent: ChartTimeIntent | null) => void;
  interactionActive: boolean;
  onClockScopeChange: () => void;
  clockScopeRevision: number;
  maximized: boolean;
  onMaximize: () => void;
  active: boolean;
  queryEnabled?: boolean;
}

const modes: ChartMode[] = ['heatmap', 'candles', 'footprint', 'profile', 'cvd', 'ofi'];
const modeNames: Record<ChartMode, string> = { heatmap: 'Heatmap', candles: 'Candles', footprint: 'Footprint', profile: 'Profile', cvd: 'CVD', ofi: 'OFI' };

export function ChartPane({ id, title, frame, instrument, connected, preferences: p, presentationMode, onPresentationModeChange, update, visualization, ladder, acknowledgeVisualization, crosshair, onCrosshair, linked, onLinked, timeLinked, onTimeChange, onTimeLinked, interactionActive, onClockScopeChange, clockScopeRevision, maximized, onMaximize, active, queryEnabled = true }: ChartPaneProps) {
  const mode = presentationMode ?? p.mode;
  const changeMode = useCallback((next: ChartMode) => {
    if (onPresentationModeChange) onPresentationModeChange(next);
    else if (presentationMode === undefined) update({ mode: next });
  }, [onPresentationModeChange, presentationMode, update]);
  const [observedPriceOverlay, setObservedPriceOverlay] = useState(false);
  const [exactRequest, setExactRequest] = useState(0);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [landscapeOpen, setLandscapeOpen] = useState(false);
  // Retain the exact selection through canvas clears and replacement draws until user navigation.
  const [landscapeInspection, setLandscapeInspection] = useState<{ identity: string; view: VisualGrid; cursor: ChartCursor } | null>(null);
  const [recenter, setRecenter] = useState(0);
  const [plotSized, setPlotSized] = useState(false);
  const [cropReset, setCropReset] = useState(0);
  const pendingPriceReset = useRef<VisualGrid | null | undefined>(undefined);
  const host = useRef<HTMLElement>(null);
  const settingsTrigger = useRef<HTMLButtonElement>(null);
  const landscapeTrigger = useRef<HTMLButtonElement>(null);
  const identity = frame ? `${frame.session_id}:${frame.generation}:${frame.source.mode}:${frame.source.id}:${frame.selection.instrument_id}:${clockScopeRevision}` : '';
  const [localCursor, setLocalCursor] = useState<{ identity: string; value: ChartCursor | null } | null>(null);
  const paneCursor = linked ? crosshair : localCursor?.identity === identity ? localCursor.value : null;
  const moveCursor = useCallback((value: ChartCursor | null) => {
    // A resize can generate a hover exit; it is not a new exact selection.
    if (value !== null) setLandscapeInspection(null);
    if (linked) onCrosshair(value);
    else setLocalCursor({ identity, value });
  }, [identity, linked, onCrosshair]);
  const usable = connected && !!frame && !['unavailable', 'error', 'loading', 'seeking'].includes(frame.status);
  const clockScopeChanged = useCallback(() => {
    setLocalCursor(null);
    setPresented(null);
    pendingPriceReset.current = undefined;
    onClockScopeChange();
  }, [onClockScopeChange]);
  const views = useMarketView({ frame, connected, preferences: p, recenter, visualization, ladder, chartEnabled: active && queryEnabled && plotSized, domEnabled: false, onClockScopeChange: clockScopeChanged, clockScopeRevision });
  const view = views.chart.data;
  useEffect(() => {
    if (pendingPriceReset.current !== undefined && view && view !== pendingPriceReset.current && !views.chart.loading) {
      pendingPriceReset.current = undefined;
      setCropReset(value => value + 1);
    }
  }, [view, views.chart.loading]);
  const [presented, setPresented] = useState<{ identity: string; view: VisualGrid; receivedAtMs: number | null; rowViewport: ChartRowViewport; mode: ChartMode } | null>(null);
  const chartReceipts = useNativeChartReceipts();
  const retainMeasurement = useCallback((measurement: ChartMeasurement) => {
    if (chartReceipts && (id === 'heatmap' || id === 'flow')) {
      chartReceipts.current[id] = { ...measurement, pane_id: id, clock_scope_revision: clockScopeRevision };
    }
  }, [chartReceipts, id, clockScopeRevision]);
  const telemetry = useChartTelemetry(frame, active && usable ? view : null, acknowledgeVisualization, {
    clockScopeRevision, onMeasurement: retainMeasurement,
  });
  const onPresented = useCallback((painted: VisualGrid | null, receivedAtMs: number | null, rowViewport: ChartRowViewport | null, mode: ChartMode | null) => {
    setPresented(previous => painted === null || rowViewport === null || mode === null ? null : previous?.view === painted && previous.receivedAtMs === receivedAtMs && previous.identity === identity && previous.mode === mode && previous.rowViewport.first === rowViewport.first && previous.rowViewport.count === rowViewport.count ? previous : { identity, view: painted, receivedAtMs, rowViewport, mode });
  }, [identity]);
  const displayed = presented?.identity === identity && view ? presented : null;
  const landscapeAdmission = useMemo(() => liquidityAdmission(displayed?.view ?? null), [displayed?.view]);
  const landscapeReason = !active || !queryEnabled ? 'Pane inactive'
    : mode !== 'heatmap' || displayed?.mode !== 'heatmap' ? 'Available in the presented resting-liquidity Heatmap only'
      : !usable || views.chart.error ? 'Current native stream / chart unavailable'
        : displayed?.view.generation !== frame?.generation || displayed?.view.instrument_id !== frame?.selection.instrument_id ? 'Presented native identity mismatch'
          : landscapeAdmission;
  const inspectionCursor = landscapeInspection?.identity === identity && landscapeInspection.view === displayed?.view && !landscapeReason
    ? landscapeInspection.cursor : null;
  const effectiveCursor = landscapeInspection ? inspectionCursor : paneCursor;
  const closeLandscape = useCallback(() => {
    setLandscapeOpen(false);
    if (landscapeTrigger.current?.getClientRects().length) landscapeTrigger.current.focus();
  }, []);
  const inspectLandscape = useCallback((snapshot: VisualGrid, cell: LiquidityCell) => {
    if (!displayed || landscapeReason) return;
    const cursor = liquidityInspectorCursor(displayed.view, snapshot, identity, identity, cell);
    if (!cursor) return;
    setLandscapeInspection({ identity, view: snapshot, cursor });
    setLandscapeOpen(false);
    setSettingsOpen(false);
    setInspectorOpen(true);
    setExactRequest(value => value + 1);
  }, [displayed, identity, landscapeReason]);
  useEffect(() => {
    setLandscapeOpen(false);
  }, [active, queryEnabled, mode, identity, landscapeReason]);
  const centerPrice = useCallback(() => {
    pendingPriceReset.current = view;
    update({ priceOffset: 0 });
    setRecenter(value => value + 1);
  }, [update, view]);
  const currentTimeIntent = useCallback((): ChartTimeIntent | null => {
    const painted = displayed?.view;
    if (!painted) return null;
    return p.follow ? { kind: 'follow', span_ns: (BigInt(painted.end_ns) - BigInt(painted.start_ns)).toString() }
      : { kind: 'pin', range: { start_ns: painted.start_ns, end_ns: painted.end_ns } };
  }, [displayed, p.follow]);
  const followLatest = useCallback(() => {
    const painted = displayed?.view;
    if (painted) onTimeChange({ kind: 'follow', span_ns: (BigInt(painted.end_ns) - BigInt(painted.start_ns)).toString() });
  }, [displayed, onTimeChange]);
  const fitRange = displayed ? retainedChartRange(displayed.view, mode) : null;
  const fitTime = useCallback(() => { if (fitRange) onTimeChange({ kind: 'pin', range: fitRange }); }, [fitRange, onTimeChange]);
  const changeRange = useCallback((range: ChartRange) => onTimeChange({ kind: 'pin', range }), [onTimeChange]);
  const panPrice = useCallback((rows: number) => update({ priceOffset: Math.max(-10000, Math.min(10000, p.priceOffset + Math.round(rows))) }), [p.priceOffset, update]);
  const closeContext = useCallback(() => {
    setSettingsOpen(false);
    setInspectorOpen(false);
    setLandscapeInspection(null);
    settingsTrigger.current?.focus();
  }, []);

  useEffect(() => {
    const clearCursor = () => { setLocalCursor(null); setLandscapeInspection(null); };
    window.addEventListener('terminal-clear-cursor', clearCursor);
    return () => window.removeEventListener('terminal-clear-cursor', clearCursor);
  }, []);

  useEffect(() => {
    if (!active || !interactionActive) return;
    const keyboard = (event: KeyboardEvent) => {
      const target = event.target;
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
      if (event.code !== 'Space' && !['r', 'f'].includes(event.key.toLowerCase()) && !(id === 'heatmap' && /^[1-6]$/.test(event.key))) return;
      const pane = host.current;
      if (!pane || pane.getClientRects().length === 0 || pane.closest('[hidden],[inert],[aria-hidden="true"]')) return;
      const destination = pane.closest('[data-destination]')?.getAttribute('data-destination');
      if (destination && destination !== 'market' && destination !== 'microstructure') return;
      const interactive = 'form,input,select,textarea,button,summary,[contenteditable]:not([contenteditable="false"]),[role="textbox"],[role="searchbox"],[role="combobox"],[role="listbox"],[role="menu"],[role="menuitem"],[role="dialog"],[role="alertdialog"],[role="separator"],[data-overlay],.chart-pane-settings,[popover],.grid-saved-controls,.native-control-body,.workspace-configuration-body,.source-inspector-body,.session-popover,.display-status-content,.dom-settings-panel,.tape-toolbar,[data-pane="dom"],[data-pane="tape"],[data-interaction-pane="dom"],[data-interaction-pane="tape"]';
      if (target instanceof Element && target.closest(interactive)) return;
      const focused = document.activeElement;
      if (focused instanceof Element && focused !== document.body && (focused.closest(interactive) || !pane.contains(focused))) return;
      // Nonmodal panels own shortcuts only while focused; an explicitly focused
      // plot remains operable with its settings open. Dialogs still own the document.
      const overlays = 'dialog[open],[role="dialog"],[role="alertdialog"],[aria-modal="true"]';
      if (Array.from(document.querySelectorAll<HTMLElement>(overlays)).some(element => !element.closest('[hidden],[inert],[aria-hidden="true"]') && element.getClientRects().length > 0 && getComputedStyle(element).visibility !== 'hidden')) return;
      const focusedPane = target instanceof Element ? target.closest('.chart-pane') : null;
      if (focusedPane ? focusedPane !== pane : target !== document.body) return;
      if (event.code === 'Space') { event.preventDefault(); update({ paused: !p.paused }); }
      else if (event.key.toLowerCase() === 'r') { event.preventDefault(); centerPrice(); }
      else if (event.key.toLowerCase() === 'f') { event.preventDefault(); if (event.shiftKey) fitTime(); else followLatest(); }
      else if (/^[1-6]$/.test(event.key) && id === 'heatmap') { event.preventDefault(); changeMode(modes[Number(event.key) - 1]!); }
    };
    window.addEventListener('keydown', keyboard);
    return () => window.removeEventListener('keydown', keyboard);
  }, [active, id, interactionActive, p.paused, centerPrice, fitTime, followLatest, update, changeMode]);

  const stepOptions = view?.step_options ?? [];
  const error = !usable ? 'No current stream evidence.'
    : views.chart.error && !view ? `No chart evidence is available. ${traderReason(views.chart.error)}` : null;
  const staleReason = usable && views.chart.error && view
    ? `Chart refresh failed. Retained snapshot is stale; do not treat it as current. ${traderReason(views.chart.error)}` : null;
  const explicitSpan = p.followSpanNs;
  const rangeChoice = !p.follow ? 'pinned' : explicitSpan === null ? p.rangeSeconds === 180 ? 'auto' : String(p.rangeSeconds)
    : [6, 30, 60, 180, 300, 600].find(seconds => BigInt(seconds) * 1_000_000_000n === BigInt(explicitSpan))?.toString() ?? 'custom';
  return <section ref={host} className="chart-pane" data-pane={id} data-testid={`chart-pane-${id}`} hidden={!active} aria-label={`${title} chart pane`} data-interaction-active={interactionActive} onKeyDownCapture={event => {
    if (landscapeOpen || event.key !== 'Escape' || !settingsOpen && !inspectorOpen) return;
    const target = event.target;
    const disclosure = target instanceof Element ? target.closest('details[open]') : null;
    event.preventDefault();
    event.stopPropagation();
    if (disclosure instanceof HTMLDetailsElement) {
      disclosure.open = false;
      disclosure.querySelector<HTMLElement>(':scope > summary')?.focus();
    } else closeContext();
  }}>
    <div className="chart-pane-toolbar">
    <header className="chart-pane-header">
      <select aria-label="Chart mode" value={mode} onChange={event => changeMode(event.target.value as ChartMode)}>{(id === 'flow' ? ['footprint', 'candles'] as ChartMode[] : modes).map(value => <option key={value} value={value}>{modeNames[value]}</option>)}</select>
      <select aria-label="Time bucket" title="Time bucket" value={p.bucket} onChange={event => update({ bucket: event.target.value })}>{['1000000000', '5000000000', '10000000000'].map((value, index) => <option key={value} value={value}>{[1, 5, 10][index]}s</option>)}</select>
      <select className="chart-pane-price-group" aria-label="Price aggregation" title="Price aggregation: native presentation buckets. Auto-fit resolves on initial view and Recenter price; native depth is unchanged." value={p.priceStep} onChange={event => { pendingPriceReset.current = view; const priceStep = event.target.value; update({ priceStep, priceOffset: 0 }); setRecenter(value => value + 1); }}><option value="">{view ? `Auto ${view.price_step}` : 'Auto group'}</option>{p.priceStep && !stepOptions.includes(p.priceStep) && <option value={p.priceStep}>{p.priceStep} · saved / validate</option>}{stepOptions.map(step => <option key={step}>{step}</option>)}</select>
      <span className="chart-pane-follow" title={`${p.paused ? 'Only this view is frozen; source capture and replay continue.' : p.follow ? 'Following observed source time' : 'Pinned source-time window'}${timeLinked ? ' Chart time ranges linked; price scales and freezes remain independent.' : ''}`}>{p.paused ? 'Frozen' : p.follow ? 'Follow' : 'Pinned'}{timeLinked ? ' · Time linked' : ''}</span>
      {mode === 'heatmap' ? <label className="chart-pane-overlay-toggle"><input type="checkbox" checked={observedPriceOverlay} onChange={event => setObservedPriceOverlay(event.target.checked)} />Observed price overlay</label> : null}
      <div className="chart-pane-actions">
        <button aria-label="Exact measurement" aria-expanded={inspectorOpen} aria-controls={`${id}-inspector`} onClick={() => { setLandscapeInspection(null); setInspectorOpen(true); setSettingsOpen(false); setExactRequest(value => value + 1); }}>Exact measurement</button>
        <button ref={landscapeTrigger} data-testid="liquidity-landscape-open" disabled={!!landscapeReason} title={landscapeReason ?? 'Explore only the presented native liquidity grid; chart settings and freeze stay unchanged'} aria-haspopup="dialog" aria-expanded={landscapeOpen} onClick={() => setLandscapeOpen(true)}>Liquidity landscape</button>
        <button className="chart-pane-mode" aria-label={`Link ${title} cursor`} aria-pressed={linked} onClick={onLinked} title="Link exact source time and price with other panes">Cursor</button>
        <button data-testid="view-freeze" aria-pressed={p.paused} onClick={() => update({ paused: !p.paused })}>{p.paused ? 'Resume' : 'Freeze'}</button>
        <button aria-label={`${maximized ? 'Restore' : 'Maximize'} ${title}`} onClick={onMaximize}>{maximized ? 'Restore' : 'Max'}</button>
        <button className="chart-pane-disclosure" ref={settingsTrigger} aria-label={`${title} settings`} aria-expanded={settingsOpen || inspectorOpen} aria-controls={inspectorOpen ? `${id}-inspector` : `${id}-settings`} onClick={() => { if (inspectorOpen) closeContext(); else setSettingsOpen(value => !value); }}>More</button>
      </div>
    </header>
    {settingsOpen && <div id={`${id}-settings`} className="chart-pane-settings" role="region" aria-label={`${title} settings`}>
      <div className="chart-pane-context-actions">
        <button aria-label={`${title} Inspector`} aria-controls={`${id}-inspector`} onClick={() => { setLandscapeInspection(null); setInspectorOpen(true); setSettingsOpen(false); }}>Inspector</button>
        <button data-testid="view-recenter" title="R · Price only; time and freeze unchanged" onClick={() => { centerPrice(); closeContext(); }}>Recenter price</button>
        <button title="F · Preserve displayed time width and freeze" disabled={!displayed} onClick={() => { followLatest(); closeContext(); }}>Follow latest</button>
        <button title={`Shift+F · Fit ${mode === 'heatmap' || mode === 'ofi' ? 'retained native samples' : 'returned native flow aggregates'}, preserving price and freeze`} disabled={!fitRange} onClick={() => { fitTime(); closeContext(); }}>Fit time</button>
        <button aria-label={`Close ${title} settings`} onClick={closeContext}>Close</button>
      </div>
      <label>Time zone<select aria-label="Chart time zone" value={p.timeZone} onChange={event => update({ timeZone: event.target.value === 'local' ? 'local' : 'UTC' })}><option value="UTC">UTC</option><option value="local">{chartTimeZoneLabel('local')}</option></select></label>
      <label>Range<select aria-label="Chart range" value={rangeChoice} onChange={event => {
        if (event.target.value === 'auto') onTimeChange({ kind: 'follow', span_ns: null, rangeSeconds: 180 });
        else { const seconds = Number(event.target.value); onTimeChange({ kind: 'follow', span_ns: (BigInt(seconds) * 1_000_000_000n).toString(), rangeSeconds: seconds }); }
      }}><option value="auto">Auto retained</option>{rangeChoice === 'pinned' && <option value="pinned" disabled>Pinned window</option>}{rangeChoice === 'custom' && <option value="custom" disabled>Custom · {Number(explicitSpan) / 1e9}s</option>}{[6, 30, 60, 180, 300, 600].map(value => <option key={value} value={value}>{value}s</option>)}</select></label>
      <label><input type="checkbox" checked={p.follow} disabled={!displayed} onChange={event => { if (event.target.checked) followLatest(); else if (displayed) changeRange({ start_ns: displayed.view.start_ns, end_ns: displayed.view.end_ns }); }} />Follow time</label>
      <label><input type="checkbox" aria-label="Link chart time ranges" checked={timeLinked} onChange={() => onTimeLinked(timeLinked ? null : currentTimeIntent())} />Link chart time ranges</label>
      {mode !== 'profile' ? <label title="Fixed base quantity at full intensity. Incoming data never rescales historical colors.">Fixed contrast<input aria-label="Fixed contrast" aria-valuetext={`Saturates at ${p.contrast} ${view?.quantity_unit ?? 'base units'}`} type="range" min="-12" max="12" step="0.1" value={Math.log10(p.contrast)} onChange={event => update({ contrast: 10 ** Number(event.target.value) })} /></label> : <p>Profile has its own held Fit quantity / manual ceiling above the plot. Saved resting contrast is unchanged.</p>}
      <label><input type="checkbox" checked={p.showTrades} onChange={event => update({ showTrades: event.target.checked })} />Trades</label>
      <label><input type="checkbox" checked={p.showQuotes} onChange={event => update({ showQuotes: event.target.checked })} />Quotes</label>
      {mode === 'footprint' ? <label title="Show every native price row. Compact representation is explicit when exact numbers do not fit; Inspector retains exact values."><input type="checkbox" checked={p.footprintOverview} onChange={event => update({ footprintOverview: event.target.checked })} />Full native-grid overview</label> : null}
    </div>}
    </div>
    <MarketCharts view={view} receivedAtMs={views.chart.receivedAtMs ?? null} onPaint={telemetry.onPaint} onPresented={onPresented} onSized={setPlotSized}
      interactionActive={interactionActive} interactionScope={identity}
      loading={views.chart.loading} error={error} staleReason={staleReason} mode={mode} contrast={p.contrast} showTrades={p.showTrades} showQuotes={p.showQuotes} timeZone={p.timeZone}
      observedPriceOverlay={observedPriceOverlay} observedPriceAdmissionReason={observedPriceAdmission(view, frame, instrument)}
      footprintOverview={p.footprintOverview} priceResetToken={`${identity}:${cropReset}`} quoteUnit={instrument?.instrument_id === view?.instrument_id ? instrument?.quote.ticker : undefined}
      crosshair={effectiveCursor} onCrosshair={moveCursor} onRangeChange={changeRange} onPricePan={panPrice}
      landscapeExpectedView={landscapeInspection?.view ?? null}
      freshness={<ChartFreshness frame={frame} view={displayed?.view ?? null} receivedAtMs={displayed?.receivedAtMs ?? null} rowViewport={displayed?.rowViewport} connected={connected} frozen={p.paused} mode={displayed?.mode} />}
      inspectorOpen={inspectorOpen} inspectorId={`${id}-inspector`} onInspectorClose={closeContext} exactRequest={exactRequest}
      currentAdmission={frame ? `Current session ${frame.session_id} · generation ${frame.generation}${frame.replay ? ` · admission D${frame.replay.cursor.delivery_index} / event ${frame.replay.cursor.event_index}` : ' · live admission'}; not the historical sample reference` : 'Current session admission unavailable'}
      diagnostics={<details className="chart-pane-diagnostics"><summary>Paint & cursor diagnostics</summary>
      <div className="chart-timing" data-testid="chart-telemetry" data-view-id={telemetry.measurement?.view_id}>Chart draw {milliseconds(telemetry.measurement?.draw_ms)} · Chart receive→paint {milliseconds(telemetry.measurement?.receive_ms)} · Chart publish→ACK {telemetry.measurement?.upper_bound_ms == null ? 'unavailable' : `≤ ${telemetry.measurement.upper_bound_ms} ms`}</div>
      <p>CPU draw and two visible animation-frame paint opportunities; ACK is a conservative round-trip upper bound, not GPU completion or one-way latency.</p>
      <p>Last measured view: {telemetry.measurement?.view_id ?? 'unavailable'}</p>
      {views.chart.error && <p>Exact chart diagnostics: {views.chart.error}</p>}
      {telemetry.measurement?.error && <p>Exact display receipt diagnostics: {telemetry.measurement.error}</p>}
      <div className="linked-readout">{inspectionCursor ? 'Landscape · pane-local' : linked ? 'Linked' : 'Local'} cursor · source monotonic ns {effectiveCursor?.time_ns ?? '—'} · exact price {effectiveCursor?.price ?? '—'}</div>
      <p>{view ? `${view.rows} price rows × ${view.price_step} · ${view.sampling}` : 'No native chart received.'} · Focused chart: Space freeze · R recenter price · F follow latest · Shift+F fit time · 1–6 primary mode · arrows / ± navigate. Time linking never changes price scales or freezes; Cursor links independently.</p>
      <p>Fit time uses retained native sample bounds for liquidity / OFI and returned paintable aggregates for flow, capped to the native 30-minute query limit. Receive-clock label coverage is not retained market history. Follow latest preserves the painted window width; explicit range presets replace it.</p>
      </details>} />
    {landscapeOpen && active && queryEnabled && mode === 'heatmap' && !landscapeReason && displayed && frame ? <LiquidityLandscape
      view={displayed.view} scope={identity} viewport={displayed.rowViewport} contrast={p.contrast} frozen={p.paused}
      sourceLabel={frame.source.label} synthetic={frame.source.synthetic} onClose={closeLandscape} onInspect={inspectLandscape} /> : null}
    {telemetry.measurement?.error && <p className="m4-chart-error" role="alert">Chart display receipt unavailable: {traderReason(telemetry.measurement.error)}</p>}
  </section>;
}
