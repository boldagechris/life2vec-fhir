"""Model adapter tests. They train a tiny model on CPU (marked slow)."""

import json
import shutil
from datetime import date

import numpy as np
import pytest

from adapters.life2vec import upstream
from adapters.life2vec.pipeline import (
    PipelineConfig, _embedding_task, _make_datamodule, embed, evaluate, load_checkpoint, prepare, train,
)
from data.synthetic.generator import GeneratorConfig, generate

pytestmark = pytest.mark.slow

TINY = {"seed": 3, "preprocessing": {"max_length": 64},
        "model": {"hidden_size": 32, "hidden_ff": 64, "n_encoders": 1, "n_heads": 4, "n_local": 2,
                  "num_random_features": 16, "batch_size": 16, "num_epochs": 1}}


@pytest.fixture(scope="module")
def var(tmp_path_factory):
    return tmp_path_factory.mktemp("var")


@pytest.fixture(scope="module")
def dataset(var):
    return generate(GeneratorConfig(n_persons=200, seed=5), var / "datasets")


@pytest.fixture(scope="module")
def prepared(dataset, var):
    return prepare(dataset, PipelineConfig.model_validate(TINY), var_root=var)


@pytest.fixture(scope="module")
def trained(prepared, var):
    return train(prepared, out_root=var / "models")


def _embedding_documents(prepared, split):
    with upstream.workdir(prepared.workdir):
        dm = _make_datamodule(prepared, _embedding_task(prepared.config), 16)
        dm.prepare()
        return [dm.get_dataset(split)[i] for i in range(len(dm.get_dataset(split)))]


def test_person_level_split_is_disjoint_and_complete(prepared):
    with upstream.workdir(prepared.workdir):
        split = prepared.population.data_split()
        population = prepared.population.population()
    sets = [set(split.train), set(split.val), set(split.test)]
    assert not (sets[0] & sets[1] or sets[0] & sets[2] or sets[1] & sets[2])
    assert set().union(*sets) == set(population.index)


def test_background_tokens_are_in_vocabulary(prepared):
    """Guards our fix for U14 (upstream encodes every background token as [UNK])."""
    with upstream.workdir(prepared.workdir):
        i2t = prepared.vocabulary.index2token
    doc = _embedding_documents(prepared, "val")[0]
    prefix = [i2t[int(t)] for t in doc.input_ids[0][:5]]
    assert prefix[0] == "[CLS]" and prefix[4] == "[SEP]"
    assert prefix[1] in {"FEMALE", "MALE"}
    assert prefix[2].startswith("MONTH_") and prefix[3].startswith("YEAR_")


def test_model_input_excludes_events_after_threshold(prepared):
    p = prepared.config.preprocessing
    threshold_days = (date.fromisoformat(p.threshold) - date.fromisoformat(p.reference_date)).days
    for doc in _embedding_documents(prepared, "test"):
        abspos = doc.input_ids[1][doc.padding_mask.astype(bool)]
        # upstream stores abspos as days-since-reference + 1
        assert abspos.max() <= threshold_days


def test_embedding_encoding_is_unmasked(prepared):
    for doc in _embedding_documents(prepared, "val")[:20]:
        n = int(doc.padding_mask.sum())
        assert np.array_equal(doc.input_ids[0][:n], doc.original_sequence[:n])
        assert doc.target_sop == 0


def test_training_writes_checkpoint_and_record(prepared, trained):
    model_dir, record = trained
    info = json.loads((model_dir / "model.json").read_text())
    assert record.kind == "training"
    assert record.outputs["checkpoint"]["sha256"] == info["checkpoint_sha256"]
    assert record.dataset.synthetic is True
    assert record.model.checkpoint_sha256 == info["checkpoint_sha256"]
    assert record.inputs["preprocessing_run_id"] == prepared.preprocessing_run_id
    assert record.code["upstream"]["commit"] == upstream.UPSTREAM_COMMIT
    assert record.metrics["history"] and "train_loss" in record.metrics["history"][0]


def test_training_is_reproducible(prepared, trained, var):
    _, first = trained
    _, second = train(prepared, out_root=var / "models")
    assert first.outputs["checkpoint"]["sha256"] == second.outputs["checkpoint"]["sha256"]


def test_inference_is_repeatable(prepared, trained, var):
    model_dir, _ = trained
    out_a, rec_a = embed(prepared, model_dir, out_root=var / "outputs")
    out_b, rec_b = embed(prepared, model_dir, out_root=var / "outputs")
    a, b = np.load(out_a / "embeddings.npz"), np.load(out_b / "embeddings.npz")
    assert np.array_equal(a["cls"], b["cls"]) and np.array_equal(a["mean"], b["mean"])
    assert rec_a.outputs["embeddings"]["sha256"] == rec_b.outputs["embeddings"]["sha256"]
    assert len(a["person_id"]) == 200
    assert a["cls"].shape == (200, TINY["model"]["hidden_size"])


def test_evaluation_reports_metrics_and_baseline(prepared, trained):
    model_dir, _ = trained
    record = evaluate(prepared, model_dir, "test")
    m = record.metrics
    assert record.kind == "evaluation"
    assert 0 <= m["mlm_top1_accuracy"] <= 1 and 0 <= m["mlm_baseline_unigram_accuracy"] <= 1
    assert m["n_persons"] == 30


def test_tampered_checkpoint_is_rejected(trained, tmp_path):
    model_dir, _ = trained
    copy = shutil.copytree(model_dir, tmp_path / "model")
    with open(copy / "model.pt", "ab") as f:
        f.write(b"\0")
    with pytest.raises(ValueError, match="checksum"):
        load_checkpoint(copy)


def test_modified_dataset_is_rejected_before_ingestion(dataset, var, tmp_path):
    copy = shutil.copytree(dataset, tmp_path / "ds")
    with open(copy / "labour.csv", "a") as f:
        f.write("1,2021-01-01,UNEMPLOYED,\n")
    with pytest.raises(ValueError, match="checksum"):
        prepare(copy, PipelineConfig.model_validate(TINY), var_root=var)
