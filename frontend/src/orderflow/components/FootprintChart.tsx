// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5. Modified for Limit Orderbook: Vite integration, strict typing and local workspace.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSessionStore } from "@/lib/session/SessionContext";
import { useUIStore, type FootprintMode, type IndicatorSettings } from "@/lib/store/uiStore";
import { useCanvas, withAlpha, monoFont, type Palette } from "@/hooks/useCanvas";
import { formatCompact, formatHM, formatPriceValue, formatSigned, priceDecimals } from "@/lib/format";
import { venueLabel } from "../../format";
import { Icon } from "@/components/ui/Icons";
import { Button, Panel, Segmented } from "@/components/ui/Primitives";
import { showTooltip, hideTooltip } from "./GlobalTooltip";
import IndicatorsMenu from "./IndicatorsMenu";
import type { FootprintCandle, FootprintLevel, VolumeProfile } from "@/lib/types/market";
import { FootprintLiquidity, useFootprintLiquidity, useFootprintLayerHost } from "../../FootprintLiquidity";
import { footprintTimeSlices, retainedLargePrints, suppressPrintCollisions, printInspection, type PrintBadge } from "../../footprint-layers";
import { CANVAS_FAILURE_EVENT, type CanvasFailure } from "@/lib/session/canvasScheduler";
import { layoutFootprintAxis, type FootprintAxisLabel } from "../../footprint-axis";
import { traderReason } from "../../terminal-incident";

// ─── Footprint Chart ─────────────────────────────────────────────
// Price × time × executed volume. Each column is one candle; each row is
// one tick-sized price level on a contiguous ladder shared with the
// attached session volume profile on the left.

const AXIS_W = 76;
const HEADER_H = 20;
const SUMMARY_ROWS = ["Volume", "Delta", "CVD", "Trades"] as const;
const SUMMARY_ROW_H = 15;
const SUMMARY_H = SUMMARY_ROWS.length * SUMMARY_ROW_H;
const RIGHT_PAD = 28;
const STRIP_W = 7; // OHLC strip at the left of each column

const MODES: { value: FootprintMode; label: string; title: string }[] = [
  { value: "bidask", label: "Bid × Ask", title: "Sell volume (hit bid) × buy volume (lifted ask)" },
  { value: "delta", label: "Delta", title: "Buy minus sell volume per level" },
  { value: "volume", label: "Volume", title: "Total volume per level" },
];

interface View {
  scrollX: number; // px scrolled back in time from the live edge
  scrollY: number; // px from top of ladder to top of plot
  rowH: number;
  colW: number;
  followX: boolean;
  followY: boolean;
}

interface Layout {
  W: number;
  H: number;
  profileW: number;
  plotL: number;
  plotR: number;
  plotT: number;
  plotB: number;
  maxPrice: number;
  minPrice: number;
  tick: number;
  rows: number;
  colX: (index: number) => number;
  priceY: (price: number) => number;
  yPrice: (y: number) => number;
}

interface DrawnFootprint {
  layout: Layout;
  candles: Map<number, FootprintCandle>;
  colW: number;
  rowH: number;
  decimals: number;
  mode: FootprintMode;
  ratio: number;
  scope: string;
  presentationScope: string;
}

interface DisplayMeasurement {
  summary: string;
  details: string;
}

// Compact plotting values are never promoted to exact native quantities.
function displayQuantity(value: number, signed = false) {
  if (value === 0) return "0";
  if (Math.abs(value) < 0.001) return `${value < 0 ? "−" : signed ? "+" : ""}${Math.abs(value).toExponential(1)}`;
  return signed ? formatSigned(value, 3) : formatCompact(value, 3);
}

function directionColor(value: number, p: Palette) {
  return value > 0 ? p.buy : value < 0 ? p.sell : p.neutral;
}

function measurement(frame: DrawnFootprint, candle: FootprintCandle, level: FootprintLevel): DisplayMeasurement {
  const unknownTrades = level.tradeCount - level.buyTrades - level.sellTrades;
  return {
    summary: `Display · Sell ${displayQuantity(level.bidVolume)} × Buy ${displayQuantity(level.askVolume)} · Δ ${displayQuantity(level.delta, true)} · Total ${displayQuantity(level.totalVolume)} · Unknown ${displayQuantity(level.unknownVolume)} base`,
    details: [
      `Display projection · ${frame.mode === "bidask" ? "Bid × Ask" : frame.mode === "delta" ? "Delta" : "Volume"} · ${frame.presentationScope}`,
      `${formatHM(candle.openTime)}–${formatHM(candle.closeTime)} · ${candle.complete ? "closed bucket" : "partial bucket"} · rounded row ${formatPriceValue(level.price, frame.decimals)}`,
      `Sell (bid) ${displayQuantity(level.bidVolume)} × Buy (ask) ${displayQuantity(level.askVolume)} base`,
      `Delta ${displayQuantity(level.delta, true)} · Total ${displayQuantity(level.totalVolume)} base · ${level.tradeCount} trades`,
      `Unknown aggressor ${displayQuantity(level.unknownVolume)} base · ${unknownTrades} trades; included in total, excluded from delta`,
      `Native footprint has exact floor bins and its own time window; not the same bins or window.`,
    ].join("\n"),
  };
}

function heatColor(t: number): [number, number, number] {
  const stops: [number, number, number][] = [
    [12, 34, 64], [20, 104, 160], [64, 190, 210], [250, 236, 160], [250, 160, 40], [230, 60, 40],
  ];
  const scaled = Math.max(0, Math.min(1, t)) * (stops.length - 1);
  const i = Math.min(stops.length - 2, Math.floor(scaled));
  const f = scaled - i;
  const start = stops[i]!;
  const end = stops[i + 1]!;
  return [
    Math.round(start[0] + (end[0] - start[0]) * f),
    Math.round(start[1] + (end[1] - start[1]) * f),
    Math.round(start[2] + (end[2] - start[2]) * f),
  ];
}

