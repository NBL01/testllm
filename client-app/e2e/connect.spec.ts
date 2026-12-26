import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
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
  await page.getByText('Keep it in a file instead, for CI or git').click();
  await page.getByLabel(/^Request/).fill('{"q": "{{prompt}}", "note": "it\'s: #1", "session": "{{session_id}}", "top_k": "{{top_k}}"}');
  await page.getByLabel(/^Default for top_k/).fill('5');
  await page.getByLabel(/^Sources field/).fill('data.sources');
  await page.getByLabel(/^Tool calls field/).fill('usedTools');
  await page.getByRole('checkbox', { name: 'My system leaves these fields out' }).check();
  await page.getByLabel(/^Key/).fill('sk-typed');
  await page.getByLabel(/^Header that carries the key/).fill('X-API-Key');
  await expect(page.getByLabel('Recorder address', { exact: true })).toHaveCount(0);
  await page.getByRole('checkbox', { name: 'Recorder' }).check();
  await expect(yaml).not.toContainText('sk-typed');
  expect(loadTargets((await yaml.textContent())!)[0]).toMatchObject({ id: 'my-assistant', provider: 'http', settings: { top_k: 5 },
    recorder_upstream: 'http://127.0.0.1:11434', http: { url: 'http://127.0.0.1:9000/ask', auth: { type: 'api_key', header: 'X-API-Key', token_env: 'MY_ASSISTANT_KEY' },
      body: { q: '{{prompt}}', note: "it's: #1", session: '{{session_id}}', top_k: '{{top_k}}' }, response: { output: 'answer', contexts: 'data.sources', tool_calls: 'usedTools', missing_is_empty: true } } });
  await expect(page.getByLabel('Recorder address', { exact: true })).toHaveText('http://127.0.0.1:18000/recorder/my-assistant');

  await page.getByRole('checkbox', { name: 'Recorder' }).uncheck();
  await expect(page.getByLabel('Recorder address', { exact: true })).toHaveCount(0);
  await page.getByRole('checkbox', { name: 'Telemetry' }).check();
  await expect(page.getByLabel('Telemetry settings', { exact: true })).toContainText('OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:18000/telemetry/my-assistant/v1/traces');
  expect(loadTargets((await yaml.textContent())!)[0]).toMatchObject({ recorder_upstream: null, telemetry_wait: 10 });

  await page.getByRole('radio', { name: 'Only from Python' }).check();
  await page.getByLabel(/^Function/).fill('my_adapter:answer');
  expect(loadTargets((await yaml.textContent())!)[0]).toMatchObject({ provider: 'python', recorder_upstream: null, telemetry_wait: 10 });

  await page.getByRole('radio', { name: 'A model server (OpenAI-style)' }).check();
  await expect(page.getByRole('checkbox', { name: 'Recorder' })).toBeDisabled();
  await expect(page.getByRole('checkbox', { name: 'Telemetry' })).toBeDisabled();
  await page.getByLabel(/^Model name/).fill('llama');
  await page.getByLabel(/^Address/).fill('http://127.0.0.1:8001/v1');
  expect(loadTargets((await yaml.textContent())!)[0]).toMatchObject({ provider: 'openai_compatible', model: 'llama', api_key_env: 'MY_ASSISTANT_KEY', telemetry_wait: null });
  for (const language of ['EN', 'RU']) {
    await page.getByRole('button', { name: language, exact: true }).click();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  }
});

test('a configured system is checked with the chosen question and shows what arrived', async ({ page }) => {
  await page.goto(`${configured}/connect`);
  await page.getByLabel(/^Address/).fill('http://127.0.0.1:9000/ask');
  await page.getByText('Keep it in a file instead, for CI or git').click();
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

test('a connection is saved in the app, checked, run, changed and deleted', async ({ page, request }, testInfo) => {
  const name = `bot-${testInfo.project.name}`;
  const keys: (string | undefined)[] = [];
  const bot = createServer((asked, response) => {
    keys.push(asked.headers.authorization);
    asked.resume().on('end', () => response.setHeader('Content-Type', 'application/json').end('{"answer": "4", "docs": []}'));
  });
  await new Promise<void>(resolve => bot.listen(0, '127.0.0.1', resolve));
  const address = `http://127.0.0.1:${(bot.address() as AddressInfo).port}`;
  try {
    await page.goto('/connect');
    await page.getByLabel(/^Name/).fill(name);
    await page.getByLabel(/^Address/).fill(`${address}/ask`);
    await page.getByLabel(/^Request/).fill('{"q": "{{prompt}}", "top_k": "{{top_k}}"}');
    await page.getByLabel(/^Default for top_k/).fill('5');
    await page.getByLabel(/^Key/).fill('sk-e2e');
    await page.getByRole('button', { name: 'Save Connection', exact: true }).click();
    await expect(page.getByRole('status').filter({ hasText: `${name} is saved.` })).toBeVisible();
    await expect(page.getByLabel(/^Key/)).toHaveValue('');
    await expect(page.getByRole('combobox', { name: 'Target', exact: true })).toHaveValue(name);
    await page.getByRole('button', { name: 'Test connection', exact: true }).click();
    await expect(page.getByText('Connection ok', { exact: true })).toBeVisible();

    await page.goto('/jobs/new');
    const target = page.getByRole('combobox', { name: 'Target', exact: true });
    await target.selectOption('Built-in models');
    await expect(page.getByRole('combobox', { name: 'Provider', exact: true })).toHaveValue('mock');
    await target.selectOption(name);
    await expect(page.getByLabel('top_k')).toHaveValue('5');
    await page.getByLabel('Test-case limit', { exact: false }).fill('2');
    await page.getByRole('button', { name: 'Create and Run', exact: true }).click();
    await expect(page.getByText('completed', { exact: true })).toBeVisible({ timeout: 30_000 });
    expect(new Set(keys)).toEqual(new Set(['Bearer sk-e2e']));
    await page.getByText('Run it again with a change', { exact: true }).click();
    await expect(page.getByRole('combobox', { name: 'Target', exact: true })).toHaveValue(name);
    await page.getByRole('combobox', { name: 'Target', exact: true }).selectOption('Built-in models');
    await expect(page.getByLabel('Model', { exact: true })).toBeVisible();

    await page.goto('/connect');
    await page.getByRole('button', { name: `Edit: ${name}` }).click();
    await expect(page.getByLabel(/^Request/)).toHaveValue('{"q":"{{prompt}}","top_k":"{{top_k}}"}');
    await page.getByLabel(/^Address/).fill('http://127.0.0.1:1/ask');
    await page.getByRole('button', { name: 'Save Connection', exact: true }).click();
    await expect(page.getByRole('alert').filter({ hasText: 'enter the key again' })).toBeVisible();
    await page.getByLabel(/^Address/).fill(`${address}/v2`);
    await page.getByRole('button', { name: 'Save Connection', exact: true }).click();
    await expect(page.getByRole('list').getByText(`${address}/v2 · key saved`)).toBeVisible();

    page.on('dialog', dialog => void dialog.accept());
    await page.getByRole('button', { name: `Delete: ${name}` }).click();
    await expect(page.getByRole('status').filter({ hasText: `${name} is deleted.` })).toBeVisible();
    await expect(page.getByRole('button', { name: `Edit: ${name}` })).toHaveCount(0);
  } finally {
    await request.delete(`/connections/${name}`);
    bot.close();
  }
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
