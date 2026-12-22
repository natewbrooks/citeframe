import { createSlice, type PayloadAction } from '@reduxjs/toolkit';

const KEY = 'citeframe.selection';

/** Saved file IDs. A missing or unreadable store means nothing selected. */
export function loadSelection(): string[] {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(KEY) ?? '[]');
    return Array.isArray(ids) ? ids.filter((id) => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

export function saveSelection(ids: string[]) {
  try {
    localStorage.setItem(KEY, JSON.stringify(ids));
  } catch {
    // Storage may be blocked. The selection then lasts until reload.
  }
}

/** Selected file IDs. An empty list means every file. */
export const selection = createSlice({
  name: 'selection',
  initialState: () => ({ ids: loadSelection() }),
  reducers: {
    setSelected: (state, action: PayloadAction<string[]>) => { state.ids = action.payload; },
    keepOnly: (state, action: PayloadAction<string[]>) => {
      const kept = state.ids.filter((id) => action.payload.includes(id));
      if (kept.length !== state.ids.length) state.ids = kept;
    },
  },
});

export const { setSelected, keepOnly } = selection.actions;
