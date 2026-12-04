import { useMemo, useRef, useState } from 'react';
import type { CSSProperties, KeyboardEvent } from 'react';
import type { IntelligencePlotProps } from './IntelligencePlot';
import type { Lane, Row } from './intelligence-client';
import { ProjectionSurface } from './ProjectionSurface';
import type { ProjectionMark } from './ProjectionSurface';

const cohorts = ['Long-only', 'Short-only', 'Mixed'] as const;
const metrics = ['Gross', 'Long', 'Short', 'Net', 'Bias'] as const;
type Metric = typeof metrics[number];
type Exact = { numerator: bigint; denominator: bigint };
type Cell = {
  row: Row; cohort: typeof cohorts[number]; marketKey: string; market: string;
  contract: string; dex: string; base: string; quote: string;
  values: Record<Metric, string | null>; exact: Record<Metric, Exact | null>;
  support: string | null; coverage: string | null;
};
type Partition = { key: string; source: string; quote: string; valid: string | null; known: string | null; cells: Cell[] };
const abs = (value: bigint) => value < 0n ? -value : value;
const belowResolutionLabel = 'Nonzero below projection resolution; not zero';

/** Bound work before BigInt construction. No economic string passes through Number. */
function exactValue(value: string | null): Exact | null {
  if (value === null || value.length > 4096) return null;
  // cohort._ratio emits finite decimal text on BOTH sides of the slash.
  const parts = /^([+-]?)(\d+)(?:\.(\d+))?(?:\/([+-]?)(\d+)(?:\.(\d+))?)?$/.exec(value);
  if (!parts) return null;
  const numeratorDigits = parts[3] ?? '';
  const denominatorDigits = parts[6] ?? '';
  let numerator = (parts[1] === '-' ? -1n : 1n) * BigInt(parts[2]! + numeratorDigits);
  let denominator = parts[5] === undefined ? 1n : (parts[4] === '-' ? -1n : 1n) * BigInt(parts[5] + denominatorDigits);
  if (denominator === 0n) return null;
  const scaleDifference = denominatorDigits.length - numeratorDigits.length;
  if (scaleDifference > 0) numerator *= 10n ** BigInt(scaleDifference);
  else if (scaleDifference < 0) denominator *= 10n ** BigInt(-scaleDifference);
  return denominator < 0n ? { numerator: -numerator, denominator: -denominator } : { numerator, denominator };
}

/** Bias is a separate calibrated color channel; null is not a balanced reading. */
function normalizedBias(cell: Cell): number | null {
  const value = metricValue(cell, 'Bias');
  return value ? Number(value.numerator * 1_000_000_000n / value.denominator) / 1_000_000_000 : null;
}

function direction(cell: Cell): { tone: ProjectionMark['tone']; label: string } {
  const value = metricValue(cell, 'Bias') ?? metricValue(cell, 'Net');
  if (!value) return { tone: 'neutral', label: '? Direction unavailable' };
  if (value.numerator > 0n) return { tone: 'positive', label: '+ Long leaning' };
  if (value.numerator < 0n) return { tone: 'negative', label: '− Short leaning' };
  return { tone: 'neutral', label: '= Balanced' };
}

function readCohorts(lane: Lane) {
  const columns = new Map(lane.columns.map((column, index) => [column, index]));
  const value = (row: Row, column: string) => row.values[columns.get(column) ?? -1] ?? null;
  const partitions = new Map<string, Partition>();
  const excluded: { key: string; reason: string }[] = [];
  let marketRows = 0;
  for (const row of lane.rows) {
    if (value(row, 'Row kind') !== 'market cell') continue;
    marketRows += 1;
    const cohort = value(row, 'Cohort');
    const market = value(row, 'Market');
    const contract = value(row, 'Contract');
    const dex = value(row, 'DEX');
    const base = value(row, 'Base');
    const quote = value(row, 'Quote');
    if (!cohorts.includes(cohort as Cell['cohort']) || !market || !contract || dex === null || !base || !quote || !row.source) {
      excluded.push({ key: row.key, reason: row.reason ?? 'Categorical identity, source or quote unavailable; no substitute identity inferred.' });
      continue;
    }
    const key = JSON.stringify([row.source, quote, row.valid_ns, row.known_ns]);
    let partition = partitions.get(key);
    if (!partition) {
      partition = { key, source: row.source, quote, valid: row.valid_ns, known: row.known_ns, cells: [] };
      partitions.set(key, partition);
    }
    const values = { Gross: value(row, 'Gross'), Long: value(row, 'Long'), Short: value(row, 'Short'), Net: value(row, 'Net'), Bias: value(row, 'Bias') };
    partition.cells.push({
      row, cohort: cohort as Cell['cohort'], marketKey: JSON.stringify([row.source, market, contract, dex, base, quote]),
      market, contract, dex, base, quote, values,
      exact: { Gross: exactValue(values.Gross), Long: exactValue(values.Long), Short: exactValue(values.Short), Net: exactValue(values.Net), Bias: exactValue(values.Bias) },
      support: value(row, 'Eligible accounts'), coverage: value(row, 'Coverage and attrition'),
    });
  }
  return { partitions: [...partitions.values()], excluded, marketRows };
}

