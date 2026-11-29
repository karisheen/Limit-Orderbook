export interface FootprintAxisLabel {
  id: string;
  /** The observed coordinate never changes when a display label is displaced. */
  observationY: number;
  width: number;
  height: number;
  priority: number;
  /** Scale ticks stay at their true coordinate; only semantic badges may move. */
  movable: boolean;
}

export interface FootprintAxisPlacement {
  label: FootprintAxisLabel;
  labelY: number | null;
  overflow: 'width' | 'space' | 'outside' | null;
}

/** CSS-pixel geometry: theme and backing-store DPR do not affect placement. */
export function layoutFootprintAxis(
  labels: readonly FootprintAxisLabel[],
  top: number,
  bottom: number,
  width: number,
  gap = 3,
): FootprintAxisPlacement[] {
  const occupied: { top: number; bottom: number }[] = [];
  const result: FootprintAxisPlacement[] = [];
  const ordered = [...labels].sort((a, b) => a.priority - b.priority || a.observationY - b.observationY || a.id.localeCompare(b.id));
  for (const label of ordered) {
    const { observationY, height } = label;
    const half = height / 2;
    const low = top + half;
    const high = bottom - half;
    let overflow: FootprintAxisPlacement['overflow'] = null;
    let labelY: number | null = null;
    if (!Number.isFinite(observationY) || observationY < top || observationY > bottom) overflow = 'outside';
    else if (label.width > width) overflow = 'width';
    else {
      const candidates = label.movable
        ? [Math.max(low, Math.min(high, observationY)), ...occupied.flatMap(box => [box.top - gap - half, box.bottom + gap + half])]
        : [observationY];
      candidates.sort((a, b) => Math.abs(a - observationY) - Math.abs(b - observationY) || a - b);
      for (const y of candidates) {
        if (y < low || y > high || occupied.some(box => y + half + gap > box.top && y - half - gap < box.bottom)) continue;
        labelY = y;
        occupied.push({ top: y - half, bottom: y + half });
        break;
      }
      if (labelY === null) overflow = 'space';
    }
    result.push({ label, labelY, overflow });
  }
  return result;
}
