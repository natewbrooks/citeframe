import { configureStore } from '@reduxjs/toolkit';
import { api } from './api/client';
import { summaryRequest } from './chat';
import { saveSelection, selection } from './selection';

export function makeStore() {
  const store = configureStore({
    reducer: { [api.reducerPath]: api.reducer, selection: selection.reducer, summaryRequest: summaryRequest.reducer },
    middleware: (getDefault) => getDefault().concat(api.middleware),
  });
  let saved = store.getState().selection.ids;
  store.subscribe(() => {
    const ids = store.getState().selection.ids;
    if (ids !== saved) saveSelection((saved = ids));
  });
  return store;
}

export type AppStore = ReturnType<typeof makeStore>;
export type RootState = ReturnType<AppStore['getState']>;
export type AppDispatch = AppStore['dispatch'];