export default function FootprintChart({ active = true, onOpenNativeFootprint }: { active?: boolean; onOpenNativeFootprint?: () => void }) {
  const candles = useSessionStore((s) => s.candles);
  const currentCandle = useSessionStore((s) => s.currentCandle);
  const tickSize = useSessionStore((s) => s.tickSize);
  const volumeProfile = useSessionStore((s) => s.volumeProfile);
  const session = useSessionStore((s) => s.session);
  const ticker = useSessionStore((s) => s.ticker);
  const symbol = useSessionStore((s) => s.symbol);
  const timeframe = useSessionStore((s) => s.timeframe);
  const venue = useSessionStore((s) => s.venue);
  const displayStatus = useSessionStore((s) => s.displayStatus);
  const ind = useUIStore((s) => s.indicators);
  const setCrosshair = useSessionStore((s) => s.setCrosshair);
  const mode = useUIStore((s) => s.footprintMode);
  const setMode = useUIStore((s) => s.setFootprintMode);
  const showProfile = useUIStore((s) => s.panels.volumeProfile);
  const showHeatmap = useUIStore((s) => s.heatmap.tradedVolume);
  const setPanelVisible = useUIStore((s) => s.setPanelVisible);
  const setHeatmapVisible = useUIStore((s) => s.setHeatmapVisible);

  const allCandles = useMemo(
    () => (currentCandle ? [...candles, currentCandle] : candles),
    [candles, currentCandle]
  );
  const liquidity = useFootprintLiquidity(active && ind.restingLiquidity, allCandles);
  const prints = useMemo(() => active && ind.largePrints
    ? retainedLargePrints(liquidity.trades, liquidity.instrumentIds, ind.largePrintMinimum) : [],
  [active, ind.largePrints, ind.largePrintMinimum, liquidity.trades, liquidity.instrumentIds]);
  const badgeRef = useRef<PrintBadge[]>([]);

  const viewRef = useRef<View>({ scrollX: 0, scrollY: 0, rowH: 18, colW: 112, followX: true, followY: true });
  const mouseRef = useRef<{ x: number; y: number } | null>(null);
  const dragRef = useRef<{ x: number; y: number; scrollX: number; scrollY: number } | null>(null);
  const drawnRef = useRef<DrawnFootprint | null>(null);
  const selectedRef = useRef<{ index: number; price: number; openTime: number; scope: string } | null>(null);
  const [selection, setSelection] = useState<DisplayMeasurement | null>(null);
  const [inspectPrints, setInspectPrints] = useState(false);
  const [axisKey, setAxisKey] = useState({ text: "", overflow: 0 });
  const scopeLabel = `${symbol} · ${venueLabel(venue)} · ${displayStatus.primaryInstrumentId ?? "no primary"} · global ${timeframe} · ${displayStatus.lagObservation} · ${displayStatus.gap ? "history gap" : "retained coverage"} · ${displayStatus.retainedTradeInstrumentIds.length}/${displayStatus.instrumentIds.length} sources`;
  const scope = `${scopeLabel}${displayStatus.reasons.length ? ` · ${displayStatus.reasons.join("; ")}` : ""}`;
  const presentationScope = `${scopeLabel}${displayStatus.reasons.length ? ` · ${displayStatus.reasons.map(traderReason).join(" ")}` : ""}`;

  const decimals = priceDecimals(tickSize, ticker?.price);

  const draw = useCallback(
    (ctx: CanvasRenderingContext2D, W: number, H: number, p: Palette) => {
      const view = viewRef.current;
      ctx.fillStyle = p.bgPanel;
      ctx.fillRect(0, 0, W, H);
      const previous = drawnRef.current;
      drawnRef.current = null;
      badgeRef.current = [];
      if (!active || allCandles.length === 0) { setSelection(null); setAxisKey(current => current.text ? { text: "", overflow: 0 } : current); return; }

      // ── Price ladder bounds ──
      const tick = tickSize;
      let maxPrice = -Infinity;
      let minPrice = Infinity;
      for (const candle of allCandles) {
        const prices = candle.sortedPrices;
        if (!prices.length) continue;
        if (prices[prices.length - 1]! > maxPrice) maxPrice = prices[prices.length - 1]!;
        if (prices[0]! < minPrice) minPrice = prices[0]!;
      }
      if (!Number.isFinite(maxPrice)) { setSelection(null); setAxisKey(current => current.text ? { text: "", overflow: 0 } : current); return; }
      const rows = Math.round((maxPrice - minPrice) / tick) + 1;
      const lastPrice = ticker?.price ?? allCandles[allCandles.length - 1]!.close;
      // Reserve measured CSS-pixel space, not a fixed digit count. Unusually long
      // display prices use the disclosed key rather than squeezing or clipping.
      ctx.font = monoFont(10, 700);
      const axisPrices = [maxPrice, minPrice, lastPrice, session?.vwap, volumeProfile?.poc, volumeProfile?.vah, volumeProfile?.val, selectedRef.current?.price];
      const priceWidth = Math.max(...axisPrices.filter((price): price is number => price !== undefined).map(price => ctx.measureText(formatPriceValue(price, decimals)).width));
      const axisW = Math.min(W * 0.4, Math.max(AXIS_W, Math.ceil(priceWidth + 28)));

      const profileW = showProfile ? Math.round(Math.min(150, Math.max(78, W * 0.12))) : 0;
      const plotL = profileW;
      const plotR = W - axisW;
      const plotT = HEADER_H;
      const summaryH = ind.summaryRows ? SUMMARY_H : 0;
      const plotB = H - summaryH;
      const vwapColor = ind.vwapColor ?? p.vwap;
      const pocColor = ind.pocColor ?? p.poc;
      const plotW = plotR - plotL;
      const plotH = plotB - plotT;
      const { rowH, colW } = view;
      const totalH = rows * rowH;

      // ── Scroll state ──
      const contentW = allCandles.length * colW + RIGHT_PAD;
      const maxScrollX = Math.max(0, contentW - plotW + 40);
      if (view.followX) view.scrollX = 0;
      view.scrollX = Math.min(Math.max(0, view.scrollX), maxScrollX);
      if (view.followY) {
        view.scrollY = totalH <= plotH
          ? (totalH - plotH) / 2
          : ((maxPrice - lastPrice) / tick) * rowH + rowH / 2 - plotH / 2;
      }
      view.scrollY = Math.min(Math.max(view.scrollY, -plotH / 2), Math.max(totalH - plotH / 2, -plotH / 2));

      // Capture geometry by value: pending pan/zoom must not move an already drawn measurement.
      const { scrollX, scrollY } = view;
      const candleCount = allCandles.length;
      const colX = (index: number) => plotR - RIGHT_PAD - (candleCount - index) * colW + scrollX;
      const priceY = (price: number) => plotT + ((maxPrice - price) / tick) * rowH - scrollY;
      const yPrice = (y: number) => maxPrice - Math.floor((y - plotT + scrollY) / rowH) * tick;
      const layout = { W, H, profileW, plotL, plotR, plotT, plotB, maxPrice, minPrice, tick, rows, colX, priceY, yPrice };

      const firstRow = Math.max(0, Math.floor(view.scrollY / rowH));
      const lastRow = Math.min(rows - 1, Math.ceil((view.scrollY + plotH) / rowH));

      ctx.save();
      ctx.beginPath();
      ctx.rect(plotL, plotT, plotW, plotH);
      ctx.clip();

      // Historical sampled resting depth is independent of the executed-volume heatmap.
      // Preserve the native time interval in each observed bucket; never bridge gaps.
      if (ind.restingLiquidity && liquidity.active) {
        let draws = 0;
        for (const tile of liquidity.tiles) {
          const y = priceY(tile.price + tile.step) + rowH / 2;
          const height = tile.step / tick * rowH;
          if (y + height < plotT || y > plotB) continue;
          for (const slice of footprintTimeSlices(allCandles, tile.start, tile.end)) {
            const left = colX(slice.index) + slice.from * colW;
            const right = colX(slice.index) + slice.to * colW;
            if (right < plotL || left > plotR) continue;
            for (const [quantity, color] of [[tile.bid, p.buy], [tile.ask, p.sell]] as const) {
              const size = quantity === null ? 0 : Number(quantity);
              if (!Number.isFinite(size) || size <= 0) continue;
              ctx.fillStyle = withAlpha(color, ind.restingOpacity * Math.min(1, size / ind.restingCeiling));
              ctx.fillRect(left, y, right - left, height);
              draws++;
            }
            if (draws >= 20000) break;
          }
          if (draws >= 20000) break;
        }
      }

      // ── Traded-volume heatmap (session volume by price) ──
      if (showHeatmap && volumeProfile && volumeProfile.levels.length) {
        const sorted = volumeProfile.levels.map((l) => l.totalVolume).sort((a, b) => a - b);
        const cap = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))] || 1;
        for (const level of volumeProfile.levels) {
          const y = priceY(level.price);
          if (y + rowH < plotT || y > plotB) continue;
          const t = Math.min(1, level.totalVolume / cap);
          const [r, g, b] = heatColor(t);
          ctx.fillStyle = `rgba(${r},${g},${b},${0.08 + t * 0.32})`;
          ctx.fillRect(plotL, y, plotW, rowH);
        }
      }

      // ── Value area band ──
      if (ind.valueArea && volumeProfile && volumeProfile.levels.length > 2) {
        const yTop = priceY(volumeProfile.vah);
        const yBot = priceY(volumeProfile.val) + rowH;
        ctx.fillStyle = withAlpha(pocColor, 0.05);
        ctx.fillRect(plotL, yTop, plotW, yBot - yTop);
      }

      // ── Grid ──
      const gridEvery = rowH >= 12 ? 1 : Math.ceil(12 / rowH);
      ctx.strokeStyle = p.grid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let r = firstRow; r <= lastRow + 1; r++) {
        if (r % gridEvery) continue;
        const y = Math.round(plotT + r * rowH - view.scrollY) + 0.5;
        ctx.moveTo(plotL, y);
        ctx.lineTo(plotR, y);
      }
      ctx.stroke();

      // ── Candle columns ──
      const startIndex = Math.max(0, Math.floor((plotL - colX(0)) / colW) - 1);
      const showText = rowH >= 14 && colW >= 88;
      const fontSize = Math.max(9, Math.min(11, rowH * 0.6));
      ctx.font = monoFont(fontSize);
      ctx.textBaseline = "middle";

      for (let ci = startIndex; ci < allCandles.length; ci++) {
        const candle = allCandles[ci]!;
        const x = colX(ci);
        if (x > plotR) break;
        if (x + colW < plotL || candle.tradeCount === 0) continue;
        drawCandleColumn(ctx, candle, x, colW, rowH, priceY, plotT, plotB, mode, showHeatmap, p, ind, pocColor);

        // Stacked imbalances — vertical bars at the column edge.
        if (ind.stackedImbalances) {
          for (const stack of stackedRuns(candle, ind.imbalanceRatio, ind.stackedLevels)) {
            const yTop = priceY(stack.end);
            const yBot = priceY(stack.start) + rowH;
            ctx.fillStyle = stack.dir === "buy" ? p.buy : p.sell;
            ctx.beginPath();
            ctx.roundRect(x + colW - 4.5, yTop + 1, 3, yBot - yTop - 2, 1.5);
            ctx.fill();
          }
        }
      }

      // ── Session POC / VAH / VAL / high / low lines ──
      const sessionLines: [number, string, number][] = [];
      if (volumeProfile && volumeProfile.levels.length > 2) {
        if (ind.sessionPoc) sessionLines.push([volumeProfile.poc, pocColor, 0.85]);
        if (ind.valueArea) sessionLines.push([volumeProfile.vah, pocColor, 0.4], [volumeProfile.val, pocColor, 0.4]);
      }
      if (ind.sessionHighLow && session) {
        sessionLines.push([session.high, p.textSecondary, 0.45], [session.low, p.textSecondary, 0.45]);
      }
      if (sessionLines.length) {
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 1;
        for (const [price, color, alpha] of sessionLines) {
          const y = Math.round(priceY(price) + rowH / 2) + 0.5;
          ctx.strokeStyle = withAlpha(color, alpha);
          ctx.beginPath();
          ctx.moveTo(plotL, y);
          ctx.lineTo(plotR, y);
          ctx.stroke();
        }
        ctx.setLineDash([]);
      }

      // ── VWAP path and σ bands ──
      const vwapPath = (offset: number) => {
        ctx.beginPath();
        let started = false;
        for (let ci = startIndex; ci < allCandles.length; ci++) {
          const { vwap, vwapStd = 0 } = allCandles[ci]!;
          if (vwap === undefined) continue;
          const x = colX(ci) + colW / 2;
          if (x < plotL - colW) continue;
          const y = priceY(vwap + offset * vwapStd) + rowH / 2;
          if (!started) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
        }
        return started;
      };
      if (ind.vwap && ind.vwapBands) {
        ctx.lineWidth = 1;
        for (const k of [2, 1, -1, -2]) {
          ctx.strokeStyle = withAlpha(vwapColor, Math.abs(k) === 1 ? 0.55 : 0.32);
          ctx.setLineDash(Math.abs(k) === 1 ? [4, 3] : [2, 4]);
          if (vwapPath(k)) ctx.stroke();
        }
        ctx.setLineDash([]);
      }
      if (ind.vwap) {
        ctx.strokeStyle = vwapColor;
        ctx.lineWidth = 1.75;
        if (vwapPath(0)) ctx.stroke();
      }

      // ── Last price line ──
      const lastY = priceY(lastPrice) + rowH / 2;
      const priceDirection = lastPrice - (allCandles[allCandles.length - 1]!.open || lastPrice);
      if (ind.lastPrice) {
        ctx.strokeStyle = withAlpha(directionColor(priceDirection, p), 0.8);
        ctx.setLineDash([2, 3]);
        ctx.beginPath();
        ctx.moveTo(plotL, Math.round(lastY) + 0.5);
        ctx.lineTo(plotR, Math.round(lastY) + 0.5);
        ctx.stroke();
        ctx.setLineDash([]);
      }

      // Each bubble is a retained native print, never a per-level max/aggregate.
      if (ind.largePrints) {
        ctx.font = monoFont(9, 600);
        const candidates: PrintBadge[] = [];
        for (const print of prints) {
          const slice = footprintTimeSlices(allCandles, print.time, print.time + 1)[0];
          if (!slice) continue;
          const x = colX(slice.index) + slice.from * colW;
          const y = priceY(print.price) + rowH / 2;
          const radius = Math.min(14, 4 + Math.sqrt(print.quantity / Math.max(ind.largePrintMinimum, 0.00000001)));
          const width = Math.max(radius * 2, ctx.measureText(venueLabel(print.venue)).width + 10);
          if (x - width / 2 < plotL || x + width / 2 > plotR || y - radius < plotT || y + radius > plotB) continue;
          candidates.push({ print, x, y, radius, width });
        }
        badgeRef.current = suppressPrintCollisions(candidates);
        for (const badge of badgeRef.current) {
          const color = badge.print.side === "buy" ? p.buy : badge.print.side === "sell" ? p.sell : p.neutral;
          ctx.fillStyle = withAlpha(color, 0.28);
          ctx.strokeStyle = color;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.arc(badge.x, badge.y, badge.radius, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = p.bgPanel;
          ctx.fillRect(badge.x - badge.width / 2, badge.y - 6, badge.width, 12);
          ctx.fillStyle = p.text;
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(venueLabel(badge.print.venue), badge.x, badge.y);
        }
      }

      // ── Crosshair lines ──
      const mouse = mouseRef.current;
      const inPlot = mouse && mouse.x >= plotL && mouse.x <= plotR && mouse.y >= plotT && mouse.y <= plotB && !dragRef.current;
      if (inPlot && mouse) {
        ctx.strokeStyle = withAlpha(p.textSecondary, 0.45);
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        const edgeY = priceY(yPrice(mouse.y));
        const edgeX = colX(Math.floor((mouse.x - colX(0)) / colW));
        ctx.moveTo(plotL, Math.round(edgeY) + 0.5);
        ctx.lineTo(plotR, Math.round(edgeY) + 0.5);
        ctx.moveTo(Math.round(edgeX) + 0.5, plotT);
        ctx.lineTo(Math.round(edgeX) + 0.5, plotB);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      // Paint bounded figures last, with an opaque backing: no path, print or cursor strikes through them.
      if (showText) {
        for (let ci = startIndex; ci < allCandles.length; ci++) {
          const x = colX(ci);
          if (x > plotR) break;
          if (x + colW < plotL) continue;
          drawCandleText(ctx, allCandles[ci]!, x, colW, rowH, priceY, plotT, plotB, mode, p, ind);
        }
      }
      ctx.restore();

      // ── Time header ──
      ctx.fillStyle = p.bgPanel;
      ctx.fillRect(plotL, 0, plotW, HEADER_H);
      ctx.save();
      ctx.beginPath();
      ctx.rect(plotL, 0, plotW, H);
      ctx.clip();
      ctx.font = monoFont(10, 500);
      ctx.textAlign = "center";
      for (let ci = startIndex; ci < allCandles.length; ci++) {
        const candle = allCandles[ci]!;
        const x = colX(ci);
        if (x > plotR) break;
        if (x + colW < plotL) continue;
        const live = !candle.complete && ci === allCandles.length - 1;
        if (live) {
          ctx.fillStyle = p.accent;
          ctx.beginPath();
          ctx.roundRect(x + colW / 2 - 26, 3, 52, HEADER_H - 6, 7);
          ctx.fill();
        }
        ctx.fillStyle = live ? p.onAccent : p.textMuted;
        ctx.font = monoFont(10, live ? 700 : 500);
        ctx.fillText(formatHM(candle.openTime), x + colW / 2, HEADER_H / 2 + 1);
        if (ind.summaryRows) drawSummary(ctx, candle, x, colW, plotB, p);
      }
      ctx.restore();

      // ── Summary labels (axis column) ──
      if (ind.summaryRows) {
        ctx.fillStyle = p.bgPanel;
        ctx.fillRect(plotR, plotB, axisW, summaryH);
        ctx.fillStyle = p.borderMuted;
        ctx.fillRect(plotL, plotB, plotW + axisW, 1);
        ctx.font = monoFont(9, 600);
        ctx.textAlign = "left";
        SUMMARY_ROWS.forEach((label, i) => {
          ctx.fillStyle = p.textMuted;
          ctx.fillText(label.toUpperCase(), plotR + 8, plotB + i * SUMMARY_ROW_H + SUMMARY_ROW_H / 2 + 1);
        });
      }

      // ── Attached session profile ──
      if (showProfile) drawProfile(ctx, volumeProfile, profileW, plotT, plotB, summaryH, rowH, priceY, p, pocColor);

      // ── Collision-aware price axis ──
      // The gutter alone carries leaders; neither leaders nor badges enter cells.
      ctx.fillStyle = p.bgPanel;
      ctx.fillRect(plotR, 0, axisW, plotB);
      const labelLeft = plotR + 14;
      const labelWidth = Math.max(0, axisW - 20);
      type AxisEntry = FootprintAxisLabel & { marker: string; price: number; value: string; color: string };
      const axisEntries: AxisEntry[] = [];
      const addBadge = (id: string, marker: string, price: number, color: string, priority: number) => {
        const value = formatPriceValue(price, decimals);
        ctx.font = monoFont(10, 700);
        const width = ctx.measureText(value).width;
        ctx.font = monoFont(9, 700);
        axisEntries.push({ id, marker, price, value, color, priority, observationY: priceY(price) + rowH / 2,
          width: Math.max(width, ctx.measureText(marker).width) + 8, height: 30, movable: true });
      };
      const selectedAxis = selectedRef.current;
      const selectedAxisCandle = selectedAxis && selectedAxis.scope === scope ? allCandles[selectedAxis.index] : undefined;
      const selectedAxisLevel = selectedAxis && selectedAxisCandle && selectedAxisCandle.openTime === selectedAxis.openTime
        ? findLevel(selectedAxisCandle, selectedAxis.price, tick) : undefined;
      if (selectedAxisLevel) addBadge("selected", "SELECTED", selectedAxisLevel.price, p.text, 0);
      else if (inPlot && mouse) addBadge("cursor", "CURSOR", yPrice(mouse.y), p.text, 0);
      if (ind.lastPrice) addBadge("last", "LAST", lastPrice, directionColor(priceDirection, p), 1);
      if (ind.vwap && session) addBadge("vwap", "VWAP", session.vwap, vwapColor, 2);
      if (volumeProfile && volumeProfile.levels.length > 2) {
        if (ind.sessionPoc) addBadge("poc", "POC", volumeProfile.poc, pocColor, 3);
        if (ind.valueArea) {
          addBadge("vah", "VAH", volumeProfile.vah, pocColor, 4);
          addBadge("val", "VAL", volumeProfile.val, pocColor, 4);
        }
      }
      const labelEvery = Math.max(1, Math.ceil(16 / rowH));
      ctx.font = monoFont(10);
      for (let r = firstRow; r <= lastRow; r++) {
        const price = maxPrice - r * tick;
        if (Math.round(price / tick) % labelEvery) continue;
        const value = formatPriceValue(price, decimals);
        axisEntries.push({ id: `tick-${r}`, marker: "Tick", price, value, color: p.textMuted, priority: 10,
          observationY: priceY(price) + rowH / 2, width: ctx.measureText(value).width + 8, height: 14, movable: false });
      }
      const placements = layoutFootprintAxis(axisEntries, plotT, plotB, labelWidth);
      const entriesById = new Map(axisEntries.map(entry => [entry.id, entry]));
      const keyLines = [`Display price axis · rounded labels, not native exact prices. Tick ${formatPriceValue(tick, priceDecimals(tick))} (observed ${String(tick)}).`,
        "Leaders mark observed rows; displaced badges do not move prices. Labels that cannot fit remain here."];
      let overflow = 0;
      for (const placement of placements) {
        const entry = entriesById.get(placement.label.id)!;
        const { labelY, overflow: reason } = placement;
        const location = reason === "outside" ? "outside visible ladder" : reason ? "axis key only" : labelY !== entry.observationY ? "displaced badge" : "on axis";
        keyLines.push(`${entry.marker}: ${entry.value} · observed display number ${String(entry.price)} · ${location}`);
        if (reason) overflow++;
        if (labelY === null) continue;
        if (entry.movable) {
          ctx.strokeStyle = entry.color;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(plotR + 1, entry.observationY);
          ctx.lineTo(plotR + 7, entry.observationY);
          ctx.lineTo(plotR + 7, labelY);
          ctx.lineTo(labelLeft - 2, labelY);
          ctx.stroke();
          ctx.fillStyle = p.bgPanel;
          ctx.fillRect(labelLeft, labelY - 15, labelWidth, 30);
          ctx.strokeStyle = withAlpha(entry.color, 0.7);
          ctx.strokeRect(labelLeft + 0.5, labelY - 14.5, labelWidth - 1, 29);
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillStyle = entry.color;
          ctx.font = monoFont(9, 700);
          ctx.fillText(entry.marker, labelLeft + labelWidth / 2, labelY - 7);
          ctx.fillStyle = p.text;
          ctx.font = monoFont(10, 700);
          ctx.fillText(entry.value, labelLeft + labelWidth / 2, labelY + 6);
        } else {
          ctx.font = monoFont(10);
          ctx.textAlign = "right";
          ctx.textBaseline = "middle";
          ctx.fillStyle = p.textMuted;
          ctx.fillText(entry.value, W - 10, labelY);
        }
      }
      const keyText = keyLines.join("\n");
      setAxisKey(current => current.text === keyText && current.overflow === overflow ? current : { text: keyText, overflow });

      // ── Corner (axis header) ──
      ctx.fillStyle = p.bgPanel;
      ctx.fillRect(plotR, 0, axisW, HEADER_H);
      ctx.fillStyle = p.textMuted;
      ctx.font = monoFont(9, 600);
      ctx.textAlign = "center";
      const tickLabel = `TICK ${formatPriceValue(tick, priceDecimals(tick))}`;
      const axisHeader = ctx.measureText(tickLabel).width <= axisW - 8 ? tickLabel : "AXIS KEY";
      if (ctx.measureText(axisHeader).width <= axisW - 8) ctx.fillText(axisHeader, plotR + axisW / 2, HEADER_H / 2 + 1);
      const drawnCandles = new Map<number, FootprintCandle>();
      for (let ci = startIndex; ci < allCandles.length; ci++) {
        if (colX(ci) > plotR) break;
        const candle = allCandles[ci]!;
        if (colX(ci) + colW < plotL || !candle.tradeCount) continue;
        const old = previous?.scope === scope ? previous.candles.get(ci) : undefined;
        let reuse = old?.openTime === candle.openTime;
        let visibleLevels = 0;
        // Validate scalar contents, not just object identity: live levels can mutate in place.
        for (const price of candle.sortedPrices) {
          if (priceY(price) + rowH < plotT || priceY(price) > plotB) continue;
          visibleLevels++;
          const level = candle.levels.get(price)!;
          const prior = old?.levels.get(price);
          if (!prior) { reuse = false; continue; }
          for (const key in level) {
            const field = key as keyof FootprintLevel;
            if (level[field] !== prior[field]) { reuse = false; break; }
          }
        }
        reuse = reuse && old?.levels.size === visibleLevels;
        const levels = reuse ? old!.levels : new Map<number, FootprintLevel>();
        const sortedPrices = reuse ? old!.sortedPrices : [];
        if (!reuse) {
          for (const price of candle.sortedPrices) {
            if (priceY(price) + rowH < plotT || priceY(price) > plotB) continue;
            levels.set(price, { ...candle.levels.get(price)! });
            sortedPrices.push(price);
          }
        }
        drawnCandles.set(ci, { ...candle, levels, sortedPrices, venueVolumes: { ...candle.venueVolumes } });
      }
      const frame = { layout, candles: drawnCandles, colW, rowH, decimals, mode, ratio: ind.imbalanceRatio, scope, presentationScope };
      drawnRef.current = frame;
      const selected = selectedRef.current;
      const selectedCandle = selected ? drawnCandles.get(selected.index) : undefined;
      const selectedLevel = selectedCandle && selected && selected.openTime === selectedCandle.openTime && selected.scope === scope ? findLevel(selectedCandle, selected.price, tick) : undefined;
      const nextSelection = selectedCandle && selectedLevel ? measurement(frame, selectedCandle, selectedLevel) : null;
      setSelection(current => current?.summary === nextSelection?.summary && current?.details === nextSelection?.details ? current : nextSelection);
    },
    [active, allCandles, tickSize, volumeProfile, session, ticker, mode, showProfile, showHeatmap, ind, decimals, liquidity.active, liquidity.tiles, prints, scope, presentationScope]
  );

  const { containerRef, canvasRef, redraw } = useCanvas(draw);
  const { observeHost } = liquidity;
  useEffect(() => {
    const panel = containerRef.current?.closest("[data-canvas-panel]");
    const failed = (event: Event) => {
      const { host, message } = (event as CustomEvent<CanvasFailure>).detail;
      if (host !== containerRef.current || message === null) return;
      drawnRef.current = null;
      badgeRef.current = [];
      selectedRef.current = null;
      setSelection(null);
      setAxisKey(current => current.text ? { text: "", overflow: 0 } : current);
      hideTooltip();
    };
    panel?.addEventListener(CANVAS_FAILURE_EVENT, failed);
    return () => panel?.removeEventListener(CANVAS_FAILURE_EVENT, failed);
  }, [containerRef]);
  // Task hides retain viewport refs, but detach overlay observation and native requests.
  const observeLayerHost = useCallback((host: HTMLElement | null) => {
    observeHost(active ? host : null);
  }, [active, observeHost]);
  useFootprintLayerHost(containerRef, observeLayerHost);
  useEffect(() => {
    if (active) return;
    mouseRef.current = null;
    dragRef.current = null;
    hideTooltip();
    drawnRef.current = null;
    selectedRef.current = null;
    setSelection(null);
    setAxisKey(current => current.text ? { text: "", overflow: 0 } : current);
    setInspectPrints(false);
    setCrosshair(null, null);
  }, [active, setCrosshair]);

  // Wheel: scroll / zoom. Attached natively so preventDefault works.
  useEffect(() => {
    if (!active) return;
    const el = containerRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const view = viewRef.current;
      if (e.ctrlKey || e.metaKey) {
        view.rowH = Math.min(40, Math.max(4, view.rowH * (e.deltaY > 0 ? 0.9 : 1.1)));
      } else if (e.altKey) {
        view.colW = Math.min(240, Math.max(36, view.colW * (e.deltaY > 0 ? 0.9 : 1.1)));
      } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        view.scrollX += e.shiftKey ? e.deltaY : -e.deltaX;
        view.followX = view.scrollX <= 0;
      } else {
        view.scrollY += e.deltaY;
        view.followY = false;
      }
      redraw();
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [active, containerRef, redraw]);

  const resetView = useCallback(() => {
    viewRef.current = { ...viewRef.current, followX: true, followY: true, scrollX: 0 };
    redraw();
  }, [redraw]);

  const handleMouseMove = (e: React.MouseEvent) => {
    const rect = containerRef.current!.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    mouseRef.current = { x, y };
    const drag = dragRef.current;
    if (drag) {
      const view = viewRef.current;
      view.scrollX = drag.scrollX + (x - drag.x);
      view.scrollY = drag.scrollY - (y - drag.y);
      view.followX = view.scrollX <= 0;
      view.followY = false;
      hideTooltip();
      redraw();
      return;
    }
    const frame = drawnRef.current;
    if (!frame || containerRef.current?.hasAttribute("data-canvas-failed")) return hideTooltip();
    const { layout, decimals } = frame;
    const badge = badgeRef.current.find(item => Math.abs(x - item.x) <= item.width / 2 && Math.abs(y - item.y) <= Math.max(6, item.radius));
    if (badge) {
      setCrosshair(badge.print.time, badge.print.price);
      showTooltip(`${venueLabel(badge.print.venue)} · individual native trade`, printInspection(badge.print).join("\n"), e);
      return;
    }
    const { plotL, plotR, plotT, plotB, colX } = layout;
    const { colW } = frame;
    const first = colX(0);
    const index = Math.floor((x - first) / colW);
    const candle = frame.candles.get(index);
    if (!candle || x < plotL || x > plotR) {
      hideTooltip();
      return;
    }
    if (y > plotB) {
      setCrosshair(candle.openTime, null);
      const venues = Object.entries(candle.venueVolumes)
        .sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0))
        .map(([v, vol]) => `${venueLabel(v)}: ${formatCompact(vol ?? 0)} (${(((vol ?? 0) / candle.volume) * 100).toFixed(0)}%)`);
      showTooltip(
        `Display candle ${formatHM(candle.openTime)} · ${candle.complete ? "closed" : "partial"}`,
        [
          `Open: ${formatPriceValue(candle.open, decimals)}`,
          `High: ${formatPriceValue(candle.high, decimals)}`,
          `Low: ${formatPriceValue(candle.low, decimals)}`,
          `Close: ${formatPriceValue(candle.close, decimals)}`,
          `Volume: ${displayQuantity(candle.volume)} base · unknown ${displayQuantity(candle.unknownVolume)} base`,
          `Delta: ${displayQuantity(candle.delta, true)} base (known sides only)`,
          `Session CVD: ${displayQuantity(candle.cumulativeDelta, true)} base`,
          `Trades: ${candle.tradeCount.toLocaleString()}`,
          ...(venues.length > 1 ? ["", ...venues] : []),
        ].join("\n"),
        e
      );
      return;
    }
    if (y < plotT) return hideTooltip();
    const price = layout.yPrice(y);
    setCrosshair(candle.openTime, price);
    const level = findLevel(candle, price, layout.tick);
    if (!level) return hideTooltip();
    const share = candle.volume ? (level.totalVolume / candle.volume) * 100 : 0;
    showTooltip(
      `Display row ${formatPriceValue(price, decimals)} · ${formatHM(candle.openTime)}`,
      measurement(frame, candle, level).details + `\n${share.toFixed(1)}% of candle · Horizontal imbalance: ${(() => { const dir = imbalanceOf(level, frame.ratio); return dir ? `${dir} ≥ ${frame.ratio}×` : "none"; })()}`,
      e
    );
    selectedRef.current = { index, price: level.price, openTime: candle.openTime, scope: frame.scope };
    setSelection(measurement(frame, candle, level));
    redraw();
  };

  const handleMouseLeave = () => {
    mouseRef.current = null;
    dragRef.current = null;
    hideTooltip();
    setCrosshair(null, null);
    redraw();
  };

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
    const frame = drawnRef.current;
    if (!active || !frame || containerRef.current?.hasAttribute("data-canvas-failed")) return;
    event.preventDefault();
    const indices = [...frame.candles.keys()];
    if (!indices.length) return;
    let index = selectedRef.current?.index ?? indices[indices.length - 1]!;
    let position = Math.max(0, indices.indexOf(index));
    if (event.key === "ArrowLeft") position = Math.max(0, position - 1);
    if (event.key === "ArrowRight") position = Math.min(indices.length - 1, position + 1);
    if (event.key === "Home") position = 0;
    if (event.key === "End") position = indices.length - 1;
    index = indices[position]!;
    const candle = frame.candles.get(index)!;
    const prices = candle.sortedPrices;
    if (!prices.length) return;
    let row = Math.max(0, prices.indexOf(selectedRef.current?.price ?? prices[0]!));
    if (event.key === "ArrowUp") row = Math.min(prices.length - 1, row + 1);
    if (event.key === "ArrowDown") row = Math.max(0, row - 1);
    const level = candle.levels.get(prices[row]!)!;
    selectedRef.current = { index, price: level.price, openTime: candle.openTime, scope: frame.scope };
    setSelection(measurement(frame, candle, level));
    mouseRef.current = { x: frame.layout.colX(index) + frame.colW / 2, y: frame.layout.priceY(level.price) + frame.rowH / 2 };
    redraw();
    setCrosshair(candle.openTime, level.price);
  };


  return (
    <Panel
      title="Footprint" icon={<Icon.Footprint />}
      subtitle={`${symbol} · ${timeframe} · ${venueLabel(venue)} · display projection`}
      className="footprint-panel"
      actions={
        <>
          <Segmented size="xs" value={mode} options={MODES} onChange={setMode} ariaLabel="Footprint cell mode" />
          {onOpenNativeFootprint && <Button className="chip" onClick={onOpenNativeFootprint}>Native footprint</Button>}
          <span className="actions-divider" />
          <IndicatorsMenu />
          <Button
            className={`chip ${showProfile ? "is-active" : ""}`}
            onClick={() => setPanelVisible("volumeProfile", !showProfile)}
            title="Retained-candle display volume profile attached to the rounded price ladder"
          >
            Profile
          </Button>
          <Button
            className={`chip ${showHeatmap ? "is-active" : ""}`}
            onClick={() => setHeatmapVisible("tradedVolume", !showHeatmap)}
            title="Traded-volume heatmap by price (executed volume, not resting liquidity)"
          >
            Executed heatmap
          </Button>
          <Button className="chip" onClick={resetView} title="Follow the latest retained candle and price (double-click chart); this does not confirm freshness">
            ⟲ Follow
          </Button>
        </>
      }
      footer={
        <div className="footprint-legend">
          <span>Display base · sell (bid) × buy (ask) · Δ buy−sell · unknown in total · exact zero neutral</span>
          <details>
            <summary>Rounded row {formatPriceValue(tickSize, priceDecimals(tickSize))} · global {timeframe} · {displayStatus.lagObservation} · {displayStatus.gap ? "history gap" : "retained coverage"}</summary>
            <div>{presentationScope} · not complete history. Unknown aggressor: {displayStatus.unknownSideTrades} retained study trades, neutral quantity included in totals, not assigned a side. Profile uses retained candles, not native visible-window profile.</div>
            <div>Compact overview at low zoom; select a drawn row for display quantities. Stage’s Native footprint provides exact floor bins in a different time window. Tiny nonzero projections can include floating-point residue; they are not exact native delta.</div>
            {displayStatus.reasons.length > 0 && <details><summary>Display reason diagnostics</summary><code>{displayStatus.reasons.join("; ")}</code></details>}
          </details>
          <details data-testid="footprint-axis-key" style={{ minWidth: 0, maxWidth: "100%" }}>
            <summary>Axis key{axisKey.overflow ? ` · ${axisKey.overflow} labels in key only` : " · all price labels"}</summary>
            <output aria-label="Footprint axis prices" tabIndex={active ? 0 : -1} style={{ display: "block", maxHeight: 160, overflow: "auto", whiteSpace: "pre-line", overflowWrap: "anywhere" }}>
              {axisKey.text || "No drawn display axis."}
            </output>
          </details>
          {ind.vwap && <span><i className="lg" style={{ background: ind.vwapColor ?? "var(--vwap)" }} />VWAP{ind.vwapBands ? " ±1σ ±2σ" : ""}</span>}
          {(ind.sessionPoc || ind.valueArea) && <span><i className="lg" style={{ background: ind.pocColor ?? "var(--poc)" }} />Retained-profile POC / VA {Math.round(ind.valueAreaPct * 100)}%</span>}
          {ind.stackedImbalances && <span><i className="lg lg-stack-buy" /><i className="lg lg-stack-sell" />Stacked ≥{ind.stackedLevels} @ {ind.imbalanceRatio}×</span>}
          {showHeatmap && <span>Executed volume · retained price profile (not resting depth)</span>}
          {ind.restingLiquidity && <FootprintLiquidity state={liquidity} ceiling={ind.restingCeiling} opacity={ind.restingOpacity} />}
          {ind.largePrints && <span data-testid="footprint-print-status">Large prints ≥{ind.largePrintMinimum} base · retained individual trades · overlapping badges suppressed · no liquidation feed{prints.length === 0 ? " · No matching retained native trades" : ` · ${prints.length} candidates (up to 200)`}</span>}
          {ind.largePrints && prints.length > 0 && <details onToggle={event => setInspectPrints(event.currentTarget.open)}>
            <summary>Inspect retained large prints</summary>
            {active && inspectPrints && <ul style={{ maxHeight: 160, overflow: "auto", color: "var(--text)", background: "var(--bg-panel)", padding: 12 }}>
              {prints.map(print => <li key={print.id} style={{ whiteSpace: "pre-wrap", marginBottom: 8 }}>{printInspection(print).join("\n")}</li>)}
            </ul>}
          </details>}
          <span className="legend-hint">Drag to pan · Wheel scroll · ⌘/Ctrl+wheel row zoom · Alt+wheel column width · Double-click to follow</span>
          <details style={{ width: "100%", minWidth: 0 }}>
            <summary aria-label="Selected display quantities" style={{ height: 22, lineHeight: "22px", whiteSpace: "nowrap", overflowX: "auto" }}>
              {selection?.summary ?? "Display measurement · select a row with pointer or arrow keys"} · Details
            </summary>
            <output tabIndex={active ? 0 : -1} aria-label="Full selected display quantities" aria-live="polite" style={{ display: "block", height: 120, overflow: "auto", whiteSpace: "pre-line", overflowWrap: "anywhere" }}>{selection?.details ?? "Focus the chart and use arrows, or point to a drawn row. Display quantities only; exact evidence is in Native footprint."}</output>
          </details>
        </div>
      }
    >
      <div
        ref={containerRef}
        className="canvas-host"
        role="group"
        aria-label="Display footprint measurement"
        tabIndex={active ? 0 : -1}
        onKeyDown={handleKeyDown}
        onMouseDown={(e) => {
          const rect = containerRef.current!.getBoundingClientRect();
          dragRef.current = {
            x: e.clientX - rect.left,
            y: e.clientY - rect.top,
            scrollX: viewRef.current.scrollX,
            scrollY: viewRef.current.scrollY,
          };
        }}
        onMouseUp={() => { dragRef.current = null; }}
        onMouseMove={handleMouseMove}
        onMouseLeave={handleMouseLeave}
        onDoubleClick={resetView}
      >
        <canvas ref={canvasRef} />
        {allCandles.length === 0 && (
          <div className="canvas-overlay">
            <div className="spinner" />
            <strong>Waiting for trades</strong>
            <span>Building the footprint from the native session…</span>
          </div>
        )}
      </div>
    </Panel>
  );
}

