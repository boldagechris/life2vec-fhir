import { api } from "../api";
import { Hash, JsonView, Link, Loaded, fmt, useLoad } from "../components";

export function Models() {
  const models = useLoad(api.models);
  return (
    <section>
      <h2>Model registry</h2>
      <p className="muted">One entry per trained checkpoint. Every model here was trained on synthetic data and does not
        reproduce the published life2vec model.</p>
      <Loaded state={models}>
        {(ms) => (
          <table>
            <thead><tr><th>Version</th><th>Trained</th><th>Dataset</th><th>Checkpoint SHA-256</th>
              <th>MLM top-1 (baseline)</th><th>SOP accuracy</th></tr></thead>
            <tbody>
              {ms.map((m) => (
                <tr key={m.id}>
                  <td><Link to={`/models/${m.id}`}>{m.version}</Link></td>
                  <td>{m.trained_at.slice(0, 19)}</td>
                  <td>{m.dataset.dataset_id}</td>
                  <td><Hash value={m.checkpoint_sha256} /></td>
                  <td>{m.evaluation ? `${fmt(m.evaluation.mlm_top1_accuracy)} (${fmt(m.evaluation.mlm_baseline_unigram_accuracy)})` : "not evaluated"}</td>
                  <td>{m.evaluation ? fmt(m.evaluation.sop_accuracy) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Loaded>
    </section>
  );
}

export function ModelDetailView({ id }: { id: string }) {
  const model = useLoad(() => api.model(id), [id]);
  const card = useLoad(() => api.modelCard(id), [id]);
  return (
    <section>
      <Loaded state={model}>
        {(m) => (
          <>
            <h2>{m.version}</h2>
            <p className="banner">{m.intended_use}</p>
            <dl>
              <dt>Architecture</dt><dd>{m.architecture} — {m.n_parameters.toLocaleString()} parameters</dd>
              <dt>Checkpoint SHA-256</dt><dd><code>{m.checkpoint_sha256}</code></dd>
              <dt>Training data</dt><dd>{m.dataset.dataset_id} v{m.dataset.version} (<Hash value={m.dataset.checksum_sha256} />), synthetic: {String(m.dataset.synthetic)}</dd>
              <dt>Training run</dt><dd><Link to={`/runs/${m.id}`}>{m.id}</Link></dd>
              <dt>Evaluation run</dt><dd>{m.evaluation_run_id ? <Link to={`/runs/${m.evaluation_run_id}`}>{m.evaluation_run_id}</Link> : "none"}</dd>
              <dt>FHIR Device</dt><dd><Link to={`/fhir/Device/${m.fhir_device_id}`}>Device/{m.fhir_device_id}</Link></dd>
            </dl>
            <h3>Evaluation</h3>
            {m.evaluation ? (
              <table><tbody>{Object.entries(m.evaluation).map(([k, v]) => <tr key={k}><th>{k}</th><td>{fmt(v)}</td></tr>)}</tbody></table>
            ) : <p className="muted">Not evaluated.</p>}
            <h3>Training history</h3>
            <table>
              <thead><tr><th>Epoch</th><th>Train loss</th><th>Validation loss</th></tr></thead>
              <tbody>{(m.training_metrics.history ?? []).map((h, i) => (
                <tr key={i}><td>{fmt(h.epoch)}</td><td>{fmt(h.train_loss)}</td><td>{fmt(h.val_loss)}</td></tr>))}</tbody>
            </table>
            <JsonView value={m.hparams} />
          </>
        )}
      </Loaded>
      <h3>Model card</h3>
      <Loaded state={card}>{(c) => <pre className="card">{c}</pre>}</Loaded>
    </section>
  );
}
