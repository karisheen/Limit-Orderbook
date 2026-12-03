import { useId, useMemo } from 'react';
import type { KeyboardEvent } from 'react';
import type { Lane, Row, Tile } from './intelligence-client';

export interface IntelligencePlotProps {
  lane: Lane;
  selected: string | null;
  onSelect: (key: string, focusExact?: boolean) => void;
}

type PlotKind = 'flow' | 'divergence' | 'histogram';
type Mark = { tile: Tile; row: Row; side: string; clock: string | null; start: string | null; end: string | null; segment: string | null; time: string; endTime: string | null; price: string | null };
type Series = { key: string; label: string; marks: Mark[]; segments: Mark[][] };
type Panel = { key: string; kind: PlotKind; label: string; unit: string; priceUnit: string | null; clock: string; assumptions: string | null; series: Series[] };

const unavailable = (mark: Mark) => mark.tile.value === null || /missing|unavailable|gap|suppressed|unsupported|stale/.test(mark.tile.state);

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

function utcLabel(value: string): string {
  // Presentation only: retain nonzero fractional precision and the exact value in the title.
  return value.replace(/(\.\d*?[1-9])0+Z$/, '$1Z').replace(/\.0+Z$/, 'Z').replace('T', ' ').replace(/Z$/, ' UTC');
}

