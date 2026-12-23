const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');

const loaded = { exports: {} };
new Function('exports', ts.transpileModule(fs.readFileSync(path.join(__dirname, 'connect.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
}).outputText)(loaded.exports);
const { EMPTY_SETUP, configText, setupProblems, telemetryEnv } = loaded.exports;
const api = { ...EMPTY_SETUP, url: 'http://127.0.0.1:9000/ask' };

test('the connection form names what is missing for each kind of system', () => {
  assert.deepEqual(setupProblems(EMPTY_SETUP), ['connect.problem.url']);
  assert.deepEqual(setupProblems(api), []);
  assert.deepEqual(setupProblems({ ...api, body: '{"question": "hi"}' }), ['connect.problem.body']);
  assert.deepEqual(setupProblems({ ...api, id: 'my assistant' }), ['connect.problem.id']);
  assert.deepEqual(setupProblems({ ...api, upstream: '' }), ['connect.problem.upstream']);
  assert.deepEqual(setupProblems({ ...api, upstream: '', recorder: false }), []);
  assert.deepEqual(setupProblems({ ...api, kind: 'model', upstream: '' }), ['connect.problem.model']);
  assert.deepEqual(setupProblems({ ...EMPTY_SETUP, kind: 'python', callable: 'adapter' }), ['connect.problem.callable']);
});

test('a pasted key never reaches the settings text', () => {
  assert.deepEqual(setupProblems({ ...api, keyEnv: 'sk-live-123' }), ['connect.problem.keyEnv']);
  assert.deepEqual(setupProblems({ ...api, url: 'http://user:secret@host/ask' }), ['connect.problem.url']);
  assert.deepEqual(setupProblems({ ...api, url: 'http://host/ask?key=secret' }), ['connect.problem.url']);
});

test('the recorder is written only when chosen and never for a bare model', () => {
  assert.match(configText(api, false), /recorder_upstream: "http:\/\/127\.0\.0\.1:11434"/);
  assert.doesNotMatch(configText({ ...api, recorder: false }, false), /recorder_upstream/);
  assert.doesNotMatch(configText({ ...api, kind: 'model', model: 'm' }, false), /recorder_upstream/);
  assert.doesNotMatch(configText(api, false), /^(version|targets|datasets)/m);
});

test('telemetry is off until chosen, never for a bare model, and its settings touch only traces', () => {
  assert.doesNotMatch(configText(api, false), /telemetry_wait/);
  assert.match(configText({ ...api, telemetry: true }, false), /^    telemetry_wait: 10$/m);
  assert.doesNotMatch(configText({ ...api, kind: 'model', model: 'm', telemetry: true }, false), /telemetry_wait/);
  const env = telemetryEnv('http://127.0.0.1:8000', 'my-assistant').split('\n');
  assert.ok(env.includes('OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:8000/telemetry/my-assistant/v1/traces'));
  assert.ok(env.every(line => /^OTEL_(TRACES_EXPORTER|EXPORTER_OTLP_TRACES_|BSP_)/.test(line)));
});
