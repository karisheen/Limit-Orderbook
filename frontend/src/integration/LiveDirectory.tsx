import { useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, RefObject } from 'react';
import type { Instrument, QuoteLane } from '../api';
import { label, venueLabel } from '../format';
import { selectableInstrument } from '../instrument-metadata';
import { searchPickerGroups } from '../picker-search';
import { compareDecimal, quoteAt, quoteConnected } from '../quote-model';
import { useQuoteTime } from '../useQuoteTime';
import { Icon } from '../orderflow/components/ui/Icons';
import { useNativeTerminal } from './NativeContext';
import { MarketRow } from './MarketRows';
import './live-directory.css';

const pageSize = 48;
type PriceField = 'mid' | 'spread' | 'bid' | 'ask' | 'bid_size' | 'ask_size' | 'last';
type Sort = { field: PriceField | 'market'; descending: boolean; values: Map<string, string> };

// Native legs only: no FX, stablecoin equivalence or spot/perpetual ranking.
function cohort(item: Instrument): string {
  return JSON.stringify([item.base.asset_id, item.quote.asset_id, item.market_type, item.settlement?.asset_id ?? '',
    item.inverse ?? false, item.contract_multiplier ?? '', item.contract_value_currency ?? '', item.quantity_unit]);
}

function navigateRows(event: KeyboardEvent<HTMLTableElement>) {
  if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key) || event.altKey || event.ctrlKey || event.metaKey) return;
  const target = event.target as HTMLElement;
  const action = target.closest<HTMLButtonElement>('button[data-row-action]');
  if (!action) return;
  const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>(`button[data-row-action="${action.dataset.rowAction}"]:not(:disabled)`));
  const index = buttons.indexOf(action);
  if (index < 0 || !buttons.length) return;
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : Math.max(0, Math.min(buttons.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)));
  event.preventDefault();
  buttons[next]?.focus();
}

