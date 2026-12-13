// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5. Modified for Limit Orderbook: Vite integration, strict typing and local workspace.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useMarketData } from "@/hooks/useMarketData";
import { MarketSessionProvider, useSessionStore } from "@/lib/session/SessionContext";
import { useUIStore } from "@/lib/store/uiStore";
import { applyTheme } from "@/lib/theme";
import TopBar, { DisplayControls } from "@/components/TopBar";
import FootprintChart from "@/components/FootprintChart";
import OrderBookPanel from "@/components/OrderBook";
import OBIPanel from "@/components/OBIPanel";
import TimeAndSales from "@/components/TimeAndSales";
import DepthOfMarket from "@/components/DepthOfMarket";
import CVDPanel from "@/components/CVDPanel";
import VolumeZScorePanel from "@/components/VolumeZScorePanel";
import VolatilityPanel from "@/components/VolatilityPanel";
import GlobalTooltip from "@/components/GlobalTooltip";
import StatusBar from "@/components/StatusBar";
import { GridWorkspace } from "../../grid/GridWorkspace";
import { NativeControls, NativeChartArea, NativeTools } from "../../integration/NativePanels";
import { useNativeTerminal } from "../../integration/NativeContext";
import { QuoteRibbon } from "../../integration/QuoteRibbon";
import { TaskRail } from "../../navigation/TaskRail";
import { FunctionDirectory } from "../../navigation/FunctionDirectory";
import { DESTINATIONS } from "../../navigation/commands";
import type { ChartView, PresentationView, ControlRequest, Destination, ShellCommand, ViewRequest } from "../../navigation/commands";
import { terminalSourceLabel } from "../../terminal-incident";
import { displayOnly } from "../../display-mode";
import { PlacedSurface } from "../../integration/PlacedSurface";
import { PrecisionProvider, PrecisionControls } from "../../integration/AnalyticalPrecision";
import { EventDocket } from "../../integration/EventDocket";
import { ResizeHandle } from "../../integration/NativeWidgets";
import type { ReplaySeekIntent } from "../../integration/replay-position";
import { eventScope, sameEventScope } from "../../integration/event-history";
import { FinancialHandoffEntry, FinancialHandoffArrival } from "../../navigation/FinancialHandoff";
import type { FinancialHandoffContext } from "../../navigation/FinancialHandoff";
import "../../navigation/workstation.css";
import "../../navigation/capture-workspace.css";

export default function Terminal() {
  return (
    <MarketSessionProvider>
      <PrecisionProvider><SessionTerminal /></PrecisionProvider>
    </MarketSessionProvider>
  );
}

