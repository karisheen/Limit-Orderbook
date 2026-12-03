import { useId, useLayoutEffect, useRef, useState } from 'react';
import { useIntelligence } from './useIntelligence';
import type { IntelligenceQuery, Lane } from './intelligence-client';
import { IntelligencePlot } from './IntelligencePlot';
import { useNativeTerminal } from './integration/NativeContext';
import './intelligence.css';
import './intelligence-plot.css';

const lanes = [
  ['datasets', 'Datasets & coverage', 'Publication, provenance and coverage'],
  ['flow', 'Cross-market CVD', 'Signed flow, segments and divergence'],
  ['cohort', 'Cohort positioning', 'Dated population and exposure support'],
  ['forced', 'Forced liquidations', 'Reported orders and fills'],
  ['thresholds', 'Reported thresholds', 'Account-reported, aggregate evidence'],
  ['zones', 'Liquidation zones', 'Conditional scenarios, not predictions'],
] as const;
type LaneId = typeof lanes[number][0];
type Draft = {
  basis: IntelligenceQuery['basis'];
  resolution: IntelligenceQuery['resolution'];
  bundle: string;
  known_ns: string;
  valid_ns: string;
  start_ns: string;
};
const initialDraft: Draft = { basis: 'aggregate', resolution: 'minute', bundle: '', known_ns: '', valid_ns: '', start_ns: '' };
const basisLabels = {
  aggregate: 'Aggregate event time', execution: 'Individual execution time',
  kline: 'Published kline time', observed: 'Observed flow evidence',
} as const;
const pageSize = 60;

function queryFrom(draft: Draft, reset: string): IntelligenceQuery {
  return {
    basis: draft.basis, resolution: draft.resolution, limit: pageSize, offset: 0, reset,
    ...(draft.bundle.trim() ? { bundle: draft.bundle.trim() } : {}),
    ...(draft.known_ns.trim() ? { known_ns: draft.known_ns.trim() } : {}),
    ...(draft.valid_ns.trim() ? { valid_ns: draft.valid_ns.trim() } : {}),
    ...(draft.start_ns.trim() ? { start_ns: draft.start_ns.trim() } : {}),
  };
}

function LaneMethod({ lane }: { lane: Lane }) {
  return <details className="intelligence-method-details">
    <summary>Coverage, method & scope</summary>
    <dl className="intelligence-method">
      <div><dt>Coverage & support</dt><dd>{lane.coverage}</dd></div>
      <div><dt>Method</dt><dd>{lane.formula}</dd></div>
      {lane.note && <div><dt>Scope & limitations</dt><dd>{lane.note}</dd></div>}
    </dl>
    <p>Historical evidence is independent of the native market cursor. Viewing never changes feeds, recording or Paper. Missing support is never zero.</p>
  </details>;
}

