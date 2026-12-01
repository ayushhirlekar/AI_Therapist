import React from 'react';
import './ErrorBoundary.css';

/**
 * Catches render errors so one broken component doesn't blank the whole app.
 *
 * Without this, a thrown error in any page unmounts the entire React tree and
 * the user is left looking at a white screen with no way back — a bad outcome
 * anywhere, and a worse one in the middle of a difficult conversation.
 */
class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    // No error-reporting service is wired up; the console is what we have.
    console.error('Unhandled UI error:', error, info?.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;

    return (
      <div className="crash">
        <div className="crash-card">
          <h1>Something went wrong on this screen</h1>
          <p>
            Your conversations are saved on the server and aren&apos;t affected.
            Reloading usually clears it.
          </p>
          <div className="crash-actions">
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => window.location.reload()}
            >
              Reload
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                window.location.href = '/';
              }}
            >
              Back to start
            </button>
          </div>
          <details className="crash-detail">
            <summary>Technical detail</summary>
            <pre>{String(this.state.error?.stack || this.state.error)}</pre>
          </details>
        </div>
      </div>
    );
  }
}

export default ErrorBoundary;
