import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { useDispatch, useSelector } from 'react-redux';
import {
  api,
  errorMessage,
  useCreateChatMutation,
  useCreateSessionMutation,
  useDeleteChatMutation,
  useGetChatsQuery,
  useGetCitationQuery,
  useGetExamplesQuery,
  useGetMessagesQuery,
  useGetQuotaQuery,
  useGetSessionQuery,
  useSendMessageMutation,
  type Capabilities,
  type ChatMessage,
  type DemoExample,
  type Fact,
} from '../api/client';
import { clearSummary, loadChatId, saveChatId } from '../chat';
import type { AppDispatch, RootState } from '../store';
import { PrivacyNotice } from './PrivacyNotice';

type Intent = 'question' | 'summarize';
interface Ask { text: string; intent: Intent }

const FACT_COLUMNS: Record<Fact['type'], [string, (f: Fact) => string | number | null | undefined][]> = {
  finding: [
    ['Finding', (f) => f.finding_code], ['Title', (f) => f.title], ['Severity', (f) => f.severity],
    ['Host', (f) => f.hostname], ['Due', (f) => f.due_on], ['Days overdue', (f) => f.days_overdue],
  ],
  asset: [
    ['Host', (f) => f.hostname], ['Environment', (f) => f.environment], ['Owner', (f) => f.owner], ['OS', (f) => f.os],
  ],
};

function Citation({ id }: { id: string }) {
  const { data } = useGetCitationQuery(id);
  if (!data) return <span className="chip">Source unavailable</span>;
  return (
    <Link className="chip" to={`/?file=${data.document.id}&fragment=${id}`}>
      {data.document.filename} {data.locator}
    </Link>
  );
}

