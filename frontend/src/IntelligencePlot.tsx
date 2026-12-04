import { useId, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, RefObject } from 'react';
import type { Lane, Row, Tile } from './intelligence-client';
import { ProjectionSurface } from './ProjectionSurface';
import type { ProjectionMark, ProjectionTick } from './ProjectionSurface';
import { FlowSlice, projectFlowSlice } from './FlowSlice';

export interface IntelligencePlotProps {
  lane: Lane;
  selected: string | null;
  onSelect: (key: string, focusExact?: boolean) => void;
  basis?: string;
  startNs?: string | null;
  endNs?: string | null;
  evidence?: string;
  initialPriceScale?: 'fit' | 'shared';
}

type PlotKind = 'flow' | 'divergence' | 'histogram';
type Mark = { tile: Tile; row: Row; assumptions: string | null; side: string; clock: string | null; start: string | null; end: string | null; segment: string | null; time: string; endTime: string | null; price: string | null; priceLow: string | null; priceHigh: string | null; clippedStart: string | null; clippedEnd: string | null; boundsClipped: boolean | null };
type Series = { key: string; label: string; marks: Mark[]; segments: Mark[][] };
type Panel = { key: string; kind: PlotKind; layer: 'model' | 'threshold' | 'report' | 'flow'; palette: string; label: string; detail: string; unit: string; priceUnit: string | null; clock: string; series: Series[] };

const unavailableState = /missing|unavailable|gap|suppressed|unsupported|stale/;
const unavailable = (mark: Mark) => mark.tile.value === null || unavailableState.test(mark.tile.state) || unavailableState.test(mark.row.status);

/** Geometry alone is converted; exact values, clocks and identities stay strings. */
export function intelligenceCoordinates(tile: Tile) {
  return { x: 60 + tile.x, y: 20 + (1000 - tile.y) * 0.26 };
}

export function intelligenceSign(value: string | null): string {
  if (value === null) return 'missing';
  if (/^-?0+(?:\.0+)?(?:\/[1-9]\d*)?$/.test(value)) return 'zero';
  return value.startsWith('-') ? 'negative −' : 'positive +';
}

/** Never infer continuity from adjacent array entries or from a common leg name. */
function contiguous(previous: Mark, next: Mark): boolean {
  return !unavailable(previous) && !unavailable(next)
    && previous.tile.state === next.tile.state
    && previous.clock !== null && previous.clock === next.clock
    && previous.segment !== null && previous.segment === next.segment
    && previous.end !== null && previous.end === next.start
    && previous.tile.x < next.tile.x;
}

function humanName(value: string): string {
  return value.replace(/:segment:.*$/, '').replace(/:[a-f0-9]{8}(?=:|$)/g, '')
    .replaceAll('observed_CVD_BTC', 'Observed CVD').replaceAll('eligible_CVD_BTC', 'Eligible CVD')
    .replaceAll('CVD_BTC', 'CVD').replaceAll('perp', 'Perpetual').replaceAll('spot', 'Spot')
    .replaceAll('_', ' ').replaceAll(':', ' · ');
}

/** Abbreviate only supplied scalar boundaries, never an interval or inferred value. */
function liquidationDisplayTick(tick: ProjectionTick, axis: 'time' | 'price'): ProjectionTick {
  const time = axis === 'time' ? /^\d{4}-\d{2}-\d{2}T(\d{2}:\d{2}):\d{2}(?:\.\d+)?Z$/.exec(tick.label) : null;
  if (time) return { ...tick, displayLabel: `${time[1]} UTC` };
  const ns = axis === 'time' ? /^(-?\d+) ns(?: · clipped boundary)?$/.exec(tick.label) : null;
  if (ns) {
    // Extract clock components from the exact epoch boundary; no floating-point date or rounding.
    const day = 86_400_000_000_000n;
    const minutes = ((BigInt(ns[1]!) % day + day) % day) / 60_000_000_000n;
    return { ...tick, displayLabel: `${String(minutes / 60n).padStart(2, '0')}:${String(minutes % 60n).padStart(2, '0')} UTC` };
  }
  const price = axis === 'price' ? /^([+-]?\d+(?:\.\d+)?(?:\/[+-]?\d+(?:\.\d+)?)?)\s/.exec(tick.label) : null;
  return price ? { ...tick, displayLabel: price[1]! } : tick;
}

function utcLabel(value: string): string {
  // Presentation only: retain nonzero fractional precision and the exact value in the title.
  return value.replace(/(\.\d*?[1-9])0+Z$/, '$1Z').replace(/\.0+Z$/, 'Z').replace('T', ' ').replace(/Z$/, ' UTC');
}

/** Compact clocks are presentation only; labels and inspectors retain exact boundaries. */
function compactUtc(value: string): string {
  const iso = /^\d{4}-\d{2}-\d{2}T(\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|\+00:00)$/.exec(value);
  if (iso) return `${iso[1]} UTC`;
  const ns = /^(-?\d+) ns(?: · clipped boundary)?$/.exec(value);
  if (!ns) return utcLabel(value);
  const day = 86_400_000_000_000n;
  const seconds = ((BigInt(ns[1]!) % day + day) % day) / 1_000_000_000n;
  return `${String(seconds / 3600n).padStart(2, '0')}:${String(seconds / 60n % 60n).padStart(2, '0')}:${String(seconds % 60n).padStart(2, '0')} UTC`;
}

