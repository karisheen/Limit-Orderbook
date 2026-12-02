import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Source } from './api.ts';
import type { ManagedRecording, PaperResponse, WorkflowQuery } from './workflow-api.ts';
import { captureFrontierSummaries, matchesFrontierOwner, paperFrontierSummary, readOnlyPaperFrontier } from './integration/system-frontiers.ts';

const source: Source = { id: 'directory-demo', mode: 'demo', label: 'Demo', status: 'ready', synthetic: true, recording: false, duration_ns: null, streams: 1, reasons: [] };
const owner = { session_id: 'owner', generation: '2', source };
const at = { clock_id: 'source-clock', mono_ns: '9007199254740993', wall_ns: null };

function paperResponse(): PaperResponse {
  return {
    version: '1', session_id: owner.session_id, generation: owner.generation,
    source_identity: 'demo:native-identity', delivery_index: '0',
    snapshot: {
      run: { run_id: 'run-1', revision: '3', source_id: 'demo:native-identity', created_at: at, delivery_index: '0', parent_run_id: null,
        config: { balances: [], fees: [], feed_latency_ns: '0', decision_latency_ns: '0', order_latency_ns: '0', policy: {}, risk_models: [], funding_models: [] }, instrument_metadata: [] },
      delivery_index: '0', at, balances: [], orders: [], fills: [], positions: [], reasons: [], assumptions: [],
      perpetual_positions: [], funding_payments: [], liquidations: [],
      presentation: { orders_limit: 1, orders_total: 0, orders_omitted: 0, fills_limit: 1, fills_total: 0, fills_omitted: 0, fill_levels_limit: 20,
        funding_payments_limit: 1, funding_payments_total: 0, funding_payments_omitted: 0, liquidations_limit: 1, liquidations_total: 0, liquidations_omitted: 0 },
    },
  };
}

const capture: ManagedRecording = { id: 'capture-1', label: 'Capture', session_id: owner.session_id, status: 'recording', source_id: null,
  reasons: [], scope: 'cohort', instruments: ['selected'], channels: [{ venue: 'venue', instrument_id: 'selected', stream: 'book' }] };

test('read-only System inspection never dispatches the time-advancing live paper endpoint', async () => {
  const query: WorkflowQuery = async () => { assert.fail('Live paper inspection must not reach the native endpoint'); };
  const liveOwner = { ...owner, source: { ...source, mode: 'live' as const } };
  assert.equal(await readOnlyPaperFrontier(liveOwner, query, new AbortController().signal), null);
});

test('absent run cannot turn the snapshot delivery sentinel into an accounting prefix', () => {
  const response = paperResponse();
  response.snapshot.run = null;
  response.snapshot.reasons = ['not_configured'];
  response.delivery_index = '70';
  const summary = paperFrontierSummary(response);
  assert.equal(summary.accountingDelivery, null);
  assert.equal(summary.at, null);
  assert.equal(summary.comparable, false);
  assert.equal(summary.relation, null);
  assert.match(summary.state, /No configured run/);
  assert.equal(summary.envelope.delivery_index, '70');
});

test('configured accounting D0 is a real prefix, independent of directory source ID', () => {
  const summary = paperFrontierSummary(paperResponse());
  assert.equal(summary.accountingDelivery, '0');
  assert.equal(summary.comparable, true);
  assert.equal(summary.relation, 'same');
  assert.equal(summary.at?.mono_ns, '9007199254740993');
});

test('frozen observation gap preserves the financial prefix as the market advances', () => {
  const response = paperResponse();
  response.snapshot.delivery_index = '9007199254740993';
  response.delivery_index = '9007199254740994';
  response.snapshot.reasons = ['paper_frozen', 'observation_gap:analytical_queue_overflow', 'observation_gap'];
  const first = paperFrontierSummary(response);
  response.delivery_index = '9007199254740995';
  const later = paperFrontierSummary(response);
  assert.equal(first.relation, 'behind');
  assert.equal(later.relation, 'behind');
  assert.equal(later.accountingDelivery, first.accountingDelivery);
  assert.match(later.state, /Frozen/);
  assert.deepEqual(later.reasons, ['paper_frozen', 'observation_gap:analytical_queue_overflow', 'observation_gap']);
  assert.equal(later.at?.clock_id, 'source-clock');
});

test('foreign source, inactive clock and future accounting do not produce a comparable graphic', () => {
  const response = paperResponse();
  response.snapshot.run!.source_id = source.id;
  assert.equal(paperFrontierSummary(response).comparable, false);
  assert.match(paperFrontierSummary(response).state, /Foreign source/);
  response.snapshot.run!.source_id = response.source_identity;
  response.snapshot.reasons = ['run_source_clock_mismatch'];
  assert.equal(paperFrontierSummary(response).comparable, false);
  response.snapshot.reasons = [];
  response.snapshot.delivery_index = '1';
  assert.equal(paperFrontierSummary(response).comparable, false);
  assert.equal(matchesFrontierOwner({ session_id: 'other-owner', generation: '2' }, owner), false);
  assert.equal(matchesFrontierOwner({ session_id: 'owner', generation: '3' }, owner), false);
});

test('capture scope membership and quality cannot attribute foreign or unknown ownership', () => {
  const rows = [
    { ...capture, session_id: 'foreign' },
    { ...capture, id: 'released-unknown', session_id: null, status: 'complete' as const },
  ];
  assert.deepEqual(captureFrontierSummaries(rows, owner, 'selected', new Set()), []);
  const selectedElsewhere = captureFrontierSummaries([capture], owner, 'other', new Set())[0];
  assert.equal(selectedElsewhere.relation, 'owner');
  assert.equal(selectedElsewhere.selectedIncluded, false);
  assert.equal(selectedElsewhere.scope, 'cohort');
});

test('released capture requires prior exact ownership or an exact admitted recording source', () => {
  const released = { ...capture, session_id: null, status: 'incomplete' as const, reasons: ['observation_gap'], source_id: 'recorded-1' };
  const previouslyOwned = captureFrontierSummaries([released], owner, 'selected', new Set([released.id]));
  assert.equal(previouslyOwned[0].relation, 'released-owner');
  assert.equal(previouslyOwned[0].status, 'incomplete');
  assert.deepEqual(previouslyOwned[0].reasons, ['observation_gap']);
  const recordedOwner = { ...owner, source: { ...source, id: 'recorded-1', mode: 'replay' as const, recording: true } };
  assert.equal(captureFrontierSummaries([released], recordedOwner, 'selected', new Set())[0].relation, 'admitted-source');
  assert.deepEqual(captureFrontierSummaries([released], { ...recordedOwner, source: { ...recordedOwner.source, id: 'similar-source' } }, 'selected', new Set()), []);
  assert.deepEqual(captureFrontierSummaries([{ ...released, session_id: 'new-owner' }], owner, 'selected', new Set([released.id])), []);
});

test('failed capture placeholder scope remains unknown rather than measured zero', () => {
  const failed = { ...capture, status: 'error' as const, instruments: [], channels: [], reasons: ['capture_verification_failed'] };
  const summary = captureFrontierSummaries([failed], owner, 'selected', new Set())[0];
  assert.equal(summary.scope, null);
  assert.equal(summary.instruments, null);
  assert.equal(summary.channels, null);
  assert.equal(summary.selectedIncluded, null);
  assert.deepEqual(summary.reasons, ['capture_verification_failed']);
});
