import { useId, useState } from 'react';
import type { ResearchReport, ResearchStatistics, ResearchTrial } from './workflow-api';
import { Details, Empty, Reasons } from './WorkflowUI';
import { formatDisplayDecimal, label } from './format';
import './research-workbench.css';

export interface TrialPin {
  index: number; trial: ResearchTrial; attempt_id: string; report_hash: string; source_id: string;
  source_hash: string; config_hash: string; observation_hash: string; label_hash: string;
  provenance: string; synthetic: boolean; outcome: string; config: Record<string, unknown>;
  source: [string, string][] | null; limitations: string[]; portfolio_unavailable_reasons: string[];
  turnover: string | null; drawdown: string | null;
}
export interface TrialPins { a: TrialPin | null; b: TrialPin | null }

type ReportProps = {
  report: ResearchReport;
  disabled: boolean;
  page: (offset: number) => void;
  pins: TrialPins;
  clearComparison: () => void;
  pin: (slot: keyof TrialPins, index: number, trial: ResearchTrial) => void;
};

function Native({ value }: { value: string | null }) {
  return <span className={`research-native${value === null ? ' research-unavailable' : ''}`}>{value === null ? 'Unavailable' : value}</span>;
}

function IndexNetPayoff({ value, number }: { value: string | null; number: number }) {
  const display = value !== null && value.length > 12 ? formatDisplayDecimal(value, '4') : value;
  return <div className="research-trial-net">Net payoff
    {value !== null && display !== value ? <details className="research-trial-net-detail">
      <summary aria-label={`Trial ${number} net payoff: ${display} bps; exact native value`}>
        <span className="research-trial-net-value"><Native value={display} /> bps</span><small>Exact native value</small>
      </summary>
      <div className="research-trial-net-exact">Exact net payoff · trial {number}: <Native value={value} /> bps</div>
    </details> : <span className="research-trial-net-value"><Native value={value} />{value !== null && ' bps'}</span>}
  </div>;
}

function Pairs({ title, values }: { title: string; values: [string, string][] }) {
  return <section className="research-pairs"><h4>{title}</h4>{values.length === 0 ? <p className="caption">None reported.</p> :
    <dl className="research-facts">{values.map(([name, value], index) => <div key={`${name}:${index}`}><dt>{label(name)}</dt><dd>{value}</dd></div>)}</dl>}</section>;
}

function ConfigSummary({ config }: { config: Record<string, unknown> }) {
  const fields = [
    ['Sample interval', 'sample_interval_ns', 'ns'], ['Feature window', 'feature_window_ns', 'ns'],
    ['Depth band', 'depth_band_bps', 'bps'], ['Thresholds', 'thresholds', ''],
    ['Horizons', 'horizons_ns', 'ns'], ['Train fraction', 'train_fraction', ''],
    ['Validation fraction', 'validation_fraction', ''], ['Embargo', 'embargo_ns', 'ns'],
    ['Minimum samples', 'min_samples', ''], ['Base quantity', 'base_quantity', 'native units'],
    ['Maximum observations', 'max_observations', ''], ['Streams', 'stream_ids', ''],
  ] as const;
  const text = (value: unknown) => value == null ? 'Unavailable' : Array.isArray(value) ? value.length ? value.join(', ') : 'None configured' : String(value);
  return <section className="research-config"><h4>Native experiment design</h4>
    <dl className="research-facts">{fields.map(([name, key, unit]) => <div key={key}><dt>{name}{unit && ` · ${unit}`}</dt><dd>{text(config[key])}</dd></div>)}</dl>
    <details className="research-disclosure"><summary>Exact hypotheses, fees, scenario latency and eligibility policy</summary><Details title="Immutable native configuration" value={config} /></details>
  </section>;
}

function SampleSupport({ statistics }: { statistics: ResearchStatistics }) {
  return <dl className="research-facts research-sample-support">
    <div><dt>Selected / eligible / net samples</dt><dd>{statistics.selected_samples} / {statistics.eligible_samples} / {statistics.net_samples}</dd></div>
    <div><dt>Labeled / non-overlapping samples</dt><dd>{statistics.labeled_samples} / {statistics.nonoverlapping_samples}</dd></div>
  </dl>;
}

