import { Link } from 'react-router';
import { errorMessage, useGetCapabilitiesQuery } from '../api/client';
import { Chat } from '../components/Chat';
import { FileViewer } from '../components/FileViewer';
import { FilesPanel } from '../components/FilesPanel';
import { ErrorState, LoadingState } from '../components/StateViews';

export function Workspace() {
  const { data: caps, error, isLoading, refetch } = useGetCapabilitiesQuery();
  if (isLoading) return <LoadingState />;
  if (!caps) return <ErrorState message={errorMessage(error)} onRetry={refetch} />;
  return (
    <>
      <h1>Workspace</h1>
      {!caps.live_ai_enabled && <p>Live AI is not configured. Samples and recorded examples still work.</p>}
      <div className="workspace">
        <FilesPanel caps={caps} />
        <FileViewer caps={caps} />
        <Chat caps={caps} />
      </div>
    </>
  );
}

export function NotFound() {
  return (
    <>
      <h1>Page not found</h1>
      <p>That page does not exist. <Link to="/">Go to the workspace</Link>.</p>
    </>
  );
}
