import { useEffect, useState, type DragEvent } from 'react';
import { Link } from 'react-router';
import { useDispatch, useSelector } from 'react-redux';
import {
  api,
  errorMessage,
  useCreateSessionMutation,
  useDeleteDocumentMutation,
  useGetOwnDocumentsQuery,
  useGetQuotaQuery,
  useGetSamplesQuery,
  useGetSessionQuery,
  useIndexDocumentMutation,
  useUploadDocumentMutation,
  type Capabilities,
  type OwnedDocument,
} from '../api/client';
import { keepOnly, setSelected } from '../selection';
import type { AppDispatch, RootState } from '../store';
import { PrivacyNotice } from './PrivacyNotice';

interface Row { id: string; name: string; status: string; expiresAt?: string | null; selectable: boolean }

export function ownStatus(doc: OwnedDocument): string {
  if (doc.status === 'ready') {
    return { indexed: 'Ready', indexing: 'Indexing', failed: 'Index failed' }[doc.index_status ?? ''] ?? 'Not indexed';
  }
  return { failed: 'Failed', deleting: 'Deleting', expired: 'Expired' }[doc.status] ?? 'Processing';
}

function timeLeft(expiresAt: string): string {
  const minutes = Math.ceil((Date.parse(expiresAt) - Date.now()) / 60000);
  if (minutes <= 0) return 'Expiring';
  return `Deleted in ${minutes >= 60 ? `${Math.floor(minutes / 60)} h ` : ''}${minutes % 60} min`;
}

