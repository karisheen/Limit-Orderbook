import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import type { Frame, GroupedLadder, GroupedLevel } from './api';
import { formatDisplayDecimal, timestamp } from './format';
import { useAnalyticalPrecision } from './integration/AnalyticalPrecision';
import { Details, Empty, Panel, Reasons } from './WorkflowUI';
import { decimalPadding, decimalPlaces, depthChanges, depthFraction, depthKey, depthMaximum, depthQuantity, liveDepthStatus } from './depth-ladder-model';
import type { DepthChange } from './depth-ladder-model';
import { traderReason } from './terminal-incident';
import { displayOnly } from './display-mode';
import { useQuoteTime } from './useQuoteTime';

export interface DepthLadderProps {
  data: GroupedLadder | null;
  loading: boolean;
  error: string | null;
  frozen: boolean;
  viewPaused: boolean;
  active?: boolean;
  rows: number;
  onRows: (rows: number) => void;
  onFreeze: () => void;
  crosshair: string | null;
  onPrice: (price: string | null) => void;
  pinned: string | null;
  onPin: (price: string | null) => void;
  priceStep: string;
  onPriceStep: (step: string) => void;
  unit: 'base' | 'quote';
  onUnit: (unit: 'base' | 'quote') => void;
  cumulative: boolean;
  onCumulative: (cumulative: boolean) => void;
  sourceMode: 'demo' | 'replay' | 'live';
  frame?: Frame | null;
  frameReceivedAt?: number | null;
  connected?: boolean;
  busy?: boolean;
  extra?: ReactNode;
}

function AlignedValue({ value, display, places }: { value: string; display: string; places: number }) {
  return <span className="dom-aligned"><span className="number" title={value}>{display}</span><span className="dom-decimal-padding" aria-hidden="true">{decimalPadding(display, places)}</span></span>;
}

