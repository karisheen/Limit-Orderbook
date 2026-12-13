import { memo, useLayoutEffect, useRef, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { createPortal } from 'react-dom';
import type { Destination } from '../navigation/commands';
import type { Instrument } from '../api';
import { ProposalRiskPanel } from '../ProposalRiskPanel';
import { AlertsPanel, ContextPanel, ResearchPanel } from '../SignalPanels';
import { JournalPanel, PaperPanel } from '../PaperPanels';
import { AnalyticsPanel, CostsPanel, ResizeHandle } from './NativeWidgets';
import { useNativeTerminal } from './NativeContext';
import { IntelligenceWorkbench } from '../IntelligenceWorkbench';
import type { IntelligenceHandoff } from '../IntelligenceWorkbench';
import '../navigation/workflow.css';

const workflowTabs = [
  ['costs', 'Costs & proposed risk'], ['analytics', 'Core analytics'],
  ['alerts', 'Alerts'], ['context', 'Context'], ['paper', 'Paper'],
  ['journal', 'Journal'], ['research', 'Research'], ['intelligence', 'Market intelligence'],
] as const;
type WorkflowTab = typeof workflowTabs[number][0];
type WorkflowDestination = Extract<Destination, 'market' | 'microstructure' | 'simulation' | 'research'>;
const simulationTabs = [workflowTabs[4], workflowTabs[0], workflowTabs[5]] as const;
const researchTabs = [workflowTabs[6], workflowTabs[7], workflowTabs[1], workflowTabs[2], workflowTabs[3]] as const;
const standardTabs = workflowTabs.slice(0, 7);

// Delay the first render of forms and tables until requested. Once visited,
// preserve drafts and run the real deactivation cleanup. While inactive only
// ownership, availability and metadata changes need to reach those delegates.
interface PaneProps {
  id: WorkflowTab;
  active: boolean;
  scope: string;
  instruments: Instrument[];
  children: ReactNode;
}
const WorkflowPane = memo(function WorkflowPane({ id, active, children }: PaneProps) {
  const [visited, setVisited] = useState(active);
  if (active && !visited) setVisited(true);
  return <div id={`workflow-panel-${id}`} role="tabpanel" aria-labelledby={`workflow-tab-${id}`}
    tabIndex={0} hidden={!active}>{(active || visited) && children}</div>;
}, (previous, next) => !previous.active && !next.active && previous.id === next.id
  && previous.scope === next.scope && previous.instruments === next.instruments);

export function NativeTools({ destination, actionHost, handoff, navigate }: {
  destination: Destination;
  actionHost: HTMLElement | null;
  handoff?: ReactNode;
  navigate?: (destination: 'research' | 'microstructure') => void;
}) {
  const { terminal, preferences: p, updatePreferences: update, financialInstruments, usable, fence, selectInstrument: selectContextInstrument } = useNativeTerminal();
  const { frame } = terminal;
  const [selectedTabs, setSelectedTabs] = useState<Record<WorkflowDestination, WorkflowTab>>({
    market: 'costs', microstructure: 'analytics', simulation: 'paper', research: 'research',
  });
  const [microOpen, setMicroOpen] = useState<boolean | null>(null);
  const [microRecommendedOpen, setMicroRecommendedOpen] = useState<boolean | null>(null);
  const [intelligenceEntry, setIntelligenceEntry] = useState<{
    lane: IntelligenceHandoff['lane']; revision: number; arrival?: IntelligenceHandoff;
  }>({ lane: 'flow', revision: 0 });
  const inspectorButton = useRef<HTMLButtonElement>(null);
  const compareButton = useRef<HTMLButtonElement>(null);
  const focusContext = useRef(false);
  const inspectorOrigin = useRef<'inspector' | 'comparison'>('inspector');
  const tabButtons = useRef<Partial<Record<WorkflowTab, HTMLButtonElement | null>>>({});
  const intelligencePanel = useRef<HTMLDivElement>(null);
  const focusIntelligence = useRef(false);
  const analytical = destination === 'market' || destination === 'microstructure';
  const fullPage = destination === 'simulation' || destination === 'research';
  // Chart intent present before the first visit may recommend an open inspector.
  // Later lens choices are display-only, including after leaving and returning.
  const microRecommendation = microRecommendedOpen ?? (p.nativeView !== undefined);
  if (destination === 'microstructure' && microRecommendedOpen === null) setMicroRecommendedOpen(microRecommendation);
  const drawerOpen = destination === 'microstructure' ? microOpen ?? (microRecommendation || p.bottomOpen) : p.bottomOpen;
  const visible = fullPage || (analytical && drawerOpen);
  const bottomTab = analytical || fullPage ? selectedTabs[destination as WorkflowDestination] : null;
  const tabs = destination === 'simulation' ? simulationTabs : destination === 'research' ? researchTabs
    : destination === 'microstructure' ? workflowTabs : standardTabs;
  const workflow = { frame, instruments: financialInstruments, connected: usable, busy: terminal.busy, request: terminal.workflow };
  const scope = JSON.stringify([fence, frame?.source.mode, frame?.status, frame?.selection.metadata_version,
    frame?.selection.metadata_status, usable, terminal.busy, terminal.selectionPending]);
  const pane = (id: WorkflowTab) => ({ id, active: visible && bottomTab === id, scope, instruments: financialInstruments });
  const setDrawerOpen = (open: boolean) => {
    if (destination === 'microstructure') setMicroOpen(open);
    else if (destination === 'market') update({ bottomOpen: open });
  };
  const selectTab = (tab: WorkflowTab) => {
    if (!analytical && !fullPage) return;
    setSelectedTabs(current => ({ ...current, [destination]: tab }));
  };
  const toggleInspector = () => {
    inspectorOrigin.current = 'inspector';
    setDrawerOpen(!drawerOpen);
  };
  const openComparison = () => {
    inspectorOrigin.current = 'comparison';
    focusContext.current = true;
    setSelectedTabs(current => ({ ...current, market: 'context' }));
    update({ bottomOpen: true });
    if (drawerOpen && bottomTab === 'context') {
      focusContext.current = false;
      tabButtons.current.context?.focus();
    }
  };
  const openIntelligence = (lane: 'flow' | 'zones') => {
    focusIntelligence.current = true;
    setIntelligenceEntry(current => ({ lane, revision: current.revision + 1 }));
    setSelectedTabs(current => ({ ...current, microstructure: 'intelligence' }));
    setMicroOpen(true);
  };
  const transferIntelligence = (context: IntelligenceHandoff) => {
    if (!navigate) return;
    const next = destination === 'research' ? 'microstructure' : 'research';
    focusIntelligence.current = true;
    setIntelligenceEntry(current => ({ lane: context.lane, revision: current.revision + 1, arrival: context }));
    setSelectedTabs(current => ({ ...current, [next]: 'intelligence' }));
    if (next === 'microstructure') setMicroOpen(true);
    navigate(next);
  };
  const collapse = () => {
    setDrawerOpen(false);
    (inspectorOrigin.current === 'comparison' && destination === 'market' ? compareButton : inspectorButton).current?.focus();
  };
  useLayoutEffect(() => {
    if (focusContext.current && destination === 'market' && visible && bottomTab === 'context') {
      focusContext.current = false;
      tabButtons.current.context?.focus();
    }
  }, [destination, visible, bottomTab]);
  useLayoutEffect(() => {
    if (!focusIntelligence.current) return;
    focusIntelligence.current = false;
    if ((destination === 'microstructure' || destination === 'research') && visible && bottomTab === 'intelligence') {
      intelligencePanel.current?.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')?.focus();
      // The mounted read owner has copied only the arrival intent. Ordinary
      // navigation must not resurrect a consumed handoff or retain a payload.
      if (intelligenceEntry.arrival) setIntelligenceEntry(current => ({ lane: current.lane, revision: current.revision }));
    }
  }, [intelligenceEntry.revision, intelligenceEntry.arrival, destination, visible, bottomTab]);
  return <>
    {actionHost && analytical && createPortal(
      <>
        <button ref={inspectorButton} className="workflow-inspector-trigger" aria-label="Workflow inspector"
          title="Workflow inspector" aria-expanded={drawerOpen} aria-controls="workflow-inspector" onClick={toggleInspector}>
          <span className="workflow-inspector-long">Workflow </span><span className="workflow-inspector-label">inspector</span>
        </button>
        {destination === 'market' && <button ref={compareButton} type="button"
          className="workflow-inspector-trigger workflow-compare-trigger"
          aria-label="Compare markets" title="Compare markets"
          aria-expanded={drawerOpen && bottomTab === 'context'} aria-controls="workflow-panel-context"
          onClick={openComparison}>Compare<span className="workflow-compare-long"> markets</span></button>}
        {destination === 'microstructure' && <>
          <button className="workflow-inspector-trigger intelligence-direct-action" aria-controls="workflow-panel-intelligence"
            onClick={() => openIntelligence('flow')}>Cross-market CVD</button>
          <button className="workflow-inspector-trigger intelligence-direct-action" aria-controls="workflow-panel-intelligence"
            onClick={() => openIntelligence('zones')}>Liquidation zones</button>
        </>}
      </>, actionHost)}
    <section id="workflow-inspector" className="native-tools native-surface workflow-surface"
      data-mode={fullPage ? 'page' : 'drawer'} hidden={!visible}
      data-intelligence={visible && bottomTab === 'intelligence'}
      aria-label={fullPage ? destination === 'simulation' ? 'Simulation workflows' : 'Research workflows' : 'Workflow inspector'}
      style={{ '--bottom-height': `${p.bottomHeight}px` } as CSSProperties}>
      <div className="bottom-resizer" hidden={!analytical}>
        <ResizeHandle axis="vertical" reverse name="Research pane height" value={p.bottomHeight} min={170} max={460}
          onChange={bottomHeight => update({ bottomHeight })} />
      </div>
      <div className="workflow-masthead">
      <header className="workflow-page-heading" hidden={!fullPage}>
        <h1>{destination === 'simulation' ? 'Simulation' : 'Research'}</h1>
        <p>{destination === 'simulation'
          ? 'Simulation only · no live execution.'
          : 'Reports & analysis · research runs offline.'}</p>
      </header>
      <div className="workflow-dock">
        <div className="tabs research-tabs native-tools-tabs" role="tablist" aria-label="Research pane">
          {tabs.map(([id, name], index) => <button key={id} ref={node => { tabButtons.current[id] = node; }}
            id={`workflow-tab-${id}`} role="tab" tabIndex={bottomTab === id ? 0 : -1}
            aria-selected={bottomTab === id} aria-controls={`workflow-panel-${id}`} onClick={() => selectTab(id)}
            onKeyDown={event => {
              if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
              event.preventDefault();
              const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
                : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
              const nextTab = tabs[next]!;
              selectTab(nextTab[0]);
              tabButtons.current[nextTab[0]]?.focus();
            }}>{name}</button>)}
        </div>
        <button className="drawer-toggle" hidden={!analytical} aria-label="Collapse workflow drawer" onClick={collapse}>Collapse</button>
      </div>
      </div>
      <section className="research-pane native-tools-content">
        {/* Keep these delegates in one subtree: navigation changes visibility, never draft or session ownership. */}
        <div className="research-scroll">
          {fullPage && handoff}
          <WorkflowPane {...pane('costs')}>
            <CostsPanel frame={frame} instruments={financialInstruments} connected={usable} calculate={terminal.costs} />
            <ProposalRiskPanel frame={frame} connected={usable} calculate={terminal.proposalRisk} />
          </WorkflowPane>
          <WorkflowPane {...pane('analytics')}><AnalyticsPanel analytics={visible && bottomTab === 'analytics' && usable ? frame?.analytics ?? null : null} /></WorkflowPane>
          <WorkflowPane {...pane('alerts')}><AlertsPanel {...workflow} active={visible && bottomTab === 'alerts'} /></WorkflowPane>
          <WorkflowPane {...pane('context')}><ContextPanel {...workflow} active={visible && bottomTab === 'context'} selectInstrument={selectContextInstrument} /></WorkflowPane>
          <WorkflowPane {...pane('paper')}><PaperPanel {...workflow} active={visible && bottomTab === 'paper'} resumeRun={terminal.resumePaper} /></WorkflowPane>
          <WorkflowPane {...pane('journal')}><JournalPanel {...workflow} active={visible && bottomTab === 'journal'} /></WorkflowPane>
          <WorkflowPane {...pane('research')}><ResearchPanel {...workflow} active={visible && bottomTab === 'research'} /></WorkflowPane>
          {visible && bottomTab === 'intelligence' && <div ref={intelligencePanel} id="workflow-panel-intelligence" role="tabpanel"
            aria-labelledby="workflow-tab-intelligence" tabIndex={0}>
            <IntelligenceWorkbench key={`${destination}:${fence}:${intelligenceEntry.revision}`} active
              initialLane={destination === 'microstructure' ? intelligenceEntry.lane : 'datasets'}
              initialArrival={intelligenceEntry.arrival}
              onHandoff={navigate && (destination === 'research' || destination === 'microstructure') ? transferIntelligence : undefined}
              handoffLabel={destination === 'research' ? 'Inspect alongside native charts' : 'Open in Research'} />
          </div>}
        </div>
      </section>
    </section>
  </>;
}
