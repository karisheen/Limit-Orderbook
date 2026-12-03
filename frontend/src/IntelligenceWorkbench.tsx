import { memo, useCallback, useId, useLayoutEffect, useRef, useState } from 'react';
import { useIntelligence } from './useIntelligence';
import type { IntelligenceQuery, Lane, Row } from './intelligence-client';
import { IntelligencePlot } from './IntelligencePlot';
import { CohortTerrain } from './CohortTerrain';
import { useNativeTerminal } from './integration/NativeContext';
import './intelligence.css';
import './intelligence-plot.css';
import './flow-slice.css';
import './cohort-terrain.css';
import './projection-surface.css';

const lanes = [
  ['datasets', 'Datasets & coverage', 'Publication, provenance and coverage'],
  ['flow', 'Cross-market CVD', 'Signed flow, segments and divergence'],
  ['cohort', 'Cohort positioning', 'Dated population and exposure support'],
  ['forced', 'Forced liquidations', 'Reported orders and fills'],
  ['thresholds', 'Reported thresholds', 'Account-reported, aggregate evidence'],
  ['zones', 'Liquidation zones', 'Conditional scenarios, not predictions'],
] as const;
type LaneId = typeof lanes[number][0];
export type IntelligenceHandoff = {
  lane: LaneId;
  key: string;
  query: Required<Pick<IntelligenceQuery, 'basis' | 'resolution' | 'bundle' | 'known_ns' | 'valid_ns' | 'start_ns' | 'limit' | 'offset'>>;
};
type InspectionTarget = { lane: LaneId; key: string; fence: string; scope: 'cohort-grain' | 'snapshot' };
type Snapshot = { query: IntelligenceHandoff['query']; target: InspectionTarget | null };
type Draft = {
  basis: IntelligenceQuery['basis'];
  resolution: IntelligenceQuery['resolution'];
  limit: number;
  bundle: string;
  known_ns: string;
  valid_ns: string;
  start_ns: string;
};
const pageSize = 60;
const initialDraft: Draft = { basis: 'aggregate', resolution: 'minute', limit: pageSize, bundle: '', known_ns: '', valid_ns: '', start_ns: '' };
const basisLabels = {
  aggregate: 'Aggregate event time', execution: 'Individual execution time',
  kline: 'Published kline time', observed: 'Observed flow evidence',
} as const;

function queryFrom(draft: Draft, reset: string): IntelligenceQuery {
  return {
    basis: draft.basis, resolution: draft.resolution, limit: draft.limit, offset: 0, reset,
    ...(draft.bundle.trim() ? { bundle: draft.bundle.trim() } : {}),
    ...(draft.known_ns.trim() ? { known_ns: draft.known_ns.trim() } : {}),
    ...(draft.valid_ns.trim() ? { valid_ns: draft.valid_ns.trim() } : {}),
    ...(draft.start_ns.trim() ? { start_ns: draft.start_ns.trim() } : {}),
  };
}

function draftFrom(query: IntelligenceQuery): Draft {
  return {
    basis: query.basis, resolution: query.resolution, limit: query.limit ?? pageSize, bundle: query.bundle ?? '',
    known_ns: query.known_ns ?? '', valid_ns: query.valid_ns ?? '', start_ns: query.start_ns ?? '',
  };
}

function LaneMethod({ lane }: { lane: Lane }) {
  return <details className="intelligence-method-details">
    <summary>Coverage, source & method</summary>
    <dl className="intelligence-method">
      <div><dt>Coverage & support</dt><dd>{lane.coverage}</dd></div>
      <div><dt>Source</dt><dd>{lane.source}</dd></div>
      <div><dt>Method</dt><dd>{lane.formula}</dd></div>
      {lane.note && <div><dt>Scope & limitations</dt><dd>{lane.note}</dd></div>}
    </dl>
    <p>Historical evidence is independent of the native market cursor. Viewing never changes feeds, recording or Paper. Missing support is never zero.</p>
  </details>;
}

