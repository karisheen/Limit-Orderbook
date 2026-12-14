import { useEffect, useMemo, useRef, useState } from 'react';
import { CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineStyle, createChart } from 'lightweight-charts';
import type { IChartApi, ISeriesApi, MouseEventParams, Time } from 'lightweight-charts';
import { latestLogicalRange, priceSeriesData, seriesUpdate } from '../price-series';
import type { PriceSeriesData } from '../price-series';
import { DEFAULT_THEME, THEMES } from '../orderflow/lib/theme';
import type { Theme, ThemeTokens } from '../orderflow/lib/theme';
import type { StudyView } from './study-model';
import './study-chart.css';

interface Palette { background: string; muted: string; grid: string; border: string; up: string; down: string; font: string }
interface Surface { identity: string; chart: IChartApi; price: ISeriesApi<'Candlestick'>; volume: ISeriesApi<'Histogram'>; data: PriceSeriesData | null; following: boolean }

function paletteAt(node: HTMLElement): Palette {
  const style = getComputedStyle(node);
  const fallback = THEMES[(node.closest('[data-theme]')?.getAttribute('data-theme') ?? DEFAULT_THEME) as Theme] ?? THEMES[DEFAULT_THEME];
  const token = (name: keyof ThemeTokens) => style.getPropertyValue(name).trim() || fallback[name];
  return {
    background: token('--bg-chart'),
    muted: token('--text-secondary'), grid: token('--grid'), border: token('--border'),
    up: token('--buy'), down: token('--sell'),
    font: style.getPropertyValue('--font-mono').trim() || 'ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace',
  };
}

function utc(ns: string): string {
  return new Date(Number(BigInt(ns) / 1_000_000n)).toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
}

