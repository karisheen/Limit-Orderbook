import type { Frame } from './api';

/** Presentation only: replay provenance and synthetic origin are independent. */
export function terminalSourceLabel(source: Pick<Frame['source'], 'mode' | 'recording' | 'synthetic'> | null | undefined): string {
  if (!source) return 'Source unavailable';
  if (source.recording || source.mode === 'replay') return source.synthetic ? 'Synthetic replay' : 'Recorded';
  if (source.mode === 'live') return source.synthetic ? 'Synthetic live' : 'Live';
  return source.synthetic ? 'Synthetic demo' : 'Source unavailable';
}

/** Compact timing provenance, never an inferred latency or SLA. */
export function terminalTimingLabel(source: Pick<Frame['source'], 'mode' | 'recording' | 'synthetic'> | null | undefined): string {
  if (!source) return 'Timing unavailable';
  if (source.synthetic || source.mode === 'demo') return 'Timing · synthetic';
  if (source.recording || source.mode === 'replay') return 'Timing · recorded';
  return source.mode === 'live' ? 'Clocks unverified' : 'Timing unavailable';
}

/** Use one native frame, never a display-study sample joined to a newer source. */
export function terminalClockDisclosure(
  frame: Pick<Frame, 'source' | 'selection' | 'analytics'> | null,
  current = true,
) {
  const source = frame?.source;
  const recorded = !!source && (source.recording || source.mode === 'replay');
  const latencyReason = !source ? 'Source unavailable.' : recorded
    ? 'Recorded timestamps describe capture-time receipt, not replay delivery or live latency.'
    : source.synthetic || source.mode === 'demo'
      ? 'Synthetic/demo timestamps do not establish live exchange latency.'
      : 'Exchange and collector wall clocks have no verified synchronization; their difference is not one-way latency.';
  const unavailable = (reason: string) => ({ latencyReason, recorded, sample: null, deltaMs: null, reason });
  if (!frame || !current) return unavailable('Current primary observation unavailable; waiting for the selected native scope.');
  if (!frame.selection.instrument_id || frame.analytics?.instrument_id !== frame.selection.instrument_id) {
    return unavailable('Primary print scope unavailable or mismatched; no other market is substituted.');
  }
  // Native tape order is retained. Subscription-history rows do not establish
  // an ordered receipt observation, and a missing latest timestamp is not
  // replaced by an older, apparently better sample.
  const tape = frame.analytics.tape;
  let index = tape.length - 1;
  while (index >= 0 && tape[index]!.trade.is_subscription_history) index--;
  const sample = tape[index] ?? null;
  if (!sample) return unavailable('No retained non-history primary print.');
  const exchange = sample.asof.exchange_event_wall_ns;
  if (exchange === null) return { latencyReason, recorded, sample, deltaMs: null, reason: 'Exchange event wall timestamp unavailable.' };
  const deltaMs = Number(BigInt(sample.asof.receive_wall_ns) - BigInt(exchange)) / 1_000_000;
  return { latencyReason, recorded, sample, deltaMs, reason: null };
}

/** Keep selected-book, non-live source and provider-directory reasons separate. */
export function terminalDiagnosticReasons(frame: Pick<Frame, 'health' | 'source' | 'book'> | null) {
  return {
    selectedReasons: [...new Set([
      ...(frame?.health.reasons ?? []),
      ...(frame?.book?.quality.reason_codes ?? []),
    ])],
    sourceReasons: frame && frame.source.mode !== 'live' ? frame.source.reasons : [],
    providerReasons: frame?.source.mode === 'live' ? frame.source.reasons : [],
  };
}

const exactSelectionReasons: Record<string, string> = {
  'not listed in this source catalog': 'is not listed in this source catalog',
  'listing status is suspended': 'is suspended',
  'listing status is delisted': 'has been delisted',
  'listing status is halted': 'is halted',
  'listing status is unknown': 'has an unknown listing status',
  'listing status is unavailable': 'has an unavailable listing status',
  'listing status is unsupported': 'has an unsupported listing status',
  'blocked: the provider declined data access': 'is blocked because the provider declined data access',
  'unsupported: this provider does not support data access for this product': 'is unsupported by this provider',
  'data access is unavailable': 'has unavailable data access',
};

const missingRequestedSource = /^Requested source .+ is unavailable\./;

