import type { VisualGrid } from './api';
import { chartTimeTicks } from './chart-time';
import type { ChartTimeZone } from './chart-time';
import { CHART_LIMITS, boundedSize, intensity, liquidityRasterRows, liquidityTileKey, observedBucketClose, plotArea, plotNumber, priceCellIndex, priceRowProjector, profileQuantityTicks, saturation, timeFraction } from './market-charts-model';
import type { ChartCursor, ChartMode, ChartRowViewport, PlotArea } from './market-charts-model';
import { THEMES, type Theme } from './orderflow/lib/theme';

type Column = VisualGrid['columns'][number];
type Surface = { canvas: HTMLCanvasElement; context: CanvasRenderingContext2D };
type LiquidityTile = { canvas: HTMLCanvasElement; raster?: { top: number; unknown: [boolean, boolean][] } };
type FootprintBucket = { left: number; laneWidth: number; compact: boolean };
export type RenderReport = { duration: number; tiles: number; allocated: number; dirty: number; trades: number; omittedTrades: number; omittedCells: number; pixelWidth: number; pixelHeight: number; compactFootprint: boolean; compactLiquidity: boolean; footprintProtectedLabels: number };
export type RenderOptions = { mode: ChartMode; contrast: number; profileQuantityCeiling?: number; showTrades: boolean; showQuotes: boolean; timeZone: ChartTimeZone; rowViewport: ChartRowViewport; quoteUnit?: string; observedPriceOverlay?: boolean; observedPriceAdmissionReason?: string | null };

const FOOTPRINT_LANES = [
  [0, 'sell_base', 'sell', 'SELL'],
  [1, 'buy_base', 'buy', 'BUY'],
  [2, 'unknown_base', 'unknown', '?'],
] as const;

const PALETTE_TOKENS = {
  background: '--bg-chart', missing: '--bg-panel-alt', hatch: '--border',
  grid: '--grid', text: '--text-secondary', cursor: '--text-primary',
  bid: '--buy', ask: '--sell', buy: '--buy', sell: '--sell',
  unknown: '--text-secondary', metric: '--vwap', warning: '--warn',
} as const;
type ChartPalette = Record<keyof typeof PALETTE_TOKENS, string>;

/** Bounded two-side column tiles; compact rasters include a fractional-edge pixel. */
export class MarketRenderer {
  private readonly tiles = new Map<string, LiquidityTile>();
  private readonly base: Surface;
  private readonly overlay: Surface;
  private readonly cursor: Surface;
  private width = 1;
  private height = 1;
  private geometry = '';
  private drawn = new Map<string, string>();
  private identity = '';
  private size = boundedSize(1, 1, 1);
  private allocated = 0;
  private colors = Object.fromEntries(Object.entries(PALETTE_TOKENS).map(([key, token]) => [key, THEMES['dark-dull'][token]])) as ChartPalette;
  private font = 'ui-monospace, "SFMono-Regular", Menlo, Consolas, "Liberation Mono", monospace';

  constructor(base: HTMLCanvasElement, overlay: HTMLCanvasElement, cursor: HTMLCanvasElement) {
    const surface = (canvas: HTMLCanvasElement): Surface => {
      const context = canvas.getContext('2d', { alpha: false });
      if (!context) throw new Error('Canvas2D is unavailable in this browser. Exact chart data remains available below.');
      return { canvas, context };
    };
    this.base = surface(base);
    // Transparent overlays must not erase the underlying liquidity layer.
    const transparent = (canvas: HTMLCanvasElement): Surface => {
      const context = canvas.getContext('2d');
      if (!context) throw new Error('Canvas2D overlay is unavailable.');
      return { canvas, context };
    };
    this.overlay = transparent(overlay);
    this.cursor = transparent(cursor);
    this.updateTheme();
  }

  /** Theme changes invalidate colored tiles, never source identity or the viewport. */
  updateTheme(): boolean {
    const style = getComputedStyle(this.base.canvas);
    const fallback = THEMES[(this.base.canvas.closest('[data-theme]')?.getAttribute('data-theme') ?? 'dark-dull') as Theme] ?? THEMES.dark;
    const colors = Object.fromEntries(Object.entries(PALETTE_TOKENS).map(([key, token]) => [key, style.getPropertyValue(token).trim() || fallback[token]])) as ChartPalette;
    const font = style.getPropertyValue('--font-mono').trim() || this.font;
    if (font === this.font && Object.keys(colors).every(key => colors[key as keyof ChartPalette] === this.colors[key as keyof ChartPalette])) return false;
    this.colors = colors;
    this.font = font;
    this.clearTiles();
    this.drawn.clear();
    this.geometry = '';
    return true;
  }