/** Publisher OHLCV is exchange-time history, independently of the sampled book and crossed fills. */
export function StudyChart({ view }: { view: StudyView }) {
  const plot = useRef<HTMLDivElement>(null);
  const surface = useRef<Surface | null>(null);
  const previous = useRef<{ identity: string; data: PriceSeriesData } | null>(null);
  const [palette, setPalette] = useState<Palette | null>(null);
  const [cursor, setCursor] = useState<{ identity: string; time: number } | null>(null);
  const identity = view.market.symbol;
  const last = view.candles[view.candles.length - 1];
  // Clock ticks with no newly closed minute keep the prepared series and the user's viewport untouched.
  const prepared = useMemo(() => {
    if (!palette || !view.candles.length) return { data: null, error: null };
    try {
      return { data: priceSeriesData(view.candles, {
        previous: previous.current?.identity === identity ? previous.current.data : undefined,
        up: palette.up, down: palette.down,
      }), error: null };
    } catch (error) {
      return { data: null, error: error instanceof Error ? error.message : 'Chart precision unavailable' };
    }
    // The model reuses the same candle prefix across clock ticks within a minute.
  }, [identity, view.candles, palette]);

  useEffect(() => {
    const node = plot.current;
    if (!node) return;
    const colors = paletteAt(node);
    setPalette(colors);
    const chart = createChart(node, {
      width: Math.max(1, node.clientWidth), height: Math.max(1, node.clientHeight),
      layout: { background: { type: ColorType.Solid, color: colors.background }, textColor: colors.muted,
        fontFamily: colors.font, fontSize: 12, attributionLogo: true },
      grid: { vertLines: { color: colors.grid }, horzLines: { color: colors.grid } },
      crosshair: { mode: CrosshairMode.Normal, vertLine: { color: colors.muted, style: LineStyle.Solid },
        horzLine: { color: colors.muted, style: LineStyle.Solid } },
      rightPriceScale: { borderColor: colors.border, minimumWidth: 76 },
      timeScale: { borderColor: colors.border, timeVisible: true, secondsVisible: false,
        rightOffset: 4, minBarSpacing: 2, maxBarSpacing: 32, shiftVisibleRangeOnNewBar: false },
      localization: { locale: 'en-GB', timeFormatter: (time: Time) => typeof time === 'number'
        ? `${new Date(time * 1000).toISOString().replace('T', ' ').slice(0, 16)} UTC` : String(time) },
    });
    const price = chart.addSeries(CandlestickSeries, {
      upColor: colors.up, downColor: colors.down, wickUpColor: colors.up, wickDownColor: colors.down,
      borderUpColor: colors.up, borderDownColor: colors.down, borderVisible: false,
    });
    const volume = chart.addSeries(HistogramSeries, {
      title: `Volume · ${identity}`, lastValueVisible: false, priceLineVisible: false, base: 0,
    }, 1);
    chart.panes()[0]!.setStretchFactor(5);
    chart.panes()[1]!.setStretchFactor(1);
    const current: Surface = { identity, chart, price, volume, data: null, following: true };
    surface.current = current;
    const crosshair = (event: MouseEventParams) => {
      if (surface.current !== current) return;
      const time = typeof event.time === 'number' ? event.time : null;
      setCursor(value => value?.identity === identity && value.time === time ? value
        : time === null ? null : { identity, time });
    };
    chart.subscribeCrosshairMove(crosshair);
    let frame = 0;
    const resize = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (node.clientWidth && node.clientHeight) chart.resize(node.clientWidth, node.clientHeight);
      });
    });
    resize.observe(node);
    const theme = new MutationObserver(() => {
      const next = paletteAt(node);
      chart.applyOptions({
        layout: { background: { type: ColorType.Solid, color: next.background }, textColor: next.muted, fontFamily: next.font },
        grid: { vertLines: { color: next.grid }, horzLines: { color: next.grid } },
        crosshair: { vertLine: { color: next.muted }, horzLine: { color: next.muted } },
        rightPriceScale: { borderColor: next.border }, timeScale: { borderColor: next.border },
      });
      price.applyOptions({ upColor: next.up, downColor: next.down, wickUpColor: next.up, wickDownColor: next.down,
        borderUpColor: next.up, borderDownColor: next.down });
      setPalette(value => value && (Object.keys(next) as (keyof Palette)[]).every(key => value[key] === next[key]) ? value : next);
    });
    for (let ancestor: HTMLElement | null = node; ancestor; ancestor = ancestor.parentElement) {
      theme.observe(ancestor, { attributes: true, attributeFilter: ['class', 'style', 'data-theme'] });
    }
    return () => {
      resize.disconnect(); theme.disconnect(); cancelAnimationFrame(frame);
      chart.unsubscribeCrosshairMove(crosshair);
      chart.remove();
      if (surface.current === current) surface.current = null;
    };
  }, [identity]);

  useEffect(() => {
    const current = surface.current;
    if (!current || current.identity !== identity) return;
    const { chart, price, volume } = current;
    const next = prepared.data;
    if (!next) {
      price.setData([]); volume.setData([]);
      current.data = null;
      return;
    }
    const old = current.data;
    const scale = chart.timeScale();
    const range = scale.getVisibleLogicalRange();
    price.applyOptions({ priceFormat: { type: 'custom', formatter: next.priceScale.format,
      minMove: next.priceScale.minMove, base: next.priceScale.base } });
    volume.applyOptions({ priceFormat: { type: 'custom', formatter: next.volumeScale.format,
      minMove: next.volumeScale.minMove, base: next.volumeScale.base } });
    const prices = seriesUpdate(old?.prices ?? [], next.prices);
    if (prices.reset || old?.priceScale.key !== next.priceScale.key) price.setData(next.prices);
    else for (const update of prices.updates) price.update({ ...update.point }, update.historical);
    const volumes = seriesUpdate(old?.volumes ?? [], next.volumes);
    if (volumes.reset || old?.volumeScale.key !== next.volumeScale.key) volume.setData(next.volumes);
    else for (const update of volumes.updates) volume.update({ ...update.point }, update.historical);
    current.data = next;
    previous.current = { identity, data: next };
    if (!old) {
      scale.setVisibleLogicalRange(latestLogicalRange(next.prices.length, scale.width() || plot.current?.clientWidth || 900, 4));
    } else if (range) {
      const width = range.to - range.from;
      const right = next.prices.length - 1 + 4;
      if (current.following || range.to > right) scale.setVisibleLogicalRange({ from: right - width, to: right });
    }
    setCursor(value => value?.identity === identity && !next.exact.has(value.time) ? null : value);
  }, [identity, prepared]);

  const selected = cursor?.identity === identity ? prepared.data?.exact.get(cursor.time) : undefined;
  const inspecting = cursor?.identity === identity && !selected;
  const bar = inspecting ? undefined : selected ?? last;
  const direction = bar && prepared.data
    ? prepared.data.priceScale.coordinate(bar.close) >= prepared.data.priceScale.coordinate(bar.open) ? 'up' : 'down'
    : '';
  const fit = () => {
    const current = surface.current;
    if (!current?.data?.prices.length) return;
    current.following = false;
    current.chart.timeScale().fitContent();
  };
  const latest = () => {
    const current = surface.current;
    if (!current?.data?.prices.length) return;
    current.following = true;
    current.chart.timeScale().setVisibleLogicalRange(latestLogicalRange(current.data.prices.length,
      current.chart.timeScale().width() || plot.current?.clientWidth || 900, 4));
    current.chart.clearCrosshairPosition();
    setCursor(null);
  };
  const isoEnd = last ? new Date(Number(BigInt(last.end_ns) / 1_000_000n)).toISOString() : '';
  return <section className="study-chart" aria-label={`${identity} historical publisher candles`}
    data-study-chart="" data-candle-count={view.candles.length} data-last-closed-end={isoEnd}>
    <header className="study-chart__header">
      <div className="study-chart__title">
        <h2>{identity}<span> / {view.market.quote}</span></h2>
        <span className="study-chart__descriptor">1m · Publisher OHLCV · UTC</span></div>
      <div className="study-chart__actions" role="group" aria-label="Historical chart viewport">
        <button type="button" onClick={fit} disabled={!prepared.data}>Fit</button>
        <button type="button" onClick={latest} disabled={!prepared.data}>Latest</button>
      </div>
    </header>
    <div className={`study-chart__readout ${direction ? `study-chart__readout--${direction}` : ''}`} role="group" aria-label="Exact closed candle OHLCV inspection">
      <span className="study-chart__time">{bar ? utc(bar.start_ns) : inspecting ? 'No candle at crosshair' : 'No closed candle'}
        <span>{bar ? selected ? 'CROSSHAIR · CLOSED' : 'LATEST · CLOSED' : 'EXCHANGE UTC'}</span></span>
      <dl>{(['open', 'high', 'low', 'close'] as const).map(field => <div key={field}><dt>{field[0]!.toUpperCase()}</dt>
        <dd title={bar?.[field]}>{bar?.[field] ?? '—'}</dd></div>)}
        <div className="study-chart__volume"><dt>VOL · {identity}</dt><dd title={bar?.volume}>{bar?.volume ?? '—'}</dd></div></dl>
    </div>
    <div className="study-chart__canvas">
      <div ref={plot} className="study-chart__plot" role="img" aria-label={`Historical ${identity} 1-minute UTC candlesticks and base volume; drag or scroll to inspect`}
        onPointerDownCapture={() => { if (surface.current) surface.current.following = false; }}
        onWheelCapture={() => { if (surface.current) surface.current.following = false; }} />
      {(!view.candles.length || prepared.error) && <p className="study-chart__empty" role="status">
        {prepared.error ? `Chart unavailable: ${prepared.error}. Exact source values remain in the readout.` : 'No closed publisher candles by this playhead.'}
      </p>}
    </div>
    <footer className="study-chart__footer"><span>EXCHANGE UTC · CLOSED BARS ONLY · VOLUME {identity}</span>
      {last && <time dateTime={isoEnd}><span className="study-chart__time-full">LAST CLOSED {utc(last.end_ns)}</span><span className="study-chart__time-short">CLOSED {utc(last.end_ns).slice(11)}</span></time>}
      <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">Charts by TradingView</a></footer>
  </section>;
}