export function DepthLadder({ data, loading, error, frozen, viewPaused, active = true, rows, onRows, onFreeze, crosshair, onPrice, pinned, onPin, priceStep, onPriceStep, unit, onUnit, cumulative, onCumulative, sourceMode, frame = null, frameReceivedAt = null, connected = false, busy = false, extra }: DepthLadderProps) {
  const displayPrecision = useAnalyticalPrecision();
  const displayLive = displayOnly && sourceMode === 'live';
  const held = frozen || viewPaused;
  const now = useQuoteTime(displayLive && active && !held);
  const liveStatus = displayLive && !held ? liveDepthStatus(data, frame, connected, frameReceivedAt, now, busy) : null;
  const presentReason = (reason: string) => displayLive && reason === 'display_quantum_not_native_tick'
    ? 'Rows use a display grouping step, not a verified fixed venue tick. Variable venue price rules do not imply a uniform tick size.'
    : traderReason(reason);
  const scroll = useRef<HTMLDivElement>(null);
  const middle = useRef<HTMLTableRowElement>(null);
  const table = useRef<HTMLTableElement>(null);
  const headerAction = useRef<HTMLButtonElement | null>(null);
  const settings = useRef<HTMLDetailsElement>(null);
  const positionSettings = useCallback(() => {
    const disclosure = settings.current;
    const trigger = disclosure?.querySelector<HTMLElement>(':scope > summary');
    const menu = disclosure?.querySelector<HTMLElement>(':scope > .dom-settings-panel');
    if (!menu || !trigger) return;
    if (!active || !disclosure?.open) {
      menu.style.visibility = 'hidden';
      return;
    }
    const viewport = window.visualViewport;
    const stage = trigger.closest<HTMLElement>('.task-stage')?.getBoundingClientRect();
    const left = Math.max(viewport?.offsetLeft ?? 0, stage?.left ?? 0) + 8;
    const top = Math.max(viewport?.offsetTop ?? 0, stage?.top ?? 0) + 8;
    const right = Math.min((viewport?.offsetLeft ?? 0) + (viewport?.width ?? document.documentElement.clientWidth), stage?.right ?? Infinity) - 8;
    const bottom = Math.min((viewport?.offsetTop ?? 0) + (viewport?.height ?? document.documentElement.clientHeight), stage?.bottom ?? Infinity) - 8;
    const anchor = trigger.getBoundingClientRect();
    const below = Math.max(0, bottom - anchor.bottom - 4);
    const above = Math.max(0, anchor.top - top - 4);
    // Choose a side by available space, not the expanded content height. The
    // menu scrolls on that side and never grows across its own trigger.
    const placeBelow = below >= above;
    menu.style.position = 'fixed';
    menu.style.width = `${Math.min(340, Math.max(0, right - left))}px`;
    menu.style.maxHeight = `${placeBelow ? below : above}px`;
    const bounds = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(left, Math.min(anchor.right - bounds.width, right - bounds.width))}px`;
    menu.style.top = `${placeBelow ? anchor.bottom + 4 : anchor.top - 4 - bounds.height}px`;
    menu.style.visibility = 'visible';
  }, [active]);
  useLayoutEffect(() => {
    positionSettings();
    if (!active || !settings.current?.open) return;
    // Placement runs in the owner's layout effect, after this child effect.
    const frame = requestAnimationFrame(positionSettings);
    return () => cancelAnimationFrame(frame);
  });
  const focusedRow = useRef<HTMLTableRowElement | null>(null);
  useLayoutEffect(() => {
    if (!active) return;
    if (focusedRow.current && !focusedRow.current.isConnected) {
      focusedRow.current = null;
      if (document.activeElement === document.body) headerAction.current?.focus();
    }
  });
  useEffect(() => {
    if (!active) return;
    const disclosure = settings.current;
    if (!disclosure) return;
    const dismissOutside = (event: PointerEvent | FocusEvent) => {
      if (!disclosure.open || !(event.target instanceof Node) || disclosure.contains(event.target)) return;
      const restoreFocus = event.type === 'pointerdown' && disclosure.contains(document.activeElement);
      disclosure.open = false;
      positionSettings();
      if (restoreFocus) disclosure.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
    };
    document.addEventListener('pointerdown', dismissOutside, true);
    document.addEventListener('focusin', dismissOutside);
    const observer = new ResizeObserver(positionSettings);
    observer.observe(disclosure);
    const menu = disclosure.querySelector<HTMLElement>(':scope > .dom-settings-panel');
    if (menu) observer.observe(menu);
    const stage = disclosure.closest('.task-stage');
    if (stage) observer.observe(stage);
    const panel = disclosure.closest('.depth-ladder');
    if (panel) observer.observe(panel);
    const dismissWithEscape = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== 'Escape' || !disclosure.open) return;
      const nested = (event.target as HTMLElement).closest<HTMLDetailsElement>('details[open]');
      if (nested && nested !== disclosure) {
        event.preventDefault();
        event.stopPropagation();
        nested.open = false;
        nested.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      disclosure.open = false;
      positionSettings();
      disclosure.querySelector<HTMLElement>(':scope > summary')?.focus({ preventScroll: true });
    };
    // Native toggle is queued after open changes. Reveal the controls before
    // the next Tab can skip the hidden panel and move focus outside it.
    const openObserver = new MutationObserver(positionSettings);
    openObserver.observe(disclosure, { attributeFilter: ['open'] });
    disclosure.addEventListener('keydown', dismissWithEscape);
    window.addEventListener('resize', positionSettings);
    window.addEventListener('scroll', positionSettings, true);
    window.visualViewport?.addEventListener('resize', positionSettings);
    window.visualViewport?.addEventListener('scroll', positionSettings);
    return () => {
      observer.disconnect();
      openObserver.disconnect();
      disclosure.removeEventListener('keydown', dismissWithEscape);
      window.removeEventListener('resize', positionSettings);
      window.removeEventListener('scroll', positionSettings, true);
      window.visualViewport?.removeEventListener('resize', positionSettings);
      window.visualViewport?.removeEventListener('scroll', positionSettings);
      document.removeEventListener('pointerdown', dismissOutside, true);
      document.removeEventListener('focusin', dismissOutside);
    };
  }, [active, positionSettings]);
  const [following, setFollowing] = useState(true);
  const follow = useRef(true);
  const expectedScroll = useRef<number | null>(null);
  const pendingCenter = useRef(true);
  const [scaleRevision, setScaleRevision] = useState(0);
  const identity = `${data?.generation ?? ''}|${data?.instrument_id ?? ''}|${sourceMode}|${data?.source_mode ?? ''}|${data?.step ?? ''}|${priceStep}|${unit}|${rows}`;
  const ordered = useMemo(() => {
    const bids = data?.rows.filter(row => row.side === 'bid') ?? [];
    const asks = data?.rows.filter(row => row.side === 'ask').reverse() ?? [];
    return { bids, asks, all: [...asks, ...bids] };
  }, [data]);
  const quantityUnit = (unit === 'base' ? data?.unit : data?.quote_unit) || `${unit} unit unknown`;
  const diagnostic = !!error || !data?.eligible || liveStatus !== null;
  const summary = diagnostic ? null : data?.summary;
  const bothSides = ordered.bids.length > 0 && ordered.asks.length > 0;
  const bestIdentity = summary ? `${summary.best_bid}|${summary.best_ask}` : null;
  const scale = useRef<{ key: string; denominator: string | null }>({ key: '', denominator: null });
  const scaleKey = `${identity}|${scaleRevision}`;
  if (scale.current.key !== scaleKey) scale.current = { key: scaleKey, denominator: null };
  if (scale.current.denominator === null && !diagnostic && ordered.all.length) scale.current.denominator = depthMaximum(ordered.all.map(row => depthQuantity(row, unit)));
  const denominator = scale.current.denominator;
  const precision = useMemo(() => ({
    price: Math.max(0, ...ordered.all.map(row => decimalPlaces(formatDisplayDecimal(row.price, displayPrecision.price)))),
    quantity: Math.max(0, ...ordered.all.map(row => decimalPlaces(formatDisplayDecimal(depthQuantity(row, unit), displayPrecision.quantity)))),
    cumulative: Math.max(0, ...ordered.all.map(row => decimalPlaces(formatDisplayDecimal(unit === 'base' ? row.cumulative_base : row.cumulative_quote, displayPrecision.quantity)))),
  }), [ordered, unit, displayPrecision.price, displayPrecision.quantity]);

  const suspendFollow = useCallback(() => {
    follow.current = false;
    expectedScroll.current = null;
    setFollowing(false);
  }, []);
  const center = useCallback(() => {
    const container = scroll.current, boundary = middle.current;
    if (!active || !container || !boundary || !follow.current) return;
    const rect = boundary.getBoundingClientRect();
    const headerHeight = displayLive ? table.current?.tHead?.getBoundingClientRect().height ?? 0 : 0;
    const target = Math.max(0, Math.min(container.scrollHeight - container.clientHeight,
      container.scrollTop + rect.top - container.getBoundingClientRect().top - (container.clientHeight + headerHeight) / 2 + rect.height / 2));
    // A layout change can clamp scrollTop before this effect runs. Claim that
    // resulting scroll event too, rather than mistaking it for manual input.
    expectedScroll.current = target;
    if (Math.abs(container.scrollTop - target) > 0.5) container.scrollTop = target;
    expectedScroll.current = container.scrollTop;
    pendingCenter.current = container.scrollHeight <= container.clientHeight;
  }, [active, displayLive]);
  const resumeFollow = useCallback(() => {
    follow.current = true;
    setFollowing(true);
    pendingCenter.current = true;
    center();
  }, [center]);
  const centered = useRef<{ identity: string; best: string | null }>({ identity: '', best: null });
  useLayoutEffect(() => {
    if (!active) return;
    const previous = centered.current;
    const changed = previous.identity !== identity || previous.best !== bestIdentity;
    centered.current = { identity, best: bestIdentity };
    if (!bothSides) {
      pendingCenter.current = true;
      if (follow.current) expectedScroll.current = scroll.current?.scrollTop ?? null;
    }
    if (bothSides && follow.current && (changed || pendingCenter.current)) center();
  }, [active, identity, bestIdentity, bothSides, data, center]);
  useEffect(() => {
    if (!active) return;
    const container = scroll.current;
    if (!container) return;
    const observer = new ResizeObserver(() => {
      // Layout changes follow the quote boundary only while follow is enabled.
      // Manual positioning survives both pane resizing and new quantities.
      if (follow.current && bothSides) center();
    });
    observer.observe(container);
    if (table.current) observer.observe(table.current);
    return () => observer.disconnect();
  }, [active, bothSides, center]);

  const previous = useRef<{ identity: string; rows: GroupedLevel[]; active: boolean } | null>(null);
  const flashes = useRef(new Map<string, { change: DepthChange; until: number }>());
  const [highlights, setHighlights] = useState(new Map<string, DepthChange>());
  useEffect(() => {
    const updating = active && !held && !diagnostic;
    const prior = previous.current;
    const now = performance.now();
    if (!updating || !prior?.active || prior.identity !== identity) flashes.current.clear();
    else {
      const keys = new Set(ordered.all.map(depthKey));
      for (const [key, flash] of flashes.current) if (!keys.has(key) || flash.until <= now) flashes.current.delete(key);
      for (const [key, change] of depthChanges(prior.rows, ordered.all, unit)) flashes.current.set(key, { change, until: now + 650 });
    }
    previous.current = { identity, rows: ordered.all, active: updating };
    let timer: number | undefined;
    const publish = () => {
      const time = performance.now();
      for (const [key, flash] of flashes.current) if (flash.until <= time) flashes.current.delete(key);
      setHighlights(new Map([...flashes.current].map(([key, flash]) => [key, flash.change])));
      if (flashes.current.size) timer = window.setTimeout(publish, Math.max(1, Math.min(...[...flashes.current.values()].map(flash => flash.until)) - time));
    };
    publish();
    return () => { window.clearTimeout(timer); };
  }, [active, data, ordered, identity, unit, held, diagnostic]);

  const renderRow = (row: GroupedLevel) => {
    const key = depthKey(row);
    const quantity = depthQuantity(row, unit);
    const width = diagnostic || denominator === null ? null : depthFraction(quantity, denominator);
    const best = !!summary && (row.side === 'bid' ? row === ordered.bids[0] : row === ordered.asks[ordered.asks.length - 1]);
    const nativeBest = row.side === 'bid' ? summary?.best_bid : summary?.best_ask;
    const change = !held && !diagnostic && previous.current?.identity === identity ? highlights.get(key) : undefined;
    return <tr key={key} data-side={row.side} data-price={row.price} tabIndex={0}
      className={`${row.side}${best ? ' dom-best' : ''}${crosshair === row.price ? ' crosshair-row' : ''}${pinned === row.price ? ' dom-pinned' : ''}${change ? ` dom-${change}` : ''}`}
      onPointerEnter={() => onPrice(row.price)} onPointerLeave={() => onPrice(null)}
      onFocus={event => { focusedRow.current = event.currentTarget; if (displayLive) suspendFollow(); onPrice(row.price); }}
      onBlur={event => { if (event.relatedTarget) focusedRow.current = null; onPrice(null); }}>
      <td title={best ? `Bucket containing native best ${row.side}: ${nativeBest}` : undefined}>{row.side}{best && <span className="dom-best-marker" aria-label={`native best ${row.side} bucket`}> •</span>}</td>
      <td><button type="button" className="dom-pin" aria-label={`Pin DOM price ${row.price}`} aria-pressed={pinned === row.price} title={pinned === row.price ? 'Pinned price · activate to release, or press Escape' : 'Pin this exact price across linked views'} onClick={() => onPin(pinned === row.price ? null : row.price)}><AlignedValue value={row.price} display={formatDisplayDecimal(row.price, displayPrecision.price)} places={precision.price} /></button></td>
      <td className="dom-quantity" style={{ '--depth-width': `${(width ?? 0) * 100}%` } as CSSProperties}>
        {width !== null && <span className="dom-depth-bar" aria-hidden="true" />}
        <AlignedValue value={quantity} display={formatDisplayDecimal(quantity, displayPrecision.quantity)} places={precision.quantity} />
      </td>
      {cumulative && <td className="dom-cumulative"><AlignedValue value={unit === 'base' ? row.cumulative_base : row.cumulative_quote} display={formatDisplayDecimal(unit === 'base' ? row.cumulative_base : row.cumulative_quote, displayPrecision.quantity)} places={precision.cumulative} /></td>}
    </tr>;
  };
  const stepOptions = data?.step_options ?? [];
  const health = error ? ordered.all.length ? held ? 'Stale · Frozen' : 'Stale snapshot' : 'Unavailable' : held ? 'Frozen' : liveStatus ? `${ordered.all.length ? 'Retained · ' : ''}${liveStatus}` : diagnostic ? 'Unavailable' : data?.coverage?.full_depth && !data.reasons.length ? 'Eligible' : 'Partial';
  const incident = error ? presentReason(error) : data?.reasons.map(presentReason).join(' ');
  const healthDetail = [
    liveStatus ? `${liveStatus} · ${ordered.all.length ? 'retained grouped snapshot for inspection' : 'no qualified grouped depth yet'} · not current native touch` : null,
    error ? `DOM update unavailable; ${ordered.all.length ? 'displaying retained snapshot' : 'no grouped depth shown'}. ${presentReason(error)}` : null,
    held ? `Frozen DOM snapshot${viewPaused ? '; global view paused' : ''}` : null,
    data?.coverage?.full_depth ? 'Full-depth feed' : 'Partial / bounded depth',
    ...(data?.reasons.map(presentReason) ?? []),
  ].filter(Boolean).join(' · ');
  const grouping = <label className="dom-group">Group<select aria-label="DOM price grouping" value={priceStep} title={displayLive && !data?.tick_size ? `Display grouping step: ${data?.step ?? 'unavailable'}; not a fixed venue tick` : undefined} onChange={event => onPriceStep(event.target.value)}><option value="">{data?.tick_size ? `Tick ${data.tick_size}` : displayLive ? 'Display step' : 'Tick unknown'}</option>{priceStep && !stepOptions.includes(priceStep) && <option value={priceStep}>{priceStep}</option>}{stepOptions.map(step => <option key={step} value={step}>{step}</option>)}</select></label>;
  return <Panel title="Order book" className="ladder-panel depth-ladder" extra={<div className="dom-header-actions"><div className="tabs"><button ref={headerAction} aria-label={frozen ? 'Unfreeze DOM' : 'Freeze DOM'} aria-pressed={frozen} onClick={onFreeze} data-testid="dom-freeze">{frozen ? 'Resume' : 'Freeze'}</button></div>{extra}</div>}>
    <div className="dom-toolbar">
      {!displayLive && grouping}
      <div className="dom-status" aria-busy={loading} title={healthDetail}>
        <span className={error || held || diagnostic || health === 'Partial' ? 'warning' : undefined} role={error ? 'alert' : undefined} aria-label={`${health} · ${healthDetail}`}>{health}</span>
        {!held && <span title={following ? 'Following midpoint' : 'Manual position'}>{following ? 'Follow' : 'Pinned'}</span>}
      </div>
      {displayLive && incident && <details className="dom-coverage">
        <summary className="warning" aria-label="Order book warnings and coverage">Warnings</summary>
        <div className="dom-coverage-content">
          <p className="dom-notice warning" role={error ? 'alert' : 'status'}>{incident}</p>
          <Reasons reasons={error ? [error, ...(data?.reasons ?? [])] : data?.reasons ?? []} diagnostic />
        </div>
      </details>}
      <details ref={settings} className="dom-settings">
        <summary>Settings</summary>
        <div className="dom-settings-panel">
          <div className="dom-controls">
            {displayLive && grouping}
            <label>Rows<select aria-label="Ladder rows" value={rows} onChange={event => onRows(Number(event.target.value))}>{![10, 15, 25, 50, 100].includes(rows) && <option>{rows}</option>}{[10, 15, 25, 50, 100].map(value => <option key={value}>{value}</option>)}</select></label>
            <label>Size<select aria-label="DOM quantity units" value={unit} onChange={event => onUnit(event.target.value as 'base' | 'quote')}><option value="base">Base</option><option value="quote">Quote</option></select></label>
            <label><input type="checkbox" aria-label="Cumulative depth" checked={cumulative} onChange={event => onCumulative(event.target.checked)} />Cumulative</label>
            <label><input type="checkbox" aria-label="Follow midpoint" checked={following} onChange={event => event.target.checked ? resumeFollow() : suspendFollow()} />Follow midpoint</label>
          </div>
          <div className="dom-scale"><button aria-label="Recenter DOM" onClick={resumeFollow}>Recenter</button><span>{diagnostic ? 'Bar scale unavailable' : <>Bar cap: <span className="number" title={denominator ?? '—'}>{formatDisplayDecimal(denominator, displayPrecision.quantity)}</span> {quantityUnit}</>}</span><button disabled={diagnostic || !ordered.all.length} onClick={() => setScaleRevision(value => value + 1)}>Rescale depth</button></div>
          {held && <p className="dom-notice warning">Frozen DOM snapshot{viewPaused ? ' · global view paused' : ''}</p>}
          {error && <p className="dom-notice error">DOM update unavailable · {ordered.all.length ? 'displaying retained snapshot' : 'no grouped depth shown'}. {presentReason(error)}</p>}
          {error && <Details lazy active={active} title="DOM update diagnostics" value={error} />}
          {displayLive && incident && <p className="dom-notice warning">{incident}</p>}
          <Reasons reasons={data?.reasons ?? []} diagnostic={displayLive ? true : undefined} />
          {summary && <dl className="dom-native-summary">
            <dt>Midpoint</dt><dd className="number" title={summary.midpoint}>{formatDisplayDecimal(summary.midpoint, displayPrecision.price)} {data?.quote_unit}</dd>
            <dt>Spread</dt><dd className="number" title={summary.spread}>{formatDisplayDecimal(summary.spread, displayPrecision.price)} {data?.quote_unit} · {summary.spread_ticks == null ? 'Tick distance unavailable' : `${summary.spread_ticks} ticks`}</dd>
            <dt>Spread bps</dt><dd className="number" title={summary.spread_bps}>{formatDisplayDecimal(summary.spread_bps, displayPrecision.quantity)}</dd>
            <dt>Native best bid</dt><dd className="number" title={summary.best_bid}>{formatDisplayDecimal(summary.best_bid, displayPrecision.price)} {data?.quote_unit}</dd>
            <dt>Native best ask</dt><dd className="number" title={summary.best_ask}>{formatDisplayDecimal(summary.best_ask, displayPrecision.price)} {data?.quote_unit}</dd>
          </dl>}
          <details className="dom-scope"><summary>Scope & provenance</summary>
            <p className="caption">Aggregated L2 resting liquidity, not individual orders or executions. DOM grouping is independent of chart grouping. Displayed row limits do not change native retained depth.</p>
            <p className="caption">{data?.coverage?.full_depth ? 'Full-depth feed' : 'Partial / unknown outside scope'} · displayed {ordered.bids.length} bid / {ordered.asks.length} ask rows. Native mode: {data?.source_mode ?? 'unknown'} · subscribed depth: {data?.coverage?.subscribed_depth ?? 'unknown'} · retained {data?.coverage?.retained_bid_levels ?? '—'} bid / {data?.coverage?.retained_ask_levels ?? '—'} ask levels. Group step <span className="number" title={data?.step}>{formatDisplayDecimal(data?.step, displayPrecision.price)}</span> · quantity {quantityUnit}.</p>
            <p className="caption">Bars share a held scale; values above the cap saturate. Rescale explicitly to the current displayed maximum. Brief left/right outlines show observed size increases/decreases at the same side and price, not trades or cancellations. Missing or newly visible rows imply no change. Native best buckets are bold; ungrouped native touches are shown separately. Display precision never changes native evidence, grouping, pins or cursor prices.</p>
            <Details lazy active={active} title={`${diagnostic ? 'Unavailable / diagnostic' : held ? 'Frozen grouped evidence' : 'Eligible grouped evidence'} · as of ${timestamp(data?.asof?.receive_wall_ns)}`} value={data} />
          </details>
        </div>
      </details>
    </div>
    {!displayLive && incident && <p className="dom-notice warning" role={error ? 'alert' : 'status'}>{incident}</p>}
    <div className="dom-touch-strip" aria-label="Ungrouped native best prices">
      <span className="bid">Bid <strong className="number" title={summary?.best_bid}>{formatDisplayDecimal(summary?.best_bid, displayPrecision.price)}</strong></span>
      <span className="ask">Ask <strong className="number" title={summary?.best_ask}>{formatDisplayDecimal(summary?.best_ask, displayPrecision.price)}</strong></span>
      <span className="dom-touch-unit">{data?.quote_unit || 'quote unit unknown'} · native touch, not bucket</span>
    </div>
    <div className="dom-native-spread" aria-label="Native spread">{summary ? <>Spread <span className="number" title={summary.spread}>{formatDisplayDecimal(summary.spread, displayPrecision.price)}</span> {data?.quote_unit || 'quote unit unknown'} · {summary.spread_ticks == null ? 'Tick distance unavailable' : `${summary.spread_ticks} ticks`}</> : 'Spread unavailable'}</div>
    <div ref={scroll} className="scroll ladder-scroll" tabIndex={0} role="region" aria-label="Order book depth"
      onWheel={suspendFollow} onTouchStart={suspendFollow}
      onPointerDown={event => { if (event.target === event.currentTarget) suspendFollow(); }}
      onKeyDown={event => { if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) suspendFollow(); }}
      onScroll={event => {
        if (!active) return;
        // In the display desk, layout clamping and queued recenter events are
        // not manual positioning. Wheel, touch, scrollbar, keys and row focus
        // explicitly suspend follow without mistaking resize scrolls for input.
        if (displayLive) return;
        const target = expectedScroll.current;
        expectedScroll.current = null;
        if (target !== null && Math.abs(event.currentTarget.scrollTop - target) <= 1) return;
        suspendFollow();
      }}>
      {!ordered.all.length ? <Empty>No eligible grouped depth. Unknown coverage is not zero.</Empty> : <table ref={table} className={`ladder${diagnostic ? ' dom-diagnostic' : ''}`} data-testid="grouped-ladder" data-presented-instrument={data?.instrument_id} data-presented-generation={data?.generation}><thead><tr><th scope="col">Side</th><th scope="col" title={data?.quote_unit}>Price {data?.quote_unit ?? '—'}</th><th scope="col" title={quantityUnit}>Qty {quantityUnit ?? '—'}</th>{cumulative && <th scope="col" aria-label={`Cumulative ${quantityUnit ?? 'unit unavailable'}`} title={`Cumulative ${quantityUnit ?? 'unit unavailable'}`}>Σ {quantityUnit ?? '—'}</th>}</tr></thead><tbody>
        {ordered.asks.map(renderRow)}
        <tr ref={middle} className="dom-spread" aria-hidden="true"><td colSpan={cumulative ? 4 : 3} /></tr>
        {ordered.bids.map(renderRow)}
      </tbody></table>}
    </div>
  </Panel>;
}