export function LiveDirectory({ active, searchRef, onSelect }: { active: boolean; searchRef: RefObject<HTMLInputElement | null>; onSelect: () => void }) {
  const { terminal, instruments, connected, selectInstrument } = useNativeTerminal();
  const { frame, catalog } = terminal;
  const now = useQuoteTime(active);
  const [view, setView] = useState<'monitored' | 'all'>('monitored');
  const [query, setQuery] = useState('');
  const [venue, setVenue] = useState('');
  const [quote, setQuote] = useState('');
  const [market, setMarket] = useState('');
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
  useEffect(() => { setPageIndex(0); }, [query, venue, quote, market, view, scope]);
  const candidates = catalog?.instruments ?? instruments;
  const metadata = useMemo(() => candidates.map(item => ({ item, id: item.instrument_id, cohort: cohort(item), label: item.native_symbol,
    keywords: [item.instrument_id, item.venue, venueLabel(item.venue), item.base.asset_id, item.base.ticker, item.quote.asset_id, item.quote.ticker,
      item.settlement?.asset_id, item.settlement?.ticker, item.market_type].join(' ') })), [candidates]);
  const choices = useMemo(() => ({ venues: [...new Set(candidates.map(item => item.venue))].sort(),
    quotes: [...new Map(candidates.map(item => [item.quote.asset_id, item.quote])).values()],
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
  const busy = pending || terminal.busy || terminal.selectionPending;
  const sessionReady = !!frame && connected && !['loading', 'seeking', 'unavailable', 'error'].includes(frame.status);
  const removalReason = busy ? 'A market request is pending.' : !sessionReady ? 'Connect a live display session first.' : null;
  const mutationReason = removalReason ?? (!budgetActive ? 'Display budget is unavailable or expired.' : null);
  const visible = useMemo(() => {
    if (!active) return [];
    const filtered = metadata.filter(row => (view === 'all' || watched.has(row.id)) && (!venue || row.item.venue === venue) &&
      (!quote || row.item.quote.asset_id === quote) && (!market || row.item.market_type === market));
    return searchPickerGroups(filtered, query).flatMap(group => group.options).sort((a, b) => {
      const group = a.cohort.localeCompare(b.cohort);
      if (group) return group;
      if (sort.field !== 'market') {
        const left = sort.values.get(a.id), right = sort.values.get(b.id);
        if (left === undefined || right === undefined) {
          if (left !== right) return left === undefined ? 1 : -1;
        } else {
          const difference = compareDecimal(left, right);
          if (difference) return sort.descending ? -difference : difference;
        }
      }
      const identity = a.id.localeCompare(b.id);
      return sort.field === 'market' && sort.descending ? -identity : identity;
    });
  }, [active, metadata, view, watched, venue, quote, market, query, sort]);
  const pages = Math.max(1, Math.ceil(visible.length / pageSize));
  const page = Math.min(pageIndex, pages - 1);
  const pageRows = visible.slice(page * pageSize, (page + 1) * pageSize);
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
  const heading = (field: Sort['field'], name: string) => <button aria-label={`Sort by ${name}`} onClick={() => sortBy(field)}>{name}{sort.field === field && <span aria-hidden="true"> {sort.descending ? '↓' : '↑'}</span>}</button>;
  const sorted = (field: Sort['field']) => sort.field === field ? sort.descending ? 'descending' as const : 'ascending' as const : 'none' as const;
  return <section className="live-directory" aria-label="Live market monitor"
    data-frame-id={frame?.frame_id} data-session-id={frame?.session_id} data-generation={frame?.generation}>
    <div className="live-directory-toolbar">
      <div className="live-directory-views"><div className="live-view-segments" role="group" aria-label="Market directory views"><button aria-pressed={view === 'monitored'} onClick={() => setView('monitored')}>Monitored</button><button aria-pressed={view === 'all'} onClick={() => setView('all')}>Discover all</button></div><span>{watched.size} / {monitor?.limit ?? '—'} watches</span></div>
      <label className="live-search"><Icon.Search /><input ref={searchRef} type="search" aria-label="Search instruments" placeholder="Symbol, exact asset, venue…" value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'ArrowDown') { event.preventDefault(); table.current?.querySelector<HTMLButtonElement>('[data-row-action="open"]:not(:disabled)')?.focus(); } }} /></label>
      <select aria-label="Filter venue" value={venue} onChange={event => setVenue(event.target.value)}><option value="">All venues</option>{choices.venues.map(value => <option key={value} value={value}>{venueLabel(value)}</option>)}</select>
      <select aria-label="Filter quote" value={quote} onChange={event => setQuote(event.target.value)}><option value="">All quote assets</option>{choices.quotes.map(asset => <option key={asset.asset_id} value={asset.asset_id}>{asset.ticker} · {asset.asset_id}</option>)}</select>
      <select aria-label="Filter market" value={market} onChange={event => setMarket(event.target.value)}><option value="">All products</option>{choices.markets.map(value => <option key={value} value={value}>{label(value)}</option>)}</select>
    </div>
    <p className="live-directory-note"><strong>{frame ? frame.source.synthetic ? 'Synthetic live' : 'Live' : 'No admitted session'} · Display only</strong> · Prices and spreads use each row's quote asset; sizes use the labeled native unit. Sort only within matching base, quote, product and contract legs; no FX equivalence or implied opportunities. Browsing never subscribes.</p>
    {(terminal.error || terminal.catalogError || terminal.metadataError || message) && <p className="live-directory-message" role="status">{[message, terminal.error, terminal.catalogError, terminal.metadataError].filter(Boolean).join(' ')}</p>}
    {(!sessionReady || !budgetActive || !!monitor && watched.size >= monitor.limit) && <p className="live-directory-message">{!frame ? 'Discover all to choose an exact market and recover a session.' : !connected ? 'Disconnected. Values withheld; reconnect from the session controls.' : !budgetActive ? `Display budget ${budget?.state === 'open' ? 'expired' : budget?.state ?? 'unavailable'}; new requests unavailable.` : `Quote capacity reached (${monitor?.limit}). Stop monitoring a market before adding another; primary and analytical scope stay unchanged.`}</p>}
    <div className="live-table-scroll" tabIndex={0} aria-label="Native market prices">
      <table ref={table} className="live-price-table" onKeyDown={navigateRows}>
        <caption className="live-table-caption">Native quote prices and quantities. Inspect each exact row for timestamps, derivative references and independent analytical subscriptions.</caption>
        <thead><tr><th scope="col" aria-sort={sorted('market')} className="live-identity">{heading('market', 'Market')}</th><th scope="col" aria-sort={sorted('mid')}>{heading('mid', 'Mid')}</th><th scope="col" aria-sort={sorted('spread')} className="live-secondary">{heading('spread', 'Spread')}</th><th scope="col" aria-sort={sort.field === 'bid_size' ? sorted('bid_size') : sorted('bid')} className="live-secondary">{heading('bid', 'Bid')}<small>{heading('bid_size', 'Bid quantity')}</small></th><th scope="col" aria-sort={sort.field === 'ask_size' ? sorted('ask_size') : sorted('ask')} className="live-secondary">{heading('ask', 'Ask')}<small>{heading('ask_size', 'Ask quantity')}</small></th><th scope="col" aria-sort={sorted('last')} className="live-secondary">{heading('last', 'Last')}</th><th scope="col" className="live-age">State / age<small>Exchange UTC / epoch</small></th><th scope="col">Quote watch / inspect</th></tr></thead>
        <tbody>{pageRows.map((entry, index) => {
          const item = entry.item, id = entry.id;
          const primary = id === frame?.selection.instrument_id;
          const compared = frame?.selection.comparison_ids?.includes(id) ?? false;
          const context = frame?.selection.context_ids?.includes(id) ?? false;
          const isWatched = watched.has(id);
          const refusal = !selectableInstrument(item) ? `Listing ${item.status} · data ${item.data_access}` : budget?.blocked[item.venue] ?? null;
          const analyticalReason = mutationReason ?? refusal ?? (item.metadata_status !== 'verified' ? 'Analytical scope requires verified metadata.' : null);
          return <MarketRow key={id} item={item} row={currentQuote(item)} watched={isWatched} primary={primary} compared={compared} context={context} expanded={expanded === id} groupStart={index > 0 && pageRows[index - 1]?.cohort !== entry.cohort}
            disabled={busy || !!frame && (!sessionReady || !budgetActive)} watchDisabled={busy || !sessionReady || !monitor || !isWatched && (!budgetActive || !!refusal || watched.size >= monitor.limit)} refusal={refusal}
            comparisonReason={compared ? removalReason : analyticalReason ?? ((frame?.selection.comparison_ids?.length ?? 0) >= 1 ? 'Comparison capacity reached. Remove the existing comparison first.' : null)}
            contextReason={context ? removalReason : analyticalReason ?? ((frame?.selection.context_ids?.length ?? 0) >= 1 ? 'Context capacity reached. Remove the existing context first.' : null)}
            readiness={readiness.get(id)} book={frame?.book?.instrument_id === id ? frame.book : undefined} connected={connected && budgetActive && !budget?.blocked[item.venue]} receivedAt={terminal.frameReceivedAt} now={now}
            onOpen={() => { onSelect(); void selectInstrument(id); }} onInspect={() => setExpanded(expanded === id ? null : id)}
            onWatch={() => { const next = isWatched ? [...watched].filter(value => value !== id) : [...watched, id]; void requestChange(`${isWatched ? 'Stop monitoring' : 'Monitor'} ${id}`, () => terminal.watch(next)); if (isWatched && view === 'monitored') searchRef.current?.focus(); }}
            onCompare={kind => { const enabled = kind === 'market' ? !compared : !context; void requestChange(`${enabled ? 'Add' : 'Remove'} ${kind === 'market' ? 'comparison' : 'context'} ${id}`, () => terminal.compare(id, enabled, kind)); }} />;
        })}</tbody>
      </table>
      {!visible.length && <p className="live-empty">{!catalog ? 'Instrument catalog unavailable. Reconnect or inspect the session error.' : view === 'monitored' ? 'No monitored markets match. Discover all to add exact quote watches.' : 'No exact instruments match these filters.'}</p>}
    </div>
    <footer className="live-directory-footer"><span>{visible.length} markets · Select a symbol to open. Inspect for exact quotes, timestamps and book / tape scope. Order held during updates; select a heading to re-sort.</span>{pages > 1 && <nav aria-label="Instrument pages"><button aria-label="Previous instrument page" disabled={page === 0} onClick={() => setPageIndex(page - 1)}>Previous</button><span>{page + 1} / {pages}</span><button aria-label="Next instrument page" disabled={page + 1 >= pages} onClick={() => setPageIndex(page + 1)}>Next</button></nav>}</footer>
  </section>;
}
