"""Model card (Hugging Face-style Markdown with YAML front matter) for a trained checkpoint.

Generated from execution manifests only, so every number in the card is traceable to a run.
The card describes the *model*: it is keyed by the checkpoint, so it holds no facts about a single
execution (run ids, dates, the wrapper's git commit). A reproduction of the same checkpoint renders
the same card. The runs are linked by Provenance instead (gap G-26).
"""

from __future__ import annotations

import json

from provenance.manifest import ExecutionManifest

UPSTREAM_CITATION = ("Savcisens G. et al. Using sequences of life-events to predict human lives. "
                     "Nature Computational Science 4, 43-56 (2024). doi:10.1038/s43588-023-00573-5")


def render(training: ExecutionManifest, evaluation: ExecutionManifest | None, preprocessing: ExecutionManifest,
           dataset_manifest: dict, developer: str = "life2vec-fhir contributors") -> str:
    info = training.outputs["model_info"]
    hp = info["hparams"]
    history = training.metrics.get("history", [])
    final = history[-1] if history else {}
    ev = evaluation.metrics if evaluation else None
    front = {
        "model_name": info["name"],
        "model_version": info["version"],
        "checkpoint_sha256": info["checkpoint_sha256"],
        "library_name": "pytorch",
        "license": "mit",
        "datasets": [dataset_manifest["dataset_id"]],
        "synthetic_training_data": True,
        "tags": ["life2vec", "population-foundation-model", "synthetic-data", "research-prototype"],
    }
    yaml = "\n".join(f"{k}: {json.dumps(v)}" for k, v in front.items())

    eval_rows = "Not evaluated."
    if ev:
        eval_rows = "\n".join([
            "| Metric | Value |", "|---|---|",
            f"| Split | {ev['split']} ({ev['n_persons']} persons, {ev['n_masked_tokens']} masked tokens) |",
            f"| MLM top-1 accuracy | {ev['mlm_top1_accuracy']:.3f} |",
            f"| Unigram baseline (most frequent training target) | {ev['mlm_baseline_unigram_accuracy']:.3f} |",
            f"| SOP accuracy | {ev['sop_accuracy']:.3f} (majority class 'original order' is ~0.90 by construction) |",
            f"| Loss (0.8 MLM + 0.2 SOP) | {ev['loss']:.3f} |",
        ])
    relationships = "\n".join(f"- **{r['id']}**: {r['description']}" for r in dataset_manifest["known_relationships"])
    limitations = "\n".join(f"- {x}" for x in training.limitations + dataset_manifest["known_limitations"])

    return f"""---
{yaml}
---

# Model card: {info['version']}

> **Research prototype trained on SYNTHETIC data.** This model does not reproduce the performance or
> knowledge of the published life2vec model trained on Danish registry data, and must not be used for
> decisions about real people.

## Model details
- **Developer / owner:** {developer}
- **Version:** `{info['version']}`; checkpoint SHA-256 `{info['checkpoint_sha256']}`
- **Architecture:** {info['architecture']}; {hp['n_encoders']} encoder layer(s), hidden size {hp['hidden_size']},
  feed-forward {hp['hidden_ff']}, {hp['n_heads']} heads ({hp['n_local']} local, window {hp['local_window_size']}),
  {hp['num_random_features']} Performer random features, max sequence length {hp['max_length']},
  vocabulary {hp['vocab_size']} tokens, {info['n_parameters']} parameters.
- **Model type:** self-supervised transformer encoder over life-event token sequences (population foundation model, toy scale).
- **Code:** life2vec-light @ `{training.code['upstream']['commit']}` (unmodified, MIT, © Germans Savcisens) wrapped by
  life2vec-fhir. Extensions are listed in `docs/upstream-analysis.md` (U3, U5, U13, U14, U20). The wrapper
  commit of each training run is recorded with that run (training Provenance and manifest).
- **Upstream reference:** {UPSTREAM_CITATION}

## Intended use
- Methodological research on provenance, transparency and interoperability of AI outputs (HL7 AI Transparency on FHIR).
- Producing person embeddings of *synthetic* individuals to exercise downstream analysis and provenance tooling.

## Out-of-scope / inappropriate uses
- Any prediction, ranking, or decision about real persons.
- Any claim about Danish society, health or labour markets.
- Inferring causality from embedding similarity.

## Training data
- Dataset `{dataset_manifest['dataset_id']}` version {dataset_manifest['version']}, SHA-256 `{dataset_manifest['checksum']['value']}`,
  {dataset_manifest['population_size']} synthetic persons, window {dataset_manifest['observation_window']['start']} to
  {dataset_manifest['observation_window']['end_exclusive']} (exclusive).
- Source categories: {', '.join(f"{k} ({v['domain']})" for k, v in dataset_manifest['source_categories'].items())}.
- Model input is restricted to events before {preprocessing.parameters['temporal_separation']['model_input_before']};
  person-level train/validation/test split {preprocessing.parameters['split']['sizes']} (preprocessing
  `{preprocessing.parameters['preprocessing_id']}`).
- Planted relationships (ground truth of the simulation):
{relationships}

## Training procedure
- Objectives: masked language modelling (mask ratio {training.parameters['task']['mask_ratio']}) and sequence-order prediction.
- {hp['num_epochs']} epochs, batch size {hp['batch_size']}, AdamW (lr {hp['learning_rate']}, weight decay {hp['weight_decay']}),
  one-cycle schedule sized to the run, seed {training.random_seed}, CPU, deterministic algorithms.
- Final epoch: train loss {final.get('train_loss', float('nan')):.3f}, validation loss {final.get('val_loss', float('nan')):.3f}.

## Evaluation
{eval_rows}

## Bias considerations
- The synthetic population embeds only the relationships listed above; any structure the model learns reflects the
  simulator's assumptions, not real social or health processes.
- Real registry data encode institutional, coding and access biases (who is registered, how diagnoses are coded)
  that this synthetic setup does not represent; conclusions about fairness cannot be transferred.
- Sex and birth cohort are model inputs (background tokens); downstream analyses must treat associations with them
  as properties of the simulator.

## Limitations
{limitations}
- Determinism verified on macOS arm64 CPU with the pinned package versions only.

## Version information
- Model version `{info['version']}`, derived from the checkpoint SHA-256.
- Preprocessing version {training.preprocessing_version}; vocabulary SHA-256 `{training.token_vocabulary['sha256']}`
- The training and evaluation runs behind this card, with their dates and code versions, are recorded as Provenance
  (FHIR: `Provenance?target=` this card and this model's Device) and in their execution manifests.
"""
