import assert from 'node:assert/strict';
import { access, rename, rm } from 'node:fs/promises';
import { constants } from 'node:fs';
import { dirname, join } from 'node:path';
import { performance } from 'node:perf_hooks';

// Only the offline collector imports this module. Use the already locked
// Playwright encoder and its timestamp handling, not a second media dependency.
// A context-level recordVideo would start keeping pixels before source admission.
export async function startAuthorizedFilm(context, page, output, viewport, allowed, require) {
  assert(allowed(), 'Recording and controlled publication must be admitted first');
  const core = dirname(require.resolve('playwright-core/package.json'));
  const { registry } = require(join(core, 'lib/server/registry/index.js'));
  const { VideoRecorder } = require(join(core, 'lib/server/videoRecorder.js'));
  const encoder = registry.findExecutable('ffmpeg').executablePath('javascript');
  await access(encoder, constants.X_OK);
  const session = await context.newCDPSession(page);
  const temporary = join(output, 'authorized.partial.webm');
  let recorder, origin, failure, frames = 0;
  const first = Promise.withResolvers();
  const frame = event => {
    if (!allowed()) failure ??= new Error('Film authorization stopped');
    if (!failure) {
      origin ??= performance.now();
      recorder ??= new VideoRecorder(encoder, { outputFile: temporary, width: viewport.width, height: viewport.height });
      recorder.writeFrame(Buffer.from(event.data, 'base64'), event.metadata.timestamp);
      frames++;
      first.resolve();
    }
    void session.send('Page.screencastFrameAck', { sessionId: event.sessionId }).catch(() => {});
  };
  session.on('Page.screencastFrame', frame);
  const stop = async () => {
    session.off('Page.screencastFrame', frame);
    try { await session.send('Page.stopScreencast'); } finally {
      try { await recorder?.stop(); } finally { await session.detach(); }
    }
  };
  let timer;
  try {
    await session.send('Page.startScreencast', { format: 'jpeg', quality: 90, maxWidth: viewport.width, maxHeight: viewport.height, everyNthFrame: 1 });
    await Promise.race([first.promise, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('No admitted production video frame')), 8000); })]);
  } catch (error) {
    await stop(); await rm(temporary, { force: true }); throw error;
  } finally { clearTimeout(timer); }
  return { origin, stop, async finish(approved) {
    if (approved && !failure && frames > 1) await rename(temporary, join(output, 'production-walk.webm'));
    else { await rm(temporary, { force: true }); if (approved) throw failure ?? new Error('Incomplete production film'); }
  } };
}
