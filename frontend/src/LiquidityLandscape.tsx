import { Fragment, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import type { VisualColumn, VisualGrid } from './api';
import type { ChartCursor, ChartRowViewport } from './market-charts-model';
import { CHART_LIMITS, intensity, observedPriceUnavailable, priceRowProjector, saturation, timeFraction } from './market-charts-model';
import { ProjectionSurface } from './ProjectionSurface';
import type { ProjectionMark } from './ProjectionSurface';
import { traderReason } from './terminal-incident';

const TIME_SLICE = 16;
const PRICE_SLICE = 16;
const TABLE_PAGE = 32;
type Side = 'bid' | 'ask';
export interface LiquidityCell {
  key: string;
  column: VisualColumn;
  row: number;
  price: string;
  priceBin: string;
  quantity: string | null;
  reason: string | null;
  admissionReason: string | null;
  start: string;
  end: string;
}

/** Identity is native provenance, not a rounded time/price or a display symbol. */
export function liquidityIdentity(view: VisualGrid, scope: string): string {
  return JSON.stringify([scope, view.time_axis.source_identity, view.generation, view.instrument_id, view.view_id,
    view.published_mono_ns, view.grid_id, view.clock_id, view.time_axis.scope_id, view.start_ns, view.end_ns, view.now_ns,
    view.price_min, view.price_step, view.rows]);
}

/** Exact bin-boundary labeling only; never a rounded price or a calculated market value. */
export function liquidityPriceBin(edge: string, step: string): string {
  const parts = (text: string) => {
    const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(text)!;
    const fraction = match[3] ?? '';
    return { coefficient: BigInt(`${match[1] === '-' ? '-' : ''}${match[2]}${fraction}`), scale: fraction.length - Number(match[4] ?? 0) };
  };
  const lower = parts(edge), quantum = parts(step);
  const scale = Math.max(0, lower.scale, quantum.scale);
  const upper = lower.coefficient * 10n ** BigInt(scale - lower.scale) + quantum.coefficient * 10n ** BigInt(scale - quantum.scale);
  const digits = (upper < 0n ? -upper : upper).toString().padStart(scale + 1, '0');
  const text = scale ? `${digits.slice(0, -scale)}.${digits.slice(-scale)}` : digits;
  return `[${edge}, ${upper < 0n ? '-' : ''}${text})`;
}

/** The consumer's draw, not the parent's delayed paint ACK, owns the readout fence. */
export function liquidityInspectionMatches(drawn: VisualGrid | null, expected: VisualGrid | null | undefined): boolean {
  return expected == null || drawn === expected;
}

export function LiquidityInspectionReadout({ drawn, expected, children }: {
  drawn: VisualGrid | null; expected: VisualGrid | null | undefined; children: ReactNode;
}) {
  return liquidityInspectionMatches(drawn, expected) ? children
    : <span role="status" data-testid="liquidity-inspection-withheld">Landscape selection withheld: the drawn native snapshot changed. Select a cell again.</span>;
}

function admittedBounds(view: VisualGrid): { start: bigint; end: bigint } {
  const start = BigInt(view.start_ns), end = BigInt(view.end_ns), now = BigInt(view.now_ns);
  const retained = view.retained_start_ns === null ? start : BigInt(view.retained_start_ns);
  // Receive-axis label coverage is not the native retained/admitted market horizon.
  return { start: retained > start ? retained : start, end: now < end ? now : end };
}

function columnReason(view: VisualGrid, column: VisualColumn, bounds = admittedBounds(view)): string | null {
  if (!column.eligible) return `Ineligible: ${column.reasons.join('; ') || 'native eligibility withheld'}`;
  if (!column.segment_id) return 'Native continuity segment unavailable';
  if (!column.asof) return 'Native asof reference unavailable';
  if (column.asof.clock_id !== view.clock_id) return 'Native asof clock mismatch';
  const time = BigInt(column.time_ns), end = BigInt(column.end_ns), reference = BigInt(column.asof.receive_mono_ns);
  if (end < time || time < bounds.start || time > bounds.end || reference > bounds.end || reference > time) return 'Outside admitted native sample boundary';
  return null;
}

function presentedLiquidityReason(reason: string | null, column: VisualColumn): string | null {
  return reason?.startsWith('Ineligible: ')
    ? `Ineligible: ${column.reasons.map(traderReason).join(' ') || 'Sample eligibility is not confirmed.'}`
    : reason;
}

export function liquidityAdmission(view: VisualGrid | null): string | null {
  if (!view) return 'No presented native VisualGrid';
  const clockReason = observedPriceUnavailable(view);
  if (clockReason) return clockReason;
  const bounds = admittedBounds(view);
  if (bounds.end < bounds.start) return 'No admitted native time interval';
  if (!view.quantity_unit || view.rows < 1 || !view.prices.length) return 'Native price grid or quantity unit unavailable';
  const first = Math.max(0, view.columns.length - CHART_LIMITS.columns);
  for (let index = first; index < view.columns.length; index++) {
    const column = view.columns[index]!;
    if (BigInt(column.time_ns) >= BigInt(view.end_ns) || columnReason(view, column, bounds)) continue;
    if (column.cells.some(cell => cell[0] !== null || cell[1] !== null)) return null;
  }
  return 'No eligible presented native liquidity cells';
}

/** Native array order is kept, including ineligible columns; slices are never ranked by quantity. */
export function liquidityColumns(view: VisualGrid): VisualColumn[] {
  const result: VisualColumn[] = [];
  for (let index = Math.max(0, view.columns.length - CHART_LIMITS.columns); index < view.columns.length; index++) {
    const column = view.columns[index]!;
    if (BigInt(column.time_ns) < BigInt(view.end_ns) && BigInt(column.end_ns) > BigInt(view.start_ns)) result.push(column);
  }
  return result;
}

/** Latest-positive / nearest-native-touch: open a sequential block, never rank or omit depth. */
export function liquidityInitialSlice(view: VisualGrid, columns: readonly VisualColumn[], viewport: ChartRowViewport): {
  side: Side; timePage: number; pricePage: number; label: string;
} {
  const bounds = admittedBounds(view);
  const rowEnd = Math.min(view.rows, view.prices.length, CHART_LIMITS.rows, viewport.first + viewport.count);
  type Candidate = { side: Side; columnIndex: number; row: number; time: bigint; touch: string | null };
  let positive: Candidate | null = null, fallback: Candidate | null = null;
  if (!observedPriceUnavailable(view)) {
    const projectRow = priceRowProjector(view.price_min, view.price_step);
    for (let columnIndex = columns.length - 1; columnIndex >= Math.max(0, columns.length - CHART_LIMITS.columns); columnIndex--) {
      const column = columns[columnIndex]!;
      if (columnReason(view, column, bounds)) continue;
      const time = BigInt(column.time_ns);
      if (positive && time <= positive.time) continue;
      for (const side of ['bid', 'ask'] as const) {
        const touch = side === 'bid' ? column.best_bid : column.best_ask;
        // Off-grid touches still locate the nearest returned row; no off-grid depth is fetched or invented.
        const touchRow = touch === null ? null : projectRow(touch);
        let selectedRow = -1, distance = Infinity;
        for (let row = viewport.first; row < Math.min(rowEnd, column.cells.length); row++) {
          const amount = intensity(column.cells[row]![side === 'bid' ? 0 : 1], 1);
          if (amount === null) continue;
          if (amount === 0) {
            if (!fallback || time > fallback.time) fallback = { side, columnIndex, row, time, touch };
            continue;
          }
          const candidateDistance = touchRow === null ? row - viewport.first : Math.abs(row - touchRow);
          if (candidateDistance < distance) { selectedRow = row; distance = candidateDistance; }
          if (distance === 0) break;
        }
        if (selectedRow >= 0) {
          positive = { side, columnIndex, row: selectedRow, time, touch };
          break;
        }
      }
    }
  }
  const chosen = positive ?? fallback;
  const rule = `Opened view ${view.view_id}: latest-positive / nearest-native-touch rule`;
  if (!chosen) return { side: 'bid', timePage: 0, pricePage: 0,
    label: `${rule}; no projectable quantity in the presented rows; first sequential slice. No evidence substituted. All slices remain accessible.` };
  return {
    side: chosen.side, timePage: Math.floor(chosen.columnIndex / TIME_SLICE), pricePage: Math.floor((chosen.row - viewport.first) / PRICE_SLICE),
    label: `${rule}; ${positive ? 'latest eligible column with positive projectable resting quantity' : 'no positive projectable quantity; latest eligible observed zero'}, ${columns[chosen.columnIndex]!.id}; ${chosen.side} row ${chosen.row + 1}, price ${view.prices[chosen.row]}${positive ? chosen.touch === null ? ' (first positive native row; touch unavailable)' : ` nearest native ${chosen.side} touch ${chosen.touch}` : ''}. Bid preferred when both sides have positive depth; equal touch distances prefer the lower native row. No amount ranking or automatic cell selection; all sequential slices remain accessible.`,
  };
}

export interface LiquiditySlice {
  cells: LiquidityCell[];
  marks: ProjectionMark[];
  start: string;
  end: string;
  firstRow: number;
  rowCount: number;
}

export function liquiditySlice(view: VisualGrid, scope: string, columns: readonly VisualColumn[], viewport: ChartRowViewport,
  timePage: number, pricePage: number, side: Side, contrast: number): LiquiditySlice {
  const firstColumn = Math.max(0, Math.floor(timePage)) * TIME_SLICE;
  const firstRow = viewport.first + Math.max(0, Math.floor(pricePage)) * PRICE_SLICE;
  const rowEnd = Math.min(view.rows, view.prices.length, CHART_LIMITS.rows, viewport.first + viewport.count, firstRow + PRICE_SLICE);
  const selectedColumns = columns.slice(firstColumn, firstColumn + TIME_SLICE);
  let firstTime = BigInt(view.end_ns), lastEnd = BigInt(view.start_ns);
  for (const column of selectedColumns) {
    const time = BigInt(column.time_ns), end = BigInt(column.end_ns);
    if (time < firstTime) firstTime = time;
    if (end > lastEnd) lastEnd = end;
  }
  const start = (firstTime > BigInt(view.start_ns) ? firstTime : BigInt(view.start_ns)).toString();
  const end = (lastEnd < BigInt(view.end_ns) ? lastEnd : BigInt(view.end_ns)).toString();
  const bounds = admittedBounds(view);
  const cells: LiquidityCell[] = [], marks: ProjectionMark[] = [];
  const identity = liquidityIdentity(view, scope);
  const viewReason = observedPriceUnavailable(view);
  const priceBins = view.prices.slice(firstRow, rowEnd).map(price => liquidityPriceBin(price, view.price_step));
  for (const column of selectedColumns) {
    const reason = viewReason ?? columnReason(view, column, bounds);
    const sampleTime = column.time_ns;
    for (let row = firstRow; row < rowEnd; row++) {
      const price = view.prices[row]!;
      const quantity = reason ? null : column.cells[row]?.[side === 'bid' ? 0 : 1] ?? null;
      const height = intensity(quantity, contrast);
      const key = JSON.stringify([identity, column.id, column.segment_id, column.liquidity_hash, column.asof, row, price, side]);
      const cellReason = reason ?? (quantity === null ? 'Absent / unknown coverage' : height === null ? 'Exact quantity outside projection range' : null);
      const priceBin = priceBins[row - firstRow]!;
      cells.push({ key, column, row, price, priceBin, quantity, reason: cellReason, admissionReason: reason, start: sampleTime, end: sampleTime });
      if (cellReason || height === null) continue;
      const x = timeFraction(sampleTime, start, end);
      marks.push({ key, x0: x, x1: x,
        y0: (row - firstRow) / (rowEnd - firstRow), y1: (row + 1 - firstRow) / (rowEnd - firstRow),
        height, tone: side === 'bid' ? 'positive' : 'negative',
        label: `${column.id} · observed boundary ${sampleTime} ns · price bin ${priceBin} · step ${view.price_step} · ${side} ${quantity} ${view.quantity_unit} · segment ${column.segment_id}; bucket end ${column.end_ns} ns is sampling metadata, not persistence` });
    }
  }
  return { cells, marks, start, end, firstRow, rowCount: Math.max(0, rowEnd - firstRow) };
}

/** Object equality also fences replacement snapshots that reuse every public ID. */
export function liquidityInspectorCursor(view: VisualGrid, selectedView: VisualGrid, scope: string, selectedScope: string, cell: LiquidityCell): ChartCursor | null {
  if (view !== selectedView || scope !== selectedScope || liquidityAdmission(view) || cell.reason ||
    !view.columns.includes(cell.column) || view.prices[cell.row] !== cell.price || columnReason(view, cell.column)) return null;
  const time = BigInt(cell.column.time_ns);
  if (time >= BigInt(view.end_ns)) return null;
  return { time_ns: cell.column.time_ns, price: cell.price };
}

/** Focus moves within price/sample axes; reaching an edge never wraps either axis. */
export function liquidityRasterFocus(index: number, sampleCount: number, rowCount: number, key: string): number | null {
  const row = Math.floor(index / sampleCount), column = index % sampleCount;
  if (key === 'ArrowRight') return row * sampleCount + Math.min(sampleCount - 1, column + 1);
  if (key === 'ArrowLeft') return row * sampleCount + Math.max(0, column - 1);
  if (key === 'ArrowDown') return Math.min(rowCount - 1, row + 1) * sampleCount + column;
  if (key === 'ArrowUp') return Math.max(0, row - 1) * sampleCount + column;
  if (key === 'Home') return 0;
  if (key === 'End') return sampleCount * rowCount - 1;
  return null;
}

/** Columns are ordinal sample slots, not intervals; only price bins have extent. */
function LiquidityDepthPlan({ slice, columns, firstColumn, side, ceiling, unit, selected, onSelect }: {
  slice: LiquiditySlice; columns: readonly VisualColumn[]; firstColumn: number;
  side: Side; ceiling: number; unit: string; selected: string | null; onSelect: (key: string) => void;
}) {
  const sampleCount = Math.min(TIME_SLICE, Math.max(0, columns.length - firstColumn));
  const focusKey = selected ?? slice.cells[slice.rowCount - 1]?.key;
  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const next = liquidityRasterFocus(index, sampleCount, slice.rowCount, event.key);
    if (next === null) return;
    event.preventDefault();
    event.currentTarget.closest('.liquidity-raster')?.querySelectorAll<HTMLButtonElement>('[data-liquidity-cell]')[next]?.focus();
  };
  return <div className="liquidity-native-plan">
    <div className="liquidity-raster-scroll" role="region" aria-label="Native depth raster: ordinal samples, not elapsed time" tabIndex={0}>
      <div className="liquidity-raster" data-side={side} style={{ gridTemplateColumns: `minmax(100px, 150px) repeat(${Math.max(1, sampleCount)}, minmax(24px, 1fr))` }}>
        <span className="liquidity-raster-axis">Native price bin<br /><small>inclusive lower edge</small></span>
        {columns.slice(firstColumn, firstColumn + TIME_SLICE).map((column, index) => {
          const previous = columns[firstColumn + index - 1];
          const gap = previous && BigInt(column.time_ns) > BigInt(previous.end_ns);
          const reset = previous && previous.segment_id !== column.segment_id;
          const delta = (BigInt(column.time_ns) - BigInt(slice.start)).toString();
          return <span key={column.id} className="liquidity-sample-label" data-break={gap || reset || undefined}
            title={`C${firstColumn + index + 1} · ${column.id} · boundary ${column.time_ns} ns · relative ${delta} ns${gap ? ' · missing sampling interval' : ''}${reset ? ' · continuity reset' : ''}`}>
            <b>C{firstColumn + index + 1}</b><small>{delta} ns</small>{(gap || reset) && <em>{gap ? 'gap' : 'reset'}</em>}
          </span>;
        })}
        {Array.from({ length: slice.rowCount }, (_, rowIndex) => {
          const offset = slice.rowCount - rowIndex - 1;
          const first = slice.cells[offset];
          if (!first) return null;
          return <Fragment key={first.row}>
            <span className="liquidity-raster-price" title={`${first.priceBin} · cursor ${first.price}`}>{first.price}</span>
            {Array.from({ length: sampleCount }, (_, columnIndex) => {
              const cell = slice.cells[columnIndex * slice.rowCount + offset]!;
              const height = cell.reason ? null : intensity(cell.quantity, ceiling);
              const state = cell.admissionReason ? 'ineligible' : cell.quantity === null ? 'unknown' : height === null ? 'unprojectable' : height === 0 ? 'zero' : 'measured';
              const label = `${cell.column.id} · observed boundary ${cell.column.time_ns} ns · price bin ${cell.priceBin} · ${side} ${cell.quantity ?? 'Absent / unknown'} ${unit} · ${presentedLiquidityReason(cell.reason, cell.column) ?? 'Eligible'}; ordinal sample slot, zero time duration`;
              return <button key={cell.key} className={`liquidity-raster-cell${cell.reason ? '' : ' projection-plan-mark'}`} data-liquidity-cell={cell.key} data-projection-key={cell.reason ? undefined : cell.key} data-state={state}
                data-column-id={cell.column.id} data-price={cell.price} data-selected={selected === cell.key}
                tabIndex={cell.key === focusKey ? 0 : -1} aria-pressed={selected === cell.key} aria-label={label} title={label}
                onClick={() => onSelect(cell.key)} onKeyDown={event => move(event, rowIndex * sampleCount + columnIndex)}>
                {height !== null && height > 0 && <i aria-hidden="true" style={{ opacity: .18 + .72 * height }} />}
                <span aria-hidden="true">{state === 'zero' ? '0' : state === 'unknown' ? '·' : state === 'ineligible' ? '×' : state === 'unprojectable' ? '!' : ''}</span>
              </button>;
            })}
          </Fragment>;
        })}
      </div>
    </div>
    <div className="liquidity-raster-key"><strong>{side === 'bid' ? 'BID' : 'ASK'}</strong><span>Ordinal C columns · zero duration</span><span>Relative ns from {slice.start}</span></div>
  </div>;
}

