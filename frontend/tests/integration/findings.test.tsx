import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { MemoryRouter } from 'react-router';
import { afterAll, afterEach, beforeAll, beforeEach, expect, test } from 'vitest';
import { App } from '../../src/App';
import { makeStore } from '../../src/store';
import { demo } from '../fixtures';

const row = (n: number, over = {}) => ({
  id: `f${n}`, finding_code: `F-${n}`, title: `Title ${n}`, severity: 'high', status: 'open',
  discovered_on: '2026-10-01', asset: { id: 'a1', hostname: 'WEB-01', environment: 'production' },
  network: null, policy_days: 30, due_on: '2026-10-31', days_overdue: 52, overdue: true,
  sources: { finding: 'sf', asset: 'sa', network: null, policy: 'sp' }, ...over,
});
const sampleDoc = (id: string, document_kind: string) => ({
  id, filename: `${id}.x`, document_kind, media_type: 'x', size_bytes: 1, status: 'ready',
  created_at: '2026-12-22T00:00:00Z', is_listed: true,
});

const server = setupServer();
let queries: URLSearchParams[] = [];
beforeAll(() => server.listen({ onUnhandledFrame: 'error' }));
beforeEach(() => { localStorage.clear(); queries = []; });
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function serve(items = [row(1), row(2, { status: 'resolved', overdue: false, days_overdue: null })], total = items.length, size = items.length) {
  server.use(
    http.get('*/api/v1/capabilities', () => HttpResponse.json({ ...demo, is_demo: false, deployment_mode: 'self_hosted' })),
    http.get('*/api/v1/session', () => HttpResponse.json({ authenticated: false, expires_at: null, csrf_token: null })),
    http.get('*/api/v1/documents', () => HttpResponse.json({
      items: [sampleDoc('d-find', 'findings_json'), sampleDoc('d-inv', 'inventory_xlsx'), sampleDoc('d-pdf', 'pdf')], total: 3 })),
    http.get('*/api/v1/findings', ({ request }) => {
      const params = new URL(request.url).searchParams;
      queries.push(params);
      const offset = Number(params.get('offset'));
      return HttpResponse.json({ items: items.slice(offset, offset + size), total, as_of: params.get('as_of') ?? '2026-12-22' });
    }),
    http.get('*/api/v1/evidence/:id', ({ params }) => HttpResponse.json({
      id: params.id, kind: 'record', locator: `loc-${params.id}`, content: `text-${params.id}`,
      document: { id: 'd', filename: 'findings.json', document_kind: 'findings_json' } })),
  );
}
const open = () => render(<MemoryRouter initialEntries={['/findings']}><App store={makeStore()} /></MemoryRouter>);

test('the table shows deadline wording and the evaluation date from the API', async () => {
  serve();
  open();
  const table = await screen.findByRole('table');
  expect(within(table).getByText('52 days overdue')).toBeVisible();
  expect(within(table).getByText('Resolved')).toBeVisible();
  expect(screen.getByText(/Deadlines evaluated as of 2026-12-22/)).toBeVisible();
  expect(queries[0].get('status')).toBe('open');
});

test('filters and the date are sent exactly and reset the page', async () => {
  serve();
  open();
  await screen.findByRole('table');
  await userEvent.selectOptions(screen.getByLabelText('Severity'), 'critical');
  await userEvent.selectOptions(screen.getByLabelText('Environment'), 'staging');
  await userEvent.selectOptions(screen.getByLabelText('Status'), 'all');
  await userEvent.selectOptions(screen.getByLabelText('Overdue'), 'false');
  await userEvent.type(screen.getByLabelText('Deadlines as of'), '2026-11-15');
  expect(await screen.findByText(/evaluated as of 2026-11-15/)).toBeVisible();
  const last = queries.at(-1)!;
  expect(Object.fromEntries(last)).toEqual({
    severity: 'critical', environment: 'staging', status: 'all', overdue: 'false', as_of: '2026-11-15', offset: '0' });
});

test('no results and server errors have their own states', async () => {
  serve([]);
  open();
  expect(await screen.findByText('No findings match these filters')).toBeVisible();
  server.use(http.get('*/api/v1/findings', () => HttpResponse.json(
    { error: { code: 'invalid_request', message: 'Date out of range', request_id: 'r' } }, { status: 422 })));
  await userEvent.selectOptions(screen.getByLabelText('Severity'), 'low');
  expect(await screen.findByRole('alert')).toHaveTextContent('Date out of range');
});

test('the evidence drawer resolves every source of the row', async () => {
  serve();
  open();
  await userEvent.click(await screen.findByRole('button', { name: 'Evidence for F-1' }));
  const drawer = await screen.findByRole('complementary', { name: 'Evidence' });
  expect(await within(drawer).findByText('text-sf')).toBeVisible();
  expect(within(drawer).getByText('text-sa')).toBeVisible();
  expect(within(drawer).getByText('text-sp')).toBeVisible();
  expect(within(drawer).queryByText(/Network/)).toBeNull();
  await userEvent.click(within(drawer).getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('complementary', { name: 'Evidence' })).toBeNull();
});

test('pages move by the server page size', async () => {
  serve([row(1), row(2), row(3)], 3, 2);
  open();
  expect(await screen.findByText('Showing 1 to 2 of 3.')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Next' }));
  expect(await screen.findByText('Title 3')).toBeVisible();
  expect(queries.at(-1)!.get('offset')).toBe('2');
});

test('explain these results selects the findings and inventory files in the workspace', async () => {
  serve();
  open();
  await userEvent.click(await screen.findByRole('button', { name: 'Explain these results' }));
  expect(await screen.findByRole('heading', { name: 'Workspace' })).toBeVisible();
  expect(JSON.parse(localStorage.getItem('citeframe.selection')!)).toEqual(['d-find', 'd-inv']);
});
