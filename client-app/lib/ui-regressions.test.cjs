const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

function loadSource(relative, mocks = {}) {
  const filename = path.resolve(__dirname, relative);
  const module = new Module(filename, moduleParent);
  module.filename = filename;
  module.paths = Module._nodeModulePaths(path.dirname(filename));
  const originalRequire = module.require.bind(module);
  module.require = name => {
    if (Object.hasOwn(mocks, name)) return mocks[name];
    if (name.startsWith('@/lib/')) return loadSource(`./${name.slice(6)}.ts`, mocks);
    if (name.startsWith('@/app/')) return loadSource(`../app/${name.slice(6)}.tsx`, mocks);
    if (name.startsWith('./') && fs.existsSync(path.resolve(path.dirname(filename), `${name}.ts`))) {
      return loadSource(path.resolve(path.dirname(filename), `${name}.ts`), mocks);
    }
    return originalRequire(name);
  };
  module._compile(ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX }
  }).outputText, filename);
  return module.exports;
}
const moduleParent = module;
global.window = { location: { search: '' } }; // pages read the address of the browser
const job = {
  job_id: 'job-1', status: 'completed', linked_run_id: 'run-1', provider: 'mock', model_name: 'mock-baseline',
  input_path: 'data/raw/sample_test_cases.jsonl', dataset_version: 'v1', evaluation_mode: 'regression',
  oracle_profile: 'default', created_at: null, started_at: null, completed_at: null, updated_at: null,
  repeat_count: 2, temperature: 0, max_output_tokens: 128, limit: null
};
const report = {
  total_test_cases: 6, unique_test_cases: 3, passed: 4, failed: 2, accuracy: 2 / 3,
  average_latency_ms: 12, schema_case_count: 1, measurement_notes: ['Scope is limited to dataset oracle checks.'],
  latency_sources: { mock_simulated: 4, observed: 2 },
  category_reports: [{ category: 'math', total_test_cases: 4, passed: 4, failed: 0, accuracy: 1 },
    { category: 'safety', total_test_cases: 2, passed: 0, failed: 2, accuracy: 0 }],
  error_distribution: { wrong_answer: 2 },
  repeat_k: 2, pass_at_k: 1, pass_hat_k: 0.5, p50_latency_ms: 10, p95_latency_ms: 20
};

function renderDetail(reportPayload, failures = {}, jobPatch = {}, options = null) {
  const current = { ...job, ...jobPatch };
  const { default: Page } = loadSource('../app/jobs/detail/page.tsx', {
    '@/lib/api': {}, '@/lib/apiClient': {},
    'next/link': { default: props => React.createElement('a', props) },
    'next/navigation': { useRouter: () => ({ push() {} }), useSearchParams: () => new URLSearchParams('id=job-1') },
    '@/lib/useRemoteResource': { useRemoteResource: key => ({
      loading: false, error: key?.endsWith(':report') ? failures.report || '' : '',
      data: key === 'job-options' ? options : key === 'job-1' ? current : key?.endsWith(':summary') ? { job: current, report: reportPayload } : null
    }) }
  });
  return renderToStaticMarkup(React.createElement(Page));
}

test('a job that failed before its first attempt shows its reason and requests no evidence', () => {
  const failed = { status: 'failed', attempts: null, failure_reason: 'connection refused' };
  const html = renderDetail(report, { report: 'Run not found' }, failed);
  assert.match(html, /connection refused/);
  assert.doesNotMatch(html, /Run not found/);
  assert.match(renderDetail(report, { report: 'Run not found' }, { ...failed, attempts: 3 }), /Run not found/);
});

test('detail route reads the job id from the query string', () => {
  const { default: Page } = loadSource('../app/jobs/detail/page.tsx', {
    '@/lib/api': {}, '@/lib/apiClient': {},
    'next/navigation': { useSearchParams: () => new URLSearchParams('id=active-job') }
  });
  const detail = Page().props.children.type();
  assert.equal(detail.key, 'active-job');
  assert.equal(detail.props.jobId, 'active-job');
});

