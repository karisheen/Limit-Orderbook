import { createContext, useCallback, useContext, useEffect, useMemo, useRef } from 'react';
import type { ReactNode } from 'react';
import type { Instrument, Source } from '../api';
import { useTerminal } from '../useTerminal';
import type { TerminalController } from '../useTerminal';
import { useWorkspacePreferences } from '../workspace';
import type { WorkspacePreferences, WorkspaceState } from '../workspace';
import { financialInstrumentsForSelection, retainConfirmedCatalog } from './nativeWorkspace';
import type { ConfirmedCatalog, NativeMetadataFrame } from './nativeWorkspace';
import type { ChartPaneReceipt } from '../useChartTelemetry';

interface NativeContextValue {
  terminal: TerminalController;
  preferences: WorkspacePreferences;
  updatePreferences: (patch: Partial<WorkspacePreferences>) => void;
  instrument: Instrument | undefined;
  instruments: Instrument[];
  financialInstruments: Instrument[];
  connected: boolean;
  selectInstrument: (id: string) => Promise<void>;
  selectSource: (source: Source) => void;
  workspace: WorkspaceState;
  fence: string;
  usable: boolean;
  chartReceipts: { current: Record<'heatmap' | 'flow', ChartPaneReceipt | null> };
}

const NativeContext = createContext<NativeContextValue | null>(null);
const emptyInstruments: Instrument[] = [];

export function NativeProvider({ children }: { children: ReactNode }) {
  const workspace = useWorkspacePreferences();
  const { preferences, setPreferences } = workspace;
  const terminal = useTerminal(preferences);
  const { frame, select, source } = terminal;
  const confirmedCatalog = useRef<ConfirmedCatalog | null>(null);
  // Two document-local receipts only; paint never schedules a provider render.
  const chartReceipts = useRef<Record<'heatmap' | 'flow', ChartPaneReceipt | null>>({ heatmap: null, flow: null });
  const sessionId = frame?.session_id;
  const generation = frame?.generation;
  const sourceId = frame?.source.id;
  const sourceMode = frame?.source.mode;
  const selectedId = frame?.selection.instrument_id;
  const metadataStatus = frame?.selection.metadata_status;
  const metadataVersion = frame?.selection.metadata_version;
  // A volatile presentation frame is not a metadata dependency.
  const metadataFrame = useMemo<NativeMetadataFrame | null>(() =>
    sessionId !== undefined && generation !== undefined && sourceId !== undefined && sourceMode !== undefined
      ? { session_id: sessionId, generation, source: { id: sourceId, mode: sourceMode },
        selection: { instrument_id: selectedId ?? null, metadata_status: metadataStatus ?? null, metadata_version: metadataVersion ?? null } }
      : null,
  [sessionId, generation, sourceId, sourceMode, selectedId, metadataStatus, metadataVersion]);
  const catalogInstruments = terminal.catalog?.instruments ?? emptyInstruments;
  const metadataError = terminal.metadataError;
  const metadata = useMemo(() => retainConfirmedCatalog(confirmedCatalog.current, metadataFrame, catalogInstruments, metadataError),
    [metadataFrame, catalogInstruments, metadataError]);
  useEffect(() => { if (metadata) confirmedCatalog.current = metadata; }, [metadata]);
  const instruments = metadata?.instruments ?? catalogInstruments;
  const instrument = metadata?.selected;
  const financialInstruments = useMemo(() => financialInstrumentsForSelection(instruments, selectedId, instrument), [instruments, selectedId, instrument]);
  const connected = terminal.connection === 'Connected';
  const usable = connected && !terminal.selectionPending && !!frame && !['seeking', 'unavailable', 'error', 'loading'].includes(frame.status);
  const fence = frame ? `${frame.session_id}:${frame.generation}:${frame.source.id}:${frame.selection.instrument_id}` : '';
  const attachedFence = useRef<string | null>(null);
  const initialSource = useRef(preferences.source);
  const updatePreferences = useCallback((patch: Partial<WorkspacePreferences>) => {
    setPreferences(previous => ({ ...previous, ...patch }));
  }, [setPreferences]);
  const resetViews = useCallback(() => {
    window.dispatchEvent(new Event('terminal-clear-cursor'));
    setPreferences(previous => ({
      ...previous, priceStep: '', domPriceStep: '', range: null, followSpanNs: null,
      follow: true, priceOffset: 0, paused: false, domFrozen: false, tapeFrozen: false,
      secondary: { ...previous.secondary, priceStep: '', range: null, followSpanNs: null, follow: true, priceOffset: 0, paused: false },
    }));
  }, [setPreferences]);
  const selectInstrument = useCallback(async (id: string) => {
    await select(id);
  }, [select]);
  const selectSource = useCallback((next: Source) => {
    updatePreferences({ source: { mode: next.mode, id: next.id }, sourceExplicit: true, instrument: '' });
    const url = new URL(window.location.href);
    if (url.searchParams.has('source')) {
      url.searchParams.set('source', next.id);
      window.history.replaceState(null, '', url);
    }
    source(next.mode, next.id);
  }, [updatePreferences, source]);
  const instrumentId = frame?.selection.instrument_id;
  useEffect(() => {
    if (sourceId && sourceMode) setPreferences(previous =>
      previous.source?.id === sourceId && previous.instrument === instrumentId ? previous
        : { ...previous, source: { id: sourceId, mode: sourceMode }, instrument: instrumentId ?? '' });
  }, [sourceId, sourceMode, instrumentId, setPreferences]);
  const attachedMarket = useRef<string | null>(null);
  useEffect(() => {
    // Saved ranges/freezes only survive a same-source initial attachment. Every
    // replacement session, selection or replay generation fences all consumers.
    if (!fence || attachedFence.current === fence) return;
    const replacingEvidence = attachedFence.current !== null;
    const market = JSON.stringify([sourceId, sourceMode, instrumentId]);
    const changingMarket = attachedMarket.current !== null && attachedMarket.current !== market;
    attachedMarket.current = market;
    attachedFence.current = fence;
    if (!replacingEvidence) {
      if (initialSource.current && (initialSource.current.id !== sourceId || initialSource.current.mode !== sourceMode)) resetViews();
      return;
    }
    if (changingMarket) {
      resetViews();
      return;
    }
    window.dispatchEvent(new Event('terminal-clear-cursor'));
    setPreferences(previous => ({
      ...previous, paused: false, domFrozen: false, tapeFrozen: false, range: null, followSpanNs: null, follow: true,
      secondary: { ...previous.secondary, paused: false, range: null, followSpanNs: null, follow: true },
    }));
  }, [fence, sourceId, sourceMode, instrumentId, resetViews, setPreferences]);
  const value = useMemo(() => ({ terminal, preferences, updatePreferences, instrument, instruments, financialInstruments, connected,
    selectInstrument, selectSource, workspace, fence, usable, chartReceipts }),
  [terminal, preferences, updatePreferences, instrument, instruments, financialInstruments, connected, selectInstrument, selectSource, workspace, fence, usable]);
  return <NativeContext.Provider value={value}>{children}</NativeContext.Provider>;
}

export function useNativeTerminal() {
  const context = useContext(NativeContext);
  if (!context) throw new Error('useNativeTerminal must be used within NativeProvider.');
  return context;
}

// ChartPane also has standalone consumers outside NativeProvider.
export function useNativeChartReceipts() {
  return useContext(NativeContext)?.chartReceipts ?? null;
}
