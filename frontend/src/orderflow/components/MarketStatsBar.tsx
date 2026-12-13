// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5. Modified for Limit Orderbook: Vite integration, strict typing and local workspace.

import { useMemo, useState } from "react";
import { useSessionStore } from "@/lib/session/SessionContext";
import { resampleBars, rollingRealizedVolatility, rollingVolumeZScores, secondsPerYear } from "@/lib/engine/analytics";
import { formatCompact, formatPercent, formatPriceValue, formatSigned, priceDecimals } from "@/lib/format";
import { Stat } from "@/components/ui/Primitives";
import { zTone } from "./VolumeZScorePanel";
import { useNativeTerminal } from "../../integration/NativeContext";
import { displayMarketType, displaySymbol, displayVenue } from "@/lib/config/instruments";
import { venueLabel } from "../../format";
import { displayOnly } from "../../display-mode";
import { PrimaryQuote } from "../../integration/PrimaryQuote";

// ─── Market context strip ────────────────────────────────────────
// Session-level read-outs derived from the same normalized stream
// that drives the charts.

export default function MarketStatsBar() {
  const [statsOpen, setStatsOpen] = useState(false);
  const session = useSessionStore((s) => s.session);
  const ticker = useSessionStore((s) => s.ticker);
  const tickSize = useSessionStore((s) => s.tickSize);
  const symbol = useSessionStore((s) => s.symbol);
  const venue = useSessionStore((s) => s.venue);
  const marketType = useSessionStore((s) => s.marketType);
  const displayStatus = useSessionStore((s) => s.displayStatus);
  const { terminal, instrument, usable } = useNativeTerminal();
  const frame = terminal.frame;
  const aggregate = venue === "all-perps" || venue === "all-spot";
  // Only current, admitted native metrics own the touch. Display/cohort numbers
  // must never substitute for missing or ineligible primary evidence.
  const primaryMatches = !!instrument && frame?.selection.instrument_id === instrument.instrument_id
    && displayStatus.primaryInstrumentId === instrument.instrument_id
    && displayStatus.instrumentIds.includes(instrument.instrument_id)
    && displaySymbol(instrument) === symbol && displayMarketType(instrument) === marketType
    && (aggregate || displayVenue(instrument) === venue);
  const touchReady = usable && !terminal.busy && primaryMatches && frame?.health.ready
    && frame.book?.instrument_id === instrument?.instrument_id
    && frame.analytics?.instrument_id === instrument?.instrument_id;
  const nativeTouch = (name: "best_bid" | "best_ask") => {
    if (!touchReady || !frame || !instrument) return null;
    const metric = frame.analytics?.metrics.find((item) => item.name === name);
    return metric?.eligibility.eligible && metric.instrument_id === instrument.instrument_id
      && metric.venue === instrument.venue && !!metric.asof && !!frame.book
      // Evidence sessions are source sessions, not the browser frame's session.
      && metric.asof.session_id === frame.book.asof.session_id
      && metric.asof.clock_id === frame.book.asof.clock_id
      && metric.asof.ingest_ordinal === frame.book.asof.ingest_ordinal
      && metric.asof.event_index === frame.book.asof.event_index
      ? metric.value : null;
  };
  const bid = nativeTouch("best_bid");
  const ask = nativeTouch("best_ask");

  const last = usable && !terminal.busy && primaryMatches ? ticker?.price ?? session?.last ?? 0 : 0;
  const decimals = priceDecimals(tickSize, last);
  const px = (v: number | undefined) => (v === undefined || !Number.isFinite(v) ? "—" : formatPriceValue(v, decimals));
  const change = session ? last - session.open : 0;
  const changePct = session && session.open ? (change / session.open) * 100 : 0;
  const hasSessionChange = !!session && Number.isFinite(last) && last > 0;
  const quote = instrument?.quote.ticker ?? symbol.split("/")[1] ?? "";

  if (displayOnly && terminal.selectionMode === "live") return (
    <PrimaryQuote>
      <details className="hero-session-details" onToggle={(event) => setStatsOpen(event.currentTarget.open)}>
        <summary>Session stats</summary>
        {statsOpen && <SessionMetrics />}
      </details>
    </PrimaryQuote>
  );

  return (
    <section className="hero" aria-label="Session statistics" tabIndex={0}>
      <div className="hero-main" tabIndex={0} role="group" aria-label={`Indicative ${aggregate ? "aggregate" : "primary display"} last price and session change`} title={`Indicative ${aggregate ? "displayed-cohort" : "primary display-stream"} Last; not native touch.${hasSessionChange ? ` ${formatSigned(change, 2)} since session open.` : ""}`}>
        <span className="hero-last-label">Display Last</span>
        <span className="hero-price-value">{px(last || undefined)} <small>{quote}</small></span>
        <span className={`change-pill ${!hasSessionChange || change === 0 ? "" : change > 0 ? "up" : "down"}`}>
          {hasSessionChange ? `${change > 0 ? "▲ " : change < 0 ? "▼ " : ""}${formatPercent(Math.abs(changePct), 2, false)}` : "—"}
        </span>
      </div>
      <div className="hero-touch" tabIndex={0} role="group" aria-label={`Native primary touch${instrument ? `: ${venueLabel(instrument.venue)} ${instrument.native_symbol}` : ""}${bid === null || ask === null ? "; touch unavailable" : ""}`}>
        <span className="hero-touch-label">Native</span>
        <span className="hero-touch-side" data-side="bid"><span>Bid</span><strong>{bid ?? "—"}</strong></span>
        <span className="hero-touch-side" data-side="ask"><span>Ask</span><strong>{ask ?? "—"}</strong></span>
        <small>{instrument?.quote.ticker ?? "Unknown unit"}</small>
      </div>
      <details className="hero-session-details" onToggle={(event) => setStatsOpen(event.currentTarget.open)}>
        <summary>Session stats</summary>
        {statsOpen && <SessionMetrics />}
      </details>
    </section>
  );
}

