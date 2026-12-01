import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, MouseEvent, ReactNode } from 'react';
import type { Frame } from './api';
import type {
  BalanceInput, ConsumerEnvelope, JournalEntry, JournalInput, JournalPutResponse, JournalResponse,
  PaperArchiveResponse, PaperConfigurationInput, PaperFundingModel, PaperOrderInput, PaperResponse, PaperRunsResponse,
  WorkflowPanelProps, WorkflowQuery,
} from './workflow-api';
import { Details, Empty, Panel, Reasons, Value } from './WorkflowUI';
import { venueLabel } from './format';
import { metadataVerified } from './instrument-metadata';
import { closeIntent, emptyPerpetualDraft, matchingPaperCapability, perpetualModels } from './perpetual-paper';
import type { PerpetualDraft } from './perpetual-paper';
import { Accounting } from './PaperAccounting';
import './paper-panels.css';

const detailLimits = { orders_limit: 100, fills_limit: 100, funding_payments_limit: 100, liquidations_limit: 100 };
const scopeOf = (props: WorkflowPanelProps) => [props.frame?.session_id, props.frame?.generation, props.frame?.source.id, props.frame?.selection.instrument_id, props.frame?.selection.metadata_version].join('|');

// One completion-paced read chain per visible panel. Mutations take exclusive ownership,
// cancel outstanding reads, and are never retried, including on lifecycle interruption.
function useWorkflowData<T>(props: WorkflowPanelProps, load: (query: WorkflowQuery, signal: AbortSignal) => Promise<T>) {
  const scope = scopeOf(props);
  const [visible, setVisible] = useState(() => !document.hidden);
  const [stored, setStored] = useState<{ scope: string; loader: typeof load; value: T } | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(false);
  const [revision, setRevision] = useState(0);
  const lock = useRef(false);
  const controller = useRef<AbortController | null>(null);
  const runningRead = useRef<Promise<void> | null>(null);
  const owned = props.active && visible && props.connected && !!props.frame &&
    ['paused', 'playing', 'ended', 'live'].includes(props.frame.status) && !!props.frame.selection.instrument_id;
  const enabled = owned && !props.busy;
  const latest = useRef({ enabled, scope });
  latest.current = { enabled, scope };
  useEffect(() => {
    const change = () => setVisible(!document.hidden);
    document.addEventListener('visibilitychange', change);
    return () => document.removeEventListener('visibilitychange', change);
  }, []);
  useEffect(() => {
    setStored(null);
    setError('');
    setNotice('');
  }, [scope]);
  useEffect(() => {
    if (!enabled || pending) return;
    let stopped = false;
    let timer: number | undefined;
    let readAbort: AbortController | null = null;
    const read = async () => {
      if (stopped || lock.current) return;
      const abort = new AbortController();
      readAbort = abort;
      controller.current = abort;
      const work = (async () => {
        try {
          const value = await load(props.request, abort.signal);
          if (!stopped && !abort.signal.aborted && latest.current.scope === scope) {
            setStored({ scope, loader: load, value });
            setError('');
          }
        } catch (failure) {
          if (!stopped && !abort.signal.aborted) {
            setStored(null);
            setError(failure instanceof Error ? failure.message : String(failure));
          }
        }
      })();
      runningRead.current = work;
      await work;
      if (runningRead.current === work) runningRead.current = null;
      if (!stopped && !lock.current) timer = window.setTimeout(() => { void read(); }, 2000);
    };
    void read();
    return () => { stopped = true; clearTimeout(timer); readAbort?.abort(); };
  }, [enabled, pending, scope, revision, load, props.request]);
  const act = async (operation: (signal: AbortSignal) => Promise<unknown>, mutation = true) => {
    if (lock.current || !latest.current.enabled) return false;
    lock.current = true;
    setPending(true);
    controller.current?.abort();
    await runningRead.current;
    const abort = new AbortController();
    controller.current = abort;
    try {
      if (!latest.current.enabled || latest.current.scope !== scope) throw new Error('Source or lifecycle changed before request.');
      await operation(abort.signal);
      if (abort.signal.aborted || latest.current.scope !== scope) throw new Error('Request interrupted by source or lifecycle change.');
      setNotice(mutation ? 'Request completed. Refreshing native persisted state.' : 'Read completed.');
      setStored(null);
      return true;
    } catch (failure) {
      setNotice(`${failure instanceof Error ? failure.message : String(failure)}${mutation ? ' The mutation may already have committed. Refresh and inspect native state before retrying; no automatic retry was made.' : ''}`);
      return false;
    } finally {
      lock.current = false;
      setPending(false);
      setRevision(value => value + 1);
    }
  };
  // Also cancel mutations when the panel loses ownership, not just polling reads.
  useEffect(() => {
    if (!owned) {
      controller.current?.abort();
      setStored(null);
    }
    return () => { controller.current?.abort(); };
  }, [owned, scope]);
  return {
    data: enabled && stored?.scope === scope && stored.loader === load ? stored.value : null,
    enabled, pending, error, notice, act,
    refresh: () => { if (!lock.current) setRevision(value => value + 1); },
  };
}

function Exact({ value }: { value: string | null | undefined }) {
  return <span className="paper-exact">{value == null ? <Value value={value} /> : value}</span>;
}
function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="paper-field"><span>{label}</span>{children}</label>;
}
function Provenance({ response }: { response: ConsumerEnvelope }) {
  return <p className="paper-provenance">Source <Exact value={response.source_identity} /> · session <Exact value={response.session_id} /> · generation <Exact value={response.generation} /> · delivery <Exact value={response.delivery_index} /></p>;
}
function Availability({ enabled, pending, error, notice }: { enabled: boolean; pending: boolean; error: string; notice: string }) {
  return <>
    {!enabled && <Empty>Unavailable while inactive, hidden, disconnected, loading, seeking or changing source. Previous results are not current state.</Empty>}
    {pending && <p className="caption" role="status">Request in progress; actions serialized.</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="paper-notice" role="status">{notice}</p>}
  </>;
}

