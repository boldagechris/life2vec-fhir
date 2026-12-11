// Typed client for the life2vec-fhir API (same origin in production, proxied in development).

export type Json = Record<string, unknown>;

export interface SecurityLabel {
  system: string;
  code: string;
  display?: string;
  meaning: string | null;
}

export interface ModelSummary {
  id: string;
  name: string;
  version: string;
  checkpoint_sha256: string;
  trained_at: string;
  dataset: { dataset_id: string; version: string; checksum_sha256: string; synthetic: boolean };
  intended_use: string;
  evaluation: Json | null;
  synthetic_training_data: boolean;
}

export interface ModelDetail extends ModelSummary {
  architecture: string;
  n_parameters: number;
  hparams: Json;
  training_metrics: { history?: Json[]; train_seconds?: number };
  evaluation_run_id: string | null;
  fhir_device_id: string;
}

export interface DatasetSummary {
  id: string;
  version: string;
  schema_version: string;
  checksum_sha256: string;
  population_size: number;
  synthetic: boolean;
  source_categories: Record<string, { domain: string; description: string }>;
  generated_at: string;
  data_generation_run_id: string;
}

export interface RunSummary {
  id: string;
  record: "execution-manifest" | "job";
  kind: string;
  status: string;
  started_at: string | null;
  ended_at: string | null;
  model_version: string | null;
  dataset_id: string | null;
  details: Json;
}

export interface OutputSummary {
  id: string;
  resourceType: string;
  label: string;
  status: string | null;
  profile: string | null;
  export: string;
  ai_asserted: boolean;
}

export interface Hypothesis {
  hypothesis_id: string;
  id: string;
  statement: string;
  validation_status: string;
  model_signal_significant: boolean;
  source_data_supports: boolean;
  ground_truth_check: string;
  effect_size: Json;
  uncertainty: Json;
  model_version: string;
  fhir_observation_id: string;
  ai_asserted: boolean;
  population?: string;
  statistical_method?: string;
  sample_size?: number;
  known_confounders?: string[];
  multiple_testing?: string;
  variables?: Record<string, { name: string; definition: string }>;
  supporting_evidence?: Json;
  dataset?: Json;
  analysis_run_id?: string;
}

export interface GraphNode {
  id: string;
  resourceType: string | null;
  label: string;
  ai_asserted: boolean;
  profile: string | null;
}

export interface GraphEdge {
  source: string;
  target: string;
  relation: string;
  origin: "fhir" | "manifest";
}

export interface Graph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  start: string;
  trace: string[];
  source: string;
}

export interface Inspection {
  ref: string;
  resourceType: string;
  id: string;
  profiles: string[];
  security_labels: SecurityLabel[];
  ai_asserted: boolean;
  references: string[];
  referenced_by_provenance: string[];
  validation: Json;
  resource: Json;
  source: string;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, { headers: { "Content-Type": "application/json" }, ...init });
  const text = await resp.text();
  if (!resp.ok) {
    let detail = text;
    try {
      detail = JSON.stringify(JSON.parse(text).detail);
    } catch {
      /* plain text error */
    }
    throw new ApiError(resp.status, `${resp.status}: ${detail}`);
  }
  const type = resp.headers.get("content-type") ?? "";
  return (type.includes("json") ? JSON.parse(text) : text) as T;
}

export const api = {
  health: () => request<Json>("/health"),
  models: () => request<ModelSummary[]>("/models"),
  model: (id: string) => request<ModelDetail>(`/models/${id}`),
  modelCard: (id: string) => request<string>(`/models/${id}/card`),
  datasets: () => request<DatasetSummary[]>("/datasets"),
  datasetManifest: (id: string) => request<Json>(`/datasets/${id}/manifest`),
  runs: () => request<RunSummary[]>("/runs"),
  run: (id: string) => request<RunSummary>(`/runs/${id}`),
  runManifest: (id: string) => request<Json>(`/runs/${id}/manifest`),
  startTraining: (body: Json) => request<RunSummary>("/runs/training", { method: "POST", body: JSON.stringify(body) }),
  startInference: (body: Json) => request<RunSummary>("/runs/inference", { method: "POST", body: JSON.stringify(body) }),
  outputs: () => request<OutputSummary[]>("/outputs"),
  outputProvenance: (id: string) => request<{ output: string; direct: Json[]; lineage: Json[] }>(`/outputs/${id}/provenance`),
  outputGraph: (id: string) => request<Graph>(`/outputs/${id}/graph`),
  hypotheses: () => request<Hypothesis[]>("/hypotheses"),
  hypothesis: (id: string) => request<Hypothesis>(`/hypotheses/${id}`),
  hypothesisEvidence: (id: string) => request<Json>(`/hypotheses/${id}/evidence`),
  fhirResources: () => request<{ ref: string; resourceType: string; id: string; label: string; ai_asserted: boolean }[]>("/fhir-resources"),
  inspect: (ref: string) => request<Inspection>(`/fhir/${ref}`),
};
