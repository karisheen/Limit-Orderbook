import { useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, RefObject } from 'react';
import type { Instrument, QuoteLane } from '../api';
import { label, venueLabel } from '../format';
import { displayOnly } from '../display-mode';
import { quoteOnlyInstrument, quoteOnlyReason, selectableInstrument } from '../instrument-metadata';
import { buildUniverse, searchUniverse } from '../market-universe';
import { useDisplayFavorites } from '../display-favorites';
import { quoteAt, quoteConnected } from '../quote-model';
import { useQuoteTime } from '../useQuoteTime';
import { Icon } from '../orderflow/components/ui/Icons';
import { useNativeTerminal } from './NativeContext';
import { MarketRow } from './MarketRows';
import { SavedWatches } from './SavedWatches';
import { GeminiListings } from './GeminiListings';
import './live-directory.css';

const pageSize = 48;
type PriceField = 'mid' | 'spread' | 'bid' | 'ask' | 'bid_size' | 'ask_size' | 'last';
type Sort = { field: PriceField | 'market'; descending: boolean; values: Map<string, string> };

function navigateRows(event: KeyboardEvent<HTMLTableElement>, search: HTMLInputElement | null) {
  if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key) || event.altKey || event.ctrlKey || event.metaKey) return;
  const target = event.target as HTMLElement;
  const action = target.closest<HTMLButtonElement>('button[data-row-action]');
  if (!action) return;
  const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>(`button[data-row-action="${action.dataset.rowAction}"]:not(:disabled)`));
  const index = buttons.indexOf(action);
  if (index < 0 || !buttons.length) return;
  if (index === 0 && event.key === 'ArrowUp') {
    event.preventDefault(); search?.focus(); return;
  }
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : Math.max(0, Math.min(buttons.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)));
  event.preventDefault();
  buttons[next]?.focus();
}

