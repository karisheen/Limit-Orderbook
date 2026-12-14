import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { ApiError, combineCatalog, errorMessage, MUTATION_TIMEOUT_MS, REQUEST_TIMEOUT_MS, request, requestCatalog, selectedCatalogPath, streamUrl } from './api';
import type { Catalog, Costs, CostInput, Frame, Mode, ReplayAction, VisualGrid, VisualizationInput, VisualizationAck, GroupedLadder, LadderInput, ProposalRisk, ProposalRiskInput } from './api';
import type { CatalogSnapshot } from './api';
import { startupSource } from './workspace';
import type { WorkspacePreferences } from './workspace';
import { initialLiveInstrument, instrumentSelectionRefusal } from './instrument-metadata';
import { displayOnly } from './display-mode';
import { decodeDisplayFrame } from './display-frame';

export interface ConnectionOptions { mode: Mode; source_id?: string; instrument_id?: string }
interface Presentation { frame: Frame; receivedAt: number; acknowledge: boolean }
interface SessionScope { active: boolean; connected: boolean; sessionId: string | null; sourceId: string | null; retire?: () => void; releaseClaimed?: boolean }
interface Mutation { scope: SessionScope; controller: AbortController; deferred: Presentation | null; instrumentId?: string }

function displayBudgetReason(frame: Frame, receivedAt: number, now: number, instrumentId = frame.selection.instrument_id): string | null {
  if (!frame.source.display_only || frame.source.mode !== 'live') return null;
  const budget = frame.budget;
  if (!budget) return 'Display budget is unavailable.';
  if (budget.state !== 'open') return `Display budget is ${budget.state}.`;
  if (budget.remaining_seconds * 1000 <= Math.max(0, now - receivedAt)) return 'Display budget has expired.';
  const separator = instrumentId?.indexOf(':') ?? -1;
  const venue = instrumentId && separator >= 0 ? instrumentId.slice(0, separator) : null;
  return venue && budget.blocked[venue] ? `Display access for ${venue} is blocked: ${budget.blocked[venue]}.` : null;
}

/** Withhold expired values without rewriting the server's sampled budget. */
function displayFrame(presentation: Presentation, now: number): Frame {
  const frame = presentation.frame;
  if (!frame.source.display_only || frame.source.mode !== 'live') return frame;
  const globalReason = displayBudgetReason(frame, presentation.receivedAt, now, null);
  const evidenceReason = frame.status === 'unavailable' || frame.status === 'error'
    ? frame.error ?? 'Live display evidence is unavailable.' : null;
  const reason = displayBudgetReason(frame, presentation.receivedAt, now) ?? evidenceReason;
  let monitor = frame.monitor;
  if (monitor && monitor.rows.some(row => displayBudgetReason(frame, presentation.receivedAt, now, row.instrument_id))) {
    const state = displayBudgetReason(frame, presentation.receivedAt, now, null) ? 'unavailable' as const : 'blocked' as const;
    monitor = { ...monitor, rows: monitor.rows.map(row => {
      const rowReason = displayBudgetReason(frame, presentation.receivedAt, now, row.instrument_id);
      return rowReason ? { ...row, state, reason: rowReason, touch: null, context: null } : row;
    }) };
  }
  if (!reason && monitor === frame.monitor) return frame;
  return {
    ...frame,
    ...(reason ? {
      // A primary venue refusal is not a session-wide refusal. Other approved
      // markets retain their own readiness and can be deliberately selected.
      status: globalReason && frame.status !== 'error' ? 'unavailable' as const : frame.status,
      book: null, analytics: null,
      health: { ready: false, reasons: [reason] },
      market_readiness: frame.market_readiness?.map(row => {
        const rowReason = displayBudgetReason(frame, presentation.receivedAt, now, row.instrument_id) ?? evidenceReason;
        return rowReason ? {
          ...row,
          book: { ...row.book, state: 'unavailable' as const, eligible: false, reasons: [rowReason] },
          trades: { ...row.trades, state: 'unavailable' as const, eligible: false, reasons: [rowReason] },
        } : row;
      }),
    } : {}),
    ...(monitor !== frame.monitor ? { monitor } : {}),
  };
}

export interface TerminalController {
  catalog: Catalog | null;
  catalogError: string | null;
  metadataError: string | null;
  preferenceNotice: string | null;
  frame: Frame | null;
  frameReceivedAt: number | null;
  displayAccess: 'ended' | 'unavailable' | null;
  connection: string;
  error: string | null;
  busy: boolean;
  selectionPending: boolean;
  selectionMode: Mode;
  requestedInstrumentId: string | null;
  reconnect: () => void;
  select: (instrumentId: string) => Promise<void>;
  compare: (instrumentId: string, enabled: boolean, scope?: 'market' | 'context') => Promise<boolean>;
  watch: (instrumentIds: string[]) => Promise<boolean>;
  refreshListings: (venue: string) => Promise<void>;
  replay: (action: ReplayAction, payload?: Record<string, unknown>) => Promise<void>;
  resumePaper: (runId: string, signal: AbortSignal) => Promise<Frame>;
  workflow: <T extends object>(path: string, input: object, signal: AbortSignal, onReceive?: (receivedAtMs: number) => void, owner?: string | AbortSignal) => Promise<T>;
  source: (mode: Mode, sourceId: string) => void;
  costs: (input: CostInput, signal: AbortSignal) => Promise<Costs>;
  visualization: (input: VisualizationInput, signal: AbortSignal, onReceive?: (receivedAtMs: number) => void) => Promise<VisualGrid>;
  acknowledgeVisualization: (viewId: string, paintMs: number, signal: AbortSignal) => Promise<VisualizationAck>;
  ladder: (input: LadderInput, signal: AbortSignal) => Promise<GroupedLadder>;
  proposalRisk: (input: ProposalRiskInput, signal: AbortSignal) => Promise<ProposalRisk>;
}

