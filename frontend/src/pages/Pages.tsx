import { Link } from 'react-router';
import { errorMessage, useGetCapabilitiesQuery } from '../api/client';
import { EmptyState, ErrorState, LoadingState } from '../components/StateViews';

export function Workspace() {
  const { data: caps, error, isLoading, refetch } = useGetCapabilitiesQuery();
  if (isLoading) return <LoadingState />;
  if (!caps) return <ErrorState message={errorMessage(error)} onRetry={refetch} />;
  return (
    <>
      <h1>Workspace</h1>
      <EmptyState title="No files yet">
        {caps.visitor_workspaces_enabled
          ? 'Your files and chat will appear here.'
          : 'Uploads are not enabled on this server. Samples and recorded examples still work.'}
        {caps.live_ai_enabled ? '' : ' Live AI is not configured.'}
      </EmptyState>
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