test('detail renders backend unique_test_cases and latency source count dictionary', () => {
  const html = renderDetail(report);
  assert.match(html, /Unique cases<\/div><div class="kpi-value">3<\/div>/);
  assert.match(html, /mock_simulated: 4/);
  assert.match(html, /observed: 2/);
  assert.match(html, /Scope is limited to dataset oracle checks/);
  assert.match(html, /2x repeat · temp 0 · 128 tokens/);
  assert.match(html, /Run it again with a change/);
  assert.match(html, />Create Comparable Draft<\/button>/);
  assert.match(html, /pass\^2<\/div><div class="kpi-value">50.0%/);
  assert.match(html, /pass@2<\/div><div class="kpi-value">100.0%/);
  assert.doesNotMatch(html, /[Ll]egacy|composite|heuristic/);  // the legacy-v1 composite is gone
  // Failure triage chips: one per error type and per failing category, with counts.
  assert.match(html, /aria-label="Filter failed attempts"/);
  assert.match(html, />wrong_answer<span class="chip-count">2<\/span>/);
  assert.match(html, />category: safety<span class="chip-count">2<\/span>/);
  assert.doesNotMatch(html, /category: math</);
  // Weakest category first; a failure share is not a pass rate, so it gets the neutral tone.
  assert.ok(html.indexOf('<span>safety</span>') < html.indexOf('<span>math</span>'));
  assert.match(html, /tone-low" style="width:0%"/);
  assert.match(html, /tone-neutral" style="width:100%"/);
});

test('running job shows live progress and can be stopped; stop requests are announced', () => {
  const running = renderDetail(report, {}, { status: 'running', progress_done: 3, progress_total: 10 });
  assert.match(running, /3 of 10 attempts \(30%\)/);
  assert.match(running, /role="progressbar"[^>]*aria-valuemax="10" aria-valuenow="3"/);
  assert.match(running, />Stop Run<\/button>/);
  // Evidence is written when the run ends: no summary request (and no 'not found' error) while running.
  assert.match(running, /<h2>Summary Metrics<\/h2><p class="meta">Evaluation is in progress/);
  assert.doesNotMatch(running, /class="kpi-grid"/);
  const stopping = renderDetail(report, {}, { status: 'running', progress_done: 3, progress_total: 10, stop_requested: true });
  assert.match(stopping, /Stopping after the current attempt/);
  assert.doesNotMatch(stopping, />Stop Run</);
});

test('job list shows run outcomes and queue count without owner metadata', () => {
  const { default: Page } = loadSource('../app/jobs/page.tsx', {
    'next/link': { default: props => React.createElement('a', props) },
    '@/app/jobs/Guide': { Guide: () => null },
    '@/lib/api': {},
    '@/lib/useRemoteResource': { useRemoteResource: key => key === 'queue-stats'
      ? { data: { total: 2, by_status: { draft: 1, queued: 0, running: 0, completed: 1, failed: 0, canceled: 0 } }, error: '', loading: false }
      : { data: { total: 2, items: [
        { ...job, job_id: 'done-0001-x', attempts: 60, passed_attempts: 6 },
        { ...job, job_id: 'draft-002-y', status: 'draft', linked_run_id: null, attempts: null,
          passed_attempts: null }
      ] }, error: '', loading: false } }
  });
  const html = renderToStaticMarkup(React.createElement(Page));
  assert.match(html, /<strong>10%<\/strong> <span class="meta">6\/60 passed<\/span>/);
  assert.match(html, /Not run/);
  assert.match(html, /Job done-000/);
  assert.doesNotMatch(html, /Owner/);
  assert.match(html, /Job draft-00/);
  assert.doesNotMatch(html, /Run Queued Jobs/);
  assert.match(html, />Queued<span class="chip-count">0<\/span>/);
  assert.match(html, /aria-pressed="true" type="button">All<span class="chip-count">2<\/span>/);
});

test('zero eligible cases are not measured and markdown failure cannot hide metrics or CSV', () => {
  const html = renderDetail({ ...report, schema_case_count: 0, latency_sources: {},
    repeat_k: null, pass_at_k: null, pass_hat_k: null }, { report: 'Report unavailable' });
  assert.match(html, /pass\^k<\/div><div class="kpi-value">N\/A<\/div><div class="kpi-sub">needs 2\+ attempts per case/);
  assert.match(html, /Latency sources: not reported/);
  assert.match(html, /Report unavailable/);
  assert.match(html, /Download All Failed Attempts .csv/);
  assert.match(html, /Unique cases<\/div><div class="kpi-value">3<\/div>/);
});

test('unstable cases show their flip rate, and the section is absent without them', () => {
  const html = renderDetail({ ...report, flaky_cases: [{ test_case_id: 'case-7', category: 'math', passed: 1, attempts: 3, flip_rate: 2 / 3 }] });
  assert.match(html, /Unstable Cases \(1\)/);
  assert.match(html, /case-7/);
  assert.match(html, /67% · 1\/3/);
  assert.doesNotMatch(renderDetail(report), /Unstable Cases/);
});

// Deterministic hook lifecycle harness. Effects flush separately to expose the
// render-to-effect window; no browser or dependency installation is required.
function hookHarness() {
  const slots = [];
  let index = 0;
  let pending = [];
  return {
    hooks: {
      useState(initial) {
        const slot = index++;
        if (!(slot in slots)) slots[slot] = typeof initial === 'function' ? initial() : initial;
        return [slots[slot], value => { slots[slot] = typeof value === 'function' ? value(slots[slot]) : value; }];
      },
      useRef(initial) {
        const slot = index++;
        if (!(slot in slots)) slots[slot] = { current: initial };
        return slots[slot];
      },
      useEffect(effect, deps) {
        const slot = index++;
        const prior = slots[slot];
        if (!prior || deps.some((value, i) => !Object.is(value, prior.deps[i]))) {
          pending.push(() => { prior?.cleanup?.(); slots[slot] = { deps, cleanup: effect() }; });
        }
      }
    },
    render(callback) { index = 0; return callback(); },
    flush() { const effects = pending; pending = []; effects.forEach(effect => effect()); },
    cleanup() { slots.forEach(slot => slot?.cleanup?.()); }
  };
}
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

test('refresh immediately marks old status loading before effects flush', async () => {
  const harness = hookHarness();
  const { useRemoteResource } = loadSource('./useRemoteResource.ts', { react: harness.hooks });
  const first = deferred();
  const render = refresh => harness.render(() => useRemoteResource('job', () => first.promise, refresh));
  render(0); harness.flush(); first.resolve({ status: 'draft' }); await first.promise;
  assert.equal(render(0).loading, false);
  const refreshing = render(1);
  assert.equal(refreshing.loading, true);
  assert.equal(refreshing.data.status, 'draft');
  harness.cleanup();
});

test('late old query response cannot populate the current filter', async () => {
  const harness = hookHarness();
  const { useRemoteResource } = loadSource('./useRemoteResource.ts', { react: harness.hooks });
  const old = deferred(), current = deferred();
  const render = key => harness.render(() => useRemoteResource(key, () => key === 'old' ? old.promise : current.promise));
  render('old'); harness.flush(); render('current'); harness.flush();
  current.resolve('current rows'); await current.promise;
  old.resolve('stale rows'); await old.promise;
  assert.equal(render('current').data, 'current rows');
  harness.cleanup();
});

test('same-query pre-action response is discarded when refresh revision changes', async () => {
  const harness = hookHarness();
  const { useRemoteResource } = loadSource('./useRemoteResource.ts', { react: harness.hooks });
  const old = deferred(), current = deferred();
  const render = revision => harness.render(() => useRemoteResource('job', () => revision ? current.promise : old.promise, revision));
  render(0); harness.flush(); render(1);
  old.resolve({ status: 'draft' }); await old.promise;
  assert.equal(render(1).data, null);
  harness.flush(); current.resolve({ status: 'failed' }); await current.promise;
  assert.equal(render(1).data.status, 'failed');
  harness.cleanup();
});

test('poll re-read of an unchanged key/revision with data does not flip loading to true', async () => {
  const harness = hookHarness();
  const { useRemoteResource } = loadSource('./useRemoteResource.ts', { react: harness.hooks });
  const first = deferred();
  const second = deferred();
  let calls = 0;
  const render = () => harness.render(() => useRemoteResource('job', () => {
    calls++;
    return calls === 1 ? first.promise : second.promise;
  }, 0, 10));

  render();
  harness.flush();
  first.resolve({ status: 'draft' });
  await first.promise;
  await new Promise(r => setImmediate(r));

  assert.equal(render().loading, false);
  assert.deepEqual(render().data, { status: 'draft' });

  // Wait for the poll timer to fire (pollMs = 10)
  await new Promise(r => setTimeout(r, 20));

  // Poll re-read is in flight with same key and revision; data is preserved and loading stays false
  assert.equal(calls, 2);
  const polling = render();
  assert.equal(polling.loading, false);
  assert.deepEqual(polling.data, { status: 'draft' });

  second.resolve({ status: 'running' });
  await second.promise;
  await new Promise(r => setImmediate(r));

  assert.equal(render().loading, false);
  assert.deepEqual(render().data, { status: 'running' });
  harness.cleanup();
});

function elements(root) {
  if (!root || typeof root !== 'object') return [];
  if (Array.isArray(root)) return root.flatMap(elements);
  return [root, ...elements(root.props?.children)];
}
function textOf(root) {
  if (typeof root === 'string' || typeof root === 'number') return String(root);
  if (Array.isArray(root)) return root.map(textOf).join('');
  return root?.props ? textOf(root.props.children) : '';
}
function detailHarness(api, status = 'draft') {
  const harness = hookHarness();
  const revisions = [];
  const { default: Page } = loadSource('../app/jobs/detail/page.tsx', {
    react: harness.hooks, '@/lib/api': api, '@/lib/apiClient': {},
    'next/link': { default: () => null },
    'next/navigation': { useRouter: () => ({ push() {} }), useSearchParams: () => new URLSearchParams('id=job-1') },
    '@/lib/useRemoteResource': { useRemoteResource: (key, load, refresh, pollMs) => {
      if (key === 'job-1') revisions.push({ refresh, pollMs });
      return { loading: false, error: '', data: key === 'job-1' ? { ...job, status, linked_run_id: null } : null };
    } }
  });
  const Component = Page().props.children.type().type;
  const render = () => harness.render(() => Component({ jobId: 'job-1' }));
  const button = (tree, label) => elements(tree).find(element => element.type === 'button' && textOf(element) === label);
  return { ...harness, render, button, revisions };
}

test('dismissed cancellation sends no POST', () => {
  let canceled = 0;
  const harness = detailHarness({ cancelJob: () => { canceled++; } });
  const previous = global.window;
  global.window = { prompt: () => null };
  try { harness.button(harness.render(), 'Cancel Job').props.onClick(); }
  finally { global.window = previous; harness.cleanup(); }
  assert.equal(canceled, 0);
});

test('queued run targets its own endpoint, serializes actions, polls, and refreshes after failure', async () => {
  const run = deferred();
  let runs = 0, canceled = 0;
  const harness = detailHarness({
    runJob: id => { assert.equal(id, 'job-1'); runs++; return run.promise; },
    cancelJob: () => { canceled++; }
  }, 'queued');
  const tree = harness.render(); harness.flush();
  const button = harness.button(tree, 'Run This Queued Job');
  button.props.onClick(); button.props.onClick();
  harness.button(tree, 'Cancel Job').props.onClick();
  assert.equal(runs, 1); assert.equal(canceled, 0);
  const running = harness.render();
  assert.ok(harness.button(running, 'Run This Queued Job').props.disabled);
  assert.equal(harness.revisions.at(-1).pollMs, 3000);
  run.reject(new Error('Provider went offline'));
  await run.promise.catch(() => {});
  const failed = harness.render();
  assert.match(textOf(failed), /Provider went offline/);
  assert.equal(harness.revisions.at(-1).refresh, 1);
  harness.cleanup();
});

test('blank numeric input stays invalid rather than becoming zero', () => {
  const harness = hookHarness();
  const { default: Page } = loadSource('../app/jobs/new/page.tsx', {
    react: { ...harness.hooks, useMemo: calculate => calculate() },
    '@/lib/api': {}, '@/lib/apiClient': { API_BASE_URL: 'http://localhost:8000' },
    'next/link': { default: () => null },
    'next/navigation': { useRouter: () => ({ push() {} }) }
  });
  const render = () => harness.render(Page);
  const findInput = (tree, label) => elements(elements(tree).find(element => element.type === 'label' && textOf(element).trim() === label))
    .find(element => element.type === 'input');
  for (const label of ['Repeat count', 'Temperature', 'Max output tokens', 'Timeout seconds', 'Test-case limit (0 = none)']) {
    findInput(render(), label).props.onChange({ target: { value: '', valueAsNumber: NaN } });
    const tree = render();
    assert.equal(findInput(tree, label).props.value, '');
    assert.ok(elements(tree).find(element => element.type === 'button' && element.props.type === 'submit').props.disabled);
  }
  harness.cleanup();
});

test('new job defaults to 3 repeats and Create and Run creates, starts, and navigates', async () => {
  const harness = hookHarness();
  const options = deferred();
  const created = deferred();
  const started = deferred();
  const calls = [];
  let navigated = '';
  const { default: Page } = loadSource('../app/jobs/new/page.tsx', {
    react: { ...harness.hooks, useMemo: calculate => calculate() },
    '@/lib/api': {
      getJobOptions: () => options.promise,
      getHealth: () => Promise.resolve({ status: 'ok' }),
      getModels: () => Promise.resolve({ ollama_reachable: false, installed_models: [], available_models: [] }),
      createJob: payload => { calls.push(['create', payload.repeat_count]); return created.promise; },
      runJob: id => { calls.push(['run', id]); return started.promise; }
    },
    '@/lib/apiClient': { API_BASE_URL: 'http://localhost:8000', ApiClientError: class extends Error {} },
    'next/link': { default: () => null },
    'next/navigation': { useRouter: () => ({ push: url => { navigated = url; } }) }
  });
  const render = () => harness.render(Page);
  render();
  harness.flush();
  options.resolve({
    providers: ['mock'],
    evaluation_modes: ['regression'],
    oracle_profiles: ['default'],
    models_by_provider: { mock: ['mock-baseline'] },
    datasets: [{ id: 'curated', label: 'Curated', input_path: 'data/raw/curated_realistic_v1.jsonl', dataset_version: 'v1', evaluation_mode: 'regression' }]
  });
  await options.promise;
  await new Promise(resolve => setImmediate(resolve));
  render();
  harness.flush();
  const tree = render();
  const repeatInput = elements(elements(tree).find(el => el.type === 'label' && textOf(el).trim() === 'Repeat count'))
    .find(el => el.type === 'input');
  assert.equal(repeatInput.props.value, 3);
  assert.match(textOf(tree), /pass\^k requires at least 2 repeats/);
  const createAndRun = elements(tree).find(el => el.type === 'button' && textOf(el) === 'Create and Run');
  assert.ok(createAndRun && !createAndRun.props.disabled);
  createAndRun.props.onClick();
  created.resolve({ job_id: 'job-new-1' });
  await created.promise;
  started.resolve({ job_id: 'job-new-1', status: 'queued' });
  await started.promise;
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, [['create', 3], ['run', 'job-new-1']]);
  assert.equal(navigated, '/jobs/detail/?id=job-new-1');
  harness.cleanup();
});

test('draft job detail omits separate Queue Job action', () => {
  const html = renderDetail(report, {}, { status: 'draft', linked_run_id: null });
  assert.match(html, />Run Evaluation<\/button>/);
  assert.doesNotMatch(html, />Queue Job<\/button>/);
});

test('compare derives selection from URL and Swap calls router.replace', () => {
  const harness = hookHarness();
  let replaced = '';
  const searchParams = new URLSearchParams('baseline=job-1&candidate=job-2');
  const { default: ComparePage } = loadSource('../app/compare/page.tsx', {
    react: { ...harness.hooks, Suspense: ({ children }) => children },
    'next/link': { default: props => React.createElement('a', props) },
    'next/navigation': {
      useRouter: () => ({ replace: url => { replaced = url; } }),
      useSearchParams: () => searchParams
    },
    '@/lib/api': {
      listJobs: () => Promise.resolve({ total: 1, items: [job] }),
      getJob: () => Promise.resolve(null),
      compareRuns: () => Promise.resolve({})
    },
    '@/lib/useRemoteResource': {
      useRemoteResource: key => {
        if (key === 'completed-jobs') return { loading: false, data: { total: 1, items: [job] }, error: '' };
        return { loading: false, data: null, error: '' };
      }
    }
  });

  const Component = ComparePage().props.children.type;
  const tree = harness.render(() => Component());
  const swapBtn = elements(tree).find(el => el.type === 'button' && textOf(el) === 'Swap');
  swapBtn.props.onClick();
  assert.equal(replaced, '/compare?baseline=job-2&candidate=job-1');
  harness.cleanup();
});

test('compare fetches jobs beyond 200 with getJob and warns on missing/unknown id', () => {
  const job201 = { ...job, job_id: 'job-201', linked_run_id: 'run-201', model_name: 'mock-beyond' };
  const { default: ComparePage } = loadSource('../app/compare/page.tsx', {
    'next/link': { default: props => React.createElement('a', props) },
    'next/navigation': {
      useRouter: () => ({ replace() {} }),
      useSearchParams: () => new URLSearchParams('baseline=job-201&candidate=unknown-job')
    },
    '@/lib/api': {
      listJobs: () => Promise.resolve({ total: 1, items: [job] }),
      getJob: id => Promise.resolve(id === 'job-201' ? job201 : null),
      compareRuns: () => Promise.resolve({})
    },
    '@/lib/useRemoteResource': {
      useRemoteResource: key => {
        if (key === 'completed-jobs') return { loading: false, data: { total: 1, items: [job] }, error: '' };
        if (key === 'job-201,unknown-job') return { loading: false, data: [job201, null], error: '' };
        return { loading: false, data: null, error: '' };
      }
    }
  });

  const html = renderToStaticMarkup(React.createElement(ComparePage));
  assert.match(html, /value="job-201"/);
  assert.match(html, /Job unknown-job was not found or has no completed run\./);
});

const configOptions = {
  providers: ['mock'], evaluation_modes: ['regression'], oracle_profiles: ['default'],
  models_by_provider: { mock: ['mock-baseline'] }, settings_by_provider: { mock: {} },
  datasets: [{ id: 'curated', label: 'Curated', input_path: 'data/raw/curated_realistic_v1.jsonl', dataset_version: 'v1', evaluation_mode: 'regression' }],
  targets: [{ id: 'baseline', provider: 'mock', model: 'mock-baseline', model_version: '', settings: {}, not_sent: ['temperature', 'max_output_tokens'] },
    { id: 'vllm', provider: 'openai_compatible', model: 'qwen', model_version: '0.02', settings: { system_prompt: '' } }],
  defaults: { temperature: 0.3, max_output_tokens: 64, repeat_count: 2, timeout_seconds: 45, seed: 42, top_p: null }
};

test('detail with configured targets starts the next run on the same target and names what it is not sent', () => {
  const html = renderDetail(report, {}, { target_id: 'baseline' }, configOptions);
  assert.match(html, /mock \/ <code>mock-baseline<\/code> · target <code>baseline<\/code>/);
  assert.match(html, /Run it again with a change/);
  assert.match(html, /<option value="baseline" selected="">/);
  assert.match(html, /Not sent to this system: Temperature, Max output tokens/);
  assert.match(html, /Model version \(optional\)<input class="input" placeholder="0\.01"/);
  assert.match(renderDetail(report, {}, { target_id: 'vllm' }, configOptions), /<option value="vllm" selected="">vllm — openai_compatible \/ qwen · 0\.02<\/option>[^]*System prompt<textarea/);
  assert.doesNotMatch(html, /e\.g\. llama3/);
  const builtIn = renderDetail(report);
  assert.match(builtIn, /Run it again with a change/);
  assert.doesNotMatch(builtIn, /· target </);
});

test('new job with configured targets prefills defaults once and submits target_id without provider or model', async () => {
  const harness = hookHarness();
  const created = [];
  const { default: Page } = loadSource('../app/jobs/new/page.tsx', {
    react: { ...harness.hooks, useMemo: calculate => calculate() },
    '@/lib/api': {
      getJobOptions: () => Promise.resolve(configOptions),
      getHealth: () => Promise.resolve({ status: 'ok' }),
      getModels: () => Promise.resolve({ ollama_reachable: false, installed_models: [], available_models: [] }),
      createJob: payload => { created.push(payload); return Promise.resolve({ job_id: 'job-t' }); },
      runJob: () => Promise.resolve({})
    },
    '@/lib/apiClient': { API_BASE_URL: 'http://localhost:8000', ApiClientError: class extends Error {} },
    'next/link': { default: () => null },
    'next/navigation': { useRouter: () => ({ push() {} }) }
  });
  harness.render(Page);
  harness.flush();
  await new Promise(resolve => setImmediate(resolve));
  harness.render(Page);
  harness.flush();
  let tree = harness.render(Page);
  const labels = elements(tree).filter(el => el.type === 'label').map(el => textOf(el).trim());
  assert.ok(!labels.some(label => /^(Provider|Model name)/.test(label)));
  const input = name => elements(elements(tree).find(el => el.type === 'label' && textOf(el).trim() === name)).find(el => el.type === 'input');
  assert.equal(input('Repeat count').props.value, 2);
  assert.equal(input('Temperature').props.value, 0.3);
  assert.equal(input('Max output tokens').props.value, 64);
  assert.equal(input('Timeout seconds').props.value, 45);
  const select = elements(elements(tree).find(el => el.type === 'label' && textOf(el).trim().startsWith('Target'))).find(el => el.type === 'select');
  assert.equal(select.props.value, 'baseline');
  assert.match(textOf(select), /vllm — openai_compatible \/ qwen · 0\.02/);
  input('Repeat count').props.onChange({ target: { valueAsNumber: 7 } });
  harness.render(Page);
  elements(harness.render(Page)).find(el => el.type === 'button' && textOf(el) === 'Recheck Status and Options').props.onClick();
  harness.render(Page);
  harness.flush();
  await new Promise(resolve => setImmediate(resolve));
  harness.render(Page);
  harness.flush();
  tree = harness.render(Page);
  assert.equal(input('Repeat count').props.value, 7);
  assert.equal(input('Timeout seconds').props.value, 45);
  elements(tree).find(el => el.type === 'button' && textOf(el) === 'Create Draft Job').props.onClick?.();
  elements(tree).find(el => el.type === 'form').props.onSubmit({ preventDefault() {} });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(created.length, 1);
  assert.equal(created[0].target_id, 'baseline');
  assert.equal(created[0].repeat_count, 7);
  assert.ok(!('provider' in created[0]) && !('model_name' in created[0]));
  harness.cleanup();
});

test('test connection shows the backend result and ignores a late answer for another target', async () => {
  const harness = hookHarness();
  const calls = [];
  const { default: Page } = loadSource('../app/jobs/new/page.tsx', {
    react: { ...harness.hooks, useMemo: calculate => calculate() },
    '@/lib/api': {
      getJobOptions: () => Promise.resolve(configOptions),
      getHealth: () => Promise.resolve({ status: 'ok' }),
      getModels: () => Promise.resolve({ ollama_reachable: false, installed_models: [], available_models: [] }),
      checkTarget: target => { const call = deferred(); calls.push({ target, ...call }); return call.promise; }
    },
    '@/lib/apiClient': { API_BASE_URL: 'http://localhost:8000', ApiClientError: class extends Error {} },
    'next/link': { default: () => null },
    'next/navigation': { useRouter: () => ({ push() {} }) }
  });
  harness.render(Page);
  harness.flush();
  await new Promise(resolve => setImmediate(resolve));
  harness.render(Page);
  harness.flush();
  const tree = () => elements(harness.render(Page));
  const button = () => tree().find(el => el.type === 'button' && textOf(el) === 'Test connection');
  const outcome = () => {
    const found = tree().find(el => el.type?.name === 'CheckOutcome');
    return found ? renderToStaticMarkup(found) : '';
  };
  const select = () => elements(tree().find(el => el.type === 'label' && textOf(el).trim().startsWith('Target'))).find(el => el.type === 'select');
  const answer = { ok: true, error_type: null, error: null, latency_ms: 12, output: 'OK', contexts: ['alpha'], tool_calls: null, raw: '{"answer":"OK"}' };

  assert.equal(button().props.type, 'button');
  button().props.onClick();
  assert.match(outcome(), /Testing connection/);
  assert.equal(button().props.disabled, true);
  calls[0].resolve(answer);
  await new Promise(resolve => setImmediate(resolve));
  assert.match(outcome(), /Connection ok.*Latency: 12 ms.*<pre>OK<\/pre>.*Contexts.*alpha.*<summary>Raw response<\/summary>/s);
  assert.doesNotMatch(outcome(), /Tool calls/);

  button().props.onClick();
  select().props.onChange({ target: { value: 'vllm' } });
  assert.equal(outcome(), '');
  select().props.onChange({ target: { value: 'baseline' } });
  calls[1].resolve(answer);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(outcome(), '');

  button().props.onClick();
  calls[2].resolve({ ...answer, ok: false, error_type: 'LLMRequestError', error: 'received HTTP 500', output: null, contexts: null });
  await new Promise(resolve => setImmediate(resolve));
  assert.match(outcome(), /Connection failed.*LLMRequestError: received HTTP 500/s);
  assert.doesNotMatch(outcome(), /Output/);
  harness.cleanup();
});

test('detail shows the server fingerprint and marks a weak one', () => {
  const fingerprint = { server_kind: 'ollama', server_version: '0.17.4', quantization: 'Q8_0', digest: 'baf6a787fdffffff', model_as_sent: 'llama3.2:1b', weak: false };
  assert.match(renderDetail(report, {}, { fingerprint }), /Server: ollama 0\.17\.4 · Q8_0 · digest baf6a787fdff · llama3\.2:1b</);
  assert.match(renderDetail(report, {}, { fingerprint: { server_kind: 'http', model_as_sent: 'rag', weak: true } }),
    /Server: http · rag · weak: the server exposes no build details</);
  assert.doesNotMatch(renderDetail(report), /Server:/);
});