export function useTerminal(initialPreferences: Pick<WorkspacePreferences, 'source' | 'sourceExplicit' | 'instrument'>): TerminalController {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [presentation, setPresentation] = useState<Presentation | null>(null);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [metadataError, setMetadataError] = useState<string | null>(null);
  const [connection, setConnection] = useState('Connecting');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectionPending, setSelectionPending] = useState(true);
  const [selectionMode, setSelectionMode] = useState<Mode>('demo');
  const [requestedInstrumentId, setRequestedInstrumentId] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [availabilityNow, setAvailabilityNow] = useState(0);
  const startup = useRef({ preferences: initialPreferences, search: window.location.search });
  const options = useRef<ConnectionOptions>({ mode: 'demo' });
  const sourceResolved = useRef(false);
  const [preferenceNotice, setPreferenceNotice] = useState<string | null>(null);
  const queries = useRef(new Map<string | AbortSignal, AbortController>());
  const current = useRef<Frame | null>(null);
  const currentReceivedAt = useRef(0);
  const socket = useRef<WebSocket | null>(null);
  const lifecycle = useRef<SessionScope | null>(null);
  const actionPending = useRef<Mutation | null>(null);
  const listingsPending = useRef<{ scope: SessionScope; controller: AbortController } | null>(null);
  const listingsRetiringOwner = useRef<string | null>(null);
  const retries = useRef(0);
  const retire = useCallback(() => {
    listingsPending.current?.controller.abort();
    listingsPending.current = null;
    const scope = lifecycle.current;
    if (scope) { scope.active = false; scope.connected = false; scope.retire?.(); }
    current.current = null;
    for (const controller of queries.current.values()) controller.abort();
    queries.current.clear();
    actionPending.current?.controller.abort();
    actionPending.current = null;
    socket.current?.close(1000, 'Session replaced');
  }, []);
  const reconnect = useCallback(() => {
    if (listingsPending.current) return;
    retire();
    retries.current = 0;
    flushSync(() => {
      setPresentation(null);
      setBusy(false);
      setSelectionPending(true);
      setConnection('Connecting');
      setRevision(value => value + 1);
    });
  }, [retire]);

  useEffect(() => {
    const scope: SessionScope = { active: true, connected: false, sessionId: null, sourceId: null };
    lifecycle.current = scope;
    let ws: WebSocket | null = null;
    let retryTimer: number | undefined;
    let watchdogTimer: number | undefined;
    let catalogTimer: number | undefined;
    let creationTimer: number | undefined;
    let awaitingCatalog = false;
    let startupRetries = 0;
    let creationStarted = false;
    let reconnecting = false;
    let lastReceivedAt = 0;
    let renderRequest = 0;
    let pending: Presentation | null = null;
    const abort = new AbortController();
    current.current = null;
    setPresentation(null);
    setBusy(false);
    setSelectionPending(true);
    setConnection('Connecting');
    setError(null);
    setCatalogError(null);
    setMetadataError(null);
    // Never lend a replacement session another source's instrument metadata.
    setCatalog(previous => previous ? { ...previous, instruments: [] } : null);

    const closeSession = (id: string) => {
      // Explicit listings refresh owns this DELETE, including an unknown outcome.
      if (scope.releaseClaimed && scope.sessionId === id) return;
      void fetch(`/api/v1/sessions/${encodeURIComponent(id)}`, { method: 'DELETE', keepalive: true }).catch(() => undefined);
    };
    const invalidate = (retainPresentation = false) => {
      scope.connected = false;
      current.current = null;
      if (!retainPresentation) setPresentation(null);
      setSelectionPending(false);
      for (const controller of queries.current.values()) controller.abort();
      queries.current.clear();
      pending = null;
      cancelAnimationFrame(renderRequest);
      renderRequest = 0;
      const mutation = actionPending.current;
      if (mutation?.scope === scope) {
        actionPending.current = null;
        mutation.controller.abort();
        setBusy(false);
      }
    };
    scope.retire = () => {
      abort.abort();
      clearTimeout(retryTimer);
      clearTimeout(watchdogTimer);
      clearTimeout(catalogTimer);
      clearTimeout(creationTimer);
      invalidate();
    };
    const retry = (reason: string) => {
      if (!scope.active || reconnecting) return;
      reconnecting = true;
      // Keep only an unchanged owner's completed display during the retry delay.
      // It is historical: queries/actions lose current ownership below, connection
      // gates revoke freshness, and replacement setup clears it before admission.
      invalidate(!displayOnly && !current.current?.source.display_only && scope.connected && actionPending.current?.scope !== scope);
      clearTimeout(watchdogTimer);
      clearTimeout(catalogTimer);
      setConnection('Disconnected · reconnecting');
      setError(`${reason} Evidence is unavailable. Reconnecting creates a new independent session and resets replay; selection is retained.`);
      ws?.close(4000, 'Session recovery');
      if (scope.sessionId) closeSession(scope.sessionId);
      retryTimer = window.setTimeout(() => setRevision(value => value + 1), Math.min(1000 * 2 ** Math.min(retries.current++, 4), 10_000));
    };
    const armWatchdog = () => {
      clearTimeout(watchdogTimer);
      watchdogTimer = window.setTimeout(() => retry('No stream frame received for 5 seconds.'), 5000);
    };
    // Directory and selected metadata validate independently, by exact URL.
    const catalogs = new Map<string, CatalogSnapshot>();
    const loadCatalog = async (path: string) => {
      const next = await requestCatalog(path, AbortSignal.any([abort.signal, AbortSignal.timeout(5000)]), catalogs.get(path));
      if (scope.active && !reconnecting) catalogs.set(path, next);
      return next.data;
    };
    let catalogRefreshing = false;
    const scheduleCatalogRefresh = () => {
      clearTimeout(catalogTimer);
      catalogTimer = window.setTimeout(() => { void refreshCatalog(); }, 3000);
    };
    const refreshCatalog = async (allowStartup = true) => {
      if (!scope.active || reconnecting || !scope.sourceId || catalogRefreshing) return;
      catalogRefreshing = true;
      const path = selectedCatalogPath(scope.sourceId!);
      const [directory, metadata] = await Promise.allSettled([loadCatalog('/sources'), loadCatalog(path)]);
      catalogRefreshing = false;
      if (!scope.active || reconnecting) return;
      // A failed refresh leaves the last confirmed representation intact.
      // A successful empty metadata body, in contrast, remains authoritative.
      const sources = catalogs.get('/sources')?.data;
      const instruments = catalogs.get(path)?.data;
      if (sources && instruments) setCatalog(previous => combineCatalog(sources, instruments, previous));
      const sourceError = directory.status === 'rejected'
        ? `Source directory is stale; refresh failed: ${errorMessage(directory.reason)}` : null;
      const instrumentError = metadata.status === 'rejected'
        ? `Selected metadata is stale; catalog refresh failed: ${errorMessage(metadata.reason)}` : null;
      setMetadataError(instrumentError);
      setCatalogError([sourceError, instrumentError].filter(Boolean).join(' ') || null);
      scheduleCatalogRefresh();
      if (allowStartup && awaitingCatalog && !scope.sessionId && sources && instruments &&
        directory.status === 'fulfilled' && metadata.status === 'fulfilled' &&
        sources.sources.find(item => item.id === scope.sourceId)?.directory_state !== 'loading') {
        awaitingCatalog = false;
        clearTimeout(catalogTimer);
        void connect();
      }
    };
    const accept = (next: Presentation) => {
      if (!scope.active || reconnecting || next.frame.session_id !== scope.sessionId ||
        next.frame.source.id !== scope.sourceId || next.frame.source.mode !== options.current.mode) return;
      if (options.current.instrument_id && next.frame.selection.instrument_id !== options.current.instrument_id) return;
      const mutation = actionPending.current;
      const prior = mutation?.scope === scope ? mutation.deferred?.frame ?? current.current : current.current;
      if (prior && (BigInt(next.frame.generation) < BigInt(prior.generation) ||
        (next.frame.generation === prior.generation && BigInt(next.frame.frame_id) < BigInt(prior.frame_id)))) return;
      // The stream can publish a committed generation before its HTTP mutation
      // response arrives. Retain one latest frame without invalidating the
      // caller's still-owned request; publish it when that request settles.
      if (mutation?.scope === scope) {
        mutation.deferred = next;
        return;
      }
      current.current = next.frame;
      currentReceivedAt.current = next.receivedAt;
      options.current.instrument_id = next.frame.selection.instrument_id ?? undefined;
      setRequestedInstrumentId(next.frame.selection.instrument_id);
      setSelectionPending(false);
      setPresentation(next);
    };
    const connect = async () => {
      if (!scope.active || creationStarted) return;
      let readingCatalog = false;
      setError(null);
      try {
        readingCatalog = true;
        const nextCatalog = await loadCatalog('/sources');
        readingCatalog = false;
        if (!scope.active) return;
        setCatalog(nextCatalog);
        if (!sourceResolved.current) {
          const profile = displayOnly || nextCatalog.sources.some(item => item.display_only);
          const resolved = startupSource(nextCatalog, profile
            ? { source: null, sourceExplicit: false, instrument: '' }
            : startup.current.preferences, startup.current.search);
          options.current = resolved.options;
          setPreferenceNotice(resolved.notice);
          sourceResolved.current = true;
          setSelectionMode(resolved.options.mode);
          setRequestedInstrumentId(resolved.options.instrument_id ?? null);
        }
        const preferred = nextCatalog.sources.find(item => item.id === options.current.source_id && item.mode === options.current.mode);
        if (!preferred) throw new ApiError(`Requested source ${options.current.source_id} is unavailable. Choose another source explicitly; no substitution was made.`, 409);
        const sourceId = preferred.id;
        scope.sourceId = sourceId;
        readingCatalog = true;
        const sourceCatalog = await loadCatalog(selectedCatalogPath(sourceId));
        readingCatalog = false;
        if (!scope.active) return;
        setCatalog(previous => combineCatalog(nextCatalog, sourceCatalog, previous));
        if (options.current.mode === 'live' && !options.current.instrument_id && (displayOnly || preferred.display_only)) {
          if (!preferred.display_primary) throw new ApiError('The display source has no requested exact primary. Choose an exact market explicitly; no substitute was selected.', 409);
          options.current.instrument_id = preferred.display_primary;
          setRequestedInstrumentId(preferred.display_primary);
        }
        const requestedId = options.current.instrument_id;
        const requested = sourceCatalog.instruments.find(item => item.instrument_id === requestedId);
        const onDemandDemo = preferred.display_only && preferred.mode === 'demo' && preferred.on_demand;
        if (preferred.directory_state === 'loading' && (!requestedId || !requested) || preferred.status === 'loading' && !onDemandDemo) {
          awaitingCatalog = true;
          setConnection('Waiting for catalog');
          setPreferenceNotice('Market details are loading. No primary was substituted. You may deliberately choose an eligible exact market.');
          setSelectionPending(false);
          scheduleCatalogRefresh();
          return;
        }
        if (preferred.status !== 'ready' && !(onDemandDemo && preferred.status === 'loading')) {
          throw new ApiError(`Requested ${preferred.mode} source ${sourceId} is ${preferred.status}${preferred.reasons.length ? `: ${preferred.reasons.join('; ')}` : ''}. Choose a source explicitly; no substitution was made.`, 409);
        }
        const refusal = requestedId ? instrumentSelectionRefusal(requestedId, requested, options.current.mode) : null;
        if (refusal) throw new ApiError(refusal, 409);
        if (options.current.mode === 'live' && !requestedId) {
          const initial = initialLiveInstrument(sourceCatalog.instruments);
          if (!initial) throw new ApiError('Kraken BTC/USD spot is not verified and eligible in this catalog. Choose an exact market explicitly; no other primary was selected.', 409);
          options.current.instrument_id = initial.instrument_id;
          setRequestedInstrumentId(initial.instrument_id);
        }
        if (options.current.mode === 'live' && listingsRetiringOwner.current) {
          throw new ApiError('The previous live owner release is not confirmed. No replacement live session was created; inspect ownership before deliberate recovery.', 409);
        }
        setSelectionPending(true);
        creationStarted = true;
        setConnection('Creating exact session');
        creationTimer = window.setTimeout(() => {
          if (!scope.active || scope.sessionId) return;
          setConnection('Session creation not confirmed');
          setError('Session creation has not been confirmed after 15 seconds. The outcome is unknown; no automatic creation retry was made.');
        }, MUTATION_TIMEOUT_MS);
        // Keep creation observable: a late response still needs its server session released.
        let receivedAt = 0;
        const first = await request<Frame>('/sessions', options.current, undefined, undefined,
          value => { receivedAt = value; }, { timeoutMs: null });
        clearTimeout(creationTimer);
        scope.sessionId = first.session_id;
        if (!scope.active || reconnecting) { closeSession(first.session_id); return; }
        // Startup already loaded this exact source once; do not immediately
        // download/revalidate it again before opening the presentation stream.
        if (first.source.id !== sourceId || first.source.mode !== options.current.mode) throw new ApiError('Created session belongs to an unexpected source.', 409);
        if (options.current.instrument_id && first.selection.instrument_id !== options.current.instrument_id) {
          throw new ApiError('Created session did not preserve the requested exact primary. No substitute is displayed.', 409);
        }
        scheduleCatalogRefresh();
        if (!scope.active || reconnecting) { closeSession(first.session_id); return; }
        accept({ frame: first, receivedAt, acknowledge: false });
        setSelectionPending(false);
        const referencePresentation = first.source.display_only && first.source.mode === 'live';
        ws = new WebSocket(`${streamUrl(first.session_id)}${referencePresentation ? '&presentation=references-v1' : ''}`);
        socket.current = ws;
        armWatchdog();
        ws.onopen = () => {
          if (!scope.active || reconnecting) return;
          setConnection('Awaiting stream evidence');
          armWatchdog();
        };
        ws.onmessage = event => {
          const receivedAt = performance.now();
          if (!scope.active || reconnecting) return;
          try {
            if (typeof event.data !== 'string' || event.data.length > 2_000_000) throw new Error('Invalid or oversized presentation frame');
            const value: unknown = JSON.parse(event.data);
            const next = referencePresentation ? decodeDisplayFrame(value) : value as Frame;
            if (next.version !== '1' || next.type !== 'frame' || next.session_id !== scope.sessionId ||
              next.source.id !== scope.sourceId || next.source.mode !== options.current.mode ||
              !/^\d+$/.test(next.generation) || !/^\d+$/.test(next.frame_id)) throw new Error('Unsupported presentation frame');
            lastReceivedAt = receivedAt;
            armWatchdog();
            if (!scope.connected) {
              scope.connected = true;
              retries.current = 0;
              setConnection('Connected');
              setError(null);
            }
            pending = { frame: next, receivedAt, acknowledge: true };
            if (!renderRequest) renderRequest = requestAnimationFrame(() => {
              renderRequest = 0;
              if (pending) accept(pending);
              pending = null;
            });
          } catch (cause) { retry(errorMessage(cause)); }
        };
        ws.onerror = () => retry('Stream transport failed.');
        ws.onclose = () => retry('Stream connection lost.');
      } catch (cause) {
        if (scope.active) {
          clearTimeout(creationTimer);
          const transientDirectoryError = cause instanceof ApiError
            ? [408, 429, 500, 502, 503, 504].includes(cause.status)
            : cause instanceof TypeError || cause instanceof DOMException && cause.name === 'TimeoutError';
          // Only failed read-only discovery can retry startup. A missing session ID
          // does not prove a creation POST failed to commit.
          if (readingCatalog && !creationStarted && transientDirectoryError && startupRetries < 3) {
            setSelectionPending(true);
            setConnection('Retrying catalog');
            setError(errorMessage(cause));
            retryTimer = window.setTimeout(() => { void connect(); }, 1000 * 2 ** startupRetries++);
            return;
          }
          if (scope.sessionId) {
            closeSession(scope.sessionId);
            scope.sessionId = null;
          }
          setSelectionPending(false);
          setConnection('Selection unavailable');
          setError(errorMessage(cause));
          // Exhausted discovery, exact refusal and unknown creation outcomes
          // require deliberate recovery; none may loop automatic creation.
        }
      }
    };
    void connect();
    const pagehide = () => {
      scope.active = false;
      if (listingsPending.current?.scope === scope) {
        listingsPending.current.controller.abort();
        listingsPending.current = null;
      }
      // A cached document must not restore pixels from its retired owner.
      flushSync(() => invalidate());
      clearTimeout(retryTimer);
      clearTimeout(watchdogTimer);
      clearTimeout(catalogTimer);
      clearTimeout(creationTimer);
      ws?.close(1000, 'Document hidden');
      if (scope.sessionId) closeSession(scope.sessionId);
    };
    const pageshow = (event: PageTransitionEvent) => {
      if (event.persisted && !scope.releaseClaimed) flushSync(() => {
        setPresentation(null);
        setSelectionPending(true);
        setRevision(value => value + 1);
      });
    };
    const visibility = () => {
      if (document.visibilityState === 'visible' && scope.connected && performance.now() - lastReceivedAt >= 5000) retry('Stream evidence expired while this document was hidden.');
    };
    const directoryUpdated = () => { void refreshCatalog(false); };
    window.addEventListener('terminal-directory-updated', directoryUpdated);
    window.addEventListener('pagehide', pagehide);
    window.addEventListener('pageshow', pageshow);
    document.addEventListener('visibilitychange', visibility);
    return () => {
      scope.active = false;
      if (listingsPending.current?.scope === scope) {
        listingsPending.current.controller.abort();
        listingsPending.current = null;
      }
      invalidate();
      abort.abort();
      clearTimeout(retryTimer);
      clearTimeout(watchdogTimer);
      clearTimeout(catalogTimer);
      clearTimeout(creationTimer);
      window.removeEventListener('terminal-directory-updated', directoryUpdated);
      window.removeEventListener('pagehide', pagehide);
      window.removeEventListener('pageshow', pageshow);
      document.removeEventListener('visibilitychange', visibility);
      ws?.close(1000, 'Session replaced');
      if (socket.current === ws) socket.current = null;
      if (lifecycle.current === scope) lifecycle.current = null;
      if (scope.sessionId) closeSession(scope.sessionId);
    };
  }, [revision]);

  useEffect(() => {
    if (!presentation?.acknowledge || document.visibilityState !== 'visible') return;
    let second = 0;
    // Two frame callbacks give the committed DOM a real paint opportunity. This is not GPU completion.
    const first = requestAnimationFrame(() => {
      second = requestAnimationFrame(() => {
        const ws = socket.current;
        if (ws?.readyState === WebSocket.OPEN && current.current?.session_id === presentation.frame.session_id) {
          ws.send(JSON.stringify({ type: 'ack', frame_id: presentation.frame.frame_id,
            browser_receive_to_paint_ms: performance.now() - presentation.receivedAt }));
        }
      });
    });
    return () => { cancelAnimationFrame(first); cancelAnimationFrame(second); };
  }, [presentation]);

  useEffect(() => {
    if (!presentation) return;
    const frame = presentation.frame;
    if (!frame.source.display_only || frame.source.mode !== 'live' || frame.budget?.state !== 'open') return;
    const remaining = presentation.receivedAt + frame.budget.remaining_seconds * 1000 - performance.now();
    const timer = window.setTimeout(() => setAvailabilityNow(performance.now()), Math.max(0, Math.ceil(remaining)) + 1);
    return () => clearTimeout(timer);
  }, [presentation]);

  const mutate = useCallback(async (path: string, payload: Record<string, unknown>, signal?: AbortSignal): Promise<Frame | null> => {
    const active = current.current;
    const scope = lifecycle.current;
    if (!active || !scope?.active || !scope.connected || actionPending.current) return null;
    const operation: Mutation = { scope, controller: new AbortController(), deferred: null,
      ...(path === '/subscriptions' ? { instrumentId: payload.instrument_id as string } : {}) };
    actionPending.current = operation;
    setBusy(true);
    setError(null);
    if (operation.instrumentId) {
      options.current.instrument_id = operation.instrumentId;
      for (const controller of queries.current.values()) controller.abort();
      queries.current.clear();
      // User intent is the cutover, not the HTTP receipt. Commit the empty
      // presentation before issuing the mutation or allowing another paint.
      flushSync(() => {
        setSelectionPending(true);
        setRequestedInstrumentId(operation.instrumentId!);
        setPresentation(null);
      });
    }
    const deadline = AbortSignal.timeout(MUTATION_TIMEOUT_MS);
    const ownedSignal = AbortSignal.any([operation.controller.signal, deadline, ...(signal ? [signal] : [])]);
    try {
      let receivedAt = 0;
      const next = await request<Frame>(path, { session_id: active.session_id, generation: active.generation, ...payload },
        ownedSignal, undefined, value => { receivedAt = value; });
      if (ownedSignal.aborted || actionPending.current !== operation || !scope.active || current.current?.session_id !== active.session_id) return null;
      if (next.session_id !== active.session_id ||
        operation.instrumentId && next.selection.instrument_id !== operation.instrumentId ||
        path === '/display/watch' && (next.source.id !== active.source.id || next.source.mode !== active.source.mode ||
          next.selection.instrument_id !== active.selection.instrument_id)) {
        throw new ApiError('Mutation response did not preserve the requested exact primary. No substitute is displayed.', 409);
      }
      const prior = current.current;
      if (BigInt(next.generation) < BigInt(prior.generation) ||
        (next.generation === prior.generation && BigInt(next.frame_id) < BigInt(prior.frame_id))) return null;
      current.current = next;
      currentReceivedAt.current = receivedAt;
      options.current.instrument_id = next.selection.instrument_id ?? undefined;
      setRequestedInstrumentId(next.selection.instrument_id);
      setPresentation({ frame: next, receivedAt, acknowledge: false });
      return next;
    } catch (cause) {
      if (actionPending.current === operation && scope.active && !operation.controller.signal.aborted && !signal?.aborted) {
        setError(deadline.aborted
          ? `Mutation response timed out after ${MUTATION_TIMEOUT_MS / 1000} seconds. Outcome is ambiguous: the server may have committed it. Inspect current selection, replay or paper run state before any deliberate retry. No automatic retry or session replacement was made.`
          : errorMessage(cause));
      }
      return null;
    } finally {
      if (actionPending.current === operation) {
        const deferred = operation.deferred;
        const prior = current.current;
        if (deferred && scope.active && scope.connected && prior?.session_id === active.session_id &&
          (!options.current.instrument_id || deferred.frame.selection.instrument_id === options.current.instrument_id) &&
          (BigInt(deferred.frame.generation) > BigInt(prior.generation) ||
            (deferred.frame.generation === prior.generation && BigInt(deferred.frame.frame_id) >= BigInt(prior.frame_id)))) {
          current.current = deferred.frame;
          currentReceivedAt.current = deferred.receivedAt;
          options.current.instrument_id = deferred.frame.selection.instrument_id ?? undefined;
          setRequestedInstrumentId(deferred.frame.selection.instrument_id);
          setPresentation(deferred);
        }
        actionPending.current = null;
        if (operation.instrumentId) {
          // Publish a confirmed selection and run its existing preference
          // persistence effects before another document/paint can observe it.
          flushSync(() => { setBusy(false); setSelectionPending(false); });
        } else setBusy(false);
      }
    }
  }, []);

  const select = useCallback(async (instrumentId: string) => {
    if (listingsPending.current || actionPending.current || selectionPending) return;
    const candidate = catalog?.instruments.find(item => item.instrument_id === instrumentId);
    const refusal = instrumentSelectionRefusal(instrumentId, candidate, options.current.mode);
    if (refusal) {
      setError(refusal);
      return;
    }
    // Admission already owns the session, even before its first stream frame.
    // An opening/reconnecting stream must never enter no-owner recovery.
    if (lifecycle.current?.sessionId) {
      if (current.current && lifecycle.current.active && lifecycle.current.connected) {
        await mutate('/subscriptions', { instrument_id: instrumentId });
      } else {
        setError('The existing session is awaiting stream evidence. Wait for its stream before changing the exact market; no replacement session was created.');
      }
      return;
    }
    // A deliberate exact choice can recover a no-session/refused startup.
    // Unlike automatic reconnection, it never chooses another seed.
    options.current.instrument_id = instrumentId;
    retries.current = 0;
    flushSync(() => {
      setRequestedInstrumentId(instrumentId);
      setSelectionPending(true);
      setPresentation(null);
      setPreferenceNotice(null);
      setRevision(value => value + 1);
    });
  }, [catalog, mutate, selectionPending]);
  const compare = useCallback(async (instrumentId: string, enabled: boolean, scope: 'market' | 'context' = 'market') => {
    const next = await mutate('/comparisons', { instrument_id: instrumentId, enabled, scope });
    if (!next) return false;
    const ids = scope === 'market' ? next.selection.comparison_ids : next.selection.context_ids;
    return ids !== undefined && ids.includes(instrumentId) === enabled;
  }, [mutate]);
  const watch = useCallback(async (instrumentIds: string[]): Promise<boolean> => {
    const active = current.current;
    if (!active?.source.display_only || active.source.mode !== 'live') return false;
    const expected = [...instrumentIds];
    const next = await mutate('/display/watch', { instrument_ids: expected });
    const latest = current.current;
    if (!next || !lifecycle.current?.active || !lifecycle.current.connected || !latest || latest.session_id !== next.session_id) return false;
    const rows = next.monitor?.rows;
    const currentRows = latest.monitor?.rows;
    const confirmed = next.status === 'live' && latest.status === 'live' &&
      !displayBudgetReason(latest, currentReceivedAt.current, performance.now(), null) &&
      rows !== undefined && rows.length === expected.length && rows.every((row, index) => row.instrument_id === expected[index]) &&
      currentRows !== undefined && currentRows.length === expected.length && currentRows.every((row, index) => row.instrument_id === expected[index]);
    if (!confirmed) setError('The requested exact quote watch list was not confirmed. No automatic retry was made.');
    return confirmed;
  }, [mutate]);
  const refreshListings = useCallback(async (venue: string): Promise<void> => {
    if (listingsPending.current) return;
    const active = current.current;
    const scope = lifecycle.current;
    if (!active?.source.display_only || active.source.mode !== 'live' ||
      !scope?.active || !scope.connected || !scope.sessionId || !options.current.instrument_id) {
      setError('Listings refresh requires a connected display-live owner and its exact requested primary. No request was made.');
      return;
    }
    const refusal = displayBudgetReason(active, currentReceivedAt.current, performance.now(), null);
    if (refusal) { setError(refusal); return; }
    const sessionId = scope.sessionId;
    const requested = { ...options.current };
    // Stop every old callback before releasing the exact owner. Cleanup must not
    // duplicate this DELETE or interpret an unknown outcome as a new admission.
    scope.releaseClaimed = true;
    listingsRetiringOwner.current = sessionId;
    retire();
    const operation = { scope, controller: new AbortController() };
    listingsPending.current = operation;
    const deadline = AbortSignal.timeout(MUTATION_TIMEOUT_MS);
    const signal = AbortSignal.any([operation.controller.signal, deadline]);
    const owns = () => listingsPending.current === operation && lifecycle.current === scope && !operation.controller.signal.aborted;
    let stage = 'Session release';
    flushSync(() => {
      setPresentation(null);
      setBusy(true);
      setSelectionPending(true);
      setConnection('Releasing live session');
      setError(null);
    });
    try {
      // Observe release even if the user changes source while it is in flight.
      // Until confirmed, no later live admission may duplicate this owner.
      await request<unknown>(`/sessions/${encodeURIComponent(sessionId)}`, undefined, deadline, 'DELETE', undefined, { timeoutMs: null });
      scope.sessionId = null;
      if (listingsRetiringOwner.current === sessionId) listingsRetiringOwner.current = null;
      if (!owns()) return;
      stage = 'Listings refresh';
      setConnection('Refreshing listings');
      const result = await request<{ venue: string; active: number; total: number }>('/display/listings', { venue },
        signal, undefined, undefined, { timeoutMs: null });
      if (!owns()) return;
      if (result.venue !== venue || !Number.isSafeInteger(result.active) || !Number.isSafeInteger(result.total) ||
        result.active < 0 || result.total < result.active) {
        throw new ApiError('Listings refresh response did not confirm the requested venue. No replacement session was created.', 409);
      }
      // A new effect uses fresh source/catalog snapshots and server-authored
      // starters. Preserve this exact primary; startup refuses if it disappeared.
      options.current = requested;
      listingsPending.current = null;
      retries.current = 0;
      flushSync(() => {
        setBusy(false);
        setConnection('Connecting');
        setRevision(value => value + 1);
      });
    } catch (cause) {
      if (!owns()) return;
      setConnection('Listings refresh unavailable');
      setError(deadline.aborted
        ? `${stage} timed out after ${MUTATION_TIMEOUT_MS / 1000} seconds. Outcome is unknown; no automatic retry or replacement session was made.`
        : `${errorMessage(cause)} No automatic retry or replacement session was made.`);
    } finally {
      if (listingsPending.current === operation) {
        listingsPending.current = null;
        setBusy(false);
        setSelectionPending(false);
      }
    }
  }, [retire]);
  const replay = useCallback(async (action: ReplayAction, payload: Record<string, unknown> = {}) => { await mutate('/replay', { action, ...payload }); }, [mutate]);
  const resumePaper = useCallback(async (runId: string, signal: AbortSignal): Promise<Frame> => {
    const next = await mutate('/paper/resume', { run_id: runId }, signal);
    if (!next) throw new ApiError('Paper resume failed, was interrupted, or was superseded. Inspect terminal errors and native run state before retrying.', 409);
    return next;
  }, [mutate]);
  const source = useCallback((mode: Mode, sourceId: string) => {
    retire();
    sourceResolved.current = true;
    setPreferenceNotice(null);
    // Source changes discard foreign identities. Live startup resolves an exact
    // instrument from that source's own catalog before creating its session.
    options.current = { mode, source_id: sourceId };
    retries.current = 0;
    flushSync(() => {
      setSelectionMode(mode);
      setRequestedInstrumentId(null);
      setSelectionPending(true);
      setPresentation(null);
      setBusy(false);
      setConnection('Connecting');
      setRevision(value => value + 1);
    });
  }, [retire]);
  const query = useCallback(async <T extends object>(path: string, input: object, signal: AbortSignal, onReceive?: (receivedAtMs: number) => void, owner: string | AbortSignal = path, timeoutMs = 10_000): Promise<T> => {
    const active = current.current;
    if (!active || !lifecycle.current?.active || !lifecycle.current.connected || active.status === 'seeking' ||
      displayBudgetReason(active, currentReceivedAt.current, performance.now()) || actionPending.current?.instrumentId ||
      options.current.instrument_id && active.selection.instrument_id !== options.current.instrument_id) throw new ApiError('No current presentation is available for this query.', 409);
    queries.current.get(owner)?.abort();
    const controller = new AbortController();
    queries.current.set(owner, controller);
    try {
      const result = await request<T>(path, { session_id: active.session_id, generation: active.generation, ...input }, AbortSignal.any([signal, controller.signal]), undefined, onReceive, { timeoutMs });
      if (controller.signal.aborted || !lifecycle.current?.active || !lifecycle.current.connected ||
        current.current?.session_id !== active.session_id || current.current.generation !== active.generation ||
        displayBudgetReason(current.current, currentReceivedAt.current, performance.now()) ||
        options.current.instrument_id && active.selection.instrument_id !== options.current.instrument_id || ('generation' in result && result.generation !== active.generation)) {
        throw new ApiError('Response belongs to obsolete source, selection or replay evidence. Request again.', 409);
      }
      return result;
    } finally { if (queries.current.get(owner) === controller) queries.current.delete(owner); }
  }, []);
  // Durable workflow/capture ownership gets a 30s response deadline; short-lived
  // analytical queries keep their 10s bound. Neither path retries mutations.
  const workflow = useCallback(<T extends object>(path: string, input: object, signal: AbortSignal, onReceive?: (receivedAtMs: number) => void, owner?: string | AbortSignal) =>
    query<T>(path, input, signal, onReceive, owner, REQUEST_TIMEOUT_MS), [query]);
  const costs = useCallback((input: CostInput, signal: AbortSignal) => query<Costs>('/costs', input, signal), [query]);
  // Each pane owns its visualization and paint ACK; siblings must not cancel each other.
  // All owners still participate in the same lifecycle-wide abort and generation fences.
  const visualization = useCallback((input: VisualizationInput, signal: AbortSignal, onReceive?: (receivedAtMs: number) => void) => query<VisualGrid>('/visualization', input, signal, onReceive, signal), [query]);
  const acknowledgeVisualization = useCallback((view_id: string, browser_receive_to_paint_ms: number, signal: AbortSignal) => query<VisualizationAck>('/visualization/ack', { view_id, browser_receive_to_paint_ms }, signal, undefined, signal), [query]);
  const ladder = useCallback((input: LadderInput, signal: AbortSignal) => query<GroupedLadder>('/ladder', input, signal), [query]);
  const proposalRisk = useCallback((input: ProposalRiskInput, signal: AbortSignal) => query<ProposalRisk>('/proposal-risk', input, signal), [query]);

  const displayed = !selectionPending && presentation &&
    (!requestedInstrumentId || presentation.frame.selection.instrument_id === requestedInstrumentId) ? presentation : null;
  const { frame, displayAccess } = useMemo(() => {
    if (!displayed) return { frame: null, displayAccess: null };
    const now = Math.max(availabilityNow, performance.now());
    const sampled = displayed.frame;
    const budget = sampled.budget;
    const refused = displayBudgetReason(sampled, displayed.receivedAt, now);
    const displayAccess = !refused ? null : budget &&
      (budget.state !== 'open' || budget.remaining_seconds * 1000 <= Math.max(0, now - displayed.receivedAt))
      ? 'ended' as const : 'unavailable' as const;
    return { frame: displayFrame(displayed, now), displayAccess };
  }, [displayed, availabilityNow]);
  useLayoutEffect(() => {
    if (!displayAccess) return;
    for (const controller of queries.current.values()) controller.abort();
    queries.current.clear();
  }, [displayAccess]);
  return { catalog, catalogError, metadataError, preferenceNotice, frame, displayAccess,
    frameReceivedAt: displayed?.receivedAt ?? null,
    connection, error, busy, selectionPending, selectionMode, requestedInstrumentId, reconnect, select, compare, watch, refreshListings, replay,
    resumePaper, workflow, source, costs, visualization, acknowledgeVisualization, ladder, proposalRisk };
}
