import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { ask, note, ready, sql, upload } from './helpers';

const pdf = {
  name: 'report.pdf', mimeType: 'application/pdf',
  buffer: readFileSync(new URL('../../fixtures/assessment.pdf', import.meta.url)),
};

test('visitor journey: ask about samples, upload two files, third refused, select, summarize, delete, return', async ({ browser, page }) => {
  await page.goto('/');
  await expect(page.getByRole('region', { name: 'Sample files' })).toContainText('findings.json');
  const chat = await ask(page, 'Which findings are overdue?');
  await page.getByRole('button', { name: 'I understand' }).click();
  const answer = chat.getByRole('article', { name: 'AI answer' });
  await expect(answer).toContainText('Fake answer from the supplied files.');
  await expect(answer.getByRole('table', { name: 'Computed facts' })).toBeVisible();
  await expect(answer.getByRole('link').first()).toBeVisible();

  await page.getByLabel('Upload a file').setInputFiles(pdf);
  await ready(page, 'report.pdf');
  await upload(page, note('notes.txt'));
  await ready(page, 'notes.txt');
  await expect(page.getByText('You have used all 2 file slots')).toBeVisible();
  await expect(page.getByLabel('Upload a file')).toBeDisabled();

  await chat.getByRole('button', { name: 'New chat' }).last().click();
  await expect(chat.getByRole('button', { name: 'New chat' })).toHaveCount(2);
  await page.getByRole('checkbox', { name: 'notes.txt' }).check();
  await chat.getByRole('button', { name: 'Summarize' }).click();
  await expect(chat.getByRole('article', { name: 'AI answer' })).toHaveCount(1);
  await expect(chat).toContainText('Asking about the 1 selected files');

  await page.getByRole('button', { name: 'Delete notes.txt' }).click();
  await page.getByRole('button', { name: 'Yes, delete' }).first().click();
  await expect(page.getByText('notes.txt')).toHaveCount(0);

  await page.reload();
  await expect(page.getByRole('region', { name: 'Your files' })).toContainText('report.pdf');
  // The summary chat used the deleted file and went with it. The sample chat stays.
  await expect(page.getByRole('region', { name: 'Chat' }).getByRole('article', { name: 'AI answer' })).toHaveCount(1);
  await expect(page.getByRole('region', { name: 'Chat' }).getByRole('button', { name: 'Which findings are overdue?', pressed: true })).toHaveCount(1);

  const other = await browser.newContext();
  const stranger = await other.newPage();
  await stranger.goto('/');
  await expect(stranger.getByRole('region', { name: 'Your files' })).not.toContainText('report.pdf');
  await expect(stranger.getByRole('region', { name: 'Chat' }).getByRole('article')).toHaveCount(0);
  await other.close();
});

for (const [width, height] of [[1440, 900], [390, 844]]) {
  test(`pages fit a ${width}x${height} window and show keyboard focus`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto('/');
    const chat = await ask(page, 'Which findings are overdue? '.repeat(8) + 'x'.repeat(80));
    await page.getByRole('button', { name: 'I understand' }).click();
    await expect(chat.getByRole('article', { name: 'AI answer' })).toBeVisible();
    for (const path of ['/', '/findings', '/privacy']) {
      await page.goto(path);
      await expect(page.getByRole('main')).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    }
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => getComputedStyle(document.activeElement!).outlineStyle)).not.toBe('none');
  });
}

test('two browsers cannot see each other files', async ({ browser, page }) => {
  await page.goto('/');
  await upload(page, note('private.txt'));
  await ready(page, 'private.txt');
  const mine = await page.request.get('/api/v1/personal/documents');
  const id = (await mine.json()).items[0].id;
  const other = await browser.newContext();
  const stranger = await other.newPage();
  await stranger.goto('/');
  await expect(stranger.getByText('private.txt')).toHaveCount(0);
  expect((await other.request.get(`/api/v1/personal/documents/${id}`)).status()).toBeGreaterThanOrEqual(401);
  expect((await other.request.get(`/api/v1/personal/documents/${id}/fragments`)).status()).toBeGreaterThanOrEqual(401);
  await other.close();
});

test('an invalid file is refused with a message', async ({ page }) => {
  await page.goto('/');
  await upload(page, { name: 'broken.pdf', mimeType: 'application/pdf', buffer: Buffer.from('not a pdf') });
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Your files' }).getByRole('listitem').filter({ hasText: 'Ready' })).toHaveCount(0);
});

test('a provider outage shows an error and the next question still works', async ({ page }) => {
  await page.goto('/');
  const chat = await ask(page, 'OUTAGE please');
  await page.getByRole('button', { name: 'I understand' }).click();
  await expect(chat.getByRole('alert')).toContainText('Answer generation failed');
  await chat.getByLabel('Ask a question').fill('Which findings are overdue?');
  await chat.getByRole('button', { name: 'Ask', exact: true }).click();
  await expect(chat.getByRole('article', { name: 'AI answer' })).toBeVisible();
});

test('the daily AI budget runs out', async ({ page }) => {
  await page.goto('/');
  await upload(page, note('budget.txt'));
  await ready(page, 'budget.txt');
  const chat = await ask(page, 'First question');
  await expect(chat.getByRole('article', { name: 'AI answer' })).toHaveCount(1);
  await ask(page, 'Second question');
  await expect(chat.getByRole('article', { name: 'AI answer' })).toHaveCount(2);
  await ask(page, 'Third question');
  await expect(chat.getByRole('article', { name: 'AI answer' })).toHaveCount(3);
  await expect(chat.getByText(/daily AI limit is reached/)).toBeVisible();
  await expect(chat.getByRole('button', { name: 'Ask', exact: true })).toBeDisabled();
});

test('an expired file disappears from the list and its text is unreadable', async ({ page }) => {
  await page.goto('/');
  await upload(page, note('expiring.txt'));
  await ready(page, 'expiring.txt');
  const id = (await (await page.request.get('/api/v1/personal/documents')).json()).items[0].id;
  sql("UPDATE documents SET created_at = now() - interval '7 hours', expires_at = now() - interval '1 minute' WHERE filename = 'expiring.txt'");
  await page.reload();
  const files = page.getByRole('region', { name: 'Your files' });
  await expect(files).not.toContainText('expiring.txt');
  expect((await page.request.get(`/api/v1/personal/documents/${id}/fragments`)).status()).toBe(404);
});
