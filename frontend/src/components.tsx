import { ReactNode, useEffect, useState } from "react";
import { SecurityLabel } from "./api";

/** Load data with explicit loading and error states (no silent failures). */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[] = []) {
  const [state, setState] = useState<{ data?: T; error?: string; loading: boolean }>({ loading: true });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setState((s) => ({ ...s, loading: true }));
    load().then(
      (data) => live && setState({ data, loading: false }),
      (e: Error) => live && setState({ error: e.message, loading: false }),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { ...state, reload: () => setTick((t) => t + 1) };
}

export function Loaded<T>({ state, children }: { state: { data?: T; error?: string; loading: boolean }; children: (d: T) => ReactNode }) {
  if (state.error) return <p className="error">Error: {state.error}</p>;
  if (state.loading && state.data === undefined) return <p className="muted">Loading…</p>;
  return <>{state.data !== undefined && children(state.data)}</>;
}

/** Must Support display of the AI-asserted label (project obligation for consumers, gap G-22). */
export function AiBadge({ ai }: { ai: boolean }) {
  return ai ? (
    <span className="badge ai" title="meta.security v3-ObservationValue#AIAST: produced or influenced by an AI model">
      AI-asserted (AIAST)
    </span>
  ) : (
    <span className="badge plain" title="No AIAST security label">not AI-asserted</span>
  );
}

export function Labels({ labels }: { labels: SecurityLabel[] }) {
  return (
    <span className="labels">
      {labels.map((l) => (
        <span key={`${l.system}|${l.code}`} className={`badge ${l.code === "AIAST" ? "ai" : l.code === "HTEST" ? "synthetic" : "plain"}`}
          title={`${l.system}#${l.code}`}>
          {l.code}{l.meaning ? ` — ${l.meaning}` : ""}
        </span>
      ))}
    </span>
  );
}

export function Flag({ ok, yes, no }: { ok: boolean; yes: string; no: string }) {
  return <span className={`badge ${ok ? "good" : "plain"}`}>{ok ? yes : no}</span>;
}

export function JsonView({ value, open = false }: { value: unknown; open?: boolean }) {
  return (
    <details open={open}>
      <summary>Raw JSON</summary>
      <pre className="json">{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}

export function Hash({ value }: { value: string }) {
  return <code title={value}>{value.slice(0, 12)}…</code>;
}

export function fmt(x: unknown, digits = 3): string {
  if (x === null || x === undefined) return "—";
  if (typeof x === "number") return Number.isInteger(x) ? String(x) : x.toFixed(digits);
  return String(x);
}

export function Link({ to, children }: { to: string; children: ReactNode }) {
  return <a href={`#${to}`}>{children}</a>;
}
