import { useState } from 'react';
import { Activity, AudioWaveform, ChartSpline, ChevronLeft, ChevronRight, Layers, Play, ReceiptText } from 'lucide-react';
import { DESTINATIONS } from './commands';
import type { Destination } from './commands';

const icons = {
  market: ChartSpline,
  microstructure: AudioWaveform,
  capture: Play,
  simulation: ReceiptText,
  research: Layers,
  system: Activity,
} as const;

const taskGroups = [
  { label: 'Analysis', destinations: DESTINATIONS.filter(item => item.id === 'market' || item.id === 'microstructure') },
  { label: 'Workflows', destinations: DESTINATIONS.filter(item => item.id !== 'market' && item.id !== 'microstructure') },
];

export function TaskRail({ destination, navigate }: {
  destination: Destination;
  navigate: (destination: Destination) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const ToggleIcon = expanded ? ChevronLeft : ChevronRight;
  return <nav className="task-rail" aria-label="Task navigation" data-expanded={expanded}>
    <div className="task-rail-destinations">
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
      aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
      <ToggleIcon size={15} aria-hidden="true" />
      <span>{expanded ? 'Collapse' : 'Expand'}</span>
    </button>
  </nav>;
}