function metricValue(cell: Cell, metric: Metric): Exact | null {
  const exact = cell.exact[metric];
  if (!exact || /unavailable|missing|suppressed|withheld|unsupported|stale|gap|invalid/i.test(cell.row.status)) return null;
  if (metric === 'Bias' && abs(exact.numerator) > exact.denominator) return null;
  if (metric !== 'Net' && metric !== 'Bias' && exact.numerator < 0n) return null;
  return exact;
}

function cellLabel(cell: Cell, metric: Metric) {
  return `${cell.cohort} · ${cell.market} · contract ${cell.contract} · DEX ${cell.dex || '(native)'} · ${cell.base}/${cell.quote}; ${metric} ${cell.values[metric] ?? 'Unavailable'}${metric === 'Bias' ? ' dimensionless' : ` ${cell.quote}`}; ${direction(cell).label}; bias ${cell.values.Bias ?? 'Unavailable'}; eligible accounts ${cell.support ?? 'Unavailable'}; ${cell.row.status}`;
}

function projectPartition(partition: Partition, metric: Metric) {
  const markets = [...new Map(partition.cells.map(cell => [cell.marketKey, cell])).values()];
  const marketIndexes = new Map(markets.map((cell, index) => [cell.marketKey, index]));
  const cellGrid = new Map<number, Cell[]>();
  const missing: Cell[] = [];
  const available: { cell: Cell; value: Exact }[] = [];
  let maximum: Exact = { numerator: metric === 'Bias' ? 1n : 0n, denominator: 1n };
  let maximumLabel = metric === 'Bias' ? '1' : '0';
  for (const cell of partition.cells) {
    const slot = cohorts.indexOf(cell.cohort) * markets.length + marketIndexes.get(cell.marketKey)!;
    const siblings = cellGrid.get(slot);
    if (siblings) siblings.push(cell);
    else cellGrid.set(slot, [cell]);
    const value = metricValue(cell, metric);
    if (!value) { missing.push(cell); continue; }
    available.push({ cell, value });
    if (abs(value.numerator) * maximum.denominator > maximum.numerator * value.denominator) {
      maximum = { numerator: abs(value.numerator), denominator: value.denominator };
      maximumLabel = cell.values[metric]!.replace(/^[+-]/, '').replace(/\/-/, '/');
    }
  }
  const belowResolution = new Set<string>();
  const magnitudes = new Map<string, number>();
  const marks: ProjectionMark[] = available.map(({ cell, value }) => {
    // Exact cross-products establish the scale; only a bounded normalized integer becomes float.
    const height = maximum.numerator === 0n ? 0 : Number(value.numerator * maximum.denominator * 1_000_000_000n / (value.denominator * maximum.numerator)) / 1_000_000_000;
    if (height === 0 && value.numerator !== 0n) belowResolution.add(cell.row.key);
    magnitudes.set(cell.row.key, Math.abs(height));
    const x = marketIndexes.get(cell.marketKey)!;
    const y = cohorts.indexOf(cell.cohort);
    const xGutter = .055 / markets.length;
    const yGutter = .045 / cohorts.length;
    return { key: cell.row.key, x0: x / markets.length + xGutter, x1: (x + 1) / markets.length - xGutter,
      y0: y / cohorts.length + yGutter, y1: (y + 1) / cohorts.length - yGutter, height,
      tone: direction(cell).tone, bias: normalizedBias(cell) ?? undefined,
      label: cellLabel(cell, metric) + (value.numerator === 0n ? '; Exact zero' : height === 0 ? `; ${belowResolutionLabel}` : '') };
  });
  const ordered = [...cellGrid.keys()].sort((a, b) => a - b).flatMap(slot => cellGrid.get(slot)!);
  return { ...partition, markets, marks, magnitudes, missing, belowResolution, maximumLabel: available.length === 0 ? 'Unavailable' : maximumLabel, cellGrid, ordered };
}

