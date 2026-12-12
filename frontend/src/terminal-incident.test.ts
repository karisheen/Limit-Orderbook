import { test } from 'node:test';
import assert from 'node:assert/strict';
import { terminalClockDisclosure, terminalDiagnosticReasons, terminalIncidents, terminalSourceLabel, terminalTimingLabel, traderReason } from './terminal-incident.ts';
import type { TerminalIncidentInput } from './terminal-incident.ts';
import type { Frame } from './api';

const ready: TerminalIncidentInput = {
  terminalError: null, frameError: null, catalogError: null, storageError: null,
  connection: 'Connected', status: 'playing', ready: true, qualityReasons: [], sourceReasons: [], source: { mode: 'live', recording: false, synthetic: false },
};

const syntheticDemo = { mode: 'demo', recording: false, synthetic: true } as const;
const syntheticReplay = { mode: 'replay', recording: true, synthetic: true } as const;

test('synthetic recorded replay and memory demo have distinct authoritative source labels', () => {
  assert.equal(terminalSourceLabel(syntheticReplay), 'Synthetic replay');
  assert.equal(terminalSourceLabel(syntheticDemo), 'Synthetic demo');
  assert.equal(terminalSourceLabel({ ...syntheticReplay, recording: false }), 'Synthetic replay');
  assert.equal(terminalSourceLabel({ ...syntheticDemo, recording: true }), 'Synthetic replay');
  assert.equal(terminalSourceLabel({ mode: 'replay', recording: true, synthetic: false }), 'Recorded');
  assert.equal(terminalSourceLabel({ mode: 'replay', recording: false, synthetic: false }), 'Recorded');
  assert.equal(terminalSourceLabel({ mode: 'live', recording: false, synthetic: false }), 'Live');
  assert.equal(terminalSourceLabel({ mode: 'live', recording: false, synthetic: true }), 'Synthetic live');
  assert.equal(terminalSourceLabel(null), 'Source unavailable');
  assert.equal(terminalSourceLabel(undefined), 'Source unavailable');
});

test('compact timing copy distinguishes synthetic, recorded and unverified live without a latency claim', () => {
  assert.equal(terminalTimingLabel(syntheticDemo), 'Timing · synthetic');
  assert.equal(terminalTimingLabel(syntheticReplay), 'Timing · synthetic');
  assert.equal(terminalTimingLabel({ mode: 'live', recording: false, synthetic: true }), 'Timing · synthetic');
  assert.equal(terminalTimingLabel({ mode: 'replay', recording: true, synthetic: false }), 'Timing · recorded');
  assert.equal(terminalTimingLabel({ mode: 'live', recording: false, synthetic: false }), 'Clocks unverified');
  assert.equal(terminalTimingLabel(null), 'Timing unavailable');
  assert.equal(terminalTimingLabel(undefined), 'Timing unavailable');
});

const clockFrame = {
  source: { id: 'live', mode: 'live', label: 'Public live', status: 'ready', synthetic: false,
    recording: false, duration_ns: null, streams: 1, reasons: [] },
  selection: { instrument_id: 'primary', metadata_status: null, metadata_version: null },
  analytics: { instrument_id: 'primary', metrics: [], profile: [], display_evidence: [], reasons: [],
    presentation: { profile_limit: 0, profile_omitted: 0, evidence_limit: 0, evidence_omitted: 0 },
    tape: [{ stream_id: 'primary-trades', base_quantity: null, quote_notional: null,
      trade: { trade_id: 'print', dedup_key: 'print', price: '1', quantity: '1', quantity_unit: 'base',
        taker_side: 'buy', side_provenance: 'native', is_subscription_history: false },
      asof: { session_id: 'original-capture', ingest_ordinal: '7', event_index: '0', clock_id: 'collector',
        receive_wall_ns: '1700000000000000001', receive_mono_ns: '99', exchange_event_wall_ns: '1699999999876543211' } }] },
} satisfies Pick<Frame, 'source' | 'selection' | 'analytics'>;

