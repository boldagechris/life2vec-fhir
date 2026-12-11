import { useState } from "react";
import { api } from "../api";
import { Hash, JsonView, Link, Loaded, useLoad } from "../components";

export function Datasets() {
  const datasets = useLoad(api.datasets);
  const [open, setOpen] = useState<string | null>(null);
  const manifest = useLoad(() => (open ? api.datasetManifest(open) : Promise.resolve(null)), [open]);
  return (
    <section>
      <h2>Dataset registry</h2>
      <p className="banner">All datasets are SYNTHETIC simulations. They are not observations of real persons.</p>
      <Loaded state={datasets}>
        {(ds) => ds.map((d) => (
          <article key={d.id} className="panel">
            <h3>{d.id} <span className="muted">v{d.version} · schema {d.schema_version}</span></h3>
            <dl>
              <dt>Persons</dt><dd>{d.population_size}</dd>
              <dt>Checksum (SHA-256)</dt><dd><Hash value={d.checksum_sha256} /></dd>
              <dt>Generated</dt><dd>{d.generated_at.slice(0, 19)} by run <Link to={`/runs/${d.data_generation_run_id}`}>{d.data_generation_run_id.slice(0, 8)}</Link></dd>
            </dl>
            <table>
              <thead><tr><th>Source category</th><th>Domain</th><th>Description</th></tr></thead>
              <tbody>{Object.entries(d.source_categories).map(([k, v]) => (
                <tr key={k}><td>{k}</td><td><span className={`badge ${v.domain === "healthcare" ? "synthetic" : "plain"}`}>{v.domain}</span></td><td>{v.description}</td></tr>))}</tbody>
            </table>
            <button onClick={() => setOpen(open === d.id ? null : d.id)}>{open === d.id ? "Hide" : "Show"} documentation</button>
            {open === d.id && (
              <Loaded state={manifest}>
                {(m) => m && (
                  <>
                    <h4>Known synthetic relationships</h4>
                    <ul>{(m.known_relationships as { id: string; description: string }[]).map((r) => <li key={r.id}><b>{r.id}</b>: {r.description}</li>)}</ul>
                    <h4>Known limitations</h4>
                    <ul>{(m.known_limitations as string[]).map((l) => <li key={l}>{l}</li>)}</ul>
                    <h4>Variables</h4>
                    <table><tbody>{Object.entries(m.variables as Record<string, { definition: string }>).map(([k, v]) => (
                      <tr key={k}><th>{k}</th><td>{v.definition}</td></tr>))}</tbody></table>
                    <JsonView value={m} />
                  </>
                )}
              </Loaded>
            )}
          </article>
        ))}
      </Loaded>
    </section>
  );
}
