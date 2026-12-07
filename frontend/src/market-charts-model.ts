import type { Frame, Instrument, VisualGrid } from './api';

export type ChartMode = 'heatmap' | 'candles' | 'footprint' | 'profile' | 'cvd' | 'ofi';
export type ChartCursor = { time_ns: string; price: string | null };
export type ChartRange = { start_ns: string; end_ns: string };
export type PlotArea = { x: number; y: number; width: number; height: number };
export type ChartRowViewport = { first: number; count: number };
export const CHART_LIMITS = { columns: 600, rows: 256, tiles: 640, trades: 2000, footprints: 12000, dpr: 2, width: 2048, height: 1280 } as const;
export const PLOT_MARGIN = { left: 12, right: 100, top: 14, bottom: 30 } as const;

/** Only display measurements use Number. Subtract exact clocks before conversion. */
export function timeFraction(time: string, start: string, end: string): number {
  const span = BigInt(end) - BigInt(start);
  return span > 0n ? Number(BigInt(time) - BigInt(start)) / Number(span) : 0;
}
export function timeAt(fraction: number, start: string, end: string): string {
  const span = BigInt(end) - BigInt(start);
  return (BigInt(start) + span * BigInt(Math.round(fraction * 1_000_000)) / 1_000_000n).toString();
}
export function shiftedRange(range: ChartRange, fraction: number): ChartRange {
  const delta = (BigInt(range.end_ns) - BigInt(range.start_ns)) * BigInt(Math.round(fraction * 1_000_000)) / 1_000_000n;
  const start = BigInt(range.start_ns) + delta;
  const correction = start < 0n ? -start : 0n;
  return { start_ns: (start + correction).toString(), end_ns: (BigInt(range.end_ns) + delta + correction).toString() };
}
export function zoomedRange(range: ChartRange, anchor: number, factor: number, bucket: string): ChartRange {
  const span = BigInt(range.end_ns) - BigInt(range.start_ns);
  const quantum = BigInt(bucket);
  const desired = span * BigInt(Math.round(factor * 1_000_000)) / 1_000_000n;
  const columnLimit = quantum * 600n;
  const maximum = columnLimit < 1_800_000_000_000n ? columnLimit : 1_800_000_000_000n;
  const nextSpan = desired < quantum ? quantum : desired > maximum ? maximum : desired;
  const pivot = BigInt(timeAt(Math.max(0, Math.min(1, anchor)), range.start_ns, range.end_ns));
  const start = pivot - nextSpan * BigInt(Math.round(Math.max(0, Math.min(1, anchor)) * 1_000_000)) / 1_000_000n;
  return { start_ns: (start < 0n ? 0n : start).toString(), end_ns: ((start < 0n ? 0n : start) + nextSpan).toString() };
}
export function plotNumber(value: string | null | undefined): number | null {
  if (value == null) return null;
  const result = Number(value);
  return Number.isFinite(result) ? result : null;
}

function decimalParts(text: string): { coefficient: bigint; scale: number } {
  const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(text);
  if (!match) throw new Error('Price is not representable by the chart coordinate projector.');
  const fraction = match[3] ?? '';
  const scale = fraction.length - Number(match[4] ?? 0);
  if (!Number.isSafeInteger(scale) || Math.abs(scale) > 1000) throw new Error('Price coordinate precision exceeds the bounded renderer.');
  return { coefficient: BigInt(`${match[1] === '-' ? '-' : ''}${match[2]}${fraction}`), scale };
}

/** Exact bucket membership for a linked native price, without clamping off-screen prices. */
export function priceCellIndex(view: Pick<VisualGrid, 'price_min' | 'price_step' | 'rows'>, price: string): number {
  const origin = decimalParts(view.price_min), step = decimalParts(view.price_step), value = decimalParts(price);
  const scale = Math.max(origin.scale, step.scale, value.scale);
  const offset = value.coefficient * 10n ** BigInt(scale - value.scale) - origin.coefficient * 10n ** BigInt(scale - origin.scale);
  const unit = step.coefficient * 10n ** BigInt(scale - step.scale);
  if (unit <= 0n || offset < 0n || offset >= unit * BigInt(view.rows)) return -1;
  return Number(offset / unit);
}

