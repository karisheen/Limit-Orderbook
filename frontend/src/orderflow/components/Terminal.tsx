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
import { TaskRail } from "../../navigation/TaskRail";
import { FunctionDirectory } from "../../navigation/FunctionDirectory";
import { DESTINATIONS } from "../../navigation/commands";
import type { ChartView, ControlRequest, Destination, ShellCommand } from "../../navigation/commands";
import "../../navigation/workstation.css";

export default function Terminal() {
  return (
    <MarketSessionProvider>
      <SessionTerminal />
    </MarketSessionProvider>
  );
}

function SessionTerminal() {
  useMarketData();

  const theme = useUIStore((s) => s.theme);
  const { preferences } = useNativeTerminal();
  const [selection, setSelection] = useState<{
    destination: Destination;
    command: ShellCommand | null;
    focus: boolean;
  }>({ destination: "market", command: null, focus: false });
  const { destination } = selection;
  const analytical = destination === "market" || destination === "microstructure";
  const destinationLabel = DESTINATIONS.find(item => item.id === destination)!.label;
  const [layoutHost, setLayoutHost] = useState<HTMLElement | null>(null);
  const [inspectorHost, setInspectorHost] = useState<HTMLElement | null>(null);
  const [pageHost, setPageHost] = useState<HTMLElement | null>(null);
  const [request, setRequest] = useState<ControlRequest | null>(null);
  const [viewRequest, setViewRequest] = useState<{ view: ChartView } | null>(null);
  const acknowledgeViewRequest = useCallback((handled: { view: ChartView }) => {
    // Clear only this dispatch: a newer command must survive an older acknowledgement.
    setViewRequest(current => current === handled ? null : current);
  }, []);
  const main = useRef<HTMLElement>(null);
  const chartAvailable = preferences.grid.cells.some(cell => cell.id === "chart");

  const navigate = useCallback((next: Destination) => {
    setRequest(null);
    setViewRequest(null);
    setSelection({ destination: next, command: null, focus: true });
  }, []);

  const onCommand = useCallback((command: ShellCommand) => {
    setRequest(null);
    setViewRequest(null);
    const needsChartStage = command.kind === "view" ||
      command.kind === "control" && (command.control === "presets" || command.control === "layouts");
    const next = command.kind === "destination" ? command.destination :
      needsChartStage && !analytical ? "market" : destination;
    setSelection({ destination: next, command, focus: true });
  }, [analytical, destination]);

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
    setViewRequest(selection.command?.kind === "view" ? { view: selection.command.view } : null);
  }, [selection]);

  useEffect(() => {
    void useUIStore.persist.rehydrate();
  }, []);

  useLayoutEffect(() => {
    applyTheme(theme);
  }, [theme]);

  // The value-area % is a UI preference but the profile is computed in the session.
  const valueAreaPct = useUIStore((s) => s.indicators.valueAreaPct);
  const setValueAreaPct = useSessionStore((s) => s.setValueAreaPct);
  useEffect(() => setValueAreaPct(valueAreaPct), [valueAreaPct, setValueAreaPct]);

  return (
    <div className="terminal terminal-shell" data-destination={destination}>
      <GlobalTooltip />
      <header className="command-header native-surface">
        <span className="command-brand">Limit Orderbook</span>
        <FunctionDirectory onCommand={onCommand} chartAvailable={chartAvailable} />
        <div className="command-layout-host" ref={setLayoutHost} hidden={!analytical} />
        <div className="command-inspector-host" ref={setInspectorHost} hidden={!analytical} />
        <DisplayControls request={request} />
      </header>
      <div className="terminal-body">
        <TaskRail destination={destination} navigate={navigate} />
        <div className="terminal-content">
          <div className="scope-strip">
            <TopBar />
            {destination === "microstructure" && <span className="scope-task-label">Microstructure</span>}
          </div>
          <main ref={main} className="task-stage" aria-label={destinationLabel} tabIndex={-1}>
            <div className="analytic-workspace" hidden={!analytical}>
              <GridWorkspace toolbarHost={layoutHost} request={request} renderPanel={id => {
                switch (id) {
                  case "chart": return <NativeChartArea footprint={<FootprintChart active={analytical} />} active={analytical} viewRequest={viewRequest} onViewRequestHandled={acknowledgeViewRequest} />;
                  case "orderBook": return <OrderBookPanel />;
                  case "obi": return <OBIPanel />;
                  case "timeSales": return <TimeAndSales />;
                  case "cvd": return <CVDPanel />;
                  case "volumeZ": return <VolumeZScorePanel />;
                  case "volatility": return <VolatilityPanel />;
                  case "depthOfMarket": return <DepthOfMarket />;
                }
              }} />
            </div>
            <div className="task-page-host native-surface" ref={setPageHost} hidden={destination !== "capture" && destination !== "system"} />
            <NativeTools destination={destination} actionHost={inspectorHost} />
          </main>
        </div>
      </div>
      <div className="session-band">
        <NativeControls destination={destination} navigate={navigate} pageHost={pageHost} request={request} />
      </div>
      <StatusBar />
    </div>
  );
}
