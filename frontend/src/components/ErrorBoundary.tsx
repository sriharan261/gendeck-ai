import React from "react";

type Props = { children: React.ReactNode; fallback?: React.ReactNode };
type State = { hasError: boolean };

export class ErrorBoundary extends React.Component<Props, State> {
  state: State = { hasError: false };
  static getDerivedStateFromError(): State { return { hasError: true }; }
  componentDidCatch(error: Error, info: React.ErrorInfo) { console.error(error, info); }
  render() {
    if (this.state.hasError) {
      return this.props.fallback ?? (
        <main style={{ padding: "2rem", textAlign: "center" }}>
          <h1>Something went wrong.</h1>
          <button onClick={() => this.setState({ hasError: false })}>Try again</button>
        </main>
      );
    }
    return this.props.children;
  }
}