/** Trader copy is allowlisted; upstream text belongs only in explicit diagnostics. */
export function traderReason(reason: string): string {
  if (missingRequestedSource.test(reason)) return 'Requested source is missing from the source directory. Choose an available source explicitly; no substitute was selected.';
  const refused = /^Requested exact market (\S+): ([^.]+)\. Choose an eligible exact market explicitly; no other primary was selected\.$/.exec(reason);
  const refusal = refused && Object.hasOwn(exactSelectionReasons, refused[2]!) ? exactSelectionReasons[refused[2]!] : undefined;
  if (refused && refusal) return `Requested market ${refused[1]} ${refusal}. Choose an eligible exact market explicitly; no substitute was selected.`;
  const code = reason.toLowerCase();
  if (code === 'chart_draw_failed') return 'This pane could not draw the chart. Displayed freshness is unavailable and paint acknowledgement is withheld. Open Exact measurement, then Renderer diagnostics for details.';
  if (/recording_stop_reconciling/.test(code)) return 'Stop not confirmed. Checking the recording list; do not submit another stop.';
  if (/recording_start_reconciling/.test(code)) return 'Recording start not confirmed. Checking the recording list; do not start another capture.';
  if (/ambiguous|outcome[_ ](?:unknown|unconfirmed)|(?:mutation|stop).*(?:timed out|timeout)/.test(code)) {
    return 'Action outcome unknown. Inspect the existing operation in Diagnostics; do not repeat it or replace its session.';
  }
  if (/analytical_queue_overflow/.test(code)) return 'Order-flow history was lost at capacity. Inspect Diagnostics; reconnect cannot recover missing observations.';
  if (/(?:raw|upstream|required).*queue.*(?:full|overflow)|upstream.*(?:loss|lost)/.test(code)) return 'Source observations were lost before recording. Coverage is incomplete; reconnect cannot restore the missing period.';
  if (/(?:writer|recorder).*queue.*(?:full|overflow)|writer_admission/.test(code)) return 'Recording capacity was exceeded. The capture is incomplete; inspect Diagnostics before starting another.';
  if (/storage|disk|enospc|quota|free_space|space_budget|budget_exceeded|finaliz.*fail|write.*fail/.test(code)) return 'Storage could not complete the operation. Inspect space, permissions and recording status in Diagnostics.';
  if (/capture_incomplete|recording_incomplete/.test(code)) return 'Recording coverage is incomplete. Missing observations cannot be treated as complete history.';
  if (/incomplete|history_lost|flow.*gap|trade.*gap/.test(code)) return 'Order-flow history is incomplete. Missing intervals are not zero activity and cannot be recovered by reconnecting.';
  if (/capacity|queue.*(?:full|overflow)|admission.*(?:denied|rejected)|limit_exceeded/.test(code)) return 'Capacity is unavailable for this operation. Inspect Diagnostics before changing the requested scope.';
  if (/source directory is stale|selected metadata is stale/.test(code)) {
    const scope = code.includes('source directory is stale') && code.includes('selected metadata is stale')
      ? 'Source directory and selected contract details'
      : code.includes('selected metadata is stale') ? 'Selected contract details' : 'Source directory';
    const cause = traderReason(code.replace(/source directory is stale|selected metadata is stale/g, ''));
    return `${scope} could not be refreshed. ${cause} Retained market observations have separate readiness; inspect Diagnostics.`;
  }
  if (/metadata.*(?:denied|blocked|refused|restricted)/.test(code)) return 'The provider declined market details. This contract is not verified; choose a verified market.';
  if (/(?:http(?:_status)?[_ :]*)(?:401|403|451)\b|access.*(?:denied|restricted)|blocked|restricted|forbidden/.test(code)) return 'The provider declined access. This market is blocked; choose a permitted, verified market.';
  if (/unsupported|not_supported/.test(code)) return 'This market or channel is not supported. Choose a supported market for this view.';
  if (/(?:http(?:_status)?[_ :]*)429\b|rate_limit|too many requests/.test(code)) return 'The provider is limiting requests. Wait for its retry window; market data is not yet confirmed.';
  if (/(?:http(?:_status)?[_ :]*)5\d\d\b|service_unavailable|bad gateway/.test(code)) return 'The provider is temporarily unavailable. Wait for service recovery; current data is not confirmed.';
  if (/^(?:(?:native|source|feed|segment)[ _])?gap$/.test(code.trim()) || /continuity_lost/.test(code)) return 'Observation continuity is split. Analyze each segment separately; this alone does not establish recording loss.';
  if (/^(?:(?:native|source|feed|segment)[ _])?reset$/.test(code.trim())) return 'A new observation segment has started. Do not join order-flow history across the reset; this alone does not establish recording loss.';
  if (/sequence_gap|checksum|rebuild|resync|bootstrap|snapshot.*(?:wait|missing)|awaiting_snapshot/.test(code)) return 'Book verification is rebuilding. Wait for a verified snapshot; last known depth is not current.';
  if (/stale|too_old|age_exceeded|freshness/.test(code)) return 'The last observation is stale. Do not treat the displayed values as current.';
  if (/(?:trade|print).*(?:wait|missing|unobserved|not_observed|unavailable)|(?:wait|missing|unobserved).*(?:trade|print)/.test(code)) return 'Waiting for a qualifying trade. Footprint and trade delta are not ready.';
  if (/pending|waiting|loading|unobserved|not_observed/.test(code)) return 'Waiting for confirmation. This observation or operation is not ready yet.';
  if (/metadata/.test(code)) return 'Market details are not verified. This contract is not ready for analysis.';
  if (/disconnected|offline|socket|transport|failed to fetch|network/.test(code)) return 'Connection lost. Current observations are unavailable; inspect the existing session in Diagnostics.';
  if (/timeout|timed out/.test(code)) return 'The response was not confirmed in time. Inspect Diagnostics before taking further action.';
  if (/degraded/.test(code)) return 'Market data is degraded. Only independently verified observations are usable.';
  if (/bounded_depth|partial_depth_coverage/.test(code)) return 'Only the subscribed depth is shown; this is not the full order book.';
  if (code === 'display_quantum_not_native_tick') return 'Rows use a display price step; the venue tick size is unverified.';
  if (/unavailable|not_ready/.test(code)) return 'Market evidence is unavailable. Inspect Diagnostics for the affected channel.';
  return 'This operation or observation is not confirmed. Open Diagnostics for details.';
}

