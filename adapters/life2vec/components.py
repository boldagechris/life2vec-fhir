"""Smallest extensions of life2vec-light needed for this project.

Each class subclasses an unmodified upstream class and overrides only what is listed:

* ``EventSource``        - generic CSV token source (upstream ships dataset-specific ones only)
* ``RegistryMLM``        - formats background tokens so they exist in the vocabulary (U14)
* ``EmbeddingTask``      - deterministic, unmasked encoding for inference (U5)
* ``SeededDataModule``   - single-process, seeded data loading (U13)
* ``RegistryEncoder``    - scheduler sized to the actual run (U3), loss logging (U4),
                           person-embedding extraction (U5)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

from . import upstream

upstream.bootstrap()

import dask.dataframe as dd  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402
from src.dataloaders.datamodule import L2VDataModule  # noqa: E402
from src.dataloaders.decorators import save_parquet  # noqa: E402
from src.dataloaders.ops import sort_partitions  # noqa: E402
from src.dataloaders.serialize import DATA_ROOT  # noqa: E402
from src.dataloaders.sources.base import TokenSource  # noqa: E402
from src.dataloaders.tasks.base import collate_encoded_documents  # noqa: E402
from src.dataloaders.tasks.pretrain import MLM  # noqa: E402
from src.dataloaders.types import Background, PersonDocument  # noqa: E402
from src.models.pretrain import TransformerEncoder  # noqa: E402
from torch.utils.data import DataLoader  # noqa: E402


@dataclass
class EventSource(TokenSource):
    """Token source for one event table ``USER_ID, RECORD_DATE, <fields...>``.

    Follows the parsed -> indexed -> tokenized structure of upstream ``SyntheticLaborSource``.
    Each field value becomes the token ``prefixes[field] + value``; empty values yield no token.
    """

    input_csv: Path = Path()
    prefixes: Dict[str, str] = field(default_factory=dict)

    @save_parquet(
        DATA_ROOT / "processed/sources/{self.name}/tokenized",
        on_validation_error="error",
        verify_index=False,
    )
    def tokenized(self) -> dd.core.DataFrame:
        labels = self.field_labels()
        result = self.indexed().pipe(sort_partitions, columns=["RECORD_DATE"])[["RECORD_DATE", *labels]]
        result = result.assign(**{f: (lambda x, f=f: self.prefixes.get(f, "") + x[f]) for f in labels})
        result = result.reset_index().set_index("USER_ID", sorted=True).repartition(partition_size="50MB")
        assert isinstance(result, dd.core.DataFrame)
        return result

    def indexed(self) -> dd.core.DataFrame:
        result = (
            self.parsed()
            .pipe(lambda x: x.categorize(x.select_dtypes("string").columns))
            .set_index("USER_ID")
            .pipe(lambda x: x.astype({k: "string" for k in x.select_dtypes("category").columns}))
        )
        assert isinstance(result, dd.core.DataFrame)
        return result

    def parsed(self) -> dd.core.DataFrame:
        labels = self.field_labels()
        ddf = dd.read_csv(
            self.input_csv,
            usecols=["USER_ID", "RECORD_DATE", *labels],
            on_bad_lines="error",
            dtype={"USER_ID": int, **{f: "string" for f in labels}},
            blocksize="256MB",
        )
        ddf = ddf.assign(RECORD_DATE=lambda x: dd.to_datetime(x.RECORD_DATE, format="%Y-%m-%d", errors="raise"))
        assert isinstance(ddf, dd.core.DataFrame)
        return ddf


@dataclass
class RegistryMLM(MLM):
    """MLM task whose background tokens match the upstream vocabulary.

    Upstream builds ``Background(gender="Male", birth_month=6, birth_year=1957)`` while
    ``CorpusVocabulary`` contains ``MALE``, ``MONTH_6``, ``YEAR_1957``, so every background
    token encodes as ``[UNK]`` (verified on upstream dummy data; U14).
    """

    def get_document(self, person_sentences) -> PersonDocument:
        document = super().get_document(person_sentences)
        bg = document.background
        document.background = Background(
            gender=str(bg.gender).upper(),
            birth_month=f"MONTH_{int(bg.birth_month)}",
            birth_year=f"YEAR_{int(bg.birth_year)}",
        )
        return document


@dataclass
class EmbeddingTask(RegistryMLM):
    """Inference encoding: no masking, no sentence-order permutation, no augmentation.

    Construct with all ``p_*`` augmentation probabilities at 0 and
    ``shuffle_within_sentences=False``; ``encode_document`` then yields the person's
    true sequence (cut at the corpus threshold by upstream ``align_document``).
    """

    def __post_init__(self) -> None:
        probs = [self.p_sequence_timecut, self.p_sequence_resample, self.p_sequence_abspos_noise,
                 self.p_sequence_hide_background, self.p_sentence_drop_tokens]
        if any(probs) or self.shuffle_within_sentences:
            raise ValueError("EmbeddingTask must be constructed without augmentation")

    def sop_task(self, document):
        return document, 0

    def mlm_mask(self, token_ids):
        n = int(np.floor(self.mask_ratio * self.max_length))
        return token_ids, np.full(n, self.max_length - 1), np.zeros(n)


@dataclass
class SeededDataModule(L2VDataModule):
    """Upstream forces ``multiprocessing_context='fork'`` whenever MPS is available, which
    fails with ``num_workers=0`` (U13). Load in-process with a seeded shuffle generator."""

    seed: int = 0

    def get_dataloader(self, dataset, shuffle: bool = True) -> DataLoader:
        return DataLoader(
            dataset,
            batch_size=self.batch_size,
            num_workers=0,
            shuffle=shuffle,
            collate_fn=collate_encoded_documents,
            generator=torch.Generator().manual_seed(self.seed),
        )


class RegistryEncoder(TransformerEncoder):
    """Upstream ``TransformerEncoder`` with a correctly sized scheduler and logged losses."""

    def configure_optimizers(self):
        config = super().configure_optimizers()
        optimizer = config["optimizer"]
        # Upstream hard-codes epochs=30, steps_per_epoch=375 (U3); keep its other settings.
        config["lr_scheduler"]["scheduler"] = torch.optim.lr_scheduler.OneCycleLR(
            optimizer,
            max_lr=self.hparams.learning_rate,
            total_steps=max(int(self.trainer.estimated_stepping_batches), 1),
            three_phase=False,
            pct_start=0.05,
            max_momentum=self.hparams.beta1,
            div_factor=30,
        )
        return config

    def training_step(self, batch, batch_idx):
        loss = super().training_step(batch, batch_idx)
        self.log("train_loss", loss, on_step=False, on_epoch=True, batch_size=batch["input_ids"].shape[0])
        return loss

    def validation_step(self, batch, batch_idx):
        loss = super().validation_step(batch, batch_idx)
        self.log("val_loss", loss, on_step=False, on_epoch=True, batch_size=batch["input_ids"].shape[0])
        return loss

    @torch.no_grad()
    def person_embeddings(self, batch) -> dict[str, torch.Tensor]:
        """Encoder output at the [CLS] position and mean over non-padding positions.

        Our extension: upstream exposes no person-level embedding (U5).
        """
        hidden = self.transformer(x=batch["input_ids"].long(), padding_mask=batch["padding_mask"].long())
        mask = batch["padding_mask"].float().unsqueeze(-1)
        return {"cls": hidden[:, 0], "mean": (hidden * mask).sum(1) / mask.sum(1).clamp(min=1.0)}

    @torch.no_grad()
    def masked_token_predictions(self, batch) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Return (MLM argmax, MLM targets, SOP correct) for evaluation."""
        mlm_preds, sop_preds = self(batch)
        sop_correct = sop_preds.argmax(-1) == batch["target_sop"].long()
        return mlm_preds.argmax(-1), batch["target_tokens"].long(), sop_correct


