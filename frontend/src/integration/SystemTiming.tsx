import type { Frame } from '../api';
import type { ChartPaneReceipt } from '../useChartTelemetry';
import { useNativeTerminal } from './NativeContext';
import './system-timing.css';

function duration(value: number | null | undefined, absent = 'Unavailable · no observation', upperBound = false) {
  if (value == null) return absent;
  if (upperBound) return `≤ ${value} ms`;
  if (value > 0 && value < 0.001) return '<0.001 ms';
  return `${Number(value.toFixed(3))} ms`;
}

function PaneReceipt({ pane, receipt, frame }: { pane: 'heatmap' | 'flow'; receipt: ChartPaneReceipt | null; frame: Frame | null }) {
  const sameOwner = receipt && frame && receipt.session_id === frame.session_id && receipt.generation === frame.generation
    && receipt.source_id === frame.source.id && receipt.source_mode === frame.source.mode && receipt.instrument_id === frame.selection.instrument_id;
  return <section className="sys-section sys-timing-receipt" aria-label={`${pane} last paint receipt`}>
    <h3 className="sys-heading">{pane === 'heatmap' ? 'Liquidity · heatmap pane' : 'Order flow · flow pane'}</h3>
    {!receipt ? <p className="sys-note">No successful visible paint sample retained for this pane in this document. Open its chart to obtain a sample; System does not request or paint charts.</p> : <>
      <p className="sys-note">LAST successful paint sample · not current chart evidence. {sameOwner ? 'Owner identifiers match this frame; pane clock and scope remain those logged below, not a current-scope assertion.' : 'Historical owner / generation / source / selection; do not join to this frame.'}</p>
      <dl className="sys-facts">
        <div><dt>CPU draw</dt><dd>{duration(receipt.draw_ms)}</dd></div>
        <div><dt>Browser receive → paint opportunity</dt><dd>{duration(receipt.receive_ms)}</dd></div>
        <div><dt>Chart publish → ACK upper bound</dt><dd>{duration(receipt.upper_bound_ms, 'Unavailable · no completed ACK in this receipt', true)}</dd></div>
        <div><dt>ACK error</dt><dd>{receipt.error ?? (receipt.upper_bound_ms === null ? 'No error logged; ACK completion not recorded' : 'None logged')}</dd></div>
        <div><dt>View ID</dt><dd>{receipt.view_id}</dd></div>
        <div><dt>Pane ID</dt><dd>{receipt.pane_id}</dd></div>
        <div><dt>Owner / generation</dt><dd>{receipt.session_id} / {receipt.generation}</dd></div>
        <div><dt>Instrument / source</dt><dd>{receipt.instrument_id} / {receipt.source_mode} · {receipt.source_id}</dd></div>
        <div><dt>Native clock ID</dt><dd>{receipt.clock_id}</dd></div>
        <div><dt>Time-axis source identity / scope</dt><dd>{receipt.source_identity} / {receipt.scope_id ?? 'Unavailable · no native scope ID'}</dd></div>
        <div><dt>Pane clock-scope revision</dt><dd>{receipt.clock_scope_revision}</dd></div>
      </dl>
      <details className="sys-timing-raw"><summary>Exact logged receipt</summary><p className="sys-note">draw_ms, receive_ms and upper_bound_ms are milliseconds. published_mono_ns is backend monotonic nanoseconds, not a browser clock. Frame ID/status are the owner frame observed at paint, not the chart publication ID.</p><pre>{JSON.stringify(receipt, null, 2)}</pre></details>
    </>}
  </section>;
}

