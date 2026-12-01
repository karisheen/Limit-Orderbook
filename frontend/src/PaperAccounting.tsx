import type { ReactNode } from 'react';
import type { PaperSnapshot } from './workflow-api';
import { formatDisplayDecimal, venueLabel } from './format';
import type { DisplayPrecision } from './format';
import { useAnalyticalPrecision } from './integration/AnalyticalPrecision';
import { Details, Empty, Reasons } from './WorkflowUI';
import { ExecutionLedger } from './ExecutionLedger';
import './paper-accounting.css';

type AccountingProps = {
  snapshot: PaperSnapshot;
  marketDelivery?: string;
  archived?: boolean;
  cancel?: (id: string) => void;
  disabled?: boolean;
};

function Exact({ value }: { value: string | null | undefined }) {
  return <span className="paper-exact">{value == null ? 'unavailable' : value}</span>;
}

/** Presentation-only precision. The unmodified native text is always in the disclosure. */
function Projected({ value, precision }: { value: string | null | undefined; precision: DisplayPrecision }) {
  if (value == null || precision === 'exact') return <Exact value={value} />;
  return <details className="paper-number"><summary title={`Exact: ${value}`}><span className="paper-exact">{formatDisplayDecimal(value, precision)}</span><span className="paper-number-hint"> · exact</span></summary><span className="paper-number-native">Native exact: <Exact value={value} /></span></details>;
}

function Cell({ label, children }: { label: string; children: ReactNode }) {
  return <div className="paper-measure"><dt>{label}</dt><dd>{children}</dd></div>;
}

function AssetIdentity({ id, ticker }: { id: string; ticker: string }) {
  return ticker === id ? <span>{id}</span> : <details className="paper-asset"><summary>{ticker}<span className="paper-number-hint"> · asset ID</span></summary><span className="paper-number-native">{id}</span></details>;
}

