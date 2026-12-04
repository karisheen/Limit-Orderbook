import { useState } from 'react';
import type { Lane, Row } from './intelligence-client';

type FlowEntry = {
  row: Row;
  start: string | null;
  end: string | null;
  basis: string | null;
  clock: string | null;
  population: string | null;
  unit: string | null;
  continuity: { label: string; value: string | null }[];
  metrics: { label: string; value: string | null }[];
};
type Comparison = { identity: string; label: string; source: string; basis: string | null; clock: string | null; unit: string | null; entries: FlowEntry[] };
export interface FlowSliceModel {
  anchor: FlowEntry | null;
  synchronized: boolean;
  comparisons: Comparison[];
  keys: ReadonlySet<string>;
}
const metricUnits: Record<string, string> = { observed_cvd_btc: 'BTC', eligible_cvd_btc: 'BTC', cvd_btc: 'BTC', observed_net_btc: 'BTC', full_net_btc: 'BTC', signed_btc: 'BTC', eligible_signed_btc: 'BTC', signed_usdt: 'USDT', observed_net_usdt: 'USDT', divergence: 'dimensionless' };
const continuityNames: Record<string, true> = { coverage: true, segment: true, anchor_ns: true, expected_members: true, observed_members: true };

/** Join exact native intervals only; geometry and economic strings never participate. */
export function projectFlowSlice(lane: Lane, selected: string | null, appliedBasis?: string): FlowSliceModel {
  const columns = new Map(lane.columns.map((column, index) => [column.toLowerCase().replaceAll(' ', '_'), index]));
  const cell = (row: Row, ...names: string[]) => {
    for (const name of names) {
      const index = columns.get(name);
      if (index !== undefined) return row.values[index] ?? null;
    }
    return null;
  };
  const metricColumns = lane.columns.flatMap((label, index) => {
    const unit = metricUnits[label.toLowerCase().replaceAll(' ', '_')];
    return unit ? [{ label, index, unit }] : [];
  });
  // Production archive and observed schemas name each metric's unit, not a row unit.
  // Never substitute the lane's descriptive unit text for an unknown metric schema.
  const schemaUnit = [...new Set(metricColumns.map(column => column.unit))].sort().join('; ') || null;
  const continuityColumns = lane.columns.flatMap((label, index) => continuityNames[label.toLowerCase().replaceAll(' ', '_')] ? [{ label, index }] : []);
  const describe = (row: Row): Omit<FlowEntry, 'metrics' | 'continuity'> => ({
    row,
    start: cell(row, 'start_ns', 'time_start_ns'),
    end: cell(row, 'end_ns', 'time_end_ns'),
    basis: cell(row, 'basis') ?? appliedBasis ?? null,
    clock: cell(row, 'clock', 'clock_domain', 'time_basis'),
    population: cell(row, 'scope', 'population', 'leg'),
    unit: cell(row, 'unit', 'base_unit') ?? schemaUnit,
  });
  // Only the anchor and exact matches need metric and continuity allocations.
  const materialize = (entry: Omit<FlowEntry, 'metrics' | 'continuity'>): FlowEntry => ({
    ...entry,
    metrics: metricColumns.map(({ label, index }) => ({ label, value: entry.row.values[index] ?? null })),
    continuity: continuityColumns.map(({ label, index }) => ({ label, value: entry.row.values[index] ?? null })),
  });
  const anchorRow = lane.rows.find(row => row.key === selected);
  const anchor = anchorRow ? materialize(describe(anchorRow)) : null;
  const synchronized = anchor !== null && anchor.start !== null && anchor.end !== null && anchor.basis !== null && anchor.clock !== null && anchor.population !== null && anchor.unit !== null;
  const comparisons = new Map<string, Comparison>();
  const keys = new Set<string>();
  for (const row of lane.rows) {
    const entry = row === anchorRow && anchor ? anchor : describe(row);
    const identity = JSON.stringify([entry.population, entry.row.source, entry.basis, entry.clock, entry.unit]);
    let comparison = comparisons.get(identity);
    if (!comparison) {
      comparison = { identity, label: entry.population ?? 'Population unavailable', source: entry.row.source, basis: entry.basis, clock: entry.clock, unit: entry.unit, entries: [] };
      comparisons.set(identity, comparison);
    }
    if (synchronized && anchor && entry.population !== null
      && entry.start === anchor.start && entry.end === anchor.end
      && entry.basis === anchor.basis && entry.clock === anchor.clock
      && entry.unit !== null && entry.unit === anchor.unit) {
      comparison.entries.push(entry === anchor ? anchor : materialize(entry));
      keys.add(entry.row.key);
    }
  }
  return { anchor, synchronized, comparisons: [...comparisons.values()], keys };
}

