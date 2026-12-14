import type { StudyFlowPoint } from './study-model';

function decimal(text: string): { value: bigint; places: number } {
  const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(text);
  if (!match) throw new Error('Invalid historical decimal');
  const places = (match[3]?.length ?? 0) - Number(match[4] ?? 0);
  if (!Number.isSafeInteger(places) || Math.abs(places) > 1000) throw new Error('Historical decimal outside display bounds');
  return { value: BigInt(`${match[1] === '-' ? '-' : ''}${match[2]}${match[3] ?? ''}`), places };
}

/** Add decimal economic values without passing through floating point. */
export function addExact(left: string, right: string): string {
  const a = decimal(left), b = decimal(right);
  const places = Math.max(0, a.places, b.places);
  const sum = a.value * 10n ** BigInt(places - a.places) + b.value * 10n ** BigInt(places - b.places);
  const negative = sum < 0n ? '-' : '';
  const digits = (sum < 0n ? -sum : sum).toString().padStart(places + 1, '0');
  if (!places) return negative + digits;
  const fraction = digits.slice(-places).replace(/0+$/, '');
  return `${negative}${digits.slice(0, -places)}${fraction ? `.${fraction}` : ''}`;
}

/** Aggregate only observed crossed seconds; a 5s bin is emitted iff it contains a fill.
 * The last observed cumulative value is retained, including a partial playhead bin. */
export function groupFlow(flow: readonly StudyFlowPoint[], seconds: 1 | 5): readonly StudyFlowPoint[] {
  if (seconds === 1) return flow;
  const grouped: StudyFlowPoint[] = [];
  const span = seconds * 1000;
  for (const point of flow) {
    const timeMs = Math.floor(point.timeMs / span) * span;
    const previous = grouped.at(-1);
    if (previous?.timeMs === timeMs) {
      grouped[grouped.length - 1] = { timeMs, buy: addExact(previous.buy, point.buy), sell: addExact(previous.sell, point.sell),
        delta: addExact(previous.delta, point.delta), cumulative: point.cumulative };
    } else grouped.push({ ...point, timeMs });
  }
  return grouped;
}
