const assert = require('node:assert/strict');
const { test } = require('node:test');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const pkg = require('../package.json');

test('release scripts expose unit, browser and build gates', () => {
  assert.equal(pkg.scripts['test:unit'], 'node --test lib/*.test.cjs');
  assert.equal(pkg.scripts['test:e2e'], 'playwright test');
  assert.equal(pkg.scripts.build, 'next build');
});

test('production build fetches no remote fonts', () => {
  // next/font/google downloads at build time; offline or flaky networks then fail the release build.
  const layout = fs.readFileSync(path.join(__dirname, '../app/layout.tsx'), 'utf8');
  assert.doesNotMatch(layout, /next\/font\/google/);
});

test('e2e launch builds a same-origin export into a temp copy and overrides inherited settings', () => {
  const { createLaunch } = require('./server.cjs');
  const launch = createLaunch({
    LLM_RELIABILITY_CONFIG: '/production/never-load.yaml',
    LLM_RELIABILITY_DB_PATH: '/production/never-touch.duckdb',
    LLM_RELIABILITY_UI_DIR: '/production/never-serve',
    NEXT_PUBLIC_API_BASE_URL: 'https://production.invalid'
  });
  try {
    assert.equal(launch.command, path.resolve(__dirname, '../../.venv/bin/python'));
    assert.deepEqual(launch.args, ['-m', 'uvicorn', 'llm_reliability_analytics.main:app',
      '--app-dir', 'src', '--host', '127.0.0.1', '--port', '18000']);
    assert.equal(launch.cwd, path.resolve(__dirname, '../..'));
    assert.ok(launch.directory.startsWith(path.join(os.tmpdir(), 'reliability-e2e-')));
    assert.equal(launch.buildCwd, path.join(launch.directory, 'client'));
    assert.equal(launch.env.NEXT_PUBLIC_API_BASE_URL, '');
    assert.equal(launch.env.LLM_RELIABILITY_UI_DIR, path.join(launch.buildCwd, 'out'));
    assert.equal(launch.env.LLM_RELIABILITY_DB_PATH, path.join(launch.directory, 'test.duckdb'));
    assert.equal(fs.existsSync(launch.env.LLM_RELIABILITY_DB_PATH), false);
    assert.equal(fs.existsSync(path.join(launch.buildCwd, '.env.local')), false);
    const configured = launch.configured;
    assert.deepEqual(configured.args, ['-m', 'uvicorn', 'llm_reliability_analytics.main:app',
      '--app-dir', 'src', '--host', '127.0.0.1', '--port', '18001']);
    assert.equal(configured.env.LLM_RELIABILITY_CONFIG, path.join(launch.directory, 'llmrel.yaml'));
    assert.equal(configured.env.LLM_RELIABILITY_DB_PATH, path.join(launch.directory, 'targets.duckdb'));
    assert.equal(configured.env.LLM_RELIABILITY_UI_DIR, launch.env.LLM_RELIABILITY_UI_DIR);
    assert.equal(launch.env.LLM_RELIABILITY_CONFIG, '');
    assert.match(fs.readFileSync(configured.config, 'utf8'), /id: baseline[\s\S]*id: noisy[\s\S]*repeat_count: 2/);
  } finally {
    launch.cleanup();
  }
  assert.equal(fs.existsSync(launch.directory), false);
});
