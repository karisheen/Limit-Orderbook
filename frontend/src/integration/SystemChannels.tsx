import { useMemo, useState } from 'react';
import type { Book, Frame, Reference, SubscriptionStatus } from '../api';
import { useNativeTerminal } from './NativeContext';
import { channelEvidenceScope, channelOperationalEvidence, frameCollectionState, nativeChannelKey, nativeChannelLabel, processingWaterfall } from './system-channels';
import './system-channels.css';

type ChannelRow = { id: string; label: string; venue: string | null; scope: 'primary'; channel: 'book' | 'trades' }
  | { id: string; label: string; venue: string; scope: 'registry'; status: SubscriptionStatus };
const RECEIPT_LIMIT = 12;
const PROCESSING_STAMP_FIELDS = ['receive_mono_ns', 'queue_exit_mono_ns', 'decode_start_mono_ns', 'decode_end_mono_ns', 'validation_end_mono_ns', 'normalized_mono_ns', 'publish_mono_ns'] as const;

function ReferenceFacts({ reference }: { reference: Reference }) {
  return <dl className="sys-facts sys-channel-reference">
    <dt>Source session</dt><dd>{reference.session_id}</dd>
    <dt>Clock ID</dt><dd>{reference.clock_id || 'Unavailable'}</dd>
    <dt>Ingest ordinal / event index</dt><dd>{reference.ingest_ordinal} / {reference.event_index}</dd>
    <dt>Receive monotonic (ns)</dt><dd>{reference.receive_mono_ns}</dd>
    <dt>Receive wall (ns)</dt><dd>{reference.receive_wall_ns}</dd>
    <dt>Exchange event wall (ns)</dt><dd>{reference.exchange_event_wall_ns ?? 'Unavailable'}</dd>
  </dl>;
}

function ProcessingEvidence({ status }: { status: SubscriptionStatus }) {
  const observation = status.last_processing;
  const waterfall = processingWaterfall(observation);
  return <section className="sys-channel-processing" aria-label="Raw frame processing">
    <h4 className="sys-heading">Latest completed processing observation</h4>
    {waterfall.status !== 'measured' ? <p className="sys-channel-absence">{waterfall.reason}</p> : <>
      <p>Receive → publish: <strong>{waterfall.totalNs} ns</strong></p>
      <table className="sys-channel-waterfall" aria-label="Latest processing observation">
        <thead><tr><th scope="col">Stage</th><th scope="col">Since prior stage (ns)</th><th scope="col">Relative duration</th></tr></thead>
        <tbody>{waterfall.stages.map((stage, index) => <tr key={stage.label} data-stage-field={PROCESSING_STAMP_FIELDS[index]}>
          <th scope="row">{stage.label}</th><td data-column="duration">{stage.durationNs}</td>
          <td data-column="bar"><span className="sys-channel-track" aria-hidden="true"><span style={{ marginLeft: `${stage.startPercent}%`, width: `${stage.widthPercent}%` }} /></span></td>
        </tr>)}</tbody>
      </table>
      <p className="sys-note">Common receive → publish scale. Exact ns; zero is measured, not missing.</p>
    </>}
    <p className="sys-note">One clock and ordinal; no observation epoch. Publish precedes downstream callbacks, not subscriber completion or exchange latency.</p>
    {observation && <details><summary>Exact native processing stamps</summary>
      <dl className="sys-facts" data-testid="channel-processing-stamps">
        {Object.entries(observation).map(([field, value]) => <div className="sys-channel-fact" key={field}><dt>{field}</dt><dd data-field={field} data-column={field.endsWith('_mono_ns') ? 'stamp' : undefined}>{value === '' ? '(empty)' : value}</dd></div>)}
      </dl>
      {waterfall.status === 'measured' && <><h5>Elapsed since receive (ns)</h5><dl className="sys-facts">
        {waterfall.stages.map((stage, index) => <div className="sys-channel-fact" key={stage.label} data-stage-field={PROCESSING_STAMP_FIELDS[index]}><dt>{stage.label}</dt><dd data-column="elapsed">{stage.elapsedNs}</dd></div>)}
      </dl></>}
    </details>}
  </section>;
}