/** Horizontal imbalance at a level for the chosen ratio (engine rule, evaluated at render time). */
function imbalanceOf(level: FootprintLevel, ratio: number): "buy" | "sell" | null {
  if (level.bidVolume > 0 && level.askVolume / level.bidVolume >= ratio) return "buy";
  if (level.askVolume > 0 && level.bidVolume / level.askVolume >= ratio) return "sell";
  return null;
}

/** Runs of ≥ minLevels consecutive traded levels imbalanced in the same direction. */
function stackedRuns(candle: FootprintCandle, ratio: number, minLevels: number) {
  const out: { dir: "buy" | "sell"; start: number; end: number }[] = [];
  const prices = candle.sortedPrices;
  let dir: "buy" | "sell" | null = null;
  let startIndex = 0;
  const flush = (endIndex: number) => {
    if (dir && endIndex - startIndex + 1 >= minLevels) out.push({ dir, start: prices[startIndex]!, end: prices[endIndex]! });
  };
  for (let i = 0; i < prices.length; i++) {
    const level = candle.levels.get(prices[i]!);
    const d = level ? imbalanceOf(level, ratio) : null;
    if (d !== dir) {
      flush(i - 1);
      dir = d;
      startIndex = i;
    }
  }
  flush(prices.length - 1);
  return out;
}

