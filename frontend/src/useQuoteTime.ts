import { useSyncExternalStore } from 'react';

const observers = new Set<() => void>();
let revision = 0;
let timer: number | null = null;

function publish(): void {
  revision++;
  for (const observer of observers) observer();
}

function stop(): void {
  if (timer === null) return;
  window.clearInterval(timer);
  timer = null;
}

function resume(): void {
  if (document.hidden) {
    stop();
    return;
  }
  // External-store notifications are synchronous: returning to a document must
  // age retained values before painting them, rather than wait for an effect.
  publish();
  if (timer === null) timer = window.setInterval(publish, 250);
}

function subscribe(observer: () => void): () => void {
  observers.add(observer);
  if (observers.size === 1) {
    document.addEventListener('visibilitychange', resume);
    window.addEventListener('pageshow', resume);
    window.addEventListener('focus', resume);
    resume();
  }
  return () => {
    observers.delete(observer);
    if (observers.size !== 0) return;
    stop();
    document.removeEventListener('visibilitychange', resume);
    window.removeEventListener('pageshow', resume);
    window.removeEventListener('focus', resume);
  };
}

const snapshot = () => revision;
const idle = () => () => {};

/** One visible-document timer, regardless of the number of quote consumers. */
export function useQuoteTime(active: boolean): number {
  useSyncExternalStore(active ? subscribe : idle, snapshot, snapshot);
  // Never return the previous tick's timestamp on a new frame, a newly active
  // consumer, or a render caused by a hidden document's selection changing.
  return performance.now();
}
