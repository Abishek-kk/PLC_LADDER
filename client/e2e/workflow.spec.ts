import { test, expect, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const FIX = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../server/test/fixtures');

/** Records every request that leaves the local machine. */
function trackExternal(page: Page): string[] {
  const external: string[] = [];
  page.on('request', (r) => {
    const u = new URL(r.url());
    if (!['127.0.0.1', 'localhost'].includes(u.hostname) && !['data:', 'blob:'].includes(u.protocol)) external.push(r.url());
  });
  return external;
}

async function createProject(page: Page, name: string, method: 'Record voice' | 'Upload audio' | 'Type instruction' = 'Type instruction') {
  await page.goto('/new');
  await page.getByLabel('Project name *').fill(name);
  await page.getByLabel('Machine name').fill('E2E conveyor');
  await page.getByText(method, { exact: true }).click();
  await page.getByRole('button', { name: 'Create project' }).click();
  await expect(page.getByTestId('current-project')).toHaveText(name);
}

async function confirmAnalysis(page: Page) {
  await expect(page.getByTestId('elements-table')).toBeVisible();
  // Accept any interpretation that requires explicit confirmation.
  for (const box of await page.locator('[data-testid^="accept-"]').all()) await box.check();
  await page.getByTestId('confirm').click();
  // Generation either opens the editor directly or first lists warnings to review.
  const openBtn = page.getByRole('button', { name: 'Open ladder editor' });
  await expect(openBtn.or(page.getByTestId('ladder-canvas'))).toBeVisible();
  if (await openBtn.isVisible()) await openBtn.click();
  await expect(page).toHaveURL(/\/ladder$/);
  await expect(page.getByTestId('ladder-canvas').locator('svg')).toBeVisible();
}

test('navigation, local status and no external requests', async ({ page }) => {
  const external = trackExternal(page);
  await page.goto('/');
  for (const item of ['Dashboard', 'New Project', 'Voice Input', 'Instruction Analysis', 'PLC Logic Builder', 'Ladder Editor', 'PLC Code Editor', 'Logic Validator', 'I/O Configuration', 'My Projects', 'Documentation', 'Settings']) {
    await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: item, exact: true })).toBeVisible();
  }
  await page.getByTestId('system-indicator').click();
  await expect(page.getByText('Connected')).toBeVisible();
  await page.goto('/settings');
  await expect(page.getByText('Ready for offline transcription')).toBeVisible();
  await page.goto('/docs');
  await page.getByRole('tab', { name: 'Supported instructions' }).click();
  await expect(page.getByText('Planned').first()).toBeVisible();
  expect(external).toEqual([]);
});

test('typed instruction → analysis → ladder, code, validation and .st download from one IR', async ({ page }) => {
  const external = trackExternal(page);
  await createProject(page, 'E2E Typed Start Stop');
  await expect(page).toHaveURL(/\/voice\?tab=text/);
  await page.getByTestId('text-instruction').fill('When the start button is pressed, turn on the conveyor motor. When the stop button is pressed, turn off the conveyor motor.');
  await page.getByTestId('text-continue').click();
  await expect(page).toHaveURL(/\/analysis$/);
  await expect(page.getByTestId('entities-table')).toContainText('START_BUTTON');
  await expect(page.getByTestId('entities-table')).toContainText('CONVEYOR_MOTOR');
  await confirmAnalysis(page);

  const svg = page.getByTestId('ladder-canvas').locator('svg');
  await expect(svg).toContainText('START_BUTTON');
  await expect(svg).toContainText('STOP_BUTTON');
  await expect(svg).toContainText('CONVEYOR_MOTOR');

  await page.getByRole('link', { name: 'PLC Code Editor' }).click();
  const code = page.getByTestId('st-code');
  await expect(code).toContainText('CONVEYOR_MOTOR := (START_BUTTON OR CONVEYOR_MOTOR) AND NOT STOP_BUTTON;');
  await expect(page.getByTestId('consistency')).toContainText('consistent');

  const [download] = await Promise.all([page.waitForEvent('download'), page.getByTestId('download-st').click()]);
  expect(download.suggestedFilename()).toMatch(/\.st$/);
  const body = fs.readFileSync((await download.path())!, 'utf8');
  expect(body).toContain('PROGRAM MAIN');
  expect(body).toContain('CONVEYOR_MOTOR := (START_BUTTON OR CONVEYOR_MOTOR) AND NOT STOP_BUTTON;');

  await page.getByRole('link', { name: 'Logic Validator' }).click();
  await expect(page.getByText('Static validation does not prove the machine is safe')).toBeVisible();
  await expect(page.getByTestId('validation-table').or(page.getByText('No validation messages.'))).toBeVisible();
  expect(external).toEqual([]);
});

test('ambiguous or unsupported instructions ask for clarification and block generation', async ({ page }) => {
  await createProject(page, 'E2E Clarification');
  await page.getByTestId('text-instruction').fill('Turn on the motor. Control the temperature with PID.');
  await page.getByTestId('text-continue').click();
  await expect(page.getByTestId('issues')).toBeVisible();
  await expect(page.getByTestId('confirm')).toBeDisabled();
});

