import React from "react";

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, ErrorBoundaryState> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, message: "" };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { hasError: true, message: error.message || "Unexpected application error" };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          role="alert"
          style={{
            minHeight: "100vh",
            display: "grid",
            placeItems: "center",
            padding: 24,
            background: "var(--bg-canvas, #0b1020)",
            color: "var(--text-primary, #f8fafc)",
          }}
        >
          <div style={{ maxWidth: 460, textAlign: "center" }}>
            <h1 style={{ fontSize: "1.5rem", marginBottom: 8 }}>Something went wrong</h1>
            <p style={{ color: "var(--text-muted, #94a3b8)", marginBottom: 20 }}>
              {this.state.message}
            </p>
            <button
              type="button"
              onClick={() => window.location.reload()}
              style={{
                padding: "10px 18px",
                borderRadius: 10,
                border: "none",
                background: "var(--brand-primary, #2563eb)",
                color: "#fff",
                cursor: "pointer",
                fontWeight: 600,
              }}
            >
              Reload NexaPay
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