/** A series/clock/unit fence is also a selection fence; keys always refer to server rows. */
export function projectIntelligenceLane(lane: Lane, bounds?: Pick<IntelligencePlotProps, 'startNs' | 'endNs'>): Panel[] {
  const columns = new Map(lane.columns.map((name, index) => [name.toLowerCase().replaceAll(' ', '_'), index]));
  const cell = (row: Row, ...names: string[]): string | null => {
    for (const name of names) {
      const index = columns.get(name);
      if (index !== undefined && row.values[index] != null) return row.values[index] ?? null;
    }
    return null;
  };
  const rows = new Map(lane.rows.map(row => [row.key, row]));
  const panels = new Map<string, Panel>();
  const groups = new Map<string, Series>();
  for (const tile of lane.tiles) {
    const row = rows.get(tile.key)!; // The client validates every tile-to-row link.
    const parts = tile.series.split(':');
    const divergence = lane.id === 'flow' && parts.includes('divergence');
    const cvd = lane.id === 'flow' && parts.some(part => part === 'observed_CVD_BTC' || part === 'eligible_CVD_BTC' || part === 'CVD_BTC');
    const kind: PlotKind = lane.id === 'flow' ? (divergence ? 'divergence' : 'flow') : 'histogram';
    const unit = divergence ? 'dimensionless' : cell(row, 'unit', 'base_unit') ?? (cvd ? 'BTC' : lane.unit);
    const metric = divergence ? 'Increment divergence' : cvd ? parts.find(part => part.endsWith('CVD_BTC'))! : tile.series;
    const scope = cell(row, 'scope', 'leg', 'side') ?? parts[0] ?? tile.series;
    const venueLeg = /^(.*)-(spot|perp)$/.exec(scope);
    // Spot/perpetual can share a panel; venue totals and consolidated totals cannot.
    const population = venueLeg ? venueLeg[1]! : scope === 'spot' || scope === 'perp' ? '' : scope;
    const legs = venueLeg !== null || scope === 'spot' || scope === 'perp';
    const label = divergence ? `${metric} · ${humanName(population)}` : cvd
      ? [humanName(metric), humanName(population), legs ? 'Spot / Perpetual' : 'Combined legs'].filter(Boolean).join(' · ')
      : humanName([cell(row, 'series', 'scenario') ?? cell(row, 'role') ?? tile.series, cell(row, 'side')].filter(Boolean).join(':')
        .split(':').filter(part => kind !== 'histogram' || !/^family-[a-f0-9]+$/i.test(part)).join(':'));
    const clock = cell(row, 'clock', 'clock_domain', 'time_basis') ?? 'Clock: see lane coverage';
    const basis = cell(row, 'basis') ?? '';
    // Alternative masses and different price/quantity roles are never overlaid or summed.
    // The backend series fences structural scenario families. Snapshot assumptions
    // describe a cut, not a new alternative; keep them on the selected native mark.
    const panelKey = JSON.stringify([kind, unit, clock, basis, metric, kind === 'histogram' ? [tile.series, row.source, cell(row, 'price_unit'), cell(row, 'side'), cell(row, 'role'), cell(row, 'price_role'), cell(row, 'series'), cell(row, 'scenario'), cell(row, 'margin_mode'), cell(row, 'population'), cell(row, 'instrument'), cell(row, 'input_vintage'), cell(row, 'schedule'), cell(row, 'price_source')] : [population, legs, row.source]]);
    let panel = panels.get(panelKey);
    if (!panel) {
      const layer = lane.id === 'zones' ? 'model' : lane.id === 'thresholds' ? 'threshold' : lane.id === 'forced' ? 'report' : 'flow';
      const detail = ['scenario', 'population', 'instrument', 'input_vintage', 'schedule', 'margin_mode', 'role', 'price_role', 'price_source'].flatMap(name => {
        const value = cell(row, name);
        return value === null ? [] : [`${name.replaceAll('_', ' ')}: ${value}`];
      }).join(' · ');
      panel = { key: panelKey, kind, layer, palette: layer === 'model' ? `model-${cell(row, 'side') === 'short' ? 'short' : 'long'}` : layer, label, detail, unit, priceUnit: cell(row, 'price_unit'), clock, series: [] };
      panels.set(panelKey, panel);
    }
    const seriesKey = JSON.stringify([panelKey, tile.series, row.source, cell(row, 'segment')]);
    let series = groups.get(seriesKey);
    if (!series) {
      series = { key: seriesKey, label: humanName(scope), marks: [], segments: [] };
      groups.set(seriesKey, series);
      panel.series.push(series);
    }
    const start = cell(row, 'start_ns', 'time_start_ns');
    const end = cell(row, 'end_ns', 'time_end_ns');
    const priceLow = cell(row, 'price_low');
    const priceHigh = cell(row, 'price_high');
    const knownBounds = start !== null && end !== null && bounds?.startNs != null && bounds.endNs != null;
    const clippedStart = knownBounds && BigInt(start) < BigInt(bounds.startNs!) ? bounds.startNs! : start;
    const clippedEnd = knownBounds && BigInt(end) > BigInt(bounds.endNs!) ? bounds.endNs! : end;
    const mark: Mark = {
      tile, row, start, end, priceLow, priceHigh, clippedStart, clippedEnd,
      assumptions: cell(row, 'assumptions'),
      boundsClipped: knownBounds ? clippedStart !== start || clippedEnd !== end : null,
      clock: cell(row, 'clock', 'clock_domain', 'time_basis'),
      segment: cell(row, 'segment'),
      side: cell(row, 'side', 'scope', 'leg') ?? parts[0] ?? tile.series,
      time: cell(row, 'start_utc', 'time_start_utc') ?? (start === null ? row.valid_ns === null ? 'Time unavailable' : `${row.valid_ns} ns` : `${start} ns`),
      endTime: cell(row, 'end_utc', 'time_end_utc') ?? (end === null ? null : `${end} ns`),
      price: priceLow === null ? null : `${priceHigh === null ? priceLow : `[${priceLow}, ${priceHigh})`} ${cell(row, 'price_unit') ?? '(price unit: see exact row)'}`,
    };
    const previous = series.marks.at(-1);
    series.marks.push(mark);
    if (kind === 'flow' && previous && contiguous(previous, mark)) {
      series.segments.at(-1)!.push(mark);
    } else {
      series.segments.push([mark]);
    }
  }
  // Server row ordering is not visual priority: the primary CVD must precede divergence.
  return [...panels.values()].sort((a, b) => Number(a.kind === 'divergence') - Number(b.kind === 'divergence'));
}

function extentLabel(mark: Mark): string {
  const clipping = mark.boundsClipped === null ? 'Bounds-clipped status unknown' : mark.boundsClipped ? 'Bounds-clipped to applied time window; native interval unchanged' : 'Within applied time bounds';
  if (mark.tile.x0 === undefined) return `Point projection; bin extents unavailable; ${clipping}`;
  if (mark.start !== null && mark.start === mark.end) return `Instantaneous snapshot; no duration; ${clipping}`;
  const collapsed = [];
  if (mark.tile.x0 === mark.tile.x1) collapsed.push('time');
  if (mark.tile.y0 === mark.tile.y1) collapsed.push('price');
  return `${collapsed.length ? `Clipped/subpixel ${collapsed.join(' and ')} extent; no extent inflated` : 'Time × price bin'}; ${clipping}`;
}

function timeLabel(mark: Mark, histogram: boolean): string {
  return histogram && mark.endTime !== null ? `[${mark.time}, ${mark.endTime})` : mark.time;
}

/** Exact native bounds stay strings, even for a clipped or subpixel projection. */
function markLabel(mark: Mark, panel: Panel): string {
  const interval = panel.kind === 'histogram'
    ? `; ${extentLabel(mark)}; exact interval [${mark.start ?? 'unavailable'}, ${mark.end ?? 'unavailable'}) ns` : '';
  return `${humanName(mark.tile.series)}; ${mark.side}; ${timeLabel(mark, panel.kind === 'histogram')}; ${mark.price === null ? '' : `price ${mark.price}; `}${mark.tile.value ?? 'missing'} ${panel.unit}; ${intelligenceSign(mark.tile.value)}; ${mark.tile.state}${interval}; ${mark.row.source}${mark.row.reason ? `; ${mark.row.reason}` : ''}; series ${mark.tile.series}`;
}

function inspectKey(event: KeyboardEvent<SVGGElement>, marks: Mark[], index: number, onSelect: (key: string) => void) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    onSelect(marks[index]!.tile.key);
    return;
  }
  let target: number;
  if (event.key === 'ArrowRight' || event.key === 'ArrowDown') target = Math.min(index + 1, marks.length - 1);
  else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') target = Math.max(index - 1, 0);
  else if (event.key === 'Home') target = 0;
  else if (event.key === 'End') target = marks.length - 1;
  else return;
  event.preventDefault();
  const elements = event.currentTarget.parentElement?.querySelectorAll<SVGGElement>('[data-intelligence-key]');
  elements?.[target]?.focus();
}

