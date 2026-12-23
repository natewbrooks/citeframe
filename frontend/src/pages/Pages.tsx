import { Link } from 'react-router';
import { errorMessage, useGetCapabilitiesQuery } from '../api/client';
import { FilesPanel } from '../components/FilesPanel';
import { EmptyState, ErrorState, LoadingState } from '../components/StateViews';

export function Workspace() {
  const { data: caps, error, isLoading, refetch } = useGetCapabilitiesQuery();
  if (isLoading) return <LoadingState />;
  if (!caps) return <ErrorState message={errorMessage(error)} onRetry={refetch} />;
  return (
    <>
      <h1>Workspace</h1>
      {!caps.live_ai_enabled && <p>Live AI is not configured. Samples and recorded examples still work.</p>}
      <FilesPanel caps={caps} />
    </>
  );
}

export function Findings() {
  return (
    <>
      <h1>Findings</h1>
      <EmptyState title="Findings are not available yet" />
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
