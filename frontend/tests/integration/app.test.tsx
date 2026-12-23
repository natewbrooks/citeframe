import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { MemoryRouter } from 'react-router';
import { afterAll, afterEach, beforeAll, expect, test } from 'vitest';
import type { Capabilities } from '../../src/api/client';
import { App } from '../../src/App';
import { makeStore } from '../../src/store';
import { demo } from '../fixtures';

const selfHosted: Capabilities = {
  ...demo, deployment_mode: 'self_hosted', is_demo: false, max_documents_per_user: null,
  document_retention_hours: null, daily_ai_jobs_per_user: null,
};
const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: 'error' }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

const serve = (caps: Capabilities, jobsLeft: number | null = null) => server.use(
  http.get('*/api/v1/capabilities', () => HttpResponse.json(caps)),
  http.get('*/api/v1/session', () => HttpResponse.json({
    authenticated: jobsLeft !== null, expires_at: null, csrf_token: null })),
  http.get('*/api/v1/personal/quota', () => HttpResponse.json({
    used: 0, limit: 2, daily_uploads_remaining: 10, daily_ai_jobs_remaining: jobsLeft,
    resets_in_seconds: 3600, live_ai_enabled: true })),
  http.get('*/api/v1/findings', () => HttpResponse.json({ items: [], total: 0, as_of: '2026-12-22' })),
  http.get('*/api/v1/documents', () => HttpResponse.json({ items: [], total: 0 })),
  http.get('*/api/v1/personal/documents', () => HttpResponse.json({ items: [], total: 0 })),
);
const open = (path = '/') => render(
  <MemoryRouter initialEntries={[path]}><App store={makeStore()} /></MemoryRouter>);

test('the demo banner shows the API numbers on every route', async () => {
  serve(demo, 14);
  open('/findings');
  const banner = await screen.findByRole('complementary', { name: 'Demo notice' });
  await within(banner).findByText(/20 AI requests a day, 14 left/);
  expect(banner).toHaveTextContent('add up to 2 files (5 MB each)');
  expect(within(banner).getByRole('link', { name: 'Details' })).toHaveAttribute('href', '/privacy');
});

test('the banner changes when the visitor reaches the daily limit', async () => {
  serve(demo, 0);
  open();
  expect(await screen.findByText(/You used all 20 AI requests for today. Resets in 1 h 0 min./)).toBeVisible();
});

test('self-hosted mode has no banner', async () => {
  serve(selfHosted);
  open();
  await screen.findByRole('heading', { name: 'Workspace' });
  expect(screen.queryByRole('complementary')).toBeNull();
});

test('navigation marks the current page and links work', async () => {
  serve(selfHosted);
  open();
  const nav = screen.getByRole('navigation', { name: 'Main' });
  expect(within(nav).getByRole('link', { name: 'Workspace' })).toHaveAttribute('aria-current', 'page');
  await userEvent.click(within(nav).getByRole('link', { name: 'Findings' }));
  expect(screen.getByRole('heading', { name: 'Findings' })).toBeVisible();
  expect(within(nav).getByRole('link', { name: 'Findings' })).toHaveAttribute('aria-current', 'page');
  expect(within(nav).queryByRole('link', { name: 'Overview' })).toBeNull();
});

test('a server error shows its message and retries', async () => {
  server.use(http.get('*/api/v1/capabilities', () => HttpResponse.json(
    { error: { code: 'unavailable', message: 'Database is down', request_id: 'r1' } }, { status: 503 })));
  open();
  expect(await screen.findByRole('alert')).toHaveTextContent('Database is down');
  serve(selfHosted);
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('heading', { name: 'Workspace' })).toBeVisible();
});

test('an unknown route shows a clear 404 with a way back', async () => {
  serve(selfHosted);
  open('/nowhere');
  expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeVisible();
  expect(screen.getByRole('link', { name: 'Go to the workspace' })).toHaveAttribute('href', '/');
});

test('the privacy page renders the retention hours from the API', async () => {
  serve(demo);
  open('/privacy');
  expect(await screen.findByText(/each file 6 hours after upload, and it is then removed from our storage, normally within 15 minutes.*6 hours without activity/)).toBeVisible();
});

test('the privacy page shows the contact address', async () => {
  serve(demo);
  open('/privacy');
  expect(await screen.findByText('privacy@example.com')).toBeVisible();
});