function RegistryEvidence({ status, selectedInstrument, publishedMonoNs }: { status: SubscriptionStatus; selectedInstrument: string | null; publishedMonoNs: string }) {
  const operational = channelOperationalEvidence(status, publishedMonoNs);
  const ages = [
    ['last_receive_age_ns', 'Last inbound receipt age at frame publication (ns)', operational.lastReceiveAge],
    ['last_book_observation_age_ns', 'Last accepted native book age at frame publication (ns)', operational.lastBookAge],
  ] as const;
  const facts = [
    ['key', 'Full native subscription key', JSON.stringify(status.key)],
    ['stream_id', 'Stream ID', status.stream_id],
    ['lifecycle', 'Lifecycle', status.lifecycle],
    ['connection_epoch', 'Current connection epoch', status.connection_epoch],
    ['reason', 'Native reason', status.reason === '' ? '(empty native reason)' : status.reason],
    ['provider_http_status', 'Last provider HTTP response status', status.provider_http_status ?? 'Unavailable'],
    ['retry_after_mono_ns', 'Retry deadline (backend monotonic ns)', status.retry_after_mono_ns ?? 'No active deadline'],
    ['retry_remaining_ns', 'Remaining at sampled frame (ns)', status.retry_remaining_ns ?? 'No active deadline'],
    ['reference_count', 'Registry lease reference count', status.reference_count],
    ['queue_depth', 'Queued raw frames (count)', status.queue_depth],
    ['queue_bytes', 'Queued raw payload (bytes)', status.queue_bytes],
    ['queue_highwater_count', 'Raw queue high water (frames)', status.queue_highwater_count],
    ['queue_highwater_bytes', 'Raw queue high water (bytes)', status.queue_highwater_bytes],
    ['processed_frames', 'Native processed raw frames (count)', status.processed_frames],
    ['capture_complete', 'Native capture_complete flag', String(status.capture_complete)],
  ];
  return <div className="sys-channel-registry" data-stream-id={status.stream_id} data-connection-epoch={status.connection_epoch}>
    <header className="sys-channel-registry-heading">
      <h3 className="sys-heading">Registry-wide · {status.key.channel}</h3>
      <p>{status.key.instrument_id} · {status.key.api_family} · {status.key.venue}</p>
    </header>
    <section aria-label="Operational time evidence">
      <h4 className="sys-heading">Operational clocks · sampled frame</h4>
      <dl className="sys-facts">
        <div className="sys-channel-fact"><dt>Frame publication (backend monotonic ns)</dt><dd data-field="published_mono_ns">{publishedMonoNs || 'Unavailable'}</dd></div>
        {ages.map(([field, label, age]) => <div className="sys-channel-fact" key={field}><dt>{label}</dt>
          <dd data-field={field} data-age-state={age.status}>{age.status === 'measured' ? age.ageNs : age.reason}</dd></div>)}
        <div className="sys-channel-fact"><dt>Last inbound receipt (backend monotonic ns)</dt><dd data-field="last_receive_mono_ns">{status.last_receive_mono_ns || 'Unavailable'}</dd></div>
        <div className="sys-channel-fact"><dt>Last accepted native book observation (backend monotonic ns)</dt><dd data-field="last_book_observation_mono_ns">{status.last_book_observation_mono_ns || 'Unavailable'}</dd></div>
        <div className="sys-channel-fact"><dt>Local analytical backlog (count)</dt><dd data-field="analytical_queue_depth">{operational.analyticalQueueDepth ?? 'Unavailable · not an observed zero'}</dd></div>
      </dl>
      <p className="sys-note">Ages are frozen at frame publication, not browser-now or exchange latency. Backend monotonic samples belong to this current stream and connection epoch; missing or regressing clocks are unavailable, never fresh zero.</p>
      <p className="sys-note">Inbound receipt includes control traffic and does not imply an accepted book. Accepted native book observations need not change prices. Neither clock nor an empty backlog grants market validity, freshness, or recovery credit.</p>
      <p className="sys-note">Local analytical backlog belongs to this document, separate from the shared raw-frame queue and the latest completed processing observation below.</p>
    </section>
    <ProcessingEvidence status={status} />
    <section className="sys-channel-native" aria-label="Raw subscription measurements">
      <h4 className="sys-heading">Native subscription facts</h4>
      <dl className="sys-facts" data-testid="channel-native-facts">
        {facts.map(([field, label, value]) => <div className="sys-channel-fact" key={field}><dt>{label}</dt><dd data-field={field}>{value}</dd></div>)}
      </dl>
      <p className="sys-note">{status.key.instrument_id === selectedInstrument ? 'Matches the selected instrument, not proof of a session lease.' : 'Outside the selected primary instrument.'} Shared references may include other documents or capture owners.</p>
      <p className="sys-note">Raw queue excludes in-flight processing. Counts/high waters belong to this supervisor, not this document or a presumed epoch. Processed frames can carry recovery conditions. capture_complete is not proof of a managed recording or complete history.</p>
      <p className="sys-note">Provider response is a bounded status code only; no response body or arbitrary headers are displayed. Retry deadline uses the backend monotonic clock, not UTC; remaining time is sampled on this frame. Epoch belongs to this supervisor and changes with native rebootstrap.</p>
    </section>
  </div>;
}

