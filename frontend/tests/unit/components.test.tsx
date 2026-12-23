import { fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import type { Quota } from '../../src/api/client';
import { bannerText } from '../../src/components/DemoBanner';
import { EvidenceCard } from '../../src/components/EvidenceCard';
import { overdueText } from '../../src/pages/Findings';
import { EmptyState, ErrorState, LoadingState } from '../../src/components/StateViews';
import { demo } from '../fixtures';

const quota = (over: Partial<Quota>): Quota => ({
  used: 0, limit: 2, daily_uploads_remaining: 10, daily_ai_jobs_remaining: 14,
  resets_in_seconds: 5400, live_ai_enabled: true, ...over,
});

test('banner numbers come from the capabilities and quota', () => {
  expect(bannerText(demo, quota({})).join(' ')).toBe(
    'Portfolio demo: add up to 2 files (5 MB each). Files are deleted 6 hours after upload. '
    + '20 AI requests a day, 14 left. Uses free Google Gemini, so Google may use what you submit. '
    + "Don't upload private files.");
});

test('banner leaves out uncapped limits and the remaining count without a session', () => {
  const text = bannerText({ ...demo, max_documents_per_user: null, document_retention_hours: null }).join(' ');
  expect(text).toContain('Portfolio demo. 20 AI requests a day. Uses');
  expect(text).not.toContain('deleted');
});

test('banner reports a reached limit with the reset time', () => {
  const text = bannerText(demo, quota({ daily_ai_jobs_remaining: 0, daily_uploads_remaining: 0 })).join(' ');
  expect(text).toContain('You used all 20 AI requests for today. Resets in 1 h 30 min.');
  expect(text).toContain('Daily upload limit reached.');
});

test('state views expose roles and a working retry', () => {
  const retry = vi.fn();
  render(<><LoadingState /><ErrorState message="Down" onRetry={retry} /><EmptyState title="Nothing" /></>);
  expect(screen.getByRole('status')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('Down');
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(retry).toHaveBeenCalledOnce();
  expect(screen.getByRole('heading', { name: 'Nothing' })).toBeVisible();
});

test('evidence shows the file, locator and text', () => {
  render(<EvidenceCard filename="findings.json" locator="findings[0]" content="F-001" />);
  expect(screen.getByText('findings.json')).toBeVisible();
  expect(screen.getByText('findings[0]')).toBeVisible();
  expect(screen.getByText('F-001')).toBeVisible();
});

test('deadline wording separates unknown, resolved, on time and overdue', () => {
  const base = { status: 'open', overdue: true, days_overdue: 3 };
  expect(overdueText(base)).toBe('3 days overdue');
  expect(overdueText({ ...base, days_overdue: 1 })).toBe('1 day overdue');
  expect(overdueText({ ...base, overdue: false, days_overdue: 0 })).toBe('Not overdue');
  expect(overdueText({ ...base, overdue: null, days_overdue: null })).toBe('Unknown');
  expect(overdueText({ status: 'resolved', overdue: false, days_overdue: null })).toBe('Resolved');
});