/** A series/clock/unit fence is also a selection fence; keys always refer to server rows. */
export function projectIntelligenceLane(lane: Lane): Panel[] {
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
      : humanName([cell(row, 'series') ?? cell(row, 'role') ?? tile.series, cell(row, 'side')].filter(Boolean).join(':'));
    const clock = cell(row, 'clock', 'clock_domain', 'time_basis') ?? 'Clock: see lane coverage';
    const basis = cell(row, 'basis') ?? '';
    // Alternative masses and different price/quantity roles are never overlaid or summed.
    const panelKey = JSON.stringify([kind, unit, clock, basis, metric, kind === 'histogram' ? [tile.series, row.source, cell(row, 'price_unit')] : [population, legs, row.source]]);
    let panel = panels.get(panelKey);
    if (!panel) {
      panel = { key: panelKey, kind, label, unit, priceUnit: cell(row, 'price_unit'), clock, assumptions: cell(row, 'assumptions'), series: [] };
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
    const mark: Mark = {
      tile, row, start, end,
      clock: cell(row, 'clock', 'clock_domain', 'time_basis'),
      segment: cell(row, 'segment'),
      side: cell(row, 'side', 'scope', 'leg') ?? parts[0] ?? tile.series,
      time: cell(row, 'start_utc', 'time_start_utc') ?? (start === null ? row.valid_ns ?? 'Time unavailable' : `${start} ns`),
      endTime: cell(row, 'end_utc', 'time_end_utc'),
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
  if (mark.tile.x0 === undefined) return 'Point projection; bin extents unavailable';
  if (mark.start !== null && mark.start === mark.end) return 'Instantaneous snapshot; no duration';
  const collapsed = [];
  if (mark.tile.x0 === mark.tile.x1) collapsed.push('time');
  if (mark.tile.y0 === mark.tile.y1) collapsed.push('price');
  return collapsed.length ? `Clipped/subpixel ${collapsed.join(' and ')} extent; no extent inflated` : 'Time × price bin';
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

function PlotPanel({ panel, selected, onSelect, pattern }: { panel: Panel; selected: string | null; onSelect: IntelligencePlotProps['onSelect']; pattern: string }) {
  const marks = panel.series.flatMap(series => series.marks);
  const first = marks[0]!;
  const selectedIndex = marks.findIndex(mark => mark.tile.key === selected);
  const tabIndex = selectedIndex < 0 ? 0 : selectedIndex;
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
  return <section className={`intelligence-plot-panel intelligence-plot-${panel.kind}`} aria-label={`${panel.label}, ${panel.unit}`}>
    <header><strong>{panel.label}</strong><span>{statuses}</span></header>
    <div className="intelligence-plot-axis-title"><span>{panel.kind === 'histogram' ? `Price · ${panel.priceUnit ?? 'unit unavailable'}` : panel.unit}</span><span>{panel.clock}</span></div>
    <div className="intelligence-plot-scroll" role="region" aria-label={`${panel.label} chart horizontal scroll`} tabIndex={0}>
    <div className="intelligence-plot-chart">
      <div className="intelligence-plot-y-axis" aria-label="Sample values">
        <span style={{ top: `${intelligenceCoordinates(high.tile).y / 3}%`, transform: high.tile.y > 750 ? 'none' : undefined }} title={yLabel(high)}>{yLabel(high)}</span>
        {high.tile.y - low.tile.y > 250 && <span style={{ top: `${intelligenceCoordinates(low.tile).y / 3}%`, transform: low.tile.y < 250 ? 'translateY(-100%)' : undefined }} title={yLabel(low)}>{yLabel(low)}</span>}
      </div>
      <svg className="intelligence-plot-svg" viewBox="40 0 1040 300" preserveAspectRatio="none" role="group" aria-label={`${panel.label} interactive projection; ${panel.kind === 'histogram' ? `time × price; intensity ${panel.unit}` : panel.unit}; ${statuses}`}>
        <defs>
          <pattern id={`${pattern}-long`} width="7" height="7" patternUnits="userSpaceOnUse"><path d="M0 7L7 0" className="intelligence-plot-hatch" /></pattern>
          <pattern id={`${pattern}-short`} width="7" height="7" patternUnits="userSpaceOnUse"><path d="M0 0L7 7M0 7L7 0" className="intelligence-plot-hatch" /></pattern>
          <pattern id={`${pattern}-report`} width="7" height="7" patternUnits="userSpaceOnUse"><circle cx="3" cy="3" r="1" fill="currentColor" /></pattern>
        </defs>
        <path className="intelligence-plot-axis" d="M60 20V280H1060" />
        {[20, 150].map(y => <path key={y} className="intelligence-plot-grid" d={`M60 ${y}H1060`} />)}
        {panel.series.map(series => series.segments.filter(segment => segment.length > 1).map(segment => <polyline
          key={`${series.key}:${segment[0]!.tile.key}`}
          className={`intelligence-plot-line ${segment[0]!.side.endsWith('perp') ? 'intelligence-plot-perp' : ''}`}
          points={segment.map(mark => { const point = intelligenceCoordinates(mark.tile); return `${point.x},${point.y}`; }).join(' ')}
        />))}
        <g>
          {marks.map((mark, index) => {
            const point = intelligenceCoordinates(mark.tile);
            const missing = unavailable(mark);
            const isSelected = selected === mark.tile.key;
            const negative = intelligenceSign(mark.tile.value) === 'negative −';
            const histogram = panel.kind === 'histogram';
            const square = mark.side.endsWith('perp');
            const bounds = histogram && mark.tile.x0 !== undefined && mark.tile.x1 !== undefined && mark.tile.y0 !== undefined && mark.tile.y1 !== undefined
              ? { x: mark.tile.x0 - mark.tile.x, y: (mark.tile.y - mark.tile.y1) * 0.26,
                width: mark.tile.x1 - mark.tile.x0, height: (mark.tile.y1 - mark.tile.y0) * 0.26 } : null;
            return <g key={JSON.stringify([mark.tile.key, mark.tile.series])}
              data-intelligence-key={mark.tile.key} data-state={mark.tile.state}
              data-extent={histogram ? extentLabel(mark) : undefined}
              transform={`translate(${point.x} ${point.y})`}
              className={`intelligence-plot-mark${isSelected ? ' is-selected' : ''}${missing ? ' is-missing' : ''}${negative ? ' is-negative' : ''}${mark.side.endsWith('perp') ? ' is-perp' : ''}`}
              role="button" tabIndex={index === tabIndex ? 0 : -1} aria-pressed={isSelected}
              aria-label={markLabel(mark, panel)}
              onPointerDown={event => {
                if (event.isPrimary && event.button === 0) event.currentTarget.focus({ preventScroll: true });
              }}
              onClick={event => {
                event.currentTarget.focus({ preventScroll: true });
                onSelect(mark.tile.key, false);
              }}
              onKeyDown={event => inspectKey(event, marks, index, onSelect)}>
              <title>{markLabel(mark, panel)}</title>
              <rect className="intelligence-plot-hit" x="-13" y="-13" width="26" height="26" rx="3" />
              {bounds ? <>
                <rect className="intelligence-plot-glyph" {...bounds}
                  data-x0={mark.tile.x0} data-x1={mark.tile.x1} data-y0={mark.tile.y0} data-y1={mark.tile.y1}
                  fillOpacity={mark.tile.magnitude / 1000} />
                {!missing && <rect className="intelligence-plot-pattern" {...bounds} fill={`url(#${pattern}-${panel.unit === 'reports' ? 'report' : mark.side === 'short' ? 'short' : mark.side === 'long' ? 'long' : 'report'})`} />}
                {(bounds.width === 0 || bounds.height === 0) && <path className="intelligence-plot-instant" d="M0 -8V8M-4 0H4" aria-hidden="true" />}
              </> : square ? <rect className="intelligence-plot-glyph" x="-7" y="-7" width="14" height="14" fillOpacity="0.15" />
                : <circle className="intelligence-plot-glyph" r="6" fillOpacity="0.15" />}
              {missing && <path className="intelligence-plot-symbol" d="M-6 -6L6 6M-6 6L6 -6" />}
              {!missing && (intelligenceSign(mark.tile.value) === 'zero' ? <circle className="intelligence-plot-symbol" r="2" /> : panel.kind !== 'histogram' && <path className="intelligence-plot-symbol" d={negative ? 'M-4 0H4' : 'M-4 0H4M0 -4V4'} />)}
              {isSelected && <rect className="intelligence-plot-selection" x="-11" y="-11" width="22" height="22" rx="2" />}
            </g>;
          })}
        </g>
      </svg>
      <div className="intelligence-plot-time-axis" aria-label="UTC sample times">
        {[left, ...(right.tile.x !== left.tile.x ? [right] : [])].map(mark => <time key={mark.tile.key}
          title={timeLabel(mark, panel.kind === 'histogram')} data-normalized-x={mark.tile.x}
          data-intelligence-tick-key={mark.tile.key} data-time-ns={mark.start}
          style={{ left: `${(intelligenceCoordinates(mark.tile).x - 40) / 1040 * 100}%`, transform: mark.tile.x > 500 ? 'translateX(-100%)' : undefined }}>
          {panel.kind === 'histogram' && mark.endTime !== null ? `[${utcLabel(mark.time)}, ${utcLabel(mark.endTime)})` : utcLabel(mark.time)}
        </time>)}
      </div>
    </div>
    </div>
    {panel.kind === 'histogram' && <div className="intelligence-plot-intensity"><span aria-hidden="true" />Intensity: {panel.unit} · low → high (server scale). Rectangles show server bin extents; crosshair = clipped/subpixel extent or instantaneous snapshot, not added duration.</div>}
    <ul className="intelligence-plot-legend" aria-label="Series legend">
      {legend.map(series => <li key={series.key} title={series.marks[0]!.tile.series}><span className={series.marks[0]!.side.endsWith('perp') ? 'intelligence-plot-perp-key' : ''} aria-hidden="true">{series.marks[0]!.side.endsWith('perp') ? '□' : panel.kind === 'histogram' ? '▧' : '○'}</span> {series.label} <small>{series.marks[0]!.row.source}</small></li>)}
    </ul>
  </section>;
}

function AlternativePanels({ panels, selected, onSelect, pattern }: { panels: Panel[]; selected: string | null; onSelect: IntelligencePlotProps['onSelect']; pattern: string }) {
  // One shared row identity owns both the visible alternative and the exact inspector.
  const panel = panels.find(candidate => candidate.series.some(series => series.marks.some(mark => mark.tile.key === selected))) ?? panels[0]!;
  return <>
    {panels.length > 1 && <label className="intelligence-plot-alternative">Separate view
      <select value={panel.key} onChange={event => {
        const next = panels.find(candidate => candidate.key === event.currentTarget.value)!;
        onSelect(next.series[0]!.marks[0]!.tile.key, false);
      }}>
        {panels.map(candidate => <option key={candidate.key} value={candidate.key}>{candidate.label} · {candidate.unit} · {candidate.series[0]!.marks[0]!.row.source}</option>)}
      </select>
    </label>}
    <PlotPanel panel={panel} selected={selected} onSelect={onSelect} pattern={pattern} />
    {panel.assumptions && <details className="intelligence-plot-help"><summary>Selected alternative assumptions</summary><p>{panel.assumptions}</p></details>}
  </>;
}

export function IntelligencePlot({ lane, selected, onSelect }: IntelligencePlotProps) {
  const id = useId().replaceAll(':', '');
  const panels = useMemo(() => projectIntelligenceLane(lane), [lane]);
  const selectedRow = selected === null ? null : lane.rows.find(row => row.key === selected);
  const primary = panels.filter(panel => panel.kind !== 'divergence');
  const secondary = panels.filter(panel => panel.kind === 'divergence');
  return <div className="intelligence-plot" data-testid="intelligence-plot" data-lane={lane.id}>
    {lane.id === 'zones' && <p className="intelligence-plot-warning">Modeled alternatives · never additive; not observed liquidations.</p>}
    {lane.id === 'thresholds' && <p className="intelligence-plot-warning">Source-reported thresholds · not executed liquidations.</p>}
    {lane.id === 'forced' && <p className="intelligence-plot-warning">Forced reports · report counts, not executed quantities.</p>}
    {panels.length === 0 ? <p className="intelligence-plot-empty" role="status">No server projection available. {lane.note} Inspect the exact table for available rows and missing-data reasons; absence is not zero.</p> : <>
      {lane.id === 'flow' ? primary.map((panel, index) => <PlotPanel key={panel.key} panel={panel} selected={selected} onSelect={onSelect} pattern={`${id}-${index}`} />) : <AlternativePanels key={lane.id} panels={primary} selected={selected} onSelect={onSelect} pattern={`${id}-alternative`} />}
      {secondary.length > 0 && <details className="intelligence-plot-secondary">
        <summary>Increment divergence · dimensionless · separate scale</summary>
        {secondary.map((panel, index) => <PlotPanel key={panel.key} panel={panel} selected={selected} onSelect={onSelect} pattern={`${id}-secondary-${index}`} />)}
      </details>}
      <details className="intelligence-plot-help">
        <summary>Chart keys &amp; exact values</summary>
        <p>Select a mark for its exact row. Tab enters the chart; arrows, Home and End move; Enter or Space selects and focuses the exact table. Pointer selection keeps focus on the mark; Separate view keeps focus on its selector. ○ Spot / □ Perpetual; × missing. Status and exact values are in each mark’s accessible name.</p>
        <p>{lane.id === 'flow' ? 'CVD uses the shared server BTC scale. Venues and combined populations have separate aligned panels. Only explicitly contiguous samples in the same segment and clock connect; gaps remain gaps. Overlapping venue and consolidated views are not additive.' : 'Time × native-price bins; color intensity is server-normalized mass, not probability. Rectangles use only server bounds; a clipped/subpixel or instantaneous extent is never enlarged. Crosshairs and focus outlines are inspection affordances only. Point projections without bounds are labeled unavailable. / long; × short; dots report counts. Separate alternatives, sources and roles are never summed.'}</p>
      </details>
    </>}
    <p className="intelligence-plot-selection-status" role="status" aria-live="polite">{selectedRow ? `Selected ${selectedRow.key}: ${selectedRow.status}${selectedRow.reason ? ` — ${selectedRow.reason}` : ''}. Exact values are in the shared table.` : selected === null ? 'No row selected.' : 'Selected row is outside this page; no substitute row selected.'}</p>
    {lane.omitted > 0 && <p className="intelligence-plot-warning">{lane.omitted} rows omitted from this page. The projection does not represent the full lane.</p>}
  </div>;
}