function BookEvidence({ book }: { book: Book }) {
  return <>
    <dl className="sys-facts">
      <dt>Native book subscription key</dt><dd>{book.key ? JSON.stringify(book.key) : 'Unavailable'}</dd>
      <dt>Segment ID</dt><dd>{book.segment_id ?? 'Unavailable'}</dd>
      <dt>Book connection epoch</dt><dd>{book.connection_epoch ?? 'Unavailable'}</dd>
      <dt>Book metadata version</dt><dd>{book.metadata_version ?? 'Unavailable'}</dd>
      <dt>Book stream ID</dt><dd>Not supplied by the native book receipt</dd>
      <dt>Book revision</dt><dd>{book.revision}</dd>
      <dt>Presented bid / ask levels</dt><dd>{book.bids.length} / {book.asks.length}</dd>
      <dt>Omitted bid / ask levels</dt><dd>{book.presentation.bids_omitted} / {book.presentation.asks_omitted}</dd>
      <dt>Presentation depth limit</dt><dd>{book.presentation.depth_limit}</dd>
      <dt>Native retained bid / ask levels</dt><dd>{book.quality.coverage.retained_bid_levels} / {book.quality.coverage.retained_ask_levels}</dd>
      <dt>Subscribed depth</dt><dd>{book.quality.coverage.subscribed_depth ?? 'Unspecified'}</dd>
      <dt>Full-depth flag</dt><dd>{String(book.quality.coverage.full_depth)}</dd>
      <dt>Lifecycle / integrity</dt><dd>{book.quality.lifecycle} / {book.quality.integrity}</dd>
      <dt>Source / recorded source mode</dt><dd>{book.quality.source_mode} / {book.quality.recorded_source_mode ?? 'Unavailable'}</dd>
      <dt>Native capture_complete flag</dt><dd>{String(book.quality.capture_complete)}</dd>
      <dt>Native quality reasons</dt><dd>{book.quality.reason_codes.length ? book.quality.reason_codes.join(' · ') : 'None reported'}</dd>
    </dl>
    <h4 className="sys-heading">Book receipt</h4><ReferenceFacts reference={book.asof} />
  </>;
}

