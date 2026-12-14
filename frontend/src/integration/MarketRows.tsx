import { Fragment } from 'react';
import type { Frame, Instrument, MarketReadiness, QuoteLane, QuoteRow } from '../api';
import { exact, label, timestamp, venueLabel } from '../format';
import { bookObservationDetails, channelObservation, displayedChannel } from '../market-watchlist';
import { quoteAge } from '../quote-model';
import { Icon } from '../orderflow/components/ui/Icons';
import { AssetLogo, VenueLogo } from '../orderflow/components/AssetLogo';

function LaneTimes({ lane, name }: { lane: QuoteLane | null; name: string }) {
  return <>
    <dt>{name} channel / age</dt><dd>{lane ? `${lane.channel} · ${quoteAge(lane)}` : 'Unavailable'}</dd>
    <dt>{name} exchange UTC</dt><dd>{timestamp(lane?.exchange_ns)}<small>{lane?.exchange_ns ? `${lane.exchange_ns} ns` : 'Not reported; receipt time is not exchange time'}</small></dd>
    <dt>{name} received UTC</dt><dd>{timestamp(lane?.received_wall_ns)}<small>{lane ? `${lane.received_wall_ns} ns` : 'Unavailable'}</small></dd>
  </>;
}

export function MarketRow({ item, row, watched, primary, compared, context, expanded, groupStart, disabled, watchDisabled, refusal, comparisonReason, contextReason, readiness, book, connected, receivedAt, now, onOpen, onWatch, onInspect, onCompare }: {
  item: Instrument; row: QuoteRow | null; watched: boolean; primary: boolean; compared: boolean; context: boolean;
  expanded: boolean; groupStart: boolean; disabled: boolean; watchDisabled: boolean; refusal: string | null;
  comparisonReason: string | null; contextReason: string | null; readiness: MarketReadiness | undefined;
  book: Frame['book'] | undefined; connected: boolean; receivedAt: number | null; now: number;
  onOpen: () => void; onWatch: () => void; onInspect: () => void; onCompare: (scope: 'market' | 'context') => void;
}) {
  const id = item.instrument_id;
  const touch = row?.touch;
  const reference = row?.context;
  const state = row?.state ?? (watched ? 'waiting' : 'not monitored');
  const reason = refusal ?? row?.reason;
  const quantityUnit = item.quantity_unit === 'base' ? item.base.ticker : item.quantity_unit === 'quote' ? item.quote.ticker : item.quantity_unit;
  const noMid = touch?.mid == null ? touch
    ? (touch.bid != null) !== (touch.ask != null) ? 'One-sided · no mid' : 'No midpoint reported'
    : 'Quote unavailable' : null;
  const variableTick = item.tick_size === null && item.venue === 'hyperliquid' && item.api_family === 'info' && item.metadata_status === 'verified';
  const contextSupported = item.venue === 'hyperliquid' && item.api_family === 'info' &&
    (item.market_type === 'perpetual' && item.dex_namespace === 'default' || item.market_type === 'spot' && item.dex_namespace === 'spot');
  return <Fragment>
    <tr data-market-row={id} data-quote-state={state} data-quote-epoch={row?.epoch} data-quote-received-ns={touch?.received_wall_ns}
      data-market-role={primary ? 'current' : compared ? 'comparison' : context ? 'context' : 'candidate'} data-comparison={compared} data-context={context} className={groupStart ? 'live-group-start' : undefined}>
      <th scope="row" className="live-identity">
        <button className="live-open" data-row-action="open" data-instrument-id={id} aria-label={`Open ${id}`} aria-pressed={primary} disabled={disabled || !!refusal} onClick={onOpen} title={id}>
          <strong><AssetLogo symbol={item.base.ticker} size={16} /><span className="live-symbol">{item.native_symbol}</span>{primary && <span className="live-role">Primary</span>}{compared && <span className="live-role">Compare</span>}{context && <span className="live-role">Context</span>}</strong>
          <small className="live-market-meta"><span className="live-venue"><VenueLogo venue={item.venue} size={12} />{venueLabel(item.venue)}</span><span>{label(item.market_type)}</span><span>{item.quote.ticker} quote</span>{item.settlement && <span>{item.settlement.ticker} settle</span>}</small>
        </button>
        {reason && <small className="live-row-reason" title={reason}>{reason}</small>}
      </th>
      <td className="live-mid" data-field="mid"><strong>{exact(touch?.mid)}</strong><small>{item.quote.ticker}</small>{noMid && <span className="live-mid-note">{noMid}</span>}<span className="live-narrow-state">{state} · {quoteAge(touch ?? null)}</span></td>
      <td className="live-secondary" data-field="spread">{exact(touch?.spread)}</td>
      <td className="live-secondary live-bid" data-field="bid"><span>{exact(touch?.bid)}</span><small data-field="bid_size">{exact(touch?.bid_size)} <span>{quantityUnit}</span></small></td>
      <td className="live-secondary live-ask" data-field="ask"><span>{exact(touch?.ask)}</span><small data-field="ask_size">{exact(touch?.ask_size)} <span>{quantityUnit}</span></small></td>
      <td className="live-secondary" data-field="last">{exact(touch?.last)}</td>
      <td className="live-age" data-field="state"><span>{state} · {quoteAge(touch ?? null)}</span><small>Epoch {row?.epoch ?? '—'} · {timestamp(touch?.exchange_ns)} UTC</small></td>
      <td className="live-actions">
        <button data-row-action="watch" data-market-id={id} aria-label={`${watched ? 'Stop monitoring' : 'Monitor'} ${id}`} aria-pressed={watched} disabled={watchDisabled} onClick={onWatch} title={watched ? 'Remove quote watch; keep primary and analytical scope unchanged' : 'Request quotes only; no book, tape or analytical subscription'}>{watched ? 'Monitoring' : '+ Monitor'}</button>
        <button className="live-inspect-toggle" data-row-action="inspect" data-market-id={id} aria-label={`Inspect ${id}`} aria-expanded={expanded} aria-controls={`inspect-${id}`} onClick={onInspect} title="Inspect exact market and analytical scope"><span>Inspect</span><Icon.Chevron /></button>
      </td>
    </tr>
    {expanded && <tr className="live-inspection-row" data-market-inspection={id}><td colSpan={8}>
      <section id={`inspect-${id}`} className="live-inspection" tabIndex={0} aria-label={`Exact market ${id}`}>
        <header><strong>{id}</strong><span>{state} · epoch {row?.epoch ?? '—'}</span></header>
        <div className="live-inspection-columns">
          <dl><dt>Base ticker</dt><dd>{item.base.ticker}</dd><dt>Exact base</dt><dd>{item.base.asset_id}</dd><dt>Quote ticker</dt><dd>{item.quote.ticker}</dd><dt>Exact quote</dt><dd>{item.quote.asset_id}</dd>
            <dt>Settlement ticker</dt><dd>{item.settlement?.ticker ?? 'Not declared'}</dd><dt>Settlement ID</dt><dd>{item.settlement?.asset_id ?? 'Not declared'}</dd>
            <dt>Product / API</dt><dd>{label(item.market_type)} · {item.api_family} · {item.dex_namespace ?? 'No namespace'}</dd><dt>Metadata version</dt><dd>{item.metadata_version} · {label(item.metadata_status)}</dd>
            <dt>Listing / data access</dt><dd>{item.status} · {item.data_access}</dd>
            <dt>Price tick ({item.quote.ticker})</dt><dd>{variableTick ? 'Variable · native significant-digit rule' : item.tick_size ?? 'Not declared'}</dd>
            <dt>Quantity lot ({quantityUnit})</dt><dd>{item.lot_size ?? 'Not declared'}</dd>
            <dt>Quantity unit</dt><dd>{quantityUnit}<small>Native unit: {item.quantity_unit}</small></dd>
            <dt>Contract</dt><dd>Multiplier {exact(item.contract_multiplier)} · {item.inverse === undefined ? 'inverse flag not declared' : item.inverse ? 'inverse' : 'not inverse'} · {item.contract_value_currency ?? 'no contract currency declared'}</dd>
          </dl>
          <dl><dt>Mid / spread ({item.quote.ticker})</dt><dd>{exact(touch?.mid)} / {exact(touch?.spread)}{noMid && <small>{noMid}; no midpoint inferred</small>}</dd>
            <dt>Bid / ask ({item.quote.ticker})</dt><dd>{exact(touch?.bid)} / {exact(touch?.ask)}</dd><dt>Bid / ask quantity ({quantityUnit})</dt><dd>{exact(touch?.bid_size)} / {exact(touch?.ask_size)}</dd>
            <dt>Ticker Last ({item.quote.ticker})</dt><dd>{exact(touch?.last)}<small>Venue ticker last; not an individual trade timestamp</small></dd>
            <LaneTimes lane={touch ?? null} name="Quote" />
          </dl>
          <dl><dt>Mark ({item.quote.ticker})</dt><dd data-field="mark">{exact(reference?.mark)}</dd><dt>Oracle ({item.quote.ticker})</dt><dd data-field="oracle">{exact(reference?.oracle)}</dd><dt>Index ({item.quote.ticker})</dt><dd data-field="index">{exact(reference?.index)}<small>Only a reported index; never an oracle substitute</small></dd>
            <dt>Funding (native rate)</dt><dd data-field="funding">{exact(reference?.funding)}<small>No annualization or inferred interval</small></dd><dt>Open interest (native {quantityUnit})</dt><dd data-field="open_interest">{exact(reference?.open_interest)}</dd>
            <LaneTimes lane={reference ?? null} name="Reference" />
          </dl>
        </div>
        <div className="live-scope">
          <strong>Independent analytical scope</strong>
          <span>Quote monitoring does not request book, tape or analytical context.</span>
          <div className="live-scope-actions">
            {!primary && <button data-row-action="compare" data-scope="market" data-market-id={id} aria-label={`${compared ? 'Remove' : 'Add'} comparison ${id}`} aria-pressed={compared} disabled={!!comparisonReason} title={comparisonReason ?? 'Explicit book and tape comparison request'} onClick={() => onCompare('market')}>{compared ? 'Remove comparison' : 'Add comparison'}</button>}
            {(context || contextSupported) && <button data-row-action="context" data-scope="context" data-market-id={id} aria-label={`${context ? 'Remove' : 'Add'} context ${id}`} aria-pressed={context} disabled={!!contextReason} title={contextReason ?? 'Explicit independent analytical context request'} onClick={() => onCompare('context')}>{context ? 'Remove context' : 'Add context'}</button>}
          </div>
          {!primary && comparisonReason && <small>{comparisonReason}</small>}
          {(context || contextSupported) && contextReason && <small>{contextReason}</small>}
          <p>{channelObservation(displayedChannel(readiness?.book, true, receivedAt, now), 'book', connected)}<br />{channelObservation(displayedChannel(readiness?.trades, true, receivedAt, now), 'trades', connected)}<br />{bookObservationDetails(book, readiness?.book)}</p>
          {readiness && [...new Set([...readiness.book.reasons, ...readiness.trades.reasons])].map(value => <small key={value}>{label(value)}</small>)}
        </div>
      </section>
    </td></tr>}
  </Fragment>;
}