// The quote is navigation context, not a second numeric projection. Its labels
// and numbers come only from this row's native columns.
function selectedQuote(lane: Lane, row: Row) {
  const value = (column: string) => {
    const index = lane.columns.indexOf(column);
    return index < 0 ? null : row.values[index];
  };
  const price = value('Price low') && value('Price high')
    ? `[${value('Price low')}, ${value('Price high')}) ${value('Price unit') ?? 'native price'}`
    : null;
  const quantity = value('Base size') ? `${value('Base size')} ${value('Unit') ?? 'base'}` : null;
  let heading: string;
  let focus: string[];
  switch (lane.id) {
    case 'cohort':
      heading = [
        [value('Market'), value('Cohort')].filter(Boolean).join(' / ') || value('Row kind') || 'Cohort',
        value('Gross') && `Gross ${value('Gross')} ${value('Quote') ?? 'native quote'}`,
      ].filter(Boolean).join(' | ');
      focus = ['Quote', 'Long', 'Short', 'Net', 'Eligible accounts'];
      break;
    case 'zones':
    case 'thresholds':
      heading = [value('Side') && `${lane.id === 'zones' ? 'Model' : 'Reported'} ${value('Side')}`, price, quantity]
        .filter(Boolean).join(' | ') || value('State') || 'Unlocated interval';
      focus = ['State', 'Mark'];
      break;
    case 'forced':
      heading = [value('Instrument'), value('Role'), value('Value') && `${value('Value')} ${value('Unit') ?? ''}`]
        .filter(Boolean).join(' | ') || 'Source-native report';
      focus = ['Side', 'Kind', 'Uncertainty', 'Price low', 'Price high'];
      break;
    case 'flow': {
      const increment = value('observed_net_BTC') ?? value('signed_BTC');
      heading = [value('scope'), increment && `${increment} BTC observed increment`].filter(Boolean).join(' | ') || 'Flow segment';
      focus = ['segment', 'anchor_ns', 'observed_members', 'expected_members', 'CVD_BTC', 'observed_CVD_BTC', 'eligible_CVD_BTC', 'divergence'];
      break;
    }
    case 'datasets':
      heading = [value('leg'), value('product'), value('scope'), value('signed_BTC') && `${value('signed_BTC')} BTC signed`]
        .filter(Boolean).join(' | ') || 'Published data row';
      focus = ['period', 'coverage', 'native_rows', 'segment'];
      break;
  }
  return { heading, focus: focus.filter(column => lane.columns.includes(column)) };
}
const MemoIntelligencePlot = memo(IntelligencePlot);
const MemoCohortTerrain = memo(CohortTerrain);

const ExactRow = memo(function ExactRow({ row, selected, onSelect, rowButtons }: {
  row: Row; selected: boolean; onSelect: (key: string, focusExact?: boolean) => void;
  rowButtons: Map<string, HTMLButtonElement>;
}) {
  return <tr data-selected={selected}>
    <th scope="row"><button type="button" ref={node => { if (node) rowButtons.set(row.key, node); else rowButtons.delete(row.key); }}
      aria-label={`Inspect ${row.key}`} aria-pressed={selected} onClick={() => onSelect(row.key, false)}>{row.key}</button></th>
    {row.values.map((value, index) => <td key={index}>{value ?? <span className="intelligence-null" title={row.reason ?? 'Unavailable'}>Unavailable</span>}</td>)}
    <td>{row.status}</td><td>{row.source}</td><td>{row.valid_ns ?? 'Not supplied'}</td><td>{row.known_ns ?? 'Not supplied'}</td><td>{row.reason ?? '—'}</td>
  </tr>;
});

const ExactTable = memo(function ExactTable({ lane, laneTitle, selectedKey, onSelect, rowButtons }: {
  lane: Lane; laneTitle: string; selectedKey: string | null;
  onSelect: (key: string, focusExact?: boolean) => void; rowButtons: Map<string, HTMLButtonElement>;
}) {
  return <table data-testid="intelligence-exact">
    <caption>{laneTitle} · exact server values · {lane.unit}. Unavailable values retain their reasons; rows are not filtered by status.</caption>
    <thead><tr><th scope="col">Inspect row</th>{lane.columns.map((column, index) => <th scope="col" key={`${index}:${column}`}>{column}</th>)}
      <th scope="col">Status</th><th scope="col">Source</th><th scope="col">Valid UTC ns</th><th scope="col">Known UTC ns</th><th scope="col">Reason / limits</th>
    </tr></thead>
    <tbody>{lane.rows.map(row => <ExactRow key={row.key} row={row} selected={selectedKey === row.key}
      onSelect={onSelect} rowButtons={rowButtons} />)}</tbody>
  </table>;
});

