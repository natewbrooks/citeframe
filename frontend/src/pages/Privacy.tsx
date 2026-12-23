import { errorMessage, useGetCapabilitiesQuery } from '../api/client';
import { ErrorState, LoadingState } from '../components/StateViews';

export function Privacy() {
  const { data: caps, error, isLoading, refetch } = useGetCapabilitiesQuery();
  if (isLoading) return <LoadingState />;
  if (!caps) return <ErrorState message={errorMessage(error)} onRetry={refetch} />;
  const hours = caps.document_retention_hours;
  return (
    <>
      <h1>Privacy</h1>
      <h2>What we store</h2>
      <p>The files you upload, the text taken from them, your questions and the answers. We don't ask for your name or email. A cookie recognizes your browser so you can see your files and chats again, and your browser remembers which files you selected.</p>
      <h2>Who receives it</h2>
      <p>Google's Gemini API receives your questions and the content of your files. This demo uses Google's free tier. Under its terms, Google can use this content and the answers to improve its products and machine learning, and human reviewers may read it. Google says it disconnects the content from our account before reviewers see it, but anything identifying written inside a file is still there. Railway hosts the website, database and file storage.</p>
      <h2>What we do with it</h2>
      <p>We show your files, answer your questions and keep the demo working. We don't sell it, use it for advertising, train AI with it ourselves, or share it with anyone other than Google and Railway.</p>
      <h2>When it is deleted</h2>
      <p>{hours === null ? 'Files are kept until you delete them.' : `You lose access to each file ${hours} hours after upload, and it is then removed from our storage, normally within ${caps.cleanup_interval_minutes} minutes.`} Deleting a file yourself starts removal straight away. Chats that used a removed file are removed with it. Other chats are removed after {caps.session_ttl_hours} hours without activity. Usage counts without any content may be kept longer to enforce limits. Our hosting provider may keep standard technical logs, such as IP addresses. We can't delete anything Google has already received.</p>
      <h2>Do not upload</h2>
      <p>Confidential, classified, medical, financial or other personal information, or files you don't have permission to share. This demo is for people aged 18 and over.</p>
      <h2>Where it works</h2>
      <p>AI chat and uploads are not available in the European Economic Area, the UK or Switzerland, because Google doesn't allow its free service to be offered there.</p>
      {caps.privacy_contact_email && (
        <p><strong>Questions?</strong> {caps.privacy_contact_email}</p>
      )}
    </>
  );
}
