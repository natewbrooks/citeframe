import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { App } from '../../src/App';

test('the foundation exposes an accessible title and real readiness link', () => {
  render(<App />);
  expect(screen.getByRole('heading', { name: 'Citeframe', level: 1 })).toBeVisible();
  expect(screen.getByRole('link', { name: 'Check backend readiness' }))
    .toHaveAttribute('href', '/api/v1/health/ready');
});
