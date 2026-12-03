import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';
import {
  createProjectionRenderer, projectionProblem,
  projectAnchor, type ProjectionRenderer, type ProjectionStats, type ProjectionMark, type ProjectionTick,
  type ProjectionHeightDomain, type ProjectionInstrument,
} from './projection-renderer';
export type { ProjectionMark, ProjectionTick } from './projection-renderer';

export type ProjectionSurfaceProps = {
  title: string;
  evidenceClass?: string;
  marks: readonly ProjectionMark[];
  selected: string | null;
  onSelect: (key: string) => void;
  xAxis: string;
  yAxis: string;
  heightAxis: string;
  /** Exact source maximum for the normalized H axis; absent leaves normalized ticks. */
  heightMaximum?: string;
  heightUnit?: string;
  selectionBadge?: string;
  /** Categorical locator in the native X coordinate, independent of selected row. */
  locatedMarket?: { at: number; label: string };
  xTicks?: readonly ProjectionTick[];
  yTicks?: readonly ProjectionTick[];
  initialMode?: 'plan' | 'perspective';
  onModeChange?: (mode: 'plan' | 'perspective') => void;
  instrument?: ProjectionInstrument;
  heightDomain?: ProjectionHeightDomain;
  plan?: ReactNode;
};
const EMPTY_TICKS: readonly ProjectionTick[] = [];
const INITIAL_STATS: ProjectionStats = {
  draws: 0, drawCalls: 0, pickDraws: 0, durationMs: 0, buffers: 0, programs: 0,
  vertexArrays: 0, framebuffers: 0, textures: 0, renderbuffers: 0, contexts: 0, suspended: true,
};

