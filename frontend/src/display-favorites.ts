import { useSyncExternalStore } from 'react';
import type { Instrument } from './api';
import { selectableInstrument } from './instrument-metadata';

export const displaySavedWatchesKey = 'limit-orderbook.display-saved-watches.v1';
export const displayFavoriteLimit = 256;
const watchLimit = 48;
const idLengthLimit = 512;
const encodedLengthLimit = 200_000;

export interface SavedDisplayWatches {
  readonly version: 1;
  readonly favorites: readonly string[];
  readonly monitored: readonly string[];
}
interface FavoritesSnapshot {
  readonly ids: readonly string[];
  readonly saved: SavedDisplayWatches | null;
  readonly error: string | null;
}
type StorageAccess = () => Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

function validId(id: unknown): id is string {
  if (typeof id !== 'string' || id.length === 0 || id.length > idLengthLimit || id.trim() !== id) return false;
  for (let index = 0; index < id.length; index++) {
    const code = id.charCodeAt(index);
    if (code < 32 || code === 127) return false;
  }
  return true;
}
function validIds(ids: unknown, limit: number): ids is string[] {
  if (!Array.isArray(ids) || ids.length > limit) return false;
  for (const id of ids) if (!validId(id)) return false;
  return new Set(ids).size === ids.length;
}

/** Reject the whole record: repairing identities could silently change a requested list. */
export function parseSavedDisplayWatches(raw: string): SavedDisplayWatches | null {
  if (raw.length > encodedLengthLimit) return null;
  let value: unknown;
  try { value = JSON.parse(raw); } catch { return null; }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  if (Object.keys(record).length !== 3 || record.version !== 1 ||
      !validIds(record.favorites, displayFavoriteLimit) || !validIds(record.monitored, watchLimit)) return null;
  return Object.freeze({ version: 1, favorites: Object.freeze(record.favorites), monitored: Object.freeze(record.monitored) });
}

/** The current source's catalog is authoritative; a ticker or another source is never a substitute. */
export function savedWatchRestoreReason(ids: readonly string[], instruments: readonly Instrument[]): string | null {
  if (!validIds(ids, watchLimit)) return 'Saved monitored IDs are invalid. No markets were requested.';
  const byId = new Map(instruments.map(item => [item.instrument_id, item]));
  const unavailable = ids.filter(id => {
    const item = byId.get(id);
    return !item || item.status !== 'active' || item.metadata_status !== 'verified' || !item.metadata_version || !selectableInstrument(item);
  });
  return unavailable.length ? `Missing, unavailable, unverified, or from another source: ${unavailable.join(', ')}. No markets were requested.` : null;
}

/** Document-local stars. Only save/forget may write the dedicated storage key. */
export function createDisplayFavoritesStore(storage: StorageAccess) {
  let snapshot: FavoritesSnapshot = { ids: [], saved: null, error: null };
  let loaded = false;
  const listeners = new Set<() => void>();
  const publish = (next: FavoritesSnapshot) => {
    snapshot = next;
    for (const listener of listeners) listener();
  };
  const getSnapshot = (): FavoritesSnapshot => {
    if (!loaded) {
      loaded = true;
      try {
        const raw = storage().getItem(displaySavedWatchesKey);
        if (raw !== null) {
          const saved = parseSavedDisplayWatches(raw);
          snapshot = saved ? { ids: saved.favorites, saved, error: null }
            : { ...snapshot, error: 'Saved list is invalid or too large. Save a new list or forget it; nothing was restored.' };
        }
      } catch {
        snapshot = { ...snapshot, error: 'Saved list storage is unavailable. Stars remain in this tab only.' };
      }
    }
    return snapshot;
  };
  return {
    getSnapshot,
    subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener); }; },
    toggle(id: string): void {
      const current = getSnapshot();
      if (!validId(id)) { publish({ ...current, error: 'This exact market ID cannot be saved.' }); return; }
      const present = current.ids.includes(id);
      if (!present && current.ids.length >= displayFavoriteLimit) {
        publish({ ...current, error: `Keep at most ${displayFavoriteLimit} favorites. Remove a star first.` }); return;
      }
      publish({ ...current, ids: Object.freeze(present ? current.ids.filter(value => value !== id) : [...current.ids, id]), error: null });
    },
    save(monitored: readonly string[]): boolean {
      const current = getSnapshot();
      if (!validIds(monitored, watchLimit)) {
        publish({ ...current, error: 'The monitored list is invalid or exceeds 48 markets. Nothing was saved.' }); return false;
      }
      const saved: SavedDisplayWatches = Object.freeze({ version: 1, favorites: current.ids, monitored: Object.freeze([...monitored]) });
      const encoded = JSON.stringify(saved);
      if (encoded.length > encodedLengthLimit) {
        publish({ ...current, error: 'The saved list is too large. Nothing was saved.' }); return false;
      }
      try { storage().setItem(displaySavedWatchesKey, encoded); }
      catch { publish({ ...current, error: 'Could not save the list. Browser storage may be unavailable or full.' }); return false; }
      publish({ ...current, saved, error: null });
      return true;
    },
    forget(): boolean {
      const current = getSnapshot();
      try { storage().removeItem(displaySavedWatchesKey); }
      catch { publish({ ...current, error: 'Could not forget the saved list. Browser storage is unavailable.' }); return false; }
      publish({ ...current, saved: null, error: null });
      return true;
    },
  };
}

const favorites = createDisplayFavoritesStore(() => localStorage);
const serverSnapshot: FavoritesSnapshot = { ids: [], saved: null, error: null };
const getServerSnapshot = () => serverSnapshot;

export function useDisplayFavorites(): {
  ids: readonly string[];
  toggle: (id: string) => void;
  saved: SavedDisplayWatches | null;
  error: string | null;
  save: (ids: readonly string[]) => boolean;
  forget: () => boolean;
} {
  const snapshot = useSyncExternalStore(favorites.subscribe, favorites.getSnapshot, getServerSnapshot);
  return { ...snapshot, toggle: favorites.toggle, save: favorites.save, forget: favorites.forget };
}