export function Accounting({ snapshot, marketDelivery, archived = false, cancel, disabled = false }: AccountingProps) {
  const precision = useAnalyticalPrecision();
  const run = snapshot.run;
  const historical = archived || snapshot.reasons.includes('archived_not_live_projection');
  const accountingState = historical ? 'Archived run · historical prefix'
    : !run ? 'No configured run · no active accounting prefix'
      : snapshot.reasons.includes('paper_frozen') ? 'Frozen · last valid accounting prefix'
        : snapshot.reasons.some(reason => ['run_not_active_at_cursor', 'stale_run_reload_required', 'run_source_clock_mismatch'].includes(reason))
          ? 'Inactive run · accounting is not current' : 'Active run · native accounting prefix';
  const assetTicker = (id: string) => {
    for (const { instrument } of snapshot.perpetual_positions) {
      if (instrument.base.asset_id === id && instrument.base.ticker) return instrument.base.ticker;
      if (instrument.quote.asset_id === id && instrument.quote.ticker) return instrument.quote.ticker;
      if (instrument.settlement?.asset_id === id && instrument.settlement.ticker) return instrument.settlement.ticker;
    }
    return id;
  };
  const emptyCategories = [
    snapshot.positions.length === 0 && 'spot positions',
    snapshot.perpetual_positions.length === 0 && 'perpetual positions',
    snapshot.funding_payments.length === 0 && 'funding payments',
    snapshot.liquidations.length === 0 && 'protective liquidations',
  ].filter(Boolean);
  return <div className={`paper-accounting${historical ? ' paper-accounting--archive' : ''}`}>
    <header className="paper-accounting-head">
      <div>
        <p className="paper-eyebrow">{historical ? 'Read-only historical accounting audit' : 'Native accounting · simulation only'}</p>
        <h3>{accountingState}</h3>
        <p className="paper-accounting-lede">Orders {snapshot.orders.length} shown / {snapshot.presentation.orders_total} total · fills {snapshot.fills.length} shown / {snapshot.presentation.fills_total} total</p>
      </div>
      <div className="paper-frontiers" aria-label="Separate accounting and market frontiers">
        <div><span>Native accounting prefix</span><strong>D<Exact value={snapshot.delivery_index} /></strong></div>
        <div><span>{historical ? 'Current market envelope (not archived)' : 'Market envelope'}</span><strong>{marketDelivery == null ? 'unavailable' : <>D<Exact value={marketDelivery} /></>}</strong></div>
      </div>
    </header>
    <details className="paper-context"><summary>Exact run identity, source clocks and configuration</summary>
      <p className="paper-provenance">Run <Exact value={run?.run_id} /> · source <Exact value={run?.source_id} /> · accounting delivery <Exact value={snapshot.delivery_index} /> · clock <Exact value={snapshot.at?.clock_id} /> · monotonic ns <Exact value={snapshot.at?.mono_ns} /> · wall ns <Exact value={snapshot.at?.wall_ns} /></p>
      <p className="paper-accounting-lede">{historical ? 'This archive is not current replay or live state. No archived funds or orders enter the active run. Historical accounting is not synchronized to this market envelope.' : 'Accounting follows native source deliveries, not chart paint or browser time. Configuration intent is not available funds. Separate ordinal frontiers; a later market delivery does not settle paper funding, orders or exposure.'}</p>
      {run && <Details title="Run configuration intent, collateral, fees, risk, funding, latency and origin (not current funds)" value={run} />}
    </details>
    <Reasons reasons={snapshot.reasons} />
    {snapshot.reasons.includes('paper_frozen') && <p className="paper-notice" role="alert">PAPER FROZEN — last valid accounting prefix only: delivery {snapshot.delivery_index}. Market data may continue beyond this prefix; no skipped funding has been silently settled. Orders and cancellation are disabled. Explicitly create a new run with current inputs, or reconstruct via replay; refreshing does not resume accounting.</p>}
    {!run && <Empty>No configured paper run. Set explicit starting balances and sourced fees in the new-run form above. No current accounting funds are available.</Empty>}

    <div className={`paper-worksheet${snapshot.perpetual_positions.length > 0 ? ' paper-worksheet--perpetual' : ''}`}>
      <section className="paper-sheet paper-sheet--balances" aria-label="Native available balances">
        <div className="paper-sheet-heading"><p className="paper-eyebrow">Free · native venue/asset</p><h3>Balances at the stated accounting prefix</h3></div>
        {snapshot.balances.length === 0 ? <Empty>No balances visible at this accounting prefix. Configuration intent is not available funds.</Empty> : <div className="paper-table-scroll" tabIndex={0} role="region" aria-label="Available balances table"><table><thead><tr><th>Venue</th><th>Asset ID</th><th>Available — exact</th></tr></thead><tbody>{snapshot.balances.map(balance => <tr key={`${balance.venue}:${balance.asset_id}`}><td>{venueLabel(balance.venue)}<span className="paper-native-id">{balance.venue}</span></td><td><AssetIdentity id={balance.asset_id} ticker={assetTicker(balance.asset_id)} /></td><td><Exact value={balance.available} /></td></tr>)}</tbody></table></div>}
        <p className="caption">Free funds / settlement collateral; excludes isolated collateral. No cross-venue or cross-asset netting.</p>
      </section>

      {snapshot.perpetual_positions.length > 0 && <section className="paper-sheet paper-sheet--perps" aria-label="Isolated perpetual risk worksheet">
        <div className="paper-sheet-heading"><p className="paper-eyebrow">Isolated · one-way exposure</p><h3>Perpetual positions — isolated one-way accounting</h3></div>
        <div className="paper-table-scroll" tabIndex={0} role="region" aria-label="Perpetual position measurements"><table aria-label="Perpetual positions" className="paper-position-table"><thead><tr><th>Native exposure / collateral</th><th>Gross P&amp;L / risk</th></tr></thead><tbody>{snapshot.perpetual_positions.map(position => <tr key={`${position.venue}:${position.instrument_id}`}>
          <td><strong>{venueLabel(position.venue)} · {position.instrument.native_symbol}</strong><div className="paper-native-id">{position.venue} · {position.instrument.quantity_unit} · settlement <AssetIdentity id={position.settlement_asset_id} ticker={assetTicker(position.settlement_asset_id)} /></div><dl className="paper-measures paper-measures--grid"><Cell label="Signed native quantity"><Projected value={position.quantity} precision={precision.quantity} /> {position.instrument.quantity_unit}</Cell><Cell label="Entry · native price"><Projected value={position.entry_price} precision={precision.price} /> {assetTicker(position.instrument.quote.asset_id)} / {assetTicker(position.instrument.base.asset_id)}</Cell><Cell label="Initial margin"><Exact value={position.initial_margin} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Isolated collateral"><Exact value={position.isolated_collateral} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Trading fees paid"><Exact value={position.fees_paid} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Funding paid"><Exact value={position.funding_paid} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Liquidation penalties"><Exact value={position.liquidation_fees_paid} /> {assetTicker(position.settlement_asset_id)}</Cell></dl><Details title="Captured position metadata" value={position.instrument} /></td>
          <td><strong className={position.liquidating ? 'paper-risk-warning' : undefined}>{position.liquidating ? 'Protective liquidation / residual risk' : 'Not liquidating'}</strong><dl className="paper-measures paper-measures--grid"><Cell label="Realized · gross"><Exact value={position.realized_pnl} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Unrealized · gross"><Exact value={position.unrealized_pnl} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Adverse book proxy · native price"><Projected value={position.mark_price} precision={precision.price} /> {assetTicker(position.instrument.quote.asset_id)} / {assetTicker(position.instrument.base.asset_id)}</Cell><Cell label="Maintenance"><Exact value={position.maintenance_margin} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Equity"><Exact value={position.equity} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Debt"><Exact value={position.debt} /> {assetTicker(position.settlement_asset_id)}</Cell><Cell label="Shortfall"><Exact value={position.shortfall} /> {assetTicker(position.settlement_asset_id)}</Cell></dl><span className="paper-native-id">{position.mark_source}</span><Reasons reasons={position.reasons} /></td>
        </tr>)}</tbody></table></div>
        <details className="paper-context"><summary>Perpetual units, book proxies and accounting limitations</summary><p className="caption">Collateral, margin, fees and P&amp;L are exact in each row's settlement asset; signed quantity is in its declared native unit and entry/book-proxy prices are in the captured quote asset per base asset. No FX or quote/settlement parity is assumed. Signed quantity is native exposure, not spot inventory. Realized P&amp;L is gross; trading fees, funding and liquidation penalties are separate. Marks are conservative executable-side book proxies, not exchange marks or guaranteed liquidation prices. Null is unavailable, never zero.</p></details>
      </section>}

      {snapshot.positions.length > 0 && <section className="paper-sheet paper-sheet--spot" aria-label="Spot inventory and native P&L">
        <div className="paper-sheet-heading"><p className="paper-eyebrow">Spot · separate from collateral</p><h3>Positions and native P&amp;L</h3></div>
        <div className="paper-spot-list">{snapshot.positions.map(position => <article className="paper-spot-position" key={`${position.venue}:${position.instrument_id}`}><h4>{venueLabel(position.venue)} · {position.instrument_id}</h4><div className="paper-native-id">{position.venue} · <AssetIdentity id={position.asset_id} ticker={assetTicker(position.asset_id)} /> / <AssetIdentity id={position.quote_asset_id} ticker={assetTicker(position.quote_asset_id)} /></div><dl className="paper-measures paper-measures--grid"><Cell label={`Quantity · ${assetTicker(position.asset_id)}`}><Projected value={position.quantity} precision={precision.quantity} /></Cell><Cell label={`Cost basis · ${assetTicker(position.quote_asset_id)}`}><Exact value={position.cost_basis_quote} /></Cell><Cell label={`Realized P&L · ${assetTicker(position.quote_asset_id)}`}><Exact value={position.realized_pnl_quote} /></Cell><Cell label={`Gross bid-mark unrealized · ${assetTicker(position.quote_asset_id)}`}><Exact value={position.unrealized_pnl_quote} /></Cell><Cell label={`Bid mark · ${assetTicker(position.quote_asset_id)} / ${assetTicker(position.asset_id)}`}><Projected value={position.mark_price} precision={precision.price} /></Cell></dl><Reasons reasons={position.reasons} /></article>)}</div>
        <p className="caption">Gross best-bid marks, not net liquidation proceeds. Initial inventory cost basis can be unknown. No browser valuation or cross-asset totals.</p>
      </section>}
    </div>

    <ExecutionLedger snapshot={snapshot} cancel={historical ? undefined : cancel} disabled={disabled || historical} />

    {emptyCategories.length > 0 && <details className="paper-empty-evidence"><summary>No records at this prefix: {emptyCategories.join(' · ')}</summary>
      {snapshot.positions.length === 0 && <section aria-label="Spot inventory and native P&L"><Empty>No positions at this prefix.</Empty></section>}
      {snapshot.perpetual_positions.length === 0 && <section aria-label="Isolated perpetual risk worksheet"><Empty>No perpetual positions at this prefix.</Empty></section>}
      {snapshot.funding_payments.length === 0 && <section aria-label="Modeled funding receipts"><Empty>No funding payments at this prefix.</Empty><p className="caption">Funding window: 0 shown / {snapshot.presentation.funding_payments_total} total; limit {snapshot.presentation.funding_payments_limit}; {snapshot.presentation.funding_payments_omitted} omitted.</p></section>}
      {snapshot.liquidations.length === 0 && <section aria-label="Protective liquidation receipts"><Empty>No protective liquidations at this prefix.</Empty><p className="caption">Liquidation window: 0 shown / {snapshot.presentation.liquidations_total} total; limit {snapshot.presentation.liquidations_limit}; {snapshot.presentation.liquidations_omitted} omitted.</p></section>}
    </details>}

    {(snapshot.funding_payments.length > 0 || snapshot.liquidations.length > 0) && <div className="paper-worksheet paper-worksheet--receipts">
      {snapshot.funding_payments.length > 0 && <section className="paper-sheet paper-sheet--funding" aria-label="Modeled funding receipts">
        <div className="paper-sheet-heading"><p className="paper-eyebrow">Modeled source-time boundaries</p><h3>Funding payments — modeled source-time boundaries</h3></div>
        <div className="paper-table-scroll" tabIndex={0} role="region" aria-label="Funding payment measurements"><table aria-label="Funding payments"><thead><tr><th>Instrument / settlement</th><th>Boundary / modeled rate (fraction)</th><th>Native quantity / proxy price (quote per base)</th><th>Amount (settlement) / provenance / reasons</th></tr></thead><tbody>{snapshot.funding_payments.map((payment, index) => {
          const instrument = snapshot.perpetual_positions.find(position => position.instrument_id === payment.instrument_id)?.instrument;
          return <tr key={index}><td>{payment.instrument_id}<br /><AssetIdentity id={payment.settlement_asset_id} ticker={assetTicker(payment.settlement_asset_id)} /></td><td>wall ns <Exact value={payment.at.wall_ns} /><br />clock {payment.at.clock_id} · mono ns <Exact value={payment.at.mono_ns} /><br />Rate <Exact value={payment.rate} /> (fraction)</td><td><Projected value={payment.quantity} precision={precision.quantity} /> {instrument?.quantity_unit ?? 'native unit unavailable'}<br />Proxy <Projected value={payment.mark_price} precision={precision.price} /> {instrument ? `${assetTicker(instrument.quote.asset_id)} / ${assetTicker(instrument.base.asset_id)}` : 'price units unavailable · captured position absent'}</td><td><Exact value={payment.amount} /> {assetTicker(payment.settlement_asset_id)}<br />{payment.provenance}<Reasons reasons={payment.reasons} /></td></tr>;
        })}</tbody></table></div>
        <p className="caption">Funding window: {snapshot.funding_payments.length} shown / {snapshot.presentation.funding_payments_total} total; limit {snapshot.presentation.funding_payments_limit}; {snapshot.presentation.funding_payments_omitted} omitted.</p>
        <details className="paper-context"><summary>Modeled funding signs, units and provenance</summary><p className="caption">Modeled signed rate is a fraction, not a quoted market observation. Positive payment amount debits isolated collateral; negative credits it, in the native settlement asset. Proxy price is in the captured quote asset per base asset, never an assumed FX or quote/settlement parity. Unresolved payments remain null with reasons. No inferred exchange funding.</p></details>
      </section>}

      {snapshot.liquidations.length > 0 && <section className="paper-sheet paper-sheet--liquidations" aria-label="Protective liquidation receipts">
        <div className="paper-sheet-heading"><p className="paper-eyebrow">Observed depth · residual risk retained</p><h3>Protective liquidations — observed depth only</h3></div>
        <div className="paper-table-scroll" tabIndex={0} role="region" aria-label="Protective liquidation measurements"><table aria-label="Protective liquidations"><thead><tr><th>Instrument / settlement / time</th><th>Requested / filled / remaining native quantity</th><th>Penalty / debt / fill</th><th>Reasons</th></tr></thead><tbody>{snapshot.liquidations.map((liquidation, index) => <tr key={index}><td>{liquidation.instrument_id}<br /><AssetIdentity id={liquidation.settlement_asset_id} ticker={assetTicker(liquidation.settlement_asset_id)} /><br />wall ns <Exact value={liquidation.at.wall_ns} /><br />clock {liquidation.at.clock_id} · mono ns <Exact value={liquidation.at.mono_ns} /></td><td>{snapshot.perpetual_positions.find(position => position.instrument_id === liquidation.instrument_id)?.instrument.quantity_unit ?? 'native unit unavailable'}<br />Requested <Projected value={liquidation.requested_quantity} precision={precision.quantity} /><br />Filled <Projected value={liquidation.filled_quantity} precision={precision.quantity} /><br />Remaining <Projected value={liquidation.remaining_quantity} precision={precision.quantity} /></td><td>Penalty <Exact value={liquidation.fee_amount} /> {assetTicker(liquidation.settlement_asset_id)}<br />Debt <Exact value={liquidation.debt} /> {assetTicker(liquidation.settlement_asset_id)}<br />Fill {liquidation.fill_id ?? 'none'}</td><td><Reasons reasons={liquidation.reasons} /></td></tr>)}</tbody></table></div>
        <p className="caption">Liquidation window: {snapshot.liquidations.length} shown / {snapshot.presentation.liquidations_total} total; limit {snapshot.presentation.liquidations_limit}; {snapshot.presentation.liquidations_omitted} omitted.</p>
        <p className="caption">Residual exposure and debt are retained; partial or unavailable depth is not a completed close. Penalties exclude ordinary trading fees on the linked fill.</p>
      </section>}
    </div>}

    <details className="paper-context paper-assumptions"><summary>Native assumptions and limitations</summary><Reasons reasons={snapshot.assumptions} />{snapshot.assumptions.length === 0 && <Empty>No additional native assumptions reported at this prefix.</Empty>}</details>
  </div>;
}
