export interface Evidence {
  filename: string;
  locator: string;
  content: string;
}

export function EvidenceCard({ filename, locator, content }: Evidence) {
  return (
    <figure className="evidence">
      <figcaption>{filename} <code>{locator}</code></figcaption>
      <blockquote>{content}</blockquote>
    </figure>
  );
}
