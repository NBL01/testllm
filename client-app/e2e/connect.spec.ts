import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

const root = path.resolve(__dirname, '../..');
const configured = 'http://127.0.0.1:18001';

/** The server's own loader judges the text the page wrote. */
function loadTargets(yaml: string) {
  const directory = mkdtempSync(path.join(tmpdir(), 'connect-e2e-'));
  try {
    writeFileSync(path.join(directory, 'llmrel.yaml'), yaml);
    writeFileSync(path.join(directory, 'my_adapter.py'), 'def answer(prompt):\n    return prompt\n');
    return JSON.parse(execFileSync(path.join(root, '.venv/bin/python'), ['-c',
      'import json,sys\nfrom llm_reliability_analytics.ingestion.config_loader import load_config\nprint(json.dumps([t.model_dump(mode="json") for t in load_config(sys.argv[1]).targets]))',
      path.join(directory, 'llmrel.yaml')], { env: { ...process.env, PYTHONPATH: path.join(root, 'src') }, encoding: 'utf8' }));
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

test('the connection page writes settings the server accepts for every kind of system', async ({ page }) => {
  await page.goto('/connect');
  const yaml = page.getByLabel('llmrel.yaml', { exact: true });
  await expect(yaml).toHaveCount(0);
  await page.getByLabel(/^Address/).fill('http://127.0.0.1:9000/ask');
  await page.getByLabel(/^Request/).fill('{"q": "{{prompt}}", "note": "it\'s: #1", "session": "{{session_id}}", "top_k": "{{top_k}}"}');
  await page.getByLabel(/^Default for top_k/).fill('5');
  await page.getByLabel(/^Sources field/).fill('data.sources');
  await page.getByLabel(/^Tool calls field/).fill('usedTools');
  await page.getByRole('checkbox', { name: 'My system leaves these fields out' }).check();
  await page.getByLabel(/^Name of the key variable/).fill('MY_KEY');
  await page.getByLabel(/^Header that carries the key/).fill('X-API-Key');
  await expect(page.getByLabel('Recorder address', { exact: true })).toHaveCount(0);
  await page.getByRole('checkbox', { name: 'Recorder' }).check();
  expect(loadTargets(await yaml.innerText())[0]).toMatchObject({ id: 'my-assistant', provider: 'http', settings: { top_k: 5 },
    recorder_upstream: 'http://127.0.0.1:11434', http: { url: 'http://127.0.0.1:9000/ask', auth: { type: 'api_key', header: 'X-API-Key', token_env: 'MY_KEY' },
      body: { q: '{{prompt}}', note: "it's: #1", session: '{{session_id}}', top_k: '{{top_k}}' }, response: { output: 'answer', contexts: 'data.sources', tool_calls: 'usedTools', missing_is_empty: true } } });
  await expect(page.getByLabel('Recorder address', { exact: true })).toHaveText('http://127.0.0.1:18000/recorder/my-assistant');

  await page.getByRole('checkbox', { name: 'Recorder' }).uncheck();
  await expect(page.getByLabel('Recorder address', { exact: true })).toHaveCount(0);
  await page.getByRole('checkbox', { name: 'Telemetry' }).check();
  await expect(page.getByLabel('Telemetry settings', { exact: true })).toContainText('OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:18000/telemetry/my-assistant/v1/traces');
  expect(loadTargets(await yaml.innerText())[0]).toMatchObject({ recorder_upstream: null, telemetry_wait: 10 });

  await page.getByRole('radio', { name: 'Only from Python' }).check();
  await page.getByLabel(/^Function/).fill('my_adapter:answer');
  expect(loadTargets(await yaml.innerText())[0]).toMatchObject({ provider: 'python', recorder_upstream: null, telemetry_wait: 10 });

  await page.getByRole('radio', { name: 'A model server (OpenAI-style)' }).check();
  await expect(page.getByRole('checkbox', { name: 'Recorder' })).toBeDisabled();
  await expect(page.getByRole('checkbox', { name: 'Telemetry' })).toBeDisabled();
  await page.getByLabel(/^Model name/).fill('llama');
  await page.getByLabel(/^Address/).fill('http://127.0.0.1:8001/v1');
  expect(loadTargets(await yaml.innerText())[0]).toMatchObject({ provider: 'openai_compatible', model: 'llama', api_key_env: 'MY_KEY', telemetry_wait: null });
  for (const language of ['EN', 'RU']) {
    await page.getByRole('button', { name: language, exact: true }).click();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  }
});

test('a configured system is checked with the chosen question and shows what arrived', async ({ page }) => {
  await page.goto(`${configured}/connect`);
  await page.getByLabel(/^Address/).fill('http://127.0.0.1:9000/ask');
  await expect(page.getByLabel('llmrel.yaml', { exact: true })).not.toContainText('targets:');
  await page.getByLabel(/^Test question/).fill('What is 2 + 2?');
  const sent = page.waitForRequest(request => request.url().endsWith('/check'));
  await page.getByRole('button', { name: 'Test connection', exact: true }).click();
  expect((await sent).postDataJSON()).toEqual({ prompt: 'What is 2 + 2?' });
  const seen = page.getByRole('list', { name: 'What arrived' });
  await expect(seen).toContainText('Answer received');
  await expect(seen).toContainText('Model calls recorder not set up');
  await expect(seen).toContainText('Telemetry spans telemetry not set up');
});

test('the first start opens the connection page and later starts open the jobs', async ({ page }) => {
  let steps = { configure_target: false, demo_run: false, real_run: false };
  await page.route('**/guide', route => route.fulfill({ json: { dismissed: true, steps } }));
  await page.goto('/');
  await expect(page).toHaveURL(/\/connect\/$/);
  steps = { ...steps, demo_run: true };
  await page.goto('/');
  await expect(page).toHaveURL(/\/jobs\/$/);
});