/** Categorical cells only: never consume server summary tiles or rank across quote/source fences. */
export function projectCohortTerrain(lane: Lane, metric: Metric = 'Gross') {
  const model = readCohorts(lane);
  return { ...model, partitions: model.partitions.map(partition => projectPartition(partition, metric)) };
}

export function CohortTerrain({ lane, selected, onSelect, controlled = false, evidence }: IntelligencePlotProps & { controlled?: boolean; evidence?: string }) {
  const [metric, setMetric] = useState<Metric>('Gross');
  const [choice, setChoice] = useState<{ key: string; selectedAt: string | null } | null>(null);
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  const marketHeaders = useRef(new Map<string, HTMLTableCellElement>());
  const model = useMemo(() => readCohorts(lane), [lane]);
  const selectedPartition = model.partitions.find(partition => partition.cells.some(cell => cell.row.key === selected));
  const partition = (choice?.selectedAt === selected ? model.partitions.find(candidate => candidate.key === choice.key) : selectedPartition)
    ?? selectedPartition ?? model.partitions.reduce<Partition | undefined>((best, candidate) =>
      !best || candidate.cells.length > best.cells.length ? candidate : best, undefined);
  const projection = useMemo(() => partition ? projectPartition(partition, metric) : null, [partition, metric]);
  const selectedRow = selected === null ? undefined : lane.rows.find(row => row.key === selected);
  const selectedCell = selectedPartition?.cells.find(cell => cell.row.key === selected);
  const [marketChoice, setMarketChoice] = useState<{ key: string; partition: string; selectedAt: string | null } | null>(null);
  const focusedMarket = projection?.markets.find(cell => cell.marketKey ===
    (marketChoice?.partition === projection.key && marketChoice.selectedAt === selected ? marketChoice.key : selectedCell?.marketKey))
    ?? projection?.markets[0];
  const visibleSelection = partition?.cells.some(cell => cell.row.key === selected) ?? false;
  const completePage = lane.omitted === 0 && lane.rows.length === lane.total && model.excluded.length === 0;
  const move = (event: KeyboardEvent<HTMLButtonElement>, key: string) => {
    if (!projection || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
    const ordered = projection.ordered;
    const index = ordered.findIndex(cell => cell.row.key === key);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? ordered.length - 1
      : (index + (event.key === 'ArrowLeft' || event.key === 'ArrowUp' ? -1 : 1) + ordered.length) % ordered.length;
    const row = ordered[next]!.row;
    event.preventDefault();
    buttons.current.get(row.key)?.focus();
    onSelect(row.key, false);
  };
  const matrix = projection && <div className="cohort-terrain-plan" role="region" aria-label="Exact categorical positioning matrix" tabIndex={0}>
    <table style={{ minWidth: `${88 + projection.markets.length * 94}px` }}><caption>{metric} · exact source values · {metric === 'Bias' ? 'dimensionless' : projection.quote}. {completePage ? 'Empty cells: no published cell, never zero.' : 'Empty cells: not on this page; publication unknown, never zero.'}</caption>
      <thead><tr><th scope="col">Cohort / market</th>{projection.markets.map((cell, index) => <th scope="col" key={cell.marketKey}
        data-focused={focusedMarket?.marketKey === cell.marketKey}
        ref={node => { if (node) marketHeaders.current.set(cell.marketKey, node); else marketHeaders.current.delete(cell.marketKey); }}
        aria-label={`${cell.market} · contract ${cell.contract} · DEX ${cell.dex || '(native)'} · ${cell.base}/${cell.quote}`}
        title={`${cell.contract} · DEX ${cell.dex || '(native)'} · ${cell.base}/${cell.quote}`}>
        <strong>{index + 1} · {cell.market}</strong><small>{cell.base}/{cell.quote}</small>
      </th>)}</tr></thead>
      <tbody>{cohorts.map((cohort, cohortIndex) => <tr key={cohort}><th scope="row">{cohort}</th>{projection.markets.map((market, marketIndex) => {
        const cells = projection.cellGrid.get(cohortIndex * projection.markets.length + marketIndex);
        return <td key={market.marketKey} data-focused={focusedMarket?.marketKey === market.marketKey}>{!cells ? <span className="cohort-terrain-hole">{completePage ? 'No published cell' : 'Not on this page'}<br /><small>{completePage ? 'Not zero' : 'Publication unknown · not zero'}</small></span> : cells.map(cell => {
          const value = metricValue(cell, metric);
          const bias = metricValue(cell, 'Bias');
          const biasStrength = normalizedBias(cell);
          const magnitude = projection.magnitudes.get(cell.row.key) ?? 0;
          return <button type="button" key={cell.row.key} data-direction={direction(cell).tone}
            data-bias={bias === null ? 'unknown' : bias.numerator > 0n ? 'positive' : bias.numerator < 0n ? 'negative' : 'zero'}
            data-available={value !== null}
            data-selected={selected === cell.row.key} aria-pressed={selected === cell.row.key}
            aria-label={cellLabel(cell, metric) + (projection.belowResolution.has(cell.row.key) ? `; ${belowResolutionLabel}` : '')}
            style={{ '--bias-strength': `${Math.max(7, Math.abs(biasStrength ?? 0) * 56)}%` } as CSSProperties}
            ref={node => { if (node) buttons.current.set(cell.row.key, node); else buttons.current.delete(cell.row.key); }}
            onClick={event => onSelect(cell.row.key, event.detail === 0)} onKeyDown={event => move(event, cell.row.key)}>
            <span className="cohort-terrain-value"><strong>{cell.values[metric] ?? 'Unavailable'}</strong><span className="cohort-terrain-direction" aria-hidden="true">{bias === null ? '?' : bias.numerator > 0n ? '+' : bias.numerator < 0n ? '−' : '='}</span></span>
            <span className="cohort-terrain-rule" aria-hidden="true"><span style={{ width: `${magnitude * 100}%`, minWidth: value !== null && value.numerator !== 0n ? '1px' : 0 }} /></span>
            {(value === null || value.numerator === 0n || projection.belowResolution.has(cell.row.key)) && <small>{value === null ? '× Not projected' : value.numerator === 0n ? '= Exact zero' : belowResolutionLabel}</small>}
          </button>;
        })}</td>;
      })}</tr>)}</tbody>
    </table>
  </div>;

  return <figure className="cohort-terrain" data-testid="cohort-terrain" aria-label="Cohort positioning instrument">
    <figcaption className="cohort-terrain-heading">
      <h4>Cohort inventory</h4>
      <strong className="cohort-terrain-evidence" data-testid="cohort-evidence">{controlled ? 'CONTROLLED · SYNTHETIC' : evidence ?? 'Evidence class not supplied'}</strong>
      <span>{lane.status}</span>
    </figcaption>
    <div className="cohort-terrain-band">
      {projection && <span><strong>Quote</strong> {projection.quote} · Snapshot {model.partitions.indexOf(partition!) + 1}</span>}
      <span>{lane.rows.length} of {lane.total} rows · {model.marketRows} market cells · {lane.omitted} omitted</span>
    </div>
    {!projection ? <div className="cohort-terrain-empty" role="status">
      <p>No projectable market cells on this page. Original quote inventory and the exact table remain available below; summary rows never become invented market geometry.</p>
      <p>{lane.status}: {lane.note}</p>
      {[...new Set(lane.rows.map(row => row.reason).filter((reason): reason is string => reason !== null))].map(reason => <p key={reason}>{reason}</p>)}
    </div> : <>
      <div className="cohort-terrain-controls">
        <label>Source / quote / snapshot<select aria-label="Positioning source and quote" value={projection.key}
          onChange={event => setChoice({ key: event.target.value, selectedAt: selected })}>
          {model.partitions.map((candidate, index) => <option key={candidate.key} value={candidate.key}>{candidate.source} · {candidate.quote} · Snapshot {index + 1}</option>)}
        </select></label>
        <label>Measure<select aria-label="Positioning metric" value={metric} onChange={event => setMetric(event.target.value as Metric)}>
          {metrics.map(candidate => <option key={candidate} value={candidate}>{candidate}</option>)}
        </select></label>
        <label>Market locator<select aria-label="Positioning market" value={focusedMarket?.marketKey ?? ''}
          onChange={event => {
            setMarketChoice({ key: event.target.value, partition: projection.key, selectedAt: selected });
            marketHeaders.current.get(event.target.value)?.scrollIntoView({ block: 'nearest', inline: 'center' });
          }}>
          {projection.markets.map((cell, index) => <option key={cell.marketKey} value={cell.marketKey}>{index + 1} · {cell.market}</option>)}
        </select></label>
      </div>
      <p className="cohort-terrain-domain">{projection.markets.length} markets × 3 cohorts · {projection.cells.length} published cells · {projection.missing.length} unprojected · {model.marketRows - projection.cells.length} outside partition. Observed subset, not people or market open interest.</p>
      <div className="cohort-terrain-workspace">
      <ProjectionSurface title={`${metric} · ${projection.quote}`}
        evidenceClass={controlled ? 'CONTROLLED · SYNTHETIC' : evidence}
        marks={projection.marks} selected={selected} onSelect={key => onSelect(key, false)}
        instrument="positioning" heightDomain={metric === 'Gross' || metric === 'Long' || metric === 'Short' ? 'positive' : 'signed'}
        xAxis="Native market" yAxis="Inventory cohort"
        heightAxis={`${metric} · ${metric === 'Bias' ? 'dimensionless' : projection.quote} · zero plane; absolute scale ${projection.maximumLabel}`}
        heightMaximum={projection.maximumLabel} heightUnit={metric === 'Bias' ? 'dimensionless' : projection.quote}
        selectionBadge={selectedCell && visibleSelection ? `${selectedCell.market} · ${selectedCell.cohort} · ${metric} ${selectedCell.values[metric] ?? 'Unavailable'}${metric === 'Bias' ? '' : ` ${selectedCell.quote}`}` : undefined}
        locatedMarket={focusedMarket ? { at: (projection.markets.indexOf(focusedMarket) + .5) / projection.markets.length, label: focusedMarket.market } : undefined}
        xTicks={projection.markets.map((cell, index) => ({ at: (index + .5) / projection.markets.length, displayLabel: cell.market, label: `${cell.market} · ${cell.contract} · ${cell.dex || '(native)'} · ${cell.base}/${cell.quote} · source ${projection.source}` }))}
        yTicks={cohorts.map((cohort, index) => ({ at: (index + .5) / cohorts.length, displayLabel: cohort, label: cohort }))}
        initialMode="perspective" plan={matrix} />
      <div className="cohort-terrain-tape">
        {focusedMarket && <div className="cohort-terrain-market-focus" aria-label="Located native market">
          <span className="cohort-terrain-overline">MARKET / {projection.markets.indexOf(focusedMarket) + 1} OF {projection.markets.length}</span>
          <strong>{focusedMarket.market}</strong>
        </div>}
        {focusedMarket && <div className="cohort-terrain-slice" role="group" aria-label="Located market cohort values">
          {cohorts.map((cohort, cohortIndex) => {
            const cells = projection.cellGrid.get(cohortIndex * projection.markets.length + projection.markets.indexOf(focusedMarket));
            return <div key={cohort}><span>{cohort}</span>{cells ? cells.map(cell => <button type="button" key={cell.row.key}
              aria-label={cellLabel(cell, metric)} aria-pressed={selected === cell.row.key}
              onClick={event => onSelect(cell.row.key, event.detail === 0)}>
              <strong>{cell.values[metric] ?? 'Unavailable'}</strong><small>{direction(cell).label}</small>
              {metricValue(cell, metric) === null && <small>× Not projected</small>}
            </button>) : <small>{completePage ? 'No published cell · Not zero' : 'Not on this page · Publication unknown · not zero'}</small>}</div>;
          })}
        </div>}
        <details className="cohort-terrain-market-key">
          <summary>Native market key · {projection.markets.length}</summary>
          <div role="group" aria-label="Numbered native markets">{projection.markets.map((cell, index) => <button type="button" key={cell.marketKey}
            aria-pressed={focusedMarket?.marketKey === cell.marketKey}
            title={`${cell.contract} · DEX ${cell.dex || '(native)'} · ${cell.base}/${cell.quote}`}
            onClick={() => setMarketChoice({ key: cell.marketKey, partition: projection.key, selectedAt: selected })}>
            <b>{index + 1}</b> {cell.market}
          </button>)}</div>
        </details>
      </div>
      </div>
      <p className="cohort-terrain-scale">Color = published Bias, not height. Bar length = |{metric}| on the {projection.maximumLabel === 'Unavailable' ? 'unavailable source scale; no measured maximum' : metric === 'Bias' ? 'fixed −1 to +1 domain' : `page-local ${projection.maximumLabel} ${projection.quote} scale`}; numeral = exact signed value. Page-local scales are not comparable across partitions or pages.</p>
      <details className="cohort-terrain-reasons" data-testid="cohort-snapshot-clocks" key={projection.key}>
        <summary>Snapshot clocks</summary>
        <dl className="cohort-terrain-exact">
          <div><dt>Source</dt><dd>{projection.source}</dd></div>
          <div><dt>Valid cutoff · UTC ns</dt><dd>{projection.valid ?? 'Unavailable'}</dd></div>
          <div><dt>Known cutoff · UTC ns</dt><dd>{projection.known ?? 'Unavailable'}</dd></div>
        </dl>
      </details>
      {projection.missing.length > 0 && <details className="cohort-terrain-reasons"><summary>Unprojected cells · {projection.missing.length}</summary><ul>
        {projection.missing.map(cell => <li key={cell.row.key}><button type="button" onClick={() => onSelect(cell.row.key, true)}>{cell.cohort} · {cell.market} · {cell.row.key}</button>: {cell.row.reason ?? `${metric} unavailable, outside its domain, or outside the bounded exact numeric format`}; {cell.row.status}. Original value: {cell.values[metric] ?? 'Unavailable'}.</li>)}
      </ul></details>}
      <details className="cohort-terrain-reasons"><summary>Support &amp; interpretation</summary>
        <p>{lane.coverage} {lane.note}</p><p>{lane.formula}</p>
        <p>Rows represent authorized observed inventory, not people or market open interest. Cohorts and native markets are categorical. Source, quote and valid/known snapshot fences never share a scale; no aggregate grant is inferred from a published summary.</p>
        <p>Net and bias may fall below zero; gross, long and short cannot. Direction comes independently from bias / net. Category area is not mass; sub-resolution nonzero values use minimum ink, never fabricated economic value. Only a complete page with complete identities establishes that an empty cell is unpublished.</p>
        <p>Tab reaches plan cells; arrows move between published cells; Home / End reach the first / last. Enter / Space inspects the exact table. Metric, camera and partition controls retain exact row selection.</p>
      </details>
    </>}
    {model.excluded.length > 0 && <details className="cohort-terrain-reasons"><summary>Incomplete categorical identities · {model.excluded.length}</summary><ul>
      {model.excluded.map(row => <li key={row.key}><button type="button" onClick={() => onSelect(row.key, true)}>{row.key}</button>: {row.reason}</li>)}
    </ul></details>}
    <p className="cohort-terrain-selection" data-testid="cohort-selected-native" role="status" aria-live="polite">{selectedCell
      ? `Selected: ${selectedCell.cohort} · ${selectedCell.market} · ${metric} ${selectedCell.values[metric] ?? 'Unavailable'}${metric === 'Bias' ? '' : ` ${selectedCell.quote}`}${visibleSelection ? '.' : ' · outside this projection; selection retained in the original table.'}`
      : selectedRow ? `Selected inventory row · ${selectedRow.status} · outside this projection; selection retained in the original table.`
        : selected === null ? 'No exact row selected.' : 'Selected row is outside this page; no substitute selected.'}</p>
    {selectedRow && <details className="cohort-terrain-reasons" data-testid="cohort-selected-evidence" key={selectedRow.key}>
      <summary>Selected exact evidence</summary>
      <dl className="cohort-terrain-exact">
        <div><dt>Native identity & support</dt><dd>{selectedCell ? cellLabel(selectedCell, metric) : 'Not a projectable market cell'}</dd></div>
        {lane.columns.map((column, index) => <div key={`${index}:${column}`}><dt>{column}</dt><dd>{selectedRow.values[index] ?? 'Unavailable'}</dd></div>)}
        <div><dt>Exact row key</dt><dd>{selectedRow.key}</dd></div>
        <div><dt>Source</dt><dd>{selectedRow.source}</dd></div>
        <div><dt>Status</dt><dd>{selectedRow.status}</dd></div>
        <div><dt>Valid cutoff · UTC ns</dt><dd>{selectedRow.valid_ns ?? 'Unavailable'}</dd></div>
        <div><dt>Known cutoff · UTC ns</dt><dd>{selectedRow.known_ns ?? 'Unavailable'}</dd></div>
        <div><dt>Reason / limitations</dt><dd>{selectedRow.reason ?? 'No additional reason supplied'}</dd></div>
      </dl>
      <button type="button" onClick={() => onSelect(selectedRow.key, true)}>Inspect selected row in original table</button>
    </details>}
    {selectedPartition && !visibleSelection && <button type="button" onClick={() => setChoice({ key: selectedPartition.key, selectedAt: selected })}>Show selected partition</button>}
    {projection && !visibleSelection && <button type="button" onClick={() => onSelect(projection.ordered[0]!.row.key, true)}>Inspect first market cell in this partition</button>}
  </figure>;
}