function cursorTime(value: string | null): string {
  if (value === null) return 'Time unavailable';
  const ns = BigInt(value);
  const seconds = ns / 1_000_000_000n;
  const date = new Date(Number(seconds) * 1000);
  if (!Number.isFinite(date.getTime())) return `${value} ns`;
  const fraction = (ns % 1_000_000_000n).toString().padStart(9, '0').replace(/0+$/, '');
  return `${date.toISOString().replace('T', ' ').replace(/\.000Z$/, '')}${fraction ? `.${fraction}` : ''} UTC`;
}

function FlowEvidence({ lane, entry }: { lane: Lane; entry: FlowEntry }) {
  const [open, setOpen] = useState(false);
  return <details className="flow-slice-evidence" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Source / clock / segment<span className="flow-slice-sr"> · {entry.row.key}</span></summary>
    {open && <div className="flow-slice-evidence-body">
      <p className="flow-slice-key">{entry.row.key}</p>
      <dl>
        <div><dt>Source</dt><dd>{entry.row.source}</dd></div>
        <div><dt>Applied basis</dt><dd>{entry.basis ?? 'Unavailable'}</dd></div>
        <div><dt>Metric units</dt><dd>{entry.unit ?? 'Unavailable'}</dd></div>
        <div><dt>valid_ns</dt><dd>{entry.row.valid_ns ?? 'Unavailable'}</dd></div>
        <div><dt>known_ns</dt><dd>{entry.row.known_ns ?? 'Unavailable'}</dd></div>
        {lane.columns.map((label, index) => <div key={`${index}:${label}`}><dt>{label}</dt><dd>{entry.row.values[index] ?? 'Unavailable — not zero'}</dd></div>)}
      </dl>
    </div>}
  </details>;
}