type ProjectionView = { matrix: Float32Array | null; width: number; height: number };
type ProjectionFrame = ProjectionView & { stats: ProjectionStats };
type FrameStore = {
  getSnapshot: () => ProjectionFrame;
  getView: () => ProjectionView;
  subscribe: (listener: () => void) => () => void;
  publish: (next: ProjectionFrame) => void;
};
function frameStore(): FrameStore {
  let snapshot: ProjectionFrame = { matrix: null,stats: INITIAL_STATS,width: 0,height: 0 };
  let view: ProjectionView = snapshot;
  const listeners = new Set<() => void>();
  return {
    getSnapshot: () => snapshot,
    getView: () => view,
    subscribe: (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    publish(next: ProjectionFrame) {
      if (next.matrix !== view.matrix || next.width !== view.width || next.height !== view.height) view = next;
      snapshot = next;
      for (const listener of listeners) listener();
    },
  };
}
const STAT_ATTRIBUTES = {
  draws: 'draw-count', drawCalls: 'draw-calls', pickDraws: 'pick-draws', durationMs: 'draw-duration-ms',
  buffers: 'active-buffers', programs: 'active-programs', vertexArrays: 'active-vertex-arrays',
  framebuffers: 'active-framebuffers', textures: 'active-textures', renderbuffers: 'active-renderbuffers',
  contexts: 'active-contexts', suspended: 'suspended',
} as const;
const STAT_KEYS = Object.keys(STAT_ATTRIBUTES) as (keyof ProjectionStats)[];

function GraphicsDiagnostics({ store }: { store: FrameStore }) {
  const { stats } = useSyncExternalStore(store.subscribe,store.getSnapshot,store.getSnapshot);
  return <details className="projection-diagnostics"><summary>Local graphics diagnostics</summary>
    <output>Visible draws {stats.draws}; GPU submissions {stats.drawCalls}; picking draws {stats.pickDraws}; last CPU submission {stats.durationMs.toFixed(2)} ms (not GPU time). Active: {stats.contexts} context, {stats.programs} program, {stats.buffers} buffers, {stats.vertexArrays} vertex arrays, {stats.framebuffers} framebuffer, {stats.textures} texture, {stats.renderbuffers} depth buffer. {stats.suspended ? 'Suspended.' : 'Event-driven; no idle animation.'}</output>
  </details>;
}
function geometryDescription(mark: ProjectionMark): string {
  const instant = mark.x0 === mark.x1 || mark.y0 === mark.y1;
  return `${mark.height === 0 ? 'Zero height' : mark.height < 0 ? 'Negative height' : 'Positive height'}${instant ? '; instant or collapsed floor extent, no area added' : ''}`;
}
// A visibility floor changes ink only, never the supplied geometric height.
function planInk(height: number): number {
  return height === 0 ? 0 : 0.18 + 0.72 * Math.min(1, Math.abs(height));
}
const PLAN_SCALE = [0.25, 0.5, 1] as const;

function PlanMap({ marks, selected, onSelect, xAxis, yAxis, xTicks = EMPTY_TICKS, yTicks = EMPTY_TICKS, title, instrument }: ProjectionSurfaceProps) {
  const selectedIndex = marks.findIndex(mark => mark.key === selected);
  const focusIndex = Math.max(0, selectedIndex);
  const inspect = (event: KeyboardEvent<SVGGElement>, index: number) => {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect(marks[index]!.key); return; }
    let next: number;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = Math.min(marks.length - 1,index + 1);
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = Math.max(0,index - 1);
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = marks.length - 1;
    else return;
    event.preventDefault();
    event.currentTarget.parentElement?.querySelectorAll<SVGGElement>('[data-projection-key]')[next]?.focus();
  };
  return <>
    <div className="projection-plan-scale" role="group" aria-label="Normalized height ink scale">
      <strong>Plan ink · |normalized height|</strong>
      <span><i className="projection-scale-hole" aria-hidden="true" />Hole · no supplied cell</span>
      <span><i className="projection-scale-zero" aria-hidden="true" />0 · measured flat</span>
      <span><i className="projection-scale-swatch" style={{ opacity: planInk(Number.MIN_VALUE) }} aria-hidden="true" />Tiny nonzero · minimum visible ink</span>
      {PLAN_SCALE.map(value => <span key={value}><i className="projection-scale-swatch" style={{ opacity: planInk(value) }} aria-hidden="true" />{value}</span>)}
      <small>Ink increases with absolute height; + / − retain sign. Exact labels and row selection remain authoritative, not color.</small>
    </div>
    <div className="projection-plan-scroll" tabIndex={0} role="region" aria-label={`${title}: exact-key plan map`}>
    <svg className="projection-plan-map" viewBox="0 0 1000 500" role="group" aria-label={`${title}; ${xAxis} by ${yAxis}. Ink encodes absolute normalized height; sign is symbolic. Inspect exact rows for values.`}>
      <g className="projection-plan-grid" aria-hidden="true">
        {Array.from({ length: 11 },(_,i) => <path key={i} d={`M ${80+i*84} 40 V 420 M 80 ${40+i*38} H 920`} />)}
      </g>
      <g>
        {marks.map((mark,index) => {
          const x = 80+mark.x0*840, y = 40+(1-mark.y1)*380;
          const w = (mark.x1-mark.x0)*840, h = (mark.y1-mark.y0)*380;
          const instant = w === 0 || h === 0;
          return <g key={mark.key} data-projection-key={mark.key} data-tone={mark.tone}
            className={`projection-plan-mark${selected === mark.key ? ' is-selected' : ''}${mark.height === 0 ? ' is-zero' : ''}`}
            style={instrument === 'positioning' ? { color: mark.bias === undefined ? 'var(--text-muted)'
              : `color-mix(in srgb, var(${mark.bias < 0 ? '--sell' : '--buy'}) ${Math.abs(mark.bias)*100}%, var(--neutral, var(--text-secondary)))` } : undefined}
            fillOpacity={planInk(mark.height)}
            role="button" tabIndex={index === focusIndex ? 0 : -1} aria-pressed={selected === mark.key}
            aria-label={`${mark.label}; ${geometryDescription(mark)}`} onClick={() => onSelect(mark.key)} onKeyDown={event => inspect(event,index)}>
            <title>{mark.label}; {geometryDescription(mark)}</title>
            {instant ? <>
              <path className="projection-instant-hit" d={`M ${x} ${y} L ${x+w} ${y+h}`} />
              <path className="projection-instant" strokeOpacity={mark.height === 0 ? 1 : planInk(mark.height)} d={`M ${x} ${y} L ${x+w} ${y+h}`} />
              {w === 0 && h === 0 && <path className="projection-point" strokeOpacity={mark.height === 0 ? 1 : planInk(mark.height)} d={`M ${x} ${y-4} l 4 4 -4 4 -4 -4 Z`} />}
            </> : <rect x={x} y={y} width={w} height={h} />}
            {w > 20 && h > 20 && <text className="projection-plan-sign" x={x+w/2} y={y+h/2} textAnchor="middle" dominantBaseline="central" aria-hidden="true">{mark.height === 0 ? '0' : mark.height < 0 ? '−' : '+'}</text>}
          </g>;
        })}
      </g>
      <g className="projection-plan-axes" aria-hidden="true">
        <path d="M 80 30 V 420 H 930" />
        {xTicks.filter(tick => Number.isFinite(tick.at) && tick.at >= 0 && tick.at <= 1).map((tick,i) => <g key={i}><path d={`M ${80+tick.at*840} 420 v 6`} /><text x={80+tick.at*840} y={447} textAnchor={tick.at === 0 ? 'start' : tick.at === 1 ? 'end' : 'middle'}>{tick.label}</text></g>)}
        {yTicks.filter(tick => Number.isFinite(tick.at) && tick.at >= 0 && tick.at <= 1).map((tick,i) => <g key={i}><path d={`M 74 ${40+(1-tick.at)*380} h 6`} /><text x={70} y={44+(1-tick.at)*380} textAnchor="end">{tick.label}</text></g>)}
        <text x={500} y={482} textAnchor="middle">{xAxis}</text>
        <text x={80} y={22}>{yAxis}</text>
      </g>
    </svg>
    </div>
  </>;
}

