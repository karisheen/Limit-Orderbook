// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5. Modified for Limit Orderbook: Vite integration, strict typing and local workspace.

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useSessionStore } from "@/lib/session/SessionContext";
import type { PanelVisibility, Timeframe } from "@/lib/types/market";
import { THEME_OPTIONS, type Theme } from "@/lib/theme";
import { displayCohort, exactDisplayCohort, displayMarketType, displaySymbol, displayVenue } from "@/lib/config/instruments";
import { useNativeTerminal } from "../../integration/NativeContext";
import type { Instrument } from "../../api";
import { displayOnly } from "../../display-mode";
import { venueLabel } from "../../format";
import { quoteOnlyInstrument, quoteOnlyReason, selectableInstrument } from "../../instrument-metadata";
import { INTERVAL_GROUPS } from "../../candle-model";
import { AssetLogo, VenueLogo } from "@/components/AssetLogo";
import { Picker, type PickerOption } from "@/components/ui/Picker";
import { useUIStore } from "@/lib/store/uiStore";
import { Icon } from "@/components/ui/Icons";
import { Menu, MenuCheckbox, MenuSection, Segmented, Select } from "@/components/ui/Primitives";
import MarketStatsBar from "./MarketStatsBar";
import type { ControlRequest } from "../../navigation/commands";
import "../../navigation/market-context.css";

const TIMEFRAMES: { value: Timeframe; label: string }[] = [
  { value: "1m", label: "1m" }, { value: "5m", label: "5m" }, { value: "15m", label: "15m" },
  { value: "30m", label: "30m" }, { value: "1h", label: "1H" }, { value: "4h", label: "4H" },
];
const PANEL_ITEMS: { key: keyof Pick<PanelVisibility, "volumeProfile" | "heatmap">; label: string; hint: string }[] = [
  { key: "volumeProfile", label: "Session profile", hint: "Volume by price beside the footprint" },
  { key: "heatmap", label: "Traded-volume heatmap", hint: "Executed volume by price" },
];