export function FlowSlice({ lane, selected, slice, onSelect, evidence }: { lane: Lane; selected: string | null; slice: FlowSliceModel; evidence?: string; onSelect: (key: string, focusExact?: boolean) => void }) {
  const columns = new Map(lane.columns.map((column, index) => [column.toLowerCase().replaceAll(' ', '_'), index]));
  const cell = (row: Row, ...names: string[]) => {
    for (const name of names) {
      const index = columns.get(name);
      if (index !== undefined && row.values[index] != null) return row.values[index]!;
    }
    return null;
  };
  const primaryColumns = [
    { label: 'Observed increment', index: columns.get('observed_net_btc') ?? columns.get('signed_btc') },
    { label: 'CVD', index: columns.get('observed_cvd_btc') ?? columns.get('cvd_btc'), accumulated: true },
    { label: 'Eligible CVD', index: columns.get('eligible_cvd_btc'), accumulated: true },
    { label: 'Divergence · dimensionless', index: columns.get('divergence') },
  ];
  const supportColumns = ['coverage', 'observed_members', 'expected_members', 'native_rows'].flatMap(name => {
    const index = columns.get(name);
    return index === undefined ? [] : [{ label: lane.columns[index]!, index }];
  });
  const selectedAnchor = slice.anchor ? cell(slice.anchor.row, 'anchor_ns') : null;
  const selectedSegment = slice.anchor ? cell(slice.anchor.row, 'segment') : null;
  const accumulation = (row: Row) => {
    const anchor = cell(row, 'anchor_ns');
    const segment = cell(row, 'segment');
    const status = anchor === null || selectedAnchor === null ? 'unknown'
      : anchor !== selectedAnchor ? 'unmatched'
      : segment !== null && selectedSegment !== null && segment !== selectedSegment ? 'segment-mismatch' : 'same-anchor';
    return <small className="flow-slice-accumulation" data-flow-accumulation={status}>
      <strong>{status === 'unknown' ? 'Accumulation anchor unknown' : status === 'unmatched' ? 'Unmatched accumulation anchor' : status === 'segment-mismatch' ? 'Native segment differs' : 'Same supplied anchor_ns'}</strong>
      <span>anchor_ns: {anchor ?? 'Unavailable'} · segment: {segment ?? 'Unavailable'}</span>
    </small>;
  };
  return <section className="flow-slice flow-slice-ledger" aria-label="Synchronized flow comparison" data-testid="flow-slice">
    <div className="flow-slice-strip">
      <header><h4>Exact interval comparison</h4><span>{evidence && `${evidence} · `}Spot / perpetual · venue / consolidated · divergence</span></header>
      <label className="flow-slice-picker">Time cursor · exact row
        <select value={slice.anchor?.row.key ?? ''} onChange={event => onSelect(event.currentTarget.value, false)}>
          <option value="" disabled>Select an exact row</option>
          {lane.rows.map(row => <option key={row.key} value={row.key}>{cursorTime(cell(row, 'start_ns', 'time_start_ns'))} · {cell(row, 'scope', 'population', 'leg') ?? 'Scope unavailable'} · until {cursorTime(cell(row, 'end_ns', 'time_end_ns'))} · {row.status} · {row.source}</option>)}
        </select>
      </label>
      {slice.synchronized && slice.anchor ? <div className="flow-slice-context">
        <p><span>UTC interval</span><strong>{cursorTime(slice.anchor.start)} → {cursorTime(slice.anchor.end)}</strong></p>
        <p className="flow-slice-boundary">[{slice.anchor.start}, {slice.anchor.end}) ns · {slice.anchor.population} · {slice.anchor.basis} · {slice.anchor.clock}</p>
        <p className="flow-slice-boundary">Selected CVD anchor_ns: {selectedAnchor ?? 'Unavailable'} · segment: {selectedSegment ?? 'Unavailable'} · row anchors below are compared with this selection.</p>
      </div> : <p role="status">{slice.anchor ? 'Synchronization withheld: exact interval, basis, clock, population or metric unit unavailable.' : 'Select an exact row to link the time cursors. No substitute interval is selected.'}</p>}
    </div>
    <p className="flow-slice-rule">Exact intervals only · overlapping populations, never sum · missing is not zero.</p>
    {slice.synchronized && <div className="intelligence-plot-scroll flow-slice-scroll" role="region" aria-label="Exact flow comparison horizontal scroll" tabIndex={0}>
      <table className="flow-slice-table">
        <thead><tr>
          <th scope="col">Population / venue</th>
          {primaryColumns.map(column => <th scope="col" key={column.label} className="flow-slice-metric-heading"><span>{column.label}</span><strong>{column.index === undefined ? 'Not reported' : lane.columns[column.index]}</strong></th>)}
          <th scope="col">Support / continuity</th>
          <th scope="col">Exact row / evidence</th>
        </tr></thead>
        <tbody>{slice.comparisons.flatMap(comparison => comparison.entries.length === 0 ? [<tr key={comparison.identity} className="flow-slice-no-match">
          <th scope="row">{comparison.label}</th>
          <td colSpan={4}>No exact match · gap, omitted row or interval / basis / clock / unit mismatch. No nearest sample or zero fill.</td>
          <td>Unavailable</td>
          <td><details className="flow-slice-evidence"><summary>Source / basis / clock</summary><p>{comparison.source}<br />{comparison.basis ?? 'Basis unavailable'} · {comparison.clock ?? 'Clock unavailable'}{comparison.unit && ` · ${comparison.unit}`}</p></details></td>
        </tr>] : comparison.entries.map(entry => <tr key={entry.row.key} data-flow-key={entry.row.key} data-flow-leg={entry.population?.endsWith('perp') ? 'perp' : entry.population?.endsWith('spot') ? 'spot' : 'combined'} data-flow-status={entry.row.status} aria-selected={entry.row.key === selected}>
          <th scope="row"><span aria-hidden="true">{entry.population?.endsWith('perp') ? '□ ' : entry.population?.endsWith('spot') ? '○ ' : ''}</span>{comparison.label}</th>
          {primaryColumns.map(column => {
            const value = column.index === undefined ? null : entry.row.values[column.index] ?? null;
            return <td className="flow-slice-number" key={column.label} data-flow-metric={column.index === undefined ? undefined : lane.columns[column.index]} data-flow-missing={value === null || undefined}>
              <span data-flow-value="" className="flow-slice-value">{value ?? <span className="flow-slice-unavailable">{column.index === undefined ? 'Not reported' : 'Unavailable — not zero'}</span>}</span>
              {column.accumulated && column.index !== undefined && accumulation(entry.row)}
            </td>;
          })}
          <td className="flow-slice-support">
            <span className="flow-slice-status">{entry.row.status}</span>
            {supportColumns.map(column => <span className="flow-slice-support-value" key={column.label}><span>{column.label}</span> <strong>{entry.row.values[column.index] ?? 'Unavailable'}</strong></span>)}
            {entry.row.reason && <p>{entry.row.reason}</p>}
          </td>
          <td className="flow-slice-actions">
            <button type="button" aria-label={`Inspect ${entry.row.key}`} aria-pressed={entry.row.key === selected} onClick={() => onSelect(entry.row.key, true)}>Inspect<span aria-hidden="true"> ↗</span></button>
            <FlowEvidence lane={lane} entry={entry} />
          </td>
        </tr>))}</tbody>
      </table>
    </div>}
    <details className="flow-slice-method"><summary>Comparison rules / native metric definitions</summary><p>Native values only; CVD retains its own segment anchor. Archived flow and observed public prints are separate evidence. Venue and consolidated populations overlap: never sum these comparisons. Divergence is the server’s dimensionless value, not a client subtraction. Not reported means the native schema has no such column; unavailable means the row has no value. Source / clock / segment reveals every original column, including additional increments and quote-unit metrics.</p></details>
    {lane.omitted > 0 && <p className="flow-slice-rule">{lane.omitted} rows omitted from this page. Missing comparison rows are not evidence of zero activity.</p>}
  </section>;
}
