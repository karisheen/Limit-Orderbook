// Adapted from zadescoxp/order-flow-screener (Apache-2.0), revision 2b451b5. Modified for Limit Orderbook: Vite integration, strict typing and local workspace.

import { useEffect, useMemo, useRef, type ReactNode } from "react";
import { useSessionStore } from "@/lib/session/SessionContext";
import type { PanelVisibility, Timeframe, VenueSelection } from "@/lib/types/market";
import { THEME_OPTIONS, type Theme } from "@/lib/theme";
import { displayCohort, displayMarketType, displaySymbol, displayVenue, sameNativeMarket } from "@/lib/config/instruments";
import { useNativeTerminal } from "../../integration/NativeContext";
import type { Instrument } from "../../api";
import { venueLabel } from "../../format";
import { selectableInstrument } from "../../instrument-metadata";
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
  const { terminal, connected, instruments, instrument, selectInstrument, preferences, updatePreferences } = useNativeTerminal();
  const symbol = useSessionStore((s) => s.symbol);
  const venue = useSessionStore((s) => s.venue);
  const marketType = useSessionStore((s) => s.marketType);
  const timeframe = preferences.candleInterval;
  const setSymbol = useSessionStore((s) => s.setSymbol);
  const setVenue = useSessionStore((s) => s.setVenue);
  const setSelectedVenues = useSessionStore((s) => s.setSelectedVenues);
  const setMarketType = useSessionStore((s) => s.setMarketType);

  // A candidate can be subscribed before it has any ready market evidence.
  const canSelect = connected && !terminal.busy && terminal.frame?.status !== "seeking";
  const live = terminal.frame?.source.mode === "live";
  const candidates = useMemo(
    () => instruments.filter((item) => !live || selectableInstrument(item)),
    [instruments, live],
  );
  const available = useMemo(
    () => instruments.filter((item) => displayMarketType(item) === marketType),
    [instruments, marketType],
  );
  const selectable = useMemo(
    () => candidates.filter((item) => displayMarketType(item) === marketType),
    [candidates, marketType],
  );
  const instrumentOptions = useMemo<PickerOption<string>[]>(() => {
    // Native discovery is much larger than a curated watchlist. One symbol index
    // avoids rescanning the entire catalogue for every option on each frame.
    const enabledSymbols = new Set(selectable.map(displaySymbol));
    const symbols = new Map<string, [Instrument, ...Instrument[]]>();
    for (const item of available) {
      const value = displaySymbol(item);
      const members = symbols.get(value);
      if (members) members.push(item);
      else symbols.set(value, [item]);
    }
    return [...symbols].map(([value, members]) => {
      const item = members[0];
      const venueNames = [...new Set(members.map((member) => venueLabel(member.venue)))].join(", ");
      return {
        value,
        label: value,
        sub: `${item.base.ticker} · ${venueNames}`,
        group: `${item.quote.ticker} · ${marketType === "perpetual" ? "Perpetual" : "Spot"}`,
        keywords: `${item.base.ticker} ${item.quote.ticker} ${venueNames} ${members.map((member) => `${member.native_symbol} ${member.instrument_id}`).join(" ")}`,
        icon: <AssetLogo symbol={value} size={22} />,
        disabled: !canSelect || !enabledSymbols.has(value),
      };
    }).sort((a, b) => a.group.localeCompare(b.group) || a.label.localeCompare(b.label));
  }, [available, selectable, canSelect, marketType]);
  const aggregateValue: VenueSelection = marketType === "perpetual" ? "all-perps" : "all-spot";
  const primary = useMemo(() => instrument && displayMarketType(instrument) === marketType
    ? instrument : available.find((item) => displaySymbol(item) === symbol),
  [instrument, marketType, available, symbol]);
  const cohort = useMemo(() => primary ? available.filter((item) => sameNativeMarket(item, primary)) : [], [available, primary]);
  const selectableCohort = useMemo(() => primary ? selectable.filter((item) => sameNativeMarket(item, primary)) : [], [selectable, primary]);
  const aggregateCohort = useMemo(() => primary ? displayCohort(selectable, primary) : [], [selectable, primary]);
  const venues = useMemo(() => [...new Set(cohort.map(displayVenue))], [cohort]);
  const aggregate = venue === "all-perps" || venue === "all-spot";

  const activate = (next: Instrument, nextVenue: VenueSelection) => {
    if (!canSelect || !candidates.some((item) => item.instrument_id === next.instrument_id)) return;
    setMarketType(displayMarketType(next));
    setSymbol(displaySymbol(next));
    setVenue(nextVenue);
    if (nextVenue === "all-perps" || nextVenue === "all-spot") {
      setSelectedVenues([...new Set(displayCohort(candidates, next).map(displayVenue))]);
    }
    selectInstrument(next.instrument_id);
  };

  const chooseSymbol = (next: string) => {
    const matches = selectable.filter((item) => displaySymbol(item) === next);
    const selected = matches.find((item) => displayVenue(item) === (instrument ? displayVenue(instrument) : venue)) ?? matches[0];
    if (selected) activate(selected, aggregate ? aggregateValue : displayVenue(selected));
  };

  const venuePickerOptions: PickerOption<VenueSelection>[] = [
    {
      value: aggregateValue,
      label: venueLabel(aggregateValue),
      sub: `Indicative aggregate · ${aggregateCohort.length} venues · eligible quotes only`,
      icon: <VenueLogo venue={aggregateValue} size={20} />,
      disabled: !canSelect || !primary || !candidates.some((item) => item.instrument_id === primary.instrument_id),
    },
    ...venues.map((value) => ({
      value,
      label: venueLabel(value),
      sub: marketType === "perpetual" ? "Perpetual" : "Spot",
      icon: <VenueLogo venue={value} size={20} />,
      disabled: !canSelect || !selectableCohort.some((item) => displayVenue(item) === value),
    })),
  ];

  const chooseVenue = (next: VenueSelection) => {
    if (next === aggregateValue) {
      if (primary) activate(primary, next);
      return;
    }
    const matches = selectableCohort.filter((item) => displayVenue(item) === next);
    const selected = matches.find((item) => item.instrument_id === primary?.instrument_id)
      ?? matches.find((item) => item.quote.asset_id === primary?.quote.asset_id)
      ?? matches.find((item) => displaySymbol(item) === symbol) ?? matches[0];
    if (selected) activate(selected, next);
  };

  const chooseMarket = (next: "spot" | "perpetual") => {
    if (next === marketType) return;
    const matches = candidates.filter((item) => displayMarketType(item) === next);
    const sameBase = matches.filter((item) => item.base.asset_id === instrument?.base.asset_id);
    const selected = sameBase.find((item) => displayVenue(item) === instrument?.venue && item.quote.asset_id === instrument?.quote.asset_id)
      ?? sameBase.find((item) => displayVenue(item) === instrument?.venue) ?? sameBase[0] ?? matches[0];
    if (selected) activate(selected, aggregate ? (next === "spot" ? "all-spot" : "all-perps") : displayVenue(selected));
  };

  return (
    <header className="topbar market-context" aria-label="Market context">

      <div className="topbar-group topbar-instruments">
        <Picker
          searchable
          className="instrument-picker"
          value={symbol}
          options={instrumentOptions}
          onChange={chooseSymbol}
          ariaLabel="Instrument"
          width={300}
        />
          <Picker
            value={venue}
            fallbackLabel={venueLabel(venue)}
            options={venuePickerOptions}
            onChange={chooseVenue}
            ariaLabel="Venue"
            width={260}
          />
      </div>


      <MarketStatsBar />
      <div className="market-context-options">
      <div className="topbar-group topbar-market">
        <Segmented
          value={marketType}
          onChange={chooseMarket}
          options={[
            { value: "perpetual", label: "Perp", title: "Crypto perpetual futures", disabled: !canSelect || !candidates.some((item) => displayMarketType(item) === "perpetual") },
            { value: "spot", label: "Spot", title: "Crypto spot", disabled: !canSelect || !candidates.some((item) => displayMarketType(item) === "spot") },
          ]}
          ariaLabel="Market"
        />
      </div>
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
            <p className="market-context-scope">{aggregate ? "Indicative aggregate Last; Bid / Ask remain native primary only." : "Display Last and native primary Bid / Ask are distinct observations."}</p>
            {instrument ? <dl>
              <dt>Native primary</dt><dd>{venueLabel(instrument.venue)} {instrument.native_symbol}</dd>
              <dt>Price unit</dt><dd>{instrument.quote.ticker}</dd>
              <dt>Settlement</dt><dd>{instrument.settlement?.ticker ?? "None declared"}</dd>
              <dt>Quantity unit</dt><dd>{instrument.quantity_unit === "base" ? instrument.base.ticker : instrument.quantity_unit === "quote" ? instrument.quote.ticker : instrument.quantity_unit}</dd>
            </dl> : <p>Native primary unavailable</p>}
          </div>
        </details>
        {children}
      </div>
    </header>
  );
}
