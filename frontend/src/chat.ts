import { createSlice } from '@reduxjs/toolkit';

const KEY = 'citeframe.chat';

/** The last open chat ID. A missing or blocked store means none. */
export function loadChatId(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function saveChatId(id: string | null) {
  try {
    if (id) localStorage.setItem(KEY, id);
    else localStorage.removeItem(KEY);
  } catch {
    // Storage may be blocked. The newest chat opens after a reload.
  }
}

/** A summary asked for outside the chat, which the chat sends once it can. */
export const summaryRequest = createSlice({
  name: 'summaryRequest',
  initialState: { pending: false },
  reducers: {
    requestSummary: (state) => { state.pending = true; },
    clearSummary: (state) => { state.pending = false; },
  },
});

export const { requestSummary, clearSummary } = summaryRequest.actions;
