/** The disclosure shown before the first upload or question. */
export function PrivacyNotice({ hours, onAccept, onCancel }: {
  hours: number | null; onAccept: () => void; onCancel: () => void;
}) {
  const deletion = hours === null
    ? 'We delete each file when you delete it'
    : `We delete each file ${hours} hours after upload, or sooner if you delete it`;
  return (
    <section className="state" aria-label="Privacy notice">
      <p>
        <strong>Before you start.</strong> Your questions and files are sent to Google's <strong>free</strong> Gemini AI
        service to create answers. On the free service, <strong>Google can use what you submit to improve its products
        and AI, and people at Google may read it.</strong> We use your files only to run this demo: we don't sell them,
        use them for advertising, or train AI with them ourselves. {deletion}, but we can't delete what Google has
        received. <strong>Do not upload confidential, personal or sensitive files.</strong>
      </p>
      <button type="button" onClick={onAccept}>I understand</button>
      <button type="button" onClick={onCancel}>Cancel</button>
    </section>
  );
}