function PlotPanel({ panel, selected, onSelect, pattern, evidence, cursorKeys, scrollHost, priceScale = 'shared', onPriceScaleChange }: { panel: Panel; selected: string | null; onSelect: IntelligencePlotProps['onSelect']; pattern: string; evidence?: string; cursorKeys?: ReadonlySet<string>; scrollHost?: RefObject<HTMLDivElement | null>; priceScale?: 'fit' | 'shared'; onPriceScaleChange?: (scale: 'fit' | 'shared') => void }) {
  const layout = useMemo(() => {
  const marks = panel.series.flatMap(series => series.marks);
  const first = marks[0]!;
  // Ticks label actual samples, not client-invented prices or dates between them.
  let left = first;
  let right = first;
  let low = first;
  let high = first;
  for (const mark of marks) {
    if (mark.tile.x < left.tile.x) left = mark;
    if (mark.tile.x > right.tile.x) right = mark;
    if (mark.tile.y < low.tile.y) low = mark;
    if (mark.tile.y > high.tile.y) high = mark;
  }
  const yLabel = (mark: Mark) => panel.kind === 'histogram' ? mark.price ?? 'Price unavailable' : `${mark.tile.value ?? 'missing'} ${panel.unit}`;
  const legend = [...new Map(panel.series.map(series => [JSON.stringify([series.label, series.marks[0]!.row.source]), series])).values()];
  const statuses = [...new Set(marks.map(mark => mark.tile.state))].join(' · ');
  let faint: Mark | undefined;
  let intense: Mark | undefined;
  for (const mark of marks) {
    if (unavailable(mark)) continue;
    if (!faint || mark.tile.magnitude < faint.tile.magnitude) faint = mark;
    if (!intense || mark.tile.magnitude > intense.tile.magnitude) intense = mark;
  }
  const views = marks.map(mark => ({
    point: intelligenceCoordinates(mark.tile), label: markLabel(mark, panel),
    bounds: panel.kind === 'histogram' && mark.tile.x0 !== undefined && mark.tile.x1 !== undefined && mark.tile.y0 !== undefined && mark.tile.y1 !== undefined
      ? { x: mark.tile.x0 - mark.tile.x, y: (mark.tile.y - mark.tile.y1) * .26,
        width: mark.start !== null && mark.start === mark.end ? 0 : mark.tile.x1 - mark.tile.x0, height: (mark.tile.y1 - mark.tile.y0) * .26 } : null,
  }));
  const prices = new Map<string, { at: number; label: string }>();
  if (panel.kind === 'histogram') for (const mark of marks) {
    if (unavailable(mark)) continue;
    if (mark.tile.y0 !== undefined && mark.priceLow !== null) prices.set(`${mark.tile.y0}:${mark.priceLow}`, { at: mark.tile.y0, label: mark.priceLow });
    if (mark.tile.y1 !== undefined && mark.priceHigh !== null) prices.set(`${mark.tile.y1}:${mark.priceHigh}`, { at: mark.tile.y1, label: mark.priceHigh });
  }
  const priceTicks = [...prices.values()].sort((a, b) => a.at - b.at);
  // Crop the native coordinate viewport, never the bins or their intensity.
  // A single native level is not a price distribution and must not be magnified.
  const nativeLevels = panel.kind === 'histogram' && priceScale === 'fit' ? new Set<string>() : null;
  let nativeLow = Infinity;
  let nativeHigh = -Infinity;
  if (nativeLevels) for (const mark of marks) {
    if (!unavailable(mark) && mark.price !== null) nativeLevels.add(mark.price);
    nativeLow = Math.min(nativeLow, mark.tile.y0 ?? mark.tile.y);
    nativeHigh = Math.max(nativeHigh, mark.tile.y1 ?? mark.tile.y);
  }
  const fitted = nativeLevels !== null && nativeLevels.size > 1 && nativeHigh > nativeLow;
  const nativeSpan = (nativeHigh - nativeLow) * .26;
  const viewport = fitted
    ? { y: 20 + (1000 - nativeHigh) * .26 - nativeSpan * .125, height: nativeSpan * 1.25 }
    : { y: 0, height: 300 };
  const labelSpacing = fitted ? (nativeHigh - nativeLow) * .09 : 90;
  let lastLabel = -Infinity;
  const ladder = priceTicks.filter((tick, index) => {
    if (tick.at - lastLabel < labelSpacing && index !== priceTicks.length - 1) return false;
    if (index < priceTicks.length - 1 && priceTicks.at(-1)!.at - tick.at < labelSpacing) return false;
    lastLabel = tick.at;
    return true;
  });
  const timeTicks = [...new Map(marks.map(mark => [mark.tile.x, mark])).values()].sort((a, b) => a.tile.x - b.tile.x);
  const lines = panel.series.flatMap(series => series.segments.filter(segment => segment.length > 1).map(segment => ({
    key: `${series.key}:${segment[0]!.tile.key}`, perp: segment[0]!.side.endsWith('perp'),
    points: segment.map(mark => { const point = intelligenceCoordinates(mark.tile); return `${point.x},${point.y}`; }).join(' '),
  })));
  return { marks, left, right, low, high, yLabel, legend, statuses, faint, intense, views, priceTicks, ladder, timeTicks, lines, viewport, fitted };
  }, [panel, priceScale]);
  const { marks, left, right, low, high, yLabel, legend, statuses, faint, intense, views, priceTicks, ladder, timeTicks, lines, viewport, fitted } = layout;
  const priceTop = (at: number) => (20 + (1000 - at) * .26 - viewport.y) / viewport.height * 100;
  const selectedIndex = marks.findIndex(mark => mark.tile.key === selected);
  const tabIndex = selectedIndex < 0 ? 0 : selectedIndex;
  const anchor = selectedIndex < 0 ? undefined : marks[selectedIndex];
  const cursorPositions = new Set(marks.filter(mark => cursorKeys?.has(mark.tile.key)).map(mark => intelligenceCoordinates(mark.tile).x));
  const histogram = panel.kind === 'histogram';
  const selectedPrices = anchor && histogram ? [
    { at: anchor.tile.y0 ?? anchor.tile.y, label: anchor.tile.y0 === undefined ? `${anchor.price ?? 'Price unavailable'} · native price sample` : anchor.priceLow ?? 'Price unavailable' },
    ...(anchor.tile.y1 !== undefined && anchor.tile.y1 !== anchor.tile.y0 ? [{ at: anchor.tile.y1, label: anchor.priceHigh ?? 'Price unavailable' }] : []),
  ] : [];
  const unknownTimeEdge = anchor?.boundsClipped === null && (anchor.tile.x0 === 0 || anchor.tile.x1 === 1000);
  const selectedTimes = anchor && histogram ? unknownTimeEdge || anchor.tile.x0 === undefined
    ? [{ at: anchor.tile.x, label: `${timeLabel(anchor, true)} · native time sample${unknownTimeEdge ? '; clipping unknown' : ''}` }]
    : [
      { at: anchor.tile.x0, label: anchor.clippedStart !== anchor.start ? `${anchor.clippedStart} ns · clipped boundary` : anchor.time },
      ...(anchor.tile.x1 !== undefined && anchor.tile.x1 !== anchor.tile.x0 && anchor.start !== anchor.end
        ? [{ at: anchor.tile.x1, label: anchor.clippedEnd !== anchor.end ? `${anchor.clippedEnd} ns · clipped boundary` : anchor.endTime ?? 'Time unavailable' }] : []),
    ] : [];
  return <section className={`intelligence-plot-panel intelligence-plot-${panel.kind}`} data-risk-palette={panel.palette} aria-label={`${panel.label}, ${panel.unit}`}>
    <header><strong>{panel.kind === 'histogram' ? panel.label : panel.label.replace(/^(?:Observed|Eligible) CVD · /, '')}</strong><span>{evidence && `${evidence} · `}{statuses}</span></header>
    <div className="intelligence-plot-axis-title">
      <span>{histogram ? `Price · ${panel.priceUnit ?? 'unit unavailable'}` : panel.unit}</span>
      {histogram && <>
        <span className="intelligence-price-scope">Price scope: {fitted ? `visible ${marks[0]!.side} side` : 'shared across alternatives'} · visible bins {priceTicks[0]?.label ?? 'Low unavailable'} → {priceTicks.at(-1)?.label ?? 'High unavailable'} {panel.priceUnit ?? ''}{!fitted && priceScale === 'fit' ? ' · fit needs multiple native levels' : ''}</span>
        <label className="intelligence-price-scale">Price scale <select value={priceScale} onChange={event => onPriceScaleChange?.(event.currentTarget.value as 'fit' | 'shared')}>
          <option value="fit">Fit visible side</option><option value="shared">Shared across alternatives</option>
        </select></label>
      </>}
      <span className="intelligence-panel-clock">{panel.clock}</span>
    </div>
    <div className="intelligence-plot-scroll" role="region" aria-label={`${panel.label} chart horizontal scroll`} tabIndex={0}
      onKeyDown={event => {
        const host = scrollHost?.current;
        if (!host || event.target !== event.currentTarget) return;
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          event.preventDefault();
          host.scrollBy({ left: event.key === 'ArrowLeft' ? -80 : 80 });
        } else if (event.key === 'Home' || event.key === 'End') {
          event.preventDefault();
          host.scrollTo({ left: event.key === 'Home' ? 0 : host.scrollWidth - host.clientWidth });
        }
      }}>
    <div className="intelligence-plot-chart">
      {!histogram && <div className="intelligence-plot-y-axis" aria-label="Sample values">
        <span style={{ top: `${intelligenceCoordinates(high.tile).y / 3}%`, transform: high.tile.y > 750 ? 'none' : undefined }} title={yLabel(high)}>{yLabel(high)}</span>
        {high.tile.y - low.tile.y > 250 && <span style={{ top: `${intelligenceCoordinates(low.tile).y / 3}%`, transform: low.tile.y < 250 ? 'translateY(-100%)' : undefined }} title={yLabel(low)}>{yLabel(low)}</span>}
        <span className="intelligence-plot-zero-label" style={{ top: '50%' }}>0</span>
      </div>}
      <svg className="intelligence-plot-svg" viewBox={`40 ${viewport.y} 1040 ${viewport.height}`} data-price-scale={histogram ? fitted ? 'fit' : 'shared' : undefined} preserveAspectRatio="none" role="group" aria-label={`${panel.label} interactive projection; ${panel.kind === 'histogram' ? `time × price; intensity ${panel.unit}` : panel.unit}; ${statuses}`}>
        <defs>
          <pattern id={`${pattern}-long`} width="7" height="7" patternUnits="userSpaceOnUse"><path d="M0 7L7 0" className="intelligence-plot-hatch" /></pattern>
          <pattern id={`${pattern}-short`} width="7" height="7" patternUnits="userSpaceOnUse"><path d="M0 0L7 7M0 7L7 0" className="intelligence-plot-hatch" /></pattern>
          <pattern id={`${pattern}-report`} width="7" height="7" patternUnits="userSpaceOnUse"><circle cx="3" cy="3" r="1" fill="currentColor" /></pattern>
          <pattern id={`${pattern}-threshold`} width="8" height="8" patternUnits="userSpaceOnUse"><path d="M0 4H8" className="intelligence-plot-hatch" /></pattern>
          <pattern id={`${pattern}-unpainted`} width="12" height="12" patternUnits="userSpaceOnUse"><circle cx="6" cy="6" r=".55" className="intelligence-unpainted-dot" /></pattern>
        </defs>
        {histogram && <rect className="intelligence-heatmap-field" x="60" y={viewport.y} width="1000" height={viewport.height} fill={`url(#${pattern}-unpainted)`} aria-hidden="true" />}
        <path className="intelligence-plot-axis" d="M60 20V280H1060" />
        {histogram ? priceTicks.map(tick => <path key={`${tick.at}:${tick.label}`} className="intelligence-plot-grid intelligence-plot-minor" d={`M60 ${20 + (1000 - tick.at) * .26}H1060`} />)
          : [20, 85, 215, 280].map(y => <path key={y} className="intelligence-plot-grid" d={`M60 ${y}H1060`} />)}
        {histogram && ladder.map(tick => <path key={`major:${tick.at}:${tick.label}`} className="intelligence-plot-grid" d={`M60 ${20 + (1000 - tick.at) * .26}H1060`} />)}
        {timeTicks.map(mark => <path key={mark.tile.key} className="intelligence-plot-grid intelligence-plot-minor" d={`M${60 + mark.tile.x} 20V280`} />)}
        {!histogram && <path className="intelligence-plot-zero" d="M60 150H1060" />}
        {[...cursorPositions].map(x => <path key={x} className="intelligence-plot-cursor" data-flow-cursor="" data-normalized-x={x - 60} d={`M${x} 20V280`} aria-hidden="true" />)}
        {lines.map(line => <polyline key={line.key} className={`intelligence-plot-line ${line.perp ? 'intelligence-plot-perp' : ''}`} points={line.points} />)}
        <g>
          {marks.map((mark, index) => {
            const { point, bounds, label } = views[index]!;
            const missing = unavailable(mark);
            const isSelected = selected === mark.tile.key;
            const negative = intelligenceSign(mark.tile.value) === 'negative −';
            const histogram = panel.kind === 'histogram';
            const square = mark.side.endsWith('perp');
            return <g key={JSON.stringify([mark.tile.key, mark.tile.series])}
              data-intelligence-key={mark.tile.key} data-state={mark.tile.state} data-normalized-x={mark.tile.x}
              data-extent={histogram ? extentLabel(mark) : undefined}
              transform={`translate(${point.x} ${point.y})`}
              className={`intelligence-plot-mark${isSelected ? ' is-selected' : ''}${missing ? ' is-missing' : ''}${negative ? ' is-negative' : ''}${mark.side.endsWith('perp') ? ' is-perp' : ''}`}
              role="button" tabIndex={index === tabIndex ? 0 : -1} aria-pressed={isSelected}
              aria-label={label}
              onPointerDown={event => {
                if (event.isPrimary && event.button === 0) event.currentTarget.focus({ preventScroll: true });
              }}
              onClick={event => {
                event.currentTarget.focus({ preventScroll: true });
                onSelect(mark.tile.key, false);
              }}
              onKeyDown={event => inspectKey(event, marks, index, onSelect)}>
              <title>{label}</title>
              <rect className="intelligence-plot-hit" x="-13" y="-13" width="26" height="26" rx="3" />
              {bounds && !missing ? <>
                <rect className="intelligence-plot-glyph" {...bounds}
                  data-x0={mark.tile.x0} data-x1={mark.tile.x1} data-y0={mark.tile.y0} data-y1={mark.tile.y1}
                  fillOpacity={mark.tile.magnitude / 1000} />
                <rect className="intelligence-plot-pattern" {...bounds} fill={`url(#${pattern}-${panel.layer === 'report' ? 'report' : panel.layer === 'threshold' ? 'threshold' : mark.side === 'short' ? 'short' : 'long'})`} />
                {(bounds.width === 0 || bounds.height === 0) && <path className="intelligence-plot-instant" d="M0 -8V8M-4 0H4" aria-hidden="true" />}
              </> : square ? <rect className="intelligence-plot-glyph" x="-7" y="-7" width="14" height="14" fillOpacity="0.15" />
                : <circle className="intelligence-plot-glyph" r="6" fillOpacity="0.15" />}
              {missing && <path className="intelligence-plot-symbol" d="M-6 -6L6 6M-6 6L6 -6" />}
              {!missing && (intelligenceSign(mark.tile.value) === 'zero' ? <circle className="intelligence-plot-symbol" r="2" /> : panel.kind !== 'histogram' && <path className="intelligence-plot-symbol" d={negative ? 'M-4 0H4' : 'M-4 0H4M0 -4V4'} />)}
              {isSelected && <rect className="intelligence-plot-selection" x="-11" y="-11" width="22" height="22" rx="2" />}
            </g>;
          })}
        </g>
        {selectedPrices.map(tick => <path key={`price:${tick.at}`} className="intelligence-plot-cursor" d={`M60 ${20 + (1000 - tick.at) * .26}H1060`} aria-hidden="true" />)}
        {selectedTimes.map(tick => <path key={`time:${tick.at}`} className="intelligence-plot-cursor" d={`M${60 + tick.at} 20V280`} aria-hidden="true" />)}
      </svg>
      {histogram && <>
        <div className="intelligence-price-ladder" aria-label={`Native price ladder · ${panel.priceUnit ?? 'unit unavailable'}`}>
          {ladder.map(tick => <span key={`${tick.at}:${tick.label}`} data-price-at={tick.at} style={{ top: `${priceTop(tick.at)}%` }} title={`${tick.label} ${panel.priceUnit ?? ''}`}>{tick.label}</span>)}
          {selectedPrices.map((tick, index) => <span className="intelligence-selected-price" key={`selected:${index}`} data-native-price={tick.label} style={{ top: `${priceTop(tick.at)}%`, transform: index === 0 ? 'translateY(0)' : 'translateY(-100%)' }} title={`${tick.label} ${panel.priceUnit ?? ''}`}>{tick.label}</span>)}
        </div>
        <SelectedIntervalProfile panel={panel} marks={marks} anchor={anchor} onSelect={onSelect} viewport={viewport} />
      </>}
      <div className="intelligence-plot-time-axis" aria-label="UTC sample times">
        {[left, ...(right.tile.x !== left.tile.x ? [right] : [])].map(mark => <time key={mark.tile.key}
          title={timeLabel(mark, panel.kind === 'histogram')} data-normalized-x={mark.tile.x}
          data-intelligence-tick-key={mark.tile.key} data-time-ns={mark.start}
          style={{ left: `${(intelligenceCoordinates(mark.tile).x - 40) / 1040 * 100}%`, transform: mark.tile.x > 500 ? 'translateX(-100%)' : undefined }}>
          {panel.kind === 'histogram' && mark.endTime !== null ? `${compactUtc(mark.time)} → ${compactUtc(mark.endTime)}` : compactUtc(mark.time)}
        </time>)}
      </div>
      {histogram && <div className="intelligence-selected-time" aria-label="Selected native time bounds">
        {selectedTimes.map((tick, index) => <time key={index} data-normalized-x={tick.at} title={tick.label} style={{ left: `${(20 + tick.at) / 1040 * 100}%`, transform: tick.at > 500 ? 'translateX(-100%)' : undefined }}>{compactUtc(tick.label)}</time>)}
      </div>}
    </div>
    </div>
    {panel.kind === 'histogram' && <div className="intelligence-plot-intensity"><span aria-hidden="true" /><span className="intelligence-intensity-scale">0 → 1000</span>Intensity: {panel.unit} · server-normalized 0–1000, not probability.
      <span className="intelligence-unpainted-key">Dotted field = unpainted / no admitted bin · × = unavailable · 0 = observed zero</span>
      {faint && intense ? <dl><div><dt>Faintest displayed · {faint.tile.magnitude}/1000</dt><dd>{faint.tile.value} {panel.unit}</dd></div>
        <div><dt>Strongest displayed · {intense.tile.magnitude}/1000</dt><dd>{intense.tile.value} {panel.unit}</dd></div></dl>
        : <p role="status">No available intensity samples. Missing or unavailable rows are not zero.</p>}
      <p>{panel.layer === 'model' ? 'Amber / long; violet / short · modeled, never observed.' : panel.layer === 'threshold' ? 'Blue / horizontal texture · source-reported thresholds, not executions.' : 'Rose / dot texture · forced report counts, not executed quantities.'} Scale samples are exact native values, not interpolated ticks. Rectangles show server bin extents; crosshair = clipped/subpixel extent or instantaneous snapshot, not added duration.</p>
    </div>}
    <ul className="intelligence-plot-legend" aria-label="Series legend">
      {legend.map(series => <li key={series.key} title={series.marks[0]!.tile.series}><span className={series.marks[0]!.side.endsWith('perp') ? 'intelligence-plot-perp-key' : ''} aria-hidden="true">{series.marks[0]!.side.endsWith('perp') ? '□' : panel.kind === 'histogram' ? '▧' : '○'}</span> {series.label} <small>{series.marks[0]!.row.source}</small></li>)}
    </ul>
  </section>;
}