  resize(width: number, height: number, dpr: number) {
    const next = boundedSize(width, height, dpr);
    if (this.size.width === next.width && this.size.height === next.height && this.size.ratio === next.ratio) return false;
    this.width = next.width;
    this.height = next.height;
    this.size = next;
    for (const { canvas, context } of [this.base, this.overlay, this.cursor]) {
      canvas.width = next.pixelWidth;
      canvas.height = next.pixelHeight;
      context.setTransform(next.ratio, 0, 0, next.ratio, 0, 0);
      context.imageSmoothingEnabled = false;
    }
    this.geometry = '';
    return true;
  }

  private tile(view: VisualGrid, column: Column, contrast: number): HTMLCanvasElement {
    const key = liquidityTileKey(view, column, contrast);
    const cached = this.tiles.get(key);
    if (cached) {
      this.tiles.delete(key);
      this.tiles.set(key, cached);
      return cached.canvas;
    }
    const canvas = document.createElement('canvas');
    canvas.width = 2;
    canvas.height = Math.max(1, Math.min(CHART_LIMITS.rows, view.rows));
    const context = canvas.getContext('2d');
    if (!context) throw new Error('Unable to allocate liquidity tile.');
    context.fillStyle = this.colors.background;
    context.fillRect(0, 0, 2, canvas.height);
    for (let row = 0; row < canvas.height; row++) {
      const cell = column.cells[row];
      const bid = column.eligible ? intensity(cell?.[0] ?? null, contrast) : null;
      const ask = column.eligible ? intensity(cell?.[1] ?? null, contrast) : null;
      const occupiedSide = bid != null && bid > 0 && ask === 0 ? 0 : ask != null && ask > 0 && bid === 0 ? 1 : null;
      for (let side = 0; side < 2; side++) {
        const sourceSide = occupiedSide ?? side;
        const value = sourceSide === 0 ? bid : ask;
        context.globalAlpha = value == null ? 1 : value * value;
        context.fillStyle = value == null ? this.colors.missing : sourceSide === 0 ? this.colors.bid : this.colors.ask;
        context.fillRect(side, canvas.height - row - 1, 1, 1);
      }
    }
    context.globalAlpha = 1;
    this.cacheTile(key, { canvas });
    return canvas;
  }

  private compactTile(view: VisualGrid, column: Column, contrast: number, first: number, count: number, topPx: number, heightPx: number): LiquidityTile {
    const key = JSON.stringify([liquidityTileKey(view, column, contrast), this.colors.bid, this.colors.ask, this.colors.background, this.colors.missing, first, count, topPx, heightPx]);
    const cached = this.tiles.get(key);
    if (cached) {
      this.tiles.delete(key);
      this.tiles.set(key, cached);
      return cached;
    }
    const { top, rows } = liquidityRasterRows(column.eligible ? column.cells : [], first, count, topPx, heightPx, contrast);
    const canvas = document.createElement('canvas');
    canvas.width = 2;
    canvas.height = rows.length;
    const context = canvas.getContext('2d');
    if (!context) throw new Error('Unable to allocate compact liquidity tile.');
    context.fillStyle = this.colors.background;
    context.fillRect(0, 0, 2, canvas.height);
    const unknown: [boolean, boolean][] = [];
    for (let row = 0; row < rows.length; row++) {
      const { bid, ask, bidUnknown, askUnknown } = rows[row]!;
      const occupiedSide = bid != null && bid > 0 && ask === 0 && !askUnknown ? 0 : ask != null && ask > 0 && bid === 0 && !bidUnknown ? 1 : null;
      const mask: [boolean, boolean] = [bidUnknown, askUnknown];
      for (let side = 0; side < 2; side++) {
        const sourceSide = occupiedSide ?? side;
        const value = sourceSide === 0 ? bid : ask;
        mask[side] = sourceSide === 0 ? bidUnknown : askUnknown;
        context.globalAlpha = value == null ? 1 : value * value;
        context.fillStyle = value == null ? this.colors.missing : sourceSide === 0 ? this.colors.bid : this.colors.ask;
        context.fillRect(side, row, 1, 1);
      }
      unknown.push(mask);
    }
    context.globalAlpha = 1;
    const tile = { canvas, raster: { top, unknown } };
    this.cacheTile(key, tile);
    return tile;
  }

  private cacheTile(key: string, tile: LiquidityTile) {
    this.tiles.set(key, tile);
    this.allocated++;
    while (this.tiles.size > CHART_LIMITS.tiles) {
      const oldest = this.tiles.keys().next().value as string | undefined;
      if (oldest === undefined) break;
      const evicted = this.tiles.get(oldest);
      if (evicted) { evicted.canvas.width = 0; evicted.canvas.height = 0; }
      this.tiles.delete(oldest);
    }
  }