function SessionTerminal() {
  useMarketData();

  const theme = useUIStore((s) => s.theme);
  const { preferences, updatePreferences, terminal, instrument, connected, usable } = useNativeTerminal();
  const { displayAccess } = terminal;
  const displayAccessLabel = displayAccess === "ended" ? "Display access ended" : "Display access unavailable";
  const displayStatus = useSessionStore(state => state.displayStatus);
  const admission = useSessionStore(state => state.nativeAdmission);
  const handoffAuthority = eventScope(terminal.frame, admission, usable && !terminal.busy
    && !terminal.frame?.health.reasons.some(reason => reason === "owner_busy" || reason === "last_completed_presentation"));
  const [handoff, setHandoff] = useState<FinancialHandoffContext | null>(null);
  const handoffScope = handoffAuthority.scope;
  const visibleHandoff = handoff && handoffScope && sameEventScope(handoff.scope, handoffScope) ? handoff : null;
  useEffect(() => {
    setHandoff(current => current && (!handoffScope || !sameEventScope(current.scope, handoffScope)) ? null : current);
  }, [handoffScope]);
  const confirmedSinglePrimary = !!instrument
    && terminal.frame?.selection.instrument_id === instrument.instrument_id
    && displayStatus.primaryInstrumentId === instrument.instrument_id
    && displayStatus.instrumentIds.length === 1
    && displayStatus.instrumentIds[0] === instrument.instrument_id;
  const [selection, setSelection] = useState<{
    destination: Destination;
    command: ShellCommand | null;
    focus: boolean;
  }>({ destination: "market", command: null, focus: false });
  const { destination } = selection;
  const analytical = destination === "market" || destination === "microstructure";
  const destinationLabel = displayOnly && destination === "capture" ? "Replay" : DESTINATIONS.find(item => item.id === destination)!.label;
  const [layoutHost, setLayoutHost] = useState<HTMLElement | null>(null);
  const [inspectorHost, setInspectorHost] = useState<HTMLElement | null>(null);
  const [workspaceControlsOpen, setWorkspaceControlsOpen] = useState(false);
  const workspaceControls = useRef<HTMLDivElement>(null);
  const workspaceControlsToggle = useRef<HTMLButtonElement>(null);
  const [pageHost, setPageHost] = useState<HTMLElement | null>(null);
  const [request, setRequest] = useState<ControlRequest | null>(null);
  const [viewRequest, setViewRequest] = useState<ViewRequest | null>(null);
  const [presentationOverride, setPresentationOverride] = useState<PresentationView | null>(null);
  const presentationView = presentationOverride ?? preferences.nativeView ?? (destination === "microstructure" ? "resting" : "price");
  const effectiveView: ChartView = presentationView === "resting" || presentationView === "executed" || presentationView === "native-footprint" ? "orderflow" : presentationView;
  const [sideChoice, setSideChoice] = useState<"display" | "native" | null>(null);
  const automaticNativeSides = confirmedSinglePrimary && (preferences.nativeView === undefined
    || presentationView === "resting" || presentationView === "executed" || presentationView === "native-footprint");
  const nativeSides = (sideChoice ?? (automaticNativeSides ? "native" : "display")) === "native";
  const [chartHost, setChartHost] = useState<HTMLElement | null>(null);
  const [bookHost, setBookHost] = useState<HTMLElement | null>(null);
  const [tapeHost, setTapeHost] = useState<HTMLElement | null>(null);
  const [docketOpen, setDocketOpen] = useState(false);
  const [docketWidth, setDocketWidth] = useState(390);
  const [analyticalDocketHost, setAnalyticalDocketHost] = useState<HTMLElement | null>(null);
  const [captureDocketHost, setCaptureDocketHost] = useState<HTMLElement | null>(null);
  const docketInvoker = useRef<HTMLElement | null>(null);
  const docketSurface = useRef<HTMLDivElement>(null);
  const focusDocket = useRef(false);
  const [seekIntent, setSeekIntent] = useState<ReplaySeekIntent | null>(null);
  const docketActive = !displayAccess && !displayOnly && docketOpen && (analytical || destination === "capture");
  const selectPresentation = useCallback((view: PresentationView) => {
    const nativeView = view === "resting" || view === "executed" || view === "native-footprint" ? "orderflow" : view;
    setPresentationOverride(view === nativeView ? null : view);
    updatePreferences({ nativeView, ...(nativeView === "price" || nativeView === "orderflow" ? { desktopView: nativeView } : {}) });
  }, [updatePreferences]);
  const layoutApplied = useCallback(() => setPresentationOverride(null), []);
  const acknowledgeViewRequest = useCallback((handled: ViewRequest) => {
    // Clear only this dispatch: a newer command must survive an older acknowledgement.
    setViewRequest(current => current === handled ? null : current);
  }, []);
  const main = useRef<HTMLElement>(null);
  const chartAvailable = preferences.grid.cells.some(cell => cell.id === "chart");
  const nativeInspection = chartAvailable && effectiveView === "book";
  const sidePanelsAvailable = preferences.grid.cells.some(cell => cell.id === "orderBook" || cell.id === "timeSales");
  const placedSides = nativeSides && preferences.rightOpen && !nativeInspection && sidePanelsAvailable;
  const sideEvidence = placedSides ? "native" : "display";
  const sideEvidenceNotice = nativeInspection ? "Side panels are suppressed while native book & tape owns the chart."
    : !sidePanelsAvailable ? "Add Book or Tape in Edit layout to show side evidence."
    : !preferences.rightOpen ? "Native side evidence is unavailable while the saved right pane setting is closed. Showing display evidence."
    : "Native book and tape show the selected primary only, never the aggregate display cohort. Display evidence retains the selected cohort's book and tape controls.";

  const navigate = useCallback((next: Destination) => {
    if (displayOnly && (next === "simulation" || next === "research")) return;
    setHandoff(null);
    setRequest(null);
    setViewRequest(null);
    setSelection({ destination: next, command: null, focus: true });
  }, []);

  const continueHandoff = useCallback((context: FinancialHandoffContext) => {
    if (displayOnly) return;
    navigate(context.destination);
    setHandoff(context);
  }, [navigate]);
  const closeDocket = useCallback(() => {
    focusDocket.current = false;
    setDocketOpen(false);
    const visible = (element: HTMLElement | null): element is HTMLElement => !!element?.isConnected
      && element !== document.body && !element.closest('[hidden], [inert], dialog:not([open])')
      && !docketSurface.current?.contains(element) && element.getClientRects().length > 0;
    const invoker = docketInvoker.current;
    const shell = main.current?.closest(".terminal-shell");
    const captureTrigger = shell?.querySelector<HTMLElement>("#capture-docket-trigger") ?? null;
    const directoryTrigger = shell?.querySelector<HTMLElement>('[aria-label="Function directory"]') ?? null;
    const target = visible(invoker) ? invoker : visible(captureTrigger) ? captureTrigger
      : visible(directoryTrigger) ? directoryTrigger : main.current;
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "nearest" });
  }, []);
  const toggleDocket = useCallback(() => {
    if (displayOnly) return;
    if (docketOpen) { closeDocket(); return; }
    docketInvoker.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    focusDocket.current = true;
    setDocketOpen(true);
  }, [docketOpen, closeDocket]);
  const inspectLens = useCallback((view: "resting" | "executed") => {
    if (displayOnly || !chartAvailable) return;
    setHandoff(null);
    setRequest(null);
    setViewRequest({ view });
    setDocketOpen(true);
    setSelection({ destination: "microstructure", command: { kind: "view", view }, focus: true });
  }, [chartAvailable]);
  const stageSeek = useCallback((delivery: string) => {
    if (displayOnly) return;
    const frame = terminal.frame;
    const instrumentId = frame?.selection.instrument_id;
    if (!frame?.replay || !instrumentId || !connected || !usable || terminal.busy || frame.status === "seeking") return;
    setHandoff(null);
    focusDocket.current = false;
    setRequest(null);
    setViewRequest(null);
    setSeekIntent({ sessionId: frame.session_id, generation: frame.generation, sourceId: frame.source.id, instrumentId, delivery });
    // The replay owner focuses its input after rehosting. Navigation must not take it back.
    setSelection({ destination: "capture", command: null, focus: false });
  }, [terminal.frame, terminal.busy, connected, usable]);
  useEffect(() => {
    setSeekIntent(current => current && (!terminal.frame?.replay || !connected || !usable ||
      current.sessionId !== terminal.frame.session_id || current.generation !== terminal.frame.generation ||
      current.sourceId !== terminal.frame.source.id || current.instrumentId !== terminal.frame.selection.instrument_id) ? null : current);
  }, [terminal.frame, connected, usable]);

  const onCommand = useCallback((command: ShellCommand) => {
    if (displayOnly && command.kind === "control" &&
      (command.control === "presets" || command.control === "layouts" || command.control === "display")) {
      setWorkspaceControlsOpen(true);
    }
    if (displayOnly && (
      command.kind === "destination" && (command.destination === "simulation" || command.destination === "research")
      || command.kind === "panel" && command.tab !== "context" && command.tab !== "analytics"
      || command.kind === "control" && (command.control === "docket" || command.control === "recordings")
    )) return;
    setHandoff(null);
    setRequest(null);
    setViewRequest(command.kind === "view" ? { view: command.view }
      : command.kind === "study" ? { view: "price", study: command.study } : null);
    if (command.kind === "panel" && command.destination === "market") {
      updatePreferences({ bottomOpen: true, marketInspector: command.tab });
    }
    const needsChartStage = command.kind === "view" || command.kind === "study" ||
      command.kind === "control" && (command.control === "presets" || command.control === "layouts");
    const needsCapture = command.kind === "control" && (command.control === "recordings" || command.control === "transport" ||
      command.control === "docket" && !analytical && destination !== "capture");
    if (command.kind === "control" && command.control === "docket") {
      docketInvoker.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      focusDocket.current = true;
      setDocketOpen(true);
    }
    const next = displayOnly && command.kind === "panel" && command.tab === "analytics" ? "microstructure" :
      command.kind === "destination" || command.kind === "panel" ? command.destination : needsCapture ? "capture" :
      needsChartStage && !analytical ? "market" : destination;
    setSelection({ destination: next, command, focus: true });
  }, [analytical, destination, updatePreferences]);

  useLayoutEffect(() => {
    if (!selection.focus) return;
    // Commit the destination and its focus before asking an existing control to open.
    // A fresh selection also makes choosing the current destination meaningful.
    main.current?.focus({ preventScroll: true });
    if (main.current && window.matchMedia("(max-width: 965px)").matches) {
      const bounds = main.current.getBoundingClientRect();
      if (bounds.top < 0 || bounds.top >= window.innerHeight) {
        main.current.scrollIntoView({ block: "start", behavior: "instant" });
      }
    }
    setRequest(selection.command?.kind === "control" ? { control: selection.command.control } : null);
  }, [selection]);

  useEffect(() => {
    if (!docketActive || !focusDocket.current || !(analytical ? analyticalDocketHost : captureDocketHost)) return;
    focusDocket.current = false;
    docketSurface.current?.focus({ preventScroll: true });
    docketSurface.current?.scrollIntoView({ block: "start" });
  }, [docketActive, analytical, analyticalDocketHost, captureDocketHost, selection]);

  useEffect(() => {
    if (!displayOnly) return;
    const narrow = window.matchMedia("(max-width: 965px)");
    const preserveControlFocus = () => {
      if (narrow.matches && workspaceControls.current?.contains(document.activeElement)) {
        setWorkspaceControlsOpen(true);
      }
    };
    narrow.addEventListener("change", preserveControlFocus);
    return () => narrow.removeEventListener("change", preserveControlFocus);
  }, []);

  useEffect(() => {
    void useUIStore.persist?.rehydrate();
  }, []);

  useLayoutEffect(() => {
    applyTheme(theme);
  }, [theme]);

  // The value-area % is a UI preference but the profile is computed in the session.
  const valueAreaPct = useUIStore((s) => s.indicators.valueAreaPct);
  const setValueAreaPct = useSessionStore((s) => s.setValueAreaPct);
  useEffect(() => setValueAreaPct(valueAreaPct), [valueAreaPct, setValueAreaPct]);

  return (
    <div className="terminal terminal-shell" data-destination={destination} data-display-only={displayOnly}>
      <GlobalTooltip />
      <header className="command-header native-surface">
        <div className="command-brand">
          <span className="command-wordmark">Limit Orderbook{displayOnly && <span className="display-only-badge">Display only</span>}</span>
          <span className="command-context"><strong>{destinationLabel}</strong><span>{terminalSourceLabel(terminal.frame?.source)}</span></span>
        </div>
        <FunctionDirectory onCommand={onCommand} chartAvailable={chartAvailable}
          scope={usable && terminal.frame ? `${terminalSourceLabel(terminal.frame.source)} · ${instrument?.native_symbol ?? "Market unavailable"} · ${terminal.frame.status}${terminal.frame.replay ? ` · D${terminal.frame.replay.cursor.delivery_index}` : ""}` : "No current market evidence"} />
        {displayOnly && <button ref={workspaceControlsToggle} type="button" className="command-workspace-toggle"
          aria-label="Workspace controls" aria-expanded={workspaceControlsOpen} aria-controls="command-workspace-controls"
          onKeyDown={event => {
            if (workspaceControlsOpen && event.key === "Escape") {
              event.preventDefault();
              event.stopPropagation();
              setWorkspaceControlsOpen(false);
            }
          }}
          onClick={() => setWorkspaceControlsOpen(open => !open)}>Workspace <span aria-hidden="true">{workspaceControlsOpen ? "−" : "+"}</span></button>}
        <div ref={workspaceControls} id="command-workspace-controls" className="command-workspace-controls"
          data-expanded={workspaceControlsOpen}
          onKeyDown={event => {
            if (!displayOnly || event.defaultPrevented || event.key !== "Escape" ||
              !window.matchMedia("(max-width: 965px)").matches) return;
            event.preventDefault();
            event.stopPropagation();
            setWorkspaceControlsOpen(false);
            workspaceControlsToggle.current?.focus({ preventScroll: true });
          }}>
          <div className="analytical-layout-row" hidden={!analytical && destination !== "simulation"}>
            <div className="command-layout-host" ref={setLayoutHost} hidden={!analytical} />
            <div className="analytical-presentation-controls">
              <PrecisionControls />
              <label className="analytical-side-choice" hidden={!analytical}><span>Side evidence</span><select aria-label="Side evidence" title={sideEvidenceNotice} disabled={nativeInspection || !sidePanelsAvailable} value={sideEvidence} onChange={event => setSideChoice(event.target.value as "display" | "native")}><option value="display">Display book &amp; tape</option><option value="native" aria-label="Native book & tape · selected primary only" disabled={!preferences.rightOpen}>Native primary only{!preferences.rightOpen ? " · unavailable" : ""}</option></select></label>
            </div>
          </div>
          <div className="command-utilities">
            <div className="command-inspector-host" ref={setInspectorHost} hidden={!analytical} />
            <DisplayControls request={request} />
          </div>
        </div>
      </header>
      <div className="terminal-body">
        <TaskRail destination={destination} navigate={navigate} expanded={preferences.railExpanded}
          onExpand={railExpanded => updatePreferences({ railExpanded })} />
        <div className="terminal-content">
          <div className="scope-strip">
            <TopBar>
              <button id="desk-markets-trigger" className="desk-markets-trigger" type="button"
                onClick={() => setRequest({ control: "instrument" })}>Browse markets</button>
              {!displayOnly && (analytical || destination === "capture") && <FinancialHandoffEntry
                origin={destination === "market" ? "Market" : destination === "microstructure" ? "Microstructure" : "Capture & Replay"}
                scope={handoffScope} sourceLabel={terminal.frame?.source.label ?? "unavailable"} reason={handoffAuthority.reason}
                onContinue={continueHandoff} />}
            </TopBar>
          </div>
          {displayOnly && terminal.selectionMode === "live" && <QuoteRibbon onOpen={() => setRequest({ control: "instrument" })} />}
          <main ref={main} className="task-stage" aria-label={destinationLabel} tabIndex={-1}>
            {displayAccess && <section className="native-surface" role="status" aria-label={displayAccessLabel}>
              <h2>{displayAccessLabel}</h2>
              <p>{displayAccess === "ended"
                ? "Live analytical displays have been cleared. Choose an offline source in Data source; reconnecting cannot renew display access."
                : "Live analytical displays are unavailable for this selection. Browse markets to explicitly choose another approved venue, or choose an offline source in Data source."}</p>
              <button type="button" onClick={() => setRequest({ control: "source" })}>Data source</button>
              {displayAccess !== "ended" && <button type="button" onClick={() => setRequest({ control: "instrument" })}>Browse markets</button>}
            </section>}
            {!displayAccess && <div className="analytical-docket-layout" hidden={!analytical}>
            <div className="analytic-workspace" hidden={!analytical}>
              <GridWorkspace toolbarHost={layoutHost} request={request} effectiveView={effectiveView} onLayoutApplied={layoutApplied} renderPanel={id => {
                switch (id) {
                  case "chart": return <div className="analytical-chart-slot native-stage-slot" ref={setChartHost} />;
                  case "orderBook": return placedSides ? <div className="analytical-side-slot native-evidence-slot native-surface" ref={setBookHost} /> : <OrderBookPanel />;
                  case "obi": return <OBIPanel />;
                  case "timeSales": return placedSides ? <div className="analytical-side-slot native-evidence-slot native-surface" ref={setTapeHost} /> : <TimeAndSales />;
                  case "cvd": return <CVDPanel />;
                  case "volumeZ": return <VolumeZScorePanel />;
                  case "volatility": return <VolatilityPanel />;
                  case "depthOfMarket": return <DepthOfMarket />;
                }
              }} />
              <PlacedSurface target={chartHost}>
                <NativeChartArea footprint={<FootprintChart active={analytical && chartAvailable && presentationView === "footprint"} onOpenNativeFootprint={() => selectPresentation("native-footprint")} />}
                  active={analytical} chartVisible={chartAvailable && chartHost !== null} presentationView={presentationView} onPresentationViewChange={selectPresentation}
                  sideEvidence={sideEvidence}
                  bookTarget={placedSides ? bookHost : null} tapeTarget={placedSides ? tapeHost : null}
                  viewRequest={viewRequest} onViewRequestHandled={acknowledgeViewRequest} />
              </PlacedSurface>
            </div>
              {!displayOnly && <aside className="analytical-docket" hidden={!docketActive} style={{ width: docketWidth }} aria-label="Event investigation workspace">
                <ResizeHandle axis="horizontal" reverse name="Event docket width" value={docketWidth} min={320} max={560} onChange={setDocketWidth} />
                <div className="analytical-docket-host" ref={setAnalyticalDocketHost} />
              </aside>}
            </div>}
            {!displayAccess && !displayOnly && <PlacedSurface target={analytical ? analyticalDocketHost : captureDocketHost}>
              <div ref={docketSurface} className="event-docket-surface" hidden={!docketActive} tabIndex={-1} role="group" aria-label="Event docket controls"
                onKeyDown={event => { if (event.key === "Escape" && !event.defaultPrevented) { event.preventDefault(); closeDocket(); } }}>
                <EventDocket active={docketActive} onClose={closeDocket} canOpenLens={chartAvailable} onLens={inspectLens} onStageSeek={stageSeek} />
              </div>
            </PlacedSurface>}
            <div className="task-page-host native-surface" ref={setPageHost} hidden={destination !== "capture" && destination !== "system"} />
            {!displayAccess && <NativeTools destination={destination} actionHost={inspectorHost} navigate={navigate}
              request={selection.command?.kind === "panel" ? selection.command : null}
              handoff={!displayOnly && visibleHandoff?.destination === destination
                ? <FinancialHandoffArrival context={visibleHandoff} onDismiss={() => setHandoff(null)} /> : null} />}
          </main>
        </div>
      </div>
      <div className="session-band">
        <NativeControls destination={destination} navigate={navigate} pageHost={pageHost} request={request}
          captureDocketHost={setCaptureDocketHost} docketOpen={docketOpen} onToggleDocket={toggleDocket} seekIntent={seekIntent} />
      </div>
      <StatusBar />
    </div>
  );
}
