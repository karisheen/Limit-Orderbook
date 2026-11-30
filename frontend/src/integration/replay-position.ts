export interface ReplayScope { sessionId: string; generation: string; sourceId: string; instrumentId: string | null }
export interface ReplaySeekIntent extends ReplayScope { delivery: string }

export const replaySpeeds = ['0.25', '0.5', '1', '2', '4', '8'] as const;

/** The native seek form permits at most twenty decimal digits, including zero. */
export function deliveryInteger(value: string): bigint | null {
  return value.length > 0 && value.length <= 20 && !/[^0-9]/.test(value) ? BigInt(value) : null;
}

export function seekTargetError(total: string, delivery: string): string | null {
  const count = deliveryInteger(total);
  if (count === null) return 'Native delivery bounds unavailable.';
  const target = deliveryInteger(delivery);
  if (target === null) return `Enter 1–20 decimal digits, from 0 to ${total}.`;
  return target > count ? `Delivery must be from 0 to ${total}.` : null;
}

/** Local request history survives a generation transition, never an owner change. */
export function replayOwnerKey(scope: Omit<ReplayScope, 'generation'>): string {
  return JSON.stringify([scope.sessionId, scope.sourceId, scope.instrumentId]);
}

export function replayScopeKey(scope: ReplayScope): string {
  return JSON.stringify([scope.sessionId, scope.generation, scope.sourceId, scope.instrumentId]);
}

export function ownedSeekIntent(scope: string | null, intent: ReplaySeekIntent | null | undefined): string | null {
  return scope !== null && intent && replayScopeKey(intent) === scope && deliveryInteger(intent.delivery) !== null ? intent.delivery : null;
}

// The browser range uses bounded integer ticks, not floating-point delivery indices.
// Only the tick count is converted to Number; every delivery calculation stays BigInt.
const previewTicks = 10000n;
export function previewMaximum(total: string): number {
  const count = deliveryInteger(total);
  return count === null ? 0 : Number(count < previewTicks ? count : previewTicks);
}

export function previewDelivery(total: string, tick: string): string | null {
  const count = deliveryInteger(total);
  const position = deliveryInteger(tick);
  if (count === null || position === null) return null;
  const maximum = count < previewTicks ? count : previewTicks;
  if (position > maximum) return null;
  return maximum === 0n ? '0' : (count * position / maximum).toString();
}

export function previewPosition(total: string, delivery: string): number | null {
  const count = deliveryInteger(total);
  const target = deliveryInteger(delivery);
  if (count === null || target === null || target > count) return null;
  const maximum = count < previewTicks ? count : previewTicks;
  return count === 0n ? 0 : Number((target * maximum + count / 2n) / count);
}

/** Native range keys stage exact deliveries, including adjacent values above 2^53. */
export function previewKeyDelivery(total: string, delivery: string, key: string): string | null {
  const count = deliveryInteger(total);
  const target = deliveryInteger(delivery);
  if (count === null || target === null || target > count) return null;
  const page = count / 10n || 1n;
  let next: bigint;
  switch (key) {
    case 'Home': next = 0n; break;
    case 'End': next = count; break;
    case 'ArrowLeft': case 'ArrowDown': next = target - 1n; break;
    case 'ArrowRight': case 'ArrowUp': next = target + 1n; break;
    case 'PageDown': next = target - page; break;
    case 'PageUp': next = target + page; break;
    default: return null;
  }
  return (next < 0n ? 0n : next > count ? count : next).toString();
}
