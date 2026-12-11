import { api } from "../api";
import { AiBadge, Flag, JsonView, Link, Loaded, fmt, useLoad } from "../components";

export function Hypotheses() {
  const hs = useLoad(api.hypotheses);
  return (
    <section>
      <h2>Hypothesis explorer</h2>
      <p className="banner">Candidate hypotheses are EXPLORATORY, observational and generated from synthetic data.
        They are not validated findings and make no causal claims.</p>
      <Loaded state={hs}>
        {(list) => (
          <table>
            <thead><tr><th>Id</th><th>Hypothesis</th><th>Model signal</th><th>Source data</th><th>Status</th><th>Ground truth (synthetic)</th></tr></thead>
            <tbody>{list.map((h) => (
              <tr key={h.hypothesis_id}>
                <td><Link to={`/hypotheses/${h.hypothesis_id}`}>{h.id}</Link><br /><AiBadge ai={h.ai_asserted} /></td>
                <td>{h.statement}</td>
                <td><Flag ok={h.model_signal_significant} yes="significant" no="not significant" /></td>
                <td><Flag ok={h.source_data_supports} yes="supports" no="does not support" /></td>
                <td>{h.validation_status}</td>
                <td className="muted">{h.ground_truth_check}</td>
              </tr>))}</tbody>
          </table>
        )}
      </Loaded>
    </section>
  );
}

export function HypothesisDetail({ id }: { id: string }) {
  const h = useLoad(() => api.hypothesis(id), [id]);
  const ev = useLoad(() => api.hypothesisEvidence(id), [id]);
  return (
    <section>
      <Loaded state={h}>
        {(x) => {
          const src = (x.supporting_evidence?.source_data ?? {}) as Record<string, Record<string, unknown>>;
          const model = (x.supporting_evidence?.model_derived ?? {}) as Record<string, Record<string, unknown>>;
          return (
            <>
              <h2>{x.id} <AiBadge ai={x.ai_asserted} /> <span className="badge plain">{x.validation_status}</span></h2>
              <p className="statement">{x.statement}</p>
              <dl>
                <dt>Population</dt><dd>{x.population}</dd>
                <dt>Exposure</dt><dd>{x.variables?.exposure.definition}</dd>
                <dt>Outcome</dt><dd>{x.variables?.outcome.definition}</dd>
                <dt>Method</dt><dd>{x.statistical_method}</dd>
                <dt>Sample size</dt><dd>{x.sample_size}</dd>
                <dt>Known confounders</dt><dd>{x.known_confounders?.join(", ")}</dd>
                <dt>Multiple testing</dt><dd>{x.multiple_testing}</dd>
                <dt>Ground truth (synthetic only)</dt><dd>{x.ground_truth_check}</dd>
                <dt>Model / dataset</dt><dd>{x.model_version} · {String(x.dataset?.id)}</dd>
                <dt>Analysis run</dt><dd><Link to={`/runs/${x.analysis_run_id}`}>{x.analysis_run_id}</Link></dd>
                <dt>FHIR</dt><dd>
                  <Link to={`/fhir/Observation/${x.fhir_observation_id}`}>Observation/{x.fhir_observation_id}</Link>{" · "}
                  <Link to={`/provenance/${x.fhir_observation_id}`}>provenance graph</Link></dd>
              </dl>
              <h3>Evidence</h3>
              <table>
                <thead><tr><th>Evidence</th><th>Estimate</th><th>95% CI</th><th>p</th><th>q (BH)</th></tr></thead>
                <tbody>
                  <tr><td>Source data, crude risk ratio</td><td>{fmt(src.crude?.rr)}</td>
                    <td>{fmt((src.crude?.ci95 as number[])?.[0])}–{fmt((src.crude?.ci95 as number[])?.[1])}</td>
                    <td>{fmt(src.crude?.p, 4)}</td><td>{fmt(src.crude?.q_bh, 4)}</td></tr>
                  <tr><td>Source data, Mantel-Haenszel RR (age band × sex)</td><td>{fmt(src.adjusted?.rr)}</td>
                    <td>{fmt((src.adjusted?.ci95 as number[])?.[0])}–{fmt((src.adjusted?.ci95 as number[])?.[1])}</td><td>—</td><td>—</td></tr>
                  <tr><td>AI-derived: cluster {String(model.cluster_outcome?.cluster)} follow-up RR</td><td>{fmt(model.cluster_outcome?.rr)}</td>
                    <td>{fmt((model.cluster_outcome?.ci95 as number[])?.[0])}–{fmt((model.cluster_outcome?.ci95 as number[])?.[1])}</td>
                    <td>{fmt(model.cluster_outcome?.p, 4)}</td><td>{fmt(model.cluster_outcome?.q_bh, 4)}</td></tr>
                  <tr><td>AI-derived: feature prevalence in cluster vs outside</td>
                    <td colSpan={4}>{fmt(model.cluster_enrichment?.prevalence_in_cluster)} vs {fmt(model.cluster_enrichment?.prevalence_outside)}</td></tr>
                </tbody>
              </table>
              <h3>Outcome probes (cross-validated AUC)</h3>
              <table>
                <thead><tr><th>Representation</th><th>AUC</th><th>95% CI</th></tr></thead>
                <tbody>{Object.entries((x.supporting_evidence?.outcome_probe_auc ?? {}) as Record<string, { auc: number | null; ci95?: number[] }>).map(([k, v]) => (
                  <tr key={k}><td>{k}</td><td>{fmt(v.auc)}</td><td>{v.ci95 ? `${fmt(v.ci95[0])}–${fmt(v.ci95[1])}` : "—"}</td></tr>))}</tbody>
              </table>
            </>
          );
        }}
      </Loaded>
      <Loaded state={ev}>{(e) => <JsonView value={e} />}</Loaded>
    </section>
  );
}
