import { GRID_PRESETS } from '../grid/layout';

export type Destination = 'market' | 'microstructure' | 'capture' | 'simulation' | 'research' | 'system';
export const DESTINATIONS: readonly { id: Destination; label: string; short: string; description: string }[] = [
  { id: 'market', label: 'Market', short: 'Market', description: 'Your chart and market workspace' },
  { id: 'microstructure', label: 'Microstructure', short: 'Micro', description: 'Market workspace with native core analytics' },
  { id: 'capture', label: 'Capture & Replay', short: 'Capture', description: 'Recordings and replay source controls' },
  { id: 'simulation', label: 'Simulation', short: 'Sim', description: 'Paper trading, costs, proposed risk and journal' },
  { id: 'research', label: 'Research', short: 'Research', description: 'Read-only research reports, alerts and context' },
  { id: 'system', label: 'System', short: 'System', description: 'Connection health, diagnostics and source details' },
];
export type ChartView = 'footprint' | 'price' | 'orderflow' | 'book';
export type PresentationView = ChartView | 'resting' | 'executed' | 'native-footprint';
export type ControlRequest = { control: 'instrument' | 'presets' | 'layouts' | 'display' | 'recordings' | 'transport' | 'docket' | 'source' };
export type ShellCommand =
  | { kind: 'destination'; destination: Destination }
  | { kind: 'view'; view: PresentationView }
  | ({ kind: 'control' } & ControlRequest);

type DirectoryAction = ShellCommand | { kind: 'help' };
export interface DirectoryEntry {
  id: string;
  label: string;
  category: 'Destination' | 'Chart view' | 'Grid preset' | 'Control' | 'Help';
  description: string;
  aliases: readonly string[];
  action: DirectoryAction;
}
const DESTINATION_ALIASES: Record<Destination, readonly string[]> = {
  market: ['workspace', 'markets', 'trading screen'],
  microstructure: ['micro', 'analytics', 'core analytics', 'metrics', 'profile', 'evidence'],
  capture: ['recordings', 'recording', 'replay', 'captures'],
  simulation: ['paper', 'paper trading', 'costs', 'risk', 'journal'],
  research: ['reports', 'offline', 'trials', 'alerts', 'context'],
  system: ['diagnostics', 'health', 'connection', 'source details', 'telemetry'],
};