function FactsTable({ facts }: { facts: Fact[] }) {
  const columns = FACT_COLUMNS[facts[0].type];
  return (
    <div className="table-scroll">
      <table>
        <caption>Computed facts</caption>
        <thead><tr>{columns.map(([name]) => <th key={name}>{name}</th>)}</tr></thead>
        <tbody>
          {facts.map((f, i) => (
            <tr key={i}>{columns.map(([name, value]) => <td key={name}>{value(f) ?? ''}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Message({ message }: { message: ChatMessage }) {
  const answer = message.role === 'assistant';
  return (
    <article className={`message ${message.role}`} aria-label={answer ? 'AI answer' : 'Your question'}>
      <strong>{answer ? 'AI answer' : 'You'}</strong>
      <p>{message.content}</p>
      {message.facts.length > 0 && <FactsTable facts={message.facts} />}
      {message.citations.length > 0 && (
        <p aria-label="Sources">{message.citations.map((id) => <Citation key={id} id={id} />)}</p>
      )}
    </article>
  );
}

/** Chat beside the files panel. Questions use the selected files, or every file when none. */
export function Chat({ caps }: { caps: Capabilities }) {
  const dispatch = useDispatch<AppDispatch>();
  const selected = useSelector((state: RootState) => state.selection.ids);
  const summarize = useSelector((state: RootState) => state.summaryRequest.pending);
  const session = useGetSessionQuery(undefined, { skip: !caps.visitor_workspaces_enabled });
  const signedIn = session.data?.authenticated === true;
  const chats = useGetChatsQuery(undefined, { skip: !signedIn });
  const quota = useGetQuotaQuery(undefined, { skip: !signedIn });
  const examples = useGetExamplesQuery(undefined, { skip: !caps.public_curated_enabled });
  const [storedId, setStoredId] = useState(loadChatId);
  const list = chats.currentData?.items ?? [];
  const active = list.find((c) => c.id === storedId) ?? list[0];
  const messages = useGetMessagesQuery(active?.id ?? '', { skip: !active });
  const [createSession] = useCreateSessionMutation();
  const [createChat] = useCreateChatMutation();
  const [deleteChat] = useDeleteChatMutation();
  const [send, sending] = useSendMessageMutation();
  const [input, setInput] = useState('');
  const [pending, setPending] = useState<Ask | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const [recorded, setRecorded] = useState<DemoExample | null>(null);
  const [notice, setNotice] = useState('');
  const [confirming, setConfirming] = useState(false);

  const open = (id: string | null) => { setStoredId(id); saveChatId(id); };
  const left = quota.currentData?.daily_ai_jobs_remaining;
  const blocked = !caps.live_ai_enabled || left === 0 || sending.isLoading;
  const ready = !active || messages.isSuccess;

  async function ask({ text, intent }: Ask, consentVersion: string) {
    setNotice('');
    setRecorded(null);
    let chat = active;
    if (!chat) {
      const created = await createChat();
      if ('error' in created) return setNotice(errorMessage(created.error));
      chat = created.data;
      open(chat.id);
    }
    setAsking(text);
    const result = await send({
      chatId: chat.id, message: text, consentVersion, intent, fileIds: selected,
      lastSequence: chat === active ? messages.currentData?.last_sequence ?? 0 : 0,
    });
    setAsking(null);
    if (!('error' in result)) return setInput('');
    setNotice(errorMessage(result.error));
    // A lost session clears every cached private result.
    if ((result.error as { status?: number }).status === 401) {
      dispatch(api.util.invalidateTags(['Session', 'Documents', 'Quota', 'Chats', 'Messages']));
    }
  }

  function start(item: Ask) {
    if (!caps.current_consent_version || blocked || !ready) return;
    if (signedIn) void ask(item, caps.current_consent_version);
    else setPending(item);
  }

  async function accept() {
    const item = pending;
    setPending(null);
    if (!item || !caps.current_consent_version) return;
    const created = await createSession(caps.current_consent_version);
    if ('error' in created) return setNotice(errorMessage(created.error));
    await dispatch(api.util.upsertQueryData('getSession', undefined, created.data));
    await ask(item, caps.current_consent_version);
  }

  const scope = selected.length ? `the ${selected.length} selected files` : 'all files';
  useEffect(() => {
    if (!summarize || sending.isLoading || !ready) return;
    dispatch(clearSummary());
    start({ text: `Summarize ${scope}`, intent: 'summarize' });
  }, [summarize, ready]);

  async function newChat() {
    setNotice('');
    const created = await createChat();
    if ('error' in created) setNotice(errorMessage(created.error));
    else open(created.data.id);
  }

  async function removeChat(id: string) {
    setConfirming(false);
    const result = await deleteChat(id);
    if ('error' in result) return setNotice(errorMessage(result.error));
    if (id === storedId) open(null);
  }

  function suggest(example: DemoExample) {
    if (caps.live_ai_enabled) start({ text: example.question, intent: 'question' });
    else setRecorded(example);
  }

  return (
    <section aria-label="Chat">
      <h2>Chat</h2>
      <p>Asking about {scope}.</p>
      {signedIn && (
        <div role="group" aria-label="Chats">
          {list.map((c) => (
            <button key={c.id} type="button" aria-pressed={c.id === active?.id} onClick={() => open(c.id)}>
              {c.title}
            </button>
          ))}
          <button type="button" onClick={newChat}>New chat</button>
          {active && !confirming && <button type="button" onClick={() => setConfirming(true)}>Delete chat</button>}
          {active && confirming && (
            <span role="group" aria-label="Delete chat">
              Delete this chat?
              <button type="button" onClick={() => removeChat(active.id)}>Yes, delete</button>
              <button type="button" onClick={() => setConfirming(false)}>Keep</button>
            </span>
          )}
        </div>
      )}
      {messages.isError && <p role="alert">{errorMessage(messages.error)}</p>}
      {active && messages.currentData?.items.map((m) => <Message key={m.id} message={m} />)}
      {asking && <article className="message user" aria-label="Your question"><strong>You</strong><p>{asking}</p></article>}
      {asking && <p role="status">Answering...</p>}
      {recorded && (
        <article className="message" aria-label="Recorded example">
          <strong>{recorded.recorded_example.label}</strong>
          <p>{recorded.question}</p>
          <p>{recorded.recorded_example.text}</p>
        </article>
      )}
      {!caps.live_ai_enabled && <p role="status">Live AI is off, so these are recorded examples.</p>}
      {examples.data?.items.length ? (
        <div role="group" aria-label="Suggested questions">
          {examples.data.items.map((e) => (
            <button key={e.id} type="button" disabled={caps.live_ai_enabled && (blocked || !ready)} onClick={() => suggest(e)}>
              {e.question}
            </button>
          ))}
        </div>
      ) : null}
      {left === 0 && <p role="status">The daily AI limit is reached. Try again after it resets.</p>}
      {left !== undefined && left !== null && left > 0 && <p>{left} AI questions left today.</p>}
      {notice && <p role="alert">{notice}</p>}
      <form onSubmit={(e) => { e.preventDefault(); if (input.trim()) start({ text: input.trim(), intent: 'question' }); }}>
        <label>
          Ask a question
          <textarea value={input} onChange={(e) => setInput(e.target.value)} disabled={!caps.live_ai_enabled} />
        </label>
        <button type="submit" disabled={blocked || !ready || !input.trim()}>Ask</button>
        <button type="button" disabled={blocked || !ready} onClick={() => start({ text: `Summarize ${scope}`, intent: 'summarize' })}>
          Summarize
        </button>
      </form>
      {pending && <PrivacyNotice hours={caps.document_retention_hours} onAccept={accept} onCancel={() => setPending(null)} />}
      <p><small>Sent to Google's free Gemini AI, which may use and review it. AI answers can be wrong. <Link to="/privacy">Privacy</Link></small></p>
    </section>
  );
}