function TrialCard({ trial, index, heading }: { trial: ResearchTrial; index: number; heading: string }) {
  const s = trial.statistics;
  return <section className="research-trial-card" aria-label={`${heading} native trial ${index + 1}`}>
    <h4>{heading} · trial {index + 1}</h4>
    <p className="research-trial-title">{label(trial.hypothesis)} · threshold {trial.threshold}</p>
    <dl className="research-facts">
      <div><dt>Expected net payoff · bps</dt><dd><Native value={s.expected_net_payoff_bps} /></dd></div>
      <div><dt>Mean gross markout · bps</dt><dd><Native value={s.mean_gross_bps} /></dd></div>
    </dl>
    <SampleSupport statistics={s} />
    <dl className="research-facts">
      <div><dt>Horizon</dt><dd>{trial.horizon_ns} ns</dd></div><div><dt>Scenario</dt><dd>{trial.scenario}</dd></div>
      <div><dt>Split</dt><dd>{trial.split}</dd></div><div><dt>Native group</dt><dd>{trial.group}</dd></div>
    </dl>
    <details className="research-disclosure"><summary>Baselines, exclusions and exact native trial</summary>
    <dl className="research-facts">
      <div><dt>Hit rate · native fraction</dt><dd><Native value={s.hit_rate} /></dd></div>
      <div><dt>Average win · bps</dt><dd><Native value={s.average_win_bps} /></dd></div>
      <div><dt>Average loss · bps</dt><dd><Native value={s.average_loss_bps} /></dd></div>
      <div><dt>No-trade baseline · bps</dt><dd><Native value={s.no_trade_bps} /></dd></div>
      <div><dt>Matched long baseline · bps</dt><dd><Native value={s.matched_long_bps} /></dd></div>
      <div><dt>Matched short baseline · bps</dt><dd><Native value={s.matched_short_bps} /></dd></div>
    </dl>
    <Pairs title="Native exclusions · reason / count" values={s.exclusions} />
    <Details title="Exact native trial record" value={trial} />
    </details>
  </section>;
}
export function ResearchComparison({ pins, clearComparison, id, trialListId }: { pins: TrialPins; clearComparison: () => void; id?: string; trialListId?: string }) {
  const a = pins.a;
  const b = pins.b;
  const fields = ['hypothesis', 'threshold', 'horizon_ns', 'scenario', 'split', 'group'] as const;
  const differences = a && b ? fields.filter(field => a.trial[field] !== b.trial[field]) : [];
  const sourceDifferent = a && b && (a.source_id !== b.source_id || a.source_hash !== b.source_hash);
  const configDifferent = a && b && a.config_hash !== b.config_hash;
  const slots = ['a', 'b'] as const;
  return <section id={id} tabIndex={-1} className="research-comparison" aria-label="Native trial comparison">
    <div className="research-comparison-heading"><h4>Compare pinned native trials</h4>
      <button type="button" aria-disabled={!a && !b} onClick={() => { if (a || b) clearComparison(); }}>Clear comparison</button>
      {trialListId && <a href={`#${trialListId}`} onClick={() => document.getElementById(trialListId)?.focus()}>Return to trial list</a>}
    </div>
    {a || b ? <>
      <table className="research-comparison-sheet">
        <caption>Original native values · bps, not funded returns. Unavailable ≠ 0.</caption>
        <colgroup><col className="research-measure-column" /><col /><col /></colgroup>
        <thead><tr><th scope="col">Measure</th>{slots.map(slot => {
          const item = pins[slot];
          return <th scope="col" key={slot}>Trial {slot.toUpperCase()}{item ? <><span>{label(item.trial.hypothesis)} · #{item.index + 1}</span><small>{item.synthetic ? 'Synthetic' : 'Recorded'} · {label(item.outcome)}</small></> : <span>Not pinned</span>}</th>;
        })}</tr></thead>
        <tbody>
          <tr className="research-comparison-net"><th scope="row">Expected net · bps</th>{slots.map(slot => <td key={slot} data-pin={slot}>{pins[slot] ? <Native value={pins[slot]!.trial.statistics.expected_net_payoff_bps} /> : 'Not pinned'}</td>)}</tr>
          <tr className="research-comparison-gross"><th scope="row">Mean gross · bps</th>{slots.map(slot => <td key={slot} data-pin={slot}>{pins[slot] ? <Native value={pins[slot]!.trial.statistics.mean_gross_bps} /> : 'Not pinned'}</td>)}</tr>
          <tr><th scope="row">Scenario / split</th>{slots.map(slot => <td key={slot} data-pin={slot}>{pins[slot] ? <>{pins[slot]!.trial.scenario}<br />{pins[slot]!.trial.split}</> : 'Not pinned'}</td>)}</tr>
          <tr className="research-comparison-support"><th scope="row">Selected / eligible / net samples</th>{slots.map(slot => {
            const statistics = pins[slot]?.trial.statistics;
            return <td key={slot} data-pin={slot}>{statistics ? <>{statistics.selected_samples} / {statistics.eligible_samples} / {statistics.net_samples}</> : 'Not pinned'}</td>;
          })}</tr>
        </tbody>
      </table>
      {a && b && <p className={sourceDifferent || configDifferent || a.synthetic !== b.synthetic || differences.length > 0 ? 'warning caption' : 'caption'}>
        {sourceDifferent || configDifferent || a.synthetic !== b.synthetic || differences.length > 0
          ? `Not like-for-like: ${[...(sourceDifferent ? ['source identity/hash'] : []), ...(configDifferent ? ['configuration hash'] : []), ...(a.synthetic !== b.synthetic ? ['synthetic provenance'] : []), ...differences.map(label)].join(', ')} differ.`
          : 'Matching source/config identity and trial parameters.'}
      </p>}
      {(!a || !b) && <p className="caption">Pin the other trial from this or another attempt to compare.</p>}
      <details className="research-disclosure"><summary>Aligned parameters, baselines and exclusions</summary>
        <table className="research-comparison-sheet"><caption>Separate native statistics · no browser-calculated delta or ranking</caption>
          <colgroup><col className="research-measure-column" /><col /><col /></colgroup>
          <thead><tr><th scope="col">Measure</th><th scope="col">Trial A</th><th scope="col">Trial B</th></tr></thead>
          <tbody>
            {(['threshold', 'horizon_ns', 'group'] as const).map(field => <tr key={field}><th scope="row">{label(field)}</th>{slots.map(slot => <td key={slot}>{pins[slot]?.trial[field] ?? 'Not pinned'}</td>)}</tr>)}
            {([
              ['Labeled samples', 'labeled_samples'], ['Non-overlapping samples', 'nonoverlapping_samples'],
              ['Hit rate · native fraction', 'hit_rate'], ['Average win · bps', 'average_win_bps'],
              ['Average loss · bps', 'average_loss_bps'], ['No-trade baseline · bps', 'no_trade_bps'],
              ['Matched long baseline · bps', 'matched_long_bps'], ['Matched short baseline · bps', 'matched_short_bps'],
            ] as const).map(([name, field]) => <tr key={field}><th scope="row">{name}</th>{slots.map(slot => <td key={slot}>{pins[slot] ? <Native value={pins[slot]!.trial.statistics[field]} /> : 'Not pinned'}</td>)}</tr>)}
            <tr><th scope="row">Exclusions · reason / count</th>{slots.map(slot => <td key={slot}>{pins[slot] ? pins[slot]!.trial.statistics.exclusions.length
              ? <ul className="research-comparison-exclusions">{pins[slot]!.trial.statistics.exclusions.map(([reason, count], index) => <li key={index}>{label(reason)}: {count}</li>)}</ul>
              : 'None reported' : 'Not pinned'}</td>)}</tr>
          </tbody>
        </table>
      </details>
      <details className="research-disclosure"><summary>Pinned identities, full fees, provenance and methodology</summary>
        <p className="caption">Pins retain their original immutable report across attempt and trial pages within this session/generation/source scope. Assess each scenario, fee assumption, split, support and exclusion separately; matching parameters do not imply interchangeable economic values. Independent unfunded directional markouts, not portfolio returns. Native decimal strings are shown without rounding or browser financial calculations.</p>
        <div className="research-pin-details">{slots.map(slot => {
          const item = pins[slot];
          return <section key={slot} className="research-pin-identity"><h4>Trial {slot.toUpperCase()}</h4>{item ? <>
            <dl className="research-facts">
              <div><dt>Attempt</dt><dd>{item.attempt_id}</dd></div><div><dt>Trial · native row</dt><dd>{item.index + 1}</dd></div>
              <div><dt>Report hash</dt><dd>{item.report_hash}</dd></div><div><dt>Source ID / provenance</dt><dd>{item.source_id} · {item.provenance}{item.synthetic && ' · synthetic'}</dd></div>
              <div><dt>Source hash</dt><dd>{item.source_hash}</dd></div><div><dt>Config hash</dt><dd>{item.config_hash}</dd></div>
              <div><dt>Observation hash</dt><dd>{item.observation_hash}</dd></div><div><dt>Label hash</dt><dd>{item.label_hash}</dd></div>
              <div><dt>Report outcome</dt><dd>{label(item.outcome)}</dd></div>
              <div><dt>Portfolio turnover / drawdown</dt><dd><Native value={item.turnover} /> / <Native value={item.drawdown} /></dd></div>
              <div><dt>Native fee configuration</dt><dd>{JSON.stringify(item.config.fees ?? null)}</dd></div>
              <div><dt>Native scenarios / latency</dt><dd>{JSON.stringify(item.config.scenarios ?? null)}</dd></div>
            </dl>
            <Details title="Pinned native configuration" value={item.config} />
            <Details title="Pinned source and clocks" value={item.source} />
            <Details title="Exact pinned native trial" value={item.trial} />
            <Reasons reasons={item.portfolio_unavailable_reasons} /><Reasons reasons={item.limitations} />
          </> : <p className="caption">No trial pinned.</p>}</section>;
        })}</div>
      </details>
    </> : <p className="caption">A · empty / B · empty — pin two native trials below to compare.</p>}
  </section>;
}

export function ResearchReportView({ report, disabled, page, pins, pin, clearComparison }: ReportProps) {
  const comparisonId = useId();
  const trialListId = useId();
  const { trial_offset: offset, trial_limit: limit, trial_total: total } = report.presentation;
  const [inspection, setInspection] = useState<Pick<TrialPin, 'index' | 'trial'> | null>(null);
  const [trialNumber, setTrialNumber] = useState('');
  const [jumpError, setJumpError] = useState<string | null>(null);
  const maxTrialNumber = Math.min(total, 50000);
  const inspected = inspection && inspection.index >= offset && inspection.index < offset + report.trials.length ? inspection : null;
  const currentPin = (slot: keyof TrialPins, number: number) => pins[slot]?.attempt_id === report.attempt_id &&
    pins[slot]?.report_hash === report.report_hash && pins[slot]?.index === number;
  return <section className="research-report" aria-label="Selected immutable research report">
    <header className="research-report-head"><div><p className="research-eyebrow">Immutable native report · {report.version}</p><h3>{label(report.outcome)}</h3>
      <p>{report.synthetic ? 'Synthetic source' : 'Recorded observational source'} · unfunded directional markouts, not portfolio returns.</p>
      <p>Observations {report.observation_count} · labels {report.label_count}</p></div>
      <span className="research-status">{report.provenance}</span></header>
    <Pairs title="Split support · native counts" values={report.split_counts} />
    <ResearchComparison pins={pins} clearComparison={clearComparison} id={comparisonId} trialListId={trialListId} />
    <details className="research-disclosure"><summary>Report identity, experiment design and methodology</summary>
    <dl className="research-facts research-report-meta">
      <div><dt>Source ID</dt><dd>{report.source_id}</dd></div><div><dt>Source hash</dt><dd>{report.source_hash}</dd></div>
      <div><dt>Report hash</dt><dd>{report.report_hash}</dd></div><div><dt>Configuration hash</dt><dd>{report.config_hash}</dd></div>
      <div><dt>Observation hash</dt><dd>{report.observation_hash}</dd></div><div><dt>Label hash</dt><dd>{report.label_hash}</dd></div>
      <div><dt>Duration · ns</dt><dd>{report.duration_ns}</dd></div><div><dt>Train end · ns</dt><dd>{report.train_end_ns}</dd></div>
      <div><dt>Validation end · ns</dt><dd>{report.validation_end_ns}</dd></div><div><dt>Observations</dt><dd>{report.observation_count}</dd></div>
      <div><dt>Labels</dt><dd>{report.label_count}</dd></div>
    </dl>
    <ConfigSummary config={report.config} />
    <Pairs title="All report exclusions · native counts" values={report.exclusions} />
    </details>
    <details className="research-disclosure research-selection"><summary>Native selection decisions</summary>
      {report.selections.length === 0 ? <Empty>No candidate selections reported.</Empty> : <ul>{report.selections.map((item, index) => <li key={index}>
        <strong>{label(item.hypothesis)} · {item.horizon_ns} ns</strong><span>Threshold {item.threshold ?? 'Unavailable — no selection'}</span><small>{label(item.reason)}</small>
      </li>)}</ul>}
    </details>
    <section id={trialListId} tabIndex={-1} className="research-trial-index" aria-label="Paged native trials">
      <div className="research-trial-toolbar"><h4>Candidate and baseline trial index</h4><span>Native rows {total === 0 ? 0 : offset + 1}–{Math.min(offset + report.trials.length, total)} of {total}</span>
        <button type="button" disabled={disabled || offset === 0} onClick={() => page(Math.max(0, offset - limit))}>Previous trial page</button>
        <button type="button" disabled={disabled || offset + limit >= total || offset + limit > 50000} onClick={() => page(offset + limit)}>Next trial page</button></div>
      <form className="research-trial-jump" onSubmit={event => {
        event.preventDefault();
        if (disabled) return;
        const number = Number(trialNumber);
        if (!/^[0-9]+$/.test(trialNumber) || number < 1 || number > maxTrialNumber) {
          setJumpError(`Enter a whole native trial number from 1 to ${maxTrialNumber}.`);
          return;
        }
        setJumpError(null);
        page(Math.floor((number - 1) / limit) * limit);
      }}>
        <label htmlFor="research-trial-number">Go to trial number</label>
        <input id="research-trial-number" type="text" inputMode="numeric" pattern="[0-9]+" value={trialNumber}
          onChange={event => { setTrialNumber(event.target.value); setJumpError(null); }}
          aria-describedby="research-trial-jump-bound" disabled={disabled || maxTrialNumber === 0} />
        <button type="submit" disabled={disabled || maxTrialNumber === 0}>Go to trial</button>
        <small id="research-trial-jump-bound">One-based native row, 1–{maxTrialNumber}. Jumps to its 12-row native page only when submitted; no filtering or automatic query while typing. HTTP offset cap: 50000.</small>
        {jumpError && <p role="alert" className="error">{jumpError}</p>}
      </form>
      {offset + limit > 50000 && offset + limit < total && <p className="warning caption">HTTP pagination is capped at offset 50000. Remaining native trials require the immutable offline report; they have not been filtered out.</p>}
      {report.trials.length === 0 ? <Empty>No trials in this native report page.</Empty> : <ol className="research-trial-list" start={offset + 1}>{report.trials.map((trial, index) => {
        const number = offset + index;
        return <li key={number}>
          <div className="research-trial-row"><div><small>Trial {number + 1} · native row</small><strong>{label(trial.hypothesis)} · threshold {trial.threshold}</strong><small>{trial.horizon_ns} ns · {trial.scenario} · {trial.split} · {trial.group}</small></div>
            <div className="research-trial-sample"><span>Selected {trial.statistics.selected_samples} / eligible {trial.statistics.eligible_samples}</span><small>Net {trial.statistics.net_samples} · non-overlap {trial.statistics.nonoverlapping_samples}</small></div>
            <IndexNetPayoff value={trial.statistics.expected_net_payoff_bps} number={number + 1} />
            <div className="research-trial-actions"><button type="button" aria-label={`Inspect trial ${number + 1}`} onClick={() => setInspection({ index: number, trial })}>Inspect</button>
              <button type="button" aria-label={`Pin trial ${number + 1} as trial A`} aria-pressed={currentPin('a', number)} onClick={() => pin('a', number, trial)}>Pin A</button>
              <button type="button" aria-label={`Pin trial ${number + 1} as trial B`} aria-pressed={currentPin('b', number)} onClick={() => pin('b', number, trial)}>Pin B</button>
              <a href={`#${comparisonId}`} aria-label="Inspect comparison" onClick={() => document.getElementById(comparisonId)?.focus()}>Compare</a></div>
          </div>
        </li>;
      })}</ol>}
      {inspected && <TrialCard heading="Inspected" index={inspected.index} trial={inspected.trial} />}
    </section>
    <details className="research-disclosure research-limitations"><summary>Portfolio metrics and native limitations</summary>
      <dl className="research-facts"><div><dt>Portfolio turnover</dt><dd><Native value={report.turnover} /></dd></div><div><dt>Portfolio drawdown</dt><dd><Native value={report.drawdown} /></dd></div></dl>
      <Reasons reasons={report.portfolio_unavailable_reasons} /><Reasons reasons={report.limitations} />
    </details>
  </section>;
}