export function LiveDirectory({ active, view, onViewChange, searchRef, onSelect }: {
  active: boolean; view: 'monitored' | 'all' | 'favorites'; onViewChange: (view: 'monitored' | 'all' | 'favorites') => void;
  searchRef: RefObject<HTMLInputElement | null>; onSelect: () => void;
}) {
  const { terminal, instruments, connected, selectInstrument } = useNativeTerminal();
  const { frame, catalog } = terminal;
  const now = useQuoteTime(active);
  const { ids: favoriteIds, toggle: toggleFavorite } = useDisplayFavorites();
  const favorites = useMemo(() => new Set(favoriteIds), [favoriteIds]);
  const [query, setQuery] = useState('');
  const [venue, setVenue] = useState('');
  const [quote, setQuote] = useState('');
  const [market, setMarket] = useState('');
  const [settlement, setSettlement] = useState('');
  const [availability, setAvailability] = useState<'' | 'available' | 'unavailable'>('');
  const [refreshVenue, setRefreshVenue] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [pageIndex, setPageIndex] = useState(0);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [sort, setSort] = useState<Sort>({ field: 'market', descending: false, values: new Map() });
  const [message, setMessage] = useState('');
  const [pending, setPending] = useState(false);
  const operation = useRef(false);
  const table = useRef<HTMLTableElement>(null);
  const scope = `${frame?.session_id ?? ''}:${frame?.source.id ?? ''}`;
  const currentScope = useRef(scope);
  currentScope.current = scope;
  useEffect(() => { setMessage(''); setPending(false); operation.current = false; setExpanded(null); }, [scope]);
  useEffect(() => { setPageIndex(0); }, [query, venue, quote, market, settlement, availability, view, scope]);
  useEffect(() => { setRefreshVenue(null); }, [active, venue]);
  const candidates = catalog?.instruments ?? instruments;
  const metadata = useMemo(() => buildUniverse(candidates), [candidates]);
  const choices = useMemo(() => ({ venues: [...new Set(candidates.map(item => item.venue))].sort(),
    quotes: [...new Map(candidates.map(item => [item.quote.asset_id, item.quote])).values()],
    settlements: [...new Map(candidates.flatMap(item => item.settlement ? [[item.settlement.asset_id, item.settlement] as const] : [])).values()],
    markets: [...new Set(candidates.map(item => item.market_type))].sort() }), [candidates]);
  const monitor = frame?.monitor;
  // Membership, not volatile prices, invalidates catalog filtering and ordering.
  const watchedKey = JSON.stringify(monitor?.rows.map(row => row.instrument_id) ?? []);
  const watched = useMemo(() => new Set<string>(JSON.parse(watchedKey)), [watchedKey]);
  const quotes = useMemo(() => new Map(monitor?.rows.map(row => [row.instrument_id, row]) ?? []), [monitor]);
  const readiness = useMemo(() => new Map(frame?.market_readiness?.map(row => [row.instrument_id, row]) ?? []), [frame?.market_readiness]);
  const budget = frame?.budget;
  const budgetActive = !!budget && budget.state === 'open' && terminal.frameReceivedAt !== null &&
    budget.remaining_seconds * 1000 > Math.max(0, now - terminal.frameReceivedAt);
  const busy = pending || refreshing || terminal.busy || terminal.selectionPending;
  const sessionReady = !!frame && connected && !['loading', 'seeking', 'unavailable', 'error'].includes(frame.status);
  const removalReason = busy ? 'A market request is pending.' : !sessionReady ? 'Connect a live display session first.' : null;
  const mutationReason = removalReason ?? (!budgetActive ? 'Display budget is unavailable or expired.' : null);
  const geminiScoped = displayOnly && catalog?.instruments.some(item => item.venue === 'gemini') &&
    (frame ? frame.source.display_only && frame.source.mode === 'live' :
      catalog?.sources.some(source => source.display_only && source.mode === 'live'));
  const blockedKey = JSON.stringify(Object.keys(budget?.blocked ?? {}).sort());
  const blocked = useMemo(() => new Set<string>(JSON.parse(blockedKey)), [blockedKey]);
  const counts = useMemo(() => {
    let monitored = 0, starred = 0;
    for (const row of metadata) {
      if (watched.has(row.id)) monitored++;
      if (favorites.has(row.id)) starred++;
    }
    return { all: metadata.length, monitored, favorites: starred };
  }, [metadata, watched, favorites]);
  const visible = useMemo(() => active ? searchUniverse(metadata, query, {
    venue, quote, market, settlement, availability,
    members: view === 'monitored' ? watched : view === 'favorites' ? favorites : null, blocked,
  }, sort) : [], [active, metadata, view, watched, favorites, blocked, venue, quote, market, settlement, availability, query, sort]);
  const pages = Math.max(1, Math.ceil(visible.length / pageSize));
  const page = Math.min(pageIndex, pages - 1);
  const pageRows = visible.slice(page * pageSize, (page + 1) * pageSize);
  const groupSizes = useMemo(() => {
    const sizes = new Map<string, number>();
    for (const entry of visible) sizes.set(entry.group, (sizes.get(entry.group) ?? 0) + 1);
    return sizes;
  }, [visible]);
  const currentQuote = (item: Instrument) => monitor ? quoteAt(quotes.get(item.instrument_id), item, monitor,
    budgetActive && quoteConnected(frame, item, connected), terminal.frameReceivedAt, now) : null;
  const sortBy = (field: Sort['field']) => {
    const values = new Map<string, string>();
    if (field !== 'market') for (const row of metadata) {
      if (!watched.has(row.id)) continue;
      const value = currentQuote(row.item)?.touch?.[field as keyof QuoteLane];
      if (value !== undefined && value !== null) values.set(row.id, value);
    }
    setSort({ field, descending: sort.field === field && !sort.descending, values });
  };
  const requestChange = async (name: string, request: () => Promise<boolean>) => {
    if (operation.current || busy || !sessionReady) return;
    const owner = scope;
    operation.current = true;
    setPending(true);
    setMessage(`${name} requested…`);
    try {
      const confirmed = await request();
      if (currentScope.current === owner) setMessage(confirmed ? `${name} confirmed. Quote freshness and analytical readiness remain independent.` : `${name} not confirmed. Inspect the service message; no automatic retry was sent.`);
    } catch (error) {
      if (currentScope.current === owner) setMessage(error instanceof Error ? error.message : `${name} failed.`);
    } finally {
      if (currentScope.current === owner) { operation.current = false; setPending(false); }
    }
  };
  const resetFilters = () => {
    setQuery(''); setVenue(''); setQuote(''); setMarket(''); setSettlement(''); setAvailability('');
    setPageIndex(0); searchRef.current?.focus();
  };
  const searchKeys = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    const buttons = table.current?.querySelectorAll<HTMLButtonElement>('button[data-row-action="open"]:not(:disabled)');
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      buttons?.[event.key === 'ArrowDown' ? 0 : buttons.length - 1]?.focus();
    } else if (event.key === 'Enter' && query.trim()) {
      event.preventDefault();
      const exact = query.trim().toLocaleLowerCase();
      const match = visible.find(row => row.id.toLocaleLowerCase() === exact) ??
        (visible.length === 1 && visible[0]?.item.native_symbol.toLocaleLowerCase() === exact ? visible[0] : undefined);
      const matchId = match?.id;
      const button = matchId && Array.from(buttons ?? []).find(button => button.dataset.instrumentId === matchId);
      if (match && quoteOnlyInstrument(match.item)) setMessage(quoteOnlyReason);
      else if (button) button.click();
      else setMessage('Choose an enabled exact market with the arrow keys, then Enter. Ambiguous symbols never select a substitute.');
    }
  };
  const refreshListings = async () => {
    if (!refreshVenue || busy) return;
    const selectedVenue = refreshVenue;
    setRefreshVenue(null); setRefreshing(true); setMessage('');
    try {
      await terminal.refreshListings(selectedVenue);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Listings refresh failed. No automatic retry was sent.');
    } finally {
      setRefreshing(false);
      searchRef.current?.focus({ preventScroll: true });
    }
  };
  const heading = (field: Sort['field'], name: string) => <button aria-label={`Sort by ${name}`} onClick={() => sortBy(field)}>{name}{sort.field === field && <span aria-hidden="true"> {sort.descending ? '↓' : '↑'}</span>}</button>;
  const sorted = (field: Sort['field']) => sort.field === field ? sort.descending ? 'descending' as const : 'ascending' as const : 'none' as const;
  return <section className="live-directory" aria-label="Live market monitor"
    data-frame-id={frame?.frame_id} data-session-id={frame?.session_id} data-generation={frame?.generation}>
    <div className="live-directory-toolbar">
      <div className="live-directory-views"><div className="live-view-segments" role="group" aria-label="Market directory views">
        <button aria-label="Discover all" aria-describedby="live-count-all" aria-pressed={view === 'all'} onClick={() => onViewChange('all')}>Discover all <span id="live-count-all" className="live-view-count">{counts.all}</span></button>
        <button aria-label="Monitored" aria-describedby="live-count-monitored" aria-pressed={view === 'monitored'} onClick={() => onViewChange('monitored')}>Monitored <span id="live-count-monitored" className="live-view-count">{counts.monitored}</span></button>
        <button aria-label="Favorites" aria-describedby="live-count-favorites" aria-pressed={view === 'favorites'} onClick={() => onViewChange('favorites')}>Favorites <span id="live-count-favorites" className="live-view-count">{counts.favorites}</span></button>
      </div><span>{watched.size} / {monitor?.limit ?? 48} watches</span></div>
      <label className="live-search"><Icon.Search /><input ref={searchRef} type="search" aria-label="Search instruments" placeholder="Symbol, exact asset, venue…" value={query} onChange={event => setQuery(event.target.value)} onKeyDown={searchKeys} /></label>
      <button aria-label="Clear search" disabled={!query} onClick={() => { setQuery(''); searchRef.current?.focus(); }}>Clear</button>
      <select aria-label="Filter venue" value={venue} onChange={event => setVenue(event.target.value)}><option value="">All venues</option>{choices.venues.map(value => <option key={value} value={value}>{venueLabel(value)}</option>)}</select>
      <select aria-label="Filter quote" value={quote} onChange={event => setQuote(event.target.value)}><option value="">All quote assets</option>{choices.quotes.map(asset => <option key={asset.asset_id} value={asset.asset_id}>{asset.ticker} · {asset.asset_id}</option>)}</select>
      <select aria-label="Filter market" value={market} onChange={event => setMarket(event.target.value)}><option value="">All products</option>{choices.markets.map(value => <option key={value} value={value}>{label(value)}</option>)}</select>
      <select aria-label="Filter settlement" value={settlement} onChange={event => setSettlement(event.target.value)}><option value="">All settlement assets</option>{choices.settlements.map(asset => <option key={asset.asset_id} value={asset.asset_id}>{asset.ticker} · {asset.asset_id}</option>)}</select>
      <select aria-label="Filter availability" value={availability} onChange={event => setAvailability(event.target.value as typeof availability)}><option value="">All availability</option><option value="available">Available listings</option><option value="unavailable">Unavailable / blocked</option></select>
      <button aria-label="Reset filters" disabled={!query && !venue && !quote && !market && !settlement && !availability} onClick={resetFilters}>Reset filters</button>
      <button aria-label="Refresh listings" disabled={!venue || busy} aria-expanded={!!refreshVenue} aria-controls="live-listing-confirmation" title={venue ? 'Explicitly refresh this venue’s native listings and reconnect the same primary' : 'Select one venue first'} onClick={() => setRefreshVenue(venue)}>Refresh listings</button>
      <SavedWatches />
      {active && venue === 'gemini' && geminiScoped && <GeminiListings key={`${scope}:${frame?.generation ?? ''}`}
        disabledReason={mutationReason ?? budget?.blocked.gemini ?? null} />}
    </div>
    {refreshVenue && <section id="live-listing-confirmation" className="live-listing-confirmation" aria-label="Confirm listings refresh">
      <strong>Refresh {venueLabel(refreshVenue)} listings?</strong>
      <p>This releases this tab’s live session. Other live tabs prevent refresh; close their sessions first. On success, reconnect the same exact primary and reset monitoring to starters and peers. Comparisons and analytical context reset. The display deadline does not renew; an unavailable primary is never replaced.</p>
      <div><button onClick={() => { void refreshListings(); }} disabled={busy}>Refresh and reconnect</button><button onClick={() => { setRefreshVenue(null); searchRef.current?.focus(); }}>Cancel refresh</button></div>
    </section>}
    <p className="live-directory-note"><strong>{frame ? frame.source.synthetic ? 'Synthetic live' : 'Live' : 'No admitted session'} · Display only</strong> · Base-ticker groups are navigation only. Native quote assets and units remain separate; price sort stays within exact economic legs, never across products or settlement assets. Availability is listing access, not feed freshness. Browsing and favorites never subscribe.</p>
    {(terminal.error || terminal.catalogError || terminal.metadataError || message) && <p className="live-directory-message" role="status">{[message, terminal.error, terminal.catalogError, terminal.metadataError].filter(Boolean).join(' ')}</p>}
    {(!sessionReady || !budgetActive || !!monitor && watched.size >= monitor.limit) && <p className="live-directory-message">{!frame ? 'Discover all to choose an exact market and recover a session.' : !connected ? 'Disconnected. Values withheld; reconnect from the session controls.' : !budgetActive ? `Display budget ${budget?.state === 'open' ? 'expired' : budget?.state ?? 'unavailable'}; new requests unavailable.` : `Quote capacity reached (${monitor?.limit}). Stop monitoring a market before adding another; primary and analytical scope stay unchanged.`}</p>}
    <div className="live-table-scroll" tabIndex={0} aria-label="Native market prices">
      <table ref={table} className="live-price-table" onKeyDown={event => navigateRows(event, searchRef.current)}>
        <caption className="live-table-caption">Native quote prices and quantities. Inspect each exact row for timestamps, derivative references and independent analytical subscriptions.</caption>
        <thead><tr><th scope="col" aria-sort={sorted('market')} className="live-identity">{heading('market', 'Market')}</th><th scope="col" aria-sort={sorted('mid')}>{heading('mid', 'Mid')}</th><th scope="col" aria-sort={sorted('spread')} className="live-secondary">{heading('spread', 'Spread')}</th><th scope="col" aria-sort={sort.field === 'bid_size' ? sorted('bid_size') : sorted('bid')} className="live-secondary">{heading('bid', 'Bid')}<small>{heading('bid_size', 'Bid quantity')}</small></th><th scope="col" aria-sort={sort.field === 'ask_size' ? sorted('ask_size') : sorted('ask')} className="live-secondary">{heading('ask', 'Ask')}<small>{heading('ask_size', 'Ask quantity')}</small></th><th scope="col" aria-sort={sorted('last')} className="live-secondary">{heading('last', 'Last')}</th><th scope="col" className="live-age">State / age<small>Exchange UTC / epoch</small></th><th scope="col">Quote watch / inspect</th></tr></thead>
        <tbody>{pageRows.map((entry, index) => {
          const item = entry.item, id = entry.id;
          const primary = id === frame?.selection.instrument_id;
          const compared = frame?.selection.comparison_ids?.includes(id) ?? false;
          const context = frame?.selection.context_ids?.includes(id) ?? false;
          const isWatched = watched.has(id);
          const quoteOnly = quoteOnlyInstrument(item);
          const refusal = !selectableInstrument(item) ? `Listing ${item.status} · data ${item.data_access}` : budget?.blocked[item.venue] ?? null;
          const watchReason = refusal ?? (quoteOnly && (item.metadata_status !== 'verified' || !item.metadata_version || item.status !== 'active') ? 'Quote monitoring requires verified active metadata.' : null);
          const analyticalReason = quoteOnly ? quoteOnlyReason : mutationReason ?? refusal ?? (item.metadata_status !== 'verified' ? 'Analytical scope requires verified metadata.' : null);
          return <MarketRow key={id} item={item} row={currentQuote(item)} watched={isWatched} primary={primary} compared={compared} context={context} favorite={favorites.has(id)} expanded={expanded === id} groupStart={index === 0 || pageRows[index - 1]?.group !== entry.group} groupSize={groupSizes.get(entry.group) ?? 1}
            disabled={quoteOnly || busy || !!frame && (!sessionReady || !budgetActive)} watchDisabled={busy || !sessionReady || !monitor || !isWatched && (!budgetActive || !!watchReason || watched.size >= monitor.limit)} refusal={watchReason}
            comparisonReason={quoteOnly ? quoteOnlyReason : compared ? removalReason : analyticalReason ?? ((frame?.selection.comparison_ids?.length ?? 0) >= 1 ? 'Comparison capacity reached. Remove the existing comparison first.' : null)}
            contextReason={quoteOnly ? quoteOnlyReason : context ? removalReason : analyticalReason ?? ((frame?.selection.context_ids?.length ?? 0) >= 1 ? 'Context capacity reached. Remove the existing context first.' : null)}
            readiness={readiness.get(id)} book={frame?.book?.instrument_id === id ? frame.book : undefined} connected={connected && budgetActive && !budget?.blocked[item.venue]} receivedAt={terminal.frameReceivedAt} now={now}
            onOpen={() => { if (quoteOnly) return; onSelect(); void selectInstrument(id); }} onInspect={() => setExpanded(expanded === id ? null : id)}
            onFavorite={() => { toggleFavorite(id); if (view === 'favorites' && favorites.has(id)) searchRef.current?.focus(); }}
            onWatch={() => { const next = isWatched ? [...watched].filter(value => value !== id) : [...watched, id]; void requestChange(`${isWatched ? 'Stop monitoring' : 'Monitor'} ${id}`, () => terminal.watch(next)); if (isWatched && view === 'monitored') searchRef.current?.focus(); }}
            onCompare={kind => { if (quoteOnly) return; const enabled = kind === 'market' ? !compared : !context; void requestChange(`${enabled ? 'Add' : 'Remove'} ${kind === 'market' ? 'comparison' : 'context'} ${id}`, () => terminal.compare(id, enabled, kind)); }} />;
        })}</tbody>
      </table>
      {!visible.length && <p className="live-empty">{!catalog ? 'Instrument catalog unavailable. Reconnect or inspect the session error.' : view === 'monitored' ? 'No monitored markets match. Discover all to add exact quote watches.' : view === 'favorites' ? 'No favorite markets match. Star exact markets in Discover all; favorites do not subscribe.' : 'No exact instruments match these filters.'}</p>}
    </div>
    <footer className="live-directory-footer"><span aria-live="polite">{visible.length} matches · {visible.length ? page * pageSize + 1 : 0}–{Math.min((page + 1) * pageSize, visible.length)} shown · 48 per page</span><span>Open selects primary · Compare requests book / tape · Sort held until reselected</span>{pages > 1 && <nav aria-label="Instrument pages"><button aria-label="Previous instrument page" disabled={page === 0} onClick={() => { setPageIndex(page - 1); table.current?.parentElement?.scrollTo({ top: 0 }); }}>Previous</button><span>{page + 1} / {pages}</span><button aria-label="Next instrument page" disabled={page + 1 >= pages} onClick={() => { setPageIndex(page + 1); table.current?.parentElement?.scrollTo({ top: 0 }); }}>Next</button></nav>}</footer>
  </section>;
}