function Group({ title, rows, selected, onToggle, onToggleAll, children }: {
  title: string; rows: Row[]; selected: string[]; onToggle: (id: string) => void;
  onToggleAll: (ids: string[], on: boolean) => void; children?: (row: Row) => React.ReactNode;
}) {
  const ids = rows.filter((r) => r.selectable).map((r) => r.id);
  const all = ids.length > 0 && ids.every((id) => selected.includes(id));
  return (
    <section aria-label={title}>
      <h2>{title}</h2>
      <label>
        <input type="checkbox" checked={all} disabled={!ids.length} onChange={() => onToggleAll(ids, !all)} />
        Select all in {title.toLowerCase()}
      </label>
      <ul>
        {rows.map((row) => (
          <li key={row.id}>
            <label>
              <input
                type="checkbox"
                checked={selected.includes(row.id)}
                disabled={!row.selectable}
                onChange={() => onToggle(row.id)}
              />
              {row.name}
            </label>
            <Link to={`?file=${row.id}`} aria-label={`Open ${row.name}`}>Open</Link>
            <span> {row.status}</span>
            {row.expiresAt && <span> {timeLeft(row.expiresAt)}</span>}
            {children?.(row)}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function FilesPanel({ caps }: { caps: Capabilities }) {
  const dispatch = useDispatch<AppDispatch>();
  const selected = useSelector((state: RootState) => state.selection.ids);
  const workspaces = caps.visitor_workspaces_enabled;
  const session = useGetSessionQuery(undefined, { skip: !workspaces });
  const signedIn = session.data?.authenticated === true;
  const samples = useGetSamplesQuery(undefined, { skip: !caps.public_curated_enabled });
  const own = useGetOwnDocumentsQuery(undefined, { skip: !signedIn });
  const quota = useGetQuotaQuery(undefined, { skip: !signedIn });
  const [createSession] = useCreateSessionMutation();
  const [upload] = useUploadDocumentMutation();
  const [index] = useIndexDocumentMutation();
  const [remove] = useDeleteDocumentMutation();
  const [pending, setPending] = useState<File | null>(null);
  const [notice, setNotice] = useState('');
  const [confirming, setConfirming] = useState<string | null>(null);

  const sampleRows: Row[] = (samples.data?.items ?? [])
    .filter((d) => d.is_listed)
    .map((d) => ({ id: d.id, name: d.filename, status: d.status === 'ready' ? 'Ready' : d.status, selectable: d.status === 'ready' }));
  const ownRows: Row[] = (own.currentData?.items ?? []).map((d) => ({
    id: d.id, name: d.filename ?? 'Removed file', status: ownStatus(d), expiresAt: d.expires_at,
    selectable: d.status === 'ready',
  }));
  const listed = [...sampleRows, ...ownRows].map((r) => r.id);
  const loaded = (samples.isSuccess || samples.isUninitialized) && (own.isSuccess || own.isUninitialized);
  useEffect(() => { if (loaded) dispatch(keepOnly(listed)); }, [loaded, listed.join(',')]);

  const used = quota.currentData?.used ?? ownRows.length;
  const limit = quota.currentData?.limit ?? caps.max_documents_per_user;
  const atLimit = limit !== null && used >= limit;
  const dailyDone = quota.currentData?.daily_uploads_remaining === 0;
  const total = sampleRows.filter((r) => r.selectable).length + ownRows.filter((r) => r.selectable).length;

  async function send(file: File, consentVersion: string) {
    setNotice('');
    const result = await upload({ file, consentVersion });
    if ('error' in result) return setNotice(errorMessage(result.error));
    if (result.data.duplicate) return setNotice(`${file.name} was already uploaded.`);
    if (caps.live_ai_enabled) {
      const indexed = await index(result.data.document.id);
      if ('error' in indexed) setNotice(`${file.name} was uploaded but not indexed: ${errorMessage(indexed.error)}`);
    }
  }

  function choose(file: File | undefined) {
    if (!file || !caps.current_consent_version) return;
    if (signedIn) void send(file, caps.current_consent_version);
    else setPending(file);
  }

  async function accept() {
    const file = pending;
    setPending(null);
    if (!file || !caps.current_consent_version) return;
    const created = await createSession(caps.current_consent_version);
    if ('error' in created) return setNotice(errorMessage(created.error));
    await dispatch(api.util.upsertQueryData('getSession', undefined, created.data));
    await send(file, caps.current_consent_version);
  }

  const toggle = (id: string) =>
    dispatch(setSelected(selected.includes(id) ? selected.filter((s) => s !== id) : [...selected, id]));
  const toggleAll = (ids: string[], on: boolean) =>
    dispatch(setSelected(on ? [...new Set([...selected, ...ids])] : selected.filter((s) => !ids.includes(s))));
  const onDrop = (event: DragEvent) => { event.preventDefault(); choose(event.dataTransfer.files[0]); };

  async function confirmDelete(id: string) {
    setConfirming(null);
    const result = await remove(id);
    if ('error' in result) setNotice(errorMessage(result.error));
  }

  return (
    <div>
      <p>
        {selected.length ? `${selected.length} selected files` : `All ${total} files`}
        {selected.length > 0 && <> <button type="button" onClick={() => dispatch(setSelected([]))}>Clear selection</button></>}
      </p>
      {caps.public_curated_enabled && (
        <Group title="Sample files" rows={sampleRows} selected={selected} onToggle={toggle} onToggleAll={toggleAll} />
      )}
      {workspaces ? (
        <>
          <Group title="Your files" rows={ownRows} selected={selected} onToggle={toggle} onToggleAll={toggleAll}>
            {(row) => confirming === row.id ? (
              <span role="group" aria-label={`Delete ${row.name}`}>
                {' '}{selected.length === 1 && selected[0] === row.id
                  ? 'This is your only selected file, so questions will use all files again. '
                  : ''}Delete this file?
                <button type="button" onClick={() => confirmDelete(row.id)}>Yes, delete</button>
                <button type="button" onClick={() => setConfirming(null)}>Keep</button>
              </span>
            ) : (
              <button type="button" aria-label={`Delete ${row.name}`} onClick={() => setConfirming(row.id)}>Delete</button>
            )}
          </Group>
          {limit !== null && <p>{used} of {limit} files used</p>}
          {atLimit && <p role="status">You have used all {limit} file slots. Delete a file to add another.</p>}
          {dailyDone && <p role="status">The daily upload limit is reached. Try again after it resets.</p>}
          <div onDrop={onDrop} onDragOver={(e) => e.preventDefault()}>
            <label>
              Upload a file
              <input
                type="file"
                disabled={atLimit || dailyDone || session.isLoading}
                onChange={(e) => { choose(e.target.files?.[0]); e.target.value = ''; }}
              />
            </label>
            <span> or drop it here</span>
          </div>
          {pending && <PrivacyNotice hours={caps.document_retention_hours} onAccept={accept} onCancel={() => setPending(null)} />}
          {notice && <p role="alert">{notice}</p>}
        </>
      ) : (
        <p>Uploads are not enabled on this server.</p>
      )}
    </div>
  );
}