function SelectedIntervalProfile({ panel, marks, anchor, onSelect, viewport }: { panel: Panel; marks: Mark[]; anchor: Mark | undefined; onSelect: IntelligencePlotProps['onSelect']; viewport: { y: number; height: number } }) {
  const profile = useMemo(() => anchor?.start != null && anchor.end !== null
    ? marks.filter(mark => !unavailable(mark) && mark.start === anchor.start && mark.end === anchor.end && mark.tile.y0 !== undefined && mark.tile.y1 !== undefined)
    : [], [marks, anchor]);
  return <div className="intelligence-native-profile" data-risk-palette={panel.palette} role="region" aria-label="Selected interval price profile horizontal scroll" tabIndex={0}>
    <svg viewBox={`0 ${viewport.y} 180 ${viewport.height}`} preserveAspectRatio="none" role="group" aria-label="Native price bins by server-normalized intensity">
      <path className="intelligence-plot-axis" d="M8 20V280H168" />
      {[0, 500, 1000].map(value => <path key={value} className="intelligence-plot-grid" d={`M${8 + value * .16} 20V280`} />)}
      {profile.map(mark => {
        const y = 20 + (1000 - mark.tile.y1!) * .26;
        const height = (mark.tile.y1! - mark.tile.y0!) * .26;
        return <g key={mark.tile.key} className={`intelligence-native-profile-bin${mark.tile.key === anchor?.tile.key ? ' is-selected' : ''}`}
          data-cross-section-key={mark.tile.key} role="button" tabIndex={0} aria-pressed={mark.tile.key === anchor?.tile.key}
          aria-label={markLabel(mark, panel)} onClick={() => onSelect(mark.tile.key, false)}
          onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect(mark.tile.key, false); } }}>
          <title>{markLabel(mark, panel)}</title>
          <rect x="8" y={y} width={mark.tile.magnitude * .16} height={height} fillOpacity={mark.tile.magnitude / 1000} data-y0={mark.tile.y0} data-y1={mark.tile.y1} />
          {(height === 0 || mark.tile.magnitude === 0) && <path className="intelligence-plot-instant" d={`M4 ${y}H12M8 ${y - 4}V${y + 4}`} />}
        </g>;
      })}
    </svg>
    <div className="intelligence-profile-caption"><strong>Selected interval · price profile</strong><span>0 → 1000 · normalized {panel.unit}</span>
      <span>One bar / native bin · no sums</span>
      {!anchor ? <span>Select a bin</span> : profile.length === 0 ? <span role="status">No available bounded bins for this exact interval. No profile inferred.</span> : <span title={timeLabel(anchor, true)}>{compactUtc(anchor.time)}{anchor.endTime !== null && ` → ${compactUtc(anchor.endTime)}`}</span>}
    </div>
  </div>;
}

