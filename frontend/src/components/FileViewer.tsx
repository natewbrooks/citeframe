import { useRef, useState } from 'react';
import { useDispatch } from 'react-redux';
import { useSearchParams } from 'react-router';
import {
  errorMessage,
  useGetFragmentsQuery,
  useGetOwnDocumentsQuery,
  useGetSessionQuery,
  useGetSamplesQuery,
  useIndexDocumentMutation,
  useRetryDocumentMutation,
  type Capabilities,
} from '../api/client';
import { setSelected } from '../selection';
import { EvidenceCard } from './EvidenceCard';
import { ErrorState, LoadingState } from './StateViews';

/** Text and locations of the file named by `?file=`, with its actions. */
export function FileViewer({ caps }: { caps: Capabilities }) {
  const [params] = useSearchParams();
  return <Viewer key={params.get('file')} caps={caps} />;
}

function Viewer({ caps }: { caps: Capabilities }) {
  const dispatch = useDispatch();
  const [params] = useSearchParams();
  const id = params.get('file');
  const highlight = params.get('fragment');
  const [offset, setOffset] = useState(0);
  const pageSize = useRef(0);
  const [notice, setNotice] = useState('');
  const samples = useGetSamplesQuery(undefined, { skip: !caps.public_curated_enabled });
  const session = useGetSessionQuery(undefined, { skip: !caps.visitor_workspaces_enabled });
  const own = useGetOwnDocumentsQuery(undefined, { skip: !session.data?.authenticated });
  const [retry] = useRetryDocumentMutation();
  const [index] = useIndexDocumentMutation();
  const sample = samples.data?.items.find((d) => d.id === id);
  const mine = own.data?.items.find((d) => d.id === id);
  const readable = (sample ?? mine)?.status === 'ready';
  const fragments = useGetFragmentsQuery(
    { id: id ?? '', own: !sample, offset }, { skip: !id || !readable });
  if (!id) return null;
  if (session.isLoading || samples.isLoading || own.isLoading) return <LoadingState />;
  const doc = sample ?? mine;
  if (!doc) return <ErrorState message="That file is not available." />;
  const name = doc.filename ?? 'Removed file';
  if (offset === 0 && fragments.data) pageSize.current = fragments.data.items.length;
  const total = fragments.data?.total ?? 0;

  async function act(run: Promise<{ error?: unknown }>) {
    const result = await run;
    setNotice(result.error ? errorMessage(result.error) : '');
  }

  return (
    <section aria-label="File viewer">
      <h2>{name}</h2>
      {sample ? (
        <p>Sample file. Read only.</p>
      ) : (
        <p>
          Text: {mine?.status === 'ready' ? 'ready' : mine?.status}. Search index: {mine?.index_status ?? 'none'}.
        </p>
      )}
      {!readable && <p>{mine?.status === 'failed' ? 'This file could not be read.' : `This file is ${mine?.status}.`}</p>}
      <button type="button" disabled={!readable} onClick={() => dispatch(setSelected([id]))}>
        Ask only about this file
      </button>
      {mine && (
        <>
          {readable && <a href={`/api/v1/personal/documents/${id}/download`}>Download</a>}
          {mine.status === 'failed' && (
            <button type="button" onClick={() => act(retry(id))}>Retry</button>
          )}
          {readable && caps.live_ai_enabled && mine.index_status !== 'indexed' && (
            <button type="button" onClick={() => act(index(id))}>Index again</button>
          )}
        </>
      )}
      {notice && <p role="alert">{notice}</p>}
      {fragments.isLoading && <LoadingState />}
      {fragments.error && <ErrorState message={errorMessage(fragments.error)} />}
      {fragments.data?.items.map((f) => (
        <div
          key={f.id}
          aria-current={f.id === highlight || undefined}
          ref={(el) => { if (f.id === highlight) el?.scrollIntoView?.(); }}
        >
          <EvidenceCard filename={name} locator={f.locator} content={f.content} />
        </div>
      ))}
      {total > pageSize.current && (
        <p>
          Showing {offset + 1} to {offset + (fragments.data?.items.length ?? 0)} of {total}.{' '}
          <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - pageSize.current))}>Previous</button>
          <button type="button" disabled={offset + pageSize.current >= total} onClick={() => setOffset(offset + pageSize.current)}>Next</button>
        </p>
      )}
    </section>
  );
}
