const { spawn } = require('node:child_process');
const { cpSync, existsSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } = require('node:fs');
const { tmpdir } = require('node:os');
const path = require('node:path');

const root = path.resolve(__dirname, '../..');
const client = path.join(root, 'client-app');

// Product mode: one static export served by FastAPI on 18000 (built-in providers) and 18001 (temp llmrel.yaml).
function createLaunch(env = process.env) {
  const directory = mkdtempSync(path.join(tmpdir(), 'reliability-e2e-'));
  const build = path.join(directory, 'client');
  try {
    // Never rebuild a teammate's .next or inherit their .env.local API URL.
    for (const name of ['app', 'lib', 'public', 'next.config.mjs', 'tsconfig.json',
      'next-env.d.ts', 'package.json', 'package-lock.json']) {
      if (existsSync(path.join(client, name))) cpSync(path.join(client, name), path.join(build, name), { recursive: true });
    }
    symlinkSync(path.join(client, 'node_modules'), path.join(build, 'node_modules'), 'dir');
  } catch (error) {
    rmSync(directory, { recursive: true, force: true });
    throw error;
  }
  const uvicorn = port => ['-m', 'uvicorn', 'llm_reliability_analytics.main:app', '--app-dir', 'src',
    '--host', '127.0.0.1', '--port', String(port)];
  const launch = {
    directory,
    buildCwd: build,
    command: path.join(root, '.venv/bin/python'),
    args: uvicorn(18000),
    cwd: root,
    env: { ...env, NODE_ENV: 'production', NEXT_TELEMETRY_DISABLED: '1', NEXT_PUBLIC_API_BASE_URL: '',
      LLM_RELIABILITY_DB_PATH: path.join(directory, 'test.duckdb'), LLM_RELIABILITY_CONFIG: '',
      LLM_RELIABILITY_UI_DIR: path.join(build, 'out') },
    cleanup: () => rmSync(directory, { recursive: true, force: true })
  };
  const config = path.join(directory, 'llmrel.yaml');
  writeFileSync(path.join(directory, 'support_bot.py'),
    'def answer(prompt, options):\n    s = options["settings"]\n    return f"prompt={s[\'system_prompt\']} depth={s[\'depth\']} strict={s[\'strict\']}"\n');
  writeFileSync(config, `version: 1
targets:
  - {id: baseline, provider: mock, model: mock-baseline}
  - {id: noisy, provider: mock, model: mock-noisy}
  - {id: support, provider: python, model: support-bot, settings: {system_prompt: '', depth: 1, strict: false}, python: {callable: 'support_bot:answer'}}
defaults: {repeat_count: 2}
datasets:
  - {id: sample, path: ${JSON.stringify(path.join(root, 'data/raw/sample_test_cases.jsonl'))}}
`);
  launch.configured = { args: uvicorn(18001), config,
    env: { ...launch.env, LLM_RELIABILITY_DB_PATH: path.join(directory, 'targets.duckdb'), LLM_RELIABILITY_CONFIG: config } };
  return launch;
}

async function untilUp(url) {
  for (let attempt = 0; attempt < 120; attempt++) {
    try { if ((await fetch(url)).ok) return; } catch { /* not listening yet */ }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error(`${url} did not come up`);
}

function serve(launch) {
  const children = new Set();
  let stopping = false;
  function stop(signal = 'SIGTERM') {
    stopping = true;
    for (const child of children) child.kill(signal);
  }
  function end(child) {
    children.delete(child);
    stop();
    if (!children.size) launch.cleanup();
  }
  function start(command, args, cwd, env, onSuccess) {
    const child = spawn(command, args, { cwd, env, stdio: 'inherit' });
    children.add(child);
    child.once('error', error => {
      console.error(error);
      process.exitCode = 1;
      end(child);
    });
    child.once('exit', (code, signal) => {
      if (!stopping && code === 0 && onSuccess) {
        children.delete(child);
        return onSuccess();
      }
      if (!stopping) process.exitCode = code ?? (signal ? 1 : 0);
      end(child);
    });
  }
  for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => stop(signal));
  start('npm', ['run', 'build'], launch.buildCwd, launch.env, () => {
    start(launch.command, launch.args, launch.cwd, launch.env);
    // The configured server starts once the plain one answers, so its readiness implies both.
    untilUp('http://127.0.0.1:18000/health')
      .then(() => start(launch.command, launch.configured.args, launch.cwd, launch.configured.env))
      .catch(error => { console.error(error); process.exitCode = 1; stop(); });
  });
}

module.exports = { createLaunch };
if (require.main === module) serve(createLaunch());
