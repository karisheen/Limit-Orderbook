import type { Source } from '../api';
import type { ManagedRecording } from '../workflow-api';

export interface RecordingEntry {
  key: string;
  label: string;
  kind: 'managed' | 'registered';
  managed: ManagedRecording | null;
  source: Source | undefined;
  owned: boolean;
  eligible: boolean;
  availability: string;
}
export type RecordingFilter = 'all' | 'managed' | 'registered' | 'available' | 'active' | 'failed';
export type RecordingSort = 'label' | 'status' | 'streams';

function availability(managed: ManagedRecording | null, source: Source | undefined, directoryKnown: boolean): string {
  if (managed?.session_id) return 'Active capture · not replayable';
  if (managed && !managed.source_id && (managed.status === 'incomplete' || managed.status === 'error')) {
    return `${managed.status} · no linked replay source · not replayable`;
  }
  if (managed && managed.status !== 'complete') return `${managed.status} · not replayable`;
  if (managed && !managed.source_id) return 'No replay source reported';
  if (!directoryKnown || !source) return 'Source readiness awaiting confirmation';
  if (source.mode !== 'replay' || !source.recording) return 'Not a recorded replay source';
  if (source.status !== 'ready') return `Source ${source.status} · replay unavailable`;
  return 'Replay available';
}

function replayEligible(managed: ManagedRecording | null, source: Source | undefined): boolean {
  return !!source && source.status === 'ready' && source.mode === 'replay' && source.recording
    && (!managed || (managed.session_id === null && managed.status === 'complete' && managed.source_id === source.id));
}

/** Failed verification may return empty placeholders rather than a verified empty scope. */
export function recordingScopeKnown(recording: ManagedRecording): boolean {
  return (recording.status !== 'incomplete' && recording.status !== 'error')
    || recording.instruments.length > 0 || recording.channels.length > 0;
}

/** Resolve a unique new start only after attachment or a released terminal outcome. */
export function settledRecordingStart(recordings: readonly ManagedRecording[], sessionId: string, previousIds: readonly string[]): { action: 'start' | 'start-failed'; recording: ManagedRecording } | undefined {
  let match: ManagedRecording | undefined;
  for (const row of recordings) {
    if (row.initiating_session_id !== sessionId || previousIds.includes(row.id)) continue;
    // Never pick an arbitrary capture when the listing cannot distinguish them.
    if (match) return undefined;
    match = row;
  }
  if (!match) return undefined;
  // Rows are published before attachment. Initiating identity alone does not
  // prove that the recorder acquired its streams, nor transfer active ownership.
  if (match.session_id !== sessionId && !(match.session_id === null
    && (match.status === 'complete' || match.status === 'incomplete' || match.status === 'error'))) return undefined;
  return { action: match.reasons.includes('capture_start_failed') ? 'start-failed' : 'start', recording: match };
}

/** Null is unconfirmed evidence, never an empty catalog. Only exact source IDs join populations. */
export function recordingCatalog(recordings: readonly ManagedRecording[] | null, sources: readonly Source[] | null, sessionId?: string | null) {
  const entries: RecordingEntry[] = [];
  if (recordings === null) return { entries, managedState: 'unknown' as const, directoryKnown: sources !== null };
  const directory = new Map(sources?.map(source => [source.id, source]));
  const linked = new Set(recordings.flatMap(row => row.source_id ? [row.source_id] : []));
  for (const managed of recordings) {
    const source = managed.source_id ? directory.get(managed.source_id) : undefined;
    const state = availability(managed, source, sources !== null);
    entries.push({ key: JSON.stringify(['managed', managed.id]), label: managed.label, kind: 'managed', managed, source,
      owned: !!sessionId && managed.session_id === sessionId, eligible: replayEligible(managed, source), availability: state });
  }
  for (const source of directory.values()) {
    if (!source.recording || linked.has(source.id)) continue;
    const state = availability(null, source, true);
    entries.push({ key: JSON.stringify(['registered', source.id]), label: source.label, kind: 'registered', managed: null, source,
      owned: false, eligible: replayEligible(null, source), availability: state });
  }
  return { entries, managedState: recordings.length ? 'populated' as const : 'empty' as const, directoryKnown: sources !== null };
}

function searchable(entry: RecordingEntry): string {
  const row = entry.managed;
  const source = entry.source;
  const verified = source?.status === 'ready' ? source : undefined;
  return [entry.label, entry.kind, entry.availability, row?.id, row?.session_id, row?.status, row?.source_id, row?.scope,
    ...(row?.instruments ?? []), ...(row?.channels.flatMap(key => [key.venue, key.instrument_id, key.stream]) ?? []),
    ...(row?.reasons ?? []), source?.id, source?.label, source?.mode, source?.status, verified?.duration_ns, verified?.streams,
    verified ? `synthetic:${verified.synthetic} recording:${verified.recording}` : '', ...(source?.reasons ?? [])].join(' ').toLocaleLowerCase();
}

/** Owned captures stay visible even when a search/filter excludes their frozen scope. */
export function visibleRecordings(entries: readonly RecordingEntry[], query: string, filter: RecordingFilter, sort: RecordingSort): RecordingEntry[] {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  return entries.filter(entry => {
    if (entry.owned) return true;
    const matches = filter === 'all' || filter === entry.kind || (filter === 'available' && entry.eligible)
      || (filter === 'active' && !!entry.managed?.session_id)
      || (filter === 'failed' && (entry.managed?.status === 'incomplete' || entry.managed?.status === 'error' || entry.source?.status === 'unavailable'));
    if (!matches || !terms.length) return matches;
    const text = searchable(entry);
    return terms.every(term => text.includes(term));
  }).sort((left, right) => {
    if (left.owned !== right.owned) return left.owned ? -1 : 1;
    const primary = sort === 'streams' ? (right.source?.status === 'ready' ? right.source.streams : -1) - (left.source?.status === 'ready' ? left.source.streams : -1)
      : sort === 'status' ? (left.managed?.status ?? left.source?.status ?? '').localeCompare(right.managed?.status ?? right.source?.status ?? '')
        : left.label.localeCompare(right.label);
    return primary || left.key.localeCompare(right.key);
  });
}

/** Managed labels remain exact; opaque registered identities belong in explicit detail. */
export function recordingLabel(entry: RecordingEntry): string {
  if (entry.kind === 'managed') return entry.label || 'Managed capture';
  return !entry.label || entry.label === entry.source?.id || /^https?:\/\//i.test(entry.label)
    ? 'Registered recording'
    : entry.label;
}