export function IntelligenceWorkbench({ active, initialLane = 'datasets', initialArrival, onHandoff, handoffLabel }: {
  active: boolean;
  initialLane?: LaneId;
  initialArrival?: IntelligenceHandoff;
  onHandoff?: (context: IntelligenceHandoff) => void;
  handoffLabel?: 'Inspect alongside native charts' | 'Open in Research';
}) {
  const { fence, connected } = useNativeTerminal();
  const id = useId();
  const workbenchRef = useRef<HTMLElement>(null);
  const graphRef = useRef<HTMLDivElement>(null);
  const tabRefs = useRef<Partial<Record<LaneId, HTMLButtonElement | null>>>({});
  const [arrival] = useState(initialArrival);
  const [arrivalKey, setArrivalKey] = useState(initialArrival?.key ?? null);
  const [arrivalNoticeDismissed, setArrivalNoticeDismissed] = useState(false);
  const arrivalFocused = useRef(false);
  const arrivalNotice = useRef<HTMLParagraphElement>(null);
  const [laneId, setLaneId] = useState<LaneId>(initialArrival?.lane ?? initialLane);
  const [draft, setDraft] = useState<Draft>(() => initialArrival ? draftFrom(initialArrival.query) : initialDraft);
  const [query, setQuery] = useState<IntelligenceQuery>(() => initialArrival ? { ...initialArrival.query, reset: '0' } : queryFrom(initialDraft, '0'));
  const [returnSnapshot, setReturnSnapshot] = useState<Snapshot | null>(null);
  const [bookmark, setBookmark] = useState<Snapshot | null>(null);
  const [selection, setSelection] = useState<{ identity: string; key: string } | null>(null);
  const [inspection, setInspection] = useState<InspectionTarget | null>(null);
  const [rowButtons] = useState(() => new Map<string, HTMLButtonElement>());
  const resetSequence = useRef(0);
  const { view, error, loading } = useIntelligence(active && connected, fence, query);
  const lane = view?.lanes.find(candidate => candidate.id === laneId);
  const laneTitle = lanes.find(candidate => candidate[0] === laneId)![1];
  const identity = `${fence}:${view?.bundle}:${view?.generation}:${laneId}`;
  const inspectionTarget = inspection?.lane === laneId && inspection.fence === fence ? inspection : null;
  const requestedKey = arrivalKey && laneId === arrival?.lane ? arrivalKey : inspectionTarget?.key ?? null;
  const selected = selection?.identity === identity
    ? lane?.rows.find(row => row.key === selection.key) ?? null
    : requestedKey ? lane?.rows.find(row => row.key === requestedKey) ?? null : lane?.rows[0] ?? null;
  const selectedContext = lane && selected ? selectedQuote(lane, selected) : null;
  const offset = query.offset ?? 0;
  const limit = query.limit ?? pageSize;
  const controlled = /^controlled(?:[_ -]|$)/i.test(view?.evidence ?? '');
  const evidenceLabel = controlled ? 'CONTROLLED · SYNTHETIC' : view?.evidence.replaceAll('_', ' ').toUpperCase() ?? 'Awaiting publication';
  const hasPlot = lane && lane.id !== 'datasets' && lane.id !== 'cohort' && lane.tiles.length > 0;
  const resolvedQuery: IntelligenceHandoff['query'] | null = connected && !loading && !error && view?.status === 'ready'
    && view.bundle !== null && view.known_ns !== null && view.start_ns !== null && view.valid_ns !== null
    ? { basis: view.basis, resolution: view.resolution, bundle: view.bundle, known_ns: view.known_ns,
      start_ns: view.start_ns, valid_ns: view.valid_ns, offset, limit } : null;
  const priorCut = resolvedQuery && view?.published_ns !== null && view?.published_ns !== undefined
    && BigInt(view.published_ns) > 0n ? (BigInt(view.published_ns) - 1n).toString() : null;
  useLayoutEffect(() => {
    if (!connected || loading || error || view?.status !== 'ready') return;
    setDraft({
      basis: view.basis, resolution: view.resolution, limit, bundle: view.bundle ?? '',
      known_ns: view.known_ns ?? '', valid_ns: view.valid_ns ?? '', start_ns: view.start_ns ?? '',
    });
  }, [connected, loading, error, view, limit]);
  useLayoutEffect(() => {
    if (!active || !arrivalKey || arrivalNoticeDismissed || laneId !== arrival?.lane || arrivalFocused.current || loading || (!view && !error)) return;
    arrivalFocused.current = true;
    const target = selected ? rowButtons.get(selected.key) : arrivalNotice.current;
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: 'nearest' });
  }, [active, arrival, arrivalKey, arrivalNoticeDismissed, laneId, loading, view, error, selected, rowButtons]);
  useLayoutEffect(() => {
    if (!active) return;
    // A direct drawer entry must not inherit the previous panel's scroll offset.
    const scroll = workbenchRef.current?.closest<HTMLElement>('.research-scroll');
    if (scroll) scroll.scrollTop = 0;
  }, [active]);
  const selectPlotRow = useCallback((key: string, focusExact = true) => {
    setArrivalKey(null);
    setInspection(null);
    setSelection({ identity, key });
    if (focusExact) rowButtons.get(key)?.focus();
  }, [identity, rowButtons]);
  const currentTarget = (): InspectionTarget | null => {
    if (!selected) {
      return inspectionTarget ?? (requestedKey ? { lane: laneId, key: requestedKey, fence, scope: 'snapshot' } : null);
    }
    if (!resolvedQuery) return inspectionTarget;
    return {
      lane: laneId, key: selected.key, fence,
      scope: lane?.id === 'cohort' && selected.values[lane.columns.indexOf('Row kind')] === 'market cell'
        ? 'cohort-grain' : 'snapshot',
    };
  };
  const sameCut = (next: IntelligenceQuery) => resolvedQuery !== null
    && next.bundle === resolvedQuery.bundle && next.known_ns === resolvedQuery.known_ns
    && next.start_ns === resolvedQuery.start_ns && next.valid_ns === resolvedQuery.valid_ns
    && next.basis === resolvedQuery.basis && next.resolution === resolvedQuery.resolution;
  const temporalTarget = (next: IntelligenceQuery): InspectionTarget | null => {
    const current = resolvedQuery ?? query;
    if (sameCut(next)) return currentTarget();
    if (next.basis !== current.basis || next.resolution !== current.resolution
      || (next.limit ?? pageSize) !== (current.limit ?? pageSize)
      || (next.offset ?? 0) !== (current.offset ?? 0)) return null;
    const target = currentTarget();
    // Only native categorical grain identities are stable across publications.
    return target?.scope === 'cohort-grain' ? target : null;
  };
  const applySnapshot = (snapshot: Snapshot) => {
    setArrivalKey(null);
    setSelection(null);
    setInspection(snapshot.target?.lane === laneId && snapshot.target.fence === fence ? snapshot.target : null);
    setDraft(draftFrom(snapshot.query));
    setQuery({ ...snapshot.query, reset: String(++resetSequence.current) });
  };
  const inspectPriorPublication = () => {
    if (!resolvedQuery || priorCut === null) return;
    setReturnSnapshot(current => current ?? { query: resolvedQuery, target: currentTarget() });
    const next: IntelligenceQuery = { ...resolvedQuery, known_ns: priorCut };
    delete next.bundle;
    setArrivalKey(null);
    setSelection(null);
    setInspection(temporalTarget(next));
    setDraft(draftFrom(next));
    setQuery({ ...next, reset: String(++resetSequence.current) });
  };
  const refreshCurrent = () => {
    setArrivalKey(null);
    setSelection(null);
    setInspection(null);
    setReturnSnapshot(null);
    const next = { ...draft, bundle: '', known_ns: '', valid_ns: '', start_ns: '' };
    setDraft(next);
    setQuery(queryFrom(next, String(++resetSequence.current)));
  };
  const changeLane = (next: LaneId) => {
    if (next === laneId) return;
    setArrivalKey(null);
    setSelection(null);
    setInspection(null);
    setLaneId(next);
  };
  const changePage = (next: number) => {
    setArrivalKey(null);
    setSelection(null);
    // Pagination changes neither the population nor the applied cut. Retain an
    // outstanding exact inspection so returning to its page resolves that row.
    setInspection(inspectionTarget);
    setQuery(current => ({ ...current, offset: next }));
  };
  if (!active) return null;

  return <section ref={workbenchRef} className="intelligence-workbench" data-testid="intelligence-workbench"
    data-bundle={view?.bundle ?? ''} data-generation={view?.generation ?? ''} data-lane={laneId} aria-label="Market intelligence" aria-busy={loading}>
    <div className="intelligence-masthead">
    <header className="intelligence-heading">
      <p className="intelligence-eyebrow">Research desk</p><h2>Market intelligence</h2>
      <nav className="intelligence-jumps" aria-label="Research shortcuts">
        <button type="button" disabled={!hasPlot && lane?.id !== 'cohort'} onClick={() => {
          graphRef.current?.focus({ preventScroll: true });
          graphRef.current?.scrollIntoView({ block: 'start' });
        }}>Jump to graph</button>
        <button type="button" disabled={!selected} onClick={() => {
          const target = selected && rowButtons.get(selected.key);
          if (target) { target.focus({ preventScroll: true }); target.scrollIntoView({ block: 'center' }); }
        }}>Jump to selected row</button>
      </nav>
    </header>
    <form className="intelligence-controls" aria-label="Intelligence view controls" onChange={() => setArrivalNoticeDismissed(true)} onSubmit={event => {
      event.preventDefault();
      const next = queryFrom(draft, query.reset ?? '0');
      if (sameCut(next) && next.limit === limit) next.offset = offset;
      setInspection(temporalTarget(next));
      setArrivalKey(null);
      setSelection(null);
      setQuery(next);
    }}>
      <div className="intelligence-control-row">
        <label>Time basis<select aria-label="Time basis" value={draft.basis} onChange={event => setDraft(current => ({ ...current, basis: event.target.value as Draft['basis'] }))}>
          {Object.entries(basisLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>Resolution<select aria-label="Resolution" value={draft.resolution} onChange={event => setDraft(current => ({ ...current, resolution: event.target.value as Draft['resolution'] }))}>
          <option value="minute">Minute</option><option value="hour">Hour</option><option value="day">Day</option>
          <option value="week">Week</option><option value="year">Year</option>
        </select></label>
        <label>Rows per page<select aria-label="Rows per page" value={draft.limit}
          onChange={event => setDraft(current => ({ ...current, limit: Number(event.target.value) }))}>
          <option value={60}>60</option><option value={120}>120</option><option value={240}>240</option>
        </select></label>
        <button type="submit">Apply view</button>
        <button type="button" aria-label="Refresh current publication" onClick={refreshCurrent}>Refresh publication</button>
        <span className="intelligence-page-chip" aria-label={`Exact page ${Math.floor(offset / limit) + 1}, ${limit} rows per page`}>Page {Math.floor(offset / limit) + 1} / {limit} rows</span>
      </div>
      <div className="intelligence-snapshot-actions" role="group" aria-label="Historical snapshots">
        <button type="button" disabled={loading || priorCut === null} onClick={inspectPriorPublication}>Before this publication</button>
        <button type="button" disabled={loading || !returnSnapshot} onClick={() => {
          if (returnSnapshot) { applySnapshot(returnSnapshot); setReturnSnapshot(null); }
        }}>Return to original snapshot</button>
        <button type="button" disabled={loading || !resolvedQuery} onClick={() => {
          if (resolvedQuery) setBookmark({ query: resolvedQuery, target: currentTarget() });
        }}>Remember snapshot</button>
        <button type="button" disabled={loading || !bookmark} onClick={() => { if (bookmark) applySnapshot(bookmark); }}>Restore remembered snapshot</button>
      </div>
      <details className="intelligence-time-controls">
        <summary>Time & publication</summary>
        <p className="intelligence-snapshot-help">Before this publication uses its first local publication time minus 1 ns, inclusively, retaining the original valid window. An earlier publication may be unavailable. {priorCut === null && 'No usable publication cutoff is available. '}One remembered cut is kept only while this panel is open; no evidence payload is saved.</p>
        <p>Valid time describes the market evidence; known time limits what had been admitted locally. Blank cuts use the publication’s available window and current knowledge, not the native replay cursor.</p>
        <div className="intelligence-cut-fields">
          <label>Valid start · UTC ns<input name="start_ns" inputMode="numeric" pattern="-?[0-9]+" maxLength={20} placeholder="Available window start"
            value={draft.start_ns} onChange={event => setDraft(current => ({ ...current, start_ns: event.target.value }))} /></label>
          <label>Valid end · UTC ns<input name="valid_ns" inputMode="numeric" pattern="-?[0-9]+" maxLength={20} placeholder="Available window end"
            value={draft.valid_ns} onChange={event => setDraft(current => ({ ...current, valid_ns: event.target.value }))} /></label>
          <label>Known cutoff · UTC ns<input name="known_ns" inputMode="numeric" pattern="-?[0-9]+" maxLength={20} placeholder="Current knowledge"
            value={draft.known_ns} onChange={event => setDraft(current => ({ ...current, known_ns: event.target.value }))} /></label>
          <label className="intelligence-bundle-input">Bundle SHA-256<input name="bundle" spellCheck={false} autoComplete="off" pattern="[a-f0-9]{64}" maxLength={64} placeholder="Resolve from knowledge cutoff"
            value={draft.bundle} onChange={event => setDraft(current => ({ ...current, bundle: event.target.value }))} /></label>
        </div>
        <p>UTC nanoseconds and values remain exact strings. Start is inclusive; end is exclusive; knowledge cutoff is inclusive. Apply view submits these fields together.</p>
      </details>
    </form>
    </div>

    <div className="intelligence-lanes" role="tablist" aria-label="Intelligence lanes">
      {lanes.map(([key, title, description], index) => <button type="button" key={key}
        ref={node => { tabRefs.current[key] = node; }} id={`${id}-tab-${key}`} role="tab"
        data-testid={`intelligence-lane-${key}`} aria-selected={laneId === key} aria-controls={`${id}-lane`}
        tabIndex={laneId === key ? 0 : -1} title={description} onClick={() => changeLane(key)}
        onKeyDown={event => {
          if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
          event.preventDefault();
          const next = event.key === 'Home' ? 0 : event.key === 'End' ? lanes.length - 1
            : (index + (event.key === 'ArrowRight' ? 1 : -1) + lanes.length) % lanes.length;
          const nextId = lanes[next]![0];
          changeLane(nextId);
          tabRefs.current[nextId]?.focus();
        }}><span>{title}</span><small>{view?.lanes.find(candidate => candidate.id === key)?.status ?? 'Awaiting evidence'}</small></button>)}
    </div>

    <div className="intelligence-read-meta">
    <div className="intelligence-read-status" role="status" aria-live="polite">
      {!connected ? 'Native connection unavailable; evidence reads paused.' : loading ? 'Reading a bounded, manifest-pinned view…' : error ? 'Evidence read failed.'
        : view ? `${view.status === 'ready' ? '' : `${view.status} · `}${query.known_ns ? 'As-known selection' : 'Current knowledge at read'} · ${basisLabels[view.basis as keyof typeof basisLabels] ?? view.basis} · ${view.resolution}`
          : 'No evidence loaded.'}
    </div>
    {view && <details className="intelligence-publication">
      <summary>Exact publication & clocks</summary>
      <dl className="intelligence-clock-grid">
        <div className="intelligence-digest"><dt>Bundle SHA-256</dt><dd>{view.bundle ?? 'Unavailable'}</dd></div>
        <div><dt>First local publication · UTC ns</dt><dd>{view.published_ns ?? 'Unavailable'}</dd></div>
        <div><dt>Knowledge cutoff · UTC ns</dt><dd>{view.known_ns ?? 'Unavailable'}</dd></div>
        <div><dt>Valid start, inclusive · UTC ns</dt><dd>{view.start_ns ?? 'Unavailable'}</dd></div>
        <div><dt>Valid end, exclusive · UTC ns</dt><dd>{view.valid_ns ?? 'Unavailable'}</dd></div>
        <div><dt>Applied time basis</dt><dd>{view.basis}</dd></div>
        <div><dt>Applied resolution</dt><dd>{view.resolution}</dd></div>
        <div><dt>Evidence class</dt><dd>{view.evidence}</dd></div>
      </dl>
      <p>Publication is local availability, not historical exchange receipt. Pages retain the resolved publication and cuts; refresh explicitly to resolve current evidence.</p>
    </details>}
    </div>
    {error && <p className="intelligence-notice" role="alert">{error}</p>}
    {view?.reason && <p className="intelligence-notice">{view.reason}</p>}
    {arrivalKey && !arrivalNoticeDismissed && <p ref={arrivalNotice} tabIndex={-1} className="intelligence-notice" role="status" data-testid="intelligence-handoff-status">
      {loading ? 'Checking current access to the exact publication and row…'
        : !connected ? `Exact handoff unavailable: ${arrivalKey} · ${arrival?.lane}. Disconnected; no evidence is substituted.`
        : !resolvedQuery || !requestedKey || lane?.id !== arrival?.lane || selected?.key !== requestedKey
          ? `Exact handoff unavailable: ${arrivalKey} · ${arrival?.lane}. The row is missing from this page or current access does not permit a usable read. No replacement row is selected.`
          : `Exact handoff read under current access: ${requestedKey} · ${laneId}. Native charts retain their own market and clock.`}
    </p>}
    {inspectionTarget && <p className="intelligence-inspection-status" role="status" aria-live="polite"
      data-testid="intelligence-inspection-status">
      {loading ? 'Checking the selected exact row at this cut…'
        : resolvedQuery && selected?.key === inspectionTarget.key
          ? inspectionTarget.scope === 'cohort-grain' ? 'Same market cell matched at this cut.' : 'Remembered exact row matched at this snapshot.'
          : 'Selected exact row unavailable: it may be absent, withheld, or on another page. No replacement row is selected.'}
    </p>}

    <section id={`${id}-lane`} role="tabpanel" aria-labelledby={`${id}-tab-${laneId}`} tabIndex={0} className="intelligence-lane">
      <header className="intelligence-lane-heading"><div className="intelligence-lane-identity">
        <h3>{laneTitle}</h3>
        </div>
        <div className="intelligence-evidence"><strong>{evidenceLabel}</strong>
          {lane && <span className="intelligence-state">{lane.status}</span>}</div>
        {onHandoff && handoffLabel && <button type="button" className="intelligence-handoff-action"
          disabled={loading || !selected || !resolvedQuery} onClick={() => {
            if (selected && resolvedQuery) onHandoff({ lane: laneId, key: selected.key, query: resolvedQuery });
          }}>{handoffLabel}</button>}
      </header>
      {lane ? <>
        <dl className="intelligence-source">
          <div><dt>Page</dt><dd>{lane.rows.length} of {lane.total} · {lane.omitted} omitted</dd></div>
        </dl>
        {lane.id === 'flow' && <p className="intelligence-data-context">Observed CVD, not inferred positions · anchor: each contiguous segment. Exact segment and valid/known times remain in the inspector.</p>}
        {lane.id === 'zones' && <p className="intelligence-data-context">Assumption-based scenarios · not observed liquidations; alternatives are not additive.</p>}
        {lane.id === 'thresholds' && <p className="intelligence-data-context">Source-reported thresholds · not executed liquidations or a complete market inventory.</p>}
        {lane.id === 'forced' && <p className="intelligence-data-context">Source-native reports · not market-wide executed liquidation volume.</p>}
        <div className="intelligence-measurement">
        <div className="intelligence-field">
        {(hasPlot || lane.id === 'cohort') ? <div ref={graphRef} tabIndex={-1} className="intelligence-graph" aria-label={`${laneTitle} graph`}>
          {hasPlot && <MemoIntelligencePlot lane={lane} selected={selected?.key ?? null} onSelect={selectPlotRow}
            basis={view!.basis} startNs={view!.start_ns} endNs={view!.valid_ns} evidence={evidenceLabel} />}
          {lane.id === 'cohort' && <MemoCohortTerrain lane={lane} selected={selected?.key ?? null} onSelect={selectPlotRow} controlled={controlled} evidence={evidenceLabel} />}
        </div> : <div className="intelligence-coverage-field"><p className="intelligence-eyebrow">Publication inventory</p>
          <h4>Coverage before interpretation</h4><p>{lane.coverage}</p>
          <p>{lane.rows.length} exact rows on this page / {lane.total} total / {lane.omitted} omitted. Missing support is not a measured zero.</p>
        </div>}
        <LaneMethod lane={lane} />
        </div>
        <section className="intelligence-selected" data-testid="intelligence-selected" aria-label="Selected exact evidence">
          <header><div><p className="intelligence-eyebrow">Selected quote / exact row</p><h4>Contextual inspector</h4></div></header>
          {selected ? <>
            <p className="intelligence-selected-quote">{selectedContext?.heading}</p>
            <dl className="intelligence-selection-facts">
              {selectedContext?.focus.map(column => {
                const index = lane.columns.indexOf(column);
                return <div key={`${index}:${column}`}><dt>{column}</dt><dd>{selected.values[index] ?? 'Unavailable'}</dd></div>;
              })}
              <div><dt>Support</dt><dd>{selected.status}{selected.reason ? ` · ${selected.reason}` : ''}</dd></div>
              <div><dt>Units</dt><dd>{lane.unit}</dd></div>
              <div><dt>Valid · UTC ns</dt><dd>{selected.valid_ns ?? 'Not supplied'}</dd></div>
              <div><dt>Known · UTC ns</dt><dd>{selected.known_ns ?? 'Not supplied'}</dd></div>
            </dl>
            <details className="intelligence-identity-details">
              <summary>Identity & exact fields</summary>
              <p className="intelligence-row-key">{selected.key}</p>
              <dl className="intelligence-selected-values">
                {lane.columns.map((column, index) => <div key={`${index}:${column}`}><dt>{column}</dt>
                  <dd>{selected.values[index] ?? 'Unavailable'}</dd></div>)}
              </dl>
              <dl className="intelligence-row-provenance">
                <div><dt>Source</dt><dd>{selected.source}</dd></div>
                <div><dt>Valid time · UTC ns</dt><dd>{selected.valid_ns ?? 'Not supplied'}</dd></div>
                <div><dt>Known time · UTC ns</dt><dd>{selected.known_ns ?? 'Not supplied'}</dd></div>
                <div><dt>Reason / limitations</dt><dd>{selected.reason ?? 'No additional row reason supplied'}</dd></div>
              </dl>
            </details>
          </> : <p>{requestedKey ? 'The requested exact row is unavailable; it may be absent, withheld, or on another page. No replacement row is selected.' : 'No rows on this page. Absence is not a measured zero.'} {lane.note}</p>}
        </section>
        </div>
        <section className="intelligence-exact-section" aria-label="Exact evidence page">
          <header className="intelligence-page-heading"><div><h4>Exact evidence</h4>
            <p>{lane.rows.length} displayed · {lane.total} total · {lane.omitted} omitted from this page · offset {offset}. Pages change the read window, not evidence coverage; camera moves do not read again.</p></div>
            <nav aria-label="Exact evidence pages">
              <button type="button" disabled={loading || offset === 0} onClick={() => changePage(Math.max(0, offset - limit))}>Previous page</button>
              <button type="button" disabled={loading || offset + lane.rows.length >= lane.total || lane.rows.length === 0}
                onClick={() => changePage(offset + limit)}>Next page</button>
            </nav>
          </header>
          <div className="intelligence-table-scroll" role="region" aria-label={`${laneTitle} exact table`} tabIndex={0}>
            <ExactTable lane={lane} laneTitle={laneTitle} selectedKey={selected?.key ?? null}
              onSelect={selectPlotRow} rowButtons={rowButtons} />
          </div>
          {lane.rows.length === 0 && <p className="intelligence-notice">No exact rows on this page. {lane.status}: {lane.note}</p>}
        </section>
      </> : <p className="intelligence-notice">{loading ? 'Waiting for this lane’s evidence.' : 'This lane has no published evidence in the current response. No values are substituted.'}</p>}
    </section>
  </section>;
}