test('wall deltas remain uncalibrated in every source mode, including zero and large positive values', () => {
  const modes = [
    [{ mode: 'live', recording: false, synthetic: false }, /no verified synchronization.*not one-way latency/, false],
    [{ mode: 'live', recording: false, synthetic: true }, /Synthetic\/demo/, false],
    [syntheticDemo, /Synthetic\/demo/, false],
    [syntheticReplay, /capture-time receipt.*not replay delivery/, true],
    [{ mode: 'replay', recording: true, synthetic: false }, /capture-time receipt.*not replay delivery/, true],
    [{ mode: 'live', recording: true, synthetic: false }, /capture-time receipt.*not replay delivery/, true],
  ] as const;
  for (const [source, explanation, recorded] of modes) {
    for (const deltaNs of [0n, 1n, 123456790n, 900000000000n, -1000000n]) {
      const print = clockFrame.analytics.tape[0];
      const sample = { ...print, asof: { ...print.asof,
        exchange_event_wall_ns: (BigInt(print.asof.receive_wall_ns) - deltaNs).toString() } };
      const result = terminalClockDisclosure({ ...clockFrame, source: { ...clockFrame.source, ...source },
        analytics: { ...clockFrame.analytics, tape: [sample] } });
      assert.equal(result.deltaMs, Number(deltaNs) / 1_000_000);
      assert.equal(result.recorded, recorded);
      assert.match(result.latencyReason, explanation);
      assert.equal(result.reason, null);
      assert.equal(result.sample, sample); // Original timestamps and reference remain inspectable.
    }
  }
});

test('missing latest exchange time is unavailable, not zero or an older sample', () => {
  const sample = clockFrame.analytics.tape[0];
  const missing = { ...sample, asof: { ...sample.asof, exchange_event_wall_ns: null } };
  const result = terminalClockDisclosure({ ...clockFrame,
    analytics: { ...clockFrame.analytics, tape: [sample, missing] } });
  assert.equal(result.deltaMs, null);
  assert.equal(result.sample, missing);
  assert.match(result.reason!, /timestamp unavailable/);
  const history = { ...sample, trade: { ...sample.trade, is_subscription_history: true } };
  assert.equal(terminalClockDisclosure({ ...clockFrame,
    analytics: { ...clockFrame.analytics, tape: [missing, history] } }).sample, missing);
  assert.equal(terminalClockDisclosure({ ...clockFrame,
    analytics: { ...clockFrame.analytics, tape: [history] } }).deltaMs, null);
});

test('clock disclosure withholds unavailable and mismatched primary scopes during cutovers', () => {
  for (const frame of [null, { ...clockFrame, analytics: null },
    { ...clockFrame, selection: { ...clockFrame.selection, instrument_id: null } },
    { ...clockFrame, analytics: { ...clockFrame.analytics, instrument_id: 'comparison' } },
    { ...clockFrame, analytics: { ...clockFrame.analytics, tape: [] } }]) {
    const result = terminalClockDisclosure(frame);
    assert.equal(result.deltaMs, null);
    assert.equal(result.sample, null);
    assert.ok(result.reason);
  }
  const pending = terminalClockDisclosure(clockFrame, false);
  assert.equal(pending.sample, null);
  assert.equal(pending.deltaMs, null);
  assert.match(pending.reason!, /waiting for the selected native scope/);
});

test('synthetic replay incident retains demo safety and precedence without calling a recording a demo', () => {
  for (const [source, prefix] of [[syntheticDemo, 'Synthetic demo'], [syntheticReplay, 'Synthetic replay']] as const) {
    const incidents = terminalIncidents({ ...ready, source });
    assert.deepEqual(incidents, [{ id: 'synthetic', severity: 'info',
      message: `${prefix} · not live market data. Only delivered fixture observations are shown.`, recovery: 'synthetic' }]);
    const failed = terminalIncidents({ ...ready, source, terminalError: 'offline' });
    assert.deepEqual(failed.map(incident => incident.id), ['terminal', 'synthetic']);
    assert.equal(failed[1].message, incidents[0].message);
  }
});

const liveDiagnostics: Pick<Frame, 'health' | 'source' | 'book'> = {
  health: { ready: true, reasons: [] },
  source: { id: 'live', mode: 'live', label: 'Public live', status: 'ready', synthetic: false,
    recording: false, duration_ns: null, streams: 34, reasons: ['binance-global:futures:http_status_451', 'bybit:http_status_403'] },
  book: null,
};