  render(view: VisualGrid, options: RenderOptions): RenderReport {
    const started = performance.now();
    const identity = `${view.generation}:${view.grid_id}`;
    if (identity !== this.identity) {
      this.clearTiles();
      this.identity = identity;
      this.geometry = '';
    }
    const area = plotArea(this.width, this.height);
    const x = (time: string) => area.x + timeFraction(time, view.start_ns, view.end_ns) * area.width;
    const priceRow = priceRowProjector(view.price_min, view.price_step);
    const { first, count } = options.rowViewport;
    const y = (price: string) => area.y + area.height - (priceRow(price) - first) / count * area.height;
    const columns = view.columns.slice(-CHART_LIMITS.columns);
    const ctx = this.base.context;
    const geometry = JSON.stringify([this.width, this.height, this.size.ratio, view.grid_id, view.start_ns, view.end_ns, view.price_min, view.rows, first, count, options.mode, saturation(options.contrast), options.timeZone, options.quoteUnit]);
    let dirty = 0;
    let compactFootprint = false;
    const compactLiquidity = options.mode === 'heatmap' && area.height * this.size.ratio < count;
    let footprintBuckets: Map<string, FootprintBucket> | undefined;
    let footprintLanes = 2;
    const footprintMasks: [number, number, number, number][] = [];
    if (options.mode === 'heatmap') {
      const current = new Map(columns.map(column => [column.id, liquidityTileKey(view, column, options.contrast)]));
      const reset = geometry !== this.geometry || [...this.drawn.keys()].some(id => !current.has(id));
      if (reset) {
        ctx.fillStyle = this.colors.background;
        ctx.fillRect(0, 0, this.width, this.height);
        this.missing(ctx, area.x, area.y, area.width, area.height);
      }
      ctx.save();
      ctx.beginPath(); ctx.rect(area.x, area.y, area.width, area.height); ctx.clip();
      for (const column of columns) {
        if (!reset && this.drawn.get(column.id) === current.get(column.id)) continue;
        const left = x(column.time_ns);
        const width = x(column.end_ns) - left;
        if (width <= 0 || left >= area.x + area.width || left + width <= area.x) continue;
        ctx.clearRect(left, area.y, width, area.height);
        const tile = compactLiquidity ? this.compactTile(view, column, options.contrast, first, count, area.y * this.size.ratio, area.height * this.size.ratio) : null;
        if (tile?.raster) {
          // One source raster row per backing pixel: no nearest-neighbor row loss.
          ctx.drawImage(tile.canvas, left, tile.raster.top / this.size.ratio, width, tile.canvas.height / this.size.ratio);
        } else {
          const nativeTile = this.tile(view, column, options.contrast);
          ctx.drawImage(nativeTile, 0, view.rows - first - count, 2, count, left, area.y, width, area.height);
        }
        if (!column.eligible) this.missing(ctx, left, area.y, width, area.height);
        else if (tile?.raster) {
          // Hatch every unknown contributor, including pixels with a known maximum.
          // Do not erase that observed maximum with the missing-depth background.
          const { top, unknown } = tile.raster;
          for (let side = 0; side < 2; side++) {
            let start = -1;
            for (let row = 0; row <= unknown.length; row++) {
              const missing = row < unknown.length && unknown[row]![side];
              if (missing && start < 0) start = row;
              if (!missing && start >= 0) {
                this.missing(ctx, left + side * width / 2, (top + start) / this.size.ratio, width / 2, (row - start) / this.size.ratio, false);
                start = -1;
              }
            }
          }
        } else {
          // Unknown side depth is hatched; observed zero keeps the unmarked canvas.
          // Coalesce adjacent unknown rows so bounded tiles do not create a path per cell.
          const height = area.height / count;
          for (let side = 0; side < 2; side++) {
            let start = -1;
            for (let row = first; row <= first + count; row++) {
              const unknown = row < first + count && column.cells[row]?.[side] == null;
              if (unknown && start < 0) start = row;
              if (!unknown && start >= 0) {
                this.missing(ctx, left + side * width / 2, area.y + area.height - (row - first) * height, width / 2, (row - start) * height);
                start = -1;
              }
            }
          }
        }
        dirty++;
      }
      ctx.restore();
      this.drawn = current;
    } else {
      ctx.fillStyle = this.colors.background;
      ctx.fillRect(0, 0, this.width, this.height);
      ctx.save();
      ctx.beginPath(); ctx.rect(area.x, area.y, area.width, area.height); ctx.clip();
      if (options.mode !== 'profile' && options.mode !== 'footprint') {
        this.missing(ctx, area.x, area.y, area.width, area.height);
        for (const column of columns) {
          const available = options.mode === 'candles' ? column.candle?.eligible : options.mode === 'cvd' || options.mode === 'ofi' ? column[options.mode]?.eligibility.eligible : column.eligible;
          if (available) { ctx.fillStyle = this.colors.background; ctx.fillRect(x(column.time_ns), area.y, x(column.end_ns) - x(column.time_ns), area.height); }
        }
      }
      if (options.mode === 'candles') {
        for (const column of columns) {
          const candle = column.candle;
          if (!candle?.eligible) continue;
          const middle = (x(column.time_ns) + x(column.end_ns)) / 2;
          const width = Math.max(1, Math.min(18, (x(column.end_ns) - x(column.time_ns)) * 0.65));
          ctx.strokeStyle = ctx.fillStyle = priceRow(candle.close) >= priceRow(candle.open) ? this.colors.buy : this.colors.sell;
          ctx.beginPath(); ctx.moveTo(middle, y(candle.high)); ctx.lineTo(middle, y(candle.low)); ctx.stroke();
          ctx.fillRect(middle - width / 2, Math.min(y(candle.open), y(candle.close)), width, Math.max(1, Math.abs(y(candle.close) - y(candle.open))));
        }
      } else if (options.mode === 'footprint') {
        const rowHeight = area.height / count;
        const bucketWidth = Number(BigInt(view.bucket_ns)) / Number(BigInt(view.end_ns) - BigInt(view.start_ns)) * area.width;
        const cells = view.footprints.slice(-CHART_LIMITS.footprints).filter(cell => {
          const row = priceCellIndex(view, cell.price);
          return row >= first && row < first + count && x(cell.time_ns) < area.x + area.width && x(cell.time_ns) + bucketWidth > area.x;
        });
        const unknown = cells.some(cell => plotNumber(cell.unknown_base) !== 0);
        footprintLanes = unknown ? 3 : 2;
        const lanes = footprintLanes;
        const candleSpace = 10;
        const buckets = new Map<string, FootprintBucket>();
        footprintBuckets = buckets;
        // Cache bounded, visible bucket geometry for cells and headers alike. A partial edge
        // bucket must not decide whether any other bucket can display its exact quantities.
        const bucketAt = (time: string): FootprintBucket => {
          const cached = buckets.get(time);
          if (cached) return cached;
          const bucketLeft = x(time);
          const visibleLeft = Math.max(area.x, bucketLeft);
          const visibleWidth = Math.max(0, Math.min(area.x + area.width, bucketLeft + bucketWidth) - visibleLeft);
          const detailedLaneWidth = (visibleWidth - candleSpace - 8) / lanes;
          const compact = rowHeight < 18 || detailedLaneWidth < 34;
          const bucket = {
            left: visibleLeft + (compact ? 0 : candleSpace),
            laneWidth: compact ? visibleWidth / lanes : detailedLaneWidth,
            compact,
          };
          buckets.set(time, bucket);
          return bucket;
        };
        ctx.font = `11px ${this.font}`;
        ctx.strokeStyle = this.colors.grid; ctx.lineWidth = 1;
        ctx.beginPath();
        for (let row = 0; row <= count; row++) {
          const py = area.y + row * rowHeight;
          ctx.moveTo(area.x, py); ctx.lineTo(area.x + area.width, py);
        }
        ctx.stroke();
        for (const column of columns) {
          const bucket = bucketAt(column.time_ns);
          const candle = column.candle;
          if (candle?.eligible && !bucket.compact) {
            const middle = bucket.left - 5;
            ctx.strokeStyle = ctx.fillStyle = priceRow(candle.close) >= priceRow(candle.open) ? this.colors.buy : this.colors.sell;
            ctx.beginPath(); ctx.moveTo(middle, y(candle.high)); ctx.lineTo(middle, y(candle.low)); ctx.stroke();
            ctx.fillRect(middle - 2, Math.min(y(candle.open), y(candle.close)), 4, Math.max(1, Math.abs(y(candle.close) - y(candle.open))));
          }
        }
        ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
        for (const cell of cells) {
          const { left, laneWidth, compact } = bucketAt(cell.time_ns);
          const top = area.y + area.height - (priceCellIndex(view, cell.price) - first + 1) * rowHeight;
          for (const [side, field, color] of FOOTPRINT_LANES) {
            if (side >= lanes) break;
            const value = cell[field];
            const laneColor = this.colors[color];
            const strength = intensity(value, options.contrast) ?? 0;
            ctx.fillStyle = laneColor;
            ctx.globalAlpha = plotNumber(value) === 0 ? 0 : 0.08 + strength * 0.3;
            ctx.fillRect(left + side * laneWidth, top + 1, Math.max(0, laneWidth - Math.min(1, laneWidth / 2)), Math.max(1, rowHeight - 2));
            ctx.globalAlpha = 1;
            const textWidth = ctx.measureText(value).width;
            const fits = !compact && textWidth <= laneWidth - 6;
            ctx.fillStyle = plotNumber(value) === 0 ? this.colors.text : laneColor;
            if (fits) {
              const right = left + (side + 1) * laneWidth - 4;
              ctx.fillText(value, right, top + rowHeight / 2);
              if (options.showQuotes || options.showTrades) footprintMasks.push([right - textWidth - 2, top + rowHeight / 2 - 7, textWidth + 4, 14]);
            } else {
              compactFootprint = true;
              // A short mark denotes an exact quantity that cannot fit, including zero.
              const markWidth = Math.min(4, Math.max(0, laneWidth - 2));
              ctx.fillRect(left + (side + 0.5) * laneWidth - markWidth / 2, top + rowHeight / 2, markWidth, Math.min(1, rowHeight / 2));
              if (markWidth > 0 && (options.showQuotes || options.showTrades)) footprintMasks.push([left + (side + 0.5) * laneWidth - markWidth / 2 - 1, top + rowHeight / 2 - 1, markWidth + 2, Math.min(1, rowHeight / 2) + 2]);
            }
          }
        }
        ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
      } else if (options.mode === 'profile') {
        const rowHeight = area.height / count;
        const ceiling = options.profileQuantityCeiling ?? 1;
        for (const cell of view.profile.slice(0, CHART_LIMITS.rows)) {
          [cell.buy_base, cell.sell_base, cell.unknown_base].forEach((value, side) => {
            ctx.fillStyle = [this.colors.buy, this.colors.sell, this.colors.unknown][side] ?? this.colors.unknown;
            const amount = plotNumber(value) ?? 0;
            ctx.fillRect(area.x, y(cell.price) - rowHeight + side * rowHeight / 3, Math.max(0, Math.min(1, amount / ceiling)) * area.width, Math.max(1, rowHeight / 3 - 0.5));
            if (amount >= ceiling) {
              ctx.fillStyle = this.colors.warning;
              ctx.fillRect(area.x + area.width - 2, y(cell.price) - rowHeight + side * rowHeight / 3, 2, Math.max(1, rowHeight / 3 - 0.5));
            }
          });
        }
      } else {
        this.metric(ctx, columns, options.mode, x, area);
      }
      ctx.restore();
      dirty = columns.length;
      this.drawn.clear();
    }
    this.geometry = geometry;
    this.axes(view, options, x, area);
    const trades = this.overlays(view, options, columns, x, y, area);
    // Keep quote/print geometry and user toggles unchanged. Expose the opaque base
    // beneath each exact label/compact mark, so overlay strokes cannot cross digits.
    for (const [left, top, width, height] of footprintMasks) this.overlay.context.clearRect(left, top, width, height);
    if (footprintBuckets) {
      ctx.font = `11px ${this.font}`; ctx.textAlign = 'center';
      for (const { left, laneWidth, compact } of footprintBuckets.values()) {
        if (compact) continue;
        for (const [side, , color, label] of FOOTPRINT_LANES) {
          if (side >= footprintLanes) break;
          const px = left + (side + 0.5) * laneWidth;
          if (ctx.measureText(label).width > laneWidth - 6) continue;
          ctx.fillStyle = this.colors[color];
          ctx.fillText(label, px, 11);
        }
      }
      ctx.textAlign = 'left';
    }
    return { duration: performance.now() - started, tiles: this.tiles.size, allocated: this.allocated, dirty, trades, omittedTrades: Math.max(0, view.trades.length - CHART_LIMITS.trades), omittedCells: options.mode === 'footprint' ? Math.max(0, view.footprints.length - CHART_LIMITS.footprints) : 0, pixelWidth: this.size.pixelWidth, pixelHeight: this.size.pixelHeight, compactFootprint, compactLiquidity, footprintProtectedLabels: footprintMasks.length };
  }

