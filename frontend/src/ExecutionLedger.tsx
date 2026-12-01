import { useState } from 'react';
import type { ReactNode } from 'react';
import type { PaperFill, PaperOrder, PaperSnapshot, SourceClock } from './workflow-api';
import { Details, Empty, Reasons } from './WorkflowUI';
import { venueLabel } from './format';
import './execution-ledger.css';

type LedgerProps = { snapshot: PaperSnapshot; cancel?: (id: string) => void; disabled?: boolean };
type Selection = { kind: 'order' | 'fill'; id: string };

function Exact({ value }: { value: string | null | undefined }) {
  return <span className="execution-ledger-exact paper-exact">{value ?? 'Unavailable'}</span>;
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

function ConsumedQuantityMark({ quantity, fillQuantity, unit }: { quantity: string; fillQuantity: string; unit: string }) {
  // Lossy conversion is confined to this mark's geometry; exact receipt strings remain authoritative.
  const level = quantity.length <= 512 && /^\d+(?:\.\d+)?$/.test(quantity) ? Number(quantity) : NaN;
  const denominator = fillQuantity.length <= 512 && /^\d+(?:\.\d+)?$/.test(fillQuantity) ? Number(fillQuantity) : NaN;
  if (!Number.isFinite(level) || !Number.isFinite(denominator) || level <= 0 || denominator <= 0 || level > denominator) {
    return <span className="execution-ledger-mark-unavailable">Scale unavailable · exact quantity retained</span>;
  }
  // A positive ratio below floating-point or pixel resolution keeps a disclosed minimum-size mark.
  const width = Math.max(level / denominator, 0.000001) * 100;
  return <span className="execution-ledger-quantity-track" role="img" tabIndex={0}
    aria-label={`Consumed ${quantity} ${unit}; full fill ${fillQuantity} ${unit}. Approximate length only; positive marks have a one-pixel minimum.`}>
    <span className="execution-ledger-quantity-mark" style={{ width: `${width}%` }} />
  </span>;
}

function Clock({ title, at }: { title: string; at: SourceClock | null }) {
  return <div className="execution-ledger-clock"><h5>{title}</h5><dl className="execution-ledger-facts">
    <Fact label="Clock ID"><Exact value={at?.clock_id} /></Fact>
    <Fact label="Monotonic ns"><Exact value={at?.mono_ns} /></Fact>
    <Fact label="Wall ns"><Exact value={at?.wall_ns} /></Fact>
  </dl></div>;
}

function PendingCancel({ order, cancel }: { order: PaperOrder; cancel: (id: string) => void }) {
  const [reviewing, setReviewing] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  return <div className="execution-ledger-cancel" onKeyDown={event => {
    if (event.key === 'Enter') { event.preventDefault(); event.stopPropagation(); }
  }}>
    {!reviewing ? <button type="button" onClick={() => setReviewing(true)}>Cancel pending order</button> : <>
      <p>Cancel pending order <Exact value={order.order_id} /> before arrival? This records a paper command, not an exchange cancellation.</p>
      <label><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />I confirm cancellation of this pending order</label>
      <div className="execution-ledger-actions">
        <button type="button" disabled={!confirmed} onClick={() => { setReviewing(false); setConfirmed(false); cancel(order.order_id); }}>Confirm cancellation</button>
        <button type="button" onClick={() => { setReviewing(false); setConfirmed(false); }}>Keep pending order</button>
      </div>
      <p className="execution-ledger-note">Activate explicitly with a click or Space; Enter does not cancel.</p>
    </>}
  </div>;
}

function OrderReceipt({ order, fills, selectFill }: {
  order: PaperOrder; fills: PaperFill[]; selectFill: (id: string) => void;
}) {
  const linked = fills.filter(fill => fill.order_id === order.order_id && fill.run_id === order.run_id);
  return <section className="execution-ledger-receipt" aria-label="Selected order receipt">
    <h4>Order receipt · <Exact value={order.order_id} /></h4>
    <dl className="execution-ledger-facts">
      <Fact label="Run"><Exact value={order.run_id} /></Fact>
      <Fact label="Instrument"><Exact value={order.request.instrument_id} /></Fact>
      <Fact label="Request">{order.request.side} · {order.request.order_type} IOC{order.request.reduce_only ? ' · reduce only' : ''}</Fact>
      <Fact label="Requested native quantity"><Exact value={order.request.quantity} /></Fact>
      <Fact label="Limit price — native"><Exact value={order.request.limit_price} /></Fact>
      <Fact label="Native status">{order.status}</Fact>
      <Fact label="Filled native quantity"><Exact value={order.filled_quantity} /></Fact>
      <Fact label={order.status === 'partial' || order.status === 'cancelled' ? 'Cancelled remainder — native quantity' : 'Remaining native quantity'}><Exact value={order.remaining_quantity} /></Fact>
      <Fact label="Submit delivery"><Exact value={order.delivery_index} /></Fact>
    </dl>
    <Reasons reasons={order.reasons} />
    <div className="execution-ledger-clocks"><Clock title="Submitted" at={order.submitted_at} /><Clock title="Scheduled arrival" at={order.arrival_at} /></div>
    <div className="execution-ledger-actions" aria-label="Linked fills">
      {linked.length ? linked.map(fill => <button type="button" key={fill.fill_id} onClick={() => selectFill(fill.fill_id)}>Inspect linked fill {fill.fill_id}</button>) : <p className="execution-ledger-note">No linked fill in this bounded window. This is not evidence of a fill outside the window.</p>}
    </div>
  </section>;
}

function FillReceipt({ fill, snapshot, selectOrder }: { fill: PaperFill; snapshot: PaperSnapshot; selectOrder: (id: string) => void }) {
  const order = snapshot.orders.find(item => item.order_id === fill.order_id && item.run_id === fill.run_id);
  const metadata = snapshot.run?.instrument_metadata.find(item => item.instrument_id === fill.instrument_id);
  const instrument = snapshot.perpetual_positions.find(position => position.instrument_id === fill.instrument_id
    && position.venue === fill.venue && position.instrument.metadata_version === metadata?.metadata_version)?.instrument;
  const spot = snapshot.positions.find(position => position.instrument_id === fill.instrument_id && position.venue === fill.venue);
  const baseAsset = instrument?.base.asset_id ?? spot?.asset_id;
  const unit = instrument ? (instrument.quantity_unit === 'base' ? `base · ${instrument.base.asset_id}` : instrument.quantity_unit)
    : spot ? `base · ${spot.asset_id}` : 'native units (base/contract denomination unavailable)';
  const priceUnit = baseAsset ? `${fill.quote_asset_id} / ${baseAsset}` : 'native price · denomination unavailable';
  return <section className="execution-ledger-receipt" aria-label="Selected fill receipt">
    <h4>Fill receipt · <Exact value={fill.fill_id} /></h4>
    <dl className="execution-ledger-facts">
      <Fact label="Run"><Exact value={fill.run_id} /></Fact>
      <Fact label="Order"><Exact value={fill.order_id} /></Fact>
      <Fact label="Venue / instrument">{venueLabel(fill.venue)} · <Exact value={fill.instrument_id} /></Fact>
      <Fact label="Side / native quantity">{fill.side} · <Exact value={fill.quantity} /> {unit}</Fact>
      <Fact label="Notional — quote"><Exact value={fill.notional_quote} /> <Exact value={fill.quote_asset_id} /></Fact>
      <Fact label="Fee amount / asset"><Exact value={fill.fee_amount} /> <Exact value={fill.fee_asset_id} /></Fact>
      <Fact label="Fee rate — fraction"><Exact value={fill.fees.rate} /></Fact>
      <Fact label="Schedule asset"><Exact value={fill.fees.asset_id} /></Fact>
      <Fact label="Fee provenance">{fill.fees.provenance || 'Unavailable'} · {fill.fees.assumed ? 'assumed' : 'not assumed'}</Fact>
      <Fact label="Fee as-of wall ns"><Exact value={fill.fees.asof_wall_ns} /></Fact>
      <Fact label="Fill delivery"><Exact value={fill.delivery_index} /></Fact>
    </dl>
    <Clock title="Filled" at={fill.at} />
    {order ? <button type="button" onClick={() => selectOrder(order.order_id)}>Inspect linked order {order.order_id}</button> : <p className="execution-ledger-note">Linked order is unavailable in this bounded order window.</p>}
    <h5>Consumed depth — actual native levels</h5>
    <p className="execution-ledger-note">{fill.side} execution · price in {priceUnit}; quantities in {unit}. Each thin mark compares one consumed native quantity with this fill's native quantity <Exact value={fill.quantity} />, not the sum of visible levels. Length is approximate; positive subpixel values retain a one-pixel mark. Invalid display scales remain unavailable with exact strings retained.</p>
    <p className="execution-ledger-note">Price × native quantity is the execution print, not browser-computed notional. Native and base quantities are distinct; notional is supplied by the backend in {fill.quote_asset_id}. No selected-market currency substitution.</p>
    {fill.consumed_levels.length === 0 ? <Empty>No consumed levels visible in this receipt.</Empty> : <div className="execution-ledger-scroll" tabIndex={0} role="region" aria-label="Consumed native book levels">
      <table className="execution-ledger-levels"><thead><tr><th>Level</th><th>Price × native quantity</th><th>Base quantity{baseAsset ? ` · ${baseAsset}` : ' · asset unavailable'}</th><th>Notional · {fill.quote_asset_id}</th></tr></thead><tbody>
        {fill.consumed_levels.map((level, index) => <tr key={index}>
          <td data-label="Level">{index + 1}</td>
          <td data-label="Price × native quantity"><Exact value={level.price} /> × <Exact value={level.native_quantity} /><ConsumedQuantityMark quantity={level.native_quantity} fillQuantity={fill.quantity} unit={unit} /></td>
          <td data-label="Base quantity"><Exact value={level.base_quantity} /></td>
          <td data-label={`Notional · ${fill.quote_asset_id}`}><Exact value={level.notional_quote} /></td>
        </tr>)}
      </tbody></table>
    </div>}
    <p className="execution-ledger-note">{fill.consumed_levels.length} consumed levels shown; {fill.consumed_levels_omitted} consumed levels omitted (limit {snapshot.presentation.fill_levels_limit}). No projection of omitted depth.</p>
    <h5>Native book receipt</h5>
    <dl className="execution-ledger-facts">
      <Fact label="Book revision"><Exact value={fill.book_revision} /></Fact>
      <Fact label="Venue / API family"><Exact value={fill.book_key.venue} /> / <Exact value={fill.book_key.api_family} /></Fact>
      <Fact label="Book instrument"><Exact value={fill.book_key.instrument_id} /></Fact>
      <Fact label="Channel / subscribed depth">{fill.book_key.channel} / <Exact value={fill.book_key.depth} /></Fact>
      <Fact label="Source aggregation">{fill.book_key.aggregation.length ? fill.book_key.aggregation.map(([key, value], index) => <span className="execution-ledger-token" key={index}>{key}: {value}</span>) : 'None declared'}</Fact>
      <Fact label="Source session"><Exact value={fill.book_asof.session_id} /></Fact>
      <Fact label="Source ordinal / event index"><Exact value={fill.book_asof.ingest_ordinal} /> / <Exact value={fill.book_asof.event_index} /></Fact>
      <Fact label="Book clock"><Exact value={fill.book_asof.clock_id} /></Fact>
      <Fact label="Book receive monotonic ns"><Exact value={fill.book_asof.receive_mono_ns} /></Fact>
      <Fact label="Book receive wall ns"><Exact value={fill.book_asof.receive_wall_ns} /></Fact>
      <Fact label="Exchange event wall ns"><Exact value={fill.book_asof.exchange_event_wall_ns} /></Fact>
    </dl>
  </section>;
}

function Ledger({ snapshot, cancel, disabled = false }: LedgerProps) {
  const [selection, setSelection] = useState<Selection | null>(null);
  const selectedOrder = selection?.kind === 'order' ? snapshot.orders.find(order => order.order_id === selection.id) : undefined;
  const selectedFill = selection?.kind === 'fill' ? snapshot.fills.find(fill => fill.fill_id === selection.id) : undefined;
  const order = selectedOrder ?? (!selectedFill ? snapshot.orders[0] : undefined);
  const fill = selectedFill ?? (!order ? snapshot.fills[0] : undefined);
  const selectOrder = (id: string) => setSelection({ kind: 'order', id });
  const selectFill = (id: string) => setSelection({ kind: 'fill', id });
  const readOnly = snapshot.reasons.includes('archived_not_live_projection');
  const mutationDisabled = disabled || readOnly || snapshot.reasons.includes('paper_frozen') || snapshot.reasons.includes('future_commands_fork_required');
  return <section className="execution-ledger" aria-label="Execution ledger">
    <header className="execution-ledger-heading"><h3>Execution ledger</h3><span>Native IOC receipts · bounded accounting window</span></header>
    <p className="execution-ledger-note">Run <Exact value={snapshot.run?.run_id} /> · source <Exact value={snapshot.run?.source_id} /> · accounting delivery <Exact value={snapshot.delivery_index} />. Rows retain backend arrival order; market replay progress is separate.</p>
    <p className="execution-ledger-note">Quantities retain each instrument's native units. Asset IDs come from each receipt, never the current selected market. No browser valuation, VWAP, totals or inferred fills.</p>
    <div className="execution-ledger-blotters">
      <section><h4>Orders — market / marketable-limit IOC</h4>
        <p className="execution-ledger-note">{snapshot.orders.length} shown / {snapshot.presentation.orders_total} total. Showing up to {snapshot.presentation.orders_limit} orders; {snapshot.presentation.orders_omitted} omitted. IOC partial remainders cancel; they do not rest.</p>
        {snapshot.orders.length === 0 ? <Empty>No orders visible at this prefix.</Empty> : <div className="execution-ledger-scroll" tabIndex={0} role="region" aria-label="Order blotter">
          <table><thead><tr><th>Order / instrument</th><th>Request</th><th>Status / exact execution</th><th>Latency clocks / reasons / action</th></tr></thead><tbody>{snapshot.orders.map(item => <tr key={item.order_id} data-selected={order?.order_id === item.order_id}>
            <td data-label="Order / instrument"><button type="button" aria-pressed={order?.order_id === item.order_id} onClick={() => selectOrder(item.order_id)}>{item.order_id}</button><span className="execution-ledger-token">{item.request.instrument_id}</span></td>
            <td data-label="Request">{item.request.side} {item.request.order_type}<br />Quantity <Exact value={item.request.quantity} /><br />Limit <Exact value={item.request.limit_price} />{item.request.reduce_only && <span className="execution-ledger-token">Reduce only</span>}</td>
            <td data-label="Status / exact execution"><strong>{item.status}</strong><br />Filled <Exact value={item.filled_quantity} /><br />{item.status === 'partial' || item.status === 'cancelled' ? 'Cancelled remainder ' : 'Remaining '}<Exact value={item.remaining_quantity} /></td>
            <td data-label="Latency clocks / reasons / action">Submit ns <Exact value={item.submitted_at.mono_ns} /><br />Arrival ns <Exact value={item.arrival_at.mono_ns} /><Reasons reasons={item.reasons} />
              {cancel && !readOnly && item.status === 'pending' && (mutationDisabled ? <button type="button" disabled>Cancel pending order</button> : <PendingCancel key={snapshot.run?.revision} order={item} cancel={cancel} />)}
              <Details title="Exact order provenance" value={item} />
            </td>
          </tr>)}</tbody></table>
        </div>}
      </section>
      <section><h4>Fills, exact fees and consumed native book levels</h4>
        <p className="execution-ledger-note">{snapshot.fills.length} shown / {snapshot.presentation.fills_total} total. Showing up to {snapshot.presentation.fills_limit} fills; {snapshot.presentation.fills_omitted} omitted.</p>
        {snapshot.fills.length === 0 ? <Empty>No fills visible at this prefix. No passive touch-fill inference.</Empty> : <div className="execution-ledger-scroll" tabIndex={0} role="region" aria-label="Fill blotter">
          <table><thead><tr><th>Fill / order / instrument</th><th>Quantity / notional</th><th>Fee / schedule</th><th>Time / native evidence</th></tr></thead><tbody>{snapshot.fills.map(item => <tr key={item.fill_id} data-selected={fill?.fill_id === item.fill_id}>
            <td data-label="Fill / order / instrument"><button type="button" aria-pressed={fill?.fill_id === item.fill_id} onClick={() => selectFill(item.fill_id)}>{item.fill_id}</button><span className="execution-ledger-token">Order {item.order_id}</span>{venueLabel(item.venue)} · {item.instrument_id} · {item.side}</td>
            <td data-label="Quantity / notional">Native <Exact value={item.quantity} /><br />Notional <Exact value={item.notional_quote} /> {item.quote_asset_id}</td>
            <td data-label="Fee / schedule"><Exact value={item.fee_amount} /> {item.fee_asset_id}<br />Rate <Exact value={item.fees.rate} /><br />{item.fees.provenance || 'Unavailable'}<br />As-of wall ns <Exact value={item.fees.asof_wall_ns} /> · {item.fees.assumed ? 'assumed' : 'not assumed'}</td>
            <td data-label="Time / native evidence">Delivery <Exact value={item.delivery_index} /><br />Clock {item.at.clock_id}<br />ns <Exact value={item.at.mono_ns} /><Details title="Fill, fees, book reference and consumed levels" value={item} /><span>{item.consumed_levels_omitted} consumed levels omitted (limit {snapshot.presentation.fill_levels_limit}).</span></td>
          </tr>)}</tbody></table>
        </div>}
      </section>
    </div>
    <div className="execution-ledger-detail">
      {order && <OrderReceipt key={order.order_id} order={order} fills={snapshot.fills} selectFill={selectFill} />}
      {fill && <FillReceipt fill={fill} snapshot={snapshot} selectOrder={selectOrder} />}
      {!order && !fill && <p className="execution-ledger-note">Select an order or fill when a native receipt is available. No receipt is projected from current depth.</p>}
    </div>
    <details className="execution-ledger-latency"><summary>Run latency and accounting clock</summary>
      <dl className="execution-ledger-facts">
        <Fact label="Feed latency ns"><Exact value={snapshot.run?.config.feed_latency_ns} /></Fact>
        <Fact label="Decision latency ns"><Exact value={snapshot.run?.config.decision_latency_ns} /></Fact>
        <Fact label="Order latency ns"><Exact value={snapshot.run?.config.order_latency_ns} /></Fact>
      </dl>
      <p className="execution-ledger-note">Feed latency gates book availability; decision plus order latency fixes arrival. These are native run settings, not browser-measured delay. Source time governs execution.</p>
      <Clock title="Accounting prefix" at={snapshot.at} />
    </details>
  </section>;
}

export function ExecutionLedger(props: LedgerProps) {
  // Remount receipt and cancellation intent across run/source/clock or audit boundaries.
  const scope = JSON.stringify([props.snapshot.run?.run_id, props.snapshot.run?.source_id, props.snapshot.at?.clock_id, Boolean(props.cancel), props.snapshot.reasons.includes('archived_not_live_projection')]);
  return <Ledger key={scope} {...props} />;
}