/** Rounded cell used for footprint, profile and summary blocks. */
function cell(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number) {
  if (w <= 0 || h <= 0) return;
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, Math.min(3, h / 2, w / 2));
  ctx.fill();
}

function findLevel(candle: FootprintCandle, price: number, tick: number) {
  for (const [p, level] of candle.levels) {
    if (Math.abs(p - price) < tick / 2) return level;
  }
  return undefined;
}

function drawCandleColumn(
  ctx: CanvasRenderingContext2D,
  candle: FootprintCandle,
  x: number,
  colW: number,
  rowH: number,
  priceY: (price: number) => number,
  plotT: number,
  plotB: number,
  mode: FootprintMode,
  heatmapOn: boolean,
  p: Palette,
  ind: IndicatorSettings,
  pocColor: string
) {
  const cellX = x + STRIP_W + 3;
  const cellW = colW - STRIP_W - 8;
  let maxAbsDelta = 0;
  for (const level of candle.levels.values()) maxAbsDelta = Math.max(maxAbsDelta, Math.abs(level.delta));
  const maxVol = candle.maxVolumeAtLevel || 1;
  const bgScale = heatmapOn ? 0.55 : 1;

  for (const level of candle.levels.values()) {
    const y = priceY(level.price);
    if (y + rowH < plotT || y > plotB) continue;
    const h = Math.max(1, rowH - (rowH >= 8 ? 2 : 1));
    const intensity = level.totalVolume / maxVol;

    if (mode === "bidask") {
      // Split cell: sell side (left) and buy side (right), each shaded by its own share.
      const half = cellW / 2;
      ctx.fillStyle = withAlpha(level.bidVolume === 0 ? p.neutral : p.sell, (0.07 + 0.55 * (level.bidVolume / maxVol)) * bgScale);
      cell(ctx, cellX, y, half - 1, h);
      ctx.fillStyle = withAlpha(level.askVolume === 0 ? p.neutral : p.buy, (0.07 + 0.55 * (level.askVolume / maxVol)) * bgScale);
      cell(ctx, cellX + half + 1, y, half - 1, h);
    } else if (mode === "delta") {
      const t = maxAbsDelta ? Math.abs(level.delta) / maxAbsDelta : 0;
      ctx.fillStyle = withAlpha(directionColor(level.delta, p), (0.07 + 0.6 * t) * bgScale);
      cell(ctx, cellX, y, cellW, h);
    } else {
      ctx.fillStyle = withAlpha(p.accent, (0.05 + 0.55 * intensity) * bgScale);
      cell(ctx, cellX, y, cellW, h);
    }
    if (level.unknownVolume > 0) {
      ctx.fillStyle = p.neutral;
      ctx.fillRect(cellX + cellW - 2, y + 1, 2, Math.max(1, h - 2));
    }


    if (ind.candlePoc && level.totalVolume === candle.maxVolumeAtLevel && level.totalVolume > 0) {
      ctx.strokeStyle = pocColor;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.roundRect(cellX + 0.5, y + 0.5, cellW - 1, h - 1, Math.min(3, h / 2));
      ctx.stroke();
    }
  }

  // OHLC strip
  if (ind.ohlcStrip && Number.isFinite(candle.high) && Number.isFinite(candle.low)) {
    const color = directionColor(candle.close - candle.open, p);
    const cx = x + 2 + STRIP_W / 2;
    const yHigh = priceY(candle.high);
    const yLow = priceY(candle.low) + rowH;
    ctx.fillStyle = withAlpha(color, 0.55);
    ctx.fillRect(cx - 0.5, yHigh, 1, yLow - yHigh);
    const yOpen = priceY(candle.open) + rowH / 2;
    const yClose = priceY(candle.close) + rowH / 2;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.roundRect(x + 2, Math.min(yOpen, yClose) - 1, STRIP_W, Math.max(3, Math.abs(yClose - yOpen) + 2), 2);
    ctx.fill();
  }
}

