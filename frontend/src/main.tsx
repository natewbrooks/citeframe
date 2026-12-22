import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router';
import { App } from './App';
import { makeStore } from './store';
import './styles.css';

createRoot(document.getElementById('root')!).render(
  <BrowserRouter>
    <App store={makeStore()} />
  </BrowserRouter>,
);
