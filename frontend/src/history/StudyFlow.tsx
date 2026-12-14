import { useEffect, useId, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { compareDepth, depthFraction, depthMaximum } from '../depth-ladder-model';
import { exactPlotScale } from '../price-series';
import { addExact, groupFlow } from './flow-bins';
import { STUDY_START_MS } from './study-model';
import type { StudyLevel, StudyView } from './study-model';
import './study-flow.css';

type Props = { view: StudyView };
type PlotPointer = { clientX: number; currentTarget: SVGSVGElement };
function absExact(value: string): string { return compareDepth(value, '0') < 0 ? value.slice(1) : value; }
function signed(value: string): string { return compareDepth(value, '0') > 0 ? `+${value}` : value; }
function clock(ms: number): string { return new Date(ms).toISOString().slice(11, 19); }
function coordinateX(ms: number, start: number, end: number, width: number): number {
  return 78 + (ms - start) / Math.max(1000, end - start) * (width - 94);
}
function usePlotSize(active: boolean) {
  const plot = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState({ width: 600, height: 105 });
  useEffect(() => {
    const element = plot.current;
    if (!element) return;
    const observer = new ResizeObserver(entries => {
      const rect = entries[0]?.contentRect ?? element.getBoundingClientRect();
      const width = Math.round(rect.width), height = Math.round(rect.height);
      if (width > 0 && height > 0) setSize(old => old.width === width && old.height === height ? old : { width, height });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [active]);
  return { plot, ...size };
}

/** Crossed-only bins, with no synthetic buckets or continuation through gaps. */
export function StudyFlow({ view }: Props) {
  const clipId = useId();
  const [seconds, setSeconds] = useState<1 | 5>(5);
  const flow = useMemo(() => groupFlow(view.flow, seconds), [view.flow, seconds]);
  const { plot, width, height } = usePlotSize(flow.length > 0);
  const [selection, setSelection] = useState<{ market: StudyView['market']; timeMs: number } | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  const points = useMemo(() => {
    if (!flow.length) return null;
    const magnitude = depthMaximum(flow.map(point => absExact(point.cumulative))) ?? '0';
    const deltaMaximum = depthMaximum(flow.map(point => absExact(point.delta))) ?? '0';
    const start = STUDY_START_MS;
    const end = Math.max(start + 1000, view.atMs);
    const zero = Math.round(height * .33), amplitude = Math.max(8, Math.round(height * .21));
    const histogramBase = Math.round(height * .76), histogramHeight = Math.max(8, Math.round(height * .16));
    const top = (value: string) => {
      const fraction = depthFraction(absExact(value), magnitude) ?? 0;
      return zero - (compareDepth(value, '0') < 0 ? -1 : 1) * fraction * amplitude;
    };
    const bars = flow.map(point => ({ point, x: coordinateX(point.timeMs, start, end, width), y: top(point.cumulative),
      histogram: (depthFraction(absExact(point.delta), deltaMaximum) ?? 0) * histogramHeight }));
    const segments: (typeof bars)[] = [];
    for (const bar of bars) {
      if (!segments.length || bar.point.timeMs - segments[segments.length - 1]!.at(-1)!.point.timeMs !== seconds * 1000) segments.push([]);
      segments.at(-1)!.push(bar);
    }
    const buy = flow.reduce((total, point) => addExact(total, point.buy), '0');
    const sell = flow.reduce((total, point) => addExact(total, point.sell), '0');
    return { bars, segments, magnitude, deltaMaximum, start, end, zero, amplitude, histogramBase, histogramHeight, buy, sell };
  }, [flow, view.atMs, width, height, seconds]);
  const active = selection?.market === view.market ? flow.findIndex(point => point.timeMs === selection.timeMs) : -1;
  const selected = hover ?? (active >= 0 ? active : null);
  const inspect = selected === null ? null : flow[selected] ?? null;
  const latest = view.flow.at(-1);
  function indexAt(event: PlotPointer): number | null {
    if (!points) return null;
    const rect = event.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return null;
    const x = (event.clientX - rect.left) * width / rect.width;
    let nearest = -1, distance = Infinity;
    for (let i = 0; i < points.bars.length; i++) {
      const dx = Math.abs(points.bars[i]!.x - x);
      if (dx < distance) { nearest = i; distance = dx; }
    }
    return distance <= 18 ? nearest : null;
  }
  function onKey(event: KeyboardEvent<SVGSVGElement>) {
    if (event.key === 'Escape') { setHover(null); setSelection(null); return; }
    if (!flow.length || event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const index = selected ?? (event.key === 'ArrowLeft' ? flow.length : -1);
    const next = Math.max(0, Math.min(flow.length - 1, index + (event.key === 'ArrowLeft' ? -1 : 1)));
    setHover(null); setSelection({ market: view.market, timeMs: flow[next]!.timeMs });
  }
  return <section className="study-analytic study-flow" aria-label="Crossed fill cumulative delta">
    <header className="study-analytic-head"><div><strong>Crossed flow</strong><span>cumulative · base units</span></div><div className="study-flow-period" role="group" aria-label="Crossed-flow bucket width">
      <button type="button" aria-pressed={seconds === 5} onClick={() => { setSeconds(5); setHover(null); setSelection(null); }}>5s</button>
      <button type="button" aria-pressed={seconds === 1} onClick={() => { setSeconds(1); setHover(null); setSelection(null); }}>1s</button>
    </div></header>
    <div className="study-analytic-metrics" aria-live="off">
      <span>Σ Δ <b className={latest && compareDepth(latest.cumulative, '0') < 0 ? 'study-negative' : 'study-positive'} title={latest?.cumulative}>{latest ? signed(latest.cumulative) : '—'}</b></span>
      <span>BUY <b className="study-positive" title={points?.buy}>{points?.buy ?? '—'}</b></span>
      <span>SELL <b className="study-negative" title={points?.sell}>{points?.sell ?? '—'}</b></span>
    </div>
    {points ? <div className="study-analytic-chart">
      <svg ref={plot} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label={`Crossed fill cumulative delta in observed ${seconds}-second buckets through ${clock(view.atMs)} UTC; arrow keys inspect observed buckets`} tabIndex={0}
        onPointerMove={event => setHover(indexAt(event))} onPointerLeave={() => setHover(null)}
        onClick={event => { const index = indexAt(event); if (index !== null) setSelection({ market: view.market, timeMs: flow[index]!.timeMs }); }} onKeyDown={onKey}>
        <line className="study-gridline" x1="78" x2={width - 16} y1={points.zero} y2={points.zero} />
        <line className="study-gridline" x1="78" x2={width - 16} y1={points.histogramBase} y2={points.histogramBase} />
        <text className="study-axis-label" x="73" y={points.zero - points.amplitude + 4} textAnchor="end">+{points.magnitude}</text>
        <text className="study-axis-label" x="73" y={points.zero + 4} textAnchor="end">0</text>
        <text className="study-axis-label" x="73" y={points.zero + points.amplitude + 4} textAnchor="end">−{points.magnitude}</text>
        <text className="study-axis-label" x={width - 16} y={points.histogramBase - points.histogramHeight - 3} textAnchor="end">{seconds}s Δ</text>
        {points.segments.map(segment => {
          const from = segment[0]!, to = segment.at(-1)!;
          const top = segment.map(bar => `${bar.x},${bar.y}`).join(' ');
          return <g key={from.point.timeMs}>
            {segment.length > 1 && <>
              <polygon className="study-flow-area study-flow-area-positive" points={`${from.x},${points.zero} ${top} ${to.x},${points.zero}`} clipPath={`url(#${clipId}-positive)`} />
              <polygon className="study-flow-area study-flow-area-negative" points={`${from.x},${points.zero} ${top} ${to.x},${points.zero}`} clipPath={`url(#${clipId}-negative)`} />
              <polyline className="study-flow-stroke study-positive-stroke" points={top} clipPath={`url(#${clipId}-positive)`} />
              <polyline className="study-flow-stroke study-negative-stroke" points={top} clipPath={`url(#${clipId}-negative)`} />
            </>}
            {segment.length === 1 && <circle className={compareDepth(from.point.cumulative, '0') < 0 ? 'study-flow-dot study-negative-dot' : 'study-flow-dot study-positive-dot'} cx={from.x} cy={from.y} r="2.1" />}
          </g>;
        })}
        <defs><clipPath id={`${clipId}-positive`}><rect x="78" y="0" width={width - 94} height={points.zero} /></clipPath><clipPath id={`${clipId}-negative`}><rect x="78" y={points.zero} width={width - 94} height={points.amplitude + 2} /></clipPath></defs>
        {points.bars.map(bar => <rect key={bar.point.timeMs} className={compareDepth(bar.point.delta, '0') < 0 ? 'study-flow-bar study-sell-bar' : 'study-flow-bar study-buy-bar'}
          x={bar.x - (seconds === 5 ? 2.6 : 1.5)} y={compareDepth(bar.point.delta, '0') < 0 ? points.histogramBase : points.histogramBase - bar.histogram}
          width={seconds === 5 ? 5.2 : 3} height={bar.histogram}><title>{clock(bar.point.timeMs)} UTC · Δ {bar.point.delta} · max |Δ| {points.deltaMaximum}</title></rect>)}
        <line className="study-gridline" x1="78" x2={width - 16} y1={points.histogramBase} y2={points.histogramBase} />
        {[0, .5, 1].map(fraction => {
          const time = points.start + (points.end - points.start) * fraction;
          const x = 78 + (width - 94) * fraction;
          return <g key={fraction}><line className="study-tick" x1={x} x2={x} y1={height - 14} y2={height - 11} />
            <text className="study-axis-label" x={x} y={height - 2} textAnchor={fraction === 0 ? 'start' : fraction === 1 ? 'end' : 'middle'}>{clock(time)}</text></g>;
        })}
        {selected !== null && points.bars[selected] && <><line className="study-inspection-line" x1={points.bars[selected]!.x} x2={points.bars[selected]!.x} y1="5" y2={height - 14} />
          <circle className="study-inspection-dot" cx={points.bars[selected]!.x} cy={points.bars[selected]!.y} r="4" /></>}
      </svg>
    </div> : <p className="study-analytic-empty">No crossed fills observed through this cursor in the extract.</p>}
    <div className="study-analytic-inspection" aria-live="polite">
      {inspect ? <><span>{clock(inspect.timeMs)}–{clock(inspect.timeMs + seconds * 1000)} UTC</span><span>Δ <b title={inspect.delta}>{signed(inspect.delta)}</b></span><span>Σ <b title={inspect.cumulative}>{signed(inspect.cumulative)}</b></span><span>B <b title={inspect.buy}>{inspect.buy}</b> / S <b title={inspect.sell}>{inspect.sell}</b></span></>
        : <span>{latest ? `Last crossed second ${clock(latest.timeMs)} UTC · hover or click to inspect ${seconds}s bins` : 'Only observed crossed fills are plotted'}</span>}
    </div>
  </section>;
}

type LiquidityPoint = { side: 'bid' | 'ask'; level: StudyLevel; cumulative: string; x: number; y: number };
function stepPoints(levels: readonly LiquidityPoint[]): string {
  let path = `${levels[0]!.x},${levels[0]!.y}`;
  for (let i = 1; i < levels.length; i++) {
    path += ` ${levels[i]!.x},${levels[i - 1]!.y} ${levels[i]!.x},${levels[i]!.y}`;
  }
  return path;
}

/** Cumulative size at each actual sampled L2 price; only observed price levels jump. */
export function StudyLiquidity({ view }: Props) {
  const [selection, setSelection] = useState<{ market: StudyView['market']; book: StudyView['book']; side: string; price: string } | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  const book = view.book;
  const { plot, width, height } = usePlotSize(book !== null);
  const chart = useMemo(() => {
    if (!book) return null;
    const bids = book[2], asks = book[3];
    const prices = [...bids, ...asks].map(level => level[0]);
    if (!prices.length) return null;
    const scale = exactPlotScale(prices);
    const coordinates = prices.map(price => scale.coordinate(price));
    const min = Math.min(...coordinates), max = Math.max(...coordinates);
    const span = max - min;
    const maxSize = depthMaximum([view.bidTotal ?? '0', view.askTotal ?? '0']) ?? '0';
    const baseline = height - 22, top = 10;
    const point = (level: StudyLevel, side: 'bid' | 'ask', cumulative: string): LiquidityPoint => ({
      side, level, cumulative,
      x: span > 0 ? 78 + (scale.coordinate(level[0]) - min) / span * (width - 94) : width / 2,
      y: baseline - (depthFraction(cumulative, maxSize) ?? 0) * (baseline - top),
    });
    let bidSum = '0', askSum = '0';
    const bidPoints = bids.map(level => point(level, 'bid', bidSum = addExact(bidSum, level[1])));
    const askPoints = asks.map(level => point(level, 'ask', askSum = addExact(askSum, level[1])));
    return { bidPoints, askPoints, all: [...bidPoints, ...askPoints].sort((a, b) => compareDepth(a.level[0], b.level[0])), maxSize, baseline, top,
      low: [...bids, ...asks].reduce((minPrice, level) => compareDepth(level[0], minPrice) < 0 ? level[0] : minPrice, prices[0]!),
      high: [...bids, ...asks].reduce((maxPrice, level) => compareDepth(level[0], maxPrice) > 0 ? level[0] : maxPrice, prices[0]!),
    };
  }, [book, view.bidTotal, view.askTotal, width, height]);
  const active = selection?.market === view.market && selection.book === book && chart
    ? chart.all.findIndex(point => point.side === selection.side && point.level[0] === selection.price) : -1;
  const selected = hover ?? (active >= 0 ? active : null);
  const inspect = selected === null ? null : chart?.all[selected] ?? null;
  function indexAt(event: PlotPointer): number | null {
    if (!chart) return null;
    const rect = event.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return null;
    const x = (event.clientX - rect.left) * width / rect.width;
    let nearest = -1, distance = Infinity;
    chart.all.forEach((point, index) => { const diff = Math.abs(point.x - x); if (diff < distance) { nearest = index; distance = diff; } });
    return distance <= 18 ? nearest : null;
  }
  function onKey(event: KeyboardEvent<SVGSVGElement>) {
    if (event.key === 'Escape') { setHover(null); setSelection(null); return; }
    if (!chart || event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const index = selected ?? (event.key === 'ArrowLeft' ? chart.all.length : -1);
    const next = Math.max(0, Math.min(chart.all.length - 1, index + (event.key === 'ArrowLeft' ? -1 : 1)));
    const point = chart.all[next]!;
    setHover(null); setSelection({ market: view.market, book, side: point.side, price: point.level[0] });
  }
  return <section className="study-analytic study-liquidity" aria-label="Sampled order book liquidity curves">
    <header className="study-analytic-head"><div><strong>Book liquidity</strong><span>Top 20 / side · cumulative base</span></div><span className="study-analytic-kicker">SAMPLED L2</span></header>
    <div className="study-analytic-metrics"><span>BID Σ <b className="study-positive" title={view.bidTotal ?? undefined}>{view.bidTotal ?? '—'}</b></span>
      <span>ASK Σ <b className="study-negative" title={view.askTotal ?? undefined}>{view.askTotal ?? '—'}</b></span>
      <span>BLOCK <b>{book?.[1] ?? '—'}</b></span></div>
    {chart ? <div className="study-analytic-chart"><svg ref={plot} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img"
      aria-label={`Cumulative sizes at sampled book prices, block ${book![1]}; arrow keys inspect levels`} tabIndex={0}
      onPointerMove={event => setHover(indexAt(event))} onPointerLeave={() => setHover(null)}
      onClick={event => { const index = indexAt(event); if (index !== null) { const point = chart.all[index]!; setSelection({ market: view.market, book, side: point.side, price: point.level[0] }); } }} onKeyDown={onKey}>
      <line className="study-gridline" x1="78" x2={width - 16} y1={chart.top} y2={chart.top} />
      <line className="study-gridline" x1="78" x2={width - 16} y1={(chart.top + chart.baseline) / 2} y2={(chart.top + chart.baseline) / 2} />
      <line className="study-gridline" x1="78" x2={width - 16} y1={chart.baseline} y2={chart.baseline} />
      <text className="study-axis-label" x="73" y={chart.top + 4} textAnchor="end">{chart.maxSize}</text>
      <text className="study-axis-label" x="73" y={chart.baseline + 4} textAnchor="end">0</text>
      {([['bid', chart.bidPoints], ['ask', chart.askPoints]] as const).map(([side, levels]) => levels.length ? <g key={side}>
        <polygon className={`study-depth-area study-depth-${side}`} points={`${levels[0]!.x},${chart.baseline} ${stepPoints(levels)} ${levels.at(-1)!.x},${chart.baseline}`} />
        <polyline className={`study-depth-stroke study-depth-${side}`} points={stepPoints(levels)} />
        {levels.map(point => <circle key={`${side}-${point.level[0]}`} className={`study-depth-point study-depth-${side}`} cx={point.x} cy={point.y} r="2" />)}
      </g> : null)}
      <text className="study-axis-label" x="78" y={height - 2} textAnchor="start">{chart.low}</text>
      <text className="study-axis-label" x={width / 2} y={height - 2} textAnchor="middle">PRICE · {view.market.quote}</text>
      <text className="study-axis-label" x={width - 16} y={height - 2} textAnchor="end">{chart.high}</text>
      {inspect && <><line className="study-inspection-line" x1={inspect.x} x2={inspect.x} y1={chart.top} y2={chart.baseline + 5} />
        <circle className="study-inspection-dot" cx={inspect.x} cy={inspect.y} r="4" /></>}
    </svg></div> : <p className="study-analytic-empty">No sampled book at or before this cursor.</p>}
    <div className="study-analytic-inspection" aria-live="polite">{inspect
      ? <><span className={inspect.side === 'bid' ? 'study-positive' : 'study-negative'}>{inspect.side.toUpperCase()}</span><span>PX <b title={inspect.level[0]}>{inspect.level[0]}</b></span>
        <span>SIZE <b title={inspect.level[1]}>{inspect.level[1]}</b></span><span>Σ <b title={inspect.cumulative}>{inspect.cumulative}</b></span></>
      : <span>{book ? `Sample ${clock(book[0])} UTC · hover or click to inspect exact levels` : 'Only observed book replacements are plotted'}</span>}</div>
  </section>;
}
