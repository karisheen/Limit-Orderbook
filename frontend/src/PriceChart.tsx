import { useEffect, useId, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import { CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineSeries, LineStyle, PriceScaleMode, createChart } from 'lightweight-charts';
import type { IChartApi, ISeriesApi, LineData, HistogramData, LogicalRange, MouseEventParams, Time, UTCTimestamp } from 'lightweight-charts';
import type { Frame, Instrument } from './api';
import { useCandleHistory } from './candle-api';
import { displayOnly } from './display-mode';
import { candleAtTime, candleDate, candleHorizon, nativePriceEvidence, rollingFlowLabel } from './candle-model';
import type { CandleHistory, CandleSource, NativePriceEvidence, PriceCandle } from './candle-model';
import { formatDisplayDecimal, venueLabel } from './format';
import { useAnalyticalPrecision } from './integration/AnalyticalPrecision';
import { usePositioningHistory } from './positioning-api';
import { fundingIntervalLabel } from './positioning-model';
import type { PositioningHistory, PositioningSeries } from './positioning-model';
import { anchorLogicalRange, chartTime, exactPlotScale, latestLogicalRange, pixelAnchoredRange, priceSeriesData, seriesUpdate } from './price-series';
import type { ExactPlotScale, PriceSeriesData, VolumePoint } from './price-series';
import { DEFAULT_THEME, THEMES, type Theme, type ThemeTokens } from './orderflow/lib/theme';
import type { PriceChartPreferences } from './workspace';
import { traderReason } from './terminal-incident';
import './price-chart.css';

export interface PriceChartProps {
  frame: Frame | null; instrument?: Instrument; connected: boolean; active: boolean;
  queryEnabled?: boolean;
  interval: string;
  instrumentIds: readonly string[]; cohortReady: boolean;
  maximized: boolean; onMaximize: () => void;
  preferences: PriceChartPreferences; onPreferencesChange: (value: Partial<PriceChartPreferences>) => void;
  onInspectNative?: () => void;
}
interface Colors { background: string; text: string; grid: string; border: string; up: string; down: string; interest: string; funding: string; font: string }
interface ContextPlot {
  interest: LineData<UTCTimestamp>[]; funding: HistogramData<UTCTimestamp>[];
  interestScale: ExactPlotScale; fundingScale: ExactPlotScale;
}
interface FlowPlot { points: VolumePoint[]; scale: ExactPlotScale; observed: boolean }
interface Surface {
  identity: string; chart: IChartApi; price: ISeriesApi<'Candlestick'>; volume: ISeriesApi<'Histogram'>;
  interest?: ISeriesApi<'Line'>; funding?: ISeriesApi<'Histogram'>; delta?: ISeriesApi<'Histogram'>;
  data?: PriceSeriesData; context?: ContextPlot; flow?: FlowPlot; colors?: Colors; times: number[]; changing: boolean; navigating: boolean;
  viewport?: { from: number; barSpacing: number };
}
interface AppliedReadout {
  identity: string; series: PriceSeriesData; history: CandleHistory;
  positioning: PositioningHistory | null; positioningSeries: PositioningSeries | undefined;
}
function signedNative(value: string | null | undefined): string | null | undefined {
  return value && !/^[+-]/.test(value) && /[1-9]/.test(value) ? `+${value}` : value;
}
const EMPTY_CANDLES: PriceCandle[] = [];
function themeColors(node: HTMLElement): Colors {
  const style = getComputedStyle(node);
  const fallback = THEMES[(node.closest('[data-theme]')?.getAttribute('data-theme') ?? DEFAULT_THEME) as Theme] ?? THEMES[DEFAULT_THEME];
  const token = (name: keyof ThemeTokens) => style.getPropertyValue(name).trim() || fallback[name];
  return {
    background: token('--bg-chart'), text: token('--text-secondary'),
    grid: token('--grid'), border: token('--border'),
    up: token('--buy'), down: token('--sell'),
    interest: token('--oi'), funding: token('--funding'),
    font: style.getPropertyValue('--font-mono').trim() || 'ui-monospace, "SFMono-Regular", Menlo, Consolas, "Liberation Mono", monospace',
  };
}

// Edge controls remain outside the scrollport, including after a child receives focus.
// Native swiping and keyboard scrolling share the same single set of row contents.
function ChartStrip({ children, className, label, as: Tag = 'div', live }: {
  children: ReactNode; className: string; label: string; as?: 'div' | 'dl'; live?: 'polite' | 'off';
}): ReactNode {
  const row = useRef<HTMLDivElement & HTMLDListElement>(null);
  const id = useId();
  const scroll = (direction: number) => {
    const node = row.current;
    if (node) node.scrollBy({ left: direction * node.clientWidth * 0.75, behavior: 'instant' });
  };
  return <div className="price-chart__strip">
    <button type="button" className="price-chart__scroll" title={`Scroll ${label} left`} aria-label={`Scroll ${label} left`} aria-controls={id} onClick={() => scroll(-1)}>←</button>
    <Tag ref={row} id={id} className={className} role={Tag === 'div' ? 'group' : undefined} tabIndex={0} aria-label={label} aria-live={live} aria-atomic={live ? true : undefined}>{children}</Tag>
    <button type="button" className="price-chart__scroll" title={`Scroll ${label} right`} aria-label={`Scroll ${label} right`} aria-controls={id} onClick={() => scroll(1)}>→</button>
  </div>;
}

export function PriceChart({ frame, instrument, connected, active, queryEnabled = true, interval, instrumentIds, cohortReady, maximized, onMaximize, preferences, onPreferencesChange, onInspectNative }: PriceChartProps): ReactNode {
  const precision = useAnalyticalPrecision();
  const displayLive = displayOnly && frame?.source.mode === 'live';
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const evidenceId = useId();
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden');
  const [intersecting, setIntersecting] = useState(false);
  const [pixelRatio, setPixelRatio] = useState(() => window.devicePixelRatio || 1);
  const presenting = active && visible && intersecting;
  const plotOffscreen = active && visible && !intersecting;
  const source: CandleSource = preferences.source === 'auto' ? frame?.source.mode === 'live' ? 'venue_ohlcv' : 'session_trades' : preferences.source;
  const query = useCandleHistory(frame, interval, presenting && queryEnabled, connected, instrumentIds, cohortReady, source);
  const data = query.data;
  const candles = data?.candles ?? EMPTY_CANDLES;
  const showPositioning = source === 'session_trades' && preferences.positioning;
  const [flowEnabled, setFlowEnabled] = useState(false);
  const showFlow = source === 'session_trades' && flowEnabled;
  // Busy pauses requests, not the positioning identity or the mounted chart.
  const positioning = usePositioningHistory(frame, interval, presenting && showPositioning && query.usable,
    data?.source === 'session_trades' ? data.source_identity : null, queryEnabled);
  const positioningSeries = positioning.data?.series.find(series => series.relation === 'selected' && series.bars.length)
    ?? positioning.data?.series.find(series => series.bars.length);
  const plot = useRef<HTMLDivElement>(null);
  const surface = useRef<Surface | null>(null);
  const previousData = useRef<{ identity: string; data: PriceSeriesData } | null>(null);
  const helpId = useId();
  const plotId = useId();
  const [colors, setColors] = useState<Colors | null>(null);
  const [follow, setFollow] = useState(true);
  const following = useRef(true);
  const [cursor, setCursor] = useState<{ identity: string; time: number; keyboard: boolean } | null>(null);
  const retainedCursor = useRef(cursor);
  retainedCursor.current = cursor;
  const [tablePage, setTablePage] = useState(0);
  const [tableOpen, setTableOpen] = useState(false);
  const [provenanceOpen, setProvenanceOpen] = useState(false);
  const [applied, setApplied] = useState<AppliedReadout | null>(null);
  const [printOpen, setPrintOpen] = useState(false);
  const printDetails = useRef<HTMLDetailsElement>(null);
  const [printSelection, setPrintSelection] = useState<{ scope: string; key: string } | null>(null);
  const nativeScope = frame ? `${frame.session_id}:${frame.generation}:${frame.source.id}:${frame.selection.instrument_id}` : '';
  const nativeBook = frame?.book?.instrument_id === frame?.selection.instrument_id ? frame?.book : null;
  const nativeTape = frame?.analytics?.instrument_id === frame?.selection.instrument_id ? frame?.analytics?.tape : undefined;
  const prints = useMemo(() => {
    let first: NonNullable<typeof nativeTape>[number] | undefined;
    let last: NonNullable<typeof nativeTape>[number] | undefined;
    let count = 0;
    for (const print of nativeTape ?? []) {
      if (print.trade.is_subscription_history) continue;
      count++;
      if (!first || BigInt(print.asof.receive_mono_ns) < BigInt(first.asof.receive_mono_ns)) first = print;
      if (!last || BigInt(print.asof.receive_mono_ns) > BigInt(last.asof.receive_mono_ns)) last = print;
    }
    return { first, last, count };
  }, [nativeTape]);
  const selectedPrint = printSelection?.scope === nativeScope
    ? nativeTape?.find(print => !print.trade.is_subscription_history && JSON.stringify([print.stream_id, print.trade.dedup_key]) === printSelection.key)
    : prints.last;
  const horizon = useMemo(() => candleHorizon(data), [data]);
  const [acceptedEvidence, setAcceptedEvidence] = useState<NativePriceEvidence | null>(null);
  const evidence = useMemo(() => nativePriceEvidence(frame, acceptedEvidence, prints.last), [frame, acceptedEvidence, prints.last]);
  useEffect(() => {
    if (evidence.scope !== acceptedEvidence?.scope || evidence.metric !== acceptedEvidence?.metric
      || evidence.lastPrint?.mono !== acceptedEvidence?.lastPrint?.mono || evidence.lastPrint?.clock !== acceptedEvidence?.lastPrint?.clock) {
      setAcceptedEvidence(evidence);
    }
  }, [evidence, acceptedEvidence]);
  useEffect(() => {
    if (printOpen && (!displayLive || evidenceOpen)) printDetails.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [printOpen, displayLive, evidenceOpen]);
  const callbacks = useRef({ loadOlder: query.loadOlder, hasMore: query.hasMore, olderLoading: query.olderLoading, rightOffset: preferences.rightOffset });
  callbacks.current = { loadOlder: query.loadOlder, hasMore: query.hasMore, olderLoading: query.olderLoading, rightOffset: preferences.rightOffset };
  const savedViewport = useRef<{ identity: string; times: number[]; range: { from: number; to: number }; barSpacing: number; follow: boolean;
    priceRange: { from: number; to: number } | null; priceScaleKey?: string; stretches: number[] } | null>(null);

  const prepared = useMemo(() => {
    if (!colors) return { value: null, error: null };
    try {
      return { value: priceSeriesData(candles, { log: preferences.scale === 'log', tick: instrument?.tick_size,
        previous: previousData.current?.identity === query.identity ? previousData.current.data : undefined,
        up: colors.up, down: colors.down }), error: null };
    } catch (error) { return { value: null, error: error instanceof Error ? error.message : 'Unsupported chart precision' }; }
  }, [candles, colors, preferences.scale, instrument?.tick_size, query.identity]);
  const context = useMemo(() => {
    if (!showPositioning || !positioningSeries || !colors || !candles.length || positioning.data?.time_basis !== 'receive_utc'
      || positioning.data.source_identity !== data?.source_identity) return { value: null, error: null };
    try {
      const first = BigInt(candles[0]!.start_ns); const end = BigInt(candles[candles.length - 1]!.end_ns);
      const bars = positioningSeries.bars.filter(bar => BigInt(bar.start_ns) >= first && BigInt(bar.start_ns) < end);
      const interestScale = exactPlotScale(bars.flatMap(bar => bar.open_interest ? [bar.open_interest.close] : []));
      const fundingScale = exactPlotScale(bars.flatMap(bar => bar.funding_rate === null ? [] : [bar.funding_rate]), { zero: true });
      const interest: LineData<UTCTimestamp>[] = []; const funding: HistogramData<UTCTimestamp>[] = [];
      for (const bar of bars) {
        const time = chartTime(bar.start_ns);
        if (bar.open_interest) interest.push({ time, value: interestScale.coordinate(bar.open_interest.close) });
        if (bar.funding_rate !== null) funding.push({ time, value: fundingScale.coordinate(bar.funding_rate),
          color: colors.funding });
      }
      return { value: { interest, funding, interestScale, fundingScale }, error: null };
    } catch (error) { return { value: null, error: error instanceof Error ? error.message : 'Unsupported positioning precision' }; }
  }, [showPositioning, positioningSeries, positioning.data, colors, candles, data?.source_identity]);
  const flow = useMemo(() => {
    const series = prepared.value;
    if (!showFlow || !series || !colors || data?.source !== 'session_trades' || data.time_basis !== 'receive_utc') return { value: null, error: null };
    try {
      const values: string[] = [];
      for (const bar of candles) if (bar.flow?.delta_base !== null && bar.flow?.delta_base !== undefined) values.push(bar.flow.delta_base);
      const scale = exactPlotScale(values, { zero: true });
      // Reuse the price buckets, including its explicit gaps. Missing attribution
      // and unknown-side mass are whitespace, never fabricated zero delta.
      const points: VolumePoint[] = series.prices.map(point => {
        const delta = series.exact.get(point.time)?.flow?.delta_base;
        if (delta === null || delta === undefined) return { time: point.time };
        const value = scale.coordinate(delta);
        return { time: point.time, value, color: value > 0 ? colors.up : value < 0 ? colors.down : colors.text };
      });
      return { value: { points, scale, observed: values.length > 0 }, error: null };
    } catch { return { value: null, error: 'Exact delta available; chart precision cannot distinguish these values' }; }
  }, [showFlow, prepared.value, colors, data?.source, data?.time_basis, candles]);
  const times = useMemo(() => {
    const next = prepared.value;
    if (!next) return [];
    const observed = context.value;
    if (!observed?.interest.length && !observed?.funding.length) return next.times;
    return [...new Set([...next.times, ...(observed?.interest.map(point => point.time) ?? []), ...(observed?.funding.map(point => point.time) ?? [])])].sort((a, b) => a - b);
  }, [prepared.value, context.value]);

  useEffect(() => {
    const update = () => setVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', update);
    return () => document.removeEventListener('visibilitychange', update);
  }, []);

  useEffect(() => {
    const node = plot.current;
    if (!node) return;
    const observer = new IntersectionObserver(entries => {
      const entry = entries[entries.length - 1];
      if (entry) setIntersecting(entry.isIntersecting && entry.intersectionRect.width > 0 && entry.intersectionRect.height > 0);
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    let resolution: MediaQueryList;
    const update = () => {
      setPixelRatio(window.devicePixelRatio || 1);
      resolution?.removeEventListener('change', update);
      resolution = window.matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`);
      resolution.addEventListener('change', update);
    };
    update();
    window.addEventListener('resize', update);
    return () => {
      resolution.removeEventListener('change', update);
      window.removeEventListener('resize', update);
    };
  }, []);

  useEffect(() => {
    const node = plot.current;
    if (!node || !presenting) return;
    const palette = themeColors(node);
    setColors(previous => previous && (Object.keys(palette) as (keyof Colors)[]).every(key => palette[key] === previous[key]) ? previous : palette);
    const saved = savedViewport.current?.identity === query.identity ? savedViewport.current : null;
    following.current = saved?.follow ?? true;
    setFollow(following.current);
    const chart = createChart(node, {
      width: Math.max(1, node.clientWidth), height: Math.max(1, node.clientHeight),
      layout: { background: { type: ColorType.Solid, color: palette.background }, textColor: palette.text,
        fontFamily: palette.font, fontSize: 12, attributionLogo: true,
        panes: { enableResize: true, separatorColor: palette.border, separatorHoverColor: palette.text } },
      grid: { vertLines: { color: palette.grid }, horzLines: { color: palette.grid } },
      // One continuous time guide through every study. Chromium can raster
      // dash endpoints differently on fresh and resumed marker overlays.
      crosshair: { mode: CrosshairMode.Normal, vertLine: { style: LineStyle.Solid, color: palette.text } },
      rightPriceScale: { borderColor: palette.border, minimumWidth: 80 },
      timeScale: { borderColor: palette.border, timeVisible: true, secondsVisible: false, barSpacing: saved?.barSpacing ?? 8, minBarSpacing: 2,
        maxBarSpacing: 36, rightOffset: callbacks.current.rightOffset, shiftVisibleRangeOnNewBar: false },
      localization: { locale: 'en-GB', timeFormatter: (time: Time) => typeof time === 'number' ? `${new Date(time * 1000).toISOString().replace('T', ' ').slice(0, 19)} UTC` : String(time) },
    });
    const price = chart.addSeries(CandlestickSeries, { upColor: palette.up, downColor: palette.down, wickUpColor: palette.up,
      wickDownColor: palette.down, borderVisible: false });
    const volume = chart.addSeries(HistogramSeries, { title: 'Volume', lastValueVisible: false, priceLineVisible: false }, 1);
    chart.panes()[0]!.setStretchFactor(5);
    chart.panes()[1]!.setStretchFactor(1);
    const current: Surface = { identity: query.identity, chart, price, volume, times: [], changing: false, navigating: false };
    surface.current = current;
    const rangeChanged = (range: LogicalRange | null) => {
      if (!range || current.changing || !current.times.length) return;
      const latest = current.times.length - 1;
      const nextFollow = range.to >= latest + callbacks.current.rightOffset - 1 && range.to <= latest + callbacks.current.rightOffset + 2;
      if (current.navigating) {
        following.current = nextFollow; setFollow(nextFollow);
        if (range.from < 15 && callbacks.current.hasMore && !callbacks.current.olderLoading) callbacks.current.loadOlder();
      }
    };
    const crosshair = (event: MouseEventParams) => {
      if (current.changing) return;
      const selectedCursor = retainedCursor.current;
      if (!event.sourceEvent && selectedCursor?.keyboard && selectedCursor.identity === query.identity) {
        // LWC reprojects its saved screen point during layout/data changes.
        // That is not pointer input: keep keyboard inspection at its exact bar,
        // and move the painted crosshair with the bar rather than the old pixel.
        const selected = current.data?.exact.get(selectedCursor.time);
        if (selected && current.data) {
          const value = current.data.priceScale.coordinate(selected.close);
          const x = chart.timeScale().timeToCoordinate(selectedCursor.time as UTCTimestamp);
          const y = price.priceToCoordinate(value);
          if (event.time !== selectedCursor.time || event.point?.x !== x || event.point?.y !== y) {
            chart.setCrosshairPosition(value, selectedCursor.time as UTCTimestamp, price);
          }
        }
        return;
      }
      if (!event.point || typeof event.time !== 'number') {
        if (!retainedCursor.current?.keyboard) setCursor(null);
        return;
      }
      setCursor({ identity: query.identity, time: event.time, keyboard: false });
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(rangeChanged);
    chart.subscribeCrosshairMove(crosshair);
    let layoutQueued = false;
    const sizeChanged = () => {
      if (layoutQueued) return;
      layoutQueued = true;
      // LWC emits size changes before updating its time-scale model. Reconcile
      // afterward, including any further deferred price/volume-axis layouts.
      queueMicrotask(() => {
        layoutQueued = false;
        if (surface.current !== current || current.navigating || !current.viewport) return;
        const width = chart.timeScale().width();
        if (width > 0) chart.timeScale().setVisibleLogicalRange(pixelAnchoredRange(current.viewport.from, current.viewport.barSpacing, width));
      });
    };
    chart.timeScale().subscribeSizeChange(sizeChanged);
    let resizeFrame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(resizeFrame);
      resizeFrame = requestAnimationFrame(() => {
        if (!node.clientWidth || !node.clientHeight) return;
        // Preserve detached candle pixels before LWC's deferred axis layout.
        const range = chart.timeScale().getVisibleLogicalRange();
        if (!following.current && range) {
          if (current.navigating || !current.viewport) current.viewport = { from: range.from, barSpacing: chart.timeScale().options().barSpacing };
          current.navigating = false;
        }
        chart.resize(node.clientWidth, node.clientHeight);
      });
    });
    observer.observe(node);
    const theme = new MutationObserver(() => {
      const next = themeColors(node);
      setColors(previous => previous && (Object.keys(next) as (keyof Colors)[]).every(key => next[key] === previous[key]) ? previous : next);
    });
    for (let ancestor: HTMLElement | null = node; ancestor; ancestor = ancestor.parentElement) theme.observe(ancestor, { attributes: true, attributeFilter: ['style', 'class', 'data-theme'] });
    return () => {
      const range = chart.timeScale().getVisibleLogicalRange();
      if (range) savedViewport.current = { identity: query.identity, times: current.times, range, follow: following.current,
        barSpacing: chart.timeScale().options().barSpacing, priceRange: current.price.priceScale().getVisibleRange(),
        priceScaleKey: current.data?.priceScale.key, stretches: chart.panes().map(pane => pane.getStretchFactor()) };
      observer.disconnect(); theme.disconnect(); cancelAnimationFrame(resizeFrame);
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(rangeChanged); chart.unsubscribeCrosshairMove(crosshair);
      chart.timeScale().unsubscribeSizeChange(sizeChanged);
      chart.remove(); surface.current = null;
    };
  }, [presenting, query.identity, pixelRatio]);

  useEffect(() => {
    const current = surface.current;
    if (!current || !colors || !presenting) return;
    const { chart, price, volume } = current;
    const saved = savedViewport.current?.identity === query.identity ? savedViewport.current : null;
    const oldSpacing = current.viewport && !current.navigating ? current.viewport.barSpacing
      : current.times.length ? chart.timeScale().options().barSpacing : saved?.barSpacing ?? null;
    const oldRange = current.viewport && !current.navigating
      ? pixelAnchoredRange(current.viewport.from, current.viewport.barSpacing, chart.timeScale().width())
      : chart.timeScale().getVisibleLogicalRange() ?? saved?.range;
    const oldTimes = current.times.length ? current.times : saved?.times ?? [];
    current.navigating = false;
    current.changing = true;
    current.viewport = undefined;
    if (current.colors !== colors) {
      chart.applyOptions({
        layout: { background: { type: ColorType.Solid, color: colors.background }, textColor: colors.text, fontFamily: colors.font,
          panes: { separatorColor: colors.border, separatorHoverColor: colors.text } },
        grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
        crosshair: { vertLine: { color: colors.text } },
        rightPriceScale: { borderColor: colors.border }, timeScale: { borderColor: colors.border },
      });
      price.applyOptions({ upColor: colors.up, downColor: colors.down, wickUpColor: colors.up, wickDownColor: colors.down });
      current.colors = colors;
    }
    const next = prepared.value;
    if (!next) {
      price.setData([]); volume.setData([]);
      if (current.interest) { chart.removeSeries(current.interest); current.interest = undefined; }
      if (current.funding) { chart.removeSeries(current.funding); current.funding = undefined; }
      if (current.delta) { chart.removeSeries(current.delta); current.delta = undefined; }
      current.data = undefined; current.context = undefined; current.flow = undefined; current.times = []; current.changing = false;
      setApplied(null);
      plot.current?.setAttribute('data-chart-pane-count', String(chart.panes().length));
      plot.current?.setAttribute('data-positioning-pane-count', '0');
      plot.current?.setAttribute('data-delta-pane-count', '0');
      return;
    }
    price.applyOptions({ priceFormat: { type: 'custom', formatter: next.priceScale.format, minMove: next.priceScale.minMove, base: next.priceScale.base } });
    volume.applyOptions({ priceFormat: { type: 'custom', formatter: next.volumeScale.format, minMove: next.volumeScale.minMove, base: next.volumeScale.base } });
    price.priceScale().applyOptions({ mode: preferences.scale === 'log' ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal, autoScale: preferences.autoScale });
    const priceUpdate = seriesUpdate(current.data?.prices ?? [], next.prices);
    if (priceUpdate.reset || current.data?.priceScale.key !== next.priceScale.key) price.setData(next.prices);
    // LWC annotates update points in place; keep owned diff baselines untouched.
    else for (const update of priceUpdate.updates) price.update({ ...update.point }, update.historical);
    if (!preferences.autoScale && (!current.data || current.data.priceScale.key !== next.priceScale.key)) {
      let low = Infinity; let high = -Infinity;
      for (const point of next.prices) {
        if ('low' in point) { low = Math.min(low, point.low); high = Math.max(high, point.high); }
      }
      if (Number.isFinite(low) && Number.isFinite(high)) {
        const padding = Math.max((high - low) / 20, next.priceScale.minMove * 5);
        price.priceScale().setVisibleRange({ from: preferences.scale === 'log' ? Math.max(low / 2, low - padding) : low - padding, to: high + padding });
      }
    }
    if (!preferences.autoScale && !current.data && saved?.priceRange && saved.priceScaleKey === next.priceScale.key) {
      price.priceScale().setVisibleRange(saved.priceRange);
    }
    const volumeUpdate = seriesUpdate(current.data?.volumes ?? [], next.volumes);
    if (volumeUpdate.reset || current.data?.volumeScale.key !== next.volumeScale.key) volume.setData(next.volumes);
    else for (const update of volumeUpdate.updates) volume.update({ ...update.point }, update.historical);
    const nextContext = context.value;
    if (!nextContext?.interest.length && current.interest) { chart.removeSeries(current.interest); current.interest = undefined; }
    if (!nextContext?.funding.length && current.funding) { chart.removeSeries(current.funding); current.funding = undefined; }
    if (nextContext?.interest.length) {
      if (!current.interest) {
        current.interest = chart.addSeries(LineSeries, { lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2, priceLineVisible: false }, chart.panes().length);
        current.interest.getPane().setStretchFactor(1);
      }
      current.interest.applyOptions({ color: colors.interest, title: `OI · ${positioningSeries?.open_interest_unit ?? ''}`,
        priceFormat: { type: 'custom', formatter: nextContext.interestScale.format, minMove: nextContext.interestScale.minMove, base: nextContext.interestScale.base } });
      const update = seriesUpdate(current.context?.interest ?? [], nextContext.interest);
      if (update.reset || current.context?.interestScale.key !== nextContext.interestScale.key) current.interest.setData(nextContext.interest);
      else for (const item of update.updates) current.interest.update({ ...item.point }, item.historical);
    }
    if (nextContext?.funding.length) {
      if (!current.funding) {
        current.funding = chart.addSeries(HistogramSeries, { title: 'Funding · fraction', priceLineVisible: false, base: 0 }, chart.panes().length);
        current.funding.getPane().setStretchFactor(1);
      }
      current.funding.applyOptions({ priceFormat: { type: 'custom', formatter: nextContext.fundingScale.format, minMove: nextContext.fundingScale.minMove, base: nextContext.fundingScale.base } });
      const update = seriesUpdate(current.context?.funding ?? [], nextContext.funding);
      if (update.reset || current.context?.fundingScale.key !== nextContext.fundingScale.key) current.funding.setData(nextContext.funding);
      else for (const item of update.updates) current.funding.update({ ...item.point }, item.historical);
    }
    const nextFlow = flow.value;
    if (!nextFlow?.observed && current.delta) { chart.removeSeries(current.delta); current.delta = undefined; }
    if (nextFlow?.observed) {
      if (!current.delta) {
        current.delta = chart.addSeries(HistogramSeries, { title: 'Trade delta · partial base', lastValueVisible: false, priceLineVisible: false, base: 0 }, chart.panes().length);
        current.delta.getPane().setStretchFactor(1);
      }
      current.delta.applyOptions({ priceFormat: { type: 'custom', formatter: nextFlow.scale.format, minMove: nextFlow.scale.minMove, base: nextFlow.scale.base } });
      const update = seriesUpdate(current.flow?.points ?? [], nextFlow.points);
      if (update.reset || current.flow?.scale.key !== nextFlow.scale.key) current.delta.setData(nextFlow.points);
      else for (const item of update.updates) current.delta.update({ ...item.point }, item.historical);
    }
    // Keep the established price, volume, OI, funding axis order as optional
    // observations appear/disappear. Moving panes preserves their user stretch.
    let paneIndex = 2;
    for (const study of [current.interest, current.funding, current.delta]) {
      if (study) {
        const pane = study.getPane();
        if (pane.paneIndex() !== paneIndex) pane.moveTo(paneIndex);
        paneIndex++;
      }
    }
    current.flow = nextFlow?.observed ? nextFlow : undefined;
    current.times = times;
    if (current.times.length) {
      if (following.current) {
        const width = oldRange && oldTimes.length ? oldRange.to - oldRange.from : null;
        const scale = chart.timeScale();
        const to = current.times.length - 1 + preferences.rightOffset;
        scale.setVisibleLogicalRange(width === null
          ? latestLogicalRange(current.times.length, scale.width() || plot.current!.clientWidth, preferences.rightOffset)
          : { from: to - width, to });
      } else if (oldRange) {
        const anchored = anchorLogicalRange(oldTimes, current.times, oldRange);
        if (oldSpacing !== null) current.viewport = { from: anchored.from, barSpacing: oldSpacing };
        chart.timeScale().setVisibleLogicalRange(oldSpacing === null ? anchored : pixelAnchoredRange(anchored.from, oldSpacing, chart.timeScale().width()));
      }
    }
    if (!current.data && saved) {
      chart.panes().forEach((pane, index) => { if (saved.stretches[index] !== undefined) pane.setStretchFactor(saved.stretches[index]); });
    }
    current.data = next; current.context = nextContext ?? undefined; previousData.current = { identity: query.identity, data: next };
    if (data) setApplied({ identity: query.identity, series: next, history: data,
      positioning: nextContext ? positioning.data : null, positioningSeries: nextContext ? positioningSeries : undefined });
    plot.current?.setAttribute('data-chart-pane-count', String(chart.panes().length));
    plot.current?.setAttribute('data-positioning-pane-count', String(Number(!!current.interest) + Number(!!current.funding)));
    plot.current?.setAttribute('data-delta-pane-count', current.delta ? '1' : '0');
    const selectedCursor = retainedCursor.current;
    const selected = selectedCursor?.identity === query.identity ? next.exact.get(selectedCursor.time) : undefined;
    if (selected && selectedCursor) chart.setCrosshairPosition(next.priceScale.coordinate(selected.close), selectedCursor.time as UTCTimestamp, price);
    current.changing = false;
  }, [prepared, context, flow, times, colors, preferences.scale, preferences.autoScale, preferences.rightOffset, presenting, query.identity, data, positioning.data, positioningSeries, pixelRatio]);

  const fit = () => {
    const current = surface.current;
    if (!current?.times.length) return;
    current.viewport = undefined;
    current.changing = true; current.navigating = false; following.current = false; setFollow(false);
    current.chart.timeScale().fitContent(); current.changing = false;
  };
  const latest = () => {
    if (query.historyLimitReached) query.resetHistory();
    const current = surface.current;
    following.current = true; setFollow(true); setCursor(null);
    if (!current?.times.length) return;
    current.viewport = undefined;
    current.changing = true; current.navigating = false;
    const scale = current.chart.timeScale();
    scale.setVisibleLogicalRange(latestLogicalRange(current.times.length, scale.width(), preferences.rightOffset));
    current.changing = false;
  };
  const zoom = (factor: number) => {
    const current = surface.current; const range = current?.chart.timeScale().getVisibleLogicalRange();
    if (!current || !range) return;
    const middle = (range.from + range.to) / 2; const half = (range.to - range.from) * factor / 2;
    current.navigating = true;
    following.current = false; setFollow(false);
    current.chart.timeScale().setVisibleLogicalRange({ from: middle - half, to: middle + half });
  };
  const focusHorizon = (seconds: number) => {
    const current = surface.current;
    if (!current?.times.length || current.identity !== query.identity) return;
    const end = current.times[current.times.length - 1]!;
    const start = current.times.findIndex(time => time >= end - seconds);
    following.current = false; setFollow(false);
    current.viewport = undefined; current.navigating = false;
    current.chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, start - 0.5), to: current.times.length - 0.5 });
  };
  const currentCursor = cursor?.identity === query.identity ? cursor : null;
  const readout = applied?.identity === query.identity ? applied : null;
  const readoutHistory = prepared.error ? data : readout?.history;
  const readoutCandles = readoutHistory?.candles ?? EMPTY_CANDLES;
  const lastCandle = readoutCandles[readoutCandles.length - 1];
  const inspected = currentCursor
    ? prepared.error ? readoutCandles.find(bar => bar.start_ns === (BigInt(currentCursor.time) * 1_000_000_000n).toString()) : readout?.series.exact.get(currentCursor.time)
    : lastCandle;
  const inspectedFlow = readoutHistory?.source === 'session_trades' && readoutHistory.time_basis === 'receive_utc' ? inspected?.flow : undefined;
  const flowPrecisionUnavailable = inspected && readoutHistory?.reasons.includes(`flow_exact_precision_unavailable:${inspected.start_ns}`);
  const readoutPositioning = readout?.positioningSeries;
  const inspectedPositioning = inspected && readoutPositioning
    ? readoutPositioning.bars[candleAtTime(readoutPositioning.bars, BigInt(inspected.start_ns))] : undefined;
  const inspection = !currentCursor ? 'latest' : !inspected ? 'gap' : inspected.start_ns === lastCandle?.start_ns ? 'selected-latest' : 'historical';
  const direction = inspected && readout && readout.series.exact.get(currentCursor?.time ?? readout.series.times[readout.series.times.length - 1]!) === inspected
    ? readout.series.priceScale.coordinate(inspected.close) >= readout.series.priceScale.coordinate(inspected.open) ? 'up' : 'down' : 'neutral';
  const keyboard = (event: KeyboardEvent<HTMLDivElement>) => {
    const current = surface.current;
    if (event.ctrlKey || event.metaKey || event.altKey || !current || current.identity !== query.identity || !current.data?.exact.size) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      const direction = event.key === 'ArrowLeft' ? -1 : 1;
      const range = current.chart.timeScale().getVisibleLogicalRange();
      if (event.shiftKey && range) {
        current.navigating = true;
        const delta = (range.to - range.from) * direction * 0.15;
        following.current = false; setFollow(false);
        current.chart.timeScale().setVisibleLogicalRange({ from: range.from + delta, to: range.to + delta });
        return;
      }
      // Navigate only bars actually applied to this surface, skipping whitespace gaps.
      const points = current.data.prices;
      let selected = currentCursor ? points.findIndex(point => point.time === currentCursor.time) : points.length - 1;
      if (selected < 0) selected = points.length - 1;
      let nextIndex = selected + direction;
      while (nextIndex >= 0 && nextIndex < points.length && !current.data.exact.has(points[nextIndex]!.time)) nextIndex += direction;
      const point = points[nextIndex >= 0 && nextIndex < points.length ? nextIndex : selected]!;
      const time = point.time;
      const bar = current.data.exact.get(time);
      if (!bar) return;
      current.chart.setCrosshairPosition(current.data.priceScale.coordinate(bar.close), time, current.price);
      setCursor({ identity: query.identity, time, keyboard: true });
      const index = current.times.indexOf(time);
      if (range && (index < range.from || index > range.to)) {
        current.navigating = false;
        current.viewport = undefined;
        const half = (range.to - range.from) / 2;
        following.current = false; setFollow(false);
        current.chart.timeScale().setVisibleLogicalRange({ from: index - half, to: index + half });
      }
    } else if (event.key === '+' || event.key === '=') { event.preventDefault(); zoom(0.8); }
    else if (event.key === '-') { event.preventDefault(); zoom(1.25); }
    else if (event.key === 'Home' || event.key.toLowerCase() === 'f') { event.preventDefault(); fit(); }
    else if (event.key === 'End' || event.key.toLowerCase() === 'l') { event.preventDefault(); latest(); }
    else if (event.key === 'Escape') { event.preventDefault(); current.chart.clearCrosshairPosition(); setCursor(null); }
  };
  const stateTitle = prepared.error ? 'Unsupported chart precision' : query.blockedReason ? 'Candle source not available for this selection'
    : query.loading && !data ? 'Loading candle history' : query.error && !data ? 'Candle request failed'
      : !query.usable && !data ? source === 'venue_ohlcv' ? 'Waiting for the selected native instrument' : 'Waiting for the selected native trade cohort'
        : data?.status === 'unavailable' ? 'Candle history unavailable' : 'No candles in available history';
  const status = query.blockedReason ? 'Selection unavailable' : query.stale ? 'Stale snapshot' : query.paused ? plotOffscreen ? 'Offscreen · updates paused' : 'Updates paused'
    : query.historyLimitReached ? 'History cap · growth paused' : query.loading ? 'Refreshing'
      : data?.status === 'ready' ? `Polling · ${Math.max(5000, data.history?.poll_interval_ms ?? 5000) / 1000}s` : data?.status === 'unavailable' ? 'Unavailable' : data?.status === 'empty' ? 'Empty history' : 'Waiting';
  const reasons = data?.reasons.map(traderReason).join(' · ');
  const volumeUnit = readoutHistory?.volume_unit === 'base' ? instrument?.base.ticker ?? 'base' : readoutHistory?.volume_unit ?? data?.volume_unit ?? '';
  const quoteAssets = readoutHistory?.quote_asset_ids ?? [];
  const quoteLabel = quoteAssets.length > 1 ? `Indicative · ${quoteAssets.join(' + ')} · no conversion`
    : quoteAssets.length === 1 ? `Native ${instrument && quoteAssets[0] === instrument.quote.asset_id ? instrument.quote.ticker : quoteAssets[0]}`
      : 'Quote unit unavailable';
  const pageCount = Math.max(1, Math.ceil(candles.length / 50));
  const currentPage = Math.min(tablePage, pageCount - 1);
  const tableCandles = tableOpen ? candles.slice(Math.max(0, candles.length - (currentPage + 1) * 50), candles.length - currentPage * 50) : EMPTY_CANDLES;
  const sourceLabel = source === 'session_trades' ? 'Observed flow · partial retained trades' : 'Ticker history · primary instrument';
  const priceCoverage = !candles.length ? 'No price coverage' : [
    query.stale ? 'Stale · prior price' : horizon.last?.closed ? 'Prior closed bar' : 'Forming bar',
    data?.partial ? 'partial coverage' : null,
    data?.retention?.truncated || data?.history?.state === 'limited' || query.historyLimitReached ? 'limited history' : null,
  ].filter(Boolean).join(' · ');
  return <section className={`price-chart${maximized ? ' price-chart--maximized' : ''}`} data-display-live={displayLive || undefined} data-testid="price-chart" data-pane="price" data-presentation-active={presenting} data-interval={interval} data-source={source} data-presented-source={data?.source ?? ''} data-presented-scope={data?.scope ?? ''} data-presented-interval={data?.interval ?? ''} data-presented-generation={data?.generation ?? ''} data-presented-instrument={data?.instrument_id ?? ''} data-presented-session={data?.session_id ?? ''} data-positioning={!showPositioning ? 'off' : positioning.data?.status ?? (positioning.error ? 'error' : 'loading')} data-positioning-instrument={positioningSeries?.instrument_id ?? ''} data-inspection={inspection} data-inspected-start-ns={inspected?.start_ns ?? ''} hidden={!active} aria-label="Price action">
    <header className="price-chart__heading">
      <div className="price-chart__market">
        <strong className="price-chart__identity">{instrument?.native_symbol ?? 'Market'} <span>· {interval}</span></strong>
        <span className="price-chart__origin">
          <span>{source === 'session_trades' && frame?.source.synthetic ? 'Synthetic · ' : ''}{source === 'session_trades' ? 'Observed trades · receive UTC' : 'Ticker history · exchange UTC'}{source === 'venue_ohlcv' && frame?.source.mode !== 'live' ? ' · not replay' : ''}</span>
          <strong className="price-chart__coverage">{priceCoverage}</strong>
          <span className={`price-chart__status${query.stale ? ' is-stale' : ''}`} role="status">{displayLive && 'Candles · '}{status}</span>
        </span>
      </div>
      <div className="price-chart__desk-actions" role="group" aria-label="Native evidence inspection">
        {onInspectNative && <button type="button" aria-label="Inspect 2D resting + prints" onClick={onInspectNative}>Liquidity</button>}
        <button type="button" aria-label="Inspect retained print" disabled={!prints.last} onClick={() => { if (prints.last) setPrintSelection({ scope: nativeScope, key: JSON.stringify([prints.last.stream_id, prints.last.trade.dedup_key]) }); setEvidenceOpen(true); setPrintOpen(true); }}>Print</button>
        <button type="button" onClick={onMaximize} aria-label={maximized ? 'Restore price chart' : 'Maximize price chart'}>{maximized ? 'Restore' : 'Expand'}</button>
      </div>
    </header>
    <div className="price-chart__stage">
    <ChartStrip className="price-chart__toolbar" label="Price controls">
      {plotOffscreen && <button type="button" className="price-chart__reveal" aria-controls={plotId} title="Scroll to the plot. Updates resume only while the chart is visible." onClick={() => {
        plot.current?.scrollIntoView({ block: 'center', inline: 'nearest' });
        plot.current?.focus({ preventScroll: true });
      }}>View chart</button>}
      <div className="price-chart__view-actions price-chart__modes" role="group" aria-label="Candle source">
        <button type="button" aria-pressed={preferences.source === 'auto'} onClick={() => onPreferencesChange({ source: 'auto' })}>Auto source</button>
        <button type="button" data-candle-source="session_trades" aria-pressed={preferences.source === 'session_trades'} onClick={() => onPreferencesChange({ source: 'session_trades' })}>Session trades</button>
        <button type="button" aria-pressed={preferences.source === 'venue_ohlcv'} onClick={() => onPreferencesChange({ source: 'venue_ohlcv' })}>Venue history</button>
      </div>
      <button type="button" data-price-study="delta" aria-pressed={showFlow} disabled={source !== 'session_trades'} title={source === 'session_trades' ? 'Partial retained trade delta on the price receive-time axis; unknown side stays empty' : 'Native trade delta cannot share the exchange-time axis'} onClick={() => setFlowEnabled(value => !value)}>Trade delta</button>
      <div className="price-chart__view-actions price-chart__viewport" role="group" aria-label="Candle viewport">
        <div className="price-chart__view-actions price-chart__modes" role="group" aria-label="Price scale">
          <button type="button" aria-pressed={preferences.autoScale} onClick={() => onPreferencesChange({ autoScale: !preferences.autoScale })}>Auto scale</button>
          <button type="button" aria-pressed={preferences.scale === 'log'} onClick={() => onPreferencesChange({ scale: preferences.scale === 'log' ? 'linear' : 'log' })}>{preferences.scale === 'log' ? 'Log' : 'Linear'}</button>
        </div>
        <div className="price-chart__view-actions price-chart__commands">
          <button type="button" onClick={fit} disabled={!candles.length || !!prepared.error}>Fit</button>
          <button type="button" className={follow ? 'is-following' : ''} onClick={latest} disabled={!candles.length} aria-pressed={follow}>{query.historyLimitReached ? 'Latest / reset' : 'Latest'}</button>
        </div>
        <label className="price-chart__margin">Margin <input aria-label="Chart right margin in bars" type="number" min={0} max={50} step={1} value={preferences.rightOffset} onChange={event => { const value = event.currentTarget.valueAsNumber; if (Number.isFinite(value)) onPreferencesChange({ rightOffset: Math.max(0, Math.min(50, value)) }); }} /></label>
        <button type="button" data-price-study="positioning" aria-pressed={showPositioning} disabled={source !== 'session_trades'} title={source === 'session_trades' ? 'Observed receive-time context; drag separators to resize panes' : 'Observed positioning cannot share the exchange-time axis'} onClick={() => onPreferencesChange({ positioning: !preferences.positioning })}>OI &amp; funding</button>
      </div>
    </ChartStrip>
    <ChartStrip className={`price-chart__legend price-chart__legend--${direction}`} label="Exact candle readout; scroll horizontally for all values" live={currentCursor?.keyboard ? 'polite' : 'off'}>
      {inspected ? <><strong className="price-chart__inspection">{inspection === 'latest' ? 'Latest' : inspection === 'historical' ? 'Historical selection' : 'Selected latest'}</strong><dl>{(['open', 'high', 'low', 'close'] as const).map(field => <div key={field} className={`price-chart__value price-chart__value--${field}`}><dt>{field[0]!.toUpperCase()}</dt><dd title={inspected[field]}>{formatDisplayDecimal(inspected[field], precision.price)}</dd></div>)}<div className="price-chart__volume"><dt>Vol</dt><dd title={`${inspected.volume} ${volumeUnit}`}>{formatDisplayDecimal(inspected.volume, precision.quantity)} <small>{volumeUnit}</small></dd></div></dl><span className="price-chart__bar-time" title={`Exact bucket [${inspected.start_ns}, ${inspected.end_ns}) ns`}>{candleDate(inspected.start_ns, true)}</span><span className="price-chart__quote">{quoteLabel}</span><span className={`price-chart__bar-state${inspected.closed ? '' : ' is-active'}`} title="Closed means the bucket ended, not guaranteed complete coverage">{inspected.closed ? 'Closed bar' : 'Active bar'}</span></> : <span>{currentCursor ? 'No candle at this timestamp · gaps stay empty' : 'Exact OHLC and volume from the selected source'}</span>}
    </ChartStrip>
    <div className="price-chart__plot-frame">
      <div className="price-chart__plot" id={plotId} ref={plot} tabIndex={0} role="group" aria-label="Price action chart" aria-describedby={helpId} onKeyDown={keyboard}
        onPointerDownCapture={() => { if (surface.current) surface.current.navigating = true; }}
        onPointerMoveCapture={event => { if (surface.current && event.buttons === 1) surface.current.navigating = true; }}
        onPointerUp={() => { const autoScale = surface.current?.price.priceScale().options().autoScale; if (autoScale !== undefined && autoScale !== preferences.autoScale) onPreferencesChange({ autoScale }); }}
        onWheelCapture={() => { if (surface.current) surface.current.navigating = true; }} />
      {(!candles.length || prepared.error) && <div className="price-chart__empty" role="status"><h3>{stateTitle}</h3><p>{prepared.error || query.blockedReason || query.error ? traderReason(prepared.error ?? query.blockedReason ?? query.error!) : reasons || 'No synthetic candles or substituted venue history.'}</p>{prepared.error ? <p>Exact values remain available in the table below.{preferences.scale === 'log' && <button type="button" onClick={() => onPreferencesChange({ scale: 'linear' })}>Use Linear</button>}</p> : !query.loading && query.usable && <button type="button" onClick={query.retry}>Retry candles</button>}</div>}
      {query.olderLoading && <span className="price-chart__loading" role="status">Loading older history…</span>}
    </div>
    {(showPositioning || showFlow) && <div className="price-chart__studies">
    {showPositioning && <ChartStrip as="dl" className="price-chart__positioning" label="Open interest and funding at the inspected time">
      <div className="price-chart__interest"><dt>OI</dt><dd title={inspectedPositioning?.open_interest ? `O ${inspectedPositioning.open_interest.open} · H ${inspectedPositioning.open_interest.high} · L ${inspectedPositioning.open_interest.low} · C ${inspectedPositioning.open_interest.close}` : undefined}>{formatDisplayDecimal(inspectedPositioning?.open_interest?.close, precision.quantity)} <small>{readoutPositioning?.open_interest_unit}</small>{inspectedPositioning?.open_interest && <small title={`Exact change ${inspectedPositioning.open_interest.change}`}> Δ {formatDisplayDecimal(signedNative(inspectedPositioning.open_interest.change), precision.quantity)}</small>}</dd></div>
      <div className="price-chart__funding"><dt>Funding</dt><dd title={inspectedPositioning?.funding_interval_ns ? `Interval ${inspectedPositioning.funding_interval_ns} ns · exact rate ${inspectedPositioning.funding_rate}` : 'Funding interval unknown'}>{signedNative(inspectedPositioning?.funding_rate) ?? '—'} <small>{inspectedPositioning ? fundingIntervalLabel([inspectedPositioning]) : 'not observed'}</small></dd></div>
      <div><dt>Source</dt><dd>{readoutPositioning ? `${venueLabel(readoutPositioning.venue)} ${readoutPositioning.native_symbol} · ${readoutPositioning.relation === 'selected' ? 'selected instrument' : 'related perpetual, not the selected instrument'} · projected receive time UTC` : positioning.error ? traderReason(positioning.error) : positioning.data ? 'No observed positioning for this selection' : 'Waiting for observed context'}</dd></div>
      {(!context.value?.interest.length || !context.value.funding.length) && <div><dd>{!context.value?.interest.length && 'OI not observed. '}{!context.value?.funding.length && 'Funding not observed. '}No empty panes reserved.</dd></div>}
      {context.error && <div><dd>{traderReason(context.error)}</dd></div>}
    </ChartStrip>}
    {showFlow && <ChartStrip as="dl" className="price-chart__positioning price-chart__flow" label="Trade delta at the inspected time" live={currentCursor?.keyboard ? 'polite' : 'off'}>
      {flow.error && <div><dd>{flow.error}</dd></div>}
      <div><dt>Trade delta</dt><dd title={inspectedFlow?.delta_base ?? undefined}>{signedNative(inspectedFlow?.delta_base) ?? '—'} <small>{instrument?.base.ticker ?? 'base'}</small></dd></div>
      {inspectedFlow ? <>
        <div><dt>Unknown</dt><dd title={inspectedFlow.unknown_base}>{inspectedFlow.unknown_base} <small>{instrument?.base.ticker ?? 'base'}</small></dd></div>
        <div><dd className={inspectedFlow.delta_base === null ? 'price-chart__withheld' : undefined}>{inspectedFlow.delta_base === null ? 'Unknown-side mass · delta unavailable' : 'Buy − sell · observed buckets only'}</dd></div>
        <div><dt>Buy</dt><dd title={inspectedFlow.buy_base}>{inspectedFlow.buy_base} <small>{instrument?.base.ticker ?? 'base'}</small></dd></div>
        <div><dt>Sell</dt><dd title={inspectedFlow.sell_base}>{inspectedFlow.sell_base} <small>{instrument?.base.ticker ?? 'base'}</small></dd></div>
      </> : <div><dd>{flowPrecisionUnavailable ? 'Native decimal precision prevents exact flow for this bar' : inspected ? 'No attributed trade evidence for this bar' : 'No observed bar at this time'} · not zero</dd></div>}
      <div><dd>Partial retained trades · not the full tape</dd></div>
    </ChartStrip>}
    </div>}
    </div>
    {displayLive && <div className="price-chart__display-rail">
      <button type="button" aria-expanded={evidenceOpen} aria-controls={evidenceId} onClick={() => setEvidenceOpen(value => !value)}>History &amp; details</button>
      <span className="price-chart__retained-status" title="Loaded candle bars and retained actual prints are independent evidence; neither count establishes freshness.">{candles.length} bars · {prints.count} retained prints</span>
      <span className="price-chart__axis-clock">UTC axis</span>
      <a className="price-chart__attribution" href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">Charts by TradingView</a>
    </div>}
    <div className="price-chart__secondary" id={evidenceId} hidden={displayLive && !evidenceOpen} role="region" aria-label="Price history and evidence details" tabIndex={0}>
    {source === 'venue_ohlcv' && frame && frame.source.mode !== 'live' && <div className="price-chart__warning" role="status">Current external venue history is not replay evidence. Exchange-time ticker history is separate from replay receive-time flow.</div>}
    <div className="price-chart__evidence-rail" role="group" aria-label="Price and native evidence">
    <ChartStrip className="price-chart__horizon" label="Price range and retained context">
      <strong>{source === 'venue_ohlcv' ? 'Venue ticker history' : 'Observed session trades'} · {data?.instrument_ids.join(' + ') || frame?.selection.instrument_id || 'No selection'}</strong>
      <span>{horizon.start !== null && horizon.end !== null ? `Price ${candleDate(horizon.start, true)} — ${candleDate(horizon.end, true)}` : 'Price coverage not available'} · {source === 'venue_ohlcv' ? 'exchange time' : 'projected receive time'}</span>
      <span>{horizon.gaps} missing spans · {data?.retention?.truncated || data?.history?.state === 'limited' || query.historyLimitReached ? 'truncated' : data?.partial ? 'partial' : 'bounded history'} · {horizon.last ? horizon.last.closed ? 'last bar closed, completeness not implied' : 'last bar forming' : 'no bar'}</span>
      <button type="button" disabled={!candles.length || !!prepared.error} onClick={() => focusHorizon(900)}>15m focus</button>
      <button type="button" disabled={horizon.span < 3_600_000_000_000n || !!prepared.error} onClick={() => focusHorizon(3600)}>Retained hour</button>
      <button type="button" disabled={horizon.span < 86_400_000_000_000n || !!prepared.error} title="Only loaded history; missing intervals remain missing. No day is manufactured or fetched by this control." onClick={() => focusHorizon(86400)}>Retained day</button>
    </ChartStrip>
    <ChartStrip className="price-chart__horizon" label="Native observation horizons">
      <span>Resting: {nativeBook ? `received sample ${candleDate(nativeBook.asof.receive_wall_ns, true)}` : 'no native book sample'} · no earlier depth established here</span>
      <span>Executed: {prints.first ? `${prints.count} retained actual prints since ${candleDate(prints.first.asof.receive_wall_ns, true)}` : evidence.emptyTape} · receive time, not ticker volume</span>
      <span>Last eligible rolling flow: {evidence.metric ? rollingFlowLabel(evidence.metric) : 'none retained'}{!evidence.accepted && <> · Latest window unavailable: {evidence.reason.split(' · ').map(reason => reason.includes(' ') ? reason : traderReason(reason)).join(' · ')}</>}</span>
    </ChartStrip>
    </div>
    {query.stale && <div className="price-chart__warning" role="status"><span>{query.error ? `Refresh failed · retained candles are stale. ${traderReason(query.error)}` : !connected ? 'Market connection interrupted · retained candles are stale.' : !query.usable ? 'Session evidence unavailable · retained candles are stale.' : `No successful refresh for ${query.ageSeconds}s · retained candles are stale.`}</span><button type="button" onClick={query.retry}>Retry candles</button></div>}
    {query.olderError && <div className="price-chart__warning" role="status"><span>Older history request failed · {traderReason(query.olderError)}</span><button type="button" onClick={query.loadOlder}>Retry older history</button></div>}
    <footer className="price-chart__footer">
      <div className="price-chart__source-summary">
        <strong>{sourceLabel}</strong>
        <span>{source === 'session_trades' ? 'Projected receive time · UTC' : 'Exchange time · UTC'}</span>
        {!data && <span role="status">Awaiting source coverage</span>}
        {data?.partial && <span className="price-chart__coverage" role="status">Partial coverage</span>}
        {candles.length > 0 && candles.length < 20 && <span className="price-chart__coverage" role="status">
          {candles.length === 1 && frame?.source.mode === 'demo' && frame.status === 'paused' && source === 'session_trades'
            ? 'One observed bar · try 1m, then Play or Seek' : `Sparse · ${candles.length} ${candles.length === 1 ? 'bucket' : 'buckets'}`}
        </span>}
        {candles.length >= 20 && <span role="status">{candles.length} loaded bars</span>}
        {data?.history && <span role="status">History: {data.history.state.replace(/_/g, ' ')}{data.history.pagination === 'recent_only' && ' · recent only'}</span>}
        {query.historyLimitReached && <span className="price-chart__coverage" role="status">10,000-bar cap · growth paused</span>}
      </div>
      <span id={helpId}>←/→ inspect · Shift pan · +/− zoom · F fit · L latest</span>
      {displayOnly && source === 'venue_ohlcv' ? <span className="price-chart__paging-policy"><button type="button" disabled title="Display only uses the available recent candle window; older provider paging is unavailable.">Load older history</button> Display only · older provider paging unavailable; loaded bars remain navigable.</span>
        : query.hasMore && <button type="button" onClick={query.loadOlder} disabled={query.olderLoading}>{query.olderLoading ? 'Loading older history…' : 'Load older history'}</button>}
      {query.historyLimitReached && <button type="button" onClick={latest} title="Discards loaded history and requests a recent page">Latest / reset</button>}
      <details ref={printDetails} className="price-chart__details" open={printOpen} onToggle={event => setPrintOpen(event.currentTarget.open)}><summary>Retained actual print · independent receive clock</summary>
        {printOpen && <>
          <p>Current book: {nativeBook ? candleDate(nativeBook.asof.receive_wall_ns, true) : 'none'}. Inspecting a print does not seek replay or time-join exchange OHLCV to received depth. No resting persistence beyond its sample; disappearing size is not a known fill or cancellation.</p>
          <label>Retained execution <select aria-label="Retained actual print" value={selectedPrint ? JSON.stringify([selectedPrint.stream_id, selectedPrint.trade.dedup_key]) : ''} onChange={event => setPrintSelection({ scope: nativeScope, key: event.target.value })}>
            <option value="" disabled>{prints.count ? 'Print no longer retained; select an actual execution' : 'No actual prints retained'}</option>
            {nativeTape?.filter(print => !print.trade.is_subscription_history).map(print => <option key={JSON.stringify([print.stream_id, print.trade.dedup_key])} value={JSON.stringify([print.stream_id, print.trade.dedup_key])}>{candleDate(print.asof.receive_wall_ns, true)} · {print.trade.price} · {print.trade.quantity} {print.trade.quantity_unit}</option>)}
          </select></label>
          {selectedPrint ? <dl className="price-chart__print">
            <dt>Exact price / native size</dt><dd>{selectedPrint.trade.price} / {selectedPrint.trade.quantity} {selectedPrint.trade.quantity_unit}</dd>
            <dt>Base size / aggressor</dt><dd>{selectedPrint.base_quantity ?? 'Unknown'} / {selectedPrint.trade.taker_side === 'buy' || selectedPrint.trade.taker_side === 'sell' ? selectedPrint.trade.taker_side : 'Unknown'} · {selectedPrint.trade.side_provenance}</dd>
            <dt>Inspected receive / exchange UTC</dt><dd>{candleDate(selectedPrint.asof.receive_wall_ns, true)} / {selectedPrint.asof.exchange_event_wall_ns ? candleDate(selectedPrint.asof.exchange_event_wall_ns, true) : 'Unknown'}</dd>
            <dt>Exact receive / exchange ns</dt><dd>{selectedPrint.asof.receive_wall_ns} / {selectedPrint.asof.exchange_event_wall_ns ?? 'Unknown'}</dd>
            <dt>Receive monotonic / clock</dt><dd>{selectedPrint.asof.receive_mono_ns} / {selectedPrint.asof.clock_id}</dd>
            <dt>Source / print</dt><dd>{selectedPrint.stream_id} / {selectedPrint.trade.trade_id ?? selectedPrint.trade.dedup_key}</dd>
          </dl> : <p>No retained execution selected. OHLCV cannot supply individual prints or unknown-side volume.</p>}
        </>}
      </details>
      <details className="price-chart__details" onToggle={event => setTableOpen(event.currentTarget.open)}><summary>Exact candle data</summary>
        {tableOpen && <><div className="price-chart__table-nav"><button type="button" disabled={currentPage === pageCount - 1} onClick={() => setTablePage(currentPage + 1)}>Older rows</button><span>Page {currentPage + 1} / {pageCount} · {candles.length} loaded bars</span><button type="button" disabled={currentPage === 0} onClick={() => setTablePage(currentPage - 1)}>Newer rows</button></div>
        <div className="price-chart__table-scroll"><table><caption>{sourceLabel} · exact original decimal strings and nanosecond boundaries</caption><thead><tr>{['Start ns (UTC)', 'End ns', 'Open', 'High', 'Low', 'Close', `Volume (${data?.volume_unit === 'base' ? instrument?.base.ticker ?? 'base' : data?.volume_unit ?? ''})`, 'Bucket'].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead><tbody>{tableCandles.map(bar => <tr key={bar.start_ns}><th scope="row" title={candleDate(bar.start_ns, true)}>{bar.start_ns}</th><td>{bar.end_ns}</td><td>{bar.open}</td><td>{bar.high}</td><td>{bar.low}</td><td>{bar.close}</td><td>{bar.volume}</td><td>{bar.closed ? 'Closed' : 'Forming'}</td></tr>)}</tbody></table></div></>}
      </details>
      <details className="price-chart__details" onToggle={event => setProvenanceOpen(event.currentTarget.open)}><summary>Chart help &amp; provenance</summary>
        {provenanceOpen && <>
        {inspected && readoutHistory && <div className="price-chart__selected-evidence">
          <strong>{inspection === 'latest' ? 'Latest' : 'Selected'} exact evidence</strong>
          <p>Close {inspected.close} · {quoteLabel}. O {inspected.open} · H {inspected.high} · L {inspected.low}. Volume {inspected.volume} {volumeUnit}.</p>
          <p>Bucket [{inspected.start_ns}, {inspected.end_ns}) ns · {readoutHistory.time_basis} · {readoutHistory.interval} · {inspected.closed ? 'closed, not guaranteed complete' : 'forming'}.</p>
          <p>Cohort {readoutHistory.instrument_ids.join(', ')} · {readoutHistory.scope}. Source {readoutHistory.source_identity} · session {readoutHistory.session_id} · generation {readoutHistory.generation}.</p>
          <p>Coverage {readoutHistory.coverage_start_ns ?? 'unknown'} — {readoutHistory.coverage_end_ns ?? 'unknown'} ns · {readoutHistory.partial ? 'partial' : 'no partial flag'}{readoutHistory.highwater !== undefined && ` · admitted source highwater ${readoutHistory.highwater}`}.</p>
          {readout?.positioning && <p>Positioning source {readout.positioning.source_identity} · admitted highwater {readout.positioning.highwater} · independently queried; not an atomic candle snapshot.{inspectedPositioning && ` Inspected interval [${inspectedPositioning.start_ns}, ${inspectedPositioning.end_ns}) ns; funding ${signedNative(inspectedPositioning.funding_rate) ?? 'not observed'} per ${inspectedPositioning.funding_interval_ns ?? 'unknown'} ns; OI ${inspectedPositioning.open_interest?.close ?? 'not observed'} ${readoutPositioning?.open_interest_unit ?? 'unit unavailable'}.`}</p>}
        </div>}
        {data && <p>{data.scope === 'aggregate' ? 'Aggregate' : 'Primary'} · {data.venue_label.split(' + ').map(venueLabel).join(' + ')} · {data.instrument_ids.length} instrument(s).</p>}
        {candles.length > 0 && candles.length < 20 && <p className="price-chart__coverage">Sparse coverage · {candles.length} observed buckets. Gaps are not filled; bar widths are bounded.</p>}
        {data?.partial && <p className="price-chart__coverage">Partial coverage · closed bars do not guarantee complete history.</p>}
        {query.historyLimitReached && <p className="price-chart__coverage">10,000-bar memory limit reached. Growth is paused; visible history is retained. Latest / reset discards loaded history and requests a recent page.</p>}
        {data?.history && <p>History: {data.history.state.replace(/_/g, ' ')} · {data.history.pagination === 'recent_only' ? 'provider recent window only' : 'time pagination'} · polling every {data.history.poll_interval_ms / 1000}s.</p>}
        {reasons && <p className="price-chart__coverage">{reasons}</p>}
        {data && <><p>Source {data.source_identity} · {frame?.source.mode} · session {data.session_id} · generation {data.generation}. Selected instruments: {data.instrument_ids.join(', ')}. Quote assets: {data.quote_asset_ids.join(', ')}.{data.quote_asset_ids.length > 1 && ' Cross-quote aggregate is indicative only; no currency conversion or financial use.'}</p><p>Supported intervals: {data.supported_intervals.join(', ') || 'none'}. Use the global timeframe control.</p></>}
        {data?.coverage_start_ns && data.coverage_end_ns && <p>Coverage {candleDate(data.coverage_start_ns, true)} — {candleDate(data.coverage_end_ns, true)}.</p>}
        {data && <p title={`Exact timestamp: ${data.fetched_at_ns} ns`}>{data.source === 'session_trades' ? 'Source clock' : 'Fetched'} {candleDate(data.fetched_at_ns, true)}. {query.receivedAt !== null && `Checked ${new Date(query.receivedAt).toISOString()} · ${query.ageSeconds}s ago.`}</p>}
        {!!data?.missing_instrument_ids?.length && <p>Missing observed trade history: {data.missing_instrument_ids.join(', ')}.</p>}
        {data?.bucket_alignment && <p>Bucket alignment: {data.bucket_alignment.replace(/_/g, ' ')}.</p>}
        {data?.retention && <p>Session retention: {data.retention.retained_trades} / {data.retention.max_trades} trades; {data.retention.retained_bytes} / {data.retention.max_bytes} bytes. {data.retention.truncated ? 'Older history retired; bars can contain only retained trades.' : 'Bounded observations, not complete venue history.'}</p>}
        {showPositioning && positioning.data && <p>Positioning is venue-reported context, not executable or paper-funding evidence. Points are discrete observations, not carried forward. Drag pane separators to resize. {positioningSeries && `Retained ${positioningSeries.retention.retained_minutes} / ${positioningSeries.retention.max_minutes} one-minute observations; OI units: ${positioningSeries.open_interest_unit_provenance.replace(/_/g, ' ')}.`} {positioning.data.reasons.join(' · ')}</p>}
        <p>Drag / pinch / wheel to navigate · drag price scale (Auto off) · ← → inspect · Shift + ← → pan · + / − zoom · F fit · L latest · Esc clear. Exchange-time price cursors are separate from observed liquidity cursors.</p>
        <p>Precision is display-only; native values stay in titles and exact disclosures.</p>
        <p>Detached history keeps candle pixel spacing when price or volume labels resize an axis; the right edge may show fewer bars. Keyboard inspection stays on its selected timestamp through resize and theme changes; moving the pointer takes over inspection. Exact OHLCV remains unchanged; axis labels are not shortened to stabilize layout.</p>
        <p>Chart drawing and history requests pause when the plot is offscreen or the document is hidden. Use View chart to scroll to the plot and resume visible updates; the selected source, viewport, pane sizes and exact readout are retained.</p>
        </>}
      </details>
      {!displayLive && <a className="price-chart__attribution" href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">Charts by TradingView</a>}
    </footer>
    </div>
  </section>;
}