/** The paintable bounded native span, not a quantity-weighted or rounded economic price. */
export function footprintCenterRow(view: VisualGrid): number | null {
  let first = view.rows, last = -1;
  for (let index = Math.max(0, view.footprints.length - CHART_LIMITS.footprints); index < view.footprints.length; index++) {
    const cell = view.footprints[index]!;
    try {
      if (decimalParts(cell.buy_base).coefficient <= 0n && decimalParts(cell.sell_base).coefficient <= 0n && decimalParts(cell.unknown_base).coefficient <= 0n) continue;
      const row = priceCellIndex(view, cell.price);
      if (row < 0) continue;
      first = Math.min(first, row);
      last = Math.max(last, row);
    } catch {
      // Malformed prices/quantities cannot establish a native occupied row.
    }
  }
  return last < 0 ? null : (first + last) / 2;
}

/** A display-only subset: native price quantum, cells and quantities stay intact. */
export function chartRowViewport(view: VisualGrid, mode: ChartMode, plotHeight: number, heldCenter: number | null, overview: boolean): ChartRowViewport {
  const rows = Math.max(1, view.rows);
  if (mode !== 'footprint' || overview) return { first: 0, count: rows };
  const count = Math.min(rows, Math.max(1, Number.isFinite(plotHeight) ? Math.floor(plotHeight / 20) : 1));
  const center = heldCenter !== null && Number.isFinite(heldCenter) ? heldCenter : footprintCenterRow(view) ?? (rows - 1) / 2;
  const first = Math.max(0, Math.min(rows - count, Math.round(center - (count - 1) / 2)));
  return { first, count };
}

/** Local-origin plotting avoids collapsing adjacent prices above Number's integer range.
 * This returns pixel-coordinate input only; it never aggregates or emits economic values.
 */
export function priceRowProjector(minimum: string, quantum: string): (price: string) => number {
  const origin = decimalParts(minimum);
  const step = decimalParts(quantum);
  if (step.coefficient <= 0n) throw new Error('Chart price quantum must be positive.');
  return (price: string) => {
    const value = decimalParts(price);
    const scale = Math.max(value.scale, origin.scale, step.scale);
    const offset = value.coefficient * 10n ** BigInt(scale - value.scale) - origin.coefficient * 10n ** BigInt(scale - origin.scale);
    const unit = step.coefficient * 10n ** BigInt(scale - step.scale);
    // Quotient/remainder stay local before conversion, including very small quantums.
    const ratio = Number(offset / unit) + Number(offset % unit * 1_000_000n / unit) / 1_000_000;
    if (!Number.isFinite(ratio)) throw new Error('Price lies outside the renderer coordinate range.');
    return ratio;
  };
}
export function saturation(contrast: number): number {
  return Number.isFinite(contrast) && contrast > 0 ? Math.min(1e12, Math.max(1e-12, contrast)) : 1;
}
export function intensity(value: string | null, contrast: number): number | null {
  const amount = plotNumber(value);
  return amount == null ? null : Math.max(0, Math.min(1, amount / saturation(contrast)));
}

/** Print radii use a fixed native-base cap, independent of resting-depth contrast. */
export function tradeRadius(quantity: string | null, tradeContrast = 1): number {
  return 2 + 7 * Math.sqrt(intensity(quantity, tradeContrast) ?? 0);
}

/** A sampled book is an instant, not evidence for its enclosing bucket's duration. */
export function sampledColumnMark(view: VisualGrid, column: VisualGrid['columns'][number], area: PlotArea): { left: number; width: number } | null {
  if (!column.eligible || !column.asof || !view.clock_id || column.asof.clock_id !== view.clock_id) return null;
  const time = BigInt(column.time_ns);
  if (time < BigInt(view.start_ns) || time >= BigInt(view.end_ns) || time > BigInt(view.now_ns)
    || BigInt(column.asof.receive_mono_ns) > time) return null;
  const left = area.x + timeFraction(column.time_ns, view.start_ns, view.end_ns) * area.width;
  return { left, width: Math.min(2, area.x + area.width - left) };
}

/** Native print admission is independent of depth eligibility; history remains inspectable. */
export function plotTradeInWindow(view: VisualGrid, trade: VisualGrid['trades'][number]): boolean {
  if (!view.clock_id || trade.asof.clock_id !== view.clock_id) return false;
  const time = BigInt(trade.time_ns), received = BigInt(trade.asof.receive_mono_ns);
  const start = BigInt(view.start_ns), end = BigInt(view.end_ns), now = BigInt(view.now_ns);
  return time >= start && time < end && time <= now && received <= time;
}

export type ProfileQuantityScale = { identity: string; ceiling: number; kind: 'awaiting' | 'fit' | 'manual'; fittedViewId: string | null };

