import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Source } from './api.ts';
import type { ManagedRecording } from './workflow-api.ts';
import { recordingCatalog, recordingLabel, recordingScopeKnown, settledRecordingStart, visibleRecordings } from './integration/recordingCatalog.ts';

const source: Source = { id: 'recorded-1', label: 'Recorded session', mode: 'replay', status: 'ready', synthetic: false, recording: true, duration_ns: null, streams: 2, reasons: [] };
const capture: ManagedRecording = { id: 'capture-1', label: 'Frozen capture', session_id: null, status: 'complete', source_id: source.id, reasons: [], scope: 'cohort', instruments: ['venue/BTC-USDT'], channels: [{ venue: 'venue', instrument_id: 'venue/BTC-USDT', stream: 'book' }] };

test('provisional start remains ambiguous until exact attachment or released terminal evidence', () => {
  const provisional: ManagedRecording = { ...capture, id: 'new-start', initiating_session_id: 'owner', status: 'recording', source_id: null };
  assert.equal(settledRecordingStart([], 'owner', []), undefined);
  assert.equal(settledRecordingStart([provisional], 'owner', []), undefined);
  assert.equal(settledRecordingStart([{ ...provisional, session_id: 'foreign' }], 'owner', []), undefined);
  assert.equal(settledRecordingStart([{ ...provisional, initiating_session_id: undefined, session_id: 'owner' }], 'owner', []), undefined);
  for (const status of ['recording', 'incomplete', 'error'] as const) {
    const active = { ...provisional, session_id: 'owner', status };
    assert.deepEqual(settledRecordingStart([active], 'owner', []), { action: 'start', recording: active });
    assert.equal(settledRecordingStart([active], 'owner', [active.id]), undefined);
  }
  for (const status of ['complete', 'incomplete', 'error'] as const) {
    const released = { ...provisional, status };
    assert.deepEqual(settledRecordingStart([released], 'owner', []), { action: 'start', recording: released });
    assert.equal(settledRecordingStart([{ ...released, session_id: 'foreign' }], 'owner', []), undefined);
    assert.equal(settledRecordingStart([released, { ...provisional, id: 'another-new-start' }], 'owner', []), undefined);
  }
});

test('released capture_start_failed settles as failed attachment, never successful start', () => {
  const failed: ManagedRecording = { ...capture, initiating_session_id: 'owner', status: 'error', source_id: null, reasons: ['capture_start_failed'] };
  assert.deepEqual(settledRecordingStart([failed], 'owner', []), { action: 'start-failed', recording: failed });
  assert.equal(settledRecordingStart([failed], 'replacement', []), undefined);
  assert.equal(settledRecordingStart([failed], 'owner', [failed.id]), undefined);
  assert.equal(settledRecordingStart([{ ...failed, status: 'recording' }], 'owner', []), undefined);
});

test('unknown listing never asserts empty, external identity or cached managed actions', () => {
  const unknown = recordingCatalog(null, [source], 'owner');
  assert.equal(unknown.managedState, 'unknown');
  assert.deepEqual(unknown.entries, []);
  const empty = recordingCatalog([], [source]);
  assert.equal(empty.managedState, 'empty');
  assert.equal(empty.entries[0].kind, 'registered');
  assert.equal(empty.entries[0].eligible, true);
  assert.deepEqual(recordingCatalog([], []).entries, []);
});

test('managed promotion joins only the exact source ID and never duplicates the linked descriptor', () => {
  const similar = { ...source, id: 'another-source' };
  const result = recordingCatalog([capture], [source, similar]);
  assert.deepEqual(result.entries.map(entry => entry.kind), ['managed', 'registered']);
  assert.equal(result.entries[0].source, source);
  assert.equal(result.entries[1].source, similar);
  assert.equal(result.entries[0].managed, capture);
  assert.equal(recordingCatalog([capture], [{ ...source, recording: false }]).entries.length, 1);
});

test('managed load requires released complete capture and ready exact recorded replay source', () => {
  assert.equal(recordingCatalog([capture], [source]).entries[0].eligible, true);
  for (const status of ['recording', 'incomplete', 'error'] as const) {
    assert.equal(recordingCatalog([{ ...capture, status }], [source]).entries[0].eligible, false);
  }
  for (const status of ['loading', 'unavailable', 'unexpected']) {
    const entry = recordingCatalog([capture], [{ ...source, status, reasons: ['native_reason'] }]).entries[0];
    assert.equal(entry.eligible, false);
    assert.deepEqual(entry.source?.reasons, ['native_reason']);
  }
  for (const changed of [{ ...source, mode: 'live' as const }, { ...source, mode: 'demo' as const }, { ...source, recording: false }]) {
    assert.equal(recordingCatalog([capture], [changed]).entries[0].eligible, false);
  }
  assert.equal(recordingCatalog([{ ...capture, session_id: 'foreign' }], [source], 'owner').entries[0].eligible, false);
  assert.equal(recordingCatalog([{ ...capture, source_id: null }], [source]).entries[0].eligible, false);
});

test('stale or lagging directory never enables load and asynchronous discovery preserves row identity', () => {
  const missing = recordingCatalog([capture], []).entries[0];
  const stale = recordingCatalog([capture], null);
  const ready = recordingCatalog([capture], [source]).entries[0];
  assert.equal(missing.eligible, false);
  assert.equal(missing.availability, 'Source readiness awaiting confirmation');
  assert.equal(stale.directoryKnown, false);
  assert.equal(stale.entries[0].eligible, false);
  assert.equal(stale.entries.length, 1);
  assert.equal(recordingCatalog([], null).entries.length, 0);
  assert.equal(missing.key, ready.key);
  assert.equal(stale.entries[0].key, ready.key);
  assert.equal(ready.eligible, true);
});

