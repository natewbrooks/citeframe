import { createApi, fetchBaseQuery } from '@reduxjs/toolkit/query/react';
import type { components } from './schema';

export type Capabilities = components['schemas']['Capabilities'];
export type SessionBody = components['schemas']['SessionBody'];
export type Quota = components['schemas']['Quota'];
export type ErrorBody = components['schemas']['ErrorBody'];

export const api = createApi({
  reducerPath: 'api',
  baseQuery: fetchBaseQuery({
    baseUrl: new URL('/api/v1', window.location.origin).href,
    credentials: 'include',
  }),
  endpoints: (build) => ({
    getCapabilities: build.query<Capabilities, void>({ query: () => '/capabilities' }),
    getSession: build.query<SessionBody, void>({ query: () => '/session' }),
    getQuota: build.query<Quota, void>({ query: () => '/personal/quota' }),
  }),
});

export const { useGetCapabilitiesQuery, useGetSessionQuery, useGetQuotaQuery } = api;

/** The server's error message, or a generic one when the request never got an answer. */
export function errorMessage(error: unknown): string {
  const data = (error as { data?: Partial<ErrorBody> } | undefined)?.data;
  return data?.error?.message ?? 'The server could not be reached.';
}