interface BalanceDraft { venue: string; asset_id: string; available: string; provenance: string }
interface FeeDraft { instrument_id: string; fee_bps: string; fee_provenance: string; fee_date: string; fee_asset_id: string }
const EMPTY_BALANCE: BalanceDraft = { venue: '', asset_id: '', available: '', provenance: '' };
const EMPTY_FEE: FeeDraft = { instrument_id: '', fee_bps: '', fee_provenance: '', fee_date: '', fee_asset_id: '' };

// Enter must not implicitly submit a form or activate a financial mutation.
// Native buttons remain available through pointer activation and keyboard Space.
function blockEnterMutation(event: KeyboardEvent<HTMLElement>) {
  if (event.key === 'Enter' && !(event.target instanceof HTMLTextAreaElement) && !(event.target instanceof HTMLElement && event.target.closest('summary'))) event.preventDefault();
}

export function PaperPanel(props: WorkflowPanelProps & { resumeRun: (id: string, signal: AbortSignal) => Promise<Frame> }) {
  // Live frames change frequently; catalog-sized option trees do not. Reuse the
  // fragments so React can skip their children without losing native choices.
  const instrumentOptions = useMemo(() => <><option value="">Select exact instrument</option>{props.instruments.map(item => <option key={item.instrument_id} value={item.instrument_id}>{venueLabel(item.venue)} · {item.native_symbol} · {item.instrument_id}</option>)}</>, [props.instruments]);
  const perpetualOptions = useMemo(() => <><option value="">Select exact perpetual</option>{props.instruments.filter(item => item.market_type === 'perpetual').map(item => <option key={item.instrument_id} value={item.instrument_id}>{venueLabel(item.venue)} · {item.native_symbol} · {item.instrument_id}</option>)}</>, [props.instruments]);
  const load = useCallback(async (query: WorkflowQuery, signal: AbortSignal) => {
    const paper = await query<PaperResponse>('/paper/query', detailLimits, signal);
    signal.throwIfAborted();
    const runs = await query<PaperRunsResponse>('/paper/runs', { limit: 100 }, signal);
    return { paper, runs };
  }, []);
  const io = useWorkflowData(props, load);
  const [balances, setBalances] = useState<BalanceDraft[]>([EMPTY_BALANCE]);
  const [fees, setFees] = useState<FeeDraft[]>([EMPTY_FEE]);
  const [models, setModels] = useState<PerpetualDraft[]>([]);
  const [formError, setFormError] = useState('');
  const [reduceOnly, setReduceOnly] = useState(false);
  const [feed, setFeed] = useState('');
  const [decision, setDecision] = useState('');
  const [orderLatency, setOrderLatency] = useState('');
  const [side, setSide] = useState<'buy' | 'sell'>('buy');
  const [quantity, setQuantity] = useState('');
  const [orderType, setOrderType] = useState<'market' | 'limit'>('market');
  const [limitPrice, setLimitPrice] = useState('');
  const [review, setReview] = useState<{ signature: string; input: PaperOrderInput; delivery: string; clock: string | null; fundingEvents: PaperFundingModel['events'] } | null>(null);
  const reviewedFundingEvents = useMemo(() => review?.fundingEvents
    ? <Details title="Exact reviewed funding events — signed rate fractions and wall-ns boundaries" value={review.fundingEvents} lazy />
    : null, [review]);
  const [orderError, setOrderError] = useState('');
  const [confirmedFork, setConfirmedFork] = useState(false);
  const [archive, setArchive] = useState<{ scope: string; runId: string; response: PaperArchiveResponse } | null>(null);
  const [resumeRequested, setResumeRequested] = useState<{ id: string; generation: string; session: string; acceptedGeneration: string | null } | null>(null);
  const scope = scopeOf(props);
  const paper = io.data?.paper;
  const snapshot = paper?.snapshot;
  const instrument = props.instruments.find(item => item.instrument_id === props.frame?.selection.instrument_id);
  const disabled = !io.enabled || io.pending;
  const verified = metadataVerified(props.frame);
  const capability = matchingPaperCapability(props.frame, instrument, paper?.capability);
  const settlementAssetId = capability?.settlement_asset_id;
  const settlementAsset = settlementAssetId && instrument
    ? instrument.settlement?.asset_id === settlementAssetId ? instrument.settlement
      : instrument.quote.asset_id === settlementAssetId ? instrument.quote
        : instrument.base.asset_id === settlementAssetId ? instrument.base : null
    : null;
  const configurationDisabled = disabled || !capability?.supported;
  const perpetual = capability?.market_type === 'perpetual';
  const currentRun = snapshot?.run;
  const runActive = !!currentRun && !snapshot?.reasons.some(reason => ['paper_frozen', 'run_not_active_at_cursor', 'future_commands_fork_required', 'stale_run_reload_required', 'run_source_clock_mismatch'].includes(reason));
  const modelsPresent = !perpetual || (!!currentRun?.config.risk_models.some(model => model.instrument_id === instrument?.instrument_id)
    && !!currentRun?.config.funding_models.some(model => model.instrument_id === instrument?.instrument_id));
  const canOrder = !configurationDisabled && runActive && modelsPresent && !!paper && !!instrument;
  const selectedPosition = snapshot?.perpetual_positions.find(position => position.instrument_id === instrument?.instrument_id && position.venue === instrument?.venue);
  const close = selectedPosition ? closeIntent(selectedPosition) : null;
  const orderInput: PaperOrderInput = {
    instrument_id: instrument?.instrument_id, side, quantity, order_type: orderType,
    reduce_only: perpetual && reduceOnly, ...(orderType === 'limit' ? { limit_price: limitPrice } : {}),
  };
  // Run revision pins native assumptions; the accounting clock/reasons and
  // ownership fence authority. Advancing a valid delivery is not a new draft.
  const accountSignature = useMemo(() => JSON.stringify([
    scope, io.enabled, props.busy, paper?.session_id, paper?.generation, paper?.source_identity,
    instrument?.instrument_id, instrument?.metadata_version, instrument?.venue,
    currentRun?.run_id, currentRun?.revision, currentRun?.source_id,
    snapshot?.at?.clock_id, snapshot?.reasons, capability?.supported, capability?.metadata_version,
  ]), [scope, io.enabled, props.busy, paper?.session_id, paper?.generation, paper?.source_identity,
    instrument?.instrument_id, instrument?.metadata_version, instrument?.venue,
    currentRun?.run_id, currentRun?.revision, currentRun?.source_id,
    snapshot?.at?.clock_id, snapshot?.reasons, capability?.supported, capability?.metadata_version]);
  const reviewSignature = JSON.stringify([accountSignature, orderInput]);
  const reviewCurrent = !!review && review.signature === reviewSignature && canOrder;
  const fee = currentRun?.config.fees.find(item => item.instrument_id === instrument?.instrument_id);
  const risk = currentRun?.config.risk_models.find(item => item.instrument_id === instrument?.instrument_id);
  const funding = currentRun?.config.funding_models.find(item => item.instrument_id === instrument?.instrument_id);
  useEffect(() => {
    setArchive(null); setConfirmedFork(false); setQuantity(''); setLimitPrice('');
    setReduceOnly(false); setFormError(''); setOrderError(''); setReview(null);
  }, [scope]);
  useEffect(() => {
    if (disabled || !runActive) setReview(null);
  }, [disabled, runActive]);
  const configure = (event: MouseEvent<HTMLButtonElement>) => {
    if (configurationDisabled || !confirmedFork || !event.currentTarget.form?.reportValidity()) return;
    setReview(null);
    setFormError('');
    try {
      const assumptions = perpetualModels(models);
      if (perpetual && !assumptions.risk_models.some(model => model.instrument_id === instrument?.instrument_id)) {
        throw new Error('Add explicit risk and funding assumptions for the selected perpetual.');
      }
      const input: PaperConfigurationInput = {
        balances: balances.map((balance): BalanceInput => ({ ...balance })), fees: fees.map(fee => ({ ...fee })),
        feed_latency_ns: feed, decision_latency_ns: decision, order_latency_ns: orderLatency, ...assumptions, ...detailLimits,
      };
      void io.act(signal => props.request<PaperResponse>('/paper/configure', input, signal)).then(ok => { if (ok) setConfirmedFork(false); });
    } catch (failure) {
      setFormError(failure instanceof Error ? failure.message : String(failure));
    }
  };
  const reviewOrder = (event: MouseEvent<HTMLButtonElement>) => {
    setReview(null);
    if (!canOrder || !instrument) return;
    if (!quantity.trim() || (orderType === 'limit' && !limitPrice.trim())) {
      setOrderError(`Enter an exact native quantity${orderType === 'limit' ? ' and limit price' : ''} before review.`);
      event.currentTarget.form?.reportValidity();
      return;
    }
    if (!event.currentTarget.form?.reportValidity()) return;
    setOrderError('');
    setReview({ signature: reviewSignature, input: { ...orderInput }, delivery: snapshot?.delivery_index ?? 'unavailable', clock: snapshot?.at?.clock_id ?? null, fundingEvents: funding?.mode === 'events' ? funding.events : undefined });
  };
  const submitOrder = () => {
    if (!reviewCurrent || !review) return;
    const input = { ...review.input, ...detailLimits };
    setReview(null); // Consume the authorization before sending; never retry ambiguity.
    void io.act(signal => props.request<PaperResponse>('/paper/orders', input, signal));
  };
  const showArchive = (runId: string) => {
    setArchive(null);
    void io.act(async signal => {
      const response = await props.request<PaperArchiveResponse>('/paper/archive', { run_id: runId, ...detailLimits }, signal);
      signal.throwIfAborted();
      setArchive({ scope, runId, response });
    }, false);
  };
  const resume = (id: string) => {
    if (!props.frame || disabled) return;
    const attempt = { id, generation: props.frame.generation, session: props.frame.session_id, acceptedGeneration: null };
    setResumeRequested(attempt);
    // Only this completed response's generation can confirm this attempt.
    // An unrelated seek or retained inactive run is not evidence of resume.
    void io.act(async signal => {
      const accepted = await props.resumeRun(id, signal);
      if (accepted.session_id !== attempt.session || BigInt(accepted.generation) <= BigInt(attempt.generation)) {
        throw new Error('Native resume did not establish a new owned generation.');
      }
      setResumeRequested(previous => previous === attempt ? { ...attempt, acceptedGeneration: accepted.generation } : previous);
    });
  };
  return <Panel title="Paper execution — native spot / perpetual simulation" className="paper-workflow" extra={<button type="button" disabled={disabled} onClick={io.refresh}>Refresh native state</button>}>
    <div className="paper-workbench" onKeyDownCapture={blockEnterMutation}>
    <p className="caption paper-intro">Local simulation · exact native units · no credentials or exchange orders.</p>
    <Availability {...io} />
    {props.frame?.selection.instrument_id && !verified && <p className="paper-notice" role="status">Streaming-only or unverified session metadata: paper configuration and orders require verified session-pinned instrument metadata. Native accounting, archived audits, market data and analytics remain available.</p>}
    {!capability && <p className="paper-notice">Waiting for native capability matching the selected instrument and pinned metadata version. Financial actions remain fenced.</p>}
    {capability && <div className="paper-capability"><strong>Native capability: {capability.supported ? 'supported' : 'unsupported'}</strong><Reasons reasons={capability.reasons} /></div>}
    {resumeRequested && resumeRequested.session === props.frame?.session_id && <p className="paper-notice">Resume requested: {resumeRequested.id}. {resumeRequested.acceptedGeneration !== null && paper?.generation === resumeRequested.acceptedGeneration && currentRun?.run_id === resumeRequested.id && !snapshot?.reasons.includes('run_not_active_at_cursor') ? 'Confirmed by a new-generation native run snapshot; accounting is rebuilt only through the current cursor.' : 'Not yet confirmed by a new-generation native run snapshot. Inspect terminal lifecycle/errors and refresh; completion alone is not success.'}</p>}
    <div className="paper-run-state" role="status">
      <span>{currentRun ? runActive ? 'ACTIVE ACCOUNTING' : 'RUN NOT WRITABLE AT THIS CURSOR' : 'CONFIGURE A PAPER RUN'}</span>
      <strong>{instrument?.native_symbol ?? 'Select an instrument'} · {instrument ? venueLabel(instrument.venue) : 'venue unavailable'}</strong>
      {currentRun && <small>Revision <Exact value={currentRun.revision} /> · account delivery <Exact value={snapshot?.delivery_index} /> · market delivery <Exact value={paper?.delivery_index} /></small>}
    </div>
    <details className="paper-identity">
      <summary>Exact run, source and instrument identity</summary>
      {paper && <Provenance response={paper} />}
      <p className="caption">Run <Exact value={currentRun?.run_id} /> · account source <Exact value={currentRun?.source_id} /> · instrument <Exact value={instrument?.instrument_id} /> · metadata <Exact value={capability?.metadata_version} /></p>
      <p className="caption">Native quantity <Exact value={capability?.quantity_unit} /> · base <Exact value={instrument?.base.asset_id} /> · quote <Exact value={instrument?.quote.asset_id} /> · settlement <Exact value={capability?.settlement_asset_id} /></p>
      {capability && <Details title="Native derived order constraints (native quantity; no inferred bounds)" value={capability.native_order_constraints} />}
      <p className="caption">Run assumptions and accounting remain independent of the market cursor.</p>
    </details>
    <details className="paper-section" open={!currentRun}>
      <summary>Explicit new run / fork — starting funds, sourced fees and latency</summary>
      <p className="caption">Every configuration creates a new durable run; a fork retains its parent but never copies funds or exposure. Enter balances, dated fees, model provenance and all three delays explicitly. An exact zero must be typed, not inferred.</p>
      <form onSubmit={event => event.preventDefault()} onChangeCapture={event => {
        if (!(event.target instanceof HTMLInputElement && event.target.dataset.configConfirmation === 'true')) setConfirmedFork(false);
      }} onClickCapture={event => {
        if (event.target instanceof HTMLButtonElement && !event.target.classList.contains('primary')) setConfirmedFork(false);
      }}>
        <fieldset disabled={configurationDisabled}>
          <h3>Starting balances by venue and exact asset ID</h3>
          {balances.map((balance, index) => <div className="paper-draft-row" key={index}>
            {(['venue', 'asset_id', 'available', 'provenance'] as const).map(key => <Field key={key} label={{ venue: 'Venue', asset_id: 'Asset ID', available: 'Starting available — exact', provenance: 'Balance provenance' }[key]}><input required value={balance[key]} inputMode={key === 'available' ? 'decimal' : undefined} onChange={event => setBalances(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, [key]: event.target.value } : row))} /></Field>)}
            <button type="button" onClick={() => setBalances(previous => previous.filter((_, rowIndex) => rowIndex !== index))}>Remove balance</button>
          </div>)}
          <button type="button" disabled={balances.length >= 64} onClick={() => setBalances(previous => [...previous, EMPTY_BALANCE])}>Add balance</button>
          <p className="caption">Selected metadata: venue {instrument?.venue ?? 'unavailable'}; base {instrument?.base.asset_id ?? 'unavailable'}; quote {instrument?.quote.asset_id ?? 'unavailable'}; native settlement {settlementAssetId ?? 'unavailable'}. Perpetual balances fund the exact settlement collateral, never spot base inventory; spot settlement does not imply margin collateral. These identifiers do not grant funds. Balance as-of is unspecified; provenance is supplied by you.</p>
          <button type="button" disabled={!instrument || !capability?.supported} onClick={() => {
            if (!instrument) return;
            const collateral = perpetual ? capability?.settlement_asset_id : instrument.quote.asset_id;
            setBalances(previous => previous.map((row, index) => index === 0 ? {
              ...row, venue: row.venue || instrument.venue, asset_id: row.asset_id || collateral || '',
            } : row));
            setFees(previous => previous.map((row, index) => index === 0 ? {
              ...row, instrument_id: row.instrument_id || instrument.instrument_id,
            } : row));
          }}>Use selected venue, collateral and fee instrument IDs (no funds or fees)</button>
          <h3>Explicit sourced and dated fee schedules</h3>
          {fees.map((fee, index) => <div className="paper-draft-row" key={index}>
            <Field label="Fee instrument"><select required value={fee.instrument_id} onChange={event => setFees(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, instrument_id: event.target.value } : row))}>{instrumentOptions}</select></Field>
            {(['fee_bps', 'fee_asset_id', 'fee_provenance', 'fee_date'] as const).map(key => <Field key={key} label={{ fee_bps: 'Fee basis points — exact', fee_asset_id: 'Fee asset ID', fee_provenance: 'Fee source / provenance', fee_date: 'Fee source date' }[key]}><input required type={key === 'fee_date' ? 'date' : 'text'} inputMode={key === 'fee_bps' ? 'decimal' : undefined} value={fee[key]} onChange={event => setFees(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, [key]: event.target.value } : row))} /></Field>)}
            <button type="button" onClick={() => setFees(previous => previous.filter((_, rowIndex) => rowIndex !== index))}>Remove fee</button>
          </div>)}
          <button type="button" disabled={fees.length >= 64} onClick={() => setFees(previous => [...previous, EMPTY_FEE])}>Add fee schedule</button>
          <p className="caption">No fee schedule is not a zero fee: native execution reports missing/unsupported fee assumptions. Asset identifiers must match native economics.</p>
          {perpetual && <h3>Explicit perpetual risk and funding assumptions</h3>}
          {perpetual && <p className="caption">User models, not exchange tiers. Rates are fractions; funding must be explicit none, periodic or dated events. Every model requires provenance and as-of wall ns. Native validation owns the economic limits.</p>}
          {models.map((model, index) => <fieldset className="paper-draft-row" key={index}><legend>Perpetual model {index + 1}</legend>
            <Field label="Risk / funding instrument"><select required value={model.instrument_id} onChange={event => setModels(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, instrument_id: event.target.value } : row))}>{perpetualOptions}</select></Field>
            {([
              ['leverage', 'Modeled leverage — exact'], ['maintenance_margin_rate', 'Maintenance margin rate — exact'],
              ['liquidation_fee_rate', 'Liquidation penalty rate — exact'], ['risk_provenance', 'Risk model provenance'],
              ['risk_asof', 'Risk as-of wall ns'], ['funding_provenance', 'Funding model provenance'], ['funding_asof', 'Funding as-of wall ns'],
            ] as const).map(([key, label]) => <Field key={key} label={label}><input required maxLength={key.endsWith('provenance') ? 4096 : key.endsWith('asof') ? 20 : 128} value={model[key]} pattern={key.endsWith('asof') ? '[0-9]+' : undefined} onChange={event => setModels(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, [key]: event.target.value } : row))} /></Field>)}
            <Field label="Funding assumption"><select required value={model.funding_mode} onChange={event => setModels(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, funding_mode: event.target.value as PerpetualDraft['funding_mode'] } : row))}><option value="">Choose explicitly</option><option value="none">No funding — explicit modeled assumption</option><option value="periodic">Periodic signed rate and boundaries</option><option value="events">Exact dated signed-rate events</option></select></Field>
            {model.funding_mode === 'periodic' && ([
              ['rate', 'Periodic funding rate — exact'], ['interval_ns', 'Funding interval ns'], ['first_wall_ns', 'First funding boundary wall ns'],
            ] as const).map(([key, label]) => <Field key={key} label={label}><input required maxLength={key === 'rate' ? 128 : 20} pattern={key === 'rate' ? undefined : '[0-9]+'} value={model[key]} onChange={event => setModels(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, [key]: event.target.value } : row))} /></Field>)}
            {model.funding_mode === 'events' && <><p className="caption">At most 10,000 strictly increasing source-wall boundaries; signed rate magnitude below 1. An empty list is an explicit schedule with no events.</p>{model.events.map((fundingEvent, eventIndex) => <div className="paper-fields" key={eventIndex}>
              {([['wall_ns', 'Event wall ns'], ['rate', 'Event funding rate — exact']] as const).map(([key, label]) => <Field key={key} label={`${label} ${eventIndex + 1}`}><input required maxLength={key === 'rate' ? 128 : 20} pattern={key === 'wall_ns' ? '[0-9]+' : undefined} value={fundingEvent[key]} onChange={event => setModels(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, events: row.events.map((entry, entryIndex) => entryIndex === eventIndex ? { ...entry, [key]: event.target.value } : entry) } : row))} /></Field>)}
              <button type="button" onClick={() => setModels(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, events: row.events.filter((_, entryIndex) => entryIndex !== eventIndex) } : row))}>Remove funding event {eventIndex + 1}</button>
            </div>)}<button type="button" disabled={model.events.length >= 10000} onClick={() => setModels(previous => previous.map((row, rowIndex) => rowIndex === index ? { ...row, events: [...row.events, { wall_ns: '', rate: '' }] } : row))}>Add funding event</button></>}
            <button type="button" onClick={() => setModels(previous => previous.filter((_, rowIndex) => rowIndex !== index))}>Remove perpetual model</button>
          </fieldset>)}
          {perpetual && <button type="button" disabled={models.length >= 64} onClick={() => setModels(previous => [...previous, { ...emptyPerpetualDraft(), instrument_id: instrument?.instrument_id ?? '' }])}>Add perpetual model</button>}
          <h3>Source-clock delays · nanoseconds</h3>
          <div className="paper-fields">
            <Field label="Feed latency (ns)"><input required pattern="[0-9]+" inputMode="numeric" value={feed} onChange={event => setFeed(event.target.value)} /></Field>
            <Field label="Decision latency (ns)"><input required pattern="[0-9]+" inputMode="numeric" value={decision} onChange={event => setDecision(event.target.value)} /></Field>
            <Field label="Order latency (ns)"><input required pattern="[0-9]+" inputMode="numeric" value={orderLatency} onChange={event => setOrderLatency(event.target.value)} /></Field>
          </div>
          <label className="paper-check"><input type="checkbox" required data-config-confirmation="true" checked={confirmedFork} onChange={event => setConfirmedFork(event.target.checked)} />I explicitly intend a new run / fork with these starting balances, fees, risk, funding and latencies; previous history remains preserved.</label>
          <button className="primary" type="button" disabled={!confirmedFork} onClick={configure}>{currentRun ? 'Create explicit fork' : 'Create new paper run'}</button>
        </fieldset>
        {formError && <p className="error" role="alert">{formError}</p>}
      </form>
    </details>
    <div className="paper-workbench-main">
      <section className="paper-ticket" aria-label="Simulated order ticket">
        <form className="paper-order-form" onSubmit={event => event.preventDefault()}>
          <h3>Simulated entry — {instrument?.native_symbol ?? 'select an instrument'}</h3>
          <p className="caption">{instrument ? venueLabel(instrument.venue) : 'Venue unavailable'} · native quantity <Exact value={capability?.quantity_unit} /> · base {capability ? instrument?.base.ticker : 'unavailable'} · quote {capability ? instrument?.quote.ticker : 'unavailable'} · {perpetual ? 'settlement collateral' : 'settlement'} {settlementAsset && settlementAsset.ticker !== settlementAssetId && <>{settlementAsset.ticker} · </>}<Exact value={settlementAssetId} />. Review first; submit only after explicit review.</p>
          <fieldset disabled={!canOrder}><div className="paper-fields">
            <Field label="Side"><select value={side} onChange={event => { setSide(event.target.value as 'buy' | 'sell'); setReview(null); }}><option value="buy">{perpetual ? 'Buy — long / close short' : 'Buy'}</option><option value="sell">{perpetual ? 'Sell — short / close long' : 'Sell'}</option></select></Field>
            <Field label={capability?.market_type === 'spot' && capability.quantity_unit === 'base' ? 'Base quantity — exact' : 'Native quantity — exact'}><input required maxLength={128} inputMode="decimal" value={quantity} onChange={event => { setQuantity(event.target.value); setReview(null); setOrderError(''); }} /></Field>
            <Field label="Order type"><select value={orderType} onChange={event => { setOrderType(event.target.value as 'market' | 'limit'); setReview(null); }}><option value="market">Market IOC</option><option value="limit">Marketable limit IOC</option></select></Field>
            {orderType === 'limit' && <Field label="Limit price — exact"><input required maxLength={128} inputMode="decimal" value={limitPrice} onChange={event => { setLimitPrice(event.target.value); setReview(null); setOrderError(''); }} /></Field>}
            {perpetual && <label className="paper-check"><input type="checkbox" checked={reduceOnly} onChange={event => { setReduceOnly(event.target.checked); setReview(null); }} />Reduce only — never increase or flip exposure</label>}
            {perpetual && <button type="button" disabled={!close} onClick={() => { if (close) { setSide(close.side); setQuantity(close.quantity); setReduceOnly(true); setOrderType('market'); setLimitPrice(''); setReview(null); } }}>Prepare full reduce-only close</button>}
          </div></fieldset>
          <button type="button" className="primary" disabled={!canOrder} onClick={reviewOrder}>Review simulated order</button>
          {orderError && <p className="error" role="alert">{orderError}</p>}
          {!runActive && <p className="caption">An active native run at this cursor is required. Rewind before creation leaves intent only; future commands require a new fork.</p>}
          {!modelsPresent && <p className="paper-notice">This run lacks explicit risk or funding assumptions for this perpetual; missing funding is not zero funding.</p>}
        </form>
        {review && <section className="paper-review" role="region" aria-label="Simulated order review">
          <h3>Review exact simulated order</h3>
          {reviewCurrent ? <>
          <details className="paper-identity"><summary>Exact reviewed authority — source, run and metadata</summary><dl>
            <dt>Source / session / generation</dt><dd><Exact value={paper?.source_identity} /> · <Exact value={paper?.session_id} /> · <Exact value={paper?.generation} /></dd>
            <dt>Account / run / revision</dt><dd><Exact value={currentRun?.source_id} /> · <Exact value={currentRun?.run_id} /> · <Exact value={currentRun?.revision} /></dd>
            <dt>Market / metadata</dt><dd>{venueLabel(instrument?.venue ?? '')} · <Exact value={instrument?.instrument_id} /> · version <Exact value={instrument?.metadata_version} /></dd>
          </dl></details>
          <dl>
            <dt>Reviewed accounting evidence</dt><dd>Delivery <Exact value={review.delivery} /> · clock <Exact value={review.clock} />. Accounting may advance before submission; this is not an execution quote.</dd>
            <dt>Side / type / reduce only</dt><dd>{review.input.side} · {review.input.order_type} IOC · {review.input.reduce_only ? 'yes' : 'no'}</dd>
            <dt>Exact native quantity</dt><dd><Exact value={review.input.quantity} /> <Exact value={capability?.quantity_unit} /> · base <Exact value={instrument?.base.asset_id} /></dd>
            <dt>Price / quote / settlement</dt><dd>{review.input.order_type === 'limit' ? <Exact value={review.input.limit_price} /> : 'Market IOC · no fixed price'} · quote <Exact value={instrument?.quote.asset_id} /> · {perpetual ? 'settlement collateral' : 'settlement'} <Exact value={settlementAssetId} /></dd>
            <dt>Sourced fee · rate is a fraction</dt><dd>{fee ? <><Exact value={fee.schedule.rate} /> fraction · asset <Exact value={fee.schedule.asset_id} /> · {fee.schedule.provenance} · as-of wall ns <Exact value={fee.schedule.asof_wall_ns} /> · {fee.schedule.assumed ? 'assumed' : 'sourced'}</> : 'Unavailable — native execution may reject this order'}</dd>
            <dt>Feed / decision / order latency ns</dt><dd><Exact value={currentRun?.config.feed_latency_ns} /> · <Exact value={currentRun?.config.decision_latency_ns} /> · <Exact value={currentRun?.config.order_latency_ns} /></dd>
            {perpetual && <><dt>Risk model · rates are fractions</dt><dd>{risk ? <>Leverage <Exact value={risk.leverage} /> · maintenance fraction <Exact value={risk.maintenance_margin_rate} /> · penalty fraction <Exact value={risk.liquidation_fee_rate} /> · {risk.provenance} · as-of wall ns <Exact value={risk.asof_wall_ns} /></> : 'Unavailable'}</dd><dt>Funding model · rate is a fraction</dt><dd>{funding ? <>{funding.mode} · {funding.provenance} · as-of wall ns <Exact value={funding.asof_wall_ns} />{funding.mode === 'periodic' && <> · rate fraction <Exact value={funding.rate} /> · interval ns <Exact value={funding.interval_ns} /> · first wall ns <Exact value={funding.first_wall_ns} /></>}{funding.mode === 'events' && <> · {review.fundingEvents ? `${review.fundingEvents.length} dated events` : 'dated events unavailable'}{reviewedFundingEvents}</>}</> : 'Unavailable'}</dd></>}
          </dl></> : <p className="paper-notice" role="alert">Draft, run, owner or accounting state changed. Review again before submission.</p>}
          <p className="caption">Native book quality, collateral, fees, timing and constraints decide execution; review is not a fill quote. Pointer or Space is required for the final write.</p>
          <div className="paper-actions"><button type="button" className="primary" disabled={!reviewCurrent} onClick={submitOrder}>Submit simulated order</button><button type="button" onClick={() => setReview(null)}>Return to order draft</button></div>
        </section>}
      </section>
      <section className="paper-account" aria-label="Active paper accounting">
        <h3>Active account · native ledger</h3>
        {snapshot ? <Accounting key={`${scope}|${currentRun?.run_id ?? 'none'}`} snapshot={snapshot} marketDelivery={paper?.delivery_index} disabled={disabled || !runActive} cancel={id => {
          if (!disabled && runActive && snapshot.orders.some(order => order.order_id === id && order.status === 'pending')) {
            setReview(null);
            void io.act(signal => props.request<PaperResponse>('/paper/cancel', { order_id: id, ...detailLimits }, signal));
          }
        }} /> : io.enabled && !io.error && <Empty>Reading native paper state…</Empty>}
      </section>
    </div>
    <section className="paper-section"><h3>Durable runs — explicit resume or separate archive audit</h3>
      <details className="paper-identity"><summary>Resume ownership and cursor rules</summary><p className="caption">Resume requires the same exact source identity and replay ownership; live histories cannot resume across sessions. Resume reconstructs the selected history at the current cursor, not its final accounting.</p></details>
      {io.data?.runs.runs.length === 0 && <Empty>No durable runs recorded.</Empty>}
      {io.data && <><div className="paper-run-list">{io.data.runs.runs.map(run => {
        const sameSource = run.source_id === io.data?.runs.source_identity;
        const eligible = sameSource && props.frame?.source.mode !== 'live';
        return <article key={run.run_id} className={run.run_id === currentRun?.run_id ? 'paper-run-selected' : undefined}><header>{run.run_id === currentRun?.run_id ? 'Selected run' : 'Recorded run'} · created delivery {run.delivery_index}</header><details className="paper-identity"><summary>Exact run and source identity · revision {run.revision}</summary><p>Run <strong><Exact value={run.run_id} /></strong><br />Source <Exact value={run.source_id} /><br />Created delivery {run.delivery_index} · clock {run.created_at.clock_id} · ns {run.created_at.mono_ns}<br />Revision {run.revision} · parent <Exact value={run.parent_run_id ?? 'none'} /></p></details><div className="paper-actions"><button type="button" disabled={disabled || !eligible} onClick={() => resume(run.run_id)}>Resume this run at cursor</button><button type="button" disabled={disabled} onClick={() => showArchive(run.run_id)}>Open read-only archived audit</button></div>{!eligible && <p className="caption">{!sameSource ? 'Different source identity: resume unavailable.' : 'Live ownership: resume unavailable.'} Archived audit remains separately available.</p>}</article>;
      })}</div><p className="caption">Bounded list: {io.data.runs.runs.length} runs returned, limit 100. The API provides no omitted count or pagination; older runs may not appear at the limit.</p></>}
    </section>
    {io.enabled && archive?.scope === scope && <section className="paper-archive" aria-label="Read-only historical accounting audit"><h3>ARCHIVED AUDIT — not current replay or live state</h3><button type="button" onClick={() => setArchive(null)}>Close archive</button><p className="caption">Explicit opt-in read-only historical accounting. Not merged into current balances, positions or journal link choices. Scope: {archive.response.archive_scope}.</p><Provenance response={archive.response} /><Accounting key={`${scope}|archive|${archive.runId}`} snapshot={archive.response.snapshot} archived /></section>}
    </div>
  </Panel>;
}