  private missing(ctx: CanvasRenderingContext2D, x: number, y: number, width: number, height: number, background = true) {
    ctx.save();
    ctx.beginPath(); ctx.rect(x, y, width, height); ctx.clip();
    if (background) { ctx.fillStyle = this.colors.missing; ctx.fillRect(x, y, width, height); }
    ctx.strokeStyle = this.colors.hatch; ctx.lineWidth = 1;
    ctx.beginPath();
    for (let offset = -height; offset < width; offset += 18) { ctx.moveTo(x + offset, y + height); ctx.lineTo(x + offset + height, y); }
    ctx.stroke(); ctx.restore();
  }

  private metric(ctx: CanvasRenderingContext2D, columns: Column[], mode: 'cvd' | 'ofi', x: (time: string) => number, area: PlotArea) {
    let bound = 0;
    for (const column of columns) { const metric = column[mode]; if (metric?.eligibility.eligible) bound = Math.max(bound, Math.abs(plotNumber(metric.value) ?? 0)); }
    const extent = bound || 1;
    const y = (value: number) => area.y + area.height / 2 - value / extent * (area.height / 2 - 14);
    ctx.strokeStyle = this.colors.grid; ctx.beginPath(); ctx.moveTo(area.x, y(0)); ctx.lineTo(area.x + area.width, y(0)); ctx.stroke();
    ctx.fillStyle = this.colors.text; ctx.font = `12px ${this.font}`; ctx.fillText(`+${extent.toPrecision(4)}`, area.x + 3, area.y + 12); ctx.fillText(`−${extent.toPrecision(4)}`, area.x + 3, area.y + area.height - 3);
    ctx.strokeStyle = mode === 'cvd' ? this.colors.buy : this.colors.metric; ctx.lineWidth = 1.5;
    let previous: Column | undefined;
    ctx.beginPath();
    for (const column of columns) {
      const metric = column[mode];
      const value = metric?.eligibility.eligible ? plotNumber(metric.value) : null;
      if (value == null) { previous = undefined; continue; }
      const px = (x(column.time_ns) + x(column.end_ns)) / 2;
      if (!previous || previous.segment_id !== column.segment_id || previous.end_ns !== column.time_ns) ctx.moveTo(px, y(value));
      else ctx.lineTo(px, y(value));
      ctx.fillStyle = ctx.strokeStyle; ctx.fillRect(px - 1, y(value) - 1, 2, 2);
      previous = column;
    }
    ctx.stroke();
  }

