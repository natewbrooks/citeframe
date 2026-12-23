import { Provider } from 'react-redux';
import { Route, Routes } from 'react-router';
import { ErrorBoundary } from './components/ErrorBoundary';
import { Layout } from './components/Layout';
import { Findings } from './pages/Findings';
import { NotFound, Workspace } from './pages/Pages';
import { Privacy } from './pages/Privacy';
import type { AppStore } from './store';

export function App({ store }: { store: AppStore }) {
  return (
    <Provider store={store}>
      <ErrorBoundary>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Workspace />} />
            <Route path="findings" element={<Findings />} />
            <Route path="privacy" element={<Privacy />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Routes>
      </ErrorBoundary>
    </Provider>
  );
}