export function LiquidityLandscape({ view, scope, viewport, contrast, frozen, sourceLabel, synthetic, onClose, onInspect }: {
  view: VisualGrid; scope: string; viewport: ChartRowViewport; contrast: number; frozen: boolean;
  sourceLabel: string; synthetic: boolean;
  onClose: () => void; onInspect: (view: VisualGrid, cell: LiquidityCell) => void;
}) {
  const titleId = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const scene = useRef<HTMLDivElement>(null);
  const columns = useMemo(() => liquidityColumns(view), [view]);
  const [initialSlice] = useState(() => liquidityInitialSlice(view, columns, viewport));
  const ceiling = saturation(contrast);
  const [side, setSide] = useState<Side>(initialSlice.side);
  const [timePage, setTimePage] = useState(initialSlice.timePage);
  const [pricePage, setPricePage] = useState(initialSlice.pricePage);
  const [tablePage, setTablePage] = useState(0);
  const [selection, setSelection] = useState<{ view: VisualGrid; scope: string; key: string } | null>(null);
  const [visible, setVisible] = useState(false);
  const [projectionMode, setProjectionMode] = useState<'plan' | 'perspective'>('plan');
  const rows = Math.max(0, Math.min(view.rows, view.prices.length, CHART_LIMITS.rows, viewport.first + viewport.count) - viewport.first);
  const timePages = Math.max(1, Math.ceil(columns.length / TIME_SLICE));
  const latestFullPage = Math.max(0, Math.floor(columns.length / TIME_SLICE) - 1);
  const pricePages = Math.max(1, Math.ceil(rows / PRICE_SLICE));
  const timeIndex = Math.min(timePage, timePages - 1), priceIndex = Math.min(pricePage, pricePages - 1);
  const slice = useMemo(() => liquiditySlice(view, scope, columns, viewport, timeIndex, priceIndex, side, contrast),
    [view, scope, columns, viewport, timeIndex, priceIndex, side, contrast]);
  const selected = selection?.view === view && selection.scope === scope ? slice.cells.find(cell => cell.key === selection.key) ?? null : null;
  const profileColumn = useMemo(() => {
    if (selected) return selected.column;
    let latest: VisualColumn | null = null, measured: VisualColumn | null = null;
    for (const cell of slice.cells) {
      if (cell.reason) continue;
      if (!measured || BigInt(cell.column.time_ns) > BigInt(measured.time_ns)) measured = cell.column;
      if (intensity(cell.quantity, ceiling)! > 0 && (!latest || BigInt(cell.column.time_ns) > BigInt(latest.time_ns))) latest = cell.column;
    }
    return latest ?? measured ?? slice.cells[0]?.column ?? null;
  }, [selected, slice, ceiling]);
  const profileCells = slice.cells.filter(cell => cell.column === profileColumn).reverse();
  const tablePages = Math.max(1, Math.ceil(slice.cells.length / TABLE_PAGE));
  const tableIndex = Math.min(tablePage, tablePages - 1);
  const tableStart = tableIndex * TABLE_PAGE;
  const bounds = admittedBounds(view);
  const cursor = selected ? liquidityInspectorCursor(view, selection!.view, scope, selection!.scope, selected) : null;
  const choose = (key: string) => {
    const index = slice.cells.findIndex(cell => cell.key === key);
    if (index < 0) return;
    setSelection({ view, scope, key });
    setTablePage(Math.floor(index / TABLE_PAGE));
  };
  const clearSelection = () => { setSelection(null); setTablePage(0); };
  const nativePlan = <LiquidityDepthPlan slice={slice} columns={columns} firstColumn={timeIndex * TIME_SLICE}
    side={side} ceiling={ceiling} unit={view.quantity_unit} selected={selected?.key ?? null} onSelect={choose} />;

  useEffect(() => {
    const element = dialog.current, sceneElement = scene.current;
    if (!element || !sceneElement) return;
    element.showModal();
    let intersecting = false;
    const update = () => setVisible(intersecting && document.visibilityState === 'visible' &&
      !element.closest('[hidden],[inert],[aria-hidden="true"]') && element.getClientRects().length > 0);
    const intersection = new IntersectionObserver(entries => {
      intersecting = entries.at(-1)?.isIntersecting ?? false;
      update();
    });
    intersection.observe(sceneElement);
    const ancestors = new MutationObserver(update);
    for (let parent = element.parentElement; parent; parent = parent.parentElement) {
      ancestors.observe(parent, { attributes: true, attributeFilter: ['hidden', 'inert', 'aria-hidden', 'class', 'style'] });
    }
    document.addEventListener('visibilitychange', update);
    update();
    return () => { intersection.disconnect(); ancestors.disconnect(); document.removeEventListener('visibilitychange', update); element.close(); };
  }, []);

  return <dialog ref={dialog} className="liquidity-landscape" data-testid="liquidity-landscape" aria-labelledby={titleId}
    data-view-id={view.view_id} data-source-identity={view.time_axis.source_identity} data-generation={view.generation} data-clock-id={view.clock_id}
    onCancel={event => { event.preventDefault(); onClose(); }}>
    <header><div><span className="liquidity-eyebrow">NATIVE DEPTH / {view.instrument_id}</span><h2 id={titleId}>Liquidity landscape</h2></div>
      <div className="liquidity-source"><strong>{synthetic ? 'SYNTHETIC · ' : ''}{sourceLabel}</strong><span>{frozen ? 'Frozen presented pane' : 'Following presented pane snapshots'}</span></div>
      <button autoFocus onClick={onClose} aria-label="Close liquidity landscape">Close</button></header>
    <div className="liquidity-boundary-strip">
      <strong>{view.complete_window ? 'Complete native window' : 'Partial native window'}</strong>
      <span>{view.quantity_unit} · grouped step {view.price_step}</span><span>16 samples × 16 rows max</span>
      <span>No persistence between observations</span>
      <details className="liquidity-provenance"><summary>Native provenance, coverage and admitted horizon</summary>
        <div className="liquidity-expanded">
          <p>Native resting liquidity at observed sample boundaries only. Ordinal raster columns are discrete sample slots, not time intervals. Perspective sheets have zero time width. Bucket end is sampling metadata, not evidence that depth persisted. No interpolation across samples or continuity resets. No current book is substituted.</p>
          <dl><dt>Source / generation</dt><dd>{view.time_axis.source_identity} / {view.generation}</dd>
            <dt>View / publication</dt><dd>{view.view_id} / {view.published_mono_ns}</dd>
            <dt>Clock / scope</dt><dd>{view.clock_id} / {view.time_axis.scope_id}</dd>
            <dt>Requested source ns</dt><dd>{view.start_ns} → {view.end_ns}</dd>
            <dt>Admitted source ns</dt><dd>{bounds.start.toString()} → {bounds.end.toString()} · native now {view.now_ns}</dd>
            <dt>Retained start ns</dt><dd>{view.retained_start_ns ?? 'Unavailable'}</dd>
            <dt>Receive-label coverage ns</dt><dd>{view.time_axis.available_start_ns ?? 'Unavailable'} → {view.time_axis.available_end_ns ?? 'Unavailable'} · not retained market history</dd>
            <dt>Native grid / exact price step</dt><dd>{view.grid_id} / {view.price_step} · each price is the inclusive lower edge of [edge, edge + step); upper edge excluded</dd>
            <dt>Sampling / quantity unit</dt><dd>{view.sampling} / {view.quantity_unit} · bucket {view.bucket_ns} ns; no persistence claim</dd>
            <dt>Coverage</dt><dd>{view.complete_window ? 'Complete native window' : 'Partial native window'}{view.truncated ? ' · native response truncated' : ''}; per-cell nulls remain unknown. VisualGrid does not certify full venue depth.</dd>
            <dt>Reasons</dt><dd>{[...view.reasons, ...view.time_axis.reasons].map(traderReason).join(' ') || 'None reported'}</dd></dl>
          <details><summary>Diagnostic window reason codes</summary><code>{JSON.stringify({ view: view.reasons, time_axis: view.time_axis.reasons })}</code></details>
          <p data-testid="liquidity-landscape-initial-slice">{initialSlice.label}</p>
          <p role="status">Bounded slice: columns {timeIndex * TIME_SLICE + 1}–{Math.min((timeIndex + 1) * TIME_SLICE, columns.length)} of {columns.length} presented-window columns; native rows {slice.firstRow + 1}–{slice.firstRow + slice.rowCount} of {view.rows}. {view.columns.length} returned columns; {Math.max(0, view.columns.length - CHART_LIMITS.columns)} outside the chart column cap. {view.rows - rows} rows outside the presented row viewport / chart cap. {slice.marks.length} projected cells / {slice.cells.length} exact slice cells. No quantity-ranked or silent top-N cut.</p>
        </div>
      </details>
    </div>
    <div className="liquidity-controls">
      <label>Side<select aria-label="Liquidity side" value={side} onChange={event => { setSide(event.target.value as Side); clearSelection(); }}><option value="bid">Bid quantity</option><option value="ask">Ask quantity</option></select></label>
      <label>Time slice<select aria-label="Time slice" value={timeIndex} onChange={event => { setTimePage(Number(event.target.value)); clearSelection(); }}>{Array.from({ length: timePages }, (_, index) => <option key={index} value={index}>Columns {index * TIME_SLICE + 1}–{Math.min((index + 1) * TIME_SLICE, columns.length)} of {columns.length}</option>)}</select></label>
      {columns.length > TIME_SLICE && <button disabled={timeIndex === latestFullPage} title="Open the latest complete sequential sample block, including any missing or ineligible cells"
        onClick={() => { setTimePage(latestFullPage); clearSelection(); }}>Latest full slice</button>}
      <label>Price slice<select aria-label="Price slice" value={priceIndex} onChange={event => { setPricePage(Number(event.target.value)); clearSelection(); }}>{Array.from({ length: pricePages }, (_, index) => <option key={index} value={index}>Rows {viewport.first + index * PRICE_SLICE + 1}–{viewport.first + Math.min((index + 1) * PRICE_SLICE, rows)} of {view.rows}</option>)}</select></label>
      <button onClick={() => { const near = liquidityInitialSlice(view, columns, viewport); setSide(near.side); setTimePage(near.timePage); setPricePage(near.pricePage); clearSelection(); }}>Near native touch</button>
      <button disabled={priceIndex === 0} onClick={() => { setPricePage(priceIndex - 1); clearSelection(); }}>Lower rows</button>
      <button disabled={priceIndex + 1 >= pricePages} onClick={() => { setPricePage(priceIndex + 1); clearSelection(); }}>Higher rows</button>
    </div>
    <div className="liquidity-depth-legend" aria-label="Native quantity scale and coverage">
      <strong>Hard cap {ceiling} {view.quantity_unit}</strong><span>Linear bars · sides never summed</span>
      <span>0 = measured zero</span><span>· = absent / unknown</span><span>× = ineligible</span><span>! = outside projection range</span>
      <span>Raster ink: tiny nonzero has minimum visible ink; larger exact quantities saturate</span>
    </div>
    <section className="liquidity-continuity" aria-label="Sampling boundaries and continuity" data-testid="liquidity-landscape-continuity">
      <details><summary>Sampling boundaries / recording continuity · {slice.start} → {slice.end} ns</summary>
      <div className="liquidity-expanded"><p>Actual source boundaries; ordinal spacing is not elapsed time. Missing intervals and resets remain separate from measured samples. Adjacent samples do not certify continuous resting depth.</p>
      <ul>{columns.slice(timeIndex * TIME_SLICE, (timeIndex + 1) * TIME_SLICE).map((column, index) => {
        const previous = columns[timeIndex * TIME_SLICE + index - 1];
        const gap = previous && BigInt(column.time_ns) > BigInt(previous.end_ns);
        const reset = previous && previous.segment_id !== column.segment_id;
        return <li key={column.id} data-column-id={column.id} data-segment-id={column.segment_id}>
          <strong>{column.time_ns} ns</strong> · segment {column.segment_id || 'unavailable'} · {reset ? 'Recorded continuity reset; never joined' : previous ? 'Same recorded continuity segment' : 'First returned boundary'}
          {gap ? ` · Missing sampling interval [${previous.end_ns}, ${column.time_ns}) ns; no supplied samples` : ' · No missing sampling interval reported here'}
          {' · '}{presentedLiquidityReason(columnReason(view, column), column) ?? 'Admitted boundary'} · bucket [{column.time_ns}, {column.end_ns}) ns (metadata only)
          <details><summary>Diagnostic reason codes &amp; native asof</summary>{column.reasons.join('; ') || 'None reported'}<code>{column.asof ? JSON.stringify(column.asof) : 'Unavailable'}</code></details>
        </li>;
      })}</ul></div></details>
    </section>
    <div className="liquidity-measurement">
      <div ref={scene} data-testid="liquidity-landscape-scene">
        {visible ? <ProjectionSurface title={`${synthetic ? 'SYNTHETIC · ' : ''}Native liquidity · observed sample boundary × native price bin`} marks={slice.marks} selected={selected?.key ?? null} onSelect={choose}
          instrument="depth" heightDomain="positive"
          xAxis="Plan: ordinal samples / 3D: actual source ns" yAxis={`Native price bin · step ${view.price_step}`} heightAxis={`${side} quantity · cap ${ceiling} ${view.quantity_unit}`}
          xTicks={[{ at: 0, label: slice.start }, { at: 1, label: slice.end }]}
          yTicks={slice.rowCount > 1 ? [{ at: 0, label: view.prices[slice.firstRow]! }, { at: (slice.rowCount - 1) / slice.rowCount, label: view.prices[slice.firstRow + slice.rowCount - 1]! }] : slice.rowCount === 1 ? [{ at: 0, label: view.prices[slice.firstRow]! }] : []}
          initialMode={projectionMode} onModeChange={setProjectionMode} plan={nativePlan} /> : nativePlan}
      </div>
      <section className="liquidity-profile" aria-label="Selected sample paired bid and ask ladder" data-testid="liquidity-landscape-profile" data-column-id={profileColumn?.id}>
        <header><h3>Sample price profile</h3><span>{selected ? 'Selected sample' : 'Preview · native sample in slice'}</span></header>
        <label>Sample<select aria-label="Price profile sample" value={profileColumn?.id ?? ''} onChange={event => {
          const cell = slice.cells.find(cell => cell.column.id === event.target.value && cell.row === (selected?.row ?? slice.firstRow));
          if (cell) choose(cell.key);
        }}>{columns.slice(timeIndex * TIME_SLICE, (timeIndex + 1) * TIME_SLICE).map((column, index) => <option key={column.id} value={column.id}>C{timeIndex * TIME_SLICE + index + 1} · {column.time_ns} ns</option>)}</select></label>
        <p className="liquidity-profile-boundary">{profileColumn?.time_ns ?? 'No sample'} ns · {view.quantity_unit}<br />{profileColumn?.id}</p>
        <div className="liquidity-ladder-ruler"><span>BID<br />{ceiling} ← 0</span><span>PRICE<br />lower edge</span><span>ASK<br />0 → {ceiling}</span></div>
        <div className="liquidity-ladder-rows">
          {profileCells.map(cell => <button key={cell.key} className="liquidity-ladder-row" data-selected={selected?.key === cell.key}
            aria-label={`Select ${side} cell ${cell.column.id} / ${cell.price} from paired ladder`} aria-pressed={selected?.key === cell.key} onClick={() => choose(cell.key)}>
            {(['bid', 'price', 'ask'] as const).map(lane => {
              if (lane === 'price') return <span key={lane} className="liquidity-ladder-price" title={`${cell.priceBin} · step ${view.price_step}`}>{cell.price}</span>;
              const quantity = cell.column.cells[cell.row]?.[lane === 'bid' ? 0 : 1] ?? null;
              const height = cell.admissionReason ? null : intensity(quantity, ceiling);
              const text = cell.admissionReason ? 'Ineligible' : quantity ?? 'Absent / unknown';
              return <span key={lane} className="liquidity-ladder-quantity" data-side={lane} data-state={cell.admissionReason ? 'ineligible' : quantity === null ? 'unknown' : height === null ? 'unprojectable' : height === 0 ? 'zero' : 'measured'} title={`${lane} ${text} ${view.quantity_unit}${height === null && quantity !== null && !cell.admissionReason ? ' · Exact quantity outside projection range' : ''}`}>
                {height !== null && height > 0 && <i aria-hidden="true" style={{ width: `${height * 100}%` }} />}<b>{text}</b>
              </span>;
            })}
          </button>)}
        </div>
        <p className="liquidity-profile-note">One native sample, not a time sum. Each side has its own 0–{ceiling} {view.quantity_unit} ruler. Click a row to select the active {side} side.</p>
        <details><summary>Sample references &amp; coverage</summary><div className="liquidity-expanded"><p>Native best bid {profileColumn?.best_bid ?? 'Unavailable'} · best ask {profileColumn?.best_ask ?? 'Unavailable'} · no inferred touch</p>
          <p>{profileCells[0] ? presentedLiquidityReason(profileCells[0].admissionReason, profileCells[0].column) ?? 'Admitted sample' : 'No sample'} · {profileColumn?.reasons.map(traderReason).join(' ') || 'No column reasons reported'}</p>
          <p>Segment {profileColumn?.segment_id ?? 'Unavailable'} · hash {profileColumn?.liquidity_hash ?? 'Unavailable'}</p>
          <code>{profileColumn?.asof ? JSON.stringify(profileColumn.asof) : 'Native asof unavailable'}</code></div></details>
      </section>
    </div>
    <section data-testid="liquidity-landscape-selection" data-column-id={selected?.column.id} data-price={selected?.price} aria-label="Selected native liquidity cell">
      <p>{selected ? `Column ${selected.column.id} · observed boundary ${selected.column.time_ns} ns · price bin ${selected.priceBin} · exact step ${view.price_step} · cursor lower edge ${selected.price} · ${side} ${selected.quantity ?? 'Absent'} ${view.quantity_unit} · ${presentedLiquidityReason(selected.reason, selected.column) ?? 'Eligible'}`
        : selection ? 'Presented snapshot or slice changed; select a cell again.' : 'Select a surface cell or exact table row. Raster and paired ladder selections stay in this pane.'}</p>
      <button disabled={!cursor} onClick={() => { if (selected && cursor) onInspect(view, selected); }}>Inspect selected cell in chart</button>
      <details><summary>Exact chart handoff</summary><p>Explicit pane-local exact time/price handoff only. Freeze, time range, other cursors and source/replay position are unchanged.{!frozen ? ' Freeze the pane before opening to hold a snapshot for inspection.' : ''}</p></details>
    </section>
    <details className="liquidity-exact" open><summary>Exact native table · {slice.cells.length} cells · quantities, eligibility &amp; historical asof</summary>
    <nav className="liquidity-controls" aria-label="Exact liquidity table pages"><button disabled={tableIndex === 0} onClick={() => setTablePage(tableIndex - 1)}>Previous exact rows</button><span>Exact rows {slice.cells.length ? tableStart + 1 : 0}–{Math.min(tableStart + TABLE_PAGE, slice.cells.length)} of {slice.cells.length} in this slice · page {tableIndex + 1} / {tablePages}</span><button disabled={tableIndex + 1 >= tablePages} onClick={() => setTablePage(tableIndex + 1)}>Next exact rows</button></nav>
    <div className="liquidity-table-scroll" role="region" aria-label="Exact native liquidity table, scroll for all columns" tabIndex={0}>
      <table data-testid="liquidity-landscape-table"><caption>Exact native strings · historical sample asof, never the current session delivery · {view.quantity_unit} · price bins include lower edge and exclude upper edge · exact step {view.price_step}</caption>
        <thead><tr><th scope="col">Cell</th><th scope="col">Native column ID</th><th scope="col">Observed boundary ns</th><th scope="col">Sampling bucket end ns (not persistence)</th><th scope="col">Exact price bin [lower, upper)</th><th scope="col">Bid quantity</th><th scope="col">Ask quantity</th><th scope="col">Eligibility / coverage</th><th scope="col">Continuity segment</th><th scope="col">Liquidity hash</th><th scope="col">Admitted sample boundary ns</th><th scope="col">Native asof reference</th></tr></thead>
        <tbody>{slice.cells.slice(tableStart, tableStart + TABLE_PAGE).map(cell => <tr key={cell.key} data-column-id={cell.column.id} data-price={cell.price} data-segment-id={cell.column.segment_id} data-liquidity-hash={cell.column.liquidity_hash} data-selected={selected?.key === cell.key}>
          <td><button aria-label={`Select cell ${cell.column.id} / ${cell.price}`} aria-pressed={selected?.key === cell.key} onClick={() => choose(cell.key)}>Select</button></td>
          <td>{cell.column.id}</td><td>{cell.column.time_ns}</td><td>{cell.column.end_ns}</td><td>{cell.priceBin}<br />step {view.price_step} · cursor {cell.price}</td>
          <td>{cell.admissionReason ? 'Ineligible' : cell.column.cells[cell.row]?.[0] ?? 'Absent / unknown'}</td>
          <td>{cell.admissionReason ? 'Ineligible' : cell.column.cells[cell.row]?.[1] ?? 'Absent / unknown'}</td>
          <td>{presentedLiquidityReason(cell.reason, cell.column) ?? 'Eligible'}{cell.column.reasons.length ? ` · ${cell.column.reasons.map(traderReason).join(' ')}` : ''}</td><td>{cell.column.segment_id}</td><td>{cell.column.liquidity_hash}</td>
          <td>{cell.admissionReason ? 'Not admitted' : cell.start}</td><td><code>{cell.column.asof ? JSON.stringify(cell.column.asof) : 'Unavailable'}</code></td>
        </tr>)}</tbody>
      </table>
    </div>
    </details>
  </dialog>;
}
