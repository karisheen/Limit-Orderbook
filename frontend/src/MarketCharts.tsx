import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { VisualGrid } from './api';
import { chartTimeZoneLabel, formatChartDateContext, formatChartTime, projectReceiveTime } from './chart-time';
import type { ChartTimeZone } from './chart-time';
import { timestamp } from './format';
import { CHART_LIMITS, chartRowViewport, columnAt, footprintCenterRow, observedBucketClose, observedPriceUnavailable, plotArea, plotTradeInWindow, priceCellIndex, priceRowProjector, profileQuantityScale, rowAt, saturation, shiftedRange, timeAt, tradeRadius, zoomedRange } from './market-charts-model';
import type { ChartCursor, ChartMode, ChartRange, ChartRowViewport, ProfileQuantityScale } from './market-charts-model';
export type { ChartCursor } from './market-charts-model';
import { MarketRenderer } from './market-charts-renderer';
import type { RenderReport } from './market-charts-renderer';
import { ResizeHandle } from './integration/NativeWidgets';
import { ChartInspector } from './ChartInspector';
import { liquidityInspectionMatches, liquidityPriceBin } from './LiquidityLandscape';
import { traderReason } from './terminal-incident';
import './market-charts.css';

export interface MarketChartsProps {
  /** A query may start once this plot actually has drawing space. Not evidence or an ACK. */
  onSized: (sized: boolean) => void;
  view: VisualGrid | null;
  loading: boolean;
  /** Human-facing fatal admission reason; raw causes belong in diagnostics. */
  error: string | null;
  /** Human-facing refresh failure; the same admitted view remains diagnostic evidence. */
  staleReason?: string | null;
  mode: ChartMode;
  contrast: number;
  showTrades: boolean;
  showQuotes: boolean;
  timeZone: ChartTimeZone;
  footprintOverview?: boolean;
  observedPriceOverlay?: boolean;
  observedPriceAdmissionReason?: string | null;
  interactionActive?: boolean;
  interactionScope?: string;
  priceResetToken?: string;
  quoteUnit?: string;
  crosshair: ChartCursor | null;
  /** Exact landscape snapshot selected by this pane; never compare public IDs. */
  landscapeExpectedView?: VisualGrid | null;
  onCrosshair: (value: ChartCursor | null) => void;
  onRangeChange: (range: ChartRange) => void;
  onPricePan: (rows: number) => void;
  receivedAtMs: number | null;
  onPaint?: (value: { view_id: string; receive_to_paint_ms: number; draw_ms: number }) => void;
  /** Reports the mode and crop owned by the acknowledged draw; null means a real canvas clear. */
  onPresented?: (view: VisualGrid | null, receivedAtMs: number | null, rowViewport: ChartRowViewport | null, mode: ChartMode | null) => void;
  freshness?: ReactNode;
  inspectorOpen?: boolean;
  inspectorId?: string;
  onInspectorClose?: () => void;
  diagnostics?: ReactNode;
  exactRequest?: number;
  currentAdmission?: string;
}

const MODE_LABEL: Record<ChartMode, string> = {
  heatmap: 'Resting liquidity', candles: 'Executed-trade candles', footprint: 'Executed-volume footprint',
  profile: 'Visible-window executed profile', cvd: 'Native rolling CVD', ofi: 'Native event OFI (not OBI)',
};
const EMPTY_ROW_VIEWPORT: ChartRowViewport = { first: 0, count: 1 };

type DrawnChart = { view: VisualGrid; mode: ChartMode; rowViewport: ChartRowViewport; timeZone: ChartTimeZone; identity: string; quoteUnit?: string; observedPriceOverlay: boolean; observedPriceAdmissionReason: string | null; profileScale: ProfileQuantityScale | null; tradeContrast: number };

