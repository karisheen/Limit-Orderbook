import { expect } from '@playwright/test';
import { frameNow, primary, test } from './pr10-controlled';

test.use({ trace: 'off', screenshot: 'off', video: 'off' });

type LocalDiscovery = {
  enabled: boolean; reason: string | null;
  venues: { venue: string; kind: string; state: string; denial_status: number | null; [field: string]: unknown }[];
};

// Only discovery HTTP replies below are INJECTED CONTROLLED UI STATE. They are
// not discovery receipts, provider qualification or changes to backend policy.
// The rest of the app uses the real pr10-controlled production session/transport.
test('injected discovery-only 429 and failed local GET recover read-only without acquiring native channels', async ({ station, controlled }) => {
  const { page } = station;
  const endpoint = `${controlled.origin}/api/v1/discovery`;
  const local = await controlled.api.get('/api/v1/discovery');
  expect(local.ok()).toBe(true);
  const nativeStatus = await local.json() as LocalDiscovery;
  // This fixture owns an externally supplied directory: real discovery remains
  // disabled throughout. Only the isolated browser response enables its UI.
  expect(nativeStatus.enabled).toBe(false);
  const venue = nativeStatus.venues.find(row => row.venue === 'kraken');
  expect(venue).toBeDefined();
  expect(venue!.denial_status).toBeNull();
  expect(['blocked', 'loading']).not.toContain(venue!.state);
  const eligibleStatus: LocalDiscovery = { ...nativeStatus, enabled: true, reason: null };
  let state: 'eligible' | 'failed-read' | 'blocked' = 'eligible';
  let posts = 0;
  const unexpected: string[] = [];
  const replies: { method: string; status: number }[] = [];

  // No branch may fetch, continue or fall through. Even an unexpected query,
  // method or duplicate POST is terminated locally, never sent to a provider.
  await page.route(url => url.origin === controlled.origin && url.pathname === '/api/v1/discovery', async route => {
    const input = route.request();
    if (input.url() !== endpoint || !['GET', 'POST'].includes(input.method())) {
      unexpected.push(`${input.method()} discovery request outside the exact contract`);
      await route.abort('blockedbyclient');
      return;
    }
    if (input.method() === 'POST') {
      posts++;
      if (posts !== 1 || JSON.stringify(input.postDataJSON()) !== JSON.stringify({ venue: venue!.venue })) {
        unexpected.push('Unexpected or repeated discovery POST');
      }
      replies.push({ method: 'POST', status: 429 });
      await route.fulfill({ status: 429, contentType: 'application/json',
        body: JSON.stringify({ ...eligibleStatus, reason: 'synthetic_controlled_ui_rate_limit' }) });
      return;
    }
    if (state === 'failed-read') {
      replies.push({ method: 'GET', status: 503 });
      await route.fulfill({ status: 503, contentType: 'application/json',
        body: JSON.stringify({ detail: 'Injected controlled local-status read failure; no provider request' }) });
      return;
    }
    const payload = state === 'eligible' ? eligibleStatus : {
      ...eligibleStatus,
      venues: eligibleStatus.venues.map(row => row.venue === venue!.venue
        ? { ...row, kind: 'venue', state: 'blocked', denial_status: 403 } : row),
    };
    replies.push({ method: 'GET', status: 200 });
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(payload) });
  });

  const initialFrame = await frameNow(controlled, station.frame.session_id);
  expect(initialFrame.source.synthetic).toBe(true);
  expect(initialFrame.selection.instrument_id).toBe(primary);
  const statusReply = await controlled.api.get('/__pr10/status');
  expect(statusReply.ok()).toBe(true);
  const initial = await statusReply.json();
  expect(initial.physical_key_count).toBe(2);
  expect(initial.physical_keys.map((key: { instrument_id: string; channel: string }) => [key.instrument_id, key.channel]).sort())
    .toEqual([[primary, 'book'], [primary, 'trades']]);
  const mutations = [...station.mutations];
  const browse = page.getByRole('button', { name: 'Browse markets', exact: true });
  await browse.click();
  const directory = page.locator('#desk-markets-panel');
  const loaded = page.waitForResponse(reply => reply.url() === endpoint && reply.request().method() === 'GET');
  await directory.getByRole('button', { name: 'Discover all', exact: true }).click();
  expect((await loaded).status()).toBe(200);
  const discovery = directory.getByRole('region', { name: 'Official venue discovery', exact: true });
  const choose = discovery.getByRole('combobox', { name: 'Venue to discover', exact: true });
  await choose.selectOption(venue!.venue);
  const discover = discovery.getByRole('button', { name: 'Discover this venue', exact: true });
  const refresh = discovery.getByRole('button', { name: 'Refresh local status', exact: true });
  await expect(discover).toBeEnabled();
  await expect(discovery.getByRole('status')).toHaveCount(1);
  const originalReceipt = (await discovery.getByRole('status').textContent())!;

  const declined = page.waitForResponse(reply => reply.url() === endpoint && reply.request().method() === 'POST');
  await discover.click();
  expect((await declined).status()).toBe(429);
  const refusal = /Please wait before requesting this venue again/i;
  await expect(discovery).toContainText(refusal);
  await expect(discovery).toContainText(/No automatic retry was made/i);
  await expect(refresh).toBeVisible();
  await expect(refresh).toBeEnabled();
  await expect(discover).toBeDisabled();
  expect(posts).toBe(1);

  state = 'failed-read';
  const failedRead = page.waitForResponse(reply => reply.url() === endpoint && reply.request().method() === 'GET');
  await refresh.click();
  expect((await failedRead).status()).toBe(503);
  await expect(discovery).toContainText('Local discovery status is unavailable');
  await expect(discover).toBeDisabled();
  await expect(refresh).toBeEnabled();
  expect(posts).toBe(1);

  state = 'eligible';
  const recovered = page.waitForResponse(reply => reply.url() === endpoint && reply.request().method() === 'GET');
  await refresh.click();
  const recovery = await recovered;
  expect(recovery.status()).toBe(200);
  expect(await recovery.json()).toEqual(eligibleStatus);
  await expect(discovery).not.toContainText(refusal);
  await expect(discovery).not.toContainText('Local discovery status is unavailable');
  await expect(discover).toBeEnabled();
  // The unchanged native receipt is displayed again. A successful status GET
  // must not manufacture a successful outcome for the earlier declined POST.
  await expect(discovery.getByRole('status')).toHaveText(originalReceipt);
  expect(posts).toBe(1);

  await page.keyboard.press('Escape');
  await expect(directory).not.toBeVisible();
  await expect(browse).toBeFocused();
  state = 'blocked';
  const reopened = page.waitForResponse(reply => reply.url() === endpoint && reply.request().method() === 'GET');
  await browse.press('Enter');
  const all = directory.getByRole('button', { name: 'Discover all', exact: true });
  if (await all.getAttribute('aria-pressed') !== 'true') await all.click();
  expect((await reopened).status()).toBe(200);
  await choose.selectOption(venue!.venue);
  await expect(discover).toBeDisabled();
  await expect(discovery).toContainText('this venue cannot be requested again this session');
  await expect(discovery).not.toContainText(refusal);
  await discovery.getByText('Exact discovery response', { exact: true }).click();
  await expect(discovery).toContainText('Provider response: HTTP 403');
  expect(posts).toBe(1);
  expect(replies.filter(reply => reply.method === 'POST')).toEqual([{ method: 'POST', status: 429 }]);
  expect(replies.filter(reply => reply.method === 'GET').map(reply => reply.status)).toEqual([200, 503, 200, 200]);
  expect(unexpected).toEqual([]);

  const current = await frameNow(controlled, initialFrame.session_id);
  expect(current).toMatchObject({ session_id: initialFrame.session_id, generation: initialFrame.generation,
    source: initialFrame.source, selection: initialFrame.selection });
  expect(current.replay).toEqual(initialFrame.replay);
  expect(current.telemetry.ingestion.map(item => item.key).sort((a, b) => a.channel.localeCompare(b.channel)))
    .toEqual(initialFrame.telemetry.ingestion.map(item => item.key).sort((a, b) => a.channel.localeCompare(b.channel)));
  const finalReply = await controlled.api.get('/__pr10/status');
  expect(finalReply.ok()).toBe(true);
  const final = await finalReply.json();
  expect(final.physical_key_count).toBe(2);
  expect(final.physical_keys).toEqual(initial.physical_keys);
  expect(final.session_count).toBe(initial.session_count);
  expect(final.socket_count).toBe(initial.socket_count);
  for (const counter of ['subscription_requests', 'connection_attempts', 'denied_fetches']) {
    expect(final.counters[counter]).toBe(initial.counters[counter]);
  }
  expect(final.orphan_owners).toEqual([]);
  expect(station.mutations).toEqual(mutations);
  expect([...station.owners]).toEqual([initialFrame.session_id]);
  const unchangedStatus = await controlled.api.get('/api/v1/discovery');
  expect(unchangedStatus.ok()).toBe(true);
  expect(await unchangedStatus.json()).toEqual(nativeStatus);
});