# Token sources per dataset schema: (table, fields, token prefixes)
SOURCE_SPECS = {
    # data/schemas/synthetic_registry_v1.json
    "synthetic-registry/1": [
        ("residence", ["REGION"], {"REGION": "REGION_"}),
        ("education", ["EDU_LEVEL"], {}),
        ("labour", ["LABOUR_STATUS", "INDUSTRY"], {"LABOUR_STATUS": "LAB_"}),
        ("income", ["INCOME_BAND"], {"INCOME_BAND": "INCOME_"}),
        ("health", ["ENCOUNTER_TYPE", "DIAGNOSIS"], {"ENCOUNTER_TYPE": "ENC_", "DIAGNOSIS": "DIAG_"}),
    ],
    # data/schemas/synthea_clinical_v1.json: values already carry their code system (SCT_, ICD10_, CDT_,
    # RXN_, CVX_); the prefix names the event kind, so one SNOMED code as diagnosis and as procedure
    # stays two tokens (e.g. DX_SCT_..., PX_SCT_...)
    "synthea-clinical/1": [
        ("encounters", ["ENCOUNTER_CLASS"], {"ENCOUNTER_CLASS": "ENC_"}),
        ("conditions", ["CONDITION"], {"CONDITION": "DX_"}),
        ("medications", ["MEDICATION"], {"MEDICATION": "RX_"}),
        ("procedures", ["PROCEDURE"], {"PROCEDURE": "PX_"}),
        ("immunizations", ["IMMUNIZATION"], {"IMMUNIZATION": "VX_"}),
    ],
}


def sources_for(schema_version: str, dataset_dir: Path) -> List[EventSource]:
    """Token sources for a dataset schema. ``dataset_dir`` must lie under upstream ``DATA_ROOT`` (U15)."""
    if schema_version not in SOURCE_SPECS:
        raise ValueError(f"no token sources defined for dataset schema {schema_version!r}")
    return [EventSource(name=name, fields=fields, input_csv=dataset_dir / f"{name}.csv", prefixes=prefixes)
            for name, fields, prefixes in SOURCE_SPECS[schema_version]]


def default_sources(dataset_dir: Path) -> List[EventSource]:
    """Token sources for the synthetic-registry/1 schema."""
    return sources_for("synthetic-registry/1", dataset_dir)