function futureNote(entry: JournalEntry, currentSource: string, cursor: string | undefined) {
  return entry.source_id === currentSource && cursor !== undefined && /^\d+$/.test(cursor) && /^\d+$/.test(entry.delivery_index) && BigInt(entry.delivery_index) > BigInt(cursor);
}

export function JournalPanel(props: WorkflowPanelProps) {
  const [allSources, setAllSources] = useState(false);
  const [runFilter, setRunFilter] = useState('');
  const [filterDraft, setFilterDraft] = useState('');
  const load = useCallback(async (query: WorkflowQuery, signal: AbortSignal) => {
    const journal = await query<JournalResponse>('/journal/query', { limit: 100, all_sources: allSources, ...(runFilter ? { run_id: runFilter } : {}) }, signal);
    signal.throwIfAborted();
    const paper = await query<PaperResponse>('/paper/query', detailLimits, signal);
    return { journal, paper };
  }, [allSources, runFilter]);
  const io = useWorkflowData(props, load);
  const [rationale, setRationale] = useState('');
  const [entryPrice, setEntryPrice] = useState('');
  const [stop, setStop] = useState('');
  const [context, setContext] = useState('');
  const [editing, setEditing] = useState<JournalEntry | null>(null);
  const [linkedRunId, setLinkedRunId] = useState('');
  const [orderId, setOrderId] = useState('');
  const scope = scopeOf(props);
  const snapshot = io.data?.paper.snapshot;
  const selectedInstrument = props.frame?.selection.instrument_id;
  const activeRun = snapshot?.run && !snapshot.reasons.some(reason => ['paper_frozen', 'run_not_active_at_cursor', 'future_commands_fork_required', 'stale_run_reload_required', 'run_source_clock_mismatch'].includes(reason)) ? snapshot.run : null;
  const orders = snapshot?.orders.filter(order => order.request.instrument_id === selectedInstrument) ?? [];
  const validOrder = !orderId || orders.some(order => order.order_id === orderId);
  const validLink = !!editing || !linkedRunId || (activeRun?.run_id === linkedRunId && validOrder);
  const disabled = !io.enabled || io.pending;
  useEffect(() => {
    setLinkedRunId(''); setOrderId(''); setEditing(null); setRunFilter(''); setFilterDraft('');
    setRationale(''); setEntryPrice(''); setStop(''); setContext('');
  }, [scope]);
  const beginEdit = (entry: JournalEntry) => {
    setEditing(entry); setRationale(entry.rationale); setEntryPrice(entry.entry ?? ''); setStop(entry.stop ?? ''); setContext(entry.context);
    setLinkedRunId(''); setOrderId('');
  };
  const clearDraft = () => { setEditing(null); setRationale(''); setEntryPrice(''); setStop(''); setContext(''); setLinkedRunId(''); setOrderId(''); };
  const submit = (event: MouseEvent<HTMLButtonElement>) => {
    if (disabled || !validLink || !io.data || !event.currentTarget.form?.reportValidity()) return;
    const input: JournalInput = {
      rationale, ...(entryPrice ? { entry: entryPrice } : {}), ...(stop ? { stop } : {}), context,
      ...(editing ? { entry_id: editing.entry_id, ...(editing.run_id ? { run_id: editing.run_id } : {}), ...(editing.order_id ? { order_id: editing.order_id } : {}) }
        : linkedRunId && activeRun ? { run_id: linkedRunId, ...(orderId ? { order_id: orderId } : {}) } : {}),
    };
    void io.act(signal => props.request<JournalPutResponse>('/journal/put', input, signal)).then(ok => { if (ok) clearDraft(); });
  };
  return <Panel title="Journal — durable manually authored notes" className="paper-workflow" extra={<button type="button" disabled={disabled} onClick={io.refresh}>Refresh persisted notes</button>}>
    <div className="paper-workbench paper-journal-workbench" onKeyDownCapture={blockEnterMutation}>
    <p className="caption paper-intro">Manual, durable notes · not signals or causal feed evidence. Rewind does not erase authorship or move a note's original clock.</p>
    <Availability {...io} />
    <div className="paper-journal-main">
    <form className="paper-journal-form" onSubmit={event => event.preventDefault()}>
      <h3>{editing ? `Edit ${editing.entry_id} — immutable origin retained` : 'Author a new note at the current source / instrument / cursor'}</h3>
      {editing ? <><p className="paper-provenance">Original source {editing.source_id} · session {editing.session_id} · delivery {editing.delivery_index} · instrument {editing.instrument_id} · run {editing.run_id ?? 'unlinked'} · order {editing.order_id ?? 'unlinked'}. Only rationale, entry, stop and context change.</p><Details title="Immutable authored origin" value={{ entry_id: editing.entry_id, source_id: editing.source_id, session_id: editing.session_id, delivery_index: editing.delivery_index, at: editing.at, instrument_id: editing.instrument_id, venue: editing.venue, run_id: editing.run_id, order_id: editing.order_id }} /></> : <p className="paper-provenance">Selected instrument {selectedInstrument ?? 'unavailable'} · source identity {io.data?.journal.source_identity ?? 'awaiting native response'} · current cursor {props.frame?.replay?.cursor.delivery_index ?? 'live source clock; captured natively on save'}.</p>}
      <fieldset disabled={disabled}><div className="paper-fields">
        <Field label="Rationale (required)"><textarea required maxLength={8192} value={rationale} onChange={event => setRationale(event.target.value)} /></Field>
        <Field label="Intended entry price — exact, optional"><input inputMode="decimal" maxLength={128} value={entryPrice} onChange={event => setEntryPrice(event.target.value)} /></Field>
        <Field label="Intended stop price — exact, optional"><input inputMode="decimal" maxLength={128} value={stop} onChange={event => setStop(event.target.value)} /></Field>
        <Field label="Authored context"><textarea maxLength={8192} value={context} onChange={event => setContext(event.target.value)} /></Field>
      </div>
      {!editing && <><label className="paper-check"><input type="checkbox" checked={!!linkedRunId} disabled={!activeRun && !linkedRunId} onChange={event => { setLinkedRunId(event.target.checked ? activeRun?.run_id ?? '' : ''); setOrderId(''); }} />Optionally link visible active run {linkedRunId || activeRun?.run_id || '(none at cursor)'}</label>
        {!!linkedRunId && <Field label="Optional visible order for selected instrument"><select value={orderId} onChange={event => setOrderId(event.target.value)}><option value="">Run only — no order link</option>{orders.map(order => <option key={order.order_id} value={order.order_id}>{order.order_id} · {order.request.side} · {order.status}</option>)}</select></Field>}
        {!!linkedRunId && <p className="caption">Only orders returned from the current cursor are offered. {snapshot?.presentation.orders_omitted ?? 0} orders omitted by native bounded presentation. Archive records are never link choices.</p>}
      </>}
      {!validLink && <p className="paper-notice">Selected linkage is no longer visible at this cursor. Refresh, deselect it, or choose a current order before saving.</p>}
      <div className="paper-actions"><button type="button" className="primary" disabled={!validLink || !io.data} onClick={submit}>{editing ? 'Persist edited text (preserve origin)' : 'Persist new journal note'}</button><button type="button" onClick={clearDraft}>{editing ? 'Cancel edit and clear draft' : 'Clear draft'}</button></div>
      </fieldset>
    </form>
    <section className="paper-section paper-journal-index"><h3>Persisted journal · bounded index</h3>
      <form className="paper-fields" onSubmit={event => event.preventDefault()}><label className="paper-check"><input type="checkbox" disabled={disabled} checked={allSources} onChange={event => setAllSources(event.target.checked)} />Explicitly include notes from all sources</label><Field label="Optional exact run filter"><input value={filterDraft} onChange={event => setFilterDraft(event.target.value)} /></Field><button type="button" disabled={disabled} onClick={() => setRunFilter(filterDraft.trim())}>Apply run filter</button><button type="button" disabled={disabled} onClick={() => { setFilterDraft(''); setRunFilter(''); }}>Clear run filter</button></form>
      {io.data && <><Provenance response={io.data.journal} /><p className="caption">Scope: {io.data.journal.scope}; run filter: {runFilter || 'none'}. Showing {io.data.journal.entries.length} notes, limit {io.data.journal.limit}. The API provides no omitted count or pagination; older notes may be outside this bounded list.</p></>}
      {io.data?.journal.entries.length === 0 && <Empty>No persisted notes match this explicit source/run scope.</Empty>}
      {!io.data && io.enabled && !io.error && <Empty>Reading persisted notes and eligible current paper links…</Empty>}
      <div className="paper-journal-list">{io.data?.journal.entries.map(entry => <article key={entry.entry_id}>
        <header><strong>{entry.entry_id}</strong><button type="button" disabled={disabled} onClick={() => beginEdit(entry)}>Edit text, preserve origin</button></header>
        <p className="paper-notice">{futureNote(entry, io.data!.journal.source_identity, props.frame?.replay?.cursor.delivery_index) ? 'FUTURE-TO-CURSOR MANUAL NOTE — authored at a later replay delivery. Not a causal feed feature.' : entry.source_id !== io.data!.journal.source_identity ? 'OTHER-SOURCE MANUAL NOTE — no current market-clock alignment.' : 'MANUALLY AUTHORED NOTE — not a causal feed feature.'}</p>
        <p className="paper-provenance">Source {entry.source_id} · session {entry.session_id} · delivery {entry.delivery_index}<br />{entry.venue} · {entry.instrument_id}<br />Clock {entry.at.clock_id} · monotonic ns {entry.at.mono_ns} · wall ns {entry.at.wall_ns ?? 'unavailable'}<br />Run {entry.run_id ?? 'unlinked'} · order {entry.order_id ?? 'unlinked'}</p>
        <dl><dt>Rationale</dt><dd>{entry.rationale}</dd><dt>Intended entry</dt><dd><Exact value={entry.entry} /></dd><dt>Intended stop</dt><dd><Exact value={entry.stop} /></dd><dt>Authored context</dt><dd>{entry.context || 'Not supplied'}</dd></dl>
        <Details title="Exact persisted note and immutable origin" value={entry} />
      </article>)}</div>
    </section>
    </div>
    </div>
  </Panel>;
}
