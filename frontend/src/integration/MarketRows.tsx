import { Fragment } from 'react';
import type { Frame, Instrument, MarketReadiness, QuoteLane, QuoteRow } from '../api';
import { exact, label, timestamp, venueLabel } from '../format';
import { quoteOnlyInstrument, quoteOnlyReason } from '../instrument-metadata';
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

export function MarketRow({ item, row, watched, primary, compared, context, favorite, expanded, groupStart, groupSize, disabled, watchDisabled, refusal, comparisonReason, contextReason, readiness, book, connected, receivedAt, now, onOpen, onWatch, onInspect, onCompare, onFavorite }: {
  item: Instrument; row: QuoteRow | null; watched: boolean; primary: boolean; compared: boolean; context: boolean; favorite: boolean;
  expanded: boolean; groupStart: boolean; groupSize: number; disabled: boolean; watchDisabled: boolean; refusal: string | null;
  comparisonReason: string | null; contextReason: string | null; readiness: MarketReadiness | undefined;
  book: Frame['book'] | undefined; connected: boolean; receivedAt: number | null; now: number;
  onOpen: () => void; onWatch: () => void; onInspect: () => void; onCompare: (scope: 'market' | 'context') => void; onFavorite: () => void;
}) {
  const id = item.instrument_id;
  const touch = row?.touch;
  const quoteOnly = quoteOnlyInstrument(item);
  const reference = quoteOnly ? null : row?.context;
  const state = row?.state ?? (watched ? 'waiting' : 'not monitored');
  const reason = refusal ?? row?.reason;
  const quantityUnit = item.quantity_unit === 'base' ? item.base.ticker : item.quantity_unit === 'quote' ? item.quote.ticker : item.quantity_unit;
  const noMid = watched && touch?.mid == null ? touch
    ? (touch.bid != null) !== (touch.ask != null) ? 'One-sided · no mid' : 'No midpoint reported'
    : 'Quote unavailable' : null;
  const variableTick = item.tick_size === null && item.venue === 'hyperliquid' && item.api_family === 'info' && item.metadata_status === 'verified';
  const contextSupported = item.venue === 'hyperliquid' && item.api_family === 'info' &&
    (item.market_type === 'perpetual' && item.dex_namespace === 'default' || item.market_type === 'spot' && item.dex_namespace === 'spot');
  const nativePerpetual = contextSupported && item.market_type === 'perpetual' && item.metadata_status === 'verified';
  const contractForm = nativePerpetual && item.settlement?.ticker === 'USDC'
    ? item.quote.ticker === 'USDC' ? 'Linear · USDC-denominated, USDC-settled'
      : item.quote.ticker === 'USDT' ? 'Quanto · USDT-denominated, USDC-settled; contract rule, no FX conversion'
        : null : null;
  return <Fragment>
    {groupStart && groupSize > 1 && <tr className="live-group-heading"><th scope="row" colSpan={8}>{item.base.ticker} <span>· {groupSize} listings</span></th></tr>}
    <tr data-market-row={id} data-quote-state={state} data-quote-epoch={row?.epoch} data-quote-received-ns={touch?.received_wall_ns}
      data-market-role={primary ? 'current' : compared ? 'comparison' : context ? 'context' : 'candidate'}>
      <th scope="row" className="live-identity">
        <button className="live-open" data-row-action="open" data-instrument-id={id} aria-label={`Open ${id}`} aria-pressed={primary} disabled={quoteOnly || disabled || !!refusal} onClick={onOpen} title={quoteOnly ? quoteOnlyReason : id} style={quoteOnly ? { opacity: 1 } : undefined}>
          <strong style={quoteOnly ? { color: 'var(--text-primary)' } : undefined}><AssetLogo symbol={item.base.ticker} size={16} /><span className="live-symbol">{item.native_symbol}{item.native_symbol.startsWith('@') && <span className="live-native-base"> · {item.base.ticker} / {item.quote.ticker}</span>}</span>{primary && <span className="live-role">Primary</span>}{compared && <span className="live-role">Compare</span>}{context && <span className="live-role">Context</span>}</strong>
          <small className="live-market-meta" title={`${venueLabel(item.venue)} · ${label(item.market_type)} · ${item.quote.ticker} quote${item.settlement ? ` · ${item.settlement.ticker} settle` : ''} · ${refusal ?? 'Available listing'}${contextSupported ? ` · Native ${item.market_type === 'perpetual' ? 'funding / reference' : 'reference'}` : ''}`}>
            <span>{item.quote.ticker} quote</span>{item.settlement && <span>{item.settlement.ticker} settle</span>}
            <span className="live-venue"><VenueLogo venue={item.venue} size={12} />{quoteOnly ? 'Coinbase US perpetual' : venueLabel(item.venue)}</span>{!quoteOnly && <span>{label(item.market_type)}</span>}
            <span className="live-listing-state" data-available={!refusal}>{refusal ? 'Unavailable' : 'Listed'}</span>{quoteOnly && <span className="live-context-cue">Quotes only</span>}{contextSupported && <span className="live-context-cue">{item.market_type === 'perpetual' ? 'Funding + ref' : 'Reference'}</span>}
          </small>
        </button>
        {reason && <small className="live-row-reason" title={reason}>{reason}</small>}
      </th>
      <td className="live-mid" data-field="mid">{watched ? <><strong>{exact(touch?.mid)}</strong><small>{item.quote.ticker}</small>{noMid && <span className="live-mid-note">{noMid}</span>}<span className="live-narrow-state">{state}{touch && ` · ${quoteAge(touch)}`}</span></> : <span className="live-unwatched">Not monitored</span>}</td>
      <td className="live-secondary" data-field="spread">{watched && exact(touch?.spread)}</td>
      <td className="live-secondary live-bid" data-field="bid"><span>{watched && exact(touch?.bid)}</span><small data-field="bid_size">{watched && !quoteOnly && <>{exact(touch?.bid_size)} <span>{quantityUnit}</span></>}</small></td>
      <td className="live-secondary live-ask" data-field="ask"><span>{watched && exact(touch?.ask)}</span><small data-field="ask_size">{watched && !quoteOnly && <>{exact(touch?.ask_size)} <span>{quantityUnit}</span></>}</small></td>
      <td className="live-secondary" data-field="last">{watched && exact(touch?.last)}</td>
      <td className="live-age" data-field="state">{watched && <><span>{state}{touch && ` · ${quoteAge(touch)}`}</span>{row && <small>Epoch {row.epoch}{touch?.exchange_ns && ` · ${timestamp(touch.exchange_ns)} UTC`}</small>}</>}</td>
      <td className="live-actions"><div className="live-row-actions">
        <button className="live-favorite" data-row-action="favorite" aria-label={`Favorite ${id}`} aria-pressed={favorite} title={favorite ? 'Remove favorite; no subscription change' : 'Favorite this exact market; no subscription request'} onClick={onFavorite}><span aria-hidden="true">{favorite ? '★' : '☆'}</span></button>
        {!quoteOnly && !primary && <button data-row-action="comparison" aria-label={`Compare ${id}`} aria-pressed={compared} disabled={!!comparisonReason} title={comparisonReason ?? 'Explicitly compare native book and tape; separate from quote monitoring'} onClick={() => onCompare('market')}><span className="live-action-label">{compared ? 'Comparing' : 'Compare'}</span><span className="live-action-icon" aria-hidden="true"><Icon.Gauge /></span></button>}
        <button data-row-action="watch" data-market-id={id} aria-label={`${watched ? 'Stop monitoring' : 'Monitor'} ${id}`} aria-pressed={watched} disabled={watchDisabled} onClick={onWatch} title={watched ? 'Stop monitoring quotes; keep primary and analytical scope unchanged' : 'Monitor quotes only; no book, tape or analytical subscription'}><span className="live-action-label">{watched ? 'Monitoring' : '+ Monitor'}</span><span className="live-action-icon" aria-hidden="true"><Icon.Pulse /></span></button>
        <button className="live-inspect-toggle" data-row-action="inspect" data-market-id={id} aria-label={`Inspect ${id}`} aria-expanded={expanded} aria-controls={`inspect-${id}`} onClick={onInspect} title="Inspect exact market and analytical scope"><span>Inspect</span><Icon.Chevron /></button>
      </div></td>
    </tr>
    {expanded && <tr className="live-inspection-row" data-market-inspection={id}><td colSpan={8}>
      <section id={`inspect-${id}`} className="live-inspection" tabIndex={0} aria-label={`Exact market ${id}`}>
        <header><strong>{id}</strong><span>{watched ? `${state}${row ? ` · epoch ${row.epoch}` : ''}` : 'Not monitored · no quote watch'}</span></header>
        <div className="live-inspection-columns">
          <dl><dt>Base ticker</dt><dd>{item.base.ticker}</dd><dt>Exact base</dt><dd>{item.base.asset_id}</dd><dt>Quote ticker</dt><dd>{item.quote.ticker}</dd><dt>Exact quote</dt><dd>{item.quote.asset_id}</dd>
            <dt>Settlement ticker</dt><dd>{item.settlement?.ticker ?? 'Not declared'}</dd><dt>Settlement ID</dt><dd>{item.settlement?.asset_id ?? 'Not declared'}</dd>
            <dt>Product / API</dt><dd>{quoteOnly ? 'Coinbase US perpetual' : label(item.market_type)} · {item.api_family} · {item.dex_namespace ?? 'No namespace'}</dd><dt>Native product ID</dt><dd>{item.native_symbol}</dd><dt>Metadata version</dt><dd>{item.metadata_version} · {label(item.metadata_status)}</dd>
            <dt>Listing / data access</dt><dd>{item.status} · {item.data_access}</dd>
            <dt>Availability / quote reason</dt><dd>{reason ?? 'Available listing; no quote refusal reported'}</dd>
            <dt>Price tick ({item.quote.ticker})</dt><dd>{variableTick ? 'Variable · native significant-digit rule' : item.tick_size ?? 'Not declared'}</dd>
            {quoteOnly ? <><dt>Contract size</dt><dd>{exact(item.contract_multiplier)} {item.base.ticker} per contract<small>Economic size only; Advanced ticker quantity units are not established. No quantity conversion.</small></dd>
              <dt>Settlement / lifecycle</dt><dd>USD cash-settled · no scheduled expiry<small>CDE notices 26-28 / 26-34; the native product ID's date is not an expiry countdown.</small></dd></> : <>
              <dt>Quantity lot ({quantityUnit})</dt><dd>{item.lot_size ?? 'Not declared'}</dd>
              <dt>Quantity unit</dt><dd>{quantityUnit}<small>Native unit: {item.quantity_unit}</small></dd>
              <dt>Contract</dt><dd>{item.market_type === 'spot' ? 'Spot · derivative contract terms not applicable' : <>{contractForm ?? (item.inverse === undefined ? 'Contract form not declared' : item.inverse ? 'Inverse' : 'Non-inverse; linear / quanto form not declared')} · multiplier {exact(item.contract_multiplier)} · {item.contract_value_currency ?? 'no contract currency declared'}</>}</dd>
            </>}
          </dl>
          <dl><dt>Mid / spread ({item.quote.ticker})</dt><dd>{exact(touch?.mid)} / {exact(touch?.spread)}{noMid && <small>{noMid}; no midpoint inferred</small>}</dd>
            <dt>Bid / ask ({item.quote.ticker})</dt><dd>{exact(touch?.bid)} / {exact(touch?.ask)}</dd>
            {!quoteOnly && <><dt>Bid / ask quantity ({quantityUnit})</dt><dd>{exact(touch?.bid_size)} / {exact(touch?.ask_size)}</dd></>}
            <dt>Ticker Last ({item.quote.ticker})</dt><dd>{exact(touch?.last)}<small>Venue ticker last; not an individual trade timestamp</small></dd>
            <LaneTimes lane={touch ?? null} name="Quote" />
          </dl>
          {quoteOnly ? <dl><dt>Quotes only</dt><dd>Advanced ticker price monitoring only; primary and analytical selection are unavailable. No individual trade tape, analytical depth, derivative context or candles.</dd></dl> : <dl>
            <dt>Mark ({item.quote.ticker})</dt><dd data-field="mark">{exact(reference?.mark)}</dd><dt>Oracle ({item.quote.ticker})</dt><dd data-field="oracle">{exact(reference?.oracle)}</dd><dt>Index ({item.quote.ticker})</dt><dd data-field="index">{exact(reference?.index)}<small>Only a reported index; never an oracle substitute</small></dd>
            <dt>Funding rate (native)</dt><dd data-field="funding">{exact(reference?.funding)}<small>Exact native rate; no annualization or inferred rate interval</small></dd>
            <dt>Funding payment</dt><dd>{nativePerpetual ? 'Every 1h (documented)' : 'Not established'}<small>Exchange funding timestamp and next payment time unavailable; no countdown inferred from receipt time.</small></dd>
            <dt>Open interest ({nativePerpetual ? item.base.ticker : `native ${quantityUnit}`})</dt><dd data-field="open_interest">{exact(reference?.open_interest)}{nativePerpetual && <small>Native base quantity; not quote notional</small>}</dd>
            {contextSupported && <><dt>Day volume (native notional)</dt><dd data-field="day_notional_volume">{exact(reference?.day_notional_volume)}<small>Native dayNtlVlm · independently aged with context; no USD / USDT / USDC conversion.</small></dd></>}
            <LaneTimes lane={reference ?? null} name="Reference" />
          </dl>}
        </div>
        {!quoteOnly && <div className="live-scope">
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
        </div>}
      </section>
    </td></tr>}
  </Fragment>;
}
