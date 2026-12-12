#!/usr/bin/env node
// Playwright reporter: writes a compact receipt to $CHROMIUM_REPORT.
// CLI: node tools/chromium-report.mjs <discovery.json> <shard-1.json> ... <shard-N.json>
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const SCHEMA = 'chromium-report/1';
const MIN_COLLECTED = 207;
const PROJECTS = [{ name: '', retries: 0 }];
const LIVE_ONLY = new Set([
  'recording.spec.ts › live recording ownership survives a generation-fenced response and replays its original instrument',
  'source-experience.spec.ts › network launch migrates automatic legacy demo to actual public live with an inspectable notice',
  'streaming-metadata.spec.ts › streaming-only native candidates start and switch without enabling financial operations',
]);
const skipKey = test => [test.file, ...test.titlePath].join(' › ');

export default class ChromiumReport {
  output = process.env.CHROMIUM_REPORT;
  discovery = process.argv.includes('--list');
  errors = 0;

  constructor() {
    assert.ok(this.output, 'chromium-report: set CHROMIUM_REPORT to the receipt path');
  }

  printsToStdio() { return false; }

  onBegin(config, suite) {
    this.config = config;
    this.suite = suite;
  }

  onError() { this.errors++; }

  onEnd({ status }) {
    const { config } = this;
    const tests = this.suite.allTests().map(test => ({
      id: test.id,
      file: path.relative(config.rootDir, test.location.file).split(path.sep).join('/'),
      title: test.title,
      titlePath: test.titlePath().slice(3),
      ...(!this.discovery && {
        expectedStatus: test.expectedStatus,
        retries: test.retries,
        attempts: test.results.map(({ retry, status }) => ({ retry, status })),
      }),
    }));
    const receipt = {
      schema: SCHEMA,
      kind: this.discovery ? 'discovery' : 'run',
      status,
      errors: this.errors,
      version: config.version,
      shard: config.shard,
      workers: config.workers,
      forbidOnly: config.forbidOnly,
      projects: config.projects.map(({ name, retries }) => ({ name, retries })),
      tests,
    };
    fs.mkdirSync(path.dirname(this.output), { recursive: true });
    fs.writeFileSync(this.output, `${JSON.stringify(receipt, null, 1)}\n`);
  }
}

const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const identify = ({ id, file, title, titlePath }) => [id, { file, title, titlePath }];

function checkHeader(file, receipt, kind) {
  assert.equal(receipt.schema, SCHEMA, `${file}: schema`);
  assert.equal(receipt.kind, kind, `${file}: kind`);
  assert.ok(typeof receipt.version === 'string' && receipt.version.length > 0, `${file}: Playwright version`);
  assert.equal(receipt.status, 'passed', `${file}: Playwright status`);
  assert.equal(receipt.errors, 0, `${file}: global errors`);
  assert.equal(receipt.forbidOnly, true, `${file}: must run with --forbid-only`);
  assert.deepEqual(receipt.projects, PROJECTS, `${file}: projects and configured retries`);
}

function verify(discoveryPath, shardPaths) {
  const discovery = read(discoveryPath);
  checkHeader(discoveryPath, discovery, 'discovery');
  assert.equal(discovery.shard, null, `${discoveryPath}: discovery must be unsharded`);
  const collected = discovery.tests.length;
  assert.ok(collected >= MIN_COLLECTED, `${discoveryPath}: discovered ${collected} tests, expected at least ${MIN_COLLECTED}`);
  for (const { id, file, title, titlePath } of discovery.tests) {
    assert.ok(typeof id === 'string' && id.length > 0, `${discoveryPath}: test IDs must be nonempty strings`);
    assert.ok(typeof file === 'string' && file.length > 0 && Array.isArray(titlePath) && titlePath.length > 0
      && titlePath.every(part => typeof part === 'string') && titlePath.at(-1) === title, `${discoveryPath}: invalid test identity ${id}`);
  }
  const inventory = new Map(discovery.tests.map(identify));
  assert.equal(inventory.size, collected, `${discoveryPath}: duplicate test IDs`);
  const live = discovery.tests.filter(test => LIVE_ONLY.has(skipKey(test)));
  assert.deepEqual(live.map(skipKey).sort(), [...LIVE_ONLY].sort(), `${discoveryPath}: each live-only case must be discovered exactly once`);
  const liveIds = new Set(live.map(test => test.id));

  const ran = new Map();
  const totals = { passed: 0, skipped: 0 };
  shardPaths.forEach((file, index) => {
    const run = read(file);
    checkHeader(file, run, 'run');
    assert.deepEqual(run.shard, { current: index + 1, total: shardPaths.length }, `${file}: shard`);
    assert.equal(run.version, discovery.version, `${file}: Playwright version differs from discovery`);
    assert.equal(run.workers, 1, `${file}: workers`);
    const counts = { passed: 0, skipped: 0 };
    for (const test of run.tests) {
      const [id, identity] = identify(test);
      const label = `${file}: ${test.file} › ${test.titlePath.join(' › ')} [${id}]`;
      assert.ok(!ran.has(id), `${label}: ran in more than one shard`);
      ran.set(id, identity);
      assert.equal(test.retries, 0, `${label}: configured retries`);
      const expected = liveIds.has(id) ? 'skipped' : 'passed';
      assert.equal(test.expectedStatus, expected, `${label}: expected status`);
      assert.deepEqual(test.attempts, [{ retry: 0, status: expected }], `${label}: attempts`);
      counts[expected]++;
    }
    console.log(`${file}: shard ${index + 1}/${shardPaths.length}, ${run.tests.length} tests, ${counts.passed} passed, ${counts.skipped} live-only skipped`);
    totals.passed += counts.passed;
    totals.skipped += counts.skipped;
  });
  assert.deepEqual(ran, inventory, 'shards must run exactly the discovered tests');
  assert.deepEqual(totals, { passed: collected - LIVE_ONLY.size, skipped: LIVE_ONLY.size }, 'aggregate totals');
  console.log(`chromium coverage OK: ${collected} discovered, ${totals.passed} passed, ${totals.skipped} live-only skipped, one attempt each`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href) {
  const [discoveryPath, ...shardPaths] = process.argv.slice(2);
  if (!discoveryPath || shardPaths.length === 0) {
    console.error('usage: node tools/chromium-report.mjs <discovery.json> <shard-1.json> [... <shard-N.json>]');
    process.exit(2);
  }
  verify(discoveryPath, shardPaths);
}
