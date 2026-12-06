import { useEffect, useMemo, useRef, useState } from 'react';
import type { RefObject } from 'react';
import type { Frame } from '../api';
import { venueLabel } from '../format';
import { selectableInstrument } from '../instrument-metadata';
import { bookObservationDetails, channelObservation, displayedChannel, loadMarketPins, MarketObservationMemory, observeMarketPins, retainedChannelObservation, updateMarketPin } from '../market-watchlist';
import type { RetainedMarketObservation } from '../market-watchlist';
import { searchPickerGroups } from '../picker-search';
import { traderReason } from '../terminal-incident';
import { Empty, Panel } from '../WorkflowUI';
import { useNativeTerminal } from './NativeContext';
import { VenueDiscovery } from './VenueDiscovery';

const pageSize = 100;
type Readiness = NonNullable<Frame['market_readiness']>[number];

function useObservationNow(live: boolean): number {
  const [, tick] = useState(0);
  useEffect(() => {
    if (!live) return;
    const refresh = () => tick(value => value + 1);
    const timer = window.setInterval(refresh, 1000);
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('pageshow', refresh);
    window.addEventListener('focus', refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('pageshow', refresh);
      window.removeEventListener('focus', refresh);
    };
  }, [live]);
  return performance.now();
}

function ReadinessLanes({ readiness, connected, live, receivedAt, now }: {
  readiness: Readiness | undefined; connected: boolean; live: boolean; receivedAt: number | null; now: number;
}) {
  return <div className="market-readiness-lanes">
    {(['book', 'trades'] as const).map(kind => {
      const channel = displayedChannel(readiness?.[kind], live, receivedAt, now);
      const eligible = connected && channel?.eligible === true && channel.state === 'current';
      return <span key={kind} data-readiness-channel={kind} data-state={!channel ? 'not-checked' : connected ? channel.state : 'disconnected'} data-eligible={eligible} data-observation-age-ns={channel?.age_ns ?? undefined} className={eligible ? 'positive' : 'warning'}>{channelObservation(channel, kind, connected)}</span>;
    })}
    {readiness && [...new Set([...readiness.book.reasons, ...readiness.trades.reasons].map(traderReason))].map(reason => <small key={reason}>{reason}</small>)}
  </div>;
}

function HistoricalReadinessLanes({ observation, now }: { observation: RetainedMarketObservation | undefined; now: number }) {
  return <div className="market-readiness-lanes">
    <small>{observation ? 'Not subscribed now / previously observed in this session' : 'Not checked this session / no retained observation'}</small>
    {(['book', 'trades'] as const).map(kind => <span key={kind} data-readiness-channel={kind} data-state={observation ? 'historical' : 'not-checked'} data-eligible={false} className="warning">{retainedChannelObservation(observation?.[kind], kind, now)}</span>)}
  </div>;
}

/** Only already admitted lanes; rendering this band never acquires data. */
export function MarketReadinessBand() {
  const { terminal, connected } = useNativeTerminal();
  const { frame } = terminal;
  const now = useObservationNow(frame?.source.mode === 'live');
  if (!frame || frame.source.mode !== 'live') return null;
  const ids = [...new Set([frame.selection.instrument_id, ...(frame.selection.comparison_ids ?? [])].filter((id): id is string => !!id))];
  return <section className="market-readiness-band" aria-label="Independent market readiness">
    {ids.map(id => <div className="market-readiness-lane" key={id} data-readiness-instrument-id={id}>
      <strong>{id === frame.selection.instrument_id ? 'Primary' : 'Comparison'} · {id}</strong>
      <ReadinessLanes readiness={frame.market_readiness?.find(row => row.instrument_id === id)} connected={connected} live receivedAt={terminal.frameReceivedAt} now={now} />
    </div>)}
  </section>;
}