/** Display magnitude only: max of the individual paintable lanes, never their sum. */
export function profileQuantityMaximum(view: VisualGrid): number {
  let maximum = 0;
  for (const cell of view.profile.slice(0, CHART_LIMITS.rows)) {
    const row = priceCellIndex(view, cell.price);
    if (row < 0 || row >= view.rows) continue;
    maximum = Math.max(maximum, plotNumber(cell.buy_base) ?? 0, plotNumber(cell.sell_base) ?? 0, plotNumber(cell.unknown_base) ?? 0);
  }
  return maximum;
}

/** One initial fit per scope. New responses, price grids and time windows cannot refit it. */
export function profileQuantityScale(previous: ProfileQuantityScale | null, view: VisualGrid, scope: string, choice?: 'fit' | number): ProfileQuantityScale {
  const identity = JSON.stringify([scope, view.instrument_id, view.generation, view.clock_id, view.time_axis.source_identity, view.time_axis.scope_id, view.quantity_unit]);
  if (choice === undefined && previous?.identity === identity && previous.kind !== 'awaiting') return previous;
  if (typeof choice === 'number' && Number.isFinite(choice) && choice > 0) {
    return { identity, ceiling: choice, kind: 'manual', fittedViewId: null };
  }
  const maximum = profileQuantityMaximum(view);
  if (maximum === 0 && choice === undefined && previous?.identity === identity && previous.kind === 'awaiting') return previous;
  return maximum > 0
    ? { identity, ceiling: maximum, kind: 'fit', fittedViewId: view.view_id }
    : { identity, ceiling: 1, kind: 'awaiting', fittedViewId: null };
}

/** Measured label extents, not a fixed five-label axis; positions are left aligned. */
export function profileQuantityTicks(ceiling: number, unit: string, width: number, measure: (label: string) => number): { label: string; left: number; fraction: number }[] {
  for (let steps = 4; steps >= 1; steps--) {
    const ticks: { label: string; left: number; fraction: number }[] = [];
    let right = -10;
    for (let index = 0; index <= steps; index++) {
      const fraction = index / steps;
      const label = `${Number((ceiling * fraction).toPrecision(3))} ${unit}`;
      const extent = measure(label);
      const left = Math.max(0, Math.min(width - extent, width * fraction - extent / 2));
      if (extent > width || left < right + 10 || ticks.some(tick => tick.label === label)) break;
      ticks.push({ label, left, fraction });
      right = left + extent;
    }
    if (ticks.length === steps + 1) return ticks;
  }
  const label = `${Number(ceiling.toPrecision(3))} ${unit}`;
  const extent = measure(label);
  return extent <= width ? [{ label, left: width - extent, fraction: 1 }] : [];
}

/** Display-only peak coverage per physical pixel, never a sum of native quantities. */
export function liquidityRasterRows(
  cells: readonly (readonly [string | null, string | null])[],
  first: number,
  count: number,
  topPx: number,
  heightPx: number,
  contrast: number,
): { top: number; rows: { bid: number | null; ask: number | null; bidUnknown: boolean; askUnknown: boolean }[] } {
  const top = Number.isFinite(topPx) ? Math.floor(topPx) : 0;
  if (!Number.isFinite(first) || !Number.isFinite(count) || !Number.isFinite(topPx)
    || !Number.isSafeInteger(top) || !Number.isFinite(heightPx) || heightPx <= 0 || count <= 0) {
    return { top, rows: [] };
  }
  const sourceRows = Math.min(cells.length, CHART_LIMITS.rows);
  first = Math.max(0, Math.min(sourceRows, Math.floor(first)));
  count = Math.max(0, Math.min(sourceRows - first, Math.floor(count)));
  if (count === 0) return { top, rows: [] };
  // Include fractional edge pixels without exceeding the bounded backing height.
  heightPx = Math.min(heightPx, CHART_LIMITS.height - (topPx - top));
  const height = Math.ceil(topPx + heightPx) - top;
  if (height <= 0 || height > CHART_LIMITS.height || !Number.isSafeInteger(top + height)) return { top, rows: [] };
  const rows = Array.from({ length: height }, () => ({
    bid: null as number | null, ask: null as number | null, bidUnknown: false, askUnknown: false,
  }));
  for (let offset = 0; offset < count; offset++) {
    const pixel = Math.max(0, Math.min(height - 1, Math.floor(topPx + heightPx * (1 - (offset + 0.5) / count)) - top));
    const row = rows[pixel]!;
    const cell = cells[first + offset]!;
    const bid = intensity(cell[0], contrast);
    const ask = intensity(cell[1], contrast);
    if (bid === null) row.bidUnknown = true;
    else row.bid = row.bid === null ? bid : Math.max(row.bid, bid);
    if (ask === null) row.askUnknown = true;
    else row.ask = row.ask === null ? ask : Math.max(row.ask, ask);
  }
  return { top, rows };
}
export function rowAt(fractionFromTop: number, rows: number): number {
  return Math.max(0, Math.min(rows - 1, Math.floor((1 - fractionFromTop) * rows)));
}
export function columnAt(view: VisualGrid, time: string): VisualGrid['columns'][number] | undefined {
  const value = BigInt(time);
  return view.columns.find(column => BigInt(column.time_ns) <= value && value < BigInt(column.end_ns));
}
export function boundedSize(width: number, height: number, deviceRatio: number) {
  const w = Math.max(1, Math.floor(width));
  const h = Math.max(1, Math.floor(height));
  const ratio = Math.min(CHART_LIMITS.dpr, Math.max(1, deviceRatio || 1), CHART_LIMITS.width / w, CHART_LIMITS.height / h);
  return { width: w, height: h, ratio, pixelWidth: Math.max(1, Math.floor(w * ratio)), pixelHeight: Math.max(1, Math.floor(h * ratio)) };
}
export function plotArea(width: number, height: number): PlotArea {
  return { x: PLOT_MARGIN.left, y: PLOT_MARGIN.top, width: Math.max(1, width - PLOT_MARGIN.left - PLOT_MARGIN.right), height: Math.max(1, height - PLOT_MARGIN.top - PLOT_MARGIN.bottom) };
}
/** Stable cache identity excludes trades, cursor and viewport time bounds. */
export function liquidityTileKey(view: Pick<VisualGrid, 'generation' | 'grid_id' | 'price_min' | 'price_step' | 'rows'>, column: Pick<VisualGrid['columns'][number], 'segment_id' | 'liquidity_hash' | 'eligible'>, contrast: number): string {
  return JSON.stringify([view.generation, view.grid_id, view.price_min, view.price_step, view.rows, column.segment_id, column.liquidity_hash, column.eligible, saturation(contrast)]);
}