  private axes(view: VisualGrid, options: RenderOptions, x: (time: string) => number, area: PlotArea) {
    const { mode, timeZone, rowViewport: { first, count }, quoteUnit } = options;
    const ctx = this.base.context;
    ctx.fillStyle = this.colors.background;
    ctx.fillRect(area.x + area.width, 0, this.width - area.x - area.width, this.height);
    ctx.fillRect(0, area.y + area.height, this.width, this.height - area.y - area.height);
    ctx.font = `12px ${this.font}`; ctx.fillStyle = this.colors.text;
    if (mode !== 'cvd' && mode !== 'ofi') {
      if (quoteUnit) ctx.fillText(quoteUnit, area.x + area.width + 7, 11);
      const stride = Math.max(1, Math.ceil(count / Math.max(2, Math.floor(area.height / (mode === 'footprint' ? 20 : 42)))));
      for (let index = first; index < Math.min(first + count, CHART_LIMITS.rows); index += stride) {
        const price = view.prices[index];
        if (price == null) continue;
        const py = area.y + area.height - (index - first + 0.5) / count * area.height;
        ctx.font = `12px ${this.font}`;
        if (ctx.measureText(price).width > this.width - area.x - area.width - 10) ctx.font = `11px ${this.font}`;
        ctx.fillText(price, area.x + area.width + 7, py + 3);
      }
    }
    if (mode === 'profile') {
      ctx.font = `11px ${this.font}`;
      ctx.textAlign = 'left';
      const ticks = options.profileQuantityCeiling === undefined ? [] : profileQuantityTicks(options.profileQuantityCeiling, view.quantity_unit, area.width, label => {
        const metrics = ctx.measureText(label);
        return Math.max(metrics.width, Math.abs(metrics.actualBoundingBoxLeft) + Math.abs(metrics.actualBoundingBoxRight));
      });
      for (const tick of ticks) {
        ctx.fillText(tick.label, area.x + tick.left + Math.max(0, ctx.measureText(tick.label).actualBoundingBoxLeft), area.y + area.height + 17);
        ctx.fillRect(area.x + tick.fraction * area.width, area.y + area.height, 1, 3);
      }
    } else {
      ctx.textAlign = 'center';
      for (const tick of chartTimeTicks(view, area.width, timeZone)) {
        const px = x(tick.time_ns);
        ctx.font = `${tick.kind === 'time' ? '' : 'bold '}12px ${this.font}`;
        ctx.fillStyle = tick.kind === 'discontinuity' ? this.colors.warning : this.colors.text;
        const halfLabel = ctx.measureText(tick.label).width / 2;
        const labelX = Math.max(area.x + halfLabel, Math.min(area.x + area.width - halfLabel, px));
        ctx.fillText(tick.label, labelX, area.y + area.height + 17);
        ctx.fillRect(px, area.y + area.height, 1, tick.kind === 'time' ? 3 : 6);
      }
    }
    ctx.textAlign = 'left';
  }