type RailTick = { key: string; text: string; tick: ProjectionTick; keyed: boolean };
type InstrumentLabel = { key: string; text: string; x: number; y: number; width: number; anchorX: number; anchorY: number; visible: boolean };
function railTicks(ticks: readonly ProjectionTick[], axis: 'X' | 'Y', instrument?: ProjectionInstrument): RailTick[] {
  const names = ticks.map(tick => tick.displayLabel ?? tick.label);
  const counts = new Map<string, number>();
  for (const name of names) counts.set(name, (counts.get(name) ?? 0) + 1);
  return ticks.map((tick, index) => {
    const name = names[index]!;
    const collision = counts.get(name)! > 1;
    const short = instrument === 'positioning' ? collision ? `${name} · ${index + 1}` : name : `${axis}/${name}`;
    const keyed = !name || short.length > (instrument === 'positioning' ? 11 : 18) || /[^\x20-\x7E]/.test(short);
    return { key: `${axis}${index + 1}`, text: keyed ? `${axis}${index + 1}` : short, tick, keyed };
  });
}
/** Local tick ink follows the same matrix as geometry. Crowded ticks stay in the
 * complete axis key, rather than acquiring long callouts or invented positions. */
function AxisOverlay({ store, xTicks, yTicks, heightDomain, heightMaximum, heightUnit, locatedMarket }: {
  store: FrameStore; xTicks: readonly RailTick[]; yTicks: readonly RailTick[]; heightDomain: ProjectionHeightDomain;
  heightMaximum?: string; heightUnit?: string; locatedMarket?: { at: number; label: string };
}) {
  const { matrix, width, height } = useSyncExternalStore(store.subscribe,store.getView,store.getView);
  const labels: InstrumentLabel[] = [];
  let located: { x0: number; y0: number; x1: number; y1: number; label: string } | null = null;
  if (matrix && width > 0 && height > 0) {
    const center = projectAnchor(matrix,0.5,0.5);
    const add = (key: string, text: string, x: number, y: number, h: number, axis: 'X' | 'Y' | 'H') => {
      const anchor = projectAnchor(matrix,x,y,h);
      if (!anchor.visible) return;
      const boxWidth = text.length * 6.2 + 10;
      const anchorX = anchor.x*width, anchorY = anchor.y*height;
      const dx = (anchor.x-center.x)*width, dy = (anchor.y-center.y)*height;
      const length = Math.hypot(dx,dy) || 1;
      const offsetX = axis === 'H' ? -boxWidth/2-10
        : axis === 'X' ? (x === 0 ? boxWidth/2 : x === 1 ? -boxWidth/2 : 0) : dx/length*(boxWidth/2+9);
      const offsetY = axis === 'H' ? 0 : axis === 'X' ? 24 : dy/length*20;
      const lx = anchorX+offsetX, ly = anchorY+offsetY;
      if (lx-boxWidth/2 < 2 || lx+boxWidth/2 > width-2 || ly < 10 || ly > height-10) return;
      if (labels.some(label => Math.abs(label.x-lx) < (label.width+boxWidth)/2+5 && Math.abs(label.y-ly) < 21)) return;
      labels.push({ key,text,x: lx,y: ly,width: boxWidth,anchorX,anchorY,visible: true });
    };
    // The axis keeps exact source endpoints when provided; interior fractions are
    // never presented as economic values derived from a rounded source string.
    const sourceMaximum = heightMaximum && heightMaximum !== 'Unavailable' ? heightMaximum : null;
    const unit = heightUnit ? ` ${heightUnit}` : '';
    const extremes = sourceMaximum === '0' ? [0] : heightDomain === 'positive' ? [0,1] : [-1,0,1];
    for (const value of extremes) {
      const text = sourceMaximum ? `H ${value === 0 ? '0' : `${value < 0 ? '−' : '+'}${sourceMaximum}`}${unit}` : `H/${value > 0 ? '+' : ''}${value}`;
      add(`h-${value}`,text,0,1,value,'H');
    }
    for (const item of xTicks) add(item.key,item.text,item.tick.at,1,0,'X');
    for (const item of yTicks) add(item.key,item.text,1,item.tick.at,0,'Y');
    if (locatedMarket && Number.isFinite(locatedMarket.at) && locatedMarket.at >= 0 && locatedMarket.at <= 1) {
      const back = projectAnchor(matrix,locatedMarket.at,0);
      const front = projectAnchor(matrix,locatedMarket.at,1);
      const label = xTicks.find(item => item.tick.at === locatedMarket.at)?.text ?? locatedMarket.label;
      if (back.visible && front.visible) located = {
        x0: back.x*width,y0: back.y*height,x1: front.x*width,y1: front.y*height,label,
      };
    }
  }
  return <svg className="projection-anchors" viewBox={`0 0 ${width || 1} ${height || 1}`} aria-hidden="true">
    {located && <g className="projection-located-market">
      <path d={`M ${located.x0} ${located.y0} L ${located.x1} ${located.y1}`} />
      <circle cx={located.x1} cy={located.y1} r={3} />
      <text x={Math.min(width-('LOCATED · '.length+located.label.length)*3.1-4,Math.max(('LOCATED · '.length+located.label.length)*3.1+4,located.x1))} y={Math.min(height-13,Math.max(13,located.y1+39))} textAnchor="middle">LOCATED · {located.label}</text>
    </g>}
    {labels.map(label => <g key={label.key}>
      <path d={`M ${label.anchorX} ${label.anchorY} l ${(label.x-label.anchorX)*0.18} ${(label.y-label.anchorY)*0.18}`} />
      <rect x={label.x-label.width/2} y={label.y-9} width={label.width} height={18} rx={1} />
      <text x={label.x} y={label.y} dominantBaseline="central" textAnchor="middle">{label.text}</text>
    </g>)}
  </svg>;
}