// Mounted only by the active Timing tab; reads existing native evidence, never queries.
export function SystemTiming() {
  const { terminal, chartReceipts, connected } = useNativeTerminal();
  const { frame } = terminal;
  const telemetry = frame?.telemetry;
  const live = frame?.source.mode === 'live';
  return <div className="sys-timing" data-testid="system-timing">
    <section className="sys-section sys-timing-wide" aria-label="Timing evidence scope">
      <h2 className="sys-heading">Timing & lifecycle</h2>
      <p className="sys-note">Native owner observations, not exchange health. Latest durations are individual last observations, not averages, percentiles, FPS or GPU completion. No server-clock subtraction from browser time.</p>
      {frame && !connected && <p className="sys-note" role="status">Disconnected · all frame facts below are last received, not current. Retained pane receipts are historical; current chart evidence is not known.</p>}
      {!frame ? <p className="sys-note">No native frame available · {terminal.connection}. No queue or timing values can be asserted.</p> : <>
        {frame.replay ? <dl className="sys-facts">
          <div><dt>Replay delivery / total deliveries</dt><dd data-testid="system-delivery">D{frame.replay.cursor.delivery_index} / {frame.replay.total_deliveries}</dd></div>
          <div><dt>Replay status / speed</dt><dd>{frame.replay.status} / {frame.replay.speed}×</dd></div>
        </dl> : <p className="sys-note">Replay cursor unavailable for this source. Frame ID is a presentation sequence, not a delivery index, ingest ordinal or event index.</p>}
        <details className="sys-timing-raw"><summary>Exact owner, frame & replay scope</summary>
          <dl className="sys-facts">
            <div><dt>Owner / generation</dt><dd>{frame.session_id} / {frame.generation}</dd></div>
            <div><dt>Source / mode / native status</dt><dd>{frame.source.id} / {frame.source.mode} / {frame.source.status}</dd></div>
            <div><dt>Instrument</dt><dd>{frame.selection.instrument_id ?? 'Unavailable · no selection'}</dd></div>
            <div><dt>Frame ID / status</dt><dd>{frame.frame_id} / {frame.status}</dd></div>
            <div><dt>Browser connection</dt><dd>{terminal.connection}</dd></div>
            <div><dt>Frame publication · backend monotonic ns</dt><dd>{telemetry?.published_mono_ns}</dd></div>
            {frame.replay && <div><dt>Replay ingest ordinal / event index</dt><dd>{frame.replay.cursor.ordinal} / {frame.replay.cursor.event_index}</dd></div>}
          </dl>
          <p className="sys-note">These identifiers describe the received frame, not the frame or chart behind a previous ACK. Native timing samples do not carry their own generation, action or ACK frame ID; they may predate this frame and generation.</p>
          {frame.replay && <p className="sys-note">D is replay delivery admission; ordinal and event index identify its native cursor. None is the presentation frame ID or a measured reconstruction duration.</p>}
        </details>
      </>}
    </section>

    <section className="sys-section" aria-label="Owner analytical processing">
      <h3 className="sys-heading">Owner analytical work</h3>
      <p className="sys-note">Live analytical deliveries belong to this client owner. Depth at frame publication includes queued plus in-flight deliveries; highwater and overflow count are cumulative since owner initialization.</p>
      {telemetry && live ? <dl className="sys-facts">
        <div><dt>{connected ? 'Current queued + in-flight' : 'Last received queued + in-flight'}</dt><dd>{telemetry.queue_depth} deliveries</dd></div>
        <div><dt>Queue highwater</dt><dd>{telemetry.queue_highwater} deliveries</dd></div>
        <div><dt>Admission overflows · cumulative</dt><dd>{telemetry.overflows} overflows</dd></div>
        <div><dt>Last oldest-delivery queue wait</dt><dd>{duration(telemetry.queue_wait_ms)}</dd></div>
      </dl> : <p className="sys-note">Live analytical queue unavailable{frame ? ` for ${frame.source.mode}` : ' without a frame'}; initialized counters are not measured replay queue depths.</p>}
      <dl className="sys-facts"><div><dt>{live ? 'Last live observer batch duration' : 'Last replay play-loop observer step duration'}</dt><dd>{duration(telemetry?.observer_duration_ms)}</dd></div></dl>
      <p className="sys-note">{live ? 'Queue wait is sampled before processing the oldest delivery in the latest admitted batch, not current dwell. Observer duration surrounds the native worker call for that batch.' : 'Replay duration is populated around replay.step in the play loop, not every Step, Seek, Reset or reconstruction action. Paused replay can retain a previous play-loop sample.'}</p>
      <p className="sys-note">Separate population: Channels shows shared keyed subscriptions’ raw-frame queues, excluding processing in flight, with raw payload bytes and per-stream watermarks. Those queues are not this owner’s analytical queue and must not be summed into it.</p>
    </section>

    <section className="sys-section" aria-label="Frame presentation timing">
      <h3 className="sys-heading">Frame presentation & ACK</h3>
      <dl className="sys-facts">
        <div><dt>Latest browser receive → two-rAF paint opportunity</dt><dd data-testid="system-frame-paint" data-ms={telemetry?.browser_receive_to_paint_ms ?? undefined}>{duration(telemetry?.browser_receive_to_paint_ms)}</dd></div>
        <div><dt>Latest backend publish → ACK upper bound</dt><dd data-testid="system-frame-ack" data-ms={telemetry?.publish_to_ack_upper_bound_ms ?? undefined}>{duration(telemetry?.publish_to_ack_upper_bound_ms, 'Unavailable · no acknowledged sample', true)}</dd></div>
        <div><dt>Coalesced book revisions · cumulative</dt><dd>{telemetry ? `${telemetry.coalesced} revisions` : 'Unavailable · no frame'}</dd></div>
        <div><dt>Pending frame ACK evictions · cumulative</dt><dd data-testid="system-ack-expired">{telemetry ? `${telemetry.ack_expired} evictions` : 'Unavailable · no frame'}</dd></div>
      </dl>
      <p className="sys-note">Two visible animation frames offer a paint opportunity; they do not measure GPU completion. The ACK bound uses backend monotonic publication → ACK receipt. It is not one-way, exchange, chart HTTP or latest current-frame latency.</p>
      <p className="sys-note">Coalescence counts skipped selected-book revisions between presentations. ACK evictions count oldest entries removed from the bounded pending-frame map, not lost exchange events or a timeout rate. Both are owner-lifetime cumulative counters.</p>
      {telemetry && <details className="sys-timing-raw"><summary>Exact frame timing values</summary><dl className="sys-facts">
        <div><dt>browser_receive_to_paint_ms · ms</dt><dd>{telemetry.browser_receive_to_paint_ms ?? 'null · no observation'}</dd></div>
        <div><dt>publish_to_ack_upper_bound_ms · ms</dt><dd>{telemetry.publish_to_ack_upper_bound_ms ?? 'null · no observation'}</dd></div>
        <div><dt>observer_duration_ms · ms</dt><dd>{telemetry.observer_duration_ms ?? 'null · no observation'}</dd></div>
        <div><dt>queue_wait_ms · ms</dt><dd>{telemetry.queue_wait_ms ?? 'null · no observation'}</dd></div>
      </dl></details>}
    </section>

    <div className="sys-timing-wide"><h3 className="sys-heading">Passive pane receipts · LAST, not current</h3><p className="sys-note">At most one successful visible-paint receipt per pane, retained only in this document’s native provider. ACK success is separate from successful paint. Navigation does not refresh these samples; no chart query, paint loop, dwell timer or new network request runs here. Reload discards them.</p></div>
    <PaneReceipt pane="heatmap" receipt={chartReceipts.current.heatmap} frame={frame} />
    <PaneReceipt pane="flow" receipt={chartReceipts.current.flow} frame={frame} />
  </div>;
}