  private overlays(view: VisualGrid, options: RenderOptions, columns: Column[], x: (time: string) => number, y: (price: string) => number, area: PlotArea): number {
    const ctx = this.overlay.context;
    ctx.clearRect(0, 0, this.width, this.height);
    if (options.mode === 'cvd' || options.mode === 'ofi' || options.mode === 'profile') return 0;
    ctx.save(); ctx.beginPath(); ctx.rect(area.x, area.y, area.width, area.height); ctx.clip();
    if (options.mode === 'heatmap' && options.observedPriceOverlay && options.observedPriceAdmissionReason === null) {
      ctx.fillStyle = this.colors.metric;
      for (const column of columns) {
        const close = observedBucketClose(view, column, options.rowViewport);
        if (close === null) continue;
        const px = (x(column.time_ns) + x(column.end_ns)) / 2;
        // Independent native bucket closes: gaps/withheld buckets never become a line.
        ctx.beginPath(); ctx.arc(px, y(close), 2.5, 0, Math.PI * 2); ctx.fill();
      }
    }
    if (options.showQuotes) {
      for (const side of ['best_bid', 'best_ask'] as const) {
        ctx.strokeStyle = side === 'best_bid' ? this.colors.bid : this.colors.ask; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
        let previous: Column | undefined;
        ctx.beginPath();
        for (const column of columns) {
          const price = column[side];
          if (!column.eligible || price == null) { previous = undefined; continue; }
          if (!previous || previous.segment_id !== column.segment_id || previous.end_ns !== column.time_ns) ctx.moveTo(x(column.time_ns), y(price));
          else ctx.lineTo(x(column.time_ns), y(price));
          ctx.lineTo(x(column.end_ns), y(price));
          previous = column;
        }
        ctx.stroke();
      }
      ctx.setLineDash([]);
    }
    let count = 0;
    if (options.showTrades) {
      for (const trade of view.trades.slice(-CHART_LIMITS.trades)) {
        const px = x(trade.time_ns); const py = y(trade.price);
        if (px < area.x || px > area.x + area.width || py < area.y || py > area.y + area.height) continue;
        const radius = 2 + 7 * Math.sqrt(intensity(trade.base_quantity, options.contrast) ?? 0);
        ctx.strokeStyle = trade.taker_side === 'buy' ? this.colors.buy : trade.taker_side === 'sell' ? this.colors.sell : this.colors.unknown; ctx.fillStyle = ctx.strokeStyle; ctx.lineWidth = 1;
        ctx.setLineDash(trade.is_subscription_history ? [2, 2] : []);
        ctx.beginPath();
        if (trade.taker_side !== 'buy' && trade.taker_side !== 'sell') {
          ctx.moveTo(px, py - radius); ctx.lineTo(px + radius, py); ctx.lineTo(px, py + radius); ctx.lineTo(px - radius, py); ctx.closePath();
        } else ctx.arc(px, py, radius, 0, Math.PI * 2);
        if (!trade.is_subscription_history && trade.base_quantity != null) { ctx.globalAlpha = 0.5; ctx.fill(); ctx.globalAlpha = 1; }
        ctx.stroke(); count++;
      }
    }
    ctx.restore();
    if (options.mode === 'heatmap') {
      const markers: { price: string; label: string; color: string; execution: boolean }[] = [];
      const newestColumn = columns.at(-1);
      const now = BigInt(view.now_ns), start = BigInt(view.start_ns), end = BigInt(view.end_ns);
      if (options.showQuotes && view.clock_id && newestColumn?.eligible && newestColumn.asof?.clock_id === view.clock_id &&
        BigInt(newestColumn.time_ns) < end && BigInt(newestColumn.end_ns) > start &&
        BigInt(newestColumn.asof.receive_mono_ns) <= now && BigInt(newestColumn.asof.receive_mono_ns) <= end) {
        if (newestColumn.best_bid !== null) markers.push({ price: newestColumn.best_bid, label: 'B', color: this.colors.bid, execution: false });
        if (newestColumn.best_ask !== null) markers.push({ price: newestColumn.best_ask, label: 'A', color: this.colors.ask, execution: false });
      }
      let latest: VisualGrid['trades'][number] | undefined;
      if (options.showTrades) {
        for (const trade of view.trades.slice(-CHART_LIMITS.trades)) {
          const time = BigInt(trade.time_ns), received = BigInt(trade.asof.receive_mono_ns);
          if (trade.is_subscription_history || !view.clock_id || trade.asof.clock_id !== view.clock_id || time < start || time >= end || time > now || received > now || received > end || received < start) continue;
          if (!latest || time > BigInt(latest.time_ns)) latest = trade;
        }
      }
      if (latest) markers.push({ price: latest.price, label: 'T', color: latest.taker_side === 'buy' ? this.colors.buy : latest.taker_side === 'sell' ? this.colors.sell : this.colors.unknown, execution: true });
      const visible = markers.filter(marker => y(marker.price) >= area.y && y(marker.price) <= area.y + area.height).sort((a, b) => y(a.price) - y(b.price));
      ctx.font = `11px ${this.font}`;
      let previousY = area.y - 16;
      for (const [index, marker] of visible.entries()) {
        const py = y(marker.price);
        const labelY = Math.max(previousY + 16, Math.min(py, area.y + area.height - (visible.length - index - 1) * 16));
        previousY = labelY;
        ctx.fillStyle = ctx.strokeStyle = marker.color;
        ctx.setLineDash(marker.execution ? [] : [2, 2]);
        ctx.beginPath(); ctx.moveTo(area.x + area.width - 16, py); ctx.lineTo(area.x + area.width, py); ctx.lineTo(area.x + area.width + 4, labelY); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = this.colors.background; ctx.fillRect(area.x + area.width + 5, labelY - 8, 94, 15);
        ctx.fillStyle = marker.color; ctx.fillText(`${marker.label} ${marker.price}`, area.x + area.width + 7, labelY + 4);
      }
    }
    return count;
  }