test('simulation: start/stop seal-in behaves with scan-cycle semantics', async ({ page }) => {
  await createProject(page, 'E2E Simulation');
  await page.getByTestId('text-instruction').fill('When the start button is pressed, turn on the conveyor motor. When the stop button is pressed, turn off the conveyor motor.');
  await page.getByTestId('text-continue').click();
  await confirmAnalysis(page);
  await page.getByTestId('sim-toggle').click();
  await expect(page.getByText('Not connected to any PLC or physical I/O', { exact: false })).toBeVisible();
  const motor = page.getByTestId('sim-out-CONVEYOR_MOTOR');
  await expect(motor).toContainText('OFF');
  await page.getByTestId('sim-in-START_BUTTON').click(); // press
  await expect(motor).toContainText('ON');
  await page.getByTestId('sim-in-START_BUTTON').click(); // release: seal-in holds
  await expect(motor).toContainText('ON');
  await page.getByTestId('sim-in-STOP_BUTTON').click();
  await expect(motor).toContainText('OFF');
});

test('ladder editor: build a rung manually, undo/redo, code follows the diagram', async ({ page }) => {
  await createProject(page, 'E2E Manual Ladder');
  await page.getByRole('link', { name: 'Ladder Editor' }).click();
  await page.getByRole('button', { name: 'Start an empty program' }).click();
  await page.getByTestId('add-rung').first().click();

  await page.getByTestId('lib-NO').click();
  await page.getByLabel('New tag name').fill('START_PB');
  await page.getByTestId('element-dialog-ok').click();

  await page.getByTestId('lib-OUT').click();
  await page.getByLabel('New tag name').fill('RUN_LAMP');
  await page.getByTestId('element-dialog-ok').click();

  const svg = page.getByTestId('ladder-canvas').locator('svg');
  await expect(svg).toContainText('START_PB');
  await expect(svg).toContainText('RUN_LAMP');

  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(svg).not.toContainText('RUN_LAMP');
  await page.getByRole('button', { name: 'Redo' }).click();
  await expect(svg).toContainText('RUN_LAMP');

  await expect(page.getByTestId('save-state')).toContainText('Saved', { timeout: 10_000 });
  await page.getByRole('link', { name: 'PLC Code Editor' }).click();
  await expect(page.getByTestId('st-code')).toContainText('RUN_LAMP := START_PB;');

  // Reload: the project and its logic are restored from the local database.
  await page.reload();
  await expect(page.getByTestId('st-code')).toContainText('RUN_LAMP := START_PB;');
});

test('voice recording: record, pause, resume, stop, play back, transcribe offline, edit', async ({ page }) => {
  await createProject(page, 'E2E Recording', 'Record voice');
  await expect(page).toHaveURL(/\/voice\?tab=record/);
  await page.getByTestId('rec-start').click();
  await expect(page.getByTestId('rec-pause')).toBeVisible();
  await page.waitForTimeout(2500);
  await page.getByTestId('rec-pause').click();
  const pausedAt = await page.getByTestId('rec-time').textContent();
  await page.waitForTimeout(1200);
  await expect(page.getByTestId('rec-time')).toHaveText(pausedAt!);
  await page.getByTestId('rec-resume').click();
  await page.waitForTimeout(9000);
  await page.getByTestId('rec-stop').click();
  await expect(page.getByTestId('rec-playback')).toBeVisible();
  await page.getByTestId('rec-submit').click();
  await expect(page.getByTestId('transcription-result')).toBeVisible({ timeout: 90_000 });
  await expect(page.getByTestId('recognized-text')).toContainText(/conveyor|motor|button/);

  const edit = page.getByTestId('transcription-edit');
  await edit.fill('When the start button is pressed, turn on the conveyor motor. When the stop button is pressed, turn off the conveyor motor.');
  const review = page.getByTestId('confirm-review');
  if (await review.isVisible()) await review.check();
  await page.getByTestId('use-transcription').click();
  await expect(page).toHaveURL(/\/analysis$/);
  await expect(page.getByTestId('analysis-text')).toHaveValue(/turn on the conveyor motor/);
});

test('audio upload: unsupported file is rejected, MP3 goes through the same pipeline', async ({ page }) => {
  await createProject(page, 'E2E Upload', 'Upload audio');
  await page.getByTestId('upload-input').setInputFiles(path.join(FIX, 'notes.txt'));
  await expect(page.getByText('is not a supported audio format')).toBeVisible();
  await page.getByTestId('upload-input').setInputFiles(path.join(FIX, 'start_stop.mp3'));
  await expect(page.getByText('start_stop.mp3')).toBeVisible();
  await page.getByTestId('upload-submit').click();
  await expect(page.getByTestId('transcription-result')).toBeVisible({ timeout: 90_000 });
  await expect(page.getByTestId('recognized-text')).toContainText('start button');
});

test('projects: search, duplicate, history restore and delete', async ({ page }) => {
  await createProject(page, 'E2E Manage Me');
  await page.goto('/projects');
  await page.getByLabel('Search projects').fill('Manage Me');
  const table = page.getByTestId('projects-table');
  await expect(table).toContainText('E2E Manage Me');
  await page.getByRole('button', { name: 'Duplicate E2E Manage Me' }).click();
  await expect(table).toContainText('Copy of E2E Manage Me');

  await page.getByRole('button', { name: 'History of E2E Manage Me' }).first().click();
  await expect(page.getByRole('dialog')).toContainText('Project created');
  await page.getByRole('dialog').getByRole('button', { name: 'Restore' }).last().click();
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm restore' }).click();
  await expect(page.getByRole('dialog')).toContainText('Restored version 1');
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: 'Delete Copy of E2E Manage Me' }).click();
  await page.getByTestId('confirm-delete').click();
  await expect(table).not.toContainText('Copy of E2E Manage Me');
});
