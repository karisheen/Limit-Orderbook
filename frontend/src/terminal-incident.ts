import type { Frame } from './api';

/** Presentation only: replay provenance and synthetic origin are independent. */
export function terminalSourceLabel(source: Pick<Frame['source'], 'mode' | 'recording' | 'synthetic'> | null | undefined): string {
  if (!source) return 'Source unavailable';
  if (source.recording || source.mode === 'replay') return source.synthetic ? 'Synthetic replay' : 'Recorded';
  if (source.mode === 'live') return source.synthetic ? 'Synthetic live' : 'Live';
  return source.synthetic ? 'Synthetic demo' : 'Source unavailable';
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
  recovery: 'diagnostics' | 'reconnect' | 'wait' | 'source' | 'storage' | 'synthetic';
}

// Ordered by evidence failure, transport/reconstruction, then ancillary notices.
// Transport and rendering performance never establish market-data readiness.
export function terminalIncidents(input: TerminalIncidentInput): TerminalIncident[] {
  const incidents: TerminalIncident[] = [];
  if (input.qualityReasons.some(reason => reason.includes('analytical_queue_overflow')) || input.sourceReasons.some(reason => reason.includes('analytical_queue_overflow')) || input.terminalError?.includes('analytical_queue_overflow') || input.frameError?.includes('analytical_queue_overflow')) incidents.push({
    id: 'overflow', severity: 'error', message: 'analytical_queue_overflow · analytical history lost; evidence unavailable. Operator must inspect collector capacity. Browser reconnect cannot recover missing observations or repair capacity.', recovery: 'diagnostics',
  });
  if (input.terminalError) {
    // This is the established mutation deadline message, not a socket failure.
    const ambiguous = input.terminalError.startsWith('Mutation response timed out after ') && input.terminalError.includes('Outcome is ambiguous:');
    incidents.push({ id: ambiguous ? 'ambiguous' : 'terminal', severity: 'error', message: input.terminalError,
      recovery: ambiguous || input.terminalError.includes('analytical_queue_overflow') ? 'diagnostics' : 'reconnect' });
  }
  if (input.frameError) incidents.push({ id: 'frame', severity: 'error', message: input.frameError, recovery: 'diagnostics' });
  if (input.connection !== 'Connected') incidents.push({ id: 'transport', severity: 'warning', message: `Transport ${input.connection.toLowerCase()} · market evidence unavailable.`, recovery: 'reconnect' });
  if (input.status === 'seeking') incidents.push({ id: 'seeking', severity: 'info', message: 'Seeking · rebuilding analytics; previous evidence is unavailable until reconstruction completes.', recovery: 'wait' });
  else if (input.status && (!input.ready || ['unavailable', 'error', 'loading'].includes(input.status))) incidents.push({
    id: 'readiness', severity: 'warning', message: `Selected-market evidence ${input.status === 'loading' ? 'loading' : 'not ready'}${input.qualityReasons.length ? ` · ${input.qualityReasons.join('; ')}` : ''}.`, recovery: 'source',
  });
  if (input.source?.mode !== 'live' && input.sourceReasons.length) incidents.push({
    id: 'source', severity: 'warning', message: `Non-live source evidence · ${input.sourceReasons.join('; ')}`, recovery: 'diagnostics',
  });
  if (input.catalogError) incidents.push({ id: 'catalog', severity: 'warning', message: input.catalogError, recovery: 'wait' });
  if (input.storageError) incidents.push({ id: 'storage', severity: 'warning', message: input.storageError, recovery: 'storage' });
  if (input.source?.synthetic) incidents.push({ id: 'synthetic', severity: 'info', message: `${terminalSourceLabel(input.source)} · not live market data. Only delivered fixture observations are shown.`, recovery: 'synthetic' });
  return incidents;
}
