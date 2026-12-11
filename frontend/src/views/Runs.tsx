import { useEffect, useState } from "react";
import { api, RunSummary } from "../api";
import { JsonView, Link, Loaded, useLoad } from "../components";

export function Runs() {
  const runs = useLoad(api.runs);
  const models = useLoad(api.models);
  const datasets = useLoad(api.datasets);
  const [message, setMessage] = useState<string>("");
  const active = runs.data?.some((r) => r.record === "job" && ["queued", "running"].includes(r.status));

  // Poll while a background job is active so its state changes are observable
  useEffect(() => {
    if (!active) return;
    const t = setInterval(runs.reload, 2000);
    return () => clearInterval(t);
  }, [active]); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = async (start: () => Promise<RunSummary>) => {
    try {
      const job = await start();
      setMessage(`Job ${job.id} ${job.status}`);
      runs.reload();
    } catch (e) {
      setMessage((e as Error).message);
    }
  };

  return (
    <section>
      <h2>Execution registry</h2>
      <div className="panel forms">
        <form onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          submit(() => api.startTraining({ dataset_id: f.get("dataset"), config: { model: { num_epochs: Number(f.get("epochs")) } } }));
        }}>
          <b>Train</b>{" "}
          <select name="dataset">{datasets.data?.map((d) => <option key={d.id}>{d.id}</option>)}</select>{" "}
          epochs <input name="epochs" type="number" min={1} max={50} defaultValue={5} />{" "}
          <button type="submit">Start training job</button>
        </form>
        <form onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          submit(() => api.startInference({ model_id: f.get("model"), analyse: f.get("analyse") === "on",
            export: f.get("export") === "on", publish: f.get("publish") === "on" }));
        }}>
          <b>Infer</b>{" "}
          <select name="model">{models.data?.map((m) => <option key={m.id} value={m.id}>{m.version}</option>)}</select>{" "}
          <label><input type="checkbox" name="analyse" defaultChecked /> hypotheses</label>{" "}
          <label><input type="checkbox" name="export" defaultChecked /> export + validate</label>{" "}
          <label><input type="checkbox" name="publish" /> publish to HAPI</label>{" "}
          <button type="submit">Start inference job</button>
        </form>
        {message && <p className="muted">{message}</p>}
      </div>
      <Loaded state={runs}>
        {(rs) => (
          <table>
            <thead><tr><th>Record</th><th>Kind</th><th>Status</th><th>Started</th><th>Ended</th><th>Model</th><th>Run / job id</th></tr></thead>
            <tbody>{rs.map((r) => (
              <tr key={r.id}>
                <td>{r.record}</td><td>{r.kind}</td>
                <td><span className={`badge status-${r.status}`}>{r.status}</span></td>
                <td>{r.started_at?.slice(0, 19) ?? "—"}</td><td>{r.ended_at?.slice(0, 19) ?? "—"}</td>
                <td>{r.model_version ?? "—"}</td>
                <td><Link to={`/runs/${r.id}`}>{r.id.slice(0, 8)}</Link></td>
              </tr>))}</tbody>
          </table>
        )}
      </Loaded>
    </section>
  );
}

export function RunDetail({ id }: { id: string }) {
  const run = useLoad(() => api.run(id), [id]);
  const manifest = useLoad(() => api.runManifest(id).catch(() => null), [id]);
  return (
    <section>
      <Loaded state={run}>
        {(r) => (
          <>
            <h2>{r.kind} {r.record === "job" ? "job" : "run"} <code>{r.id}</code></h2>
            <p><span className={`badge status-${r.status}`}>{r.status}</span> {r.started_at} → {r.ended_at ?? "…"}</p>
            {r.record === "job" && (
              <>
                <h3>Steps</h3>
                <table>
                  <thead><tr><th>Step</th><th>Status</th><th>Exit</th></tr></thead>
                  <tbody>{(r.details.steps as { name: string; status: string; exit_code?: number }[]).map((s) => (
                    <tr key={s.name}><td>{s.name}</td><td>{s.status}</td><td>{s.exit_code ?? "—"}</td></tr>))}</tbody>
                </table>
                <h3>Execution manifests produced</h3>
                <ul>{(r.details.run_ids as string[] ?? []).map((m) => <li key={m}><Link to={`/runs/${m}`}>{m}</Link></li>)}</ul>
                <JsonView value={r.details} />
              </>
            )}
          </>
        )}
      </Loaded>
      <Loaded state={manifest}>
        {(m) => m && (
          <>
            <h3>Execution manifest (immutable record)</h3>
            <p className="muted">{String(m.integrity_note)}</p>
            <JsonView value={m} open />
          </>
        )}
      </Loaded>
    </section>
  );
}
