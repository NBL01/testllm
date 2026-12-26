const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');

const loaded = { exports: {} };
new Function('exports', ts.transpileModule(fs.readFileSync(path.join(__dirname, 'connect.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
}).outputText)(loaded.exports);
const { EMPTY_SETUP, configText: write, keyVariable, settingSlots, setupOf, setupProblems, telemetryEnv } = loaded.exports;
const configText = setup => write(setup, !!setup.key, false);
const api = { ...EMPTY_SETUP, url: 'http://127.0.0.1:9000/ask' };

test('the connection form names what is missing for each kind of system', () => {
  assert.deepEqual(setupProblems(EMPTY_SETUP), ['connect.problem.url']);
  assert.deepEqual(setupProblems(api), []);
  assert.deepEqual(setupProblems({ ...api, body: '{"question": "hi"}' }), ['connect.problem.body']);
  assert.deepEqual(setupProblems({ ...api, id: 'my assistant' }), ['connect.problem.id']);
  assert.deepEqual(setupProblems({ ...api, upstream: '', recorder: true }), ['connect.problem.upstream']);
  assert.deepEqual(setupProblems({ ...api, upstream: '' }), []);
  assert.deepEqual(setupProblems({ ...api, kind: 'model', upstream: '' }), ['connect.problem.model']);
  assert.deepEqual(setupProblems({ ...EMPTY_SETUP, kind: 'python', callable: 'adapter' }), ['connect.problem.callable']);
});

test('a key never reaches the settings text', () => {
  assert.doesNotMatch(write({ ...api, key: 'sk-live-123', keyHeader: 'X-API-Key' }, true, true), /sk-live/);
  assert.deepEqual(setupProblems({ ...api, keyHeader: 'X-Key: secret' }), ['connect.problem.keyHeader']);
  assert.deepEqual(setupProblems({ ...api, url: 'http://user:secret@host/ask' }), ['connect.problem.url']);
  assert.deepEqual(setupProblems({ ...api, url: 'http://host/ask?key=secret' }), ['connect.problem.url']);
  assert.deepEqual(['my-assistant', 'Bot.v2', '7b'].map(keyVariable), ['MY_ASSISTANT_KEY', 'BOT_V2_KEY', '_7B_KEY']);
});

test('the recorder is written only when chosen and never for a bare model', () => {
  assert.match(configText({ ...api, recorder: true }), /recorder_upstream: "http:\/\/127\.0\.0\.1:11434"/);
  assert.doesNotMatch(configText(api), /recorder_upstream/);
  assert.doesNotMatch(configText({ ...api, recorder: true, kind: 'model', model: 'm' }), /recorder_upstream/);
  assert.doesNotMatch(configText(api), /^(version|targets|datasets)/m);
});

test('a slot the tester does not fill itself becomes a setting with the typed default', () => {
  const setup = { ...api, body: '{"q": "{{prompt}}", "k": "{{top_k}}", "s": "{{session_id}}", "t": "{{temperature}}", "note": "{{style}} {{top_k}}"}',
    defaults: { top_k: '5', style: 'short: yes', gone: 'x' } };
  assert.deepEqual(settingSlots(setup), ['top_k', 'style']);
  assert.match(configText(setup), /^    settings: \{top_k: 5, style: "short: yes"\}$/m);
  assert.doesNotMatch(configText(api), /settings:/);
  assert.deepEqual(settingSlots({ ...setup, kind: 'python' }), []);
});

test('sources and tool calls are read, and a missing list means none only when the user says so', () => {
  const setup = { ...api, sources: 'docs', tools: 'usedTools' };
  assert.match(configText(setup), /contexts: "docs"\n        tool_calls: "usedTools"\n$/);
  assert.match(configText({ ...setup, missingIsEmpty: true }), /missing_is_empty: true/);
  assert.doesNotMatch(configText({ ...api, missingIsEmpty: true }), /missing_is_empty/);
});

test('a key travels as a bearer token unless a header is named', () => {
  assert.match(configText({ ...api, key: 'k' }), /type: bearer\n        token_env: MY_ASSISTANT_KEY/);
  assert.match(configText({ ...api, key: 'k', keyHeader: 'X-API-Key' }), /type: api_key\n        header: "X-API-Key"\n        token_env: MY_ASSISTANT_KEY/);
});

test('telemetry is off until chosen, never for a bare model, and its settings touch only traces', () => {
  assert.doesNotMatch(configText(api), /telemetry_wait/);
  assert.match(configText({ ...api, telemetry: true }), /^    telemetry_wait: 10$/m);
  assert.doesNotMatch(configText({ ...api, kind: 'model', model: 'm', telemetry: true }), /telemetry_wait/);
  const env = telemetryEnv('http://127.0.0.1:8000', 'my-assistant').split('\n');
  assert.ok(env.includes('OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:8000/telemetry/my-assistant/v1/traces'));
  assert.ok(env.every(line => /^OTEL_(TRACES_EXPORTER|EXPORTER_OTLP_TRACES_|BSP_)/.test(line)));
});

test('a saved connection opens in the form as it was typed, without its key', () => {
  const http = { url: api.url, body: { q: '{{prompt}}', k: '{{top_k}}' }, auth: { type: 'api_key', header: 'X-API-Key' },
    response: { output: 'data.answer', contexts: 'docs', missing_is_empty: true } };
  const setup = setupOf({ definition: { id: 'bot', provider: 'http', model: 'bot', settings: { top_k: 5 }, telemetry_wait: 10, http }, has_key: true });
  assert.deepEqual(setup, { ...EMPTY_SETUP, id: 'bot', url: api.url, body: '{"q":"{{prompt}}","k":"{{top_k}}"}', answer: 'data.answer', sources: 'docs',
    missingIsEmpty: true, keyHeader: 'X-API-Key', defaults: { top_k: '5' }, telemetry: true });
  const model = setupOf({ definition: { id: 'm', provider: 'openai_compatible', model: 'llama', base_url: 'http://127.0.0.1:8001/v1' }, has_key: false });
  assert.deepEqual([model.kind, model.model, model.url, model.key], ['model', 'llama', 'http://127.0.0.1:8001/v1', '']);
  assert.equal(setupOf({ definition: { id: 'p', provider: 'python', model: 'p', python: { callable: 'a:b' } }, has_key: false }).callable, 'a:b');
});
