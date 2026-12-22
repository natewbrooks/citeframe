import { render, screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { afterAll, afterEach, beforeAll, expect, test } from 'vitest';
import { App } from '../../src/App';

const server = setupServer(
  http.get('http://localhost/api/v1/health/ready', () =>
    HttpResponse.json({ status: 'ready' })),
);
beforeAll(() => server.listen({ onUnhandledFrame: 'error' }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

test('the rendered readiness link follows the backend HTTP contract', async () => {
  render(<App />);
  const link = screen.getByRole('link', { name: 'Check backend readiness' });
  const response = await fetch(new URL(link.getAttribute('href')!, 'http://localhost'));
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({ status: 'ready' });
});

test('the harness can represent dependency outages without real network access', async () => {
  server.use(http.get('http://localhost/api/v1/health/ready', () =>
    HttpResponse.json({ status: 'unavailable' }, { status: 503 })));
  const response = await fetch('http://localhost/api/v1/health/ready');
  expect(response.status).toBe(503);
  expect(await response.json()).toEqual({ status: 'unavailable' });
});