/** Overlay units come from the exact session-pinned instrument, never ticker similarity. */
export function observedPriceAdmission(view: VisualGrid | null, frame: Pick<Frame, 'generation' | 'selection'> | null, instrument: Instrument | undefined): string | null {
  if (!frame || !view || frame.generation !== view.generation || frame.selection.instrument_id !== view.instrument_id) return 'Selected primary or generation does not match the native view';
  if (!instrument || instrument.instrument_id !== view.instrument_id || frame.selection.metadata_status !== 'verified'
    || instrument.metadata_status !== 'verified' || !frame.selection.metadata_version || instrument.metadata_version !== frame.selection.metadata_version) return 'Exact session-pinned instrument metadata unavailable';
  if (!instrument.base.asset_id || !instrument.quote.asset_id || !instrument.base.ticker || !instrument.quote.ticker) return 'Pinned base or quote identity unavailable';
  if (view.quantity_unit !== instrument.base.asset_id) return 'Native view quantity unit does not match the pinned base asset';
  return observedPriceUnavailable(view);
}

/** A close is already native to this grid: never map an external candle clock onto it.
 * Book eligibility is deliberately independent of executed-candle eligibility.
 */
export function observedPriceUnavailable(view: VisualGrid): string | null {
  const axis = view.time_axis;
  if (!view.instrument_id || !view.generation || !axis.source_identity || !axis.scope_id) return 'Native source, primary, generation or clock scope unavailable';
  if (!view.clock_id || axis.clock_id !== view.clock_id || axis.version !== '1' || axis.basis !== 'receive_mono_highwater' || axis.projection !== 'piecewise_receive_pair_v1') return 'Native receive clock is incompatible';
  if (axis.available_start_ns === null || axis.available_end_ns === null) return 'Native admitted clock bounds unavailable';
  return null;
}

export function observedBucketClose(view: VisualGrid, column: VisualGrid['columns'][number], viewport: ChartRowViewport): string | null {
  if (!column.candle?.eligible || !column.segment_id || observedPriceUnavailable(view)) return null;
  const start = BigInt(column.time_ns), end = BigInt(column.end_ns), now = BigInt(view.now_ns);
  if (end <= start || start < BigInt(view.start_ns) || end > BigInt(view.end_ns) || end > now
    || start < BigInt(view.time_axis.available_start_ns!) || end > BigInt(view.time_axis.available_end_ns!)) return null;
  if (column.asof && (column.asof.clock_id !== view.clock_id || BigInt(column.asof.receive_mono_ns) > end || BigInt(column.asof.receive_mono_ns) > now)) return null;
  const close = column.candle.close;
  if (plotNumber(close) === null) return null;
  const row = priceCellIndex(view, close);
  return row >= viewport.first && row < viewport.first + viewport.count ? close : null;
}
