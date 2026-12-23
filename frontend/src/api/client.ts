import { createApi, fetchBaseQuery } from '@reduxjs/toolkit/query/react';
import type { components, paths } from './schema';

type Schemas = components['schemas'];
export type Capabilities = Schemas['Capabilities'];
export type SessionBody = Schemas['SessionBody'];
export type Quota = Schemas['Quota'];
export type ErrorBody = Schemas['ErrorBody'];
export type OwnedDocument = Schemas['OwnedDocument'];
export type CuratedDocument = Schemas['CuratedDocument'];
export type FragmentList = Schemas['FragmentList'];
export type Finding = Schemas['Finding'];
export type FindingList = Schemas['FindingList'];
export type Evidence = Schemas['Evidence'];
export type FindingQuery = NonNullable<paths['/api/v1/findings']['get']['parameters']['query']>;

export interface Upload { document: OwnedDocument; duplicate: boolean }

/** The session query's CSRF token, which every change must send. */
function csrfToken(state: unknown): string | null | undefined {
  return api.endpoints.getSession.select()(state as never).data?.csrf_token;
}

export const api = createApi({
  reducerPath: 'api',
  baseQuery: fetchBaseQuery({
    baseUrl: new URL('/api/v1', window.location.origin).href,
    credentials: 'include',
    prepareHeaders: (headers, { getState }) => {
      const token = csrfToken(getState());
      if (token) headers.set('X-CSRF-Token', token);
    },
  }),
  tagTypes: ['Quota', 'Documents'],
  endpoints: (build) => ({
    getCapabilities: build.query<Capabilities, void>({ query: () => '/capabilities' }),
    getSession: build.query<SessionBody, void>({ query: () => '/session' }),
    createSession: build.mutation<SessionBody, string>({
      query: (consent_version) => ({ url: '/session', method: 'POST', body: { consent_version } }),
    }),
    getQuota: build.query<Quota, void>({ query: () => '/personal/quota', providesTags: ['Quota'] }),
    getSamples: build.query<{ items: CuratedDocument[] }, void>({ query: () => '/documents' }),
    getOwnDocuments: build.query<{ items: OwnedDocument[] }, void>({
      query: () => '/personal/documents',
      providesTags: ['Documents'],
    }),
    uploadDocument: build.mutation<Upload, { file: File; consentVersion: string }>({
      query: ({ file, consentVersion }) => {
        const body = new FormData();
        body.set('file', file);
        body.set('consent_version', consentVersion);
        return { url: '/personal/documents', method: 'POST', body };
      },
      transformResponse: (document: OwnedDocument, meta) => ({
        document, duplicate: meta?.response?.status === 200,
      }),
      invalidatesTags: ['Documents', 'Quota'],
    }),
    getFindings: build.query<FindingList, FindingQuery>({
      query: (params) => {
        const search = new URLSearchParams();
        for (const [key, value] of Object.entries(params)) {
          if (value !== undefined && value !== null && value !== '') search.set(key, String(value));
        }
        return `/findings?${search}`;
      },
    }),
    getEvidence: build.query<Evidence, string>({ query: (id) => `/evidence/${id}` }),
    getFragments: build.query<FragmentList, { id: string; own: boolean; offset: number }>({
      query: ({ id, own, offset }) =>
        `${own ? '/personal' : ''}/documents/${id}/fragments?offset=${offset}`,
    }),
    retryDocument: build.mutation<OwnedDocument, string>({
      query: (id) => ({ url: `/personal/documents/${id}/retry`, method: 'POST' }),
      invalidatesTags: ['Documents'],
    }),
    indexDocument: build.mutation<OwnedDocument, string>({
      query: (id) => ({ url: `/personal/documents/${id}/index`, method: 'POST' }),
      invalidatesTags: ['Documents'],
    }),
    deleteDocument: build.mutation<void, string>({
      query: (id) => ({ url: `/personal/documents/${id}`, method: 'DELETE' }),
      invalidatesTags: ['Documents', 'Quota'],
    }),
  }),
});

export const {
  useGetCapabilitiesQuery, useGetSessionQuery, useCreateSessionMutation, useGetQuotaQuery,
  useGetSamplesQuery, useGetOwnDocumentsQuery, useGetFragmentsQuery, useGetFindingsQuery, useGetEvidenceQuery, useRetryDocumentMutation, useUploadDocumentMutation,
  useIndexDocumentMutation, useDeleteDocumentMutation,
} = api;

/** The server's error message, or a generic one when the request never got an answer. */
export function errorMessage(error: unknown): string {
  const data = (error as { data?: Partial<ErrorBody> } | undefined)?.data;
  return data?.error?.message ?? 'The server could not be reached.';
}