function drawCandleText(ctx: CanvasRenderingContext2D, candle: FootprintCandle, x: number, colW: number, rowH: number, priceY: (price: number) => number, plotT: number, plotB: number, mode: FootprintMode, p: Palette, ind: IndicatorSettings) {
  const left = x + STRIP_W + 3;
  const width = colW - STRIP_W - 8;
  const font = Math.max(9, Math.min(11, rowH * 0.6));
  for (const level of candle.levels.values()) {
    const y = priceY(level.price);
    if (y < plotT || y + rowH > plotB) continue;
    const imbalance = ind.imbalances ? imbalanceOf(level, ind.imbalanceRatio) : null;
    const labels = mode === "bidask"
      ? [{ value: displayQuantity(level.bidVolume), x: left + width / 4, width: width / 2 - 6, color: level.bidVolume === 0 ? p.neutral : imbalance === "sell" ? p.sell : p.text },
        { value: displayQuantity(level.askVolume), x: left + width * 3 / 4, width: width / 2 - 6, color: level.askVolume === 0 ? p.neutral : imbalance === "buy" ? p.buy : p.text }]
      : [{ value: displayQuantity(mode === "delta" ? level.delta : level.totalVolume, mode === "delta"), x: left + width / 2, width: width - 8, color: mode === "delta" ? directionColor(level.delta, p) : p.text }];
    ctx.font = monoFont(font, 500);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const label of labels) {
      const measured = ctx.measureText(label.value).width;
      if (measured > label.width) continue; // Overview, never crushed or overlapping digits.
      ctx.fillStyle = p.bgPanel;
      ctx.fillRect(label.x - measured / 2 - 2, y + rowH / 2 - font / 2 - 1, measured + 4, font + 2);
      ctx.fillStyle = label.color;
      ctx.fillText(label.value, label.x, y + rowH / 2 + 0.5);
    }
  }
}

