// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5.
// Modified for Limit Orderbook: native cursor display bridge; no exchange transport.
import { useLayoutEffect, useMemo } from "react";
import { useNativeTerminal } from "../../integration/NativeContext";
import { nativeInstrumentEvidence, nativeMetadataScope } from "../../integration/nativeWorkspace";
import type { NativeMarketData } from "../../api";
import { useMarketSession, useSessionStore } from "@/lib/session/SessionContext";
import { drainNativeMarketData } from "@/lib/session/NativeMarketBridge";
import type { Timeframe } from "@/lib/types/market";

export function useMarketData() {
  const { terminal, instrument, usable, preferences } = useNativeTerminal();
  const session = useMarketSession();
  const { frame, workflow, busy, selectionPending, displayAccess } = terminal;
  const sessionId = frame?.session_id;
  const generation = frame?.generation;
  const sourceId = frame?.source.id;
  const sourceMode = frame?.source.mode;
  const comparisonKey = JSON.stringify(frame?.selection.comparison_ids ?? []);
  const comparisonIds = useMemo(() => JSON.parse(comparisonKey) as string[], [comparisonKey]);
  const metadataScope = nativeMetadataScope(frame);
  const instrumentEvidence = useMemo(() => nativeInstrumentEvidence(instrument), [instrument]);
  const canDrain = !displayAccess && usable && !selectionPending && !busy && instrumentEvidence !== null && !!sessionId && !!generation && !!sourceId;
  const restingDelivery = frame?.replay && (frame.status === "paused" || frame.status === "ended")
    ? frame.replay.cursor.delivery_index : null;
  const venue = useSessionStore(s => s.venue);
  const selectedVenues = useSessionStore(s => s.selectedVenues);
  const timeframe = preferences.candleInterval as Timeframe;
  const tickSize = useSessionStore(s => s.tickSize);
  const imbalanceThreshold = useSessionStore(s => s.imbalanceThreshold);
  const valueAreaPct = useSessionStore(s => s.valueAreaPct);

  // Workspace persistence is authoritative; the session interval is only an
  // engine input. Apply it before resetting/configuring the native study bridge.
  useLayoutEffect(() => {
    const state = session.store.getState();
    if (state.timeframe !== timeframe) state.setTimeframe(timeframe);
  }, [session, timeframe]);

  // Busy/unusable pauses polling; selection or display authority loss retires
  // retained evidence. Ordinary feed readiness does not revoke that authority.
  useLayoutEffect(() => {
    session.bridge.reset(!displayAccess && !selectionPending && instrument && sessionId && generation && sourceId
      ? { sessionId, generation, sourceId, primary: instrument, sourceMode, comparisonIds } : null);
  }, [session, sessionId, generation, sourceId, sourceMode, instrument, comparisonIds, selectionPending, displayAccess]);

  useLayoutEffect(() => () => session.bridge.reset(null), [session]);

  useLayoutEffect(() => {
    session.bridge.configure();
  }, [session, venue, selectedVenues, timeframe, tickSize, imbalanceThreshold, valueAreaPct,
    sessionId, generation, sourceId, instrument]);

  // Metadata object refreshes update the bridge above without cancelling an
  // owned page. Only semantic evidence or polling availability owns its lifetime.
  useLayoutEffect(() => {
    if (!canDrain) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      let caughtUp: string | null = null;
      try {
        caughtUp = await drainNativeMarketData(session.bridge, cursor => workflow<NativeMarketData>("/market-data", {
          after_delivery: cursor.delivery, after_event: cursor.event, limit: 2000,
        }, controller.signal, undefined, controller.signal), controller.signal);
      } catch (error) {
        if (!controller.signal.aborted) session.bridge.fail(error instanceof Error ? error.message : String(error));
      }
      // Continue checking ownership and floors while stopped. Step, play, seek,
      // selection and reconnect interrupt this timer, not a live page drain.
      const idle = restingDelivery !== null && caughtUp === restingDelivery;
      if (!controller.signal.aborted) timer = setTimeout(() => { void poll(); }, idle ? 2000 : 150);
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [session, workflow, metadataScope, instrumentEvidence, canDrain, comparisonKey, restingDelivery]);
}