function PrimaryEvidence({ frame, channel, available }: { frame: Frame; channel: 'book' | 'trades'; available: boolean }) {
  const state = available ? frameCollectionState(frame, channel) : 'missing';
  const analytics = frame.analytics;
  return <>
    <h3 className="sys-heading">Selected primary · {channel === 'book' ? 'book' : 'trades / tape'}</h3>
    <p>{frame.selection.instrument_id ?? 'No selected instrument'} · frame {frame.frame_id}</p>
    <p className="sys-note">Bounded native presentation, not a raw ingestion sample. Book and tape are independent. Empty tape does not mean zero venue trades; receipts do not prove session leases or processing timing.</p>
    {state === 'missing' ? <p className="sys-channel-absence">{channel === 'book' ? 'Book' : 'Trade collection'} unavailable for the selected instrument · {frame.status}. {frame.health.reasons.join(' · ')} Not an observed zero.</p> : channel === 'book' && frame.book ? <BookEvidence book={frame.book} /> : analytics && <>
      <dl className="sys-facts"><dt>Presented tape receipts (count)</dt><dd>{analytics.tape.length}</dd>
        <dt>Analytics reasons</dt><dd>{analytics.reasons.length ? analytics.reasons.join(' · ') : 'None reported'}</dd></dl>
      <p className="sys-note">{state === 'empty' ? 'Observed empty bounded tape (0 receipts).' : `Last ${Math.min(RECEIPT_LIMIT, analytics.tape.length)} of ${analytics.tape.length} bounded receipts, in native receive order.`} Not a rate or lifetime total. Older omissions are unquantified; subscription-history prints are labeled.</p>
      <ol className="sys-channel-receipts" aria-label="Bounded tape receipts">
        {analytics.tape.slice(-RECEIPT_LIMIT).map((print, index) => <li key={JSON.stringify([print.stream_id, print.asof.session_id, print.asof.clock_id, print.asof.ingest_ordinal, print.asof.event_index, index])}>
          <details><summary>Stream {print.stream_id} · ordinal {print.asof.ingest_ordinal} / event {print.asof.event_index} · {print.trade.is_subscription_history ? 'subscription history' : 'non-history print'}</summary>
            <dl className="sys-facts"><dt>Stream ID</dt><dd>{print.stream_id}</dd><dt>Trade ID</dt><dd>{print.trade.trade_id ?? 'Unavailable'}</dd>
              <dt>Exact price / quantity</dt><dd>{print.trade.price} / {print.trade.quantity} {print.trade.quantity_unit}</dd>
              <dt>Taker side / provenance</dt><dd>{print.trade.taker_side} / {print.trade.side_provenance}</dd></dl>
            <ReferenceFacts reference={print.asof} />
          </details>
        </li>)}
      </ol>
    </>}
    <p className="sys-note">No raw processing samples or queue measurements are supplied by these frame-level receipts.</p>
  </>;
}

