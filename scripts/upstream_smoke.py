"""Smoke test: run life2vec-light's simple_workflow, unmodified, on its own dummy data.

Runs inside an isolated working directory because upstream DATA_ROOT is CWD-relative.
Usage: python scripts/upstream_smoke.py <workdir>
"""
import os
import shutil
import sys
from pathlib import Path

UPSTREAM = Path(__file__).resolve().parents[1] / "third_party" / "life2vec-light"

workdir = Path(sys.argv[1]).resolve()
shutil.rmtree(workdir, ignore_errors=True)
(workdir / "data").mkdir(parents=True)
shutil.copytree(UPSTREAM / "data" / "rawdata", workdir / "data" / "rawdata")
os.chdir(workdir)
sys.path.insert(0, str(UPSTREAM))

# U10: upstream asserts legacy dask collections; disable dask-expr before dask.dataframe loads
import dask  # noqa: E402

dask.config.set({"dataframe.query-planning": False})

from pytorch_lightning import Trainer, seed_everything  # noqa: E402
from src.dataloaders.datamodule import Corpus, L2VDataModule  # noqa: E402
from src.dataloaders.populations.users import UserPopulation  # noqa: E402
from src.dataloaders.sources.synth_labor import SyntheticLaborSource  # noqa: E402
from src.dataloaders.tasks.pretrain import MLM  # noqa: E402
from src.dataloaders.vocabulary import CorpusVocabulary  # noqa: E402
from src.models.pretrain import TransformerEncoder  # noqa: E402

seed_everything(0)
users = UserPopulation()
users.prepare()
labor = SyntheticLaborSource()
labor.prepare()
corpus = Corpus(population=users, sources=[labor], name="synthetic")
corpus.prepare()
vocab = CorpusVocabulary(corpus, name="synthetic")
vocab.prepare()
task = MLM(name="mlm", max_length=200, no_sep=False, p_sequence_timecut=0.0,
           p_sequence_resample=0.01, p_sequence_abspos_noise=0.1,
           p_sequence_hide_background=0.01, p_sentence_drop_tokens=0.01,
           shuffle_within_sentences=True, mask_ratio=0.1)
dm = L2VDataModule(corpus, batch_size=2, task=task, vocabulary=vocab, num_workers=1)
dm.prepare()
hparams = dict(hidden_size=96, hidden_ff=128, n_encoders=4, n_heads=8, n_local=2,
               local_window_size=4, max_length=task.max_length, vocab_size=vocab.size(),
               num_classes=-1, cls_num_targs=3, learning_rate=0.001, batch_size=dm.batch_size,
               num_epochs=30, attention_type="performer", norm_type="rezero",
               num_random_features=32, parametrize_emb=True, emb_dropout=0.1, fw_dropout=0.1,
               att_dropout=0.1, dc_dropout=0.1, hidden_act="swish", training_task=task.name,
               weight_tying=True, norm_output_emb=True, epsilon=1e-8, weight_decay=0.01,
               beta1=0.9, beta2=0.999)
model = TransformerEncoder(hparams=hparams).float()
trainer = Trainer(max_epochs=1, limit_train_batches=5, limit_val_batches=2, accelerator="cpu",
                  logger=False, enable_checkpointing=False)
trainer.fit(model=model, datamodule=dm)
print("SMOKE OK vocab_size=", vocab.size())