/** Keep native disclosure state while unmounting its expensive closed body. */
function InspectorDisclosure({ active, className, summary, children }: {
  active: boolean; className?: string; summary: ReactNode; children: () => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return <details className={className} open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{summary}</summary>{active && open ? children() : null}
  </details>;
}

function ExactJson({ value }: { value: unknown }) {
  const text = useMemo(() => JSON.stringify(value, null, 2), [value]);
  return <pre>{text}</pre>;
}

export function MarketCharts(props: MarketChartsProps): ReactNode {
  const { view: requestedView, loading, error, mode: requestedMode, contrast, showTrades, showQuotes, timeZone: requestedTimeZone, crosshair: linkedCursor, receivedAtMs, onCrosshair, onRangeChange, onPricePan } = props;
  const id = useId();
  const host = useRef<HTMLDivElement>(null);
  const base = useRef<HTMLCanvasElement>(null);
  const overlay = useRef<HTMLCanvasElement>(null);
  const cursor = useRef<HTMLCanvasElement>(null);
  const inspectorClose = useRef<HTMLButtonElement>(null);
  const renderer = useRef<MarketRenderer | null>(null);
  const latest = useRef(props);
  const visible = useRef(true);
  const acknowledged = useRef<string | null>(null);
  const [size, setSize] = useState({ width: 1, height: 1, dpr: window.devicePixelRatio });
  const [visibilityRevision, setVisibilityRevision] = useState(0);
  const [themeRevision, setThemeRevision] = useState(0);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [report, setReport] = useState<RenderReport | null>(null);
  const [paintMs, setPaintMs] = useState<number | null>(null);
  const [paintedViewId, setPaintedViewId] = useState<string | null>(null);
  const drawnRef = useRef<DrawnChart | null>(null);
  const [drawnChart, setDrawnChart] = useState<DrawnChart | null>(null);
  const [exactOpen, setExactOpen] = useState(false);
  const [inspectorWidth, setInspectorWidth] = useState<number | null>(null);
  const [selection, setSelection] = useState<{ identity: string; value: ChartCursor } | null>(null);
  const inspectorMaximum = props.inspectorOpen ? Math.max(80, Math.min(640, Math.floor((host.current?.parentElement?.clientWidth ?? 1334) * 0.48))) : 640;
  const inspectorMinimum = Math.min(96, inspectorMaximum);
  const initialInspectorWidth = inspectorMaximum < 360 ? Math.round((inspectorMinimum + inspectorMaximum) / 2) : 360;
  const detailWidth = Math.max(inspectorMinimum, Math.min(inspectorWidth ?? initialInspectorWidth, inspectorMaximum));
  const [metricOpen, setMetricOpen] = useState(false);
  const [sampleOpen, setSampleOpen] = useState(false);
  const [tradeScale, setTradeScale] = useState<{ identity: string; value: number } | null>(null);
  const [printSelection, setPrintSelection] = useState<{ view: VisualGrid; id: string } | null>(null);
  const identity = requestedView ? JSON.stringify([props.interactionScope, requestedView.instrument_id, requestedView.generation, requestedView.clock_id, requestedView.time_axis.source_identity, requestedView.time_axis.scope_id]) : '';
  const tradeContrast = tradeScale?.identity === identity ? tradeScale.value : 1;
  const [heldProfileScale, setHeldProfileScale] = useState<ProfileQuantityScale | null>(null);
  const profileScale = requestedMode === 'profile' && requestedView && !error
    ? profileQuantityScale(heldProfileScale, requestedView, props.interactionScope ?? '') : null;
  // Resolve before the first draw, rather than briefly painting with resting contrast.
  if (profileScale && profileScale !== heldProfileScale) setHeldProfileScale(profileScale);
  const presented = drawnChart?.identity === identity && !error ? drawnChart : null;
  const landscapeMatches = liquidityInspectionMatches(presented?.view ?? null, props.landscapeExpectedView) && (!props.landscapeExpectedView || presented?.mode === 'heatmap' && linkedCursor !== null);
  const crosshair = landscapeMatches ? props.landscapeExpectedView ? linkedCursor : linkedCursor ?? (selection?.identity === identity ? selection.value : null) : null;
  const scopedCursor = useRef<{ identity: string; value: ChartCursor | null; expected: VisualGrid | null | undefined }>({ identity, value: crosshair, expected: props.landscapeExpectedView });
  useLayoutEffect(() => { scopedCursor.current = { identity, value: crosshair, expected: props.landscapeExpectedView }; }, [identity, crosshair, props.landscapeExpectedView]);
  const selectCursor = useCallback((value: ChartCursor) => {
    if (!liquidityInspectionMatches(drawnRef.current?.view ?? null, latest.current.landscapeExpectedView)) return;
    setSelection({ identity, value }); onCrosshair(value);
  }, [identity, onCrosshair]);
  const view = presented?.view ?? null;
  const mode = presented?.mode ?? requestedMode;
  const timeZone = presented?.timeZone ?? requestedTimeZone;
  const [heldCenter, setHeldCenter] = useState<{ identity: string; origin: string; row: number; occupied: boolean } | null>(null);
  const centerIdentity = requestedView ? JSON.stringify([requestedView.instrument_id, requestedView.generation, requestedView.clock_id, requestedView.time_axis.source_identity, requestedView.time_axis.scope_id, requestedView.price_step, props.priceResetToken]) : '';
  const occupiedCenter = useMemo(() => requestedMode === 'footprint' && requestedView ? footprintCenterRow(requestedView) : null, [requestedMode, requestedView]);
  const activeCenter = heldCenter?.identity === centerIdentity ? heldCenter : null;
  useEffect(() => {
    if (!requestedView || requestedMode !== 'footprint' || activeCenter?.occupied) return;
    if (!activeCenter || occupiedCenter !== null) {
      setHeldCenter({ identity: centerIdentity, origin: requestedView.price_min, row: occupiedCenter ?? (requestedView.rows - 1) / 2, occupied: occupiedCenter !== null });
    }
  }, [requestedView, requestedMode, activeCenter, centerIdentity, occupiedCenter]);
  const centerRow = requestedView && activeCenter ? priceRowProjector(requestedView.price_min, requestedView.price_step)(activeCenter.origin) + activeCenter.row : occupiedCenter;
  const requestedRowViewport = useMemo(() => requestedView ? chartRowViewport(requestedView, requestedMode, plotArea(size.width, size.height).height, centerRow, props.footprintOverview ?? false) : EMPTY_ROW_VIEWPORT, [requestedView, requestedMode, size, centerRow, props.footprintOverview]);
  const rowViewport = presented?.rowViewport ?? EMPTY_ROW_VIEWPORT;
  const panPrice = useCallback((rows: number) => {
    if (requestedMode === 'cvd' || requestedMode === 'ofi') return;
    if (!requestedView || requestedMode !== 'footprint') { onPricePan(rows); return; }
    const delta = Math.round(rows);
    const visibleCenter = requestedRowViewport.first + (requestedRowViewport.count - 1) / 2;
    const target = visibleCenter + delta;
    setHeldCenter({ identity: centerIdentity, origin: requestedView.price_min, row: target, occupied: true });
    const nextFirst = requestedRowViewport.first + delta;
    const overflow = nextFirst < 0 ? nextFirst : Math.max(0, nextFirst + requestedRowViewport.count - requestedView.rows);
    if (overflow !== 0) onPricePan(overflow);
  }, [requestedView, requestedMode, onPricePan, requestedRowViewport, centerIdentity]);
  const pan = useRef(panPrice);
  pan.current = panPrice;
  useLayoutEffect(() => { latest.current = props; });
  useEffect(() => {
    if (props.inspectorOpen) inspectorClose.current?.focus();
  }, [props.inspectorOpen]);
  useEffect(() => {
    if (props.exactRequest) setExactOpen(true);
  }, [props.exactRequest]);
  useEffect(() => {
    const clearSelection = () => setSelection(null);
    window.addEventListener('terminal-clear-cursor', clearSelection);
    return () => window.removeEventListener('terminal-clear-cursor', clearSelection);
  }, []);
  const clearPresentation = useCallback(() => {
    setReport(null); setPaintMs(null); setPaintedViewId(null);
    drawnRef.current = null; setDrawnChart(null);
    acknowledged.current = null;
    latest.current.onPresented?.(null, null, null, null);
  }, []);
  useLayoutEffect(() => {
    renderer.current?.clear();
    clearPresentation();
  }, [identity, error, clearPresentation]);

  useEffect(() => {
    const element = host.current;
    if (!element || !base.current || !overlay.current || !cursor.current) return;
    try { renderer.current = new MarketRenderer(base.current, overlay.current, cursor.current); }
    catch (cause) { setRenderError(cause instanceof Error ? cause.message : String(cause)); }
    const resize = () => {
      const bounds = element.getBoundingClientRect();
      const dpr = window.devicePixelRatio;
      latest.current.onSized(bounds.width > 1 && bounds.height > 1);
      setSize(previous => previous.width === bounds.width && previous.height === bounds.height && previous.dpr === dpr ? previous : { width: bounds.width, height: bounds.height, dpr });
    };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    resize();
    let resolution: MediaQueryList;
    const resolutionChange = () => {
      resolution?.removeEventListener('change', resolutionChange);
      resize();
      resolution = matchMedia(`(resolution: ${window.devicePixelRatio}dppx)`);
      resolution.addEventListener('change', resolutionChange);
    };
    resolutionChange();
    const intersection = new IntersectionObserver(entries => {
      const next = entries.at(-1)?.isIntersecting ?? false;
      if (visible.current !== next) { visible.current = next; setVisibilityRevision(value => value + 1); }
    });
    intersection.observe(element);
    const visibility = () => setVisibilityRevision(value => value + 1);
    document.addEventListener('visibilitychange', visibility);
    window.addEventListener('resize', resize);
    const themeObserver = new MutationObserver(() => {
      if (renderer.current?.updateTheme()) setThemeRevision(value => value + 1);
    });
    themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['style', 'data-theme'] });
    return () => {
      observer.disconnect(); intersection.disconnect();
      themeObserver.disconnect();
      resolution.removeEventListener('change', resolutionChange);
      document.removeEventListener('visibilitychange', visibility);
      window.removeEventListener('resize', resize);
      renderer.current?.dispose(); renderer.current = null;
      clearPresentation();
      performance.clearMarks(`lob:chart-start:${id}`);
      performance.clearMarks(`lob:chart-end:${id}`);
      performance.clearMeasures('lob:chart-draw');
    };
  }, [id, clearPresentation]);

  // Commit new data to the canvas before the browser paints this React
  // update. Retained-view edits still coalesce; the two visible callbacks
  // below begin only after a successful draw and are cancelled on cutover.
  useLayoutEffect(() => {
    let cancelled = false;
    let drawFrame = 0;
    let paintFrame = 0;
    let acknowledgeFrame = 0;
    if (!requestedView || error) { renderer.current?.clear(); clearPresentation(); return; }
    const visibleHost = () => !cancelled && document.visibilityState === 'visible' && visible.current
      && host.current !== null && !host.current.closest('[hidden]');
    const instance = renderer.current;
    if (!instance || !visibleHost() || size.width <= 1 || size.height <= 1) return;
    const draw = () => {
      if (!visibleHost()) return;
      try {
        if (instance.resize(size.width, size.height, size.dpr)) clearPresentation();
        performance.clearMarks(`lob:chart-start:${id}`);
        performance.clearMarks(`lob:chart-end:${id}`);
        performance.mark(`lob:chart-start:${id}`);
        const drawn = instance.render(requestedView, { mode: requestedMode, contrast, tradeContrast, profileQuantityCeiling: profileScale?.kind === 'awaiting' ? undefined : profileScale?.ceiling, showTrades, showQuotes, timeZone: requestedTimeZone, rowViewport: requestedRowViewport, quoteUnit: props.quoteUnit, observedPriceOverlay: props.observedPriceOverlay, observedPriceAdmissionReason: props.observedPriceAdmissionReason });
        instance.drawCursor(requestedView, scopedCursor.current.identity === identity && liquidityInspectionMatches(requestedView, scopedCursor.current.expected) && (!scopedCursor.current.expected || requestedMode === 'heatmap') ? scopedCursor.current.value : null, requestedMode, requestedRowViewport);
        const tuple = { view: requestedView, mode: requestedMode, rowViewport: requestedRowViewport, timeZone: requestedTimeZone, identity, quoteUnit: props.quoteUnit, observedPriceOverlay: props.observedPriceOverlay ?? false, observedPriceAdmissionReason: props.observedPriceAdmissionReason === undefined ? 'Exact session-pinned instrument metadata unavailable' : props.observedPriceAdmissionReason, profileScale, tradeContrast };
        // A new draw can be superseded or withheld before its paint receipt.
        // Never label it with the previous view's elapsed time.
        if (drawnRef.current?.view.view_id !== requestedView.view_id) setPaintMs(null);
        drawnRef.current = tuple;
        setDrawnChart(tuple);
        performance.mark(`lob:chart-end:${id}`);
        performance.clearMeasures('lob:chart-draw');
        performance.measure('lob:chart-draw', `lob:chart-start:${id}`, `lob:chart-end:${id}`);
        setReport(drawn); setRenderError(null);
        // Two visible animation-frame opportunities, not a GPU completion claim.
        paintFrame = requestAnimationFrame(() => {
          if (drawnRef.current !== tuple || !visibleHost()) return;
          acknowledgeFrame = requestAnimationFrame(() => {
            if (drawnRef.current !== tuple || !visibleHost()) return;
            setPaintedViewId(requestedView.view_id);
            latest.current.onPresented?.(requestedView, receivedAtMs, requestedRowViewport, requestedMode);
            if (latest.current.staleReason || receivedAtMs == null || acknowledged.current === requestedView.view_id) return;
            const elapsed = performance.now() - receivedAtMs;
            if (!Number.isFinite(elapsed) || elapsed < 0 || elapsed > 60_000) return;
            acknowledged.current = requestedView.view_id;
            setPaintMs(elapsed);
            latest.current.onPaint?.({ view_id: requestedView.view_id, receive_to_paint_ms: elapsed, draw_ms: drawn.duration });
          });
        });
      } catch (cause) {
        instance.clear(); clearPresentation();
        setRenderError(cause instanceof Error ? cause.message : String(cause));
      }
    };
    // Coalesce retained-view presentation changes; draw new native data immediately.
    if (drawnRef.current?.view === requestedView) drawFrame = requestAnimationFrame(draw);
    else draw();
    return () => { cancelled = true; cancelAnimationFrame(drawFrame); cancelAnimationFrame(paintFrame); cancelAnimationFrame(acknowledgeFrame); };
  }, [requestedView, requestedMode, contrast, tradeContrast, profileScale, showTrades, showQuotes, requestedTimeZone, requestedRowViewport, props.quoteUnit, props.observedPriceOverlay, props.observedPriceAdmissionReason, size, visibilityRevision, themeRevision, receivedAtMs, id, identity, error, clearPresentation]);

  useEffect(() => {
    if (document.visibilityState !== 'visible' || !visible.current || !presented || drawnRef.current !== presented || host.current?.closest('[hidden]')) return;
    try { renderer.current?.drawCursor(presented.view, crosshair, presented.mode, presented.rowViewport); }
    catch (cause) {
      renderer.current?.clear(); clearPresentation();
      setRenderError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [presented, crosshair, visibilityRevision, clearPresentation]);

  useLayoutEffect(() => {
    const element = host.current;
    if (!element) return;
    let cursorFrame = 0;
    let wheelFrame = 0;
    let pending: ChartCursor | null = null;
    let wheelDelta = 0;
    let wheelAnchor = 0.5;
    let drag: { x: number; y: number; pointer: number; range: ChartRange; rows: number; width: number; height: number } | null = null;
    let selectedPointer: number | null = null;
    const pointerMove = (event: PointerEvent) => {
      const current = drawnRef.current;
      if (!current || document.visibilityState !== 'visible' || !visible.current || drag && drag.pointer !== event.pointerId || !event.isPrimary) return;
      const bounds = element.getBoundingClientRect();
      const area = plotArea(bounds.width, bounds.height);
      const px = event.clientX - bounds.left - area.x;
      const py = event.clientY - bounds.top - area.y;
      if (px < 0 || px > area.width || py < 0 || py > area.height) pending = null;
      else pending = {
        time_ns: current.mode === 'profile' ? latest.current.crosshair?.time_ns ?? current.view.columns.at(-1)?.time_ns ?? current.view.start_ns : timeAt(Math.min(0.999999, px / area.width), current.view.start_ns, current.view.end_ns),
        price: current.mode === 'cvd' || current.mode === 'ofi' ? null : current.view.prices[current.rowViewport.first + rowAt(py / area.height, current.rowViewport.count)] ?? null,
      };
      if (!cursorFrame) cursorFrame = requestAnimationFrame(() => { cursorFrame = 0; latest.current.onCrosshair(pending); });
    };
    const pointerDown = (event: PointerEvent) => {
      const current = drawnRef.current;
      if (event.button !== 0 || !event.isPrimary || drag || latest.current.interactionActive === false || !visible.current || document.visibilityState !== 'visible') return;
      element.focus({ preventScroll: true });
      if (!current) return;
      const bounds = element.getBoundingClientRect();
      const area = plotArea(bounds.width, bounds.height);
      const px = event.clientX - bounds.left - area.x, py = event.clientY - bounds.top - area.y;
      if (px < 0 || px >= area.width || py < 0 || py >= area.height) return;
      const value: ChartCursor = {
        time_ns: current.mode === 'profile' ? latest.current.crosshair?.time_ns ?? current.view.columns.at(-1)?.time_ns ?? current.view.start_ns : timeAt(px / area.width, current.view.start_ns, current.view.end_ns),
        price: current.mode === 'cvd' || current.mode === 'ofi' ? null : current.view.prices[current.rowViewport.first + rowAt(py / area.height, current.rowViewport.count)] ?? null,
      };
      // A direct touch has no prior hover. Publish the hit so a linked pin cannot
      // mask the local selection; cancel any older queued hover publication.
      cancelAnimationFrame(cursorFrame); cursorFrame = 0; pending = null;
      setSelection({ identity: current.identity, value });
      selectedPointer = event.pointerId;
      latest.current.onCrosshair(value);
      drag = { x: event.clientX, y: event.clientY, pointer: event.pointerId, range: { start_ns: current.view.start_ns, end_ns: current.view.end_ns }, rows: current.rowViewport.count, width: area.width, height: area.height };
      element.setPointerCapture(event.pointerId);
      element.dataset.dragging = 'true';
    };
    const pointerUp = (event: PointerEvent) => {
      if (!drag || drag.pointer !== event.pointerId) return;
      const dx = event.clientX - drag.x;
      const dy = event.clientY - drag.y;
      if (Math.abs(dx) > 4) latest.current.onRangeChange(shiftedRange(drag.range, -dx / drag.width));
      if (Math.abs(dy) > 4 && latest.current.mode !== 'cvd' && latest.current.mode !== 'ofi') pan.current(Math.round(dy / drag.height * drag.rows));
      drag = null; delete element.dataset.dragging;
      if (element.hasPointerCapture(event.pointerId)) element.releasePointerCapture(event.pointerId);
    };
    const pointerCancel = (event?: PointerEvent) => {
      if (!drag || event && drag.pointer !== event.pointerId) return;
      const pointer = drag.pointer;
      drag = null; delete element.dataset.dragging;
      selectedPointer = null;
      if (element.hasPointerCapture(pointer)) element.releasePointerCapture(pointer);
      cancelAnimationFrame(cursorFrame); cursorFrame = 0;
      latest.current.onCrosshair(null);
    };
    const pointerLeave = (event: PointerEvent) => {
      if (event.relatedTarget instanceof Node && element.contains(event.relatedTarget)) return;
      // Touch/pen lift is not a hover exit: retain its explicit hit until another
      // selection. Cancellation still clears the transient cursor without panning.
      if (event.pointerType !== 'mouse' && selectedPointer === event.pointerId) return;
      // Clear before React's delegated pointer-enter publishes another pane's
      // cursor. Native pointerleave fires after that publication and erases it.
      if (!drag) { cancelAnimationFrame(cursorFrame); cursorFrame = 0; latest.current.onCrosshair(null); }
    };
    const wheel = (event: WheelEvent) => {
      const current = latest.current;
      if (!current.view || current.interactionActive === false || !visible.current || document.visibilityState !== 'visible' || event.ctrlKey || event.metaKey || event.altKey
        || !Number.isFinite(event.deltaY) || !Number.isFinite(event.deltaX) || event.deltaY === 0 || Math.abs(event.deltaX) > Math.abs(event.deltaY)
        || ![0, 1, 2].includes(event.deltaMode) || event.shiftKey && (current.mode === 'cvd' || current.mode === 'ofi')) return;
      const bounds = element.getBoundingClientRect();
      const area = plotArea(bounds.width, bounds.height);
      const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? area.height : 1);
      event.preventDefault();
      if (event.shiftKey) { pan.current(delta > 0 ? -4 : 4); return; }
      wheelAnchor = (event.clientX - bounds.left - area.x) / area.width;
      wheelDelta += delta;
      if (!wheelFrame) wheelFrame = requestAnimationFrame(() => {
        wheelFrame = 0;
        const now = latest.current;
        if (now.view && now.interactionActive !== false && visible.current && document.visibilityState === 'visible' && wheelDelta !== 0) now.onRangeChange(zoomedRange(now.view, wheelAnchor, Math.exp(Math.max(-1, Math.min(1, wheelDelta * 0.002))), now.view.bucket_ns));
        wheelDelta = 0;
      });
    };
    const keyboard = (event: KeyboardEvent) => {
      const current = latest.current;
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || event.target instanceof Element && event.target.closest('form,button,input,select,textarea,summary,[contenteditable]:not([contenteditable="false"]),[role="menu"],[role="menuitem"],[role="textbox"],[role="combobox"],[role="listbox"]')) return;
      if (!current.view || current.interactionActive === false) return;
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault(); current.onRangeChange(shiftedRange(current.view, event.key === 'ArrowLeft' ? -0.2 : 0.2));
      } else if ((event.key === 'ArrowUp' || event.key === 'ArrowDown') && current.mode !== 'cvd' && current.mode !== 'ofi') {
        event.preventDefault(); pan.current(event.key === 'ArrowUp' ? 4 : -4);
      } else if (event.key === '+' || event.key === '=' || event.key === '-') {
        event.preventDefault(); current.onRangeChange(zoomedRange(current.view, 0.5, event.key === '-' ? 1.25 : 0.8, current.view.bucket_ns));
      }
    };
    element.addEventListener('pointermove', pointerMove);
    element.addEventListener('pointerdown', pointerDown);
    element.addEventListener('pointerup', pointerUp);
    element.addEventListener('pointercancel', pointerCancel);
    element.addEventListener('lostpointercapture', pointerCancel);
    element.addEventListener('pointerout', pointerLeave);
    element.addEventListener('wheel', wheel, { passive: false });
    element.addEventListener('keydown', keyboard);
    return () => {
      cancelAnimationFrame(cursorFrame); cancelAnimationFrame(wheelFrame);
      pointerCancel();
      element.removeEventListener('pointermove', pointerMove); element.removeEventListener('pointerdown', pointerDown);
      element.removeEventListener('pointerup', pointerUp); element.removeEventListener('pointercancel', pointerCancel);
      element.removeEventListener('lostpointercapture', pointerCancel); element.removeEventListener('pointerout', pointerLeave);
      element.removeEventListener('wheel', wheel); element.removeEventListener('keydown', keyboard);
    };
  }, [props.interactionScope, identity, requestedMode]);

  const visibleColumns = useMemo(() => view?.columns.slice(-CHART_LIMITS.columns).filter(item => BigInt(item.time_ns) < BigInt(view.end_ns) && BigInt(item.end_ns) > BigInt(view.start_ns)) ?? [], [view]);
  const cursorOnscreen = !!view && (!crosshair || BigInt(crosshair.time_ns) >= BigInt(view.start_ns) && BigInt(crosshair.time_ns) < BigInt(view.end_ns));
  const candidate = landscapeMatches && view && cursorOnscreen ? crosshair ? columnAt(view, crosshair.time_ns) : visibleColumns.at(-1) : undefined;
  const column = candidate && visibleColumns.includes(candidate) ? candidate : undefined;
  const observedPrices = useMemo(() => view && mode === 'heatmap' ? visibleColumns.reduce((count, item) => count + (observedBucketClose(view, item, rowViewport) === null ? 0 : 1), 0) : 0, [view, mode, visibleColumns, rowViewport]);
  const overlayUnavailable = presented?.observedPriceAdmissionReason ?? (view ? observedPriceUnavailable(view) : 'No successfully drawn native view')
    ?? (observedPrices === 0 ? 'No eligible observed bucket closes within the admitted time and visible price bounds' : null);
  const overlayStatus = !props.observedPriceOverlay ? 'Off · native bucket closes only' : !presented?.observedPriceOverlay ? 'Unavailable · awaiting native overlay draw' : overlayUnavailable ? `Unavailable · ${overlayUnavailable}` : `Compatible · ${observedPrices} observed bucket closes · disconnected points`;
  const clockContextTime = view && view.time_axis.available_start_ns !== null && BigInt(view.time_axis.available_start_ns) > BigInt(view.start_ns)
    ? view.time_axis.available_start_ns : view?.start_ns;
  const clockContext = view && clockContextTime !== undefined && BigInt(clockContextTime) <= BigInt(view.end_ns)
    ? formatChartDateContext(view, clockContextTime, timeZone) : `Clock time unavailable · ${chartTimeZoneLabel(timeZone)}`;
  const nativeRow = landscapeMatches && view && mode !== 'cvd' && mode !== 'ofi' ? crosshair?.price ? priceCellIndex(view, crosshair.price) : rowViewport.first + Math.floor(rowViewport.count / 2) : -1;
  const row = nativeRow >= rowViewport.first && nativeRow < rowViewport.first + rowViewport.count ? nativeRow : -1;
  const price = view?.prices[row];
  const priceBin = useMemo(() => view && price !== undefined && mode === 'heatmap' ? liquidityPriceBin(price, view.price_step) : null, [view, price, mode]);
  const cell = column?.cells[row];
  const metric = mode === 'cvd' || mode === 'ofi' ? column?.[mode] : null;
  const exactActive = !!props.inspectorOpen && exactOpen && landscapeMatches;
  const needsSelection = exactActive || crosshair !== null;
  const selectedTrades = useMemo(() => needsSelection && view && column ? view.trades.slice(-CHART_LIMITS.trades).filter(trade => plotTradeInWindow(view, trade) && BigInt(trade.time_ns) >= BigInt(column.time_ns) && BigInt(trade.time_ns) < BigInt(column.end_ns)) : [], [view, column, needsSelection]);
  const inspectedPrint = printSelection?.view === view && landscapeMatches
    ? view?.trades.find(trade => trade.id === printSelection?.id) : undefined;
  const firstRestingSample = mode === 'heatmap' ? visibleColumns.find(item => item.eligible && item.asof) : undefined;
  const footprintIndex = useMemo(() => new Map(mode === 'footprint' ? view?.footprints.slice(-CHART_LIMITS.footprints).map(item => [`${item.time_ns}:${item.price}`, item]) : []), [view, mode]);
  const profileIndex = useMemo(() => new Map(mode === 'profile' ? view?.profile.slice(0, CHART_LIMITS.rows).map(item => [item.price, item]) : []), [view, mode]);
  const priceOptions = useMemo(() => exactActive ? view?.prices.slice(rowViewport.first, rowViewport.first + rowViewport.count).map(value => <option key={value} value={value}>{value}</option>) : null, [exactActive, view, rowViewport.first, rowViewport.count]);
  const timeOptions = useMemo(() => exactActive ? visibleColumns.map(item => <option key={item.id} value={item.time_ns}>{item.time_ns} ns · {item.eligible ? 'eligible' : 'ineligible'}</option>) : null, [exactActive, visibleColumns]);
  const footprint = footprintIndex.get(`${column?.time_ns}:${price}`);
  const profile = price == null ? undefined : profileIndex.get(price);
  const rowStart = Math.max(rowViewport.first, row - 8);
  const reasons = [...new Set([...(view?.reasons ?? []), ...(view?.time_axis.reasons ?? []), ...(column?.reasons ?? []), ...(metric?.eligibility.reasons ?? []), ...(mode === 'candles' || mode === 'heatmap' && presented?.observedPriceOverlay ? column?.candle?.reasons ?? [] : [])])];
  const available = view && (mode === 'profile' ? view.profile.length > 0 : mode === 'footprint' ? view.footprints.length > 0 : mode === 'candles' ? view.columns.some(item => item.candle?.eligible) : mode === 'cvd' || mode === 'ofi' ? view.columns.some(item => item[mode]?.eligibility.eligible && item[mode]?.value != null) : view.columns.some(item => item.eligible));
  const denseFootprint = mode === 'footprint' && report?.compactFootprint;
  const displayCapped = !!view && (view.columns.length > CHART_LIMITS.columns || (report?.omittedTrades ?? 0) > 0 || (report?.omittedCells ?? 0) > 0);
  const windowQuality = !view ? 'Unavailable' : !available ? `${view.complete_window ? '' : 'Partial · '}Ineligible` : view.complete_window ? 'Complete' : 'Partial';
  const qualityDetails = `${view ? `${view.complete_window ? 'Complete window' : 'Partial window'}${view.truncated ? ' · truncated' : ''}${!available ? ' · no eligible evidence for this chart mode' : ''}` : 'Awaiting source evidence'}${displayCapped ? ' · display capped; native collection unchanged' : ''}${reasons.length ? ` · ${reasons.length} quality reasons: ${reasons.join('; ')}` : ''}`;
  const selectedAmounts = mode === 'profile' ? profile : footprint;
  const landscapeNotice = !view || view === props.landscapeExpectedView
    ? 'Landscape selection withheld · awaiting a matching native repaint and pane admission'
    : 'Landscape selection withheld · drawn native snapshot changed';
  const measurement = !landscapeMatches ? landscapeNotice : !view ? 'Measurement unavailable · no drawn native view' : [
    `${MODE_LABEL[mode]} · ${crosshair ? `selected ${crosshair.time_ns} ns` : 'latest bucket / center row'} · bucket ${column?.time_ns ?? 'unavailable / offscreen'} ns`,
    mode === 'cvd' || mode === 'ofi' ? `${metric?.name ?? mode}: ${metric?.eligibility.eligible ? metric.value ?? 'unavailable' : 'ineligible'} ${metric?.unit ?? ''}`
      : `row ${row < 0 ? 'offscreen' : row + 1} · ${priceBin ? `price bin ${priceBin} · exact step ${view.price_step} · lower edge ${price}` : `price ${price ?? 'unavailable'}`} ${presented?.quoteUnit ?? ''}${crosshair?.price ? ` · cursor price ${crosshair.price}` : ''} · ${mode === 'heatmap' ? `bid ${column?.eligible ? cell?.[0] ?? 'unknown' : 'ineligible'} / ask ${column?.eligible ? cell?.[1] ?? 'unknown' : 'ineligible'} ${view.quantity_unit}`
        : mode === 'candles' ? `O ${column?.candle?.open ?? '—'} H ${column?.candle?.high ?? '—'} L ${column?.candle?.low ?? '—'} C ${column?.candle?.close ?? '—'} · ${column?.candle?.eligible ? 'eligible' : 'ineligible'}`
          : `sell ${selectedAmounts?.sell_base ?? 'unavailable'} / buy ${selectedAmounts?.buy_base ?? 'unavailable'} / unknown ${selectedAmounts?.unknown_base ?? 'unavailable'} ${view.quantity_unit}`}`,
    `crop ${rowViewport.first + 1}–${rowViewport.first + rowViewport.count}/${view.rows} · origin ${view.price_min}`,
    `historical sample receive mono ${column?.asof?.receive_mono_ns ?? 'unavailable'} ns`,
  ].join(' · ');
  const compactMeasurement = !landscapeMatches ? landscapeNotice : !view ? 'Measurement unavailable' : [
    formatChartTime(view, crosshair?.time_ns ?? column?.time_ns ?? view.start_ns, timeZone, true),
    mode === 'cvd' || mode === 'ofi' ? `${metric?.name ?? mode}: ${metric?.eligibility.eligible ? metric.value ?? 'unavailable' : 'ineligible'} ${metric?.unit ?? ''}`
      : `${priceBin ? `Exact bin ${priceBin} · step ${view.price_step} · lower edge ${price}${crosshair?.price && crosshair.price !== price ? ` · cursor price ${crosshair.price}` : ''}` : `Exact price ${crosshair?.price ?? price ?? 'unavailable'}`} ${presented?.quoteUnit ?? ''}`,
    mode === 'heatmap' ? `Resting B ${column?.eligible && row >= 0 ? cell?.[0] ?? 'unknown' : 'unavailable'} · A ${column?.eligible && row >= 0 ? cell?.[1] ?? 'unknown' : 'unavailable'} ${view.quantity_unit}`
      : mode === 'candles' ? `O ${column?.candle?.open ?? '—'} H ${column?.candle?.high ?? '—'} L ${column?.candle?.low ?? '—'} C ${column?.candle?.close ?? '—'}`
        : mode === 'footprint' || mode === 'profile' ? `SELL ${selectedAmounts?.sell_base ?? 'unavailable'} · BUY ${selectedAmounts?.buy_base ?? 'unavailable'} · ? ${selectedAmounts?.unknown_base ?? 'unavailable'} ${view.quantity_unit}` : '',
    row < 0 && mode !== 'cvd' && mode !== 'ofi' ? 'Price outside the current viewport; row evidence unavailable' : '',
  ].filter(Boolean).join(' · ');

  return <section className="m4-charts" data-testid="market-charts" aria-label={MODE_LABEL[requestedMode]} data-mode={requestedMode} data-view-id={requestedView?.view_id ?? ''}
    data-observed-price-status={overlayStatus} data-observed-price-points={presented?.observedPriceOverlay && !overlayUnavailable ? observedPrices : 0}
    data-drawn-view-id={view?.view_id ?? ''} data-drawn-mode={presented?.mode ?? ''} data-drawn-row-first={presented?.rowViewport.first} data-drawn-row-count={presented?.rowViewport.count}
    data-profile-quantity-ceiling={presented?.mode === 'profile' && presented.profileScale?.kind !== 'awaiting' ? presented.profileScale?.ceiling : undefined}
    data-profile-quantity-mode={presented?.mode === 'profile' ? presented.profileScale?.kind : undefined}
    data-profile-fit-view-id={presented?.mode === 'profile' ? presented.profileScale?.fittedViewId ?? '' : undefined}
    data-start-ns={view?.start_ns} data-end-ns={view?.end_ns} data-price-min={view?.price_min} data-price-step={view?.price_step}
    data-painted-view-id={paintedViewId ?? ''}
    data-landscape-inspection={props.landscapeExpectedView ? landscapeMatches ? 'matched' : 'withheld' : 'none'}
    data-row-first={rowViewport.first} data-row-count={rowViewport.count}
    data-draw-ms={report?.duration.toFixed(3)} data-receive-to-paint-ms={paintMs?.toFixed(3)} data-tile-count={report?.tiles}
    data-tile-allocations={report?.allocated} data-dirty-columns={report?.dirty} data-overlay-points={report?.trades}
    data-presented-instrument={view?.instrument_id} data-presented-generation={view?.generation}
    data-presented-source-identity={view?.time_axis.source_identity}
    data-footprint-protected-labels={report?.footprintProtectedLabels ?? 0}
    data-pixel-width={report?.pixelWidth} data-pixel-height={report?.pixelHeight}>
    {error || props.staleReason || renderError ? <p className="m4-chart-error" role="alert">{error ?? props.staleReason}{(error || props.staleReason) && renderError ? ' ' : ''}{renderError ? traderReason('chart_draw_failed') : null}</p> : null}
    {requestedMode === 'profile' && profileScale ? <div className="m4-chart-navigation" aria-label="Profile quantity scale">
      <button aria-label="Fit quantity" disabled={!view || mode !== 'profile'} title="Refit only the displayed profile quantity ceiling to its largest returned buy, sell or unknown lane. Hold until explicitly changed; price aggregation, resting contrast and freeze are unchanged." onClick={() => view && setHeldProfileScale(profileQuantityScale(null, view, props.interactionScope ?? '', 'fit'))}>Fit quantity</button>
      <label>Profile quantity ceiling <input aria-label="Profile quantity ceiling" type="number" min="0" step="any" style={{ width: '9ch' }} value={profileScale.kind === 'awaiting' ? '' : profileScale.ceiling} onChange={event => {
        const value = event.currentTarget.valueAsNumber;
        if (requestedView && Number.isFinite(value) && value > 0) setHeldProfileScale(profileQuantityScale(profileScale, requestedView, props.interactionScope ?? '', value));
      }} /></label>
      <span data-testid="profile-quantity-scale" title="Display magnitude only, not price aggregation. Initial Fit quantity waits for positive returned quantities, then holds their maximum once per source / instrument / generation / clock scope and unit. Manual sets the exact operator ceiling, even before data arrives; Fit quantity explicitly replaces it. Native values, queries, saved contrast, paired panes and freezes are unchanged.">{profileScale.kind === 'awaiting' ? 'Awaiting eligible quantities' : `${profileScale.kind === 'fit' ? 'Fit quantity' : 'Manual'} · held · cap ${profileScale.ceiling} ${requestedView?.quantity_unit} · ≥ cap saturates`}</span>
    </div> : null}
    {requestedMode === 'heatmap' ? <div className="m4-chart-observation-strip" role="region" tabIndex={0} aria-label="Native resting and execution horizons">
      <span title="Resting observations are samples only; no persistence between samples.">Resting samples only · {firstRestingSample && view ? `since ${formatChartTime(view, firstRestingSample.time_ns, timeZone, true)}` : 'unavailable in this window'}</span>
      {showTrades && <label title="Print size is independent of resting-depth contrast.">Print cap <input aria-label="Print-size scale ceiling" type="number" min="0.000000000001" max="1000000000000" step="any" value={tradeContrast} onChange={event => {
        const value = event.currentTarget.valueAsNumber;
        if (Number.isFinite(value) && value > 0) setTradeScale({ identity, value: saturation(value) });
      }} /> {view?.quantity_unit ?? 'base'} · independent scale</label>}
    </div> : null}
    <div className="m4-chart-body">
    <div className="m4-chart-plot" ref={host} tabIndex={0} role="group" aria-label={`${MODE_LABEL[mode]} interactive plot`} aria-describedby={`${id}-help`}>
      <canvas ref={base} data-testid="liquidity-canvas" aria-hidden="true" className="m4-chart-base" />
      <canvas ref={overlay} aria-hidden="true" className="m4-chart-overlay" />
      <canvas ref={cursor} aria-hidden="true" className="m4-chart-cursor" />
      <span id={`${id}-help`} className="m4-chart-help">Drag: pan · vertical wheel: time zoom · Shift-wheel: price (not CVD/OFI) · focused arrows / ±. Inspector contains navigation buttons. Scroll the page outside the plot.</span>
      {!view || !available ? <div className="m4-chart-empty">{!view ? loading ? 'Loading observed history…' : 'No visualization received.' : `No eligible ${MODE_LABEL[mode].toLowerCase()} in this window.`}<small>Missing evidence is not zero. No inferred or fixture history is drawn.</small></div> : null}
    </div>
    {props.inspectorOpen ? <div className="m4-inspector-splitter"><ResizeHandle axis="horizontal" reverse name="Exact measurement width" value={detailWidth} min={inspectorMinimum} max={inspectorMaximum} onChange={setInspectorWidth} /></div> : null}
    <ChartInspector open={!!props.inspectorOpen} id={props.inspectorId} width={detailWidth} closeRef={inspectorClose} onClose={props.onInspectorClose}
      drawn={mode === 'heatmap' ? view : null} expected={props.landscapeExpectedView} cursor={crosshair}>
    <InspectorDisclosure active={!!props.inspectorOpen} className="m4-chart-guide" summary={<>Legend & navigation{loading ? ' · updating' : ''}</>}>{() => <>
    <div className="m4-chart-legend" aria-label="Chart legend">
      <strong>{MODE_LABEL[mode]}</strong>
      {mode === 'footprint' && view ? <span>SELL left · BUY right · ? unknown · {props.footprintOverview ? 'Full native grid' : `Rows ${rowViewport.first + 1}–${rowViewport.first + rowViewport.count} / ${view.rows}`}{denseFootprint ? ' · Compact cells; exact values below' : ''}</span> : null}
      {mode === 'footprint' && (showQuotes || showTrades) ? <span>Quotes and prints retain native time/price coordinates; strokes are masked around {report?.footprintProtectedLabels ?? 0} quantity labels/marks. Portions with no room remain hidden, not zero or absent; inspect exact sampled quotes and prints below.</span> : null}
      {mode === 'heatmap' ? <><span className="m4-bid">Resting bid ▰</span><span className="m4-ask">Resting ask ▰</span><span className="m4-unknown">Hatch: unknown depth</span></> : null}
      {mode === 'heatmap' && report?.compactLiquidity ? <span>Compressed price rows: maximum intensity per pixel; inspect exact source cells below. Hatching includes unknown contributors.</span> : null}
      {mode === 'heatmap' ? <span>Observed price overlay: {overlayStatus}. Native eligible bucket closes from this same primary/grid/clock; no external candles or interpolation.</span> : null}
      {mode === 'profile' && view ? <span>Buy / sell / unknown base quantity · visible query window {view.start_ns}–{view.end_ns} source monotonic ns; not a retained-session profile.</span> : null}
      {mode === 'cvd' ? <span>Native rolling receive-window known-aggressor buy minus sell; not session-running display CVD. The chart bucket does not set the metric window.</span> : null}
      {mode === 'ofi' ? <span>Native rolling best-quote event OFI; not dimensionless book OBI or snapshot differences. Formula, window and eligibility below.</span> : null}
      {mode === 'cvd' || mode === 'ofi' ? <span>{metric?.unit ?? 'Unit unavailable'} · signed, viewport-scaled axis</span> : <>
        <span className="m4-buy">Executed buy ●</span><span className="m4-sell">Executed sell ●</span><span className="m4-unknown">Unknown side ◇</span>
      </>}
      <span className="m4-missing-key">Hatch: missing / ineligible</span>
      {mode === 'profile' && presented?.profileScale?.kind === 'awaiting' ? <span>Awaiting eligible quantities</span> : mode === 'heatmap' || mode === 'profile' || mode === 'footprint' ? <span title="Fixed saturation cap; weak heatmap liquidity is subdued quadratically. Incoming data never rescales historical colors.">0 → {mode === 'profile' ? presented?.profileScale?.ceiling : saturation(contrast)} {view?.quantity_unit ?? 'unit unavailable'} (saturated)</span> : null}
      {showTrades && mode !== 'profile' && mode !== 'cvd' && mode !== 'ofi' ? <span>Print size: base 0 → {saturation(presented?.tradeContrast ?? tradeContrast)} · radius {tradeRadius('0', presented?.tradeContrast ?? tradeContrast)} → {tradeRadius(String(saturation(presented?.tradeContrast ?? tradeContrast)), presented?.tradeContrast ?? tradeContrast)} px, square-root size, capped. Unknown size is hollow; unknown side is a diamond; subscription history is dashed and excluded from observed flow. Overlapping dots are not one execution.</span> : null}
      {showQuotes && (mode === 'heatmap' || mode === 'candles' || mode === 'footprint') ? <span>Dashed bid / ask colors: sampled best quotes{mode === 'heatmap' ? ' · B / A: latest eligible sample · T: last observed print in window (not a live-price claim)' : ''}</span> : null}
    </div>
    <div className="m4-chart-navigation" aria-label="Chart viewport controls">
      <button disabled={!view} onClick={() => view && onRangeChange(shiftedRange(view, -0.25))} aria-label="Pan chart earlier">Earlier</button>
      <button disabled={!view} onClick={() => view && onRangeChange(shiftedRange(view, 0.25))} aria-label="Pan chart later">Later</button>
      <button disabled={!view} onClick={() => view && onRangeChange(zoomedRange(view, 0.5, 0.8, view.bucket_ns))} aria-label="Zoom chart in">+</button>
      <button disabled={!view} onClick={() => view && onRangeChange(zoomedRange(view, 0.5, 1.25, view.bucket_ns))} aria-label="Zoom chart out">−</button>
      <button disabled={!view || mode === 'cvd' || mode === 'ofi'} onClick={() => panPrice(8)} aria-label="Pan prices higher">Price ↑</button>
      <button disabled={!view || mode === 'cvd' || mode === 'ofi'} onClick={() => panPrice(-8)} aria-label="Pan prices lower">Price ↓</button>
      <span>Drag: pan · wheel: time zoom · Shift-wheel: price · focused arrows / ±</span>
      {loading ? <span role="status">Updating…</span> : null}
    </div>
    </>}</InspectorDisclosure>
      <InspectorDisclosure active={!!props.inspectorOpen} className="m4-quality-reasons" summary={<span className="m4-chart-warning">{reasons.length} quality {reasons.length === 1 ? 'reason' : 'reasons'}</span>}>{() => <ul>{reasons.map(reason => <li key={reason}>{traderReason(reason)}</li>)}</ul>}</InspectorDisclosure>
      {displayCapped ? <InspectorDisclosure active={!!props.inspectorOpen} className="m4-quality-reasons" summary={<span className="m4-chart-warning">Display capped</span>}>{() => <p>Newest {CHART_LIMITS.columns} columns / {CHART_LIMITS.trades} trades / {CHART_LIMITS.footprints} footprint cells. Native collection unchanged.</p>}</InspectorDisclosure> : null}
    <details className="m4-chart-readout" open={exactOpen} onToggle={event => setExactOpen(event.currentTarget.open)}><summary>Exact data / quality · {column?.time_ns ?? 'no sampled time'} ns · price {price ?? 'unavailable'}</summary>
      {view && exactActive ? <>
      <p>{measurement}</p>
      <p>{props.currentAdmission}</p>
      <dl style={detailWidth < 300 ? { gridTemplateColumns: 'minmax(0, 1fr)' } : undefined}><dt>Drawn view / mode</dt><dd>{view.view_id} / {mode}</dd><dt>Native source / generation</dt><dd>{view.time_axis.source_identity} / {view.generation}</dd><dt>Clock scope</dt><dd>{view.time_axis.scope_id ?? 'Unavailable'}</dd><dt>Historical sample reference</dt><dd>{column?.asof ? `${column.asof.session_id} / ordinal ${column.asof.ingest_ordinal} / event ${column.asof.event_index}` : 'Unavailable'} · never the current session delivery</dd></dl>
      <dl style={detailWidth < 300 ? { gridTemplateColumns: 'minmax(0, 1fr)' } : undefined}><dt>Clock / instrument</dt><dd>{view.clock_id} / {view.instrument_id}</dd><dt>Window (source monotonic ns)</dt><dd>{view.start_ns} → {view.end_ns}</dd><dt>Retention starts</dt><dd>{view.retained_start_ns ?? 'Unavailable'}</dd><dt>Grid / exact price step</dt><dd>{view.grid_id} / {view.price_step}</dd>{priceBin ? <><dt>Native price bin</dt><dd>{priceBin} · inclusive lower edge / exclusive upper edge; cursor selects {price}</dd></> : null}<dt>Selected sample boundary</dt><dd>{column ? `${column.time_ns} ns · segment ${column.segment_id}` : 'No sample at cursor'}</dd><dt>Sampling bucket extent</dt><dd>{column ? `[${column.time_ns}, ${column.end_ns}) ns · metadata only, not resting-depth persistence` : 'Unavailable'}</dd><dt>Best bid / ask</dt><dd>{column?.best_bid ?? 'Unknown'} / {column?.best_ask ?? 'Unknown'}</dd></dl>
      <dl style={detailWidth < 300 ? { gridTemplateColumns: 'minmax(0, 1fr)' } : undefined}>
        <dt>Current chart receive frontier</dt><dd>{formatChartTime(view, view.now_ns, timeZone, true)} · {view.now_ns} source monotonic ns · not the inspected sample or current book</dd>
        <dt>Projected receive clock</dt><dd>{formatChartTime(view, crosshair?.time_ns ?? column?.time_ns ?? view.start_ns, timeZone, true)}</dd>
        <dt>Cursor / sample source monotonic ns</dt><dd>{crosshair?.time_ns ?? column?.time_ns ?? 'Unavailable'}</dd>
        <dt>Projected receive wall ns</dt><dd>{projectReceiveTime(view, crosshair?.time_ns ?? column?.time_ns ?? view.start_ns) ?? 'Unavailable'}</dd>
        <dt>Sample original receive time (UTC)</dt><dd>{timestamp(column?.asof?.receive_wall_ns)} · {column?.asof?.receive_wall_ns ?? 'Unavailable'} ns</dd>
        <dt>Sample original receive monotonic ns</dt><dd>{column?.asof?.receive_mono_ns ?? 'Unavailable'}</dd>
        <dt>Sample original exchange event time (UTC)</dt><dd>{timestamp(column?.asof?.exchange_event_wall_ns)} · {column?.asof?.exchange_event_wall_ns ?? 'Unavailable'} ns</dd>
      </dl>
      <label>Exact visible price row <select disabled={mode === 'cvd' || mode === 'ofi'} value={price ?? ''} onChange={event => selectCursor({ time_ns: crosshair?.time_ns ?? column?.time_ns ?? view.start_ns, price: event.target.value })}><option value="" disabled>No visible price row at cursor</option>{priceOptions}</select></label>
      <label>Exact sampled time <select value={column?.time_ns ?? ''} onChange={event => selectCursor({ time_ns: event.target.value, price: crosshair?.price ?? price ?? null })}><option value="" disabled>No sampled column</option>{timeOptions}</select></label>
      {detailWidth < 300 ? <p>Exact tables scroll horizontally for full values.</p> : null}
      {mode === 'cvd' || mode === 'ofi' ? <><p>{metric ? `${metric.name}: ${metric.value ?? 'Unavailable'} ${metric.unit} · ${metric.eligibility.eligible ? 'Eligible' : 'Ineligible'}` : 'No metric observation at cursor.'}</p>{metric ? <details open={metricOpen} onToggle={event => setMetricOpen(event.currentTarget.open)}><summary>Formula, window, quality and exact references</summary>{metricOpen ? <ExactJson value={metric} /> : null}</details> : null}</> : mode === 'candles' ? <p>Open {column?.candle?.open ?? '—'} · high {column?.candle?.high ?? '—'} · low {column?.candle?.low ?? '—'} · close {column?.candle?.close ?? '—'} · executed volume {column?.candle?.volume ?? '—'} {view.quantity_unit} · {column?.candle?.eligible ? 'Eligible' : 'Unavailable / ineligible'}</p> : <div role="region" aria-label="Exact aggregates, scroll horizontally for full values" tabIndex={0} style={{ overflowX: 'auto', maxWidth: '100%' }}><table style={{ minWidth: 300 }}><caption>Exact server aggregates · {view.quantity_unit} · up to 16 visible rows around selection; unknown ≠ zero</caption><thead><tr><th>Price lower bound</th>{mode === 'heatmap' ? <><th>Resting bid</th><th>Resting ask</th></> : <><th>Executed sell</th><th>Executed buy</th><th>Unknown side</th></>}</tr></thead><tbody>{(row < 0 ? [] : view.prices.slice(rowStart, Math.min(rowStart + 16, rowViewport.first + rowViewport.count))).map((value, index) => {
        const amounts = mode === 'profile' ? profileIndex.get(value) : footprintIndex.get(`${column?.time_ns}:${value}`);
        return <tr key={value}><th scope="row">{value}</th>{mode === 'heatmap' ? <><td>{column?.eligible ? column.cells[rowStart + index]?.[0] ?? 'Unknown' : 'Ineligible'}</td><td>{column?.eligible ? column.cells[rowStart + index]?.[1] ?? 'Unknown' : 'Ineligible'}</td></> : <><td>{amounts?.sell_base ?? 'No observation'}</td><td>{amounts?.buy_base ?? 'No observation'}</td><td>{amounts?.unknown_base ?? 'No observation'}</td></>}</tr>;
      })}</tbody></table></div>}
      {inspectedPrint && <dl aria-label="Selected retained execution"><dt>Exact price / base size / taker side</dt><dd>{inspectedPrint.price} / {inspectedPrint.base_quantity ?? 'Unknown'} / {inspectedPrint.taker_side === 'buy' || inspectedPrint.taker_side === 'sell' ? inspectedPrint.taker_side : 'Unknown'}</dd><dt>Receive / exchange ns</dt><dd>{inspectedPrint.asof.receive_wall_ns} / {inspectedPrint.asof.exchange_event_wall_ns ?? 'Unknown'}</dd><dt>Clock / source ordinal / segment</dt><dd>{inspectedPrint.asof.clock_id} / {inspectedPrint.asof.ingest_ordinal} / {inspectedPrint.segment_id}</dd><dt>Execution provenance</dt><dd>{inspectedPrint.is_subscription_history ? 'Subscription history; excluded from observed flow' : 'Observed execution'} · {inspectedPrint.id}</dd></dl>}
      <div role="region" aria-label="Executed prints, scroll horizontally for full values" tabIndex={0} style={{ overflowX: 'auto', maxWidth: '100%' }}><table style={{ minWidth: 600 }}><caption>Executed prints at selected time bucket · newest {Math.min(20, selectedTrades.length)} of {selectedTrades.length} displayed candidates · select a time for one retained print; no replay seek · hollow/dashed = subscription history or unknown size</caption><thead><tr><th>Projected receive clock</th><th>Source monotonic ns</th><th>Original receive (UTC / ns)</th><th>Original receive monotonic ns</th><th>Original exchange event (UTC / ns)</th><th>Price</th><th>Base quantity</th><th>Taker side</th><th>Provenance</th></tr></thead><tbody>{selectedTrades.slice(-20).map(trade => <tr key={trade.id}><td><button type="button" aria-label={`Inspect retained execution ${trade.id}`} onClick={() => { setPrintSelection({ view, id: trade.id }); selectCursor({ time_ns: trade.time_ns, price: trade.price }); }}>{formatChartTime(view, trade.time_ns, timeZone, true)}</button></td><td>{trade.time_ns}</td><td>{timestamp(trade.asof.receive_wall_ns)} · {trade.asof.receive_wall_ns} ns</td><td>{trade.asof.receive_mono_ns}</td><td>{timestamp(trade.asof.exchange_event_wall_ns)} · {trade.asof.exchange_event_wall_ns ?? 'Unavailable'} ns</td><td>{trade.price}</td><td>{trade.base_quantity ?? 'Unknown'}</td><td>{trade.taker_side}</td><td>{trade.segment_id} · {trade.is_subscription_history ? 'Subscription history (excluded from observed flow)' : 'Observed execution'} · ordinal {trade.asof.ingest_ordinal}</td></tr>)}</tbody></table></div>
      {column?.asof ? <details open={sampleOpen} onToggle={event => setSampleOpen(event.currentTarget.open)}><summary>Sample reference</summary>{sampleOpen ? <ExactJson value={column.asof} /> : null}</details> : null}
      </> : null}
    </details>
    <InspectorDisclosure active={!!props.inspectorOpen} className="m4-clock-mapping" summary="Receive-clock mapping & steps">{() => view ? <><p>An asterisk on a clock label marks a receive-clock offset change. Exact native pairs and retained coverage follow.</p><ExactJson value={view.time_axis} /></> : null}</InspectorDisclosure>
    <InspectorDisclosure active={!!props.inspectorOpen} className="m4-chart-performance" summary="Renderer diagnostics">{() => <>{report ? `Draw CPU ${report.duration.toFixed(2)} ms · dirty ${report.dirty} · tiles ${report.tiles}/${CHART_LIMITS.tiles} · trades ${report.trades} · receive→paint ${paintMs == null ? 'unmeasured' : `${paintMs.toFixed(1)} ms`}` : 'Render timing unavailable'} · paint opportunities, not GPU completion.{renderError && <p>Exact renderer diagnostics: {renderError}</p>}</>}</InspectorDisclosure>
      {landscapeMatches ? props.diagnostics : null}
    </ChartInspector>
    </div>
    <div className="m4-chart-quality" role="status">
      <span className="m4-chart-clock-context" tabIndex={0} aria-label={`Chart receive-clock date and timezone: ${clockContext}. Asterisk marks a clock step.`} title={`${measurement} · Receive clock · ${clockContext}. * marks a clock step; exact mapping is in Inspector.`}><span className="m4-native-measurement" data-testid="native-measurement" role={view && linkedCursor && visible.current && document.visibilityState === 'visible' ? 'tooltip' : undefined} aria-label={linkedCursor ? undefined : 'Native measurement'} data-view-id={view?.view_id ?? ''} data-drawn-view-id={view?.view_id ?? ''} data-mode={mode} data-time-ns={column?.time_ns ?? ''} data-price={price ?? ''} data-cursor-price={crosshair?.price ?? ''} data-row={row} data-row-first={rowViewport.first} data-row-count={rowViewport.count} data-price-origin={view?.price_min ?? ''} data-sample-receive-mono-ns={column?.asof?.receive_mono_ns ?? ''} data-sample-session-id={column?.asof?.session_id ?? ''} data-sample-ordinal={column?.asof?.ingest_ordinal ?? ''} data-sample-event={column?.asof?.event_index ?? ''}>{compactMeasurement}</span></span>
      <span className="m4-chart-window-quality">
        {mode === 'footprint' && view ? <span className="m4-footprint-density" data-testid="footprint-density" tabIndex={0} aria-label={`${denseFootprint ? 'Compact cells marked with dashes; exact values in Inspector. ' : ''}SELL left, BUY right, question mark unknown. ${props.footprintOverview ? 'Full native grid' : `Visible native rows ${rowViewport.first + 1}–${rowViewport.first + rowViewport.count} of ${view.rows}`}. Quantities in ${view.quantity_unit}.${(report?.footprintProtectedLabels ?? 0) > 0 ? ' Quote and print strokes masked around quantities; portions with no room remain in exact inspection.' : ''}`} title={`${denseFootprint ? 'Compact cells marked with dashes; exact values in Inspector. ' : ''}SELL left · BUY right · ? unknown. ${props.footprintOverview ? 'Full native grid' : `Visible native rows ${rowViewport.first + 1}–${rowViewport.first + rowViewport.count} of ${view.rows}`}. Quantities in ${view.quantity_unit}.${(report?.footprintProtectedLabels ?? 0) > 0 ? ' Quote and print strokes masked around quantities; portions with no room remain in exact inspection.' : ''}`}>
          <span>{denseFootprint ? 'Compact cells · ' : ''}{props.footprintOverview ? 'Full native grid' : `Rows ${rowViewport.first + 1}–${rowViewport.first + rowViewport.count}/${view.rows}`} · {view.quantity_unit}{(report?.footprintProtectedLabels ?? 0) > 0 ? ' · overlay strokes masked at labels' : ''}</span>
          {!props.footprintOverview && rowViewport.count < view.rows ? <><button aria-label="Show higher footprint rows" onClick={() => panPrice(4)}>↑</button><button aria-label="Show lower footprint rows" onClick={() => panPrice(-4)}>↓</button></> : null}
        </span> : <span className="m4-chart-units" tabIndex={0} title={mode === 'heatmap' ? `Observed price overlay: ${overlayStatus}. Fixed saturation cap; incoming data never rescales historical colors.` : mode === 'profile' ? 'Visible query window, not retained-session profile. Profile-only held quantity cap; Fit quantity explicitly refits it.' : 'Native rolling metric; chart bucket does not set its window.'}>{mode === 'heatmap' ? <span className="m4-observed-price-status" role="status" aria-label="Observed price overlay status">Observed price overlay: {overlayStatus} · </span> : null}{mode === 'heatmap' || mode === 'profile' ? `0–${mode === 'profile' ? presented?.profileScale?.kind === 'awaiting' ? 'awaiting quantities' : presented?.profileScale?.ceiling ?? '—' : saturation(contrast)} ` : ''}{mode === 'cvd' || mode === 'ofi' ? `${MODE_LABEL[mode]} · ${metric?.unit ?? 'Unit unavailable'}` : view?.quantity_unit ?? 'Unit unavailable'}{mode === 'profile' && view ? ` · buy / sell / unknown · ${view.start_ns}–${view.end_ns} ns` : ''}</span>}
        {mode === 'heatmap' && report?.compactLiquidity ? <span title="Each display pixel retains the maximum source-cell intensity per side, not summed quantities. Unknown contributors remain hatched. Native price grid and exact Inspector cells are unchanged.">Compressed rows · max intensity</span> : null}
        <span className={`m4-chart-quality-badge${!view || !available || !view.complete_window || reasons.length ? ' m4-chart-warning' : ''}`} tabIndex={0} aria-label={qualityDetails} title={qualityDetails}>{windowQuality}{view?.truncated ? ' · truncated' : ''}{displayCapped ? ' · capped' : ''}</span>
      </span>
      <div className="m4-chart-freshness">{props.freshness}</div>
    </div>
  </section>;
}