function RiskNavigation({ marks, selected, onSelect }: { marks: Mark[]; selected: string | null; onSelect: IntelligencePlotProps['onSelect'] }) {
  const navigationHelp = useId();
  const intervals = useMemo(() => {
    const groups = new Map<string, Mark[]>();
    for (const mark of marks) {
      const key = mark.start !== null && mark.end !== null ? JSON.stringify([mark.start, mark.end]) : mark.tile.key;
      const group = groups.get(key);
      if (group) group.push(mark);
      else groups.set(key, [mark]);
    }
    return [...groups.values()].sort((a, b) => a[0]!.tile.x - b[0]!.tile.x);
  }, [marks]);
  const index = intervals.findIndex(group => group.some(mark => mark.tile.key === selected));
  const group = intervals[index];
  return <div className="intelligence-risk-navigation" aria-label="Native risk chart navigation">
    <label>Snapshot / interval<select aria-describedby={navigationHelp} title={group ? timeLabel(group[0]!, true) : undefined} value={group?.[0]!.tile.key ?? ''} onChange={event => onSelect(event.currentTarget.value, false)}>
      <option value="" disabled>Select native interval</option>
      {intervals.map(items => <option key={items[0]!.tile.key} value={items[0]!.tile.key} title={timeLabel(items[0]!, true)}>{compactUtc(items[0]!.time)}{items[0]!.endTime !== null && ` → ${compactUtc(items[0]!.endTime!)}`}</option>)}
    </select></label>
    <button type="button" aria-describedby={navigationHelp} disabled={index <= 0} onClick={() => onSelect(intervals[index - 1]![0]!.tile.key, false)}>Previous interval</button>
    <button type="button" aria-describedby={navigationHelp} disabled={index < 0 || index === intervals.length - 1} onClick={() => onSelect(intervals[index + 1]![0]!.tile.key, false)}>Next interval</button>
    <label>Native price bin<select disabled={!group} value={group ? selected ?? '' : ''} onChange={event => onSelect(event.currentTarget.value, false)}>
      {!group && <option value="">Select interval first</option>}
      {group?.map(mark => <option key={mark.tile.key} value={mark.tile.key}>{mark.price ?? 'Price unavailable'} · {mark.tile.value ?? 'missing'} · {mark.tile.state}</option>)}
    </select></label>
    <p id={navigationHelp}>Changing interval selects its first published bin; exact price may change. Check Native price bin before comparing.</p>
  </div>;
}