export function DisplayControls({ request }: { request: ControlRequest | null }) {
  const root = useRef<HTMLDivElement>(null);
  const theme = useUIStore((s) => s.theme);
  const setTheme = useUIStore((s) => s.setTheme);
  const panels = useUIStore((s) => s.panels);
  const setPanelVisible = useUIStore((s) => s.setPanelVisible);

  useEffect(() => {
    if (request?.control === "display") root.current?.querySelector<HTMLSelectElement>('[aria-label="Theme"]')?.focus();
  }, [request]);

  return (
    <div ref={root} className="topbar-group global-display-controls" role="group" aria-label="Display controls">
      <Menu ariaLabel="Chart layers" label={<><Icon.Layout /><span>Layers</span></>}>
        <MenuSection title="Footprint layers">
          {PANEL_ITEMS.map((item) => (
            <MenuCheckbox
              key={item.key}
              checked={panels[item.key]}
              onChange={(checked) => setPanelVisible(item.key, checked)}
              label={item.label}
              hint={item.hint}
            />
          ))}
        </MenuSection>
      </Menu>
      <Select className="theme-select" value={theme} onChange={(event) => setTheme(event.target.value as Theme)} aria-label="Theme">
        {THEME_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </Select>
    </div>
  );
}

export default function TopBar({ children }: { children?: ReactNode }) {
  const { terminal, instruments, instrument, selectInstrument, preferences, updatePreferences } = useNativeTerminal();
  const venue = useSessionStore((state) => state.venue);
  const setVenue = useSessionStore((state) => state.setVenue);
  const selectedVenues = useSessionStore((state) => state.selectedVenues);
  const setSelectedVenues = useSessionStore((state) => state.setSelectedVenues);
  const [marketFilter, setMarketFilter] = useState<"spot" | "perpetual" | null>(null);
  const marketType = marketFilter ?? (instrument ? displayMarketType(instrument) : "spot");
  const timeframe = preferences.candleInterval;
  const canSelect = !terminal.busy && !terminal.selectionPending && terminal.frame?.status !== "seeking" &&
    (!terminal.frame || terminal.connection === "Connected");
  const live = terminal.selectionMode === "live";
  const displayLive = displayOnly && live;
  const selectedId = instrument?.instrument_id ?? "";
  const requestedId = terminal.requestedInstrumentId ?? terminal.frame?.selection.instrument_id ?? "";
  const identityPending = terminal.selectionPending || requestedId !== selectedId;
  const available = useMemo(
    () => displayLive ? instruments : instruments.filter((item) => displayMarketType(item) === marketType),
    [instruments, marketType, displayLive],
  );
  const comparisonKey = terminal.frame?.selection.comparison_ids?.join("\n") ?? "";
  const displayMembers = useMemo(() => {
    if (displayLive || !instrument) return [];
    const owned = new Set(comparisonKey.split("\n"));
    const admitted = live ? instruments.filter((item) => item.instrument_id === instrument.instrument_id ||
      owned.has(item.instrument_id)) : instruments;
    return live ? exactDisplayCohort(admitted, instrument) : displayCohort(admitted, instrument);
  }, [instrument, instruments, live, displayLive, comparisonKey]);
  const aggregate = !displayLive && (venue === "all-spot" || venue === "all-perps") && (!live || displayMembers.length > 1);
  const aggregateValue = instrument?.market_type === "spot" ? "all-spot" : "all-perps";
  useEffect(() => {
    if (!live || !instrument || (venue !== "all-spot" && venue !== "all-perps")) return;
    if (displayLive || displayMembers.length < 2) {
      setVenue(displayVenue(instrument));
      return;
    }
    const currentVenues = [...new Set(displayMembers.map(displayVenue))];
    if (currentVenues.length !== selectedVenues.length || currentVenues.some((item, index) => item !== selectedVenues[index])) {
      setSelectedVenues(currentVenues);
    }
  }, [live, displayLive, instrument, venue, displayMembers, selectedVenues, setVenue, setSelectedVenues]);
  const optionFor = useCallback((item: Instrument): PickerOption<string> => ({
    value: item.instrument_id,
    label: `${displaySymbol(item)} · ${quoteOnlyInstrument(item) ? "Coinbase US perpetual · Quotes only" : venueLabel(item.venue)} · ${item.native_symbol}`,
    sub: quoteOnlyInstrument(item) ? `${quoteOnlyReason} · ${item.quote.ticker} ticker · ${item.instrument_id}` : displayLive
      ? `${item.market_type} · base ${item.base.ticker} (${item.base.asset_id}) · quote ${item.quote.ticker} (${item.quote.asset_id}) · settlement ${item.settlement?.asset_id ?? "none"} · ${item.instrument_id}`
      : `${item.market_type} · quote ${item.quote.ticker} · settlement ${item.settlement?.ticker ?? "none"} · ${item.instrument_id}`,
    group: `${item.quote.ticker} · ${item.market_type}`,
    keywords: `${item.base.ticker} ${item.quote.ticker} ${item.native_symbol} ${item.instrument_id}`,
    icon: <AssetLogo symbol={displaySymbol(item)} size={22} />,
    disabled: !canSelect || live && (quoteOnlyInstrument(item) || !selectableInstrument(item)),
  }), [canSelect, live, displayLive]);
  const instrumentOptions = useMemo(() => available.map(optionFor), [available, optionFor]);
  const productOptions = useMemo(() => {
    const options: Record<"spot" | "perpetual", PickerOption<string>[]> = { spot: [], perpetual: [] };
    if (displayLive && instrument) {
      for (const item of instruments) {
        // Ticker peers are navigation choices only; exact identities remain
        // independent and are selected only through this explicit picker.
        if ((item.base.asset_id !== instrument.base.asset_id && item.base.ticker !== instrument.base.ticker) ||
          (item.market_type !== "spot" && item.market_type !== "perpetual")) continue;
        options[item.market_type].push({ ...optionFor(item), icon: <VenueLogo venue={item.venue} size={18} /> });
      }
    }
    return options;
  }, [displayLive, instrument, instruments, optionFor]);
  // Venue alternatives are named exact products, not a venue-to-first-symbol lookup.
  const venuePickerOptions = useMemo<PickerOption<string>[]>(() => displayLive ? [] : [
    {
      value: aggregateValue, label: venueLabel(aggregateValue),
      sub: live ? `Display only · ${displayMembers.length} explicitly owned markets` : `Display only · ${displayMembers.length} recorded/demo markets`,
      icon: <VenueLogo venue={aggregateValue} size={20} />,
      disabled: !canSelect || !instrument || live && displayMembers.length < 2,
    },
    ...(instrument ? instruments.filter((item) =>
      item.base.asset_id === instrument.base.asset_id && item.quote.asset_id === instrument.quote.asset_id &&
      item.market_type === instrument.market_type).map((item) => ({
        ...optionFor(item), icon: <VenueLogo venue={item.venue} size={20} />,
      })) : []),
  ], [displayLive, aggregateValue, live, displayMembers.length, canSelect, instrument, instruments, optionFor]);
  const activate = (id: string) => {
    const next = instruments.find((item) => item.instrument_id === id);
    if (!canSelect || !next || live && (quoteOnlyInstrument(next) || !selectableInstrument(next))) return;
    setMarketFilter(null);
    void selectInstrument(id);
  };
  const chooseVenue = (id: string) => {
    if (id === aggregateValue) {
      if (displayLive || !canSelect || !instrument || live && displayMembers.length < 2) return;
      setSelectedVenues([...new Set(displayMembers.map(displayVenue))]);
      setVenue(aggregateValue);
      return;
    }
    if (instrument && id === instrument.instrument_id) {
      setVenue(displayVenue(instrument));
      return;
    }
    activate(id);
  };

  return (
    <header className={`topbar market-context${displayLive ? " market-context-live" : ""}`} aria-label="Market context"
      data-primary-instrument={terminal.frame?.selection.instrument_id ?? undefined}
      data-session-id={terminal.frame?.session_id} data-generation={terminal.frame?.generation}>

      <div className="topbar-group topbar-instruments">
        <Picker
          searchable
          className="instrument-picker"
          value={selectedId}
          fallbackLabel={instrument ? `${venueLabel(instrument.venue)} · ${instrument.native_symbol} · ${instrument.market_type} · quote ${instrument.quote.ticker}` : requestedId || "Choose an exact market"}
          options={instrumentOptions}
          renderValue={(option) => instrument ? <span className="market-identity" title={`${identityPending ? "Confirmed: " : ""}${venueLabel(instrument.venue)} · ${instrument.native_symbol} · ${instrument.market_type} · quote ${instrument.quote.ticker}`}>
            {displayLive && <AssetLogo symbol={displaySymbol(instrument)} size={22} />}
            {identityPending && <span className="market-identity-state">Confirmed:</span>}
            <strong className="market-native-symbol">{instrument.native_symbol}{displayLive && instrument.native_symbol.startsWith("@") ? ` · ${instrument.base.ticker}` : ""}</strong>
            {displayLive ? <>
              <VenueLogo venue={instrument.venue} size={14} />
              <span className="market-product">{venueLabel(instrument.venue)}</span>
              <span className="market-product">{instrument.market_type === "perpetual" ? "Perp" : instrument.market_type}</span>
            </> : <span className="market-product">· {instrument.quote.ticker} quote</span>}
          </span> : <span className="market-identity">{option?.label ?? (requestedId ? `Requested: ${requestedId} · metadata unavailable` : "Choose an exact market")}</span>}
          onChange={activate}
          ariaLabel="Instrument"
          width={300}
        />
        <div className="market-context-actions">{children}</div>
      </div>


      <MarketStatsBar />
      <div className="market-context-options">
        {displayLive ? <div className="topbar-group market-product-switch" role="group" aria-label="Market">
          {(["spot", "perpetual"] as const).map((product) => <Picker
            key={product}
            value={selectedId}
            options={productOptions[product]}
            renderValue={() => <span data-active={instrument?.market_type === product} aria-current={instrument?.market_type === product ? "true" : undefined}>{product === "spot" ? "Spot" : "Perp"}</span>}
            fallbackLabel={product === "spot" ? "Spot" : "Perp"}
            onChange={activate}
            ariaLabel={product === "spot" ? "Spot markets for selected base" : "Perpetual markets for selected base"}
            width={360}
          />)}
        </div> : <>
        <Picker
          value={aggregate && !identityPending ? aggregateValue : selectedId}
          fallbackLabel={instrument ? venueLabel(instrument.venue) : "Choose a market"}
          options={venuePickerOptions}
          renderValue={() => <span className="market-venue-value" title={instrument ? `${venueLabel(instrument.venue)}${aggregate ? ` · ${venueLabel(aggregateValue)}` : ""}` : "Choose a market"}>
            {instrument ? venueLabel(instrument.venue) : "Choose a market"}{aggregate && <span className="market-aggregate-label"> · {venueLabel(aggregateValue)}</span>}
          </span>}
          onChange={chooseVenue}
          ariaLabel="Venue"
          width={260}
        />
      <div className="topbar-group topbar-market">
        <Segmented
          value={marketType}
          onChange={setMarketFilter}
          options={[
            { value: "perpetual", label: "Perp", title: "Browse perpetual products; choose an exact market to switch" },
            { value: "spot", label: "Spot", title: "Browse spot products; choose an exact market to switch" },
          ]}
          ariaLabel="Market"
        />
        {marketFilter !== null && <span className="market-filter-status" role="status">Browsing {marketFilter}; choose a named exact market to switch.</span>}
      </div>
        </>}
      <div className="topbar-group topbar-timeframe">
        <span className="topbar-control-label" aria-hidden="true">Interval</span>
        <Segmented accent value={timeframe} onChange={(candleInterval) => updatePreferences({ candleInterval })} options={TIMEFRAMES} ariaLabel="Candle interval" />
        <Select className="interval-select" value={timeframe} onChange={(event) => updatePreferences({ candleInterval: event.target.value })} aria-label="All candle intervals">
          {INTERVAL_GROUPS.map((group) => <optgroup key={group.label} label={group.label}>
            {group.values.map((interval) => <option key={interval} value={interval}>{interval}</option>)}
          </optgroup>)}
        </Select>
      </div>
        <details className="market-context-native">
          <summary>Scope / units</summary>
          <div className="market-context-scope-body" role="group" aria-label="Native primary and display scope">
            <p className="market-context-scope">{displayLive
              ? "Last is the latest admitted actual trade for this exact native market, not a ticker or cohort price. Bid, Ask and Spread share qualified native book evidence. Values are withheld when their independent channel is not current. Mark, Oracle and Index are separate venue-reported context, when supplied."
              : aggregate
              ? "Display Last is indicative, from the displayed cohort; it is not an executable consolidated price. Bid / Ask use eligible native-primary touch only."
              : "Display Last is indicative, from the primary display stream. Bid / Ask use eligible native-primary touch only."}</p>
            <p>{displayLive
              ? "Spot / Perp lists exact alternatives for this base across venues and quote assets. Choose a named product to switch; no quote conversion or implicit substitution. Quote monitoring and analytical comparisons are independent and require explicit ownership."
              : "Comparisons require explicit ownership; browsing does not subscribe."}</p>
            {identityPending && <p role="status">Requested: {requestedId || "selection pending"}. Confirmed metadata below is not the requested market's confirmation.</p>}
            {instrument ? <dl>
              <dt>Confirmed native primary</dt><dd>{venueLabel(instrument.venue)} {instrument.native_symbol}</dd>
              <dt>Instrument ID</dt><dd>{instrument.instrument_id}</dd>
              <dt>Contract</dt><dd>{instrument.market_type}</dd>
              <dt>Price unit</dt><dd>{instrument.quote.ticker}</dd>
              <dt>Settlement</dt><dd>{instrument.settlement?.ticker ?? "None declared"}</dd>
              <dt>Quantity unit</dt><dd>{instrument.quantity_unit === "base" ? instrument.base.ticker : instrument.quantity_unit === "quote" ? instrument.quote.ticker : instrument.quantity_unit}</dd>
            </dl> : <p>Native primary unavailable</p>}
            {aggregate && <ul aria-label="Displayed exact markets">
              {displayMembers.map((member) => <li key={member.instrument_id}>{member.instrument_id}</li>)}
            </ul>}
          </div>
        </details>
      </div>
    </header>
  );
}
