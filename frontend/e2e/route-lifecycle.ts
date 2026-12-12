import { test, type Page, type TestInfo } from '@playwright/test';

type RouteArgs = Parameters<Page['route']>;
interface RouteScope {
  registrations: [RouteArgs[0], RouteArgs[1]][];
  pending: Set<Promise<void>>;
  releases: (() => void)[];
  draining?: Promise<void>;
}
const owners = new WeakMap<TestInfo, Map<Page, RouteScope>>();

function scopeFor(page: Page): RouteScope {
  const info = test.info();
  let pages = owners.get(info);
  if (!pages) owners.set(info, pages = new Map());
  let scope = pages.get(page);
  if (!scope) pages.set(page, scope = { registrations: [], pending: new Set(), releases: [] });
  return scope;
}

/** A test may time out before its body reaches finally. Release only deliberate
 * holds during teardown, never signals that a request arrived or finished. */
export function routeGate(page: Page) {
  const gate = Promise.withResolvers<void>();
  scopeFor(page).releases.push(gate.resolve);
  return gate;
}

export async function trackedRoute(page: Page, ...[match, handler, options]: RouteArgs) {
  const scope = scopeFor(page);
  const tracked: RouteArgs[1] = async (route, request) => {
    if (scope.draining) return route.fallback();
    const done = Promise.withResolvers<void>();
    scope.pending.add(done.promise);
    try { await handler(route, request); }
    finally { scope.pending.delete(done.promise); done.resolve(); }
  };
  scope.registrations.push([match, tracked]);
  await page.route(match, tracked, options);
}

async function joinAll(work: Promise<void>[]) {
  if (work.length < 2) return work[0];
  const failures = (await Promise.allSettled(work)).flatMap(r => r.status === 'rejected' ? [r.reason] : []);
  if (failures.length === 1) throw failures[0];
  if (failures.length) throw new AggregateError(failures, 'Failed to retire Playwright routes');
}

/** Detach only owned routes. Playwright removes one-shot handlers before invoking
 * them; neither their registrations nor previously unrouted ones can be used to wait. */
export async function drainRoutes(page?: Page) {
  const pages = owners.get(test.info());
  if (!pages) return;
  const drains: Promise<void>[] = [];
  for (const [owner, scope] of pages) {
    if (page && page !== owner) continue;
    scope.draining ??= (async () => {
      for (const release of scope.releases) release();
      // Removing the last interception pattern can forward a still-paused request.
      // Let each admitted callback finish its original reply before detaching.
      await Promise.all(scope.pending);
      try { await joinAll(scope.registrations.map(([match, handler]) => owner.unroute(match, handler))); }
      finally { pages.delete(owner); }
    })();
    drains.push(scope.draining);
  }
  await joinAll(drains);
}
