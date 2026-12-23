import { expect, test } from '@playwright/test';
import { ask, note, ready, upload } from './helpers';

test('keeps more than two files with no expiry', async ({ page }) => {
  await page.goto('/');
  for (const name of ['a.txt', 'b.txt', 'c.txt']) {
    await upload(page, note(name));
    await ready(page, name);
  }
  const files = page.getByRole('region', { name: 'Your files' });
  await expect(files.getByRole('listitem')).toHaveCount(3);
  await expect(files).not.toContainText('Deleted in');
  await expect(page.getByText(/files used/)).toHaveCount(0);
  const chat = await ask(page, 'What is in these files?');
  await expect(chat.getByRole('article', { name: 'AI answer' })).toBeVisible();
});
