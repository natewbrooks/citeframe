import { execFileSync } from 'node:child_process';
import { expect, type Page } from '@playwright/test';

/** A text file whose bytes differ by name, since identical uploads count as duplicates. */
export const note = (name: string) => ({
  name, mimeType: 'text/plain', buffer: Buffer.from(`${name} patch window notes for the test host. `.repeat(10)),
});

/** Runs SQL as the database owner in the running stack. */
export function sql(statement: string) {
  execFileSync('docker', [
    'compose', '-f', '../docker-compose.prod.yml', 'exec', '-T', 'database',
    'psql', '-U', 'citeframe_owner', '-d', 'citeframe', '-c', statement,
  ]);
}

/** Uploads through the file input, accepting the privacy notice when it appears. */
export async function upload(page: Page, file: ReturnType<typeof note>) {
  await page.getByLabel('Upload a file').setInputFiles(file);
  const accept = page.getByRole('button', { name: 'I understand' });
  if (await accept.isVisible({ timeout: 1500 }).catch(() => false)) await accept.click();
}

export async function ready(page: Page, name: string) {
  await expect(page.getByRole('listitem').filter({ hasText: name })).toContainText('Ready', { timeout: 15_000 });
}

export async function ask(page: Page, text: string) {
  const chat = page.getByRole('region', { name: 'Chat' });
  await chat.getByLabel('Ask a question').fill(text);
  await chat.getByRole('button', { name: 'Ask', exact: true }).click();
  return chat;
}