/** Server-normalized geometry only; point and pulse extents are never widened. */
export function projectLiquidationMarks(panel: Panel): ProjectionMark[] {
  const result: ProjectionMark[] = [];
  for (const series of panel.series) for (const mark of series.marks) {
    if (unavailable(mark)) continue;
    const x0 = (mark.tile.x0 ?? mark.tile.x) / 1000;
    const x1 = mark.start !== null && mark.start === mark.end ? x0 : (mark.tile.x1 ?? mark.tile.x) / 1000;
    const sign = intelligenceSign(mark.tile.value);
    result.push({
      key: mark.tile.key, x0, x1,
      y0: (mark.tile.y0 ?? mark.tile.y) / 1000,
      y1: (mark.tile.y1 ?? mark.tile.y) / 1000,
      height: (sign === 'negative −' ? -1 : sign === 'zero' ? 0 : 1) * mark.tile.magnitude / 1000,
      tone: panel.layer === 'model' ? 'model' : sign === 'negative −' ? 'negative' : sign === 'zero' ? 'neutral' : 'positive',
      label: markLabel(mark, panel),
    });
  }
  return result;
}

/** Label actual server samples/boundaries; never interpolate an economic axis. */
export function projectLiquidationTicks(panel: Panel): { xTicks: ProjectionTick[]; yTicks: ProjectionTick[] } {
  let firstTime: ProjectionTick | undefined;
  let lastTime: ProjectionTick | undefined;
  let lowPrice: ProjectionTick | undefined;
  let highPrice: ProjectionTick | undefined;
  const time = (at: number, label: string) => {
    const tick = { at: at / 1000, label };
    if (!firstTime || tick.at < firstTime.at) firstTime = tick;
    if (!lastTime || tick.at > lastTime.at) lastTime = tick;
  };
  const price = (at: number, label: string) => {
    const tick = { at: at / 1000, label };
    if (!lowPrice || tick.at < lowPrice.at) lowPrice = tick;
    if (!highPrice || tick.at > highPrice.at) highPrice = tick;
  };
  for (const series of panel.series) for (const mark of series.marks) {
    if (unavailable(mark)) continue;
    const { tile } = mark;
    const unknownEdge = mark.boundsClipped === null && (tile.x0 === 0 || tile.x1 === 1000);
    if (tile.x0 !== undefined && tile.x1 !== undefined && tile.x0 !== tile.x1 && !unknownEdge && mark.start !== null && mark.end !== null) {
      time(tile.x0, mark.clippedStart !== mark.start ? `${mark.clippedStart} ns · clipped boundary` : mark.time);
      time(tile.x1, mark.clippedEnd !== mark.end ? `${mark.clippedEnd} ns · clipped boundary` : mark.endTime!);
    } else if (mark.start !== null || mark.row.valid_ns !== null) {
      time(tile.x, `${timeLabel(mark, true)}${unknownEdge ? ' · native interval sample; clipping unknown' : tile.x0 !== undefined && tile.x0 === tile.x1 && mark.start !== mark.end ? ' · collapsed interval sample' : ' · native time sample'}`);
    }
    if (tile.y0 !== undefined && tile.y1 !== undefined && tile.y0 !== tile.y1 && mark.priceLow !== null && mark.priceHigh !== null) {
      price(tile.y0, `${mark.priceLow} ${panel.priceUnit ?? '(price unit unavailable)'}`);
      price(tile.y1, `${mark.priceHigh} ${panel.priceUnit ?? '(price unit unavailable)'}`);
    } else if (mark.price !== null) {
      price(tile.y, `${mark.price} · native price sample`);
    }
  }
  return {
    xTicks: firstTime ? lastTime && lastTime !== firstTime ? [firstTime, lastTime] : [firstTime] : [],
    yTicks: lowPrice ? highPrice && highPrice !== lowPrice ? [lowPrice, highPrice] : [lowPrice] : [],
  };
}

