import { test, expect, type Page } from '@playwright/test';
import { readFile } from 'node:fs/promises';

const api = 'http://127.0.0.1:18001';
test.use({ baseURL: api });

const FILE = 'category;prompt;expected_answer;oracle_type;id\nнастройки;Какая глубина?;depth=1;exact_match;depth\nнастройки;Строгий режим?;strict=False;regex_match;strict\n';
const upload = (text: string) => ({ name: 'cases.csv', mimeType: 'text/csv', buffer: Buffer.from(text) });
const fits = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const summary = (page: Page, id: string) => page.locator('details.evidence > summary', { has: page.getByText(id, { exact: true }) });

test('a test set goes from a file through a run to a corrected rule, one version at a time', async ({ page, request }, info) => {
  const name = `Поддержка ${info.project.name}`;
  await page.goto('/tests');
  await page.getByLabel('Name').fill(name);
  await expect(page.getByRole('button', { name: 'Create Test Set' })).toBeDisabled();
  await page.getByLabel('File (.jsonl or .csv)').setInputFiles(upload(FILE.replace('exact_match', 'magic')));
  await page.getByRole('button', { name: 'Create Test Set' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Line 2 (id depth): oracle_type' })).toBeVisible();
  await page.getByLabel('File (.jsonl or .csv)').setInputFiles(upload(FILE));
  await page.getByRole('button', { name: 'Create Test Set' }).click();
  await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible();
  await expect(page.getByText('Version 1, cases: 2')).toBeVisible();

  await page.getByRole('button', { name: 'Add a Case' }).click();
  await page.getByRole('textbox', { name: 'Question', exact: true }).fill('Есть ли системный промпт?');
  await page.getByLabel('Expected answer').fill('prompt=');
  await page.getByLabel('Rule', { exact: false }).first().selectOption('regex_match');
  await page.getByLabel('Options (JSON)').fill('{broken');
  await expect(page.getByText('Not saved yet. Added: 1, changed: 0, removed: 0.')).toBeVisible();
  await page.getByRole('button', { name: 'Save as Version 2' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'case-3: Options must be a JSON object' })).toBeVisible();
  await page.getByLabel('Options (JSON)').fill('{}');
  await page.getByLabel('What changed (optional)').fill('one more question');
  expect(await fits(page)).toBe(true);
  await page.getByRole('button', { name: 'Save as Version 2' }).click();
  await expect(page.getByText('Saved as version 2.')).toBeVisible();
  await expect(page.getByText('Version 2, cases: 3')).toBeVisible();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download .jsonl' }).click();
  expect((await readFile(await (await download).path(), 'utf8')).trim().split('\n').map(line => JSON.parse(line).id)).toEqual(['depth', 'strict', 'case-3']);

  await page.getByRole('link', { name: 'Run This Set' }).click();
  await expect(page.getByRole('combobox', { name: 'Dataset preset' })).toHaveValue(`set:${name}`);
  await page.getByRole('combobox', { name: 'Target', exact: true }).selectOption('support');
  await page.getByRole('button', { name: 'Create and Run', exact: true }).click();
  await expect(page.getByText('completed', { exact: true })).toBeVisible({ timeout: 30_000 });

  await page.locator('details.evidence', { hasText: 'depth' }).first().locator('> summary').click();
  await page.getByText('Change how this case is graded').first().click();
  await page.getByLabel('Rule', { exact: false }).first().selectOption('regex_match');
  await page.getByRole('button', { name: 'Try on Saved Answers' }).first().click();
  await page.getByRole('button', { name: 'Save as New Job' }).first().click();
  await expect(page.getByText('Saved answers graded again, without calling the model.', { exact: false })).toBeVisible();
  await page.getByText('Keep these test cases as a test set').click();
  await expect(page.getByLabel('Name')).toHaveValue(name);
  await page.getByRole('button', { name: 'Save Test Set' }).click();
  await expect(page.getByText('Saved as version 3.')).toBeVisible();
  const saved = await (await request.get(`${api}/test-sets/${encodeURIComponent(name)}`)).json();
  expect(saved.cases.map((row: { oracle_type: string }) => row.oracle_type)).toEqual(['regex_match', 'regex_match', 'regex_match']);
  expect(await fits(page)).toBe(true);
});

test('a change based on an old version is refused, and an old version can be brought back', async ({ page, request }, info) => {
  const name = `shared-${info.project.name}`;
  const save = (based_on: number, prompt: string) => request.post(`${api}/test-sets`, { data: { name, based_on,
    cases: [{ id: 'q', category: 'c', prompt, expected_answer: 'x', oracle_type: 'exact_match' }] } });
  expect((await save(0, 'First wording')).status()).toBe(201);
  await page.goto('/tests');
  await page.getByRole('link', { name }).click();
  await summary(page, 'q').click();
  await page.getByRole('textbox', { name: 'Question', exact: true }).fill('My wording');
  expect((await save(1, 'A colleague was faster')).status()).toBe(201);
  await page.getByRole('button', { name: 'Save as Version 2' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Version 2 of' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Question', exact: true })).toHaveValue('My wording');

  await page.goto(`/tests/detail/?name=${name}&version=1`);
  await expect(page.getByText('You are looking at version 1. The newest is version 2.', { exact: false })).toBeVisible();
  await page.getByRole('button', { name: 'Save as Version 3' }).click();
  await expect(page.getByText('Version 3, cases: 1')).toBeVisible();
  await expect(page.getByText('First wording')).toBeVisible();
});