export function MarketDirectory({ searchRef, onSelect, active }: { searchRef: RefObject<HTMLInputElement | null>; onSelect: () => void; active: boolean }) {
  const { terminal, instruments, connected, selectInstrument } = useNativeTerminal();
  const { catalog, frame } = terminal;
  const observationLive = frame?.source.mode === 'live';
  const now = useObservationNow(active && observationLive);
  const observationMemory = useRef<MarketObservationMemory | null>(null);
  if (observationMemory.current === null) observationMemory.current = new MarketObservationMemory();
  useEffect(() => {
    observationMemory.current!.observe(frame, terminal.frameReceivedAt);
  }, [frame, terminal.frameReceivedAt]);
  // Discovery remains available before a session has admitted metadata.
  const candidates = catalog?.instruments ?? instruments;
  const [pins, setPins] = useState(loadMarketPins);
  const [storageError, setStorageError] = useState(false);
  useEffect(() => observeMarketPins(setPins), []);
  // Until the trader chooses a view, open a recorded source on its own exact
  // catalog rather than on a pin that may not exist in that recording.
  const [chosenView, setChosenView] = useState<'pinned' | 'all' | null>(null);
  const view = chosenView ?? (frame?.source.mode === 'demo' || frame?.source.mode === 'replay' ? 'all' : 'pinned');
  const [query, setQuery] = useState('');
  const [venue, setVenue] = useState('');
  const [quote, setQuote] = useState('');
  const [market, setMarket] = useState('');
  const [pageIndex, setPageIndex] = useState(0);
  const [operations, setOperations] = useState<Record<string, { pending: boolean; message: string }>>({});
  const pending = useRef(new Set<string>());
  const scope = `${frame?.session_id ?? ''}:${frame?.generation ?? ''}`;
  const currentScope = useRef(scope);
  currentScope.current = scope;
  useEffect(() => { setOperations({}); pending.current.clear(); }, [scope]);
  const pinSet = useMemo(() => new Set(pins), [pins]);
  const byId = useMemo(() => new Map(active ? candidates.map(item => [item.instrument_id, item] as const) : []), [active, candidates]);
  const readiness = useMemo(() => new Map(active ? frame?.market_readiness?.map(item => [item.instrument_id, item]) ?? [] : []), [active, frame?.market_readiness]);
  // Only admitted lanes are examined per frame/tick. Ages do not invalidate the catalog ranking.
  const qualifiedIds = JSON.stringify(connected ? [...readiness.values()].filter(row =>
    (['book', 'trades'] as const).some(kind => {
      const channel = displayedChannel(row[kind], observationLive, terminal.frameReceivedAt, now);
      return channel?.eligible && channel.state === 'current';
    })).map(row => row.instrument_id).sort() : []);
  const choices = useMemo(() => ({
    venues: [...new Set([...byId.values()].map(item => item.venue))].sort(),
    quotes: [...new Map([...byId.values()].map(item => [item.quote.asset_id, item.quote])).values()],
    markets: [...new Set([...byId.values()].map(item => item.market_type))],
    cohorts: [...new Map([...byId.values()].map(item => [JSON.stringify([item.quote.asset_id, item.market_type]), item])).entries()],
  }), [byId]);
  const metadataRows = useMemo(() => new Map([...byId.values()].map(item => [item.instrument_id, {
    label: item.native_symbol,
    keywords: [item.instrument_id, item.venue, venueLabel(item.venue), item.base.ticker, item.quote.ticker, item.settlement?.ticker, item.market_type].join(' '),
    id: item.instrument_id, item,
  }])), [byId]);
  const searchedIds = useMemo(() => {
    if (!active) return [];
    const ids = view === 'pinned' ? pins : [...byId.keys()];
    const rows = ids.flatMap(id => {
      const row = metadataRows.get(id);
      const item = row?.item;
      if ((venue && item?.venue !== venue) || (quote && item?.quote.asset_id !== quote) || (market && item?.market_type !== market)) return [];
      return [row ?? { label: id, keywords: id, id, item: undefined }];
    });
    return searchPickerGroups(rows, query).flatMap(group => group.options.map(row => row.id));
  }, [active, view, pins, byId, metadataRows, venue, quote, market, query]);
  const filtered = useMemo(() => {
    if (!active) return [];
    const qualified = new Set<string>(JSON.parse(qualifiedIds));
    const rank = (id: string) => (qualified.has(id) ? 2 : 0) + (pinSet.has(id) ? 1 : 0);
    return [...searchedIds].sort((a, b) => rank(b) - rank(a));
  }, [active, searchedIds, qualifiedIds, pinSet]);
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const page = Math.min(pageIndex, pageCount - 1);
  useEffect(() => { setPageIndex(0); }, [view, query, venue, quote, market, frame?.source.id]);
  const togglePin = (id: string) => {
    const result = updateMarketPin(id, !pinSet.has(id), pins);
    setPins(result.ids);
    setStorageError(!result.persisted);
  };
  const compare = async (id: string, enabled: boolean, comparisonScope: 'market' | 'context') => {
    const key = `${comparisonScope}:${id}`;
    if (pending.current.has(key)) return;
    const requestedScope = scope;
    pending.current.add(key);
    setOperations(previous => ({ ...previous, [key]: { pending: true, message: `${enabled ? 'Adding' : 'Removing'} ${comparisonScope === 'market' ? 'comparison' : 'context'}…` } }));
    try {
      const confirmed = await terminal.compare(id, enabled, comparisonScope);
      if (currentScope.current === requestedScope) setOperations(previous => ({ ...previous, [key]: { pending: false, message: confirmed
        ? `${comparisonScope === 'market' ? 'Comparison' : 'Context'} ${enabled ? 'request confirmed; readiness is separate.' : 'removal confirmed.'}`
        : `${comparisonScope === 'market' ? 'Comparison' : 'Context'} change not confirmed. Inspect Diagnostics; no retry was sent.` } }));
    } catch (error) {
      if (currentScope.current === requestedScope) setOperations(previous => ({ ...previous, [key]: { pending: false, message: traderReason(error instanceof Error ? error.message : 'comparison_failed') } }));
    } finally {
      if (currentScope.current === requestedScope) pending.current.delete(key);
    }
  };
  const live = terminal.selectionMode === 'live';
  return <>
    <div className="panel-toolbar" aria-label="Market directory views">
      <button aria-pressed={view === 'pinned'} onClick={() => setChosenView('pinned')}>Pinned markets</button>
      <button aria-pressed={view === 'all'} onClick={() => setChosenView('all')}>Discover all</button>
    </div>
    <label>Search instruments<input ref={searchRef} aria-label="Search instruments" aria-controls="instrument-results" placeholder="Symbol, venue, quote…" type="search" value={query} onChange={event => setQuery(event.target.value)} /></label>
    <p className="caption">{frame ? `${frame.source.label} · ${frame.source.mode}` : 'Catalog discovery · no admitted session'}. Pinning, filtering and inspection do not subscribe. Catalog metadata is not current market readiness.</p>
    {active && view === 'all' && live && <VenueDiscovery />}
    {storageError && <p role="status" className="warning">Pins remain in memory; browser storage could not save them.</p>}
    <div id="instrument-results" className="native-watchlist"><Panel title={view === 'pinned' ? 'Pinned markets' : 'Discover all'} extra={<span className="muted">{filtered.length}</span>}>
      <div className="instrument-filters">
        <select aria-label="Filter venue" value={venue} onChange={event => setVenue(event.target.value)}><option value="">All venues</option>{choices.venues.map(value => <option key={value} value={value}>{venueLabel(value)}</option>)}</select>
        <select aria-label="Filter quote" value={quote} onChange={event => setQuote(event.target.value)}><option value="">All exact quote assets</option>{choices.quotes.map(asset => <option key={asset.asset_id} value={asset.asset_id}>{asset.ticker} · {asset.asset_id}</option>)}</select>
        <select aria-label="Filter market" value={market} onChange={event => setMarket(event.target.value)}><option value="">All markets</option>{choices.markets.map(value => <option key={value}>{value}</option>)}</select>
        <label className="cohort-control">Cohort<select aria-label="Native cohort" value={quote && market ? JSON.stringify([quote, market]) : quote || market ? 'custom' : ''} onChange={event => { const [nextQuote, nextMarket] = event.target.value ? JSON.parse(event.target.value) as [string, string] : ['', '']; setQuote(nextQuote); setMarket(nextMarket); }}><option value="">All native cohorts</option>{(quote || market) && !(quote && market) && <option value="custom" disabled>Custom filters</option>}{choices.cohorts.map(([value, item]) => <option key={value} value={value}>{item.quote.ticker} · {item.market_type} · {item.quote.asset_id}</option>)}</select></label>
      </div>
      <div className="instrument-list scroll" key={JSON.stringify([frame?.source.id, view, query, venue, quote, market, page])}>
        {!filtered.length && <Empty>{!catalog ? 'Loading instrument catalog…' : view === 'pinned' ? 'No pinned identities match these filters. Discover all to find and pin markets.' : 'No exact instruments in this source catalog match these filters.'}</Empty>}
        {filtered.slice(page * pageSize, (page + 1) * pageSize).map(id => {
          const item = byId.get(id);
          const primary = id === frame?.selection.instrument_id;
          const compared = frame?.selection.comparison_ids?.includes(id) ?? false;
          const context = frame?.selection.context_ids?.includes(id) ?? false;
          const book = frame?.book?.instrument_id === id ? frame.book : null;
          const currentReadiness = readiness.get(id);
          // A selected lane without a readiness row is still pending, not departed.
          const departed = observationLive && !primary && !compared && !context && !currentReadiness;
          const historical = departed ? observationMemory.current!.get(frame, id) : undefined;
          const canAttempt = !!item && selectableInstrument(item) && item.data_access !== 'unsupported';
          const contextSupported = item?.venue === 'hyperliquid' && item.api_family === 'info' &&
            (item.market_type === 'perpetual' && item.dex_namespace === 'default' || item.market_type === 'spot' && item.dex_namespace === 'spot');
          return <article className="market-directory-row" key={id}>
            <button className={`instrument ${primary ? 'selected' : ''}`} title={id} data-instrument-id={id} aria-pressed={primary} disabled={!item || terminal.busy || terminal.selectionPending || (!!frame && !connected) || frame?.status === 'seeking' || (live && !canAttempt)} onClick={() => { onSelect(); void selectInstrument(id); }}>
              <span><strong>{item?.native_symbol ?? id}</strong><small>{item ? `${venueLabel(item.venue)} · ${item.api_family}` : 'Pinned identity · not listed in this catalog'}</small></span>
              <span><small>{item ? `${item.market_type} · quote ${item.quote.ticker} · settlement ${item.settlement?.ticker ?? 'not declared'}` : 'Listing and metadata unverified'}</small><small>{item ? `${item.data_access === 'blocked' ? 'Data blocked' : item.data_access === 'unsupported' ? 'Data unsupported' : selectableInstrument(item) ? 'Catalog candidate · untested unless observed below' : item.status} · ${item.metadata_status === 'verified' ? 'catalog metadata verified' : 'metadata unverified'}` : 'No substitute selected'}</small></span>
            </button>
            <small className="market-exact-id">{id}</small>
            {departed ? <HistoricalReadinessLanes observation={historical} now={now} />
              : <ReadinessLanes readiness={currentReadiness} connected={connected} live={observationLive} receivedAt={terminal.frameReceivedAt} now={now} />}
            <small>{departed ? historical?.bookDetails ?? 'No retained book mode / depth observation'
              : bookObservationDetails(book, currentReadiness?.book)}</small>
            {item && <details className="market-row-inspection"><summary>Inspect market</summary>
              <dl className="metadata"><dt>Exact product</dt><dd>{id}</dd><dt>Quote asset</dt><dd>{item.quote.asset_id}</dd><dt>Settlement asset</dt><dd>{item.settlement?.asset_id ?? 'Not declared'}</dd><dt>Metadata</dt><dd>{item.metadata_status === 'verified' ? 'Catalog metadata verified; not live readiness' : 'Unverified; streaming candidate only'}</dd><dt>Tick / lot</dt><dd>{item.tick_size ?? 'Unknown'} / {item.lot_size ?? 'Unknown'}</dd><dt>Native quantity unit</dt><dd>{item.quantity_unit}</dd><dt>Context capability</dt><dd>{contextSupported ? item.market_type === 'spot' ? 'Mid and mark; explicit admission required' : 'Mid, mark, oracle, funding and native open interest; explicit admission required' : 'No supported context declared'}</dd></dl>
            </details>}
            <div className="market-row-actions">
              <button aria-label={`${pinSet.has(id) ? 'Unpin' : 'Pin'} ${id}`} aria-pressed={pinSet.has(id)} onClick={() => togglePin(id)}>{pinSet.has(id) ? 'Unpin' : 'Pin'}</button>
              {live && !primary && <button disabled={!frame || !connected || terminal.selectionPending || operations[`market:${id}`]?.pending || (!compared && !canAttempt)} onClick={() => void compare(id, !compared, 'market')}>{compared ? 'Remove comparison' : 'Add comparison'}</button>}
              {live && (context || contextSupported) && <button disabled={!frame || !connected || terminal.selectionPending || operations[`context:${id}`]?.pending || (!context && !canAttempt)} onClick={() => void compare(id, !context, 'context')}>{context ? 'Remove context' : 'Add context'}</button>}
            </div>
            {(['market', 'context'] as const).map(kind => {
              const operation = operations[`${kind}:${id}`];
              return operation && <p key={kind} role="status">{operation.message}</p>;
            })}
          </article>;
        })}
      </div>
      {pageCount > 1 && <nav className="panel-toolbar" aria-label="Instrument pages"><button aria-label="Previous instrument page" disabled={page === 0} onClick={() => setPageIndex(page - 1)}>Prev</button><span>{page + 1} / {pageCount} · {pageSize}/page</span><button aria-label="Next instrument page" disabled={page + 1 >= pageCount} onClick={() => setPageIndex(page + 1)}>Next</button></nav>}
    </Panel></div>
  </>;
}
