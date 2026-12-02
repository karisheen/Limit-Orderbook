import type { Frame, NativeMarketData } from '../api';
import type { ConsumerEnvelope, ManagedRecording, PaperResponse, SourceClock, WorkflowQuery } from '../workflow-api';
import { recordingScopeKnown } from './recordingCatalog';

export type FrontierOwner = Pick<Frame, 'session_id' | 'generation' | 'source'>;

/** Source directory IDs and native consumer source identities are different domains. */
export function matchesFrontierOwner(response: Pick<ConsumerEnvelope, 'session_id' | 'generation'>, owner: FrontierOwner): boolean {
  return response.session_id === owner.session_id && response.generation === owner.generation;
}

/** Live /paper/query advances accounting time; it is not a read-only inspection. */
export async function readOnlyPaperFrontier(owner: FrontierOwner, query: WorkflowQuery, signal: AbortSignal): Promise<PaperFrontierSummary | null> {
  if (owner.source.mode === 'live') return null;
  const response = await query<PaperResponse>('/paper/query',
    { orders_limit: 1, fills_limit: 1, funding_payments_limit: 1, liquidations_limit: 1 }, signal);
  signal.throwIfAborted();
  if (!matchesFrontierOwner(response, owner)) throw new Error('Paper evidence belongs to another native owner or generation.');
  return paperFrontierSummary(response);
}

export interface PaperFrontierSummary {
  envelope: ConsumerEnvelope;
  run: { id: string; revision: string; source: string } | null;
  accountingDelivery: string | null;
  at: SourceClock | null;
  reasons: string[];
  state: string;
  comparable: boolean;
  relation: 'same' | 'behind' | null;
}

/** Keep identity and frontier facts, not financial ledgers or configuration payloads. */
export function paperFrontierSummary(response: PaperResponse): PaperFrontierSummary {
  const { snapshot } = response;
  const run = snapshot.run;
  const frozen = snapshot.reasons.includes('paper_frozen');
  const foreign = !!run && run.source_id !== response.source_identity;
  const inactive = snapshot.reasons.some(reason => [
    'run_not_active_at_cursor', 'stale_run_reload_required', 'run_source_clock_mismatch',
    'future_commands_fork_required', 'archived_not_live_projection',
  ].includes(reason));
  const accountingDelivery = run ? snapshot.delivery_index : null;
  const comparable = !!run && !foreign && !inactive
    && BigInt(snapshot.delivery_index) <= BigInt(response.delivery_index);
  return {
    envelope: { version: response.version, session_id: response.session_id, generation: response.generation,
      source_identity: response.source_identity, delivery_index: response.delivery_index },
    run: run ? { id: run.run_id, revision: run.revision, source: run.source_id } : null,
    accountingDelivery,
    at: run ? snapshot.at : null,
    reasons: snapshot.reasons,
    state: !run ? 'No configured run · no accounting prefix'
      : foreign ? 'Foreign source run · not current accounting'
        : frozen ? 'Frozen · last valid accounting prefix'
          : inactive ? 'Inactive accounting · inspect native reasons' : 'Native accounting prefix at read',
    comparable,
    relation: comparable ? BigInt(snapshot.delivery_index) === BigInt(response.delivery_index) ? 'same' : 'behind' : null,
  };
}

export interface CaptureFrontierSummary {
  id: string;
  label: string;
  status: ManagedRecording['status'];
  relation: 'owner' | 'admitted-source' | 'released-owner';
  scope: ManagedRecording['scope'] | null;
  instruments: number | null;
  channels: number | null;
  selectedIncluded: boolean | null;
  reasons: string[];
}

/** A null owner is released/unknown, never proof that this session owned a capture. */
export function captureFrontierSummaries(
  recordings: readonly ManagedRecording[], owner: FrontierOwner, selected: string | null,
  observedOwnedIds: ReadonlySet<string>,
): CaptureFrontierSummary[] {
  const summaries: CaptureFrontierSummary[] = [];
  for (const recording of recordings) {
    const relation = recording.session_id === owner.session_id ? 'owner'
      : owner.source.recording && owner.source.mode === 'replay' && recording.source_id === owner.source.id ? 'admitted-source'
        : recording.session_id === null && observedOwnedIds.has(recording.id) ? 'released-owner' : null;
    if (!relation) continue;
    const known = recordingScopeKnown(recording);
    summaries.push({ id: recording.id, label: recording.label, status: recording.status, relation,
      scope: known ? recording.scope : null,
      instruments: known ? recording.instruments.length : null,
      channels: known ? recording.channels.length : null,
      selectedIncluded: known && selected !== null ? recording.instruments.includes(selected) : null,
      reasons: recording.reasons });
  }
  return summaries;
}

export type RetentionFrontierSummary = Pick<NativeMarketData,
  'session_id' | 'generation' | 'source_identity' | 'cursor' | 'highwater' | 'gap' | 'has_more' | 'retention'>;

export function retentionFrontierSummary(response: NativeMarketData): RetentionFrontierSummary {
  const { session_id, generation, source_identity, cursor, highwater, gap, has_more, retention } = response;
  return { session_id, generation, source_identity, cursor, highwater, gap, has_more, retention };
}
