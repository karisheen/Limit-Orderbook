// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5. Modified for Limit Orderbook: Vite integration, strict typing and local workspace.

import { useEffect, useRef, useState } from "react";
import { useSessionStore } from "@/lib/session/SessionContext";
import { formatDuration } from "@/lib/format";
import { venueLabel } from "../../format";
import { useNativeTerminal } from "../../integration/NativeContext";
import { terminalClockDisclosure, terminalSourceLabel, terminalTimingLabel } from "../../terminal-incident";
import type { Frame } from "../../api";

// ─── Status bar ──────────────────────────────────────────────────
// Native book observations, independent retained prints and UTC clock.

function useNow(intervalMs = 1000) {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    const tick = () => setNow(Date.now());
    tick();
    const id = setInterval(tick, intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

function ClockDisclosure({ frame, current }: { frame: Frame | null; current: boolean }) {
  const clock = terminalClockDisclosure(frame, current);
  const source = frame?.source;
  return <>
    <strong>Primary clock observation · {terminalSourceLabel(source)}</strong>
    <span>Latency unavailable. {clock.latencyReason}</span>
    <span>{clock.recorded ? "Capture-time observed wall delta" : "Observed wall delta"}: {clock.deltaMs === null ? "unavailable" : `${clock.deltaMs} ms`}{clock.reason ? ` · ${clock.reason}` : ""}</span>
    <span>Signed receive wall time minus exchange event wall time, including any clock skew. This is not one-way latency, a freshness age or an SLA. Clock synchronization is unverified even when the delta is zero or positive; negative values are not zero. Same-clock lane freshness remains independent.</span>
    <span>Source: {source?.label ?? "unavailable"} · ID: {source?.id ?? "unavailable"} · session: {frame?.session_id ?? "unavailable"} · generation: {frame?.generation ?? "unavailable"} · primary: {frame?.selection.instrument_id ?? "not selected"}</span>
    {clock.sample && <>
      <span>Latest retained non-history primary print · stream: {clock.sample.stream_id} · trade: {clock.sample.trade.trade_id ?? clock.sample.trade.dedup_key}</span>
      <span>Receive wall: {clock.sample.asof.receive_wall_ns} ns · exchange event wall: {clock.sample.asof.exchange_event_wall_ns === null ? "unavailable" : `${clock.sample.asof.exchange_event_wall_ns} ns`}</span>
      <span>Native reference session: {clock.sample.asof.session_id} · clock: {clock.sample.asof.clock_id} · receive monotonic: {clock.sample.asof.receive_mono_ns} ns · ordinal: {clock.sample.asof.ingest_ordinal} · event: {clock.sample.asof.event_index}</span>
    </>}
  </>;
}

export default function StatusBar() {
  const connections = useSessionStore((s) => s.connections);
  const selectedVenues = useSessionStore((s) => s.selectedVenues);
  const displayStatus = useSessionStore((s) => s.displayStatus);
  const nativeAdmission = useSessionStore((s) => s.nativeAdmission);
  const { terminal, usable, instruments } = useNativeTerminal();
  const session = useSessionStore((s) => s.session);
  const candles = useSessionStore((s) => s.candles.length);
  const hasCurrentCandle = useSessionStore((s) => s.currentCandle !== null);
  const now = useNow();
  const footer = useRef<HTMLElement | null>(null);
  const [coverageOpen, setCoverageOpen] = useState(false);
  useEffect(() => {
    const root = footer.current;
    if (!root) return;
    const closeOutside = (event: PointerEvent | FocusEvent) => {
      if (!(event.target instanceof Node)) return;
      for (const details of root.querySelectorAll<HTMLDetailsElement>("details[open]")) {
        if (!details.contains(event.target)) {
          const restoreFocus = event.type === "pointerdown" && details.contains(document.activeElement);
          details.open = false;
          if (restoreFocus) details.querySelector<HTMLElement>(":scope > summary")?.focus({ preventScroll: true });
        }
      }
    };
    document.addEventListener("pointerdown", closeOutside, true);
    document.addEventListener("focusin", closeOutside);
    return () => {
      document.removeEventListener("pointerdown", closeOutside, true);
      document.removeEventListener("focusin", closeOutside);
    };
  }, []);

  const venues = selectedVenues.length ? selectedVenues : Object.keys(connections);
  const frame = terminal.frame;
  const cohortCurrent = !terminal.selectionPending && !!frame?.selection.instrument_id &&
    displayStatus.primaryInstrumentId === frame.selection.instrument_id &&
    nativeAdmission?.sessionId === frame.session_id && nativeAdmission.generation === frame.generation &&
    nativeAdmission.sourceId === frame.source.id;
  const observedBooks = cohortCurrent ? venues.filter((v) => connections[v]?.status === "live").length : 0;
  const source = frame?.source;
  const sourceLabel = terminalSourceLabel(source);
  const replay = frame?.replay;
  const nativeStatus = frame
    ? terminal.connection === "Connected" ? frame.status : `${terminal.connection} · last ${frame.status}`
    : `${terminal.connection} · state unavailable`;
  const nativeProgress = replay
    ? `${replay.cursor.delivery_index}/${replay.total_deliveries}`
    : source?.mode === "live" ? "replay unavailable" : "replay state unavailable";

  return (
    <footer ref={footer} className="statusbar session-statusbar" onKeyDown={event => {
      if (event.key !== "Escape" || event.nativeEvent.isComposing) return;
      const details = event.target instanceof Element ? event.target.closest<HTMLDetailsElement>("details[open]") : null;
      if (details) { event.preventDefault(); details.open = false; details.querySelector<HTMLElement>(":scope > summary")?.focus({ preventScroll: true }); }
    }}>
      <div className="statusbar-overview">
        <span className="statusbar-source" title={source ? `${source.label} · ${source.id}` : undefined}>{sourceLabel}</span>
        <details className="display-status" onToggle={event => setCoverageOpen(event.currentTarget.open)}>
          <summary className={displayStatus.gap || displayStatus.reasons.length ? "tone-warn" : ""}>Coverage{displayStatus.gap ? " · gap" : ""}</summary>
          {coverageOpen && <div className="display-status-content">
            <strong>{cohortCurrent ? "Primary" : "Last display scope (not current)"}: {displayStatus.primaryInstrumentId ?? "not selected"}</strong>
            <span>{displayStatus.instrumentIds.length} instruments · {displayStatus.unknownSideTrades} unknown-side prints · {displayStatus.historyTrades} history prints</span>
            <span>Book and retained print observations are independent; neither establishes freshness, continuous coverage or financial support. Subscription history is not ordered trade-stream evidence.</span>
            {displayStatus.reasons.map((reason) => <span key={reason}>{reason}</span>)}
            <ClockDisclosure frame={frame} current={usable} />
          </div>}
        </details>
        <details className="statusbar-native-session">
          <summary title={`Native ${nativeStatus} · ${nativeProgress}`} aria-label={`Native session: ${nativeStatus} · ${replay ? "Delivery " : ""}${nativeProgress}. Show exact session context`}>
            Native {nativeStatus} · {nativeProgress}
          </summary>
          <div className="display-status-content">
            <strong>Native session: {frame?.status ?? "unavailable"}</strong>
            <span>Transport: {terminal.connection}{frame && terminal.connection !== "Connected" ? " · last received frame, not current transport state" : ""}</span>
            {replay ? <>
              <span>Delivery {replay.cursor.delivery_index} / {replay.total_deliveries} · {replay.speed}×</span>
              <span>Replay: {replay.status} · ordinal {replay.cursor.ordinal} · event index {replay.cursor.event_index}</span>
            </> : <span>{nativeProgress}</span>}
            <span>Session: {frame?.session_id ?? "unavailable"} · generation: {frame?.generation ?? "unavailable"}</span>
            <span>Primary: {frame?.selection.instrument_id ?? "not selected"}</span>
            <span>Source: {source?.label ?? "unavailable"} · ID: {source?.id ?? "unavailable"} · mode: {source?.mode ?? "unavailable"} · availability: {source?.status ?? "unavailable"}</span>
            <span>Read-only native session context. Source quality and book/print evidence are separate; inspect Coverage. Replay actions remain in the shared transport controls.</span>
          </div>
        </details>
      </div>
      <details className="statusbar-feed-details"><summary>{observedBooks}/{venues.length} books observed{displayStatus.instrumentIds.length > 1 ? " · Indicative aggregate" : ""}</summary><div className="statusbar-feeds display-status-content">
        {venues.map((venue) => {
          const conn = connections[venue];
          const status = !cohortCurrent ? "connecting" : !usable && conn?.status === "live" ? "stale" : conn?.status ?? "connecting";
          const bookLabel = status === "live" ? "book observed" : status === "stale" ? "book unavailable / degraded" : "book unobserved";
          const tradesObserved = cohortCurrent && instruments.some(instrument => instrument.venue === venue &&
            displayStatus.retainedTradeInstrumentIds.includes(instrument.instrument_id));
          return (
            <span
              key={venue}
              className="feed"
              title={`${venueLabel(venue)}: ${bookLabel} · ${tradesObserved ? "retained non-history native prints observed" : "no retained non-history native prints"} · ${conn?.stateFlag ?? status}${conn?.error ? ` — ${conn.error}` : ""}. Book status does not establish trade-stream freshness or financial support.`}
            >
              {venueLabel(venue)}
              <em>{bookLabel} · {tradesObserved ? "prints observed" : "prints unobserved"}</em>
              {conn?.error && <span className="feed-error" role="status">{conn.error}</span>}
            </span>
          );
        })}
        {venues.length > 1 && <>
          <strong>{observedBooks}/{venues.length} books observed</strong>
        </>}
        {displayStatus.instrumentIds.length > 1 && <>
          <span title="Display studies only, never financial execution inputs. Prices in different quote assets are combined without conversion. Costs and paper target the exact native primary.">Indicative aggregate · not execution input</span>
        </>}
      </div></details>
      <div className="statusbar-meta">
        <span data-testid="primary-timing" title="Exchange latency is unavailable. Inspect Coverage for timing provenance, the observed wall delta and original native timestamps.">
          {terminalTimingLabel(usable ? source : null)}
        </span>
        <span title="Elapsed projected source time; paused playback does not advance the session.">Session <b>{cohortCurrent && session && displayStatus.displayTimeMs !== null
          ? formatDuration(Math.max(0, displayStatus.displayTimeMs - session.startTime)) : "—"}</b></span>
        <span>Candles <b>{candles + (hasCurrentCandle ? 1 : 0)}</b></span>
        <span className="statusbar-clock">
          {now ? new Date(now).toISOString().slice(11, 19) : "--:--:--"} <small>UTC</small>
        </span>
      </div>
    </footer>
  );
}
