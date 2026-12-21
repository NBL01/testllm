import { test, expect } from '@playwright/test';

// Target mode: the second server (18001) runs with a temp llmrel.yaml, see e2e/server.cjs.
const api = 'http://127.0.0.1:18001';
test.use({ baseURL: api });

test('configured targets drive the form, the job page and a comparable second run', async ({ page, request }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route(`${api}/models`, route => route.fulfill({ status: 404, json: { detail: 'Not Found' } }));

  await page.goto('/jobs/new');
  const target = page.getByRole('combobox', { name: 'Target', exact: true });
  await expect(target).toHaveValue('baseline');
  await expect(target.locator('option')).toHaveText(['baseline — mock / mock-baseline', 'noisy — mock / mock-noisy']);
  await expect(page.getByRole('combobox', { name: 'Provider', exact: true })).toHaveCount(0);
  await expect(page.getByRole('combobox', { name: 'Model name', exact: true })).toHaveCount(0);
  await expect(page.getByRole('spinbutton', { name: 'Repeat count' })).toHaveValue('2');
  await page.getByRole('combobox', { name: 'Dataset preset', exact: true }).selectOption('sample_test_cases.jsonl');
  await page.getByLabel('Test-case limit', { exact: false }).fill('3');

  await page.getByRole('button', { name: 'Test connection', exact: true }).click();
  await expect(page.getByText('Connection ok', { exact: true })).toBeVisible();
  await expect(page.getByText('Raw response', { exact: true })).toHaveCount(0);

  const posted = page.waitForRequest(item => item.url() === `${api}/evaluation-jobs` && item.method() === 'POST');
  await page.getByRole('button', { name: 'Create and Run', exact: true }).click();
  const body = (await posted).postDataJSON();
  expect(body).toMatchObject({ target_id: 'baseline', repeat_count: 2 });
  expect(body).not.toHaveProperty('provider');
  expect(body).not.toHaveProperty('model_name');
  await expect(page).toHaveURL(/\/jobs\/detail\/\?id=[^&]+$/);
  const firstId = new URL(page.url()).searchParams.get('id')!;
  await expect(page.getByText('completed', { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText('mock / mock-baseline · target baseline')).toBeVisible();

  await page.getByText('Run the same evaluation with another target', { exact: true }).click();
  await page.getByRole('combobox', { name: 'Target', exact: true }).selectOption('noisy');
  await page.getByRole('button', { name: 'Create Comparable Draft' }).click();
  await expect(page).not.toHaveURL(new RegExp(`id=${firstId}$`));
  const secondId = new URL(page.url()).searchParams.get('id')!;
  await expect(page.getByText('mock / mock-noisy · target noisy')).toBeVisible();
  await page.getByRole('button', { name: 'Run Evaluation', exact: true }).click();
  await expect(page.getByText('completed', { exact: true })).toBeVisible({ timeout: 30_000 });

  const [first, second] = await Promise.all([firstId, secondId].map(async id => (await request.get(`${api}/evaluation-jobs/${id}`)).json()));
  expect(second.source_job_id).toBe(firstId);
  expect(second.dataset_sha256).toBe(first.dataset_sha256);
  expect([first.target_id, second.target_id]).toEqual(['baseline', 'noisy']);

  await page.goto(`/compare/?baseline=${firstId}&candidate=${secondId}`);
  await expect(page.getByText('comparable', { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test('a server refusal on create shows its reason in the form error display', async ({ page }) => {
  await page.route(`${api}/models`, route => route.fulfill({ status: 404, json: { detail: 'Not Found' } }));
  await page.goto('/jobs/new');
  await expect(page.getByRole('combobox', { name: 'Target', exact: true })).toHaveValue('baseline');
  await page.getByRole('combobox', { name: 'Dataset source', exact: true }).selectOption('custom');
  await page.getByPlaceholder('data/raw/my_test_cases.jsonl').fill('data/raw/does_not_exist.jsonl');
  await page.getByRole('button', { name: 'Create Draft Job', exact: true }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Input file not found: data/raw/does_not_exist.jsonl' })).toBeVisible();
});