/** Read-only consumer; the System workbench mounts this only while Channels is active. */
export function SystemChannels() {
  const { terminal, instrument, connected, usable, fence } = useNativeTerminal();
  const { frame, primaryFrame, registryFrame } = channelEvidenceScope(terminal.frame, connected, usable);
  const [choice, setChoice] = useState<{ fence: string; venue: string; channel: string | null }>({ fence, venue: '', channel: null });
  const venue = choice.fence === fence ? choice.venue : '';
  const selectedId = choice.fence === fence ? choice.channel : null;
  const rows = useMemo<ChannelRow[]>(() => {
    if (!frame) return [];
    const primaryVenue = instrument?.instrument_id === frame.selection.instrument_id ? instrument.venue : null;
    const primary: ChannelRow[] = (['book', 'trades'] as const).map(channel => ({
      id: `primary:${channel}`, label: `Selected primary / ${primaryVenue ?? 'venue unavailable'} / ${frame.selection.instrument_id ?? 'instrument unavailable'} / ${channel} / bounded frame evidence`,
      venue: primaryVenue, scope: 'primary', channel,
    }));
    const registry: ChannelRow[] = registryFrame?.telemetry.ingestion.map(status => ({ id: nativeChannelKey(status), label: nativeChannelLabel(status), venue: status.key.venue, scope: 'registry', status })) ?? [];
    registry.sort((left, right) => left.id < right.id ? -1 : left.id > right.id ? 1 : 0);
    return [...primary, ...registry];
  }, [frame, instrument, registryFrame]);
  const venues = useMemo(() => [...new Set(rows.flatMap(row => row.venue === null ? [] : [row.venue]))].sort(), [rows]);
  const filtered = venue ? rows.filter(row => row.venue === venue) : rows;
  const primaryRows = filtered.filter(row => row.scope === 'primary');
  const registryRows = filtered.filter(row => row.scope === 'registry');
  const defaultRow = registryRows.find(row => row.scope === 'registry' && row.status.key.instrument_id === frame?.selection.instrument_id && row.status.key.channel === 'book') ?? registryRows[0] ?? primaryRows[0];
  const selected = selectedId === null ? defaultRow : filtered.find(row => row.id === selectedId);
  const choose = (channel: string) => setChoice({ fence, venue, channel });
  const renderRow = (row: ChannelRow) => <li key={row.id}>
    <button type="button" aria-pressed={selected?.id === row.id} aria-label={`Inspect ${row.label}`}
      data-channel-key={row.scope === 'registry' ? row.id : undefined} data-stream-id={row.scope === 'registry' ? row.status.stream_id : undefined}
      onClick={() => choose(row.id)}>
      <strong>{row.scope === 'registry' ? `${row.status.key.venue} · ${row.status.key.channel}` : `Selected primary · ${row.channel}`}</strong>
      <span>{row.scope === 'registry' ? row.status.key.instrument_id : frame?.selection.instrument_id ?? 'No selected instrument'}</span>
      <span>{row.scope === 'registry' ? `${row.status.lifecycle} · ${row.status.queue_depth} queued raw frames · ${row.status.processed_frames} processed` : `${primaryFrame ? frameCollectionState(primaryFrame, row.channel) : 'missing'} bounded frame collection`}</span>
    </button>
    {row.scope === 'registry' && <details className="sys-channel-row-identity"><summary>Full key & stream</summary><p>{row.label}</p></details>}
  </li>;
  return <div className="sys-channels">
    <section className="sys-section" aria-label="Channel explorer scope">
      <h2 className="sys-heading">Native channel evidence</h2>
      {frame ? <details><summary>{frame.source.mode} · {frame.status} · frame identity</summary>
        <dl className="sys-facts"><dt>Frame / generation</dt><dd>{frame.frame_id} / {frame.generation}</dd><dt>Document session</dt><dd>{frame.session_id}</dd>
          <dt>Admitted source</dt><dd>{frame.source.label} · {frame.source.id}</dd>
          <dt>Synthetic / recording flags</dt><dd>{String(frame.source.synthetic)} / {String(frame.source.recording)}</dd></dl>
      </details> : <p className="sys-channel-absence">Current evidence unavailable · {terminal.connection}. Retained frames are not current.</p>}
      <div className="sys-channel-pickers">
        <label>Venue<select aria-label="Venue evidence filter" value={venue} disabled={!frame} onChange={event => setChoice({ fence, venue: event.target.value, channel: null })}>
          <option value="">All represented venues</option>{venue && !venues.includes(venue) && <option value={venue}>{venue} (no longer represented)</option>}{venues.map(value => <option key={value} value={value}>{value}</option>)}
        </select></label>
        <label>Channel<select aria-label="Channel evidence picker" value={selected?.id ?? ''} disabled={!filtered.length} onChange={event => choose(event.target.value)}>
          {!selected && <option value="">Choose available evidence</option>}
          {filtered.map(row => <option key={row.id} value={row.id}>{row.scope === 'registry' ? row.status.key.channel : row.channel} · {row.label}</option>)}
        </select></label>
      </div>
    </section>
    <div className="sys-channel-layout">
      <section className="sys-section sys-channel-detail" aria-label="Channel evidence" data-session-id={frame?.session_id} data-generation={frame?.generation} data-frame-id={frame?.frame_id}>
        {selected && frame ? selected.scope === 'registry' ? <RegistryEvidence status={selected.status} selectedInstrument={frame.selection.instrument_id} publishedMonoNs={frame.telemetry.published_mono_ns} /> : <PrimaryEvidence frame={frame} channel={selected.channel} available={primaryFrame !== null} />
          : <p className="sys-channel-absence">{selectedId ? 'The inspected channel is no longer available in this scope. Choose another channel; no previous receipt is retained as current.' : 'Select an available channel to inspect exact evidence.'}</p>}
      </section>
      <div className="sys-channel-collections">
        <section className="sys-section" aria-label="Selected primary collections"><h3 className="sys-heading">Selected primary · frame collections</h3>
          <ul className="sys-channel-rows">{primaryRows.map(renderRow)}</ul>
          {!primaryRows.length && <p className="sys-note">No selected-primary frame collection in this scope.</p>}
        </section>
        <section className="sys-section" aria-label="Registry-wide channels" data-testid="system-registry"><h3 className="sys-heading">Registry-wide · raw subscriptions</h3>
          <p className="sys-note">Full subscription keys, not this session's lease list. Raw collection can remain observed while client analytics are unavailable.</p>
          <ul className="sys-channel-rows">{registryRows.map(renderRow)}</ul>
          {!registryRows.length && <p className="sys-channel-absence">{!frame ? 'Registry evidence unavailable without a connected native frame.' : !registryFrame ? 'No live ingestion sampler for this demo/replay source. Inspect bounded frame book/tape instead; raw measurements are unavailable, not zero.' : registryFrame.telemetry.ingestion.length ? 'No registry channels match this venue filter.' : 'No registered subscriptions reported. Processing measurements unavailable, not a healthy-zero verdict.'}</p>}
        </section>
      </div>
    </div>
  </div>;
}