export function IntelligenceWorkbench({ active, initialLane = 'datasets' }: { active: boolean; initialLane?: LaneId }) {
  const { fence, connected } = useNativeTerminal();
  const id = useId();
  const workbenchRef = useRef<HTMLElement>(null);
  const tabRefs = useRef<Partial<Record<LaneId, HTMLButtonElement | null>>>({});
  const [laneId, setLaneId] = useState<LaneId>(initialLane);
  const [draft, setDraft] = useState<Draft>(initialDraft);
  const [query, setQuery] = useState<IntelligenceQuery>(() => queryFrom(initialDraft, '0'));
  const [selection, setSelection] = useState<{ identity: string; key: string } | null>(null);
  const [rowButtons] = useState(() => new Map<string, HTMLButtonElement>());
  const resetSequence = useRef(0);
  const { view, error, loading } = useIntelligence(active && connected, fence, query);
  const lane = view?.lanes.find(candidate => candidate.id === laneId);
  const laneTitle = lanes.find(candidate => candidate[0] === laneId)![1];
  const identity = `${fence}:${view?.bundle}:${view?.generation}:${laneId}`;
  const selected = lane?.rows.find(row => selection?.identity === identity && row.key === selection.key) ?? lane?.rows[0] ?? null;
  const offset = query.offset ?? 0;
  const limit = query.limit ?? pageSize;
  const controlled = /^controlled(?:[_ -]|$)/i.test(view?.evidence ?? '');
  const evidenceLabel = controlled ? 'CONTROLLED · SYNTHETIC' : view?.evidence.replaceAll('_', ' ').toUpperCase() ?? 'Awaiting publication';
  const hasPlot = lane && lane.id !== 'datasets' && lane.id !== 'cohort' && lane.tiles.length > 0;
  useLayoutEffect(() => {
    if (!active) return;
    // A direct drawer entry must not inherit the previous panel's scroll offset.
    const scroll = workbenchRef.current?.closest<HTMLElement>('.research-scroll');
    if (scroll) scroll.scrollTop = 0;
  }, [active]);
  const selectPlotRow = (key: string, focusExact = true) => {
    setSelection({ identity, key });
    if (focusExact) rowButtons.get(key)?.focus();
  };
  const refreshCurrent = () => {
    const next = { ...draft, bundle: '', known_ns: '', valid_ns: '', start_ns: '' };
    setDraft(next);
    setQuery(queryFrom(next, String(++resetSequence.current)));
  };
  if (!active) return null;

  return <section ref={workbenchRef} className="intelligence-workbench" data-testid="intelligence-workbench"
    data-bundle={view?.bundle ?? ''} data-generation={view?.generation ?? ''} data-lane={laneId} aria-label="Market intelligence" aria-busy={loading}>
    <div className="intelligence-masthead">
    <header className="intelligence-heading">
      <p className="intelligence-eyebrow">Local research · read only</p><h2>Market intelligence</h2>
    </header>
    <form className="intelligence-controls" aria-label="Intelligence view controls" onSubmit={event => {
      event.preventDefault();
      setQuery(queryFrom(draft, query.reset ?? '0'));
    }}>
      <div className="intelligence-control-row">
        <label>Time basis<select aria-label="Time basis" value={draft.basis} onChange={event => setDraft(current => ({ ...current, basis: event.target.value as Draft['basis'] }))}>
          {Object.entries(basisLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>Resolution<select aria-label="Resolution" value={draft.resolution} onChange={event => setDraft(current => ({ ...current, resolution: event.target.value as Draft['resolution'] }))}>
          <option value="minute">Minute</option><option value="hour">Hour</option><option value="day">Day</option>
          <option value="week">Week</option><option value="year">Year</option>
        </select></label>
        <button type="submit">Apply view</button>
        <button type="button" onClick={refreshCurrent}>Refresh current publication</button>
      </div>
      <details className="intelligence-time-controls">
        <summary>Time & publication</summary>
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
        tabIndex={laneId === key ? 0 : -1} title={description} onClick={() => setLaneId(key)}
        onKeyDown={event => {
          if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
          event.preventDefault();
          const next = event.key === 'Home' ? 0 : event.key === 'End' ? lanes.length - 1
            : (index + (event.key === 'ArrowRight' ? 1 : -1) + lanes.length) % lanes.length;
          const nextId = lanes[next]![0];
          setLaneId(nextId);
          tabRefs.current[nextId]?.focus();
        }}><span>{title}</span><small>{view?.lanes.find(candidate => candidate.id === key)?.status ?? 'Awaiting evidence'}</small></button>)}
    </div>

    <div className="intelligence-read-meta">
    <div className="intelligence-read-status" role="status" aria-live="polite">
      {!connected ? 'Native connection unavailable; evidence reads paused.' : loading ? 'Reading a bounded, manifest-pinned view…' : error ? 'Evidence read failed.'
        : view ? `${view.status} · ${query.known_ns ? 'As-known selection' : 'Current knowledge at read'} · ${basisLabels[view.basis as keyof typeof basisLabels] ?? view.basis} · ${view.resolution}`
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

    <section id={`${id}-lane`} role="tabpanel" aria-labelledby={`${id}-tab-${laneId}`} tabIndex={0} className="intelligence-lane">
      <header className="intelligence-lane-heading"><h3>{laneTitle}</h3>
        <div className="intelligence-evidence"><span>Evidence class</span><strong>{evidenceLabel}</strong>
          {lane && <span className="intelligence-state">{lane.status}</span>}</div>
      </header>
      {lane ? <>
        <dl className="intelligence-source">
          <div><dt>Source</dt><dd>{controlled && 'Controlled fixture · synthetic · '}{lane.source}</dd></div>
          <div><dt>Units</dt><dd>{lane.unit}</dd></div>
        </dl>
        {lane.id === 'flow' && <p className="intelligence-data-context">Observed CVD, not inferred positions · anchor: each contiguous segment. Exact segment and valid/known times remain in the inspector.</p>}
        {lane.id === 'zones' && <p className="intelligence-data-context">Assumption-based scenarios · not observed liquidations; alternatives are not additive.</p>}
        {lane.id === 'thresholds' && <p className="intelligence-data-context">Source-reported thresholds · not executed liquidations or a complete market inventory.</p>}
        {lane.id === 'forced' && <p className="intelligence-data-context">Source-native reports · not market-wide executed liquidation volume.</p>}
        {lane.id === 'cohort' && <p className="intelligence-data-context">Observed protocol subset · not people or market open interest.</p>}
        <LaneMethod lane={lane} />
        {hasPlot && <IntelligencePlot lane={lane} selected={selected?.key ?? null} onSelect={selectPlotRow} />}
        <section className="intelligence-selected" data-testid="intelligence-selected" aria-label="Selected exact evidence">
          <header><h4>Selected exact evidence</h4><span>{selected?.status ?? 'No row selected'}</span></header>
          {selected ? <>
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
          </> : <p>No rows on this page. Absence is not a measured zero. {lane.note}</p>}
        </section>
        <section className="intelligence-exact-section" aria-label="Exact evidence page">
          <header className="intelligence-page-heading"><div><h4>Exact evidence</h4>
            <p>{lane.rows.length} displayed · {lane.total} total · {lane.omitted} omitted from this page · offset {offset}</p></div>
            <nav aria-label="Exact evidence pages">
              <button type="button" disabled={loading || offset === 0} onClick={() => setQuery(current => ({ ...current, offset: Math.max(0, offset - limit) }))}>Previous page</button>
              <button type="button" disabled={loading || offset + lane.rows.length >= lane.total || lane.rows.length === 0}
                onClick={() => setQuery(current => ({ ...current, offset: offset + limit }))}>Next page</button>
            </nav>
          </header>
          <div className="intelligence-table-scroll" role="region" aria-label={`${laneTitle} exact table`} tabIndex={0}>
            <table data-testid="intelligence-exact">
              <caption>{laneTitle} · exact server values · {lane.unit}. Unavailable values retain their reasons; rows are not filtered by status.</caption>
              <thead><tr><th scope="col">Inspect row</th>{lane.columns.map((column, index) => <th scope="col" key={`${index}:${column}`}>{column}</th>)}
                <th scope="col">Status</th><th scope="col">Source</th><th scope="col">Valid UTC ns</th><th scope="col">Known UTC ns</th><th scope="col">Reason / limits</th>
              </tr></thead>
              <tbody>{lane.rows.map(row => <tr key={row.key} data-selected={selected?.key === row.key}>
                <th scope="row"><button type="button" ref={node => { if (node) rowButtons.set(row.key, node); else rowButtons.delete(row.key); }}
                  aria-label={`Inspect ${row.key}`} aria-pressed={selected?.key === row.key} onClick={() => setSelection({ identity, key: row.key })}>{row.key}</button></th>
                {row.values.map((value, index) => <td key={index}>{value ?? <span className="intelligence-null" title={row.reason ?? 'Unavailable'}>Unavailable</span>}</td>)}
                <td>{row.status}</td><td>{row.source}</td><td>{row.valid_ns ?? 'Not supplied'}</td><td>{row.known_ns ?? 'Not supplied'}</td><td>{row.reason ?? '—'}</td>
              </tr>)}</tbody>
            </table>
          </div>
          {lane.rows.length === 0 && <p className="intelligence-notice">No exact rows on this page. {lane.status}: {lane.note}</p>}
        </section>
      </> : <p className="intelligence-notice">{loading ? 'Waiting for this lane’s evidence.' : 'This lane has no published evidence in the current response. No values are substituted.'}</p>}
    </section>
  </section>;
}
