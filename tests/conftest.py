import json

import pytest

from adapters.fhir.bundle import collection
from adapters.life2vec.pipeline import PipelineConfig, embed, evaluate, prepare, train
from data.synthetic.__main__ import data_generation_manifest
from data.synthetic.generator import GeneratorConfig, generate
from provenance.lineage import build, resolve
from provenance.manifest import ManifestStore

TINY = {"seed": 3, "preprocessing": {"max_length": 64},
        "model": {"hidden_size": 32, "hidden_ff": 64, "n_encoders": 1, "n_heads": 4, "n_local": 2,
                  "num_random_features": 16, "batch_size": 16, "num_epochs": 1}}


@pytest.fixture(scope="session")
def lineage_env(tmp_path_factory):
    """A complete generate -> preprocess -> train -> evaluate -> embed lineage with manifests."""
    var = tmp_path_factory.mktemp("lineage")
    store = ManifestStore(var / "manifests")
    cfg = GeneratorConfig(n_persons=120, seed=9)
    started = "2026-01-01T00:00:00+00:00"
    ds = generate(cfg, var / "datasets")
    store.write(data_generation_manifest(cfg, json.loads((ds / "manifest.json").read_text()), started, ds))
    prepared = prepare(ds, PipelineConfig.model_validate(TINY), var_root=var)
    store.write_if_absent(prepared.manifest)
    model_dir, training = train(prepared, out_root=var / "models")
    store.write(training)
    store.write(evaluate(prepared, model_dir))
    _, inference = embed(prepared, model_dir, out_root=var / "outputs")
    store.write(inference)
    from hypotheses.engine import AnalysisConfig, run

    analysis_dir, analysis = run(store, inference.run_id, AnalysisConfig(n_boot=200, min_cluster_size=10),
                                 out_root=var / "analyses")
    store.write(analysis)
    return {"var": var, "store": store, "inference_run_id": inference.run_id, "model_dir": model_dir,
            "analysis_dir": analysis_dir, "analysis": analysis}


@pytest.fixture(scope="session")
def built(lineage_env):
    return build(resolve(lineage_env["store"], lineage_env["inference_run_id"]), lineage_env["store"])


@pytest.fixture
def bundle(built, lineage_env):
    # fresh deep copy per test so mutations do not leak
    return json.loads(json.dumps(collection(built.resources, lineage_env["inference_run_id"])))
