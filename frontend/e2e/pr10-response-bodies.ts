import type { Page } from '@playwright/test';

type Receipt = { path: string; requestBody: string | null; text: string };
// Playwright installs this binding before the document initializer runs.
declare function __pr10BodyRead(receipt: Receipt): Promise<void>;

export async function observeControlledBodies(page: Page, recording: boolean, errors: string[], receive: (receipt: Receipt) => void) {
  const paths = ['/api/v1/sessions', '/api/v1/visualization'];
  if (recording) paths.push('/api/v1/recordings/start');
  const counts = { cancelled_visualizations: 0 };
  page.on('requestfailed', request => {
    if (request.method() !== 'POST') return;
    const path = new URL(request.url()).pathname;
    if (!paths.includes(path)) return;
    // A retiring pane/document can cancel a read, never an ownership mutation.
    // At the Fetch API both a reload and a broken connection can look like TypeError.
    const failure = request.failure()?.errorText;
    if (path === '/api/v1/visualization' && failure === 'net::ERR_ABORTED') counts.cancelled_visualizations++;
    else errors.push(`${path}: ${failure}`);
  });
  await page.exposeBinding('__pr10BodyRead', (_source, receipt: Receipt) => {
    try { receive(receipt); } catch (error) { errors.push(`${receipt.path}: ${String(error)}`); }
  });
  await page.addInitScript(paths => {
    const fetch = window.fetch;
    window.fetch = function (input, init) {
      const pending = fetch.call(this, input, init);
      if (init?.method !== 'POST') return pending;
      const { origin, pathname: path } = new URL(input instanceof Request ? input.url : String(input), location.href);
      if (origin !== location.origin || !paths.includes(path)) return pending;
      const requestBody = path === '/api/v1/visualization' && typeof init.body === 'string' ? init.body : null;
      return pending.then(response => {
        if (response.ok) {
          // Tap the application's single complete read in its owning document. Never
          // refetch, clone, or ask CDP for bytes after navigation. Rejections propagate.
          const read = response.text.bind(response);
          response.text = () => read().then(text => {
            void __pr10BodyRead({ path, requestBody, text });
            return text;
          });
        }
        return response;
      });
    };
  }, paths);
  return counts;
}
