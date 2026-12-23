import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { MemoryRouter } from 'react-router';
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from 'vitest';
import { App } from '../../src/App';
import { makeStore } from '../../src/store';
import { demo } from '../fixtures';

const sample = (id: string, filename: string, is_listed = true) => ({
  id, filename, document_kind: 'findings_json', media_type: 'application/json', size_bytes: 9,
  status: 'ready', created_at: '2026-12-22T00:00:00Z', is_listed,
});
const mine = (id: string, filename: string, over = {}) => ({
  id, filename, status: 'ready', index_status: 'indexed', can_delete: true,
  expires_at: new Date(Date.now() + 5.5 * 3600_000).toISOString(), ...over,
});
const samples = [sample('s1', 'assessment.pdf'), sample('s2', 'findings.json'), sample('s3', 'inventory.xlsx'),
  sample('s4', 'network.xml', false)];

const server = setupServer();
let own: ReturnType<typeof mine>[] = [];
let authenticated = true;
let calls: string[] = [];
beforeAll(() => server.listen({ onUnhandledFrame: 'error' }));
beforeEach(() => { localStorage.clear(); own = []; authenticated = true; calls = []; });
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function serve(caps = demo) {
  server.use(
    http.get('*/api/v1/capabilities', () => HttpResponse.json(caps)),
    http.get('*/api/v1/session', () => HttpResponse.json({
      authenticated, expires_at: null, csrf_token: authenticated ? 'csrf1' : null })),
    http.post('*/api/v1/session', () => {
      calls.push('session'); authenticated = true;
      return HttpResponse.json({ authenticated: true, expires_at: null, csrf_token: 'csrf1' }, { status: 201 });
    }),
    http.get('*/api/v1/personal/quota', () => HttpResponse.json({
      used: own.length, limit: caps.max_documents_per_user, daily_uploads_remaining: 10,
      daily_ai_jobs_remaining: 5, resets_in_seconds: 60, live_ai_enabled: true })),
    http.get('*/api/v1/documents', () => HttpResponse.json({ items: samples, total: 4 })),
    http.get('*/api/v1/personal/documents', () => HttpResponse.json({ items: own, total: own.length })),
  );
}
const open = (path = '/') => render(
  <MemoryRouter initialEntries={[path]}><App store={makeStore()} /></MemoryRouter>);
const panel = async (name: string) => within(await screen.findByRole('region', { name }));
const file = (name = 'notes.txt') => new File(['hello'], name, { type: 'text/plain' });

test('lists only the listed samples and the visitor files with slot usage and expiry', async () => {
  own = [mine('o1', 'mine.pdf')];
  serve();
  open();
  const samplesGroup = await panel('Sample files');
  expect(await samplesGroup.findByText('findings.json')).toBeVisible();
  expect(samplesGroup.queryByText('network.xml')).toBeNull();
  const ownGroup = await panel('Your files');
  expect(await ownGroup.findByText('mine.pdf')).toBeVisible();
  expect(ownGroup.getByText(/Deleted in 5 h 30 min/)).toBeVisible();
  expect(await screen.findByText('1 of 2 files used')).toBeVisible();
});

test('nothing selected means all files, and select-all works per group', async () => {
  own = [mine('o1', 'mine.pdf')];
  serve();
  open();
  expect(await screen.findByText('All 4 files')).toBeVisible();
  await userEvent.click((await panel('Sample files')).getByRole('checkbox', { name: /Select all/ }));
  expect(await screen.findByText('3 selected files')).toBeVisible();
  expect((await panel('Your files')).getByRole('checkbox', { name: 'mine.pdf' })).not.toBeChecked();
  await userEvent.click(screen.getByRole('button', { name: 'Clear selection' }));
  expect(screen.getByText('All 4 files')).toBeVisible();
});

test('the selection survives a reload and drops files the server no longer lists', async () => {
  localStorage.setItem('citeframe.selection', JSON.stringify(['s1', 'gone']));
  serve();
  open();
  expect(await screen.findByText('1 selected files')).toBeVisible();
  await waitFor(() => expect(JSON.parse(localStorage.getItem('citeframe.selection')!)).toEqual(['s1']));
  await userEvent.click((await panel('Sample files')).getByRole('checkbox', { name: 'findings.json' }));
  await waitFor(() => expect(JSON.parse(localStorage.getItem('citeframe.selection')!)).toEqual(['s1', 's2']));
});

