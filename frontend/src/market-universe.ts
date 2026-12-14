import type { Instrument } from './api';
import { venueLabel } from './format';
import { selectableInstrument } from './instrument-metadata';
import { searchPickerGroups } from './picker-search';
import { compareDecimal } from './quote-model';

export interface UniverseRow {
  id: string;
  item: Instrument;
  cohort: string;
  /** A browsing label only, never an assertion of economic equivalence. */
  group: string;
  label: string;
  searchFields: readonly string[];
  symbolFields: readonly string[];
  fragmentFields: readonly string[];
  groupCohort: string;
}

// Keep the picker's separator semantics, but normalize catalog fields only once.
const normalize = (value: string) => value.toLowerCase().replace(/[\s/_:.-]+/g, '');
const textOrder = (a: string, b: string) => a < b ? -1 : a > b ? 1 : 0;

/** Build on catalog changes, not quote frames or age ticks. Keeps native objects intact. */
export function buildUniverse(instruments: readonly Instrument[]): UniverseRow[] {
  const rows = instruments.map((item): UniverseRow => {
    const cohort = JSON.stringify([item.base.asset_id, item.quote.asset_id, item.market_type, item.settlement?.asset_id ?? '',
      item.inverse ?? false, item.contract_multiplier ?? '', item.contract_value_currency ?? '', item.quantity_unit]);
    const fragments = [item.native_symbol, item.base.ticker, item.quote.ticker, item.settlement?.ticker ?? ''];
    const symbols = [...fragments, item.base.asset_id, item.quote.asset_id, item.settlement?.asset_id ?? ''];
    // IDs match as a whole; venue and product words match as words, never as
    // ticker prefixes (e.g. HYPE must not match Hyperliquid).
    const searchFields = new Set([normalize(item.instrument_id)]);
    for (const field of [item.venue, venueLabel(item.venue), item.api_family, item.market_type]) {
      searchFields.add(normalize(field));
      for (const word of field.toLowerCase().split(/[\s/_:.-]+/)) if (word) searchFields.add(word);
    }
    return {
      id: item.instrument_id, item, cohort, group: item.base.ticker, label: item.native_symbol,
      symbolFields: [...new Set(symbols.filter(Boolean).map(normalize))],
      fragmentFields: [...new Set(fragments.filter(Boolean).map(normalize))],
      searchFields: [...searchFields],
      groupCohort: JSON.stringify([item.base.ticker, cohort]),
    };
  });
  // Reuse the picker grouping convention, without its per-query normalization.
  const groups = searchPickerGroups(rows, '');
  groups.sort((a, b) => textOrder(a.label, b.label));
  for (const group of groups) group.options.sort((a, b) => textOrder(a.cohort, b.cohort) || textOrder(a.id, b.id));
  return groups.flatMap(group => group.options);
}

type UniverseFilters = {
  venue: string;
  quote: string;
  market: string;
  settlement: string;
  availability: '' | 'available' | 'unavailable';
  members: ReadonlySet<string> | null;
  blocked: ReadonlySet<string>;
};
type UniverseSort = { field: string; descending: boolean; values: ReadonlyMap<string, string> };

/** Search metadata only. Values are the caller's explicit measured-sort snapshot. */
export function searchUniverse(rows: readonly UniverseRow[], query: string, filters: UniverseFilters, sort: UniverseSort): UniverseRow[] {
  const exact = query.trim();
  const compact = normalize(exact);
  const terms = exact.toLowerCase().split(/[\s/_:.-]+/).filter(Boolean);
  const marketSort = !sort.field || sort.field === 'market';
  if (!compact && !filters.venue && !filters.quote && !filters.market && !filters.settlement &&
    !filters.availability && filters.members === null && marketSort && !sort.descending) return rows.slice();

  const results: UniverseRow[] = [];
  const ranks = new Map<UniverseRow, number>();
  const groups = new Map<string, number>();
  const cohorts = new Map<string, number>();
  for (const row of rows) {
    const item = row.item;
    if (filters.venue && item.venue !== filters.venue || filters.quote && item.quote.asset_id !== filters.quote ||
      filters.market && item.market_type !== filters.market || filters.settlement && item.settlement?.asset_id !== filters.settlement ||
      filters.members !== null && !filters.members.has(row.id)) continue;
    if (filters.availability) {
      const available = selectableInstrument(item) && !filters.blocked.has(item.venue);
      if (available !== (filters.availability === 'available')) continue;
    }
    let rank = 0;
    if (compact) {
      if (row.id === exact) rank = 0;
      else if (row.symbolFields.includes(compact)) rank = 1;
      else if (row.fragmentFields.some(field => field.startsWith(compact))) rank = 2;
      else if (row.fragmentFields.some(field => field.includes(compact)) || row.searchFields.includes(compact) ||
        terms.every(term => row.fragmentFields.some(field => field.includes(term)) || row.searchFields.includes(term))) rank = 3;
      else continue;
    }
    results.push(row);
    ranks.set(row, rank);
    groups.set(row.group, Math.min(groups.get(row.group) ?? rank, rank));
    cohorts.set(row.groupCohort, Math.min(cohorts.get(row.groupCohort) ?? rank, rank));
  }
  const direction = sort.descending ? -1 : 1;
  results.sort((a, b) => {
    // Relevance chooses the first browse group and cohort; neither is split apart.
    if (a.group !== b.group) return groups.get(a.group)! - groups.get(b.group)! ||
      textOrder(a.group, b.group) * (marketSort ? direction : 1);
    if (a.cohort !== b.cohort) return cohorts.get(a.groupCohort)! - cohorts.get(b.groupCohort)! ||
      textOrder(a.cohort, b.cohort) * (marketSort ? direction : 1);
    const relevance = ranks.get(a)! - ranks.get(b)!;
    if (relevance) return relevance;
    if (!marketSort) {
      const left = sort.values.get(a.id), right = sort.values.get(b.id);
      // Missing observations stay last in either direction, never become zero.
      if (left === undefined || right === undefined) {
        if (left !== right) return left === undefined ? 1 : -1;
      } else {
        const measured = compareDecimal(left, right);
        if (measured) return measured * direction;
      }
    }
    return textOrder(a.id, b.id) * (marketSort ? direction : 1);
  });
  return results;
}
