import type { Capabilities } from '../src/api/client';

export const demo: Capabilities = {
  deployment_mode: 'demo', is_demo: true, visitor_workspaces_enabled: true,
  live_ai_enabled: true, effective_as_of: '2026-12-22', public_curated_enabled: true,
  admin_api_enabled: false, current_consent_version: 'v1', consent_notice: 'notice', privacy_contact_email: 'privacy@example.com',
  max_upload_bytes: 5 * 1024 * 1024, max_pdf_pages: 20, max_documents_per_user: 2,
  document_retention_hours: 6, daily_uploads_per_user: 10, daily_ai_jobs_per_user: 20,
  daily_uploads_global: 100, daily_ai_jobs_global: 500, max_chat_sessions: 5,
  max_turns_per_session: 20, session_ttl_hours: 6, cleanup_interval_minutes: 15,
};
