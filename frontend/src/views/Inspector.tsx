import { useState } from "react";
import { api } from "../api";
import { AiBadge, JsonView, Labels, Link, Loaded, useLoad } from "../components";

export function InspectorList() {
  const list = useLoad(api.fhirResources);
  const [filter, setFilter] = useState("");
  return (
    <section>
      <h2>FHIR inspector</h2>
      <p className="muted">Resources in the latest export. Detail views read the stored copy from HAPI FHIR.</p>
      <input placeholder="filter by type or label" value={filter} onChange={(e) => setFilter(e.target.value)} />
      <Loaded state={list}>
        {(rs) => (
          <table>
            <thead><tr><th>Type</th><th>Label</th><th>AI</th><th>Id</th></tr></thead>
            <tbody>{rs.filter((r) => `${r.resourceType} ${r.label}`.toLowerCase().includes(filter.toLowerCase())).map((r) => (
              <tr key={r.ref}>
                <td>{r.resourceType}</td>
                <td><Link to={`/fhir/${r.ref}`}>{r.label}</Link></td>
                <td>{r.ai_asserted ? <AiBadge ai /> : ""}</td>
                <td><code>{r.id}</code></td>
              </tr>))}</tbody>
          </table>
        )}
      </Loaded>
    </section>
  );
}

type Issue = { severity: string; message: string };

export function InspectorDetail({ refStr }: { refStr: string }) {
  const r = useLoad(() => api.inspect(refStr), [refStr]);
  return (
    <section>
      <Loaded state={r}>
        {(x) => {
          const v = x.validation as { available: boolean; note?: string; export?: string;
            L1_hl7_validator?: { executed: boolean; validator?: string; ig?: string; validated_at?: string; issues?: Issue[]; note?: string };
            L2_application_rules?: { violations: { rule: string; message: string }[]; bundle_passed: boolean } };
          return (
            <>
              <h2>{x.resourceType} <code>{x.id}</code> <AiBadge ai={x.ai_asserted} /></h2>
              <dl>
                <dt>Resource type</dt><dd>{x.resourceType}</dd>
                <dt>Identifier</dt><dd><code>{x.ref}</code> · {x.source}</dd>
                <dt>Profiles</dt><dd>{x.profiles.length ? x.profiles.map((p) => (
                  <div key={p}><code>{p}</code>{p.includes("example.org") ? <span className="badge plain">experimental, not HL7</span> : null}</div>)) : "none declared"}</dd>
                <dt>Security labels</dt><dd><Labels labels={x.security_labels} /></dd>
                <dt>References</dt><dd>{x.references.map((ref) => <div key={ref}><Link to={`/fhir/${ref}`}>{ref}</Link></div>)}</dd>
                <dt>Targeted by Provenance</dt><dd>{x.referenced_by_provenance.length ? x.referenced_by_provenance.map((p) => (
                  <div key={p}><Link to={`/fhir/${p}`}>{p}</Link></div>)) : "none"}</dd>
              </dl>
              <h3>Validation</h3>
              {!v.available ? <p className="muted">{v.note}</p> : (
                <>
                  <p className="muted">{v.note} Export: {v.export}.</p>
                  <h4>L1 — official HL7 validator</h4>
                  {v.L1_hl7_validator?.executed ? (
                    <>
                      <p>{v.L1_hl7_validator.validator} with {v.L1_hl7_validator.ig}, run {v.L1_hl7_validator.validated_at}</p>
                      {v.L1_hl7_validator.issues?.length ? (
                        <table><thead><tr><th>Severity</th><th>Message</th></tr></thead>
                          <tbody>{v.L1_hl7_validator.issues.map((i, k) => (
                            <tr key={k}><td><span className={`badge sev-${i.severity}`}>{i.severity}</span></td><td>{i.message}</td></tr>))}</tbody></table>
                      ) : <p>No issues reported for this resource.</p>}
                    </>
                  ) : <p className="warn">Not validated: {v.L1_hl7_validator?.note}</p>}
                  <h4>L2 — application provenance rules</h4>
                  {v.L2_application_rules?.violations.length ? (
                    <ul>{v.L2_application_rules.violations.map((w, k) => <li key={k}><b>{w.rule}</b>: {w.message}</li>)}</ul>
                  ) : <p>No violations for this resource.</p>}
                </>
              )}
              <JsonView value={x.resource} open />
            </>
          );
        }}
      </Loaded>
    </section>
  );
}
