"""Model adapter: ingestion, tokenisation, training, checkpointing, evaluation and embeddings.

Every operation returns an ``ExecutionManifest`` (provenance/manifest.py); callers persist it
with ``ManifestStore``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from pydantic import BaseModel, Field

from data.synthetic.generator import sha256_file, verify
from provenance.environment import code_version, dependencies, execution_environment, portable_path
from provenance.manifest import DatasetRef, ExecutionManifest, ModelRef

from . import upstream
from .components import EmbeddingTask, RegistryEncoder, RegistryMLM, SeededDataModule, sources_for

PREPROCESSING_VERSION = "1.0.0"
MODEL_NAME = "life2vec-fhir-synthetic-encoder"


class PreprocessingConfig(BaseModel):
    corpus_name: str = "registry"
    reference_date: str = "2020-01-01"
    threshold: str = "2026-01-01"
    train_val_test: tuple[float, float, float] = (0.7, 0.15, 0.15)
    split_seed: int = 42
    max_length: int = 128
    min_token_count: int = 2
    year_range: tuple[int, int] = (1955, 2000)


class TaskConfig(BaseModel):
    mask_ratio: float = 0.15
    p_sequence_resample: float = 0.01
    p_sequence_abspos_noise: float = 0.1
    p_sequence_hide_background: float = 0.01
    p_sentence_drop_tokens: float = 0.01
    shuffle_within_sentences: bool = True


class ModelConfig(BaseModel):
    hidden_size: int = 64
    hidden_ff: int = 128
    n_encoders: int = 2
    n_heads: int = 4
    n_local: int = 2
    local_window_size: int = 4
    num_random_features: int = 32
    learning_rate: float = 1e-3
    batch_size: int = 16
    num_epochs: int = 5
    emb_dropout: float = 0.1
    fw_dropout: float = 0.1
    att_dropout: float = 0.1
    dc_dropout: float = 0.1
    weight_decay: float = 0.01


class PipelineConfig(BaseModel):
    seed: int = 0
    preprocessing: PreprocessingConfig = Field(default_factory=PreprocessingConfig)
    task: TaskConfig = Field(default_factory=TaskConfig)
    model: ModelConfig = Field(default_factory=ModelConfig)

    @classmethod
    def load(cls, path: Path | None) -> "PipelineConfig":
        return cls.model_validate_json(path.read_text()) if path else cls()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_json(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


@dataclass
class Prepared:
    """Upstream objects for one (dataset, preprocessing config) pair."""

    dataset_dir: Path
    dataset_manifest: dict
    workdir: Path
    config: PipelineConfig
    population: object
    sources: list
    corpus: object
    vocabulary: object
    # Captured inside the workdir: upstream objects load lazily from CWD-relative caches
    vocab_size: int
    vocab_sha256: str
    split_sizes: dict
    manifest: ExecutionManifest | None = None

    @property
    def preprocessing_id(self) -> str:
        return self.workdir.name

    @property
    def preprocessing_run_id(self) -> str:
        """One id per actual execution: created when the workdir cache is first built and reused
        while that cache serves later calls. (A content-derived id gave two separate executions, in
        two workspaces, one id with different timestamps; gap G-26.)"""
        marker = self.workdir / "preprocessing_run_id"
        if not marker.exists():
            marker.write_text(str(uuid.uuid4()))
        return marker.read_text().strip()

    def token_vocabulary(self) -> dict:
        return {"preprocessing_id": self.preprocessing_id, "size": self.vocab_size, "sha256": self.vocab_sha256}

    def preprocessing_info(self) -> dict:
        return {
            "preprocessing_id": self.preprocessing_id,
            "preprocessing_version": PREPROCESSING_VERSION,
            "config": self.config.preprocessing.model_dump(),
            "token_sources": [{"name": s.name, "fields": s.field_labels(), "prefixes": s.prefixes,
                               "input_csv": Path(s.input_csv).name} for s in self.sources],
            "vocabulary": {"size": self.vocab_size, "file": "vocab.tsv", "sha256": self.vocab_sha256},
            "split": {"method": "person-level random split (upstream UserPopulation.data_split)",
                      "seed": self.config.preprocessing.split_seed,
                      "fractions": list(self.config.preprocessing.train_val_test), "sizes": self.split_sizes},
            "temporal_separation": {"model_input_before": self.config.preprocessing.threshold,
                                    "mechanism": "upstream align_document cuts each sequence at the first event "
                                                 "on/after Corpus.threshold"},
        }


def _make_datamodule(prepared: Prepared, task, batch_size: int) -> SeededDataModule:
    return SeededDataModule(prepared.corpus, vocabulary=prepared.vocabulary, task=task,
                            batch_size=batch_size, seed=prepared.config.seed)


def _train_task(cfg: PipelineConfig) -> RegistryMLM:
    t = cfg.task
    return RegistryMLM(name="mlm", max_length=cfg.preprocessing.max_length, no_sep=False,
                       p_sequence_timecut=0.0, p_sequence_resample=t.p_sequence_resample,
                       p_sequence_abspos_noise=t.p_sequence_abspos_noise,
                       p_sequence_hide_background=t.p_sequence_hide_background,
                       p_sentence_drop_tokens=t.p_sentence_drop_tokens,
                       shuffle_within_sentences=t.shuffle_within_sentences, mask_ratio=t.mask_ratio)


def _embedding_task(cfg: PipelineConfig) -> EmbeddingTask:
    return EmbeddingTask(name="embed", max_length=cfg.preprocessing.max_length, no_sep=False,
                         shuffle_within_sentences=False, mask_ratio=cfg.task.mask_ratio)


def prepare(dataset_dir: Path, cfg: PipelineConfig, var_root: Path = Path("var")) -> Prepared:
    """Verify the dataset checksum, then tokenise, split and build the vocabulary."""
    from src.dataloaders.datamodule import Corpus
    from src.dataloaders.populations.users import UserPopulation
    from src.dataloaders.serialize import DATA_ROOT
    from src.dataloaders.vocabulary import CorpusVocabulary

    started = _now()
    dataset_dir = dataset_dir.resolve()
    manifest = verify(dataset_dir)  # raises on checksum mismatch
    key = f"{manifest['checksum']['value'][:16]}-{_hash_json(cfg.preprocessing.model_dump())[:8]}"
    workdir = (var_root / "work" / key).resolve()
    p = cfg.preprocessing
    with upstream.workdir(workdir):
        # U15: upstream serialises input paths relative to DATA_ROOT, so stage a verified copy there
        rawdata = DATA_ROOT / "rawdata"
        rawdata.mkdir(parents=True, exist_ok=True)
        for table in manifest["tables"].values():
            staged = rawdata / table["file"]
            if not staged.exists() or sha256_file(staged) != table["sha256"]:
                shutil.copy(dataset_dir / table["file"], staged)
        population = UserPopulation(name="persons", input_csv=rawdata / "persons.csv",
                                    seed=p.split_seed, train_val_test=p.train_val_test)
        population.prepare()
        sources = sources_for(manifest.get("schema_version", "synthetic-registry/1"), rawdata)
        for s in sources:
            s.prepare()
        corpus = Corpus(name=p.corpus_name, sources=sources, population=population,
                        reference_date=p.reference_date, threshold=p.threshold)
        corpus.prepare()
        vocabulary = CorpusVocabulary(corpus, name=p.corpus_name, min_token_count=p.min_token_count,
                                      year_range=p.year_range)
        vocabulary.prepare()
        vocab_size = vocabulary.size()
        split = population.data_split()
        split_sizes = {"train": len(split.train), "val": len(split.val), "test": len(split.test)}
    vocab_sha = sha256_file(workdir / "data" / "processed" / "vocab" / p.corpus_name / "result.tsv")
    prepared = Prepared(dataset_dir, manifest, workdir, cfg, population, sources, corpus, vocabulary,
                        vocab_size, vocab_sha, split_sizes)
    prepared.manifest = _manifest(
        "preprocessing", prepared.preprocessing_run_id, started, prepared, random_seed=p.split_seed,
        task_definition="Tokenisation of synthetic registry tables into life2vec sentences, person-level "
                        "split and vocabulary construction (training split only)",
        parameters=prepared.preprocessing_info(), model=None,
        outputs={"workdir": portable_path(workdir), "vocabulary": {"file": "vocab.tsv", "size": vocab_size},
                 "split_sizes": split_sizes},
        output_checksums={"vocab.tsv": vocab_sha},
    )
    return prepared


def _hparams(prepared: Prepared) -> dict:
    m = prepared.config.model
    return {
        **m.model_dump(exclude={"num_epochs"}),
        "num_epochs": m.num_epochs,
        "max_length": prepared.config.preprocessing.max_length,
        "vocab_size": prepared.vocab_size,
        "num_classes": -1,
        "cls_num_targs": 3,
        "attention_type": "performer",
        "norm_type": "rezero",
        "parametrize_emb": True,
        "hidden_act": "swish",
        "training_task": "mlm",
        "weight_tying": True,
        "norm_output_emb": True,
        "epsilon": 1e-8,
        "beta1": 0.9,
        "beta2": 0.999,
    }


def _manifest(kind: str, run_id: str, started: str, prepared: Prepared, *, model: dict | None,
              random_seed: int | None = None, **kw) -> ExecutionManifest:
    ds = prepared.dataset_manifest
    return ExecutionManifest(
        run_id=run_id, kind=kind, status="succeeded", started_at=started, ended_at=_now(),
        random_seed=prepared.config.seed if random_seed is None else random_seed,
        dataset=DatasetRef(dataset_id=ds["dataset_id"], version=ds["version"],
                           checksum_sha256=ds["checksum"]["value"], synthetic=ds["synthetic"]),
        model=ModelRef(model_id=model["name"], version=model["version"],
                       checkpoint_sha256=model["checkpoint_sha256"]) if model else None,
        preprocessing_version=PREPROCESSING_VERSION, token_vocabulary=prepared.token_vocabulary(),
        inputs={"preprocessing_run_id": prepared.preprocessing_run_id, **kw.pop("inputs", {})},
        code=code_version(), dependencies=dependencies(), environment=execution_environment(),
        human_involvement=kw.pop("human_involvement", "none"), limitations=kw.pop("limitations", []), **kw,
    )


TRAINING_LIMITATIONS = [
    "Trained on SYNTHETIC data only; it does not reproduce the performance or knowledge of the "
    "published life2vec model trained on Danish registry data.",
    "Small CPU demonstration configuration; not tuned.",
    "AGE is computed as calendar-year difference (upstream simplification, U7).",
]


def train(prepared: Prepared, out_root: Path = Path("var/models")) -> tuple[Path, ExecutionManifest]:
    """Pre-train the encoder (MLM + SOP) and write a checkpoint directory."""
    from pytorch_lightning import Callback, Trainer, seed_everything

    cfg = prepared.config
    run_id, started = str(uuid.uuid4()), _now()
    history: list[dict] = []

    class History(Callback):
        # Runs after the epoch's validation loop, so both losses are available
        def on_train_epoch_end(self, trainer, pl_module):
            history.append({"epoch": trainer.current_epoch,
                            **{k: float(v) for k, v in trainer.callback_metrics.items()}})

    seed_everything(cfg.seed, workers=True)
    hparams = _hparams(prepared)
    t0 = time.perf_counter()
    with upstream.workdir(prepared.workdir):
        dm = _make_datamodule(prepared, _train_task(cfg), cfg.model.batch_size)
        dm.prepare()
        model = RegistryEncoder(hparams=hparams).float()
        trainer = Trainer(max_epochs=cfg.model.num_epochs, accelerator="cpu", devices=1, logger=False,
                          enable_checkpointing=False, enable_progress_bar=False, deterministic=True,
                          callbacks=[History()])
        trainer.fit(model=model, datamodule=dm)
        n_train, n_val = len(dm.train), len(dm.val)

    out = (out_root / run_id).resolve()
    out.mkdir(parents=True)
    import torch

    torch.save({"state_dict": model.state_dict(), "hparams": hparams}, out / "model.pt")
    vocab_tsv = prepared.workdir / "data" / "processed" / "vocab" / cfg.preprocessing.corpus_name / "result.tsv"
    shutil.copy(vocab_tsv, out / "vocab.tsv")
    (out / "pipeline_config.json").write_text(cfg.model_dump_json(indent=2))
    checksum = sha256_file(out / "model.pt")
    # Version from content, not from the run: the Device id is keyed by the checkpoint hash, so a
    # rerun that reproduces the same bytes is the same model and must not get a second version
    model_info = {"name": MODEL_NAME, "version": f"{MODEL_NAME}-{checksum[:8]}", "checkpoint": "model.pt",
                  "checkpoint_sha256": checksum, "architecture": "life2vec-light TransformerEncoder "
                  "(Performer attention, ReZero, MLM + SOP heads)", "hparams": hparams,
                  "n_parameters": sum(p.numel() for p in model.parameters())}
    (out / "model.json").write_text(json.dumps(model_info, indent=2))
    record = _manifest(
        "training", run_id, started, prepared,
        task_definition="Self-supervised pre-training: masked language modelling (MLM) and "
                        "sequence-order prediction (SOP) on synthetic life-event sequences",
        parameters={"hparams": hparams, "task": cfg.task.model_dump(), "trainer": {"accelerator": "cpu",
                    "deterministic": True, "max_epochs": cfg.model.num_epochs}},
        inputs={"persons": {"train": n_train, "val": n_val}},
        outputs={"model_dir": portable_path(out), "checkpoint": {"file": "model.pt", "sha256": checksum},
                 "vocabulary": {"file": "vocab.tsv", "sha256": sha256_file(out / "vocab.tsv")},
                 "model_info": model_info},
        output_checksums={"model.pt": checksum, "vocab.tsv": sha256_file(out / "vocab.tsv")},
        metrics={"history": history, "train_seconds": round(time.perf_counter() - t0, 2)},
        model=model_info, limitations=TRAINING_LIMITATIONS,
    )
    (out / "training_manifest.json").write_text(record.model_dump_json(indent=2))
    return out, record


def load_checkpoint(model_dir: Path) -> tuple[RegistryEncoder, dict]:
    """Load a checkpoint after verifying its SHA-256 against ``model.json``."""
    import torch

    info = json.loads((model_dir / "model.json").read_text())
    actual = sha256_file(model_dir / info["checkpoint"])
    if actual != info["checkpoint_sha256"]:
        raise ValueError(f"checkpoint checksum mismatch: expected {info['checkpoint_sha256']}, got {actual}")
    state = torch.load(model_dir / info["checkpoint"], map_location="cpu")
    model = RegistryEncoder(hparams=state["hparams"]).float()
    model.load_state_dict(state["state_dict"])
    model.eval()
    return model, info


def _check_vocabulary(prepared: Prepared, model_dir: Path) -> None:
    vocab_tsv = prepared.workdir / "data" / "processed" / "vocab" / prepared.config.preprocessing.corpus_name / "result.tsv"
    if sha256_file(vocab_tsv) != sha256_file(model_dir / "vocab.tsv"):
        raise ValueError("vocabulary of the prepared dataset differs from the model's training vocabulary")


def evaluate(prepared: Prepared, model_dir: Path, split: str = "test") -> ExecutionManifest:
    """MLM top-1 accuracy, SOP accuracy and loss on a held-out split, vs a unigram baseline."""
    import torch
    from pytorch_lightning import seed_everything

    run_id, started = str(uuid.uuid4()), _now()
    _check_vocabulary(prepared, model_dir)
    model, info = load_checkpoint(model_dir)
    seed_everything(prepared.config.seed)
    with upstream.workdir(prepared.workdir):
        dm = _make_datamodule(prepared, _train_task(prepared.config), prepared.config.model.batch_size)
        dm.prepare()
        # Unigram baseline: most frequent non-special token among training targets
        train_counts: dict[int, int] = {}
        for batch in dm.get_dataloader(dm.train, shuffle=False):
            t = batch["target_tokens"].long()
            for tok, c in zip(*np.unique(t[t > 0].numpy(), return_counts=True)):
                train_counts[int(tok)] = train_counts.get(int(tok), 0) + int(c)
        majority = max(train_counts, key=train_counts.get)
        loader = dm.get_dataloader(getattr(dm, split), shuffle=False)
        correct = total = baseline_correct = sop_correct = n_docs = 0
        losses = []
        for batch in loader:
            pred, target, sop_ok = model.masked_token_predictions(batch)
            mask = target > 0
            correct += int((pred[mask] == target[mask]).sum())
            baseline_correct += int((target[mask] == majority).sum())
            total += int(mask.sum())
            sop_correct += int(sop_ok.sum())
            n_docs += len(sop_ok)
            with torch.no_grad():
                losses.append(float(model.test_step(batch, 0)) * len(sop_ok))
    metrics = {
        "split": split, "n_persons": n_docs, "n_masked_tokens": total,
        "mlm_top1_accuracy": correct / total, "mlm_baseline_unigram_accuracy": baseline_correct / total,
        "sop_accuracy": sop_correct / n_docs, "loss": sum(losses) / n_docs,
        "note": "Masking and SOP permutations are random; seeded with the run seed.",
    }
    return _manifest("evaluation", run_id, started, prepared,
                     task_definition=f"Held-out evaluation of MLM/SOP objectives on the {split} split",
                     parameters={"split": split, "baseline": "most frequent training target token"},
                     outputs={}, output_checksums={}, metrics=metrics, model=info,
                     limitations=TRAINING_LIMITATIONS)


def embed(prepared: Prepared, model_dir: Path, splits: tuple[str, ...] = ("train", "val", "test"),
          out_root: Path = Path("var/outputs")) -> tuple[Path, ExecutionManifest]:
    """Compute person embeddings (CLS and mean-pooled) for the given splits."""
    import torch

    run_id, started = str(uuid.uuid4()), _now()
    _check_vocabulary(prepared, model_dir)
    model, info = load_checkpoint(model_dir)
    torch.manual_seed(prepared.config.seed)
    rows: dict[str, list] = {"person_id": [], "split": [], "cls": [], "mean": []}
    with upstream.workdir(prepared.workdir):
        dm = _make_datamodule(prepared, _embedding_task(prepared.config), prepared.config.model.batch_size)
        dm.prepare()
        for split in splits:
            for batch in dm.get_dataloader(getattr(dm, split), shuffle=False):
                emb = model.person_embeddings(batch)
                rows["person_id"] += batch["sequence_id"].tolist()
                rows["split"] += [split] * len(batch["sequence_id"])
                rows["cls"].append(emb["cls"].numpy())
                rows["mean"].append(emb["mean"].numpy())
    out = (out_root / run_id).resolve()
    out.mkdir(parents=True)
    np.savez(out / "embeddings.npz", person_id=np.array(rows["person_id"]), split=np.array(rows["split"]),
             cls=np.concatenate(rows["cls"]), mean=np.concatenate(rows["mean"]))
    checksum = sha256_file(out / "embeddings.npz")
    record = _manifest(
        "inference", run_id, started, prepared,
        task_definition="Person embedding extraction: encoder hidden state at [CLS] and mean over "
                        "non-padding positions, from events before the corpus threshold",
        parameters={"splits": list(splits), "pooling": ["cls", "mean"], "masking": "none",
                    "augmentation": "none"},
        inputs={"persons": {s: int(np.sum(np.array(rows["split"]) == s)) for s in splits}},
        outputs={"output_dir": portable_path(out), "embeddings": {"file": "embeddings.npz", "sha256": checksum,
                 "n_persons": len(rows["person_id"]), "dim": int(info["hparams"]["hidden_size"])}},
        output_checksums={"embeddings.npz": checksum},
        model=info,
        limitations=["Embeddings come from a model trained on synthetic data; distances in embedding "
                     "space are not validated measures of similarity between real life courses."],
    )
    (out / "inference_manifest.json").write_text(record.model_dump_json(indent=2))
    return out, record