test('all-provider availability never becomes selected Coinbase or Hyperliquid evidence', () => {
  for (const instrumentId of ['coinbase:advanced-trade:spot:BTC-USD', 'hyperliquid:info:perpetual:BTC']) {
    const frame: typeof liveDiagnostics = { ...liveDiagnostics, book: {
      instrument_id: instrumentId, bids: [], asks: [], revision: '1',
      asof: { session_id: 'session', ingest_ordinal: '1', event_index: '0', clock_id: 'clock',
        receive_wall_ns: '1', receive_mono_ns: '1', exchange_event_wall_ns: null },
      presentation: { depth_limit: 100, bids_omitted: 0, asks_omitted: 0 },
      quality: { lifecycle: 'live', integrity: 'valid', source_mode: 'live', recorded_source_mode: null,
        reason_codes: ['bounded_depth'], capture_complete: true,
        coverage: { subscribed_depth: '20', retained_bid_levels: '20', retained_ask_levels: '20', full_depth: false } },
    } };
    const scoped = terminalDiagnosticReasons(frame);
    assert.deepEqual(scoped.selectedReasons, ['bounded_depth']);
    assert.deepEqual(scoped.providerReasons, liveDiagnostics.source.reasons);
    assert.deepEqual(terminalIncidents({ ...ready, qualityReasons: scoped.selectedReasons }), []);

    const degraded = terminalDiagnosticReasons({ ...frame,
      health: { ready: false, reasons: ['metadata_unavailable', 'http_status_403', 'sequence_gap'] },
      book: { ...frame.book!, quality: { ...frame.book!.quality, reason_codes: ['sequence_gap', 'capture_incomplete'] } },
    });
    assert.deepEqual(degraded.selectedReasons, ['metadata_unavailable', 'http_status_403', 'sequence_gap', 'capture_incomplete']);
    const incidents = terminalIncidents({ ...ready, ready: false, connection: 'Disconnected',
      frameError: 'selected transport failed', qualityReasons: degraded.selectedReasons });
    assert.deepEqual(incidents.map(item => item.id), ['frame', 'transport', 'readiness']);
    assert.match(incidents[2].message, /not verified.*declined access.*rebuilding.*coverage is incomplete/);
    assert.doesNotMatch(incidents[2].message, /binance|bybit/);
  }
});

test('a healthy bounded ladder describes its coverage rather than reporting an unknown operation', () => {
  assert.match(traderReason('partial_depth_coverage'), /subscribed depth.*not the full order book/);
  assert.match(traderReason('display_quantum_not_native_tick'), /display price step.*venue tick size is unverified/);
  assert.deepEqual(terminalIncidents({ ...ready, qualityReasons: ['partial_depth_coverage'] }), []);
});

test('non-live source reasons stay separate from selected-book evidence and empty frames stay empty', () => {
  const scoped = terminalDiagnosticReasons({ ...liveDiagnostics,
    source: { ...liveDiagnostics.source, mode: 'replay', reasons: ['capture_incomplete'] },
  });
  assert.deepEqual(scoped, { selectedReasons: [], sourceReasons: ['capture_incomplete'], providerReasons: [] });
  assert.deepEqual(terminalDiagnosticReasons(null), { selectedReasons: [], sourceReasons: [], providerReasons: [] });
  const incidents = terminalIncidents({ ...ready, source: syntheticReplay, sourceReasons: scoped.sourceReasons });
  assert.equal(incidents[0].id, 'source');
  assert.match(incidents[0].message, /Recording coverage is incomplete/);
});

test('provider diagnostics never remove the same raw reason from selected health', () => {
  const scoped = terminalDiagnosticReasons({ ...liveDiagnostics,
    health: { ready: false, reasons: liveDiagnostics.source.reasons },
  });
  assert.deepEqual(scoped.selectedReasons, liveDiagnostics.source.reasons);
  assert.deepEqual(scoped.providerReasons, liveDiagnostics.source.reasons);
});

test('one primary incident has deterministic precedence without discarding concurrent causes', () => {
  const incidents = terminalIncidents({ ...ready, terminalError: 'socket failed', frameError: 'native failed',
    catalogError: 'catalog failed', storageError: 'quota denied', connection: 'Disconnected',
    status: 'seeking', source: syntheticDemo, qualityReasons: ['analytical_queue_overflow'] });
  assert.deepEqual(incidents.map(item => item.id), ['overflow', 'terminal', 'frame', 'transport', 'seeking', 'catalog', 'storage', 'synthetic']);
  assert.equal(incidents[0].recovery, 'diagnostics');
  assert.equal(incidents.find(item => item.id === 'frame')?.message, traderReason('native failed'));
  assert.match(incidents.find(item => item.id === 'storage')?.message ?? '', /settings could not be saved.*remain in memory/);
});

test('recovery reveals remaining incident rather than retaining a stale error', () => {
  assert.equal(terminalIncidents({ ...ready, terminalError: 'offline', source: syntheticDemo })[0].id, 'terminal');
  assert.equal(terminalIncidents({ ...ready, source: syntheticDemo })[0].id, 'synthetic');
  assert.deepEqual(terminalIncidents(ready), []);
});

