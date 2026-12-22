import { useState } from 'react';
import { Link } from 'react-router';
import {
  useGetCapabilitiesQuery,
  useGetQuotaQuery,
  useGetSessionQuery,
  type Capabilities,
  type Quota,
} from '../api/client';

const MIB = 1024 * 1024;

function resetTime(seconds: number | null): string {
  if (seconds === null) return '';
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.ceil((seconds % 3600) / 60);
  return ` Resets in ${hours ? `${hours} h ` : ''}${minutes} min.`;
}

/** Banner sentences from the effective limits. Unset limits are left out. */
export function bannerText(caps: Capabilities, quota?: Quota): string[] {
  const parts: string[] = [];
  const files = caps.max_documents_per_user;
  const size = caps.max_upload_bytes;
  if (files !== null) {
    const limit = size === null ? '' : ` (${Number((size / MIB).toFixed(1))} MB each)`;
    parts.push(`Portfolio demo: add up to ${files} files${limit}.`);
  } else {
    parts.push('Portfolio demo.');
  }
  if (caps.document_retention_hours !== null) {
    parts.push(`Files are deleted ${caps.document_retention_hours} hours after upload.`);
  }
  const jobs = caps.daily_ai_jobs_per_user;
  if (jobs !== null) {
    const left = quota?.daily_ai_jobs_remaining;
    parts.push(left === 0
      ? `You used all ${jobs} AI requests for today.${resetTime(quota!.resets_in_seconds)}`
      : `${jobs} AI requests a day${left == null ? '' : `, ${left} left`}.`);
  }
  if (quota?.daily_uploads_remaining === 0) {
    parts.push(`Daily upload limit reached.${resetTime(quota.resets_in_seconds)}`);
  }
  parts.push('Uses free Google Gemini, so Google may use what you submit.');
  parts.push("Don't upload private files.");
  return parts;
}

export function DemoBanner() {
  const [open, setOpen] = useState(false);
  const caps = useGetCapabilitiesQuery().data;
  const session = useGetSessionQuery(undefined, {
    skip: !caps?.is_demo || !caps.visitor_workspaces_enabled,
  });
  const quota = useGetQuotaQuery(undefined, { skip: !session.data?.authenticated });
  if (!caps?.is_demo) return null;
  return (
    <aside className="banner" aria-label="Demo notice">
      <p id="banner-text" className={open ? '' : 'clamp'}>
        {bannerText(caps, quota.data).join(' ')} <Link to="/privacy">Details</Link>
      </p>
      <button
        type="button"
        className="banner-toggle"
        aria-expanded={open}
        aria-controls="banner-text"
        onClick={() => setOpen(!open)}
      >
        {open ? 'Less' : 'More'}
      </button>
    </aside>
  );
}
