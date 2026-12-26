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
  await expect(target.locator('option')).toHaveText(['baseline — mock / mock-baseline', 'noisy — mock / mock-noisy', 'support — python / support-bot']);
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

  await page.getByText('Run it again with a change', { exact: true }).click();
  await expect(page.getByRole('combobox', { name: 'Target', exact: true })).toHaveValue('baseline');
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

test('a system prompt is tried on one system: checked, run, changed, and named as the change', async ({ page, request }) => {
  await page.goto('/jobs/new');
  await page.getByRole('combobox', { name: 'Target', exact: true }).selectOption('support');
  await expect(page.getByLabel('System prompt')).toHaveValue('');
  await expect(page.getByLabel('depth')).toHaveValue('1');
  await page.getByRole('checkbox', { name: 'strict' }).check();
  await page.getByRole('button', { name: 'Test connection', exact: true }).click();
  await expect(page.getByText('prompt= depth=1 strict=True', { exact: true })).toBeVisible();
  await page.getByLabel('Test-case limit', { exact: false }).fill('3');
  await page.getByRole('button', { name: 'Create and Run', exact: true }).click();
  await expect(page.getByText('completed', { exact: true })).toBeVisible({ timeout: 30_000 });
  const firstId = new URL(page.url()).searchParams.get('id')!;

  await page.getByText('Run it again with a change', { exact: true }).click();
  await expect(page.getByRole('combobox', { name: 'Target', exact: true })).toHaveValue('support');
  await expect(page.getByRole('checkbox', { name: 'strict' })).toBeChecked();
  await page.getByLabel('System prompt').fill('Answer in one word.\nNever explain.');
  await page.getByLabel('Model version').fill('prompt-2');
  await page.getByRole('button', { name: 'Create Comparable Draft' }).click();
  await expect(page).not.toHaveURL(new RegExp(`id=${firstId}$`));
  const secondId = new URL(page.url()).searchParams.get('id')!;
  expect((await (await request.get(`${api}/evaluation-jobs/${secondId}`)).json()).settings)
    .toEqual({ system_prompt: 'Answer in one word.\nNever explain.', depth: 1, strict: true });
  await page.getByRole('button', { name: 'Run Evaluation', exact: true }).click();
  await page.getByRole('link', { name: 'Compare with Source' }).click({ timeout: 30_000 });
  const changed = page.locator('div', { has: page.getByRole('heading', { name: 'What Changed' }) }).last();
  await expect(changed.getByRole('row')).toHaveCount(3);
  await expect(changed.getByRole('row').nth(1)).toHaveText(/Version label.*n\/a.*prompt-2/);
  await expect(changed.getByRole('row').nth(2)).toHaveText(/System prompt.*not set.*Answer in one word\./);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('the advisor compares two variants of one system', async ({ page }) => {
  await page.goto('/advisor');
  await page.getByRole('combobox', { name: 'Dataset' }).selectOption('curated_realistic_v2');
  await page.getByText('Add a variant with other settings', { exact: true }).click();
  for (const label of ['short', 'long']) {
    await page.getByLabel('Label').fill(label);
    await page.getByLabel('System prompt').fill(`A ${label} prompt.`);
    await page.getByRole('button', { name: 'Add Variant' }).click();
    await expect(page.getByRole('checkbox', { name: `support — python / support-bot · ${label}` })).toBeChecked();
  }
  await page.getByLabel('Case limit (optional)').fill('2');
  await page.getByRole('button', { name: 'Prepare Study' }).click();
  await expect(page.getByText('Starting sends 12 calls')).toBeVisible();
  await expect(page.getByRole('link', { name: 'support · short' })).toBeVisible();
  await page.getByRole('link', { name: 'support · long' }).click();
  await expect(page.locator('code', { hasText: 'A long prompt.' })).toBeVisible();
});

test('the advisor compares two targets and reaches a verdict', async ({ page }) => {
  await page.goto('/advisor');
  await page.getByRole('combobox', { name: 'Dataset' }).selectOption('curated_realistic_v2');
  await page.getByRole('checkbox', { name: 'baseline — mock / mock-baseline' }).check();
  await expect(page.getByRole('button', { name: 'Prepare Study' })).toBeDisabled();
  await page.getByRole('checkbox', { name: 'noisy — mock / mock-noisy' }).check();
  await page.getByRole('button', { name: 'Prepare Study' }).click();
  await expect(page.getByText('Starting sends 180 calls')).toBeVisible();
  await page.getByRole('button', { name: 'Start Study' }).click();
  await expect(page.getByRole('heading', { name: /^(Top group|Not enough evidence|Clear winner)$/ })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole('region', { name: 'Candidate ranking' }).getByRole('row')).toHaveCount(3);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole('link', { name: 'Compare with the leader' }).click();
  await expect(page.getByText('comparable', { exact: true })).toBeVisible();
});

test('the first-run guide runs the demo, marks it done and stays dismissed', async ({ page }) => {
  // Other journeys share this database, so a fresh one is simulated for the first load only.
  let first = true;
  await page.route(`${api}/guide`, async route => {
    const response = await route.fetch();
    const body = await response.json();
    if (first) { body.steps.demo_run = false; body.latest_completed_job_id = null; }
    first = false;
    await route.fulfill({ json: body });
  });
  await page.goto('/jobs');
  const guide = page.getByRole('region', { name: 'First Steps' });
  await guide.getByRole('button', { name: 'Run the demo on a mock model' }).click();
  await expect(page).toHaveURL(/\/jobs\/detail\/\?id=/);
  await expect(page.getByText('completed', { exact: true })).toBeVisible({ timeout: 30_000 });
  await page.goto('/jobs');
  await expect(guide.getByText('Run the demo on a mock model (done)')).toBeVisible();
  await guide.getByRole('button', { name: 'Dismiss' }).click();
  await expect(guide).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Evaluation Jobs' })).toBeVisible();
  await expect(guide).toHaveCount(0);
});