test('connected transport does not make invalid source evidence ready', () => {
  const incidents = terminalIncidents({ ...ready, ready: false, qualityReasons: ['sequence_gap'] });
  assert.equal(incidents[0].id, 'readiness');
  assert.match(incidents[0].message, /Book verification is rebuilding/);
  assert.equal(terminalIncidents({ ...ready, status: 'unavailable' })[0].id, 'readiness');
});

test('normal bounded depth stays compact quality rather than an incident', () => {
  assert.deepEqual(terminalIncidents({ ...ready, qualityReasons: ['bounded_depth'] }), []);
  assert.equal(terminalIncidents({ ...ready, qualityReasons: ['analytical_queue_overflow'] })[0].id, 'overflow');
});

test('collector overflow reported only as an error never offers reconnect as its recovery', () => {
  for (const failure of [{ terminalError: 'HTTP 503: analytical_queue_overflow' }, { frameError: 'analytical_queue_overflow' },
    { sourceReasons: ['analytical_queue_overflow'] }, { qualityReasons: ['analytical_queue_overflow: reselect to establish fresh history'] }]) {
    const incidents = terminalIncidents({ ...ready, ...failure });
    assert.equal(incidents[0].id, 'overflow');
    assert.equal(incidents[0].recovery, 'diagnostics');
    assert.match(incidents[0].message, /history was lost at capacity/);
    assert.match(incidents[0].message, /Inspect Diagnostics/);
    assert.match(incidents[0].message, /cannot recover missing observations/);
    assert.ok(incidents.every(item => item.recovery !== 'reconnect'));
  }
});

test('seeking takes precedence over ancillary notices and clears on reconstruction', () => {
  const input = { ...ready, ready: false, status: 'seeking', catalogError: 'catalog unavailable', storageError: 'storage unavailable' };
  assert.equal(terminalIncidents(input)[0].id, 'seeking');
  assert.equal(terminalIncidents({ ...input, ready: true, status: 'paused' })[0].id, 'catalog');
  assert.equal(terminalIncidents({ ...input, ready: true, status: 'paused', catalogError: null })[0].id, 'storage');
});

test('an ambiguous mutation deadline preserves the owner and never proposes reconnect as repair', () => {
  const terminalError = 'Mutation response timed out after 15 seconds. Outcome is ambiguous: the server may have committed it. Inspect current selection, replay or paper run state before any deliberate retry. No automatic retry or session replacement was made.';
  const incidents = terminalIncidents({ ...ready, terminalError });
  assert.equal(incidents[0].id, 'ambiguous');
  assert.match(incidents[0].message, /Action outcome unknown.*do not repeat/i);
  assert.equal(incidents[0].recovery, 'diagnostics');
  assert.ok(incidents.every(incident => incident.recovery !== 'reconnect'));
  assert.equal(terminalIncidents({ ...ready, terminalError: 'socket failed' })[0].recovery, 'diagnostics');
});

test('trader incidents distinguish access, support, pacing, outage and observation states without leaking raw errors', () => {
  const cases: [string, RegExp][] = [
    ['kraken:http_status_403: internal upstream payload', /declined access.*blocked/],
    ['http_status_451', /declined access.*blocked/],
    ['metadata_access_denied', /declined market details.*not verified/],
    ['unsupported_channel', /not supported/],
    ['HTTP 429: payload', /limiting requests.*retry window/],
    ['http_status_503', /temporarily unavailable/],
    ['book_stale', /observation is stale/],
    ['sequence_gap', /rebuilding.*not current/],
    ['waiting_for_first_trade', /Waiting for a qualifying trade/],
    ['mutation_pending', /Waiting for confirmation/],
    ['analytical_queue_overflow', /Order-flow history was lost.*cannot recover/],
    ['raw_queue_overflow', /lost before recording.*incomplete/],
    ['writer_queue_full', /Recording capacity.*incomplete/],
    ['capture_incomplete', /Recording coverage is incomplete/],
    ['disk_write_failed', /Storage could not complete/],
    ['disconnected', /Connection lost/],
  ];
  for (const [reason, copy] of cases) {
    assert.match(traderReason(reason), copy);
    assert.doesNotMatch(traderReason(reason), /internal upstream payload/);
  }
  assert.equal(traderReason('arbitrary upstream text: secret/location'), traderReason('another unknown reason'));
  assert.doesNotMatch(traderReason('arbitrary upstream text: secret/location'), /secret|location|arbitrary/);
  assert.match(traderReason('Source directory is stale; refresh failed: HTTP 503: internal payload'), /Source directory could not be refreshed.*separate readiness/);
  assert.match(traderReason('Selected metadata is stale; catalog refresh failed: HTTP 503: internal payload'), /Selected contract details could not be refreshed/);
});

