// Presentation only. Never feed a formatted/truncated value back into an order input.
export function exact(value: string | null | undefined): string {
  return value == null ? '—' : value;
}

export function compact(value: string | null | undefined, maxLength = 22): string {
  if (value == null) return '—';
  if (value.length <= maxLength) return value;
  return `${value.slice(0, maxLength - 1)}…`;
}

export type DisplayPrecision = 'exact' | '2' | '4' | '8';
export interface AnalyticalPrecision { price: DisplayPrecision; quantity: DisplayPrecision }

/**
 * Presentation only: round decimal strings half away from zero, never native
 * quantities, chart coordinates, tick sizes, identities or request parameters.
 * Bounds limit both parsing and power-of-ten work; unsupported values stay native.
 */
export function formatDisplayDecimal(value: string | null | undefined, precision: DisplayPrecision): string {
  if (value == null) return '—';
  if (precision === 'exact') return value;
  const unsupported = () => `${value} (native; precision unavailable)`;
  if (!['2', '4', '8'].includes(precision) || value.length > 2048) return unsupported();
  const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(value);
  if (!match || (match[4]?.length ?? 0) > 5) return unsupported();
  const exponent = Number(match[4] ?? 0);
  const places = (match[3]?.length ?? 0) - exponent;
  if (Math.abs(exponent) > 1000 || Math.abs(places) > 2048) return unsupported();
  const digits = Number(precision);
  const magnitude = BigInt(`${match[2]}${match[3] ?? ''}`);
  const negative = match[1] === '-';
  const shift = digits - places;
  let rounded: bigint;
  let approximate = false;
  if (shift >= 0) rounded = magnitude * 10n ** BigInt(shift);
  else {
    const divisor = 10n ** BigInt(-shift);
    const remainder = magnitude % divisor;
    rounded = magnitude / divisor + (remainder * 2n >= divisor ? 1n : 0n);
    approximate = remainder !== 0n;
  }
  // A small observed nonzero must not look like an observed zero.
  if (rounded === 0n && magnitude !== 0n) {
    const quantum = `0.${'0'.repeat(digits - 1)}1`;
    return negative ? `≈ >-${quantum}` : `≈ <${quantum}`;
  }
  const text = rounded.toString().padStart(digits + 1, '0');
  return `${approximate ? '≈ ' : ''}${negative ? '-' : ''}${text.slice(0, -digits)}.${text.slice(-digits)}`;
}

export function label(value: string): string { return value.replaceAll('_', ' '); }

/** Display-only venue names; keep native IDs in selections, keys and diagnostics. */
export function venueLabel(venue: string): string {
  switch (venue) {
    case 'binance':
    case 'binance-global': return 'Binance';
    case 'binance-us': return 'Binance.US';
    case 'bybit': return 'Bybit';
    case 'okx': return 'OKX';
    case 'bitget': return 'Bitget';
    case 'hyperliquid': return 'Hyperliquid';
    case 'deribit': return 'Deribit';
    case 'coinbase': return 'Coinbase';
    case 'kraken': return 'Kraken';
    case 'gemini': return 'Gemini';
    case 'all-perps': return 'All perps';
    case 'all-spot': return 'All spot';
    default: return venue;
  }
}

export function timestamp(ns: string | null | undefined): string {
  if (!ns || !/^\d+$/.test(ns)) return '—';
  // BigInt division precedes Number conversion; only the bounded Date display is numeric.
  const millis = BigInt(ns) / 1_000_000n;
  if (millis > 8_640_000_000_000_000n) return ns;
  return new Date(Number(millis)).toISOString().slice(11, 23);
}

export function milliseconds(value: number | null | undefined): string {
  return value == null ? '—' : `${value.toFixed(1)} ms`;
}
