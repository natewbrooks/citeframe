import { createRoot } from 'react-dom/client';

createRoot(document.getElementById('root')!).render(
  <main>
    <h1>Citeframe</h1>
    <p>From documents to defensible answers.</p>
    <p>Development foundation. Document processing and chat are not available yet.</p>
    <a href="/api/v1/health/ready">Check backend readiness</a>
  </main>,
);