// The directory only navigates. Operational controls and their confirmation remain with their owners.
const DIRECTORY: readonly DirectoryEntry[] = [
  ...DESTINATIONS.map(({ id, label, description }): DirectoryEntry => ({
    id: `destination-${id}`, label, category: 'Destination', description,
    aliases: DESTINATION_ALIASES[id], action: { kind: 'destination', destination: id },
  })),
  { id: 'view-footprint', label: 'Footprint', category: 'Chart view', description: 'Show the existing footprint view', aliases: ['bid ask', 'delta', 'volume footprint'], action: { kind: 'view', view: 'footprint' } },
  { id: 'view-price', label: 'Price action', category: 'Chart view', description: 'Show the existing price view', aliases: ['candles', 'candlestick', 'price chart'], action: { kind: 'view', view: 'price' } },
  { id: 'view-orderflow', label: 'Liquidity & flow', category: 'Chart view', description: 'Show the existing native liquidity and flow view', aliases: ['orderflow', 'order flow', 'heatmap', 'cvd', 'ofi'], action: { kind: 'view', view: 'orderflow' } },
  { id: 'view-book', label: 'Native book & tape', category: 'Chart view', description: 'Show the existing exact book and tape view', aliases: ['dom', 'depth', 'order book', 'time sales', 'prints'], action: { kind: 'view', view: 'book' } },
  { id: 'view-resting', label: 'Resting', category: 'Chart view', description: 'Inspect historical native resting depth', aliases: ['historical depth', 'resting flow', 'resting studies', 'resting overlay'], action: { kind: 'view', view: 'resting' } },
  { id: 'view-executed', label: 'Executed', category: 'Chart view', description: 'Inspect admitted native executed flow', aliases: ['executed flow', 'executed studies', 'trade evidence', 'executed inspection'], action: { kind: 'view', view: 'executed' } },
  { id: 'view-native-footprint', label: 'Native footprint', category: 'Chart view', description: 'Inspect native footprint aggregates', aliases: ['native aggregates', 'native flow', 'native studies', 'native inspection'], action: { kind: 'view', view: 'native-footprint' } },
  { id: 'control-presets', label: 'Layout presets', category: 'Control', description: 'Open the selector; choose a preset there to apply it', aliases: ['grid', 'workspace presets', 'edit layout', 'panels'], action: { kind: 'control', control: 'presets' } },
  ...Object.entries(GRID_PRESETS).map(([id, preset]): DirectoryEntry => ({
    id: `preset-${id}`, label: `${preset.label} preset`, category: 'Grid preset',
    description: 'Open Layout preset; no preset is applied by this result',
    aliases: [id, 'grid', 'layout', preset.label], action: { kind: 'control', control: 'presets' },
  })),
  { id: 'control-layouts', label: 'Saved layouts', category: 'Control', description: 'Open named layout controls; choose an explicit operation there', aliases: ['named layouts', 'save layout', 'load layout', 'rename layout', 'delete layout'], action: { kind: 'control', control: 'layouts' } },
  { id: 'control-instrument', label: 'Instrument search', category: 'Control', description: 'Open the watchlist; select an exact instrument there', aliases: ['watchlist', 'symbol', 'ticker', 'venue', 'market search'], action: { kind: 'control', control: 'instrument' } },
  { id: 'control-display', label: 'Display settings', category: 'Control', description: 'Open display controls for Theme and Chart layers', aliases: ['theme', 'appearance', 'chart layers', 'colors', 'colours'], action: { kind: 'control', control: 'display' } },
  { id: 'control-recordings', label: 'Recording library', category: 'Control', description: 'Open the library search; inspect or load a recording explicitly there', aliases: ['library', 'recording catalog'], action: { kind: 'control', control: 'recordings' } },
  { id: 'control-transport', label: 'Delivery transport', category: 'Control', description: 'Reveal the shared transport; delivery changes require its explicit controls', aliases: ['delivery controls', 'seek controls'], action: { kind: 'control', control: 'transport' } },
  { id: 'control-docket', label: 'Event docket', category: 'Control', description: 'Open bounded event investigation; reading, staging a seek and opening a lens are separate actions', aliases: ['event window', 'docket'], action: { kind: 'control', control: 'docket' } },
  { id: 'control-source', label: 'Source selection', category: 'Control', description: 'Focus the source selector; choose a ready source explicitly there', aliases: ['data source'], action: { kind: 'control', control: 'source' } },
  { id: 'help', label: 'Keyboard shortcuts and help', category: 'Help', description: 'Read directory navigation and safe-control guidance', aliases: ['help', 'shortcuts', 'keyboard', 'keys'], action: { kind: 'help' } },
];

/** Match only catalog words; a query is never interpreted as a command or instrument identity. */
export function matchDirectory(query: string, chartAvailable: boolean): readonly DirectoryEntry[] {
  if (/[^\p{L}\p{N} &/+?-]/u.test(query)) return [];
  const normalized = query.trim().toLocaleLowerCase();
  const terms = normalized.split(/[\s&/+?-]+/u).filter(Boolean);
  if (normalized && !terms.length) return [];
  return DIRECTORY.filter(entry => {
    if (entry.action.kind === 'view' && !chartAvailable) return false;
    const words = [entry.label, entry.category, ...entry.aliases].join(' ').toLocaleLowerCase().split(/[\s&/+?-]+/u);
    return terms.every(term => words.some(word => word.startsWith(term)));
  });
}
