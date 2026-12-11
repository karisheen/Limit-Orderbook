export interface SearchablePickerOption {
  label: string;
  sub?: string;
  keywords?: string;
  group?: string;
}

type PickerGroup<T> = { label: string; options: T[]; start: number };

const normalize = (value: string) => value.toLowerCase().replace(/[\s/_:.-]+/g, '');

/** Match native symbols without changing their displayed or selected identity. */
export function searchPickerGroups<T extends SearchablePickerOption>(options: readonly T[], query: string): PickerGroup<T>[] {
  const compact = normalize(query);
  const groups = new Map<string, PickerGroup<T>>();
  const append = (option: T) => {
    const label = option.group ?? '';
    let group = groups.get(label);
    if (!group) { group = { label, options: [], start: 0 }; groups.set(label, group); }
    group.options.push(option);
  };
  if (!compact) {
    // The ordinary closed-to-open path needs neither field normalization nor ranking.
    for (const option of options) append(option);
  } else {
    const terms = query.toLowerCase().split(/\s+/).map(normalize).filter(Boolean);
    const ranks: [T[], T[], T[]] = [[], [], []];
    for (const option of options) {
      const label = normalize(option.label);
      const fields = [label, normalize(option.sub ?? ''), normalize(option.keywords ?? ''), normalize(option.group ?? '')];
      if (!fields.some(field => field.includes(compact)) && !terms.every(term => fields.some(field => field.includes(term)))) continue;
      ranks[label === compact ? 0 : label.startsWith(compact) ? 1 : 2].push(option);
    }
    // Three stable rank buckets preserve the legacy ordering without a sort.
    for (const rank of ranks) for (const option of rank) append(option);
  }
  let start = 0;
  for (const group of groups.values()) { group.start = start; start += group.options.length; }
  return [...groups.values()];
}

export const PICKER_WINDOW_SIZE = 60;

/** Scan only as far as the next selectable result, without allocating enabled indexes. */
export function nextPickerIndex(
  options: readonly { disabled?: boolean }[],
  active: number,
  key: 'ArrowDown' | 'ArrowUp' | 'Home' | 'End',
  start = 0,
  end = options.length,
): number {
  const length = end - start;
  if (length <= 0) return -1;
  const forward = key === 'Home' || key === 'ArrowDown';
  const step = forward ? 1 : -1;
  let index = key === 'Home' ? start : key === 'End' ? end - 1
    : active < start || active >= end ? (forward ? start : end - 1) : active + step;
  for (let visited = 0; visited < length; visited++, index += step) {
    if (index >= end) index = start;
    if (index < start) index = end - 1;
    if (!options[index]!.disabled) return index;
  }
  return -1;
}

/** Construct only while open; a new search starts at its first selectable result. */
export function createPickerModel<T extends SearchablePickerOption & { value: string; disabled?: boolean }>(
  options: readonly T[], query: string, selected: string,
) {
  const groups = searchPickerGroups(options, query);
  const results = groups.flatMap(group => group.options);
  const selectedIndex = normalize(query) ? -1 : results.findIndex(option => option.value === selected && !option.disabled);
  const active = selectedIndex >= 0 ? selectedIndex : nextPickerIndex(results, -1, 'Home');
  return { groups, options: results, active };
}

/** Keep absolute indexes so the mounted window and keyboard model share identities. */
export function pickerResultWindow<T>(groups: readonly PickerGroup<T>[], page: number) {
  const last = groups.at(-1);
  const total = last ? last.start + last.options.length : 0;
  const pages = Math.ceil(total / PICKER_WINDOW_SIZE);
  const currentPage = Math.max(0, Math.min(page, pages - 1));
  const start = currentPage * PICKER_WINDOW_SIZE;
  const end = Math.min(total, start + PICKER_WINDOW_SIZE);
  const visible: PickerGroup<T>[] = [];
  for (const group of groups) {
    const groupEnd = group.start + group.options.length;
    if (groupEnd <= start) continue;
    if (group.start >= end) break;
    const from = Math.max(start, group.start);
    const to = Math.min(end, groupEnd);
    visible.push(from === group.start && to === groupEnd ? group : {
      label: group.label, start: from, options: group.options.slice(from - group.start, to - group.start),
    });
  }
  return { groups: visible, start, end, total, page: currentPage, pages };
}