export interface TerminalIncidentInput {
  terminalError: string | null;
  frameError: string | null;
  catalogError: string | null;
  storageError: string | null;
  connection: string;
  status: string | null;
  ready: boolean;
  /** Selected session/book evidence only; never all-provider discovery reasons. */
  qualityReasons: readonly string[];
  sourceReasons: readonly string[];
  source: Pick<Frame['source'], 'mode' | 'recording' | 'synthetic'> | null;
}

export interface TerminalIncident {
  id: 'overflow' | 'ambiguous' | 'terminal' | 'frame' | 'transport' | 'seeking' | 'readiness' | 'source' | 'catalog' | 'storage' | 'synthetic';
  severity: 'error' | 'warning' | 'info';
  message: string;
  recovery: 'diagnostics' | 'reconnect' | 'wait' | 'source' | 'choose-source' | 'storage' | 'synthetic';
}

// Ordered by evidence failure, transport/reconstruction, then ancillary notices.
// Transport and rendering performance never establish market-data readiness.
export function terminalIncidents(input: TerminalIncidentInput): TerminalIncident[] {
  const incidents: TerminalIncident[] = [];
  if (input.qualityReasons.some(reason => reason.includes('analytical_queue_overflow')) || input.sourceReasons.some(reason => reason.includes('analytical_queue_overflow')) || input.terminalError?.includes('analytical_queue_overflow') || input.frameError?.includes('analytical_queue_overflow')) incidents.push({
    id: 'overflow', severity: 'error', message: traderReason('analytical_queue_overflow'), recovery: 'diagnostics',
  });
  if (input.terminalError) {
    // A missing acknowledgement must never become advice to repeat a mutation.
    const ambiguous = /ambiguous|outcome[_ ](?:unknown|unconfirmed)|mutation.*(?:timed out|timeout)/i.test(input.terminalError);
    incidents.push({ id: ambiguous ? 'ambiguous' : 'terminal', severity: 'error', message: traderReason(input.terminalError),
      recovery: !ambiguous && missingRequestedSource.test(input.terminalError) ? 'choose-source' : 'diagnostics' });
  }
  if (input.frameError) incidents.push({ id: 'frame', severity: 'error', message: traderReason(input.frameError), recovery: 'diagnostics' });
  if (input.connection !== 'Connected') incidents.push({ id: 'transport', severity: 'warning', message: 'Connection unavailable. Displayed observations are not confirmed current; inspect the existing session.', recovery: input.terminalError ? 'diagnostics' : 'reconnect' });
  if (input.status === 'seeking') incidents.push({ id: 'seeking', severity: 'info', message: 'Seeking · rebuilding analytics; previous evidence is unavailable until reconstruction completes.', recovery: 'wait' });
  else if (input.status && (!input.ready || ['unavailable', 'error', 'loading'].includes(input.status))) incidents.push({
    id: 'readiness', severity: 'warning', message: input.qualityReasons.length ? [...new Set(input.qualityReasons.map(traderReason))].join(' ') : traderReason(input.status === 'loading' ? 'waiting' : 'not_ready'), recovery: 'source',
  });
  if (input.source?.mode !== 'live' && input.sourceReasons.length) incidents.push({
    id: 'source', severity: 'warning', message: `${terminalSourceLabel(input.source)}: ${[...new Set(input.sourceReasons.map(traderReason))].join(' ')}`, recovery: 'diagnostics',
  });
  if (input.catalogError) incidents.push({ id: 'catalog', severity: 'warning', message: traderReason(input.catalogError), recovery: 'wait' });
  if (input.storageError) incidents.push({ id: 'storage', severity: 'warning', message: 'Workspace settings could not be saved. They remain in memory; inspect browser storage permissions.', recovery: 'storage' });
  if (input.source?.synthetic) incidents.push({ id: 'synthetic', severity: 'info', message: `${terminalSourceLabel(input.source)} · not live market data. Only delivered fixture observations are shown.`, recovery: 'synthetic' });
  return incidents;
}
