import { expect, test } from '@playwright/test';

test('starts empty with uploads and AI off', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('Uploads are not enabled on this server.')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Sample files' })).toHaveCount(0);
  await expect(page.getByText(/Live AI is not configured/)).toBeVisible();
  await page.goto('/findings');
  await expect(page.getByRole('heading', { name: 'Findings' })).toBeVisible();
});
