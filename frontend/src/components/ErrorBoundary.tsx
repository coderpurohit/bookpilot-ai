import * as React from "react";

/** Catches a crash in any page so the app shows a message with a Reload button instead of a
 * blank screen. `resetKey` (e.g. the URL) clears the error when the user goes to another page. */
export class ErrorBoundary extends React.Component<{ children: React.ReactNode; resetKey?: string }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error("BookPilot page error:", error, info.componentStack);
  }

  componentDidUpdate(prev: { resetKey?: string }) {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.setState({ error: null });
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div role="alert" className="mx-auto my-16 max-w-xl rounded-2xl border border-white/10 bg-navy-950/60 p-8 text-center">
        <h2 className="font-display text-2xl">Something went wrong on this page</h2>
        <p className="mt-3 text-sm text-muted-foreground">
          Your project is saved. Reload the page to continue. If it happens again, open another tab and come back.
        </p>
        <pre className="mt-4 max-h-32 overflow-auto rounded bg-black/30 p-3 text-left text-xs text-muted-foreground">{String(this.state.error.message || this.state.error)}</pre>
        <div className="mt-6 flex justify-center gap-3">
          <button className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-medium text-navy-950 hover:bg-emerald-400" onClick={() => window.location.reload()}>Reload</button>
          <button className="rounded-lg border border-white/15 px-4 py-2 text-sm hover:bg-white/5" onClick={() => this.setState({ error: null })}>Try again</button>
        </div>
      </div>
    );
  }
}
