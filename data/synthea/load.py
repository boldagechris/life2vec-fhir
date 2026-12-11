"""Load a Synthea dataset's FHIR bundles into HAPI as the clinical input record.

CLI: python -m data.synthea.load --dataset var/datasets/synthea-...

Each bundle is checked against its SHA-256 in ``fhir_bundles.csv`` before loading. Two changes are
made in memory, never to the files on disk:

* patient entries become ``PUT Type/<uuid>`` instead of ``POST``, so loading is idempotent and the
  server ids equal the RESOURCE_ID values the model's events refer to;
* every resource gets the ``HTEST`` security label: the spec requires explicit synthetic-data
  labelling, and Synthea does not label its output.

The shared hospital and practitioner bundles are loaded first (Synthea's conditional creates),
because patient Encounters reference them by identifier.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from adapters.fhir import terminology as t
from adapters.fhir.server import HapiClient
from data.synthetic.generator import sha256_file, verify


def _labelled(bundle: dict) -> dict:
    for e in bundle["entry"]:
        security = e["resource"].setdefault("meta", {}).setdefault("security", [])
        if not any(s.get("code") == "HTEST" for s in security):
            security.append(dict(t.HTEST))
    return bundle


def load(dataset_dir: Path, client: HapiClient) -> dict:
    verify(dataset_dir)
    index = list(csv.DictReader((dataset_dir / "fhir_bundles.csv").open()))
    shared = [row for row in index if row["USER_ID"] == "0"]
    patients = [row for row in index if row["USER_ID"] != "0"]
    loaded = {"bundles": 0, "resources": 0}
    for row in sorted(shared, key=lambda r: r["FILE"] != "hospitalInformation.json") + patients:
        path = dataset_dir / "fhir" / row["FILE"]
        if sha256_file(path) != row["SHA256"]:
            raise ValueError(f"{row['FILE']} does not match its SHA-256 in fhir_bundles.csv")
        bundle = _labelled(json.loads(path.read_text()))
        if row["USER_ID"] != "0":
            for e in bundle["entry"]:
                e["request"] = {"method": "PUT", "url": f"{e['resource']['resourceType']}/{e['resource']['id']}"}
        resp = client.transaction(bundle)
        if not resp.ok:
            raise RuntimeError(f"HAPI rejected {row['FILE']} (HTTP {resp.status}): {json.dumps(resp.issues())[:1500]}")
        loaded["bundles"] += 1
        loaded["resources"] += len(bundle["entry"])
    return loaded


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m data.synthea.load")
    parser.add_argument("--dataset", type=Path, required=True)
    args = parser.parse_args()
    client = HapiClient()
    result = load(args.dataset, client)
    print(f"loaded {result['bundles']} bundles ({result['resources']} resources) into {client.base}")


if __name__ == "__main__":
    main()