/** Geometry is presentation only. Selection always returns the supplied native key. */
export function ProjectionSurface(props: ProjectionSurfaceProps) {
  const { title, marks, selected, onSelect, xAxis, yAxis, heightAxis, xTicks = EMPTY_TICKS, yTicks = EMPTY_TICKS, initialMode = 'plan', plan, instrument, heightDomain: requestedDomain = 'signed' } = props;
  // A declared positive view must never clip a supplied negative row.
  const heightDomain = useMemo<ProjectionHeightDomain>(() => requestedDomain === 'positive' && !marks.some(mark => mark.height < 0) ? 'positive' : 'signed',[marks,requestedDomain]);
  const id = useId();
  const [requestedMode,setRequestedMode] = useState(initialMode);
  const [availability,setAvailability] = useState({ available: true, reason: '', initialized: false });
  const frames = useMemo(frameStore,[]);
  const surface = useRef<HTMLElement>(null);
  const [interaction,setInteraction] = useState<'orbit' | 'pan'>('orbit');
  const canvas = useRef<HTMLCanvasElement>(null);
  const palette = useRef<HTMLDivElement>(null);
  const renderer = useRef<ProjectionRenderer | null>(null);
  const current = useRef({ marks,selected,onSelect,interaction,heightDomain });
  current.current = { marks,selected,onSelect,interaction,heightDomain };
  const problem = useMemo(() => projectionProblem(marks),[marks]);
  const effectiveMode = requestedMode === 'perspective' && availability.available && !problem ? 'perspective' : 'plan';
  const chosen = marks.find(mark => mark.key === selected);
  const validXTicks = useMemo(() => xTicks.filter(tick => Number.isFinite(tick.at) && tick.at >= 0 && tick.at <= 1),[xTicks]);
  const validYTicks = useMemo(() => yTicks.filter(tick => Number.isFinite(tick.at) && tick.at >= 0 && tick.at <= 1),[yTicks]);
  const xRail = useMemo(() => railTicks(validXTicks, 'X', instrument), [validXTicks,instrument]);
  const yRail = useMemo(() => railTicks(validYTicks, 'Y', instrument), [validYTicks,instrument]);

  useEffect(() => {
    if (requestedMode !== 'perspective' || problem || !canvas.current) return;
    const host = surface.current;
    let alive = true;
    setAvailability({ available: true,reason: '',initialized: false });
    // Computed theme colors are sRGB (including native color-mix output).
    // No readback canvas or synchronous GPU read is involved in camera drawing.
    const colors = () => {
      const values = new Float32Array(21);
      const probes = palette.current!.children;
      for (let i = 0; i < 7; i++) {
        const css = getComputedStyle(probes[i]!).color;
        const channels = css.slice(css.indexOf('(')+1).match(/[-+]?(?:\d*\.?\d+)(?:e[-+]?\d+)?/gi)!;
        const scale = css.startsWith('color(') ? 1 : 255;
        for (let c = 0; c < 3; c++) values[i*3+c] = Number(channels[c])/scale;
      }
      return { palette: values.subarray(0,12),ink: values.subarray(12,15),grid: values.subarray(15,18),floor: values.subarray(18,21) };
    };
    const instance = createProjectionRenderer(canvas.current,{
      marks: current.current.marks,selected: current.current.selected,colors,instrument,heightDomain: current.current.heightDomain,
      onSelect: key => current.current.onSelect(key),
      onAvailable: (available,reason) => { if (alive) setAvailability({ available,reason,initialized: true }); },
      onFrame: (matrix,stats) => {
        if (!alive) return;
        // Only the overlay and diagnostics subscribe. Camera motion never
        // reconciles the plan, native-row options, reading key or selection DOM.
        const visibleMatrix = stats.draws > 0 ? matrix : null;
        if (host) {
          const previous = frames.getSnapshot();
          for (const key of STAT_KEYS) {
            if (previous.stats[key] !== stats[key]) host.setAttribute(`data-${STAT_ATTRIBUTES[key]}`,String(stats[key]));
          }
          if (previous.matrix !== visibleMatrix) host.setAttribute('data-camera',visibleMatrix ? Array.from(visibleMatrix).join(',') : '');
        }
        frames.publish({ matrix: visibleMatrix,stats,width: canvas.current?.clientWidth ?? 0,height: canvas.current?.clientHeight ?? 0 });
      },
    });
    renderer.current = instance;
    instance.interaction(current.current.interaction);
    return () => {
      alive = false; renderer.current = null; instance.dispose();
      if (host) {
        for (const key of STAT_KEYS) host.setAttribute(`data-${STAT_ATTRIBUTES[key]}`,String(INITIAL_STATS[key]));
        host.setAttribute('data-camera','');
      }
      frames.publish({ matrix: null,stats: INITIAL_STATS,width: 0,height: 0 });
    };
  },[requestedMode,problem,instrument,frames]);

  useLayoutEffect(() => {
    if (!problem) renderer.current?.update(marks,selected,heightDomain);
  },[marks,selected,problem,heightDomain]);

  const status = problem || (requestedMode === 'perspective' && !availability.available) ? 'unavailable'
    : requestedMode === 'perspective' && !availability.initialized ? 'initializing' : 'ready';
  return <section ref={surface} className="projection-surface" data-testid="projection-surface" data-mode={effectiveMode}
    data-instrument={instrument} data-height-domain={heightDomain}
    data-selected={selected ?? ''} data-status={status} data-suspended={INITIAL_STATS.suspended}
    data-draw-count={0} data-draw-calls={0} data-pick-draws={0}
    data-draw-duration-ms={0} data-active-buffers={0} data-active-programs={0}
    data-active-vertex-arrays={0} data-active-framebuffers={0}
    data-active-textures={0} data-active-renderbuffers={0} data-active-contexts={0}
    data-camera="" aria-labelledby={`${id}-title`}>
    <header className="projection-heading"><h3 id={`${id}-title`}>{title}</h3>
      {props.evidenceClass && <strong className="projection-evidence">{props.evidenceClass}</strong>}
      <div className="projection-controls" role="group" aria-label={`${title} view`}>
        <button type="button" aria-pressed={effectiveMode === 'plan'} onClick={() => { setRequestedMode('plan'); if (requestedMode !== 'plan') props.onModeChange?.('plan'); }}>Plan view</button>
        <button type="button" aria-pressed={effectiveMode === 'perspective'} disabled={Boolean(problem)} onClick={() => { setRequestedMode('perspective'); if (requestedMode !== 'perspective') props.onModeChange?.('perspective'); }}>Perspective view</button>
        <button type="button" disabled={effectiveMode !== 'perspective'} onClick={() => renderer.current?.reset()}>Reset camera</button>
      </div>
    </header>
    <div className="projection-axis-summary"><span><b>X</b> {xAxis}</span><span><b>Y</b> {yAxis}</span><span><b>H</b> {heightAxis}</span></div>
    <div ref={palette} className="projection-palette" aria-hidden="true"><span data-tone="positive" /><span data-tone="negative" /><span data-tone="neutral" /><span data-tone="model" /><span className="projection-ink" /><span className="projection-grid-ink" /><span className="projection-floor-ink" /></div>
    {(problem || (requestedMode === 'perspective' && availability.reason)) && <p className="projection-warning" role="status">{problem || availability.reason}</p>}
    {requestedMode === 'perspective' && !problem && <>
      <div className="projection-camera-tools" hidden={effectiveMode !== 'perspective'}>
        <div className="projection-controls projection-presets" role="group" aria-label="Camera presets">
          <button type="button" onClick={() => renderer.current?.preset('isometric')} title="Three-quarter orthographic view">Isometric</button>
          <button type="button" onClick={() => renderer.current?.preset('elevation')} title={`X × H · ${xAxis} × ${heightAxis}`}>Elevation · X/H</button>
          <button type="button" onClick={() => renderer.current?.preset('end')} title={`Y × H · ${yAxis} × ${heightAxis}`}>End · Y/H</button>
          <button type="button" onClick={() => renderer.current?.preset('profile')} title={`Elevated floor profile · ${xAxis} × ${yAxis}`}>Profile · X/Y</button>
        </div>
        <div className="projection-controls" role="group" aria-label="Drag interaction">
          {(['orbit','pan'] as const).map(mode => <button key={mode} type="button" aria-pressed={interaction === mode} onClick={() => { setInteraction(mode); renderer.current?.interaction(mode); }}>{mode === 'orbit' ? 'Orbit' : 'Pan'}</button>)}
        </div>
        <div className="projection-controls" role="group" aria-label={`${interaction} camera`}>
          {(['left','right','up','down'] as const).map((direction,i) => <button key={direction} type="button" aria-label={`${interaction} ${direction}`} onClick={() => renderer.current?.move(direction,interaction)}>{['←','→','↑','↓'][i]}</button>)}
          <button type="button" aria-label="Zoom out" onClick={() => renderer.current?.move('out',interaction)}>−</button>
          <button type="button" aria-label="Zoom in" onClick={() => renderer.current?.move('in',interaction)}>+</button>
        </div>
        <span>Parallel · linear H · {heightDomain === 'positive' ? '0 … +1' : '−1 … +1'}</span>
      </div>
      <div className="projection-instrument" hidden={effectiveMode !== 'perspective'}>
      <div className="projection-stage">
        <canvas key={instrument ?? 'projection'} ref={canvas} data-testid="projection-canvas" tabIndex={0} role="img" aria-label={`${title}: rotatable discrete projection; semantic X and Y ticks, ${heightDomain === 'signed' ? 'signed' : 'positive'} normalized height H`} aria-describedby={`${id}-camera-help ${id}-axis-key`} />
        <AxisOverlay store={frames} xTicks={xRail} yTicks={yRail} heightDomain={heightDomain} heightMaximum={props.heightMaximum} heightUnit={props.heightUnit} locatedMarket={props.locatedMarket} />
        {instrument === 'positioning' && props.selectionBadge && selected && <span className="projection-stage-selection">SELECTED · {props.selectionBadge}</span>}
      </div>
      </div>
      {effectiveMode === 'perspective' && <>
        <details className="projection-axis-key" id={`${id}-axis-key`}>
          <summary>Axis key · {instrument === 'positioning' ? `${validXTicks.length} markets / ${validYTicks.length} cohorts` : `${validXTicks.length} time ticks / ${validYTicks.length} price ticks`} · H {props.heightMaximum && props.heightMaximum !== 'Unavailable' ? `${heightDomain === 'signed' ? `−${props.heightMaximum}` : '0'} … ${props.heightMaximum} ${props.heightUnit ?? ''}` : 'normalized'}</summary>
          <p>H is {heightDomain} and normalized to {heightDomain === 'positive' ? '0 … +1' : '−1 … +1'} of the {props.heightMaximum && props.heightMaximum !== 'Unavailable' ? `page-local absolute maximum ${props.heightMaximum} ${props.heightUnit ?? ''}` : 'declared source scale'}. {instrument === 'positioning' ? 'X and Y are categorical.' : 'X is sampled time; Y is native price.'} Screen lengths across axes are not comparable. Exact values remain in native rows.</p>
          <div className="projection-key-columns">
            {([['X',xAxis,validXTicks],['Y',yAxis,validYTicks]] as const).map(([axis,label,ticks]) => <div key={axis}><h4>{axis} · {label}</h4><dl>{ticks.map((tick,i) => <div key={i}><dt>{axis}{i+1}<small>{tick.at.toLocaleString(undefined,{ maximumFractionDigits: 4 })}</small></dt><dd>{tick.label}</dd></div>)}</dl></div>)}
          </div>
        </details>
      </>}
    </>}
    {instrument === 'positioning' && <div className="projection-bias-key" role="group" aria-label="Published Bias color scale">
      <strong>Published Bias</strong><span className="projection-bias-ramp" aria-hidden="true" />
      <span>−1 short</span><span>0 balanced</span><span>+1 long</span>
      <span className="projection-bias-missing">Unpublished ≠ 0</span>
      <small>Color is published Bias, not height; ? is unavailable, not zero.</small>
    </div>}
    {plan !== undefined ? <div hidden={effectiveMode !== 'plan'}>{plan}</div>
      : effectiveMode === 'plan' && (problem ? <p>Graphic withheld. Use the exact-row selector below.</p> : <PlanMap {...props} />)}
    {!marks.length && <p className="projection-empty">No eligible projection rows. Coverage and exact values remain in the source view.</p>}
    <details className="projection-help"><summary>Camera &amp; geometry</summary>
      <p id={`${id}-camera-help`}>Drag or use Orbit / Pan and direction buttons; Shift-drag pans and wheel zooms. With graphic focus, arrows orbit, Shift+arrows pan, Home / R resets. Plan arrows navigate; Enter selects. Zero stays flat, negatives extend below, and collapsed bounds remain sheets or points. No interpolation.</p>
    </details>
    <label className="projection-row-picker" htmlFor={`${id}-row`}>Exact row
      <select id={`${id}-row`} value={chosen?.key ?? ''} disabled={!marks.length} onChange={event => { if (event.target.value) onSelect(event.target.value); }}>
        <option value="">Select a native row</option>
        {marks.map(mark => <option key={mark.key} value={mark.key}>{mark.label}</option>)}
      </select>
    </label>
    <p className="projection-selection" role="status">{chosen ? instrument === 'positioning' && props.selectionBadge ? `Selected · ${props.selectionBadge}. Exact value and native identity are in the row selector and source table.` : `${chosen.label} · ${geometryDescription(chosen)}` : 'Select a mark or exact row to inspect its native values.'}</p>
    <GraphicsDiagnostics store={frames} />
  </section>;
}