  drawCursor(view: VisualGrid | null, cursor: ChartCursor | null, mode: ChartMode, rowViewport: ChartRowViewport) {
    const ctx = this.cursor.context;
    ctx.clearRect(0, 0, this.width, this.height);
    if (!view || !cursor) return;
    const area = plotArea(this.width, this.height);
    const px = area.x + timeFraction(cursor.time_ns, view.start_ns, view.end_ns) * area.width;
    if (mode !== 'profile' && (px < area.x || px > area.x + area.width)) return;
    if (mode === 'footprint') {
      // Only perimeter marks: no crosshair, highlight or readout crosses numeric lanes.
      ctx.fillStyle = this.colors.cursor;
      ctx.fillRect(px - 1, area.y - 2, 2, 2);
      ctx.fillRect(px - 1, area.y + area.height + 1, 2, 4);
      const row = cursor.price == null ? -1 : priceCellIndex(view, cursor.price);
      if (row >= rowViewport.first && row < rowViewport.first + rowViewport.count) {
        const py = area.y + area.height - (row - rowViewport.first + 0.5) / rowViewport.count * area.height;
        ctx.fillRect(area.x - 7, py - 1, 5, 2);
        ctx.fillRect(area.x + area.width + 1, py - 1, 5, 2);
      }
      return;
    }
    ctx.save(); ctx.beginPath(); ctx.rect(area.x, area.y, area.width, area.height); ctx.clip();
    ctx.strokeStyle = this.colors.cursor; ctx.lineWidth = 1; ctx.setLineDash([3, 4]);
    ctx.beginPath();
    if (mode !== 'profile') { ctx.moveTo(px, area.y); ctx.lineTo(px, area.y + area.height); }
    const row = cursor.price == null ? -1 : priceCellIndex(view, cursor.price);
    if (row >= rowViewport.first && row < rowViewport.first + rowViewport.count && cursor.price != null && mode !== 'cvd' && mode !== 'ofi') {
      const coordinate = priceRowProjector(view.price_min, view.price_step)(cursor.price);
      const py = area.y + area.height - (coordinate - rowViewport.first) / rowViewport.count * area.height;
      ctx.moveTo(area.x, py); ctx.lineTo(area.x + area.width, py);
    }
    ctx.stroke(); ctx.restore();
  }

  clear() {
    for (const { canvas, context } of [this.base, this.overlay, this.cursor]) {
      // Reset the context stack as well as pixels after an interrupted draw.
      canvas.width = this.size.pixelWidth;
      context.setTransform(this.size.ratio, 0, 0, this.size.ratio, 0, 0);
      context.imageSmoothingEnabled = false;
    }
    this.geometry = ''; this.drawn.clear(); this.clearTiles();
  }
  private clearTiles() {
    for (const { canvas } of this.tiles.values()) { canvas.width = 0; canvas.height = 0; }
    this.tiles.clear();
  }
  dispose() {
    this.clearTiles(); this.drawn.clear();
    for (const { canvas } of [this.base, this.overlay, this.cursor]) { canvas.width = 0; canvas.height = 0; }
  }
}