// The bridge keeps evidence warm; a closed disclosure does not subscribe to or
// allocate rolling study projections and formatted metric elements.
function SessionMetrics() {
  const session = useSessionStore((s) => s.session);
  const ticker = useSessionStore((s) => s.ticker);
  const tickSize = useSessionStore((s) => s.tickSize);
  const flowBars = useSessionStore((s) => s.flowBars);
  const liveBar = useSessionStore((s) => s.liveBar);
  const profile = useSessionStore((s) => s.volumeProfile);
  const symbol = useSessionStore((s) => s.symbol);
  const last = ticker?.price ?? session?.last ?? 0;
  const decimals = priceDecimals(tickSize, last);
  const px = (v: number | undefined) => (v === undefined || !Number.isFinite(v) ? "—" : formatPriceValue(v, decimals));
  const quote = symbol.split("/")[1] ?? "";
  const studies = useMemo(() => {
    const bars = liveBar ? [...flowBars, liveBar] : flowBars;
    const last10 = bars.slice(-11, -1);
    const tradesPerSec = last10.length ? last10.reduce((s, b) => s + b.trades, 0) / last10.length : null;
    const bars5 = resampleBars(bars.slice(-900), 5);
    const rv = rollingRealizedVolatility(bars5, 60, 5, secondsPerYear()).at(-1)?.value ?? null;
    const z = rollingVolumeZScores(bars5, 20).at(-1)?.z ?? null;
    return { tradesPerSec, rv, z };
  }, [flowBars, liveBar]);

  const rangeBp = session && session.low ? ((session.high - session.low) / session.low) * 10_000 : 0;
  const vwapDist = session && session.vwap ? ((last - session.vwap) / session.vwap) * 100 : 0;
  const vwapSigma = session && session.vwapStd > 0 ? (last - session.vwap) / session.vwapStd : 0;
  const delta = session ? session.buyVolume - session.sellVolume : 0;
  const buyShare = session && session.volume ? (session.buyVolume / session.volume) * 100 : 50;
  return (
      <div className="hero-stats" tabIndex={0} role="group" aria-label="Session metrics">
        <Stat label="Session H / L" value={session ? `${px(session.high)} / ${px(session.low)}` : "—"} sub={session ? `${rangeBp.toFixed(0)} bp range` : undefined} />
        <Stat
          label="VWAP"
          value={px(session?.vwap)}
          sub={session ? `${formatPercent(vwapDist, 3)} · ${vwapSigma >= 0 ? "+" : ""}${vwapSigma.toFixed(1)}σ` : undefined}
          title="Session volume-weighted average price; σ is the volume-weighted standard deviation of traded prices"
        />
        <Stat label="POC" value={px(profile?.poc)} sub={profile ? `VA ${px(profile.val)} – ${px(profile.vah)}` : undefined} />
        <Stat
          label="Volume"
          value={session ? formatCompact(session.volume) : "—"}
          sub={session ? `${formatCompact(session.notional)} ${quote} notional` : undefined}
        />
        <Stat
          label="Delta"
          value={session ? formatSigned(delta) : "—"}
          sub={session ? `${buyShare.toFixed(1)}% buy` : undefined}
          tone={!session || delta === 0 ? undefined : delta > 0 ? "buy" : "sell"}
        />
        <Stat label="Trades / s" value={studies.tradesPerSec === null ? "—" : studies.tradesPerSec.toFixed(1)} sub={session ? `${session.trades.toLocaleString()} total` : undefined} />
        <Stat
          label="Realized vol"
          value={studies.rv === null ? "—" : `${studies.rv.toFixed(1)}%`}
          sub="5m · annualized"
          title="Annualized realized volatility from 60 × 5-second log returns"
        />
        <Stat
          label="Volume z"
          value={studies.z === null ? "—" : `${studies.z >= 0 ? "+" : ""}${studies.z.toFixed(2)}σ`}
          sub="5s vs prior 20"
          tone={zTone(studies.z)}
          title="Volume in the current 5-second bar versus the previous 20 bars"
        />
      </div>
  );
}
