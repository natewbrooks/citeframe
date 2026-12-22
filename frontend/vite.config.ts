import { defineConfig } from 'vite';

export default defineConfig({
  server: {
    strictPort: true,
    proxy: { '/api': 'http://backend:8000' },
  },
});