test('works when localStorage is unavailable', async () => {
  const get = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked'); });
  const set = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked'); });
  serve();
  open();
  await userEvent.click((await (await panel('Sample files')).findByRole('checkbox', { name: 'findings.json' })));
  expect(await screen.findByText('1 selected files')).toBeVisible();
  get.mockRestore(); set.mockRestore();
});

test('no upload is sent before the notice is accepted, then session, upload and indexing run in order', async () => {
  authenticated = false;
  serve();
  server.use(
    http.post('*/api/v1/personal/documents', async ({ request }) => {
      expect(request.headers.get('x-csrf-token')).toBe('csrf1');
      expect(request.headers.get('content-type')).toContain('multipart/form-data');
      calls.push('upload'); own = [mine('o1', 'notes.txt')];
      return HttpResponse.json(mine('o1', 'notes.txt'), { status: 201 });
    }),
    http.post('*/api/v1/personal/documents/o1/index', () => {
      calls.push('index'); return HttpResponse.json(mine('o1', 'notes.txt'));
    }),
  );
  open();
  const input = await screen.findByLabelText('Upload a file');
  await waitFor(() => expect(input).toBeEnabled());
  await userEvent.upload(input, file());
  const notice = await screen.findByRole('region', { name: 'Privacy notice' });
  expect(notice).toHaveTextContent('We delete each file 6 hours after upload');
  expect(calls).toEqual([]);
  await userEvent.click(within(notice).getByRole('button', { name: 'I understand' }));
  expect(await screen.findByText('notes.txt')).toBeVisible();
  await waitFor(() => expect(calls).toEqual(['session', 'upload', 'index']));
  expect(Object.keys(localStorage)).toEqual([]);
});

test('declining the notice sends nothing', async () => {
  authenticated = false;
  serve();
  open();
  const input = await screen.findByLabelText('Upload a file');
  await waitFor(() => expect(input).toBeEnabled());
  await userEvent.upload(input, file());
  await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('region', { name: 'Privacy notice' })).toBeNull();
  expect(calls).toEqual([]);
});

test('an upload failure and a duplicate show a message', async () => {
  serve();
  let status = 422;
  server.use(http.post('*/api/v1/personal/documents', () => status === 422
    ? HttpResponse.json({ error: { code: 'unsupported_type', message: 'Unsupported file type', request_id: 'r' } }, { status })
    : HttpResponse.json(mine('o1', 'notes.txt'), { status })));
  open();
  const input = await screen.findByLabelText('Upload a file');
  await waitFor(() => expect(input).toBeEnabled());
  await userEvent.upload(input, file('bad.exe'));
  expect(await screen.findByRole('alert')).toHaveTextContent('Unsupported file type');
  status = 200;
  server.use(http.post('*/api/v1/personal/documents/o1/index', () => HttpResponse.json(mine('o1', 'notes.txt'))));
  await userEvent.upload(input, file());
  expect(await screen.findByRole('alert')).toHaveTextContent('notes.txt was already uploaded.');
});

test('the file limit disables upload with guidance, and deleting frees the slot', async () => {
  own = [mine('o1', 'a.pdf'), mine('o2', 'b.pdf')];
  serve();
  server.use(http.delete('*/api/v1/personal/documents/o1', () => {
    own = own.filter((d) => d.id !== 'o1'); return new HttpResponse(null, { status: 204 });
  }));
  open();
  expect(await screen.findByText(/used all 2 file slots/)).toBeVisible();
  expect(screen.getByLabelText('Upload a file')).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: 'Delete a.pdf' }));
  expect(screen.getByText(/Delete this file\?/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Yes, delete' }));
  await waitFor(() => expect(screen.queryByText('a.pdf')).toBeNull());
  expect(await screen.findByText('1 of 2 files used')).toBeVisible();
  expect(screen.getByLabelText('Upload a file')).toBeEnabled();
});