test('source-only entries preserve synthetic provenance, unknown scope and native readiness', () => {
  const entries = recordingCatalog([], [source, { ...source, id: 'fixture', synthetic: true }, { ...source, id: 'live', mode: 'live' }, { ...source, id: 'demo', recording: false }]).entries;
  assert.equal(entries.length, 3);
  assert.equal(entries[0].managed, null);
  assert.equal(entries[0].source?.duration_ns, null);
  assert.equal(entries[1].eligible, true);
  assert.equal(entries[1].source?.synthetic, true);
  assert.equal(entries[2].eligible, false);
  assert.ok(entries.every(entry => !entry.owned));
});

test('unverified source placeholders do not supply searchable provenance or sortable stream evidence', () => {
  for (const status of ['loading', 'unavailable']) {
    const placeholder = { ...source, id: 'placeholder', status, synthetic: false, streams: 0 };
    const entries = recordingCatalog([], [placeholder, source]).entries;
    assert.equal(entries[0].eligible, false);
    assert.equal(visibleRecordings(entries, 'placeholder synthetic:false', 'all', 'label').length, 0);
    assert.equal(visibleRecordings(entries, `placeholder ${status}`, 'all', 'label').length, 1);
    assert.equal(visibleRecordings(entries, '', 'all', 'streams')[0].source?.id, source.id);
  }
});

test('owned incomplete and error rows retain their frozen keys through every filter and search', () => {
  for (const status of ['recording', 'incomplete', 'error'] as const) {
    const owned = { ...capture, status, session_id: 'owner', reasons: ['capture_finalization_failed'] };
    const entry = recordingCatalog([owned], [source], 'owner').entries[0];
    assert.equal(entry.owned, true);
    assert.equal(entry.eligible, false);
    for (const filter of ['all', 'managed', 'registered', 'available', 'active', 'failed'] as const) {
      assert.deepEqual(visibleRecordings([entry], 'different selected instrument', filter, 'label'), [entry]);
    }
    assert.equal(entry.managed?.channels, capture.channels);
    assert.equal(entry.managed?.instruments, capture.instruments);
    assert.equal(entry.managed?.scope, 'cohort');
    assert.equal(recordingCatalog([owned], [source], 'another-owner').entries[0].owned, false);
  }
});

test('failed restart placeholders leave declared scope unavailable and do not await a replay source', () => {
  for (const status of ['error', 'incomplete'] as const) {
    const failed: ManagedRecording = { ...capture, status, source_id: null, scope: 'instrument', instruments: [], channels: [], reasons: ['capture_metadata_unreadable'] };
    for (const directory of [null, []]) {
      const entry = recordingCatalog([failed], directory).entries[0];
      assert.equal(recordingScopeKnown(failed), false);
      assert.equal(entry.availability, `${status} · no linked replay source · not replayable`);
      assert.equal(entry.eligible, false);
      assert.equal(entry.owned, false);
      assert.equal(entry.managed, failed);
      assert.equal(entry.managed?.scope, 'instrument');
      assert.deepEqual(entry.managed?.instruments, []);
      assert.deepEqual(entry.managed?.channels, []);
      assert.deepEqual(entry.managed?.reasons, ['capture_metadata_unreadable']);
      assert.equal(recordingLabel(entry), failed.label);
      assert.equal(recordingLabel({ ...entry, label: failed.id }), failed.id);
      assert.deepEqual(visibleRecordings([entry], 'capture_metadata_unreadable', 'failed', 'label'), [entry]);
    }
    assert.equal(recordingScopeKnown({ ...failed, instruments: capture.instruments }), true);
    assert.equal(recordingScopeKnown({ ...failed, channels: capture.channels }), true);
    assert.equal(recordingScopeKnown({ ...capture, status }), true);
  }
  assert.equal(recordingScopeKnown(capture), true);
});

test('search and filters use exact native fields and sorting does not rewrite evidence', () => {
  const failed = { ...capture, id: 'failed', label: 'A capture', status: 'incomplete' as const, source_id: null, reasons: ['missing_raw_context'] };
  const entries = recordingCatalog([capture, failed], [{ ...source, streams: 3 }, { ...source, id: 'external', label: 'Z source', streams: 9 }]).entries;
  const keys = entries.map(entry => entry.key);
  assert.equal(visibleRecordings(entries, 'venue/BTC-USDT book cohort', 'managed', 'label').length, 2);
  assert.equal(visibleRecordings(entries, 'missing_raw_context', 'failed', 'label')[0].managed, failed);
  assert.equal(visibleRecordings(entries, 'external synthetic:false', 'registered', 'streams')[0].source?.id, 'external');
  assert.equal(visibleRecordings(entries, '', 'available', 'streams')[0].source?.streams, 9);
  assert.equal(visibleRecordings(entries, 'absent', 'all', 'label').length, 0);
  assert.deepEqual(entries.map(entry => entry.key), keys);
  assert.equal(visibleRecordings(entries, '', 'all', 'status')[0].managed?.status, 'complete');
});

test('keys remain population-qualified and opaque labels are reserved for exact details', () => {
  const entries = recordingCatalog([{ ...capture, id: source.id, source_id: null }], [source]).entries;
  assert.notEqual(entries[0].key, entries[1].key);
  assert.equal(recordingLabel(entries[0]), capture.label);
  assert.equal(recordingLabel({ ...entries[1], label: source.id }), 'Registered recording');
  assert.equal(recordingLabel({ ...entries[1], label: 'https://operator.invalid/opaque' }), 'Registered recording');
});