function drawSummary(ctx: CanvasRenderingContext2D, candle: FootprintCandle, x: number, colW: number, top: number, p: Palette) {
  const pad = 6;
  const deltaPct = candle.volume ? candle.delta / candle.volume : 0;
  const rows: { text: string; color: string; bg?: string }[] = [
    { text: displayQuantity(candle.volume), color: p.textSecondary },
    {
      text: displayQuantity(candle.delta, true),
      color: directionColor(candle.delta, p),
      bg: withAlpha(directionColor(candle.delta, p), 0.08 + Math.min(0.35, Math.abs(deltaPct))),
    },
    { text: displayQuantity(candle.cumulativeDelta, true), color: directionColor(candle.cumulativeDelta, p) },
    { text: candle.tradeCount.toLocaleString(), color: p.textMuted },
  ];
  ctx.font = monoFont(10, 500);
  ctx.textAlign = "right";
  rows.forEach((row, i) => {
    const y = top + 1 + i * SUMMARY_ROW_H;
    if (row.bg) {
      ctx.fillStyle = row.bg;
      cell(ctx, x + 3, y + 1, colW - 6, SUMMARY_ROW_H - 2);
    }
    ctx.fillStyle = row.color;
    if (ctx.measureText(row.text).width <= colW - pad * 2) ctx.fillText(row.text, x + colW - pad, y + SUMMARY_ROW_H / 2);
  });
}