test('deleting the only selected file warns that the selection returns to all files', async () => {
  localStorage.setItem('citeframe.selection', JSON.stringify(['o1']));
  own = [mine('o1', 'a.pdf')];
  serve();
  open();
  await userEvent.click(await screen.findByRole('button', { name: 'Delete a.pdf' }));
  expect(screen.getByText(/questions will use all files again/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Keep' }));
  expect(screen.queryByText(/Delete this file\?/)).toBeNull();
});

test('an uncapped server shows no slot count', async () => {
  own = [mine('o1', 'a.pdf', { expires_at: null })];
  serve({ ...demo, max_documents_per_user: null, document_retention_hours: null });
  open();
  expect(await screen.findByText('a.pdf')).toBeVisible();
  expect(screen.queryByText(/files used/)).toBeNull();
  expect(screen.queryByText(/Deleted in/)).toBeNull();
});

const frag = (id: string, ordinal: number) => ({
  id, ordinal, kind: 'text', locator: `line ${ordinal}`, content: `content ${ordinal}` });
const serveFragments = (path: string, items: ReturnType<typeof frag>[], size = items.length) =>
  server.use(http.get(`*/api/v1/${path}/fragments`, ({ request }) => {
    calls.push(new URL(request.url).search);
    const offset = Number(new URL(request.url).searchParams.get('offset'));
    return HttpResponse.json({ items: items.slice(offset, offset + size), total: items.length });
  }));

test('a sample opens read only with its text and can be the only selection', async () => {
  serve();
  serveFragments('documents/s2', [frag('f1', 1), frag('f2', 2)]);
  open('/?file=s2');
  const viewer = await screen.findByRole('region', { name: 'File viewer' });
  expect(await within(viewer).findByText('content 2')).toBeVisible();
  expect(within(viewer).getByText('Sample file. Read only.')).toBeVisible();
  expect(within(viewer).queryByRole('button', { name: 'Retry' })).toBeNull();
  expect(within(viewer).queryByRole('link', { name: 'Download' })).toBeNull();
  await userEvent.click(within(viewer).getByRole('button', { name: 'Ask only about this file' }));
  expect(await screen.findByText('1 selected files')).toBeVisible();
});

test('parsed text and the search index are reported separately and the index can be redone', async () => {
  own = [mine('o1', 'a.pdf', { index_status: 'failed' })];
  serve();
  serveFragments('personal/documents/o1', [frag('f1', 1)]);
  server.use(http.post('*/api/v1/personal/documents/o1/index', () => {
    own = [mine('o1', 'a.pdf')]; return HttpResponse.json(own[0]);
  }));
  open('/?file=o1');
  const viewer = await screen.findByRole('region', { name: 'File viewer' });
  expect(await within(viewer).findByText('Text: ready. Search index: failed.')).toBeVisible();
  expect(within(viewer).getByRole('link', { name: 'Download' }))
    .toHaveAttribute('href', '/api/v1/personal/documents/o1/download');
  await userEvent.click(within(viewer).getByRole('button', { name: 'Index again' }));
  expect(await within(viewer).findByText('Text: ready. Search index: indexed.')).toBeVisible();
  expect(within(viewer).queryByRole('button', { name: 'Index again' })).toBeNull();
});

test('a failed file offers retry and shows no text', async () => {
  own = [mine('o1', 'a.pdf', { status: 'failed', index_status: 'pending' })];
  serve();
  server.use(http.post('*/api/v1/personal/documents/o1/retry', () => {
    own = [mine('o1', 'a.pdf')]; return HttpResponse.json(own[0]);
  }));
  serveFragments('personal/documents/o1', [frag('f1', 1)]);
  open('/?file=o1');
  const viewer = await screen.findByRole('region', { name: 'File viewer' });
  expect(await within(viewer).findByText('This file could not be read.')).toBeVisible();
  expect(calls).toEqual([]);
  await userEvent.click(within(viewer).getByRole('button', { name: 'Retry' }));
  expect(await within(viewer).findByText('content 1')).toBeVisible();
});

test('expired and deleting files show their state without text', async () => {
  own = [{ id: 'o1', status: 'expired', can_delete: true } as never, { id: 'o2', status: 'deleting', can_delete: true } as never];
  serve();
  open('/?file=o1');
  expect(await screen.findByText('This file is expired.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Ask only about this file' })).toBeDisabled();
  expect(calls).toEqual([]);
});

test('a citation location is marked in the text', async () => {
  serve();
  serveFragments('documents/s2', [frag('f1', 1), frag('f2', 2)]);
  open('/?file=s2&fragment=f2');
  const text = await screen.findByText('content 2');
  expect(text.closest('[aria-current]')).toHaveAttribute('aria-current', 'true');
  expect(screen.getByText('content 1').closest('[aria-current]')).toBeNull();
});

test('long files page through their text', async () => {
  serve();
  serveFragments('documents/s2', [frag('f1', 1), frag('f2', 2), frag('f3', 3)], 2);
  open('/?file=s2');
  expect(await screen.findByText('Showing 1 to 2 of 3.')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Next' }));
  expect(await screen.findByText('content 3')).toBeVisible();
  expect(screen.getByText('Showing 3 to 3 of 3.')).toBeVisible();
  expect(calls).toContain('?offset=2');
});

test('an unknown file says so', async () => {
  serve();
  open('/?file=nope');
  expect(await screen.findByText('That file is not available.')).toBeVisible();
});
