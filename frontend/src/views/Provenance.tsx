import { useMemo } from "react";
import { api, Graph } from "../api";
import { AiBadge, JsonView, Link, Loaded, useLoad } from "../components";

export function Outputs() {
  const outputs = useLoad(api.outputs);
  return (
    <section>
      <h2>Provenance explorer</h2>
      <p className="muted">AI-asserted outputs found in exported bundles. Pick one to trace it back, through HAPI FHIR,
        to its inference run, model, training run, preprocessing and synthetic dataset.</p>
      <Loaded state={outputs}>
        {(os) => (
          <table>
            <thead><tr><th>Output</th><th>Type</th><th>Status</th><th>Label</th></tr></thead>
            <tbody>{os.map((o) => (
              <tr key={o.id}>
                <td><Link to={`/provenance/${o.id}`}>{o.label}</Link></td>
                <td>{o.resourceType}</td><td>{o.status ?? "—"}</td><td><AiBadge ai={o.ai_asserted} /></td>
              </tr>))}</tbody>
          </table>
        )}
      </Loaded>
    </section>
  );
}

const W = 230, H = 46, GX = 70, GY = 16;

/** Layered layout: column = derivation depth from the output along the traced lineage. */
function layout(g: Graph) {
  const trace = new Set(g.trace);
  const depth = new Map<string, number>([[g.start, 0]]);
  const queue = [g.start];
  while (queue.length) {
    const n = queue.shift()!;
    for (const e of g.edges) {
      if (e.source === n && trace.has(e.target) && !depth.has(e.target) && !["about", "part-of-study"].includes(e.relation)) {
        depth.set(e.target, depth.get(n)! + 1);
        queue.push(e.target);
      }
    }
  }
  // Relationships recorded only in execution manifests (output files, checkpoints): one column further
  for (const e of g.edges) {
    if (e.origin === "manifest" && depth.has(e.source) && !depth.has(e.target)) depth.set(e.target, depth.get(e.source)! + 1);
  }
  const cols = new Map<number, string[]>();
  depth.forEach((d, n) => cols.set(d, [...(cols.get(d) ?? []), n]));
  const pos = new Map<string, { x: number; y: number }>();
  cols.forEach((ns, d) => ns.forEach((n, i) => pos.set(n, { x: 10 + d * (W + GX), y: 10 + i * (H + GY) })));
  const width = 20 + cols.size * (W + GX);
  const height = 20 + Math.max(...[...cols.values()].map((c) => c.length)) * (H + GY);
  return { pos, width, height };
}

function GraphView({ g }: { g: Graph }) {
  const { pos, width, height } = useMemo(() => layout(g), [g]);
  const nodes = new Map(g.nodes.map((n) => [n.id, n]));
  const edges = g.edges.filter((e) => pos.has(e.source) && pos.has(e.target));
  return (
    <div className="graph">
      <svg width={width} height={height} role="img" aria-label="Provenance graph">
        <defs><marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto">
          <path d="M0,0 L10,5 L0,10 z" className="arrowhead" /></marker></defs>
        {edges.map((e, i) => {
          const a = pos.get(e.source)!, b = pos.get(e.target)!;
          return <line key={i} x1={a.x + W} y1={a.y + H / 2} x2={b.x} y2={b.y + H / 2}
            className={`edge ${e.origin}`} markerEnd="url(#arrow)"><title>{`${e.relation} (${e.origin})`}</title></line>;
        })}
        {[...pos.entries()].map(([id, p]) => {
          const n = nodes.get(id);
          const href = n?.resourceType ? `#/fhir/${id}` : undefined;
          return (
            <a key={id} href={href}>
              <g transform={`translate(${p.x},${p.y})`}>
                <rect width={W} height={H} rx={4} className={`node ${n?.ai_asserted ? "ai" : ""} ${n?.resourceType ? "" : "file"}`} />
                <text x={8} y={18} className="ntype">{n?.resourceType ?? "manifest-only"}{n?.ai_asserted ? " · AIAST" : ""}</text>
                <text x={8} y={35} className="nlabel">{(n?.label ?? id).slice(0, 34)}</text>
                <title>{id}</title>
              </g>
            </a>
          );
        })}
      </svg>
    </div>
  );
}

export function ProvenanceDetail({ id }: { id: string }) {
  const graph = useLoad(() => api.outputGraph(id), [id]);
  const prov = useLoad(() => api.outputProvenance(id), [id]);
  return (
    <section>
      <h2>Provenance of <code>{id}</code></h2>
      <p className="muted">Columns show derivation depth from the output (left). Red borders mark AI-asserted resources.
        Solid edges are FHIR references; dashed edges are relationships recorded only in execution manifests. Click a
        node to inspect it.</p>
      <Loaded state={graph}>
        {(g) => (
          <>
            <GraphView g={g} />
            <p className="muted">{g.source}: {g.nodes.length} nodes, {g.trace.length} on the lineage.</p>
          </>
        )}
      </Loaded>
      <Loaded state={prov}>
        {(p) => (
          <>
            <h3>Provenance records on the lineage</h3>
            <table>
              <thead><tr><th>Activity</th><th>Profile</th><th>Occurred</th><th>Targets</th></tr></thead>
              <tbody>{p.lineage.map((r) => {
                const rec = r as { id: string; activity?: { text?: string }; meta?: { profile?: string[] };
                  occurredPeriod?: { start: string; end: string }; target: { reference: string }[] };
                return (
                  <tr key={rec.id}>
                    <td><Link to={`/fhir/Provenance/${rec.id}`}>{rec.activity?.text}</Link></td>
                    <td>{rec.meta?.profile?.[0]?.split("/").pop() ?? "base Provenance"}</td>
                    <td>{rec.occurredPeriod?.start.slice(0, 19)}</td>
                    <td>{rec.target.length}</td>
                  </tr>);
              })}</tbody>
            </table>
            <JsonView value={p} />
          </>
        )}
      </Loaded>
    </section>
  );
}