test('pane draw failure explains withheld freshness and acknowledgment without exposing the exception', () => {
  const message = traderReason('chart_draw_failed');
  assert.match(message, /pane could not draw the chart/);
  assert.match(message, /Displayed freshness is unavailable and paint acknowledgement is withheld/);
  assert.match(message, /Exact measurement, then Renderer diagnostics/);
  assert.equal(traderReason('Injected Canvas2D paint failure'), traderReason('another unknown reason'));
});

test('both API and mutation deadlines remain unknown even when transport disconnects', () => {
  for (const terminalError of [
    'API response timed out after 30 seconds. Outcome is ambiguous: the server may have committed the mutation.',
    'Mutation response timed out after 15 seconds. Outcome is ambiguous:',
  ]) {
    const incidents = terminalIncidents({ ...ready, terminalError, connection: 'Disconnected' });
    assert.equal(incidents[0].id, 'ambiguous');
    assert.ok(incidents.every(incident => incident.recovery !== 'reconnect'));
    assert.doesNotMatch(incidents.map(incident => incident.message).join(' '), /retry|committed|30 seconds/);
  }
  assert.match(traderReason('recording_stop_reconciling'), /Stop not confirmed.*Checking the recording list.*do not submit another stop/);
  assert.match(traderReason('recording_start_reconciling'), /start not confirmed.*do not start another capture/);
});

test('feed continuity gaps and resets do not claim permanent recording loss', () => {
  for (const reason of ['gap', 'native gap', 'continuity_lost']) {
    assert.match(traderReason(reason), /continuity is split.*does not establish recording loss/);
    assert.doesNotMatch(traderReason(reason), /coverage is incomplete|observations were lost|cannot recover/);
  }
  for (const reason of ['reset', 'native reset', 'source_reset']) {
    assert.match(traderReason(reason), /new observation segment.*does not establish recording loss/);
    assert.doesNotMatch(traderReason(reason), /coverage is incomplete|observations were lost|cannot recover/);
  }
  assert.match(traderReason('capture_incomplete'), /Recording coverage is incomplete/);
});

test('catalog refresh copy retains refusal and retry-window distinctions without attributing them to the current book', () => {
  assert.match(traderReason('Source directory is stale; refresh failed: HTTP 403: upstream denial'), /Source directory could not be refreshed.*declined access.*separate readiness/);
  assert.match(traderReason('Selected metadata is stale; catalog refresh failed: HTTP 429: upstream detail'), /Selected contract details could not be refreshed.*limiting requests.*retry window/);
  assert.match(traderReason('Selected metadata is stale; catalog refresh failed: HTTP 503: upstream detail'), /Selected contract details could not be refreshed.*temporarily unavailable/);
});

test('exact restore incidents retain requested identity, distinct known refusal and deliberate recovery', () => {
  const id = 'kraken:spot-v2:spot:BTC/USD';
  const cases: [string, RegExp][] = [
    ['not listed in this source catalog', /is not listed/],
    ['listing status is suspended', /is suspended/],
    ['listing status is delisted', /has been delisted/],
    ['blocked: the provider declined data access', /is blocked.*declined data access/],
    ['unsupported: this provider does not support data access for this product', /is unsupported/],
    ['data access is unavailable', /has unavailable data access/],
  ];
  for (const [reason, copy] of cases) {
    const terminalError = `Requested exact market ${id}: ${reason}. Choose an eligible exact market explicitly; no other primary was selected.`;
    const incident = terminalIncidents({ ...ready, terminalError, connection: 'Selection unavailable', source: null })[0]!;
    assert.ok(incident.message.includes(id));
    assert.match(incident.message, copy);
    assert.match(incident.message, /Choose an eligible exact market explicitly; no substitute was selected/);
    assert.equal(incident.recovery, 'diagnostics');
  }
  const unexpected = `Requested exact market ${id}: provider private message. Choose an eligible exact market explicitly; no other primary was selected.`;
  assert.doesNotMatch(traderReason(unexpected), /provider private message/);
  assert.doesNotMatch(traderReason(`${unexpected}\nextra raw provider payload`), /private message|raw provider payload/);
});
