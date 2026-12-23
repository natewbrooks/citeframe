import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { MemoryRouter } from 'react-router';
import { afterAll, afterEach, beforeAll, beforeEach, expect, test } from 'vitest';
import { App } from '../../src/App';
import { makeStore } from '../../src/store';
import { demo } from '../fixtures';

const doc = (id: string, filename: string) => ({
  id, filename, document_kind: 'findings_json', media_type: 'application/json', size_bytes: 9,
  status: 'ready', created_at: '2026-12-22T00:00:00Z', is_listed: true,
});
const samples = [doc('s1', 'findings.json'), doc('s2', 'inventory.xlsx')];
const answer = {
  id: 'm2', sequence: 2, role: 'assistant', content: 'Two hosts are overdue.', created_at: '2026-12-22T00:00:00Z',
  citations: ['f1'],
  facts: [{ type: 'finding', finding_code: 'F-1', title: 'Old kernel', severity: 'high', hostname: 'web-1',
    due_on: '2026-12-01', days_overdue: 21, sources: { finding: 'f1' } }],
};
const question = { ...answer, id: 'm1', sequence: 1, role: 'user', content: 'What is overdue?', citations: [], facts: [] };

const server = setupServer();
let authenticated = true;
let chats: { id: string; title: string; created_at: string }[] = [];
let messages: Record<string, unknown[]> = {};
let sent: Record<string, unknown>[] = [];
let sendStatus = 200;
let sessionCalls = 0;
beforeAll(() => server.listen({ onUnhandledFrame: 'error' }));
beforeEach(() => {
  localStorage.clear(); authenticated = true; chats = []; messages = {}; sent = []; sendStatus = 200; sessionCalls = 0;
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function serve(caps = demo, aiLeft = 5) {
  server.use(
    http.get('*/api/v1/capabilities', () => HttpResponse.json(caps)),
    http.get('*/api/v1/session', () => HttpResponse.json({
      authenticated, expires_at: null, csrf_token: authenticated ? 'csrf1' : null })),
    http.post('*/api/v1/session', () => {
      sessionCalls += 1; authenticated = true;
      return HttpResponse.json({ authenticated: true, expires_at: null, csrf_token: 'csrf1' }, { status: 201 });
    }),
    http.get('*/api/v1/personal/quota', () => HttpResponse.json({
      used: 0, limit: 2, daily_uploads_remaining: 10, daily_ai_jobs_remaining: aiLeft,
      resets_in_seconds: 60, live_ai_enabled: true })),
    http.get('*/api/v1/documents', () => HttpResponse.json({ items: samples, total: 2 })),
    http.get('*/api/v1/personal/documents', () => HttpResponse.json({ items: [], total: 0 })),
    http.get('*/api/v1/demo/examples', () => HttpResponse.json({ total: 1, items: [{
      id: 'e1', question: 'Which findings are overdue?',
      recorded_example: { label: 'Recorded example, not a live answer', text: 'Recorded text.' } }] })),
    http.get('*/api/v1/personal/chat/sessions', () => HttpResponse.json({ items: chats, total: chats.length })),
    http.post('*/api/v1/personal/chat/sessions', () => {
      const chat = { id: `c${chats.length + 1}`, title: `Chat ${chats.length + 1}`, created_at: '2026-12-22T00:00:00Z' };
      chats = [chat, ...chats]; messages[chat.id] = [];
      return HttpResponse.json(chat, { status: 201 });
    }),
    http.delete('*/api/v1/personal/chat/sessions/:id', ({ params }) => {
      chats = chats.filter((c) => c.id !== params.id);
      return new HttpResponse(null, { status: 204 });
    }),
    http.get('*/api/v1/personal/chat/sessions/:id/messages', ({ params }) => {
      const items = messages[params.id as string] ?? [];
      return HttpResponse.json({ items, last_sequence: items.length });
    }),
    http.post('*/api/v1/personal/chat/sessions/:id/messages', async ({ params, request }) => {
      sent.push((await request.json()) as Record<string, unknown>);
      if (sendStatus !== 200) {
        return HttpResponse.json({ error: { code: 'x', message: `Failed ${sendStatus}`, request_id: null } },
          { status: sendStatus });
      }
      messages[params.id as string] = [question, answer];
      return HttpResponse.json({ message: answer, last_sequence: 2 });
    }),
    http.get('*/api/v1/evidence/:id', () => HttpResponse.json({
      id: 'f1', kind: 'finding', locator: 'findings[0]', content: 'x',
      document: { id: 's1', filename: 'findings.json', document_kind: 'findings_json' } })),
  );
}
const open = (path = '/') => render(
  <MemoryRouter initialEntries={[path]}><App store={makeStore()} /></MemoryRouter>);
const chat = async () => within(await screen.findByRole('region', { name: 'Chat' }));
const ask = async (text = 'What is overdue?') => {
  const c = await chat();
  await userEvent.type(await c.findByLabelText('Ask a question'), text);
  await userEvent.click(c.getByRole('button', { name: 'Ask' }));
  return c;
};

test('sends an empty file list when none are selected and exactly the selected IDs otherwise', async () => {
  serve();
  open();
  const c = await ask();
  expect(await c.findByText('Two hosts are overdue.')).toBeVisible();
  expect(sent[0]).toMatchObject({ file_ids: [], intent: 'question', expected_last_sequence: 0, consent_version: 'v1' });
  await userEvent.click(await screen.findByLabelText('findings.json'));
  await userEvent.type(c.getByLabelText('Ask a question'), 'again');
  await userEvent.click(c.getByRole('button', { name: 'Ask' }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1]).toMatchObject({ file_ids: ['s1'], expected_last_sequence: 2 });
});

test('separates the answer, its computed facts table and cited source', async () => {
  serve();
  open();
  const c = await ask();
  const message = within(await c.findByRole('article', { name: 'AI answer' }));
  expect(message.getByRole('table', { name: 'Computed facts' })).toBeVisible();
  expect(message.getByText('Old kernel')).toBeVisible();
  expect(await message.findByRole('link', { name: 'findings.json findings[0]' })).toHaveAttribute('href', '/?file=s1&fragment=f1');
});

test.each([404, 409, 422, 429, 503])('shows the server message for a %i answer', async (status) => {
  serve();
  sendStatus = status;
  open();
  const c = await ask();
  expect(await c.findByRole('alert')).toHaveTextContent(`Failed ${status}`);
  expect(c.queryByRole('article', { name: 'AI answer' })).toBeNull();
});

test('reload restores the chat list, the open chat with its answers and the selection', async () => {
  serve();
  const first = open();
  const c = await ask();
  await c.findByText('Two hosts are overdue.');
  await userEvent.click(await screen.findByLabelText('findings.json'));
  first.unmount();
  open();
  const again = await chat();
  expect(await again.findByRole('button', { name: 'Chat 1' })).toHaveAttribute('aria-pressed', 'true');
  expect(await again.findByText('Two hosts are overdue.')).toBeVisible();
  expect(await screen.findByText('1 selected files')).toBeVisible();
});

test('reopens the last open chat and falls back to the newest', async () => {
  chats = [
    { id: 'c2', title: 'Newest', created_at: '2026-12-22T00:00:00Z' },
    { id: 'c1', title: 'Older', created_at: '2026-12-21T00:00:00Z' },
  ];
  messages = { c1: [question, answer], c2: [] };
  localStorage.setItem('citeframe.chat', 'c1');
  serve();
  open();
  const c = await chat();
  expect(await c.findByText('Two hosts are overdue.')).toBeVisible();
  expect(c.getByRole('button', { name: 'Older' })).toHaveAttribute('aria-pressed', 'true');
});

test('opens the newest chat when the saved one is gone', async () => {
  chats = [{ id: 'c2', title: 'Newest', created_at: '2026-12-22T00:00:00Z' }];
  messages = { c2: [question, answer] };
  localStorage.setItem('citeframe.chat', 'gone');
  serve();
  open();
  expect(await (await chat()).findByText('Two hosts are overdue.')).toBeVisible();
});

test('deleting a chat removes it from the list', async () => {
  chats = [{ id: 'c1', title: 'Only', created_at: '2026-12-22T00:00:00Z' }];
  messages = { c1: [question, answer] };
  serve();
  open();
  const c = await chat();
  await userEvent.click(await c.findByRole('button', { name: 'Delete chat' }));
  await userEvent.click(c.getByRole('button', { name: 'Yes, delete' }));
  await waitFor(() => expect(c.queryByText('Two hosts are overdue.')).toBeNull());
  expect(c.queryByRole('button', { name: 'Only' })).toBeNull();
});

test('deleting a file reloads the chat list', async () => {
  chats = [{ id: 'c1', title: 'Used file', created_at: '2026-12-22T00:00:00Z' }];
  messages = { c1: [question, answer] };
  serve();
  server.use(
    http.get('*/api/v1/personal/documents', () => HttpResponse.json({ total: 1, items: [{
      id: 'o1', filename: 'mine.pdf', status: 'ready', index_status: 'indexed', can_delete: true, expires_at: null }] })),
    http.delete('*/api/v1/personal/documents/o1', () => { chats = []; return new HttpResponse(null, { status: 204 }); }),
  );
  open();
  const c = await chat();
  expect(await c.findByRole('button', { name: 'Used file' })).toBeVisible();
  await userEvent.click(await screen.findByRole('button', { name: 'Delete mine.pdf' }));
  await userEvent.click(screen.getByRole('button', { name: 'Yes, delete' }));
  await waitFor(() => expect(c.queryByRole('button', { name: 'Used file' })).toBeNull());
});

test('a lost session clears the cached chats', async () => {
  chats = [{ id: 'c1', title: 'Mine', created_at: '2026-12-22T00:00:00Z' }];
  messages = { c1: [question, answer] };
  serve();
  open();
  const c = await chat();
  expect(await c.findByText('Two hosts are overdue.')).toBeVisible();
  authenticated = false;
  sendStatus = 401;
  await userEvent.type(c.getByLabelText('Ask a question'), 'hi');
  await userEvent.click(c.getByRole('button', { name: 'Ask' }));
  await c.findByRole('alert');
  await waitFor(() => expect(c.queryByText('Two hosts are overdue.')).toBeNull());
  expect(c.queryByRole('button', { name: 'Mine' })).toBeNull();
});

test('asks for consent before the first question and then creates the session', async () => {
  authenticated = false;
  serve();
  open();
  const c = await ask();
  expect(sessionCalls).toBe(0);
  await userEvent.click(await screen.findByRole('button', { name: 'I understand' }));
  expect(await c.findByText('Two hosts are overdue.')).toBeVisible();
  expect(sessionCalls).toBe(1);
});

test('labels recorded answers when live AI is off', async () => {
  serve({ ...demo, live_ai_enabled: false });
  open();
  const c = await chat();
  await userEvent.click(await c.findByRole('button', { name: 'Which findings are overdue?' }));
  const recorded = within(c.getByRole('article', { name: 'Recorded example' }));
  expect(recorded.getByText('Recorded example, not a live answer')).toBeVisible();
  expect(recorded.getByText('Recorded text.')).toBeVisible();
  expect(c.getByLabelText('Ask a question')).toBeDisabled();
});

test('always shows the Gemini notice under the input', async () => {
  serve({ ...demo, live_ai_enabled: false });
  open();
  const c = await chat();
  expect(c.getByText(/Sent to Google's free Gemini AI/)).toBeVisible();
});

test('stops asking when the daily AI budget is used', async () => {
  serve(demo, 0);
  open();
  const c = await chat();
  expect(await c.findByText(/daily AI limit is reached/)).toBeVisible();
  expect(c.getByRole('button', { name: 'Summarize' })).toBeDisabled();
});

test('summarizing from the viewer selects that file and sends a summarize request', async () => {
  serve();
  open('/?file=s1');
  const viewer = within(await screen.findByRole('region', { name: 'File viewer' }));
  await userEvent.click(await viewer.findByRole('button', { name: 'Summarize' }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({ intent: 'summarize', file_ids: ['s1'], message: 'Summarize the 1 selected files' });
});
