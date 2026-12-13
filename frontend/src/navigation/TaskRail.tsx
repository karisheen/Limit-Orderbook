import type { KeyboardEvent } from 'react';
import { Activity, AudioWaveform, ChartSpline, ChevronLeft, ChevronRight, Layers, Play, ReceiptText } from 'lucide-react';
import { DESTINATIONS } from './commands';
import type { Destination } from './commands';
import { displayOnly } from '../display-mode';

const icons = {
  market: ChartSpline,
  microstructure: AudioWaveform,
  capture: Play,
  simulation: ReceiptText,
  research: Layers,
  system: Activity,
} as const;

const destinations = displayOnly
  ? DESTINATIONS.filter(item => item.id !== 'simulation' && item.id !== 'research').map(item => item.id === 'capture'
    ? { ...item, label: 'Replay', short: 'Replay', description: 'Offline demo and registered replay source controls' } : item)
  : DESTINATIONS;
const taskGroups = [
  { label: 'Analysis', destinations: destinations.filter(item => item.id === 'market' || item.id === 'microstructure') },
  { label: displayOnly ? 'Session' : 'Workflows', destinations: destinations.filter(item => item.id !== 'market' && item.id !== 'microstructure') },
];

function browse(event: KeyboardEvent<HTMLDivElement>) {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.nativeEvent.isComposing) return;
  const keys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'];
  if (!keys.includes(event.key)) return;
  const items = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('.task-rail-link'));
  const current = items.findIndex(item => item === event.target);
  if (current < 0) return;
  event.preventDefault();
  const step = event.key === 'ArrowLeft' || event.key === 'ArrowUp' ? -1 : 1;
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (current + step + items.length) % items.length;
  items[next]?.focus();
}

export function TaskRail({ destination, navigate, expanded, onExpand }: {
  destination: Destination;
  navigate: (destination: Destination) => void;
  expanded: boolean;
  onExpand: (expanded: boolean) => void;
}) {
  const ToggleIcon = expanded ? ChevronLeft : ChevronRight;
  return <nav className="task-rail" aria-label="Task navigation" data-expanded={expanded}>
    <div className="task-rail-destinations" onKeyDown={browse}>
      {taskGroups.map(group => <div className="task-rail-group" role="group" aria-label={group.label} key={group.label}>
        <span className="task-rail-heading" aria-hidden="true">{group.label}</span>
        {group.destinations.map(item => {
          const Icon = icons[item.id];
          return <button key={item.id} type="button" className="task-rail-link"
            aria-label={item.label} aria-current={destination === item.id ? 'page' : undefined}
            title={`${item.label} · ${item.description}`} onClick={() => navigate(item.id)}>
            <Icon size={17} strokeWidth={1.5} aria-hidden="true" />
            <span className="task-rail-short" aria-hidden="true">{item.short}</span>
            <span className="task-rail-full" aria-hidden="true">{item.label}</span>
          </button>;
        })}
      </div>)}
    </div>
    <button type="button" className="task-rail-toggle" aria-label={expanded ? 'Collapse navigation' : 'Expand navigation'}
      title={expanded ? 'Collapse navigation' : 'Expand navigation'}
      aria-expanded={expanded} onClick={() => onExpand(!expanded)}>
      <ToggleIcon size={15} aria-hidden="true" />
      <span>{expanded ? 'Collapse' : 'Expand'}</span>
    </button>
  </nav>;
}
