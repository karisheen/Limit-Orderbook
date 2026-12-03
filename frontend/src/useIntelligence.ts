import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { IntelligenceReadClient, normalizeIntelligenceQuery } from './intelligence-client';
import type { IntelligenceQuery, IntelligenceState } from './intelligence-client';

const hiddenState: IntelligenceState = { view: null, error: null, loading: false };
const loadingState: IntelligenceState = { view: null, error: null, loading: true };

/** Abort synchronously on hide, before React schedules another render. */
export function subscribeIntelligenceVisibility(
  client: IntelligenceReadClient,
  target: Pick<Document, 'visibilityState' | 'addEventListener' | 'removeEventListener'>,
  listener: () => void,
): () => void {
  const update = () => {
    if (target.visibilityState !== 'visible') client.disconnect();
    listener();
  };
  target.addEventListener('visibilitychange', update);
  return () => target.removeEventListener('visibilitychange', update);
}
const visible = () => typeof document !== 'undefined' && document.visibilityState === 'visible';
const serverVisible = () => false;

export function useIntelligence(active: boolean, fence: string, query: IntelligenceQuery): IntelligenceState {
  const [client] = useState(() => new IntelligenceReadClient());
  const subscribeVisibility = useCallback((listener: () => void) =>
    subscribeIntelligenceVisibility(client, document, listener), [client]);
  const isVisible = useSyncExternalStore(subscribeVisibility, visible, serverVisible);
  const snapshot = useSyncExternalStore(client.subscribe, client.getSnapshot, client.getSnapshot);
  let serialized = '';
  let invalid: string | null = null;
  try { serialized = JSON.stringify(normalizeIntelligenceQuery(query)); }
  catch (error) { invalid = error instanceof Error ? error.message : 'Invalid intelligence query'; }
  const normalized = useMemo(() => serialized ? JSON.parse(serialized) as IntelligenceQuery : null, [serialized]);
  const enabled = active && isVisible && !!fence;
  useEffect(() => {
    if (normalized) void client.configure(enabled, fence, normalized);
    else client.disconnect();
    return client.disconnect;
  }, [client, enabled, fence, normalized]);
  if (!enabled) return hiddenState;
  if (invalid) return { view: null, loading: false, error: invalid };
  // Effects run after render: never display the preceding page/source/cut in that gap.
  if (snapshot.key !== JSON.stringify([fence, normalized])) return loadingState;
  return { view: snapshot.view, error: snapshot.error, loading: snapshot.loading };
}