function NativeCrossSection({ panel, selected, onSelect }: { panel: Panel; selected: string | null; onSelect: IntelligencePlotProps['onSelect'] }) {
  const marks = useMemo(() => panel.series.flatMap(series => series.marks), [panel]);
  const anchor = marks.find(mark => mark.tile.key === selected);
  if (!anchor) return <p className="intelligence-plot-help">Select a bin to inspect its native time / price cross section. Alternatives are never combined.</p>;
  const slice = marks.filter(mark => mark.tile.key === anchor.tile.key
    || (anchor.start !== null && anchor.end !== null && mark.start === anchor.start && mark.end === anchor.end)
    || (anchor.price !== null && mark.price === anchor.price));
  return <section className="intelligence-native-slice" aria-label="Native time / price cross section">
    <h4>Native time / price cross section</h4>
    <p>Exact matching time interval or price bin within this alternative only. Each row retains its native mass, source and side; no marginal sums, inferred boundaries or interpolation.</p>
    <div className="intelligence-plot-scroll" role="region" aria-label="Native cross section horizontal scroll" tabIndex={0}>
      <table><thead><tr><th scope="col">Cross section</th><th scope="col">Time / price</th><th scope="col">Native value / side</th><th scope="col">Source / state</th><th scope="col">Exact row</th></tr></thead>
        <tbody>{slice.map(mark => <tr key={mark.tile.key} aria-selected={selected === mark.tile.key}>
          <th scope="row">{mark.tile.key === anchor.tile.key ? 'Selected bin' : mark.start === anchor.start && mark.end === anchor.end ? 'Same interval' : 'Same price bin'}</th>
          <td>{timeLabel(mark, true)}<br />{mark.price ?? 'Price unavailable'}<br />{extentLabel(mark)}</td>
          <td>{mark.tile.value ?? 'Unavailable'} {panel.unit}<br />{mark.side}</td>
          <td>{mark.row.source}<br />{mark.tile.state}{mark.row.reason && <p>{mark.row.reason}</p>}</td>
          <td><button type="button" aria-pressed={selected === mark.tile.key} onClick={() => onSelect(mark.tile.key, true)}>Inspect {mark.tile.key}</button></td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}

function AlternativePanels({ panels, selected, onSelect, pattern, initialPriceScale }: { panels: Panel[]; selected: string | null; onSelect: IntelligencePlotProps['onSelect']; pattern: string; initialPriceScale: 'fit' | 'shared' }) {
  const [priceScale, setPriceScale] = useState(initialPriceScale);
  // One shared row identity owns both the visible alternative and the exact inspector.
  const panel = panels.find(candidate => candidate.series.some(series => series.marks.some(mark => mark.tile.key === selected))) ?? panels[0]!;
  const projection = useMemo(() => projectLiquidationMarks(panel), [panel]);
  const ticks = useMemo(() => projectLiquidationTicks(panel), [panel]);
  const anchor = selected === null ? undefined : panel.series.find(series => series.marks.some(mark => mark.tile.key === selected))?.marks.find(mark => mark.tile.key === selected);
  const marks = useMemo(() => panel.series.flatMap(series => series.marks), [panel]);
  const signed = useMemo(() => projection.some(mark => mark.height < 0), [projection]);
  const withheld = panel.series.reduce((count, series) => series.marks.reduce((total, mark) => total + Number(unavailable(mark)), count), 0);
  return <div className="intelligence-risk-alternative" data-risk-palette={panel.palette}>
    {panels.length > 1 && <label className="intelligence-plot-alternative">Separate view
      <select value={panel.key} onChange={event => {
        const next = panels.find(candidate => candidate.key === event.currentTarget.value)!;
        onSelect(next.series[0]!.marks[0]!.tile.key, false);
      }}>
        {panels.map((candidate, index) => <option key={candidate.key} value={candidate.key}>{candidate.label} · {candidate.unit} · {candidate.series[0]!.marks[0]!.row.source}{candidate.detail && ` · ${candidate.detail}`} · Alternative {index + 1}</option>)}
      </select>
    </label>}
    <RiskNavigation marks={marks} selected={selected} onSelect={onSelect} />
    <ProjectionSurface title={`${panel.label} · ${panel.series[0]!.marks[0]!.row.source}`} marks={projection} selected={selected} onSelect={key => onSelect(key, false)}
      instrument="risk" heightDomain={signed ? 'signed' : 'positive'} initialMode="plan"
      xAxis={`Time · ${panel.clock}`} yAxis={`Native price · ${panel.priceUnit ?? 'unit unavailable'}`} heightAxis={`${signed ? 'Signed server-normalized intensity · −1 to 1' : 'Server-normalized intensity · 0 to 1'} (not native units)`}
      xTicks={ticks.xTicks.map(tick => liquidationDisplayTick(tick, 'time'))} yTicks={ticks.yTicks.map(tick => liquidationDisplayTick(tick, 'price'))}
      plan={<PlotPanel panel={panel} selected={selected} onSelect={onSelect} pattern={pattern} priceScale={priceScale} onPriceScaleChange={setPriceScale} />} />
    {withheld > 0 && <p role="status">{withheld} unavailable projection {withheld === 1 ? 'row withheld' : 'rows withheld'}; not observed zero. Exact rows, states and reasons remain available in the plan and shared table.</p>}
    <details className="intelligence-plot-help"><summary>Native axis tick values</summary>
      <p>Ticks label actual displayed samples or bin boundaries, not interpolated values. Clipped boundaries use the applied window; native intervals stay unchanged. Unknown clipping is not an exact endpoint claim.</p>
      <p>Source: {panel.series[0]!.marks[0]!.row.source}. Native series: {panel.series.map(series => series.marks[0]!.tile.series).join(' · ')}.</p>
      <dl>{ticks.xTicks.map((tick, index) => <div key={`time-${index}`} data-axis="time" data-normalized-at={tick.at}><dt>Time</dt><dd>{tick.label}</dd></div>)}
        {ticks.yTicks.map((tick, index) => <div key={`price-${index}`} data-axis="price" data-normalized-at={tick.at}><dt>Price</dt><dd>{tick.label}</dd></div>)}</dl>
    </details>
    <NativeCrossSection panel={panel} selected={selected} onSelect={onSelect} />
    {anchor?.assumptions && <details className="intelligence-plot-help"><summary>Selected alternative assumptions</summary><p>{anchor.assumptions}</p></details>}
  </div>;
}

export function IntelligencePlot({ lane, selected, onSelect, basis, startNs, endNs, evidence, initialPriceScale = 'fit' }: IntelligencePlotProps) {
  const id = useId().replaceAll(':', '');
  const flowScrollHost = useRef<HTMLDivElement>(null);
  const panels = useMemo(() => projectIntelligenceLane(lane, { startNs, endNs }), [lane, startNs, endNs]);
  const selectedRow = selected === null ? null : lane.rows.find(row => row.key === selected);
  const { primary, secondary, pairs, combined } = useMemo(() => {
    const primary: Panel[] = [];
    const secondary: Panel[] = [];
    const pairs: Panel[] = [];
    const combined: Panel[] = [];
    for (const panel of panels) {
      if (panel.kind === 'divergence') secondary.push(panel);
      else {
        primary.push(panel);
        (panel.series.some(series => /(?:spot|perp)$/.test(series.marks[0]!.side)) ? pairs : combined).push(panel);
      }
    }
    return { primary, secondary, pairs, combined };
  }, [panels]);
  const flowSlice = useMemo(() => lane.id === 'flow' ? projectFlowSlice(lane, selected, basis) : null, [lane, selected, basis]);
  return <div className="intelligence-plot" data-testid="intelligence-plot" data-lane={lane.id}>
    {lane.id === 'zones' && <p className="intelligence-plot-warning">Modeled alternatives · never additive; not observed liquidations.</p>}
    {lane.id === 'thresholds' && <p className="intelligence-plot-warning">Source-reported thresholds · not executed liquidations.</p>}
    {lane.id === 'forced' && <p className="intelligence-plot-warning">Forced reports · report counts, not executed quantities.</p>}
    {flowSlice && <p className="intelligence-flow-comparison-note">
      <span title={flowSlice.anchor ? `[${flowSlice.anchor.start}, ${flowSlice.anchor.end}) ns` : undefined}>{flowSlice.synchronized && flowSlice.anchor ? `Native interval: ${compactUtc(`${flowSlice.anchor.start} ns`)} → ${compactUtc(`${flowSlice.anchor.end} ns`)}` : 'No synchronized native interval selected'}</span>
      {selectedRow && ` · ${selectedRow.status}`} · <a href={`#${id}-flow-comparison`}>Time cursor &amp; native comparison</a>
    </p>}
    {panels.length === 0 ? <p className="intelligence-plot-empty" role="status">No server projection available. {lane.note} Inspect the exact table for available rows and missing-data reasons; absence is not zero.</p> : <>
      {lane.id === 'flow' ? <div className="intelligence-plot-scroll intelligence-flow-scroll" role="region" aria-label="Aligned flow charts horizontal scroll" tabIndex={0} ref={flowScrollHost}>
      <div className="intelligence-flow-stack" aria-label="Aligned native flow comparisons">
        <div className="intelligence-flow-legend"><strong>Native CVD · {basis ?? 'selected basis'}</strong><span>○ Spot</span><span>□ Perpetual</span><span>Shared server scale · 0 baseline · × unavailable</span></div>
        {pairs.map((panel, index) => <PlotPanel key={panel.key} panel={panel} selected={selected} onSelect={onSelect} pattern={`${id}-${index}`} evidence={evidence} cursorKeys={flowSlice?.keys} scrollHost={flowScrollHost} />)}
        {combined.length > 0 && <details className="intelligence-flow-populations" open={pairs.length === 0 || combined.some(panel => panel.series.some(series => series.marks.some(mark => mark.tile.key === selected)))}>
          <summary>Combined populations · overlapping comparisons, never additive</summary>
          {combined.map((panel, index) => <PlotPanel key={panel.key} panel={panel} selected={selected} onSelect={onSelect} pattern={`${id}-combined-${index}`} evidence={evidence} cursorKeys={flowSlice?.keys} scrollHost={flowScrollHost} />)}
        </details>}
      {secondary.length > 0 && <details className="intelligence-plot-secondary">
        <summary>Increment divergence · dimensionless · separate scale</summary>
        {secondary.map((panel, index) => <PlotPanel key={panel.key} panel={panel} selected={selected} onSelect={onSelect} pattern={`${id}-secondary-${index}`} evidence={evidence} cursorKeys={flowSlice?.keys} scrollHost={flowScrollHost} />)}
      </details>}
      </div></div> : <AlternativePanels key={lane.id} panels={primary} selected={selected} onSelect={onSelect} pattern={`${id}-alternative`} initialPriceScale={initialPriceScale} />}
      <details className="intelligence-plot-help">
        <summary>Chart keys &amp; exact values</summary>
        <p>Select a mark for its exact row. Tab enters the chart; arrows, Home and End move; Enter or Space selects and focuses the exact table. Pointer selection keeps focus on the mark; Separate view keeps focus on its selector. ○ Spot / □ Perpetual; × missing. Status and exact values are in each mark’s accessible name.</p>
        <p>{lane.id === 'flow' ? 'CVD uses the shared server BTC scale. Venues and combined populations have separate aligned panels. Only explicitly contiguous samples in the same segment and clock connect; gaps remain gaps. Overlapping venue and consolidated views are not additive.' : 'Time × native-price bins; color intensity is server-normalized mass, not probability. Rectangles use only server bounds; a clipped/subpixel or instantaneous extent is never enlarged. Crosshairs and focus outlines are inspection affordances only. Point projections without bounds are labeled unavailable. / long; × short; dots report counts. Separate alternatives, sources and roles are never summed.'}</p>
      </details>
    </>}
    {flowSlice && <div id={`${id}-flow-comparison`} tabIndex={-1} role="region" aria-label="Native flow comparison chapter">
      <FlowSlice lane={lane} selected={selected} slice={flowSlice} onSelect={onSelect} evidence={evidence} />
    </div>}
    <p className="intelligence-plot-selection-status" role="status" aria-live="polite">{selectedRow ? `Selected ${selectedRow.key}: ${selectedRow.status}${selectedRow.reason ? ` — ${selectedRow.reason}` : ''}. Exact values are in the shared table.` : selected === null ? 'No row selected.' : 'Selected row is outside this page; no substitute row selected.'}</p>
    {lane.omitted > 0 && <p className="intelligence-plot-warning">{lane.omitted} rows omitted from this page. The projection does not represent the full lane.</p>}
  </div>;
}