function drawProfile(
  ctx: CanvasRenderingContext2D,
  profile: VolumeProfile | null,
  width: number,
  plotT: number,
  plotB: number,
  summaryH: number,
  rowH: number,
  priceY: (price: number) => number,
  p: Palette,
  pocColor: string
) {
  ctx.fillStyle = p.bgPanel;
  ctx.fillRect(0, 0, width, plotB + summaryH);
  ctx.fillStyle = p.borderMuted;
  ctx.fillRect(width - 1, HEADER_H, 1, plotB - HEADER_H);
  ctx.font = monoFont(9, 600);
  ctx.textAlign = "left";
  ctx.fillStyle = p.textMuted;
  ctx.fillText("RETAINED VP", 8, HEADER_H / 2 + 1);
  if (!profile || !profile.levels.length) return;

  const max = Math.max(...profile.levels.map((l) => l.totalVolume)) || 1;
  const barMax = width - 10;
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, plotT, width, plotB - plotT);
  ctx.clip();
  for (const level of profile.levels) {
    const y = priceY(level.price);
    if (y + rowH < plotT || y > plotB) continue;
    const inValue = level.price <= profile.vah && level.price >= profile.val;
    const alpha = inValue ? 0.75 : 0.35;
    const h = Math.max(1, rowH - (rowH > 6 ? 1 : 0));
    const sellW = (level.bidVolume / max) * barMax;
    const buyW = (level.askVolume / max) * barMax;
    const unknownW = (level.unknownVolume / max) * barMax;
    if (level.isPOC) {
      ctx.fillStyle = pocColor;
      cell(ctx, 6, y, sellW + buyW + unknownW, h);
    } else {
      ctx.fillStyle = withAlpha(p.sell, alpha);
      cell(ctx, 6, y, sellW, h);
      ctx.fillStyle = withAlpha(p.buy, alpha);
      cell(ctx, 6 + sellW + 1, y, buyW, h);
      ctx.fillStyle = withAlpha(p.neutral, alpha);
      cell(ctx, 6 + sellW + buyW + 1, y, unknownW, h);
    }
  }
  ctx.restore();

  // Summary under the profile
  if (summaryH < 40) return;
  const total = profile.totalVolume || 1;
  const buyShare = profile.buyVolume / total;
  const sellShare = profile.sellVolume / total;
  const unknownShare = profile.unknownVolume / total;
  const y = plotB + 4;
  ctx.font = monoFont(9, 600);
  ctx.fillStyle = p.textMuted;
  ctx.fillText("BUY / SELL", 8, y + 6);
  ctx.fillStyle = withAlpha(p.buy, 0.9);
  cell(ctx, 8, y + 14, Math.max(0, (width - 16) * buyShare - 1), 5);
  ctx.fillStyle = withAlpha(p.sell, 0.9);
  cell(ctx, 8 + (width - 16) * buyShare + 1, y + 14, Math.max(0, (width - 16) * sellShare - 1), 5);
  ctx.fillStyle = withAlpha(p.neutral, 0.9);
  cell(ctx, 8 + (width - 16) * (buyShare + sellShare) + 1, y + 14, Math.max(0, (width - 16) * unknownShare - 1), 5);
  ctx.font = monoFont(10, 600);
  ctx.fillStyle = profile.buyVolume === 0 ? p.neutral : p.buy;
  ctx.fillText(`${(buyShare * 100).toFixed(0)}%`, 8, y + 32);
  ctx.textAlign = "right";
  ctx.fillStyle = profile.sellVolume === 0 ? p.neutral : p.sell;
  ctx.fillText(`${(sellShare * 100).toFixed(0)}%`, width - 8, y + 32);
  ctx.textAlign = "left";
  ctx.fillStyle = p.textSecondary;
  ctx.fillText(formatCompact(profile.totalVolume), 8, y + 48);
}
