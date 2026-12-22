import { Component, type ReactNode } from 'react';
import { ErrorState } from './StateViews';

export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed
      ? <ErrorState message="Something went wrong. Reload the page." />
      : this.props.children;
  }
}
