import { useEffect, useState } from "react";
import { api } from "./api";
import { useLoad } from "./components";
import { Datasets } from "./views/Datasets";
import { HypothesisDetail, Hypotheses } from "./views/Hypotheses";
import { InspectorDetail, InspectorList } from "./views/Inspector";
import { ModelDetailView, Models } from "./views/Models";
import { Outputs, ProvenanceDetail } from "./views/Provenance";
import { RunDetail, Runs } from "./views/Runs";

const NAV: [string, string][] = [
  ["/models", "Models"], ["/datasets", "Datasets"], ["/runs", "Executions"], ["/hypotheses", "Hypotheses"],
  ["/provenance", "Provenance"], ["/fhir", "FHIR inspector"],
];

function useHash() {
  const [hash, setHash] = useState(window.location.hash.slice(1) || "/models");
  useEffect(() => {
    const on = () => setHash(window.location.hash.slice(1) || "/models");
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash;
}

function route(path: string) {
  const [, section, a, b] = path.split("/");
  switch (section) {
    case "models": return a ? <ModelDetailView id={a} /> : <Models />;
    case "datasets": return <Datasets />;
    case "runs": return a ? <RunDetail id={a} /> : <Runs />;
    case "hypotheses": return a ? <HypothesisDetail id={a} /> : <Hypotheses />;
    case "provenance": return a ? <ProvenanceDetail id={a} /> : <Outputs />;
    case "fhir": return a && b ? <InspectorDetail refStr={`${a}/${b}`} /> : <InspectorList />;
    default: return <p>Not found: {path}</p>;
  }
}

export function App() {
  const path = useHash();
  const health = useLoad(api.health);
  const hapi = health.data?.hapi_fhir as { reachable: boolean; base: string } | undefined;
  return (
    <>
      <header>
        <h1>life2vec-fhir</h1>
        <span className="badge synthetic">SYNTHETIC DATA ONLY</span>
        <nav>{NAV.map(([to, label]) => (
          <a key={to} href={`#${to}`} className={path.startsWith(to) ? "active" : ""}>{label}</a>))}</nav>
        <span className="muted status">
          {health.error ? `API unreachable: ${health.error}` : hapi ? `HAPI FHIR ${hapi.reachable ? "up" : "DOWN"} (${hapi.base})` : ""}
        </span>
      </header>
      <main>{route(path)}</main>
    </>
  );
}
